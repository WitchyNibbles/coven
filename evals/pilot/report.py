"""The pilot's public report: what may be said of the runs, without a single amount.

`PublicCell` is all that `render` sees of a run. It has no cost and no token field, so neither can
reach the report; a cost shows only as a share of the run's own, or as the ratio of two runs.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from pilot.ledger import ROUTES, Cell
from pilot.play import ADAPTIVE, FAULTS, VERSION_FACTS, Outcome
from pilot.score import Score

# The names in the strategy table of `coven:adaptive-development`.
# A ledger may say who the owner is: "one owner (the PM) plus independent review".
STRATEGIES: Final = {
    "Direct local work": re.compile(r"direct local work", re.IGNORECASE),
    "One owner plus independent review": re.compile(
        r"one owner(?: \([^()]*\))? plus independent review", re.IGNORECASE
    ),
    "Selective parallel delegation": re.compile(r"selective parallel delegation", re.IGNORECASE),
    "Full SDD": re.compile(r"full SDD", re.IGNORECASE),
}
STRATEGY_LABEL: Final = re.compile(r"\bstrategy(?: \w+)?:", re.IGNORECASE)
RULED_OUT: Final = re.compile(r"\b(?:no|not|never|without) \Z", re.IGNORECASE)
# The facts of a run that the report may show, besides the efforts: never the budget.
SETUP_FACTS: Final = (*VERSION_FACTS, "time_limit_seconds", "harness_commit")
# The second is the PM's, and every role's in the results of older runs.
EFFORT_FACTS: Final = ("default_effort_", "effort_")
CUT: Final = frozenset({"budget", "in-flight", "time"})  # ends at which the task was not done
# A model id as Anthropic writes them. A transcript can name anything else as its model, and such a
# name is not printed: it could say an amount.
MODEL_ID: Final = re.compile(
    r"claude-(?:opus|sonnet|haiku|fable)-\d{1,2}(?:-\d{1,2})?(?:-\d{8})?"
    r"|claude-\d(?:-\d)?-(?:opus|sonnet|haiku)-\d{8}"
)
OTHER_MODEL: Final = "another model"
# For a name in a code span: a backtick would end the span, and a backslash before a `|` would
# split the table's cell.
IN_CODE: Final = str.maketrans("`\\", "'/")
ABSENT: Final = "-"
NOT_SCORED: Final = "not scored"
INTRODUCTION: Final = """\
# Adaptive pilot report

Each cell is one run. This can show large differences only, it says nothing about how often a route
succeeds, and it cannot justify a new default.

Both routes ran with coven's own role models. Each route decides how many agents of each role it
dispatches, so a difference between them includes the mix of models. It is not a pure comparison of
orchestration.

A `default_effort_` in the setup is the effort in the role's file. A dispatch may name another one,
and the report does not show it. Older runs call the same fact `effort_`. `effort_project-manager` is
the effort the session was started with.

`own_test_catches_it` counts any failure of the artifact's tests on the starting package, an import error too.

The blind reading's answers are added by hand, after the last diff.
"""
# What stands for the run that a cell never started.
UNSTARTED: Final = Outcome(
    end="",
    settled=None,
    measured=None,
    cost_by_role={},
    seconds=0.0,
    messages=(),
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
    facts={},
)


@dataclass(frozen=True)
class PublicCell:
    """All the report can see of a run."""

    cell: Cell
    end: str | None  # None: never started
    minutes: float
    interruptions: int
    reviews: int
    implementers: int
    route_note: str
    strategy: str
    models: Mapping[str, Mapping[str, int]]
    refused_agents: int
    setup: Mapping[str, str]  # efforts, CLI and plugin versions, time limit, harness commit
    solved: bool
    checks_passed: int
    checks_total: int  # 0: not scored
    critical_failed: tuple[str, ...]
    regressions: int
    own_tests_pass: bool
    drift: tuple[str, ...]
    process_files: int
    changed_tests: tuple[str, ...]
    cost_share_by_role: Mapping[str, float]


def _strategy(route: str, run: Outcome) -> str:
    """What the ledger files of an adaptive run name, or else its DONE."""
    if route != ADAPTIVE:
        return "default"
    done = " ".join(text for kind, text in run.messages if kind == "DONE")
    for text in (run.strategy, done):
        if found := _named(" ".join(text.split())):
            return ", ".join(found)
    return "not named"


def _named(text: str) -> list[str]:
    """The strategies `text` chooses, in order and once each, without the ones it rules out.

    Each "strategy:" chooses the first name after it. A text with no such label chooses every name.
    """
    names = [
        (match.start(), name)
        for name, pattern in STRATEGIES.items()
        for match in pattern.finditer(text)
        if not RULED_OUT.search(text, 0, match.start())
    ]
    names.sort()
    if labels := [label.end() for label in STRATEGY_LABEL.finditer(text)]:
        ends = [*labels[1:], len(text)]
        chosen = [
            next((name for at, name in names if start <= at < end), None)
            for start, end in zip(labels, ends, strict=True)
        ]
        names = [(0, name) for name in chosen if name]
    return list(dict.fromkeys(name for _, name in names))


def _shares(cost_by_role: Mapping[str, float]) -> dict[str, float]:
    total = math.fsum(cost_by_role.values())
    return {role: cost / total for role, cost in cost_by_role.items()} if total else {}


def _by_model_id(models: Mapping[str, Mapping[str, int]]) -> dict[str, dict[str, int]]:
    """`models` with each name that is no model id counted as `OTHER_MODEL`."""
    shown: dict[str, dict[str, int]] = {}
    for role, used in models.items():
        named: Counter[str] = Counter()
        for model, count in used.items():
            named[model if MODEL_ID.fullmatch(model) else OTHER_MODEL] += count
        shown[role] = dict(named)
    return shown


def public_cell(cell: Cell, outcome: Outcome | None, score: Score | None) -> PublicCell:
    run = outcome or UNSTARTED
    interruptions = (len(run.messages), run.replies, run.retries, run.denials)
    return PublicCell(
        cell=cell,
        end=None if outcome is None else outcome.end,
        minutes=run.seconds / 60,
        interruptions=sum(interruptions) + len(run.refused_hosts),
        reviews=len(run.reviews),
        implementers=run.implementers,
        route_note="" if score is None else score.route_note,
        strategy=_strategy(cell.route, run),
        models=_by_model_id(run.models),
        refused_agents=run.refused_agents,
        setup={
            name: value
            for name, value in run.facts.items()
            if name in SETUP_FACTS or name.startswith(EFFORT_FACTS)
        },
        solved=score is not None and score.solved,
        checks_passed=0 if score is None else sum(score.checks.values()),
        checks_total=0 if score is None else len(score.checks),
        critical_failed=() if score is None else score.critical_failed,
        regressions=0 if score is None else len(score.regressions),
        own_tests_pass=score is not None and score.own_tests_pass,
        drift=() if score is None else score.drift,
        process_files=0 if score is None else score.process_files,
        changed_tests=() if score is None else score.changed_tests,
        # with a message without a price, the parts would not be shares of the run's cost
        cost_share_by_role={} if run.measured is None else _shares(run.cost_by_role),
    )


def cost_ratio(default: Outcome, adaptive: Outcome) -> float | None:
    """What the adaptive run cost divided by what the default run cost; None when either run was
    cut or ended in a fault, as it would not be the cost of the task."""
    if any(run.end in CUT | FAULTS for run in (default, adaptive)):
        return None
    if adaptive.measured is None or not default.measured:
        return None
    return adaptive.measured / default.measured


# The rows


def _listed(parts: Sequence[str], between: str = ", ") -> str:
    return between.join(parts) or ABSENT


def _names(files: Sequence[str]) -> str:
    """The files an agent named, each in a code span: neither markup nor a link."""
    lines = (" ".join(name.splitlines()) for name in files)
    plain = ("".join(c if c.isprintable() else "?" for c in line) for line in lines)
    return _listed([f"`{name.translate(IN_CODE)}`" for name in plain])


def _verdict(run: PublicCell) -> str:
    if run.solved:
        return "yes"
    if run.end in FAULTS:
        return "no verdict, a fault"
    return "no" if run.checks_total else NOT_SCORED


def _of_the_score(text: Callable[[PublicCell], str]) -> Callable[[PublicCell], str]:
    return lambda run: text(run) if run.checks_total else NOT_SCORED


def _models(run: PublicCell) -> str:
    return _listed(
        [
            f"{role}: {_listed([f'{model} x{count}' for model, count in sorted(used.items())])}"
            for role, used in sorted(run.models.items())
        ],
        "; ",
    )


def _setup(run: PublicCell) -> str:
    return _listed([f"{name} {value}" for name, value in sorted(run.setup.items())], "; ")


def _share_by_role(run: PublicCell) -> str:
    return _listed(
        [f"{role} {share:.0%}" for role, share in sorted(run.cost_share_by_role.items())]
    )


# After "end", which says whether there is anything else to show.
ROWS: Final[tuple[tuple[str, Callable[[PublicCell], str]], ...]] = (
    ("solved", _verdict),
    (
        "hidden checks passed",
        _of_the_score(lambda run: f"{run.checks_passed} of {run.checks_total}"),
    ),
    ("critical checks failed", _of_the_score(lambda run: _listed(run.critical_failed))),
    ("regressions", _of_the_score(lambda run: str(run.regressions))),
    ("own tests pass", _of_the_score(lambda run: "yes" if run.own_tests_pass else "no")),
    ("files outside the task", _of_the_score(lambda run: _names(run.drift))),
    ("process files", _of_the_score(lambda run: str(run.process_files))),
    ("starting tests changed or deleted", _of_the_score(lambda run: _names(run.changed_tests))),
    ("route note", lambda run: run.route_note or ABSENT),
    ("strategy", lambda run: run.strategy),
    ("models and their sessions", _models),
    ("refused agents", lambda run: str(run.refused_agents)),
    ("reviews", lambda run: str(run.reviews)),
    ("implementers", lambda run: str(run.implementers)),
    ("interruptions", lambda run: str(run.interruptions)),
    ("minutes", lambda run: f"{run.minutes:.1f}"),
    ("setup", _setup),
    ("share of cost by role", _share_by_role),
    ("blind reading", lambda _run: "not read"),
)


# The page


def _line(name: str, values: Sequence[str]) -> str:
    """One line of a table. A value stays in its cell, whatever it holds."""
    escaped = (" ".join(value.splitlines()).replace("|", "\\|") for value in values)
    return f"| {name} | {' | '.join(escaped)} |\n"


def _table(title: str, rows: Sequence[tuple[str, Sequence[str]]]) -> str:
    head = _line("", ROUTES) + _line("---", ["---"] * len(ROUTES))
    return f"\n## {title}\n\n{head}{''.join(_line(*row) for row in rows)}"


def _task_table(task: str, runs: Sequence[PublicCell]) -> str:
    """`runs` in the order of the routes."""
    ends = ("end", ["never started" if run.end is None else run.end for run in runs])
    rows = [
        (name, [ABSENT if run.end is None else text(run) for run in runs]) for name, text in ROWS
    ]
    return _table(task, [ends, *rows])


def _totals(by_route: Sequence[Sequence[PublicCell]]) -> str:
    """Every cell stays in the denominator, whatever became of its run."""
    return _table(
        "All cells",
        [
            (
                "cells solved",
                [f"{sum(r.solved for r in runs)} of {len(runs)}" for runs in by_route],
            ),
            ("ended in a fault", [str(sum(r.end in FAULTS for r in runs)) for runs in by_route]),
            ("never started", [str(sum(r.end is None for r in runs)) for runs in by_route]),
        ],
    )


def render(cells: Sequence[PublicCell], ratios: Mapping[str, float | None], seed: int) -> str:
    """The report, in Markdown; `cells` has both routes of each task, `ratios` is by task."""
    by_cell = {run.cell: run for run in cells}
    tasks = tuple(dict.fromkeys(run.cell.task for run in cells))
    parts = [INTRODUCTION, f"\nSeed: {seed}.\n"]
    for task in tasks:
        ratio = ratios.get(task)
        said = "no ratio" if ratio is None else f"{ratio:.2f}"
        parts.append(_task_table(task, [by_cell[Cell(task, route)] for route in ROUTES]))
        parts.append(f"\nCost, adaptive divided by default: {said}\n")
    parts.append(_totals([[by_cell[Cell(task, route)] for task in tasks] for route in ROUTES]))
    return "".join(parts)
