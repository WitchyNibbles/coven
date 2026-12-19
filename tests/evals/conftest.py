"""The two modules of evals/ that the tests of this folder load: the cases and the runner."""

from collections.abc import Iterator
from types import ModuleType

import pytest
from support import REPO, load_module

EVALS = REPO / "evals"


def _loaded_from_evals(file: str) -> Iterator[ModuleType]:
    """`evals/<file>` as `uv run python evals/run.py` sees it: its folder is on sys.path."""
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(EVALS))
        yield load_module(
            EVALS / file, f"coven_test_evals_{file.removesuffix('.py')}", register=True
        )


@pytest.fixture(scope="module")
def cases() -> Iterator[ModuleType]:
    yield from _loaded_from_evals("eval_cases.py")


@pytest.fixture(scope="module")
def run_module() -> Iterator[ModuleType]:
    yield from _loaded_from_evals("run.py")
