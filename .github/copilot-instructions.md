# Copilot Instructions

## Repository scope

- This repository contains two dependency-free MCP stdio servers, the installers that
  deploy them, a Node CLI, the validation tools and the documentation.
- There is **no** Swift, SwiftUI, AppMaker or Cloudflare API code. Do not add
  guidance, examples or TODOs for components that are not here.
- Keep changes minimal and focused; prefer a small fix over a broad refactor.
- Follow the conventions already used in each component.

## MCP protocol

- `server/index.js` and `server/index.py` speak JSON-RPC 2.0, one message per line,
  over stdio, and both speak protocol version `2024-11-05`: `initialize` echoes it when
  asked for and answers `2024-11-05` for any other requested version.
- Protocol frames go to stdout and nothing else: never write logs, diagnostics or
  warnings there. The servers make no logging calls, so stderr stays empty except
  for a fatal startup error.
- Preserve error behaviour: `-32700` parse error, `-32600` invalid request,
  `-32601` method not found, `-32602` invalid params. Notifications receive no reply.
- Keep the result shape: `content[0].text` (the result as a JSON string),
  `structuredContent`, and `isError` when `status == "error"`.
- Tool names, input schemas and status values are part of the interface — keep them
  backward compatible.

## Network diagnostics

- Validate arguments before touching the network: types, required keys, no whitespace
  in destinations, no credentials in URLs, `format` limited to `json`/`csv`. A DoH URL
  with a raw control character, or a port that is not a number or is above 65535, is
  `-32602` on both servers: refuse it rather than stripping, encoding or dialling it.
- Every network or process operation needs a timeout (DoH 5 s, trace 20 s, TCP probe
  3 s today) and must return a status instead of raising.
- Handle DNS failure, refused connections, offline hosts and missing utilities without
  crashing; `trace_route` returns `"unavailable"` when the platform's tracer is
  missing: `traceroute` or `tracepath` on Linux/macOS, `tracert` on Windows. Windows
  ships `tracert`, so `unavailable` there means it is not on `PATH`.
- A `trace_route` that ran to completion returns `returnCode` and `output` on both
  servers, including a non-zero exit (`status: "error"` with the captured output); only
  a utility that could not run gives `error` instead. Keep that field set identical, and
  use `spawnSync` rather than `execFileSync` so a non-zero exit is an outcome.

## Node and Python parity

- Both servers implement the same five tools; keep argument handling, result fields and
  statuses aligned.
- Both servers reject unknown tools, missing required arguments and unexpected
  arguments with `-32602`; keep it that way on both sides.
- Every tool result carries a `timestamp` in the same shape on both servers:
  `YYYY-MM-DDTHH:MM:SS.mmmZ` (UTC, milliseconds). `Tools/check-conformance.py` and
  `Tools/test_parity.py` assert that shape instead of ignoring the field, so any other
  format fails the comparison.
- Both servers cap DoH bodies at 64 KiB and return a tool-level `status: "error"` for a
  larger body (both keep only the first 4096 characters of a non-JSON body within the cap).
  Both also cap the depth they will parse at 100 and answer a deeper body as that same `raw`
  text, so one body cannot be parsed on one server and end the other's session; keep the two
  caps equal. Both servers echo the `doh_test` `url` exactly as supplied — do not normalise
  it, which is what `new URL(...).toString()` did — so the parity diff compares the echo with
  the string that was sent. Both servers de-duplicate and sort `dns_check` addresses; keep
  the order identical, because the parity diff checks every list against a sorted copy of
  itself rather than only against the other server.
- `dns_check` lowercases and NFC-normalises a Unicode domain, then converts it with each
  runtime's IDNA (Python: IDNA2003, Node: UTS#46) and reports the resolved ASCII name.
  Keep the shared steps identical; `faß.test` and `ς.test` still encode differently by
  standard, and `Tools/test_parity.py`'s `IDN_DIVERGENT` pins both answers. Only a name
  that needed conversion is label-checked: one that is not a valid hostname is refused
  with `domain is not a valid hostname` on both servers. Plain ASCII input still goes to
  the resolver, but a malformed ASCII name the resolver rejects gets that same shared
  message instead of CPython's `UnicodeError` or c-ares's `EBADNAME`.
- A name that produced no addresses reports the shared `domain does not resolve` on both
  servers, never the resolver's own wording, which differs by runtime and platform. Both
  call the system resolver, so the hosts file is consulted before DNS: Node uses
  `dns.promises.lookup` with `all`, not `resolve4`/`resolve6`, which only query DNS and so
  could not answer `localhost` or a hosts-file alias. A literal IPv4/IPv6 address is its
  own answer on both, in canonical form for IPv6 (`2001:db8::1` for `2001:DB8::1`).
- `ci.yml` runs `validate` on Linux, `core-checks`, `package`, `lint` and `windows`. The
  six checks `core-checks` runs come from `.github/workflows/core-checks.yml`, the one
  copy the daily `.github/workflows/macos.yml` calls too; macOS is not part of the
  release gate, so a starved macOS runner cannot hold a tag open.
- Use the standard library only. Do not add dependencies to either server.

## Installers

- Install into user-scoped directories only (`~/.local/cloudflare-mcp`,
  `%APPDATA%\Cloudflare-MCP`), never with elevated privileges.
- Write `command`/`args` as absolute paths — clients resolve relative paths against
  their own working directory. Regenerate, do not hand-edit, configs when moving an
  install.
- The Node server is dependency-free: write a `{"type": "module"}` manifest beside
  `index.js` instead of running `npm install`.
- Update the shell and PowerShell installers together and keep
  `Tools/check-installers.py` / `Tools/check-installers.ps1` passing.

## Documentation

- Document only what exists. Planned work belongs in `ROADMAP.md`,
  `docs/ROADMAP.md`, or an explicitly labelled "Planned (not implemented)" section.
- Run `python3 Tools/run-tests.py` after editing Markdown. It fails on a broken relative
  link and on an unsupported scheme such as `ca://`, and it also fails when
  `docs/Workers-Builds.md` no longer matches the record beside it in
  `docs/Workers-Builds.artifact.md` or when that record does not match the digest pinned
  in `docs/Workers-Builds.state`. A docs-only edit there is not enough on its own: the
  same text goes into the record and the revision, digest and date are re-pinned with it,
  or both required `Validate` jobs go red.
- Keep paths, timeouts, command lines and example output accurate — quote real output
  rather than inventing it.
- Keep `README.md`, `CONTRIBUTING.md`, both roadmaps and the `docs/` pages consistent
  with any behaviour change.

## Testing and verification

Run `python3 Tools/run-tests.py` for the suite. It discovers every `Tools/test_*.py`
and `Tools/check-*.py` from the directory listing and runs each in its own process, so
a check that lands tomorrow is run without an edit here: do not add its name to this
file. A file it cannot run is named in its `NOT_HERE` table with what it needs instead,
and `Tools/check-workflows.py` holds both that table and this section to the tree.

What the suite does not cover is the syntax, the JSON file and the one package:

```bash
node --check server/index.js
node --check installers/cli.js
python3 -m compileall -q server installers Tools
bash -n installers/*.sh Tools/*.sh
python3 server/smoke_test.py                   # protocol smoke test, no network access
python3 Tools/validate-json.py .               # JSON syntax
python3 -m pip install --quiet pyyaml==6.0.3   # check-runtimes, check-dependabot, check-workflows
python3 Tools/run-tests.py
```

`node --check` validates one file at a time, so list each file on its own line.

The release archive is built, checked and installed from here, because each of these
takes an argument the runner has no path for:

```bash
Tools/build-package.sh v0.0.0-ci
python3 Tools/check-archive.py dist/v0.0.0-ci/mcp-installer-pack.tar.gz --extract-to dist/pack
python3 Tools/check-installers.py --installers-root dist/pack
./Tools/check-installers.ps1 -InstallersRoot dist/pack   # Windows installers
```

They build the archive with the same script `release.yml` runs, check its contents,
then install from the extracted copy and handshake with the packaged server. The
archive's file list lives only in `Tools/check-archive.py`; do not duplicate it in a
workflow.

- For PowerShell or Windows installer changes, also run
  `Tools/check-installers.ps1` in PowerShell; if no PowerShell host is available,
  say so instead of assuming it passed.
- Report any check you could not run and why (for example, no network access).

## Pull requests

- Include a concise summary, the reason for the change and the checks performed.
- Call out protocol changes, installer path changes and platform-specific behaviour.
- Keep unrelated formatting or cleanup out of the same change.
