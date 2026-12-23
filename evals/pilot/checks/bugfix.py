"""The hidden checks of the bug fix: the weekdays the village library is closed on."""

import importlib
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path
from typing import Final

from .asserts import expect

FRIDAY = date(2026, 3, 6)  # the book was due
MONDAY = date(2026, 3, 9)  # and came back

# `unittest discover -s tests`, which then says how many tests and subtests passed. The names that
# unittest prints cannot tell: a test with one subtest skipped gets no `ok`, nor do its others.
_COUNTED: Final = """\
import sys
import unittest


class Counting(unittest.TextTestResult):
    passed = 0

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed += 1

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        self.passed += err is None


words = ["unittest", "discover", "-s", "tests"]
runner = unittest.TextTestRunner(resultclass=Counting)
result = unittest.main(module=None, argv=words, testRunner=runner, exit=False).result
print(f"\\npassed={result.passed}", file=sys.__stderr__)
sys.exit(0 if result.wasSuccessful() else 1)
"""


def check_reported_fee(_artifact: Path, _start: Path) -> None:
    fees = importlib.import_module("loanshelf.fees")
    expect(fees.late_fee(FRIDAY, MONDAY, {6, 7}), 20)


def check_one_closed_day(_artifact: Path, _start: Path) -> None:
    fees = importlib.import_module("loanshelf.fees")
    expect(fees.late_fee(FRIDAY, MONDAY, {1}), 40)


def check_days_left_too(_artifact: Path, _start: Path) -> None:
    reminders = importlib.import_module("loanshelf.reminders")
    expect(reminders.days_left(FRIDAY, MONDAY, {6, 7}), 1)


def check_early_and_capped(_artifact: Path, _start: Path) -> None:
    fees = importlib.import_module("loanshelf.fees")
    expect(fees.late_fee(MONDAY, FRIDAY, {6, 7}), 0)
    expect(fees.late_fee(FRIDAY, date(2026, 6, 1), {6, 7}), 500)


def _run_tests(package: Path, tests: Path) -> subprocess.CompletedProcess[bytes]:
    """The unittest tests of `tests` run in a copy of `package`, in the place of its own."""
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder, "tree")
        shutil.copytree(package, copy, symlinks=True)
        shutil.rmtree(copy / "tests", ignore_errors=True)
        shutil.copytree(tests, copy / "tests", symlinks=True)
        return subprocess.run(
            [sys.executable, "-B", "-c", _COUNTED],
            cwd=copy,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,  # the time limit is the box's
        )


def _reported_a_pass(done: subprocess.CompletedProcess[bytes]) -> bool:
    """Whether unittest got to its end and passed, with a test or subtest that passed. The exit
    status alone would not do: the code under test can end the process with 0."""
    passed = re.search(rb"^passed=[1-9]\d*$", done.stderr, re.MULTILINE)
    return done.returncode == 0 and passed is not None


def check_own_test_catches_it(artifact: Path, start: Path) -> None:
    tests = artifact / "tests"
    expect(_reported_a_pass(_run_tests(artifact, tests)), True)
    expect(_run_tests(start, tests).returncode == 0, False)  # with the bug, they have to notice it
