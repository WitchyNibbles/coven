"""Which of coven's hooks Codex will run. The app-server is a fake: no Codex runs here."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from coven.codex import hook_state, managed
from coven.codex.app_server import AppServerError
from coven.codex.hook_state import HookState, ListedHook
from coven.errors import CovenError

REPO = Path(__file__).resolve().parents[2]
KEY = "coven@coven-native:hooks/hooks.json:session_start:0:0"
HOME = Path("/scratch/codex")
PROJECT = Path("/scratch/project")


def _state(*hooks: ListedHook, folder: Path = HOME) -> HookState:
    return HookState({folder: hooks}, requirements=None, rewriters={}, variables={})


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
    modified = (_hook(trust="modified"),)
    state = HookState(
        {HOME: modified, PROJECT: modified}, requirements=None, rewriters={}, variables={}
    )

    assert len(hook_state.problems(state, [KEY])) == 1


def test_every_expected_hook_is_looked_for() -> None:
    other = "coven@coven-native:hooks/hooks.json:pre_tool_use:0:0"

    (problem,) = hook_state.problems(_state(_hook()), [KEY, other])

    assert problem.startswith("pre_tool_use: Codex does not list this hook")


def test_the_shipped_package_has_two_session_hooks_and_the_tool_gate() -> None:
    package = REPO / "codex/content/plugins/coven"
    memory = "coven@coven-native:hooks/hooks.json:session_start:0:1"
    gate = "coven@coven-native:hooks/hooks.json:pre_tool_use:0:0"

    assert set(hook_state.expected_keys(package)) == {KEY, memory, gate}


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
    """What Codex 0.179.0 answers: `hooks/list` with one entry per folder asked, echoed as sent,
    `configRequirements/read`, and `config/read` for one folder."""

    listed: dict[str, list[dict[str, object]]] = field(default_factory=dict)
    policies: dict[str, object] = field(default_factory=dict)  # a folder's shell_environment_policy
    requirements: dict[str, object] | None = None
    answers: dict[str, dict[str, object]] = field(
        default_factory=dict
    )  # in place of the right ones
    started: list[tuple[list[str], Path, str]] = field(default_factory=list)
    asked: list[object] = field(default_factory=list)

    @contextmanager
    def __call__(
        self, argv: Sequence[str], *, cwd: Path, env: Mapping[str, str], timeout: float = 30
    ) -> Iterator[FakeServer]:
        self.started.append((list(argv), cwd, env["CODEX_HOME"]))
        yield self

    def call(self, method: str, params: Mapping[str, object] | None = None) -> dict[str, object]:
        if method in self.answers:
            return self.answers[method]
        if method == "configRequirements/read":
            assert params is None
            return {"supportsIndependentSpeedModes": True, "requirements": self.requirements}
        assert params is not None
        if method == "config/read":
            return {"config": self.config(str(params["cwd"])), "origins": {}}
        assert method == "hooks/list"
        folders = params["cwds"]
        assert isinstance(folders, list)
        self.asked.append(folders)
        data = [
            {"cwd": folder, "hooks": self.listed.get(folder, []), "warnings": [], "errors": []}
            for folder in folders
        ]
        return {"data": data}

    def config(self, folder: str) -> dict[str, object]:
        unset = {"inherit": None, "set": None}
        return {"model": None, "shell_environment_policy": self.policies.get(folder, unset)}


def _listed(trust: str = "trusted") -> dict[str, object]:
    return {"key": KEY, "enabled": True, "trustStatus": trust, "eventName": "sessionStart"}


def _before_tool(
    key: str, trust: str = "trusted", *, enabled: bool = True, command: str = "/usr/bin/true"
) -> dict[str, object]:
    return {"key": key, "enabled": enabled, "trustStatus": trust, "eventName": "preToolUse"} | {
        "command": command
    }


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
    server.answers = {"hooks/list": answer}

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


def test_load_gives_what_codex_reads_of_the_requirements(server: FakeServer) -> None:
    assert hook_state.load(HOME, [HOME]).requirements is None

    server.requirements = {"featureRequirements": {"hooks": True}}

    assert hook_state.load(HOME, [HOME]).requirements == server.requirements


GATE_KEY = "coven@coven-native:hooks/hooks.json:pre_tool_use:0:0"
MANAGED_KEY = "/etc/codex/coven:pre_tool_use:{}:0"


def test_the_other_hooks_that_can_rewrite_a_call_are_named_per_folder(server: FakeServer) -> None:
    mine = "/scratch/codex/hooks.json:pre_tool_use:0:0"
    server.listed = {
        str(HOME): [
            _listed(),
            _before_tool(GATE_KEY),
            _before_tool(MANAGED_KEY.format(0), "managed", command=managed.COMMAND),
            _before_tool(mine),
        ],
        # The key of a managed hook holds the folder of the file, also when it is not coven's.
        str(PROJECT): [_before_tool(MANAGED_KEY.format(1), "managed")],
    }

    state = hook_state.load(HOME, [HOME, PROJECT])

    assert state.rewriters == {HOME: (mine,), PROJECT: (MANAGED_KEY.format(1),)}


@pytest.mark.parametrize(
    "hook",
    [
        _before_tool("mine:pre_tool_use:0:0", "untrusted"),
        _before_tool("mine:pre_tool_use:0:0", "modified"),
        _before_tool("mine:pre_tool_use:0:0", enabled=False),
        _before_tool("mine:post_tool_use:0:0") | {"eventName": "postToolUse"},
    ],
    ids=["untrusted", "modified", "off", "another event"],
)
def test_a_hook_that_does_not_run_before_a_call_rewrites_none(
    server: FakeServer, hook: dict[str, object]
) -> None:
    server.listed = {str(HOME): [hook]}

    assert hook_state.load(HOME, [HOME]).rewriters == {HOME: ()}


def test_a_hook_of_a_user_with_the_managed_command_is_not_coven_s(server: FakeServer) -> None:
    """It is trusted by its command line alone, and could be another file by then."""
    server.listed = {str(HOME): [_before_tool("mine:pre_tool_use:0:0", command=managed.COMMAND)]}

    assert hook_state.load(HOME, [HOME]).rewriters == {HOME: ("mine:pre_tool_use:0:0",)}


def test_only_the_names_of_a_folder_s_own_variables_are_kept(server: FakeServer) -> None:
    server.policies = {
        str(HOME): {"inherit": "core", "set": None},
        str(PROJECT): {"set": {"PATH": "/secret-1", "HOME": "/secret-2"}},
    }

    state = hook_state.load(HOME, [HOME, PROJECT])

    assert state.variables == {HOME: (), PROJECT: ("HOME", "PATH")}
    assert "secret" not in repr(state)


@pytest.mark.parametrize(
    ("method", "answer", "named"),
    [
        ("configRequirements/read", {}, "requirements"),
        ("configRequirements/read", {"requirements": []}, "requirements"),
        ("config/read", {}, "config"),
        ("config/read", {"config": {}}, "shell_environment_policy"),
        ("config/read", {"config": {"shell_environment_policy": "x"}}, "shell_environment_policy"),
        ("config/read", {"config": {"shell_environment_policy": {}}}, "set"),
        ("config/read", {"config": {"shell_environment_policy": {"set": ["hush"]}}}, "set"),
        (
            "hooks/list",
            {"data": [{"cwd": str(HOME), "hooks": [_listed() | {"eventName": 1}]}]},
            "e",
        ),
    ],
)
def test_an_answer_that_cannot_be_read_is_an_error_without_its_values(
    server: FakeServer, method: str, answer: dict[str, object], named: str
) -> None:
    server.answers = {method: answer}

    with pytest.raises(CovenError, match=f"{method} gave no usable `{named}") as raised:
        hook_state.load(HOME, [HOME])

    assert "hush" not in str(raised.value)
