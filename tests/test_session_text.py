"""bench/session_text.py: how many characters the SessionStart hooks add, under a made-up home."""

import importlib
import json
import tempfile
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest
from support import REPO

ROUTING = REPO / "instructions" / "routing.md"


@pytest.fixture(scope="module")
def session_text() -> Iterator[ModuleType]:
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(REPO / "bench"))
        yield importlib.import_module("session_text")


def hooks_file(tmp_path: Path, *commands: str) -> Path:
    path = tmp_path / "hooks.json"
    entry = {"hooks": [{"type": "command", "command": command} for command in commands]}
    path.write_text(json.dumps({"hooks": {"SessionStart": [entry]}}), encoding="utf-8")
    return path


def test_the_shipped_hooks_add_the_routing_and_the_memory_block(session_text: ModuleType) -> None:
    lengths = session_text.measure()

    assert lengths["session_context"] == len(ROUTING.read_text(encoding="utf-8"))
    assert lengths["memory_context"] > 0
    assert len(lengths) == 2


def test_the_figure_does_not_depend_on_the_temporary_folder(
    session_text: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = session_text.measure()
    deep = tmp_path / "a-much-longer-folder-name-than-before"
    deep.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(deep))

    assert session_text.measure() == before


def test_main_prints_the_sum(session_text: ModuleType, capsys: pytest.CaptureFixture[str]) -> None:
    lengths = session_text.measure()

    assert session_text.main() == 0

    out = capsys.readouterr().out
    assert out.startswith(f"session start text: {sum(lengths.values())} characters")


@pytest.mark.parametrize("command", ["true", "echo not-json", "exit 3"])
def test_a_hook_that_adds_no_text_is_an_error_and_not_a_zero(
    session_text: ModuleType, tmp_path: Path, command: str
) -> None:
    shipped = hooks_file(tmp_path, f"sh -c '{command}' broken_hook.py")

    with pytest.raises(SystemExit, match="broken_hook"):
        session_text.measure(shipped)


def test_a_hook_gets_the_made_up_home_and_no_variable_of_this_session(
    session_text: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COVEN_SESSION_ROLE", "pm")
    seen = tmp_path / "seen.txt"
    answer = tmp_path / "answer.json"
    answer.write_text(
        json.dumps({"hookSpecificOutput": {"additionalContext": "four"}}), encoding="utf-8"
    )
    command = f"sh -c 'env > {seen}; cat {answer}' some_hook.py"

    assert session_text.measure(hooks_file(tmp_path, command)) == {"some_hook": 4}
    environment = seen.read_text(encoding="utf-8")
    assert "COVEN_SESSION_ROLE" not in environment
    assert str(Path.home()) not in environment
