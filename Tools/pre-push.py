#!/usr/bin/env python3
"""Say what a push would do before it does it: is the work already in main, is the
branch gone.

A pull request's branch is deleted when it merges, and nothing refuses a push to a name
that no longer exists: git reports `* [new branch]` and recreates it at whatever commit is
checked out. That is how a change written on the pre-merge base lands on a branch the merge
already retired, with the version that superseded it sitting on `main` and the pull request
closed. The same read catches the quieter case — a branch whose every commit is already in
`main`, pushed again by habit — and, without failing the push, a branch so far behind
`main` that the run its checks report is against a tree main no longer has.

A retired branch is read from the branch, not from the tip being pushed. Adding one commit
to a merged branch makes the tip new work, but the name the merge deleted would still be
recreated, so a remote branch that is gone while the last fetch's tracking ref is at a
commit already in `main` is the retired case whatever the tip says. Only a branch with no
such evidence is reported as one the push would create.

"Already in `main`" is read three ways, because this repository squash-merges. A branch's
commits may be ancestors of `main`. Or their patches may each be in `main` already, which
`git cherry` answers by comparing patches rather than commits, so a branch it marks
entirely `-` is work that has landed. Or — the case a pull request of several commits
merged with one squash commit leaves — no branch commit's patch is in `main` at all,
because the merge wrote one commit carrying all of them, and it is the branch's whole
change read as one patch that matches. A branch carrying one change that never landed
still reads as work to push, since neither read finds its change in `main`.

Read-only. Every command here reads a ref — `rev-parse`, `merge-base --is-ancestor`,
`rev-list`, `diff`, `cherry`, `patch-id`, `rev-parse --is-shallow-repository`, and with
`--live` one `ls-remote` — and nothing writes one, so the check can run before any push
without
changing what would be pushed. The remote column is read from the last fetch unless
`--live` is passed, so the check works with no network and no credentials, and a stale
answer is one `git fetch` away.

A shallow checkout is refused rather than answered. `rev-list` stops at the shallow
boundary, so a count and an ancestry test against a base on the other side of it would be
guesses dressed as findings — the one thing a read that cannot look must not do. The
refusal names `git fetch --unshallow`, which is the reader's command to run: this check
reads and does not fetch, so a hook cannot silently pull a hundred thousand commits.

    python3 Tools/pre-push.py                  # the branch checked out here
    python3 Tools/pre-push.py my-branch        # another branch
    python3 Tools/pre-push.py --live           # ask origin, not the last fetch

Exit status: 0 when there is nothing to flag, 1 when the push would duplicate work already
on `main` or recreate a branch the merge retired, 2 when the branch could not be judged at
all. A branch that is merely behind `main` is reported on an `ok` line: being
behind is an ordinary state, and a hook that refused it would block normal pushes. It is a
push hook unchanged:
`ln -s ../../Tools/pre-push.py .git/hooks/pre-push`, since git hands a hook the remote's
name and its URL and this reads those as "judge the branch checked out here".

Stdlib only, and `Tools/test_pre_push.py` pins every verdict against throwaway
repositories.
"""

import argparse
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
# What a `--live` read says when the remote could not be asked at all, as opposed to
# answering that the branch is gone: those are different findings and only one is a fault.
MISSING = object()
OK, WARN, ERROR = "ok", "warn", "error"


def git(*args, cwd=ROOT):
    """Run one read-only git command; `(status, the first line of what it said)`."""
    done = subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8"
    )
    said = (done.stdout.strip() or done.stderr.strip()).splitlines()
    return done.returncode, said[0] if said else ""


def current_branch(cwd=ROOT):
    """The branch HEAD is on, or None when HEAD is detached."""
    status, said = git("symbolic-ref", "--quiet", "--short", "HEAD", cwd=cwd)
    return said if status == 0 and said else None


def commit_named(ref, cwd=ROOT):
    """The commit `ref` names in this checkout, or None when there is no such ref."""
    status, said = git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", cwd=cwd)
    return said if status == 0 else None


def is_ancestor(older, newer, cwd=ROOT):
    """Whether `older` is reachable from `newer`, which is what "already merged" means."""
    return git("merge-base", "--is-ancestor", older, newer, cwd=cwd)[0] == 0


def is_shallow(cwd=ROOT):
    """Whether history stops before the root commit, so ancestry would be a guess."""
    status, said = git("rev-parse", "--is-shallow-repository", cwd=cwd)
    return status == 0 and said == "true"


def ahead_behind(base, tip, cwd=ROOT):
    """How many commits `tip` has that `base` does not, and how many `base` has
    that it does."""
    status, said = git("rev-list", "--left-right", "--count", f"{tip}...{base}", cwd=cwd)
    if status != 0:
        return None
    parts = said.split()
    return (int(parts[0]), int(parts[1])) if len(parts) == 2 else None


def commits(count):
    """A count with the noun it counts, singular where one commit is one commit."""
    return f"{count} commit{'' if count == 1 else 's'}"


def git_lines(*args, cwd=ROOT):
    """Every line one read-only git command printed; nothing at all when it failed."""
    done = subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8"
    )
    return done.stdout.splitlines() if done.returncode == 0 else []


def git_paths(*args, cwd=ROOT):
    """Every path one read-only git command printed, NUL-delimited and read as text.

    `--name-only` quotes and escapes a name it cannot print as plain ASCII, so a newline
    read would hand `rev-list` a pathspec that names no file. `-z` prints each name as it
    is, which is also the form the pathspec and the diff below need. Git writes those
    names as bytes, so the read is a bytes read, and `os.fsdecode` turns each name into
    the text the arguments list takes: a bytes argument has no encoding on Windows, and
    the command would fail there.
    """
    done = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True)
    if done.returncode != 0:
        return []
    return [os.fsdecode(path) for path in done.stdout.split(b"\0") if path]


def patch_id(*args, cwd=ROOT):
    """The stable patch id of the change one read-only command printed, None when no diff.

    Git prints a file's own bytes, and a Latin-1 line is not UTF-8: the patch travels as
    bytes between the two commands, and only the ASCII id they end with is decoded.
    """
    read = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True)
    if read.returncode != 0 or not read.stdout.strip():
        return None
    done = subprocess.run(
        ["git", "patch-id", "--stable"],
        cwd=str(cwd),
        input=read.stdout,
        capture_output=True,
    )
    said = done.stdout.split()
    return said[0].decode("ascii") if done.returncode == 0 and said else None


def carried_as_one_patch(base_tip, tip, cwd=ROOT):
    """Whether one commit on the base carries the whole change `tip` adds to their base.

    This is the read `git cherry` cannot make: a pull request of several commits merged
    with one squash commit leaves no branch commit whose own patch is on the base, only
    one commit carrying all of them. The branch's change against the point it and the
    base diverged is that commit's patch, so the ids are compared. Only base commits that
    touched the files the branch changed are read, and the first match ends the search.

    Both reads of the patch ask for no colour: `color.ui=always` would put escape codes in
    what the first command printed, and `git patch-id` then prints no id at all.
    """
    status, shared = git("merge-base", base_tip, tip, cwd=cwd)
    if status != 0:
        return False
    paths = git_paths("diff", "--no-color", "--name-only", "-z", shared, tip, cwd=cwd)
    whole = patch_id("diff", "--no-color", shared, tip, cwd=cwd) if paths else None
    if whole is None:
        return False
    candidates = git_lines(
        "rev-list", "--no-merges", f"{shared}..{base_tip}", "--", *paths, cwd=cwd
    )
    for sha in candidates:
        if patch_id("show", "--no-color", "--format=", sha, cwd=cwd) == whole:
            return True
    return False


def already_in(base_tip, tip, cwd=ROOT):
    """Whether the work `tip` carries is in `base_tip`: by ancestry, or by its changes.

    A squash merge writes one new commit whose patch is the branch's and leaves the
    branch's own commits where they were, so ancestry alone says "not merged" for exactly
    the case this check exists for: a pull request merged the way this repository merges
    them. `git cherry` marks a commit `-` when an upstream commit already carries its
    change, so every commit being marked is the same finding. A pull request of several
    commits merged as one squash commit marks every commit `+`, since no one patch is on
    the base, so the combined patch is compared too. One change that never landed keeps
    the branch reading as work to push, which is what a warning must not hide.
    """
    if tip == base_tip or is_ancestor(tip, base_tip, cwd):
        return True
    lines = git_lines("cherry", base_tip, tip, cwd=cwd)
    if lines and all(line.startswith("-") for line in lines):
        return True
    return carried_as_one_patch(base_tip, tip, cwd)


def remote_sha_of(name, live, remote, branch, cwd):
    """The commit the remote branch is at, None when it does not exist, MISSING when unread.

    Without `--live` this is the last fetch's remote-tracking ref, which is what git itself
    would compare a push against. With it, `ls-remote` asks the remote, which is the one
    read that distinguishes a branch deleted since the fetch from one that never existed.
    """
    if not live:
        return commit_named(f"refs/remotes/{name}", cwd)
    status, said = git("ls-remote", "--heads", remote, f"refs/heads/{branch}", cwd=cwd)
    if status != 0:
        return MISSING
    return said.split()[0] if said else None


def verdicts(cwd=ROOT, branch=None, base="origin/main", remote="origin", live=False):
    """One `(level, sentence)` per finding, the branch's own state before the remote's.

    A level is `ok` when the push would do what the author expects, `warn` when it would
    duplicate or recreate work the merge already retired, and `error` when nothing could
    be judged — a detached HEAD, a branch this checkout does not have,
    a history cut short by a
    shallow clone, a base it has never fetched, a remote it cannot ask. Being behind the base
    is a fact about the tree rather
    than a refusal, so it is reported as an `ok` line that does not change the exit status.
    Those are told apart because a check that cannot look must not report a pass.
    """
    branch = branch or current_branch(cwd)
    if branch is None:
        return [
            (
                ERROR,
                "HEAD is on no branch, so there is nothing to compare with "
                f"{base}; name one: python3 Tools/pre-push.py <branch>",
            )
        ]
    tip = commit_named(f"refs/heads/{branch}", cwd)
    if tip is None:
        return [(ERROR, f"{branch} is not a branch in this checkout")]
    if is_shallow(cwd):
        return [
            (
                ERROR,
                f"this checkout's history is shallow, so {branch} cannot be compared "
                f"with {base}: counts and ancestry stop at the shallow boundary. Run "
                "`git fetch --unshallow` and read again; this check does not fetch.",
            )
        ]
    base_tip = commit_named(base, cwd)
    if base_tip is None:
        return [(ERROR, f"{base} is not in this checkout; run `git fetch {remote} main` first")]

    counts = ahead_behind(base_tip, tip, cwd)
    if counts is None:
        return [(ERROR, f"could not count the commits {branch} and {base} do not share")]
    ahead, behind = counts
    merged = already_in(base_tip, tip, cwd)

    lines = []
    if merged:
        lines.append(
            (
                WARN,
                f"every commit on {branch} is already in {base}, so this push adds "
                "nothing; if the merge deleted the branch, pushing recreates it",
            )
        )
    else:
        lines.append((OK, f"{branch} has {commits(ahead)} {base} does not"))
        if behind:
            lines.append(
                (
                    OK,
                    f"{branch} is {commits(behind)} behind {base}; its checks run against "
                    "a tree main no longer has until it is rebased or merged",
                )
            )

    name = f"{remote}/{branch}"
    there = remote_sha_of(name, live, remote, branch, cwd)
    if there is MISSING:
        lines.append(
            (ERROR, f"could not ask {remote} for {name}; the last fetch is all this read found")
        )
    elif there is None:
        before = commit_named(f"refs/remotes/{name}", cwd)
        if merged:
            lines.append(
                (
                    WARN,
                    f"{name} does not exist, and every commit here is already in {base}: "
                    f"the merge retired it, and this push would recreate it at {tip[:12]}",
                )
            )
        elif before and already_in(base_tip, before, cwd):
            # The tip itself carrying new work does not make a retired branch new: one
            # commit added to a merged branch reads as fresh work, and this push would
            # still recreate the name the merge deleted. The last fetch's tracking ref is
            # the evidence that it existed and that the work on it landed.
            lines.append(
                (
                    WARN,
                    f"{name} is gone, but the last fetch had it at {before[:12]} and that "
                    f"work is in {base}: the merge retired it, and this push would "
                    f"recreate it at {tip[:12]}",
                )
            )
        else:
            lines.append((OK, f"{name} does not exist yet; this push would create it"))
    elif there == tip:
        lines.append((OK, f"{name} is already at {tip[:12]}; this push would change nothing"))
    elif merged:
        lines.append(
            (
                WARN,
                f"{name} is still at {there[:12]} although every commit here is in {base}",
            )
        )
    else:
        lines.append((OK, f"this push would move {name} from {there[:12]} to {tip[:12]}"))
    return lines


def main(argv=None, cwd=ROOT):
    """Print one line per finding and return the exit status they add up to."""
    parser = argparse.ArgumentParser(
        description=(
            "Say what a push would do: whether the branch's work is already in the base "
            "branch, and whether the remote branch still exists."
        )
    )
    parser.add_argument(
        "names",
        nargs="*",
        metavar="branch",
        help="the branch to judge; the one checked out here by default",
    )
    parser.add_argument(
        "--base",
        default="origin/main",
        help="the ref the work is meant to land on (default: origin/main)",
    )
    parser.add_argument(
        "--remote",
        default="origin",
        help="the remote the branch is pushed to (default: origin)",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="ask the remote with `git ls-remote` instead of reading the last fetch",
    )
    known, extra = parser.parse_known_args(argv)
    # A push hook is handed the remote's name and its URL; neither is a branch name, so two
    # arguments mean the hook's and the branch checked out here is the one to judge.
    hook = len(known.names) >= 2 and not extra
    branch = None if hook else (known.names[0] if known.names else None)
    lines = verdicts(
        cwd=cwd, branch=branch, base=known.base, remote=known.remote, live=known.live
    )
    for level, said in lines:
        print(f"{level}: {said}")
    levels = {level for level, _ in lines}
    if ERROR in levels:
        return 2
    return 1 if WARN in levels else 0


if __name__ == "__main__":
    sys.exit(main())
