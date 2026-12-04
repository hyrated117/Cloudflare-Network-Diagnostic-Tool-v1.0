#!/usr/bin/env python3
"""Fail when a scheduled audit has not succeeded for more than a day and a half.

`pin-audit.yml`, `ruleset-audit.yml` and `main-health-audit.yml` ask GitHub what it stores
or reports instead of reading the tree — a release tag re-pointed under a commit that
already passed, a stored ruleset edited so a check no longer blocks, a required check that
concluded red on the tip of `main`. Nothing gates on any of them: their runs
are rows in the Actions tab, and a failure reaches a reader through the issue they open,
not through a merge button. That makes their own schedule the one thing that can fail and
report nothing at all. GitHub disables a `schedule` trigger in a public repository after
sixty days without activity, and a scheduled run can also be dropped when its minute is
busy; either way the tab keeps showing the last green run, and a green row from three
weeks ago looks exactly like an audit that ran this morning.

So this asks the Actions API for each audit's last *successful* run and fails when it is
older than `--max-age-hours` (36 by default: one daily run may be late or dropped, two in
a row may not). A run is aged from when it concluded rather than when it was queued, so a
run that waited for a runner does not read as stale while it is still the newest success,
and the line names the event that produced it — a `workflow_dispatch` proves the audit's
own code, token and issue path still work, while a `schedule` proves the cron still fires,
and the difference is worth seeing. A workflow that has never succeeded fails as well: no
green run is not a fresh one. So does finding no `*-audit.yml` at all, because an audit
renamed out of that spelling would otherwise stop being watched and pass by watching
nothing.

Which workflows to watch is read from the tree, by the name this repository writes them
with. `Tools/check-workflows.py` holds those same files to their triggers, their token
and their issue, and `Tools/test_check_audit_runs.py` holds this list to that one, so a
third scheduled audit cannot land unwatched.

The request itself is not a verdict. A refused, unreachable or unreadable answer is printed
as `unknown` and does not fail the run, which is the opposite of the other checks on
purpose: this runs inside `Validate`, which is required on `main`, and a merge must not be
blocked by an outage in the API that reports on the audits when nothing in the change is
wrong. A stale date is something the API said; no answer is not.

`GITHUB_TOKEN` lifts the unauthenticated quota, which is 60 requests an hour per address;
this makes one request per audit, on each of the two `Validate` legs.

Usage:
    python Tools/check-audit-runs.py [--repo owner/name] [--max-age-hours 36]
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
# The spelling every scheduled audit in this repository uses. A workflow renamed out of it
# stops being watched, which is why finding none is a failure of its own rather than a
# quiet pass over an empty list.
AUDIT = "*-audit.y*ml"
# One daily run may be late or dropped; two in a row may not, so a day and a half.
MAX_AGE_HOURS = 36.0
# The shape GitHub writes both timestamps in.
STAMP = "%Y-%m-%dT%H:%M:%SZ"


def audits(directory=WORKFLOWS):
    """Every workflow file named as a scheduled audit, in name order."""
    return sorted(path.name for path in Path(directory).glob(AUDIT))


def newest_success(body):
    """The run the API answered as the newest success, or None when there is none.

    The request asks for `status=success&per_page=1`, so the first entry is the one to
    age. `total_count` is not trusted on its own: a body that says 0 while carrying a run
    would otherwise read as a workflow that has never finished green.
    """
    runs = body.get("workflow_runs") if isinstance(body, dict) else None
    if not isinstance(runs, list) or not runs:
        return None
    first = runs[0]
    return first if isinstance(first, dict) else None


def moment_of(run):
    """When a run concluded, or None when neither stamp can be read.

    `updated_at` is when the run finished, which is what makes it a success; `created_at`
    is when its trigger fired. A run that waited hours for a runner would age from the
    wrong end of its own life if only the second were read, so the first is preferred and
    the second is the fallback for an answer that omits it.
    """
    for key in ("updated_at", "created_at"):
        value = run.get(key)
        if isinstance(value, str):
            try:
                return datetime.strptime(value, STAMP).replace(tzinfo=timezone.utc)
            except ValueError:
                continue
    return None


def verdict(name, run, now, bound):
    """(state, message) for one audit: True fresh, False not, None nothing is known.

    The bound is exclusive — a run exactly `bound` hours old still counts — so the flag
    is the first age that fails and a test can pin both sides of it. The event is named
    when the answer carries one: a dispatch and a schedule both prove the workflow runs,
    and only the second proves the cron still fires.
    """
    if run is None:
        return False, (
            f"{name} has no successful run at all, so nothing it audits has ever been "
            "confirmed"
        )
    moment = moment_of(run)
    if moment is None:
        return None, (
            f"{name}: the run the API returned carries no readable date, so its age is "
            "unknown"
        )
    event = run.get("event")
    by = f", by {event}" if isinstance(event, str) and event else ""
    age = (now - moment).total_seconds() / 3600.0
    stamp = moment.strftime(STAMP)
    if age > bound:
        return False, (
            f"{name} last succeeded {age:.1f}h ago ({stamp}{by}), more than the "
            f"{bound:g}h bound. A schedule that stops firing reports nothing: GitHub "
            "disables a `schedule` in a public repository after sixty days without "
            "activity, and a scheduled run is dropped when its minute is busy. Dispatch "
            "the workflow once by hand, then confirm its schedule is still enabled"
        )
    return True, f"{name} last succeeded {age:.1f}h ago ({stamp}{by})"


def runs_url(repo, workflow):
    """The one-request lookup for a workflow's newest successful run."""
    return (
        f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/runs"
        "?status=success&per_page=1"
    )


def ask(url, token=None):
    """The parsed body, or None and why there is none.

    Every way the answer can fail to arrive is one message: this reports on audits, and a
    reader needs to know that nothing was judged rather than which layer refused.
    """
    headers = {"User-Agent": "check-audit-runs", "Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8")), None
    except urllib.error.HTTPError as error:
        return None, f"api.github.com answered HTTP {error.code}"
    except urllib.error.URLError as error:
        return None, f"cannot reach api.github.com: {error.reason}"
    except (ValueError, OSError) as error:
        return None, f"api.github.com returned something this cannot read ({error})"


def main(argv=None, request=None, now=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--repo",
        default=os.environ.get("GITHUB_REPOSITORY"),
        help="owner/name; defaults to $GITHUB_REPOSITORY, which a workflow sets",
    )
    parser.add_argument(
        "--max-age-hours",
        type=float,
        default=MAX_AGE_HOURS,
        help=f"hours a last success may be old (default: {MAX_AGE_HOURS:g})",
    )
    args = parser.parse_args(argv)

    names = audits()
    if not names:
        print(
            "FAIL: no `*-audit.yml` under .github/workflows, so there is no scheduled "
            "audit to watch: a workflow renamed out of that spelling stops being checked "
            "by this, which is not the same as being fresh",
            file=sys.stderr,
        )
        return 1
    if not args.repo:
        print(
            "FAIL: no repository: pass --repo owner/name, or set GITHUB_REPOSITORY, "
            "which a workflow sets",
            file=sys.stderr,
        )
        return 1

    token = os.environ.get("GITHUB_TOKEN") or None
    moment_now = now or datetime.now(timezone.utc)
    fresh = stale = unknown = 0
    for name in names:
        body, problem = (request or ask)(runs_url(args.repo, name), token)
        if problem is None and not isinstance(body, dict):
            # A 200 carrying something other than an object is unreadable, not a workflow
            # with no runs: calling it "never succeeded" would blame the schedule for an
            # answer this could not parse.
            problem = "api.github.com returned something this cannot read (not a JSON object)"
        if problem:
            state = None
            message = f"{name}: {problem}, so nothing is known about it"
        else:
            state, message = verdict(
                name, newest_success(body), moment_now, args.max_age_hours
            )
        if state is None:
            unknown += 1
            print(f"unknown {message}")
        elif state:
            fresh += 1
            print(f"ok {message}")
        else:
            stale += 1
            print(f"FAIL: {message}", file=sys.stderr)

    print(f"{fresh} of {len(names)} audit(s) fresh, {stale} stale, {unknown} unknown")
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
