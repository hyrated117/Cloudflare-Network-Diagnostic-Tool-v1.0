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

`--dispatch-stale` is the repair, and it is deliberately not part of `Validate`. Starting
a run is `actions: write`, and `ci.yml` is required on every pull request and runs for any
branch anyone pushes, so that job keeps `actions: read`: enough to notice a stale audit,
not enough to start one with the token of a required check. This mode is run by
`dispatch-stale-audits.yml`, on a hand dispatch, and nothing else calls it. A stale audit
is dispatched on `--ref` (`main` by default) unless a run of it is already queued or
working: a second run would conclude as well, and no audit carries a `concurrency:` group
to stop it, so both would comment on the one issue that records how long a fault lasted.
A refused dispatch fails the run, since that is the one outcome this mode exists to
prevent; a request that cannot be answered is still `unknown` and passes, with nothing
dispatched, because an outage in the API is not a stale audit. The stale line itself
names this workflow, so a reader who reaches it from the required check is handed the
repair rather than an instruction to dispatch something by hand and work out which file
that means.

Usage:
    python Tools/check-audit-runs.py [--repo owner/name] [--max-age-hours 36]
    python Tools/check-audit-runs.py --dispatch-stale [--ref main]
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
    and only the second proves the cron still fires. The repair is named as the workflow
    that performs it rather than as a hand dispatch the reader has to find: the required
    job that prints this holds `actions: read`, so the file it names is the only thing in
    front of a reader that can start the missing run.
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
            "`.github/workflows/dispatch-stale-audits.yml` once from the Actions tab, "
            "then confirm this audit's schedule is still enabled"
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


def open_runs_url(repo, workflow):
    """The lookup a dispatch would be added to: a workflow's newest runs, whatever state."""
    return (
        f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/runs"
        "?per_page=10"
    )


def dispatch_url(repo, workflow):
    """The one request that starts a workflow run on a ref."""
    return (
        f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/dispatches"
    )


def open_run(body):
    """The run of a workflow that is waiting or working, or None when there is none.

    A dispatch beside one is a second run of the same audit: none of the three carries a
    `concurrency:` group, so both conclude, and both report on the one issue — the record
    of how long a fault lasted, doubled. The newest few are read rather than only the
    first, because a run that queued behind one that has since finished will still
    conclude. A body that carries no run list is read as no open run: whether the audit is
    stale has already been answered, and this only decides whether to add another.
    """
    runs = body.get("workflow_runs") if isinstance(body, dict) else None
    if not isinstance(runs, list):
        return None
    for run in runs:
        if isinstance(run, dict) and str(run.get("status") or "") != "completed":
            return run
    return None


def submit(url, ref, token=None):
    """Ask GitHub to start a run of a workflow on `ref`; why it could not, or None.

    The answer is a 204 with no body, so there is no run to name afterwards: the dispatch
    is recorded by the run it started, which the next look at the audit's newest success
    finds. Every refusal is one message, as in `ask`, because the reader's next step is the
    same for all of them — check the token's scope, which is what `actions: write` is for.
    """
    payload = json.dumps({"ref": ref}).encode("utf-8")
    headers = {
        "User-Agent": "check-audit-runs",
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=20):
            return None
    except urllib.error.HTTPError as error:
        return f"api.github.com answered HTTP {error.code}"
    except urllib.error.URLError as error:
        return f"cannot reach api.github.com: {error.reason}"
    except OSError as error:
        return f"api.github.com returned something this cannot read ({error})"


def dispatch_note(run, now, bound):
    """Why an audit was dispatched, in the line the repair prints for it."""
    if run is None:
        return "has no successful run at all"
    moment = moment_of(run)
    if moment is None:
        return "last succeeded at a date the API did not make readable"
    age = (now - moment).total_seconds() / 3600.0
    return f"last succeeded {age:.1f}h ago, past the {bound:g}h bound"


def main(argv=None, request=None, send=None, now=None):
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
    parser.add_argument(
        "--dispatch-stale",
        action="store_true",
        help=(
            "start a run for each stale audit instead of failing, skipping an audit that "
            "already has a run queued or working; needs a token with `actions: write`"
        ),
    )
    parser.add_argument(
        "--ref",
        default="main",
        help="branch to dispatch on (default: main)",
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
    fresh = stale = unknown = dispatched = queued = 0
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
        elif not args.dispatch_stale:
            stale += 1
            print(f"FAIL: {message}", file=sys.stderr)
        else:
            # The audit is stale, which is what this mode exists to repair, so the one
            # question left is whether something is already on its way: a dispatch beside a
            # run that has not concluded doubles the issue comment and nothing else.
            waiting, trouble = (request or ask)(open_runs_url(args.repo, name), token)
            if trouble is None and not isinstance(waiting, dict):
                trouble = (
                    "api.github.com returned something this cannot read (not a JSON object)"
                )
            if trouble:
                unknown += 1
                print(
                    f"unknown {name}: {trouble}, so nothing was dispatched for it: it may "
                    "already have a run on its way"
                )
                continue
            running = open_run(waiting)
            if running is not None:
                queued += 1
                print(
                    f"queued {name}: a run is already {running.get('status') or 'open'}, "
                    "so nothing was dispatched for it"
                )
                continue
            trouble = (send or submit)(dispatch_url(args.repo, name), args.ref, token)
            if trouble:
                stale += 1
                print(
                    f"FAIL: {message}; dispatching it on {args.ref} failed as well, so it "
                    f"will stay stale: {trouble}",
                    file=sys.stderr,
                )
                continue
            dispatched += 1
            note = dispatch_note(newest_success(body), moment_now, args.max_age_hours)
            print(f"dispatched {name} on {args.ref}: it {note}")

    if args.dispatch_stale:
        print(
            f"{fresh} of {len(names)} audit(s) fresh, {stale} stale, {dispatched} "
            f"dispatched, {queued} already running, {unknown} unknown"
        )
    else:
        print(f"{fresh} of {len(names)} audit(s) fresh, {stale} stale, {unknown} unknown")
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
