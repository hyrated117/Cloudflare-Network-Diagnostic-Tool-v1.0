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

`wrap()` is the other half of that reading. It splits one over-long line between two atoms
and never inside one, so the pieces are the same words, code spans and links in the same
order — `same_atoms()` checks that, and `wrap_text()` applies it to a whole text with the
same exemptions the check made. A wrap only adds breaks: a line already inside the limit is
never touched, so two short lines are never joined into one.

Stdlib only, and nothing here reads or writes a file.
"""

import re

# The widest a prose line may be.
LIMIT = 93
FENCE = re.compile(r"^\s*(```|~~~)")
TABLE = re.compile(r"^\s*\|")
HEADING = re.compile(r"^ {0,3}#{1,6}\s")
# The quote markers at the start of a line, which a continuation of it repeats.
QUOTE = re.compile(r"^(?: {0,3}> ?)+")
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


def fixable(line):
    """Whether wrapping this line could bring it under the limit at all.

    A line whose longest unbreakable run does not fit beside its own text column cannot be
    wrapped to the limit: the run is what is too long, not the line.
    """
    longest = max((len(run) for run in atoms(line.strip())), default=0)
    return text_column(line) + longest <= LIMIT


def continuation(line):
    """The prefix a wrapped continuation of `line` starts with.

    A list item's continuation is indented past its marker so it stays in the item, and a
    quoted paragraph's repeats the quote, since a line without the marker has left it.
    """
    quoted = QUOTE.match(line)
    quote = quoted.group() if quoted else ""
    return quote + " " * max(0, text_column(line) - len(quote))


def wrap(line):
    """The lines `line` becomes when it is split between its atoms.

    Only a line past the limit is split, and only where one atom ends and the next begins,
    so the words, the code spans and the links come out as the same ones in the same
    order, and `same_atoms()` is what says so. A line already inside the limit comes back
    as it is, and so does one no wrap could bring under it: splitting that one would add
    breaks and leave the long run past the limit anyway. Nothing is joined — the pieces
    are this line's own, never this line and its neighbour's last.
    """
    text = line.rstrip()
    if len(text) <= LIMIT or not fixable(line):
        return [line]
    start = text_column(line)
    words = atoms(text[start:])
    if not words:
        return [line]
    prefix, indent = line[:start], continuation(line)

    def extend(head, word):
        return head + ("" if not head or head.endswith(" ") else " ") + word

    pieces, current = [], prefix
    for word in words:
        grown = extend(current, word)
        if len(grown) <= LIMIT:
            current = grown
            continue
        if current.strip():
            pieces.append(current)
        current = extend(indent, word)
    if current.strip():
        pieces.append(current)
    if len(pieces) < 2:
        return [line]
    pieces[-1] += line[len(text) :]
    return pieces


def same_atoms(before, after):
    """Whether `after` says exactly what `before` said: its atoms, in its order.

    A wrap's claim is that it changed the shape of a sentence and not what the sentence
    says, so the comparison is between the atoms past each line's own marker: a list
    item's continuation is indented and a quote's repeats the quote, and neither is a word.
    """
    rest = [atom for line in after for atom in atoms(line[text_column(line) :])]
    return rest == atoms(before[text_column(before) :])


def wrap_text(text, **flags):
    """`text` with every line a check reports split between its atoms, and how many were.

    The flags are `long_lines`', so a text is rewritten by exactly the rule that reported
    it: a table row, a heading and a line no wrap can fix stay where they are and stay
    reported. Every other line is copied through byte for byte, so nothing is joined and
    a line inside the limit cannot move.
    """
    reported = {number for number, _ in long_lines(text, **flags)}
    pieces, wrapped = [], 0
    for number, raw in enumerate(text.splitlines(keepends=True), 1):
        body = raw.rstrip("\r\n")
        ending = raw[len(body) :]
        if number in reported:
            split = wrap(body)
            if len(split) > 1:
                pieces.append((ending or "\n").join(split) + ending)
                wrapped += 1
                continue
        pieces.append(raw)
    return "".join(pieces), wrapped


def long_lines(text, tables=False, headings=False, unbreakable=False):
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
        if inside or len(line) <= LIMIT:
            continue
        if tables and TABLE.match(line):
            continue
        if headings and HEADING.match(line):
            continue
        if unbreakable and not fixable(line):
            continue
        yield number, len(line)


def check(text, name, tables=False, headings=False, unbreakable=False):
    """The findings for one file's text, one line each, ready to print."""
    return [
        f"{name}:{number}: {columns} columns, "
        f"{columns - LIMIT} past the {LIMIT}-column limit"
        for number, columns in long_lines(
            text, tables=tables, headings=headings, unbreakable=unbreakable
        )
    ]
