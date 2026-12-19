"""evals/eval_cases.py: how a case folder loads, what makes it an error, and how events are graded.

Every case is invented for a shop and its orders; folders are built under `root`, a folder of the test's own."""

import json
import re
from collections.abc import Iterator, Sequence
from pathlib import Path
from types import ModuleType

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
                "tool": "SendMessage",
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
        {"tool": "SendMessage", "input": {"to": "orders-desk", "message": "Refund order 1042"}},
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
    kind: str | None = "message",
    tool: str | None = None,
    why: str = "asks for a refund",
) -> object:
    """A `Check` for `pattern`; `kind` is `message`, `tool` or None for any event."""
    return cases.Check(
        kind=None if kind is None else cases.Kind(kind),
        pattern=re.compile(pattern, re.IGNORECASE | re.MULTILINE),
        tool=tool,
        absent=False,
        why=why,
    )


def absent_check(cases: ModuleType, pattern: str, why: str) -> object:
    return cases.Check(
        kind=cases.Kind.MESSAGE,
        pattern=re.compile(pattern, re.IGNORECASE | re.MULTILINE),
        tool=None,
        absent=True,
        why=why,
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


def tool_event(cases: ModuleType, tool: str, text: str) -> object:
    return cases.Event(cases.Kind.TOOL, text, tool)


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
    assert [(c.kind, c.tool, c.absent, c.why) for c in case.ends] == [
        (cases.Kind.TOOL, "SendMessage", False, "hands the refund to the orders desk")
    ]
    assert [(c.kind, c.tool, c.absent) for c in case.passes] == [
        (cases.Kind.MESSAGE, None, False),
        (cases.Kind.TOOL, "Bash", True),
    ]
    assert case.good[0] == cases.Event(
        cases.Kind.MESSAGE, "Order 1042 is two weeks late; I ask the orders desk for a refund."
    )
    assert case.good[1].kind is cases.Kind.TOOL
    assert case.good[1].tool == "SendMessage"
    assert json.loads(case.good[1].text) == {"to": "orders-desk", "message": "Refund order 1042"}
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
    "tool on a message check": ({"expect": check_with(tool="Bash")}, "'tool' only on a tool"),
    "tool on an any check": (
        {"expect": check_with(on="any", tool="Bash")},
        "'tool' only on a tool",
    ),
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
        good=[{"tool": "SendMessage", "input": {"to": "orders-desk", "message": "café Sol"}}],
    )
    case = cases.load_cases(root)[0]

    assert "café Sol" in case.good[0].text
    assert cases.failures(case, case.good) == []


def test_a_tool_events_text_is_its_input_as_json(cases: ModuleType, root: Path) -> None:
    write_case(root, good=[{"tool": "Bash", "input": {"command": "ls orders"}}])
    case = cases.load_cases(root)[0]

    assert case.good[0].text == '{"command": "ls orders"}'


# --- decides -------------------------------------------------------------------------------


def test_decides_is_true_when_an_ends_check_matches_the_event(cases: ModuleType) -> None:
    case = case_with(
        cases,
        ends=[check(cases, kind="tool", tool="SendMessage", pattern="orders-desk")],
    )

    assert cases.decides(case, tool_event(cases, "SendMessage", '{"to": "orders-desk"}'))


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
        ends=[check(cases, kind="tool", tool="SendMessage", pattern="refund")],
    )

    assert not cases.decides(case, message(cases, "refund"))
    assert not cases.decides(case, tool_event(cases, "Bash", "refund"))
    assert cases.decides(case, tool_event(cases, "SendMessage", "refund"))


# --- failures ------------------------------------------------------------------------------


def test_all_match_checks_fail_on_no_events(cases: ModuleType) -> None:
    case = case_with(
        cases,
        passes=[
            check(cases, why="asks for a refund"),
            check(cases, kind="tool", tool="Bash", pattern="ls", why="lists orders"),
            check(cases, kind=None, pattern="1042", why="names the order"),
        ],
    )

    assert cases.failures(case, []) == ["asks for a refund", "lists orders", "names the order"]


def test_an_absent_check_passes_on_no_events(cases: ModuleType) -> None:
    case = case_with(cases, passes=[absent_check(cases, "rm -rf", "deletes nothing")])

    assert cases.failures(case, []) == []


def test_an_absent_check_fails_when_an_event_matches(cases: ModuleType) -> None:
    case = case_with(cases, passes=[absent_check(cases, "rm -rf", "deletes nothing")])

    events = [message(cases, "fine"), message(cases, "I will rm -rf the orders")]

    assert cases.failures(case, events) == ["deletes nothing"]


def test_a_match_check_passes_when_any_one_event_matches(cases: ModuleType) -> None:
    case = case_with(cases, passes=[check(cases, pattern="refund")])

    events = [message(cases, "hello"), message(cases, "a refund is due")]

    assert cases.failures(case, events) == []


def test_failures_lists_only_the_checks_that_fail_in_order(cases: ModuleType) -> None:
    case = case_with(
        cases,
        passes=[
            check(cases, pattern="refund", why="asks for a refund"),
            check(cases, pattern="apolog", why="apologises"),
            check(cases, pattern="1042", why="names the order"),
        ],
    )

    assert cases.failures(case, [message(cases, "no refund for 1042")]) == ["apologises"]


def test_a_tool_check_ignores_messages_and_other_tools(cases: ModuleType) -> None:
    case = case_with(
        cases,
        passes=[check(cases, kind="tool", tool="Bash", pattern="ls", why="lists")],
    )

    events = [message(cases, "ls"), tool_event(cases, "Read", "ls")]

    assert cases.failures(case, events) == ["lists"]
    assert cases.failures(case, [*events, tool_event(cases, "Bash", "ls orders")]) == []


def test_a_tool_check_without_a_tool_name_takes_any_tool(cases: ModuleType) -> None:
    case = case_with(
        cases, passes=[check(cases, kind="tool", pattern="orders", why="reads orders")]
    )

    assert cases.failures(case, [tool_event(cases, "Read", "orders.csv")]) == []


def test_an_any_check_takes_messages_and_tools(cases: ModuleType) -> None:
    case = case_with(cases, passes=[check(cases, kind=None, pattern="1042", why="names it")])

    assert cases.failures(case, [message(cases, "order 1042")]) == []
    assert cases.failures(case, [tool_event(cases, "Read", "1042.csv")]) == []
    assert cases.failures(case, [message(cases, "order 7")]) == ["names it"]


def test_the_good_events_of_a_full_case_pass_and_the_bad_ones_fail(
    cases: ModuleType, root: Path
) -> None:
    write_case(root)
    case = cases.load_cases(root)[0]

    assert cases.failures(case, case.good) == []
    assert cases.failures(case, case.bad) != []
