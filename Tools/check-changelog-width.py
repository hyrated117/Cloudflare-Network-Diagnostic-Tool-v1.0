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
    python3 Tools/check-changelog-width.py --fix

The second form writes the wrap instead of asking for it: each reported line is split
between two atoms, so the words, the code spans and the links come out unchanged, and an
entry already inside the limit is never touched, so nothing is joined. An entry holding one
run past the limit stays as it is and is still a finding, since splitting it would add
breaks and still leave that run over.

Stdlib only, and nothing here reads anything but the changelog in this checkout.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prose_width  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CHANGELOG = ROOT / "CHANGELOG.md"
NAME = "CHANGELOG.md"


def check(text):
    """The findings for one changelog's text, one line each, ready to print."""
    return prose_width.check(text, NAME)


def wrap(text):
    """One changelog's text with every reported line split, and how many were split."""
    return prose_width.wrap_text(text)


def main(path=CHANGELOG, rewrite=False):
    """Print every line past the limit; 1 if there is one, 0 when the file is wrapped."""
    if rewrite:
        text, wrapped = wrap(path.read_text(encoding="utf-8"))
        if wrapped:
            path.write_text(text, encoding="utf-8")
            print(f"{NAME}: wrapped {wrapped} line(s)")
    findings = check(path.read_text(encoding="utf-8"))
    for finding in findings:
        print(finding)
    if findings:
        print(
            f"{len(findings)} line(s) past {prose_width.LIMIT} columns: wrap the prose, "
            "keeping every word, rather than shortening it"
        )
        return 1
    print(f"ok {NAME}: no prose line past {prose_width.LIMIT} columns")
    return 0


if __name__ == "__main__":
    unknown = [argument for argument in sys.argv[1:] if argument != "--fix"]
    if unknown:
        print(f"usage: python3 Tools/check-changelog-width.py [--fix], not {unknown[0]!r}")
        sys.exit(2)
    sys.exit(main(rewrite="--fix" in sys.argv[1:]))
