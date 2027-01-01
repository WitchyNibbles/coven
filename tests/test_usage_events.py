"""bench/usage_events.py: one event per tool call of the local transcripts, for `coven improve`.

Every transcript is made up, for an invented shop, and built under `tmp_path`. The commands in it are
text: nothing here runs them."""

import errno
import io
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

import pytest
from isolation import require_scratch_home
from support import REPO, best_time, load_module
from transcript_lines import assistant, line, prompt, tool_result, tool_use, write_lines

from coven import cli
from coven.improve.events import CAUSES, OPS, Event, parse

BENCH = REPO / "bench"
SCRIPT = BENCH / "usage_events.py"
HOOKS = REPO / "hooks"
PLUGIN = "/opt/plugins/cache/coven/coven/0.5.1/hooks"
# What fail-closed.sh, which starts every hook, prints by itself: taken from its source, in order.
FAIL_CLOSED_SAYS = [
    text.replace("$name", "prod-guard").replace("$code", "1")
    for text in re.findall(
        r'"(coven[ :][^"]*)"', (HOOKS / "fail-closed.sh").read_text(encoding="utf-8")
    )
]
(CRASHED,) = (text for text in FAIL_CLOSED_SAYS if "(exit 1)" in text)
TURNED_DOWN = (
    "The user doesn't want to proceed with this tool use. The tool use was rejected (eg. if it was"
    " a file edit, the new_string was NOT written to the file)."
)
NOT_FOUND = "usage_events: projects folder not found, so no transcript was read\n"
CHILD_TIMEOUT = 60.0

type Says = Callable[[str], str]


@pytest.fixture(scope="module")
def exporter() -> Iterator[ModuleType]:
    """The module, loaded as `python3 bench/usage_events.py` runs it: its folder is on sys.path."""
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(BENCH))
        yield load_module(SCRIPT, "coven_test_usage_events", register=True)


def at(minute: int, second: int = 0) -> str:
    return f"2026-12-19T10:{minute:02d}:{second:02d}.000Z"


def exported(exporter: ModuleType, projects: Path) -> list[Event]:
    """The events as `coven improve import` reads them: each is valid and has no unknown field."""
    found = [parse(json.dumps(event)) for event in exporter.events(projects)]
    assert [each.dropped_fields for each in found] == [0] * len(found)
    return [each.event for each in found]


def events_of(exporter: ModuleType, tmp_path: Path, *lines: object) -> list[Event]:
    write_lines(tmp_path / "-shop" / "main.jsonl", *lines)
    return exported(exporter, tmp_path)


def event_of(exporter: ModuleType, tmp_path: Path, *lines: object) -> Event:
    (event,) = events_of(exporter, tmp_path, *lines)
    return event


def bash(command: str, call_id: str = "t1", **more: object) -> dict[str, object]:
    return tool_use(call_id, "Bash", command=command, **more)


def ran(moment: str, message_id: str, *calls: dict[str, object]) -> list[dict[str, object]]:
    """A message with calls, and the plain result of each."""
    results = [tool_result(moment, str(call["id"])) for call in calls]
    return [assistant(moment, message_id, *calls), *results]


def hook_error(message: str, script: str = f"{PLUGIN}/prod_guard_gate.py") -> str:
    """A refusal as Claude Code writes it into the result of the call."""
    return f'PreToolUse:Bash hook error: [sh "{PLUGIN}/fail-closed.sh" "{script}"]: {message}'


def refused(exporter: ModuleType, tmp_path: Path, text: str) -> Event:
    return event_of(
        exporter,
        tmp_path,
        assistant(at(0), "m1", bash("ls")),
        tool_result(at(0, 1), "t1", is_error=True, content=text),
    )


# --- one event per call ---------------------------------------------------------------------------


def test_each_call_of_a_message_is_an_event_with_its_own_result_and_time(
    exporter: ModuleType, tmp_path: Path
) -> None:
    found = events_of(
        exporter,
        tmp_path,
        assistant(at(0), "m1", bash("git log", "t1"), bash("git diff", "t2")),
        tool_result(at(0, 5), "t2", is_error=True, content="Exit code 1"),
        tool_result(at(0, 2), "t1"),
    )

    assert [(e.kind, e.op, e.result, e.duration_ms) for e in found] == [
        ("script", "git", "ok", 2_000),
        ("script", "git", "fail", 5_000),
    ]
    assert len({e.id for e in found}) == 2
    assert {e.at for e in found} == {datetime(2026, 12, 19, 10, tzinfo=UTC)}
    assert {(e.engine, e.revision, e.cause) for e in found} == {("claude", None, None)}


def test_the_id_is_of_the_message_and_the_call(exporter: ModuleType, tmp_path: Path) -> None:
    found = events_of(
        exporter,
        tmp_path,
        *ran(at(0), "m1", bash("ls", "t1")),
        *ran(at(1), "m1", bash("ls", "t2")),
        *ran(at(1), "m1", bash("ls", "t2")),  # the same line again is the same call
        *ran(at(2), "m1t", bash("ls", "3")),
        *ran(at(3), "m1", bash("ls", "t3")),
    )

    assert len(found) == len({e.id for e in found}) == 4
    assert [e.id for e in exported(exporter, tmp_path)] == [e.id for e in found]


def test_a_line_repeated_after_the_result_takes_nothing_back(
    exporter: ModuleType, tmp_path: Path
) -> None:
    call = assistant(at(0), "m1", bash("git log"))

    assert event_of(exporter, tmp_path, call, tool_result(at(1), "t1"), call).result == "ok"


def test_the_first_of_two_results_of_a_call_counts(exporter: ModuleType, tmp_path: Path) -> None:
    event = event_of(
        exporter,
        tmp_path,
        assistant(at(0), "m1", bash("git log")),
        tool_result(at(1), "t1"),
        tool_result(at(2), "t1", is_error=True, content="Exit code 1"),
    )

    assert (event.result, event.duration_ms) == ("ok", 60_000)


def test_a_result_that_comes_after_other_messages_belongs_to_its_call(
    exporter: ModuleType, tmp_path: Path
) -> None:
    event = event_of(
        exporter,
        tmp_path,
        assistant(at(0), "m1", bash("git log")),
        assistant(at(1), "m2"),
        prompt(at(2)),
        tool_result(at(3), "t1"),
    )

    assert (event.result, event.duration_ms) == ("ok", 180_000)


@pytest.mark.parametrize("tool", ["Read", "Edit", "Agent", "mcp__orders__list", "SendMessage"])
def test_another_tool_gives_no_event(exporter: ModuleType, tmp_path: Path, tool: str) -> None:
    call = tool_use("t1", tool, message="DONE shop/1: see the QUESTION of today", file_path="a")

    assert (
        events_of(exporter, tmp_path, assistant(at(0), "m1", call), tool_result(at(1), "t1")) == []
    )


def test_task_and_label_are_never_guessed(exporter: ModuleType, tmp_path: Path) -> None:
    write_lines(
        tmp_path / "-shop" / "main.jsonl",
        *ran(at(0), "m1", bash("pytest -q"), tool_use("t2", "AskUserQuestion")),
    )

    assert [(e["task"], e["label"]) for e in exporter.events(tmp_path)] == [(None, None)] * 2


# --- what stays unknown ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "after",
    [
        pytest.param([], id="still running"),
        pytest.param([prompt(at(1), "[Request interrupted by user for tool use]")], id="cut"),
    ],
)
@pytest.mark.parametrize(
    "call",
    [
        pytest.param(bash("git log"), id="script"),
        pytest.param(bash("sleep 9", run_in_background=True), id="in the background"),
        pytest.param(tool_use("t1", "AskUserQuestion"), id="to the person"),
        pytest.param(tool_use("t1", "SendMessage", message="QUESTION a/1: b?"), id="to the gm"),
    ],
)
def test_a_call_without_a_result_gives_no_event(
    exporter: ModuleType, tmp_path: Path, call: dict[str, object], after: list[object]
) -> None:
    assert events_of(exporter, tmp_path, assistant(at(0), "m1", call), *after) == []


@pytest.mark.parametrize(
    ("more", "after"),
    [
        pytest.param(
            {"run_in_background": True}, [tool_result(at(1), "t1", content="started")], id="asked"
        ),
        pytest.param(
            {},
            [{**tool_result(at(1), "t1"), "toolUseResult": {"backgroundTaskId": "b1"}}],
            id="moved",
        ),
        pytest.param(
            {}, [tool_result(at(1), "t1", is_error=True, content=TURNED_DOWN)], id="turned down"
        ),
        pytest.param(
            {},
            [
                tool_result(
                    at(1),
                    "t1",
                    is_error=True,
                    content=[
                        {"type": "text", "text": "[Request interrupted by user for tool use]"}
                    ],
                )
            ],
            id="interrupted",
        ),
    ],
)
def test_a_result_that_does_not_tell_is_unknown_and_has_no_time(
    exporter: ModuleType, tmp_path: Path, more: dict[str, object], after: list[object]
) -> None:
    event = event_of(exporter, tmp_path, assistant(at(0), "m1", bash("git log", **more)), *after)

    assert (event.kind, event.op, event.result) == ("script", "git", "unknown")
    assert event.duration_ms is None


@pytest.mark.parametrize(
    "ended",
    [
        pytest.param("2026-12-19T09:59:59.000Z", id="before it began"),
        pytest.param("2027-01-19T10:00:00.000Z", id="31 days"),
        pytest.param("no time", id="no time"),
    ],
)
def test_a_time_that_cannot_be_right_is_unknown(
    exporter: ModuleType, tmp_path: Path, ended: str
) -> None:
    event = event_of(
        exporter, tmp_path, assistant(at(0), "m1", bash("git log")), tool_result(ended, "t1")
    )

    assert (event.result, event.duration_ms) == ("ok", None)


def test_a_call_without_a_time_is_an_event_without_one(
    exporter: ModuleType, tmp_path: Path
) -> None:
    event = event_of(
        exporter, tmp_path, assistant("", "m1", bash("git log")), tool_result(at(1), "t1")
    )

    assert (event.at, event.result, event.duration_ms) == (None, "ok", None)


def test_a_line_that_cannot_be_used_is_passed_over(exporter: ModuleType, tmp_path: Path) -> None:
    path = write_lines(
        tmp_path / "-shop" / "main.jsonl",
        [1],
        line("assistant", at(0), message="text"),
        line("assistant", at(0), message={"content": [bash("ls")]}),  # no message id
        assistant(at(0), "m0", {"type": "tool_use", "id": 7, "name": "Bash"}),
        assistant(at(0), "m0", {"type": "tool_use", "id": "t0", "name": None}),
        tool_result(at(0), "another"),
        tool_result(at(0), "t0"),
        *ran(at(0), "m1", bash("git log"), tool_use("t2", "Bash", command=["ls"])),
    )
    with path.open("ab") as file:
        file.write(b'\xff\xfe\n{"type": "assistant", "mess')

    assert [(e.kind, e.op) for e in exported(exporter, tmp_path)] == [
        ("script", "git"),
        ("script", "other"),
    ]


# --- refusals -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "op", "revision"),
    [
        pytest.param(
            hook_error("coven prod-guard: the check took too long"),
            "prod_guard",
            "0.5.1",
            id="prod",
        ),
        pytest.param(
            hook_error(CRASHED),
            "prod_guard",
            "0.5.1",
            id="crash",
        ),
        pytest.param(
            hook_error(CRASHED).replace(PLUGIN, "${CLAUDE_PLUGIN_ROOT}/hooks"),
            "prod_guard",
            None,
            id="path not expanded",
        ),
        pytest.param(
            "coven pm-permissions: a PM may not run this.", "pm_permissions", None, id="no path"
        ),
        pytest.param(
            hook_error(
                "coven deny-secrets: access to 'x' is blocked (secrets)",
                f"{PLUGIN}/deny_secrets.py",
            ),
            "deny_secrets",
            "0.5.1",
            id="secrets",
        ),
        pytest.param(
            hook_error("coven prod-guard: x").replace("0.5.1", "0.6.0-rc1"),
            "prod_guard",
            None,
            id="odd version",
        ),
        pytest.param(
            'PreToolUse:Bash hook error: [sh "/opt/lint/2.0.0/hooks/lint.sh"]: internal error',
            "other_hook",
            None,
            id="another plugin",
        ),
    ],
)
def test_a_refusal_names_the_hook_and_its_version(
    exporter: ModuleType, tmp_path: Path, text: str, op: str, revision: str | None
) -> None:
    event = refused(exporter, tmp_path, text)

    assert (event.kind, event.op, event.revision) == ("guard", op, revision)
    assert (event.result, event.duration_ms) == ("refuse", 1_000)
    assert event.cause == "other" if op == "other_hook" else event.cause is not None


@pytest.mark.parametrize(
    "call",
    [
        pytest.param(tool_use("t1", "Read", file_path="a"), id="a tool that gives no event"),
        pytest.param(bash("python3 .coven/check.py fast"), id="a check"),
        pytest.param(bash("sleep 5", run_in_background=True), id="in the background"),
        pytest.param(tool_use("t1", "SendMessage", message="QUESTION shop/1: a?"), id="a question"),
    ],
)
def test_a_refusal_goes_before_what_the_call_would_have_been(
    exporter: ModuleType, tmp_path: Path, call: dict[str, object]
) -> None:
    event = event_of(
        exporter,
        tmp_path,
        assistant(at(0), "m1", call),
        tool_result(at(1), "t1", is_error=True, content=hook_error("coven prod-guard: no")),
    )

    assert (event.kind, event.op, event.result) == ("guard", "prod_guard", "refuse")


def test_words_of_a_refusal_in_a_result_that_did_not_fail_are_no_refusal(
    exporter: ModuleType, tmp_path: Path
) -> None:
    event = event_of(
        exporter,
        tmp_path,
        assistant(at(0), "m1", bash("cat notes")),
        tool_result(at(1), "t1", content=hook_error("coven prod-guard: no")),
    )

    assert (event.kind, event.result) == ("script", "ok")


# What the hooks print, taken from the hooks: a reworded message fails here.

GUARDED = {
    "targets": [
        {"system": "orders-db", "kind": "production", "match": ["orders-cli\\s+drop"]},
        {"system": "mail-send", "kind": "gated", "match": ["mail-cli\\s+send"]},
    ]
}
NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def prod_guard() -> ModuleType:
    return load_module(HOOKS / "prod_guard.py", "coven_test_events_prod_guard")


@pytest.fixture(scope="module")
def pm_permissions() -> ModuleType:
    return load_module(HOOKS / "pm_permissions.py", "coven_test_events_pm_permissions")


@pytest.fixture(scope="module")
def deny_secrets() -> ModuleType:
    return load_module(HOOKS / "deny_secrets.py", "coven_test_events_deny_secrets")


@pytest.fixture
def memory(tmp_path: Path) -> Path:
    """A committed memory store whose guard knows the two invented systems."""
    require_scratch_home()
    store = tmp_path / "memory"
    (store / "systems").mkdir(parents=True)
    (store / "systems" / "guard.json").write_text(json.dumps(GUARDED), encoding="utf-8")
    git(store, "init", "-q")
    git(store, "add", "-A")
    git(store, "commit", "-q", "-m", "test")
    return store


def git(store: Path, *arguments: str) -> None:
    subprocess.run(
        ["git", "-C", str(store), *arguments],
        check=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=CHILD_TIMEOUT,
    )


def payload(command: str) -> dict[str, object]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": "/tmp"}


@pytest.fixture
def guard_says(prod_guard: ModuleType, memory: Path) -> Says:
    """The refusal a project manager's session gets for a command."""

    def says(command: str) -> str:
        message = prod_guard.explain(payload(command), memory, "pm", NOW).message
        assert isinstance(message, str)
        return message

    return says


@pytest.fixture
def secrets_hook_says(
    deny_secrets: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Says:
    """What the secrets hook prints when it blocks the payload given as text."""
    require_scratch_home()

    def says(given: str) -> str:
        monkeypatch.setattr(sys, "stdin", io.StringIO(given))
        assert deny_secrets.main() == 2
        return capsys.readouterr().err

    return says


@pytest.mark.parametrize(
    ("command", "cause"),
    [
        pytest.param("orders-cli drop", "production", id="production"),
        pytest.param("mail-cli send", "approval", id="gated"),
        pytest.param("mail-cli send; orders-cli drop", "production", id="both"),
        pytest.param("echo x > ~/.config/coven/config.json", "protected_place", id="config"),
        pytest.param("coven memory sync", "protected_place", id="coven command"),
        pytest.param("claude --bg hello", "session_start", id="session"),
        pytest.param("export COVEN_SESSION_ROLE=gm", "session_start", id="role"),
        pytest.param("psql -h $ORDERS_HOST", "unreadable", id="host"),
    ],
)
def test_the_cause_of_a_real_refusal_of_the_production_guard(
    exporter: ModuleType, guard_says: Says, tmp_path: Path, command: str, cause: str
) -> None:
    event = refused(exporter, tmp_path / "projects", hook_error(guard_says(command)))

    assert (event.op, event.cause) == ("prod_guard", cause)


@pytest.mark.parametrize("what", ["store", "guard file", "no guard file", "config", "time"])
def test_a_production_guard_that_could_not_decide_is_unreadable(
    exporter: ModuleType, prod_guard: ModuleType, memory: Path, tmp_path: Path, what: str
) -> None:
    call = payload("ls")
    match what:
        case "store":
            message = prod_guard.explain(call, tmp_path / "missing", "pm", NOW).message
        case "guard file" | "no guard file":
            file = memory / "systems" / "guard.json"
            (memory / "notes").write_text("x", encoding="utf-8")
            git(memory, "add", "-A")
            if what == "guard file":
                file.write_text("{", encoding="utf-8")
            else:
                file.unlink()
            git(memory, "commit", "-q", "--amend", "-a", "-m", "broken")
            message = prod_guard.explain(call, memory, "pm", NOW).message
        case "config":
            error = prod_guard.ConfigError("not JSON")
            message = prod_guard.explain_without_config(call, error, "pm").message
        case _:
            message = prod_guard.TOO_SLOW

    assert message is not None
    assert refused(exporter, tmp_path / "projects", hook_error(message)).cause == "unreadable"


@pytest.mark.parametrize(
    "command",
    ["git push --force", "git push origin main", "git merge feature", "ls && git push", "gh run x"],
)
def test_the_cause_of_a_real_refusal_of_the_permission_hook(
    exporter: ModuleType, pm_permissions: ModuleType, tmp_path: Path, command: str
) -> None:
    message = pm_permissions.decide(pm_permissions.Call("Bash", command, str(tmp_path)))

    event = refused(exporter, tmp_path / "projects", message)
    assert (event.op, event.cause) == ("pm_permissions", "push_or_merge")


def test_a_permission_hook_that_could_not_decide_is_unreadable(
    exporter: ModuleType, pm_permissions: ModuleType, tmp_path: Path
) -> None:
    message = pm_permissions.UNCHECKED.format(why=pm_permissions.TOO_SLOW)

    event = refused(exporter, tmp_path, message)
    assert (event.op, event.cause) == ("pm_permissions", "unreadable")


@pytest.mark.parametrize(
    ("given", "cause"),
    [
        pytest.param(json.dumps(payload("cat .env")), "secret", id="secret"),
        pytest.param(
            json.dumps({"tool_name": "Write", "tool_input": {"content": ""}, "cwd": "/tmp"}),
            "unreadable",
            id="no path",
        ),
        pytest.param("{", "unreadable", id="bad input"),
    ],
)
def test_the_cause_of_a_real_refusal_of_the_secrets_hook(
    exporter: ModuleType, secrets_hook_says: Says, tmp_path: Path, given: str, cause: str
) -> None:
    text = hook_error(secrets_hook_says(given), f"{PLUGIN}/deny_secrets.py")

    event = refused(exporter, tmp_path, text)
    assert (event.op, event.cause) == ("deny_secrets", cause)


@pytest.mark.parametrize(
    "ending", ["", ". This is about the action: do not reword or reroute it; send it to the GM."]
)
def test_a_sentence_at_the_end_of_a_refusal_changes_no_cause(
    exporter: ModuleType, tmp_path: Path, ending: str
) -> None:
    text = "coven deny-secrets: access to '.env' is blocked (secrets)" + ending

    assert refused(exporter, tmp_path, text).cause == "secret"


def test_the_cause_of_each_refusal_of_the_script_that_starts_the_hooks(
    exporter: ModuleType, tmp_path: Path
) -> None:
    """A new text in the script fails here until it has its cause."""
    causes = [refused(exporter, tmp_path, hook_error(text)).cause for text in FAIL_CLOSED_SAYS]

    assert list(zip(FAIL_CLOSED_SAYS, causes, strict=True)) == [
        ("coven deny-secrets: could not check this call (sed failed); blocking", "unreadable"),
        ("coven deny-secrets: access to 'prod-guard' is blocked (secrets)", "secret"),
        ("coven deny-secrets: could not check this call (grep failed); blocking", "unreadable"),
        (
            "coven prod-guard: this python3 is too old to run the production guard; Bash and MCP"
            " tools are blocked until Python 3.12+ is installed",
            "unreadable",
        ),
        (
            "coven prod-guard: this python3 is too old to check this call; blocking until"
            " Python 3.12+ is installed",
            "unreadable",
        ),
        ("coven: fail-closed.sh: no hook command", "other"),
        ("coven: prod-guard failed (exit 1); blocking", "unreadable"),
    ]


def test_a_refusal_in_words_that_are_not_known_has_another_cause(
    exporter: ModuleType, tmp_path: Path
) -> None:
    assert refused(exporter, tmp_path, "coven prod-guard: new words").cause == "other"


# --- shell commands -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "op"),
    [
        ("python3 .coven/check.py fast tests/test_a.py", "owner_fast"),
        (
            "cd /srv/shop && timeout 99 python3 .coven/check.py full --base x | tail -5",
            "owner_full",
        ),
        ("python3 standard/check.py parts", "tests"),
        ("uv run pytest -q tests", "tests"),
        ("npm test", "tests"),
    ],
)
def test_a_command_that_runs_the_check_or_the_tests_is_a_check(
    exporter: ModuleType, tmp_path: Path, command: str, op: str
) -> None:
    event = event_of(exporter, tmp_path, *ran(at(0), "m1", bash(command)))

    assert (event.kind, event.op) == ("check", op)


COUNTS_JSON = "import json, os\nn = sum(json.loads(x)['n'] for x in open('orders'))"


@pytest.mark.parametrize(
    ("command", "op"),
    [
        (f"python3 - <<'PY'\n{COUNTS_JSON}\nPY", "aggregate"),
        (f'uv run python3 -I -c "{COUNTS_JSON}; os.walk(1)"', "aggregate"),
        ("python3 -c 'import json; print(json.load(open(1)))'", "other"),
        ("python3 count_orders.py orders.json", "other"),
        ("python3 - <<'PY'\nfor p in Path('.').rglob('*'): print(p)\nPY", "walk"),
        ("curl -s https://shop.example/orders | jq length", "network"),
        ("until curl -s localhost:80; do sleep 1; done", "network"),
        ("cd /srv/shop && ssh orders-host uptime", "network"),
        ("make build; sleep 30", "wait"),
        ("while true\ndo sleep 5\ndone", "wait"),
        ("tail -f build.log", "wait"),
        ("gh pr checks 7 --watch", "wait"),
        ("timeout 60 gh pr view 7", "github"),
        ("cd /srv/shop && git status", "git"),
        ("rg orders src | head -5", "search"),
        ("x=$(grep -c a b)", "search"),
        ("cat notes.txt | grep total", "read"),
        ("npm run build 2>&1 | tail -20", "other"),
        ("git-lfs-helper", "other"),
        ("", "other"),
    ],
)
def test_another_command_is_a_script_named_by_its_first_mark(
    exporter: ModuleType, tmp_path: Path, command: str, op: str
) -> None:
    event = event_of(exporter, tmp_path, *ran(at(0), "m1", bash(command)))

    assert (event.kind, event.op) == ("script", op)


def test_the_marks_are_in_the_order_of_the_ops(exporter: ModuleType) -> None:
    assert (*(op for op, _marks in exporter.SCRIPT_MARKS), "other") == OPS["script"]


def test_every_cause_of_the_form_has_its_words(exporter: ModuleType) -> None:
    assert {*(cause for cause, _words in exporter.CAUSE_WORDS), "other"} == set(CAUSES)


# Each text begins a pattern again and again, or lets it run on, and never ends it.
NEARLY = {
    "interpreter": ("python3 -a -b ", ""),
    "interpreter and words": ("python3 json sum( ", ""),
    "version": ("3", "python"),
    "blanks after an interpreter": (" ", "python3"),
    "blanks after a flag": (" ", "python3 -a"),
    "long flag": ("a", "python3 -"),
    "line ends": ("\n", ""),
    "blank lines": ("\n  ", ""),
    "blanks": (" ", ";"),
    "shell words": ("do ", ";"),
    "starts": ("; do if ", ""),
    "timeouts": ("; timeout ", ""),
    "long timeout": ("1", "timeout "),
    "tails": ("; tail -a", ""),
    "long tail": ("a", "tail -"),
    "brackets": ("(", ""),
    "watch": ("--watc ", ""),
    "one word": ("a", ""),
    "slashes": ("/", ""),
    "checks": ("standard/check.py ", ""),
    "blanks after a check": (" ", "standard/check.py"),
}


@pytest.mark.parametrize("name", NEARLY)
def test_a_check_just_below_the_longest_text_that_is_read_takes_no_longer(
    exporter: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """Only a text below that length can be a check. `what_it_does` is left out: some of its own
    patterns take time with the square of the text, which is why it has a longest one."""
    monkeypatch.setattr(exporter, "what_it_does", lambda _text: exporter.Does.CHECK)
    again, before = NEARLY[name]

    def seconds(length: int) -> float:
        folder = tmp_path / str(length)
        text = before + again * ((length - len(before)) // len(again))
        write_lines(folder / "-shop" / "main.jsonl", *ran(at(0), "m1", bash(text)))
        return best_time(lambda: list(exporter.events(folder)))

    small, large = seconds(990), seconds(9_900)

    assert large < 30 * small + 0.02


@pytest.mark.parametrize("name", NEARLY)
def test_a_long_command_takes_time_that_grows_with_its_length(
    exporter: ModuleType, tmp_path: Path, name: str
) -> None:
    again, before = NEARLY[name]

    def seconds(length: int) -> float:
        folder = tmp_path / str(length)
        text = before + again * (length // len(again))
        write_lines(folder / "-shop" / "main.jsonl", *ran(at(0), "m1", bash(text)))
        return best_time(lambda: list(exporter.events(folder)))

    small, large = seconds(100_000), seconds(1_000_000)

    assert large < 30 * small + 0.05  # ten times as long: 100 times for the square


@pytest.mark.parametrize(
    "again",
    ["' is production and ", "/1.1.1.1", "coven ", "session cannot ", "a" * 50, " "],
    ids=["targets", "versions", "names", "verbs", "letters", "blanks"],
)
def test_a_long_refusal_takes_time_that_grows_with_its_length(
    exporter: ModuleType, tmp_path: Path, again: str
) -> None:
    def seconds(length: int) -> float:
        text = hook_error("coven prod-guard: " + again * (length // len(again)))
        folder = tmp_path / str(length)
        write_lines(
            folder / "-shop" / "main.jsonl",
            assistant(at(0), "m1", bash("ls")),
            tool_result(at(1), "t1", is_error=True, content=text),
        )
        return best_time(lambda: list(exporter.events(folder)))

    small, large = seconds(100_000), seconds(1_000_000)

    assert large < 30 * small + 0.05


# --- questions ------------------------------------------------------------------------------------


def test_a_question_to_the_person_has_the_time_of_its_answer(
    exporter: ModuleType, tmp_path: Path
) -> None:
    event = event_of(
        exporter,
        tmp_path,
        assistant(at(0), "m1", tool_use("t1", "AskUserQuestion", questions=[])),
        tool_result(at(2), "t1", answers={"Which shop?": "the old one"}),
    )

    assert (event.kind, event.op, event.result) == ("question", "user", "answered")
    assert event.duration_ms == 120_000


@pytest.mark.parametrize(
    "after",
    [
        pytest.param([tool_result(at(1), "t1", answers={})], id="no answer"),
        pytest.param(
            [tool_result(at(1), "t1", is_error=True, content=TURNED_DOWN)], id="turned down"
        ),
    ],
)
def test_a_question_without_an_answer_is_unknown(
    exporter: ModuleType, tmp_path: Path, after: Sequence[object]
) -> None:
    call = tool_use("t1", "AskUserQuestion", questions=[])
    event = event_of(exporter, tmp_path, assistant(at(0), "m1", call), *after)

    assert (event.op, event.result, event.duration_ms) == ("user", "unknown", None)


def test_a_question_to_the_manager_is_only_sent(exporter: ModuleType, tmp_path: Path) -> None:
    call = tool_use("t1", "SendMessage", to="gm", message="QUESTION shop/1: which order?")
    event = event_of(exporter, tmp_path, assistant(at(0), "m1", call), tool_result(at(1), "t1"))

    assert (event.kind, event.op) == ("question", "gm")
    assert (event.result, event.duration_ms) == ("unknown", None)


# --- projects and sessions ------------------------------------------------------------------------


def test_a_subagent_belongs_to_the_session_that_started_it(
    exporter: ModuleType, tmp_path: Path
) -> None:
    folder = tmp_path / "-shop"
    write_lines(folder / "s1.jsonl", *ran(at(0), "m1", bash("ls")))
    write_lines(folder / "s1" / "subagents" / "agent-7.jsonl", *ran(at(1), "m2", bash("ls")))
    write_lines(
        folder / "s1" / "subagents" / "more" / "agent-8.jsonl",
        *ran(at(2), "m3", bash("ls")),
    )
    write_lines(folder / "s2.jsonl", *ran(at(3), "m4", bash("ls")))

    first, second, third, other = exported(exporter, tmp_path)

    assert first.session == second.session == third.session != other.session
    assert len({e.project for e in (first, second, third, other)}) == 1


@pytest.mark.parametrize("folder", ["-srv-shop--claude-worktrees-fix-a", "-srv-shop--worktrees-b"])
def test_a_worktree_counts_as_its_project(
    exporter: ModuleType, tmp_path: Path, folder: str
) -> None:
    write_lines(tmp_path / "-srv-shop" / "s1.jsonl", *ran(at(0), "m1", bash("ls")))
    write_lines(tmp_path / folder / "s2.jsonl", *ran(at(1), "m2", bash("ls")))
    write_lines(tmp_path / "-srv-shop-worktrees" / "s3.jsonl", *ran(at(2), "m3", bash("ls")))

    shop, worktree, other = exported(exporter, tmp_path)

    assert shop.project == worktree.project != other.project


def test_a_resumed_copy_keeps_the_id_and_comes_after_the_first(
    exporter: ModuleType, tmp_path: Path
) -> None:
    folder = tmp_path / "-shop"
    history = ran(at(0), "m1", bash("git log"))
    # "a-resumed" sorts first by name but starts later.
    write_lines(folder / "a-resumed.jsonl", line("system", at(9)), *history)
    write_lines(folder / "b-original.jsonl", *history)
    write_lines(folder / "a-no-time.jsonl", *ran("", "m9", bash("ls")))

    original, copy, last = exported(exporter, tmp_path)

    assert original.id == copy.id != last.id
    assert original.session != copy.session
    assert last.at is None


# --- the command ----------------------------------------------------------------------------------


def test_the_printed_lines_hold_no_name_and_no_text(
    exporter: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_lines(
        tmp_path / "-srv-secretshop" / "session-abc.jsonl",
        assistant(at(0), "msg-abc", bash("git log secretorder", "call-abc")),
        tool_result(at(1), "call-abc", is_error=True, content=hook_error("coven: secretpath")),
    )

    assert exporter.main(["--projects", str(tmp_path)]) == 0
    out, err = capsys.readouterr()

    assert err == ""
    assert len(out.splitlines()) == 1
    for name in ("secret", "abc", "srv", "opt"):
        assert name not in json.dumps([v for k, v in json.loads(out).items() if k != "kind"])


def test_the_projects_folder_is_the_one_of_claude_code(
    exporter: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    write_lines(tmp_path / "projects" / "-shop" / "s.jsonl", *ran(at(0), "m1", bash("ls")))

    assert exporter.main([]) == 0
    assert len(capsys.readouterr().out.splitlines()) == 1


def test_a_missing_folder_is_an_error_that_does_not_name_it(
    exporter: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert exporter.main(["--projects", str(tmp_path / "private-name")]) == 2

    assert capsys.readouterr() == ("", NOT_FOUND)


def test_a_transcript_that_cannot_be_read_is_told_and_the_rest_is_read(
    exporter: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_lines(tmp_path / "-shop" / "s.jsonl", *ran(at(0), "m1", bash("ls")))
    (tmp_path / "-shop" / "private-name.jsonl").symlink_to(tmp_path / "private-gone")

    assert exporter.main(["--projects", str(tmp_path)]) == 0

    out, err = capsys.readouterr()
    assert len(out.splitlines()) == 1
    assert err == "usage_events: a transcript could not be read to its end\n"


@contextmanager
def locked(folder: Path) -> Iterator[None]:
    folder.chmod(0)
    try:
        yield
    finally:
        folder.chmod(0o700)


NOT_ROOT = pytest.mark.skipif(os.geteuid() == 0, reason="root may enter every folder")


@NOT_ROOT
def test_a_projects_folder_behind_a_locked_one_is_not_found(
    exporter: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    projects = tmp_path / "private-parent" / "projects"
    projects.mkdir(parents=True)

    with locked(projects.parent):
        code = exporter.main(["--projects", str(projects)])

    assert code == 2
    assert capsys.readouterr() == ("", NOT_FOUND)


def test_a_python_that_raises_for_a_locked_folder_gives_the_same_answer(
    exporter: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Before Python 3.14 `is_dir` raises there; later it says False.
    def is_dir(path: Path) -> bool:
        raise PermissionError(errno.EACCES, "Permission denied", str(path))

    monkeypatch.setattr(Path, "is_dir", is_dir)

    assert exporter.main(["--projects", str(tmp_path)]) == 2
    assert capsys.readouterr() == ("", NOT_FOUND)


@NOT_ROOT
def test_a_folder_that_cannot_be_read_is_told_and_the_rest_is_read(
    exporter: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_lines(tmp_path / "-shop" / "s.jsonl", *ran(at(0), "m1", bash("ls")))
    write_lines(tmp_path / "-private" / "s.jsonl", *ran(at(0), "m2", bash("ls")))

    with locked(tmp_path / "-private"):
        assert exporter.main(["--projects", str(tmp_path)]) == 0

    out, err = capsys.readouterr()
    assert len(out.splitlines()) == 1
    assert err == "usage_events: a folder could not be read\n"


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="only Linux has a full device")
def test_output_that_cannot_be_written_is_one_line(tmp_path: Path) -> None:
    write_lines(tmp_path / "-shop" / "s.jsonl", *ran(at(0), "m1", bash("ls")))

    with open("/dev/full", "wb") as full:
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--projects", str(tmp_path)],
            stdin=subprocess.DEVNULL,
            stdout=full,
            stderr=subprocess.PIPE,
            timeout=CHILD_TIMEOUT,
            check=False,
        )

    assert (done.returncode, done.stderr) == (1, b"usage_events: the events cannot be written\n")


def test_a_reader_that_stops_early_gets_no_traceback(tmp_path: Path) -> None:
    calls = [bash("ls", f"t{number}") for number in range(5_000)]  # far more than a pipe holds
    write_lines(tmp_path / "-shop" / "s.jsonl", *ran(at(0), "m1", *calls))

    with subprocess.Popen(
        [sys.executable, str(SCRIPT), "--projects", str(tmp_path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as child:
        try:
            assert child.stdout is not None
            assert child.stderr is not None
            parse(child.stdout.readline().decode())
            child.stdout.close()
            err = child.stderr.read()
            code = child.wait(CHILD_TIMEOUT)
        finally:
            child.kill()

    assert (code, err) == (1, b"")


@pytest.mark.parametrize(
    ("result", "kind"),
    [
        pytest.param(tool_result(at(1), "t1"), "script", id="plain result"),
        pytest.param(
            tool_result(at(1), "t1", is_error=True, content=hook_error("coven prod-guard: no")),
            "guard",
            id="refusal",
        ),
    ],
)
def test_an_import_while_a_call_runs_does_not_spoil_the_next_one(
    exporter: ModuleType,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    result: dict[str, object],
    kind: str,
) -> None:
    require_scratch_home()
    projects, lines = tmp_path / "projects", tmp_path / "events.jsonl"
    call = assistant(at(0), "m1", bash("git log"))

    for records in ([call], [call, result]):
        write_lines(projects / "-shop" / "s.jsonl", *records)
        assert exporter.main(["--projects", str(projects)]) == 0
        lines.write_text(capsys.readouterr().out, encoding="utf-8")
        assert cli.main(["improve", "import", "--dataset", "claude", str(lines)]) == 0
    capsys.readouterr()
    assert cli.main(["improve", "summary", "--json"]) == 0
    found = json.loads(capsys.readouterr().out)

    assert (found["unique_events"], found["conflicts"]) == (1, 0)
    assert bool(found["guard"]["by_cause"]) == (kind == "guard")
    assert bool(found["script"]) == (kind == "script")


def test_from_transcripts_to_the_summary(
    exporter: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    require_scratch_home()
    projects = tmp_path / "projects"
    history = [
        assistant(at(0), "m1", bash("git log", "t1"), bash("pytest", "t2"), bash("cat .env", "t3")),
        tool_result(at(1), "t1"),
        tool_result(
            at(1),
            "t3",
            is_error=True,
            content="coven deny-secrets: access to '.env' is blocked (secrets)",
        ),
    ]
    write_lines(projects / "-shop" / "first.jsonl", *history)
    # The resumed session copies the history, and there the tests have ended.
    write_lines(
        projects / "-shop--claude-worktrees-a" / "resumed.jsonl",
        line("system", at(5)),
        *history,
        tool_result(at(4), "t2"),
        assistant(at(6), "m2", tool_use("t4", "AskUserQuestion")),
        tool_result(at(7), "t4", answers={"a": "b"}),
    )
    assert exporter.main(["--projects", str(projects)]) == 0
    lines = tmp_path / "events.jsonl"
    lines.write_text(capsys.readouterr().out, encoding="utf-8")

    for new in (4, 0):
        assert cli.main(["improve", "import", "--dataset", "claude", str(lines)]) == 0
        assert capsys.readouterr() == (f"{new} new events from 6 lines\n", "")
    assert cli.main(["improve", "summary", "--json"]) == 0
    found = json.loads(capsys.readouterr().out)

    assert (found["unique_events"], found["conflicts"], found["invalid_rows"]) == (4, 0, 0)
    assert found["dropped_fields"] == 0
    assert found["user_questions"] == 1
    assert found["script"]["git"]["total_ms"] == 60_000
    assert found["check"]["tests"]["total_ms"] == 240_000
    assert len(found["projects"]) == 1
