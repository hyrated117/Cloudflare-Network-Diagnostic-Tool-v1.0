# Cloudflare Network Diagnostic Tool v1.0

Network diagnostics over the Model Context Protocol (MCP). Two dependency-free
stdio servers — Node.js (`server/index.js`) and Python (`server/index.py`) — expose
the same five tools to any MCP client, with installers that place a server and a
ready-to-use client config in your home directory.

This repository contains the MCP servers, installers and documentation. It does
**not** contain a SwiftUI app, AppMaker generator or Cloudflare API integration —
those are tracked in [ROADMAP.md](./ROADMAP.md).

## Requirements

- Node.js 18+ **or** Python 3.8+ (either runtime is enough)
- An MCP-capable client, or `stdio` plus JSON-RPC

Neither server uses third-party packages, so no `npm install` or `pip install` is
involved.

Both minimums run in CI: the `Validate` job also runs on Node 18 and Python 3.8, so a
runtime that stops working at the floor fails before a release rather than after it.

## Installation

### macOS / Linux

```bash
# Python and/or Node, whichever is available (Python is preferred for the generated config)
bash installers/install-mcp-unified.sh

# or Python only
bash installers/install-mcp-server.sh
```

Everything lands under `~/.local/cloudflare-mcp/`:

```
server/python/index.py     # when Python was installed
server/node/index.js       # when Node was installed
config/mcp-server.json     # absolute paths for <runtime> <server script>
config/mcp-client.json     # same entry under servers.cloudflare-diagnostics
install.log                # written by install-mcp-unified.sh, the Python installer and the CLI
```

The single-runtime installers place the server at `server/index.py` or
`server/index.js` instead of the `python/` and `node/` subdirectories.

### Windows (PowerShell)

```powershell
.\installers\install-mcp-unified.ps1                        # Python and/or Node, default %APPDATA%\Cloudflare-MCP
.\installers\install-mcp-server.ps1                         # Python only
.\installers\install-mcp-unified.ps1 -InstallDir D:\tools\cloudflare-mcp
```

### Node CLI

```bash
node installers/cli.js install   # copies server/index.js and writes config/mcp-server.json
node installers/cli.js status    # checks the installation
node installers/cli.js start     # runs the installed server on stdio
```

## Usage

Point your MCP client at `config/mcp-server.json`, or copy the equivalent entry
into the client's own configuration:

```json
{
  "mcpServers": {
    "cloudflare-diagnostics": {
      "command": "/usr/bin/python3",
      "args": ["/home/you/.local/cloudflare-mcp/server/python/index.py"],
      "env": { "PYTHONUNBUFFERED": "1" }
    }
  }
}
```

Paths must be absolute — clients resolve relative paths against their own working
directory, not against the config file.

You can also run a server directly and speak JSON-RPC over stdin:

```bash
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"dns_check","arguments":{"domain":"example.com"}}}' \
  | node server/index.js
```

```json
{"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"{…}"}],
 "structuredContent":{"tool":"dns_check","domain":"example.com","status":"ok","addresses":["93.184.215.14"],"timestamp":"2026-11-24T23:10:02.578Z"},"isError":false}}
```

## Tools

| Tool | Purpose |
|---|---|
| `dns_check` | Resolve IPv4 and IPv6 addresses for a domain |
| `doh_test` | Send a request to a DNS-over-HTTPS endpoint |
| `trace_route` | Run the system `traceroute`, `tracepath` or `tracert` |
| `health_score` | TCP reachability probe to `1.1.1.1:443` |
| `export_results` | Format a result object as JSON or CSV |

Arguments, result fields, statuses and timeouts are documented in
[docs/Modules.md](./docs/Modules.md).

## Checks

```bash
node --check server/index.js
node --check installers/cli.js
python3 -m compileall -q server installers Tools
bash -n installers/*.sh Tools/*.sh
python3 server/smoke_test.py        # protocol smoke test, no network access
python3 Tools/check-conformance.py  # Python and Node answer identically
python3 Tools/test_parity.py        # ...and on 300 seeded random requests too
python3 Tools/check-version.py      # VERSION, the stamped sites and the changelog agree
python3 Tools/validate-json.py .    # JSON syntax
python3 -m pip install --quiet pyyaml==6.0.3   # needed by the checks below
python3 Tools/run-tests.py          # every check and self-test below, by discovery
python3 Tools/check-runtimes.py     # the anchored matrix covers the floor, macOS a leg
python3 Tools/test_check_runtimes.py           # that check's rules, both ways
python3 Tools/check-dependabot.py   # .github/dependabot.yml parses and is accepted
python3 Tools/test_check_dependabot.py         # that check's rules, both ways
python3 Tools/check-counts.py       # documented counts still match the code
python3 Tools/test_check_counts.py  # a wrong count fails, a matching one stays quiet
python3 Tools/check-workflows.py    # triggers, timeouts, pins, broken continuations, piped
                                    # status, concurrency, Copilot setup, macOS checks
                                    # piped status: gh, git, curl, npm, node, python,
                                    # python3, pip or a script run by path into any
                                    # second command (head, jq, wc, `if … | grep -q`)
                                    # needs pipefail — `shell: bash` counts, `bash {0}`
                                    # does not
python3 Tools/test_check_workflows.py          # each rule, the break and the sound case
python3 Tools/test_check_pins.py               # the pin audit's rules, offline
python3 Tools/test_check_actionlint_image.py   # the image check's rules, offline
python3 Tools/test_windows_trace_route.py      # the Windows tracert branch, forced
python3 Tools/test_injection.py                # no flag or shell injection via trace/dns
python3 Tools/test_session_survival.py         # a failed tools/call leaves the session serving
python3 Tools/test_check_version.py            # every failure the checker promises
python3 Tools/test_stamp_version.py            # a bump writes all sites or none
python3 Tools/test_check_archive.py            # the release gate's rules, on built packs
python3 Tools/check-links.py        # no broken relative links in the docs
python3 Tools/check-installers.py   # shell, Python and CLI installers write launchable configs
```

The `Validate` job runs these on Linux in this order, and a `core-checks` job runs the
six checks that need no Linux tooling — syntax checks, smoke test, conformance,
differential test, injection test and session survival — from the one copy in
`.github/workflows/core-checks.yml`, once per matrix leg so the Node 18 / Python 3.8 floor
runs them too. A `package` job then builds the release archive and installs from the
extracted copy, `lint` runs actionlint and the pinned shellcheck over the workflows and
shell scripts, a Windows job parses the PowerShell installers, runs a real `trace_route`
through `tracert`, and installs from the archive the Linux job built. The same six checks
run daily on `macos-latest` through `.github/workflows/macos.yml`, outside the release
gate, so a macOS runner GitHub cannot place never holds a tag's release open; a `libressl`
job in that workflow checks that macOS's system LibreSSL (`/usr/bin/openssl`) accepts the
encrypted archive's key-derivation flags and derives the OpenSSL 3 key from a fixed test
vector, and a `trace` job runs a real `trace_route` through the `traceroute` macOS ships,
which the shared comparison stubs.
`Tools/check-pins.py`
re-runs the pin audit against the GitHub API and Docker Hub, which is why it needs
network access and only its self-test is part of CI; `.github/workflows/pin-audit.yml`
runs the audit itself daily and on demand, with the job's own `GITHUB_TOKEN` so the
lookups are not capped by the unauthenticated quota. A failed run opens an issue carrying
the pins it could not confirm, and refreshes the open one instead of filing another, so a
red scheduled row is not the only sign — including when the job fails before the audit
itself runs, where the issue points at the run log instead of a pin; a passing run closes
it again. A pull request that changes a workflow runs the same audit through
`.github/workflows/pin-review.yml` with its own read-only token, so a pin is judged at
review instead of at the next scheduled run — and that job's check, `Audit the pins a pull
request changes`, is required on `main`, so it reports on every pull request (the filter
for `.github/workflows/**` sits in the job, since a path-filtered workflow creates no run
at all and a required check that never appears stays pending) and a pin change cannot
merge unaudited. The seven checks `ci.yml` reports are required on `main` too — the two
`Validate` legs, both `Core checks` composites, and `Validate release package`, `Validate
Windows installers` and `Lint workflows and shell` — and `Tools/check-workflows.py`
recomputes their names from the jobs, the matrix legs and `core-checks.yml`'s job: the two
`Core checks` ones are `Core checks (…) / Core checks (…)`, built from both files, so a
rename cannot leave a pull request waiting on a check nothing reports. `Tools/check-actionlint-image.py`
does the same for the `lint` job's image: it pulls the pinned digest, checks every layer,
extracts the actionlint and shellcheck binaries and runs them, so the lint step is
reproduced without a Docker daemon. `Tools/test_windows_trace_route.py` forces the
Windows `tracert` branch on Linux with a shim, so the command shape and the three
outcomes are checked on every pull request rather than only in the Windows job.
`Tools/test_injection.py` puts a logging fake `traceroute` first on `PATH` and stubs the
resolver in both runtimes, then sends flag-shaped and shell-shaped destinations and
domains: a value must be refused or arrive as one literal argument, and a marker file
aimed at by every payload must never appear. `Tools/test_session_survival.py` sends a
DoH URL `http.client` refuses to put on the wire, a NUL byte and a control character in a
domain, a lone surrogate destination, wrong-typed arguments and a deeply nested line, with
a `traceroute` shim first on `PATH`, then requires `ping`, `tools/list` and a real export
to be answered, a clean exit and an empty stderr from both servers, and checks that the
two servers report the same status for every failed call — a call that reaches a handler
must answer a tool result, and a handler raising something other than
`TypeError`/`ValueError` must be answered with `-32602` instead of ending the run.
`Tools/test_parity.py` widens the hand-written conformance cases into a seeded random
corpus of odd arguments, malformed lines and hostile values, and fails on any response
that differs between the two servers — including the success and error results of DNS and
DoH, which it reaches through a stubbed resolver and a loopback DoH fixture.

## Documentation

- [docs/README.md](./docs/README.md) — documentation index
- [docs/Architecture.md](./docs/Architecture.md) — components, protocol, configuration
- [docs/Modules.md](./docs/Modules.md) — the five tools
- [docs/Export.md](./docs/Export.md) — `export_results` formats
- [docs/TROUBLESHOOTING.md](./docs/TROUBLESHOOTING.md) — common issues and error codes
- [SECURITY.md](./SECURITY.md) · [CONTRIBUTING.md](./CONTRIBUTING.md) · [ROADMAP.md](./ROADMAP.md)

## License

See [LICENSE](./LICENSE) — personal, non-commercial use.
