"""The discovery runner: it runs what it finds, fails with every failure, and names skips."""

import importlib.util
import pathlib
import tempfile
import unittest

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

    def test_every_child_passing_passes(self):
        directory = self.suite(("test_ok.py", "print('fine')\n"))
        self.assertEqual(run_tests.main(directory), 0)

    def test_a_failing_child_fails_the_run(self):
        directory = self.suite(
            ("test_ok.py", "print('fine')\n"),
            ("test_bad.py", "raise SystemExit(3)\n"),
        )
        self.assertEqual(run_tests.main(directory), 1)

    def test_a_failure_does_not_stop_the_files_after_it(self):
        directory = self.suite(
            ("test_bad.py", "raise SystemExit(3)\n"),
            ("test_z_ok.py", "print('fine')\n"),
        )
        self.assertEqual(run_tests.main(directory), 1)

    def test_no_files_at_all_fails(self):
        directory = self.suite()
        self.assertEqual(run_tests.main(directory), 1)


if __name__ == "__main__":
    unittest.main()
