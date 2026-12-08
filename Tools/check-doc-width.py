#!/usr/bin/env python3
"""Fail when a prose line of this repository's Markdown runs past 93 columns.

Every Markdown file the repository's authors write is covered. `SOURCES` names each place
they write one — the notes at the root, `.github/` with its issue and pull-request
templates, `docs/`, each release's notes under `release/<version>/`, and the wheel note
beside `Tools/wheels/` — rather than scanning the tree, so a place added later is a line
there and the generated trees a checkout holds (`node_modules`, a virtualenv) are never
read. `CHANGELOG.md` has its own check in `Tools/check-changelog-width.py`, written before
this one, so it is left to that rather than measured twice.

What is not prose is counted out, and `Tools/prose_width.py` says why for each: fenced code,
table rows and headings. A run longer than the limit — a URL, a `[text](url)` link — is not
failed either, since no wrap can bring it under the limit; the exemption is the run's and
not the line's, so the prose beside it is still measured and wrapped. A table row is counted
out of the failure and reported instead: `main` prints how many rows are past the limit,
because a row is its table's format and a break inside one ends it.

Two files are out of scope rather than out of compliance. `docs/Workers-Builds.md` and
`docs/Workers-Builds.artifact.md` are one text in two places: the artifact's own words and
the copy a reader finds in the tree, compared line by line by
`Tools/check-runbook-copies.py` and pinned by the digest in `docs/Workers-Builds.state`.
Re-wrapping either copy would either break that comparison or rewrite a document this
repository does not own, so the rule stops at the note's edge and the doc keeps the app's
wrapping.

    python3 Tools/check-doc-width.py
    python3 Tools/check-doc-width.py --fix

The second form writes the wrap instead of asking for it: each reported line is split
between two atoms, so the words, the code spans and the links come out unchanged, and a
line already inside the limit is never touched, so nothing is joined. It prints the lines
it split and re-checks the tree, so what it cannot fix — a line holding one run longer
than the limit — is still a finding and still an exit 1.

Stdlib only, and nothing here leaves this checkout.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prose_width  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
# Where this repository's authors write Markdown. Each place is named, so one added later is
# a line here rather than a directory nothing scans, and a generated tree inside the
# checkout is never measured because no pattern reaches into one.
SOURCES = (
    "*.md",
    ".github/*.md",
    ".github/ISSUE_TEMPLATE/*.md",
    "Tools/wheels/*.md",
    "docs/*.md",
    "release/*/*.md",
)
# Measured by Tools/check-changelog-width.py instead, so one file has one owner.
CHANGELOG = "CHANGELOG.md"
# The runbook and the record beside it: one text, pinned by digest, outside this tree's
# wrapping. See the docstring.
PINNED = ("docs/Workers-Builds.md", "docs/Workers-Builds.artifact.md")
# The exemptions a reference document gets, which `--fix` wraps by too, so the line the
# check reports is the line it splits.
EXEMPTIONS = {"tables": True, "headings": True, "unbreakable": True}


def documents(root=ROOT):
    """The Markdown files this rule covers, as paths relative to the root, sorted."""
    found = set()
    for pattern in SOURCES:
        for path in root.glob(pattern):
            if path.is_file():
                found.add(path.relative_to(root).as_posix())
    return sorted(found - {CHANGELOG, *PINNED})


def check(root=ROOT):
    """Every finding across the covered files, one line each, ready to print."""
    findings = []
    for name in documents(root):
        text = (root / name).read_text(encoding="utf-8")
        findings.extend(prose_width.check(text, name, **EXEMPTIONS))
    return findings


def table_rows(root=ROOT):
    """Every table row past the limit, as `(name, line, columns)`, in file order.

    A row cannot be wrapped — a break inside one ends the table — so this is counted and
    printed rather than failed, and `main` keeps it out of its exit status.
    """
    rows = []
    for name in documents(root):
        text = (root / name).read_text(encoding="utf-8")
        rows.extend(
            (name, number, columns)
            for number, columns in prose_width.long_table_rows(text)
        )
    return rows


def fix(root=ROOT):
    """Split every reported line in place; the count of lines that were wrapped."""
    wrapped = 0
    for name in documents(root):
        path = root / name
        text = path.read_text(encoding="utf-8")
        rewritten, count = prose_width.wrap_text(text, **EXEMPTIONS)
        if count:
            path.write_text(rewritten, encoding="utf-8")
            print(f"{name}: wrapped {count} line(s)")
            wrapped += count
    return wrapped


def main(root=ROOT, rewrite=False):
    """Print every line past the limit; 1 if there is one, 0 when the files are wrapped."""
    if rewrite:
        fix(root)
    findings = check(root)
    for finding in findings:
        print(finding)
    if findings:
        print(
            f"{len(findings)} line(s) past {prose_width.LIMIT} columns: wrap the prose, "
            "keeping every word, rather than shortening it"
        )
    else:
        print(
            f"ok {len(documents(root))} Markdown files: no prose line past "
            f"{prose_width.LIMIT} columns"
        )
    rows = table_rows(root)
    print(
        f"note: {len(rows)} table row(s) past {prose_width.LIMIT} columns, counted out of "
        "the failure: a row is its table's format, so a break inside one ends it"
    )
    return 1 if findings else 0


if __name__ == "__main__":
    unknown = [argument for argument in sys.argv[1:] if argument != "--fix"]
    if unknown:
        print(f"usage: python3 Tools/check-doc-width.py [--fix], not {unknown[0]!r}")
        sys.exit(2)
    sys.exit(main(rewrite="--fix" in sys.argv[1:]))
