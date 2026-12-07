#!/usr/bin/env python3
"""`doh_test` must dial the address it checked and bound the whole request by one deadline.

Three findings from the DoH review this pins:

- the address check resolved the name and the request resolved it again, so a name that
  answered with a public address to the check and a private one a moment later reached the
  private target (DNS rebinding). `doh_target_addresses` resolves once, and the request
  dials that address (`PinnedHTTPConnection`) while the Host header keeps the name;
- the deadline started once the response arrived, so a connect, a status line or a header
  drip could outlive it. `DeadlineGuard` closes the socket at the deadline, and the connect
  gets whatever time is left;
- a body read that timed out on an error status escaped the handler. `http.client` does
  not raise on 4xx/5xx, and every failure is a tool result.

Nothing here reaches the network: the fixture is a loopback HTTP server, and resolution is
stubbed in the loaded module, so `pinned.test` answers from this file alone.

Usage: python3 Tools/test_doh_pinned_address.py
"""

import importlib.util
import json
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent / "server" / "index.py"
PINNED_NAME = "pinned.test"

failures = []


def expect(condition, label, detail=""):
    if condition:
        print(f"ok {label}")
    else:
        print(f"FAIL {label}" + (f": {detail}" if detail else ""))
        failures.append(label)


def load_server():
    spec = importlib.util.spec_from_file_location("cndt_server_doh_pinned", SERVER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Fixture(BaseHTTPRequestHandler):
    """Answer the Host header, stall before the status line, and drip an error body."""

    def do_GET(self):
        if self.path == "/host":
            body = json.dumps({"host": self.headers.get("Host")}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/stall":
            # Accept the connection and write nothing: the status line and headers never
            # arrive, so only a deadline that covers them can end the request.
            time.sleep(30)
            return
        if self.path == "/drip-error":
            # An error status whose body is promised and then never finished. Reading it
            # used to raise out of the handler when it timed out.
            self.send_response(500)
            self.send_header("Content-Length", "10")
            self.end_headers()
            self.wfile.write(b"x")
            self.wfile.flush()
            time.sleep(30)
            return
        self.send_error(404)

    def log_message(self, *args):
        pass


def start_fixture():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class Resolution:
    """Answers `pinned.test` from the fixture, and counts every lookup the server makes."""

    def __init__(self, port):
        self.port = port
        self.calls = []
        self.original = socket.getaddrinfo

    def __enter__(self):
        def getaddrinfo(host, port, *args, **kwargs):
            if str(host) != PINNED_NAME:
                return self.original(host, port, *args, **kwargs)
            self.calls.append(str(host))
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

        socket.getaddrinfo = getaddrinfo
        return self

    def __exit__(self, *exception):
        socket.getaddrinfo = self.original


def with_origin(origin):
    """Set the fixture switch for one call, and unset it whatever the call does."""

    class Switch:
        def __enter__(self):
            os.environ["CNDT_DOH_TEST_ORIGIN"] = origin

        def __exit__(self, *exception):
            os.environ.pop("CNDT_DOH_TEST_ORIGIN", None)

    return Switch()


def timed(module, url):
    started = time.monotonic()
    try:
        result = module.DiagnosticServer().doh_test(url)
    except Exception as error:  # noqa: BLE001 - an escaping exception is the finding
        return time.monotonic() - started, error, None
    return time.monotonic() - started, None, result


def check_pin(module, port):
    """One lookup decides both the check and the dial, and the Host header keeps the name."""
    with Resolution(port) as resolution, with_origin(f"http://{PINNED_NAME}:{port}"):
        elapsed, error, result = timed(module, f"http://{PINNED_NAME}:{port}/host")
    expect(error is None, "a pinned request to the fixture completes", repr(error))
    result = result or {}
    expect(result.get("status") == "ok", "the fixture answers the pinned request", json.dumps(result)[:200])
    expect(
        (result.get("response") or {}).get("host") == f"{PINNED_NAME}:{port}",
        "the Host header stays the URL's name",
        json.dumps(result.get("response")),
    )
    expect(
        resolution.calls == [PINNED_NAME],
        "the name is resolved once, for the check the dial then uses",
        f"{len(resolution.calls)} lookups",
    )


def check_blocked_name(module, port):
    """A name resolving to loopback is still refused when it is not the named origin."""
    with Resolution(port) as resolution, with_origin(f"http://127.0.0.1:{port}"):
        elapsed, error, result = timed(module, f"http://{PINNED_NAME}:{port}/host")
    expect(
        isinstance(error, ValueError) and str(error) == module.DOH_BLOCKED_MESSAGE,
        "a name that resolves to loopback is refused",
        repr(error) if error else json.dumps(result)[:200],
    )
    expect(resolution.calls == [PINNED_NAME], "the refusal looked the name up once", f"{len(resolution.calls)} lookups")


def check_header_deadline(module, port):
    """A status line and headers that never arrive are cut at the deadline."""
    budget = 0.5
    module.DOH_TIMEOUT_SECONDS = budget
    try:
        with with_origin(f"http://127.0.0.1:{port}"):
            elapsed, error, result = timed(module, f"http://127.0.0.1:{port}/stall")
    finally:
        module.DOH_TIMEOUT_SECONDS = 5
    expect(error is None, "a stalled header phase is a tool result, not an exception", repr(error))
    result = result or {}
    expect(result.get("status") == "error", "a stalled header phase is an error result", json.dumps(result)[:200])
    expect(
        result.get("error") == f"DoH request exceeded {budget} seconds",
        "the cut carries the shared timeout message",
        repr(result.get("error")),
    )
    expect(elapsed < 2, "the header wait ends at the deadline, not later", f"{elapsed:.2f}s")


def check_error_body_deadline(module, port):
    """A timeout while reading an error status's body is a tool result, not an escape."""
    budget = 0.5
    module.DOH_TIMEOUT_SECONDS = budget
    try:
        with with_origin(f"http://127.0.0.1:{port}"):
            elapsed, error, result = timed(module, f"http://127.0.0.1:{port}/drip-error")
    finally:
        module.DOH_TIMEOUT_SECONDS = 5
    expect(error is None, "a timed-out error body does not escape the handler", repr(error))
    result = result or {}
    expect(result.get("status") == "error", "a timed-out error body is an error result", json.dumps(result)[:200])
    expect(
        result.get("error") == f"DoH request exceeded {budget} seconds",
        "the error-body cut carries the shared timeout message",
        repr(result.get("error")),
    )
    expect(elapsed < 2, "the error-body read ends at the deadline", f"{elapsed:.2f}s")


def main():
    module = load_server()
    fixture = start_fixture()
    port = fixture.server_address[1]
    try:
        check_pin(module, port)
        check_blocked_name(module, port)
        check_header_deadline(module, port)
        check_error_body_deadline(module, port)
    finally:
        fixture.shutdown()
        fixture.server_close()
    if failures:
        print(f"{len(failures)} pinned-address check(s) failed", flush=True)
        return 1
    print("DoH pinned address: one lookup decides the check and the dial, inside one deadline")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
