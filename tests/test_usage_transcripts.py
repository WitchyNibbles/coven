"""bench/prices.py and bench/usage_transcripts.py: what a message costs and how local transcripts
are read. Every transcript is built under `tmp_path` for an invented shop and its orders."""

import json
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from support import REPO, load_module

MILLION = 1_000_000
OPUS = "claude-opus-5-5"
HAIKU = "claude-haiku-4-5"


@pytest.fixture(scope="module")
def prices() -> ModuleType:
    return load_module(REPO / "bench" / "prices.py", "coven_test_prices", register=True)


@pytest.fixture(scope="module")
def transcripts() -> ModuleType:
    return load_module(
        REPO / "bench" / "usage_transcripts.py", "coven_test_usage_transcripts", register=True
    )


def at(minute: int, second: int = 0) -> str:
    return f"2026-12-19T10:{minute:02d}:{second:02d}.000Z"


def usage_of(output: int = 1, **more: object) -> dict[str, object]:
    return {"input_tokens": 1, "output_tokens": output, **more}


def tool_use(call_id: str, name: str, **tool_input: object) -> dict[str, object]:
    return {"type": "tool_use", "id": call_id, "name": name, "input": tool_input}


def assistant(
    when: str,
    message_id: str,
    *content: dict[str, object],
    usage: Mapping[str, object] | None = None,
    model: str = OPUS,
) -> dict[str, object]:
    message = {
        "id": message_id,
        "model": model,
        "usage": usage_of() if usage is None else usage,
        "content": list(content),
    }
    return {"type": "assistant", "timestamp": when, "message": message}


def tool_result(
    when: str, call_id: str, *, is_error: bool = False, answers: Mapping[str, str] | None = None
) -> dict[str, object]:
    block = {"type": "tool_result", "tool_use_id": call_id, "is_error": is_error}
    line: dict[str, object] = {
        "type": "user",
        "timestamp": when,
        "message": {"role": "user", "content": [block]},
    }
    if answers is not None:
        line["toolUseResult"] = {"answers": dict(answers)}
    return line


def write_lines(path: Path, *lines: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    return path


def read_all(transcripts: ModuleType, projects: Path) -> list:
    return list(transcripts.read_sessions(projects))


def read_one(transcripts: ModuleType, projects: Path):
    (session,) = read_all(transcripts, projects)
    return session


# --- prices ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("model", "per_million"),
    [
        pytest.param(OPUS, (4, 5, 8, 0.2, 20), id="opus-5-5"),
        pytest.param("claude-sonnet-5-5", (2, 2.5, 4, 0.1, 10), id="sonnet-5-5"),
        pytest.param("claude-opus-4-8", (5, 6.25, 10, 0.5, 25), id="opus-4-8"),
    ],
)
def test_cost_uses_each_price_and_splits_cache_writes(
    prices: ModuleType, model: str, per_million: tuple[float, float, float, float, float]
) -> None:
    usage = {
        "input_tokens": MILLION,
        "cache_creation_input_tokens": MILLION,
        "cache_creation": {"ephemeral_1h_input_tokens": 400_000},
        "cache_read_input_tokens": MILLION,
        "output_tokens": MILLION,
    }
    plain, write_5m, write_1h, read, output = per_million

    cost = prices.message_cost(model, usage)

    assert cost == pytest.approx(plain + 0.6 * write_5m + 0.4 * write_1h + read + output)


def test_cost_is_the_input_and_output_price_when_nothing_is_cached(prices: ModuleType) -> None:
    usage = {"input_tokens": 500_000, "output_tokens": 250_000}

    assert prices.message_cost(OPUS, usage) == pytest.approx(0.5 * 4 + 0.25 * 20)


def test_one_hour_cache_writes_never_exceed_the_cache_creation_total(prices: ModuleType) -> None:
    usage = {
        "cache_creation_input_tokens": 1_000,
        "cache_creation": {"ephemeral_1h_input_tokens": 5_000},
    }

    assert prices.message_cost(OPUS, usage) == pytest.approx(1_000 * 8 / MILLION)


def test_haiku_costs_more_over_100k_context(prices: ModuleType) -> None:
    at_limit = {"input_tokens": 100_000, "output_tokens": MILLION}
    over_limit = {"input_tokens": 100_001, "output_tokens": MILLION}

    assert prices.message_cost(HAIKU, at_limit) == pytest.approx(0.1 * 0.1 + 0.5)
    assert prices.message_cost(HAIKU, over_limit) == pytest.approx(0.100001 * 0.5 + 2.5)


def test_unknown_model_has_no_price(prices: ModuleType) -> None:
    assert prices.message_cost("claude-future-9", usage_of()) is None


def test_context_is_input_plus_cache_read_plus_cache_creation(prices: ModuleType) -> None:
    usage = {
        "input_tokens": 3,
        "cache_read_input_tokens": 50,
        "cache_creation_input_tokens": 700,
        "output_tokens": 9_000,
    }

    assert prices.context_tokens(usage) == 753


# --- roles ----------------------------------------------------------------------------------------


def write_session(projects: Path, how: str, value: str) -> None:
    folder = projects / "-shop"
    match how:
        case "setting":
            write_lines(
                folder / "main.jsonl",
                {"type": "agent-setting", "agentSetting": value},
                assistant(at(0), "m1"),
            )
        case "meta":
            write_lines(folder / "main" / "subagents" / "agent-7.jsonl", assistant(at(0), "m1"))
            (folder / "main" / "subagents" / "agent-7.meta.json").write_text(
                json.dumps({"agentType": value}), encoding="utf-8"
            )
        case "skill":
            call = tool_use("t1", "Skill", skill=value)
            write_lines(folder / "main.jsonl", assistant(at(0), "m1", call))
        case "command":
            call = tool_use("t1", "Bash", command=value)
            write_lines(folder / "main.jsonl", assistant(at(0), "m1", call))
        case _:
            raise AssertionError(how)


NAMES = {
    "coven:project-manager": "pm",
    "pm": "pm",
    "explorer": "explorer",
    "coven:implementer": "implementer",
    "reviewer": "reviewer",
    "coven:final-reviewer": "final-reviewer",
    "general-purpose": "general-purpose",
    "gm": "gm",
    "coven:mystery-agent": "other",
}


@pytest.mark.parametrize("how", ["setting", "meta"])
@pytest.mark.parametrize(("name", "role"), NAMES.items(), ids=list(NAMES))
def test_role_comes_from_the_agent_setting_or_the_meta_file(
    transcripts: ModuleType, tmp_path: Path, how: str, name: str, role: str
) -> None:
    write_session(tmp_path, how, name)

    assert read_one(transcripts, tmp_path).role == role


@pytest.mark.parametrize(
    ("how", "value", "role"),
    [
        pytest.param("skill", "coven:manager", "gm", id="gm-by-skill"),
        pytest.param("skill", "manager", "gm", id="gm-by-bare-skill"),
        pytest.param("command", "coven pm start --project orders", "gm", id="gm-by-command"),
        pytest.param("skill", "coven:handoff", "other", id="other-skill"),
        pytest.param("command", "ls orders", "other", id="other-command"),
    ],
)
def test_main_session_without_setting_is_gm_when_it_runs_the_manager(
    transcripts: ModuleType, tmp_path: Path, how: str, value: str, role: str
) -> None:
    write_session(tmp_path, how, value)

    assert read_one(transcripts, tmp_path).role == role


def test_agent_setting_wins_over_a_manager_call(transcripts: ModuleType, tmp_path: Path) -> None:
    call = tool_use("t1", "Skill", skill="coven:manager")
    write_lines(
        tmp_path / "-shop" / "main.jsonl",
        {"type": "agent-setting", "agentSetting": "coven:explorer"},
        assistant(at(0), "m1", call),
    )

    assert read_one(transcripts, tmp_path).role == "explorer"


def test_subagent_without_a_meta_file_is_other(transcripts: ModuleType, tmp_path: Path) -> None:
    call = tool_use("t1", "Skill", skill="coven:manager")
    write_lines(
        tmp_path / "-shop" / "main" / "subagents" / "agent-1.jsonl", assistant(at(0), "m1", call)
    )

    assert read_one(transcripts, tmp_path).role == "other"


# --- messages -------------------------------------------------------------------------------------


def test_message_on_several_lines_counts_once_with_its_last_usage(
    transcripts: ModuleType, tmp_path: Path
) -> None:
    write_lines(
        tmp_path / "-shop" / "main.jsonl",
        assistant(at(0), "m1", tool_use("t1", "Bash", command="ls"), usage=usage_of(5)),
        assistant(at(1), "m1", tool_use("t2", "Read", file_path="a"), usage=usage_of(40)),
        assistant(at(2), "m2", usage=usage_of(7)),
    )

    session = read_one(transcripts, tmp_path)

    assert [(m.id, m.usage["output_tokens"], m.model) for m in session.messages] == [
        ("m1", 40, OPUS),
        ("m2", 7, OPUS),
    ]
    assert [call.tool for call in session.calls] == ["Bash", "Read"]
    assert session.messages[0].at.isoformat() == "2026-12-19T10:00:00+00:00"


def test_message_repeated_in_a_resumed_session_belongs_to_the_first(
    transcripts: ModuleType, tmp_path: Path
) -> None:
    folder = tmp_path / "-shop"
    # "a-resumed" sorts first by name but starts later, so "b-original" is read first.
    write_lines(
        folder / "a-resumed.jsonl",
        assistant(at(30), "m1", tool_use("t1", "Bash", command="ls"), usage=usage_of(5)),
        assistant(at(31), "m2", tool_use("t2", "Read", file_path="b"), usage=usage_of(6)),
    )
    write_lines(
        folder / "b-original.jsonl",
        assistant(at(0), "m1", tool_use("t1", "Bash", command="ls"), usage=usage_of(5)),
    )

    original, resumed = read_all(transcripts, tmp_path)

    assert [m.id for m in original.messages] == ["m1"]
    assert [call.tool for call in original.calls] == ["Bash"]
    assert [m.id for m in resumed.messages] == ["m2"]
    assert [call.tool for call in resumed.calls] == ["Read"]


def test_files_are_read_in_the_order_of_their_first_timestamp(
    transcripts: ModuleType, tmp_path: Path
) -> None:
    folder = tmp_path / "-shop"
    write_lines(folder / "a-no-time.jsonl", {"type": "summary"})
    write_lines(
        folder / "b-late.jsonl", {"type": "summary"}, assistant(at(20), "late")
    )  # a line with no timestamp first: the first line that has one counts
    write_lines(folder / "c-early.jsonl", assistant(at(10), "early"))

    sessions = read_all(transcripts, tmp_path)

    assert [[m.id for m in s.messages] for s in sessions] == [["early"], ["late"], []]


def test_nothing_to_read_gives_no_session(transcripts: ModuleType, tmp_path: Path) -> None:
    assert read_all(transcripts, tmp_path / "missing") == []


# --- calls ----------------------------------------------------------------------------------------


def test_call_text_is_what_the_report_classifies(transcripts: ModuleType, tmp_path: Path) -> None:
    write_lines(
        tmp_path / "-shop" / "main.jsonl",
        assistant(
            at(0),
            "m1",
            tool_use("t1", "SendMessage", to="pm", message="Ship order 12"),
            tool_use("t2", "Bash", command="grep -r refund orders"),
            tool_use("t3", "Read", file_path="orders/12.json"),
            tool_use("t4", "Grep", path="orders", pattern="refund"),
            tool_use("t5", "Glob", pattern="*.json"),
            tool_use("t6", "Edit", file_path="orders/12.json", new_string="x" * 1000),
            tool_use("t7", "SendMessage", to="pm", message={"kind": "shutdown"}),
        ),
    )

    texts = [call.text for call in read_one(transcripts, tmp_path).calls]

    assert texts == [
        "Ship order 12",
        "grep -r refund orders",
        "orders/12.json",
        "orders refund",
        "*.json",
        "",
        "",
    ]


def test_result_sets_end_and_failure(transcripts: ModuleType, tmp_path: Path) -> None:
    write_lines(
        tmp_path / "-shop" / "main.jsonl",
        assistant(
            at(0),
            "m1",
            tool_use("ok", "Bash", command="ls"),
            tool_use("bad", "Bash", command="false"),
            tool_use("open", "Bash", command="sleep 9"),
        ),
        tool_result(at(0, 5), "ok"),
        tool_result(at(1, 30), "bad", is_error=True),
        tool_result(at(2), "unknown-call"),
    )

    ok, bad, open_call = read_one(transcripts, tmp_path).calls

    assert (ok.at.second, ok.ended.second, ok.failed) == (0, 5, False)
    assert (bad.ended.minute, bad.ended.second, bad.failed) == (1, 30, True)
    assert (open_call.ended, open_call.failed) == (None, False)


def test_dialog_knows_the_recommended_option_and_the_answer(
    transcripts: ModuleType, tmp_path: Path
) -> None:
    def question(text: str, *labels: str) -> dict[str, object]:
        return {"question": text, "options": [{"label": label} for label in labels]}

    ask = tool_use(
        "q1",
        "AskUserQuestion",
        questions=[
            question("Refund order 12?", "Refund (Recommended)", "Keep"),
            question("Ship order 13?", "Ship now", "Hold (RECOMMENDED)"),
            question("Which carrier?", "Post", "Courier"),
            question("Gift wrap order 14?", "Wrap (recommended)", "Plain"),
        ],
    )
    write_lines(
        tmp_path / "-shop" / "main.jsonl",
        assistant(
            at(0),
            "m1",
            ask,
            tool_use(
                "q2",
                "AskUserQuestion",
                questions=[question("Close the shop?", "Close (Recommended)", "Stay open")],
            ),
        ),
        tool_result(
            at(1),
            "q1",
            answers={
                "Refund order 12?": "Refund (Recommended)",
                "Ship order 13?": "Ship now",
                "Which carrier?": "Whichever you recommend",
            },
        ),
    )
    dialog = transcripts.Dialog

    first, unanswered = read_one(transcripts, tmp_path).calls

    assert first.dialogs == (
        dialog(recommended=True, answered=True, took_recommendation=True),
        dialog(recommended=True, answered=True, took_recommendation=False),
        dialog(recommended=False, answered=True, took_recommendation=False),
        dialog(recommended=True, answered=False, took_recommendation=False),
    )
    assert unanswered.dialogs == (
        dialog(recommended=True, answered=False, took_recommendation=False),
    )


def test_other_tools_have_no_dialogs(transcripts: ModuleType, tmp_path: Path) -> None:
    write_lines(
        tmp_path / "-shop" / "main.jsonl",
        assistant(at(0), "m1", tool_use("t1", "Bash", command="ls", questions=[{"question": "x"}])),
    )

    assert read_one(transcripts, tmp_path).calls[0].dialogs == ()


# --- broken input ---------------------------------------------------------------------------------


def test_broken_lines_are_counted_and_skipped(transcripts: ModuleType, tmp_path: Path) -> None:
    folder = tmp_path / "-shop"
    good = assistant(at(0), "m1", tool_use("t1", "Bash", command="ls"))
    no_usage = {
        "type": "assistant",
        "timestamp": at(1),
        "message": {"id": "m2", "model": OPUS, "content": [tool_use("t2", "Bash", command="ls")]},
    }
    no_time = assistant(at(2), "m3", tool_use("t3", "Bash", command="ls shop"))
    del no_time["timestamp"]
    folder.mkdir(parents=True)
    (folder / "broken.jsonl").write_text(
        "\n".join(
            [
                json.dumps(good),
                json.dumps([1, 2, 3]),
                json.dumps(no_usage),
                json.dumps(no_time),
                "",
                '{"type": "assistant", "message": {"id": "m4", "usa',
            ]
        ),
        encoding="utf-8",
    )
    (folder / "empty.jsonl").write_text("", encoding="utf-8")

    broken, empty = sorted(read_all(transcripts, tmp_path), key=lambda s: s.unread_lines)[::-1]

    assert [m.id for m in broken.messages] == ["m1"]
    assert [call.text for call in broken.calls] == ["ls"]
    assert broken.unread_lines == 4
    assert (empty.messages, empty.calls, empty.unread_lines) == ((), (), 0)


def test_a_line_nested_too_deep_counts_as_one_unread_line(
    transcripts: ModuleType, tmp_path: Path
) -> None:
    folder = tmp_path / "-shop"
    folder.mkdir()
    good = json.dumps(assistant(at(0), "m1"))
    (folder / "main.jsonl").write_text("[" * 100_000 + "\n" + good + "\n", encoding="utf-8")

    session = read_one(transcripts, tmp_path)

    assert [m.id for m in session.messages] == ["m1"]
    assert session.unread_lines == 1


def test_invalid_bytes_do_not_stop_the_read(transcripts: ModuleType, tmp_path: Path) -> None:
    folder = tmp_path / "-shop"
    folder.mkdir()
    good = json.dumps(assistant(at(0), "m1")).encode()
    (folder / "main.jsonl").write_bytes(b"\xff\xfe not json\n" + good + b"\n")

    session = read_one(transcripts, tmp_path)

    assert [m.id for m in session.messages] == ["m1"]
    assert session.unread_lines == 1


def test_a_folder_named_like_a_transcript_counts_as_one_unread_line(
    transcripts: ModuleType, tmp_path: Path
) -> None:
    (tmp_path / "-shop" / "orders.jsonl").mkdir(parents=True)
    write_lines(tmp_path / "-shop" / "main.jsonl", assistant(at(0), "m1"))

    sessions = read_all(transcripts, tmp_path)

    assert [(len(s.messages), s.unread_lines) for s in sessions] == [(1, 0), (0, 1)]


def test_a_file_that_cannot_be_opened_counts_as_one_unread_line(
    transcripts: ModuleType, tmp_path: Path
) -> None:
    locked = write_lines(tmp_path / "-shop" / "locked.jsonl", assistant(at(0), "m1"))
    write_lines(tmp_path / "-shop" / "main.jsonl", assistant(at(1), "m2"))
    locked.chmod(0)
    try:
        sessions = read_all(transcripts, tmp_path)
    finally:
        locked.chmod(0o600)

    assert [([m.id for m in s.messages], s.unread_lines) for s in sessions] == [
        (["m2"], 0),
        ([], 1),
    ]


class _FailsAfterOneLine:
    def __init__(self, first: str) -> None:
        self._first = first

    def __enter__(self) -> "_FailsAfterOneLine":
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def __iter__(self) -> Iterator[str]:
        yield self._first
        raise OSError("input/output error")


def test_a_read_that_fails_half_way_keeps_the_lines_before_it(
    transcripts: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_lines(tmp_path / "-shop" / "main.jsonl", assistant(at(0), "m1"))
    first = path.read_text(encoding="utf-8")
    real_open = Path.open

    def open_path(self: Path, *args: Any, **kwargs: Any) -> Any:
        return _FailsAfterOneLine(first) if self == path else real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_path)

    session = read_one(transcripts, tmp_path)

    assert [m.id for m in session.messages] == ["m1"]
    assert session.unread_lines == 1


def test_a_meta_file_nested_too_deep_gives_role_other(
    transcripts: ModuleType, tmp_path: Path
) -> None:
    subagents = tmp_path / "-shop" / "main" / "subagents"
    write_lines(subagents / "agent-7.jsonl", assistant(at(0), "m1"))
    (subagents / "agent-7.meta.json").write_text("[" * 100_000, encoding="utf-8")

    session = read_one(transcripts, tmp_path)

    assert (session.role, [m.id for m in session.messages]) == ("other", ["m1"])


def test_a_meta_file_that_cannot_be_read_gives_role_other_and_one_unread_line(
    transcripts: ModuleType, tmp_path: Path
) -> None:
    subagents = tmp_path / "-shop" / "main" / "subagents"
    write_lines(subagents / "agent-7.jsonl", assistant(at(0), "m1"))
    (subagents / "agent-7.meta.json").mkdir()

    session = read_one(transcripts, tmp_path)

    assert (session.role, [m.id for m in session.messages], session.unread_lines) == (
        "other",
        ["m1"],
        1,
    )


def test_a_tool_result_without_a_time_counts_as_an_unread_line(
    transcripts: ModuleType, tmp_path: Path
) -> None:
    result = tool_result(at(1), "t1")
    del result["timestamp"]
    write_lines(
        tmp_path / "-shop" / "main.jsonl",
        assistant(at(0), "m1", tool_use("t1", "Bash", command="ls")),
        result,
        {"type": "user", "message": {"role": "user", "content": "hello"}},
    )

    session = read_one(transcripts, tmp_path)

    assert session.unread_lines == 1
    assert session.calls[0].ended is None


def test_roles_are_the_ones_the_report_groups_by(transcripts: ModuleType) -> None:
    assert transcripts.ROLES == (
        "gm",
        "pm",
        "explorer",
        "implementer",
        "reviewer",
        "final-reviewer",
        "general-purpose",
        "other",
    )


def test_projects_folder_is_searched_recursively(transcripts: ModuleType, tmp_path: Path) -> None:
    write_lines(tmp_path / "-shop-a" / "one.jsonl", assistant(at(0), "m1"))
    write_lines(tmp_path / "-shop-b" / "two.jsonl", assistant(at(1), "m2"))

    sessions: Sequence = read_all(transcripts, tmp_path)

    assert [s.messages[0].id for s in sessions] == ["m1", "m2"]
