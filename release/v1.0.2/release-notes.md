# Cloudflare Network Diagnostic Tool — Release Notes v1.0.2

**Release date:** 2026-12-10
**Status:** patch release

## Overview

v1.0.2 is the same two stdio MCP servers — Node.js and Python — exposing the same five
tools; no tool was added or removed. It closes a server-side request forgery gap in
`doh_test` and a CSV formula-injection gap in `export_results`, makes the servers answer
the same way for inputs on which they used to differ or on which the Python server ended
its session, and fixes three installer defects. Most of the other work since v1.0.1 is
checks and automation, listed at the end.

## Changes since v1.0.1

### Security

- **`doh_test` refuses private targets and does not follow redirects.** A URL that is, or
  resolves to, a loopback, private, link-local, CGNAT, IPv4-mapped or NAT64 address is
  refused with `url must not target a loopback, private or link-local address`, on both
  servers and with the same list of ranges (CWE-918). The address a request actually
  connects to is judged before anything is written, so a name that answers with a public
  address and then a private one (DNS rebinding) is refused too. A 3xx comes back as the
  result with an empty body instead of being followed, so an allowed endpoint cannot
  redirect the server at `localhost`, a LAN service or a cloud metadata address.
- **`export_results` defuses CSV formula injection** (CWE-1236). A text cell that starts
  with `=`, `+`, `-`, `@`, a tab or a carriage return gets a leading apostrophe, so a
  spreadsheet reads it as text instead of evaluating it.
- **`trace_route` passes `--` before the destination** on Linux and macOS, so a destination
  can never be read as an option by `traceroute` or `tracepath`. Hosts that start with `-`
  were already refused.

### Fixed

- **Both servers read stdin as UTF-8.** The Node server decoded each chunk on its own, so
  a character split across two pipe writes came back as two `�`. The Python server used
  the platform's codepage, so on Windows `é` became `Ã©`, and an invalid byte became a lone
  surrogate that was written back out where Node answers `�`.
- **A tool name such as `constructor`, `__proto__` or `toString` is `Unknown tool` on both
  servers.** Node used to answer with an internal `Cannot read properties of undefined`
  message.
- **One bad call no longer ends the Python session.** A malformed `doh_test` URL, a
  `traceroute` that exists but cannot execute, and any other handler failure are now
  answered (`-32602` for a failed handler, a tool result for the rest) instead of
  terminating the process mid-stream; a deeply nested line is a parse error, not a
  `RecursionError`.
- **`dns_check` agrees between the servers.** Both consult the hosts file (`localhost` and
  hosts aliases resolve on Node too), both convert a Unicode domain and report an invalid
  name as `domain is not a valid hostname`, and an IP literal is its own answer.
- **`doh_test` reports an incomplete body as a failed request on both servers**, for a
  short `Content-Length` body, a chunked body that ends early and a body cut by a TCP
  reset: `DoH response ended before its body was complete`. Python used to report a short
  body as `status: "ok"`.
- **Numbers in CSV exports match.** Python wrote `1230.0` where Node wrote `1230`; both now
  write the shortest round-tripping digits.
- **`initialize` negotiates the protocol version.** Both servers answer `2024-11-05`, the
  one version they speak, whatever the client asked for.

### Installers

- **`cloudflare-mcp start` keeps stdout for the server.** It printed a log line to stdout
  before launching the server, which an MCP client read as a malformed first message. It
  now logs to stderr.
- **The PowerShell installers write JSON without a byte order mark.** Windows PowerShell
  5.1 added one, and Node's `JSON.parse` and Python's `json` reject it.
- **The PowerShell installers pick a Python that runs.** They took the first `python.exe`
  on PATH, which on a stock Windows machine is often the Microsoft Store alias, so the
  written config could never start the server. They now run each candidate (`python.exe`,
  then `py.exe`) and skip one that is not Python 3.8 or newer.

### Checks and packaging

- The two servers are compared on every change: `Tools/check-conformance.py` sends the same
  requests to both and fails on any difference, `Tools/test_parity.py` does the same on a
  seeded corpus of odd and hostile inputs, and `Tools/test_session_survival.py` requires
  both to keep answering after a failed call, to read UTF-8 across chunk boundaries and to
  run a real `traceroute` or `tracepath` with `--`.
- Scheduled audits watch the repository's pins, ruleset, the health of `main` and the
  published release.
- `Tools/check-installers.py` and `.ps1` now reject a configuration written with a byte
  order mark. The Python check also runs `cli.js start` and rejects any stdout line that is
  not JSON-RPC.
- `Tools/check-archive.py --extract-to` refuses links, special files and paths outside the
  destination on a Python without `tarfile`'s `filter` argument.
- `SECURITY.md` documents `Tools/doh-tls-reset-key.pem` as a loopback test fixture.

The full list is in [CHANGELOG.md](../../CHANGELOG.md).

## Upgrade notes

- Re-run your installer (or `node installers/cli.js install`) to rewrite the client config
  with the current script path and `1.0.2`.
- `doh_test` now refuses an endpoint on a private, loopback or link-local address, and a
  redirect is returned as the result rather than followed. Point it at a public DoH
  endpoint, and read the status code of a 3xx result instead of expecting the final
  response.
- A CSV cell that begins with `=`, `+`, `-`, `@`, a tab or a carriage return now starts with
  an apostrophe. A program that parses exported CSV values must strip it; a spreadsheet
  shows the text as written.
- Nothing else needs migrating: there is no database, cache or state on disk, and no
  configuration key changed.

## Requirements

- **Node.js** 18+ **or** **Python** 3.8+ (either runtime is enough)
- **Windows** with PowerShell, **macOS**, or **Linux** with bash for the shell installers
- No third-party packages; nothing is published to npm or PyPI

## Known issues

1. `export_results` with `format: json` renders a float as `1.0` in Python and as `1` in
   Node; Node also parses request numbers as doubles, so an integer above 2^53 loses
   precision before any tool sees it. The CSV form matches on both servers.
2. Neither server caps incoming request-line size; `export_results` has no output cap.
3. DoH providers may rate limit (`403`/`429`); `doh_test` always sends `GET`.
4. `health_score` is a single TCP probe and reports a fixed 95 or 64 — it is not a
   composite score.
5. v1.0.0 was dated in the changelog but never tagged; its notes in
   [release/v1.0.0](../v1.0.0/release-notes.md) describe the original code and its known
   issues.

Tool details and failure modes: [docs/Modules.md](../../docs/Modules.md) and
[docs/TROUBLESHOOTING.md](../../docs/TROUBLESHOOTING.md).
