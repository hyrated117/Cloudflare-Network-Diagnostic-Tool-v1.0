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
  not raise on 4xx/5xx, and every failure is a tool result;

and one the pinning itself introduced: `urllib`'s `create_connection` tried every answer
`getaddrinfo` returned, so a dual-stack name whose IPv6 answer had no route still reached
its IPv4 answer. Pinning to one address lost that fallback, so the request now tries the
accepted answers in resolver order inside the same deadline.

The lookup itself is bounded now too: `getaddrinfo` has no timeout of its own and used to
run before the deadline started, so a resolver that never answered held the request — and
the synchronous server with it — for the resolver's own timeout.

Nothing here reaches the network: the fixture is a loopback HTTP server, and resolution is
stubbed in the loaded module, so `pinned.test` answers from this file alone.

Usage: python3 Tools/test_doh_pinned_address.py
"""

import importlib.util
import json
import os
import socket
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent / "server" / "index.py"
PINNED_NAME = "pinned.test"
FALLBACK_NAME = "fallback.test"
SLOW_NAME = "slow.test"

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
            # Drip an unterminated header a byte at a time. Each write returns inside the
            # per-socket window, so only a deadline covering the header phase ends it.
            self.wfile.write(b"HTTP/1.1 200 OK\r\nX-Drip: ")
            self.wfile.flush()
            for _ in range(300):
                time.sleep(0.1)
                try:
                    self.wfile.write(b"a")
                    self.wfile.flush()
                except OSError:
                    return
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
    """Answers this file's names, and counts every lookup the server makes."""

    def __init__(self, port):
        self.port = port
        self.calls = []
        # Every accepted answer, in resolver order. The fallback name answers with an IPv6
        # loopback address first: nothing listens there, so the connect fails before the
        # request is sent, and only the next answer reaches the fixture.
        self.answers = {
            PINNED_NAME: [(socket.AF_INET, ("127.0.0.1", port))],
            FALLBACK_NAME: [(socket.AF_INET6, ("::1", port, 0, 0)), (socket.AF_INET, ("127.0.0.1", port))],
        }
        self.original = socket.getaddrinfo

    def __enter__(self):
        def getaddrinfo(host, port, *args, **kwargs):
            if str(host) not in self.answers:
                return self.original(host, port, *args, **kwargs)
            self.calls.append(str(host))
            return [
                (family, socket.SOCK_STREAM, 6, "", sockaddr)
                for family, sockaddr in self.answers[str(host)]
            ]

        socket.getaddrinfo = getaddrinfo
        return self

    def __exit__(self, *exception):
        socket.getaddrinfo = self.original


class SlowResolution:
    """Answers `slow.test` only long after the deadline has passed.

    The sleep runs in the server's resolver thread, which is a daemon: the request must
    stop waiting at the deadline rather than join it.
    """

    def __init__(self, seconds):
        self.seconds = seconds
        self.calls = 0
        self.original = socket.getaddrinfo

    def __enter__(self):
        def getaddrinfo(host, port, *args, **kwargs):
            if str(host) != SLOW_NAME:
                return self.original(host, port, *args, **kwargs)
            self.calls += 1
            time.sleep(self.seconds)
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
        _elapsed, error, result = timed(module, f"http://{PINNED_NAME}:{port}/host")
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


def check_address_fallback(module, port):
    """An answer that cannot be dialed must not cost the next answer the fixture.

    The name answers with `::1` first and nothing listens there, so the connect fails
    before a byte of the request is sent; the loopback answer after it must still be tried,
    as `create_connection` would have. Every dial is recorded, so a server that quietly
    skipped the first answer could not pass by reaching the fixture on the first try.
    """
    attempts = []
    original_dial = module.PinnedHTTPConnection.dial

    def dial(self):
        attempts.append(self.pinned)
        return original_dial(self)

    module.PinnedHTTPConnection.dial = dial
    try:
        with Resolution(port) as resolution, with_origin(f"http://{FALLBACK_NAME}:{port}"):
            _elapsed, error, result = timed(module, f"http://{FALLBACK_NAME}:{port}/host")
    finally:
        module.PinnedHTTPConnection.dial = original_dial
    expect(error is None, "an address that cannot be dialed is not an exception", repr(error))
    result = result or {}
    expect(result.get("status") == "ok", "the answer after it completes the request", json.dumps(result)[:200])
    expect(
        (result.get("response") or {}).get("host") == f"{FALLBACK_NAME}:{port}",
        "the Host header stays the URL's name after the fallback",
        json.dumps(result.get("response")),
    )
    expect(
        [pinned[0] for pinned in attempts if pinned] == [socket.AF_INET6, socket.AF_INET],
        "the addresses are tried in resolver order, the undialable one first",
        repr(attempts),
    )
    expect(
        resolution.calls == [FALLBACK_NAME],
        "the fallback still resolves the name once",
        f"{len(resolution.calls)} lookups",
    )


def check_lookup_deadline(module, port):
    """A resolver that never answers is cut at the deadline, not waited out."""
    budget = 0.5
    module.DOH_TIMEOUT_SECONDS = budget
    try:
        with SlowResolution(3) as resolution, with_origin(f"http://{SLOW_NAME}:{port}"):
            elapsed, error, result = timed(module, f"http://{SLOW_NAME}:{port}/host")
    finally:
        module.DOH_TIMEOUT_SECONDS = 5
    expect(error is None, "a resolver that never answers is a tool result, not an exception", repr(error))
    result = result or {}
    expect(result.get("status") == "error", "a resolver that never answers is an error result", json.dumps(result)[:200])
    expect(
        result.get("error") == f"DoH request exceeded {budget} seconds",
        "the lookup cut carries the shared timeout message",
        repr(result.get("error")),
    )
    expect(elapsed < 2, "the lookup wait ends at the deadline, not at the resolver", f"{elapsed:.2f}s")
    expect(resolution.calls == 1, "the lookup is started once", f"{resolution.calls} lookups")


def check_tls_failure(module, port):
    """A TLS failure is that address's answer, not a reason to dial the next one.

    Node's fallback only retries a connect that never completed; a certificate error
    happens after the TCP connection is up, so it is reported. Retrying it here could
    return a later address's success and hide the URL's certificate error.
    """
    attempts = []

    class FakeConnection:
        """Establishes the socket, then fails the handshake, as `wrap_socket` would."""

        def __init__(self, host, port, timeout=None):
            self.host = host
            self.port = port
            self.timeout = timeout
            self.pinned = None
            self.sock = None

        def connect(self):
            attempts.append(self.pinned)
            self.sock = object()
            raise ssl.SSLError("certificate verify failed")

        def close(self):
            self.sock = None

    original = module.PinnedHTTPSConnection
    module.PinnedHTTPSConnection = FakeConnection
    try:
        with Resolution(port) as resolution, with_origin(f"https://{FALLBACK_NAME}:{port}"):
            _elapsed, error, result = timed(module, f"https://{FALLBACK_NAME}:{port}/host")
    finally:
        module.PinnedHTTPSConnection = original
    expect(error is None, "a TLS failure is a tool result, not an exception", repr(error))
    result = result or {}
    expect(result.get("status") == "error", "a TLS failure is an error result", json.dumps(result)[:200])
    expect(
        "certificate verify failed" in (result.get("error") or ""),
        "the certificate error is the result",
        repr(result.get("error")),
    )
    expect(
        len(attempts) == 1,
        "a TLS failure does not fall back to the next address",
        f"{len(attempts)} attempts",
    )
    expect(resolution.calls == [FALLBACK_NAME], "the address list came from one lookup", f"{len(resolution.calls)} lookups")


def check_blocked_name(module, port):
    """A name resolving to loopback is still refused when it is not the named origin."""
    with Resolution(port) as resolution, with_origin(f"http://127.0.0.1:{port}"):
        _elapsed, error, result = timed(module, f"http://{PINNED_NAME}:{port}/host")
    expect(
        isinstance(error, ValueError) and str(error) == module.DOH_BLOCKED_MESSAGE,
        "a name that resolves to loopback is refused",
        repr(error) if error else json.dumps(result)[:200],
    )
    expect(resolution.calls == [PINNED_NAME], "the refusal looked the name up once", f"{len(resolution.calls)} lookups")


def check_deadline(module, port, path, label):
    """A request that never finishes is cut at the deadline, as a tool result."""
    budget = 0.5
    module.DOH_TIMEOUT_SECONDS = budget
    try:
        with with_origin(f"http://127.0.0.1:{port}"):
            elapsed, error, result = timed(module, f"http://127.0.0.1:{port}{path}")
    finally:
        module.DOH_TIMEOUT_SECONDS = 5
    expect(error is None, f"a {label} is a tool result, not an exception", repr(error))
    result = result or {}
    expect(result.get("status") == "error", f"a {label} is an error result", json.dumps(result)[:200])
    expect(
        result.get("error") == f"DoH request exceeded {budget} seconds",
        f"the {label} cut carries the shared timeout message",
        repr(result.get("error")),
    )
    expect(elapsed < 2, f"the {label} ends at the deadline, not later", f"{elapsed:.2f}s")


def check_header_deadline(module, port):
    """A header phase that drips a byte at a time is cut at the deadline."""
    check_deadline(module, port, "/stall", "stalled header phase")


def check_error_body_deadline(module, port):
    """A timeout while reading an error status's body is a tool result, not an escape."""
    check_deadline(module, port, "/drip-error", "timed-out error body")


def check_origin_ipv6_spelling(module):
    """An expanded IPv6 literal names the same fixture origin as its compressed form."""
    with with_origin("http://[0:0:0:0:0:0:0:1]:9"):
        targets = module.doh_target_addresses("http", "::1", 9, time.monotonic() + 1)
    expect(
        targets == [(socket.AF_INET6, ("::1", 9, 0, 0))],
        "an expanded IPv6 origin matches the compressed literal",
        repr(targets),
    )


def main():
    module = load_server()
    fixture = start_fixture()
    port = fixture.server_address[1]
    try:
        check_pin(module, port)
        check_address_fallback(module, port)
        check_lookup_deadline(module, port)
        check_tls_failure(module, port)
        check_blocked_name(module, port)
        check_origin_ipv6_spelling(module)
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
