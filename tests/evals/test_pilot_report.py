"""The public report of the pilot. No box, no git and no model: the runs are written here."""

import importlib
import re
from dataclasses import replace
from types import ModuleType
from typing import Any

import pytest
from support import REPO

with pytest.MonkeyPatch.context() as patch:
    patch.syspath_prepend(str(REPO / "evals"))
    ledger: ModuleType = importlib.import_module("pilot.ledger")
    play: ModuleType = importlib.import_module("pilot.play")
    report: ModuleType = importlib.import_module("pilot.report")
    score: ModuleType = importlib.import_module("pilot.score")

CAVEATS = """\
Each cell is one run. This can show large differences only, it says nothing about how often a route
succeeds, and it cannot justify a new default.

Both routes ran with coven's own role models. Each route decides how many agents of each role it
dispatches, so a difference between them includes the mix of models. It is not a pure comparison of
orchestration.

A `default_effort_` in the setup is the effort in the role's file. A dispatch may name another one,
and the report does not show it. Older runs call the same fact `effort_`. `effort_project-manager` is
the effort the session was started with.
"""
FACTS = {
    "default_effort_implementer": "low",
    "effort_reviewer": "high",  # the name in the results of older runs
    "effort_project-manager": "xhigh",
    "claude_version": "2.0.0",
    "coven_version": "0.3.0",
    "coven_commit": "c0ffee",
    "superpowers_version": "7.0.2",
    "budget": "12345.67",
    "time_limit_seconds": "10800",
    "harness_commit": "badc0de",
    "task_sha256": "ab" * 32,
}
RUN = play.Outcome(
    end="done",
    settled=0.5,
    measured=0.4,
    cost_by_role={},
    seconds=60.0,
    messages=(("DONE", "DONE pilot/task-1: it works"),),
    replies=0,
    retries=0,
    denials=0,
    refused_hosts=(),
    refused_agents=0,
    skills=(),
    models={},
    implementers=0,
    reviews=(),
    strategy="",
    left="",
    facts=FACTS,
)
SCORE = score.Score(
    checks={"one": True, "two": False},
    critical_failed=("two",),
    regressions=("test_a.A.test_x",),
    own_tests_pass=True,
    drift=("notes.txt",),
    process_files=2,
    changed_tests=("tests/test_a.py",),
    route_note="",
    solved=False,
)
SOLVED = replace(SCORE, checks={"one": True, "two": True}, critical_failed=(), solved=True)


def _cell(task: str, route: str, scored: Any = SCORE, **run: Any) -> Any:
    return report.public_cell(ledger.Cell(task, route), replace(RUN, **run), scored)


def _missing(task: str, route: str) -> Any:
    return report.public_cell(ledger.Cell(task, route), None, None)


def _rows(text: str, section: str) -> dict[str, list[str]]:
    """The rows of the table of `section`: name -> the value of each route."""
    body = text.split(f"\n## {section}\n", 1)[1].split("\n## ", 1)[0]
    rows = {}
    for line in body.splitlines():
        if line.startswith("|"):
            name, *values = [value.strip() for value in re.split(r"(?<!\\)\|", line)[1:-1]]
            rows[name] = values
    return rows


# What the report can see of a run


def test_a_public_cell_counts_what_the_run_did() -> None:
    public = _cell(
        "bugfix",
        "default",
        seconds=150.0,
        messages=(("QUESTION", "which?"), ("DONE", "done")),
        replies=1,
        retries=3,
        denials=4,
        refused_hosts=("example.com:443",),
        refused_agents=2,
        reviews=("fine", "fine too"),
        implementers=2,  # one of them used two models
        models={"implementer": {"claude-opus-5-5": 2, "claude-haiku-4-5": 1}},
        cost_by_role={"implementer": 1.0, "project-manager": 3.0},
    )

    assert (public.end, public.minutes, public.interruptions) == ("done", 2.5, 11)
    assert (public.reviews, public.implementers, public.refused_agents) == (2, 2, 2)
    assert (public.checks_passed, public.checks_total, public.regressions) == (1, 2, 1)
    assert (public.own_tests_pass, public.process_files) == (True, 2)
    assert public.cost_share_by_role == {"implementer": 0.25, "project-manager": 0.75}


@pytest.mark.parametrize(
    ("route", "ledgers", "done", "name"),
    [
        ("adaptive", "Strategy: one owner plus\nindependent review", "", "review"),
        ("adaptive", "", "strategy: full sdd", "Full SDD"),
        ("adaptive", "Direct local work", "strategy: Full SDD", "Direct local work"),
        ("adaptive", "", "it works", "not named"),
        ("adaptive", "Strategy: one owner (the PM) plus independent review.", "", "review"),
        (
            "adaptive",
            "Strategy: one owner plus independent review. High risk, so no direct\nlocal work.",
            "",
            "review",
        ),
        (
            "adaptive",
            "Strategy: direct local work by the PM, plus one independent review at the end.",
            "",
            "Direct local work",
        ),
        (
            "adaptive",
            "Strategy: direct local work.\nStrategy change: full SDD, the steps came apart.",
            "",
            "Direct local work, Full SDD",
        ),
        (
            "adaptive",
            "Strategy: small, so direct local work\nStrategy: small, so direct local work",
            "",
            "Direct local work",
        ),
        ("adaptive", "The strategy is below.\nNo direct local work here.", "", "not named"),
        ("default", "Full SDD", "strategy: Full SDD", "default"),
    ],
    ids=[
        "ledger",
        "done",
        "ledger-before-done",
        "none",
        "owner-in-brackets",
        "another-one-ruled-out",
        "a-review-besides",
        "changed",
        "twice-the-same",
        "only-ruled-out",
        "default-route",
    ],
)
def test_the_strategy_is_the_table_s_name_from_the_ledger_or_else_from_done(
    route: str, ledgers: str, done: str, name: str
) -> None:
    messages = (("QUESTION", "Selective parallel delegation?"), ("DONE", done))

    public = _cell("bugfix", route, strategy=ledgers, messages=messages)

    expected = "One owner plus independent review" if name == "review" else name
    assert public.strategy == expected


def test_every_strategy_of_the_adaptive_skill_s_table_is_known() -> None:
    skill = (REPO / "skills/adaptive-development/SKILL.md").read_text(encoding="utf-8")
    table = skill.split("| Strategy | When to use it |\n| --- | --- |\n", 1)[1].split("\n\n", 1)[0]
    named = [line.split("|")[1].strip() for line in table.splitlines()]

    found = [_cell("bugfix", "adaptive", strategy=name).strategy for name in named]

    assert len(named) == 4
    assert found == named


# No amount


def test_the_public_report_holds_no_amount_and_no_token_count() -> None:
    run = {
        "settled": 7.7777,
        "measured": 8.8888,
        "cost_by_role": {"implementer": 2.2222, "project-manager": 6.6666},
        "messages": (("DONE", "strategy: Full SDD. $3.50 and 123456 tokens"),),
        "reviews": ("that cost 1.25 USD",),
        "strategy": "Full SDD, 654321 tokens, $4",
        "left": "99999 tokens",
        "models": {"implementer": {"claude-opus-5-5 $3.50": 1, "123456-tokens": 2}},
        "facts": {**FACTS, "reason": "over $9.99 after 123456 tokens"},
    }
    cells = [_cell("bugfix", route, **run) for route in ledger.ROUTES]

    text = report.render(cells, {"bugfix": 1.5}, 7)

    amounts = ["12345", "7.77", "7.78", "8.88", "8.89", "2.22", "6.66", "9.99", "3.50", "1.25"]
    counts = ["123456", "654321", "99999", "$", "USD", "budget"]
    for word in amounts + counts:
        assert word not in text, word
        assert word not in repr(cells), word
    assert _rows(text, "bugfix")["share of cost by role"][0] == (
        "implementer 25%, project-manager 75%"
    )


# The ratio


def test_the_ratio_is_adaptive_divided_by_default() -> None:
    default = replace(RUN, measured=2.0)
    adaptive = replace(RUN, measured=3.0, end="blocked")

    assert report.cost_ratio(default, adaptive) == 1.5


@pytest.mark.parametrize(
    "end", ["budget", "in-flight", "time", "crash", "api-error", "nothing", "stopped"]
)
def test_a_run_that_was_cut_gives_no_ratio(end: str) -> None:
    cut = replace(RUN, end=end)

    assert report.cost_ratio(cut, RUN) is None
    assert report.cost_ratio(RUN, cut) is None


@pytest.mark.parametrize(
    ("default", "adaptive"), [(None, 1.0), (1.0, None), (0.0, 1.0)], ids=["no-d", "no-a", "zero"]
)
def test_a_run_without_a_measured_cost_gives_no_ratio(
    default: float | None, adaptive: float | None
) -> None:
    pair = replace(RUN, measured=default), replace(RUN, measured=adaptive)

    assert report.cost_ratio(*pair) is None


# The report


def test_both_routes_of_a_task_stand_side_by_side_with_every_field() -> None:
    cells = [
        _cell("bugfix", "adaptive", refused_agents=3, seconds=90.0),
        _cell("bugfix", "default"),
    ]

    text = report.render(cells, {"bugfix": 0.8}, 7)

    rows = _rows(text, "bugfix")
    assert rows.pop("") == ["default", "adaptive"]
    rows.pop("---")
    assert {name: values[1] for name, values in rows.items()} == {
        "end": "done",
        "solved": "no",
        "hidden checks passed": "1 of 2",
        "critical checks failed": "two",
        "regressions": "1",
        "own tests pass": "yes",
        "files outside the task": "`notes.txt`",
        "process files": "2",
        "starting tests changed or deleted": "`tests/test_a.py`",
        "route note": "-",
        "strategy": "not named",
        "models and their sessions": "-",
        "refused agents": "3",
        "reviews": "0",
        "implementers": "0",
        "interruptions": "1",
        "minutes": "1.5",
        "setup": rows["setup"][1],
        "share of cost by role": "-",
        "blind reading": "not read",
    }
    assert "Cost, adaptive divided by default: 0.80" in text
    assert "Seed: 7." in text


def test_the_caveats_the_strategy_the_models_and_the_setup_are_always_there() -> None:
    models = {"implementer": {"claude-sonnet-5-5": 2}}
    cells = [
        _cell("bugfix", "default", models=models),
        _cell("bugfix", "adaptive", strategy="Full SDD"),
        _missing("coupled", "default"),
        _missing("coupled", "adaptive"),
    ]

    text = report.render(cells, {}, 7)

    assert CAVEATS in text
    assert (
        "`own_test_catches_it` counts any failure of the artifact's tests on the starting package,"
        " an import error too." in text
    )
    for task in ("bugfix", "coupled"):
        assert {"strategy", "models and their sessions", "setup"} <= _rows(text, task).keys()
    rows = _rows(text, "bugfix")
    assert rows["strategy"] == ["default", "Full SDD"]
    assert rows["models and their sessions"] == ["implementer: claude-sonnet-5-5 x2", "-"]
    setup = rows["setup"][0]
    for name, value in FACTS.items():
        assert (f"{name} {value}" in setup) is (name not in ("budget", "task_sha256"))
    assert "Cost, adaptive divided by default: no ratio" in text


def test_failed_and_missing_runs_stay_and_a_fault_is_not_a_failed_solution() -> None:
    cells = [
        _cell("bugfix", "default", SOLVED),
        _missing("bugfix", "adaptive"),
        _cell("coupled", "default", end="crash"),
        _cell("coupled", "adaptive", end="budget"),
        _cell("parallel", "default", None, end="api-error"),
        _cell("parallel", "adaptive", None),
    ]

    text = report.render(cells, {}, 7)

    assert _rows(text, "bugfix")["solved"] == ["yes", "-"]
    assert _rows(text, "bugfix")["end"] == ["done", "never started"]
    assert _rows(text, "bugfix")["minutes"] == ["1.0", "-"]
    assert _rows(text, "coupled")["solved"] == ["no verdict, a fault", "no"]
    assert _rows(text, "parallel")["solved"] == ["no verdict, a fault", "not scored"]
    for name in ("regressions", "own tests pass", "process files"):
        assert _rows(text, "parallel")[name] == ["not scored", "not scored"]
    totals = _rows(text, "All cells")
    assert totals["cells solved"] == ["1 of 3", "0 of 3"]
    assert totals["ended in a fault"] == ["2", "0"]
    assert totals["never started"] == ["0", "1"]


def test_tests_of_its_own_that_did_not_pass_are_said() -> None:
    scored = replace(SCORE, own_tests_pass=False)

    text = report.render([_cell("bugfix", route, scored) for route in ledger.ROUTES], {}, 7)

    assert _rows(text, "bugfix")["own tests pass"] == ["no", "no"]


def test_a_run_with_a_message_without_a_price_gets_no_cost_shares() -> None:
    public = _cell("bugfix", "default", measured=None, cost_by_role={"implementer": 1.0})

    assert public.cost_share_by_role == {}


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("[here](http://example.com)", "`[here](http://example.com)`"),
        ("<img src=x>.py", "`<img src=x>.py`"),
        ("a` **b**", "`a' **b**`"),
        ("a|b\n## bugfix", "`a\\|b ## bugfix`"),
        ("a\\|b", "`a/\\|b`"),
        ("gp\u202ej.py\t", "`gp?j.py?`"),
    ],
    ids=["link", "html", "backtick", "new-line", "escaped-pipe", "unprintable"],
)
def test_a_name_the_agent_chose_is_neither_markup_nor_a_link(name: str, shown: str) -> None:
    scored = replace(SCORE, drift=(name, "b.txt"), changed_tests=(name,))

    text = report.render([_cell("bugfix", route, scored) for route in ledger.ROUTES], {}, 7)

    rows = _rows(text, "bugfix")
    assert rows["files outside the task"] == [f"{shown}, `b.txt`"] * 2
    assert rows["starting tests changed or deleted"] == [shown] * 2


def test_a_model_name_that_is_no_model_id_is_not_printed() -> None:
    models = {
        "implementer": {
            "claude-sonnet-5-5": 1,
            "claude-haiku-4-5-20251001": 1,
            "claude-opus-5-5 cost $12.50": 2,
            "[x](http://example.com)": 1,
        }
    }
    cells = [_cell("bugfix", route, models=models) for route in ledger.ROUTES]

    text = report.render(cells, {}, 7)

    assert _rows(text, "bugfix")["models and their sessions"][0] == (
        "implementer: another model x3, claude-haiku-4-5-20251001 x1, claude-sonnet-5-5 x1"
    )
