#!/usr/bin/env python3
"""Self-test for the prose census in Tools/check-python-width.py.

The reading is pinned both ways: a docstring line and a comment line are prose and a line
past the limit is reported with its own line number and width, while a long code line and a
trailing comment after code are not prose and stay quiet — the census is of sentences, not
of the shape of a line. The scope is pinned too, so a place it measures cannot drop out and
the Markdown and installer trees cannot be pulled in, and every file it measures in this
checkout is judged by this test rather than only on the run after an edit.

The one behaviour that makes it a census is pinned last: a file with a finding is reported
and the run still exits 0, and the file is read and not written.

    python3 Tools/test_check_python_width.py

Stdlib only, and the one write is into a temporary directory rather than this checkout.
"""

import ast
import contextlib
import importlib.util
import io
import pathlib
import sys
import tempfile
import unittest

TOOLS = pathlib.Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location(
    "check_python_width", TOOLS / "check-python-width.py"
)
check_python_width = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check_python_width)

ROOT = TOOLS.parent
OVER = "x" * 94


def findings(text):
    return check_python_width.check(text, "tool.py")


def docstring(line):
    """One function whose docstring holds `line` as its third line."""
    return 'def f():\n    """\n' + line + '\n    """\n'


class Findings(unittest.TestCase):
    def test_a_docstring_line_at_the_limit_passes(self):
        self.assertEqual(findings(docstring("x" * 93)), [])

    def test_a_docstring_line_one_column_over_is_reported(self):
        self.assertEqual(
            findings(docstring(OVER)),
            ["tool.py:3: 94 columns, 1 past the 93-column limit"],
        )

    def test_a_module_docstring_is_measured(self):
        self.assertEqual(
            findings('"""' + "x" * 120 + '"""\n'),
            ["tool.py:1: 126 columns, 33 past the 93-column limit"],
        )

    def test_a_comment_line_is_measured(self):
        self.assertEqual(
            findings("def f():\n    # " + "x" * 100 + "\n    pass\n"),
            ["tool.py:2: 106 columns, 13 past the 93-column limit"],
        )

    def test_every_long_prose_line_is_reported(self):
        self.assertEqual(len(findings(docstring(OVER) + "# " + "x" * 120 + "\n")), 2)


class NotProse(unittest.TestCase):
    def test_a_long_code_line_is_not_measured(self):
        self.assertEqual(findings("NAME = '" + "x" * 120 + "'\n"), [])

    def test_a_trailing_comment_is_not_measured(self):
        self.assertEqual(findings("VALUE = 1  # " + "x" * 120 + "\n"), [])

    def test_a_string_that_is_not_a_docstring_is_not_measured(self):
        self.assertEqual(findings("NOTE = '''" + "x" * 120 + "'''\n"), [])

    def test_a_hash_line_in_a_data_string_is_not_measured(self):
        text = "NOTE = '''first\n# " + "x" * 120 + "\n'''\n"
        self.assertEqual(findings(text), [])

    def test_a_short_docstring_of_a_short_file_is_quiet(self):
        self.assertEqual(findings('"""Short."""\nVALUE = 1\n'), [])


class Scope(unittest.TestCase):
    def test_tools_and_server_are_in(self):
        documents = check_python_width.documents(ROOT)
        self.assertIn("Tools/check-python-width.py", documents)
        self.assertIn("server/index.py", documents)

    def test_nothing_else_is_in(self):
        documents = check_python_width.documents(ROOT)
        self.assertFalse([name for name in documents if not name.endswith(".py")])
        self.assertNotIn("installers/cli.js", documents)
        self.assertNotIn("CONTRIBUTING.md", documents)

    def test_every_measured_file_is_valid_python(self):
        for name in check_python_width.documents(ROOT):
            text = (ROOT / name).read_text(encoding="utf-8")
            ast.parse(text)


class Census(unittest.TestCase):
    def test_a_finding_is_reported_and_does_not_fail(self):
        with tempfile.TemporaryDirectory() as root:
            path = pathlib.Path(root) / "Tools" / "one.py"
            path.parent.mkdir()
            text = docstring(OVER)
            path.write_text(text, encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                status = check_python_width.main(pathlib.Path(root))
            self.assertEqual(status, 0)
            self.assertIn("one.py:3: 94 columns", output.getvalue())
            self.assertIn("note: 1 prose line(s)", output.getvalue())
            self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_a_file_that_does_not_parse_is_named_and_does_not_fail(self):
        with tempfile.TemporaryDirectory() as root:
            path = pathlib.Path(root) / "Tools" / "broken.py"
            path.parent.mkdir()
            path.write_text("def (:\n", encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                status = check_python_width.main(pathlib.Path(root))
            self.assertEqual(status, 0)
            self.assertIn("broken.py:1: not valid Python", output.getvalue())
            self.assertIn("1 not judged", output.getvalue())

    def test_a_null_byte_is_named_without_a_line_number_and_does_not_fail(self):
        with tempfile.TemporaryDirectory() as root:
            path = pathlib.Path(root) / "Tools" / "nul.py"
            path.parent.mkdir()
            path.write_text("\x00\n", encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                status = check_python_width.main(pathlib.Path(root))
            self.assertEqual(status, 0)
            self.assertIn("nul.py: not valid Python", output.getvalue())
            self.assertIn("1 not judged", output.getvalue())


if __name__ == "__main__":
    unittest.main()
