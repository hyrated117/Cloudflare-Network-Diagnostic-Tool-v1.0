#!/usr/bin/env python3
"""Run every tool check and self-test beside this file, discovered rather than listed.

`ci.yml` used to name each one in its own step, so a check that landed without a step was
never run and nothing said so. This runs the whole suite from the directory listing: every
`test_*.py` and `check-*.py` here, in sorted order, one child process each, every failure
reported at the end rather than at the first one. Each child runs inside a `::group::` pair
named for its file, so each step that runs it still reads as a section per check; a child
that exits non-zero also emits an `::error` annotation naming it and its status, because a
folded group leaves the failure invisible in the annotations. Each child is also given a
timeout and its own session: a check that hangs is killed with everything it started and
annotated as a hang, so one stuck file cannot hold the job until its `timeout-minutes`
and leave every file after it unrun.

`NOT_HERE` is the one place a file may be named and not run, and each entry says what it
needs instead — the network, a container image, a built archive, a path on the command
line. A script in neither family is named there too, since running it takes an argument
this runner has none of, and naming it is what says so. `Tools/check-workflows.py` fails
when that table goes stale (a name with no file beside it, a reason that says nothing or
names no workflow, a table it cannot read as literals), when a workflow names a file this
runner already runs, because a second list is a list that drifts, and when a script in
`Tools/` is in neither family and named nowhere.
"""

import os
import pathlib
import signal
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
FAMILIES = ("test_*.py", "check-*.py")
# Seconds one file may run. The Validate job that calls this allows fifteen minutes for
# checkout, its packages and the whole suite, so a hung child is cut well inside that and
# the annotation naming it can still be written.
TIMEOUT = 300
# Named here and run somewhere else, with what that somewhere has. Anything else in the two
# families runs below, so a new check or self-test needs no edit here to be run.
NOT_HERE = {
    "check-archive.py": "checks a built archive; ci.yml's package and Windows jobs pass one",
    "check-audit-runs.py": (
        "asks the Actions API for each audit's last success and its runs at the tip of "
        "main; ci.yml's validate job asks on every pull request, and "
        "dispatch-stale-audits.yml dispatches what it finds stale"
    ),
    "check-conformance.py": (
        "compares the two servers; core-checks.yml runs it on both runtimes and, called "
        "with a macOS runner, on macOS"
    ),
    "check-main-health.py": (
        "asks the GitHub API for the tip of main; main-health-audit.yml judges it on "
        "every push to main and on demand, and dates its cron in its header"
    ),
    "check-pins.py": "asks GitHub and Docker Hub; pin-audit.yml runs it daily",
    "check-ruleset.py": (
        "asks the GitHub API for a stored ruleset; ruleset-audit.yml runs it daily and "
        "on demand"
    ),
    "check-security-alerts.py": (
        "asks the code-scanning API what it holds; security-scan.yml runs it on every "
        "push to main, weekly by cron and on demand"
    ),
    "check-verify-release.py": (
        "asks the Actions API for every published release's verifier run; "
        "verify-release-audit.yml reads them on every push to main and on demand"
    ),
    "test_injection.py": (
        "drives the MCP servers; core-checks.yml runs it on both runtimes and, called "
        "with a macOS runner, on macOS, and ci.yml runs it with the C locale"
    ),
    "test_parity.py": (
        "diffs the two servers; core-checks.yml runs it on both runtimes and, called "
        "with a macOS runner, on macOS, and ci.yml runs it with the C locale"
    ),
    "test_session_survival.py": (
        "drives the MCP servers; core-checks.yml runs it on both runtimes and, called "
        "with a macOS runner, on macOS, and ci.yml runs it with the C locale"
    ),
    "validate-json.py": (
        "validates the JSON under a path given on the command line; ci.yml runs it as "
        "`Tools/validate-json.py .`"
    ),
}


def targets(directory=HERE):
    """Every file to run, in order, and every file left to `NOT_HERE`."""
    found = sorted({path.name for family in FAMILIES for path in directory.glob(family)})
    return (
        [directory / name for name in found if name not in NOT_HERE],
        [directory / name for name in sorted(NOT_HERE) if (directory / name).is_file()],
    )


def annotate(path, outcome):
    """Name a failed child in the run's annotations, where a folded group cannot hide it.

    `file=` makes GitHub link the script itself. A path from outside this repository — the
    self-test's temporary tree — is named rather than linked, since an absolute path here
    would point at a file the reader cannot open.
    """
    try:
        shown = path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        shown = path.name
    print(f"::error file={shown}::{shown} {outcome}", flush=True)


def stop(child):
    """Kill a hung child and everything it started.

    A check can start a server of its own, and killing only the Python process would leave
    that server writing into the step's log — after its group closed and beside the files
    that follow. `start_new_session` makes the child a session and process-group leader,
    so one signal to the group takes its children with it: SIGTERM first, SIGKILL for a
    child that ignores it. Windows starts no session, so there the child itself is killed.
    """
    kill_group = getattr(os, "killpg", None)
    for how in (signal.SIGTERM, signal.SIGKILL):
        try:
            if kill_group is None:
                child.kill()
            else:
                kill_group(child.pid, how)
        except ProcessLookupError:
            break
        try:
            child.wait(timeout=10)
            break
        except subprocess.TimeoutExpired:
            continue
    return child.returncode is not None


def run(path, timeout=TIMEOUT):
    """Run one file from the repository root; True when it passed.

    The group pair is GitHub's own log syntax, and it is closed in a `finally` so a child
    that dies still ends its section instead of swallowing every file after it. The
    annotation goes after the group ends: it is what the run's annotations show, and the
    group is what the log shows. A child still running at `timeout` is killed and
    annotated as a hang, which is the one failure that would otherwise leave no annotation
    at all and no file after it run.
    """
    print(f"::group::{path.name}", flush=True)
    hung = False
    try:
        child = subprocess.Popen(
            [sys.executable, str(path)],
            cwd=ROOT,
            start_new_session=hasattr(os, "killpg"),
        )
        try:
            status = child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            hung = True
            stop(child)
            status = None
    finally:
        print("::endgroup::", flush=True)
    if hung:
        annotate(path, f"timed out after {timeout}s and was killed")
        return False
    if status != 0:
        annotate(path, f"exited with status {status}")
    return status == 0


def main(directory=HERE):
    ran, skipped = targets(directory)
    if not ran:
        print("no tool checks or self-tests found beside run-tests.py")
        return 1
    failures = [path.name for path in ran if not run(path)]
    for path in skipped:
        print(f"-- {path.name}: {NOT_HERE[path.name]}")
    print(f"{len(ran) - len(failures)} of {len(ran)} passed, {len(skipped)} left elsewhere")
    if failures:
        print("failed: " + ", ".join(failures))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
