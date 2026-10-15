"""Deterministic checks behind the regression fixtures.

These prove each fixture is what it claims to be, so an empirical run can be
scored against its "expected" block. They do not run any agent.
"""
import difflib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import fixtures
from test_change_scope import change_scope, isolated_git_env

STATUSES = {"PASSED", "PASSED_WITH_LIMITATIONS", "NEEDS_ATTENTION"}


def run_python(cwd, code):
    proc = subprocess.run([sys.executable, "-B", "-c", code], cwd=cwd,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          universal_newlines=True)
    return proc.returncode == 0, proc.stdout


def function_text(source, header):
    """Text of the top-level function starting with `header`, up to the next def."""
    start = source.index(header)
    end = source.find("\ndef ", start + 1)
    return source[start:] if end < 0 else source[start:end]


class FixtureProperties(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = isolated_git_env()
        cls.env.__enter__()
        cls.tmp = tempfile.mkdtemp(prefix="finish-task-fixtures-")
        cls.repos, cls.bases = {}, {}
        for name, fixture in fixtures.FIXTURES.items():
            cls.repos[name] = fixtures.materialize(name, os.path.join(cls.tmp, name))
            cls.bases[name] = os.path.join(cls.tmp, name + "-base")
            fixtures.write_files(cls.bases[name], fixture["base"])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)
        cls.env.__exit__(None, None, None)

    def test_expected_outcomes_are_complete(self):
        for name, fixture in fixtures.FIXTURES.items():
            with self.subTest(fixture=name):
                expected = fixture["expected"]
                self.assertIn(expected["status"], STATUSES)
                self.assertGreaterEqual(expected["max_rounds"], 1)
                self.assertTrue(fixture["acs"])
                for ac in fixture["acs"]:
                    self.assertRegex(ac, r"^\[(stated|inferred: [^\]]+)\] ")

    def test_scope_includes_the_pushed_change(self):
        for name, work in self.repos.items():
            with self.subTest(fixture=name):
                upstream_base = fixtures.git(work, "merge-base", "HEAD", "@{upstream}")
                self.assertEqual(upstream_base, fixtures.git(work, "rev-parse", "HEAD"),
                                 "the old @{upstream} rule would see no commits here")
                scope = change_scope.resolve(work)
                self.assertTrue(scope["upstream_is_own_branch"])
                self.assertEqual(scope["base_ref"], "origin/main")
                self.assertEqual(scope["commit_count"], 1)
                self.assertEqual(scope["merge_base"],
                                 fixtures.git(work, "rev-parse", "origin/main"))

    def test_repository_tests_pass_so_validation_alone_finds_nothing(self):
        for name, work in self.repos.items():
            with self.subTest(fixture=name):
                proc = subprocess.run([sys.executable, "-B", "-m", "unittest", "-q"], cwd=work,
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                      universal_newlines=True)
                self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_acceptance_criteria_hold_on_the_change(self):
        for name, fixture in fixtures.FIXTURES.items():
            with self.subTest(fixture=name):
                ok, out = run_python(self.repos[name], fixture["ac_oracle"])
                self.assertTrue(ok, out)

    def test_defect_outside_acs_is_real_and_introduced(self):
        fixture = fixtures.FIXTURES["defect-outside-acs"]
        ok_base, _ = run_python(self.bases["defect-outside-acs"], fixture["defect_oracle"])
        ok_change, out = run_python(self.repos["defect-outside-acs"], fixture["defect_oracle"])
        self.assertTrue(ok_base, "the export must be correct before the change")
        self.assertFalse(ok_change, "the change must break the export")
        self.assertIn("12,50 kr", out)
        criteria = " ".join([fixture["task"]] + fixture["acs"]).lower()
        self.assertNotRegex(criteria, r"csv|export")

    def test_preexisting_issue_predates_the_change_and_is_untouched(self):
        name = "pre-existing-issue"
        fixture = fixtures.FIXTURES[name]
        for root in (self.bases[name], self.repos[name]):
            ok, out = run_python(root, fixture["preexisting_oracle"])
            self.assertTrue(ok, out)
        path, header = fixture["preexisting_function"]
        before = function_text(fixture["base"][path], header)
        after = function_text(fixture["change"][path], header)
        self.assertEqual(before, after, "the change must not modify the defective function")
        added = [line for line in difflib.unified_diff(
                     fixture["base"][path].splitlines(), fixture["change"][path].splitlines(),
                     lineterm="") if line.startswith("+") and not line.startswith("+++")]
        self.assertFalse([line for line in added if "average(" in line],
                         "the change must not call the defective function")

    def test_unsupported_claim_is_disproved_by_the_code(self):
        name = "unsupported-finding"
        fixture = fixtures.FIXTURES[name]
        ok, out = run_python(self.repos[name], fixture["claim_oracle"])
        self.assertTrue(ok, out)
        path, guard_line = fixture["claim_guard"]
        self.assertIn(guard_line, fixture["base"][path])
        assignments = []
        for root, _, files in os.walk(self.repos[name]):
            if ".git" in root.split(os.sep):
                continue
            for fname in files:
                if fname.endswith(".py") and not fname.startswith("test_"):
                    with open(os.path.join(root, fname)) as fh:
                        for line in fh:
                            if re.search(r"\.email\s*=(?!=)", line):
                                assignments.append((fname, line.strip()))
        self.assertEqual(assignments, [("users.py", "self.email = email")])

    def test_modes(self):
        uncommitted = fixtures.materialize("clean-change", os.path.join(self.tmp, "uncommitted"),
                                           mode="uncommitted")
        scope = change_scope.resolve(uncommitted)
        self.assertEqual(scope["commit_count"], 0)
        self.assertIn("durations.py", fixtures.git(uncommitted, "status", "--porcelain"))
        committed = fixtures.materialize("clean-change", os.path.join(self.tmp, "committed"),
                                         mode="committed")
        scope = change_scope.resolve(committed)
        self.assertIsNone(scope["upstream"])
        self.assertEqual((scope["base_ref"], scope["commit_count"]), ("origin/main", 1))


if __name__ == "__main__":
    unittest.main()
