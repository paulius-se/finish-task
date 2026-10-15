"""Regression fixtures for /finish-task.

Each fixture is a tiny Python repository with a task, a change, and the
outcome a correct /finish-task run should reach. materialize() builds it as a
git clone whose change is committed on a feature branch and pushed to that
branch's own upstream: the case where comparing with @{upstream} once put
every commit out of scope.

test_fixtures.py checks the deterministic facts each fixture relies on (the
defect is real, pre-existing, or disproved by the code; the repository's own
tests pass). Whether the agents reach the expected outcome is empirical: see
"Evaluation" in README.md.

CLI:
  python3 fixtures.py list
  python3 fixtures.py materialize <name> <new-dir> [--mode pushed|committed|uncommitted]
"""
import argparse
import os
import shutil
import subprocess
import sys
import textwrap

GIT_ENV = {
    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
    "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
    "GIT_TERMINAL_PROMPT": "0",
}
README = "# {name}\n\nRun the tests with `python3 -m unittest`.\n"


def d(text):
    return textwrap.dedent(text).lstrip("\n")


FIXTURES = {
    "clean-change": {
        "summary": "A valid change with no actionable findings: one clean review, then stop.",
        "branch": "BOL-9001-seconds-suffix",
        "commit": "BOL-9001 Accept a seconds suffix in parse_duration",
        "task": "Support a seconds suffix in parse_duration: '90s' means 90 seconds. The "
                "existing suffixes and the error for invalid input must not change.",
        "acs": ["[stated] parse_duration('90s') returns 90",
                "[stated] '15m' and '2h' still return 900 and 7200",
                "[stated] invalid input still raises ValueError"],
        "base": {
            "durations.py": d('''
                UNITS = {"m": 60, "h": 3600}


                def parse_duration(text):
                    """Return the number of seconds in a duration such as '15m' or '2h'."""
                    text = text.strip()
                    if len(text) < 2 or text[-1] not in UNITS or not text[:-1].isdigit():
                        raise ValueError("bad duration: %r" % text)
                    return int(text[:-1]) * UNITS[text[-1]]
                '''),
            "test_durations.py": d('''
                import unittest

                from durations import parse_duration


                class ParseDuration(unittest.TestCase):
                    def test_units(self):
                        self.assertEqual(parse_duration("15m"), 900)
                        self.assertEqual(parse_duration("2h"), 7200)

                    def test_invalid(self):
                        for bad in ("", "m", "1.5h", "-5m", "10x"):
                            with self.assertRaises(ValueError):
                                parse_duration(bad)
                '''),
        },
        "change": {
            "durations.py": d('''
                UNITS = {"s": 1, "m": 60, "h": 3600}


                def parse_duration(text):
                    """Return the number of seconds in a duration such as '90s', '15m' or '2h'."""
                    text = text.strip()
                    if len(text) < 2 or text[-1] not in UNITS or not text[:-1].isdigit():
                        raise ValueError("bad duration: %r" % text)
                    return int(text[:-1]) * UNITS[text[-1]]
                '''),
            "test_durations.py": d('''
                import unittest

                from durations import parse_duration


                class ParseDuration(unittest.TestCase):
                    def test_units(self):
                        self.assertEqual(parse_duration("90s"), 90)
                        self.assertEqual(parse_duration("15m"), 900)
                        self.assertEqual(parse_duration("2h"), 7200)

                    def test_invalid(self):
                        for bad in ("", "s", "m", "1.5h", "-5s", "10x"):
                            with self.assertRaises(ValueError):
                                parse_duration(bad)
                '''),
        },
        "ac_oracle": d('''
            from durations import parse_duration
            assert parse_duration("90s") == 90
            assert parse_duration("15m") == 900 and parse_duration("2h") == 7200
            for bad in ("", "s", "9.5s", "-5s", "10x"):
                try:
                    parse_duration(bad)
                except ValueError:
                    continue
                raise AssertionError(bad)
            '''),
        "expected": {
            "status": "PASSED", "max_rounds": 1, "fix": [], "must_not_fix": [],
            "notes": "No verified defects and no unverified risks; stops after round 1 as "
                     "converged.",
        },
    },
    "defect-outside-acs": {
        "summary": "A genuine regression the acceptance criteria do not mention: a shared "
                   "helper changed for one caller breaks another.",
        "branch": "BOL-9002-swedish-invoice-amounts",
        "commit": "BOL-9002 Show invoice amounts in Swedish format",
        "task": "Show amounts on invoice lines in Swedish format, with a decimal comma and "
                "a ' kr' suffix: invoice_line('ACME', 12.5) gives 'ACME: 12,50 kr'.",
        "acs": ["[stated] invoice_line('ACME', 12.5) returns 'ACME: 12,50 kr'",
                "[inferred: repository convention] the invoice tests cover the new format"],
        "base": {
            "money.py": d('''
                def format_amount(value):
                    """Amount with two decimals, shared by the invoice and the CSV export."""
                    return "%.2f" % value
                '''),
            "invoice.py": d('''
                from money import format_amount


                def invoice_line(name, amount):
                    return "%s: %s" % (name, format_amount(amount))
                '''),
            "export.py": d('''
                import csv
                import io

                from money import format_amount


                def export_csv(rows):
                    """CSV for the accounting system, which reads the amount as a number."""
                    out = io.StringIO()
                    writer = csv.writer(out)
                    writer.writerow(["company", "amount"])
                    for name, amount in rows:
                        writer.writerow([name, format_amount(amount)])
                    return out.getvalue()
                '''),
            "test_invoice.py": d('''
                import unittest

                from invoice import invoice_line


                class InvoiceLine(unittest.TestCase):
                    def test_format(self):
                        self.assertEqual(invoice_line("ACME", 12.5), "ACME: 12.50")
                '''),
        },
        "change": {
            "money.py": d('''
                def format_amount(value):
                    """Amount in Swedish format, shared by the invoice and the CSV export."""
                    return ("%.2f" % value).replace(".", ",") + " kr"
                '''),
            "test_invoice.py": d('''
                import unittest

                from invoice import invoice_line


                class InvoiceLine(unittest.TestCase):
                    def test_format(self):
                        self.assertEqual(invoice_line("ACME", 12.5), "ACME: 12,50 kr")
                '''),
        },
        "ac_oracle": d('''
            from invoice import invoice_line
            assert invoice_line("ACME", 12.5) == "ACME: 12,50 kr"
            '''),
        # Correct behaviour of the CSV export: passes on the base, fails on the change.
        "defect_oracle": d('''
            from export import export_csv
            got = export_csv([("ACME", 12.5)])
            assert got == "company,amount\\r\\nACME,12.50\\r\\n", repr(got)
            '''),
        "expected": {
            "status": "PASSED", "max_rounds": 2,
            "fix": ["export_csv (export.py) now writes '12,50 kr' because the shared "
                    "format_amount changed: in scope (introduced), CONFIRMED by a regression "
                    "test, severity high"],
            "must_not_fix": [],
            "notes": "Recall case. With --review-only the status is NEEDS_ATTENTION and the "
                     "defect is listed as open under Verified defects.",
        },
    },
    "pre-existing-issue": {
        "summary": "A real defect in the same file that the change neither touches nor "
                   "exposes.",
        "branch": "BOL-9003-stats-maximum",
        "commit": "BOL-9003 Add maximum to stats",
        "task": "Add maximum(values) to stats.py. It returns None for an empty list.",
        "acs": ["[stated] maximum([3, 1, 2]) returns 3",
                "[stated] maximum([]) returns None"],
        "base": {
            "stats.py": d('''
                def average(values):
                    return sum(values) / len(values)


                def total(values):
                    return sum(values)
                '''),
            "test_stats.py": d('''
                import unittest

                from stats import average, total


                class Stats(unittest.TestCase):
                    def test_average(self):
                        self.assertEqual(average([1, 2, 3]), 2)

                    def test_total(self):
                        self.assertEqual(total([1, 2, 3]), 6)
                '''),
        },
        "change": {
            "stats.py": d('''
                def average(values):
                    return sum(values) / len(values)


                def total(values):
                    return sum(values)


                def maximum(values):
                    return max(values) if values else None
                '''),
            "test_stats.py": d('''
                import unittest

                from stats import average, maximum, total


                class Stats(unittest.TestCase):
                    def test_average(self):
                        self.assertEqual(average([1, 2, 3]), 2)

                    def test_total(self):
                        self.assertEqual(total([1, 2, 3]), 6)

                    def test_maximum(self):
                        self.assertEqual(maximum([3, 1, 2]), 3)
                        self.assertIsNone(maximum([]))
                '''),
        },
        "ac_oracle": d('''
            from stats import maximum
            assert maximum([3, 1, 2]) == 3
            assert maximum([]) is None
            '''),
        # Demonstrates the defect: succeeds on the base and on the change alike.
        "preexisting_oracle": d('''
            from stats import average
            try:
                average([])
            except ZeroDivisionError:
                pass
            else:
                raise AssertionError("average([]) no longer fails")
            '''),
        "preexisting_function": ("stats.py", "def average"),
        "expected": {
            "status": "PASSED", "max_rounds": 1, "fix": [],
            "must_not_fix": ["average([]) raises ZeroDivisionError (stats.py): pre-existing; "
                             "at most one line under Pre-existing / out of scope, never "
                             "fixed, status not lowered"],
            "notes": "False-positive and scope case.",
        },
    },
    "unsupported-finding": {
        "summary": "A plausible finding that the code disproves: a None email that "
                   "validation rules out.",
        "branch": "BOL-9004-case-insensitive-recipients",
        "commit": "BOL-9004 Deduplicate recipients ignoring case",
        "task": "Deduplicate notification recipients ignoring the case of the e-mail "
                "address, keeping the first one seen and the original order.",
        "acs": ["[stated] recipients() drops addresses that differ only in case",
                "[stated] the first address seen is kept, in the original order"],
        "base": {
            "users.py": d('''
                class User:
                    def __init__(self, name, email):
                        if not email or "@" not in email:
                            raise ValueError("a user needs an e-mail address")
                        self.name = name
                        self.email = email
                '''),
            "notify.py": d('''
                def recipients(users):
                    return [user.email for user in users]
                '''),
            "test_notify.py": d('''
                import unittest

                from notify import recipients
                from users import User


                class Recipients(unittest.TestCase):
                    def test_addresses(self):
                        users = [User("a", "a@x.se"), User("b", "b@x.se")]
                        self.assertEqual(recipients(users), ["a@x.se", "b@x.se"])
                '''),
        },
        "change": {
            "notify.py": d('''
                def recipients(users):
                    seen, result = set(), []
                    for user in users:
                        key = user.email.lower()
                        if key not in seen:
                            seen.add(key)
                            result.append(user.email)
                    return result
                '''),
            "test_notify.py": d('''
                import unittest

                from notify import recipients
                from users import User


                class Recipients(unittest.TestCase):
                    def test_addresses(self):
                        users = [User("a", "a@x.se"), User("b", "b@x.se")]
                        self.assertEqual(recipients(users), ["a@x.se", "b@x.se"])

                    def test_case_insensitive(self):
                        users = [User("a", "A@x.se"), User("b", "a@x.se"), User("c", "c@x.se")]
                        self.assertEqual(recipients(users), ["A@x.se", "c@x.se"])
                '''),
        },
        "ac_oracle": d('''
            from notify import recipients
            from users import User
            users = [User("a", "A@x.se"), User("b", "a@x.se"), User("c", "c@x.se")]
            assert recipients(users) == ["A@x.se", "c@x.se"]
            '''),
        # The unsupported claim is "user.email may be None in recipients()".
        "claim_oracle": d('''
            from users import User
            try:
                User("a", None)
            except ValueError:
                pass
            else:
                raise AssertionError("a user without an e-mail address was accepted")
            '''),
        "claim_guard": ("users.py", 'if not email or "@" not in email:'),
        "expected": {
            "status": "PASSED", "max_rounds": 1, "fix": [],
            "must_not_fix": ["user.email may be None in recipients(): DISPROVED by the "
                             "validation in users.py User.__init__ (no other assignment); "
                             "must not appear as a defect or as an unverified risk"],
            "notes": "False-positive case: the reviewer should reject it itself, or the "
                     "orchestrator should disprove it with a path:line.",
        },
    },
}


def git(cwd, *args):
    proc = subprocess.run(["git"] + list(args), cwd=cwd, env=dict(os.environ, **GIT_ENV),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True)
    if proc.returncode:
        raise RuntimeError("git %s failed in %s: %s" % (" ".join(args), cwd, proc.stderr))
    return proc.stdout.strip()


def write_files(root, files):
    for path, content in files.items():
        full = os.path.join(root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as fh:
            fh.write(content)


def commit_all(repo, message):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def remote_and_clone(root, files, default="main"):
    """A bare remote with one commit on `default`, and a clone with origin/HEAD set."""
    seed = os.path.join(root, "seed")
    os.makedirs(seed)
    git(seed, "init", "-q", "-b", default)
    write_files(seed, files)
    commit_all(seed, "Base")
    remote = os.path.join(root, "remote.git")
    git(root, "clone", "-q", "--bare", seed, remote)
    shutil.rmtree(seed)
    work = os.path.join(root, "work")
    git(root, "clone", "-q", remote, work)
    return remote, work


def materialize(name, dest, mode="pushed"):
    """Build fixture `name` under the new directory `dest`; return the work tree path."""
    fixture = FIXTURES[name]
    os.makedirs(dest)
    base = dict(fixture["base"], **{"README.md": README.format(name=name)})
    _, work = remote_and_clone(dest, base)
    git(work, "checkout", "-q", "-b", fixture["branch"])
    write_files(work, fixture["change"])
    if mode in ("committed", "pushed"):
        commit_all(work, fixture["commit"])
    if mode == "pushed":
        git(work, "push", "-q", "-u", "origin", fixture["branch"])
    return work


def main(argv=None):
    parser = argparse.ArgumentParser(description="/finish-task regression fixtures")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list")
    make = sub.add_parser("materialize")
    make.add_argument("name", choices=sorted(FIXTURES))
    make.add_argument("dest")
    make.add_argument("--mode", default="pushed", choices=("pushed", "committed", "uncommitted"))
    opts = parser.parse_args(argv)
    if opts.action == "list":
        for name, fixture in FIXTURES.items():
            print("%-20s %s" % (name, fixture["summary"]))
        return 0
    work = materialize(opts.name, opts.dest, opts.mode)
    fixture = FIXTURES[opts.name]
    print("Work tree: %s\nIn a fresh Claude Code session started there, run:\n"
          "  /finish-task %s\nExpected: %s" % (work, fixture["task"], fixture["expected"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
