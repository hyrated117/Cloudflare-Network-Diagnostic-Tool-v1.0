#!/usr/bin/env python3
"""Self-test for the blocked-range drift rule in Tools/check-conformance.py.

The check reads each server's DoH blocklist and compares it with the expected set, which is
what catches a range removed from both lists — before the set was written down, the probes
came from the lists, so deleting a range from both also deleted its probe and the drift
passed. This file pins that comparison both ways: the shipped lists are the expected set,
and a change on one side or on both fails with the server and the range named, so neither
a one-sided edit nor a coordinated one can go unnoticed.

    python3 Tools/test_check_conformance.py

Stdlib only, and the repository is only read by the case that parses the shipped lists.
"""

import importlib.util
import ipaddress
import pathlib
import unittest

TOOL = pathlib.Path(__file__).resolve().parent / "check-conformance.py"
SPEC = importlib.util.spec_from_file_location("check_conformance", TOOL)
check_conformance = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check_conformance)

EXPECTED = {str(ipaddress.ip_network(cidr)) for cidr in check_conformance.EXPECTED_DOH_RANGES}
NAT64 = "64:ff9b:1::/48"
EXTRA = "203.0.113.0/24"  # TEST-NET-3, in neither list and outside every expected range.


class Drift(unittest.TestCase):
    def findings(self, python=EXPECTED, node=EXPECTED):
        return check_conformance.doh_list_findings(python, node)

    def test_the_shipped_lists_are_the_expected_set(self):
        python, node = check_conformance.declared_doh_ranges()
        self.assertEqual(python, EXPECTED)
        self.assertEqual(node, EXPECTED)

    def test_the_expected_set_names_both_nat64_prefixes(self):
        self.assertIn("64:ff9b::/96", EXPECTED)
        self.assertIn(NAT64, EXPECTED)

    def test_matching_lists_stay_quiet(self):
        self.assertEqual(self.findings(), [])

    def test_a_range_missing_from_one_server_is_named(self):
        problems = self.findings(node=EXPECTED - {NAT64})
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("server/index.js", problems[0])
        self.assertNotIn("server/index.py", problems[0])
        self.assertIn(f"missing ['{NAT64}']", problems[0])

    def test_a_range_added_to_one_server_is_named(self):
        problems = self.findings(python=EXPECTED | {EXTRA})
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("server/index.py", problems[0])
        self.assertIn(f"unexpected ['{EXTRA}']", problems[0])

    def test_a_range_removed_from_both_servers_still_fails(self):
        both = EXPECTED - {NAT64}
        problems = self.findings(both, both)
        self.assertEqual(len(problems), 2, problems)
        self.assertEqual(
            [problem.split(" ", 1)[0] for problem in problems],
            ["server/index.py", "server/index.js"],
        )
        for problem in problems:
            self.assertIn(f"missing ['{NAT64}']", problem)

    def test_a_range_added_to_both_servers_still_fails(self):
        both = EXPECTED | {EXTRA}
        problems = self.findings(both, both)
        self.assertEqual(len(problems), 2, problems)
        for problem in problems:
            self.assertIn(f"unexpected ['{EXTRA}']", problem)


if __name__ == "__main__":
    unittest.main()
