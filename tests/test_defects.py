"""The list of known defects (`systems/defects.md`), the `defects:` lines of a step file, and the
comparison that decides whether a step may be approved. Every system here is invented."""

import json
import time

import pytest

from coven import defects
from coven.defects import Defect, Statement
from coven.errors import CovenError

FRONT_MATTER = "---\nname: defects\ndescription: Defects found in the shop\n---\n"
LONG = 10**6
GOOD = "- D12 | open | orders-db | 2026-12-11 | shop/2 | Two active rules both match customer 204."


def entry(
    ident: str = "D1",
    state: str = "open",
    systems: str = "orders-db",
    text: str = "A defect.",
) -> str:
    return f"- {ident} | {state} | {systems} | 2026-12-11 | shop/2 | {text}"


def listed_of(*lines: str) -> dict[str, Defect]:
    return defects.parse_list("\n".join(lines) + "\n")


# --- the list ---


def test_a_list_line_gives_its_six_fields() -> None:
    assert defects.parse_list(GOOD) == {
        "D12": Defect(
            "D12",
            "open",
            ("orders-db",),
            "2026-12-11",
            "shop/2",
            "Two active rules both match customer 204.",
        )
    }


@pytest.mark.parametrize(
    ("line", "systems"),
    [
        (GOOD.replace("orders-db", "orders-db, audit-db"), ("orders-db", "audit-db")),
        (GOOD.replace("orders-db", "orders-db,audit-db"), ("orders-db", "audit-db")),
    ],
    ids=["comma-space", "comma"],
)
def test_a_defect_may_name_several_systems(line: str, systems: tuple[str, ...]) -> None:
    assert defects.parse_list(line)["D12"].systems == systems


def test_the_fields_may_be_separated_with_or_without_spaces() -> None:
    tight = "- D12|open|orders-db|2026-12-11|shop/2|Two active rules both match customer 204."
    assert defects.parse_list(tight) == defects.parse_list(GOOD)


def test_the_sixth_field_takes_the_rest_of_the_line_pipes_included() -> None:
    line = GOOD.replace("Two active", "a | b || c | Two active")
    assert (
        defects.parse_list(line)["D12"].text
        == "a | b || c | Two active rules both match customer 204."
    )


@pytest.mark.parametrize(
    "state", ["open", "accepted 2026-12-20", "fixed", "fixed 2026-12-18"], ids=str
)
def test_each_state_is_read(state: str) -> None:
    assert defects.parse_list(entry(state=state))["D1"].state == state


def test_crlf_line_ends_are_read_like_lf() -> None:
    crlf = FRONT_MATTER.replace("\n", "\r\n") + GOOD + "\r\n" + entry("D2") + "\r\n"
    assert list(defects.parse_list(crlf)) == ["D12", "D2"]
    assert defects.parse_list(crlf)["D12"].text.endswith("customer 204.")


def test_a_byte_order_mark_before_the_front_matter_is_skipped() -> None:
    assert list(defects.parse_list("\ufeff" + FRONT_MATTER + GOOD + "\n")) == ["D12"]


def test_a_byte_order_mark_before_a_list_with_no_front_matter_is_skipped() -> None:
    assert list(defects.parse_list("\ufeff" + GOOD + "\n")) == ["D12"]


def test_front_matter_and_prose_are_skipped() -> None:
    text = (
        FRONT_MATTER
        + "# Defects\n\nOne line each: id, state, systems.\n**Note** the rule below.\n\n"
        + GOOD
        + "\n\n---\nDefects with no number are not listed here.\n"
    )
    assert list(defects.parse_list(text)) == ["D12"]


def test_prose_that_is_not_shaped_like_a_defect_stays_prose() -> None:
    text = "The D1 rule is old.\nUse | to split the fields.\nSee the D list | below\nDx | y\n"
    assert defects.parse_list(text) == {}


def test_an_empty_list_has_no_defects() -> None:
    assert defects.parse_list("") == {}
    assert defects.parse_list(FRONT_MATTER + "Nothing found yet.\n") == {}


def test_front_matter_that_is_not_closed_is_an_error() -> None:
    with pytest.raises(CovenError, match="front matter"):
        defects.parse_list("---\nname: defects\n" + GOOD + "\n")


@pytest.mark.parametrize(
    "bad",
    [
        "- D3 | open | orders-db | 2026-12-11 | shop/2",
        "- D3 | open | | 2026-12-11 | shop/2 | text",
        "- D3 | open | orders-db | 2026-12-11 | shop/2 |",
        "- D3 | open | orders-db, | 2026-12-11 | shop/2 | text",
        "- D0 | open | orders-db | 2026-12-11 | shop/2 | text",
        "- D03 | open | orders-db | 2026-12-11 | shop/2 | text",
        "- d3 | open | orders-db | 2026-12-11 | shop/2 | text",
        "- D3 | stuck | orders-db | 2026-12-11 | shop/2 | text",
        "- D3 | accepted | orders-db | 2026-12-11 | shop/2 | text",
        "- D3 | accepted 2026-02-30 | orders-db | 2026-12-11 | shop/2 | text",
        "- D3 | open | orders-db | 2026-02-30 | shop/2 | text",
        "- D3 | open | orders-db | 11.12.2026 | shop/2 | text",
        "- D3 | open | orders-db | 2026-12-11 | shop | text",
        "- D3 | open | orders-db | 2026-12-11 | /2 | text",
        "* D3 | open | orders-db | 2026-12-11 | shop/2 | text",
        "D3 | open | orders-db | 2026-12-11 | shop/2 | text",
        "  - D3 | open | orders-db | 2026-12-11 | shop/2 | text",
        "- Notes on the list",
        "-",
        "-D1 | open | orders-db | 2026-12-11 | shop/2 | text",
        "1. D1 | open | orders-db | 2026-12-11 | shop/2 | text",
        "> - D1 | open | orders-db | 2026-12-11 | shop/2 | text",
        "**D1** | open | orders-db | 2026-12-11 | shop/2 | text",
        "d1 | open | orders-db | 2026-12-11 | shop/2 | text",
        "D1 open orders-db 2026-12-11 shop/2 text",
    ],
    ids=[
        "missing-field",
        "empty-system",
        "empty-text",
        "empty-second-system",
        "D0",
        "leading-zero",
        "lowercase-d",
        "unknown-state",
        "accepted-without-date",
        "accepted-impossible-date",
        "impossible-date",
        "date-form",
        "task-without-slash",
        "task-without-project",
        "star-bullet",
        "no-bullet",
        "indented",
        "bullet-prose",
        "bare-bullet",
        "bullet-without-space",
        "numbered",
        "quoted",
        "bold-id",
        "lowercase-id-with-pipe",
        "id-without-pipes",
    ],
)
def test_a_line_it_cannot_read_is_an_error_with_its_number(bad: str) -> None:
    text = FRONT_MATTER + "prose\n" + GOOD + "\n" + bad + "\n"
    with pytest.raises(CovenError, match=r"line 7\b") as caught:
        defects.parse_list(text)
    assert json.dumps(bad) in str(caught.value)


@pytest.mark.parametrize(
    "line",
    [
        "- D1 | fixed 2026-12-18 | orders-db | 2026-12-11 | shop/2 | twice.- D2 | open | orders-db"
        " | 2026-12-11 | shop/2 | text",
        "- D1 | open | orders-db | 2026-12-11 | shop/2 | text - D2 | open | orders-db | 2026-12-11"
        " | shop/2 | text",
        "- D1 | open | orders-db | 2026-12-11 | shop/2 | twice- D2 | accepted 2026-12-20 |"
        " orders-db | 2026-12-11 | shop/2 | text",
        "- D1 | open | orders-db | 2026-12-11 | shop/2 | twice.-D2|fixed|orders-db|2026-12-11|shop/2|x",
        "- D1 | open | orders-db | 2026-12-11 | shop/2 | twice. - d2 | OPEN | orders-db | 2026-12-11"
        " | shop/2 | text",
        "- D1 | open | orders-db | 2026-12-11 | shop/2 | twice.- D2 | fixed 11.12.2026 | orders-db"
        " | 2026-12-11 | shop/2 | text",
        "- D1 | open | orders-db | 2026-12-11 | shop/2 | twice.- D2 | open (accepted for now) |"
        " orders-db | 2026-12-11 | shop/2 | text",
        "- D1 | open | orders-db | 2026-12-11 | shop/2 | twice.- D2 | accepted: 2026-12-11 |"
        " orders-db | 2026-12-11 | shop/2 | text",
        "- D1 | open | orders-db | 2026-12-11 | shop/2 | twice.- D2 | fixed 11 Dec 2026 |"
        " orders-db | 2026-12-11 | shop/2 | text",
        "- D1 | open | orders-db | 2026-12-11 | shop/2 | twice.- D2 | open",
        "- D1 | open | orders-db | 2026-12-11 | shop/2 | twice.- D2 | accepted 2026-12-20",
        "- D1 | open | orders-db | 2026-12-11 | shop/2 | twice.- D2 | fixed",
        "- D1 | open | orders-db | 2026-12-11 | shop/2 | twice.- D2 | fixed 2026-12-20  ",
    ],
    ids=[
        "glued",
        "spaced",
        "glued-accepted",
        "tight-fixed",
        "any-case",
        "mistyped-date",
        "state-with-note",
        "state-with-colon",
        "state-with-words",
        "cut-after-open",
        "cut-after-accepted-and-its-date",
        "cut-after-fixed",
        "cut-after-fixed-and-its-date",
    ],
)
def test_a_line_that_holds_a_second_defect_is_an_error_saying_each_needs_its_own(
    line: str,
) -> None:
    with pytest.raises(CovenError, match=r"line 5\b.*two defects share the line") as caught:
        defects.parse_list(FRONT_MATTER + line + "\n")
    assert "its own" in str(caught.value)


@pytest.mark.parametrize(
    "line",
    [
        "-" + " " * LONG,
        "-D" + "1" * LONG,
        "-D1|" + " " * LONG,
        "-D1|open" + " " * LONG + "x",
        "-D1|open" + "x" * LONG,
        "-D1|open" * (LONG // 8),
        "-D1|fixed 2026-12-20" * (LONG // 19),
    ],
    ids=["dash", "digits", "bar", "open-spaces", "open-text", "open-repeated", "fixed-repeated"],
)
def test_the_second_defect_pattern_stays_linear_on_a_line_of_a_million_characters(
    line: str,
) -> None:
    started = time.monotonic()
    defects.SECOND_DEFECT.search(line, len(defects.BULLET))
    assert time.monotonic() - started < 2


@pytest.mark.parametrize(
    ("line", "system", "text"),
    [
        (
            "- D1 | open | audit-d1 | 2026-12-19 | shop/1 | the audit job is slow",
            "audit-d1",
            "the audit job is slow",
        ),
        (
            "- D1 | open | orders-db | 2026-12-19 | shop/1 | the job runs gcc -D3 | tee log",
            "orders-db",
            "the job runs gcc -D3 | tee log",
        ),
        (
            "- D1 | open | a | 2026-01-01 | p/fix-d1 | open handles leak",
            "a",
            "open handles leak",
        ),
        (
            "- D1 | open | a | 2026-01-01 | p/1 | run with -D1 | open the file",
            "a",
            "run with -D1 | open the file",
        ),
        (
            "- D1 | open | a | 2026-01-01 | p/1 | foo -d1 | accepted values",
            "a",
            "foo -d1 | accepted values",
        ),
    ],
    ids=[
        "system-named-like-an-id",
        "description-with-a-flag-and-a-pipe",
        "task-named-like-an-id",
        "a-flag-and-open-in-prose",
        "a-flag-and-accepted-in-prose",
    ],
)
def test_an_honest_line_with_one_defect_is_not_taken_for_two(
    line: str, system: str, text: str
) -> None:
    listed = defects.parse_list(FRONT_MATTER + line + "\n")
    assert [(d.ident, d.systems, d.text) for d in listed.values()] == [("D1", (system,), text)]


def test_a_line_it_cannot_read_is_quoted_so_no_control_character_reaches_the_terminal() -> None:
    with pytest.raises(CovenError) as caught:
        defects.parse_list("- D3 | open \x1b[31m\u202e\n")
    assert str(caught.value).isascii()
    assert "\x1b" not in str(caught.value)


@pytest.mark.parametrize(
    "ending", ["\rnote\n", "\r\r\n", "\rD3\n", "\r"], ids=["alone", "doubled", "mid-line", "last"]
)
def test_a_carriage_return_that_is_not_part_of_a_crlf_is_an_error(ending: str) -> None:
    with pytest.raises(CovenError, match=r"line 2: a carriage return"):
        defects.parse_list(entry("D1") + "\n" + entry("D2") + ending)


def test_the_same_id_twice_is_an_error() -> None:
    with pytest.raises(CovenError, match=r"line 3\b.*D3.*line 1\b"):
        defects.parse_list(entry("D3") + "\nprose\n" + entry("D3", systems="audit-db") + "\n")


# --- the lines of a step file ---


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "none (read the list and the step)",
            Statement("none", (), "none (read the list and the step)"),
        ),
        ("fixes D3", Statement("fixes", ("D3",), "fixes D3")),
        ("fixes D3, D7", Statement("fixes", ("D3", "D7"), "fixes D3, D7")),
        ("fixes D3,D7", Statement("fixes", ("D3", "D7"), "fixes D3,D7")),
        (
            "fixes D3 (renames the rule)",
            Statement("fixes", ("D3",), "fixes D3 (renames the rule)"),
        ),
        (
            "unrelated D4 (the step only reads)",
            Statement("unrelated", ("D4",), "unrelated D4 (the step only reads)"),
        ),
        (
            "accepted D3 (2026-12-20, shop/2)",
            Statement("accepted", ("D3",), "accepted D3 (2026-12-20, shop/2)"),
        ),
        (
            "accepted D3, D7 (2026-12-20, shop/2)",
            Statement("accepted", ("D3", "D7"), "accepted D3, D7 (2026-12-20, shop/2)"),
        ),
        ("  fixes D3  \t", Statement("fixes", ("D3",), "fixes D3")),
    ],
    ids=[
        "none",
        "fixes-one",
        "fixes-two",
        "fixes-tight",
        "fixes-with-how",
        "unrelated",
        "accepted",
        "accepted-two",
        "stripped",
    ],
)
def test_each_statement_form_is_read(text: str, expected: Statement) -> None:
    assert defects.parse_statement(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "none",
        "none ()",
        "none ( )",
        "none, checked the list",
        "fixes",
        "fixes D3 ()",
        "fixes D3,",
        "fixes d3",
        "fixes D0",
        "fixes D3 D7",
        "unrelated D4",
        "unrelated D4 ()",
        "accepted D3",
        "accepted D3 (yesterday, shop/2)",
        "accepted D3 (2026-02-30, shop/2)",
        "accepted D3 (2026-12-20, shop)",
        "D3",
        "maybe D3 (why)",
    ],
)
def test_a_statement_it_cannot_read_is_an_error(text: str) -> None:
    with pytest.raises(CovenError, match="defects:"):
        defects.parse_statement(text)


def test_a_statement_it_cannot_read_is_quoted_so_no_control_character_reaches_the_terminal() -> (
    None
):
    with pytest.raises(CovenError) as caught:
        defects.parse_statement("fixes D3\x1b[31m \u202e")
    assert str(caught.value).isascii()
    assert "\x1b" not in str(caught.value)


# --- the comparison ---

LIST = listed_of(
    entry("D1"),
    entry("D2", systems="audit-db"),
    entry("D3", systems="mail-send"),
    entry("D4", "fixed 2026-12-18"),
    entry("D5", "accepted 2026-12-20"),
    entry("D12", systems="orders-db, mail-send"),
)
SYSTEMS = {"orders-db"}
FIXES_BOTH = Statement("fixes", ("D1", "D12"), "fixes D1, D12")
NONE = Statement("none", (), "none (read the list)")


@pytest.mark.parametrize(
    ("statements", "ident", "word"),
    [
        ([], "D1", "no 'defects:' line"),
        ([Statement("fixes", ("D1",), "fixes D1")], "D12", "no 'defects:' line names"),
        ([NONE], "D1", "none"),
        ([FIXES_BOTH, Statement("unrelated", ("D99",), "unrelated D99 (x)")], "D99", "not on"),
        ([FIXES_BOTH, Statement("unrelated", ("D1",), "unrelated D1 (x)")], "D1", "twice"),
        ([Statement("fixes", ("D1", "D1", "D12"), "fixes D1, D1, D12")], "D1", "twice"),
        ([NONE, FIXES_BOTH], "none", "only"),
        ([NONE, NONE], "none", "only"),
    ],
    ids=[
        "no-line",
        "one-open-unnamed",
        "none-while-open",
        "unknown-id",
        "named-twice",
        "named-twice-in-one-line",
        "none-with-another",
        "none-twice",
    ],
)
def test_compare_refuses(statements: list[Statement], ident: str, word: str) -> None:
    with pytest.raises(CovenError) as caught:
        defects.compare(statements, LIST, SYSTEMS)
    assert ident in str(caught.value)
    assert word in str(caught.value)


def test_compare_names_every_open_defect_it_misses_and_what_to_write() -> None:
    with pytest.raises(CovenError) as caught:
        defects.compare([], LIST, SYSTEMS)
    message = str(caught.value)
    assert "D1, D12" in message
    assert "fixes" in message
    assert "unrelated" in message
    assert "accepted" in message


def test_compare_wants_whole_ids() -> None:
    """`unrelated D12` does not name the open `D1`."""
    listed = listed_of(entry("D1"), entry("D12", systems="mail-send"))
    statements = [Statement("unrelated", ("D12",), "unrelated D12 (the step does not reach it)")]
    with pytest.raises(CovenError, match=r"\bD1\b"):
        defects.compare(statements, listed, SYSTEMS)


def test_compare_wants_whole_ids_the_other_way_round() -> None:
    statements = [Statement("unrelated", ("D1",), "unrelated D1 (the step does not reach it)")]
    with pytest.raises(CovenError, match="D12"):
        defects.compare(statements, LIST, SYSTEMS)


@pytest.mark.parametrize(
    "statements",
    [
        [FIXES_BOTH],
        [
            Statement("fixes", ("D1",), "fixes D1"),
            Statement("unrelated", ("D12",), "unrelated D12 (the step only reads)"),
        ],
        [
            Statement("unrelated", ("D1", "D12"), "unrelated D1, D12 (the step only reads)"),
        ],
        [
            Statement("accepted", ("D1",), "accepted D1 (2026-12-20, shop/2)"),
            Statement("accepted", ("D12",), "accepted D12 (2026-12-20, shop/2)"),
        ],
        [Statement("accepted", ("D1", "D12"), "accepted D1, D12 (2026-12-20, shop/2)")],
    ],
    ids=["fixes", "fixes-and-unrelated", "unrelated-both", "accepted", "accepted-both"],
)
def test_compare_accepts_each_form(statements: list[Statement]) -> None:
    defects.compare(statements, LIST, SYSTEMS)


def test_a_defect_accepted_for_now_stays_open_and_its_answer_may_be_named() -> None:
    text = "Two rules match. (accepted for now: 2026-01-02, a/one)"
    listed = listed_of(entry("D5", text=text))
    assert listed["D5"].is_open
    assert listed["D5"].text == text
    with pytest.raises(CovenError, match="D5"):
        defects.compare([NONE], listed, SYSTEMS)
    defects.compare([defects.parse_statement("accepted D5 (2026-01-02, a/one)")], listed, SYSTEMS)


def test_compare_does_not_require_other_systems_or_closed_defects() -> None:
    """D2 is open on audit-db, D3 on mail-send, D4 is fixed and D5 accepted: none is named."""
    defects.compare([FIXES_BOTH], LIST, SYSTEMS)


def test_compare_accepts_naming_a_defect_that_is_not_required() -> None:
    named = [FIXES_BOTH, Statement("unrelated", ("D2", "D4", "D5"), "unrelated D2, D4, D5 (x)")]
    defects.compare(named, LIST, SYSTEMS)


def test_compare_accepts_none_when_nothing_is_open_on_the_systems() -> None:
    defects.compare([NONE], LIST, {"mail-send-2"})
    defects.compare([NONE], {}, SYSTEMS)


def test_a_system_is_matched_by_its_exact_name() -> None:
    with pytest.raises(CovenError, match="D1"):
        defects.compare([NONE], LIST, {"orders-db"})
    defects.compare([NONE], LIST, {"Orders-DB", "orders-db2"})


def test_a_defect_on_two_systems_is_required_when_either_is_a_system_of_the_step() -> None:
    with pytest.raises(CovenError, match="D12"):
        defects.compare([Statement("fixes", ("D1",), "fixes D1")], LIST, {"mail-send"})


def test_compare_refuses_with_a_message_in_one_line() -> None:
    with pytest.raises(CovenError) as caught:
        defects.compare([], LIST, SYSTEMS)
    assert "\n" not in str(caught.value)


@pytest.mark.parametrize(
    ("state", "is_open"),
    [("open", True), ("fixed", False), ("fixed 2026-12-18", False), ("accepted 2026-12-20", False)],
)
def test_open_is_the_state_open_and_nothing_else(state: str, is_open: bool) -> None:
    assert defects.parse_list(entry(state=state))["D1"].is_open is is_open


# --- defects that no target can match ---


def test_unmatched_is_each_open_defect_with_each_system_name_no_target_has() -> None:
    listed = listed_of(
        entry("D1"),
        entry("D2", systems="Orders-DB"),
        entry("D3", "fixed", systems="ghost-db"),
        entry("D4", systems="orders-db, ghost-db, mail"),
        entry("D5", "accepted 2026-12-20", systems="ghost-db"),
        entry("D6", systems="ghost-db"),
        entry("D7", systems="audit-db, orders_db"),
    )
    assert defects.unmatched(listed, {"orders-db", "audit-db"}) == {
        "D2": ["Orders-DB"],
        "D4": ["ghost-db", "mail"],
        "D6": ["ghost-db"],
        "D7": ["orders_db"],
    }


# --- accepted defects the step does not name ---


def test_accepted_unnamed_is_the_accepted_defects_on_the_systems_that_no_line_names() -> None:
    listed = listed_of(
        entry("D1", "accepted 2026-12-20"),
        entry("D2", "accepted 2026-12-20", systems="audit-db"),
        entry("D3", "accepted 2026-12-20", systems="orders-db, mail-send"),
        entry("D4", "accepted 2026-12-20"),
        entry("D5", "fixed 2026-12-20"),
        entry("D6"),
        entry("D10", "accepted 2026-12-20"),
    )
    named = [Statement("fixes", ("D4",), "fixes D4")]
    assert defects.accepted_unnamed(named, listed, SYSTEMS) == ["D1", "D3", "D10"]
    assert defects.accepted_unnamed([NONE], listed, SYSTEMS) == ["D1", "D3", "D4", "D10"]


@pytest.mark.parametrize(
    "text", ["none (a\x1b[31m)", "none (a\u202eb)", "none (a\tb)", "none (a\u00a0b)"]
)
def test_a_control_or_invisible_character_in_a_statement_is_an_error(text: str) -> None:
    with pytest.raises(CovenError, match="invisible") as caught:
        defects.parse_statement(text)
    assert str(caught.value).isascii()


# --- a system spelled differently from guard.json ---

GUARD_SYSTEMS = {"orders-db", "audit-db"}


def test_a_system_that_differs_from_a_guard_system_only_in_case_is_refused() -> None:
    listed = listed_of(entry("D9", systems="Orders-DB"))
    with pytest.raises(CovenError) as caught:
        defects.refuse_misspelled(listed, GUARD_SYSTEMS)
    message = str(caught.value)
    assert "D9" in message
    assert '"Orders-DB"' in message
    assert '"orders-db"' in message


def test_one_misspelled_system_among_several_is_refused() -> None:
    listed = listed_of(entry("D9", systems="audit-db, ORDERS-DB"))
    with pytest.raises(CovenError, match="D9"):
        defects.refuse_misspelled(listed, GUARD_SYSTEMS)


def test_a_misspelling_is_quoted_so_no_control_character_reaches_the_terminal() -> None:
    listed = listed_of(entry("D9", systems="Orders-DB\x1b[31m"))
    with pytest.raises(CovenError) as caught:
        defects.refuse_misspelled(listed, {"orders-db\x1b[31m"})
    assert str(caught.value).isascii()


@pytest.mark.parametrize(
    "line",
    [
        entry("D9", systems="orders-db"),
        entry("D9", systems="ghost-db"),
        entry("D9", "fixed", systems="Orders-DB"),
        entry("D9", "accepted 2026-12-20", systems="Orders-DB"),
    ],
    ids=["exact", "no-such-system", "fixed", "accepted"],
)
def test_other_names_are_not_misspelled(line: str) -> None:
    defects.refuse_misspelled(listed_of(line), GUARD_SYSTEMS)
