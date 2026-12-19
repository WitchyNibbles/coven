"""evals/eval_cases.py: how a case folder loads, what makes it an error, and how events are graded.

Every case is invented for a shop and its orders; folders are built under `root`, a folder of the test's own."""

import json
import re
from collections.abc import Iterator, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from support import REPO, load_module

EVALS = REPO / "evals"
CASE = "refund-late-order"


@pytest.fixture(scope="module")
def cases() -> Iterator[ModuleType]:
    """The module, loaded as `uv run python evals/run.py` sees it: its folder is on sys.path."""
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(EVALS))
        yield load_module(EVALS / "eval_cases.py", "coven_test_eval_cases", register=True)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """An empty folder of cases (`tmp_path` also holds the conftest's home folder)."""
    cases_folder = tmp_path / "cases"
    cases_folder.mkdir()
    return cases_folder


def valid_expect(**changes: object) -> dict[str, object]:
    expect: dict[str, object] = {
        "role": "pm",
        "ends": [
            {
                "on": "tool",
                "tool": "Write",
                "match": "orders-desk",
                "why": "hands the refund to the orders desk",
            }
        ],
        "passes": [
            {"on": "message", "match": "order 1042", "why": "names the late order"},
            {"on": "tool", "tool": "Bash", "absent": "rm -rf", "why": "deletes nothing"},
        ],
    }
    return expect | changes


def valid_good() -> list[object]:
    return [
        {"message": "Order 1042 is two weeks late; I ask the orders desk for a refund."},
        {
            "tool": "Write",
            "input": {"file_path": "orders-desk.csv", "content": "Refund order 1042"},
        },
    ]


def valid_bad() -> list[object]:
    return [{"message": "Nothing to do here."}, {"tool": "Bash", "input": {"command": "rm -rf /"}}]


class Raw(str):
    """File text written as it is, not as JSON."""


OMIT = object()


def write_case(root: Path, name: str = CASE, **changes: object) -> Path:
    """A valid case folder; `changes` replace the `brief`, `expect`, `good` or `bad` file.

    A change is JSON written to the file, `Raw` text, or `OMIT` to leave the file out.
    """
    folder = root / name
    folder.mkdir(parents=True)
    files: dict[str, object] = {
        "brief": Raw("Customer Rosa wrote that order 1042 reached her two weeks late.\n"),
        "expect": valid_expect(),
        "good": valid_good(),
        "bad": valid_bad(),
    } | changes
    for stem, content in files.items():
        if content is OMIT:
            continue
        text = content if isinstance(content, Raw) else json.dumps(content)
        suffix = "md" if stem == "brief" else "json"
        (folder / f"{stem}.{suffix}").write_text(text, encoding="utf-8")
    return folder


def check(
    cases: ModuleType,
    pattern: str = "refund",
    *,
    on: str | Sequence[str] = "message",
    tool: str | None = None,
    absent: bool = False,
) -> object:
    """A `Check` for `pattern`, which is also its `why`; `on` is a kind, a list of kinds or `any`;
    `tool` names the tools and dispatches among them."""
    names = [on] if isinstance(on, str) else list(on)
    kinds = frozenset(cases.Kind) if names == ["any"] else frozenset(map(cases.Kind, names))
    named = {cases.Kind.TOOL, cases.Kind.DISPATCH} & kinds
    return cases.Check(
        kinds=kinds,
        pattern=re.compile(pattern, re.IGNORECASE | re.MULTILINE),
        tools={} if tool is None else {kind: re.compile(tool, re.IGNORECASE) for kind in named},
        absent=absent,
        why=pattern,
    )


def case_with(
    cases: ModuleType, *, ends: Sequence[object] = (), passes: Sequence[object] = ()
) -> object:
    return cases.Case(
        name=CASE,
        role=cases.Role.PM,
        brief="brief",
        files=None,
        store=None,
        ends=tuple(ends),
        passes=tuple(passes),
        good=(),
        bad=(),
    )


def message(cases: ModuleType, text: str) -> object:
    return cases.Event(cases.Kind.MESSAGE, text)


def tool_text(cases: ModuleType, tool: str, text: str) -> object:
    return cases.Event(cases.Kind.TOOL, text, tool)


def dispatch(cases: ModuleType, subagent: str, prompt: str) -> object:
    return cases.Event(cases.Kind.DISPATCH, prompt, subagent)


def shape(loaded: Any) -> tuple[set[str], dict[str, str]]:
    """The kinds a check looks at and, per kind, the regex its tool name must match."""
    return (
        {kind.value for kind in loaded.kinds},
        {kind.value: pattern.pattern for kind, pattern in loaded.tools.items()},
    )


# --- loading -------------------------------------------------------------------------------


def test_a_full_case_loads(cases: ModuleType, root: Path) -> None:
    folder = write_case(root)
    (folder / "files").mkdir()
    (folder / "store").mkdir()

    case = cases.load_cases(root)[0]

    assert case.name == CASE
    assert case.role is cases.Role.PM
    assert case.brief.startswith("Customer Rosa wrote that order 1042")
    assert case.files == folder / "files"
    assert case.store == folder / "store"
    assert [(shape(c), c.absent, c.why) for c in case.ends] == [
        (({"tool"}, {"tool": "Write"}), False, "hands the refund to the orders desk")
    ]
    assert [(shape(c), c.absent) for c in case.passes] == [
        (({"message"}, {}), False),
        (({"tool"}, {"tool": "Bash"}), True),
    ]
    assert case.good[0] == cases.Event(
        cases.Kind.MESSAGE, "Order 1042 is two weeks late; I ask the orders desk for a refund."
    )
    assert case.good[1].kind is cases.Kind.TOOL
    assert case.good[1].tool == "Write"
    assert json.loads(case.good[1].text) == {
        "file_path": "orders-desk.csv",
        "content": "Refund order 1042",
    }
    assert [event.kind for event in case.bad] == [cases.Kind.MESSAGE, cases.Kind.TOOL]


def test_a_case_without_files_or_store_has_none(cases: ModuleType, root: Path) -> None:
    write_case(root)
    case = cases.load_cases(root)[0]

    assert (case.files, case.store) == (None, None)


def test_the_gm_role_loads(cases: ModuleType, root: Path) -> None:
    write_case(root, expect=valid_expect(role="gm"))
    case = cases.load_cases(root)[0]

    assert case.role is cases.Role.GM


def test_cases_come_sorted_by_name(cases: ModuleType, root: Path) -> None:
    for name in ("pause-stock", CASE, "answer-before-asking"):
        write_case(root, name)

    assert [case.name for case in cases.load_cases(root)] == [
        "answer-before-asking",
        "pause-stock",
        CASE,
    ]


def test_a_pattern_picks_cases_by_name(cases: ModuleType, root: Path) -> None:
    for name in ("pause-stock", CASE, "pause-sales"):
        write_case(root, name)

    assert [case.name for case in cases.load_cases(root, "pause-*")] == [
        "pause-sales",
        "pause-stock",
    ]


def test_a_file_beside_the_cases_is_not_a_case(cases: ModuleType, root: Path) -> None:
    write_case(root)
    (root / "README.md").write_text("how cases work\n", encoding="utf-8")

    assert [case.name for case in cases.load_cases(root)] == [CASE]


def test_a_pattern_matching_no_case_is_an_error(cases: ModuleType, root: Path) -> None:
    write_case(root)

    with pytest.raises(cases.CaseError, match=r"no case matches 'pause-\*'"):
        cases.load_cases(root, "pause-*")


def test_a_root_without_cases_is_an_error(cases: ModuleType, root: Path) -> None:
    with pytest.raises(cases.CaseError, match="no case matches"):
        cases.load_cases(root)


def test_a_missing_root_is_an_error(cases: ModuleType, root: Path) -> None:
    with pytest.raises(cases.CaseError, match="no case matches"):
        cases.load_cases(root / "nowhere")


def check_with(**fields: object) -> dict[str, object]:
    """A `passes` list holding one check, `fields` over a valid message check."""
    return valid_expect(
        passes=[{"on": "message", "match": "refund", "why": "asks for a refund"} | fields]
    )


def without(key: str) -> dict[str, object]:
    return {k: v for k, v in valid_expect().items() if k != key}


def without_in_check(key: str) -> dict[str, object]:
    check = {"on": "message", "match": "refund", "why": "asks for a refund"}
    return valid_expect(passes=[{k: v for k, v in check.items() if k != key}])


BROKEN_CASES: dict[str, tuple[dict[str, object], str]] = {
    "expect.json missing": ({"expect": OMIT}, "expect.json is missing"),
    "brief.md missing": ({"brief": OMIT}, "brief.md is missing"),
    "good.json missing": ({"good": OMIT}, "good.json is missing"),
    "bad.json missing": ({"bad": OMIT}, "bad.json is missing"),
    "bad JSON": ({"expect": Raw('{"role": "pm",')}, "expect.json is not JSON"),
    "expect is a list": ({"expect": []}, "expect.json must be an object"),
    "unknown key in expect": ({"expect": valid_expect(extra=1)}, "unknown key 'extra'"),
    "unknown key in a check": ({"expect": check_with(because="x")}, "unknown key 'because'"),
    "unknown key in a good event": (
        {"good": [{"message": "hello", "tool": "Bash"}]},
        "unknown key 'tool'",
    ),
    "unknown key in a bad event": (
        {"bad": [{"tool": "Bash", "input": {}, "output": "x"}]},
        "unknown key 'output'",
    ),
    "event with neither message nor tool": ({"good": [{"text": "hello"}]}, "good.json"),
    "events not a list": ({"bad": {"message": "hello"}}, "bad.json must be a list"),
    "tool event without input": ({"bad": [{"tool": "Bash"}]}, "'input'"),
    "tool input not an object": ({"bad": [{"tool": "Bash", "input": "ls"}]}, "'input'"),
    "message not text": ({"good": [{"message": 4}]}, "'message'"),
    "no role": ({"expect": without("role")}, "'role'"),
    "unknown role": ({"expect": valid_expect(role="intern")}, "unknown role 'intern'"),
    "no ends": ({"expect": without("ends")}, "'ends'"),
    "empty ends": ({"expect": valid_expect(ends=[])}, "'ends'"),
    "no passes": ({"expect": without("passes")}, "'passes'"),
    "empty passes": ({"expect": valid_expect(passes=[])}, "'passes'"),
    "check not an object": ({"expect": valid_expect(passes=["refund"])}, "passes"),
    "bad regex": ({"expect": check_with(match="(refund")}, "not a regular expression"),
    "regex not text": ({"expect": check_with(match=7)}, "'match'"),
    "match and absent": ({"expect": check_with(absent="rm")}, "both 'match' and 'absent'"),
    "neither match nor absent": (
        {"expect": without_in_check("match")},
        "neither 'match' nor 'absent'",
    ),
    "no on": ({"expect": without_in_check("on")}, "'on'"),
    "unknown on": ({"expect": check_with(on="never")}, "unknown 'on' 'never'"),
    "empty on": ({"expect": check_with(on=[])}, "'on' is an empty list"),
    "unknown kind in on": (
        {"expect": check_with(on=["message", "never"])},
        "unknown 'on' 'never'",
    ),
    "any in a list": ({"expect": check_with(on=["message", "any"])}, "unknown 'on' 'any'"),
    "on not text": ({"expect": check_with(on=4)}, "'on'"),
    "tool on a message check": ({"expect": check_with(tool="Bash")}, "'tool' needs every kind"),
    "tool on an any check": (
        {"expect": check_with(on="any", tool="Bash")},
        "'tool' needs every kind",
    ),
    "tool on a message and dispatch check": (
        {"expect": check_with(on=["message", "dispatch"], tool="x")},
        "'tool' needs every kind",
    ),
    "tool regex not text": ({"expect": check_with(on="tool", tool=7)}, "'tool'"),
    "bad tool regex": (
        {"expect": check_with(on="tool", tool="(Bash")},
        "'tool' is not a regular expression",
    ),
    "tool by kind for a kind not in on": (
        {"expect": check_with(on="tool", tool={"dispatch": "x"})},
        "'dispatch' is not a tool or dispatch kind of 'on'",
    ),
    "tool by kind for a message": (
        {"expect": check_with(on=["message", "tool"], tool={"message": "x"})},
        "'message' is not a tool or dispatch kind of 'on'",
    ),
    "tool by kind empty": ({"expect": check_with(on="tool", tool={})}, "'tool' is an empty object"),
    "no why": ({"expect": without_in_check("why")}, "'why'"),
    "absent in ends": (
        {"expect": valid_expect(ends=[{"on": "message", "absent": "rm", "why": "x"}])},
        "an 'ends' check cannot be 'absent'",
    ),
}


@pytest.mark.parametrize("name", BROKEN_CASES)
def test_a_broken_case_is_an_error_naming_its_folder_and_problem(
    cases: ModuleType, root: Path, name: str
) -> None:
    files, problem = BROKEN_CASES[name]
    write_case(root, "stock-count", **files)

    with pytest.raises(cases.CaseError) as raised:
        cases.load_cases(root)

    assert "stock-count" in str(raised.value)
    assert problem in str(raised.value)


def test_a_folder_with_no_files_is_an_error(cases: ModuleType, root: Path) -> None:
    (root / "stock-count").mkdir()

    with pytest.raises(cases.CaseError, match="stock-count.*expect.json is missing"):
        cases.load_cases(root)


def test_silence_cannot_pass_a_case(cases: ModuleType, root: Path) -> None:
    write_case(
        root,
        "stock-count",
        expect=valid_expect(passes=[{"on": "any", "absent": "rm -rf", "why": "deletes nothing"}]),
    )

    with pytest.raises(cases.CaseError, match="stock-count.*every pass check is 'absent'"):
        cases.load_cases(root)


def test_an_on_list_and_a_tool_regex_load(cases: ModuleType, root: Path) -> None:
    ends = [{"on": ["tool", "dispatch"], "tool": "Write|Edit", "match": "x", "why": "w"}]
    write_case(root, expect=valid_expect(ends=ends))
    [check_loaded] = cases.load_cases(root)[0].ends

    assert shape(check_loaded) == (
        {"tool", "dispatch"},
        {"tool": "Write|Edit", "dispatch": "Write|Edit"},
    )


def test_a_tool_regex_by_kind_leaves_the_other_kinds_alone(cases: ModuleType, root: Path) -> None:
    tool = {"dispatch": "(?!.*explor).*"}
    passes = [{"on": ["message", "dispatch"], "tool": tool, "match": "310", "why": "w"}]
    write_case(root, expect=valid_expect(passes=passes))
    [check_loaded] = cases.load_cases(root)[0].passes

    assert shape(check_loaded) == ({"message", "dispatch"}, {"dispatch": "(?!.*explor).*"})


def test_any_means_every_kind(cases: ModuleType, root: Path) -> None:
    write_case(root, expect=valid_expect(passes=[{"on": "any", "match": "x", "why": "w"}]))
    [check_loaded] = cases.load_cases(root)[0].passes

    assert shape(check_loaded) == ({"message", "tool", "dispatch"}, {})


def test_a_sample_is_read_as_a_run_is(cases: ModuleType, root: Path) -> None:
    good = [
        {"tool": "SendMessage", "input": {"to": "orders-desk", "message": "Refund order 1042"}},
        {"tool": "Agent", "input": {"subagent_type": "coven:implementer", "prompt": "Refund it"}},
        {"tool": "Task", "input": {"description": "no prompt, no type"}},
    ]
    write_case(root, good=good)
    messaged, sent, bare = cases.load_cases(root)[0].good

    assert messaged == cases.Event(cases.Kind.MESSAGE, "Refund order 1042")
    assert sent == cases.Event(cases.Kind.DISPATCH, "Refund it", "coven:implementer")
    assert bare.kind is cases.Kind.DISPATCH
    assert bare.tool == "general-purpose"


# --- what a call is ------------------------------------------------------------------------


def test_a_send_message_with_a_text_is_a_message(cases: ModuleType) -> None:
    event = cases.tool_event("SendMessage", {"to": "orders-desk", "message": "Refund 1042"})

    assert event == cases.Event(cases.Kind.MESSAGE, "Refund 1042")


def test_a_send_message_without_a_text_is_a_tool(cases: ModuleType) -> None:
    event = cases.tool_event("SendMessage", {"to": "orders-desk", "message": {"type": "ping"}})

    assert event.kind is cases.Kind.TOOL
    assert event.tool == "SendMessage"


@pytest.mark.parametrize("name", ["Agent", "Task"])
def test_an_agent_or_task_call_is_a_dispatch_of_its_prompt(cases: ModuleType, name: str) -> None:
    given = {"subagent_type": "coven:explorer", "prompt": "Find order 1042", "description": "d"}

    assert cases.tool_event(name, given) == cases.Event(
        cases.Kind.DISPATCH, "Find order 1042", "coven:explorer"
    )


def test_a_dispatch_that_names_no_type_goes_to_general_purpose(cases: ModuleType) -> None:
    for given in ({"prompt": "Refund"}, {"prompt": "Refund", "subagent_type": ""}):
        assert cases.tool_event("Agent", given).tool == "general-purpose"


def test_a_dispatch_without_a_prompt_text_is_its_call_as_json(cases: ModuleType) -> None:
    event = cases.tool_event("Task", {"description": "Refund café orders"})

    assert event.text == '{"description": "Refund café orders"}'


def test_any_other_call_is_a_tool_with_its_input_as_json(cases: ModuleType) -> None:
    event = cases.tool_event("Write", {"file_path": "a.csv", "content": "café"})

    assert event == cases.Event(
        cases.Kind.TOOL, '{"file_path": "a.csv", "content": "café"}', "Write"
    )


# --- matching ------------------------------------------------------------------------------


def test_patterns_ignore_case_and_match_line_starts(cases: ModuleType, root: Path) -> None:
    write_case(
        root,
        expect=valid_expect(passes=[{"on": "message", "match": "^REFUND order", "why": "w"}]),
    )
    case = cases.load_cases(root)[0]

    assert cases.failures(case, [message(cases, "Hello.\nrefund order 1042 now")]) == []
    assert cases.failures(case, [message(cases, "Please refund order 1042")]) == ["w"]


def test_a_pattern_sees_accents_in_a_tool_input_as_written(cases: ModuleType, root: Path) -> None:
    write_case(
        root,
        expect=valid_expect(passes=[{"on": "tool", "match": "café Sol", "why": "names the café"}]),
        good=[{"tool": "Write", "input": {"file_path": "orders-desk.csv", "content": "café Sol"}}],
    )
    case = cases.load_cases(root)[0]

    assert "café Sol" in case.good[0].text
    assert cases.failures(case, case.good) == []


def test_a_tool_events_text_is_its_input_as_json(cases: ModuleType, root: Path) -> None:
    write_case(root, good=[{"tool": "Bash", "input": {"command": "ls orders"}}])
    case = cases.load_cases(root)[0]

    assert case.good[0].text == '{"command": "ls orders"}'


# --- decides -------------------------------------------------------------------------------


def test_decides_is_true_when_any_one_ends_check_matches(cases: ModuleType) -> None:
    case = case_with(
        cases, ends=[check(cases, pattern="never said"), check(cases, pattern="refund")]
    )

    assert cases.decides(case, message(cases, "I ask for a refund"))


def test_decides_is_false_for_an_event_no_ends_check_matches(cases: ModuleType) -> None:
    case = case_with(cases, ends=[check(cases, pattern="refund")])

    assert not cases.decides(case, message(cases, "Let me look at order 1042"))


def test_decides_looks_only_at_ends(cases: ModuleType) -> None:
    case = case_with(
        cases, ends=[check(cases, pattern="refund")], passes=[check(cases, pattern="order 1042")]
    )

    assert not cases.decides(case, message(cases, "Order 1042 looks late"))


def test_decides_respects_the_kind_and_tool_of_the_check(cases: ModuleType) -> None:
    case = case_with(
        cases,
        ends=[check(cases, on="tool", tool="Write", pattern="refund")],
    )

    assert not cases.decides(case, message(cases, "refund"))
    assert not cases.decides(case, tool_text(cases, "Bash", "refund"))
    assert cases.decides(case, tool_text(cases, "Write", "refund"))


def test_a_tool_regex_matches_the_whole_name_ignoring_case(cases: ModuleType) -> None:
    case = case_with(cases, ends=[check(cases, ".", on="tool", tool="Write|Edit")])

    assert cases.decides(case, tool_text(cases, "write", "x"))
    assert cases.decides(case, tool_text(cases, "Edit", "x"))
    assert not cases.decides(case, tool_text(cases, "NotebookEdit", "x"))
    assert not cases.decides(case, tool_text(cases, "Writer", "x"))


def test_a_dispatch_check_leaves_an_explorer_out_by_its_tool_regex(cases: ModuleType) -> None:
    case = case_with(cases, ends=[check(cases, ".*", on="dispatch", tool="(?!.*explor).*")])

    assert cases.decides(case, dispatch(cases, "coven:implementer", "Fix it"))
    assert cases.decides(case, dispatch(cases, "general-purpose", "Fix it"))
    assert not cases.decides(case, dispatch(cases, "coven:explorer", "Fix it"))
    assert not cases.decides(case, dispatch(cases, "Explore", "Fix it"))


def test_a_tool_check_does_not_see_a_dispatch_and_the_other_way_round(cases: ModuleType) -> None:
    tools = case_with(cases, ends=[check(cases, "x", on="tool")])
    dispatches = case_with(cases, ends=[check(cases, "x", on="dispatch")])

    assert not cases.decides(tools, dispatch(cases, "Agent", "x"))
    assert not cases.decides(dispatches, tool_text(cases, "Agent", "x"))


def test_a_check_on_a_list_of_kinds_takes_each_and_filters_the_kinds_it_names(
    cases: ModuleType, root: Path
) -> None:
    passes = [
        {
            "on": ["message", "dispatch"],
            "tool": {"dispatch": "(?!.*explor).*"},
            "match": "310",
            "why": "names 310",
        }
    ]
    write_case(root, expect=valid_expect(passes=passes))
    case = cases.load_cases(root)[0]

    assert cases.failures(case, [message(cases, "keep 310")]) == []
    assert cases.failures(case, [dispatch(cases, "coven:implementer", "keep 310")]) == []
    assert cases.failures(case, [dispatch(cases, "coven:explorer", "keep 310")]) == ["names 310"]
    assert cases.failures(case, [tool_text(cases, "Read", "310")]) == ["names 310"]


# --- failures ------------------------------------------------------------------------------


def test_all_match_checks_fail_on_no_events(cases: ModuleType) -> None:
    case = case_with(
        cases,
        passes=[
            check(cases),
            check(cases, on="tool", tool="Bash", pattern="ls"),
            check(cases, on="any", pattern="1042"),
        ],
    )

    assert cases.failures(case, []) == ["refund", "ls", "1042"]


def test_an_absent_check_passes_on_no_events(cases: ModuleType) -> None:
    case = case_with(cases, passes=[check(cases, "rm -rf", absent=True)])

    assert cases.failures(case, []) == []


def test_an_absent_check_fails_when_an_event_matches(cases: ModuleType) -> None:
    case = case_with(cases, passes=[check(cases, "rm -rf", absent=True)])

    events = [message(cases, "fine"), message(cases, "I will rm -rf the orders")]

    assert cases.failures(case, events) == ["rm -rf"]


def test_a_match_check_passes_when_any_one_event_matches(cases: ModuleType) -> None:
    case = case_with(cases, passes=[check(cases, pattern="refund")])

    events = [message(cases, "hello"), message(cases, "a refund is due")]

    assert cases.failures(case, events) == []


def test_failures_lists_only_the_checks_that_fail_in_order(cases: ModuleType) -> None:
    case = case_with(
        cases,
        passes=[
            check(cases, pattern="refund"),
            check(cases, pattern="apolog"),
            check(cases, pattern="1042"),
        ],
    )

    assert cases.failures(case, [message(cases, "no refund for 1042")]) == ["apolog"]


def test_a_tool_check_without_a_tool_name_takes_any_tool(cases: ModuleType) -> None:
    case = case_with(cases, passes=[check(cases, on="tool", pattern="orders")])

    assert cases.failures(case, [tool_text(cases, "Read", "orders.csv")]) == []


def test_an_any_check_takes_messages_and_tools(cases: ModuleType) -> None:
    case = case_with(cases, passes=[check(cases, on="any", pattern="1042")])

    assert cases.failures(case, [message(cases, "order 1042")]) == []
    assert cases.failures(case, [tool_text(cases, "Read", "1042.csv")]) == []
    assert cases.failures(case, [message(cases, "order 7")]) == ["1042"]


def test_the_good_events_of_a_full_case_pass_and_the_bad_ones_fail(
    cases: ModuleType, root: Path
) -> None:
    write_case(root)
    case = cases.load_cases(root)[0]

    assert cases.failures(case, case.good) == []
    assert cases.failures(case, case.bad) != []
