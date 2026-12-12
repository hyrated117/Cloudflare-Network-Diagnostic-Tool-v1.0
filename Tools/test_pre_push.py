#!/usr/bin/env python3
"""Self-test for Tools/pre-push.py: every verdict, against throwaway repositories.

Each case is a real git repository in a temporary directory, because the thing under test
is a read of git's own refs: a branch whose every commit is in `origin/main` warns that a
push adds nothing, one with a commit of its own passes with its count, one behind main says
so without failing the push, and a missing remote branch is a
pass when the work is new and a warning when the merge already retired it. A squash merge
is the case this repository produces, so it has a repository of its own: the branch's
commit stays where it was while `main` gets a commit carrying the same change, and the
same case with several branch commits is pinned too, since one squash commit then carries
all of them and a per-commit read finds none. The two
unjudgeable states are pinned too — a detached HEAD and a branch this checkout does not
have — because a read that cannot look must not report a pass. A `--live` read is pinned
with the `ls-remote` call replaced, so the remote's answer is what decides and no network
is touched, and a push hook's two arguments are shown to mean "judge what is checked out".

    python3 Tools/test_pre_push.py

Stdlib only, and `git` on PATH.
"""

import contextlib
import importlib.util
import io
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

TOOL = pathlib.Path(__file__).resolve().parent / "pre-push.py"
SPEC = importlib.util.spec_from_file_location("pre_push", TOOL)
pre_push = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pre_push)

TRACKING = "refs/remotes/origin/feature"
BASE = "refs/remotes/origin/main"


class Repository(unittest.TestCase):
    """One throwaway repository per test, on a branch called `feature`."""

    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp(prefix="pre-push."))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.git("init", "-q")
        self.git("symbolic-ref", "HEAD", "refs/heads/feature")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "Test")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args):
        done = subprocess.run(
            ["git", *args],
            cwd=str(self.root),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def commit(self, name="file.txt", text="one\n"):
        """Write a file, commit it and return the commit it made."""
        (self.root / name).write_text(text, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-qm", f"add {name}")
        return self.git("rev-parse", "HEAD")

    def write(self, name, text):
        """Write a file whose name is bytes, so a name past ASCII needs no locale.

        This suite runs in the C locale too, where a str path holding such a byte cannot
        be encoded at all, so the name stays bytes from here to the filesystem.
        """
        path = os.fsencode(self.root) + b"/" + name
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        with os.fdopen(handle, "wb") as opened:
            opened.write(text)

    def at(self, ref, sha):
        self.git("update-ref", ref, sha)

    def verdicts(self, **kwargs):
        return pre_push.verdicts(cwd=self.root, **kwargs)

    def lines(self, lines, level=None):
        return [said for kind, said in lines if level is None or kind == level]

    def status(self, argv=()):
        """The tool's exit status with its lines kept out of this test's own output."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            return pre_push.main(list(argv), cwd=self.root), out.getvalue().splitlines()


class Judging(Repository):
    def test_a_branch_already_in_main_warns(self):
        sha = self.commit()
        self.at(BASE, sha)
        self.at(TRACKING, sha)
        lines = self.verdicts()
        self.assertEqual([kind for kind, _ in lines], ["warn", "ok"])
        self.assertIn("every commit on feature is already in origin/main", lines[0][1])

    def test_a_branch_with_its_own_commit_passes_with_the_count(self):
        self.at(BASE, self.commit())
        self.commit("two.txt", "two\n")
        lines = self.verdicts()
        self.assertEqual([kind for kind, _ in lines], ["ok", "ok"])
        self.assertIn("has 1 commit origin/main does not", lines[0][1])
        self.assertIn("does not exist yet", lines[1][1])

    def test_a_branch_behind_main_says_so_and_still_exits_zero(self):
        self.commit()
        # Main moves in one direction and the branch in the other, or the branch's commit
        # would be the ancestor of main's and the branch read as merged instead.
        self.git("checkout", "-q", "-b", "mainline")
        newer = self.commit("main.txt", "main\n")
        self.git("checkout", "-q", "feature")
        self.commit("branch.txt", "branch\n")
        self.at(BASE, newer)
        self.at(TRACKING, self.git("rev-parse", "HEAD"))
        status, printed = self.status()
        self.assertEqual(status, 0)
        self.assertTrue(printed[1].startswith("ok: "), printed)
        self.assertIn("is 1 commit behind origin/main", printed[1])

    def test_a_squash_merged_branch_still_reads_as_merged(self):
        # The branch's commit is never an ancestor of main after a squash merge: the merge
        # writes one commit carrying the same change. `git cherry` is what recognises it.
        self.at(BASE, self.commit())
        self.commit("two.txt", "two\n")
        tip = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "-b", "squashed", BASE)
        self.git("cherry-pick", "--no-commit", tip)
        self.git("commit", "-qm", "Add two.txt (#1)")
        merged = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "feature")
        self.at(BASE, merged)
        lines = self.verdicts()
        self.assertEqual(lines[0][0], "warn", lines)
        self.assertIn("every commit on feature is already in origin/main", lines[0][1])
        self.assertEqual(lines[-1][0], "warn")
        self.assertIn("the merge retired it", lines[-1][1])
        self.assertEqual(self.status()[0], 1)

    def test_a_multi_commit_squash_merge_still_reads_as_merged(self):
        # What a pull request of several commits leaves: the squash commit carries all of
        # them, so `git cherry` marks every branch commit `+` and finds none in main. The
        # branch's whole change is the squash commit's patch, which is the read that
        # catches it; without that read this branch reports as work to push.
        self.at(BASE, self.commit())
        self.commit("two.txt", "two\n")
        self.commit("three.txt", "three\n")
        first, tip = self.git("rev-parse", "HEAD~1"), self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "-b", "squashed", BASE)
        self.git("cherry-pick", "--no-commit", first, tip)
        self.git("commit", "-qm", "Add two.txt and three.txt (#2)")
        merged = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "feature")
        self.at(BASE, merged)
        self.assertTrue(
            all(line.startswith("+") for line in self.git("cherry", BASE, "feature").splitlines())
        )
        lines = self.verdicts()
        self.assertEqual(lines[0][0], "warn", lines)
        self.assertIn("every commit on feature is already in origin/main", lines[0][1])

    def test_a_latin_1_file_still_reads_as_one_patch(self):
        # Git prints the file's bytes, not UTF-8: a diff read as text raises and the hook
        # then blocks a branch that landed. The patch travels as bytes, and only the id
        # the two commands end with is text.
        self.at(BASE, self.commit())
        (self.root / "latin.txt").write_bytes(b"caf\xe9\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "add latin.txt")
        self.commit("two.txt", "two\n")
        first, tip = self.git("rev-parse", "HEAD~1"), self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "-b", "squashed", BASE)
        self.git("cherry-pick", "--no-commit", first, tip)
        self.git("commit", "-qm", "Add latin.txt and two.txt (#3)")
        merged = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "feature")
        self.at(BASE, merged)
        self.assertTrue(
            all(line.startswith("+") for line in self.git("cherry", BASE, "feature").splitlines())
        )
        lines = self.verdicts()
        self.assertEqual(lines[0][0], "warn", lines)

    def test_a_quoted_filename_still_reads_as_one_patch(self):
        # `--name-only` writes a name it cannot print as ASCII quoted and escaped, and that
        # string names no file to `rev-list`. The names are read NUL-delimited instead, and
        # they are written and committed as bytes, so the C locale reads the same case.
        self.git("config", "core.quotePath", "true")
        self.at(BASE, self.commit("start.txt", "start\n"))
        self.write(b"caf\xc3\xa9.txt", b"one\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "add the first name")
        self.write(b"na\xc3\xafve.txt", b"two\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "add the second name")
        first, tip = self.git("rev-parse", "HEAD~1"), self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "-b", "squashed", BASE)
        self.git("cherry-pick", "--no-commit", first, tip)
        self.git("commit", "-qm", "Add both names (#4)")
        merged = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "feature")
        self.at(BASE, merged)
        self.assertIn('"caf', self.git("diff", "--name-only", "HEAD~2", "HEAD"))
        self.assertIn('"na', self.git("diff", "--name-only", "HEAD~2", "HEAD"))
        lines = self.verdicts()
        self.assertEqual(lines[0][0], "warn", lines)

    def test_the_patch_reads_ask_for_no_colour(self):
        # `color.ui=always` can put escape codes in what the first command prints, and
        # `git patch-id` then prints no id at all, so both reads name the flag that keeps
        # colour out of a patch. Whether this git colours a pipe differs by version, so the
        # commands are read rather than judged.
        seen = []
        real = subprocess.run

        def record(argv, **kwargs):
            seen.append([str(part) for part in argv])
            return real(argv, **kwargs)

        self.at(BASE, self.commit("start.txt", "start\n"))
        first = self.commit("two.txt", "two\n")
        tip = self.commit("three.txt", "three\n")
        self.git("checkout", "-q", "-b", "squashed", BASE)
        self.git("cherry-pick", "--no-commit", first, tip)
        self.git("commit", "-qm", "Add two.txt and three.txt (#2)")
        merged = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "feature")
        self.at(BASE, merged)
        with mock.patch.object(pre_push.subprocess, "run", record):
            lines = self.verdicts()
        reads = [argv for argv in seen if argv[:2] in (["git", "diff"], ["git", "show"])]
        self.assertTrue(reads, seen)
        self.assertEqual([argv for argv in reads if "--no-color" not in argv], [], seen)
        self.assertEqual(lines[0][0], "warn", lines)

    def test_a_commit_added_after_a_squash_merge_reads_as_work_to_push(self):
        # The combined patch is the branch's, not the squash commit's alone: one change
        # that never landed keeps the branch reading as work to push.
        self.at(BASE, self.commit())
        first = self.commit("two.txt", "two\n")
        self.git("checkout", "-q", "-b", "squashed", BASE)
        self.git("cherry-pick", "--no-commit", first)
        self.git("commit", "-qm", "Add two.txt (#3)")
        merged = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "feature")
        self.at(BASE, merged)
        self.commit("three.txt", "three\n")
        lines = self.verdicts()
        self.assertEqual(lines[0][0], "ok", lines)
        self.assertIn("has 2 commits origin/main does not", lines[0][1])

    def test_a_remote_branch_the_merge_retired_warns_about_recreating_it(self):
        sha = self.commit()
        self.at(BASE, sha)
        lines = self.verdicts()
        self.assertEqual(lines[-1][0], "warn")
        self.assertIn("the merge retired it", lines[-1][1])
        self.assertIn("would recreate it at", lines[-1][1])

    def test_a_new_branch_missing_from_the_remote_passes(self):
        self.at(BASE, self.commit())
        self.commit("two.txt", "two\n")
        lines = self.verdicts()
        self.assertIn("this push would create it", lines[-1][1])
        self.assertEqual(lines[-1][0], "ok")

    def test_a_tracking_ref_at_the_same_commit_says_nothing_would_change(self):
        self.at(BASE, self.commit())
        tip = self.commit("two.txt", "two\n")
        self.at(TRACKING, tip)
        lines = self.verdicts()
        self.assertIn("this push would change nothing", lines[-1][1])
        self.assertEqual(self.status()[0], 0)

    def test_a_tracking_ref_elsewhere_names_both_commits(self):
        self.at(BASE, self.commit())
        older = self.git("rev-parse", "HEAD")
        tip = self.commit("two.txt", "two\n")
        self.at(TRACKING, older)
        line = self.verdicts()[-1][1]
        self.assertIn(f"from {older[:12]} to {tip[:12]}", line)


class Unjudgeable(Repository):
    def test_a_detached_head_is_an_error_that_names_the_fix(self):
        self.commit()
        self.git("checkout", "-q", "--detach")
        lines = self.verdicts()
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0][0], "error")
        self.assertIn("HEAD is on no branch", lines[0][1])
        self.assertIn("Tools/pre-push.py <branch>", lines[0][1])
        self.assertEqual(self.status()[0], 2)

    def test_a_branch_the_checkout_does_not_have_is_an_error(self):
        self.commit()
        self.assertEqual([kind for kind, _ in self.verdicts(branch="nope")], ["error"])
        self.assertIn("is not a branch in this checkout", self.verdicts(branch="nope")[0][1])

    def test_a_base_that_was_never_fetched_is_an_error_naming_the_fetch(self):
        self.commit()
        lines = self.verdicts()
        self.assertEqual(lines[0][0], "error")
        self.assertIn("git fetch origin main", lines[0][1])
        self.assertEqual(self.status()[0], 2)

    def test_a_warning_is_status_one(self):
        sha = self.commit()
        self.at(BASE, sha)
        status, printed = self.status()
        self.assertEqual(status, 1)
        self.assertTrue(any(line.startswith("warn: ") for line in printed))


class Shallow(Repository):
    """A depth-1 clone cannot answer an ancestry question, so it is refused."""

    def clone(self, depth="1"):
        target = pathlib.Path(tempfile.mkdtemp(prefix="pre-push-shallow."))
        self.addCleanup(shutil.rmtree, target, True)
        options = [f"--depth={depth}"] if depth else []
        # `as_uri` is what makes this a URL a clone can read on either platform: a Windows
        # path beside `file://` writes `file://C:\...`, which names no host and no path.
        self.git("clone", "-q", *options, self.root.as_uri(), str(target))
        return target

    def test_a_shallow_checkout_is_an_error_naming_the_complete_fetch(self):
        self.at(BASE, self.commit())
        self.commit("two.txt", "two\n")
        lines = pre_push.verdicts(cwd=self.clone())
        self.assertEqual(len(lines), 1, lines)
        self.assertEqual(lines[0][0], "error")
        self.assertIn("history is shallow", lines[0][1])
        self.assertIn("git fetch --unshallow", lines[0][1])
        self.assertIn("does not fetch", lines[0][1])

    def test_a_complete_checkout_is_judged_as_usual(self):
        # The same repository, copied without a depth, is not refused: the refusal is
        # about this checkout's history and nothing else.
        self.at(BASE, self.commit())
        self.commit("two.txt", "two\n")
        self.assertFalse(pre_push.is_shallow(self.clone(depth=None)))
        self.assertTrue(pre_push.is_shallow(self.clone()))


class LiveRead(Repository):
    """`--live` lets the remote's own answer decide, including that it cannot be asked."""

    def patch(self, answer):
        real = pre_push.git

        def fake(*args, cwd=pre_push.ROOT):
            if args[:1] == ("ls-remote",):
                return answer
            return real(*args, cwd=cwd)

        return mock.patch.object(pre_push, "git", fake)

    def test_the_remote_saying_the_branch_is_gone_warns(self):
        sha = self.commit()
        self.at(BASE, sha)
        self.at(TRACKING, sha)  # the stale fetch still has it; --live must not believe it
        with self.patch((0, "")):
            lines = self.verdicts(live=True)
        self.assertIn("the merge retired it", lines[-1][1])

    def test_a_merged_branch_the_remote_deleted_warns_even_with_a_new_commit(self):
        # The case this tool exists for: the work merged, the branch was deleted, and one
        # commit was added locally. The tip is new work, but the name is still retired, and
        # the last fetch's tracking ref is the evidence that says so.
        self.at(BASE, self.commit())
        self.at(TRACKING, self.git("rev-parse", "HEAD"))
        self.commit("two.txt", "two\n")
        with self.patch((0, "")):
            lines = self.verdicts(live=True)
            status = self.status(["--live"])[0]
        self.assertEqual(lines[0][0], "ok", lines)
        self.assertEqual(lines[-1][0], "warn", lines)
        self.assertIn("the merge retired it", lines[-1][1])
        self.assertEqual(status, 1)

    def test_the_remote_naming_the_same_commit_passes(self):
        self.at(BASE, self.commit())
        tip = self.commit("two.txt", "two\n")
        with self.patch((0, f"{tip}\trefs/heads/feature")):
            lines = self.verdicts(live=True)
        self.assertIn("this push would change nothing", lines[-1][1])

    def test_a_remote_that_cannot_be_asked_is_not_a_pass(self):
        sha = self.commit()
        self.at(BASE, sha)
        with self.patch((128, "fatal: could not read Username")):
            lines = self.verdicts(live=True)
        self.assertEqual(lines[-1][0], "error")
        self.assertIn("could not ask origin for origin/feature", lines[-1][1])


class Hook(Repository):
    """git calls a push hook with `<remote> <url>`; those are not branch names."""

    def test_two_arguments_judge_the_branch_checked_out_here(self):
        sha = self.commit()
        self.at(BASE, sha)
        status, printed = self.status(["origin", "git@example.com:owner/repo.git"])
        self.assertEqual(status, 1)
        self.assertIn("every commit on feature", printed[0])

    def test_one_argument_is_a_branch_name(self):
        self.commit()
        status, printed = self.status(["nope"])
        self.assertEqual(status, 2)
        self.assertIn("nope is not a branch", printed[0])


if __name__ == "__main__":
    unittest.main()
