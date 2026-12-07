#!/usr/bin/env python3
"""Run the cap every audit reporter puts on what it quotes, one bound per case.

`Tools/cap-issue-body.sh` is the half of every scheduled audit's reporter that decides what
an issue body can carry. GitHub refuses a body past 65,536 characters with a 422, and
`gh issue create` then exits nonzero having filed nothing at all — the silence the reporters
exist to break — while the output is the one input whose size nobody controls: a single line
can hold a whole HTTP response. So the detail keeps its first twenty lines, each cut to 500
bytes — never more than 500 characters — and a line of its own names what was left out.

What is pinned, per case:

- a detail that fits is passed through unchanged, with no note: the cap must not edit a body
  that is already inside what GitHub accepts;
- the twenty-first line is cut and the note says how many were left, and the 501st character
  is cut and the note says at what width, with both named when both happen;
- a cut never lands inside a multi-byte character: `cut` counts bytes, so a three-byte line
  is cut through one, and the incomplete sequence is dropped rather than written into the
  body as a broken character;
- the result stays under the 65,536 characters GitHub accepts, whatever it is fed;
- the script exits 0 even when it cuts nothing, since every reporter runs under
  `set -o errexit` and an exit status that meant "nothing was cut" would kill the step and
  file no issue at all.

    python3 Tools/test_cap_issue_body.py

Stdlib only, and no network: the script reads stdin and writes stdout.
"""

import pathlib
import subprocess
import unittest

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = HERE / "cap-issue-body.sh"
# What GitHub refuses, and the note's fixed opening, so a case can tell "fits" from "cut".
LIMIT = 65536
NOTE = "… the output above is cut: "
REST = " The run log has the rest."


class CapRule(unittest.TestCase):
    """One case per bound, both when it holds and when it would let a body through."""

    def run_cap(self, detail):
        return subprocess.run(
            ["sh", str(SCRIPT)],
            input=detail,
            capture_output=True,
            encoding="utf-8",
            text=True,
            timeout=60,
        )

    def capped(self, detail):
        run = self.run_cap(detail)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stderr, "")
        return run.stdout

    def test_a_detail_that_fits_is_passed_through(self):
        detail = "FAIL: one\nFAIL: two\n"
        self.assertEqual(self.capped(detail), detail)
        self.assertNotIn(NOTE, self.capped(detail))

    def test_the_twenty_first_line_is_cut_and_named(self):
        detail = "".join(f"line {number}\n" for number in range(1, 46))
        body = self.capped(detail)
        self.assertIn("line 20\n", body)
        self.assertNotIn("line 21", body)
        self.assertIn(NOTE + "25 more line(s)." + REST, body)

    def test_the_five_hundred_and_first_character_is_cut_and_named(self):
        body = self.capped("x" * 600 + "\n")
        self.assertEqual(body.splitlines()[0], "x" * 500)
        self.assertIn(NOTE + "cut at 500 characters a line." + REST, body)

    def test_both_cuts_are_named_together(self):
        detail = "".join("y" * 600 + "\n" for _ in range(25))
        body = self.capped(detail)
        self.assertIn(
            NOTE + "5 more line(s), and cut at 500 characters a line." + REST, body
        )

    def test_a_cut_lands_between_characters_not_inside_one(self):
        # `cut -c` counts bytes, so a line of two-byte characters is cut at 250 of them, and
        # a line of three-byte ones is cut through one: the body decodes as whole characters
        # rather than ending in a broken sequence.
        body = self.capped("日" * 600 + "\n")
        first = body.splitlines()[0]
        self.assertEqual(set(first), {"日"})
        self.assertLessEqual(len(first), 500)
        self.assertEqual(len(first.encode("utf-8")) % 3, 0)

    def test_the_body_stays_under_what_github_accepts(self):
        # A single line past any bound a log can carry is the shape that made the reporters
        # file nothing: the body is refused, and `gh issue create` exits nonzero.
        body = self.capped("z" * 200000 + "\n")
        self.assertLess(len(body), LIMIT)

    def test_no_cut_is_still_a_success(self):
        # `set -o errexit` in every reporter reads a nonzero status as a failed step, and a
        # failed reporter files nothing: the exit status cannot double as "nothing cut".
        self.assertEqual(self.run_cap("FAIL: one\n").returncode, 0)

    def test_an_empty_detail_is_still_a_success(self):
        self.assertEqual(self.run_cap("").returncode, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
