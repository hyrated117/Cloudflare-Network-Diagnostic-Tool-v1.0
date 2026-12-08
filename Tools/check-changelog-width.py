#!/usr/bin/env python3
"""Fail when a line of CHANGELOG.md runs past 93 columns.

The changelog is prose: it is read in a diff, in a terminal and in a rendered page, and a
line that runs on forces a reader to scroll sideways to finish a sentence. Entries had been
wrapped by hand, which is how thirty of them came to be past the limit unnoticed, so the
limit is written down and held by a check instead.

Fenced code blocks are counted out — a quoted command or a JSON result is not prose, and
wrapping it would change what it quotes. Every other line, a table row and a heading
included, is measured as characters, so an entry that gains a table has to keep its width
too. `Tools/prose_width.py` holds the rules; this file names the one it applies, and
`Tools/check-doc-width.py` holds the rest of the tree's Markdown to the same limit with the
table, heading and link exemptions a reference document needs.

    python3 Tools/check-changelog-width.py

Stdlib only, and nothing here reads anything but the changelog in this checkout.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prose_width  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CHANGELOG = ROOT / "CHANGELOG.md"
# The widest a prose line may be. Every line of CHANGELOG.md was wrapped to this by hand
# before the check existed, so the number is the file's own, not a new preference.
LIMIT = prose_width.LIMIT
NAME = "CHANGELOG.md"


def long_lines(text, limit=LIMIT):
    """Every (line number, columns) past the limit, with fenced code blocks left out."""
    return prose_width.long_lines(text, limit)


def check(text, limit=LIMIT):
    """The findings for one changelog's text, one line each, ready to print."""
    return prose_width.check(text, NAME, limit)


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
    print(f"ok {NAME}: no prose line past {LIMIT} columns")
    return 0


if __name__ == "__main__":
    sys.exit(main())
