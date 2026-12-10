"""The discovery runner: it runs what it finds, fails with every failure, and names skips."""

import contextlib
import importlib.util
import io
import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

# `run-tests.py` has a hyphen, so it cannot be imported by name.
RUNNER = pathlib.Path(__file__).resolve().parent / "run-tests.py"
SPEC = importlib.util.spec_from_file_location("run_tests", RUNNER)
run_tests = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(run_tests)


class Targets(unittest.TestCase):
    def test_finds_both_families_in_order(self):
        with tempfile.TemporaryDirectory() as root:
            directory = pathlib.Path(root)
            for name in ("test_b.py", "check-a.py", "test_a.py", "notes.md", "runner.py"):
                (directory / name).write_text("", encoding="utf-8")
            ran, skipped = run_tests.targets(directory)
            self.assertEqual(
                [path.name for path in ran], ["check-a.py", "test_a.py", "test_b.py"]
            )
            self.assertEqual(skipped, [])

    def test_a_named_file_is_left_elsewhere(self):
        with tempfile.TemporaryDirectory() as root:
            directory = pathlib.Path(root)
            (directory / "check-a.py").write_text("", encoding="utf-8")
            (directory / "check-pins.py").write_text("", encoding="utf-8")
            ran, skipped = run_tests.targets(directory)
            self.assertEqual([path.name for path in ran], ["check-a.py"])
            self.assertEqual([path.name for path in skipped], ["check-pins.py"])

    def test_the_real_tree_finds_the_checks_and_the_tests(self):
        ran, skipped = run_tests.targets()
        names = {path.name for path in ran}
        self.assertIn("check-workflows.py", names)
        self.assertIn("test_check_workflows.py", names)
        self.assertEqual({path.name for path in skipped}, set(run_tests.NOT_HERE))


class Running(unittest.TestCase):
    def suite(self, *scripts):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        directory = pathlib.Path(root.name) / "Tools"
        directory.mkdir()
        for name, body in scripts:
            (directory / name).write_text(body, encoding="utf-8")
        return directory

    def capture(self, directory):
        """Run the suite over a temporary tree; its exit status and its output lines.

        `main()` writes the child's `::group::` pairs and failure `::error` lines to stdout,
        and a real run's reader turns those into annotations. This file runs inside that
        same suite, so letting them through would annotate every green run with the
        temporary `test_bad.py` this self-test wrote.
        """
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = run_tests.main(directory)
        return status, out.getvalue().splitlines()

    def status(self, directory):
        """The suite's exit status, with the output `capture` explains
        kept out of the log."""
        return self.capture(directory)[0]

    def test_every_child_passing_passes(self):
        directory = self.suite(("test_ok.py", "print('fine')\n"))
        self.assertEqual(self.status(directory), 0)

    def test_a_failing_child_fails_the_run(self):
        directory = self.suite(
            ("test_ok.py", "print('fine')\n"),
            ("test_bad.py", "raise SystemExit(3)\n"),
        )
        self.assertEqual(self.status(directory), 1)

    def test_a_failure_does_not_stop_the_files_after_it(self):
        directory = self.suite(
            ("test_bad.py", "raise SystemExit(3)\n"),
            ("test_z_ok.py", "print('fine')\n"),
        )
        self.assertEqual(self.status(directory), 1)

    def test_no_files_at_all_fails(self):
        directory = self.suite()
        self.assertEqual(self.status(directory), 1)

    def test_a_green_run_emits_no_error_annotation(self):
        """Every child passed, so the log carries no `::error`:
        an annotation means a failure."""
        directory = self.suite(("test_ok.py", "print('fine')\n"))
        status, lines = self.capture(directory)
        self.assertEqual(status, 0)
        self.assertEqual([line for line in lines if line.startswith("::error")], [])

    def groups(self, path, timeout=run_tests.TIMEOUT):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            passed = run_tests.run(path, timeout=timeout)
        return passed, out.getvalue().splitlines()

    def test_each_child_is_one_group_named_for_its_file(self):
        directory = self.suite(("test_ok.py", "print('fine')\n"))
        passed, lines = self.groups(directory / "test_ok.py")
        self.assertTrue(passed)
        self.assertEqual(lines, ["::group::test_ok.py", "::endgroup::"])

    def test_a_failing_child_still_ends_its_group(self):
        directory = self.suite(("test_bad.py", "raise SystemExit(3)\n"))
        passed, lines = self.groups(directory / "test_bad.py")
        self.assertFalse(passed)
        self.assertEqual(lines[:2], ["::group::test_bad.py", "::endgroup::"])

    def test_a_failing_child_is_annotated_with_its_name_and_status(self):
        directory = self.suite(("test_bad.py", "raise SystemExit(3)\n"))
        passed, lines = self.groups(directory / "test_bad.py")
        self.assertFalse(passed)
        self.assertEqual(
            lines,
            [
                "::group::test_bad.py",
                "::endgroup::",
                "::error file=test_bad.py::test_bad.py exited with status 3",
            ],
        )

    def test_a_repository_child_is_annotated_from_the_root(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            run_tests.annotate(run_tests.HERE / "check-links.py", "exited with status 2")
        self.assertEqual(
            out.getvalue().splitlines(),
            ["::error file=Tools/check-links.py::Tools/check-links.py exited with status 2"],
        )

    def test_a_hung_child_is_killed_and_annotated(self):
        directory = self.suite(("test_slow.py", "import time\ntime.sleep(60)\n"))
        passed, lines = self.groups(directory / "test_slow.py", timeout=1)
        self.assertFalse(passed)
        self.assertEqual(
            lines,
            [
                "::group::test_slow.py",
                "::endgroup::",
                "::error file=test_slow.py::test_slow.py timed out after 1s and was killed",
            ],
        )

    def pid_from(self, path, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            text = path.read_text(encoding="utf-8") if path.exists() else ""
            if text.strip().isdigit():
                return int(text)
            time.sleep(0.05)
        self.fail(f"{path.name} never named a pid")

    def gone(self, pid):
        """True once the process is not running; a zombie has already exited."""
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                stat = pathlib.Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
            except FileNotFoundError:
                return True
            except OSError:
                return False
            state = stat.rsplit(") ", 1)[-1].split()[0] if ") " in stat else "?"
            if state in ("Z", "X"):
                return True
            time.sleep(0.05)
        return False

    @unittest.skipUnless(os.path.isdir("/proc"), "reading a process state needs /proc")
    def test_a_hang_takes_the_processes_the_child_started(self):
        # A check can start a server of its own: killing only the file's own process leaves
        # that server writing into the log after its group closed.
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        directory = pathlib.Path(root.name) / "Tools"
        directory.mkdir()
        pidfile = pathlib.Path(root.name) / "grandchild.pid"
        (directory / "test_hang.py").write_text(
            "import subprocess, sys, time\n"
            "started = subprocess.Popen("
            "[sys.executable, '-c', 'import time; time.sleep(120)'])\n"
            f"open({str(pidfile)!r}, 'w').write(str(started.pid))\n"
            "time.sleep(120)\n",
            encoding="utf-8",
        )
        passed, _ = self.groups(directory / "test_hang.py", timeout=2)
        self.assertFalse(passed)
        pid = self.pid_from(pidfile, 5)
        self.assertTrue(self.gone(pid), f"process {pid} outlived the timeout")

    def test_the_default_timeout_fits_inside_the_validate_job(self):
        self.assertGreater(run_tests.TIMEOUT, 0)
        self.assertLess(run_tests.TIMEOUT, 15 * 60)


CP312_LINUX = (
    "pyyaml-6.0.3-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.whl"
)
CP38_LINUX = (
    "PyYAML-6.0.3-cp38-cp38-manylinux2014_x86_64.manylinux_2_17_x86_64.whl"
)
MACOS_ARM64 = "pyyaml-6.0.3-cp312-cp312-macosx_11_0_arm64.whl"
WINDOWS = "pyyaml-6.0.3-cp312-cp312-win_amd64.whl"
LINUX = "linux_x86_64"
MAC = "macosx_14_0_arm64"


class Wheels(unittest.TestCase):
    """Which of the committed wheels this interpreter and platform could install.

    The host tags are given rather than read, so these hold on every machine: the runner
    is asking what CI's legs cover, not what the test happens to be running on.
    """

    def test_the_committed_wheels_fit_the_legs_they_were_copied_for(self):
        self.assertTrue(run_tests.wheel_fits(CP312_LINUX, "cp312", LINUX))
        self.assertTrue(run_tests.wheel_fits(CP38_LINUX, "cp38", LINUX))

    def test_a_wheel_for_another_platform_does_not_fit(self):
        self.assertFalse(run_tests.wheel_fits(CP312_LINUX, "cp312", MAC))
        self.assertFalse(run_tests.wheel_fits(CP312_LINUX, "cp312", "win_amd64"))
        self.assertFalse(run_tests.wheel_fits(MACOS_ARM64, "cp312", LINUX))
        self.assertFalse(run_tests.wheel_fits(WINDOWS, "cp312", "linux_aarch64"))

    def test_a_wheel_for_another_interpreter_does_not_fit(self):
        self.assertFalse(run_tests.wheel_fits(CP38_LINUX, "cp312", LINUX))
        self.assertFalse(run_tests.wheel_fits(CP312_LINUX, "cp38", LINUX))

    def test_a_stable_abi_wheel_fits_a_later_minor(self):
        self.assertTrue(
            run_tests.wheel_fits(
                "pyyaml-6.0.3-cp38-abi3-manylinux2014_x86_64.whl", "cp312", LINUX
            )
        )
        self.assertFalse(
            run_tests.wheel_fits(
                "pyyaml-6.0.3-cp312-abi3-manylinux2014_x86_64.whl", "cp38", LINUX
            )
        )

    def test_a_pure_wheel_fits_everywhere(self):
        self.assertTrue(run_tests.wheel_fits("PyYAML-6.0.3-py3-none-any.whl", "cp312", LINUX))
        self.assertTrue(run_tests.wheel_fits("PyYAML-6.0.3-py3-none-any.whl", "cp38", MAC))

    def test_a_name_it_cannot_read_counts_as_fitting(self):
        # A wrong "no" would skip a wheel pip could install; a wrong "yes" costs one refusal.
        self.assertTrue(run_tests.wheel_fits("pyyaml.whl"))
        self.assertTrue(run_tests.wheel_fits("pyyaml-6.0.3-cp312-cp312.whl"))

    def test_a_platform_with_no_wheel_is_named_and_nothing_is_built(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        wheels = pathlib.Path(root.name) / "wheels"
        wheels.mkdir()
        (wheels / MACOS_ARM64).write_text("", encoding="utf-8")
        built = []

        def refuse(*args, **kwargs):
            built.append(args)
            raise AssertionError("no environment is built when no wheel fits")

        err = io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(run_tests, "WHEELS", wheels))
            stack.enter_context(
                mock.patch.object(run_tests, "VENV", pathlib.Path(root.name) / ".venv")
            )
            stack.enter_context(mock.patch.object(run_tests, "has_pyyaml", lambda who: False))
            stack.enter_context(mock.patch.object(run_tests.subprocess, "run", refuse))
            stack.enter_context(contextlib.redirect_stderr(err))
            python = run_tests.suite_python()
        self.assertEqual(python, sys.executable)
        self.assertEqual(built, [])
        said = err.getvalue()
        self.assertIn("Tools/wheels has no wheel", said)
        self.assertIn(run_tests.host_python_tag(), said)
        self.assertIn(run_tests.host_platform_tag(), said)
        self.assertIn(MACOS_ARM64, said)


if __name__ == "__main__":
    unittest.main()
