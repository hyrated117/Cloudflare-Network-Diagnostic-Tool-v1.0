#!/usr/bin/env python3
"""Self-test for the rule in Tools/prose_width.py and the files Tools/check-doc-width.py
measures.

The rule is pinned both ways: a wrapped text stays quiet, and a line past the limit is
reported with its own line number and width. Each exemption has a case of its own — a fence,
a table row, a heading, a line no wrap could fix — and a case that says the exemption is not
wider than that: a line holding a link everything else fits inside is still reported. The
scope is pinned too, so a place the rule covers cannot drop out of it and the two files it
deliberately leaves alone cannot be pulled in by a tidy-up, and every covered file in this
checkout is judged by this test rather than only on the run after an edit.

    python3 Tools/test_check_doc_width.py

Stdlib only, and nothing here writes.
"""

import importlib.util
import pathlib
import sys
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
            ".github/ISSUE_TEMPLATE/bug_report.md",
            "Tools/wheels/README.md",
            "release/v1.0.0/release-notes.md",
        ):
            self.assertIn(name, documents)

    def test_every_covered_file_is_wrapped(self):
        self.assertEqual(check_doc_width.check(ROOT), [])


if __name__ == "__main__":
    unittest.main()
