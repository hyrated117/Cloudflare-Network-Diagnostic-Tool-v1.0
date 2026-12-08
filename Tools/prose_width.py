#!/usr/bin/env python3
"""The width rule this repository's Markdown prose is held to, in one place.

A prose line is wrapped to 93 columns. The number is `CHANGELOG.md`'s own — its entries had
been wrapped to it by hand before any check existed — so it is the files' convention rather
than a new preference. A line that runs on makes a reader scroll sideways in a terminal, in
a diff and in a review, and every one of these files was wrapped by hand, which is how lines
came to drift past the limit unnoticed.

Three kinds of line cannot be wrapped, so a caller may count them out:

* fenced code, always. A quoted command or a JSON result is not prose, and re-wrapping it
  would change what it quotes.
* a table row. A row's columns are its format, and a break inside one ends the table.
* a heading. A heading is one line by construction, so its length is a wording problem
  rather than a wrapping one.

A line can also hold one unbreakable run longer than the limit: a URL, a `[text](url)` link
or a code span with no space in it. No wrapping brings that under the limit — the fix is to
move the link out of the sentence, not to break it — so a caller that opts in is not failed
for such a line, and the line is reported nowhere else.

`atoms()` is what the exemption rests on. It splits a line into the runs a wrap may not
break, so the check and any wrap that fixes the file agree on which lines are fixable and
which cannot be.

Stdlib only, and nothing here reads or writes a file.
"""

import re

# The widest a prose line may be.
LIMIT = 93
FENCE = re.compile(r"^\s*(```|~~~)")
TABLE = re.compile(r"^\s*\|")
HEADING = re.compile(r"^ {0,3}#{1,6}\s")
# A run a wrap may not break: a code span, an inline link or image, or an autolink. The
# patterns are deliberately simple — a link whose text holds a `]` is split as words, which
# is what the author wrote anyway, and a URL with an unbalanced `)` is quoted in a fence.
PROTECTED = re.compile(r"`[^`]*`|!?\[[^\]]*\]\([^)]*\)|<[^ <>]+>")


def atoms(line):
    """The runs of one line that a wrap may not break, in order.

    Words are split at a space; a code span, a link and an autolink each come back whole,
    spaces and all, with whatever punctuation touches them kept attached — a wrap that put a
    space before a full stop would be editing the sentence rather than its shape. Nothing is
    dropped or reordered, so the atoms joined by one space are the line.
    """
    spans = [(match.start(), match.end()) for match in PROTECTED.finditer(line)]
    runs, start = [], 0
    for index, character in enumerate(line):
        if character != " " or any(begin <= index < end for begin, end in spans):
            continue
        if start < index:
            runs.append(line[start:index])
        start = index + 1
    if start < len(line):
        runs.append(line[start:])
    return runs


def text_column(line):
    """The column the prose starts at, so a wrapped line continues underneath it.

    A blank line, a paragraph's first line and a quoted paragraph all report where their
    own text begins, which is also where its continuation belongs: nothing after a list
    marker, indented past it, or inside the quote.
    """
    marker = re.match(r"^(\s*)(?:>\s*)?(?:(?:[-*+]|\d{1,3}[.)])\s+)?", line)
    column = marker.end()
    checkbox = re.match(r"^\[[ xX]\]\s+", line[column:])
    if checkbox:
        column += checkbox.end()
    return column


def fixable(line, limit=LIMIT):
    """Whether wrapping this line could bring it under the limit at all.

    A line whose longest unbreakable run does not fit beside its own text column cannot be
    wrapped to the limit: the run is what is too long, not the line.
    """
    longest = max((len(run) for run in atoms(line.strip())), default=0)
    return text_column(line) + longest <= limit


def long_lines(text, limit=LIMIT, tables=False, headings=False, unbreakable=False):
    """Yield `(line number, columns)` for every line past the limit.

    Fenced code is always skipped. A table row is skipped when `tables` is set and a heading
    when `headings` is, and a line that no wrap could bring under the limit is skipped when
    `unbreakable` is.
    """
    inside = False
    for number, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            inside = not inside
            continue
        if inside or len(line) <= limit:
            continue
        if tables and TABLE.match(line):
            continue
        if headings and HEADING.match(line):
            continue
        if unbreakable and not fixable(line, limit):
            continue
        yield number, len(line)


def check(text, name, limit=LIMIT, tables=False, headings=False, unbreakable=False):
    """The findings for one file's text, one line each, ready to print."""
    return [
        f"{name}:{number}: {columns} columns, "
        f"{columns - limit} past the {limit}-column limit"
        for number, columns in long_lines(
            text, limit, tables=tables, headings=headings, unbreakable=unbreakable
        )
    ]
