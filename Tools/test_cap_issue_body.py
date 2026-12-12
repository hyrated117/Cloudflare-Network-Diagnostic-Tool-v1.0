#!/usr/bin/env python3
"""Run the cap every audit reporter puts on what it quotes, one bound per case.

`Tools/cap-issue-body.sh` is the half of every scheduled audit's reporter that decides what
an issue body can carry. GitHub refuses a body past 65,536 characters with a 422, and
`gh issue create` then exits nonzero having filed nothing at all — the silence the reporters
exist to break — while the output is the one input whose size nobody controls: a single line
can hold a whole HTTP response.

What is pinned, per case:

- a detail inside the bound is passed through unchanged, with no note: the cap must not edit
  a body that is already inside what GitHub accepts, and the bound is bytes rather than a
  line count, so forty-five short findings go through whole where a line count dropped the
  ones past the twentieth;
- the end of the output is kept whatever the bound says, since the last finding of a long
  run is the end of it, and the note names how many lines between the two are not shown;
- a line past 500 bytes keeps its start and its end, joined by ` [...] `: `FAIL: ` names the
  check at the start and the detail a reader acts on — a URL, a path, a version — is often
  the end of the line, so cutting the tail alone kept the sentence that named the fault and
  threw away the fault;
- a cut never lands inside a multi-byte character: `awk` counts bytes under `LC_ALL=C`, so a
  three-byte line is cut through one, and the incomplete sequence is dropped rather than
  written into the body as a broken character;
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
MARK = " [...] "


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

    def test_forty_five_short_findings_go_through_whole(self):
        # The bound is bytes, so a run that finds something on every check keeps its
        # findings: a line count cut the twenty-first while the body had room for it.
        detail = "".join(f"FAIL: finding {number}\n" for number in range(1, 46))
        self.assertEqual(self.capped(detail), detail)

    def test_a_finding_past_the_budget_still_shows_up(self):
        # Sixty lines of 500 bytes fill the budget at the thirty-ninth, and the last line is
        # the run's newest finding: the tail is kept, so it is in the body.
        filler = ["FAIL: filler " + "y" * 487 for _ in range(59)]
        detail = "\n".join(filler + ["FAIL: the last finding " + "y" * 477]) + "\n"
        body = self.capped(detail)
        self.assertIn("FAIL: the last finding ", body)
        self.assertIn(NOTE + "11 more line(s)." + REST, body)

    def test_a_line_past_the_cut_keeps_its_start_and_its_end(self):
        line = "FAIL: " + "a" * 600 + " https://example.com/a-url-that-is-the-detail"
        body = self.capped(line + "\n")
        self.assertEqual(body.splitlines()[0], line[:400] + MARK + line[-100:])
        self.assertIn(NOTE + "1 line(s) cut short." + REST, body)

    def test_a_cut_lands_between_characters_not_inside_one(self):
        # `length()` and `substr()` count bytes under `LC_ALL=C`, so a three-byte line is cut
        # through one: the body decodes as whole characters rather than ending in a broken
        # sequence.
        body = self.capped("日" * 600 + "\n")
        first = body.splitlines()[0]
        self.assertEqual(set(first) - set(MARK + " "), {"日"})
        self.assertIn(MARK, first)
        self.assertLessEqual(len(first.encode("utf-8")), 520)

    def test_the_body_stays_under_what_github_accepts(self):
        # A single line past any bound a log can carry is the shape that made the reporters
        # file nothing: the body is refused, and `gh issue create` exits nonzero.
        self.assertLess(len(self.capped("z" * 200000 + "\n")), LIMIT)

    def test_a_detail_it_does_not_cut_is_still_a_success(self):
        # `set -o errexit` in every reporter reads a nonzero status as a failed step, and a
        # failed reporter files nothing: the exit status cannot double as "nothing cut".
        for detail in ("FAIL: one\n", ""):
            self.assertEqual(self.run_cap(detail).returncode, 0, detail)


if __name__ == "__main__":
    unittest.main(verbosity=2)
