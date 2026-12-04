#!/usr/bin/env python3
"""Fail when the Workers Builds runbook's two copies differ.

The runbook is one text in two places: the Freebuff doc it is written in, and
`docs/Workers-Builds.md`, the copy a reader finds in the tree. Nothing in this repository
can read the doc, so the text it was recorded from is kept beside that copy, in
`docs/Workers-Builds.artifact.md` — the artifact's own text at a revision, its trailing
`[//]: # "fb-suggestion: …"` seal lines included — and `docs/Workers-Builds.state` names
the artifact, the revision the record was read at and the record's digest.

The two texts are lined up by content once the seal lines are set aside, not by line number:
a step inserted in the doc shifts every line below it, and pairing line 5 with line 5 would
call the whole runbook different and annotate lines that are not wrong. `SequenceMatcher`
finds the lines the two share, so an inserted step is one fault on the line inserted and the
runbook below it stays quiet. Every line that does differ is named with both texts, and each
is also written as a GitHub `::error` annotation on `docs/Workers-Builds.md` itself, quoting
the record's line as the text to copy onto it and marking the whitespace a reader cannot
see, so a pull request's annotations point at the runbook text rather than only at this
script; GitHub keeps ten annotations per step, so at most ten are written and the log counts
the rest. The log also carries the whole divergence as a unified diff, which the annotation
cap does not touch, so a doc with more changes than ten is still all readable in one run.
A refused seal, a state line and a
record that moved since it was pinned are annotated on the line that holds them, in
`docs/Workers-Builds.artifact.md` and `docs/Workers-Builds.state`, so those failures point
at the file to fix instead of only at this script. A state that pins no key is annotated on
the file, since no line holds it. A doc that ends before the record has no line to point
at, and then only the log message names the place. A trailing
blank line is not text, so
the blank line the app leaves between the page and its seals is not a difference. The
seal lines are read before they are set aside — each has to decode to one block id, one
kind and one hash, used once, with the padding the app leaves off added back before the
payload is decoded — because a record without them is the doc copied beside itself,
which proves nothing. What the seals are not is a check on the text they name: they are
read for their shape, and the pin below is what catches an edit.

The pin is what makes the record a claim rather than a second copy: the digest in
`docs/Workers-Builds.state` is the record's own bytes, so a record that moved after it was
pinned is refused instead of agreeing with a doc edited beside it. A doc, a record and a
state edited together still pass: this catches one copy moving alone. Recording a new
revision means writing the record and the state together, after reading the artifact. A
symlinked input is refused rather than followed, since a pinned line read out of a file
outside the checkout would be printed into the CI log.

    python3 Tools/check-runbook-copies.py
"""

import base64
import binascii
import difflib
import hashlib
import json
import re
import sys
import unicodedata
from collections import namedtuple
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC = "docs/Workers-Builds.md"
RECORD = "docs/Workers-Builds.artifact.md"
STATE = "docs/Workers-Builds.state"

# One trailing line per sealed block: the app's base64 of {"id", "kind", "hash"}.
SEAL = re.compile(r'^\[//\]: # "fb-suggestion: ([A-Za-z0-9+/=]+)"$')
DIGEST = re.compile(r"^[0-9a-f]{64}$")
ARTIFACT = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
STATE_KEYS = ("artifact", "revision", "record")
# GitHub keeps ten annotations per step and drops the rest, so a tree with more than ten
# faults counts the ones it could not annotate in the log: the runner's own line for the
# failed child is the annotation GitHub may drop when all ten are used.
STEP_LIMIT = 10
# One fault on one line of the runbook's copies: the file it sits in, its line, and what is
# wrong there, carried as that line's annotation.
Fault = namedtuple("Fault", "path line message")

# What `compare` found: the problems, one fault for every divergent doc line, the refused
# seal lines, each with the line it sits on, and the unified diff of the two texts, which
# the log prints whole however many annotations the step has room for.
Comparison = namedtuple("Comparison", "problems doc_faults faults diff")


def refused(problems, faults, path, number, detail):
    """One problem in the log, and the fault that annotates the line it sits on.

    `number` is None where the fault sits on no one line, and the annotation then names
    the file: a state that pins no key has no line to point at.
    """
    where = f"{path}:{number}" if number is not None else path
    problems.append(f"{where}: {detail}")
    faults.append(Fault(path, number, detail))


def unique_members(pairs):
    """One JSON object, refused when a member name is repeated.

    `json.loads` keeps the last of two members with one name, so a seal carrying two ids
    or two hashes would pass the one-field check with the other value silently gone.
    """
    names = [name for name, _ in pairs]
    if len(names) != len(set(names)):
        raise ValueError("a member name is repeated")
    return dict(pairs)


def seals(lines):
    """The trailing seal lines set aside, and what is wrong with them.

    Returns `(body, problems, faults)`: the lines above the tail, one problem per line that
    is not a seal the app could have written, and the same faults with the line each one sits
    on. A record with no tail at all is refused here, because the comparison below cannot
    tell that file from the doc copied beside itself.
    """
    cut = len(lines)
    while cut and SEAL.match(lines[cut - 1]):
        cut -= 1
    body, tail = lines[:cut], lines[cut:]
    problems, faults = [], []
    if not tail:
        message = (
            f"{RECORD} carries no app seal lines, so nothing says it is the artifact's "
            "text: copy the doc's text as the artifact serves it, the trailing "
            '`[//]: # "fb-suggestion: …"` lines included'
        )
        problems.append(message)
        faults.append(Fault(RECORD, len(lines) or 1, message))
        return body, problems, faults
    ids, hashes = set(), set()
    for number, line in enumerate(tail, cut + 1):
        encoded = SEAL.match(line).group(1)
        padded = encoded + "=" * (-len(encoded) % 4)
        try:
            payload = base64.b64decode(padded, validate=True)
        except (binascii.Error, ValueError):
            refused(problems, faults, RECORD, number, "the seal is not base64 text")
            continue
        try:
            seal = json.loads(payload, object_pairs_hook=unique_members)
        except ValueError:
            refused(
                problems,
                faults,
                RECORD,
                number,
                "the seal is not one JSON object holding an id, a kind and a hash",
            )
            continue
        if not isinstance(seal, dict) or set(seal) != {"id", "kind", "hash"}:
            refused(
                problems, faults, RECORD, number, "the seal is not one block id, kind and hash"
            )
            continue
        if not all(isinstance(value, str) and value for value in seal.values()):
            refused(problems, faults, RECORD, number, "the seal has an empty field")
            continue
        if seal["id"] in ids:
            refused(problems, faults, RECORD, number, f"block {seal['id']!r} is sealed twice")
        if seal["hash"] in hashes:
            refused(problems, faults, RECORD, number, f"hash {seal['hash']!r} is sealed twice")
        ids.add(seal["id"])
        hashes.add(seal["hash"])
    return body, problems, faults


def trimmed(lines):
    """The lines without trailing blank ones, so the blank above the seals is not a diff."""
    lines = list(lines)
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def invisible(character):
    """The escape for a character a reader cannot see, or None for one they can."""
    if character == " ":
        return None
    if character == "\t":
        return "\\t"
    if unicodedata.category(character) in ("Zs", "Cf"):
        return f"\\u{ord(character):04x}"
    return None


def visible(line):
    """One line with the whitespace a reader cannot see written out.

    A trailing space, a tab standing in for padding and a non-breaking space pasted out of
    a page each leave two different lines looking identical, which is the one difference a
    copy cannot settle by eye. A tab is written as `\\t` and any other space or formatting
    character as its `\\u` escape, since neither shows on screen; every space at either end
    of the line, and every space in a run of two or more, is written as `·`, so the marks
    say how many there were.
    """
    written = []
    for character in line:
        escape = invisible(character)
        written.append(character if escape is None else escape)
    text = "".join(written)
    text = re.sub(r" {2,}", lambda run: "·" * len(run.group()), text)
    if text.startswith(" "):
        text = "·" + text[1:]
    if text.endswith(" "):
        text = text[:-1] + "·"
    return text


def alike(left, right):
    """Whether two lines differ in nothing but the whitespace between their words."""
    return " ".join(left.split()) == " ".join(right.split())


def differs(number, left, right):
    """The log line and the annotation for one doc line that reads differently.

    The annotation quotes the record's line as what to copy and the doc's as what stands,
    both through `visible`, so a difference no reader can see is marked instead of looking
    the same twice. A pair that differs only in that whitespace says so, because the two
    quotes would otherwise read as one line printed twice.
    """
    note = " only in whitespace" if alike(left, right) else ""
    problem = (
        f"{DOC} line {number} reads {left!r} where {RECORD} reads {right!r}{note}"
    )
    message = (
        f"{DOC} line {number} differs from {RECORD}{note}: copy "
        f"{visible(right)!r} over {visible(left)!r}"
    )
    return problem, message


def extra(number, left, where):
    """The log line and the annotation for a doc line the record has no line for."""
    problem = f"{DOC} goes on at line {number}: {left!r}, {where}"
    message = f"{DOC} line {number} has no line in {RECORD}: delete {visible(left)!r}"
    return problem, message


def difference(doc_lines, record_lines):
    """A unified diff of the two texts, so every change is in the log in one run.

    GitHub keeps ten annotations per step, so a doc with more changed lines than that says
    nothing about the rest of them where a pull request shows annotations. The log is not
    capped, and this is the whole comparison in one place: it transforms the doc into the
    record, so a `-` line is what the doc has and the `+` under it is what to put there. The
    lines are the ones `compare` compared, with the seals and the trailing blank lines
    already set aside, so the diff and the faults cannot disagree about the text.
    """
    return list(
        difflib.unified_diff(
            doc_lines, record_lines, fromfile=DOC, tofile=RECORD, lineterm=""
        )
    )


def compare(doc, record):
    """The record's own faults, and every line where the doc and the record differ.

    The two texts are lined up by content, not by line number: an inserted step shifts every
    line below it, and pairing line 5 with line 5 would then call the rest of the runbook
    different. `SequenceMatcher` finds the lines they share, so an insertion is one fault on
    the line inserted and the lines below it stay quiet, and a changed line is still paired
    with the line it replaced rather than read as a deletion and an insertion. `autojunk`
    is off because it drops the lines a long text repeats, which is what a runbook's blank
    lines between steps are.

    `doc_faults` carry the doc's own line and both texts for each difference, so the
    annotation names the line that has to change and quotes the record's line to copy onto
    it; a doc that ends before the record adds the record's extra lines to `problems` and no
    doc fault, since it has no line to point at. `faults` are the refused seal lines, each
    with the line it sits on, and `diff` is the whole divergence as a unified diff, which
    the log prints uncapped.
    """
    body, problems, faults = seals(record.splitlines())
    lines = trimmed(doc.splitlines())
    body = trimmed(body)
    doc_faults = []
    for tag, start, end, recorded, recorded_end in difflib.SequenceMatcher(
        None, lines, body, autojunk=False
    ).get_opcodes():
        if tag == "equal":
            continue
        if tag == "insert":
            right = body[recorded]
            if start == len(lines):
                where = f"{DOC} ends at line {len(lines)}"
            else:
                where = f"{DOC} has a gap at line {start + 1}"
            problems.append(
                f"{where} where the record goes on: "
                f"{RECORD} line {recorded + 1} reads {right!r}"
            )
            continue
        paired = min(end - start, recorded_end - recorded)
        for offset in range(paired):
            number = start + offset + 1
            problem, message = differs(
                number, lines[start + offset], body[recorded + offset]
            )
            problems.append(problem)
            doc_faults.append(Fault(DOC, number, message))
        for number in range(start + paired + 1, end + 1):
            following = recorded + paired
            where = (
                f"where the record ends at line {len(body)}"
                if following == len(body)
                else f"where {RECORD} line {following + 1} reads {body[following]!r}"
            )
            problem, message = extra(number, lines[number - 1], where)
            problems.append(problem)
            doc_faults.append(Fault(DOC, number, message))
    return Comparison(problems, doc_faults, faults, difference(lines, body))


def read_state(text):
    """The artifact, revision and record digest the state pins; its own faults; and where
    each key sits, so a pin that moved is annotated on the line that holds it."""
    pinned, places, problems, faults = {}, {}, [], []
    for number, line in enumerate(text.splitlines(), 1):
        fields = line.split()
        if len(fields) != 2 or fields[0] not in STATE_KEYS:
            refused(problems, faults, STATE, number, f"{line!r} is not `<key> <value>`")
            continue
        if fields[0] in pinned:
            refused(problems, faults, STATE, number, f"{fields[0]} is pinned twice")
            continue
        pinned[fields[0]] = fields[1]
        places[fields[0]] = number
    for key in STATE_KEYS:
        if key not in pinned:
            refused(
                problems,
                faults,
                STATE,
                None,
                f"pins no {key}, so nothing says what was recorded",
            )
    if "artifact" in pinned and not ARTIFACT.match(pinned["artifact"]):
        refused(
            problems,
            faults,
            STATE,
            places["artifact"],
            f"{pinned['artifact']!r} is not an artifact id",
        )
    if "revision" in pinned and not pinned["revision"].isdigit():
        refused(
            problems,
            faults,
            STATE,
            places["revision"],
            f"revision {pinned['revision']!r} is not a number",
        )
    if "record" in pinned and not DIGEST.match(pinned["record"]):
        refused(
            problems,
            faults,
            STATE,
            places["record"],
            f"record {pinned['record']!r} is not a sha256 digest",
        )
    return pinned, places, problems, faults


def escaped(text):
    """A message GitHub's workflow-command parser reads as text, not as another command."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def annotate(path, line, message):
    """One `::error` command on a file's line, or on the file where it has no line."""
    where = f"file={path}" if line is None else f"file={path},line={line},col=1"
    print(f"::error {where}::{escaped(message)}", flush=True)


def main(root=ROOT):
    """Compare the doc with the record and the record with its pin; 0 or a message.

    Every fault that sits on one line is annotated there, in the file that holds it: each
    doc line that differs, a refused seal in the record, a state line, and the record pin
    that moved. GitHub keeps ten annotations per step, so the rest are counted in the log,
    and the whole divergence is also printed there as a unified diff: the annotations are a
    summary a pull request shows, and a doc changed on more lines than ten would otherwise
    say nothing about the rest in one run.
    """
    for name in (DOC, RECORD, STATE):
        if (root / name).is_symlink():
            return (
                f"{name} is a symlink, so what this reads is whatever it points at: "
                "commit the text itself"
            )
    try:
        doc_bytes = (root / DOC).read_bytes()
        recorded = (root / RECORD).read_bytes()
        state_bytes = (root / STATE).read_bytes()
    except OSError as error:
        return (
            f"cannot read the runbook's copies: {error.filename or error}"
            f" ({error.strerror or error})"
        )
    texts = {}
    for name, data in ((DOC, doc_bytes), (RECORD, recorded), (STATE, state_bytes)):
        try:
            texts[name] = data.decode("utf-8")
        except UnicodeDecodeError as error:
            return f"{name} is not UTF-8 text: {error}"
    doc, record, state = texts[DOC], texts[RECORD], texts[STATE]

    comparison = compare(doc, record)
    problems = comparison.problems
    pinned, places, state_problems, faults = read_state(state)
    problems += state_problems
    faults = list(comparison.doc_faults) + list(comparison.faults) + faults
    digest = hashlib.sha256(recorded).hexdigest()
    pinned_digest = pinned.get("record", "")
    if DIGEST.match(pinned_digest) and pinned_digest != digest:
        detail = (
            f"{RECORD} is {digest}, but {STATE} pins {pinned['record']}: the record has "
            "moved since it was pinned, so it is an edit rather than the artifact's text"
        )
        problems.append(detail)
        faults.append(Fault(STATE, places.get("record", 1), detail))

    for fault in faults[:STEP_LIMIT]:
        annotate(fault.path, fault.line, fault.message)
    left_out = len(faults) - STEP_LIMIT
    if left_out > 0:
        print(
            f"{left_out} refusal(s) left out of the annotations: GitHub keeps "
            f"{STEP_LIMIT} per step",
            file=sys.stderr,
        )

    if comparison.problems:
        print(f"the whole difference between {DOC} and {RECORD}:", file=sys.stderr)
        for line in comparison.diff:
            print(line, file=sys.stderr)

    for problem in problems:
        print(f"FAIL: {problem}", file=sys.stderr)
    if problems:
        return f"{len(problems)} problem(s) in the runbook's two copies"

    print(
        f"ok {DOC} and {RECORD} agree line for line ({len(doc.splitlines())} lines); "
        f"artifact {pinned['artifact']} revision {pinned['revision']}, "
        f"record sha256 {digest[:12]}"
    )
    return 0


if __name__ == "__main__":
    result = main()
    if isinstance(result, str):
        print(result, file=sys.stderr)
        sys.exit(1)
    sys.exit(result)
