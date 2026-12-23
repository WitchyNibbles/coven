"""Runs the code of an artifact inside the box, and reports under a word that code cannot know.

    runner.py check <task> <function> <artifact> <start>
    runner.py tests <tree>

The word comes on stdin, a pipe, and is read before anything of the check or the artifact is
imported. The report, a line with the word and then JSON, is written only after the work returned:
code that prints, exits, hangs or raises on the way leaves no line that counts.

Two fixed lines before it tell the harness's faults from the artifact's: `STARTED` once the word is
read, and for a check `LOADED` once the check is imported. The artifact's code runs after them, with
its standard output turned to /dev/null: it cannot empty the file those lines and the report are in.
A known limit: that code shares this process, so it can still find the word by walking the frames,
and the file through /proc/self/fd.

It runs from a copy of this folder right under the box's root, with the system's Python, so it
imports the standard library only.
"""

import importlib
import json
import os
import sys
import unittest
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Final

STARTED: Final = "runner: started"
LOADED: Final = "runner: loaded"


def _turn_output_away() -> None:
    """Turn standard output to /dev/null, before the artifact's code runs."""
    nowhere = os.open(os.devnull, os.O_WRONLY)
    os.dup2(nowhere, 1)
    os.close(nowhere)


def _check(task: str, function: str, artifact: str, start: str) -> bool:
    checks = Path(__file__).parent
    sys.path.insert(0, str(checks.parent))
    check = getattr(importlib.import_module(f"{checks.name}.{task}"), function)
    print(LOADED, flush=True)
    _turn_output_away()
    sys.path[0] = artifact  # after the check's own imports, which the artifact cannot shadow
    check(Path(artifact), Path(start))
    return True


class _Passes(unittest.TestResult):
    """Which tests passed, by id. A test that started counts as failed until it succeeds or turns
    out to be skipped."""

    def __init__(self) -> None:
        super().__init__()
        self.passed: dict[str, bool] = {}

    def startTest(self, test: unittest.TestCase) -> None:
        super().startTest(test)
        self.passed[test.id()] = False

    def addSuccess(self, test: unittest.TestCase) -> None:
        self.passed[test.id()] = True


def _ids(found: Iterable[tuple[unittest.TestCase, str]]) -> set[str]:
    """The ids of the tests of `found`; a subtest stands for the test it is part of."""
    parts = ((test, getattr(test, "test_case", None)) for test, _ in found)
    return {(whole if isinstance(whole, unittest.TestCase) else test).id() for test, whole in parts}


def _tests(tree: str) -> dict[str, bool]:
    _turn_output_away()
    sys.path.insert(0, tree)  # as `python -m unittest` does with the folder it is run in
    result = _Passes()
    unittest.defaultTestLoader.discover(str(Path(tree, "tests"))).run(result)
    # a skipped test neither passed nor failed, unless another part of it did fail
    neither = _ids(result.skipped) - _ids([*result.failures, *result.errors])
    ran = {name: passed for name, passed in result.passed.items() if name not in neither}
    # an error outside a test, as in setUpClass, starts no test
    return ran | {test.id(): False for test, _ in result.errors}


def main(argv: Sequence[str]) -> None:
    word = sys.stdin.readline().strip()
    print(STARTED, flush=True)
    with open(os.dup(1), "w", encoding="utf-8") as kept:  # where the report goes
        mode, *given = argv
        report = _check(*given) if mode == "check" else _tests(*given)
        print(f"\n{word} {json.dumps(report)}", file=kept)


if __name__ == "__main__":
    main(sys.argv[1:])
