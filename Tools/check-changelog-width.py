#!/usr/bin/env python3
"""Fail when a line of CHANGELOG.md runs past 93 columns.

The changelog is prose: it is read in a diff, in a terminal and in a rendered page, and a
line that runs on forces a reader to scroll sideways to finish a sentence. Entries had been
wrapped by hand, which is how thirty of them came to be past the limit unnoticed, so the
limit is written down here and held by a check instead.

Fenced code blocks are counted out — a quoted command or a JSON result is not prose, and
wrapping it would change what it quotes. Every other line, a table row included, is measured
as characters, so an entry that gains a table has to keep its width too.

    python3 Tools/check-changelog-width.py

Stdlib only, and nothing here reads anything but the changelog in this checkout.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHANGELOG = ROOT / "CHANGELOG.md"
# The widest a prose line may be. Every line of CHANGELOG.md was wrapped to this by hand
# before the check existed, so the number is the file's own, not a new preference.
LIMIT = 93
FENCE = re.compile(r"^\s*(```|~~~)")


def long_lines(text, limit=LIMIT):
    """Every (line number, columns) past the limit, with fenced code blocks left out."""
    inside = False
    for number, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            inside = not inside
            continue
        if not inside and len(line) > limit:
            yield number, len(line)


def check(text, limit=LIMIT):
    """The findings for one changelog's text, one line each, ready to print."""
    return [
        f"CHANGELOG.md:{number}: {columns} columns, "
        f"{columns - limit} past the {limit}-column limit"
        for number, columns in long_lines(text, limit)
    ]


def main(path=CHANGELOG):
    """Print every line past the limit; 1 if there is one, 0 when the file is wrapped."""
    findings = check(path.read_text(encoding="utf-8"))
    for finding in findings:
        print(finding)
    if findings:
        print(
            f"{len(findings)} line(s) past {LIMIT} columns: wrap the prose, keeping every "
            "word, rather than shortening it"
        )
        return 1
    print(f"ok CHANGELOG.md: no prose line past {LIMIT} columns")
    return 0


if __name__ == "__main__":
    sys.exit(main())
