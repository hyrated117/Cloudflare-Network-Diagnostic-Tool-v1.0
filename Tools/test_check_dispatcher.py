#!/usr/bin/env python3
"""Test the dispatcher watch offline, with the shapes the API returns.

The live read is exercised by `.github/workflows/dispatcher-watch.yml`; this file pins what
each answer means for the timer, with no network. The cases are the ones the watch exists
to tell apart: a dispatch inside the bound, one past it, a run list with nothing in it, an
answer carrying no readable date, and a read that could not answer at all. Each is held to
the line it prints, because the workflow's issue step greps `stalled: ` and reads `state: `
to decide whether silence on a run is a clear.
"""

import contextlib
import importlib.util
import io
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
AT = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


def load(name, filename):
    """A tool beside this file, loaded by path because its name is not an identifier."""
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dispatcher = load("check_dispatcher", "check-dispatcher.py")


def run(hours=0.25, **fields):
    """One entry from the runs listing, started `hours` before the held clock."""
    body = {
        "created_at": (AT - timedelta(hours=hours)).strftime(dispatcher.STAMP),
        "run_started_at": (AT - timedelta(hours=hours)).strftime(dispatcher.STAMP),
        "event": dispatcher.EVENT,
        "head_branch": dispatcher.BRANCH,
    }
    body.update(fields)
    return body


class VerdictTest(unittest.TestCase):
    """What each answer from the API means, with the clock held still."""

    def judge(self, answer, bound=3.0):
        """One verdict against a fake runs listing, read as `report` reads it."""
        body = answer if "workflow_runs" in answer else {"workflow_runs": [answer]}
        return dispatcher.verdict(dispatcher.newest(body), AT, bound)

    def test_a_dispatch_inside_the_bound_is_on_time(self):
        fresh, line = self.judge(run(hours=0.1))
        self.assertIs(fresh, True)
        self.assertIn("6m ago", line)
        self.assertIn("inside the 3h bound", line)

    def test_a_dispatch_past_the_bound_is_stalled(self):
        fresh, line = self.judge(run(hours=4.0))
        self.assertIs(fresh, False)
        self.assertIn("for 4.0h", line)
        self.assertIn("more than the 3h bound", line)
        self.assertIn("GITHUB_DISPATCH_TOKEN", line)
        self.assertIn("wrangler", line)

    def test_the_bound_is_exclusive_on_both_sides(self):
        self.assertIs(self.judge(run(hours=2.99))[0], True)
        self.assertIs(self.judge(run(hours=3.01))[0], False)

    def test_the_bound_moves_with_the_flag(self):
        self.assertIs(self.judge(run(hours=4.0), bound=6.0)[0], True)

    def test_a_queued_run_dates_the_dispatch_that_asked_for_it(self):
        # `run_started_at` is null until GitHub finds a runner, and the timer is the
        # question: the request arrived when the run was created.
        fresh, line = self.judge(run(hours=0.5, run_started_at=None))
        self.assertIs(fresh, True)
        self.assertIn("30m ago", line)

    def test_an_empty_listing_says_the_timer_never_started_it(self):
        fresh, line = self.judge({"total_count": 0, "workflow_runs": []})
        self.assertIs(fresh, False)
        self.assertIn("no workflow_dispatch run", line)
        self.assertIn("never started the audit", line)

    def test_a_run_with_no_date_is_unknown_rather_than_fresh(self):
        fresh, line = self.judge(run(hours=0.5, created_at=None, run_started_at=None))
        self.assertIsNone(fresh)
        self.assertIn("no readable date", line)


class ReportTest(unittest.TestCase):
    """What the step prints, which the issue step reads."""

    def report(self, body=None, error=None, arguments=None):
        """Run the report against a fake read, and return its lines."""

        def reader(repo, token):
            return body, error

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            # An environment without a step summary cannot be written to, and the report
            # says only that: `summary` is held to that in its own case below.
            import os

            held = os.environ.pop(dispatcher.STEP_SUMMARY, None)
            try:
                code = dispatcher.main(arguments or [], reader=reader, now=AT)
            finally:
                if held is not None:
                    os.environ[dispatcher.STEP_SUMMARY] = held
        return code, out.getvalue()

    def test_a_finding_and_an_answer_end_in_complete(self):
        code, text = self.report(body={"workflow_runs": [run(hours=4.0)]})
        self.assertEqual(code, 0)
        self.assertTrue(text.startswith("stalled: "))
        self.assertIn("::warning title=", text)
        self.assertTrue(text.rstrip().endswith("state: complete"))

    def test_an_unanswered_read_is_incomplete_and_not_a_finding(self):
        code, text = self.report(error="HTTP 403")
        self.assertEqual(code, 0)
        self.assertNotIn("stalled: ", text)
        self.assertIn("unknown: ", text)
        self.assertIn("HTTP 403", text)
        self.assertTrue(text.rstrip().endswith("state: incomplete"))

    def test_a_clear_says_ok_and_complete(self):
        code, text = self.report(body={"workflow_runs": [run(hours=0.2)]})
        self.assertEqual(code, 0)
        self.assertIn("ok: ", text)
        self.assertNotIn("stalled: ", text)
        self.assertTrue(text.rstrip().endswith("state: complete"))

    def test_the_bound_is_read_from_the_command_line(self):
        _, text = self.report(
            body={"workflow_runs": [run(hours=4.0)]},
            arguments=["--max-age-hours", "6"],
        )
        self.assertIn("ok: ", text)

    def test_a_repository_is_named_from_the_context(self):
        seen = []

        def reader(repo, token):
            seen.append(repo)
            return {"workflow_runs": [run()]}, None

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            dispatcher.main(["--repo", "someone/else"], reader=reader, now=AT)
        self.assertEqual(seen, ["someone/else"])


if __name__ == "__main__":
    unittest.main()
