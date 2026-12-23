"""The two modules of evals/ that the tests of this folder load, the cases and the runner, and the
stand-in for bwrap that the pilot's tests use."""

import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import isolation
import orphans
import pytest
from support import REPO, load_module

# The test isolation (HOME, XDG, Claude and git), bound by name as in tests/conftest.py: this
# conftest may be loaded alone.
isolated_home = isolation.isolated_home
git_isolation = isolation.git_isolation
no_orphans = orphans.no_orphans

EVALS = REPO / "evals"
FAKE_BWRAP = Path(__file__).with_name("fake_bwrap.py")


@pytest.fixture
def fake_bwrap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`fake_bwrap.py` first on PATH as `bwrap`: CI has no usable bubblewrap. It isolates nothing."""
    folder = tmp_path / "bin"
    folder.mkdir()
    shutil.copy(FAKE_BWRAP, folder / "bwrap")
    (folder / "bwrap").chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")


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
