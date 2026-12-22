"""The campaign's files and its paid steps: where the state and the caps are, what is frozen, the
plan, and the runs. Whatever becomes of a started step, it is charged and its scratch folder is
deleted."""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from types import FrameType

from scratch import SetupError, first_line, newest_superpowers, read_token

from coven import paths
from coven.proc import PARENT_SIGNALS
from pilot.fixtures import load_tasks
from pilot.ledger import (
    RECOVERED,
    ROOT_PREFIX,
    Campaign,
    Cell,
    Config,
    Frozen,
    charge,
    freeze,
    plan_order,
    planned_frozen,
    read_config,
)
from pilot.meter import measured_cost
from pilot.play import FAULTS, REPO, Job, Limits, Outcome, play
from pilot.preflight import Check, require_preflight, run_preflight


def state_folder() -> Path:
    """`${XDG_STATE_HOME:-~/.local/state}/coven/pilot`."""
    base = os.environ.get("XDG_STATE_HOME")
    return (Path(base) if base else Path.home() / ".local" / "state") / "coven" / "pilot"


def config() -> Config:
    """The caps in `~/.config/coven/pilot.json`; without that file nothing starts."""
    return read_config(paths.config_dir() / "pilot.json")


def _freeze_installed(state: Path) -> Frozen:
    """Freezes under `state` the installed CLI and superpowers, and this repo's coven."""
    claude, superpowers = shutil.which("claude"), newest_superpowers()
    if claude is None:
        raise SetupError("claude is not on PATH")
    if superpowers is None:
        raise SetupError("superpowers is not installed")
    return freeze(state, Path(claude), REPO, superpowers)


@contextlib.contextmanager
def files_to_prove(state: Path) -> Iterator[Frozen]:
    """The campaign's frozen files; before there is a plan, a copy of them that is thrown away."""
    planned = planned_frozen(state)
    if planned is not None:
        yield planned
        return
    with tempfile.TemporaryDirectory() as folder:
        yield _freeze_installed(Path(folder))


def plan(state: Path, caps: Config, seed: int) -> tuple[list[Check], tuple[Cell, ...]]:
    """Freezes the files, runs preflight on them and writes the plan. The order is empty when a
    check failed, and then nothing is planned."""
    frozen = _freeze_installed(state)
    checks = run_preflight(state, contextlib.nullcontext(frozen))
    if not all(check.passed for check in checks):
        return checks, ()
    order = plan_order([task.name for task in load_tasks()], seed)
    Campaign.plan(state, caps, frozen, order, seed).close()
    return checks, order


@contextlib.contextmanager
def recovered(state: Path, caps: Config) -> Iterator[Campaign]:
    """The open campaign, with what a harness that died left charged and deleted."""
    with Campaign.open(state, caps) as campaign:
        campaign.recover(measured_cost)
        yield campaign


class NotKept(Exception):
    """A step's files could not be saved, or its end could not be written: the message says where
    things stand."""


@contextlib.contextmanager
def _first_stop_held() -> Iterator[None]:
    """The first Ctrl-C, TERM or HUP while inside acts on the way out; a second one acts at once."""
    held: list[int] = []
    stops = (signal.SIGINT, *PARENT_SIGNALS)
    previous = {signum: signal.getsignal(signum) for signum in stops}

    def restore() -> None:
        for signum, handler in previous.items():
            signal.signal(signum, signal.SIG_DFL if handler is None else handler)

    def hold(signum: int, _frame: FrameType | None) -> None:
        held.append(signum)
        restore()

    for signum in previous:
        signal.signal(signum, hold)
    try:
        yield
    finally:
        restore()
    if held:
        signal.raise_signal(held[0])


def _copy_whole(source: str, target: str) -> None:
    """A kept file is whole or not there: `score` cannot read half a bundle."""
    draft = Path(f"{target}.part")
    try:
        shutil.copy2(source, draft)
        draft.replace(target)
    finally:
        draft.unlink(missing_ok=True)


def _first_reason(error: OSError) -> str:
    """`shutil.Error` holds a (source, target, reason) for each file that failed."""
    if isinstance(error, shutil.Error) and isinstance(error.args[0], list):
        return str(error.args[0][0][2])
    return str(error)


@dataclass
class Bill:
    """One started step: its scratch folder, and what its body says it cost."""

    root: Path
    kept: Path  # where what `root/keep` holds is saved
    settled: float | None = None
    measured: float | None = None
    end: str = ""  # left so by a body that did not get to its end


@contextlib.contextmanager
def billed(
    campaign: Campaign, state: Path, name: str, reserve: float, *, again: bool = False
) -> Iterator[Bill]:
    """A scratch folder for `name`, recorded in the ledger before anything happens in it. On the
    way out what it kept is saved, `name` is charged and the folder is deleted."""
    root = Path(tempfile.mkdtemp(prefix=ROOT_PREFIX)).resolve()
    try:
        campaign.start(name, root, reserve, again=again)
    except BaseException:
        shutil.rmtree(root)
        raise
    bill = Bill(root, state / "runs" / name)
    try:
        # At once: a ledger that is deleted early cannot hide what was spent.
        bill.kept.mkdir(parents=True, exist_ok=True)
        yield bill
    finally:
        with _first_stop_held():
            _keep_and_settle(campaign, name, reserve, bill)


def _keep_and_settle(campaign: Campaign, name: str, reserve: float, bill: Bill) -> None:
    """Saves what `root/keep` holds, charges `name` and deletes the scratch folder. A copy that
    does not finish makes the step a fault."""
    if not bill.end:
        bill.end, bill.measured = RECOVERED, measured_cost(bill.root)
    charged = charge(reserve, bill.settled, bill.measured)
    saved = False
    try:
        if (bill.root / "keep").is_dir():
            shutil.copytree(
                bill.root / "keep", bill.kept, dirs_exist_ok=True, copy_function=_copy_whole
            )
        saved = True
    except OSError as error:
        raise NotKept(
            f"{name}: what it left could not all be kept in {bill.kept}"
            f" ({first_line(_first_reason(error), '')}). It is settled as a fault ({RECOVERED}) and charged,"
            " its scratch folder is deleted, and the campaign stops here."
        ) from error
    finally:
        _settle(campaign, name, charged, bill.end if saved else RECOVERED)


def _settle(campaign: Campaign, name: str, charged: float, end: str) -> None:
    try:
        campaign.settle(name, charged, end)
        campaign.recover(measured_cost)
    except OSError as error:
        raise NotKept(
            f"{name}: its end could not be written to the ledger ({error}). The next command"
            " charges it and deletes its scratch folder."
        ) from error


def run_cells(
    state: Path, caps: Config, count: int, token_file: Path | None
) -> Iterator[tuple[str, Outcome]]:
    """Plays the next `count` cells of the plan, or those that are left, and yields each with how
    it ended. It stops after a fault."""
    with recovered(state, caps) as campaign:
        require_preflight(state)
        token = read_token(token_file)
        tasks = {task.name: task for task in load_tasks()}
        for _ in range(count):
            cell = campaign.next_cell()
            if cell is None:
                return
            with billed(campaign, state, cell.name, caps.run_cap) as bill:
                job = Job(
                    tasks[cell.task],
                    cell.route,
                    bill.root,
                    campaign.frozen,
                    caps,
                    token,
                    Limits(),
                )
                outcome = play(job)
                bill.settled, bill.measured = outcome.settled, outcome.measured
                bill.end = outcome.end
            yield cell.name, outcome
            if outcome.end in FAULTS:
                return
