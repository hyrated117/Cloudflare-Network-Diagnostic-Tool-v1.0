#!/usr/bin/env python3
"""Count the prose lines of this tree's Python tools that run past 93 columns.

The Markdown checks hold this repository's notes to 93 columns, and a tool's docstring and
its comments are the same kind of reading: a sentence a maintainer reads in a diff, in a
terminal and in a review. A tool had no such check, so the number below is the first
measurement of this tree rather than a rule already kept by hand.

What is measured is a line of prose, not a line of code. A line inside a module's, a class's
or a function's docstring is prose, and so is a line whose first character other than its
indentation is `#`. A code line is not counted, even a long one: its length is its shape,
not a sentence's, and a table of literals cannot be wrapped. A trailing comment after code
is not counted either — the line is code that carries a note — so the count moves by
wrapping a sentence, never by shortening a name.

A finding is a count, not a failure: `main` prints every line past the limit, how many each
file holds and the total, and exits 0. The tree is not wrapped yet, so a check that failed
would turn every run red on the day it landed and block the work that answers it. This is
the census the width of the tools is decided from, in the way the Markdown check counts the
table rows it cannot wrap; when the tree is wrapped, the return is the one line that turns
the census into a gate.

    python3 Tools/check-python-width.py

Stdlib only, and nothing here writes a file.
"""

import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prose_width  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
# Where this repository's own Python prose is written. Named places rather than a walk, so a
# generated tree inside the checkout — a virtualenv, a build directory — is never measured.
SOURCES = ("Tools/*.py", "server/*.py")
# The nodes a docstring can open: a module, a class and a function, plain or async.
OWNERS = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def documents(root=ROOT):
    """The Python files this census measures, as paths relative to the root, sorted."""
    found = set()
    for pattern in SOURCES:
        for path in root.glob(pattern):
            if path.is_file():
                found.add(path.relative_to(root).as_posix())
    return sorted(found)


def docstring_lines(tree):
    """The 1-based line numbers of every line a docstring of `tree` covers.

    A string is a docstring only as the first statement of one of `OWNERS`, which is the
    rule Python itself applies, so a string kept anywhere else is data and is not prose.
    """
    numbers = set()
    for node in ast.walk(tree):
        if not isinstance(node, OWNERS) or not node.body:
            continue
        first = node.body[0]
        if not (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)):
            continue
        if not isinstance(first.value.value, str):
            continue
        numbers.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))
    return numbers


def prose_lines(text):
    """Yield `(line number, line)` for every line of one file's `text` that is prose."""
    inside = docstring_lines(ast.parse(text))
    for number, line in enumerate(text.splitlines(), 1):
        if number in inside or line.lstrip().startswith("#"):
            yield number, line


def check(text, name):
    """The findings for one file's text, one line each, ready to print."""
    return [
        f"{name}:{number}: {len(line)} columns, "
        f"{len(line) - prose_width.LIMIT} past the {prose_width.LIMIT}-column limit"
        for number, line in prose_lines(text)
        if len(line) > prose_width.LIMIT
    ]


def census(root=ROOT):
    """The findings, how many each file holds, and the files that could not be read."""
    findings, per_file, unjudged = [], [], []
    for name in documents(root):
        text = (root / name).read_text(encoding="utf-8")
        try:
            found = check(text, name)
        except (SyntaxError, ValueError) as error:
            unjudged.append(
                f"{name}:{error.lineno}: not valid Python, so no prose line of it was "
                "judged"
            )
            continue
        findings.extend(found)
        if found:
            per_file.append((name, len(found)))
    return findings, per_file, unjudged


def main(root=ROOT):
    """Print every prose line past the limit and the count; 0, since this is a census."""
    findings, per_file, unjudged = census(root)
    for finding in findings:
        print(finding)
    for line in unjudged:
        print(line)
    for name, count in sorted(per_file, key=lambda pair: (-pair[1], pair[0])):
        print(f"  {name}: {count} line(s)")
    unread = f", {len(unjudged)} not judged" if unjudged else ""
    print(
        f"note: {len(findings)} prose line(s) past {prose_width.LIMIT} columns in "
        f"{len(per_file)} of {len(documents(root))} Python files{unread}, reported and "
        "not failed: the census the tools' width is decided from"
    )
    return 0


if __name__ == "__main__":
    unknown = [argument for argument in sys.argv[1:] if argument]
    if unknown:
        print(f"usage: python3 Tools/check-python-width.py, not {unknown[0]!r}")
        sys.exit(2)
    sys.exit(main())
