#!/usr/bin/env python3
"""Test the ruleset audit's rules offline, with the shapes the API returns.

The live read is exercised by `.github/workflows/ruleset-audit.yml`; this file pins what
that run would mean, so a rule cannot stop firing (and a sound ruleset cannot start
failing) without a `Validate` run saying so:

- the shipped shape — every check `main` pins, the seven from `REQUIRED_CONTEXTS` and the
  pin review named by `REVIEW_CHECK`, plus the Copilot review rule the same ruleset
  carries — passes, whatever order the API lists the contexts in;
- a context the ruleset drops fails, naming it, because that check stops blocking merges;
- a context the ruleset requires that `REQUIRED_CONTEXTS` does not name fails too: nothing
  has to report it, so it can wait forever and block every merge;
- a ruleset with no `required_status_checks` rule, and one whose `enforcement` is not
  `active`, each fail while keeping their own message;
- the required list really comes from `Tools/check-workflows.py`, so the comparison cannot
  drift onto a copy of the names;
- a refused read names `Administration: read` and `RULESET_TOKEN`, because a workflow's
  `permissions:` cannot grant the permission a private repository would need.

    python3 Tools/test_check_ruleset.py

Stdlib only, and no network: every case feeds `compare()` a mapping.
"""

import contextlib
import importlib.util
import io
import pathlib
import unittest

HERE = pathlib.Path(__file__).resolve().parent


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_ruleset = load("check_ruleset", "check-ruleset.py")
check_workflows = load("check_workflows", "check-workflows.py")


def ruleset(contexts=None, enforcement="active", rule=True, extra_rules=()):
    """A ruleset shaped like the API's, defaulting to exactly the pinned checks."""
    if contexts is None:
        contexts = check_ruleset.expected_contexts()
    rules = [
        {"type": "copilot_code_review", "parameters": {"review_on_push": False}},
    ]
    if rule:
        rules.append(
            {
                "type": "required_status_checks",
                "parameters": {
                    "do_not_enforce_on_create": False,
                    "strict_required_status_checks_policy": False,
                    "required_status_checks": [
                        {"context": context} for context in contexts
                    ],
                },
            }
        )
    rules.extend(extra_rules)
    return {"id": 27486599, "enforcement": enforcement, "rules": rules}


class Compare(unittest.TestCase):
    def setUp(self):
        self.required = check_ruleset.expected_contexts()

    def test_the_shipped_ruleset_passes(self):
        self.assertEqual(check_ruleset.compare(ruleset(), self.required), [])

    def test_the_order_of_the_contexts_does_not_matter(self):
        reversed_rules = ruleset(list(reversed(self.required)))
        self.assertEqual(check_ruleset.compare(reversed_rules, self.required), [])

    def test_a_duplicate_context_is_not_two_failures(self):
        contexts = [*self.required, self.required[0]]
        self.assertEqual(check_ruleset.compare(ruleset(contexts), self.required), [])

    def test_the_pin_review_is_expected_too(self):
        # The ruleset requires it, and nothing in `ci.yml` reports it, so a comparison
        # built from `REQUIRED_CONTEXTS` alone would call the live ruleset wrong.
        self.assertIn(check_workflows.REVIEW_CHECK, self.required)

    def test_a_dropped_context_fails(self):
        dropped = "Lint workflows and shell"
        contexts = [context for context in self.required if context != dropped]
        problems = check_ruleset.compare(ruleset(contexts), self.required)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn(f"does not require '{dropped}'", problems[0])

    def test_an_extra_context_fails(self):
        added = "Validate (Node 22, Python 3.13)"
        problems = check_ruleset.compare(
            ruleset([*self.required, added]), self.required
        )
        self.assertEqual(len(problems), 1, problems)
        self.assertIn(
            f"requires '{added}', which no workflow here is held to report", problems[0]
        )

    def test_a_ruleset_without_the_rule_fails(self):
        problems = check_ruleset.compare(ruleset(rule=False), self.required)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("no required_status_checks rule", problems[0])

    def test_an_unenforced_ruleset_fails(self):
        problems = check_ruleset.compare(ruleset(enforcement="evaluate"), self.required)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("'evaluate', not 'active'", problems[0])

    def test_the_copilot_rule_is_left_alone(self):
        extra = [{"type": "creation"}]
        self.assertEqual(check_ruleset.compare(ruleset(extra_rules=extra), self.required), [])

    def test_the_expected_contexts_are_read_from_the_workflow_rules(self):
        self.assertEqual(
            check_ruleset.expected_contexts(),
            (*check_workflows.REQUIRED_CONTEXTS, check_workflows.REVIEW_CHECK),
        )

    def test_a_refused_read_names_the_permission_it_needs(self):
        message = check_ruleset.refused(404, '{"message": "Not Found"}')
        self.assertIn("Administration: read", message)
        self.assertIn("RULESET_TOKEN", message)
        self.assertIn("HTTP 404", message)

    def test_a_plain_http_error_keeps_its_detail(self):
        message = check_ruleset.refused(500, "boom")
        self.assertIn("HTTP 500", message)
        self.assertIn("boom", message)

    def test_no_repository_fails_before_reading_anything(self):
        output = io.StringIO()
        with contextlib.redirect_stderr(output), contextlib.redirect_stdout(output):
            code = check_ruleset.main(["--repo", ""])
        self.assertEqual(code, 1)
        self.assertIn("GITHUB_REPOSITORY", output.getvalue())


if __name__ == "__main__":
    unittest.main()
