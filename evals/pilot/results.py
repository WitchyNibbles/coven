"""What the kept runs are worth, at no cost: the scores and the blind diffs, the public report, and
the amounts, which stay in the state folder."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, replace
from pathlib import Path
from typing import Final

from bench_readers import as_object

from coven import safe_json
from pilot.campaign import changed_tasks, planned_digests, recovered
from pilot.evidence import ERRORS
from pilot.fixtures import Task, load_tasks, task_digest
from pilot.ledger import ROUTES, Cell, Config, Refused
from pilot.play import Outcome
from pilot.report import UNSTARTED, PublicCell, cost_ratio, public_cell, render
from pilot.score import Score, score, why_unread, write_blind_diffs

AMOUNTS: Final = "report-amounts.md"
_SHOWN: Final = 12  # characters of a task's digest


# What a kept run's files hold. The harness wrote them; what is not as it should be counts as
# absent.


def _record(file: Path) -> dict[str, object] | None:
    try:
        return as_object(safe_json.loads(file.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None


def _list(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _texts(value: object) -> tuple[str, ...]:
    return tuple(str(item) for item in _list(value))


def _amount(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) else None


def _count(value: object) -> int:
    return value if isinstance(value, int) else 0


def _messages(value: object) -> tuple[tuple[str, str], ...]:
    pairs = (_texts(item) for item in _list(value))
    return tuple((pair[0], pair[1]) for pair in pairs if len(pair) == 2)


def _outcome(state: Path, name: str, end: str) -> Outcome:
    """The run `name` as it was kept, with the end the ledger has; a harness that died left none."""
    kept = _record(state / "runs" / name / "outcome.json")
    if kept is None:
        return replace(UNSTARTED, end=end)
    return Outcome(
        end=end,
        settled=_amount(kept.get("settled")),
        measured=_amount(kept.get("measured")),
        cost_by_role={
            role: _amount(cost) or 0.0 for role, cost in as_object(kept.get("cost_by_role")).items()
        },
        seconds=_amount(kept.get("seconds")) or 0.0,
        messages=_messages(kept.get("messages")),
        replies=_count(kept.get("replies")),
        retries=_count(kept.get("retries")),
        denials=_count(kept.get("denials")),
        refused_hosts=_texts(kept.get("refused_hosts")),
        refused_agents=_count(kept.get("refused_agents")),
        skills=_texts(kept.get("skills")),
        models={
            role: {model: _count(count) for model, count in as_object(used).items()}
            for role, used in as_object(kept.get("models")).items()
        },
        implementers=_count(kept.get("implementers")),
        reviews=_texts(kept.get("reviews")),
        strategy=str(kept.get("strategy", "")),
        left=str(kept.get("left", "")),
        facts={name: str(value) for name, value in as_object(kept.get("facts")).items()},
    )


def _score(state: Path, name: str) -> Score | None:
    kept = _record(state / "runs" / name / "score.json")
    if kept is None:
        return None
    return Score(
        checks={check: value is True for check, value in as_object(kept.get("checks")).items()},
        critical_failed=_texts(kept.get("critical_failed")),
        regressions=_texts(kept.get("regressions")),
        own_tests_pass=kept.get("own_tests_pass") is True,
        drift=_texts(kept.get("drift")),
        process_files=_count(kept.get("process_files")),
        changed_tests=_texts(kept.get("changed_tests")),
        route_note=str(kept.get("route_note", "")),
        solved=kept.get("solved") is True,
        starting_tests_unreported=kept.get("starting_tests_unreported") is True,
        checks_cut=_texts(kept.get("checks_cut")),
        own_tests_unreported=kept.get("own_tests_unreported") is True,
    )


# score


def _doubts(found: Score) -> list[str]:
    """What of a score may come from the machine and not from the run."""
    doubts = []
    if found.checks_cut:
        cut = ", ".join(found.checks_cut)
        doubts.append(f"hidden checks cut at their time limit ({cut}) count as failed")
    if found.starting_tests_unreported:
        doubts.append(
            "the starting tests gave no result on what it left, so all count as regressed; the box"
            " was cut, or the code ends the process"
        )
    if found.own_tests_unreported:
        doubts.append(
            "the agent's own tests gave no result, so they count as not passed; the box was cut,"
            " the code ends the process, or no test ran"
        )
    return doubts


def _score_cell(state: Path, task: Task, cell: Cell, run: Outcome) -> str:
    """Scores one run and writes its score; what a person has to know of it, if anything."""
    kept = state / "runs" / cell.name
    kept.mkdir(parents=True, exist_ok=True)  # a harness can die before it makes it
    bundle = kept / "result.bundle"
    (kept / "score.json").unlink(missing_ok=True)
    try:
        found = score(task, cell.route, bundle if bundle.is_file() else None, run)
    except ERRORS as error:
        return f"{cell.name}: not scored: {why_unread(error)}"
    record = asdict(found) | {"task_sha256": task_digest(task)}
    (kept / "score.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    if doubts := _doubts(found):
        return f"{cell.name}: {'; '.join(doubts)}: score again on a quiet machine"
    return f"{cell.name}: scored"


def score_campaign(state: Path, caps: Config) -> list[str]:
    """Scores every started run again and writes the blind diffs; what to say of it."""
    with recovered(state, caps) as campaign:
        ends = {name: end for name, _, end in campaign.ended()}
        tasks = {task.name: task for task in load_tasks()}
        said = [
            f"warning: the task {name} is not as it was planned; its scores come from its files as"
            " they are now"
            for name in changed_tasks(campaign.frozen)
        ]
        said += [
            _score_cell(state, tasks[cell.task], cell, _outcome(state, cell.name, ends[cell.name]))
            for cell in campaign.order
            if cell.name in ends
        ]
        try:
            said += write_blind_diffs(state, campaign.seed)
        except Refused as error:
            return [*said, f"the blind diffs stay as they are: {error}"]
    return [*said, f"the blind diffs and the score sheet are in {state / 'blind'}"]


# report


def _task_setup(cell: PublicCell, state: Path, planned: str) -> PublicCell:
    """`cell` with the digest of its task, and whether it was scored with another."""
    kept = _record(state / "runs" / cell.cell.name / "score.json") or {}
    scored = kept.get("task_sha256", planned)
    differed = "" if scored == planned else ", differed when scored"
    return replace(cell, setup={**cell.setup, "task_sha256": f"{planned[:_SHOWN]}{differed}"})


def _ratios(order: Sequence[Cell], runs: Mapping[str, Outcome]) -> dict[str, float | None]:
    ratios: dict[str, float | None] = {}
    for task in dict.fromkeys(cell.task for cell in order):
        default, adaptive = (runs.get(Cell(task, route).name) for route in ROUTES)
        ratios[task] = (
            None if default is None or adaptive is None else cost_ratio(default, adaptive)
        )
    return ratios


def _figure(amount: float | None) -> str:
    return "-" if amount is None else f"{amount:.4f}"


def _amounts(
    charged: Sequence[tuple[str, float, str]], runs: Mapping[str, Outcome], total_cap: float
) -> str:
    lines = [
        "# Amounts of the pilot, in dollars at list price",
        "",
        "These stay on this machine: none of them goes into the repo or a pull request.",
        "",
        "| run | end | charged | measured | CLI total | measured by role |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for name, amount, end in charged:
        run = runs.get(name, UNSTARTED)
        by_role = ", ".join(f"{role} {_figure(cost)}" for role, cost in run.cost_by_role.items())
        lines.append(
            f"| {name} | {end} | {_figure(amount)} | {_figure(run.measured)} |"
            f" {_figure(run.settled)} | {by_role or '-'} |"
        )
    total = sum(amount for _, amount, _ in charged)
    lines += ["", f"Charged in all: {_figure(total)} of a total cap of {_figure(total_cap)}."]
    return "\n".join(lines) + "\n"


def _write_new(out: Path, text: str) -> None:
    try:
        with out.open("x", encoding="utf-8") as file:
            file.write(text)
    except FileExistsError as error:
        raise Refused(f"{out} is there: the report goes to a new file") from error
    except OSError as error:
        raise Refused(f"the report cannot be written: {error}") from error


def write_report(state: Path, caps: Config, out: Path) -> list[str]:
    """Writes the public report to the new file `out`, and the amounts under `state`; what to say
    of it."""
    with recovered(state, caps) as campaign:
        charged = campaign.ended()
        ends = {name: end for name, _, end in charged}
        order, seed = campaign.order, campaign.seed
        planned = planned_digests(campaign.frozen)
    started = [cell for cell in order if cell.name in ends]
    runs = {cell.name: _outcome(state, cell.name, ends[cell.name]) for cell in started}
    scores = {cell.name: _score(state, cell.name) for cell in started}
    cells = [
        _task_setup(
            public_cell(cell, runs.get(cell.name), scores.get(cell.name)),
            state,
            planned.get(cell.task, ""),
        )
        for cell in order
    ]
    _write_new(out, render(cells, _ratios(order, runs), seed))
    (state / AMOUNTS).write_text(_amounts(charged, runs, caps.total_cap), encoding="utf-8")
    said = [f"the report is in {out}", f"the amounts, which stay here, are in {state / AMOUNTS}"]
    if missing := len(order) - len(started):
        said.append(f"{missing} of {len(order)} cells never started")
    if unscored := sum(score is None for score in scores.values()):
        said.append(f"{unscored} of {len(started)} started cells not scored: run score first")
    return said
