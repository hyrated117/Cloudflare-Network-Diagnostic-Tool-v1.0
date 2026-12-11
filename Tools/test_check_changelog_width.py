#!/usr/bin/env python3
"""Self-test for the rule in Tools/check-changelog-width.py.

The rule is pinned both ways: a wrapped file stays quiet, and every way a line can run past
the limit is reported with the line number and the columns it took. The boundary is pinned
on its own, since an off-by-one there is the difference between a rule and a rule that never
fires. The shipped changelog is held to it too, so the file the check exists for is judged by
its own self-test rather than only on the run after an edit. The `--fix` wrap is pinned
alongside the rule: a long entry is split without losing a word, and the shipped file is
already at the point where another wrap would change nothing.

    python3 Tools/test_check_changelog_width.py

Stdlib only, and nothing here writes: the texts are passed in, and the one file read is the
changelog in this checkout.
"""

import importlib.util
import pathlib
import unittest

TOOL = pathlib.Path(__file__).resolve().parent / "check-changelog-width.py"
SPEC = importlib.util.spec_from_file_location("check_changelog_width", TOOL)
check_changelog_width = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check_changelog_width)

CHANGELOG = pathlib.Path(__file__).resolve().parent.parent / "CHANGELOG.md"


class Findings(unittest.TestCase):
    def test_wrapped_file_passes(self):
        text = "- a bullet that fits\n  and continues here\n"
        self.assertEqual(check_changelog_width.check(text), [])

    def test_exact_limit_passes(self):
        line = "x" * 93
        self.assertEqual(check_changelog_width.check(line), [])

    def test_one_column_over_fails(self):
        line = "x" * 94
        self.assertEqual(
            check_changelog_width.check(line),
            ["CHANGELOG.md:1: 94 columns, 1 past the 93-column limit"],
        )

    def test_line_number_is_reported(self):
        text = "first\nsecond\n" + "y" * 120 + "\n"
        self.assertEqual(
            check_changelog_width.check(text),
            ["CHANGELOG.md:3: 120 columns, 27 past the 93-column limit"],
        )

    def test_every_long_line_is_reported(self):
        text = "z" * 100 + "\n" + "z" * 200 + "\n"
        self.assertEqual(len(check_changelog_width.check(text)), 2)

    def test_fenced_block_is_skipped(self):
        text = "```json\n" + "z" * 200 + "\n```\n"
        self.assertEqual(check_changelog_width.check(text), [])

    def test_line_after_a_fence_is_judged(self):
        text = "```json\n{}\n```\n" + "z" * 100 + "\n"
        self.assertEqual(
            check_changelog_width.check(text),
            ["CHANGELOG.md:4: 100 columns, 7 past the 93-column limit"],
        )

    def test_a_long_entry_is_split_without_losing_a_word(self):
        rewritten, wrapped = check_changelog_width.wrap("- " + "word " * 30 + "\n")
        self.assertEqual(wrapped, 1)
        self.assertEqual(check_changelog_width.check(rewritten), [])
        self.assertEqual(rewritten.count("word"), 30)

    def test_wrapping_the_shipped_changelog_changes_nothing(self):
        text = CHANGELOG.read_text(encoding="utf-8")
        self.assertEqual(check_changelog_width.wrap(text), (text, 0))

    def test_shipped_changelog_is_wrapped(self):
        self.assertEqual(
            check_changelog_width.check(CHANGELOG.read_text(encoding="utf-8")), []
        )


if __name__ == "__main__":
    unittest.main()
