#!/usr/bin/env python3
"""Self-test for the rules in Tools/check-audit-runs.py, offline and both ways.

The watchdog exists to notice a schedule that stopped firing, so every rule it applies is
pinned here against injected answers: a success from an hour ago passes while one from
forty hours ago fails and names both its age and the bound, a run exactly as old as the
bound still passes because the bound is the first age that fails, a workflow whose last
success never happened fails rather than passing as fresh, and a run whose timestamps do
not parse is unknown rather than either. `--max-age-hours` is shown to be the number that
decides, so the default cannot be hard-wired past the flag.

The watched list is held to the tree and to the rules: every audit is found, a
`-audit.yml` or `-audit.yaml` added beside them is picked up rather than ignored, a
workflow outside that spelling is not watched, and the set is asserted equal to the
`workflow` of every entry in `SCHEDULED_AUDITS` in `Tools/check-workflows.py`, so a third
scheduled audit cannot land with the rules knowing it and nothing watching it. Finding no
audit at all is a failure in its own right, because watching nothing would otherwise pass.

The one thing that is deliberately not a failure is pinned too: a refusal, an unreachable
host or a body that will not parse prints `unknown` and exits zero, since this runs inside
the required `Validate` job and an outage in the API that reports on the audits must not
block a merge with nothing wrong in the change.

    python3 Tools/test_check_audit_runs.py

Stdlib only.
"""

import contextlib
import importlib.util
import io
import os
import pathlib
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

TOOLS = pathlib.Path(__file__).resolve().parent
TOOL = TOOLS / "check-audit-runs.py"
SPEC = importlib.util.spec_from_file_location("check_audit_runs", TOOL)
check_audit_runs = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check_audit_runs)

NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)
STAMP = "%Y-%m-%dT%H:%M:%SZ"


def ago(hours):
    return (NOW - timedelta(hours=hours)).strftime(STAMP)


def answer(hours=2.0, event="schedule", updated=True, created=None):
    """A one-run response for a success that finished `hours` ago."""
    run = {"id": 1, "event": event}
    run["updated_at" if updated else "created_at"] = ago(created if created is not None else hours)
    if updated and created is not None:
        run["created_at"] = ago(created)
    return {"total_count": 1, "workflow_runs": [run]}


def replies(mapping):
    """A fake request: the URL decides the answer, and an unlisted one is a bug."""

    def request(url, token=None):
        for needle, reply in mapping.items():
            if needle in url:
                return reply
        raise AssertionError(f"unexpected request: {url}")

    return request


def run_main(argv=(), request=None, now=NOW, environ=None):
    """`main` with its streams captured: (exit status, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        with mock.patch.dict(os.environ, environ or {}, clear=False):
            status = check_audit_runs.main(
                ["--repo", "owner/name", *argv], request=request, now=now
            )
    return status, out.getvalue(), err.getvalue()


class Watched(unittest.TestCase):
    """Which workflows are watched, and that nothing is quietly left out."""

    def test_every_audit_in_the_tree_is_watched(self):
        self.assertEqual(
            check_audit_runs.audits(),
            ["main-health-audit.yml", "pin-audit.yml", "ruleset-audit.yml"],
        )

    def test_the_list_is_the_one_the_rules_call_scheduled_audits(self):
        spec = importlib.util.spec_from_file_location(
            "check_workflows", TOOLS / "check-workflows.py"
        )
        check_workflows = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check_workflows)
        self.assertEqual(
            set(check_audit_runs.audits()),
            {audit["workflow"] for audit in check_workflows.SCHEDULED_AUDITS},
        )

    def test_a_workflow_outside_the_spelling_is_not_watched(self):
        watched = check_audit_runs.audits()
        self.assertNotIn("ci.yml", watched)
        self.assertNotIn("macos.yml", watched)

    def test_both_yaml_spellings_are_watched(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = pathlib.Path(temporary)
            for name in ("one-audit.yml", "two-audit.yaml", "three.yml"):
                (directory / name).write_text("on: {}\n", encoding="utf-8")
            self.assertEqual(
                check_audit_runs.audits(directory),
                ["one-audit.yml", "two-audit.yaml"],
            )

    def test_finding_no_audit_fails_instead_of_passing_empty(self):
        with mock.patch.object(check_audit_runs, "audits", lambda: []):
            status, out, err = run_main()
        self.assertEqual(status, 1)
        self.assertIn("no `*-audit.yml`", err)
        self.assertEqual(out, "")

    def test_no_repository_fails_before_asking_anything(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = check_audit_runs.main(["--repo", ""], request=replies({}), now=NOW)
        self.assertEqual(status, 1)
        self.assertIn("no repository", err.getvalue())


class Reading(unittest.TestCase):
    """What a response says about the last success."""

    def test_the_first_run_is_the_newest_success(self):
        body = answer()
        self.assertEqual(check_audit_runs.moment_of(check_audit_runs.newest_success(body)),
                         NOW - timedelta(hours=2))

    def test_no_runs_is_no_success(self):
        self.assertIsNone(check_audit_runs.newest_success({"total_count": 0, "workflow_runs": []}))
        self.assertIsNone(check_audit_runs.newest_success({"total_count": 1}))
        self.assertIsNone(check_audit_runs.newest_success(None))

    def test_a_zero_count_does_not_hide_a_run(self):
        body = answer()
        body["total_count"] = 0
        self.assertIsNotNone(check_audit_runs.newest_success(body))

    def test_the_conclusion_time_is_preferred_over_the_trigger(self):
        run = {"created_at": ago(40), "updated_at": ago(1)}
        moment = check_audit_runs.moment_of(run)
        self.assertEqual(moment, NOW - timedelta(hours=1))

    def test_a_run_without_a_conclusion_time_ages_from_its_trigger(self):
        run = {"created_at": ago(3)}
        self.assertEqual(check_audit_runs.moment_of(run), NOW - timedelta(hours=3))

    def test_an_unreadable_stamp_is_unknown_rather_than_a_date(self):
        self.assertIsNone(check_audit_runs.moment_of({"updated_at": "last tuesday"}))
        self.assertIsNone(check_audit_runs.moment_of({}))


class Verdicts(unittest.TestCase):
    """The bound, both sides of it, and what each state says."""

    def verdict(self, body, bound=36.0):
        return check_audit_runs.verdict(
            "pin-audit.yml", check_audit_runs.newest_success(body), NOW, bound
        )

    def test_a_success_from_this_morning_is_fresh(self):
        ok, message = self.verdict(answer(2))
        self.assertIs(ok, True)
        self.assertIn("last succeeded 2.0h ago", message)
        self.assertIn("by schedule", message)

    def test_a_run_exactly_as_old_as_the_bound_still_passes(self):
        ok, _ = self.verdict(answer(36))
        self.assertIs(ok, True)

    def test_an_older_run_fails_and_names_the_age_and_the_bound(self):
        ok, message = self.verdict(answer(41.5))
        self.assertIs(ok, False)
        self.assertIn("41.5h ago", message)
        self.assertIn("36h bound", message)
        self.assertIn("sixty days without activity", message)

    def test_never_succeeding_fails_and_says_so(self):
        ok, message = self.verdict({"total_count": 0, "workflow_runs": []})
        self.assertIs(ok, False)
        self.assertIn("no successful run at all", message)

    def test_a_run_with_no_readable_date_is_unknown(self):
        ok, message = self.verdict({"workflow_runs": [{"updated_at": "nope"}]})
        self.assertIsNone(ok)
        self.assertIn("unknown", message)
        self.assertIn("pin-audit.yml", message)

    def test_a_dispatch_is_named_as_the_event_that_produced_the_success(self):
        ok, message = self.verdict(answer(1, event="workflow_dispatch"))
        self.assertIs(ok, True)
        self.assertIn("by workflow_dispatch", message)


class Running(unittest.TestCase):
    """The whole run: what it asks, what it prints and what it exits with."""

    def test_every_fresh_audit_passes_and_each_is_named(self):
        status, out, err = run_main(
            request=replies({"pin-audit.yml": (answer(2), None),
                             "ruleset-audit.yml": (answer(3), None),
                             "main-health-audit.yml": (answer(1), None)})
        )
        self.assertEqual(status, 0)
        self.assertIn("ok pin-audit.yml last succeeded 2.0h ago", out)
        self.assertIn("ok ruleset-audit.yml last succeeded 3.0h ago", out)
        self.assertIn("ok main-health-audit.yml last succeeded 1.0h ago", out)
        self.assertIn("3 of 3 audit(s) fresh, 0 stale, 0 unknown", out)
        self.assertEqual(err, "")

    def test_the_lookup_asks_for_the_newest_success_and_passes_the_token(self):
        seen = []

        def request(url, token=None):
            seen.append((url, token))
            return answer(), None

        status, _, _ = run_main(
            request=request, environ={"GITHUB_TOKEN": "a-token"}
        )
        self.assertEqual(status, 0)
        self.assertEqual(len(seen), 3)
        for url, token in seen:
            self.assertIn("/repos/owner/name/actions/workflows/", url)
            self.assertIn("/runs?status=success&per_page=1", url)
            self.assertEqual(token, "a-token")

    def test_one_stale_audit_fails_the_run_and_is_named(self):
        status, out, err = run_main(
            request=replies({"pin-audit.yml": (answer(2), None),
                             "ruleset-audit.yml": (answer(50), None),
                             "main-health-audit.yml": (answer(4), None)})
        )
        self.assertEqual(status, 1)
        self.assertIn("ok pin-audit.yml", out)
        self.assertIn("ok main-health-audit.yml", out)
        self.assertIn("FAIL: ruleset-audit.yml last succeeded 50.0h ago", err)
        self.assertIn("2 of 3 audit(s) fresh, 1 stale, 0 unknown", out)

    def test_an_audit_that_never_succeeded_fails_the_run(self):
        status, _, err = run_main(
            request=replies({"pin-audit.yml": (answer(), None),
                             "ruleset-audit.yml": ({"total_count": 0, "workflow_runs": []}, None),
                             "main-health-audit.yml": (answer(), None)})
        )
        self.assertEqual(status, 1)
        self.assertIn("no successful run at all", err)

    def test_an_unanswerable_request_is_unknown_and_does_not_fail_the_run(self):
        status, out, err = run_main(
            request=replies({"pin-audit.yml": (answer(), None),
                             "ruleset-audit.yml": (None, "api.github.com answered HTTP 403"),
                             "main-health-audit.yml": (answer(), None)})
        )
        self.assertEqual(status, 0)
        self.assertIn("unknown ruleset-audit.yml: api.github.com answered HTTP 403", out)
        self.assertIn("2 of 3 audit(s) fresh, 0 stale, 1 unknown", out)
        self.assertEqual(err, "")

    def test_the_flag_decides_the_age_not_the_constant(self):
        fresh, _, _ = run_main(request=replies({"audit": (answer(1), None)}))
        self.assertEqual(fresh, 0)
        stale, _, err = run_main(
            ["--max-age-hours", "0.5"], request=replies({"audit": (answer(1), None)})
        )
        self.assertEqual(stale, 1)
        self.assertIn("0.5h bound", err)

    def test_a_body_that_will_not_parse_is_unknown(self):
        status, out, _ = run_main(request=lambda url, token=None: ("not a dict", None))
        self.assertEqual(status, 0)
        self.assertIn("unknown pin-audit.yml", out)
        self.assertIn("unknown ruleset-audit.yml", out)
        self.assertIn("unknown main-health-audit.yml", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
