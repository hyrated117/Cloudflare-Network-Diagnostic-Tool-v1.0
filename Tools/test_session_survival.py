#!/usr/bin/env python3
"""One failed `tools/call` must not end the session.

A tool handler can fail in a way its own validation never sees. `doh_test` raised
`http.client.InvalidURL` for a host with a space in it — not an `OSError`, so the
handler's `(URLError, TimeoutError, OSError)` did not catch it — and that escaped
`process_message`'s `(TypeError, ValueError)`, terminated the Python process and left
every later request in that session unanswered. The Node server answered all of them,
so a client saw one server stop mid-stream with only a traceback on stderr.

This pins both halves of the fix:

- end to end, each server is driven through the URLs and arguments that used to end the
  run and must then answer `ping`, `tools/list` and a real `export_results` call, answer
  a deeply nested line with an error instead of dying on it, exit 0 at EOF and write
  nothing to stderr (which carries fatal startup errors only);
- at the dispatcher, a handler that raises something other than `TypeError`/`ValueError`
  is answered with -32602, and the next request still gets a result. That tool is
  injected in-process, because no shipped handler raises that way any more; the point is
  that one bad call cannot take the session with it on either side.

Nothing here needs a network: every request is rejected or fails before anything is
sent. `Validate` runs this as `Test session survival after a failed tool call`.

Usage: python3 Tools/test_session_survival.py
"""

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SERVER_PY = REPO_ROOT / "server" / "index.py"
SERVER_JS = REPO_ROOT / "server" / "index.js"

# (label, call params) for requests that fail inside a handler. The three URLs are the
# ones `http.client` rejects or cannot encode; the rest are wrong-typed arguments.
HOSTILE_CALLS = [
    ("a space in the DoH host", {"name": "doh_test", "arguments": {"url": "http://exa mple.com/"}}),
    ("a percent-encoded space in the DoH host", {"name": "doh_test", "arguments": {"url": "http://exa%20mple.com/"}}),
    ("a DoH path the stdlib cannot encode", {"name": "doh_test", "arguments": {"url": "http://127.0.0.1:1/\u00e9"}}),
    ("a wrong-typed domain", {"name": "dns_check", "arguments": {"domain": 42}}),
    ("results that are not an object", {"name": "export_results", "arguments": {"format": "csv", "results": [1, 2]}}),
    ("a destination with a newline", {"name": "trace_route", "arguments": {"destination": "127.0.0.1\n"}}),
]

# Answered after all of the above: the session has to still be there.
FOLLOW_UPS = [
    ("ping", {"jsonrpc": "2.0", "id": "ping", "method": "ping"}),
    ("tools/list", {"jsonrpc": "2.0", "id": "tools/list", "method": "tools/list"}),
    ("a real export_results call", {
        "jsonrpc": "2.0", "id": "export", "method": "tools/call",
        "params": {"name": "export_results", "arguments": {"format": "json", "results": {"ok": True}}},
    }),
]

# `json.loads` recurses per level, so this used to be a RecursionError rather than a
# parse error, which also ended the run. 100k levels is well past the recursion limit.
NESTED_LINE = "[" * 100000 + "]" * 100000

PYTHON_HANDLER = """
import importlib.util
import json
import sys

spec = importlib.util.spec_from_file_location("session_survival_server", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def explode(**arguments):
    raise RuntimeError("boom")


server = module.DiagnosticServer()
server.tools["explode"] = {
    "description": "always fails",
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    "handler": explode,
}
call = server.process_message({"jsonrpc": "2.0", "id": "call", "method": "tools/call", "params": {"name": "explode", "arguments": {}}})
ping = server.process_message({"jsonrpc": "2.0", "id": "ping", "method": "ping"})
print(json.dumps({"call": call, "ping": ping}))
"""

# The same contract on the Node side: a tool handler that throws is -32602, and the next
# request is still answered.
NODE_HANDLER = """
const [serverPath] = process.argv.slice(1);
const { default: DiagnosticServer } = await import(serverPath);
const server = new DiagnosticServer();
server.tools.explode = {
  description: 'always fails',
  inputSchema: { type: 'object', properties: {}, additionalProperties: false },
  run: () => { throw new Error('boom'); },
};
const call = await server.processMessage({ jsonrpc: '2.0', id: 'call', method: 'tools/call', params: { name: 'explode', arguments: {} } });
const ping = await server.processMessage({ jsonrpc: '2.0', id: 'ping', method: 'ping' });
console.log(JSON.stringify({ call, ping }));
"""

failures = []


def expect(condition, description, detail):
    if condition:
        print(f"ok {description}")
    else:
        failures.append(description)
        print(f"FAIL {description}: {detail}", file=sys.stderr)


def run_server(command, payload):
    return subprocess.run(
        command,
        input=payload,
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        timeout=120,
    )


def responses_by_id(stdout):
    found = {}
    for line in stdout.splitlines():
        if not line.strip():
            continue
        message = json.loads(line)
        found[message.get("id")] = message
    return found


def session_survives(label, command):
    """Drive one server through every hostile call, then require it to keep answering."""
    messages = [
        {"jsonrpc": "2.0", "id": f"bad:{index}", "method": "tools/call", "params": params}
        for index, (_, params) in enumerate(HOSTILE_CALLS)
    ] + [message for _, message in FOLLOW_UPS]
    payload = "".join(json.dumps(message) + "\n" for message in messages) + NESTED_LINE + "\n"
    completed = run_server(command, payload)
    expect(completed.returncode == 0, f"{label} exits 0 at EOF", f"exit {completed.returncode}")
    expect(not completed.stderr.strip(), f"{label} writes nothing to stderr", completed.stderr.strip()[:400])

    responses = responses_by_id(completed.stdout)
    answered = {message.get("id") for message in messages}
    missing = answered - set(responses)
    expect(not missing, f"{label} answers every request in the transcript", f"no response for {sorted(missing)}")

    for index, (description, _) in enumerate(HOSTILE_CALLS):
        response = responses.get(f"bad:{index}") or {}
        expect(
            "error" in response or "result" in response,
            f"{label} answers a failed call ({description})",
            json.dumps(response)[:300],
        )

    expect(
        responses.get("ping", {}).get("result") == {},
        f"{label} still answers ping after the failed calls",
        json.dumps(responses.get("ping"))[:300],
    )
    expect(
        {tool["name"] for tool in (responses.get("tools/list", {}).get("result") or {}).get("tools", [])}
        >= {"dns_check", "doh_test", "trace_route", "health_score", "export_results"},
        f"{label} still lists its tools after the failed calls",
        json.dumps(responses.get("tools/list"))[:300],
    )
    exported = (responses.get("export", {}).get("result") or {}).get("structuredContent") or {}
    expect(
        exported.get("status") == "ok" and exported.get("content") == "{\n  \"ok\": true\n}",
        f"{label} still runs a real tool after the failed calls",
        json.dumps(exported)[:300],
    )
    # The two runtimes answer this one differently, and both answers are correct: Python's
    # `json.loads` cannot parse that depth, so it is -32700, while Node parses a valid
    # array and rejects it as a request with -32600. What matters is that either server
    # answers it and keeps serving, which the checks above already require.
    nested = responses.get(None) or {}
    expect(
        nested.get("error", {}).get("code") in (-32700, -32600),
        f"{label} answers a deeply nested line with an error",
        json.dumps(nested)[:300],
    )


def python_dispatcher():
    result = subprocess.run(
        [sys.executable, "-c", PYTHON_HANDLER, str(SERVER_PY)],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        timeout=60,
    )
    if result.returncode != 0:
        expect(False, "python dispatcher answers a raising handler", result.stderr.strip()[:400])
        return
    payload = json.loads(result.stdout)
    expect(
        payload["call"].get("error", {}).get("code") == -32602 and "boom" in payload["call"]["error"]["message"],
        "python dispatcher answers a raising handler with -32602",
        json.dumps(payload["call"])[:300],
    )
    expect(
        payload["ping"].get("result") == {},
        "python dispatcher answers the request after it",
        json.dumps(payload["ping"])[:300],
    )


def node_dispatcher():
    result = subprocess.run(
        ["node", "--input-type=module", "-e", NODE_HANDLER, SERVER_JS.as_uri()],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        timeout=60,
    )
    if result.returncode != 0:
        expect(False, "node dispatcher answers a raising handler", result.stderr.strip()[:400])
        return
    payload = json.loads(result.stdout)
    expect(
        payload["call"].get("error", {}).get("code") == -32602 and "boom" in payload["call"]["error"]["message"],
        "node dispatcher answers a raising handler with -32602",
        json.dumps(payload["call"])[:300],
    )
    expect(
        payload["ping"].get("result") == {},
        "node dispatcher answers the request after it",
        json.dumps(payload["ping"])[:300],
    )


def main():
    session_survives("python", [sys.executable, str(SERVER_PY)])
    session_survives("node", ["node", str(SERVER_JS)])
    python_dispatcher()
    node_dispatcher()

    if failures:
        print(f"{len(failures)} failure(s)", file=sys.stderr)
        return 1
    print("Session survival: a failed tools/call is answered and the server keeps serving")
    return 0


if __name__ == "__main__":
    sys.exit(main())
