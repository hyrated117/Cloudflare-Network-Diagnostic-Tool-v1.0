#!/usr/bin/env python3
"""Fail when the Workers Builds runbook's two copies differ.

The runbook is one text in two places: the Freebuff doc it is written in, and
`docs/Workers-Builds.md`, the copy a reader finds in the tree. Nothing in this repository
can read the doc, so the text it was recorded from is kept beside that copy, in
`docs/Workers-Builds.artifact.md` — the artifact's own text at a revision, its trailing
`[//]: # "fb-suggestion: …"` seal lines included — and `docs/Workers-Builds.state` names
the artifact, the revision the record was read at, the record's digest and the date the pin
was last held to a read of the doc.

The two texts are lined up by content once the seal lines are set aside, not by line number:
a step inserted in the doc shifts every line below it, and pairing line 5 with line 5 would
call the whole runbook different and annotate lines that are not wrong. `SequenceMatcher`
finds the lines the two share, so an inserted step is one fault on the line inserted and the
runbook below it stays quiet. Every line that does differ is named with both texts, and each
is also written as a GitHub `::error` annotation on `docs/Workers-Builds.md` itself, quoting
the record's line as the text to copy onto it and marking the whitespace a reader cannot
see, so a pull request's annotations point at the runbook text rather than only at this
script; GitHub keeps ten errors, ten warnings and ten notices per step, counted apart, and
this guard stops its errors three short of them, so the runner's lines naming the guard and
the self-test that re-runs it, and the step's own failure line, are not the ones dropped.
A refused seal, a state line and a moved pin are annotated before any doc line, so a
divergence wide enough to fill the budget cannot leave the fault that says the record is not
the artifact's text unannotated. The doc lines past that error budget go out as `::notice`
annotations under the ten notices of their own, so a runbook changed on seventeen lines
still points at every one of them, and only what neither level has room for is counted in
the log. The log also carries the whole divergence as a unified diff, and a summary of every
failure — a state line on its own, a pin that moved, a live read with no diff in it — is
appended to `$GITHUB_STEP_SUMMARY` when GitHub gives the step one, neither of which the
annotation caps touch, so a doc with more changes than the annotations can name is still all
readable in one run, and each doc line that no annotation holds is marked beside its text
there, so the page itself says which of its lines a pull request does not name.
Those faults are annotated on the line that holds them, in
`docs/Workers-Builds.artifact.md` and `docs/Workers-Builds.state`, so they point
at the file to fix instead of only at this script. A state that pins no key is annotated on
the file, since no line holds it. A copy that cannot be read at all — a symlink, a path that
is not a file, bytes that are not UTF-8 — and a `--live` read without the revision it was
read at are refused before anything is compared: each is annotated on the file that has to
change, the guard itself where the command line is the fault, and written to the step
summary, so a run that stops there is not one line on stderr and nothing on its page. A
doc that ends before the record has no line to point
at, and then only the log message names the place. A trailing
blank line is not text, so
the blank line the app leaves between the page and its seals is not a difference. The
seal lines are read before they are set aside — each has to decode to one block id, one
kind and one hash, used once, with the padding the app leaves off added back before the
payload is decoded — because a record without them is the doc copied beside itself,
which proves nothing. What the seals are not is a check on the text they name: they are
read for their shape here, and the pin below is what catches an edit; the outline is what
holds their ids and hashes to the doc's own blocks.

The pin is what makes the record a claim rather than a second copy: the digest in
`docs/Workers-Builds.state` is the record's own bytes, so a record that moved after it was
pinned is refused instead of agreeing with a doc edited beside it. A doc, a record and a
state edited together still pass: this catches one copy moving alone. Recording a new
revision means writing the record and the state together, after reading the artifact. A
symlinked input is refused rather than followed, since a pinned line read out of a file
outside the checkout would be printed into the CI log.

The tree cannot see the doc move: the record and the pin agree with each other whatever
the doc says, so a doc edited after it was recorded leaves every check here green. Nothing
in this repository can read the doc either, and CI has no session to read it with, so that
is a read somebody with the doc open makes: `--live FILE --revision N` takes the doc's text
as the app serves it — the record's own provenance, seals and all, though a copy without
the trailing seal lines is read too — and the revision the app shows, and holds the record
and the pin to it. It never writes: a record that is stale is re-recorded by copying the
doc and re-pinning both, which is a separate change with its own review.

A text that agrees is not the whole doc: the app gives each block an id and a hash, the
record's trailing seal lines record both, and a block the app re-seals or renumbers keeps
every word, so `--live` passes while the seals name blocks the doc no longer has. `--outline
FILE` takes the block list the app serves beside the text — one `index kind hash: text` line
per block, with the id each block carries — and holds every seal to it: the id must still be
a block, with the hash the seal recorded. It reads no text, so it is run beside `--live`,
not instead of it, and it never writes either.

That list is committed as well as read on demand: `docs/Workers-Builds.outline.txt` is the
outline the app served beside the text at the pinned revision, and
`docs/Workers-Builds.state` pins its digest in an `outline` line of its own, so a run with
no flags holds the record's seals to the blocks the doc had, without a session to read it
with. An outline that moved alone is refused like a record that did, since a seal cannot be
given a block the app never listed without the digest being rewritten beside it. A command
line that names a file is that file: `--outline` is the live read, for a doc that has moved
past the pin, and the pinned outline is read only where the command line names none.

That read is asked for rather than remembered: the state's own date is how long the pin has
gone unread, and past `PIN_AGE_DAYS` the check warns — a GitHub `::warning` on the state's
line and a line in the log — because an old pin is not evidence the record is wrong, only
that every green run since has said nothing about the doc. The warning names the date and
the days since and asks for the live read; a live read that passes says to record today's
date there. A warning does not stop a run, so a pin unread for `PIN_MAX_AGE_DAYS` — three
warning intervals — is refused instead, on that same line: that refusal is what keeps a
record nobody has read from passing every run for the rest of the year. A date that is not
`YYYY-MM-DD`, and one dated after today, are refused, since neither can come due.

    python3 Tools/check-runbook-copies.py
    python3 Tools/check-runbook-copies.py --live <doc-as-served.md> --revision <n>
    python3 Tools/check-runbook-copies.py --outline <block-outline.txt>
"""

import argparse
import base64
import binascii
import difflib
import hashlib
import json
import os
import re
import sys
import unicodedata
from collections import namedtuple
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOC = "docs/Workers-Builds.md"
RECORD = "docs/Workers-Builds.artifact.md"
STATE = "docs/Workers-Builds.state"
# The block outline the app served beside the doc at the pinned revision, written by
# `Tools/pin-runbook.py` and pinned by its digest in the state. Every run holds the
# record's seals to these blocks, so the check needs no session to read the doc with.
OUTLINE = "docs/Workers-Builds.outline.txt"

# One trailing line per sealed block: the app's base64 of {"id", "kind", "hash"}, and,
# where the block it kept shares its text with another, the block's "occurrence" among
# those duplicates, which is what tells the two apart.
SEAL = re.compile(r'^\[//\]: # "fb-suggestion: ([A-Za-z0-9+/=]+)"$')
# The fields every seal holds, and the one the app adds for a kept block whose text another
# block shares. The occurrence is a whole number counting from one; a seal without it is a
# block whose text is its own, and two such seals naming one hash are still refused.
SEAL_FIELDS = ("id", "kind", "hash")
SEAL_OCCURRENCE = "occurrence"
# One line of the block list `read_artifact` serves beside the doc: the block's position,
# kind, hash, the id the app gave it where it shows one, and the start of its text.
BLOCK = re.compile(
    r"^\s*(?P<index>\d+)\s+(?P<kind>\S+)\s+(?P<hash>[0-9a-z]+)"
    r"(?:\s+id=(?P<id>\S+?))?:\s?(?P<text>.*)$"
)
# The outline's first line, which says how many block lines follow it.
BLOCKS = re.compile(r"^(?P<count>\d+) blocks?\.")
DIGEST = re.compile(r"^[0-9a-f]{64}$")
ARTIFACT = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# One hunk header of the diff `difference` builds: `@@ -12,7 +12,7 @@` names the doc line the
# hunk starts at, which is how a `-` line in the summary is traced back to its doc line.
HUNK = re.compile(r"@@ -(?P<start>\d+)(?:,\d+)? \+\d+(?:,\d+)? @@")
# The mark the step summary puts beside a doc line no annotation holds: that page is not
# capped, so it can say which of the lines it prints a pull request does not already name.
MARK = "  ← no annotation"
STATE_KEYS = ("artifact", "revision", "record", "recorded")
# A key the state may also carry: the digest of the outline it was recorded beside. It is
# optional, so a state written before the outline was committed still reads.
STATE_OPTIONAL = ("outline",)
# Days a pin may go unread before the check asks for a live read again. The pin is a claim
# about a doc this repository cannot open, and the state says when that claim was last held
# to one: this warning is what asks for the read, since a maintainer's memory is not a check.
PIN_AGE_DAYS = 30
# Days a pin may go unread before the check refuses rather than warns: three of the warning
# intervals, so the read it asks for is asked three times before work in the tree stops. A
# `::warning` is a level of its own and a run that carries one is green, so the warning
# alone lets a stale record pass every run; this limit is what does not.
PIN_MAX_AGE_DAYS = 90
# GitHub keeps ten annotations per level per step and drops the rest of that level, so a tree
# with more faults than a level holds counts the ones it could not annotate in the log. The
# step writes errors of its own — the runner names this guard and the self-test that re-runs
# it, one line each, and the step adds its own failure line — so the guard stops three short
# of the ten rather than pushing those pointers off the step: they are what a reader follows
# to the scripts and the exit status, and a doc line nobody can reach is worse than one
# counted.
STEP_LIMIT = 10
HEADROOM = 3
# What is left for this guard's own errors. The pin's warning is a `::warning`, a level of
# its
# own, so it takes nothing out of this: holding an error slot back for it dropped a doc line
# the step had room for.
ANNOTATION_BUDGET = STEP_LIMIT - HEADROOM
# The doc lines the error budget cannot hold are annotated as notices, which GitHub counts
# apart from errors and warnings. Nothing else in the step writes a notice, so all ten are
# the
# divergent doc lines' to fill.
NOTICE_LIMIT = 10
# Where GitHub hands a step a file whose Markdown it shows on the run's own page.
STEP_SUMMARY = "GITHUB_STEP_SUMMARY"
# One fault on one line of the runbook's copies: the file it sits in, its line, and what is
# wrong there, carried as that line's annotation.
Fault = namedtuple("Fault", "path line message")

# What `compare` found: the problems, one fault for every divergent doc line, the refused
# seal lines, each with the line it sits on, and the unified diff of the two texts, which
# the log prints whole however many annotations the step has room for.
Comparison = namedtuple("Comparison", "problems doc_faults faults diff")

# What a failed run asks the step summary to say: every problem it found, the ones no diff
# carries, how many doc lines differ, how many faults there are and how many reached an
# annotation at each level, how many doc lines the summary marks because no annotation holds
# them, and each whole divergence with the caption that names it, the doc lines no annotation
# holds marked beside their text.
Report = namedtuple(
    "Report", "problems others doc_lines faults annotated noticed marked diffs"
)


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

    Returns `(body, sealed, problems, faults)`: the lines above the tail, each seal as the
    line it sits on and the id, kind and hash it holds, one problem per line that is not a
    seal the app could have written, and the same faults with the line each one sits on. A
    record with no tail at all is refused here, because the comparison below cannot tell
    that file from the doc copied beside itself.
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
        return body, [], problems, faults
    ids, hashes = set(), {}
    sealed = []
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
        if (
            not isinstance(seal, dict)
            or not set(SEAL_FIELDS) <= set(seal)
            or set(seal) - set(SEAL_FIELDS) - {SEAL_OCCURRENCE}
        ):
            refused(
                problems, faults, RECORD, number, "the seal is not one block id, kind and hash"
            )
            continue
        if not all(isinstance(seal[name], str) and seal[name] for name in SEAL_FIELDS):
            refused(problems, faults, RECORD, number, "the seal has an empty field")
            continue
        occurrence = seal.get(SEAL_OCCURRENCE)
        if SEAL_OCCURRENCE in seal and (
            not isinstance(occurrence, int)
            or isinstance(occurrence, bool)
            or occurrence < 1
        ):
            refused(
                problems,
                faults,
                RECORD,
                number,
                "the seal's occurrence is not a positive whole number",
            )
            continue
        if seal["id"] in ids:
            refused(problems, faults, RECORD, number, f"block {seal['id']!r} is sealed twice")
        # A seal without an occurrence says its block is the only one with that text, so it
        # cannot share the hash with a seal that carries one; two occurrences of one hash
        # are two blocks that share their text, which is what the app writes.
        prior = hashes.setdefault(seal["hash"], set())
        if None in prior or occurrence is None or occurrence in prior:
            if prior:
                refused(problems, faults, RECORD, number, f"hash {seal['hash']!r} is sealed twice")
        ids.add(seal["id"])
        prior.add(occurrence)
        sealed.append((number, seal))
    return body, sealed, problems, faults


def outline_blocks(text):
    """The blocks the live outline lists, by the id each one carries, and its own faults.

    The outline is the block list `read_artifact` serves beside the doc: a first line saying
    how many blocks follow, then one `index kind hash: text` line each, with `id=…` only
    where the app gave a block an id of its own. A block with no id line is `b-<hash>`,
    which is the id the app would seal it with. Returns `(blocks, problems)`, each block
    mapped to its hash and the outline line it sits on.
    """
    lines = text.splitlines()
    declared, start = None, None
    for number, line in enumerate(lines, 1):
        count = BLOCKS.match(line)
        if count:
            declared, start = int(count.group("count")), number
            break
    if declared is None:
        return {}, ["does not start with the number of blocks it lists (`<n> blocks.`)"]
    blocks, problems = {}, []
    for number in range(start + 1, len(lines) + 1):
        line = lines[number - 1]
        if not line.strip():
            continue
        block = BLOCK.match(line)
        if block is None:
            problems.append(f"line {number} is not one block: {line!r}")
            continue
        named = block.group("id") or "b-" + block.group("hash")
        if named in blocks:
            problems.append(f"line {number} gives block {named!r} a second time")
            continue
        blocks[named] = (block.group("hash"), number)
    if declared != len(blocks):
        problems.append(f"says {declared} blocks and lists {len(blocks)}")
    return blocks, problems


def trimmed(lines):
    """The lines without trailing blank ones, so the blank above the seals is not a diff."""
    lines = list(lines)
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def recorded_day(text):
    """The date a `recorded` value names, or None where it names no date.

    A day, not a timestamp: the live read is a person's or an agent's, and the day it was
    made is what the interval is counted in. `fromisoformat` reads forms the state is not
    written in on newer Pythons, so the shape is held to `YYYY-MM-DD` first.
    """
    if not DATE.match(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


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


def difference(before, after, before_name=DOC, after_name=RECORD):
    """A unified diff of the two texts, so every change is in the log in one run.

    GitHub keeps ten annotations per step, so a doc with more changed lines than that says
    nothing about the rest of them where a pull request shows annotations. The log is not
    capped, and this is the whole comparison in one place: it transforms `before` into
    `after`, so a `-` line is what the first has and the `+` under it is what to put there.
    The lines are the ones `compare` compared, with the seals and the trailing blank lines
    already set aside, so the diff and the faults cannot disagree about the text.
    """
    return list(
        difflib.unified_diff(
            before, after, fromfile=before_name, tofile=after_name, lineterm=""
        )
    )


def marked(diff, unmarked):
    """The diff with the doc lines no annotation holds marked beside their text.

    Each `-` line whose doc line is in `unmarked` gets `MARK` appended, so the page says
    which of the lines it prints a pull request does not already name. The record's `+`
    lines are never marked: they are the text to copy, and a mark past their last
    character would be copied too. A `-` line's number is read from the hunk header that
    opens its run, not taken from `compare`'s faults: `unified_diff` lines the two texts
    up with a matcher of its own, and on a long doc its `-` lines are not the faults in
    order — a doc changed on every other line is read there as one run of lines.
    """
    drawn, numbers, number = [], set(unmarked), None
    for line in diff:
        header = HUNK.match(line)
        if header:
            number = int(header.group("start"))
        elif number is not None and line.startswith("-"):
            if number in numbers:
                line += MARK
            number += 1
        elif number is not None and line.startswith(" "):
            number += 1
        drawn.append(line)
    return drawn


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
    body, _, problems, faults = seals(record.splitlines())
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
    """The artifact, revision, record digest and date the state pins; its own faults; and
    where each key sits, so a pin that moved is annotated on the line that holds it."""
    pinned, places, problems, faults = {}, {}, [], []
    for number, line in enumerate(text.splitlines(), 1):
        fields = line.split()
        if len(fields) != 2 or fields[0] not in STATE_KEYS + STATE_OPTIONAL:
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
    if "recorded" in pinned and recorded_day(pinned["recorded"]) is None:
        refused(
            problems,
            faults,
            STATE,
            places["recorded"],
            f"recorded {pinned['recorded']!r} is not a date written YYYY-MM-DD",
        )
    if "outline" in pinned and not DIGEST.match(pinned["outline"]):
        refused(
            problems,
            faults,
            STATE,
            places["outline"],
            f"outline {pinned['outline']!r} is not a sha256 digest",
        )
    return pinned, places, problems, faults


def live_read(path, revision, record, pinned):
    """What a read of the doc itself says about the record and the pin.

    The doc lives outside this repository: CI has no way to read it, so a person or an
    agent with the doc open copies the text the app serves and names the revision the app
    shows for it. This is what the tree cannot check for itself — a doc edited after it was
    recorded leaves a record and a pin that agree with each other and with nothing else.

    Returns the problems, and the unified diff from the record to the read where their
    texts differ; the seals and the trailing blank lines are set aside on both sides, since
    the app's own lines and a page's final blank are not the text a reader compares.
    """
    if not str(revision).isdigit():
        return [f"--revision {revision!r} is not a number"], []
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as error:
        return [f"cannot read the live read at {path}: {error.strerror or error}"], []
    except UnicodeDecodeError as error:
        return [f"the live read at {path} is not UTF-8 text: {error}"], []
    live = int(revision)
    recorded_body = trimmed(seals(record.splitlines())[0])
    live_body = trimmed(seals(text.splitlines())[0])
    problems, diff = [], []
    if live_body != recorded_body:
        problems.append(
            f"{RECORD} is not the text the doc serves at revision {live}: the doc has "
            "moved since it was recorded, so copy it again and pin the new revision"
        )
        diff = difference(
            recorded_body, live_body, RECORD, f"the doc at revision {live}"
        )
    pinned_revision = pinned.get("revision", "")
    if pinned_revision.isdigit() and live != int(pinned_revision):
        if live > int(pinned_revision):
            moved = (
                "the doc has moved since it was recorded"
                if live_body != recorded_body
                else "its text is unchanged, so the pin needs only the new revision"
            )
            problems.append(
                f"the doc is at revision {live} but {STATE} pins {pinned_revision}: "
                f"{moved}"
            )
        else:
            problems.append(
                f"this read is at revision {live}, older than {STATE}'s "
                f"{pinned_revision}: reload the doc and read it again"
            )
    return problems, diff


def outline_read(path, record):
    """The record's seals held to the live artifact's block outline.

    The text comparison cannot see a block the app re-seals: it can keep every word and
    give the block a new id, or a new hash, and the doc still reads as the record while the
    record's seals name blocks it no longer has. The outline is the block list the app
    serves beside the text, so each seal must resolve to a block with the id the seal
    records and the hash it records. Returns the problems, the faults on the record's seal
    lines, and how many seals were held to the outline.
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as error:
        return [f"cannot read the outline at {path}: {error.strerror or error}"], [], 0
    except UnicodeDecodeError as error:
        return [f"the outline at {path} is not UTF-8 text: {error}"], [], 0
    blocks, problems = outline_blocks(text)
    problems = [f"{path}: {problem}" for problem in problems]
    faults = []
    sealed = seals(record.splitlines())[1]
    for number, seal in sealed:
        where = blocks.get(seal["id"])
        if where is None:
            refused(
                problems,
                faults,
                RECORD,
                number,
                f"block {seal['id']!r} is sealed in the record but the live outline has "
                "no block with that id: the app re-sealed or renumbered it, so copy the "
                "record again",
            )
        elif where[0] != seal["hash"]:
            refused(
                problems,
                faults,
                RECORD,
                number,
                f"block {seal['id']!r} is sealed as {seal['hash']!r} but the live "
                f"outline has {where[0]!r}: the app renumbered it, so copy the record "
                "again",
            )
    return problems, faults, len(sealed)


def escaped(text):
    """A message GitHub's workflow-command parser reads as text, not as another command."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def annotate(path, line, message, level="error"):
    """One `::error` (or `::warning`) command on a file's line, or on the file itself."""
    where = f"file={path}" if line is None else f"file={path},line={line},col=1"
    print(f"::{level} {where}::{escaped(message)}", flush=True)


def tool():
    """This guard as the repository names it, for a failure that is a command line.

    GitHub is given the file to fix, and the one failure with no copy behind it is a
    `--live` read without its revision: the script that refused the command is what the
    reader opens. The path is not assumed — a checkout renamed or moved still names the
    file that is running — and only a script outside the repository falls back to its
    name, since an absolute path there would point at a file the reader cannot open.
    """
    try:
        return Path(__file__).resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return Path(__file__).name


def tallied(report):
    """The one sentence the summary and the log both carry: what was found, and how far the
    annotations reached.

    A live read and a doc that ends before the record are problems with no fault on a line,
    so a failing run can have no faults at all; the sentence then says how many problems it
    found rather than claiming a fault count of zero. The faults past both levels are the
    log's, but the doc's lines among them are also marked beside their text in the summary's
    diff, so the count names both and cannot leave the page's marks out of the sentence that
    says where those lines went.
    """
    counts = []
    if report.doc_lines:
        counts.append(f"{report.doc_lines} line(s) of {DOC} differ from {RECORD}")
    if report.faults:
        left = report.faults - report.annotated - report.noticed
        tail = f"{left} left to the log"
        if report.marked:
            tail += f", {report.marked} of them marked in the summary's diff"
        counts.append(
            f"{report.faults} fault(s) in all: {report.annotated} annotated as errors, "
            f"{report.noticed} as notices, {tail}"
        )
    if not counts:
        counts.append(
            f"{len(report.problems)} problem(s), none of them on a line this guard "
            "annotates"
        )
    return "; ".join(counts)


def step_summary(report):
    """Append the run's failure to its step summary, when GitHub gives the step one.

    Every failure writes one, not only a divergence a diff can draw: a state line that pins
    no key, a record that moved past its pin and a live read at a newer revision had nothing
    on the run page at all, and only the log named them. A pull request shows the annotations
    and GitHub keeps ten of them a level; the summary is Markdown on the run's own page and
    holds no such cap, so the count says how far the annotations reached, the problems a diff
    does not carry — the state's, the pin's, a live read's — are listed beside it, and the
    whole divergence follows in a fence taller than any backtick run inside it, so the lines
    the caps left out are still readable in one place, each of them marked `MARK` beside its
    text so the page says which lines a pull request already names and which only it
    carries. Writing it is best effort: a summary
    that cannot be written is a warning in the log, not a second failure of a check that
    already failed.

    A summary that was written is one line in the log — the path, the bytes appended and
    the counts it holds — because the run page's summary needs a signed-in view while the
    log does not: this line is what lets a reader of the log alone know it was written.
    """
    path = os.environ.get(STEP_SUMMARY)
    if not path or not report.problems:
        return
    body = [f"## The runbook guard found {len(report.problems)} problem(s)", ""]
    body += [f"{tallied(report)}.", ""]
    if report.others:
        body += ["The problems no diff carries:", ""]
        body += [f"- {problem}" for problem in report.others]
        body += [""]
    for caption, diff in report.diffs:
        ticks = max((len(run) for run in re.findall(r"`+", "\n".join(diff))), default=0) + 1
        fence = "`" * max(3, ticks)
        body += [caption, "", f"{fence}diff", "\n".join(diff), fence, ""]
    text = "\n".join(body) + "\n"
    try:
        with open(path, "a", encoding="utf-8") as summary:
            summary.write(text)
    except OSError as error:
        print(
            f"WARN: cannot write the step summary at {path}: "
            f"{error.strerror or error}",
            file=sys.stderr,
        )
        return
    # Plain text, never a `::notice`: those ten are the divergent doc lines', and an
    # annotation here would take one of them.
    holds = "the whole diff" if report.diffs else "no diff"
    print(
        f"step summary: appended {len(text.encode('utf-8'))} byte(s) to {path}: "
        f"{tallied(report)}, {holds}",
        file=sys.stderr,
    )


def failed(problem, path, line=None):
    """A failure with nothing to diff: annotate where it is and put it on the step's page.

    A symlinked, unreadable or non-UTF-8 copy, and a `--live` without the revision it was
    read at, are refused before the comparison and the pin have said anything, so a run
    that stops at one of them has no fault on a line to count and no diff to print. Each
    is still the whole failure: it is written as an `::error` on the file that has to
    change — the copy, or this guard where the command line is what is wrong — and the
    step summary is given it as a problem no diff carries, because one line on stderr was
    all the run page had. Returns the problem, so `main` can hand it back as its own.
    """
    annotate(path, line, problem)
    step_summary(
        Report(
            problems=[problem],
            others=[problem],
            doc_lines=0,
            faults=1,
            annotated=1,
            noticed=0,
            marked=0,
            diffs=[],
        )
    )
    return problem


def main(root=ROOT, live=None, revision=None, outline=None, today=None):
    """Compare the doc with the record and the record with its pin; 0 or a message.

    Every fault that sits on one line is annotated there, in the file that holds it: each
    doc line that differs, a refused seal in the record, a state line, and the record pin
    that moved. The copies' own faults come first in the budget and the doc's lines after
    them, so a wide divergence spends what is left rather than all of it. GitHub keeps ten
    errors per step and the runner writes three of them, so this guard stops its errors
    short of the cap and sends the doc lines past them out as
    `::notice` annotations, which GitHub counts apart: only what neither level holds is
    counted in the log, and the whole divergence is printed there as a unified diff, since a
    doc changed on more lines than the annotations can name would otherwise say nothing about
    the rest in one run. A warning about the pin is a level of its own and costs no error
    slot. A summary of the failure is appended to `$GITHUB_STEP_SUMMARY` when the step has
    one — for any failure, not only one with a diff to draw — since the summary is not
    capped.
    A copy that cannot be read at all, and a `--live` read without its revision, are refused
    before the comparison: each is annotated on the file that has to change and summarized
    too, since such a run would otherwise show nothing at all on its page.

    With `live` and `revision`, the record and the pin are also held to a read of the doc
    itself — the one thing this tree cannot do for itself — and the command fails when the
    doc's text or its revision has moved past them. The state's recorded date is judged
    against `today` (the wall clock where none is given), which is how the self-test holds a
    date at the interval's edge; a pin older than `PIN_AGE_DAYS` is warned about and one
    older than `PIN_MAX_AGE_DAYS` is refused, and a date after today is refused. `outline`
    is the block list the app serves beside that text, and holds each of the record's seals
    to the block it names; it is read on its own or beside a live read. With no `outline`
    named, the committed outline the state pins is read instead, so every run of the check
    holds the seals to the blocks the doc had at that revision.
    """
    for name in (DOC, RECORD, STATE, OUTLINE):
        if (root / name).is_symlink():
            return failed(
                f"{name} is a symlink, so what this reads is whatever it points at: "
                "commit the text itself",
                name,
            )
    data = {}
    for name in (DOC, RECORD, STATE):
        try:
            data[name] = (root / name).read_bytes()
        except OSError as error:
            return failed(
                f"cannot read the runbook's copies: {name} "
                f"({error.strerror or error})",
                name,
            )
    texts = {}
    for name in (DOC, RECORD, STATE):
        try:
            texts[name] = data[name].decode("utf-8")
        except UnicodeDecodeError as error:
            return failed(f"{name} is not UTF-8 text: {error}", name)
    doc, record, state = texts[DOC], texts[RECORD], texts[STATE]

    comparison = compare(doc, record)
    # A copy, because `problems +=` below would otherwise grow the comparison's own list and
    # make the doc-versus-record diff print for a failure that is only the pin's or a read's.
    problems = list(comparison.problems)
    pinned, places, state_problems, faults = read_state(state)
    problems += state_problems
    # The copies' own faults are spent first: a refused seal, a state line and a moved pin
    # are what says the record is not the artifact's text, and a divergence wide enough to
    # fill the error budget would otherwise leave every one of them unannotated — only the
    # doc's lines have the notice level behind the budget, and a notice would understate
    # these. The doc's lines are appended below, just before the budget is cut.
    faults = list(comparison.faults) + faults
    digest = hashlib.sha256(data[RECORD]).hexdigest()
    pinned_digest = pinned.get("record", "")
    if DIGEST.match(pinned_digest) and pinned_digest != digest:
        detail = (
            f"{RECORD} is {digest}, but {STATE} pins {pinned['record']}: the record has "
            "moved since it was pinned, so it is an edit rather than the artifact's text"
        )
        problems.append(detail)
        faults.append(Fault(STATE, places.get("record", 1), detail))

    now = date.today() if today is None else today
    day = recorded_day(pinned.get("recorded", ""))
    stale, unread = None, None
    if day is not None:
        if day > now:
            detail = (
                f"{STATE} records {day.isoformat()}, after today ({now.isoformat()}): a "
                "date from the future never comes due, so nothing would ever ask for "
                "the live read"
            )
            problems.append(detail)
            faults.append(Fault(STATE, places.get("recorded", 1), detail))
        else:
            if (now - day).days > PIN_AGE_DAYS:
                stale = (now - day).days
            if (now - day).days > PIN_MAX_AGE_DAYS:
                unread = (now - day).days

    live_problems, live_diff = [], []
    if live is not None or revision is not None:
        if live is None or revision is None:
            return failed(
                "pass --live and --revision together: the text is a read of the doc at "
                "one revision",
                tool(),
            )
        live_problems, live_diff = live_read(live, revision, record, pinned)
        problems += live_problems
    outline_problems, outline_faults, sealed_checked = [], [], 0
    # The outline the seals are held to: the file a command line names, or the one the state
    # pins beside the record. The pinned digest is what makes the committed file a claim
    # rather than a list edited in place, and a digest that does not match is a refusal, not
    # a warning: the seals would then be held to a block list the app never served.
    held_outline = outline
    pinned_outline = pinned.get("outline", "")
    if held_outline is None and DIGEST.match(pinned_outline):
        held_outline = str(root / OUTLINE)
        try:
            found = hashlib.sha256((root / OUTLINE).read_bytes()).hexdigest()
        except OSError as error:
            held_outline = None
            detail = (
                f"cannot read the committed outline at {OUTLINE}: "
                f"{error.strerror or error}, and {STATE} pins the digest of the block "
                "list the app served beside the record"
            )
            problems.append(detail)
            faults.append(Fault(OUTLINE, None, detail))
        else:
            if found != pinned_outline:
                held_outline = None
                detail = (
                    f"{OUTLINE} is {found}, but {STATE} pins {pinned_outline}: the "
                    "outline has moved since it was pinned, so it is an edit rather "
                    "than the app's block list"
                )
                problems.append(detail)
                faults.append(Fault(STATE, places.get("outline", 1), detail))
    if held_outline is not None:
        outline_problems, outline_faults, sealed_checked = outline_read(
            held_outline, record
        )
        problems += outline_problems
        faults += outline_faults

    warning = None
    if unread is not None:
        if live is not None and not live_problems:
            detail = (
                f"{STATE} was last recorded on {day.isoformat()}, {unread} days ago: this "
                f"read is current, so record {now.isoformat()} there as `recorded`, and "
                "the runs that cannot read the doc know the pin was read"
            )
        else:
            detail = (
                f"{STATE} was last recorded on {day.isoformat()}, {unread} days ago, past "
                f"the {PIN_MAX_AGE_DAYS} days this check allows: nothing here can read "
                "the doc, so run `--live <doc> --revision <n>` and record today's date "
                "there"
            )
        problems.append(detail)
        faults.append(Fault(STATE, places.get("recorded", 1), detail))
    elif stale is not None:
        if live is not None and not live_problems:
            warning = (
                f"{STATE} was last recorded on {day.isoformat()}, {stale} days ago: this "
                f"read is current, so record {now.isoformat()} there as `recorded`, and "
                "the next runs know the pin was read"
            )
        else:
            warning = (
                f"{STATE} was last recorded on {day.isoformat()}, {stale} days ago, past "
                f"the {PIN_AGE_DAYS} days this check allows: nothing here can read the "
                "doc, so run `--live "
                "<doc> --revision <n>` and record today's date there"
            )

    # Last, so the doc's lines spend what the copies' own faults left: a runbook changed on
    # more lines than the step holds still names the faults that are not its lines.
    faults += list(comparison.doc_faults)
    # The pin's warning is a `::warning`, a level GitHub counts apart from errors, so it
    # takes none of this budget: HEADROOM is the runner's own error lines and nothing else.
    annotated = faults[:ANNOTATION_BUDGET]
    for fault in annotated:
        annotate(fault.path, fault.line, fault.message)
    # A doc line the error budget cannot hold still points at the runbook text: notices are a
    # level of their own, so the rest go out there rather than being dropped. Only doc
    # lines —
    # a refused seal or a moved pin keeps its place in the log and the summary, since a
    # notice
    # would read as the milder finding it is not.
    doc_past_errors = [fault for fault in faults[len(annotated):] if fault.path == DOC]
    noticed = doc_past_errors[:NOTICE_LIMIT]
    for fault in noticed:
        annotate(fault.path, fault.line, fault.message, level="notice")
    left_out = len(faults) - len(annotated) - len(noticed)
    # The doc's lines past both levels: the summary marks them, since a pull request names
    # them nowhere and the page is the one place they are still readable. They are taken
    # from the doc's own faults, never by skipping `len(noticed)` positions in `faults`: a
    # refused seal or a state line in the notice range holds no notice, so a skip by count
    # would start the marks on doc lines that already have one.
    unmarked = [fault.line for fault in doc_past_errors[len(noticed) :]]
    if noticed:
        print(
            f"{len(noticed)} doc line(s) past this guard's {ANNOTATION_BUDGET} errors were "
            "annotated as notices, a level GitHub counts apart from them",
            file=sys.stderr,
        )
    if left_out > 0:
        print(
            f"{left_out} fault(s) left out of the annotations: GitHub keeps "
            f"{STEP_LIMIT} errors and {NOTICE_LIMIT} notices per step, and this guard "
            f"leaves {HEADROOM} error slots for the runner's own lines",
            file=sys.stderr,
        )
    covered = set(comparison.problems)
    diffs = []
    if comparison.diff:
        caption = f"The whole difference between {DOC} and {RECORD}"
        if unmarked:
            caption += f"; `{MARK.strip()}` marks a doc line no annotation holds"
        diffs.append((caption, marked(comparison.diff, unmarked)))
    if live_diff:
        diffs.append(
            (f"The whole difference from {RECORD} to the live read", live_diff)
        )
    step_summary(
        Report(
            problems=problems,
            others=[problem for problem in problems if problem not in covered],
            doc_lines=len(comparison.doc_faults),
            faults=len(faults),
            annotated=len(annotated),
            noticed=len(noticed),
            marked=len(unmarked),
            diffs=diffs,
        )
    )

    if warning:
        annotate(STATE, places.get("recorded"), warning, level="warning")
        print(f"WARN: {warning}", file=sys.stderr)

    if comparison.problems:
        print(f"the whole difference between {DOC} and {RECORD}:", file=sys.stderr)
        for line in comparison.diff:
            print(line, file=sys.stderr)

    if live_diff:
        print(f"the whole difference from {RECORD} to the live read:", file=sys.stderr)
        for line in live_diff:
            print(line, file=sys.stderr)

    for problem in problems:
        print(f"FAIL: {problem}", file=sys.stderr)
    if problems:
        return f"{len(problems)} problem(s) in the runbook's two copies"

    if live is not None:
        print(
            f"ok the doc's text is the record's at revision {pinned['revision']}, "
            f"artifact {pinned['artifact']}: the pin is current"
        )
    if outline is not None:
        print(
            f"ok the record's {sealed_checked} seal(s) resolve to the live outline's "
            "blocks, id and hash both"
        )
    if live is not None or outline is not None:
        return 0

    print(
        f"ok {DOC} and {RECORD} agree line for line ({len(doc.splitlines())} lines); "
        f"artifact {pinned['artifact']} revision {pinned['revision']}, "
        f"record sha256 {digest[:12]}"
    )
    if held_outline is not None:
        print(
            f"ok the record's {sealed_checked} seal(s) resolve to {OUTLINE}, which "
            f"{STATE} pins: id and hash both"
        )
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Compare the runbook's two copies.")
    parser.add_argument(
        "--live",
        metavar="FILE",
        help="the doc's text as the app serves it, read at --revision",
    )
    parser.add_argument(
        "--revision", metavar="N", help="the artifact revision --live was read at"
    )
    parser.add_argument(
        "--outline",
        metavar="FILE",
        help="the artifact's block outline as the app serves it, held to the record's seals",
    )
    arguments = parser.parse_args()
    result = main(
        live=arguments.live, revision=arguments.revision, outline=arguments.outline
    )
    if isinstance(result, str):
        print(result, file=sys.stderr)
        sys.exit(1)
    sys.exit(result)
