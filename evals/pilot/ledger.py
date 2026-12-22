"""What a pilot campaign may spend and what it has spent: the local caps, the order of the cells,
the frozen files and the ledger.

A state folder holds one campaign: `campaign.json` (the order, the frozen files and what they are),
`frozen/`, `ledger.jsonl` and, written by the harness, `runs/`. The ledger is append-only: a `start`
is on disk before its run does anything and an `end` says what it cost. A start without an end is a
run whose harness died. The file lock is held for as long as a `Campaign` is open.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from types import TracebackType
from typing import IO, Final, Self, TypeGuard

from scratch import SetupError, copy_coven, git, search_path

from coven import claude_version, safe_json
from coven.errors import CovenError
from coven.proc import run_reaped

ROUTES: Final = ("default", "adaptive")
LOGIN_CHECK: Final = "login-check"  # the ledger's name for the paid login check
PASSED: Final = "passed"  # how a login check that passed ends
RECOVERED: Final = "crash"  # how a run whose harness died ends
ROOT_PREFIX: Final = "coven-pilot-"  # of a run's scratch folder in the temp folder


class Refused(Exception):
    """The message says which rule."""


@dataclass(frozen=True)
class Config:
    run_cap: float
    total_cap: float


def _is_amount(value: object) -> TypeGuard[int | float]:
    """A finite number that is not below 0."""
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and 0 <= value <= sys.float_info.max
    )


def read_config(file: Path) -> Config:
    """The caps of `pilot.json`. There are no defaults."""
    try:
        data = safe_json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise Refused(f"{file} cannot be read as JSON ({type(error).__name__})") from error
    fields = data if isinstance(data, dict) else {}
    caps = []
    for name in ("run_cap_usd", "total_cap_usd"):
        value = fields.get(name)
        if not _is_amount(value) or not value:
            raise Refused(f"{file} needs {name}, a number above 0")
        caps.append(float(value))
    return Config(*caps)


@dataclass(frozen=True)
class Cell:
    task: str
    route: str

    @property
    def name(self) -> str:
        return f"{self.task}-{self.route}"


def by_digest(names: Sequence[str], salt: str) -> list[str]:
    """`names` in the order of the SHA-256 of `salt` and name: the same for the same salt."""
    return sorted(names, key=lambda name: hashlib.sha256(f"{salt}:{name}".encode()).digest())


def plan_order(tasks: Sequence[str], seed: int) -> tuple[Cell, ...]:
    """The cells in the order `seed` gives: the tasks by the SHA-256 of seed and task, both routes
    of a task back to back, and half of the tasks, picked by a second digest, with `default`
    first."""
    default_first = set(by_digest(tasks, f"{seed}:first")[: len(tasks) // 2])
    return tuple(
        Cell(task, route)
        for task in by_digest(tasks, str(seed))
        for route in (ROUTES if task in default_first else ROUTES[::-1])
    )


def charge(cap: float, settled: float | None, measured: float | None) -> float:
    """What a run costs the total: never less than what was measured, nor than its own total; a
    run without one costs at least its whole cap."""
    floor = cap if settled is None else settled
    return floor if measured is None else max(floor, measured)


# The frozen files


@dataclass(frozen=True)
class Frozen:
    """The copies the runs use, and what they are."""

    claude: Path
    coven: Path
    superpowers: Path
    facts: Mapping[str, str]


def _file_digest(file: Path) -> str:
    with file.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _tree_digest(folder: Path) -> str:
    """One SHA-256 over the name, kind, mode and content of everything under `folder`."""
    digest = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            content = os.readlink(path)
        else:
            content = _file_digest(path) if stat.S_ISREG(mode) else ""
        digest.update(json.dumps([str(path.relative_to(folder)), mode, content]).encode())
    return digest.hexdigest()


def _digests(claude: Path, coven: Path, superpowers: Path) -> dict[str, str]:
    return {
        "claude_sha256": _file_digest(claude),
        "coven_sha256": _tree_digest(coven),
        "superpowers_sha256": _tree_digest(superpowers),
    }


def _claude_version(claude: Path) -> str:
    """What `claude --version` says, asked with a home of its own."""
    with tempfile.TemporaryDirectory() as home:
        environment = {"PATH": search_path(), "HOME": home, "DISABLE_AUTOUPDATER": "1"}

        def run(argv: list[str]) -> subprocess.CompletedProcess[str]:
            return run_reaped(
                [str(claude), *argv[1:]], timeout=claude_version.TIMEOUT, env=environment
            )

        try:
            return claude_version.dotted(claude_version.installed(run))
        except CovenError as error:
            raise SetupError(f"no version of {claude}: {error}") from error


def _plugin_version(plugin: Path) -> str:
    manifest = plugin / ".claude-plugin" / "plugin.json"
    try:
        data = safe_json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SetupError(f"{manifest} cannot be read as JSON: {error}") from error
    version = data.get("version") if isinstance(data, dict) else None
    if not isinstance(version, str):
        raise SetupError(f"{manifest} names no version")
    return version


def _refuse_uncommitted(coven: Path) -> None:
    """`copy_coven` copies the tracked files as they are, and the recorded commit must say what
    they hold."""
    if git(coven, "status", "--porcelain", "--untracked-files=no"):
        raise Refused(f"{coven} has uncommitted changes: commit them before the freeze")


def _refuse_links_out(tree: Path) -> None:
    """A link is hashed by its text alone, so what it leads to must be in the tree."""
    real = tree.resolve()
    for path in tree.rglob("*"):
        if path.is_symlink() and not Path(os.path.realpath(path)).is_relative_to(real):
            raise Refused(f"the link {path.relative_to(tree)} in {tree.name} leads out of it")


def freeze(state: Path, claude: Path, coven: Path, superpowers: Path) -> Frozen:
    """Copies the file behind `claude` and both plugins under `state`, and records what they are.

    Refused once the ledger holds a run: the runs of one campaign all use the same files."""
    state = state.resolve()
    with _take_lock(state):
        _refuse_after_a_run(state)
        _refuse_uncommitted(coven)
        target = state / "frozen"
        if target.exists():
            _delete_tree(target)
        target.mkdir()
        binary, plugin, other = (target / name for name in ("claude", "coven", "superpowers"))
        shutil.copy(claude.resolve(), binary)
        copy_coven(coven, plugin)
        shutil.copytree(superpowers, other, symlinks=True)
        _refuse_links_out(plugin)
        _refuse_links_out(other)
        facts = {
            **_digests(binary, plugin, other),
            "claude_version": _claude_version(binary),
            "coven_version": _plugin_version(plugin),
            "coven_commit": git(coven, "rev-parse", "HEAD").strip(),
            "superpowers_version": _plugin_version(other),
        }
    return Frozen(binary, plugin, other, facts)


# The files of a state folder


def _take_lock(state: Path) -> IO[bytes]:
    """The state folder's lock file, locked until it is closed."""
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with ExitStack() as held:
        lock = held.enter_context((state / "lock").open("ab"))
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise Refused(f"another harness holds the lock of {state}") from error
        held.pop_all()
    return lock


def _sync_folder(folder: Path) -> None:
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


@dataclass(frozen=True)
class _Run:
    """A start, and its end once there is one."""

    name: str
    root: Path
    reserve: float
    charged: float | None = None
    end: str = ""
    frozen: str = ""  # the frozen CLI and plugins it started on


def _apply(runs: list[_Run], record: object) -> None:
    """Folds one record of the ledger into `runs`; ValueError when it cannot be one."""
    open_run = runs[-1] if runs and runs[-1].charged is None else None
    match record:
        case {"event": "start", "name": str(name), "root": str(root), "reserve": reserve, **more}:
            if open_run is not None:
                raise ValueError(f"{open_run.name} has no end yet: recover first")
            if not _is_amount(reserve) or not reserve:
                raise ValueError("a reserve is a number above 0")
            frozen = str(more.get("frozen", ""))
            runs.append(_Run(name, Path(root), float(reserve), frozen=frozen))
        case {"event": "end", "name": str(name), "charged": charged, "end": str(end)}:
            if open_run is None or open_run.name != name:
                raise ValueError(f"{name} has no open start")
            if not _is_amount(charged):
                raise ValueError("a charge is a number that is not below 0")
            runs[-1] = replace(open_run, charged=float(charged), end=end)
        case _:
            raise ValueError("neither a start nor an end")


def _read_ledger(state: Path) -> tuple[list[_Run], int]:
    """The runs of the ledger, and the length of its whole lines: a last line without its line
    break was cut off while it was written and counts for nothing."""
    file, kept = state / "ledger.jsonl", state / "runs"
    data = file.read_bytes() if file.exists() else b""
    length = data.rfind(b"\n") + 1
    if not length and kept.is_dir() and any(kept.iterdir()):
        raise Refused(
            f"the ledger is gone or has no whole line, but {kept} is not empty: what was spent is"
            " unknown"
        )
    runs: list[_Run] = []
    for number, line in enumerate(data[:length].split(b"\n")[:-1], start=1):
        try:
            _apply(runs, safe_json.loads(line.decode("utf-8")))
        except ValueError as error:
            raise Refused(f"line {number} of {file} is broken: {error}") from error
    return runs, length


def _files_of(frozen: Frozen) -> str:
    """The frozen CLI and plugins, as their digests name them."""
    names = ("claude_sha256", "coven_sha256", "superpowers_sha256")
    return " ".join(frozen.facts.get(name, "") for name in names)


def _refuse_after_a_run(state: Path) -> None:
    """A login check is not a run: before the first one, the campaign may still be planned anew."""
    runs, _ = _read_ledger(state)
    if any(run.name != LOGIN_CHECK for run in runs):
        raise Refused("the ledger holds a run: the frozen files and the plan stay")


def _write_campaign(state: Path, frozen: Frozen, order: Sequence[Cell], seed: int) -> None:
    record = {
        "seed": seed,
        "order": [asdict(cell) for cell in order],
        "claude": str(frozen.claude),
        "coven": str(frozen.coven),
        "superpowers": str(frozen.superpowers),
        "facts": dict(frozen.facts),
    }
    draft = state / "campaign.tmp"
    with draft.open("w", encoding="utf-8") as file:
        json.dump(record, file, indent=2)
        file.flush()
        os.fsync(file.fileno())
    draft.replace(state / "campaign.json")
    _sync_folder(state)


def _parse_cell(record: object) -> Cell:
    match record:
        case {"task": str(task), "route": str(route)}:
            return Cell(task, route)
        case _:
            raise ValueError("not a cell")


def _parse_campaign(record: object) -> tuple[Frozen, tuple[Cell, ...], int]:
    match record:
        case {
            "seed": int(seed),
            "order": list(cells),
            "claude": str(claude),
            "coven": str(coven),
            "superpowers": str(superpowers),
            "facts": dict(facts),
        }:
            kept = {str(name): str(value) for name, value in facts.items()}
            frozen = Frozen(Path(claude), Path(coven), Path(superpowers), kept)
            return frozen, tuple(_parse_cell(cell) for cell in cells), seed
        case _:
            raise ValueError("not a campaign")


def _read_campaign(state: Path) -> tuple[Frozen, tuple[Cell, ...], int]:
    """The plan as `plan` wrote it, its frozen files checked against what they were."""
    file = state / "campaign.json"
    try:
        record = safe_json.loads(file.read_text(encoding="utf-8"))
        frozen, order, seed = _parse_campaign(record)
    except FileNotFoundError as error:
        raise Refused(f"there is no campaign in {state}: plan first") from error
    except ValueError as error:
        raise Refused(f"{file} is broken: {error}") from error
    try:
        now = _digests(frozen.claude, frozen.coven, frozen.superpowers)
    except OSError as error:
        raise Refused(f"a frozen file has changed: {error}") from error
    for name, digest in now.items():
        if frozen.facts.get(name) != digest:
            raise Refused(f"the frozen {name.removesuffix('_sha256')} has changed since the plan")
    return frozen, order, seed


# The scratch folders


def _delete_tree(folder: Path) -> None:
    """`shutil.rmtree`, also of folders whose owner may not list or change them."""
    folder.chmod(stat.S_IRWXU)
    for parent, names, _ in os.walk(folder):
        for name in names:  # before the walk goes into it
            path = Path(parent, name)
            if not path.is_symlink():
                path.chmod(stat.S_IRWXU)
    shutil.rmtree(folder)


def planned_frozen(state: Path) -> Frozen | None:
    """The frozen files of the campaign in `state`, checked; None when none is planned."""
    if not (state / "campaign.json").exists():
        return None
    return _read_campaign(state.resolve())[0]


def _is_scratch(root: Path) -> bool:
    """Whether `root` is a folder `coven-pilot-*` right in the temp folder, by its real path, so
    that no link and no `..` can lead a deletion elsewhere."""
    real = root.resolve()
    return (
        not root.is_symlink()
        and real.is_dir()
        and real.parent == Path(tempfile.gettempdir()).resolve()
        and real.name.startswith(ROOT_PREFIX)
    )


# The campaign


class Campaign:
    """An open campaign. It holds the state folder's lock until it is closed."""

    def __init__(
        self,
        state: Path,
        config: Config,
        lock: IO[bytes],
        plan: tuple[Frozen, tuple[Cell, ...], int],
    ) -> None:
        self.frozen, self.order, self.seed = plan
        _read_ledger(state)  # a broken or lost one is refused at once
        self._state = state
        self._config = config
        self._lock = lock

    @classmethod
    def plan(
        cls,
        state: Path,
        config: Config,
        frozen: Frozen,
        order: Sequence[Cell],
        seed: int,
    ) -> Campaign:
        """Writes the plan and opens it. Refused once the ledger holds a run; what was spent
        stays."""
        state = state.resolve()
        with ExitStack() as held:
            lock = held.enter_context(_take_lock(state))
            _refuse_after_a_run(state)
            _write_campaign(state, frozen, order, seed)
            campaign = cls(state, config, lock, _read_campaign(state))
            held.pop_all()
        return campaign

    @classmethod
    def open(cls, state: Path, config: Config) -> Campaign:
        """The planned campaign, if no other harness has it open and its frozen files are as they
        were."""
        state = state.resolve()
        with ExitStack() as held:
            lock = held.enter_context(_take_lock(state))
            campaign = cls(state, config, lock, _read_campaign(state))
            held.pop_all()
        return campaign

    def close(self) -> None:
        self._lock.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        _kind: type[BaseException] | None,
        _error: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        self.close()

    def spent(self) -> float:
        """What the runs were charged; one without an end counts with its reserve."""
        runs, _ = _read_ledger(self._state)
        return math.fsum(run.reserve if run.charged is None else run.charged for run in runs)

    def ended(self) -> list[tuple[str, float, str]]:
        """(name, charged, end) of each run that ended, the login checks too, in their order."""
        runs, _ = _read_ledger(self._state)
        return [(run.name, run.charged, run.end) for run in runs if run.charged is not None]

    def next_cell(self) -> Cell | None:
        """The first cell of the order that was never started; None when all were."""
        runs, _ = _read_ledger(self._state)
        checks = [run for run in runs if run.name == LOGIN_CHECK]
        if not checks or checks[-1].end != PASSED:
            raise Refused("no cell starts before a login check has passed")
        if checks[-1].frozen != _files_of(self.frozen):
            raise Refused(
                "the login check that passed ran on other frozen files than the plan's: a new one"
                " is needed, with the user's yes, given with login-check --again"
            )
        started = {run.name for run in runs}
        return next((cell for cell in self.order if cell.name not in started), None)

    def start(self, name: str, root: Path, reserve: float, *, again: bool = False) -> None:
        """Records that `name` starts in `root` and may cost `reserve`, before it does anything.
        A login check after the first one needs `again`."""
        self._refuse_closed()
        if name == LOGIN_CHECK:
            self._refuse_unasked_check(again)
        else:
            self._refuse_cell(name, reserve)
        if not _is_scratch(root):
            raise Refused(f"{root} is no scratch folder that recover would delete")
        if math.fsum((self.spent(), reserve)) > self._config.total_cap:
            raise Refused(f"{name} could pass the total cap")
        self._append(
            {
                "event": "start",
                "name": name,
                "root": str(root.absolute()),
                "reserve": reserve,
                "frozen": _files_of(self.frozen),
            }
        )

    def settle(self, name: str, charged: float, end: str) -> None:
        """Records what the open run `name` cost and how it ended."""
        self._refuse_closed()
        self._append({"event": "end", "name": name, "charged": charged, "end": end})

    def recover(self, measure: Callable[[Path], float | None]) -> None:
        """Ends the run whose harness died, charged by what `measure` finds in its root and at
        least by its reserve, and then deletes every run's root that is still there. Refused at
        the end when one is there that is no scratch folder, such as after the temp folder
        changed."""
        self._refuse_closed()
        runs, _ = _read_ledger(self._state)
        if runs and runs[-1].charged is None:
            last = runs[-1]
            self.settle(last.name, charge(last.reserve, None, measure(last.root)), RECOVERED)
        left = []
        for run in runs:
            if _is_scratch(run.root):
                _delete_tree(run.root.resolve())
            elif run.root.exists(follow_symlinks=False):
                left.append(str(run.root))
        if left:
            raise Refused(
                f"not deleted, as only a folder {ROOT_PREFIX}* right in the temp folder is:"
                f" {', '.join(left)}"
            )

    def _refuse_closed(self) -> None:
        if self._lock.closed:
            raise Refused("the campaign is closed: without its lock it changes nothing")

    def _refuse_unasked_check(self, again: bool) -> None:
        runs, _ = _read_ledger(self._state)
        if not again and any(run.name == LOGIN_CHECK for run in runs):
            raise Refused(
                "a login check was started before: a second one needs the user's yes, given with"
                " the campaign command's --again"
            )

    def _refuse_cell(self, name: str, reserve: float) -> None:
        cell = self.next_cell()
        if cell is None or cell.name != name:
            raise Refused(
                f"{name} is not the next cell of the plan: one that was started is never played again"
            )
        if reserve < self._config.run_cap:
            raise Refused(f"{name} must reserve a full run")

    def _append(self, record: Mapping[str, object]) -> None:
        """Writes `record` after the whole lines, over a torn one, and waits for the disk."""
        ledger = self._state / "ledger.jsonl"
        runs, length = _read_ledger(self._state)
        try:
            _apply(runs, record)  # what could not be read back is not written
        except ValueError as error:
            raise Refused(f"{record['name']}: {error}") from error
        line = (json.dumps(record) + "\n").encode()
        descriptor = os.open(ledger, os.O_WRONLY | os.O_CREAT, 0o600)
        with os.fdopen(descriptor, "wb") as file:
            file.truncate(length)
            file.seek(length)
            file.write(line)
            file.flush()
            os.fsync(file.fileno())
        _sync_folder(self._state)
