#!/usr/bin/env python3
"""`read_with_deadline` must bound the whole body, not each socket read.

Alert #7: `urlopen`'s timeout bounds each blocking socket operation, so an endpoint that
drips a byte every few seconds keeps `response.read()` inside its window forever while the
synchronous server answers nothing else. Both servers answer that in five seconds now:
Node through `AbortSignal.timeout`, Python through `read_with_deadline`, which sets the
socket's timeout to the time left before each chunk.

That socket is reached through `response.fp.raw._sock`, which is private — `http.client`
exposes no deadline of its own. This pins both halves, so a standard library that moves the
chain cannot quietly bring the per-socket window back:

- a slow body is cut at the deadline, and each read gets the time left rather than the
  whole window;
- a response with no socket to reach is still cut at the deadline: with nothing to set a
  timeout on, each read is made in a worker thread the reader waits for only as long as
  the deadline allows, so a single read that stalls is cut too;
- a body that arrives inside the deadline is returned whole, and one over the cap stops at
  the cap — the same byte count the over-cap result is keyed on;
- a connection the peer resets mid-body is reported as the cut it is —
  `http.client.IncompleteRead`, which `doh_test` answers with the shared incomplete-body
  message — rather than as the platform's `ConnectionResetError`, with or without the
  socket chain to reach, so both runtimes answer the same body the same way.

Nothing here opens a socket or reaches the network: each response is a stand-in carrying
the attributes a real `http.client.HTTPResponse` does.

Usage: python3 Tools/test_doh_deadline.py
"""

import importlib.util
import time
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent / "server" / "index.py"

failures = []


def expect(condition, label, detail=""):
    if condition:
        print(f"ok {label}")
    else:
        print(f"FAIL {label}" + (f": {detail}" if detail else ""))
        failures.append(label)


def load_server():
    spec = importlib.util.spec_from_file_location("cndt_server_doh_deadline", SERVER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeSocket:
    """Records the timeouts the reader sets, the one private access it makes."""

    def __init__(self):
        self.timeouts = []

    def settimeout(self, value):
        self.timeouts.append(value)


class FakeFp:
    """The shape `http.client` gives a response: `fp.raw._sock` is the socket."""

    def __init__(self, socket):
        self.raw = type("Raw", (), {"_sock": socket})()


class DrippingResponse:
    """Answers one chunk per `delay` seconds, like an endpoint holding a read open."""

    def __init__(self, delay, chunks, socket=None):
        self.delay = delay
        self.chunks = list(chunks)
        self.fp = FakeFp(socket) if socket is not None else None

    def read1(self, size):
        if not self.chunks:
            return b""
        if self.delay:
            time.sleep(self.delay)
        chunk, self.chunks = self.chunks[0], self.chunks[1:]
        return chunk[:size]


class StalledResponse:
    """One `read1` that outlives the deadline, with no socket to bound it."""

    def __init__(self, delay):
        self.delay = delay
        self.fp = None

    def read1(self, size):
        time.sleep(self.delay)
        return b"x" * size


class ResettingResponse:
    """One chunk, then the peer resets the connection under the next read."""

    def __init__(self, socket=None):
        self.chunks = [b'{"Status":']
        self.fp = FakeFp(socket) if socket is not None else None

    def read1(self, size):
        if self.chunks:
            chunk, self.chunks = self.chunks[0], []
            return chunk[:size]
        raise ConnectionResetError("[Errno 104] Connection reset by peer")


class ResettingReadOnlyResponse:
    """No `read1` at all, and the peer resets the connection under the `read`."""

    def read(self, size):
        raise ConnectionResetError("[Errno 104] Connection reset by peer")


class ReadOnlyResponse:
    """No `read1` at all: the reader must fall back to `read`, still bounded."""

    def __init__(self, delay):
        self.delay = delay

    def read(self, size):
        time.sleep(self.delay)
        return b"x" * size


def timed(module, response, budget):
    """Run the reader against `response` and return (elapsed, error, payload)."""
    started = time.monotonic()
    try:
        payload = module.read_with_deadline(response, started + budget)
    except TimeoutError as error:
        return time.monotonic() - started, error, None
    return time.monotonic() - started, None, payload


def check_slow_body(module):
    """A body dripped slower than the deadline must be cut, at the deadline."""
    socket = FakeSocket()
    # 40 chunks, 0.2 s apart: eight seconds of body, against a half-second deadline.
    response = DrippingResponse(0.2, [b"x"] * 40, socket=socket)
    elapsed, error, payload = timed(module, response, 0.5)
    expect(
        isinstance(error, TimeoutError) and payload is None,
        "a body dripped slower than the deadline is cut",
        f"elapsed {elapsed:.2f}s, payload {payload!r}",
    )
    expect(elapsed < 1.5, "the cut happens at the deadline, not per socket window", f"{elapsed:.2f}s")
    expected = f"DoH request exceeded {module.DOH_TIMEOUT_SECONDS} seconds"
    expect(
        error is not None and str(error) == expected,
        "the cut carries the shared timeout message",
        repr(str(error) if error else payload),
    )
    # The window each read is given is the time left, so it is positive and shrinking —
    # never the full five-second window the report was about.
    expect(
        bool(socket.timeouts) and all(0 < value <= 0.5 for value in socket.timeouts),
        "each read gets the time left, not the whole window",
        repr(socket.timeouts[:4]),
    )
    expect(
        socket.timeouts == sorted(socket.timeouts, reverse=True),
        "the window shrinks as the deadline approaches",
        repr(socket.timeouts[:4]),
    )


def check_without_socket(module):
    """With no socket to reach, the loop's own clock check must still cut the body."""
    response = DrippingResponse(0.2, [b"x"] * 40)
    elapsed, error, payload = timed(module, response, 0.5)
    expect(
        isinstance(error, TimeoutError) and payload is None,
        "a slow body is cut even when the socket cannot be reached",
        f"elapsed {elapsed:.2f}s, payload {payload!r}",
    )
    expect(elapsed < 1.5, "the fallback is bounded by the deadline", f"{elapsed:.2f}s")


def check_stalled_read(module):
    """One read that blocks past the deadline must be abandoned, not waited for."""
    elapsed, error, payload = timed(module, StalledResponse(2), 0.5)
    expect(
        isinstance(error, TimeoutError) and payload is None,
        "a single read that stalls is cut at the deadline",
        f"elapsed {elapsed:.2f}s, payload {payload!r}",
    )
    expect(elapsed < 1.5, "the stalled read is abandoned at the deadline", f"{elapsed:.2f}s")


def check_read_only(module):
    """With no `read1`, the `read` fallback is bounded by the same deadline."""
    elapsed, error, payload = timed(module, ReadOnlyResponse(2), 0.5)
    expect(
        isinstance(error, TimeoutError) and payload is None,
        "the read-only fallback is cut at the deadline",
        f"elapsed {elapsed:.2f}s, payload {payload!r}",
    )
    expect(elapsed < 1.5, "the read-only fallback does not wait for the body", f"{elapsed:.2f}s")


def check_reset(module):
    """A reset mid-body must reach the caller as the cut `doh_test` answers.

    The platform's own error for a reset is not a tool answer: Node reports the same cut
    as an incomplete message, so the reader raises `IncompleteRead` for both the socket
    chain it can reach and the one it cannot.
    """
    for label, response in (
        ("a reset with the socket reachable", ResettingResponse(socket=FakeSocket())),
        ("a reset with no socket to reach", ResettingResponse()),
        ("a reset on the read-only fallback", ResettingReadOnlyResponse()),
    ):
        raised = None
        try:
            module.read_with_deadline(response, time.monotonic() + 5)
        except BaseException as error:  # noqa: BLE001 - the type is the assertion
            raised = error
        expect(
            isinstance(raised, module.http.client.IncompleteRead),
            f"{label} raises IncompleteRead",
            f"{type(raised).__name__}: {raised}" if raised else "returned without an error",
        )


def check_whole_body(module):
    """A body inside the deadline is returned whole, byte for byte."""
    body = b'{"Status":0,"Answer":[]}'
    response = DrippingResponse(0, [body[:10], body[10:]], socket=FakeSocket())
    elapsed, error, payload = timed(module, response, 5)
    expect(error is None and payload == body, "a body inside the deadline comes back whole", repr(payload))
    expect(elapsed < 1, "a completed body does not wait for the deadline", f"{elapsed:.2f}s")


def check_cap(module):
    """The reader stops one byte past the cap, which is what the over-cap result reads."""
    response = DrippingResponse(0, [b"a" * 1000] * 200, socket=FakeSocket())
    elapsed, error, payload = timed(module, response, 5)
    expect(
        error is None and payload is not None and len(payload) == module.MAX_DOH_BYTES + 1,
        "reading stops one byte past the cap",
        f"{len(payload) if payload is not None else 'no'} bytes",
    )


def main():
    module = load_server()
    check_slow_body(module)
    check_without_socket(module)
    check_stalled_read(module)
    check_read_only(module)
    check_reset(module)
    check_whole_body(module)
    check_cap(module)
    if failures:
        print(f"{len(failures)} DoH deadline check(s) failed", flush=True)
        return 1
    print("DoH deadline: the whole body is bounded, with or without the socket")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
