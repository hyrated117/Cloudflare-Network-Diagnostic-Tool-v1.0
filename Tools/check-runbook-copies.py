#!/usr/bin/env python3
"""Fail when the Workers Builds runbook's two copies differ.

The runbook is one text in two places: the Freebuff doc it is written in, and
`docs/Workers-Builds.md`, the copy a reader finds in the tree. Nothing in this repository
can read the doc, so the text it was recorded from is kept beside that copy, in
`docs/Workers-Builds.artifact.md` — the artifact's own text at a revision, its trailing
`[//]: # "fb-suggestion: …"` seal lines included — and `docs/Workers-Builds.state` names
the artifact, the revision the record was read at and the record's digest.

The comparison is line for line once the seal lines are set aside, and it names the first
line where the two differ with both lines: a word changed in the middle of a 200-line
runbook is otherwise a number to go looking for. That line is also written as a GitHub
`::error` annotation on `docs/Workers-Builds.md` itself, so a pull request's annotations
point at the runbook text rather than only at this script; a doc that ends before the
record has no line to point at, and then only the log message names the place. A trailing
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
import hashlib
import json
import re
import sys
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
# What `compare` found: the problems, and the doc line the first one sits on (or None).
Comparison = namedtuple("Comparison", "problems line")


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

    Returns `(body, problems)`: the lines above the tail, and one problem per line that is
    not a seal the app could have written. A record with no tail at all is refused here,
    because the comparison below cannot tell that file from the doc copied beside itself.
    """
    cut = len(lines)
    while cut and SEAL.match(lines[cut - 1]):
        cut -= 1
    body, tail = lines[:cut], lines[cut:]
    problems = []
    if not tail:
        problems.append(
            f"{RECORD} carries no app seal lines, so nothing says it is the artifact's "
            "text: copy the doc's text as the artifact serves it, the trailing "
            '`[//]: # "fb-suggestion: …"` lines included'
        )
        return body, problems
    ids, hashes = set(), set()
    for number, line in enumerate(tail, cut + 1):
        encoded = SEAL.match(line).group(1)
        padded = encoded + "=" * (-len(encoded) % 4)
        try:
            payload = base64.b64decode(padded, validate=True)
        except (binascii.Error, ValueError):
            problems.append(f"{RECORD}:{number}: the seal is not base64 text")
            continue
        try:
            seal = json.loads(payload, object_pairs_hook=unique_members)
        except ValueError:
            problems.append(
                f"{RECORD}:{number}: the seal is not one JSON object "
                "holding an id, a kind and a hash"
            )
            continue
        if not isinstance(seal, dict) or set(seal) != {"id", "kind", "hash"}:
            problems.append(
                f"{RECORD}:{number}: the seal is not one block id, kind and hash"
            )
            continue
        if not all(isinstance(value, str) and value for value in seal.values()):
            problems.append(f"{RECORD}:{number}: the seal has an empty field")
            continue
        if seal["id"] in ids:
            problems.append(f"{RECORD}:{number}: block {seal['id']!r} is sealed twice")
        if seal["hash"] in hashes:
            problems.append(f"{RECORD}:{number}: hash {seal['hash']!r} is sealed twice")
        ids.add(seal["id"])
        hashes.add(seal["hash"])
    return body, problems


def trimmed(lines):
    """The lines without trailing blank ones, so the blank above the seals is not a diff."""
    lines = list(lines)
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def compare(doc, record):
    """The record's own faults, and the first line where the doc and the record differ.

    `line` is the doc line the failure points at, or None where the doc has none: a doc
    that ends before the record does, so only the log message names that place.
    """
    body, problems = seals(record.splitlines())
    lines = trimmed(doc.splitlines())
    body = trimmed(body)
    line = None
    for number in range(max(len(lines), len(body))):
        left = lines[number] if number < len(lines) else None
        right = body[number] if number < len(body) else None
        if left == right:
            continue
        if left is None:
            problems.append(
                f"{DOC} ends at line {len(lines)} where the record goes on: "
                f"{RECORD} line {number + 1} reads {right!r}"
            )
        elif right is None:
            problems.append(
                f"{DOC} goes on at line {number + 1}: {left!r}, where the record ends "
                f"at line {len(body)}"
            )
            line = number + 1
        else:
            problems.append(
                f"{DOC} line {number + 1} reads {left!r} where {RECORD} reads {right!r}"
            )
            line = number + 1
        break
    return Comparison(problems, line)


def read_state(text):
    """The artifact, revision and record digest the state pins, and its own faults."""
    pinned, problems = {}, []
    for number, line in enumerate(text.splitlines(), 1):
        fields = line.split()
        if len(fields) != 2 or fields[0] not in STATE_KEYS:
            problems.append(f"{STATE}:{number}: {line!r} is not `<key> <value>`")
            continue
        if fields[0] in pinned:
            problems.append(f"{STATE}:{number}: {fields[0]} is pinned twice")
            continue
        pinned[fields[0]] = fields[1]
    for key in STATE_KEYS:
        if key not in pinned:
            problems.append(f"{STATE}: pins no {key}, so nothing says what was recorded")
    if "artifact" in pinned and not ARTIFACT.match(pinned["artifact"]):
        problems.append(f"{STATE}: {pinned['artifact']!r} is not an artifact id")
    if "revision" in pinned and not pinned["revision"].isdigit():
        problems.append(f"{STATE}: revision {pinned['revision']!r} is not a number")
    if "record" in pinned and not DIGEST.match(pinned["record"]):
        problems.append(f"{STATE}: record {pinned['record']!r} is not a sha256 digest")
    return pinned, problems


def escaped(text):
    """A message GitHub's workflow-command parser reads as text, not as another command."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def annotate(doc, line):
    """One `::error` command on the doc's line, naming the text that differs there."""
    message = f"{DOC} line {line} differs from {RECORD}: {doc.splitlines()[line - 1]}"
    print(f"::error file={DOC},line={line},col=1::{escaped(message)}", flush=True)


def main(root=ROOT):
    """Compare the doc with the record and the record with its pin; 0 or a message."""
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
    if comparison.line is not None:
        annotate(doc, comparison.line)
    pinned, faults = read_state(state)
    problems += faults
    digest = hashlib.sha256(recorded).hexdigest()
    pinned_digest = pinned.get("record", "")
    if DIGEST.match(pinned_digest) and pinned_digest != digest:
        problems.append(
            f"{RECORD} is {digest}, but {STATE} pins {pinned['record']}: the record has "
            "moved since it was pinned, so it is an edit rather than the artifact's text"
        )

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
