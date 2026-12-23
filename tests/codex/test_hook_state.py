"""Which of coven's hooks Codex will run. The app-server is a fake: no Codex runs here."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from coven.codex import hook_state
from coven.codex.app_server import AppServerError
from coven.codex.hook_state import HookState, ListedHook
from coven.errors import CovenError

REPO = Path(__file__).resolve().parents[2]
KEY = "coven@coven-native:hooks/hooks.json:session_start:0:0"
HOME = Path("/scratch/codex")
PROJECT = Path("/scratch/project")


def _state(*hooks: ListedHook, folder: Path = HOME) -> HookState:
    return HookState({folder: hooks})


def _hook(*, enabled: bool = True, trust: str = "trusted") -> ListedHook:
    return ListedHook(KEY, enabled, trust)


@pytest.mark.parametrize("trust", ["trusted", "managed"])
def test_a_reviewed_hook_is_no_problem(trust: str) -> None:
    assert hook_state.problems(_state(_hook(trust=trust)), [KEY]) == []


def test_a_hook_codex_does_not_list_is_named_with_the_folder() -> None:
    assert hook_state.problems(_state(), [KEY]) == [
        "session_start: Codex does not list this hook in /scratch/codex; "
        "hooks or plugins are switched off there, or Codex could not load it"
    ]


@pytest.mark.parametrize(
    ("hook", "said"),
    [
        (_hook(enabled=False), "session_start: switched off in the Codex config"),
        # One that is off is reported as off: a review would not make it run.
        (
            _hook(enabled=False, trust="untrusted"),
            "session_start: switched off in the Codex config",
        ),
        (
            _hook(trust="untrusted"),
            "session_start: not reviewed, so Codex skips it; open codex, run /hooks and review "
            "coven's hooks",
        ),
        (
            _hook(trust="modified"),
            "session_start: changed since you reviewed it; review it again with /hooks",
        ),
        (_hook(trust="pending"), "session_start: unknown trust status 'pending'"),
    ],
)
def test_a_hook_that_will_not_run_is_a_problem(hook: ListedHook, said: str) -> None:
    assert hook_state.problems(_state(hook), [KEY]) == [said]


def test_the_same_problem_in_two_folders_is_said_once() -> None:
    state = HookState({HOME: (_hook(trust="modified"),), PROJECT: (_hook(trust="modified"),)})

    assert len(hook_state.problems(state, [KEY])) == 1


def test_every_expected_hook_is_looked_for() -> None:
    other = "coven@coven-native:hooks/hooks.json:pre_tool_use:0:0"

    (problem,) = hook_state.problems(_state(_hook()), [KEY, other])

    assert problem.startswith("pre_tool_use: Codex does not list this hook")


def test_the_shipped_package_has_the_session_hook_and_the_tool_gate() -> None:
    package = REPO / "codex/content/plugins/coven"
    gate = "coven@coven-native:hooks/hooks.json:pre_tool_use:0:0"

    assert set(hook_state.expected_keys(package)) == {KEY, gate}


def test_keys_count_every_group_and_handler(tmp_path: Path) -> None:
    hooks = {
        "PreToolUse": [{"hooks": [{}]}, {"hooks": [{}, {}]}],
        "SessionStart": [{"hooks": [{}]}],
    }
    (tmp_path / "hooks").mkdir()
    (tmp_path / "hooks/hooks.json").write_text(json.dumps({"hooks": hooks}))

    assert hook_state.expected_keys(tmp_path) == (
        "coven@coven-native:hooks/hooks.json:pre_tool_use:0:0",
        "coven@coven-native:hooks/hooks.json:pre_tool_use:1:0",
        "coven@coven-native:hooks/hooks.json:pre_tool_use:1:1",
        "coven@coven-native:hooks/hooks.json:session_start:0:0",
    )


@dataclass
class FakeServer:
    """`hooks/list` as Codex 0.179.0 answers it: one entry per folder asked, echoed as sent."""

    listed: dict[str, list[dict[str, object]]] = field(default_factory=dict)
    answer: dict[str, object] | None = None
    started: list[tuple[list[str], Path, str]] = field(default_factory=list)
    asked: list[object] = field(default_factory=list)

    @contextmanager
    def __call__(
        self, argv: Sequence[str], *, cwd: Path, env: Mapping[str, str], timeout: float = 30
    ) -> Iterator[FakeServer]:
        self.started.append((list(argv), cwd, env["CODEX_HOME"]))
        yield self

    def call(self, method: str, params: Mapping[str, object]) -> dict[str, object]:
        assert method == "hooks/list"
        folders = params["cwds"]
        assert isinstance(folders, list)
        self.asked.append(folders)
        if self.answer is not None:
            return self.answer
        data = [
            {"cwd": folder, "hooks": self.listed.get(folder, []), "warnings": [], "errors": []}
            for folder in folders
        ]
        return {"data": data}


def _listed(trust: str = "trusted") -> dict[str, object]:
    return {"key": KEY, "enabled": True, "trustStatus": trust, "eventName": "sessionStart"}


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> FakeServer:
    fake = FakeServer()
    monkeypatch.setattr(hook_state, "app_server", fake)
    return fake


def test_load_asks_codex_in_the_given_home(server: FakeServer) -> None:
    server.listed = {str(HOME): [_listed("untrusted")], str(PROJECT): [_listed()]}

    state = hook_state.load(HOME, [HOME, PROJECT])

    assert server.started == [(["codex", "app-server", "--stdio"], HOME, str(HOME))]
    assert state.hooks == {
        HOME: (ListedHook(KEY, True, "untrusted"),),
        PROJECT: (ListedHook(KEY, True, "trusted"),),
    }


def test_the_same_folder_is_asked_about_once(server: FakeServer) -> None:
    server.listed = {str(HOME): [_listed()]}

    state = hook_state.load(HOME, [HOME, Path(str(HOME))])

    assert server.asked == [[str(HOME)]]
    assert list(state.hooks) == [HOME]


def test_a_project_that_turns_hooks_off_is_named(server: FakeServer) -> None:
    server.listed = {str(HOME): [_listed()]}

    (problem,) = hook_state.problems(hook_state.load(HOME, [HOME, PROJECT]), [KEY])

    assert "/scratch/project" in problem


@pytest.mark.parametrize(
    ("answer", "named"),
    [
        ({}, "data"),
        ({"data": [{"hooks": []}]}, "cwd"),
        ({"data": [{"cwd": str(HOME)}]}, "hooks"),
        ({"data": [{"cwd": str(HOME), "hooks": [{"enabled": True, "trustStatus": "x"}]}]}, "key"),
        ({"data": [{"cwd": str(HOME), "hooks": [{"key": KEY, "trustStatus": "x"}]}]}, "enabled"),
        ({"data": [{"cwd": str(HOME), "hooks": [{"key": KEY, "enabled": True}]}]}, "trustStatus"),
        ({"data": []}, str(HOME)),
    ],
)
def test_an_answer_with_a_missing_field_is_an_error_that_names_it(
    server: FakeServer, answer: dict[str, object], named: str
) -> None:
    server.answer = answer

    with pytest.raises(CovenError, match=f"hooks/list.*{named}"):
        hook_state.load(HOME, [HOME])


def test_an_app_server_that_fails_is_not_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    @contextmanager
    def broken(
        argv: Sequence[str], *, cwd: Path, env: Mapping[str, str], timeout: float = 30
    ) -> Iterator[FakeServer]:
        raise AppServerError("codex app-server answered initialize with error -1 (exit status 3)")
        yield FakeServer()

    monkeypatch.setattr(hook_state, "app_server", broken)

    with pytest.raises(AppServerError, match="exit status 3"):
        hook_state.load(HOME, [HOME])
