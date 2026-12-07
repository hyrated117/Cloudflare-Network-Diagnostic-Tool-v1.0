# Code-Scanning Alert Register

The repository's **Security → Code scanning** tab is the live list of alerts. This file
records what that list cannot show on its own: the commit or pull request that fixes each
alert, whether that fix has reached `main`, and how old the analysis behind the list is.

Readings here are dated. This one was taken on **2026-12-07**, with `main` at `cd8c2a3`
("Say the recorded start ends a schedule's absence, not only its wait (#229)").

## The reading

| Property | Value |
| --- | --- |
| Open alerts | 10 (`#4`–`#13`) |
| Tool | `AI Scan` (one analysis, `security-generic`) |
| Analysed commit | `47b5f93` — "Harden release workflow and update actions", 2026-11-20 |
| Ref | `refs/heads/main` |
| Created / last updated | 2026-11-22T08:29:02Z (both, on every alert) |
| Linked pull requests | none, on any of the ten |
| `fixed_at` | null, on every alert |

No analysis of `main` has been recorded since 2026-11-22. Every alert therefore still
carries `47b5f93`, including the four whose fixes landed afterwards — the list is a
reading of a tree from before those fixes.

## Register

`Where scanned` is the location in the alert's own instance, at `47b5f93`; the fix column
gives the commit that changes it.

| Alert | Rule | Severity | Where scanned | Last scan | Fix | State |
| --- | --- | --- | --- | --- | --- | --- |
| `#4` | CWE-918 SSRF | high | `server/index.js:79` | 2026-11-22 | PR #220 — `9d26bce` (blocked ranges, redirects refused) | In review |
| `#5` | CWE-1236 CSV formula | medium | `server/index.js:125` | 2026-11-22 | PR #215 — `0024ab1`, `f08817b` (formula guard on keys and string cells) | In review |
| `#6` | CWE-400 resource use | medium | `server/index.js:83` | 2026-11-22 | `a07c88c` (64 KiB cap while reading, both servers) | **Fixed on `main`**, alert stale |
| `#7` | CWE-400 resource use | medium | `server/index.py:77` | 2026-11-22 | PR #220 — `9d26bce` (`read_with_deadline`) | In review |
| `#8` | CWE-248 uncaught exception | medium | `server/index.py:83` | 2026-11-22 | PR #220 — `51ee76b` (parse depth capped at 100) | In review |
| `#9` | CWE-88 argument injection | low | `server/index.js:98` | 2026-11-22 | `75a17c1` (destination starting with `-` refused) | **Fixed on `main`**, alert stale |
| `#10` | CWE-88 argument injection | low | `server/index.py:96` | 2026-11-22 | `75a17c1` (destination starting with `-` refused) | **Fixed on `main`**, alert stale |
| `#11` | CWE-918 SSRF | medium | `server/index.py:77` | 2026-11-22 | PR #220 — `9d26bce` (blocked ranges, redirects refused) | In review |
| `#12` | CWE-1236 CSV formula | medium | `server/index.py:127` | 2026-11-22 | PR #215 — `0024ab1`, `f08817b` (formula guard on keys and string cells) | In review |
| `#13` | CWE-248 uncaught exception | medium | `server/index.py:77` | 2026-11-22 | `261a4f3` (`HTTPException` caught around the DoH request) | **Fixed on `main`**, alert stale |

## Already fixed on `main`

Four alerts describe code that no longer exists on `main`. Each fix is present in the
current tree, at the line cited:

- **`#6`** — `a07c88c` (2026-11-25) moved both readers to a 64 KiB cap:
  `server/index.js:15` (`MAX_DOH_BYTES`) with the loop that stops at it at line 159, and
  `server/index.py:24` with `read(MAX_DOH_BYTES + 1)` at lines 277 and 287.
- **`#9`** — `75a17c1` (2026-11-25) refuses a destination whose trimmed form starts with
  `-`: `server/index.js:174`.
- **`#10`** — the same commit, `server/index.py:307`.
- **`#13`** — `261a4f3` (2026-12-02) added `http.client.HTTPException` to the handler's
  `except`: `server/index.py:288`.

`a07c88c` and `75a17c1` reached `main` in `d813620` ("Merge the documentation and
server-parity stack into main", 2026-12-02). `261a4f3` is on `main` too, its commit
dated 2026-12-02. None of the three has a pull request recorded against it, so the
register names the commit rather than a number.

**Why they are still open:** a code-scanning alert closes when an analysis of `main` no
longer finds it (or when it is dismissed). Nothing about a merge moves the alert. The
last recorded analysis is the 2026-11-20 tree, so these four remain listed with a
`47b5f93` instance until a scan of `main` runs after the fixes.

## Open, with the fix in review

Six alerts describe behaviour still on `main`, fixed by the two stacked pull requests:

- **`#5`, `#12`** — PR [#215](https://github.com/hyrated117/Cloudflare-Network-Diagnostic-Tool-v1.0/pull/215)
  commits `0024ab1` and `f08817b`: string cells and field names beginning with `=`, `+`,
  `-`, `@`, tab or carriage return are apostrophe-prefixed; numbers are untouched.
- **`#4`, `#11`** — PR [#220](https://github.com/hyrated117/Cloudflare-Network-Diagnostic-Tool-v1.0/pull/220)
  commit `9d26bce`: `doh_test` refuses a host that is, or resolves to, a loopback,
  private or link-local range, and no longer follows redirects.
- **`#7`** — same commit: Python reads the body against one 5-second deadline instead of
  `urlopen`'s per-socket timeout.
- **`#8`** — PR #220 commit `51ee76b`: both servers measure bracket depth first and
  answer a body nested past 100 levels as `raw` text, so Python's `RecursionError` cannot
  end the session where Node answers.

Merge order matters: #215 is the base of #220, so merge #215 first and retarget #220 to
`main`; the other order drags the CSV diff into #220 or conflicts.

## The alert's depth figure

`#8` says 2000 nested arrays trigger `RecursionError`. On CPython 3.12 they do not — the
parse succeeds, and the exception starts near 20000 (V8 parses 100000). The conformance
case uses **20000**, the depth where the two servers actually disagreed: Python ended the
session while Node answered raw. The 100-level cap makes both answer the same `raw` text
well below either figure.

## Keeping this current

1. After a merge that changes any of the code above, re-read **Security → Code scanning**.
   If the instances still name `47b5f93`, no new analysis has run and this register has
   not moved.
2. Record the new reading date and the analysis commit at the top, then update `State`
   for each alert whose fix has landed. An alert GitHub now marks fixed can be deleted
   from the register's open list; a vanished instance with no fix means the finding moved
   and should be re-read, not dropped.
3. Treat the alert list and this file as a pair: the list carries the finding and its
   analysis commit, this file carries the fix and whether `main` has it. Neither is
   sufficient alone, which is why alert state is worth a dated reading rather than a
   merge-time assumption.

This register is hand-maintained; nothing checks its dates. The repository's scheduled
CodeQL workflow covers the `actions`, `javascript-typescript` and `python` query packs on
its own cadence, and those alerts are not the ones listed here: all ten come from the
`AI Scan` tool, which has produced one analysis.
