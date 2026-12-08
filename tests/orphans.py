"""The session check that no test leaves a process behind, bound by every conftest under tests/.

`reaping.py` does the work and imports no test framework (an agent runs it as a script); this is
the pytest side. As with `isolation.py`, a fixture is only collected from a conftest's namespace,
and a run may load one conftest alone (`-p conftest`, which never reaches `tests/conftest.py`). So
every `conftest.py` under `tests/` binds `ORPHAN_FIXTURES` by name:

    no_orphans = orphans.no_orphans

A name bound in several conftests is still one fixture: pytest runs it once per session.
"""

from collections.abc import Iterator

import pytest
import reaping

ORPHAN_FIXTURES = ("no_orphans",)


@pytest.fixture(autouse=True, scope="session")
def no_orphans() -> Iterator[None]:
    """No process outlives the test run: this one adopts what escapes, and fails if it finds any.

    It has no fixture to wait for, so it is set up first and torn down last, after every server
    another session fixture kept up. The children that exist when the session starts are not the
    run's to kill. Each pytest-xdist worker is its own subreaper and checks its own.
    """
    reaping.become_subreaper()
    known = set(reaping.children())
    yield
    leaked = reaping.check_session(known)
    if leaked:
        pytest.fail(leaked, pytrace=False)
