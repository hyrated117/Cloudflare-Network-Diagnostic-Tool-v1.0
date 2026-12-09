#!/usr/bin/env python3
"""Self-test for the rule in Tools/prose_width.py and the files Tools/check-doc-width.py
measures.

The rule is pinned both ways: a wrapped text stays quiet, and a line past the limit is
reported with its own line number and width. Each exemption has a case of its own — a fence,
a table row, a heading, a run no wrap could break — and a case that says the exemption is
not wider than that: a line holding a link everything else fits inside is still reported,
and a long link whose prose is itself past the limit is reported and wrapped until only the
link is over. The four lines in this tree whose only long run is a link are pinned too. The
scope is pinned, so a place the rule covers cannot drop out of it, the two files it
deliberately leaves alone cannot be pulled in by a tidy-up, the issue templates stay `.yml`
forms rather than a second `.md` report the chooser would hide, and every covered file in
this checkout is judged by this test rather than only on the run after an edit.

The wrap the check's `--fix` writes is pinned on its own: a split line keeps its atoms, a
list item and a quote keep their markers, a short line is never joined to its neighbour,
and every covered file is already at the point where another wrap would change nothing.

The table census is pinned alongside: only a row past the limit is counted, a fenced one is
not, and the count is printed without failing the check.

    python3 Tools/test_check_doc_width.py

Stdlib only, and the one write is into a temporary directory rather than this checkout.
"""

import importlib.util
import pathlib
import sys
import tempfile
import unittest

TOOLS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
import prose_width  # noqa: E402

SPEC = importlib.util.spec_from_file_location(
    "check_doc_width", TOOLS / "check-doc-width.py"
)
check_doc_width = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check_doc_width)

ROOT = TOOLS.parent
LONG = "word " * 30


def findings(text, **flags):
    return prose_width.check(text.strip("\n") + "\n", "doc.md", **flags)


class Findings(unittest.TestCase):
    def test_wrapped_file_passes(self):
        self.assertEqual(findings("- a bullet that fits\n  and continues here"), [])

    def test_exact_limit_passes(self):
        self.assertEqual(prose_width.check("x" * 93, "doc.md"), [])

    def test_one_column_over_fails(self):
        self.assertEqual(
            prose_width.check("x" * 94, "doc.md"),
            ["doc.md:1: 94 columns, 1 past the 93-column limit"],
        )

    def test_line_number_is_reported(self):
        self.assertEqual(
            prose_width.check("first\nsecond\n" + "y" * 120, "doc.md"),
            ["doc.md:3: 120 columns, 27 past the 93-column limit"],
        )

    def test_every_long_line_is_reported(self):
        self.assertEqual(len(prose_width.check("z" * 100 + "\n" + "z" * 200, "doc.md")), 2)

    def test_fenced_block_is_skipped(self):
        self.assertEqual(findings("```json\n" + "z" * 200 + "\n```"), [])

    def test_line_after_a_fence_is_judged(self):
        self.assertEqual(
            findings("```json\n{}\n```\n" + "z" * 100),
            ["doc.md:4: 100 columns, 7 past the 93-column limit"],
        )


class Exemptions(unittest.TestCase):
    row = "| `" + "a" * 120 + "` |"

    def test_table_row_is_skipped_only_when_asked(self):
        self.assertEqual(findings(self.row, tables=True), [])
        self.assertEqual(len(findings(self.row)), 1)

    def test_heading_is_skipped_only_when_asked(self):
        heading = "# " + "a" * 120
        self.assertEqual(findings(heading, headings=True), [])
        self.assertEqual(len(findings(heading)), 1)

    def test_unwrappable_line_is_skipped_only_when_asked(self):
        url = "Use [reporting](https://github.com/" + "a" * 90 + "/new)"
        self.assertEqual(findings(url, unbreakable=True), [])
        self.assertEqual(len(findings(url)), 1)

    def test_a_link_that_fits_is_still_reported(self):
        text = "Use " + LONG + "[issues](https://github.com/o/r/issues) to report it"
        self.assertTrue(prose_width.fixable(text))
        self.assertEqual(len(findings(text, unbreakable=True)), 1)

    def test_prose_beside_a_long_link_is_still_measured(self):
        link = "[the report](https://e.test/" + "a" * 80 + ")"
        text = LONG + link
        self.assertTrue(prose_width.fixable(text))
        self.assertEqual(len(findings(text, unbreakable=True)), 1)
        rewritten, wrapped = prose_width.wrap_text(text + "\n", unbreakable=True)
        self.assertEqual(wrapped, 1)
        self.assertEqual(prose_width.check(rewritten, "doc.md", unbreakable=True), [])
        self.assertEqual(prose_width.atoms(rewritten.splitlines()[-1]), [link])

    def test_a_long_word_is_not_a_reason_to_wrap(self):
        self.assertFalse(prose_width.fixable("x" * 120))


class Atoms(unittest.TestCase):
    def test_link_and_code_span_stay_whole(self):
        line = "see `a b` and [the doc](https://e.test/x) now"
        self.assertEqual(
            prose_width.atoms(line),
            ["see", "`a b`", "and", "[the doc](https://e.test/x)", "now"],
        )

    def test_nothing_is_lost(self):
        line = "a `b c` d [e](f) g"
        self.assertEqual(" ".join(prose_width.atoms(line)), line)

    def test_text_column(self):
        self.assertEqual(prose_width.text_column("plain"), 0)
        self.assertEqual(prose_width.text_column("- bullet"), 2)
        self.assertEqual(prose_width.text_column("10. step"), 4)
        self.assertEqual(prose_width.text_column("  - [ ] task"), 8)


class Wrap(unittest.TestCase):
    paragraph = "word " * 30

    def test_a_long_line_is_split_under_the_limit(self):
        pieces = prose_width.wrap(self.paragraph.rstrip())
        self.assertGreater(len(pieces), 1)
        self.assertTrue(all(len(piece) <= prose_width.LIMIT for piece in pieces))

    def test_not_a_word_changes(self):
        line = "Use `a b c` and [the report](https://e.test/r) " + self.paragraph
        pieces = prose_width.wrap(line.rstrip())
        self.assertGreater(len(pieces), 1)
        self.assertTrue(prose_width.same_atoms(line.rstrip(), pieces))
        self.assertEqual(" ".join(pieces), line.rstrip())

    def test_a_short_line_is_left_alone(self):
        self.assertEqual(prose_width.wrap("- a bullet that fits"), ["- a bullet that fits"])

    def test_nothing_is_joined(self):
        text = "- short\n- " + self.paragraph.rstrip() + "\n- also short\n"
        rewritten, wrapped = prose_width.wrap_text(text)
        self.assertEqual(wrapped, 1)
        self.assertTrue(rewritten.startswith("- short\n- word word"))
        self.assertTrue(rewritten.endswith("- also short\n"))

    def test_a_list_item_whose_first_atom_is_a_long_link_keeps_its_marker(self):
        link = "[the report](https://e.test/" + "a" * 80 + ")"
        line = ("- " + link + " " + self.paragraph).rstrip()
        self.assertTrue(prose_width.fixable(line))
        pieces = prose_width.wrap(line)
        self.assertGreater(len(pieces), 1)
        self.assertEqual(pieces[0], "- " + link)
        self.assertTrue(all(piece.startswith("  ") for piece in pieces[1:]))
        self.assertTrue(prose_width.same_atoms(line, pieces))
        self.assertEqual(
            prose_width.check("\n".join(pieces) + "\n", "doc.md", unbreakable=True), []
        )

    def test_a_list_item_continues_under_its_text(self):
        line = "- " + self.paragraph
        pieces = prose_width.wrap(line.rstrip())
        self.assertEqual(pieces[0][:2], "- ")
        for piece in pieces[1:]:
            self.assertTrue(piece.startswith("  "), piece)
        self.assertTrue(prose_width.same_atoms(line.rstrip(), pieces))

    def test_a_quote_repeats_its_marker(self):
        line = "> " + self.paragraph
        pieces = prose_width.wrap(line.rstrip())
        self.assertGreater(len(pieces), 1)
        for piece in pieces:
            self.assertTrue(piece.startswith("> "), piece)
        self.assertTrue(prose_width.same_atoms(line.rstrip(), pieces))

    def test_a_hard_break_survives_the_wrap(self):
        pieces = prose_width.wrap(self.paragraph.rstrip() + "  ")
        self.assertTrue(pieces[-1].endswith("  "))

    def test_an_unwrappable_line_is_left_alone(self):
        line = "x" * 120
        self.assertEqual(prose_width.wrap(line), [line])

    def test_the_exemptions_hold_for_a_fix_too(self):
        text = "| " + "a" * 120 + " |\n# " + "a" * 120 + "\n"
        self.assertEqual(
            prose_width.wrap_text(text, tables=True, headings=True)[0], text
        )

    def test_wrapping_twice_changes_nothing_more(self):
        once, _ = prose_width.wrap_text("- " + self.paragraph + "\n")
        twice, wrapped = prose_width.wrap_text(once)
        self.assertEqual((wrapped, twice), (0, once))

    def test_every_covered_file_is_already_wrapped(self):
        for name in check_doc_width.documents(ROOT):
            text = (ROOT / name).read_text(encoding="utf-8")
            rewritten, wrapped = prose_width.wrap_text(
                text, **check_doc_width.EXEMPTIONS
            )
            self.assertEqual((wrapped, rewritten), (0, text), name)

    def test_fix_wraps_a_file_in_place(self):
        with tempfile.TemporaryDirectory() as root:
            path = pathlib.Path(root) / "doc.md"
            path.write_text("- " + self.paragraph.rstrip() + "\n", encoding="utf-8")
            self.assertEqual(len(check_doc_width.check(pathlib.Path(root))), 1)
            self.assertEqual(check_doc_width.fix(pathlib.Path(root)), 1)
            self.assertEqual(check_doc_width.check(pathlib.Path(root)), [])
            self.assertTrue(path.read_text(encoding="utf-8").endswith("word\n"))


class LongLinks(unittest.TestCase):
    """The four lines in this tree whose only run past the limit is a link."""

    FILES = (
        "SECURITY.md",
        "docs/Privacy.md",
        "docs/TROUBLESHOOTING.md",
        "release/v1.0.0/release-notes.md",
    )

    def exempt_lines(self, name):
        inside, found = False, []
        for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
            if prose_width.FENCE.match(line):
                inside = not inside
                continue
            if inside or len(line) <= prose_width.LIMIT:
                continue
            if prose_width.TABLE.match(line) or prose_width.HEADING.match(line):
                continue
            if prose_width.prose_columns(line) <= prose_width.LIMIT:
                found.append(line)
        return found

    def test_exactly_one_line_in_each_file_is_exempt_on_its_link(self):
        for name in self.FILES:
            lines = self.exempt_lines(name)
            self.assertEqual(len(lines), 1, name)
            self.assertTrue(prose_width.oversize(lines[0]), name)


class TableCensus(unittest.TestCase):
    row = "| " + "a" * 120 + " |\n"

    def test_only_a_long_table_row_is_counted(self):
        text = self.row + "z" * 120 + "\n| fits |\n"
        self.assertEqual(list(prose_width.long_table_rows(text)), [(1, 124)])

    def test_a_row_inside_a_fence_is_not_counted(self):
        self.assertEqual(
            list(prose_width.long_table_rows("```\n" + self.row + "```\n")), []
        )

    def test_the_count_is_reported_without_failing_the_check(self):
        rows = check_doc_width.table_rows(ROOT)
        self.assertTrue(rows)
        self.assertTrue(all(columns > prose_width.LIMIT for _, _, columns in rows))
        self.assertEqual(check_doc_width.check(ROOT), [])


class Scope(unittest.TestCase):
    def test_changelog_and_pinned_runbook_are_out(self):
        documents = check_doc_width.documents(ROOT)
        self.assertNotIn("CHANGELOG.md", documents)
        self.assertNotIn("docs/Workers-Builds.md", documents)
        self.assertNotIn("docs/Workers-Builds.artifact.md", documents)

    def test_docs_and_contributing_are_in(self):
        documents = check_doc_width.documents(ROOT)
        self.assertIn("CONTRIBUTING.md", documents)
        self.assertIn("docs/Architecture.md", documents)

    def test_every_authored_place_is_in(self):
        documents = check_doc_width.documents(ROOT)
        for name in (
            ".github/pull_request_template.md",
            "Tools/wheels/README.md",
            "release/v1.0.0/release-notes.md",
        ):
            self.assertIn(name, documents)

    def test_issue_forms_are_the_only_issue_templates(self):
        names = sorted(
            path.name
            for path in (ROOT / ".github" / "ISSUE_TEMPLATE").iterdir()
            if path.name != ".DS_Store"
        )
        self.assertEqual(names, ["bug_report.yml", "config.yml", "feature_request.yml"])

    def test_every_covered_file_is_wrapped(self):
        self.assertEqual(check_doc_width.check(ROOT), [])


if __name__ == "__main__":
    unittest.main()
