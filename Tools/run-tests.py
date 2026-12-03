#!/usr/bin/env python3
"""Run every tool check and self-test beside this file, discovered rather than listed.

`ci.yml` used to name each one in its own step, so a check that landed without a step was
never run and nothing said so. This runs the whole suite from the directory listing: every
`test_*.py` and `check-*.py` here, in sorted order, one child process each, every failure
reported at the end rather than at the first one. Each child runs inside a `::group::` pair
named for its file, so the one step CI runs still reads as a section per check; a child
that exits non-zero also emits an `::error` annotation naming it and its status, because a
folded group leaves the failure invisible in the annotations.

`NOT_HERE` is the one place a file may be named and not run, and each entry says what it
needs instead — the network, a container image, a built archive. `Tools/check-workflows.py`
fails when that table goes stale (a name that is not in these two families, or a reason
that says nothing, or a table it cannot read as literals) and when a workflow names a file
this runner already runs, because a second list is a list that drifts.
"""

import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
FAMILIES = ("test_*.py", "check-*.py")
# Named here and run somewhere else, with what that somewhere has. Anything else in the two
# families runs below, so a new check or self-test needs no edit here to be run.
NOT_HERE = {
    "check-actionlint-image.py": (
        "downloads and runs a 25 MiB container image; its self-test holds the rules instead"
    ),
    "check-archive.py": "checks a built archive, which the package and Windows jobs pass one",
    "check-conformance.py": (
        "compares the two servers; core-checks.yml runs it on both runtimes and on macOS"
    ),
    "check-pins.py": "asks GitHub and Docker Hub; the pin audit workflow runs it daily",
    "test_injection.py": (
        "drives the MCP servers; core-checks.yml runs it on both runtimes and on macOS"
    ),
    "test_parity.py": (
        "diffs the two servers; core-checks.yml runs it on both runtimes and on macOS"
    ),
    "test_session_survival.py": (
        "drives the MCP servers; core-checks.yml runs it on both runtimes and on macOS"
    ),
}


def targets(directory=HERE):
    """Every file to run, in order, and every file left to `NOT_HERE`."""
    found = sorted({path.name for family in FAMILIES for path in directory.glob(family)})
    return (
        [directory / name for name in found if name not in NOT_HERE],
        [directory / name for name in found if name in NOT_HERE],
    )


def annotate(path, status):
    """Name a failed child in the run's annotations, where a folded group cannot hide it.

    `file=` makes GitHub link the script itself. A path from outside this repository — the
    self-test's temporary tree — is named rather than linked, since an absolute path here
    would point at a file the reader cannot open.
    """
    try:
        shown = path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        shown = path.name
    print(f"::error file={shown}::{shown} exited with status {status}", flush=True)


def run(path):
    """Run one file from the repository root; True when it passed.

    The group pair is GitHub's own log syntax, and it is closed in a `finally` so a child
    that dies still ends its section instead of swallowing every file after it. The
    annotation goes after the group ends: it is what the run's annotations show, and the
    group is what the log shows.
    """
    print(f"::group::{path.name}", flush=True)
    try:
        finished = subprocess.run([sys.executable, str(path)], cwd=ROOT)
    finally:
        print("::endgroup::", flush=True)
    if finished.returncode != 0:
        annotate(path, finished.returncode)
    return finished.returncode == 0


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
