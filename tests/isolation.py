"""What keeps a test away from the real home, config, cache, Claude directory and git identity.

The fixtures are autouse, but pytest only collects a fixture from a conftest's namespace, and a run
may load one conftest alone (`-p conftest` for a test file outside `tests/`, which never reaches
`tests/conftest.py`). So every `conftest.py` under `tests/` binds `ISOLATION_FIXTURES` by name:

    isolated_home = isolation.isolated_home

A name bound in several conftests is still one fixture: pytest runs it once per test.

`isolated_home` also marks the scratch home in `SCRATCH_HOME`. The helpers that write coven's
config or a store under HOME call `require_scratch_home` first, so a run without the isolation
fails with a clear error instead of writing the real home.
"""

import os
from pathlib import Path

import pytest

SCRATCH_HOME = "COVEN_TEST_SCRATCH_HOME"
ISOLATION_FIXTURES = ("isolated_home", "git_isolation")

# What git exports to a hook it runs (a pre-commit run starts pytest with some of these set): each
# one would point a test's git at the repo that started the run.
GIT_HOOK_VARIABLES = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_PREFIX",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
)


class ScratchHomeError(RuntimeError):
    """A test helper was about to write under a HOME that `isolated_home` did not make."""


def require_scratch_home() -> Path:
    """HOME, when HOME and XDG_CONFIG_HOME are the scratch ones `isolated_home` set; else a refusal."""
    home = os.environ.get("HOME")
    config_home = os.environ.get("XDG_CONFIG_HOME")
    if (
        not home
        or os.environ.get(SCRATCH_HOME) != home
        or config_home != str(Path(home) / ".config")
    ):
        raise ScratchHomeError(
            f"HOME ({home!r}) and XDG_CONFIG_HOME ({config_home!r}) are not the scratch home that "
            f"isolated_home marks in {SCRATCH_HOME}: the conftest in use does not bind the "
            "isolation fixtures from tests/isolation.py"
        )
    return Path(home)


@pytest.fixture(autouse=True)
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test reads or writes the real home, config, cache or Claude directory."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv(SCRATCH_HOME, str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / ".cache"))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".local" / "state"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    monkeypatch.delenv("COVEN_SESSION_ROLE", raising=False)
    # Claude Code sets it in a background session: a run from one must not hand it to a hook.
    monkeypatch.delenv("CLAUDE_JOB_DIR", raising=False)
    monkeypatch.delenv("CODEX_HOME", raising=False)  # the user's own: a hook follows its links
    for name in ("COVEN_OPENCODE_HOME", "COVEN_OPENCODE_BIN", *os.environ):
        if name.startswith("OPENCODE_") or name.startswith("COVEN_OPENCODE_"):
            monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def git_isolation(isolated_home: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """Git reads one test-owned config and identity, never the user's, and never the outer repo.

    The config is the scratch home's `~/.gitconfig`, which git also finds in a test that drops
    every GIT_* variable."""
    config = require_scratch_home() / ".gitconfig"
    config.write_text(
        "[user]\n\tname = Test\n\temail = test@example.com\n[init]\n\tdefaultBranch = main\n"
        # No detached auto-maintenance: it holds lock files while a test copies the repo, and from
        # git 2.47 on each commit starts one, which stays in the process table until the run ends.
        "[maintenance]\n\tauto = false\n[gc]\n\tauto = 0\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "test@example.com")
    for name in GIT_HOOK_VARIABLES:
        monkeypatch.delenv(name, raising=False)
