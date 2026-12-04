#!/usr/bin/env python3
"""Test the main-health audit offline, with the shapes the API returns.

The live read is exercised by `.github/workflows/main-health-audit.yml`; this file pins what
that run would mean, so a rule cannot stop firing — or a green tip start failing — without
a `Validate` run saying so:

- the contexts judged are the ones this repository pins, read from
  `Tools/check-ruleset.py` rather than copied: the seven `REQUIRED_CONTEXTS` and the pin
  review `REVIEW_CHECK`, eight in all, so the audit cannot drift onto a list of its own;
- a required context that concluded `failure`, `cancelled`, `timed_out`,
  `action_required`, `startup_failure` or `stale` is red and named with the run that
  reported it, and so is a completed conclusion the file has never seen, because an
  unrecognised word is not a pass;
- `success`, `neutral` and `skipped` are green: GitHub counts `skipped` as a success for a
  required check, and the Windows job is skipped beside the package job that is required;
- a run still queued or in progress, and a required context with no run at all, are
  printed and counted but do not fail: every push spends minutes there, and a tip with a
  context that never ran is visible without being called red;
- a non-required check run that concluded red in the same second it started is named with
  its app and its run, because a build that fails before it reads the repository never
  ran at all — the two `Workers Builds` runs do this on every commit and nothing else
  looked at them; it is reported without failing the audit, since a check nobody requires
  cannot gate a merge, and a non-required run that took time, passed, was still running
  or carried no timestamps is not called instant;
- those notices are also appended to `$GITHUB_STEP_SUMMARY` when the variable is set, so
  a green run shows them on its own page rather than only in a log nobody reads; a run
  without cosmetic reds writes nothing, and a summary that cannot be written warns
  without failing the audit;
- the newest run of a name decides, including one reported by a second app, so a re-run
  that went green is not held against a failure it replaced — and a re-run that went red
  is not hidden by the success before it;
- a read that fails fails the audit with the reason instead of a traceback, a refusal
  names the permissions the read needs, a rate-limited 403 is not reported as a missing
  permission, a shed 503 is asked again and a body that does not parse is not;
- an invocation with no repository fails instead of judging nothing.

    python3 Tools/test_check_main_health.py

Stdlib only, and no network: every case feeds `judge()` a mapping or fakes `urlopen` the
way the other audits' self-tests do.
"""

import contextlib
import importlib.util
import io
import json
import pathlib
import tempfile
import unittest
import urllib.error
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


main_health = load("check_main_health", "check-main-health.py")
check_ruleset = load("check_ruleset", "check-ruleset.py")
check_workflows = load("check_workflows", "check-workflows.py")

REQUIRED = main_health.required_contexts()
LINT = "Lint workflows and shell"
WORKERS = "Workers Builds: cloudflare-network-diagnostic-tool-v1-0"
WORKERS_APP = "Cloudflare Workers and Pages"
INSTANT = "2026-12-04T01:32:39Z"


def check_run(
    context,
    conclusion="success",
    status="completed",
    number=1,
    url=None,
    app=None,
    started=None,
    completed=None,
):
    """One check run as the API lists it; timestamps and app only when given."""
    run = {
        "name": context,
        "status": status,
        "conclusion": conclusion,
        "id": number,
        "html_url": url or f"https://github.com/o/r/actions/runs/{number}",
    }
    if started is not None:
        run["started_at"] = started
    if completed is not None:
        run["completed_at"] = completed
    if app is not None:
        run["app"] = app
    return run


def workers(
    conclusion="failure",
    status="completed",
    number=700,
    app=None,
    started=INSTANT,
    completed=INSTANT,
):
    """The Cloudflare build this audit found red on every commit without running."""
    return check_run(
        WORKERS,
        conclusion,
        status=status,
        number=number,
        app=app if app is not None else {"name": WORKERS_APP},
        started=started,
        completed=completed,
    )


def green(number=1):
    """Every required context, passed."""
    return [
        check_run(context, number=number + index)
        for index, context in enumerate(REQUIRED)
    ]


def with_lint(conclusion="failure", status="completed", number=99):
    """Every required context passed but `Lint`, which is set to `conclusion`."""
    runs = [run for run in green() if run["name"] != LINT]
    runs.append(check_run(LINT, conclusion, status=status, number=number))
    return runs


class TheList(unittest.TestCase):
    """The checks judged are the ones the repository pins, not a copy of them."""

    def test_the_audit_judges_the_checks_the_repository_pins(self):
        self.assertEqual(tuple(check_ruleset.expected_contexts()), tuple(REQUIRED))
        self.assertEqual(8, len(REQUIRED))
        self.assertIn(LINT, REQUIRED)
        self.assertIn(check_workflows.REVIEW_CHECK, REQUIRED)
        self.assertIn("Validate (Node 20, Python 3.12)", REQUIRED)


class Judge(unittest.TestCase):
    """What one answer about the tip of `main` means."""

    def test_a_green_tip_has_no_failure(self):
        outcomes = main_health.judge(green(), REQUIRED)
        self.assertEqual([], [outcome for outcome in outcomes if outcome.state != "passed"])
        self.assertEqual(len(REQUIRED), len(outcomes))
        self.assertEqual(list(REQUIRED), [outcome.context for outcome in outcomes])

    def test_every_failure_conclusion_is_named(self):
        for conclusion in (
            "failure",
            "cancelled",
            "timed_out",
            "action_required",
            "startup_failure",
            "stale",
        ):
            with self.subTest(conclusion=conclusion):
                outcomes = main_health.judge(with_lint(conclusion), REQUIRED)
                red = [outcome for outcome in outcomes if outcome.state == "failed"]
                self.assertEqual(1, len(red), outcomes)
                self.assertEqual(LINT, red[0].context)
                self.assertEqual(conclusion, red[0].conclusion)
                self.assertIn("/runs/99", red[0].url)

    def test_a_conclusion_the_file_does_not_know_is_red(self):
        outcomes = main_health.judge(with_lint("interrupted"), REQUIRED)
        red = [outcome for outcome in outcomes if outcome.state == "failed"]
        self.assertEqual(1, len(red), outcomes)
        self.assertEqual("interrupted", red[0].conclusion)

    def test_a_completed_run_with_no_conclusion_is_red(self):
        outcomes = main_health.judge(with_lint(""), REQUIRED)
        red = [outcome for outcome in outcomes if outcome.state == "failed"]
        self.assertEqual(1, len(red), outcomes)
        self.assertEqual("no conclusion", red[0].conclusion)

    def test_the_non_blocking_conclusions_are_green(self):
        for conclusion in ("success", "neutral", "skipped"):
            with self.subTest(conclusion=conclusion):
                outcomes = main_health.judge(with_lint(conclusion), REQUIRED)
                self.assertEqual(
                    [], [outcome for outcome in outcomes if outcome.state != "passed"]
                )

    def test_an_unfinished_check_is_pending_not_red(self):
        for status in ("queued", "in_progress", "requested", "waiting"):
            with self.subTest(status=status):
                outcomes = main_health.judge(with_lint("", status=status), REQUIRED)
                pending = [outcome for outcome in outcomes if outcome.state == "pending"]
                self.assertEqual(1, len(pending), outcomes)
                self.assertEqual(status, pending[0].conclusion)
                self.assertEqual(
                    [], [outcome for outcome in outcomes if outcome.state == "failed"]
                )

    def test_a_required_context_with_no_run_is_missing_not_red(self):
        runs = [run for run in green() if run["name"] != LINT]
        outcomes = main_health.judge(runs, REQUIRED)
        missing = [outcome for outcome in outcomes if outcome.state == "missing"]
        self.assertEqual(1, len(missing), outcomes)
        self.assertEqual(LINT, missing[0].context)
        self.assertEqual([], [outcome for outcome in outcomes if outcome.state == "failed"])

    def test_the_newest_run_of_a_name_decides(self):
        replayed_green = [check_run(LINT, "failure", number=1)]
        replayed_green.append(check_run(LINT, "success", number=2))
        outcomes = main_health.judge(
            [run for run in green() if run["name"] != LINT] + replayed_green, REQUIRED
        )
        self.assertIn("passed", [outcome.state for outcome in outcomes])

        replayed_red = [check_run(LINT, "success", number=1)]
        replayed_red.append(check_run(LINT, "failure", number=2))
        outcomes = main_health.judge(
            [run for run in green() if run["name"] != LINT] + replayed_red, REQUIRED
        )
        red = [outcome for outcome in outcomes if outcome.state == "failed"]
        self.assertEqual(1, len(red), outcomes)
        self.assertEqual("failure", red[0].conclusion)

    def test_a_name_reported_by_a_second_app_takes_the_newest(self):
        runs = [run for run in green() if run["name"] != LINT]
        runs.append(check_run(LINT, "failure", number=4))
        runs.append(check_run(LINT, "success", number=5))
        outcomes = main_health.judge(runs, REQUIRED)
        self.assertEqual([], [outcome for outcome in outcomes if outcome.state != "passed"])

    def test_a_check_outside_the_required_list_is_ignored(self):
        runs = green()
        runs.append(check_run("Some other check", "failure", number=500))
        outcomes = main_health.judge(runs, REQUIRED)
        self.assertEqual([], [outcome for outcome in outcomes if outcome.state != "passed"])

    def test_a_run_with_no_name_is_ignored(self):
        runs = green()
        runs.append({"id": 501, "status": "completed", "conclusion": "failure"})
        outcomes = main_health.judge(runs, REQUIRED)
        self.assertEqual([], [outcome for outcome in outcomes if outcome.state != "passed"])


class CosmeticFailures(unittest.TestCase):
    """Non-required checks that conclude red in the same second they start."""

    def test_a_non_required_check_that_fails_without_running_is_named_with_its_app(self):
        found = main_health.cosmetic_failures(green() + [workers()], REQUIRED)
        self.assertEqual(1, len(found), found)
        self.assertEqual(WORKERS, found[0].context)
        self.assertEqual(WORKERS_APP, found[0].app)
        self.assertEqual("failure", found[0].conclusion)
        self.assertIn("/runs/700", found[0].url)

    def test_a_required_check_that_fails_without_running_is_left_to_the_required_list(self):
        self.assertEqual([], main_health.cosmetic_failures(with_lint("failure"), REQUIRED))

    def test_a_non_required_failure_that_took_time_is_not_called_cosmetic(self):
        ran = workers(completed="2026-12-04T01:47:00Z")
        self.assertEqual([], main_health.cosmetic_failures(green() + [ran], REQUIRED))

    def test_a_non_required_pass_or_unfinished_run_is_not_cosmetic(self):
        for run in (
            workers(conclusion="success"),
            workers(conclusion="", status="in_progress"),
        ):
            with self.subTest(conclusion=run["conclusion"], status=run["status"]):
                self.assertEqual(
                    [], main_health.cosmetic_failures(green() + [run], REQUIRED)
                )

    def test_a_run_with_no_timestamps_is_not_called_instant(self):
        unmeasured = check_run(
            WORKERS, "failure", number=701, app={"name": WORKERS_APP}
        )
        self.assertEqual(
            [], main_health.cosmetic_failures(green() + [unmeasured], REQUIRED)
        )

    def test_the_newest_run_of_a_name_decides(self):
        replaced = workers(number=1, conclusion="failure")
        green_now = workers(number=2, conclusion="success")
        self.assertEqual(
            [],
            main_health.cosmetic_failures(green() + [replaced, green_now], REQUIRED),
        )

        was_green = workers(number=1, conclusion="success")
        red_now = workers(number=2, conclusion="failure")
        found = main_health.cosmetic_failures(
            green() + [was_green, red_now], REQUIRED
        )
        self.assertEqual(1, len(found), found)

    def test_the_app_slug_is_named_when_the_app_has_no_name(self):
        slugged = workers(app={"name": "", "slug": "cloudflare-workers-and-pages"})
        found = main_health.cosmetic_failures(green() + [slugged], REQUIRED)
        self.assertEqual("cloudflare-workers-and-pages", found[0].app)

    def test_two_apps_are_listed_by_app_then_check(self):
        runs = green() + [
            workers(number=702),
            check_run(
                "Build another thing",
                "failure",
                number=703,
                app={"name": "Another App"},
                started=INSTANT,
                completed=INSTANT,
            ),
        ]
        found = main_health.cosmetic_failures(runs, REQUIRED)
        self.assertEqual(["Another App", WORKERS_APP], [item.app for item in found])


class Report(unittest.TestCase):
    """What a run says, and the status it exits with."""

    def invoke(self, argv=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = main_health.main(argv)
        return status, out.getvalue(), err.getvalue()

    def audit_with(self, runs=None, tip="a" * 40, failure=None):
        """`main()` over a faked read: the tip, then the check runs on it."""
        def read_tip(_repo, _token=None):
            if failure is not None:
                raise main_health.ReadError(failure)
            return tip

        def read_runs(_repo, _sha, _token=None):
            return green() if runs is None else runs

        return mock.patch.multiple(
            main_health,
            tip_of=read_tip,
            check_runs_on=read_runs,
        )

    def test_a_green_tip_exits_zero_and_shows_every_check(self):
        with self.audit_with():
            status, out, err = self.invoke(["--repo", "o/r"])
        self.assertEqual(0, status, err)
        self.assertEqual(
            len(REQUIRED),
            sum(
                1
                for line in out.splitlines()
                if line.startswith("ok ") and ": success" in line
            ),
        )
        self.assertIn("none concluded in a failure state", out)
        self.assertIn("8 passed, 0 red", out)
        self.assertEqual("", err)

    def test_a_red_tip_exits_one_and_names_the_check_and_its_run(self):
        with self.audit_with(with_lint("failure")):
            status, out, err = self.invoke(["--repo", "o/r"])
        self.assertEqual(1, status)
        self.assertIn(f"FAIL: {LINT} concluded failure on the tip of `main`", err)
        self.assertIn("/runs/99", err)
        self.assertIn("1 required check(s)", err)
        self.assertIn("1 red", err)

    def test_a_pending_check_is_counted_without_failing(self):
        with self.audit_with(with_lint("", status="in_progress")):
            status, out, err = self.invoke(["--repo", "o/r"])
        self.assertEqual(0, status, err)
        self.assertIn(f"pending {LINT}: in_progress", out)
        self.assertIn("1 pending", out)
        self.assertEqual("", err)

    def test_a_missing_check_is_counted_without_failing(self):
        with self.audit_with([run for run in green() if run["name"] != LINT]):
            status, out, err = self.invoke(["--repo", "o/r"])
        self.assertEqual(0, status, err)
        self.assertIn(f"missing {LINT}: no check run", out)
        self.assertIn("1 missing", out)

    def test_a_read_that_fails_exits_one_with_the_reason(self):
        with self.audit_with(failure="HTTP 503 reading https://api.github.com: no answer"):
            status, out, err = self.invoke(["--repo", "o/r"])
        self.assertEqual(1, status)
        self.assertIn("FAIL: HTTP 503 reading", err)
        self.assertNotIn("ok ", out)

    def test_a_cosmetic_red_is_reported_without_failing(self):
        with self.audit_with(green() + [workers()]):
            status, out, err = self.invoke(["--repo", "o/r"])
        self.assertEqual(0, status, err)
        self.assertIn(f"notice {WORKERS}: {WORKERS_APP} concluded failure", out)
        self.assertIn("never ran", out)
        self.assertIn("cannot block a merge", out)
        self.assertIn("/runs/700", out)
        self.assertIn("1 non-required red without running", out)
        self.assertIn("none concluded in a failure state", out)
        self.assertEqual("", err)

    def test_a_green_run_puts_the_cosmetic_notices_in_the_step_summary(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "summary.md"
            with mock.patch.dict(
                main_health.os.environ, {main_health.STEP_SUMMARY: str(path)}
            ):
                with self.audit_with(green() + [workers()]):
                    status, out, err = self.invoke(["--repo", "o/r"])
            body = path.read_text(encoding="utf-8")
        self.assertEqual(0, status, err)
        self.assertIn("## Non-required checks that are red without running", body)
        self.assertIn(WORKERS, body)
        self.assertIn(WORKERS_APP, body)
        self.assertIn("/runs/700", body)
        self.assertIn("1 non-required red without running", out)

    def test_a_green_run_without_cosmetic_reds_writes_no_summary(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "summary.md"
            with mock.patch.dict(
                main_health.os.environ, {main_health.STEP_SUMMARY: str(path)}
            ):
                with self.audit_with():
                    status, _out, _err = self.invoke(["--repo", "o/r"])
            self.assertEqual(0, status)
            self.assertFalse(path.exists())

    def test_a_step_summary_that_cannot_be_written_does_not_fail_the_audit(self):
        with tempfile.TemporaryDirectory() as folder:
            missing = pathlib.Path(folder) / "no-such-dir" / "summary.md"
            with mock.patch.dict(
                main_health.os.environ, {main_health.STEP_SUMMARY: str(missing)}
            ):
                with self.audit_with(green() + [workers()]):
                    status, out, err = self.invoke(["--repo", "o/r"])
        self.assertEqual(0, status, err)
        self.assertIn("warning: could not write the step summary", err)
        self.assertNotIn("FAIL", err)
        self.assertIn(WORKERS, out)

    def test_a_summary_cell_escapes_a_pipe(self):
        self.assertEqual(r"a\|b", main_health.cell("a|b"))

    def test_a_required_red_still_fails_beside_a_cosmetic_one(self):
        runs = [run for run in green() if run["name"] != LINT]
        runs += [check_run(LINT, "failure", number=99), workers()]
        with self.audit_with(runs):
            status, out, err = self.invoke(["--repo", "o/r"])
        self.assertEqual(1, status)
        self.assertIn(f"FAIL: {LINT}", err)
        self.assertIn(WORKERS, out)
        self.assertIn("1 non-required red without running", err)

    def test_no_repository_fails_instead_of_judging_nothing(self):
        with mock.patch.dict(main_health.os.environ, {}, clear=True):
            status, out, err = self.invoke([])
        self.assertEqual(1, status)
        self.assertIn("no repository", err)
        self.assertNotIn("ok ", out)


class Answer:
    """A response shaped like the one `urlopen` returns, with a body that can be read."""

    def __init__(self, payload=b"{}"):
        self.payload = payload

    def read(self):
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Reads(unittest.TestCase):
    """The two requests the audit makes, and what a refused one means."""

    def test_the_tip_is_read_from_main_and_then_its_check_runs(self):
        asked = []

        def api(repo, path, token=None):
            asked.append((repo, path))
            if path == "/commits/main":
                return {"sha": "abc123"}
            return {"check_runs": green()}

        with mock.patch.object(main_health, "api", api):
            sha, outcomes, _cosmetic, problems = main_health.audit("o/r")

        self.assertEqual("abc123", sha)
        self.assertEqual([], problems)
        self.assertEqual(
            [
                ("o/r", "/commits/main"),
                ("o/r", "/commits/abc123/check-runs?filter=latest&per_page=100"),
            ],
            asked,
        )
        self.assertEqual(len(REQUIRED), len(outcomes))

    def test_a_tip_with_no_sha_is_not_judged(self):
        with mock.patch.object(main_health, "api", lambda *a, **k: {"message": "Not Found"}):
            sha, outcomes, _cosmetic, problems = main_health.audit("o/r")
        self.assertEqual("", sha)
        self.assertEqual([], outcomes)
        self.assertEqual(1, len(problems), problems)
        self.assertIn("no commit sha", problems[0])

    def test_a_refusal_names_the_permissions_the_read_needs(self):
        refused = urllib.error.HTTPError(
            "https://api.github.com/x",
            403,
            "Forbidden",
            {"x-ratelimit-remaining": "42"},
            io.BytesIO(b'{"message": "Resource not accessible by integration"}'),
        )
        with mock.patch("urllib.request.urlopen", side_effect=[refused]):
            _sha, _outcomes, _cosmetic, problems = main_health.audit("o/r")
        self.assertEqual(1, len(problems), problems)
        self.assertIn("HTTP 403", problems[0])
        self.assertIn("checks: read", problems[0])
        self.assertIn("Resource not accessible", problems[0])

    def test_a_rate_limited_403_is_not_read_as_a_missing_permission(self):
        limited = urllib.error.HTTPError(
            "https://api.github.com/x",
            403,
            "Forbidden",
            {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1767225600"},
            io.BytesIO(b'{"message": "API rate limit exceeded"}'),
        )
        with mock.patch("urllib.request.urlopen", side_effect=[limited]):
            _sha, _outcomes, _cosmetic, problems = main_health.audit("o/r")
        self.assertEqual(1, len(problems), problems)
        self.assertIn("rate-limited", problems[0])
        self.assertIn("quota resets", problems[0])
        self.assertNotIn("checks: read", problems[0])

    def test_a_shed_503_is_asked_again(self):
        shed = urllib.error.HTTPError(
            "https://api.github.com/x",
            503,
            "Service Unavailable",
            {},
            io.BytesIO(b"try later"),
        )
        body = json.dumps({"sha": "abc123"}).encode("utf-8")
        with mock.patch(
            "urllib.request.urlopen", side_effect=[shed, Answer(body)]
        ) as asked:
            with mock.patch("time.sleep"):
                sha, _outcomes, _cosmetic, problems = main_health.audit(
                    "o/r",
                    read_runs=lambda _repo, _sha, _token=None: green(),
                    required=REQUIRED,
                )
        self.assertEqual("abc123", sha)
        self.assertEqual([], problems)
        self.assertEqual(2, asked.call_count)

    def test_a_body_that_does_not_parse_is_not_asked_again(self):
        with mock.patch(
            "urllib.request.urlopen", side_effect=[Answer(b"not json")]
        ) as asked:
            _sha, _outcomes, _cosmetic, problems = main_health.audit("o/r")
        self.assertEqual(1, len(problems), problems)
        self.assertIn("could not parse", problems[0])
        self.assertEqual(1, asked.call_count)

    def test_a_successful_read_parses_the_commit(self):
        body = json.dumps({"sha": "abc123"}).encode("utf-8")
        with mock.patch("urllib.request.urlopen", side_effect=[Answer(body)]):
            self.assertEqual("abc123", main_health.tip_of("o/r"))


if __name__ == "__main__":
    unittest.main()
