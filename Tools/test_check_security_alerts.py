#!/usr/bin/env python3
"""Test the alert-register check offline, with the shape the API returns.

The live read is exercised by `.github/workflows/security-scan.yml`; this file pins what
that run would mean, so a disagreement cannot stop being reported (and a matching register
cannot start failing) without a `Validate` run saying so:

- the shipped `docs/Security-Alerts.md` parses, its reading rows agree with its own
  register rows, and the answers built from those rows pass — so the file cannot be
  reworded out of the shape this check reads and pass by saying nothing;
- an alert open in the API that the register calls dismissed, an open alert with no row at
  all, a count row that disagrees with the API, a row dismissed in the API with no row
  here, a row the API does not hold, and a row the API reports dismissed while the register
  calls it open each fail, naming the alert;
- a register whose `Open alerts`, `Dismissed` or `Tool` row has been renamed or lost fails
  as unreadable, and so does one with two rows for the same alert, no `State` column, a
  row with no `State` cell, or a `State` word this check does not know;
- the state is read from the column its header names, so a column added after `State`
  cannot flip every row;
- a register naming a tool the API answers something else for fails, since the comparison
  would otherwise judge one tool's list against another's reading;
- a disagreement is read twice: a dismissal that lands between the two lists is reported
  as a move and passes, while one that stays there fails both times;
- the read's page cap fails instead of comparing a truncated list, and the findings are
  written as `::error` annotations on the register and to the run's step summary;
- a refused read names `security-events: read`, while a rate-limited 403 (`x-ratelimit-
  remaining: 0`, `retry-after`, or a body that says "rate limit") is reported as the
  quota and never as the permission — the two share a status but not a fix;
- `--report-only`, the mode a pull request runs in, turns the same findings into warnings
  on the register, writes the step summary with that verdict and exits 0, and a refused
  read is a warning there too — a branch must not turn red because another merge moved the
  tab, which is the run on the merge's job to report.

    python3 Tools/test_check_security_alerts.py

Stdlib only, and no network: every case feeds `audit()` a text and a reader, and the
refusal cases fake `retrieve` the way the other audits' self-tests do.
"""

import contextlib
import importlib.util
import io
import os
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


check = load("check_security_alerts", "check-security-alerts.py")

HEADER = """# Code-Scanning Alert Register

| Property | Value |
| --- | --- |
"""

TABLE = """
| Alert | Rule | Severity | Where scanned | Last scan | Fix | State |
| --- | --- | --- | --- | --- | --- | --- |
"""


def register(rows=(), open_row="none", dismissed_row="auto", tool="`AI Scan`, category `security-generic`"):
    """A register shaped like the real one; `rows` is (number, "open"|"dismissed") pairs.

    A row argument of `None` leaves that row out, which is what an unreadable register is;
    `dismissed_row` counts the dismissed rows unless it is given explicitly.
    """
    if dismissed_row == "auto":
        dismissed = sum(1 for _number, state in rows if state == "dismissed")
        dismissed_row = f"{dismissed} (`#4`–`#13`), 2026-12-08" if dismissed else "none"
    lines = [HEADER]
    if open_row is not None:
        lines.append(f"| Open alerts | {open_row} |\n")
    if dismissed_row is not None:
        lines.append(f"| Dismissed | {dismissed_row} |\n")
    if tool is not None:
        lines.append(f"| Tool | {tool} |\n")
    lines.append(TABLE)
    for number, state in rows:
        sentence = (
            "**Dismissed** 2026-12-08, fix on `main`"
            if state == "dismissed"
            else "**Open**"
        )
        lines.append(
            f"| `#{number}` | CWE-400 resource use | medium | `server/index.js:83` "
            f"| 2026-11-22 | `a07c88c` | {sentence} |\n"
        )
    return "".join(lines)


def alert(number, state="dismissed", tool="AI Scan"):
    """One code-scanning alert as the API returns it."""
    return {
        "number": number,
        "state": state,
        "tool": {"name": tool, "guid": None, "version": None},
        "rule": {"id": "ai-scan/cwe-400", "severity": "warning"},
    }


def answers(rows):
    """The two API lists implied by register rows."""
    return (
        [alert(number, "open") for number, state in rows if state == "open"],
        [alert(number, "dismissed") for number, state in rows if state == "dismissed"],
    )


def reader(open_alerts, dismissed_alerts):
    """A `read(state, tool)` that keeps answering the same two lists."""

    def read(state, _tool):
        return open_alerts if state == "open" else dismissed_alerts

    return read


def audit_both(text, open_alerts, dismissed_alerts):
    """`audit()` for one text and two lists, the way main() hands it a reader."""
    return check.audit(text, reader(open_alerts, dismissed_alerts))


TEN = [(number, "dismissed") for number in range(4, 14)]


class Matching(unittest.TestCase):
    def test_shipped_register_matches_its_own_rows(self):
        text = (HERE.parent / "docs" / "Security-Alerts.md").read_text(encoding="utf-8")
        reading, problems = check.read_register(text)
        self.assertEqual(problems, [])
        rows = sorted(reading.rows.items())
        self.assertTrue(rows, "the shipped register has no alert rows")
        self.assertEqual(reading.open_count, sum(state == "open" for _number, state in rows))
        self.assertEqual(
            reading.dismissed_count,
            sum(state == "dismissed" for _number, state in rows),
        )
        open_alerts, dismissed_alerts = answers(rows)
        self.assertEqual(audit_both(text, open_alerts, dismissed_alerts), [])

    def test_none_and_digits_both_read_as_zero(self):
        for open_row in ("none", "0", "None"):
            with self.subTest(open_row=open_row):
                text = register((), open_row=open_row, dismissed_row="none")
                self.assertEqual(audit_both(text, [], []), [])

    def test_main_reports_a_matching_register(self):
        text = (HERE.parent / "docs" / "Security-Alerts.md").read_text(encoding="utf-8")
        reading, problems = check.read_register(text)
        self.assertEqual(problems, [])
        open_alerts, dismissed_alerts = answers(sorted(reading.rows.items()))

        def api(_repo, state, _tool, _token=None):
            return open_alerts if state == "open" else dismissed_alerts

        output = io.StringIO()
        with mock.patch.object(check, "api_alerts", side_effect=api):
            with contextlib.redirect_stdout(output):
                status = check.main(["--repo", "owner/name"])
        self.assertEqual(status, 0)
        self.assertIn(
            f"ok docs/Security-Alerts.md: {reading.open_count} open and "
            f"{reading.dismissed_count} dismissed AI Scan alert(s) match",
            output.getvalue(),
        )


class Counts(unittest.TestCase):
    def test_open_count_disagreeing_with_the_api_fails(self):
        open_alerts, dismissed_alerts = answers(TEN + [(14, "open")])
        problems = audit_both(register(TEN), open_alerts, dismissed_alerts)
        self.assertEqual(len(problems), 2, problems)
        self.assertIn("`Open alerts` row says 0", problems[0])
        self.assertIn("1 open AI Scan alert(s) (#14)", problems[0])
        self.assertIn("#14", problems[1])

    def test_dismissed_count_disagreeing_with_the_api_fails(self):
        open_alerts, dismissed_alerts = answers(TEN + [(14, "dismissed")])
        problems = audit_both(register(TEN), open_alerts, dismissed_alerts)
        self.assertEqual(len(problems), 2, problems)
        self.assertIn("`Dismissed` row says 10", problems[0])
        self.assertIn("11 dismissed AI Scan alert(s)", problems[0])
        self.assertIn("the register has no row for it", problems[1])

    def test_a_row_declared_count_can_disagree_with_its_rows(self):
        open_alerts, dismissed_alerts = answers(TEN)
        text = register(TEN, dismissed_row="9 (`#4`–`#13`), 2026-12-08")
        problems = audit_both(text, open_alerts, dismissed_alerts)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("`Dismissed` row says 9", problems[0])


class Rows(unittest.TestCase):
    def test_alert_recorded_dismissed_but_open_in_the_api_fails(self):
        problems = audit_both(register(TEN), [alert(6, "open")], [])
        self.assertTrue(any("records #6 as dismissed" in problem for problem in problems), problems)

    def test_open_alert_with_no_row_fails(self):
        open_alerts, dismissed_alerts = answers(TEN + [(14, "open")])
        problems = audit_both(register(TEN), open_alerts, dismissed_alerts)
        self.assertTrue(
            any("#14 is open in the code-scanning API" in problem for problem in problems),
            problems,
        )

    def test_api_dismissal_with_no_row_fails(self):
        open_alerts, dismissed_alerts = answers(TEN + [(14, "dismissed")])
        problems = audit_both(register(TEN), open_alerts, dismissed_alerts)
        self.assertTrue(
            any("reports #14 dismissed, and the register has no row" in problem for problem in problems),
            problems,
        )

    def test_row_the_api_does_not_hold_fails(self):
        open_alerts, dismissed_alerts = answers([(4, "dismissed")])
        problems = audit_both(register(TEN), open_alerts, dismissed_alerts)
        self.assertTrue(
            any("records #13 as dismissed" in problem and "does not report it dismissed" in problem for problem in problems),
            problems,
        )

    def test_row_recorded_open_but_dismissed_by_the_api_fails(self):
        text = register([(4, "open")], open_row="1", dismissed_row="none")
        problems = audit_both(text, [], [alert(4, "dismissed")])
        self.assertTrue(
            any("records #4 as open" in problem and "reports it dismissed" in problem for problem in problems),
            problems,
        )

    def test_row_recorded_open_but_absent_from_the_api_fails(self):
        text = register([(4, "open")], open_row="1", dismissed_row="none")
        problems = audit_both(text, [], [])
        self.assertTrue(
            any("records #4 as open" in problem and "does not report it open" in problem for problem in problems),
            problems,
        )

    def test_two_rows_for_one_alert_fail(self):
        problems = audit_both(register(TEN + [(4, "dismissed")]), [], [])
        self.assertTrue(any("more than one row" in problem and "#4" in problem for problem in problems), problems)

    def test_an_alert_without_a_number_fails(self):
        problems = audit_both(register(TEN), [{"state": "open"}], [])
        self.assertTrue(any("carry no number" in problem for problem in problems), problems)


class Shape(unittest.TestCase):
    def test_missing_reading_rows_fail(self):
        for keyword, argument in (
            ("Open alerts", "open_row"),
            ("Dismissed", "dismissed_row"),
            ("Tool", "tool"),
        ):
            with self.subTest(row=keyword):
                text = register(TEN, **{argument: None})
                problems = audit_both(text, [], [])
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(f"no `{keyword}` row", problems[0])

    def test_a_count_row_without_a_number_fails(self):
        problems = audit_both(register(TEN, open_row="some"), [], [])
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("no `Open alerts` row carrying a count", problems[0])

    def test_a_register_naming_another_tool_fails(self):
        problems = audit_both(register(TEN, tool="`CodeQL`"), [], [alert(4, "dismissed", "AI Scan")])
        self.assertTrue(any("names the tool 'CodeQL'" in problem for problem in problems), problems)

    def test_state_is_read_from_its_named_column(self):
        text = (
            "| Property | Value |\n| --- | --- |\n| Open alerts | none |\n"
            "| Dismissed | 1 (`#4`–`#4`), 2026-12-08 |\n| Tool | `AI Scan` |\n\n"
            "| Alert | State | Notes |\n| --- | --- | --- |\n"
            "| `#4` | **Dismissed** 2026-12-08 | re-read later |\n"
        )
        self.assertEqual(audit_both(text, [], [alert(4, "dismissed")]), [])

    def test_a_table_with_no_state_column_fails(self):
        text = (
            "| Property | Value |\n| --- | --- |\n| Open alerts | none |\n"
            "| Dismissed | 1, 2026-12-08 |\n| Tool | `AI Scan` |\n\n"
            "| Alert | Rule |\n| --- | --- |\n| `#4` | CWE-400 |\n"
        )
        problems = audit_both(text, [], [])
        self.assertTrue(any("no `State` column" in problem for problem in problems), problems)

    def test_a_row_with_no_state_cell_fails(self):
        text = (
            "| Property | Value |\n| --- | --- |\n| Open alerts | none |\n"
            "| Dismissed | 1, 2026-12-08 |\n| Tool | `AI Scan` |\n\n"
            "| Alert | State |\n| --- | --- |\n| `#4` |\n"
        )
        problems = audit_both(text, [], [])
        self.assertTrue(any("no cell under the `State` column" in problem for problem in problems), problems)

    def test_a_state_word_this_check_does_not_know_fails(self):
        text = (
            "| Property | Value |\n| --- | --- |\n| Open alerts | none |\n"
            "| Dismissed | 1, 2026-12-08 |\n| Tool | `AI Scan` |\n\n"
            "| Alert | State |\n| --- | --- |\n| `#4` | **Fixed** 2026-12-08 |\n"
        )
        problems = audit_both(text, [], [])
        self.assertTrue(any("neither `Dismissed` nor `Open`" in problem for problem in problems), problems)


class Reading(unittest.TestCase):
    def test_a_race_between_the_two_lists_is_read_again_and_passes(self):
        calls = {"open": 0}

        def read(state, _tool):
            if state == "open":
                calls["open"] += 1
                return [alert(4, "open")] if calls["open"] == 1 else []
            return [alert(number) for number in range(4, 14)]

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            problems = check.audit(register(TEN), read)
        self.assertEqual(problems, [])
        self.assertIn("move as it asked them", output.getvalue())

    def test_a_drift_that_survives_the_second_read_fails(self):
        problems = check.audit(register(TEN), reader([alert(4, "open")], []))
        self.assertTrue(any("records #4 as dismissed" in problem for problem in problems), problems)

    def test_the_page_cap_fails_instead_of_comparing_a_truncated_list(self):
        page = [alert(number) for number in range(1, 101)]
        with mock.patch.object(check, "fetch", return_value=page):
            with self.assertRaises(check.ReadError) as caught:
                check.api_alerts("owner/name", "dismissed", "AI Scan")
        self.assertIn("still answering full pages", str(caught.exception))

    def test_a_full_list_is_read_page_by_page(self):
        first = [alert(number) for number in range(1, 101)]
        second = [alert(101)]
        with mock.patch.object(check, "fetch", side_effect=[first, second]):
            found = check.api_alerts("owner/name", "dismissed", "AI Scan")
        self.assertEqual(len(found), 101)


class Reporting(unittest.TestCase):
    def test_findings_are_annotated_on_the_register(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            check.annotate(["the register says 0 open, the API says 1"])
        self.assertIn(
            "::error file=docs/Security-Alerts.md::the register says 0 open, the API "
            "says 1",
            output.getvalue(),
        )

    def test_annotations_stop_at_the_budget_and_count_the_rest(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            check.annotate([f"finding {number}" for number in range(12)])
        self.assertEqual(output.getvalue().count("::error"), 10)
        self.assertIn("2 further finding(s) are in the log above", output.getvalue())

    def test_the_step_summary_lists_every_finding(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "summary.md")
            with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": path}):
                self.assertTrue(check.step_summary(["one", "two"]))
            with open(path, encoding="utf-8") as handle:
                written = handle.read()
        self.assertIn("## Alert register: findings", written)
        self.assertIn("- one\n- two", written)

    def test_a_green_run_writes_no_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "summary.md")
            with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": path}):
                self.assertFalse(check.step_summary([]))
            self.assertFalse(os.path.exists(path))

    def test_a_failing_main_annotates_and_summarises(self):
        open_alerts = [alert(14, "open")]

        def api(_repo, state, _tool, _token=None):
            return open_alerts if state == "open" else [alert(number) for number in range(4, 14)]

        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "summary.md")
            with mock.patch.object(check, "api_alerts", side_effect=api):
                with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": path}):
                    with contextlib.redirect_stdout(output):
                        with contextlib.redirect_stderr(io.StringIO()):
                            status = check.main(["--repo", "owner/name"])
            self.assertEqual(status, 1)
            self.assertIn("::error file=docs/Security-Alerts.md::", output.getvalue())
            with open(path, encoding="utf-8") as handle:
                self.assertIn("#14 is open", handle.read())


class ReportOnly(unittest.TestCase):
    """A pull request's run reports what it finds and stays green.

    The mode exists because the register records what GitHub stores, not what the commit
    under test changes: a branch must not turn red because another merge moved the tab, and
    the run on the merge is what fails on the same findings.
    """

    def test_a_disagreement_is_a_warning_and_the_run_stays_green(self):
        def api(_repo, state, _tool, _token=None):
            if state == "open":
                return [alert(14, "open")]
            return [alert(number) for number in range(4, 14)]

        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "summary.md")
            with mock.patch.object(check, "api_alerts", side_effect=api):
                with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": path}):
                    with contextlib.redirect_stdout(output):
                        with contextlib.redirect_stderr(io.StringIO()):
                            status = check.main(
                                ["--repo", "owner/name", "--report-only"]
                            )
            with open(path, encoding="utf-8") as handle:
                written = handle.read()
        self.assertEqual(status, 0)
        text = output.getvalue()
        self.assertIn("::warning file=docs/Security-Alerts.md::", text)
        self.assertNotIn("::error", text)
        self.assertNotIn("FAIL:", text)
        self.assertIn("this run is report-only", text)
        self.assertIn("report-only", written)
        self.assertIn("#14 is open", written)

    def test_a_matching_register_says_so_and_writes_no_summary(self):
        text = (HERE.parent / "docs" / "Security-Alerts.md").read_text(encoding="utf-8")
        reading, problems = check.read_register(text)
        self.assertEqual(problems, [])
        open_alerts, dismissed_alerts = answers(sorted(reading.rows.items()))

        def api(_repo, state, _tool, _token=None):
            return open_alerts if state == "open" else dismissed_alerts

        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "summary.md")
            with mock.patch.object(check, "api_alerts", side_effect=api):
                with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": path}):
                    with contextlib.redirect_stdout(output):
                        status = check.main(
                            ["--repo", "owner/name", "--report-only"]
                        )
            self.assertFalse(os.path.exists(path))
        self.assertEqual(status, 0)
        self.assertIn("ok docs/Security-Alerts.md", output.getvalue())
        self.assertIn("(report-only run)", output.getvalue())

    def test_a_refused_read_is_a_warning_and_the_run_stays_green(self):
        def api(_repo, _state, _tool, _token=None):
            raise check.ReadError(
                "HTTP 403 reading the code-scanning API: refused. This read needs an "
                "authenticated token with `security-events: read`"
            )

        output = io.StringIO()
        with mock.patch.object(check, "api_alerts", side_effect=api):
            with contextlib.redirect_stdout(output):
                with contextlib.redirect_stderr(io.StringIO()):
                    status = check.main(["--repo", "owner/name", "--report-only"])
        self.assertEqual(status, 0)
        self.assertIn("::warning file=docs/Security-Alerts.md::", output.getvalue())
        self.assertIn("security-events: read", output.getvalue())


def http_error(code, body=b'{"message": "error"}', headers=None):
    return urllib.error.HTTPError(
        "https://api.github.com/", code, "error", headers or {}, io.BytesIO(body)
    )


class Refusals(unittest.TestCase):
    def fetch_with(self, error):
        module = mock.Mock()
        module.retrieve.side_effect = error
        module.rate_limited.return_value = False
        with mock.patch.object(check, "support", return_value=module):
            with self.assertRaises(check.ReadError) as caught:
                check.fetch("https://api.github.com/repos/o/r/code-scanning/alerts")
        return str(caught.exception)

    def test_a_refused_read_names_the_permission(self):
        for code in (401, 403, 404):
            with self.subTest(code=code):
                message = self.fetch_with(http_error(code))
                self.assertIn("security-events: read", message)
                self.assertIn("GITHUB_TOKEN", message)
                self.assertNotIn("rate-limited", message)

    def test_a_rate_limited_read_is_not_a_permission_problem(self):
        module = mock.Mock()
        module.retrieve.side_effect = http_error(
            403, b'{"message": "API rate limit exceeded"}', {"x-ratelimit-remaining": "0"}
        )
        module.rate_limited.return_value = True
        module.waiting.return_value = "; the quota resets at 2026-12-08T12:00:00Z"
        with mock.patch.object(check, "support", return_value=module):
            with self.assertRaises(check.ReadError) as caught:
                check.fetch("https://api.github.com/repos/o/r/code-scanning/alerts")
        message = str(caught.exception)
        self.assertIn("rate-limited", message)
        self.assertIn("not a permissions problem", message)
        self.assertNotIn("security-events: read", message)


if __name__ == "__main__":
    unittest.main(verbosity=2)
