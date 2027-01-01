"""bench/usage_time.py: which kind each second of a session goes to, the totals, the coverage and
the printed section. Every transcript is invented and built under `tmp_path`."""

import importlib
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import ModuleType

import pytest
from support import REPO
from transcript_lines import assistant, line, prompt, tool_result, tool_use, write_lines

DAY = date(2026, 12, 10)
START = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)
CHECK = "python3 .coven/check.py fast tests/test_orders.py"
HOOK_REFUSAL = "PreToolUse:Bash hook error: [sh guard.sh]: coven prod-guard: not allowed"

Lines = Sequence[dict[str, object]]


@pytest.fixture(scope="module")
def usage_time() -> Iterator[ModuleType]:
    """The module, imported as `usage_report.py` imports it: its folder is on sys.path."""
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(REPO / "bench"))
        yield importlib.import_module("usage_time")


def at(second: float) -> str:
    return (START + timedelta(seconds=second)).isoformat()


def role(name: str, second: float = 0) -> dict[str, object]:
    return line("agent-setting", at(second), agentSetting=f"coven:{name}")


def bash(call_id: str, command: str) -> dict[str, object]:
    return tool_use(call_id, "Bash", command=command)


def one_call(block: dict[str, object], seconds: float, **result: object) -> list[dict[str, object]]:
    """A session that is one call, from its first second to its last."""
    return [assistant(at(0), "m1", block), tool_result(at(seconds), str(block["id"]), **result)]


def tally(
    usage_time: ModuleType,
    tmp_path: Path,
    *sessions: Lines,
    since: date = DAY,
    until: date = DAY,
):
    """What the sessions, written as transcripts and read back, add up to."""
    for number, lines in enumerate(sessions):
        write_lines(tmp_path / "projects" / "-shop" / f"{number}.jsonl", *lines)
    return read(usage_time, tmp_path / "projects", since, until)


def read(usage_time: ModuleType, projects: Path, since: date = DAY, until: date = DAY):
    counted = usage_time.TimeTally(usage_time.Window(since, until))
    for session in importlib.import_module("usage_transcripts").read_sessions(projects):
        counted.add(session)
    return counted.report()


def seconds(kinds: Mapping[object, timedelta]) -> dict[str, float]:
    return {str(kind): spent.total_seconds() for kind, spent in kinds.items() if spent}


def kinds_of(usage_time: ModuleType, tmp_path: Path, lines: Lines) -> dict[str, float]:
    return seconds(tally(usage_time, tmp_path, lines).total.kinds)


def printed(usage_time: ModuleType, report: object) -> str:
    return "\n".join(usage_time.render_time(report))


# --- sums and the union ---------------------------------------------------------------------------


def test_side_by_side_sessions_add_up_but_elapse_once(
    usage_time: ModuleType, tmp_path: Path
) -> None:
    workers = [[prompt(at(0)), assistant(at(length), f"m{length}")] for length in (10, 6)]

    total = tally(usage_time, tmp_path, *workers).total

    assert total.session_time == timedelta(seconds=16)
    assert total.elapsed == timedelta(seconds=10)


def test_elapsed_time_leaves_out_the_gap_between_sessions(
    usage_time: ModuleType, tmp_path: Path
) -> None:
    first = [prompt(at(0)), assistant(at(5), "m1")]
    later = [prompt(at(100)), assistant(at(107), "m2")]

    assert tally(usage_time, tmp_path, first, later).total.elapsed == timedelta(seconds=12)


def test_each_role_has_its_own_sum_and_union(usage_time: ModuleType, tmp_path: Path) -> None:
    report = tally(
        usage_time,
        tmp_path,
        [role("implementer"), prompt(at(0)), assistant(at(10), "m1")],
        [role("implementer"), prompt(at(0)), assistant(at(6), "m2")],
        [role("reviewer"), prompt(at(0)), assistant(at(4), "m3")],
    )

    shown = {
        name: (time.sessions, time.session_time.seconds, time.elapsed.seconds)
        for name, time in report.roles.items()
    }
    assert shown == {"implementer": (2, 16, 10), "reviewer": (1, 4, 4)}
    assert (report.total.session_time.seconds, report.total.elapsed.seconds) == (20, 10)


def test_time_outside_the_window_is_cut_off(usage_time: ModuleType, tmp_path: Path) -> None:
    midnight = (datetime(2026, 12, 11, tzinfo=UTC) - START).total_seconds()
    over_midnight = [prompt(at(midnight - 30)), assistant(at(midnight + 50), "m1")]

    total = tally(usage_time, tmp_path, over_midnight).total

    assert total.session_time.total_seconds() == pytest.approx(30, abs=0.001)


# --- each kind ------------------------------------------------------------------------------------


def test_the_model_writes_from_a_prompt_or_a_result_to_the_end_of_its_message(
    usage_time: ModuleType, tmp_path: Path
) -> None:
    lines = [
        prompt(at(0)),
        assistant(at(3), "m1"),
        assistant(at(4), "m1", tool_use("t1", "Read", file_path="a")),  # the same message goes on
        tool_result(at(6), "t1"),
        assistant(at(11), "m2"),
    ]

    assert kinds_of(usage_time, tmp_path, lines) == {"model": 9, "work": 2}


@pytest.mark.parametrize(
    ("block", "result", "kind"),
    [
        pytest.param(bash("t", "sleep 5"), {}, "polling", id="sleep"),
        pytest.param(bash("t", "gh pr checks 4 --watch"), {}, "polling", id="watch"),
        pytest.param(bash("t", CHECK), {}, "checks", id="coven-check"),
        pytest.param(bash("t", "cd /shop && uv run --frozen pytest -n 2"), {}, "checks", id="test"),
        pytest.param(bash("t", CHECK), {"is_error": True}, "checks", id="check-that-fails"),
        pytest.param(bash("t", "ls"), {}, "work", id="command"),
        pytest.param(tool_use("t", "Agent", prompt="x"), {}, "work", id="agent"),
        pytest.param(
            bash("t", CHECK), {"is_error": True, "content": HOOK_REFUSAL}, "refused", id="refused"
        ),
        # A check in a loop that sleeps does both, and nothing says how much of each.
        pytest.param(
            bash("t", "until pytest -q; do sleep 5; done"), {}, "unknown", id="wait-and-check"
        ),
        pytest.param(bash("t", "pytest 'tests"), {}, "unknown", id="a-quote-that-never-ends"),
    ],
)
def test_a_call_goes_to_its_kind(
    usage_time: ModuleType,
    tmp_path: Path,
    block: dict[str, object],
    result: dict[str, object],
    kind: str,
) -> None:
    assert kinds_of(usage_time, tmp_path, one_call(block, 7, **result)) == {kind: 7}


@pytest.mark.parametrize(
    "command",
    [
        "pytest",
        "python3 -m pytest tests",
        ".venv/bin/pytest -q",
        "PYTHONPATH=src timeout 300 uv run --group dev pytest -q",
        "python3 standard/check.py full",
        "git status; npm test",
        "npm run test",
        "npx vitest run",
        "node --test tests/a.mjs",
        "bash -c 'pytest -q'",
        "(cd /shop\npytest -q) 2>&1 | tail -5",
    ],
)
def test_commands_that_run_tests_are_checks(
    usage_time: ModuleType, tmp_path: Path, command: str
) -> None:
    assert kinds_of(usage_time, tmp_path, one_call(bash("t", command), 7)) == {"checks": 7}


@pytest.mark.parametrize(
    "command",
    [
        "grep -rn pytest docs",
        "cat .coven/check.py",
        "git commit -m 'fix; pytest is green'",
        "cat > notes.md <<'EOF'\npytest\nEOF",
        "test -f tests/test_orders.py",
    ],
)
def test_commands_that_only_name_a_test_are_work(
    usage_time: ModuleType, tmp_path: Path, command: str
) -> None:
    assert kinds_of(usage_time, tmp_path, one_call(bash("t", command), 7)) == {"work": 7}


@pytest.mark.parametrize(
    "command",
    [
        "bash -c 'cd /a && pytest -q'",
        "timeout -k 5 300 pytest",
        "timeout 300 bash -lc 'pytest -q | tail -5'",
        "npm run test:unit",
        "npm --prefix web test",
        "pnpm --filter web test",
        "pnpm exec vitest run",
        "pnpm vitest run",
        "uvx pytest",
        "uvx --with pytest-xdist pytest -n 2",
        "poetry run pytest",
        "coverage run -m pytest",
        "python3 -m coverage run --source src -m pytest",
        "python3 -m unittest",
        "env -u X pytest",
        "{ pytest; }",
        "timeout 300 \\\n  pytest -q",
        'echo "$(pytest -q)"',
        "make -C web test",
    ],
)
def test_other_ways_to_start_tests_are_checks(
    usage_time: ModuleType, tmp_path: Path, command: str
) -> None:
    assert kinds_of(usage_time, tmp_path, one_call(bash("t", command), 7)) == {"checks": 7}


@pytest.mark.parametrize(
    "command",
    [
        "sleep 30; tail -5 /tmp/log 2>&1",
        "sleep $DELAY && echo done",
        "timeout 60 tail -f /tmp/log | grep -m1 ready",
        "until curl -sf localhost:1/health; do sleep 1; done",
        "until [ -f /tmp/ready ]; do :; done",
        'while [ "$(gh run view 5 --json status | jq -r .status)" != completed ]; do sleep 9; done',
        "for i in $(seq 1 30); do if grep -q ok /tmp/log; then break; fi; sleep 2; done",
        "bash -c 'sleep 5; echo x'",
        "until gh pr checks 4; do sleep 9; done",
        "gh pr checks 4 --watch",
        "# wait for the build\nsleep 60",
        "# don't hurry\nsleep 60",
        "sleep 60  # it's slow; make build would not help",
        "sleep 60;# don't\necho x#y '#' \"a # b\"",
    ],
)
def test_a_command_that_only_waits_is_polling(
    usage_time: ModuleType, tmp_path: Path, command: str
) -> None:
    assert kinds_of(usage_time, tmp_path, one_call(bash("t", command), 7)) == {"polling": 7}


@pytest.mark.parametrize(
    "command",
    [
        "make build && sleep 2",
        "docker build . ; sleep 1; curl x",
        "make build & sleep 5",
        "until make build; do sleep 5; done",
        "until [ -f x ]; do make x; done",
        'echo "$(make build)"; sleep 2',
        "echo `make build`; sleep 2",
        "python3 -c 'build()'; sleep 2",
        "npm run build; sleep 2",
        "sleep 5; echo 'a quote that never ends",
        "sleep 1; pytest",
        "sleep 60; gh pr checks 4",
        "while true; do gh pr checks 4; sleep 9; done",
        "for i in 1 2 3; do gh pr checks 4 && break; sleep 9; done",
        # These marks start no comment, so the work after them is seen.
        "sleep 5; echo a#b; make build",
        "sleep 5; echo '# x'; make build",
        'sleep 5; echo "a # b"; make build',
        "sleep 5; echo \\# x; make build",
        "sleep 5; echo $#; make build",
    ],
)
def test_a_command_that_waits_and_works_is_unknown(
    usage_time: ModuleType, tmp_path: Path, command: str
) -> None:
    assert kinds_of(usage_time, tmp_path, one_call(bash("t", command), 7)) == {"unknown": 7}


@pytest.mark.parametrize(
    "command",
    [
        "git commit -m 'drop the sleep 5 call'",
        "grep -rn 'sleep 5' src",
        'git commit -m "wait until we do it; sleep 5"',
        "make build 2>&1 | tail -5",
        "grep -rn -- --watch src",
        "echo --watch",
        "make build  # then sleep 5",
    ],
)
def test_a_command_that_only_names_a_wait_is_work(
    usage_time: ModuleType, tmp_path: Path, command: str
) -> None:
    assert kinds_of(usage_time, tmp_path, one_call(bash("t", command), 7)) == {"work": 7}


@pytest.mark.parametrize("command", ["sleep 5", "pytest", "ls"])
def test_a_command_too_long_to_read_is_unknown(
    usage_time: ModuleType, tmp_path: Path, command: str
) -> None:
    longest = command.ljust(importlib.import_module("usage_commands").LONGEST_READ)

    short = kinds_of(usage_time, tmp_path, one_call(bash("t", longest), 7))
    long = kinds_of(usage_time, tmp_path, one_call(bash("t", longest + " "), 7))

    assert "unknown" not in short
    assert long == {"unknown": 7}


def test_a_wait_too_long_to_be_one_is_unknown(usage_time: ModuleType, tmp_path: Path) -> None:
    """The report's waiting block drops a wait of more than two hours: the machine slept."""
    lines = one_call(bash("t", "sleep 60"), 3 * 3600)

    assert kinds_of(usage_time, tmp_path, lines) == {"unknown": 3 * 3600}


@pytest.mark.parametrize(
    "text",
    [
        HOOK_REFUSAL,
        "coven pm-permissions: send the step to the GM",
        [{"type": "text", "text": HOOK_REFUSAL}],
    ],
)
def test_refused_calls_are_counted(usage_time: ModuleType, tmp_path: Path, text: object) -> None:
    lines = one_call(bash("t", "ls"), 2, is_error=True, content=text)

    report = tally(usage_time, tmp_path, lines)

    assert report.refused_calls == 1
    assert seconds(report.total.kinds) == {"refused": 2}


@pytest.mark.parametrize(
    "result",
    [
        pytest.param({"is_error": True, "content": "Exit code 1"}, id="a-plain-failure"),
        pytest.param({"content": HOOK_REFUSAL}, id="a-result-that-quotes-a-refusal"),
        # No source confirms this wording, so it is not counted: the count is a lower bound.
        pytest.param(
            {"is_error": True, "content": "Hook PreToolUse:Bash denied this tool"}, id="unconfirmed"
        ),
        pytest.param(
            {"is_error": True, "content": f"Exit code 1\n{HOOK_REFUSAL}"}, id="a-log-in-a-failure"
        ),
    ],
)
def test_other_results_are_no_refusal(
    usage_time: ModuleType, tmp_path: Path, result: dict[str, object]
) -> None:
    report = tally(usage_time, tmp_path, one_call(bash("t", "ls"), 2, **result))

    assert report.refused_calls == 0
    assert seconds(report.total.kinds) == {"work": 2}


# --- the person -----------------------------------------------------------------------------------


def dialog(call_id: str = "t") -> dict[str, object]:
    return tool_use(call_id, "AskUserQuestion", questions=[{"question": "Ship?", "options": []}])


def test_an_answered_dialog_is_time_of_the_person(usage_time: ModuleType, tmp_path: Path) -> None:
    lines = one_call(dialog(), 40, answers={"Ship?": "yes"})

    assert kinds_of(usage_time, tmp_path, lines) == {"person": 40}


def test_a_dialog_without_an_answer_is_unknown(usage_time: ModuleType, tmp_path: Path) -> None:
    lines = one_call(dialog(), 40, is_error=True)

    assert kinds_of(usage_time, tmp_path, lines) == {"unknown": 40}


def test_a_question_from_the_pm_to_the_gm_is_not_the_person(
    usage_time: ModuleType, tmp_path: Path
) -> None:
    lines = [
        role("project-manager"),
        assistant(at(0), "m1", tool_use("t", "SendMessage", message="QUESTION: may I ship?")),
        tool_result(at(1), "t"),
        assistant(at(3), "m2"),
        prompt(at(60), "ANSWER: yes"),
        assistant(at(62), "m3"),
    ]

    assert kinds_of(usage_time, tmp_path, lines) == {"work": 1, "model": 4, "between turns": 57}


# --- between turns --------------------------------------------------------------------------------


def test_the_time_from_the_end_of_a_turn_to_the_next_prompt_is_between_turns(
    usage_time: ModuleType, tmp_path: Path
) -> None:
    lines = [assistant(at(0), "m1"), line("system", at(1)), prompt(at(50)), assistant(at(52), "m2")]

    assert kinds_of(usage_time, tmp_path, lines) == {"between turns": 50, "model": 2}


def test_a_turn_ends_with_its_last_message(usage_time: ModuleType, tmp_path: Path) -> None:
    lines = [
        prompt(at(0)),
        assistant(at(1), "m1", bash("a", "ls")),
        tool_result(at(3), "a"),
        assistant(at(5), "m2"),
        assistant(at(6), "m2", stop_reason="end_turn"),  # the same message goes on
        prompt(at(60)),
    ]

    assert kinds_of(usage_time, tmp_path, lines) == {"model": 4, "work": 2, "between turns": 54}


@pytest.mark.parametrize(
    ("between", "kinds"),
    [
        pytest.param(
            [prompt(at(6), "a note of the engine", isMeta=True)],
            {"model": 5, "between turns": 1, "unknown": 60},
            id="a-note",
        ),
        pytest.param(
            [line("system", at(7)), line("system", at(40))],
            {"model": 5, "between turns": 2, "unknown": 59},
            id="the-first-of-two",
        ),
        pytest.param([], {"model": 5, "unknown": 61}, id="nothing"),
    ],
)
def test_a_turn_with_no_prompt_ends_the_idle_time_at_the_first_record(
    usage_time: ModuleType, tmp_path: Path, between: Lines, kinds: dict[str, float]
) -> None:
    """The model wrote for some of the time after it, and nothing says for how much."""
    ended = [prompt(at(0)), assistant(at(5), "m1", stop_reason="end_turn")]

    lines = [*ended, *between, assistant(at(66), "m2")]

    assert kinds_of(usage_time, tmp_path, lines) == kinds


def test_a_message_that_thinks_and_then_answers_ends_its_turn(
    usage_time: ModuleType, tmp_path: Path
) -> None:
    lines = [assistant(at(0), "m1", THINKING), assistant(at(1), "m1", TEXT), prompt(at(50))]

    assert kinds_of(usage_time, tmp_path, lines) == {"model": 1, "between turns": 49}


OPEN_CALL = bash("a", "ls")
THINKING: dict[str, object] = {"type": "thinking", "thinking": "which one?"}
TEXT: dict[str, object] = {"type": "text", "text": "the first"}


@pytest.mark.parametrize(
    "turn",
    [
        pytest.param([assistant(at(0), "m1", OPEN_CALL)], id="an-open-call"),
        pytest.param(
            [assistant(at(0), "m1", OPEN_CALL), assistant(at(0), "m2")], id="an-unanswered-call"
        ),
        pytest.param(
            [assistant(at(0), "m1", OPEN_CALL), tool_result(at(0), "a")], id="a-result-to-read"
        ),
        pytest.param(
            [
                assistant(at(0), "m1", OPEN_CALL),
                tool_result(at(0), "a"),
                assistant(at(0), "m1"),
            ],
            id="a-message-with-a-call",
        ),
        pytest.param(
            [assistant(at(0), "m1"), prompt(at(0), "[Request interrupted by user]")],
            id="interrupted",
        ),
        pytest.param(
            [
                assistant(at(0), "m1", OPEN_CALL),
                tool_result(at(0), "a"),
                prompt(at(0)),
                assistant(at(0), "m1"),
            ],
            id="a-message-with-a-call-before-a-prompt",
        ),
        pytest.param([assistant(at(0), "m1", model="<synthetic>")], id="synthetic"),
        pytest.param([assistant(at(0), "m1", stop_reason="max_tokens")], id="cut-off"),
        pytest.param([assistant(at(0), "m1", THINKING)], id="only-thought"),
        pytest.param([assistant(at(0), "m1", stop_reason="tool_use")], id="a-call-to-come"),
    ],
)
def test_time_after_a_turn_that_did_not_clearly_end_is_unknown(
    usage_time: ModuleType, tmp_path: Path, turn: Lines
) -> None:
    assert kinds_of(usage_time, tmp_path, [*turn, prompt(at(50))]) == {"unknown": 50}


def test_time_after_a_turn_and_a_torn_line_is_unknown(
    usage_time: ModuleType, tmp_path: Path
) -> None:
    path = write_lines(tmp_path / "projects" / "a.jsonl", assistant(at(0), "m1"))
    later = write_lines(tmp_path / "later", prompt(at(50))).read_text(encoding="utf-8")
    with path.open("a", encoding="utf-8") as file:
        file.write('{"type": "assistant", "timest\n' + later)

    assert seconds(read(usage_time, tmp_path / "projects").total.kinds) == {"unknown": 50}


def test_a_prompt_inside_a_message_ends_no_turn(usage_time: ModuleType, tmp_path: Path) -> None:
    lines = [
        assistant(at(0), "m1"),
        prompt(at(5), "typed while the model wrote"),
        assistant(at(8), "m1", bash("a", "ls")),
        tool_result(at(9), "a"),
    ]

    assert kinds_of(usage_time, tmp_path, lines) == {"model": 8, "work": 1}


# --- unknown --------------------------------------------------------------------------------------


def test_unknown_time_is_split_by_its_reason(usage_time: ModuleType, tmp_path: Path) -> None:
    lines = [
        prompt(at(0)),
        assistant(at(0), "m1", bash("a", "sleep 5; make")),
        tool_result(at(10), "a"),
        assistant(at(10), "m2", bash("b", "sleep 5")),
        tool_result(at(10 + 3 * 3600), "b"),
        assistant(at(10 + 3 * 3600), "m3", bash("c", "ls")),
        prompt(at(30 + 3 * 3600)),
        assistant(at(30 + 3 * 3600), "m4", dialog("d")),
        tool_result(at(70 + 3 * 3600), "d", is_error=True),
        assistant(at(70 + 3 * 3600), "m5", bash("e", "ls")),
        line("system", at(75 + 3 * 3600)),  # the file ends with the call open
    ]

    report = tally(usage_time, tmp_path, lines)

    assert seconds(report.total.unknown) == {
        "unclear commands": 10,
        "waits over two hours": 3 * 3600,
        "calls with no result": 25,
        "other": 40,
    }
    assert seconds(report.total.kinds) == {"unknown": 75 + 3 * 3600}
    assert (
        "  unknown by reason: unclear commands 10, waits over two hours 10800, "
        "calls with no result 25, other 40\n"
    ) in printed(usage_time, report)


def test_a_call_with_no_end_is_unknown(usage_time: ModuleType, tmp_path: Path) -> None:
    lines = [
        assistant(at(0), "m1", bash("t", "sleep 5"), bash("u", "ls")),
        tool_result(at(2), "u"),
        # The result of "t" is missing, so what ran from here to the next message is not known.
        assistant(at(30), "m2"),
    ]

    assert kinds_of(usage_time, tmp_path, lines) == {"work": 2, "unknown": 28}


def test_an_unanswered_call_after_an_answered_one_is_unknown(
    usage_time: ModuleType, tmp_path: Path
) -> None:
    lines = [
        prompt(at(0)),
        assistant(at(1), "m1", bash("a", "ls")),
        tool_result(at(2), "a"),
        assistant(at(3), "m1", bash("b", "ls")),  # the same message goes on
        assistant(at(1000), "m2"),
    ]

    assert kinds_of(usage_time, tmp_path, lines) == {"model": 3, "unknown": 997}


def test_time_after_an_interruption_is_not_the_models(
    usage_time: ModuleType, tmp_path: Path
) -> None:
    lines = [
        prompt(at(0)),
        prompt(at(5), "[Request interrupted by user]"),
        prompt(at(100)),
        assistant(at(103), "m1"),
    ]

    assert kinds_of(usage_time, tmp_path, lines) == {"unknown": 100, "model": 3}


@pytest.mark.parametrize(
    "between",
    [
        pytest.param(prompt(at(5), "a note of the engine", isMeta=True), id="meta"),
        pytest.param(line("system", at(5)), id="system"),
        pytest.param(prompt(at(5), "[Request interrupted by user]"), id="interrupted"),
    ],
)
def test_a_record_that_is_no_prompt_does_not_start_the_model(
    usage_time: ModuleType, tmp_path: Path, between: dict[str, object]
) -> None:
    lines = [assistant(at(0), "m1"), between, assistant(at(9), "m2")]

    assert kinds_of(usage_time, tmp_path, lines) == {"unknown": 9}


def test_a_message_the_engine_wrote_itself_is_not_the_model(
    usage_time: ModuleType, tmp_path: Path
) -> None:
    lines = [prompt(at(0)), assistant(at(9), "m1", model="<synthetic>")]

    assert kinds_of(usage_time, tmp_path, lines) == {"unknown": 9}


def test_time_across_a_torn_line_is_not_the_models(usage_time: ModuleType, tmp_path: Path) -> None:
    path = write_lines(tmp_path / "projects" / "a.jsonl", prompt(at(0)))
    with path.open("a", encoding="utf-8") as file:
        file.write('{"type": "assistant", "timest\n')
    later = write_lines(tmp_path / "later", assistant(at(90), "m2")).read_text(encoding="utf-8")
    with path.open("a", encoding="utf-8") as file:
        file.write(later)

    assert seconds(read(usage_time, tmp_path / "projects").total.kinds) == {"unknown": 90}


def test_history_copied_into_a_resumed_session_is_not_counted_twice(
    usage_time: ModuleType, tmp_path: Path
) -> None:
    history = [prompt(at(0)), assistant(at(10), "m1", bash("t", "ls")), tool_result(at(12), "t")]
    resumed = [*history, line("system", at(13)), prompt(at(500)), assistant(at(505), "m2")]

    total = tally(usage_time, tmp_path, history, resumed).total

    assert seconds(total.kinds) == {"model": 15, "work": 2}


# --- calls side by side ---------------------------------------------------------------------------


def side_by_side(*calls: tuple[dict[str, object], float, dict[str, object]]) -> Lines:
    """One message that starts every call at once; each ends after its own seconds."""
    started = assistant(at(0), "m1", *(block for block, _, _ in calls))
    ended = [tool_result(at(length), str(block["id"]), **more) for block, length, more in calls]
    return [started, *sorted(ended, key=lambda result: str(result["timestamp"]))]


def test_calls_side_by_side_share_the_time_by_the_order_of_the_kinds(
    usage_time: ModuleType, tmp_path: Path
) -> None:
    lines = side_by_side(
        (bash("a", "ls"), 1, {}),
        (bash("b", CHECK), 3, {}),
        (bash("c", CHECK), 6, {}),  # the same check at the same time: repeated
        (bash("d", "sleep 9"), 10, {}),
        (dialog("e"), 15, {"answers": {"Ship?": "yes"}}),
        (bash("f", "ls"), 21, {"is_error": True, "content": HOOK_REFUSAL}),
    )
    lines = [*lines, assistant(at(28), "m2"), prompt(at(36)), line("system", at(45))]

    assert kinds_of(usage_time, tmp_path, lines) == {
        "work": 1,
        "checks": 2,
        "repeated": 3,
        "polling": 4,
        "person": 5,
        "refused": 6,
        "model": 7,
        "between turns": 8,
        "unknown": 9,
    }


def test_the_kinds_of_a_session_add_up_to_its_time(usage_time: ModuleType, tmp_path: Path) -> None:
    lines = [
        prompt(at(0.25)),
        assistant(at(3.5), "m1", bash("a", "sleep 3"), bash("b", "ls"), bash("c", "ls")),
        tool_result(at(4.125), "b"),
        tool_result(at(6.75), "a"),
        prompt(at(20)),
        assistant(at(21.5), "m2", bash("d", CHECK)),
    ]

    total = tally(usage_time, tmp_path, lines).total

    assert sum(total.kinds.values(), timedelta()) == total.session_time
    assert total.session_time == timedelta(seconds=21.25)


# --- repeated checks ------------------------------------------------------------------------------


def check_twice(between: dict[str, object] | None = None, **result: object) -> Lines:
    """The same check for 5 and 5 seconds, with one call of no length between them."""
    middle = [] if between is None else [between]
    return [
        assistant(at(0), "m1", bash("a", CHECK)),
        tool_result(at(5), "a"),
        assistant(at(5), "m2", *middle),
        *(tool_result(at(5), str(block["id"]), **result) for block in middle),
        assistant(at(5), "m3", bash("z", CHECK)),
        tool_result(at(10), "z"),
    ]


@pytest.mark.parametrize(
    ("between", "result"),
    [
        pytest.param(None, {}, id="nothing"),
        pytest.param(tool_use("b", "Read", file_path="a.py"), {}, id="a-read"),
        pytest.param(bash("b", "git log 2>&1 | head; ls 2>/dev/null"), {}, id="a-reading-command"),
        pytest.param(bash("b", "git log --format=%h; git merge-base a b"), {}, id="git-reads"),
        pytest.param(
            tool_use("b", "Edit", file_path="a.py"), {"is_error": True}, id="an-edit-that-failed"
        ),
        pytest.param(
            bash("b", "rm a.py"),
            {"is_error": True, "content": HOOK_REFUSAL},
            id="a-refused-command",
        ),
        pytest.param(bash("b", "sed -n 1,5p my-init.py"), {}, id="sed-that-prints"),
        pytest.param(bash("b", "ls | tee /tmp/out"), {}, id="tee-to-tmp"),
        pytest.param(bash("b", 'ls > "/tmp/out"'), {}, id="quoted-tmp"),
    ],
)
def test_the_same_check_with_no_edit_between_is_repeated(
    usage_time: ModuleType,
    tmp_path: Path,
    between: dict[str, object] | None,
    result: dict[str, object],
) -> None:
    lines = check_twice(between, **result)

    assert kinds_of(usage_time, tmp_path, lines) == {"checks": 5, "repeated": 5}


@pytest.mark.parametrize(
    "between",
    [
        tool_use("b", "Edit", file_path="a.py"),
        tool_use("b", "Write", file_path="a.py"),
        tool_use("b", "NotebookEdit", notebook_path="a.ipynb"),
        # Another agent may have edited.
        tool_use("b", "Agent", prompt="fix it"),
        tool_use("b", "SendMessage", message="fix it"),
        bash("b", "sed -i s/a/b/ a.py"),
        bash("b", "echo x > a.py"),
        bash("b", "git -C /shop checkout main"),
        bash("b", "uv run ruff check --fix"),
        bash("b", "sed -n -i s/a/b/p a.py"),
        bash("b", "perl -pi -e s/a/b/ a.py"),
        bash("b", "ls | tee  a.txt"),
        bash("b", "ls | tee /tmp/out a.txt"),
        bash("b", "cd /other"),
        bash("b", "cd .. && ls"),
        bash("b", "(cd /other; ls)"),
        bash("b", "ls" + " " * 200_000),  # too long to read
        # A tool that is not known to only read may have edited.
        tool_use("b", "mcp__serena__replace_content", path="a.py"),
        tool_use("b", "a-tool-of-tomorrow"),
    ],
)
def test_the_same_check_after_an_edit_is_not_repeated(
    usage_time: ModuleType, tmp_path: Path, between: dict[str, object]
) -> None:
    assert kinds_of(usage_time, tmp_path, check_twice(between)) == {"checks": 10}


@pytest.mark.parametrize(
    ("between", "kinds"),
    [
        ("cd /shop && git log", {"checks": 5, "repeated": 5}),
        ("cd /other && git log", {"checks": 10}),
    ],
)
def test_only_a_change_of_folder_makes_a_check_new(
    usage_time: ModuleType, tmp_path: Path, between: str, kinds: dict[str, float]
) -> None:
    check = "cd /shop && pytest -q | tee /tmp/out"
    lines = [
        assistant(at(0), "m1", bash("a", check)),
        tool_result(at(5), "a"),
        assistant(at(5), "m2", bash("b", between)),
        tool_result(at(5), "b"),
        assistant(at(5), "m3", bash("c", check)),
        tool_result(at(10), "c"),
    ]

    assert kinds_of(usage_time, tmp_path, lines) == kinds


def test_another_check_is_not_repeated(usage_time: ModuleType, tmp_path: Path) -> None:
    lines = [
        assistant(at(0), "m1", bash("a", "pytest tests/a.py")),
        tool_result(at(5), "a"),
        assistant(at(5), "m2", bash("b", "pytest tests/b.py")),
        tool_result(at(10), "b"),
    ]

    assert kinds_of(usage_time, tmp_path, lines) == {"checks": 10}


def test_the_same_check_in_another_session_is_not_repeated(
    usage_time: ModuleType, tmp_path: Path
) -> None:
    sessions = [
        [assistant(at(0), f"m{n}", bash("a", CHECK)), tool_result(at(5), "a")] for n in (1, 2)
    ]

    assert seconds(tally(usage_time, tmp_path, *sessions).total.kinds) == {"checks": 10}


# --- coverage -------------------------------------------------------------------------------------


def test_a_session_that_ends_in_a_call_is_attempted_and_incomplete(
    usage_time: ModuleType, tmp_path: Path
) -> None:
    cut = [prompt(at(0)), assistant(at(2), "m1", bash("a", "ls")), line("system", at(3))]
    whole = [prompt(at(0)), assistant(at(2), "m2")]

    report = tally(usage_time, tmp_path, cut, whole)

    assert (report.total.sessions, report.incomplete) == (2, 1)
    assert "sessions attempted: 2, of them incomplete: 1" in printed(usage_time, report)


def test_a_torn_session_is_attempted_and_incomplete(usage_time: ModuleType, tmp_path: Path) -> None:
    path = write_lines(tmp_path / "projects" / "a.jsonl", prompt(at(0)), assistant(at(4), "m1"))
    with path.open("a", encoding="utf-8") as file:
        file.write('{"type": "user", "mess')

    report = read(usage_time, tmp_path / "projects")

    assert (report.total.sessions, report.incomplete) == (1, 1)
    assert report.total.session_time == timedelta(seconds=4)


def test_a_file_with_no_time_that_can_be_read_is_named_apart(
    usage_time: ModuleType, tmp_path: Path
) -> None:
    write_lines(tmp_path / "projects" / "a.jsonl").write_text('{"torn', encoding="utf-8")

    report = read(usage_time, tmp_path / "projects")

    assert (report.total.sessions, report.undated) == (0, 1)
    assert "no time that can be read: 1" in printed(usage_time, report)


def test_days_with_no_record_are_counted(usage_time: ModuleType, tmp_path: Path) -> None:
    lines = [prompt(at(0)), assistant(at(2), "m1"), prompt(at(2 * 86400))]

    report = tally(usage_time, tmp_path, lines, since=date(2026, 12, 8), until=date(2026, 12, 13))

    assert "days of the window with no record: 4 of 6" in printed(usage_time, report)


def test_the_engines_that_are_not_seen_are_named(usage_time: ModuleType, tmp_path: Path) -> None:
    text = printed(usage_time, tally(usage_time, tmp_path, [prompt(at(0))]))

    assert "Codex" in text
    assert "OpenCode" in text


@pytest.mark.parametrize("until", [DAY + timedelta(days=5), date.max])
def test_an_empty_window_says_so_and_prints_no_zeros(
    usage_time: ModuleType, tmp_path: Path, until: date
) -> None:
    lines = [prompt(at(0)), assistant(at(2), "m1")]

    report = tally(usage_time, tmp_path, lines, since=DAY + timedelta(days=5), until=until)

    text = printed(usage_time, report)
    assert "no session has a record in this window: nothing was measured" in text
    assert "0.0" not in text
    assert " 0" not in text


# --- the printed section --------------------------------------------------------------------------


def test_the_kinds_to_save_are_ranked_and_end_with_do_nothing(
    usage_time: ModuleType, tmp_path: Path
) -> None:
    hour = 3600
    lines = [
        assistant(at(0), "m1", bash("a", "sleep 9")),
        tool_result(at(hour), "a"),
        assistant(at(hour), "m2", dialog("b")),
        tool_result(at(4 * hour), "b", answers={"Ship?": "yes"}),
        assistant(at(4 * hour), "m3", bash("c", "ls")),
        tool_result(at(10 * hour), "c"),
    ]

    rows = printed(usage_time, tally(usage_time, tmp_path, lines)).splitlines()[-7:]

    assert [row.split() for row in rows] == [
        ["person", "3.00", "30.0%"],
        ["polling", "1.00", "10.0%"],
        ["repeated", "checks", "0.00", "0.0%"],
        ["refused", "calls", "0.00", "0.0%"],
        ["between", "turns", "0.00", "0.0%"],
        ["unknown", "0.00", "0.0%"],
        ["do", "nothing", "0.00", "0.0%"],
    ]


def test_the_section_prints_both_totals_and_why_they_differ(
    usage_time: ModuleType, tmp_path: Path
) -> None:
    workers = [[prompt(at(0)), assistant(at(length), f"m{length}")] for length in (10, 6)]

    text = printed(usage_time, tally(usage_time, tmp_path, *workers))

    assert ["total", "2", "16", "10"] in [row.split() for row in text.splitlines()]
    assert "the first may be larger" in text


def test_the_checks_column_holds_the_repeated_ones(usage_time: ModuleType, tmp_path: Path) -> None:
    rows = printed(usage_time, tally(usage_time, tmp_path, check_twice())).splitlines()

    header = [row.replace("between turns", "between").split() for row in rows]
    header = [row for row in header if row[:1] == ["role"]][1]
    total = [row.split() for row in rows if row.split()[:1] == ["total"]][1]
    shown = dict(zip(header, total, strict=True))
    assert (shown["checks"], shown["repeated"]) == ("10", "5")


# --- the document ---------------------------------------------------------------------------------

DOCUMENT = REPO / "docs" / "research" / "2027-01-01-where-the-time-goes.md"


def shop_sessions() -> list[Lines]:
    """A made-up hour: a manager, two workers side by side and a reviewer that was cut off."""
    manager = [
        role("project-manager"),
        prompt(at(0)),
        assistant(at(60), "pm1", tool_use("a", "SendMessage", message="QUESTION: which one?")),
        tool_result(at(61), "a"),
        assistant(at(70), "pm2"),
        prompt(at(600), "ANSWER: the first"),
        assistant(at(630), "pm3", bash("b", "sleep 900")),
        tool_result(at(1530), "b"),
        assistant(at(1540), "pm4", bash("c", "git push --force")),
        tool_result(at(1542), "c", is_error=True, content=HOOK_REFUSAL),
        assistant(at(1560), "pm5", dialog("d")),
        tool_result(at(1800), "d", answers={"Ship?": "yes"}),
        assistant(at(1810), "pm6", bash("e", "sleep 60; gh pr checks 4")),
        tool_result(at(1880), "e"),
        assistant(at(1890), "pm7"),
    ]
    worker = [
        role("implementer", 630),
        prompt(at(630)),
        assistant(at(700), "w1", tool_use("a", "Edit", file_path="orders.py")),
        tool_result(at(701), "a"),
        assistant(at(720), "w2", bash("b", CHECK)),
        tool_result(at(840), "b"),
        assistant(at(850), "w3", bash("c", CHECK)),
        tool_result(at(970), "c"),
        assistant(at(1000), "w4"),
    ]
    other_worker = [role("implementer", 630), prompt(at(630)), assistant(at(930), "o1")]
    reviewer = [
        role("reviewer", 1000),
        prompt(at(1000)),
        assistant(at(1100), "r1", bash("a", "git diff")),
        line("system", at(1130)),
    ]
    return [manager, worker, other_worker, reviewer]


def test_the_document_shows_what_the_example_prints(usage_time: ModuleType, tmp_path: Path) -> None:
    text = printed(usage_time, tally(usage_time, tmp_path, *shop_sessions()))

    assert f"```text\n{text}\n```" in DOCUMENT.read_text(encoding="utf-8")
