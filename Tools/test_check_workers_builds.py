#!/usr/bin/env python3
"""Test the Workers Builds judgement offline, with the shapes GitHub returns.

`Tools/check-workers-builds.py` is Part C of `docs/Workers-Builds.md` as a command: it
judges one commit by the check runs it carries, against a commit from before the
disconnect. The live read asks the GitHub API, which a `Validate` run cannot do here, so
every case below replays an answer shaped like that API's and pins what the run would
mean:

- a commit with no `Workers Builds:` row whose other checks still reach the before
  commit's count passes, and says how many other checks it listed;
- a commit that still carries one or two `Workers Builds:` rows fails, naming every row
  and not consulting the before count, because a row is the failure the runbook exists to
  end;
- a list below the before count is not a pass: zero `Workers Builds:` rows in a short list
  is a list GitHub has not finished posting, not a connection that stopped, and the
  message asks for the same commit to be read again later.

The page limit, a before ref that sets no bar, and an unreadable ref end in their own
one-line messages; those read one ref and are already pinned in the runbook's own text.

    python3 Tools/test_check_workers_builds.py

Stdlib only, and no network: every case patches `read()` with a body.
"""

import contextlib
import importlib.util
import io
import json
import pathlib
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
AFTER = "b714d186ad697f0cc93198639edb780aca7df435"
BEFORE = "02d4c7c1a4b1b5d4a1a1f5b2c3d4e5f60718293a"
ONE = "Workers Builds: cloudflarediagnostictool-v1"
TWO = "Workers Builds: cloudflare-network-diagnostic-tool-v1-0"


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_workers_builds = load("check_workers_builds", "check-workers-builds.py")


def body(sha, *names):
    """The answer GitHub gives for one commit: the runs named, all under that head."""
    runs = [
        {
            "name": name,
            "conclusion": "failure" if name.startswith("Workers Builds") else "success",
            "head_sha": sha,
        }
        for name in names
    ]
    return json.dumps({"total_count": len(runs), "check_runs": runs})


def other(count):
    """`count` check runs that are not Workers Builds, named as the tree's own checks are."""
    return [f"Validate (leg {index})" for index in range(count)]


def judge(after, before):
    """Run the tool against two replayed answers: exit code, stdout, stderr."""
    answers = {AFTER: (after, None), BEFORE: (before, None)}
    stdout, stderr = io.StringIO(), io.StringIO()
    code = None
    with mock.patch.object(
        check_workers_builds, "read", side_effect=lambda ref: answers[ref]
    ):
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                check_workers_builds.main(["check-workers-builds.py", AFTER, BEFORE])
            except SystemExit as exit:
                code = exit.code
    return code, stdout.getvalue(), stderr.getvalue()


class Endings(unittest.TestCase):
    """The three endings Part C calls a pass, still firing, and inconclusive."""

    def test_no_workers_builds_row_at_the_before_count_passes(self):
        code, out, err = judge(body(AFTER, *other(19)), body(BEFORE, *other(19), ONE, TWO))
        self.assertIsNone(code)
        self.assertEqual(err, "")
        self.assertIn(f"after:  {AFTER} | not Workers Builds: 19", out)
        self.assertIn(f"before: {BEFORE} | not Workers Builds: 19", out)
        self.assertIn("workers build checks after: 0", out)
        self.assertTrue(
            out.endswith(
                "pass: no Workers Builds check runs, and 19 other checks are listed\n"
            ),
            out,
        )

    def test_a_workers_builds_row_still_fires(self):
        after = body(AFTER, *other(19), ONE, TWO)
        code, out, err = judge(after, body(BEFORE, *other(19), ONE, TWO))
        self.assertEqual(
            code,
            "still firing: 2 Workers Builds check run(s) are listed above; this is not "
            "done until they are gone",
        )
        self.assertEqual(err, "")
        self.assertIn("workers build checks after: 2", out)
        self.assertIn(f" - {ONE} failure", out)
        self.assertIn(f" - {TWO} failure", out)

    def test_a_list_below_the_before_count_is_not_a_pass(self):
        code, out, err = judge(body(AFTER, *other(10)), body(BEFORE, *other(19)))
        self.assertEqual(
            code,
            "inconclusive, not a pass: only 10 checks are listed that are not Workers "
            "Builds, below the 19 on the before ref, so this list is not complete or a "
            "check was removed. Read this commit again later, or pass an older before ref.",
        )
        self.assertEqual(err, "")
        self.assertIn("workers build checks after: 0", out)


if __name__ == "__main__":
    unittest.main()
