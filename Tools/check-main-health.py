#!/usr/bin/env python3
"""Fail when a check `main` requires is red, or absent, on the tip of `main`.

`main` is the branch every merge lands on, and the required checks are the gate that let
them land. A pull request with a red required check cannot merge, but nothing watched the
branch itself: a push that leaves `Validate` red, or a `Lint` step that broke after the
merge, is a red `main` until somebody pushes a repair. On 2026-12-03 it happened twice —
`68811c5` carried both `Validate` legs red and `b01f932` carried `Lint` red — and the only
thing that noticed either was a reader of the Actions tab.

This asks GitHub what the tip of `main` reports, one check at a time, and fails when a
check named in `REQUIRED_CONTEXTS` or `REVIEW_CHECK` — the one list
`Tools/check-workflows.py` holds and `Tools/check-ruleset.py` already compares the stored
ruleset with — concluded in a failure state:

- `failure`, `cancelled`, `timed_out`, `action_required`, `startup_failure` and `stale`
  are red; `cancelled` is included because a run cancelled by a shared concurrency group
  is how `main` went red on 2026-12-02 without a failing test;
- `success`, `neutral` and `skipped` are not, since GitHub itself counts `skipped` as a
  success for a required check and one of these checks is skipped beside a red one that
  is required too;
- any other completed conclusion is red as well: an unrecognised word is not a pass, and
  an audit that guessed at one would be the silence this exists to break.

It reads the tip rather than every commit: a tip that is green now is not the fault this
audit is for.

A check that has not reached a verdict is red too, once the tip has had time to produce
one. A required context with no check run at all is a merge gate waiting for a status
nothing will report — a workflow renamed or its job deleted, while `REQUIRED_CONTEXTS`
and the stored ruleset still list the old name — and one still queued or in progress is
the same wait with a run that never concludes. Neither is a fault in the first minutes: a
push to `main` starts this audit before its own checks exist, so failing at once would
turn the audit red on every healthy merge. So both are measured from when the tip landed
(`commit.committer.date`, which exists even for a context with no run at all, unlike a
check run's own timestamps) and fail past `GRACE_MINUTES`, thirty by default and
`--grace-minutes` on the command line. Today's tip of `main` is fully reported within a
few minutes of landing, so the grace is many times what a healthy branch needs. The
counts are printed either way, so a context that never ran is named before it is a fault
as well as after.

A passing run also says what it judged, because passing is not the same as judging every
check: the grace window lets a run exit 0 with a required context still queued or not
reported at all. Its last line is `state: complete` when every required context was judged
and `state: partial` when some were tolerated as early, and the workflow's closer reads
that line so its comment claims only what the run saw — every required check passed, or
nothing concluded red while some were still pending or missing.

A read that fails fails the audit. A run that cannot say whether `main` is green has not
judged it, and exiting zero would claim something it never saw. The retry, the rate-limit
test and the required checks are `Tools/check-ruleset.py`'s, imported rather than copied:
that file already asks the same API the same way, and `Tools/test_retry_drift.py` holds
every copy of the retry equal to the others, so a third would be a third fix to land.

This is not part of `Validate`. It asks the network, and a pull request's run must judge
the commit under test rather than whatever `main` currently is — otherwise every pull
request turns red whenever `main` does. `.github/workflows/main-health-audit.yml` runs it
on every push to `main`, every fifteen minutes and on demand, and files an issue when it
fails. `Tools/test_check_main_health.py` pins these rules offline, with the shapes the API
returns.

Usage:
    python Tools/check-main-health.py [--repo owner/name] [--grace-minutes 30]
"""

import argparse
import importlib.util
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
RULESET_AUDIT = HERE / "check-ruleset.py"
DEFAULT_BRANCH = "main"
API = "https://api.github.com/repos/{repo}"
TIMEOUT = 30
# What a required check has to have concluded to count as green. Everything else that is
# completed is red, a conclusion this file has never seen included: it is not a pass, and
# guessing at one would restore the silence this audit exists to break.
PASSING_CONCLUSIONS = frozenset({"success", "neutral", "skipped"})
# The one status whose conclusion means anything; everything else is still running.
COMPLETED = "completed"
# How long a commit may sit on the tip with a required context not reported or not
# concluded before that is a finding. A push starts this audit before its own checks
# exist, and a healthy `main` reports every required context within a few minutes, so
# half an hour is many times what a healthy tip needs and short enough that a gate which
# nothing reports is named the same morning rather than the next day.
GRACE_MINUTES = 30.0
# The shape GitHub writes a commit date in.
STAMP = "%Y-%m-%dT%H:%M:%SZ"

_LOADED = {}


class ReadError(Exception):
    """A read that could not say what `main` reports, so nothing was judged."""


class Outcome(NamedTuple):
    """One required context and what the tip of `main` says about it."""

    context: str
    # "passed", "failed", "pending" (not completed yet) or "missing" (no run at all).
    state: str
    conclusion: str
    url: str


class Tip(NamedTuple):
    """The commit the default branch points at, and when it landed."""

    sha: str
    committed: datetime


def now():
    """The clock, in one place so a self-test can hold it still."""
    return datetime.now(timezone.utc)


def support(tool=RULESET_AUDIT):
    """`Tools/check-ruleset.py`, which owns the retry and the required-check list.

    It is loaded by path because its name is not a Python identifier, the way that file
    loads `Tools/check-workflows.py` for the names it pins. One copy of the retry and one
    of the list is the point: a second copy is a second place to fix, and the ruleset
    audit's own self-test is what already holds the read in place.
    """
    key = str(tool)
    if key not in _LOADED:
        try:
            spec = importlib.util.spec_from_file_location("check_ruleset", tool)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        except (OSError, ImportError, SyntaxError, AttributeError) as error:
            raise ReadError(f"could not load {Path(tool).name}: {error}") from error
        _LOADED[key] = module
    return _LOADED[key]


def required_contexts(tool=RULESET_AUDIT):
    """The checks `main` requires: `REQUIRED_CONTEXTS` plus the pin review."""
    try:
        contexts = support(tool).expected_contexts()
    except AttributeError as error:
        raise ReadError(
            f"{Path(tool).name} no longer answers expected_contexts(), so the checks "
            f"`main` requires cannot be read: {error}"
        ) from error
    contexts = tuple(contexts)
    if not contexts:
        raise ReadError(
            f"{Path(tool).name} returned no required contexts, so there is nothing to "
            "judge and every tip would pass"
        )
    return contexts


def identity(run):
    """A check run's id as a number, so two runs of one name can be ordered."""
    try:
        return int(run.get("id") or 0)
    except (TypeError, ValueError):
        return 0


def latest_runs(runs):
    """The newest check run for each name.

    The read asks the API for the latest run of each name, but a name can still arrive
    twice when two apps report it, and a re-run is a run of its own: ids grow with time,
    so the largest one is the verdict that stands.
    """
    latest = {}
    for run in runs:
        name = str(run.get("name") or "")
        if not name:
            continue
        seen = latest.get(name)
        if seen is None or identity(run) >= identity(seen):
            latest[name] = run
    return latest


def judge(runs, required):
    """One `Outcome` per required context, in the order the list gives them."""
    latest = latest_runs(runs)
    outcomes = []
    for context in required:
        run = latest.get(context)
        if run is None:
            outcomes.append(Outcome(context, "missing", "", ""))
            continue
        url = str(run.get("html_url") or "")
        status = str(run.get("status") or "")
        conclusion = str(run.get("conclusion") or "")
        if status != COMPLETED:
            outcomes.append(Outcome(context, "pending", status, url))
        elif conclusion in PASSING_CONCLUSIONS:
            outcomes.append(Outcome(context, "passed", conclusion, url))
        else:
            outcomes.append(Outcome(context, "failed", conclusion or "no conclusion", url))
    return outcomes


def detail_of(error):
    """The body GitHub sent with a refusal, flattened to one short line."""
    try:
        return " ".join(error.read().decode("utf-8", "replace").split())[:200]
    except (OSError, UnicodeDecodeError):
        return ""


def refused(url, error, support_module):
    """What a refused read means, with the reason the status alone cannot give.

    A 403 is two answers: a token without the permission this read needs, and GitHub's
    exhausted request quota. The quota is read first, so a rate limit is not reported as
    a missing permission that changing it could not fix.
    """
    detail = detail_of(error)
    said = f": {detail}" if detail else ""
    if error.code == 403 and support_module.rate_limited(error, detail):
        return (
            f"HTTP 403 reading {url}: GitHub rate-limited the request, so the tip of "
            f"`main` was not judged{said}"
            f"{support_module.waiting(getattr(error, 'headers', None) or {})}. A token "
            "raises the quota, and the workflow passes `GITHUB_TOKEN`; this is not a "
            "permissions problem"
        )
    if error.code in (403, 404):
        return (
            f"HTTP {error.code} reading {url}: {detail or 'refused'}. This read needs "
            "`checks: read` for the check runs and `contents: read` for the checkout; a "
            "token without them is refused, and a private repository needs one that can "
            "see it"
        )
    return f"HTTP {error.code} reading {url}: {detail or 'no body'}"


def api(repo, path, token=None):
    """One JSON answer from the repository API, with a transient failure retried."""
    url = API.format(repo=repo) + path
    module = support()
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "main-health",
        },
    )
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        body = module.retrieve(request, TIMEOUT)
        return json.loads(body.decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise ReadError(refused(url, error, module)) from error
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        raise ReadError(f"could not read {url}: {error}") from error
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ReadError(f"could not parse the answer from {url}: {error}") from error


def tip_of(repo, token=None):
    """The commit the default branch points at, and when it landed.

    The date is what the tip's age is measured from, because a required context with no
    check run at all has no timestamp of its own to be late by, and a queued run's
    `started_at` is null until a runner picks it up.
    """
    answer = api(repo, f"/commits/{DEFAULT_BRANCH}", token)
    sha = str(answer.get("sha") or "") if isinstance(answer, dict) else ""
    if not sha:
        raise ReadError(
            f"the API answered for `{DEFAULT_BRANCH}` in {repo} with no commit sha, so "
            "there is no tip to judge"
        )
    stamp = ""
    if isinstance(answer, dict):
        commit = answer.get("commit")
        committer = commit.get("committer") if isinstance(commit, dict) else None
        stamp = str((committer or {}).get("date") or "")
    try:
        committed = datetime.strptime(stamp, STAMP).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError) as error:
        raise ReadError(
            f"the API answered for `{DEFAULT_BRANCH}` in {repo} with no commit date "
            f"({stamp or 'none'}), so the tip's age cannot be measured and a context "
            "that never reported cannot be told from one whose run has not started"
        ) from error
    return Tip(sha, committed)


def check_runs_on(repo, sha, token=None):
    """Every latest check run the API reports for one commit."""
    answer = api(repo, f"/commits/{sha}/check-runs?filter=latest&per_page=100", token)
    runs = answer.get("check_runs") if isinstance(answer, dict) else None
    if not isinstance(runs, list):
        raise ReadError(
            f"the API answered for {sha} with no check_runs list, so the checks on the "
            "tip of `main` were not read"
        )
    return [run for run in runs if isinstance(run, dict)]


def audit(repo, token=None, read_tip=None, read_runs=None, required=None):
    """(tip, outcomes, problems); a read that fails leaves the outcomes empty.

    The readers are parameters so the self-test can hand it an answer without the network,
    and so a caller can judge a ref of its own without this file growing a second path.
    """
    read_tip = read_tip or tip_of
    read_runs = read_runs or check_runs_on
    try:
        contexts = required_contexts() if required is None else tuple(required)
        tip = read_tip(repo, token)
        runs = read_runs(repo, tip.sha, token)
    except ReadError as error:
        return Tip("", now()), [], [str(error)]
    return tip, judge(runs, contexts), []


def minutes_on(tip, at=None):
    """How long the tip has been the tip, in minutes, at `at` (now by default)."""
    at = at or now()
    return (at - tip.committed).total_seconds() / 60.0


def report(repo, tip, outcomes, problems, at=None, grace=GRACE_MINUTES):
    """Print every verdict and the summary; return the exit status.

    A `FAIL: ` line goes to stderr for each red context, which is what the workflow's
    issue carries; the passes and the counts go to stdout, so a green run still shows
    which contexts were judged rather than only that nothing failed. A context that has
    not reported or not concluded is failed too, once the tip is older than `grace`: a
    push judges the tip before its own checks exist, so the first minutes say what is
    still early rather than what is broken.
    """
    for problem in problems:
        print(f"FAIL: {problem}", file=sys.stderr)
    if problems:
        return 1

    shown = tip.sha[:7]
    age = minutes_on(tip, at)
    overdue = age > grace
    minutes = max(int(age), 0)
    print(f"the tip of `{DEFAULT_BRANCH}` in {repo} is {tip.sha}")
    passed = pending = missing = 0
    red = late = 0
    for outcome in outcomes:
        if outcome.state == "passed":
            passed += 1
            print(f"ok {outcome.context}: {outcome.conclusion}")
        elif outcome.state == "failed":
            red += 1
            print(
                f"FAIL: {outcome.context} concluded {outcome.conclusion} on the tip of "
                f"`{DEFAULT_BRANCH}` ({shown}): {outcome.url}",
                file=sys.stderr,
            )
        elif outcome.state == "pending":
            pending += 1
            if overdue:
                late += 1
                print(
                    f"FAIL: {outcome.context} was still "
                    f"{outcome.conclusion or 'not started'} {minutes} minutes after the "
                    f"tip of `{DEFAULT_BRANCH}` ({shown}) landed: a required check that "
                    f"never concludes leaves every merge waiting on a status that never "
                    f"comes {outcome.url}",
                    file=sys.stderr,
                )
            else:
                print(
                    f"pending {outcome.context}: "
                    f"{outcome.conclusion or 'queued'} {minutes} minute(s) after the tip "
                    "landed, so it is neither green nor red yet"
                )
        else:
            missing += 1
            if overdue:
                late += 1
                print(
                    f"FAIL: {outcome.context} has no check run on the tip of "
                    f"`{DEFAULT_BRANCH}` ({shown}) {minutes} minutes after it landed: a "
                    "required context that nothing reports leaves every merge waiting "
                    "on a status that never comes",
                    file=sys.stderr,
                )
            else:
                print(
                    f"missing {outcome.context}: no check run on the tip of "
                    f"`{DEFAULT_BRANCH}` at all, {minutes} minute(s) after it landed"
                )
    counts = f"{passed} passed, {red} red, {pending} pending, {missing} missing"
    if red or late:
        print(
            f"{red + late} required check(s) on the tip of `{DEFAULT_BRANCH}` ({shown}) "
            f"are not green: {red} concluded in a failure state, {late} did not report "
            f"or conclude within {grace:g} minutes; {counts}",
            file=sys.stderr,
        )
        return 1
    print(
        f"ok {len(outcomes)} required check(s) on the tip of `{DEFAULT_BRANCH}` ({shown}): "
        f"none concluded in a failure state and none is overdue ({counts})"
    )
    # What the workflow's closer reads: a run that passed with a context still pending or
    # missing inside the grace window judged less than every check, and its comment must not
    # say otherwise. Printed for every passing run, so the closer never has to guess from
    # the lines above.
    print(f"state: {'complete' if not (pending or missing) else 'partial'} ({counts})")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--repo",
        default=os.environ.get("GITHUB_REPOSITORY"),
        help="owner/name; defaults to $GITHUB_REPOSITORY, which a workflow sets",
    )
    parser.add_argument(
        "--grace-minutes",
        type=float,
        default=GRACE_MINUTES,
        help=(
            "minutes a commit may sit on the tip with a required context not reported or "
            f"not concluded before that is a finding (default {GRACE_MINUTES:g})"
        ),
    )
    args = parser.parse_args(argv)

    if not args.repo:
        print(
            "FAIL: no repository: pass --repo owner/name, or set $GITHUB_REPOSITORY, "
            "which a workflow already sets",
            file=sys.stderr,
        )
        return 1
    token = os.environ.get("GITHUB_TOKEN") or None
    tip, outcomes, problems = audit(args.repo, token)
    return report(args.repo, tip, outcomes, problems, grace=args.grace_minutes)


if __name__ == "__main__":
    sys.exit(main())
