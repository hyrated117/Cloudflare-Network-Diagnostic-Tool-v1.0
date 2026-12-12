#!/usr/bin/env python3
"""Self-test for the rules in Tools/check-runbook-copies.py.

Each rule is pinned both ways. Copies that agree stay quiet, and every way they can differ
— a word changed, a line dropped, a line added, a record with no seal lines, a seal that
is not base64, one that is not JSON, one that carries a field too many, one that repeats a
member name, one with an empty field, two blocks sharing an id or a hash — fails with a
message naming the file and the line. A line inserted in the doc is pinned as one
annotation on the line inserted rather than one on every line below it, and a differing
line's annotation quotes the record's line to copy, with the whitespace a reader cannot see
marked. The line a failure points at is written as a GitHub `::error` annotation on that
line — every divergent doc line, a refused seal in the record, a state line, and the line
that pins the record that moved — escaped for the workflow parser and left out where no line
holds the fault; a copy that cannot be read at all — a symlink, a path that is not a file,
bytes that are not UTF-8 — and a `--live` read without its revision are refused before the
comparison, and each is annotated on the file that has to change and written to the step
summary, which the pin cases hold for all four; GitHub keeps ten errors per step and the
runner writes three of them, so the
guard stops its errors three short and sends the doc lines past them out as `::notice`
annotations under the ten notices GitHub counts apart from errors, and only what neither
level holds is counted in the log. The copies' own faults — a refused seal, a state line, a
moved pin — take the error budget before any doc line, so a wide divergence spends what the
budget has left instead of all of it, and a pin the step could not annotate is not one. A
`::warning` about the pin is a level of its own and
costs no error slot. The whole divergence is printed in the log as a unified diff, which the
caps do not touch, and a summary of every failure — a state line alone, a pin that moved, a
live read with no diff — is written to `$GITHUB_STEP_SUMMARY` when the step has one, so
nothing fails silently on the run page. The shipped pair's own run captures the output,
defuses the commands in it and holds the summary still, so a failing capture carried in an
assertion message posts nothing and the run's summary is written once. The pin is pinned too,
on a
temporary tree: a record whose digest moved is refused, a state that pins no key, a
revision that is not a number and a record that is not a digest each fail, and a sound
tree passes end to end.

    python3 Tools/test_check_runbook_copies.py

The live mode is pinned too: a read at the pinned revision passes, a read without the seal
lines is read, a text that moved is refused with the unified diff from the record to the
read, a newer revision says whether the text moved with it, an older one says to reload the
doc, a read that is missing or whose revision is not a number is named, and a failing live
run leaves the record and the state byte for byte as they were.

The outline mode is pinned against the same tree: the record's seals resolve to a matching
outline, a block the app re-sealed is refused at its seal line while the text still agrees,
a block whose hash moved is refused, a block with no id of its own is named by `b-<hash>`,
an outline that does not say how many blocks it lists, lists a line that is not a block,
gives one block twice, or counts its blocks wrongly is refused, and a run that takes both
reads checks both and writes nothing.

The state's recorded date is pinned against a held clock: a date inside the interval is
quiet, one exactly at it is still quiet, one day past it warns on the state's line and still
passes the run, a live read that passes asks for today's date instead, a date past
`PIN_MAX_AGE_DAYS` is refused on that line — a current read at that age included, since the
date is the one line to write — and a date that is not `YYYY-MM-DD`, a day that is not a
day, and a date after today are refused.

Stdlib only, and the repository is only read by the last case, which runs the shipped
copies through the check.
"""

import base64
import contextlib
import datetime
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import tempfile
import unittest

TOOL = pathlib.Path(__file__).resolve().parent / "check-runbook-copies.py"
SPEC = importlib.util.spec_from_file_location("check_runbook_copies", TOOL)
check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check)

DOC_TEXT = "# Runbook\n\nA step.\n\nAnother step.\n"
ARTIFACT_ID = "01a23e76-3a42-78c9-841f-846707705466"


def seal(block, digest, pad=False, **extra):
    """One seal line, written the way the app writes it: base64 with its padding off."""
    payload = {"id": block, "kind": "id", "hash": digest}
    payload.update(extra)
    encoded = base64.b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")
    if not pad:
        encoded = encoded.rstrip("=")
    return f'[//]: # "fb-suggestion: {encoded}"'


def raw_seal(payload):
    """One seal line holding exactly this JSON text, as the app leaves it: unpadded."""
    encoded = base64.b64encode(payload.encode("utf-8")).decode("ascii").rstrip("=")
    return f'[//]: # "fb-suggestion: {encoded}"'


def record(body, *seals):
    """The doc's text, the blank line the app leaves above them, then its seals."""
    return body + "\n" + "".join(line + "\n" for line in seals)


SOUND = record(DOC_TEXT, seal("b-1", "aaa"), seal("b-2", "bbb"))


def block(index, kind, digest, text, named=None):
    """One outline line: its position, kind, hash, the id the app gave it and its text."""
    name = f" id={named}" if named else ""
    return f"  {index} {kind} {digest}{name}: {text}"


def outline(*lines, declared=None):
    """The block outline `read_artifact` serves: its count, then a line for each block."""
    count = len(lines) if declared is None else declared
    return "\n".join(
        [f"{count} blocks. Each line: index kind hash: text."] + list(lines)
    ) + "\n"


SOUND_OUTLINE = outline(
    block(0, "h1", "ccc", "# Runbook"),
    block(1, "paragraph", "aaa", "A step.", named="b-1"),
    block(2, "paragraph", "bbb", "Another step.", named="b-2"),
)


def state(
    record_text, artifact=ARTIFACT_ID, revision="28", digest=None, recorded=None,
    outline=None,
):
    """The pin, recorded today unless a case holds the date still.

    `outline` is the digest of the block list committed beside the copies, which the state
    pins as a fifth line where a case has one.
    """
    digest = digest or hashlib.sha256(record_text.encode("utf-8")).hexdigest()
    day = recorded or datetime.date.today().isoformat()
    lines = [
        f"artifact {artifact}",
        f"revision {revision}",
        f"record {digest}",
        f"recorded {day}",
    ]
    if outline is not None:
        lines.append(f"outline {outline}")
    return "\n".join(lines) + "\n"


def defused(text):
    """The output with every workflow command made inert, and nothing else changed.

    GitHub reads a command where a line starts with `::` once it has trimmed the line's
    leading spaces, so a space is not enough: a ten-line divergence still posted the
    space-prefixed lines, six of them, over the runner's own. A backslash is enough, and it
    keeps the text readable in the assertion message `unittest` prints into the job log.
    """
    return "".join(
        "\\" + line if line.lstrip().startswith("::") else line
        for line in text.splitlines(keepends=True)
    )


def agreed(root):
    """What `check.main` returns, with its output captured and its commands defused.

    `$GITHUB_STEP_SUMMARY` is held still for the same reason: the shipped tree's run of the
    guard is the one that writes the run's summary, and this second run would append the
    same divergence to it again. The capture is defused because the repository case hands
    it to `assertEqual` as the message, and `unittest` prints that message into the log: the
    guard's own annotations would be posted a second time and take the slots the runner
    keeps for its two failed children and the step's failure line.
    """
    held = os.environ.pop(check.STEP_SUMMARY, None)
    output = io.StringIO()
    try:
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            return check.main(root), defused(output.getvalue())
    finally:
        if held is not None:
            os.environ[check.STEP_SUMMARY] = held


class Copies(unittest.TestCase):
    def problems(self, doc=DOC_TEXT, recorded=SOUND):
        return check.compare(doc, recorded).problems

    def assert_refused(self, expected, doc=DOC_TEXT, recorded=SOUND):
        problems = self.problems(doc, recorded)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn(expected, problems[0])

    def test_agreeing_copies_stay_quiet(self):
        self.assertEqual(self.problems(), [])

    def test_agreeing_copies_have_no_diff(self):
        self.assertEqual(check.compare(DOC_TEXT, SOUND).diff, [])

    def test_the_diff_shows_a_changed_line_both_ways(self):
        diff = check.compare(DOC_TEXT.replace("Another", "A second"), SOUND).diff
        self.assertIn(f"--- {check.DOC}", diff)
        self.assertIn(f"+++ {check.RECORD}", diff)
        self.assertIn("-A second step.", diff)
        self.assertIn("+Another step.", diff)

    def test_the_diff_shows_a_line_the_record_lacks(self):
        diff = check.compare("A step that comes first.\n" + DOC_TEXT, SOUND).diff
        self.assertIn("-A step that comes first.", diff)

    def test_a_changed_word_is_named_with_both_lines(self):
        doc = DOC_TEXT.replace("Another", "A second")
        problems = self.problems(doc=doc)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("line 5", problems[0])
        self.assertIn("A second step.", problems[0])
        self.assertIn("Another step.", problems[0])

    def test_a_short_doc_is_named(self):
        self.assert_refused("ends at line 3", doc="# Runbook\n\nA step.\n")

    def test_a_trailing_blank_line_is_not_a_difference(self):
        self.assertEqual(self.problems(doc=DOC_TEXT + "\n"), [])

    def test_a_long_doc_is_named(self):
        self.assert_refused("goes on at line 6", doc=DOC_TEXT + "A step too far.\n")

    def test_one_inserted_line_is_one_difference(self):
        """An insertion shifts the doc, but the lines below it still match the record."""
        body = "".join(f"Step {number}.\n" for number in range(1, 41))
        problems = self.problems(
            doc="A step that comes first.\n" + body,
            recorded=record(body, seal("b-1", "aaa")),
        )
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("goes on at line 1", problems[0])

    def test_a_record_without_seals_is_refused(self):
        self.assert_refused("carries no app seal lines", recorded=DOC_TEXT)

    def test_a_seal_that_is_not_json_is_refused(self):
        self.assert_refused(
            "not one JSON object",
            recorded=record(DOC_TEXT, seal("b-1", "aaa"), raw_seal("not json")),
        )

    def test_a_seal_that_is_not_base64_is_refused(self):
        self.assert_refused(
            "not base64 text",
            recorded=record(
                DOC_TEXT, seal("b-1", "aaa"), '[//]: # "fb-suggestion: a=b="'
            ),
        )

    def test_a_seal_that_repeats_a_member_is_refused(self):
        self.assert_refused(
            "not one JSON object",
            recorded=record(
                DOC_TEXT,
                seal("b-1", "aaa"),
                raw_seal('{"id":"b-1","kind":"id","id":"b-2","hash":"aaa"}'),
            ),
        )

    def test_the_padded_form_is_read(self):
        self.assertEqual(
            self.problems(recorded=record(DOC_TEXT, seal("b-1", "aaa", pad=True))), []
        )

    def test_a_seal_with_a_field_too_many_is_refused(self):
        self.assert_refused(
            "not one block id, kind and hash",
            recorded=record(DOC_TEXT, seal("b-1", "aaa", extra="x")),
        )

    def test_a_seal_with_an_occurrence_is_read(self):
        self.assertEqual(
            self.problems(recorded=record(DOC_TEXT, seal("b-1", "aaa", occurrence=2))),
            [],
        )

    def test_one_hash_sealed_at_two_occurrences_is_read(self):
        self.assertEqual(
            self.problems(
                recorded=record(
                    DOC_TEXT,
                    seal("b-1", "aaa", occurrence=2),
                    seal("b-2", "aaa", occurrence=3),
                )
            ),
            [],
        )

    def test_one_hash_at_one_occurrence_is_still_refused(self):
        self.assert_refused(
            "hash 'aaa' is sealed twice",
            recorded=record(
                DOC_TEXT,
                seal("b-1", "aaa", occurrence=2),
                seal("b-2", "aaa", occurrence=2),
            ),
        )

    def test_a_hash_sealed_with_and_without_an_occurrence_is_refused(self):
        self.assert_refused(
            "hash 'aaa' is sealed twice",
            recorded=record(
                DOC_TEXT,
                seal("b-1", "aaa"),
                seal("b-2", "aaa", occurrence=2),
            ),
        )

    def test_a_seal_with_a_bad_occurrence_is_refused(self):
        for bad in (0, -1, "2", True):
            self.assert_refused(
                "occurrence is not a positive whole number",
                recorded=record(DOC_TEXT, seal("b-1", "aaa", occurrence=bad)),
            )

    def test_a_seal_with_an_empty_field_is_refused(self):
        self.assert_refused(
            "empty field", recorded=record(DOC_TEXT, seal("b-1", ""))
        )

    def test_a_block_sealed_twice_is_refused(self):
        self.assert_refused(
            "block 'b-1' is sealed twice",
            recorded=record(DOC_TEXT, seal("b-1", "aaa"), seal("b-1", "bbb")),
        )

    def test_a_hash_sealed_twice_is_refused(self):
        self.assert_refused(
            "hash 'aaa' is sealed twice",
            recorded=record(DOC_TEXT, seal("b-1", "aaa"), seal("b-2", "aaa")),
        )


class NoSummary(unittest.TestCase):
    """A fixture tree whose failing runs write no step summary unless the case sets one.

    `Validate` sets `$GITHUB_STEP_SUMMARY` for the step, so without this every case that
    makes the guard fail would append its fixture's diff to the real run's summary.
    """

    def setUp(self):
        held = os.environ.pop(check.STEP_SUMMARY, None)
        if held is not None:
            self.addCleanup(os.environ.__setitem__, check.STEP_SUMMARY, held)

    @contextlib.contextmanager
    def step_summary(self, path):
        """Run with `$GITHUB_STEP_SUMMARY` set to `path`, and put the environment back."""
        held = os.environ.get(check.STEP_SUMMARY)
        os.environ[check.STEP_SUMMARY] = str(path)
        try:
            yield
        finally:
            if held is None:
                os.environ.pop(check.STEP_SUMMARY, None)
            else:
                os.environ[check.STEP_SUMMARY] = held


class Pin(NoSummary):
    def setUp(self):
        super().setUp()
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = pathlib.Path(self.temporary.name)
        self.write(check.DOC, DOC_TEXT)
        self.write(check.RECORD, SOUND)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def assert_refused(self, expected):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            result = check.main(self.root)
        self.assertIsInstance(result, str, result)
        self.assertIn(expected, output.getvalue() + result)

    def run_main(self, today=None):
        """What the check writes to each stream, and what it returns."""
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = check.main(self.root, today=today)
        return stdout.getvalue(), stderr.getvalue(), result

    def test_a_pinned_tree_passes(self):
        self.write(check.STATE, state(SOUND))
        self.assertEqual(check.main(self.root), 0)

    def test_a_record_that_moved_is_refused(self):
        self.write(check.STATE, state(SOUND))
        self.write(check.RECORD, SOUND.replace("Another", "A second"))
        self.assert_refused("the record has moved since it was pinned")

    def test_a_state_that_pins_no_key_is_refused(self):
        self.write(check.STATE, "artifact %s\nrevision 28\n" % ARTIFACT_ID)
        self.assert_refused("pins no record")

    def test_a_revision_that_is_not_a_number_is_refused(self):
        self.write(check.STATE, state(SOUND, revision="newest"))
        self.assert_refused("is not a number")

    def test_a_record_that_is_not_a_digest_is_refused(self):
        self.write(check.STATE, state(SOUND, digest="abc"))
        self.assert_refused("is not a sha256 digest")

    def test_a_state_line_that_is_not_a_pair_is_refused(self):
        self.write(check.STATE, state(SOUND) + "loose words here\n")
        self.assert_refused("is not `<key> <value>`")

    def link_record(self):
        """The record replaced by a symlink to a file beside it, or a skip."""
        target = self.root / "target.md"
        target.write_bytes(SOUND.encode("utf-8"))
        link = self.root / check.RECORD
        link.unlink()
        try:
            link.symlink_to(target)
        except OSError as error:
            self.skipTest(f"this filesystem cannot make a symlink: {error}")

    def test_a_symlinked_copy_is_refused(self):
        self.link_record()
        self.write(check.STATE, state(SOUND))
        self.assert_refused("is a symlink")

    def test_a_symlinked_copy_is_annotated_on_the_file(self):
        """A link is refused before a line is read, so the copy itself is the place."""
        self.link_record()
        self.write(check.STATE, state(SOUND))
        path = self.root / "summary.md"
        with self.step_summary(path):
            stdout, stderr, result = self.run_main()
        self.assertIsInstance(result, str, result)
        self.assertIn(f"::error file={check.RECORD}::", stdout)
        self.assertIn("is a symlink", stdout)
        written = path.read_text(encoding="utf-8")
        self.assertIn("is a symlink", written)
        self.assertIn("1 fault(s) in all: 1 annotated as errors", written)
        self.assertIn("no diff", stderr)

    def test_a_doc_that_is_not_text_is_refused(self):
        (self.root / check.DOC).write_bytes(b"\xff")
        self.write(check.STATE, state(SOUND))
        self.assert_refused("is not UTF-8 text")

    def test_a_copy_that_is_not_utf8_is_annotated_on_the_file(self):
        """The bytes never became lines, so the file is named rather than one of them."""
        (self.root / check.RECORD).write_bytes(b"\xff")
        self.write(check.STATE, state(SOUND))
        path = self.root / "summary.md"
        with self.step_summary(path):
            stdout, stderr, result = self.run_main()
        self.assertIsInstance(result, str, result)
        self.assertIn(f"::error file={check.RECORD}::", stdout)
        self.assertIn("is not UTF-8 text", stdout)
        written = path.read_text(encoding="utf-8")
        self.assertIn("is not UTF-8 text", written)
        self.assertIn("no diff", stderr)

    def test_an_unreadable_copy_is_annotated_on_the_file(self):
        """A path that is not a file has no line to point at, and still names itself."""
        self.write(check.STATE, state(SOUND))
        doc = self.root / check.DOC
        doc.unlink()
        doc.mkdir()
        path = self.root / "summary.md"
        with self.step_summary(path):
            stdout, stderr, result = self.run_main()
        self.assertIsInstance(result, str, result)
        self.assertIn(f"::error file={check.DOC}::", stdout)
        self.assertIn("cannot read the runbook's copies", stdout)
        self.assertIn(check.DOC, stdout)
        written = path.read_text(encoding="utf-8")
        self.assertIn("cannot read the runbook's copies", written)
        self.assertIn("no diff", stderr)

    def test_the_divergent_line_is_annotated(self):
        self.write(check.STATE, state(SOUND))
        self.write(check.DOC, DOC_TEXT.replace("Another", "A second"))
        stdout, _, _ = self.run_main()
        self.assertIn(f"::error file={check.DOC},line=5,col=1::", stdout)
        self.assertIn("A second step.", stdout)

    def test_an_extra_doc_line_is_annotated_at_that_line(self):
        self.write(check.STATE, state(SOUND))
        self.write(check.DOC, DOC_TEXT + "A step too far.\n")
        stdout, _, _ = self.run_main()
        self.assertIn(f"::error file={check.DOC},line=6,col=1::", stdout)
        self.assertIn("A step too far.", stdout)

    def test_a_doc_that_ends_early_has_no_line_to_annotate(self):
        self.write(check.STATE, state(SOUND))
        self.write(check.DOC, "# Runbook\n\nA step.\n")
        stdout, stderr, _ = self.run_main()
        self.assertNotIn("::error", stdout)
        self.assertIn("ends at line 3", stderr)

    def test_the_annotation_escapes_a_percent(self):
        self.write(check.STATE, state(SOUND))
        self.write(check.DOC, DOC_TEXT.replace("Another step.", "A 100% step."))
        stdout, _, _ = self.run_main()
        self.assertIn("A 100%25 step.", stdout)
        self.assertNotIn("A 100% step.", stdout)

    def test_an_agreeing_tree_emits_no_annotation(self):
        self.write(check.STATE, state(SOUND))
        stdout, _, result = self.run_main()
        self.assertEqual(result, 0)
        self.assertNotIn("::error", stdout)

    def test_a_failing_run_is_captured_rather_than_printed(self):
        self.write(check.STATE, state(SOUND))
        self.write(check.DOC, DOC_TEXT.replace("Another", "A second"))
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            result, output = agreed(self.root)
        self.assertIsInstance(result, str, result)
        self.assertIn("::error", output)
        self.assertEqual(printed.getvalue(), "")

    def test_a_refused_seal_is_annotated_at_its_line(self):
        self.write(check.STATE, state(SOUND))
        self.write(check.RECORD, record(DOC_TEXT, seal("b-1", "aaa"), raw_seal("not json")))
        stdout, _, _ = self.run_main()
        self.assertIn(f"::error file={check.RECORD},line=8,col=1::", stdout)
        self.assertIn("the seal is not one JSON object", stdout)

    def test_a_record_without_seals_is_annotated_at_its_last_line(self):
        self.write(check.STATE, state(SOUND))
        self.write(check.RECORD, DOC_TEXT)
        stdout, _, _ = self.run_main()
        self.assertIn(f"::error file={check.RECORD},line=5,col=1::", stdout)
        self.assertIn("carries no app seal lines", stdout)

    def test_a_state_line_that_is_not_a_pair_is_annotated_at_its_line(self):
        self.write(check.STATE, state(SOUND) + "loose words here\n")
        stdout, _, _ = self.run_main()
        self.assertIn(f"::error file={check.STATE},line=5,col=1::", stdout)
        self.assertIn("is not `<key> <value>`", stdout)

    def test_a_revision_that_is_not_a_number_is_annotated_at_its_line(self):
        self.write(check.STATE, state(SOUND, revision="newest"))
        stdout, _, _ = self.run_main()
        self.assertIn(f"::error file={check.STATE},line=2,col=1::", stdout)
        self.assertIn("is not a number", stdout)

    def test_a_record_that_moved_is_annotated_at_its_pin_line(self):
        self.write(check.STATE, state(SOUND))
        self.write(check.RECORD, SOUND.replace("Another", "A second"))
        stdout, _, _ = self.run_main()
        self.assertIn(f"::error file={check.STATE},line=3,col=1::", stdout)
        self.assertIn("the record has moved since it was pinned", stdout)

    def test_a_divergence_prints_the_whole_diff(self):
        self.write(check.STATE, state(SOUND))
        self.write(check.DOC, DOC_TEXT.replace("Another", "A second"))
        _, stderr, _ = self.run_main()
        self.assertIn(f"--- {check.DOC}", stderr)
        self.assertIn(f"+++ {check.RECORD}", stderr)
        self.assertIn("-A second step.", stderr)
        self.assertIn("+Another step.", stderr)

    def test_the_diff_shows_the_changes_past_the_annotation_cap(self):
        body = "".join(f"Step {number}.\n" for number in range(1, 16))
        sound = record(body, seal("b-1", "aaa"))
        self.write(check.STATE, state(sound))
        self.write(check.RECORD, sound)
        self.write(check.DOC, "".join(f"Changed {number}.\n" for number in range(1, 16)))
        stdout, stderr, _ = self.run_main()
        self.assertEqual(stdout.count("::error"), check.ANNOTATION_BUDGET)
        self.assertIn("-Changed 15.", stderr)
        self.assertIn("+Step 15.", stderr)

    def test_a_moved_pin_alone_prints_no_diff(self):
        self.write(check.STATE, state(SOUND, digest="0" * 64))
        _, stderr, _ = self.run_main()
        self.assertIn("the record has moved since it was pinned", stderr)
        self.assertNotIn("--- ", stderr)
        self.assertNotIn(f"the whole difference between {check.DOC}", stderr)

    def test_a_block_sealed_twice_is_annotated_at_the_second_line(self):
        self.write(check.STATE, state(SOUND))
        self.write(
            check.RECORD,
            record(DOC_TEXT, seal("b-1", "aaa"), seal("b-1", "bbb")),
        )
        stdout, _, _ = self.run_main()
        self.assertIn(f"::error file={check.RECORD},line=8,col=1::", stdout)
        self.assertIn("block 'b-1' is sealed twice", stdout)

    def test_a_seal_that_is_not_base64_is_annotated_at_its_line(self):
        self.write(check.STATE, state(SOUND))
        self.write(
            check.RECORD,
            record(DOC_TEXT, seal("b-1", "aaa"), '[//]: # "fb-suggestion: a=b="'),
        )
        stdout, _, _ = self.run_main()
        self.assertIn(f"::error file={check.RECORD},line=8,col=1::", stdout)
        self.assertIn("not base64 text", stdout)

    def test_a_seal_with_an_empty_field_is_annotated_at_its_line(self):
        self.write(check.STATE, state(SOUND))
        self.write(check.RECORD, record(DOC_TEXT, seal("b-1", "aaa"), seal("b-2", "")))
        stdout, _, _ = self.run_main()
        self.assertIn(f"::error file={check.RECORD},line=8,col=1::", stdout)
        self.assertIn("empty field", stdout)

    def test_a_hash_sealed_twice_is_annotated_at_its_line(self):
        self.write(check.STATE, state(SOUND))
        self.write(
            check.RECORD,
            record(DOC_TEXT, seal("b-1", "aaa"), seal("b-2", "aaa")),
        )
        stdout, _, _ = self.run_main()
        self.assertIn(f"::error file={check.RECORD},line=8,col=1::", stdout)
        self.assertIn("hash 'aaa' is sealed twice", stdout)

    def test_a_state_key_pinned_twice_is_annotated_at_its_line(self):
        self.write(check.STATE, state(SOUND) + f"artifact {ARTIFACT_ID}\n")
        stdout, _, _ = self.run_main()
        self.assertIn(f"::error file={check.STATE},line=5,col=1::", stdout)
        self.assertIn("artifact is pinned twice", stdout)

    def test_a_missing_key_is_annotated_on_the_file(self):
        self.write(check.STATE, f"artifact {ARTIFACT_ID}\nrevision 28\n")
        stdout, _, _ = self.run_main()
        self.assertIn(f"::error file={check.STATE}::", stdout)
        self.assertIn("pins no record", stdout)

    def test_a_malformed_artifact_id_is_annotated_at_its_line(self):
        self.write(check.STATE, state(SOUND, artifact="not-an-id"))
        stdout, _, _ = self.run_main()
        self.assertIn(f"::error file={check.STATE},line=1,col=1::", stdout)
        self.assertIn("is not an artifact id", stdout)

    def test_a_record_that_is_not_a_digest_is_annotated_at_its_line(self):
        self.write(check.STATE, state(SOUND, digest="abc"))
        stdout, _, _ = self.run_main()
        self.assertIn(f"::error file={check.STATE},line=3,col=1::", stdout)
        self.assertIn("is not a sha256 digest", stdout)

    def test_every_divergent_doc_line_is_annotated(self):
        self.write(check.STATE, state(SOUND))
        self.write(
            check.DOC,
            DOC_TEXT.replace("A step.", "A change.").replace(
                "Another step.", "A second change."
            ),
        )
        stdout, _, _ = self.run_main()
        self.assertIn(f"::error file={check.DOC},line=3,col=1::", stdout)
        self.assertIn(f"::error file={check.DOC},line=5,col=1::", stdout)
        self.assertIn("A change.", stdout)
        self.assertIn("A second change.", stdout)

    def test_an_inserted_line_annotates_only_that_line(self):
        body = "".join(f"Step {number}.\n" for number in range(1, 41))
        sound = record(body, seal("b-1", "aaa"))
        self.write(check.STATE, state(sound))
        self.write(check.RECORD, sound)
        self.write(check.DOC, "A step that comes first.\n" + body)
        stdout, _, _ = self.run_main()
        self.assertEqual(stdout.count("::error"), 1, stdout)
        self.assertIn(f"::error file={check.DOC},line=1,col=1::", stdout)
        self.assertIn("delete", stdout)

    def test_the_annotation_quotes_the_record_line_to_copy(self):
        self.write(check.STATE, state(SOUND))
        self.write(check.DOC, DOC_TEXT.replace("Another", "A second"))
        stdout, _, _ = self.run_main()
        self.assertIn("copy 'Another step.' over 'A second step.'", stdout)

    def test_a_trailing_space_is_marked_in_the_annotation(self):
        self.write(check.STATE, state(SOUND))
        self.write(check.DOC, DOC_TEXT.replace("A step.", "A step. "))
        stdout, _, _ = self.run_main()
        self.assertIn("'A step.·'", stdout)
        self.assertIn("only in whitespace", stdout)

    def test_a_tab_is_named_in_the_log(self):
        self.write(check.STATE, state(SOUND))
        self.write(check.DOC, DOC_TEXT.replace("A step.", "A\tstep."))
        _, stderr, _ = self.run_main()
        self.assertIn("only in whitespace", stderr)
        self.assertIn("'A\\tstep.'", stderr)

    def fifteen_changed_lines(self, recorded=None):
        """A record of fifteen lines and a doc whose fifteen lines all changed."""
        body = "".join(f"Step {number}.\n" for number in range(1, 16))
        sound = record(body, seal("b-1", "aaa"))
        self.write(check.STATE, state(sound, recorded=recorded))
        self.write(check.RECORD, sound)
        self.write(check.DOC, "".join(f"Changed {number}.\n" for number in range(1, 16)))

    def test_the_errors_stop_short_of_the_step_limit(self):
        """Three of GitHub's ten errors are the runner's: this guard, the self-test,
        the step.
        """
        self.assertGreaterEqual(check.HEADROOM, 3)
        self.assertEqual(check.ANNOTATION_BUDGET, check.STEP_LIMIT - check.HEADROOM)
        self.fifteen_changed_lines()
        stdout, stderr, _ = self.run_main()
        self.assertEqual(stdout.count("::error"), check.STEP_LIMIT - check.HEADROOM)
        self.assertIn(f"::error file={check.DOC},line=7,col=1::", stdout)
        self.assertNotIn("left out of the annotations", stderr)

    def test_the_doc_lines_past_the_errors_go_out_as_notices(self):
        """Notices are a level of their own, so the eighth line is still pointed at."""
        self.fifteen_changed_lines()
        stdout, stderr, _ = self.run_main()
        self.assertEqual(stdout.count("::notice"), 15 - check.ANNOTATION_BUDGET)
        self.assertIn(f"::notice file={check.DOC},line=8,col=1::", stdout)
        self.assertIn(f"::notice file={check.DOC},line=15,col=1::", stdout)
        self.assertNotIn("left out of the annotations", stderr)
        self.assertIn(
            f"{15 - check.ANNOTATION_BUDGET} doc line(s) past this guard's "
            f"{check.ANNOTATION_BUDGET} errors",
            stderr,
        )

    def test_the_notices_stop_at_the_limit_of_their_own_level(self):
        """GitHub keeps ten notices a step too, so the rest is counted in the log."""
        body = "".join(f"Step {number}.\n" for number in range(1, 26))
        sound = record(body, seal("b-1", "aaa"))
        self.write(check.STATE, state(sound))
        self.write(check.RECORD, sound)
        self.write(check.DOC, "".join(f"Changed {number}.\n" for number in range(1, 26)))
        stdout, stderr, _ = self.run_main()
        self.assertEqual(stdout.count("::error"), check.ANNOTATION_BUDGET)
        self.assertEqual(stdout.count("::notice"), check.NOTICE_LIMIT)
        left = 25 - check.ANNOTATION_BUDGET - check.NOTICE_LIMIT
        self.assertIn(f"{left} fault(s) left out of the annotations", stderr)

    def test_a_moved_pin_is_annotated_ahead_of_a_wide_divergence(self):
        """The pin says the record is not the artifact's text, so it cannot wait on the
        diff.
        """
        self.fifteen_changed_lines()
        record = (self.root / check.RECORD).read_text(encoding="utf-8")
        self.write(check.STATE, state(record, digest="0" * 64))
        stdout, stderr, _ = self.run_main()
        errors = [line for line in stdout.splitlines() if "::error" in line]
        self.assertEqual(len(errors), check.ANNOTATION_BUDGET)
        self.assertIn(f"file={check.STATE},line=3", errors[0])
        self.assertIn("the record has moved since it was pinned", errors[0])
        self.assertEqual(stdout.count("::notice"), 15 - (check.ANNOTATION_BUDGET - 1))
        self.assertNotIn("left out of the annotations", stderr)

    def test_a_bad_state_line_is_annotated_ahead_of_a_wide_divergence(self):
        """A state that cannot be read is refused before the runbook's lines get a slot."""
        self.fifteen_changed_lines()
        pin = (self.root / check.STATE).read_text(encoding="utf-8")
        self.write(check.STATE, pin + "loose words here\n")
        stdout, stderr, _ = self.run_main()
        errors = [line for line in stdout.splitlines() if "::error" in line]
        self.assertEqual(len(errors), check.ANNOTATION_BUDGET)
        self.assertIn(f"file={check.STATE},line=5", errors[0])
        self.assertIn("is not `<key> <value>`", errors[0])
        self.assertEqual(stdout.count("::notice"), 15 - (check.ANNOTATION_BUDGET - 1))
        self.assertNotIn("left out of the annotations", stderr)

    def test_a_refused_seal_is_annotated_ahead_of_a_wide_divergence(self):
        """The record's own seal is the fault; the doc lines fill
        what the budget has left.
        """
        body = "".join(f"Step {number}.\n" for number in range(1, 16))
        broken = record(body, seal("b-1", "aaa"), raw_seal("not json"))
        self.write(check.RECORD, broken)
        self.write(check.STATE, state(broken))
        self.write(check.DOC, "".join(f"Changed {number}.\n" for number in range(1, 16)))
        stdout, stderr, _ = self.run_main()
        errors = [line for line in stdout.splitlines() if "::error" in line]
        self.assertEqual(len(errors), check.ANNOTATION_BUDGET)
        self.assertIn(f"file={check.RECORD},line=18", errors[0])
        self.assertIn("the seal is not one JSON object", errors[0])
        self.assertEqual(stdout.count("::notice"), 15 - (check.ANNOTATION_BUDGET - 1))
        self.assertNotIn("left out of the annotations", stderr)

    def test_a_pin_warning_takes_no_error_slot(self):
        """A `::warning` is counted apart from errors, so it costs the doc lines nothing."""
        self.fifteen_changed_lines(recorded="2026-11-01")
        stdout, stderr, _ = self.run_main(today=datetime.date(2026, 12, 5))
        self.assertIn("::warning", stdout)
        self.assertEqual(stdout.count("::error"), check.ANNOTATION_BUDGET)
        self.assertEqual(stdout.count("::notice"), 15 - check.ANNOTATION_BUDGET)
        self.assertIn(f"past the {check.PIN_AGE_DAYS} days", stdout)
        self.assertNotIn("left out of the annotations", stderr)

    def test_the_divergence_is_written_to_the_step_summary(self):
        """The count and the whole diff outlive the cap, the fifteenth line included."""
        self.fifteen_changed_lines()
        path = self.root / "summary.md"
        with self.step_summary(path):
            self.run_main()
        written = path.read_text(encoding="utf-8")
        self.assertIn(f"15 line(s) of {check.DOC} differ", written)
        self.assertIn(
            f"{check.ANNOTATION_BUDGET} annotated as errors, "
            f"{15 - check.ANNOTATION_BUDGET} as notices, 0 left to the log",
            written,
        )
        self.assertIn("```diff", written)
        self.assertEqual(written.count("-Changed "), 15)
        self.assertIn("+Step 15.", written)
        # Every line reached an annotation, so there is nothing to mark.
        self.assertNotIn(check.MARK, written)

    def test_the_doc_lines_no_annotation_holds_are_marked_in_the_step_summary(self):
        """Eight lines past the errors and the notices: the page says
        which of them they are.
        """
        body = "".join(f"Step {number}.\n" for number in range(1, 26))
        sound = record(body, seal("b-1", "aaa"))
        self.write(check.STATE, state(sound))
        self.write(check.RECORD, sound)
        self.write(check.DOC, "".join(f"Changed {number}.\n" for number in range(1, 26)))
        path = self.root / "summary.md"
        with self.step_summary(path):
            self.run_main()
        written = path.read_text(encoding="utf-8")
        unheld = check.ANNOTATION_BUDGET + check.NOTICE_LIMIT + 1
        self.assertEqual(
            [line for line in written.splitlines() if check.MARK in line],
            [f"-Changed {number}.{check.MARK}" for number in range(unheld, 26)],
        )
        self.assertIn(f"`{check.MARK.strip()}` marks a doc line no annotation holds", written)
        # The count names both where those lines went, so the page's marks and the log are
        # not read as two separate sets of lines.
        left = 25 - check.ANNOTATION_BUDGET - check.NOTICE_LIMIT
        self.assertIn(
            f"{left} left to the log, {left} of them marked in the summary's diff", written
        )

    def test_a_fault_the_notices_cannot_hold_does_not_shift_the_marks(self):
        """The marks start after the notices, not seven-plus-ten of the guard's faults."""
        body = "".join(f"Step {number}.\n" for number in range(1, 26))
        sound = record(body, seal("b-1", "aaa"))
        # Eight state lines the guard cannot read: seven take the errors, and the eighth
        # sits in the notice range where no notice can hold it, since only doc lines are
        # promoted there. Counting the marks from that position would start them on the
        # tenth doc line, which already has a notice.
        loose = "".join(f"loose words {number}\n" for number in range(1, 9))
        self.write(check.STATE, state(sound) + loose)
        self.write(check.RECORD, sound)
        self.write(check.DOC, "".join(f"Changed {number}.\n" for number in range(1, 26)))
        path = self.root / "summary.md"
        with self.step_summary(path):
            stdout, stderr, _ = self.run_main()
        written = path.read_text(encoding="utf-8")
        self.assertEqual(stdout.count("::error"), check.ANNOTATION_BUDGET)
        self.assertEqual(stdout.count("::notice"), check.NOTICE_LIMIT)
        # The ten notices hold doc lines 1 to 10, so the marks start on line 11.
        unheld = check.NOTICE_LIMIT + 1
        self.assertEqual(
            [line for line in written.splitlines() if check.MARK in line],
            [f"-Changed {number}.{check.MARK}" for number in range(unheld, 26)],
        )
        # Eight state faults and twenty-five doc lines: seven errors, ten notices, sixteen
        # left to the log, and the fifteen doc lines among them are the ones marked.
        self.assertIn(
            f"16 left to the log, {25 - check.NOTICE_LIMIT} of them marked in the "
            "summary's diff",
            written,
        )
        self.assertIn("16 fault(s) left out of the annotations", stderr)

    def test_the_mark_follows_the_hunk_headers_not_the_line_order(self):
        """The lines the copies share split the diff, so a mark's line
        comes from its hunk.
        """
        body = "".join(f"Step {number}.\n" for number in range(1, 41))
        sound = record(body, seal("b-1", "aaa"))
        self.write(check.STATE, state(sound))
        self.write(check.RECORD, sound)
        self.write(
            check.DOC,
            "".join(
                f"Step {number}.\n" if 21 <= number <= 28 else f"Changed {number}.\n"
                for number in range(1, 41)
            ),
        )
        path = self.root / "summary.md"
        with self.step_summary(path):
            self.run_main()
        written = path.read_text(encoding="utf-8")
        changed = [number for number in range(1, 41) if not 21 <= number <= 28]
        held = check.ANNOTATION_BUDGET + check.NOTICE_LIMIT
        self.assertEqual(
            [line for line in written.splitlines() if check.MARK in line],
            [f"-Changed {number}.{check.MARK}" for number in changed[held:]],
        )
        # Eight shared lines split the diff, so lines 29 to 40 sit in a second hunk that
        # starts at doc line 26 rather than where the diff's earlier lines left off.
        self.assertIn("@@ -26,", written)
        self.assertIn(f"-Changed 29.{check.MARK}", written)

    def test_the_log_says_what_the_step_summary_got(self):
        """One plain line, so the log alone shows the write happened and what it holds."""
        self.fifteen_changed_lines()
        path = self.root / "summary.md"
        with self.step_summary(path):
            _, stderr, _ = self.run_main()
        written = path.read_bytes()
        lines = [line for line in stderr.splitlines() if line.startswith("step summary:")]
        self.assertEqual(len(lines), 1, stderr)
        self.assertIn(str(path), lines[0])
        self.assertIn(f"{len(written)} byte(s)", lines[0])
        self.assertIn(f"15 line(s) of {check.DOC} differ from {check.RECORD}", lines[0])
        self.assertIn(f"{check.ANNOTATION_BUDGET} annotated as errors", lines[0])
        self.assertIn(f"{15 - check.ANNOTATION_BUDGET} as notices", lines[0])
        self.assertIn("0 left to the log", lines[0])
        self.assertIn("the whole diff", lines[0])
        self.assertNotIn("::notice", stderr)

    def test_an_agreeing_run_writes_no_step_summary(self):
        self.write(check.STATE, state(SOUND))
        path = self.root / "summary.md"
        with self.step_summary(path):
            _, stderr, _ = self.run_main()
        self.assertFalse(path.exists())
        self.assertNotIn("step summary:", stderr)

    def test_a_state_only_failure_writes_the_step_summary(self):
        """No diff to draw, so the summary names the problem rather than standing empty."""
        self.write(check.STATE, state(SOUND, digest="0" * 64))
        path = self.root / "summary.md"
        with self.step_summary(path):
            _, stderr, result = self.run_main()
        self.assertIsInstance(result, str, result)
        written = path.read_text(encoding="utf-8")
        self.assertIn("1 problem(s)", written)
        self.assertIn("the record has moved since it was pinned", written)
        self.assertNotIn("```diff", written)
        self.assertIn("no diff", stderr)

    def test_a_state_fault_beside_a_divergence_is_listed_in_the_summary(self):
        """The pin's fault is annotated first, named beside the diff and
        counted in the log.
        """
        self.fifteen_changed_lines()
        recorded = (self.root / check.RECORD).read_text(encoding="utf-8")
        self.write(check.STATE, state(recorded, digest="0" * 64))
        path = self.root / "summary.md"
        with self.step_summary(path):
            stdout, stderr, _ = self.run_main()
        written = path.read_text(encoding="utf-8")
        self.assertIn("The problems no diff carries:", written)
        self.assertIn("the record has moved since it was pinned", written)
        # The pin took one of the errors, and every doc line still had a level to go to.
        self.assertEqual(stdout.count("::notice"), 15 - (check.ANNOTATION_BUDGET - 1))
        self.assertNotIn("left out of the annotations", stderr)

    def test_a_step_summary_that_cannot_be_written_is_only_a_warning(self):
        self.write(check.STATE, state(SOUND))
        self.write(check.DOC, DOC_TEXT.replace("Another", "A second"))
        path = self.root / "summary"
        path.mkdir()
        with self.step_summary(path):
            stdout, stderr, result = self.run_main()
        self.assertIsInstance(result, str, result)
        self.assertIn("cannot write the step summary", stderr)
        self.assertNotIn("step summary: appended", stderr)

    def test_a_pin_inside_the_interval_is_quiet(self):
        self.write(check.STATE, state(SOUND, recorded="2026-11-01"))
        stdout, stderr, result = self.run_main(today=datetime.date(2026, 12, 1))
        self.assertEqual(result, 0, stderr)
        self.assertNotIn("::warning", stdout)
        self.assertNotIn("WARN:", stderr)

    def test_a_pin_exactly_at_the_interval_is_still_quiet(self):
        self.write(
            check.STATE,
            state(SOUND, recorded="2026-11-01"),
        )
        stdout, stderr, result = self.run_main(
            today=datetime.date(2026, 11, 1) + datetime.timedelta(days=check.PIN_AGE_DAYS)
        )
        self.assertEqual(result, 0, stderr)
        self.assertNotIn("::warning", stdout)

    def test_a_pin_past_the_interval_warns_without_failing(self):
        self.write(check.STATE, state(SOUND, recorded="2026-11-01"))
        later = datetime.date(2026, 11, 1) + datetime.timedelta(
            days=check.PIN_AGE_DAYS + 1
        )
        stdout, stderr, result = self.run_main(today=later)
        self.assertEqual(result, 0, stderr)
        self.assertIn(f"::warning file={check.STATE},line=4,col=1::", stdout)
        self.assertIn("31 days ago", stdout)
        self.assertIn("--live", stdout)
        self.assertIn("WARN:", stderr)

    def test_a_pin_at_the_longest_interval_still_only_warns(self):
        """The last day of the long interval is still a warning, not a refusal."""
        self.write(check.STATE, state(SOUND, recorded="2026-11-01"))
        later = datetime.date(2026, 11, 1) + datetime.timedelta(
            days=check.PIN_MAX_AGE_DAYS
        )
        stdout, stderr, result = self.run_main(today=later)
        self.assertEqual(result, 0, stderr)
        self.assertIn("::warning", stdout)
        self.assertNotIn("::error", stdout)

    def test_a_pin_past_the_longest_interval_is_refused(self):
        """An unread pin stops the run on the state's line, not only the log."""
        self.write(check.STATE, state(SOUND, recorded="2026-11-01"))
        later = datetime.date(2026, 11, 1) + datetime.timedelta(
            days=check.PIN_MAX_AGE_DAYS + 1
        )
        stdout, stderr, result = self.run_main(today=later)
        self.assertIsInstance(result, str, result)
        self.assertIn(
            f"past the {check.PIN_MAX_AGE_DAYS} days this check allows", stderr
        )
        self.assertIn("91 days ago", stderr)
        self.assertIn(f"::error file={check.STATE},line=4,col=1::", stdout)
        self.assertNotIn("::warning", stdout)

    def test_a_pin_dated_after_today_is_refused(self):
        self.write(check.STATE, state(SOUND, recorded="2026-12-02"))
        stdout, stderr, result = self.run_main(today=datetime.date(2026, 12, 1))
        self.assertIsInstance(result, str, result)
        self.assertIn("after today", stderr)
        self.assertIn(f"::error file={check.STATE},line=4,col=1::", stdout)

    def test_a_recorded_date_that_is_not_shaped_like_one_is_refused(self):
        self.write(check.STATE, state(SOUND, recorded="2026-12-04T10:27"))
        stdout, stderr, _ = self.run_main()
        self.assertIn("is not a date written YYYY-MM-DD", stderr)
        self.assertIn(f"::error file={check.STATE},line=4,col=1::", stdout)

    def test_a_recorded_date_that_is_no_day_is_refused(self):
        self.write(check.STATE, state(SOUND, recorded="2026-13-01"))
        stdout, stderr, _ = self.run_main()
        self.assertIn("is not a date written YYYY-MM-DD", stderr)
        self.assertIn(f"::error file={check.STATE},line=4,col=1::", stdout)

    def test_a_state_that_pins_no_date_is_refused(self):
        digest = hashlib.sha256(SOUND.encode("utf-8")).hexdigest()
        self.write(
            check.STATE, f"artifact {ARTIFACT_ID}\nrevision 28\nrecord {digest}\n"
        )
        self.assert_refused("pins no recorded")


class Live(NoSummary):
    """The mode that holds the record and the pin to a read of the doc itself."""

    def setUp(self):
        super().setUp()
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = pathlib.Path(self.temporary.name)
        self.write(check.DOC, DOC_TEXT)
        self.write(check.RECORD, SOUND)
        self.write(check.STATE, state(SOUND))

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def run_live(self, text, revision="28", today=None):
        """What a live read writes to each stream, and what it returns."""
        live = str(self.write("live.md", text))
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = check.main(
                self.root, live=live, revision=revision, today=today
            )
        return stdout.getvalue(), stderr.getvalue(), result

    def test_the_doc_at_the_pinned_revision_passes(self):
        _, stderr, result = self.run_live(SOUND)
        self.assertEqual(result, 0, stderr)

    def test_a_current_read_of_a_stale_pin_asks_for_todays_date(self):
        self.write(check.STATE, state(SOUND, recorded="2026-11-01"))
        stdout, stderr, result = self.run_live(SOUND, today=datetime.date(2026, 12, 2))
        self.assertEqual(result, 0, stderr)
        self.assertIn("::warning", stdout)
        self.assertIn("this read is current", stdout)
        self.assertIn("record 2026-12-02", stdout)

    def test_a_current_read_past_the_longest_interval_is_refused_for_the_date(self):
        """The record is current, so the date is the only line to write: it still stops."""
        self.write(check.STATE, state(SOUND, recorded="2026-11-01"))
        later = datetime.date(2026, 11, 1) + datetime.timedelta(
            days=check.PIN_MAX_AGE_DAYS + 1
        )
        stdout, stderr, result = self.run_live(SOUND, today=later)
        self.assertIsInstance(result, str, result)
        self.assertIn("this read is current", stderr)
        self.assertIn(f"record {later.isoformat()}", stderr)
        self.assertIn(f"::error file={check.STATE},line=4,col=1::", stdout)

    def test_a_read_without_the_seal_lines_is_read(self):
        _, stderr, result = self.run_live(DOC_TEXT)
        self.assertEqual(result, 0, stderr)

    def test_a_doc_that_moved_is_refused_with_a_diff(self):
        _, stderr, result = self.run_live(SOUND.replace("Another", "A second"))
        self.assertIsInstance(result, str, result)
        self.assertIn("not the text the doc serves at revision 28", stderr)
        self.assertIn("-Another step.", stderr)
        self.assertIn("+A second step.", stderr)

    def test_a_newer_revision_is_refused(self):
        _, stderr, result = self.run_live(SOUND, revision="29")
        self.assertIsInstance(result, str, result)
        self.assertIn("the doc is at revision 29", stderr)
        self.assertIn("pins 28", stderr)
        self.assertIn("text is unchanged", stderr)
        self.assertNotIn(f"the whole difference between {check.DOC}", stderr)

    def test_an_older_revision_is_refused(self):
        _, stderr, result = self.run_live(SOUND, revision="27")
        self.assertIsInstance(result, str, result)
        self.assertIn("older than", stderr)
        self.assertIn("reload the doc", stderr)
        self.assertNotIn(f"the whole difference between {check.DOC}", stderr)

    def test_a_live_revision_failure_writes_the_step_summary(self):
        """The text is the record's, so no diff; the summary still names the stale pin."""
        path = self.root / "summary.md"
        with self.step_summary(path):
            _, stderr, result = self.run_live(SOUND, revision="29")
        self.assertIsInstance(result, str, result)
        written = path.read_text(encoding="utf-8")
        self.assertIn("the doc is at revision 29", written)
        self.assertNotIn("```diff", written)
        self.assertIn("no diff", stderr)

    def test_a_live_text_failure_writes_its_diff_to_the_step_summary(self):
        path = self.root / "summary.md"
        with self.step_summary(path):
            _, stderr, result = self.run_live(SOUND.replace("Another", "A second"))
        self.assertIsInstance(result, str, result)
        written = path.read_text(encoding="utf-8")
        self.assertIn(
            f"The whole difference from {check.RECORD} to the live read", written
        )
        self.assertIn("-Another step.", written)
        self.assertIn("the whole diff", stderr)

    def test_a_revision_that_is_not_a_number_is_refused(self):
        _, stderr, result = self.run_live(SOUND, revision="newest")
        self.assertIsInstance(result, str, result)
        self.assertIn("is not a number", stderr)

    def test_a_live_read_without_a_revision_is_refused(self):
        live = str(self.write("live.md", SOUND))
        with contextlib.redirect_stdout(io.StringIO()):
            result = check.main(self.root, live=live)
        self.assertIsInstance(result, str, result)
        self.assertIn("together", result)

    def test_a_live_read_without_its_revision_is_annotated_on_the_guard(self):
        """No copy is wrong, so the file to open is the one that refused the command."""
        live = str(self.write("live.md", SOUND))
        path = self.root / "summary.md"
        stdout, stderr = io.StringIO(), io.StringIO()
        with self.step_summary(path), contextlib.redirect_stdout(
            stdout
        ), contextlib.redirect_stderr(stderr):
            result = check.main(self.root, live=live)
        self.assertIsInstance(result, str, result)
        self.assertIn(f"::error file={check.tool()}::", stdout.getvalue())
        self.assertIn("together", stdout.getvalue())
        written = path.read_text(encoding="utf-8")
        self.assertIn("together", written)
        self.assertIn("no diff", stderr.getvalue())

    def test_a_live_read_that_cannot_be_read_is_named(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = check.main(
                self.root, live=str(self.root / "missing.md"), revision="28"
            )
        self.assertIsInstance(result, str, result)
        self.assertIn("cannot read the live read", stderr.getvalue())

    def test_a_live_run_writes_nothing(self):
        before = (
            (self.root / check.RECORD).read_bytes(),
            (self.root / check.STATE).read_bytes(),
        )
        self.run_live(SOUND.replace("Another", "A second"))
        self.assertEqual(
            (
                (self.root / check.RECORD).read_bytes(),
                (self.root / check.STATE).read_bytes(),
            ),
            before,
        )


class Outline(NoSummary):
    """The mode that holds the record's seals to the live artifact's block outline."""

    def setUp(self):
        super().setUp()
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = pathlib.Path(self.temporary.name)
        self.write(check.DOC, DOC_TEXT)
        self.write(check.RECORD, SOUND)
        self.write(check.STATE, state(SOUND))

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def run_outline(self, text):
        """What an outline read writes to each stream, and what it returns."""
        path = str(self.write("outline.txt", text))
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = check.main(self.root, outline=path)
        return stdout.getvalue(), stderr.getvalue(), result

    def test_the_seals_resolve_to_the_outlines_blocks(self):
        stdout, stderr, result = self.run_outline(SOUND_OUTLINE)
        self.assertEqual(result, 0, stderr)
        self.assertIn("2 seal(s) resolve", stdout)

    def test_a_block_the_app_resealed_is_refused(self):
        """The text still agrees; only the seal's id names a block the outline has not."""
        self.assertEqual(check.compare(DOC_TEXT, SOUND).problems, [])
        stdout, stderr, result = self.run_outline(
            SOUND_OUTLINE.replace("id=b-2", "id=b-9")
        )
        self.assertIsInstance(result, str, result)
        self.assertIn("block 'b-2' is sealed in the record", stderr)
        self.assertIn(f"::error file={check.RECORD},line=8,col=1::", stdout)

    def test_a_block_the_app_renumbered_is_refused(self):
        _, stderr, result = self.run_outline(SOUND_OUTLINE.replace("bbb", "ddd"))
        self.assertIsInstance(result, str, result)
        self.assertIn("is sealed as 'bbb' but the live outline has 'ddd'", stderr)

    def test_a_block_with_no_id_of_its_own_is_named_by_its_hash(self):
        text = record(DOC_TEXT, seal("b-aaa", "aaa"))
        self.write(check.RECORD, text)
        self.write(check.STATE, state(text))
        stdout, stderr, result = self.run_outline(
            outline(
                block(0, "h1", "ccc", "# Runbook"),
                block(1, "paragraph", "aaa", "A step."),
            )
        )
        self.assertEqual(result, 0, stderr)
        self.assertIn("1 seal(s) resolve", stdout)

    def test_an_outline_without_its_count_is_refused(self):
        _, stderr, result = self.run_outline("  0 h1 ccc: # Runbook\n")
        self.assertIsInstance(result, str, result)
        self.assertIn("does not start with the number of blocks", stderr)

    def test_an_outline_that_counts_its_blocks_wrongly_is_refused(self):
        _, stderr, result = self.run_outline(
            outline(block(0, "h1", "ccc", "# Runbook"), declared=2)
        )
        self.assertIsInstance(result, str, result)
        self.assertIn("says 2 blocks and lists 1", stderr)

    def test_an_outline_line_that_is_not_a_block_is_refused(self):
        _, stderr, result = self.run_outline(SOUND_OUTLINE + "not a block\n")
        self.assertIsInstance(result, str, result)
        self.assertIn("is not one block", stderr)

    def test_an_outline_that_lists_a_block_twice_is_refused(self):
        repeated = outline(
            block(0, "h1", "ccc", "# Runbook"),
            block(1, "paragraph", "aaa", "A step.", named="b-1"),
            block(2, "paragraph", "bbb", "Another step.", named="b-1"),
        )
        _, stderr, result = self.run_outline(repeated)
        self.assertIsInstance(result, str, result)
        self.assertIn("gives block 'b-1' a second time", stderr)

    def test_the_outline_run_writes_nothing(self):
        before = (
            (self.root / check.RECORD).read_bytes(),
            (self.root / check.STATE).read_bytes(),
        )
        self.run_outline(SOUND_OUTLINE.replace("id=b-2", "id=b-9"))
        self.assertEqual(
            (
                (self.root / check.RECORD).read_bytes(),
                (self.root / check.STATE).read_bytes(),
            ),
            before,
        )

    def test_the_text_and_the_seals_are_read_together(self):
        live = str(self.write("live.md", SOUND))
        path = str(self.write("outline.txt", SOUND_OUTLINE))
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = check.main(self.root, live=live, revision="28", outline=path)
        self.assertEqual(result, 0, stderr.getvalue())
        self.assertIn("the doc's text is the record's", stdout.getvalue())
        self.assertIn("2 seal(s) resolve", stdout.getvalue())


class Committed(NoSummary):
    """The block outline committed beside the copies, which every run holds the seals to."""

    def setUp(self):
        super().setUp()
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = pathlib.Path(self.temporary.name)
        self.write(check.DOC, DOC_TEXT)
        self.write(check.RECORD, SOUND)
        self.hold(SOUND_OUTLINE)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def hold(self, text):
        """Commit one outline and pin its digest, as `pin-runbook.py` writes both."""
        self.write(check.OUTLINE, text)
        self.write(
            check.STATE,
            state(SOUND, outline=hashlib.sha256(text.encode("utf-8")).hexdigest()),
        )

    def run_tree(self):
        """What a run with no flags writes to each stream, and what it returns."""
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            result = check.main(self.root)
        return stdout.getvalue(), stderr.getvalue(), result

    def test_the_seals_resolve_to_the_committed_outline_on_every_run(self):
        stdout, stderr, result = self.run_tree()
        self.assertEqual(result, 0, stderr)
        self.assertIn(f"{check.DOC} and {check.RECORD} agree line for line", stdout)
        self.assertIn("2 seal(s) resolve", stdout)
        self.assertIn(check.OUTLINE, stdout)

    def test_an_outline_that_moved_alone_is_refused(self):
        self.write(check.OUTLINE, SOUND_OUTLINE.replace("bbb", "ddd"))
        stdout, stderr, result = self.run_tree()
        self.assertIsInstance(result, str, result)
        self.assertIn("has moved since it was pinned", stderr)
        self.assertIn(f"::error file={check.STATE},line=5,col=1::", stdout)

    def test_a_missing_outline_is_named(self):
        (self.root / check.OUTLINE).unlink()
        stdout, stderr, result = self.run_tree()
        self.assertIsInstance(result, str, result)
        self.assertIn("cannot read the committed outline", stderr)
        self.assertIn(f"::error file={check.OUTLINE}::", stdout)

    def test_a_seal_the_committed_outline_lacks_is_refused(self):
        self.hold(
            outline(
                block(0, "h1", "ccc", "# Runbook"),
                block(1, "paragraph", "aaa", "A step.", named="b-1"),
            )
        )
        _, stderr, result = self.run_tree()
        self.assertIsInstance(result, str, result)
        self.assertIn("block 'b-2' is sealed in the record", stderr)

    def test_a_state_that_pins_no_outline_reads_none(self):
        """A state written before the outline was committed still reads as it did."""
        self.write(check.STATE, state(SOUND))
        stdout, stderr, result = self.run_tree()
        self.assertEqual(result, 0, stderr)
        self.assertNotIn("seal(s) resolve", stdout)


class Repository(unittest.TestCase):
    def test_the_shipped_copies_agree(self):
        result, output = agreed(check.ROOT)
        self.assertEqual(result, 0, output)

    def test_a_failing_capture_posts_no_annotation(self):
        """`unittest` prints this capture into the log, so its commands must be inert."""
        with tempfile.TemporaryDirectory() as temporary:
            root = pathlib.Path(temporary)
            for name, text in (
                (check.DOC, DOC_TEXT.replace("Another", "A second")),
                (check.RECORD, SOUND),
                (check.STATE, state(SOUND)),
            ):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            result, output = agreed(root)
        self.assertIsInstance(result, str, result)
        self.assertIn("::error", output)
        for line in output.splitlines():
            self.assertFalse(line.lstrip().startswith("::"), line)


if __name__ == "__main__":
    unittest.main()
