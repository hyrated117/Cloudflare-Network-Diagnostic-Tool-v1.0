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

Every required context is a job in `ci.yml` or `pin-review.yml`, so GitHub Actions reports
all of them, and only a run whose `app.slug` is `github-actions` is judged. A check run is
named by the app that posted it, and another app can post one under a required name, so a
stranger's newer run must not decide the verdict in either direction: hiding a red or
faking a green. A context whose only run came from another app is missing, and the finding
names that app, so a wrong slug shows itself rather than reading as a check nobody reports.

It reads the tip for the required judgment: a tip that is green now is not the fault this
audit is for. The streak notice below is the one part that reads a window of commits, and
only to name a check that is red across it.

A check that has not reached a verdict is red too, once the tip has had time to produce
one. A required context with no check run from GitHub Actions is a merge gate waiting for
a status nothing will report — a workflow renamed or its job deleted, while
`REQUIRED_CONTEXTS` and the stored ruleset still list the old name — and one still queued
or in progress is the same wait with a run that never concludes. Neither is a fault in the
first minutes: a push to `main` starts this audit before its own checks exist, so failing
at once would turn the audit red on every healthy merge. So both are measured from when
the tip landed (`commit.committer.date`, which exists even for a context with no run that
counts, unlike a check run's own timestamps) and fail past `GRACE_MINUTES`, thirty by
default and `--grace-minutes` on the command line. Today's tip of `main` is fully reported
within a few minutes of landing, so the grace is many times what a healthy branch needs.
The counts are printed either way, so a context that never reported is named before it is
a fault as well as after.

A passing run also says what it judged, because passing is not the same as judging every
check: the grace window lets a run exit 0 with a required context still queued or not
reported at all. Its last line is `state: complete` when every required context was judged
and `state: partial` when some were tolerated as early, and the workflow's closer reads
that line so its comment claims only what the run saw — every required check passed, or
nothing concluded red while some were still pending or missing.

The required list is not the whole picture. A check nobody requires can be red on every
recent commit: this repository's two `Workers Builds` runs conclude `failure` on each of
them, because the build fails before it reads a byte of the repository, and since neither
is required it blocks nothing and `judge()` never looks at it. So the audit also reads
the newest `HISTORY` commits of `main` (five) and their check runs, and names a
non-required check that concluded red on every one of those commits that reported it,
with the app that reported it and how many of the window's commits it covered. One
commit is not a streak: a check has to have reported on at least two of them, because one
merge can carry a broken check without that being the state of the branch, and a check
still queued on any of them is not counted as red there. The newest run of each name on
each commit decides, as it does on the tip, so a re-run that went green clears the streak.
The notice also says when every run reported a zero-second duration, with the duration
that was measured rather than a claim about what the run did: a zero-second duration is
what the timestamps say, and the run's own log is where the reason is. The report does
not fail the audit: the check cannot gate a merge, and no push to this repository can
repair a build that fails before the checkout, so failing would leave `main` health
permanently red over the exact condition this paragraph exists to tell apart from a real
red. The same notices are appended to the run's step summary when GitHub provides one,
and so is every finding that fails the audit, because a run's log is read by nobody who
was not already looking for a failure and the summary sits on the run's own page; a
summary that cannot be written is a warning, not a failure.

A read that fails fails the audit. A run that cannot say whether `main` is green has not
judged it, and exiting zero would claim something it never saw. The retry, the rate-limit
test and the required checks are `Tools/check-ruleset.py`'s, imported rather than copied:
that file already asks the same API the same way, and `Tools/test_retry_drift.py` holds
every copy of the retry equal to the others, so a third would be a third fix to land.

This is not part of `Validate`. It asks the network, and a pull request's run must judge
the commit under test rather than whatever `main` currently is — otherwise every pull
request turns red whenever `main` does. `.github/workflows/main-health-audit.yml` runs it
on every push to `main` and on demand, and files an issue when it fails; its header dates
what its declared cron had produced, and `Tools/check-audit-runs.py` prints the current
count of `schedule` runs on every run. `Tools/test_check_main_health.py` pins these rules
offline, with the shapes the API returns.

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
# The app that reports every required context: `ci.yml`'s jobs and `pin-review.yml`'s job
# are all GitHub Actions jobs, and GitHub's own app carries this slug on each run. It is
# the slug rather than a display name, and the `app` object is GitHub's record of who sent
# the run, so a check reported under a required name by anything else is not the gate.
REQUIRED_APP = "github-actions"
# The one status whose conclusion means anything; everything else is still running.
COMPLETED = "completed"
# Where GitHub hands a step a file whose Markdown it shows on the run's own page.
STEP_SUMMARY = "GITHUB_STEP_SUMMARY"
# How long a commit may sit on the tip with a required context not reported or not
# concluded before that is a finding. A push starts this audit before its own checks
# exist, and a healthy `main` reports every required context within a few minutes, so
# half an hour is many times what a healthy tip needs and short enough that a gate which
# nothing reports is named the same morning rather than the next day.
GRACE_MINUTES = 30.0
# The shape GitHub writes a commit date in.
STAMP = "%Y-%m-%dT%H:%M:%SZ"
# What one page of check runs holds, and how many pages are walked at most. The ceiling
# is what keeps a repository that keeps answering full pages from looping forever; ten
# pages is a thousand runs, far past any commit this audit watches, even with every re-run
# the read now sees.
PAGE_SIZE = 100
MAX_PAGES = 10
# How many recent commits the streak notice reads. Five is enough for a check that has
# been red since it landed to stand out, and small enough that the read stays a handful
# of requests beside the one that judges the tip.
HISTORY = 5
# How many of those commits a check must have reported on before it is called a streak.
# One commit is not one: a single merge can carry a broken check while the branch is fine.
MIN_STREAK = 2

_LOADED = {}


class ReadError(Exception):
    """A read that could not say what `main` reports, so nothing was judged."""


class Outcome(NamedTuple):
    """One required context and what the tip of `main` says about it."""

    context: str
    # "passed", "failed", "pending" (not completed yet) or "missing" (no run from the app
    # `main` pins, whether or not another app posted one under the name).
    state: str
    conclusion: str
    url: str
    # The app that posted a run of this name when it is not the app `main` pins, so the
    # finding can name it; empty when the run judged is the pinned one, the name has no
    # run at all, or the state is not "missing".
    reported_by: str = ""


class Repeated(NamedTuple):
    """A check nobody requires that concluded red on every recent commit that ran it."""

    context: str
    # The app that reported the run, so a reader knows which integration to fix.
    app: str
    conclusion: str
    # How many of the window's commits reported it, and how many commits were read.
    commits: int
    total: int
    # Every one of those runs reported a zero-second duration.
    instant: bool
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


def app_slug(run):
    """The slug GitHub records for the app that reported a run, or "" when it has none."""
    app = run.get("app")
    if not isinstance(app, dict):
        return ""
    return str(app.get("slug") or "")


def latest_runs(runs, app=None):
    """The newest check run for each name, from `app` alone when one is named.

    The API is asked for every run, but a name can still arrive twice when two apps
    report it, and a re-run is a run of its own: ids grow with time, so the largest one is
    the verdict that stands. `app` is the pin: a run another app posted under a required
    name is not that name's verdict, so it is skipped rather than ordered.
    """
    latest = {}
    for run in runs:
        name = str(run.get("name") or "")
        if not name or (app is not None and app_slug(run) != app):
            continue
        seen = latest.get(name)
        if seen is None or identity(run) >= identity(seen):
            latest[name] = run
    return latest


def seconds_between(started, completed):
    """How long a run took, or `None` when either timestamp is missing or unreadable."""
    try:
        start = datetime.fromisoformat(str(started).replace("Z", "+00:00"))
        end = datetime.fromisoformat(str(completed).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return (end - start).total_seconds()


def app_of(run):
    """The app that reported a run, by name, or by slug, or as unnamed."""
    app = run.get("app")
    if not isinstance(app, dict):
        return "an unnamed app"
    return str(app.get("name") or app.get("slug") or "an unnamed app")


def repeated_failures(history, required):
    """Non-required checks that concluded red on every recent commit that ran them.

    `history` is `(sha, runs)` for each sampled commit, newest first. A check can be red
    on the tip and still be this merge's fault, and it can gate nothing and so be looked
    at by nobody: this repository's two `Workers Builds` runs conclude `failure` on every
    commit, because the build fails before it reads the repository. A check that is red
    across the window is the branch's state rather than one commit's, so it is reported by
    check and by app with how many of the window's commits it covered.

    A check must have reported on `MIN_STREAK` commits to be a streak: one commit can
    carry a broken check while the branch is fine. A run that has not concluded on any of
    them is not red there, so a check still queued on the newest commit does not lose a
    streak it already had on the older ones. A passing conclusion on any commit breaks it,
    and the newest run of each name on each commit decides, as it does on the tip, so a
    re-run that went green clears the streak.

    `instant` says every one of those runs reported `started_at == completed_at`. It is
    left false when any run has no timestamps or ones that put it before it started: a
    missing duration is not a measured zero, and neither is a negative one.
    """
    required_names = set(required)
    reported = {}
    for _sha, runs in history:
        for name, run in latest_runs(runs).items():
            reported.setdefault(name, []).append(run)
    total = len(history)
    found = []
    for name, runs in reported.items():
        if name in required_names:
            continue
        if len(runs) < MIN_STREAK:
            continue
        if any(str(run.get("status") or "") != COMPLETED for run in runs):
            continue
        if any(
            str(run.get("conclusion") or "") in PASSING_CONCLUSIONS for run in runs
        ):
            continue
        newest = max(runs, key=identity)
        durations = [
            seconds_between(run.get("started_at"), run.get("completed_at"))
            for run in runs
        ]
        found.append(
            Repeated(
                name,
                app_of(newest),
                str(newest.get("conclusion") or "") or "no conclusion",
                len(runs),
                total,
                all(seconds == 0 for seconds in durations),
                str(newest.get("html_url") or ""),
            )
        )
    return sorted(found, key=lambda item: (item.app.casefold(), item.context))


def cell(text):
    """One table cell, with the Markdown a cell would read as markup escaped.

    A check name is text an app chooses, and a table row is one line of `|`-separated
    cells. A newline in a name would end the row, a `|` would start a column, `&`, `<`
    and `>` would be read as HTML, and a backtick would close the code span the name is
    wrapped in. A code span is no shelter either: GitHub still reads `[x](url)`, `~~x~~`,
    `*x*` and `_x_` inside one, and autolinks a bare `https://…`, which is how a
    third-party app's own name turned into a link in the App column. So the whitespace is
    collapsed to single spaces — the row stays one line — and everything that is markup
    is escaped, each as its HTML entity so the character itself is what is read. The pipe
    becomes an entity rather than a backslash escape, which some table renderers still
    read as a column break.
    """
    flat = " ".join(str(text).split())
    return (
        flat.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("|", "&#124;")
        .replace("`", "&#96;")
        .replace("[", "&#91;")
        .replace("]", "&#93;")
        .replace("\\", "&#92;")
        .replace("*", "&#42;")
        .replace("_", "&#95;")
        .replace("~", "&#126;")
        # The colon is what makes a bare URL an autolink, and an entity leaves the text
        # reading as it was: `https&#58;//example` shows `https://example` and links to
        # nothing.
        .replace(":", "&#58;")
    )


def step_summary(repeated, findings, counts=""):
    """Append the run's verdict and notices to the step summary, when it has one.

    A run's log is read by nobody who was not already looking for a failure, so the
    summary is the one surface a run shows on its own page. A green run's streaks go
    there, and so does every finding that failed the audit: the run an issue is filed
    about is the one whose page should say why without a log. Writing it is best effort:
    a summary that cannot be written must not change the audit's verdict, so the failure
    is a warning line and a `False` the caller can ignore, never a `FAIL`. A row links its
    run only when the API supplied a page for it: an app can report a check run without
    one, and a link built from nothing reads as the bare word `build` pointing nowhere, so
    the row says `no run link` instead. A green run with nothing to notice writes nothing
    at all, so the file's presence keeps meaning the page said something.
    """
    path = os.environ.get(STEP_SUMMARY)
    if not path or not (repeated or findings):
        return False
    rows = []
    if findings:
        rows += [
            "## Main health: findings",
            "",
            "The audit failed; each finding below is why.",
            "",
        ]
        rows += [f"- {cell(finding)}" for finding in findings]
        rows.append("")
        if counts:
            rows += [f"Totals: {counts}", ""]
    if repeated:
        rows += [
            "## Non-required checks red on every recent commit",
            "",
            f"{len(repeated)} check(s) concluded red on every one of the last "
            f"{repeated[0].total} commits of `main` that ran it. None is a required "
            "context, so none can block a merge, but each one is a red mark on the "
            "repository.",
            "",
            "| Check | App | Conclusion | Commits | Run |",
            "| --- | --- | --- | --- | --- |",
        ]
        for item in repeated:
            # The page a run is reported on is the app's to supply and not every app
            # supplies one; a link built from an empty `html_url` is `[build]()`, which
            # renders as the bare word "build" and opens nothing. The cell names the
            # absence in words rather than writing a link to nowhere.
            run = f"[build]({item.url})" if item.url.strip() else "no run link"
            conclusion = item.conclusion
            if item.instant:
                conclusion += " (zero-second)"
            rows.append(
                f"| <code>{cell(item.context)}</code> | <code>{cell(item.app)}</code> "
                f"| {cell(conclusion)} | {item.commits} of {item.total} | {run} |"
            )
        rows.append("")
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(rows) + "\n")
    except OSError as error:
        print(
            f"warning: could not write the step summary {path}: {error}",
            file=sys.stderr,
        )
        return False
    return True


def judge(runs, required):
    """One `Outcome` per required context, in the order the list gives them.

    A context is judged only from a run the app that reports it posted: every required
    context is a `ci.yml` or `pin-review.yml` job, so GitHub Actions reports all of them,
    and a run another app posts under the same name is not the gate. A context whose only
    run came from another app is missing, and names that app in `reported_by`, so a wrong
    slug is visible in the finding rather than reading as a check nobody reports.
    """
    pinned = latest_runs(runs, REQUIRED_APP)
    newest = latest_runs(runs)
    outcomes = []
    for context in required:
        run = pinned.get(context)
        if run is None:
            other = newest.get(context)
            outcomes.append(
                Outcome(context, "missing", "", "", app_of(other) if other else "")
            )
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
    """Every check run the API reports for one commit, page by page.

    One page is not every run: a commit carries more than a hundred check runs as soon
    as enough apps report on it, and a required context left on page two would be judged
    missing. The read asks for `filter=all` rather than `latest`: GitHub's `latest` keeps
    one run per name across apps, so a newer run another app posted under a required name
    would push GitHub Actions' own run out of the answer and the pin could not be checked
    at all. Runs come newest first, so the ones a push created sit on the first pages, and
    `latest_runs()` then takes the newest run of each name.
    """
    runs = []
    for page in range(1, MAX_PAGES + 1):
        answer = api(
            repo,
            f"/commits/{sha}/check-runs?filter=all&per_page={PAGE_SIZE}&page={page}",
            token,
        )
        chunk = answer.get("check_runs") if isinstance(answer, dict) else None
        if not isinstance(chunk, list):
            raise ReadError(
                f"the API answered for {sha} with no check_runs list on page {page}, so "
                "the checks on the tip of `main` were not read"
            )
        runs.extend(run for run in chunk if isinstance(run, dict))
        if len(chunk) < PAGE_SIZE:
            break
    return runs


def recent_commits(repo, token=None):
    """The newest `HISTORY` commits on the default branch, newest first.

    The tip is normally the first of them; the audit still judges the tip it read when a
    listing raced it, so a commit made between the two reads is not judged on either.
    """
    answer = api(repo, f"/commits?sha={DEFAULT_BRANCH}&per_page={HISTORY}", token)
    if not isinstance(answer, list):
        raise ReadError(
            f"the API answered for `{DEFAULT_BRANCH}` in {repo} with no commit list, so "
            "the recent commits a streak would be measured over were not read"
        )
    shas = [str(item.get("sha") or "") for item in answer if isinstance(item, dict)]
    shas = [sha for sha in shas if sha]
    if not shas:
        raise ReadError(
            f"the API answered for `{DEFAULT_BRANCH}` in {repo} with no commits, so the "
            "recent commits a streak would be measured over were not read"
        )
    return shas


def audit(
    repo, token=None, read_tip=None, read_runs=None, read_history=None, required=None
):
    """(tip, outcomes, repeated, problems); a read that fails leaves the rest empty.

    The readers are parameters so the self-test can hand it an answer without the network,
    and so a caller can judge a ref of its own without this file growing a second path.
    The tip's runs are read once and reused when the tip is the first of the recent
    commits, which is what `recent_commits()` returns.
    """
    read_tip = read_tip or tip_of
    read_runs = read_runs or check_runs_on
    read_history = read_history or recent_commits
    try:
        contexts = required_contexts() if required is None else tuple(required)
        tip = read_tip(repo, token)
        shas = [str(sha) for sha in read_history(repo, token)]
        # A tip that raced the listing is still judged: it is the commit this audit is
        # about, and leaving it out would judge required contexts on an older commit.
        if tip.sha not in shas:
            shas.insert(0, tip.sha)
        runs = read_runs(repo, tip.sha, token)
        history = [
            (sha, runs if sha == tip.sha else read_runs(repo, sha, token))
            for sha in shas
        ]
    except ReadError as error:
        return Tip("", now()), [], [], [str(error)]
    return tip, judge(runs, contexts), repeated_failures(history, contexts), []


def minutes_on(tip, at=None):
    """How long the tip has been the tip, in minutes, at `at` (now by default)."""
    at = at or now()
    return (at - tip.committed).total_seconds() / 60.0


def report(repo, tip, outcomes, repeated, problems, at=None, grace=GRACE_MINUTES):
    """Print every verdict, write the summary, and return the exit status.

    A `FAIL: ` line goes to stderr for each finding, which is what the workflow's issue
    carries; the passes, the counts and the streak notices go to stdout, so a green run
    still shows which contexts were judged and which non-required checks are red on every
    recent commit without a merge at stake, rather than only that nothing failed. A
    context that has not
    reported or not concluded is failed too, once the tip is older than `grace`: a push
    judges the tip before its own checks exist, so the first minutes say what is still
    early rather than what is broken. Every finding is also written to the step summary,
    with the streak notices, in one block after the verdict is known, so a run that
    fails says why on its own page and not only in a log the issue links to.
    """
    findings = []
    for problem in problems:
        print(f"FAIL: {problem}", file=sys.stderr)
        findings.append(problem)
    if problems:
        # Nothing was judged, so there are no counts: the reason is the finding.
        step_summary(repeated, findings)
        return 1

    shown = tip.sha[:7]
    # A commit whose committer date is ahead of this clock has not been the tip for a
    # negative time, and an unclamped age reads "not yet" forever: a required context
    # that never reported would never be overdue, so the audit would pass a gate it had
    # not judged. The age is clamped so no line prints negative minutes, and a stamp that
    # far in the future is named below instead of passing.
    raw = minutes_on(tip, at)
    age = max(raw, 0.0)
    overdue = age > grace
    minutes = int(age)
    print(f"the tip of `{DEFAULT_BRANCH}` in {repo} is {tip.sha}")
    passed = pending = missing = 0
    red = late = 0
    for outcome in outcomes:
        if outcome.state == "passed":
            passed += 1
            print(f"ok {outcome.context}: {outcome.conclusion}")
        elif outcome.state == "failed":
            red += 1
            message = (
                f"{outcome.context} concluded {outcome.conclusion} on the tip of "
                f"`{DEFAULT_BRANCH}` ({shown}): {outcome.url}"
            )
            print(f"FAIL: {message}", file=sys.stderr)
            findings.append(message)
        elif outcome.state == "pending":
            pending += 1
            if overdue:
                late += 1
                message = (
                    f"{outcome.context} was still "
                    f"{outcome.conclusion or 'not started'} {minutes} minutes after the "
                    f"tip of `{DEFAULT_BRANCH}` ({shown}) landed: a required check that "
                    f"never concludes leaves every merge waiting on a status that never "
                    f"comes {outcome.url}"
                )
                print(f"FAIL: {message}", file=sys.stderr)
                findings.append(message)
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
                elsewhere = (
                    f"the newest run of that name came from {outcome.reported_by}, not "
                    f"from `{REQUIRED_APP}`, and a run another app reports is not the "
                    "gate; "
                    if outcome.reported_by
                    else ""
                )
                message = (
                    f"{outcome.context} has no check run from `{REQUIRED_APP}` on the "
                    f"tip of `{DEFAULT_BRANCH}` ({shown}) {minutes} minutes after it "
                    f"landed: {elsewhere}a required context that nothing reports leaves "
                    "every merge waiting on a status that never comes"
                )
                print(f"FAIL: {message}", file=sys.stderr)
                findings.append(message)
            else:
                noted = (
                    f" — the newest run of that name came from {outcome.reported_by}, "
                    "which does not count"
                    if outcome.reported_by
                    else ""
                )
                print(
                    f"missing {outcome.context}: no check run from `{REQUIRED_APP}` on "
                    f"the tip of `{DEFAULT_BRANCH}` at all{noted}, {minutes} minute(s) "
                    "after it landed"
                )
    for item in repeated:
        duration = (
            " (a zero-second duration on each, so the timestamps say the run did not "
            "last a second)"
            if item.instant
            else ""
        )
        print(
            f"notice {item.context}: {item.app} concluded {item.conclusion} on all "
            f"{item.commits} of the last {item.total} commits of `{DEFAULT_BRANCH}` "
            f"that ran it{duration}, so no recent commit carries a green verdict from "
            f"it; it is not required, so it cannot block a merge: {item.url}"
        )
    counts = f"{passed} passed, {red} red, {pending} pending, {missing} missing"
    if repeated:
        counts = (
            f"{counts}, {len(repeated)} non-required check(s) red on every recent commit"
        )
    if red or late:
        print(
            f"{red + late} required check(s) on the tip of `{DEFAULT_BRANCH}` ({shown}) "
            f"are not green: {red} concluded in a failure state, {late} did not report "
            f"or conclude within {grace:g} minutes; {counts}",
            file=sys.stderr,
        )
        step_summary(repeated, findings, counts)
        return 1
    if raw < -grace and (pending or missing):
        message = (
            f"the tip of `{DEFAULT_BRANCH}` ({shown}) is stamped {int(-raw)} "
            f"minutes in the future, so how long it has been the tip cannot be measured "
            f"and {pending + missing} required check(s) that have not concluded cannot be "
            f"told from ones whose run has not started; {counts}"
        )
        print(f"FAIL: {message}", file=sys.stderr)
        findings.append(message)
        step_summary(repeated, findings, counts)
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
    step_summary(repeated, findings, counts)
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
    tip, outcomes, repeated, problems = audit(args.repo, token)
    return report(
        args.repo, tip, outcomes, repeated, problems, grace=args.grace_minutes
    )


if __name__ == "__main__":
    sys.exit(main())
