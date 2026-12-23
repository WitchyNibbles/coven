"""evals/pilot/ledger.py: the local caps, the order of the cells, the frozen files and the ledger
of what was spent.

Every amount here is made up, and so are the plugins and `claude`, a script that only says its
version. The temporary folder is the test's own."""

import hashlib
import importlib
import json
import os
import random
import re
import signal
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import reaping
from support import REPO, commit_all, git

EVALS = REPO / "evals"
TASKS = ("bugfix", "coupled", "parallel", "maintenance", "security", "resume")
SEED = 7
RUN_CAP = 1.0
TOTAL_CAP = 12.0
CHECK_RESERVE = 0.05
# A harness that records a start and is then killed, with no chance to clean up.
KILLED = """
import os, signal, sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from pilot import ledger

campaign = ledger.Campaign.open(Path(sys.argv[2]), ledger.Config(1.0, 12.0))
campaign.start(campaign.next_cell().name, Path(sys.argv[3]), 1.0)
os.kill(os.getpid(), signal.SIGKILL)
"""


@pytest.fixture(scope="module")
def ledger() -> Iterator[ModuleType]:
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(EVALS))
        yield importlib.import_module("pilot.ledger")


@pytest.fixture(autouse=True)
def temporary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "tmp"
    folder.mkdir()
    monkeypatch.setenv("TMPDIR", str(folder))
    monkeypatch.setattr(tempfile, "tempdir", None)
    return folder


def write(file: Path, text: str) -> Path:
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")
    return file


def fake_claude(file: Path, says: str = "2.1.355 (Claude Code)", status: int = 0) -> Path:
    write(file, f"#!/bin/sh\necho '{says}'\nexit {status}\n")
    file.chmod(0o755)
    return file


def plugin(folder: Path, version: str) -> Path:
    manifest = {"name": folder.name, "version": version, "dependencies": ["other@somewhere"]}
    write(folder / ".claude-plugin" / "plugin.json", json.dumps(manifest))
    write(folder / "skills" / "hello" / "SKILL.md", "hello\n")
    return folder


@dataclass(frozen=True)
class Sources:
    claude: Path  # a link to the real file, as an installed `claude` is
    coven: Path
    superpowers: Path


@pytest.fixture
def sources(tmp_path: Path) -> Sources:
    real = fake_claude(tmp_path / "versions" / "2.1.355")
    link = tmp_path / "bin" / "claude"
    link.parent.mkdir()
    link.symlink_to(real)
    coven = plugin(tmp_path / "coven-src", "0.4.0")
    for name in ("evals/cases/one.json", "docs/research/report.md", "docs/guide.md"):
        write(coven / name, "text\n")
    git(coven, "init", "-q")
    commit_all(coven)
    return Sources(link, coven, plugin(tmp_path / "superpowers-src", "6.1.0"))


class Pilot:
    """One state folder, and the campaign calls on it with the made-up caps."""

    def __init__(self, ledger: ModuleType, sources: Sources, state: Path) -> None:
        self.ledger = ledger
        self.sources = sources
        self.state = state
        self.config = ledger.Config(RUN_CAP, TOTAL_CAP)
        self.ledger_file = state / "ledger.jsonl"

    def freeze(self) -> Any:
        sources = self.sources
        return self.ledger.freeze(self.state, sources.claude, sources.coven, sources.superpowers)

    def plan(self, frozen: Any = None) -> Any:
        order = self.ledger.plan_order(TASKS, SEED)
        return self.ledger.Campaign.plan(
            self.state, self.config, frozen or self.freeze(), order, SEED
        )

    def open(self) -> Any:
        return self.ledger.Campaign.open(self.state, self.config)

    def planned(self) -> None:
        self.plan().close()

    def log_in(self, campaign: Any, *, charged: float = 0.0, end: str | None = None) -> None:
        campaign.start(self.ledger.LOGIN_CHECK, scratch_root(), CHECK_RESERVE)
        campaign.settle(self.ledger.LOGIN_CHECK, charged, end or self.ledger.PASSED)


@pytest.fixture
def pilot(ledger: ModuleType, sources: Sources, tmp_path: Path) -> Pilot:
    return Pilot(ledger, sources, tmp_path / "state")


def scratch_root() -> Path:
    return Path(tempfile.mkdtemp(prefix="coven-pilot-"))


def run_cell(campaign: Any, charged: float) -> str:
    name: str = campaign.next_cell().name
    campaign.start(name, scratch_root(), RUN_CAP)
    campaign.settle(name, charged, "done")
    return name


# The local config


def test_without_the_local_config_nothing_starts(ledger: ModuleType, tmp_path: Path) -> None:
    file = tmp_path / "pilot.json"
    with pytest.raises(ledger.Refused, match="pilot.json"):
        ledger.read_config(file)
    write(file, '{"run_cap_usd": 1, "total_cap_usd": 12}')
    assert ledger.read_config(file) == ledger.Config(RUN_CAP, TOTAL_CAP)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not json",
        "[1, 12]",
        "{}",
        '{"run_cap_usd": 1}',
        '{"total_cap_usd": 12}',
        '{"run_cap_usd": 0, "total_cap_usd": 12}',
        '{"run_cap_usd": 1, "total_cap_usd": -12}',
        '{"run_cap_usd": "1", "total_cap_usd": 12}',
        '{"run_cap_usd": true, "total_cap_usd": 12}',
        '{"run_cap_usd": 1, "total_cap_usd": null}',
        '{"run_cap_usd": NaN, "total_cap_usd": 12}',
        '{"run_cap_usd": 1, "total_cap_usd": Infinity}',
    ],
)
def test_a_config_without_two_amounts_above_zero_is_refused(
    ledger: ModuleType, tmp_path: Path, text: str
) -> None:
    with pytest.raises(ledger.Refused):
        ledger.read_config(write(tmp_path / "pilot.json", text))


# The order


def test_the_same_seed_gives_the_same_order_and_each_cell_once(ledger: ModuleType) -> None:
    order = ledger.plan_order(TASKS, SEED)
    assert order == ledger.plan_order(TASKS, SEED)
    assert len(order) == len(set(order)) == 12
    assert {cell.task for cell in order} == set(TASKS)
    pairs = list(zip(order[::2], order[1::2], strict=True))
    assert all(first.task == second.task for first, second in pairs)
    assert all({first.route, second.route} == set(ledger.ROUTES) for first, second in pairs)
    assert sum(first.route == "default" for first, _ in pairs) == 3
    assert order[0].name == f"{order[0].task}-{order[0].route}"


def test_another_seed_can_give_another_order(ledger: ModuleType) -> None:
    orders = [ledger.plan_order(TASKS, seed) for seed in range(8)]
    assert len({tuple(cell.task for cell in order) for order in orders}) > 1
    assert len({tuple(cell.route for cell in order) for order in orders}) > 1
    first = [frozenset(c.task for c in order[::2] if c.route == "default") for order in orders]
    assert len(set(first)) > 1  # the seed also picks the tasks that play default first


def test_the_order_is_by_the_digest_of_seed_and_task(ledger: ModuleType) -> None:
    by_digest = sorted(TASKS, key=lambda task: hashlib.sha256(f"{SEED}:{task}".encode()).digest())
    state = random.getstate()
    order = ledger.plan_order(TASKS, SEED)
    assert [cell.task for cell in order[::2]] == by_digest
    assert random.getstate() == state


# The charge and the caps


def test_a_run_without_a_final_total_is_charged_the_whole_cap(ledger: ModuleType) -> None:
    charge = ledger.charge
    assert charge(1.0, None, 0.3) == 1.0
    assert charge(1.0, None, 1.2) == 1.2
    assert charge(1.0, None, None) == 1.0
    assert charge(1.0, 0.4, 0.5) == 0.5
    assert charge(1.0, 0.0, None) == 0.0


@pytest.mark.parametrize(("spent", "starts"), [(11.0, True), (11.01, False)])
def test_a_run_that_could_pass_the_total_does_not_start(
    pilot: Pilot, spent: float, starts: bool
) -> None:
    with pilot.plan() as campaign:
        pilot.log_in(campaign, charged=spent)
        before = pilot.ledger_file.read_bytes()
        cell = campaign.next_cell()
        if starts:
            campaign.start(cell.name, scratch_root(), RUN_CAP)
            assert campaign.next_cell() != cell
        else:
            with pytest.raises(pilot.ledger.Refused, match="total cap"):
                campaign.start(cell.name, scratch_root(), RUN_CAP)
            assert pilot.ledger_file.read_bytes() == before


def test_an_open_run_counts_with_its_reserve(pilot: Pilot) -> None:
    with pilot.plan() as campaign:
        pilot.log_in(campaign, charged=0.5)
        campaign.start(campaign.next_cell().name, scratch_root(), RUN_CAP)
        assert campaign.spent() == 1.5


def test_a_cell_is_started_once_and_one_run_at_a_time(pilot: Pilot) -> None:
    refused = pilot.ledger.Refused
    with pilot.plan() as campaign:
        pilot.log_in(campaign)
        first = run_cell(campaign, 0.5)
        with pytest.raises(refused, match="never played again"):
            campaign.start(first, scratch_root(), RUN_CAP)
        second = campaign.next_cell().name
        campaign.start(second, scratch_root(), RUN_CAP)
        before = pilot.ledger_file.read_bytes()
        with pytest.raises(refused, match="has no end"):
            campaign.start(pilot.ledger.LOGIN_CHECK, scratch_root(), CHECK_RESERVE, again=True)
        for name, charged in ((first, 0.5), (second, -1.0), (second, float("nan"))):
            with pytest.raises(refused):
                campaign.settle(name, charged, "done")
        assert pilot.ledger_file.read_bytes() == before


@pytest.mark.parametrize("reserve", [0.0, -1.0, float("nan"), float("inf")])
def test_a_run_reserves_an_amount_above_zero(pilot: Pilot, reserve: float) -> None:
    with pilot.plan() as campaign:
        with pytest.raises(pilot.ledger.Refused):
            campaign.start(pilot.ledger.LOGIN_CHECK, scratch_root(), reserve)
        assert campaign.spent() == 0.0


def test_every_cell_is_given_once_and_then_none(pilot: Pilot) -> None:
    with pilot.plan() as campaign:
        pilot.log_in(campaign)
        started = [run_cell(campaign, 0.0) for _ in campaign.order]
        assert campaign.next_cell() is None
    assert started == [cell.name for cell in pilot.ledger.plan_order(TASKS, SEED)]


def test_no_cell_is_started_without_a_passed_login_check(pilot: Pilot) -> None:
    with pilot.plan() as campaign:
        with pytest.raises(pilot.ledger.Refused, match="login check"):
            campaign.start(campaign.order[0].name, scratch_root(), RUN_CAP)
        assert not pilot.ledger_file.exists()


@pytest.mark.parametrize("name", ["second in the order", "bugfix-other", "preflight"])
def test_only_the_next_cell_of_the_order_is_started(pilot: Pilot, name: str) -> None:
    with pilot.plan() as campaign:
        pilot.log_in(campaign)
        wanted = campaign.order[1].name if name == "second in the order" else name
        before = pilot.ledger_file.read_bytes()
        with pytest.raises(pilot.ledger.Refused, match="not the next cell"):
            campaign.start(wanted, scratch_root(), RUN_CAP)
        assert pilot.ledger_file.read_bytes() == before


@pytest.mark.parametrize("reserve", [0.99, 0.05])
def test_a_cell_reserves_at_least_a_full_run(pilot: Pilot, reserve: float) -> None:
    with pilot.plan() as campaign:
        pilot.log_in(campaign)
        before = pilot.ledger_file.read_bytes()
        with pytest.raises(pilot.ledger.Refused, match="full run"):
            campaign.start(campaign.order[0].name, scratch_root(), reserve)
        assert pilot.ledger_file.read_bytes() == before
        campaign.start(campaign.order[0].name, scratch_root(), 1.5)
        assert campaign.spent() == 1.5


def test_a_closed_campaign_writes_and_deletes_nothing(pilot: Pilot) -> None:
    root = scratch_root()
    with pilot.plan() as campaign:
        campaign.start(pilot.ledger.LOGIN_CHECK, root, CHECK_RESERVE)
    before = pilot.ledger_file.read_bytes()
    calls: list[Callable[[], object]] = [
        lambda: campaign.start(pilot.ledger.LOGIN_CHECK, scratch_root(), CHECK_RESERVE),
        lambda: campaign.settle(pilot.ledger.LOGIN_CHECK, 0.0, pilot.ledger.PASSED),
        lambda: campaign.recover(lambda _: 0.0),
    ]
    for call in calls:
        with pytest.raises(pilot.ledger.Refused, match="closed"):
            call()
    assert pilot.ledger_file.read_bytes() == before
    assert root.is_dir()


# The login check


def test_no_cell_starts_before_a_login_check_that_passed(pilot: Pilot) -> None:
    refused = pilot.ledger.Refused
    with pilot.plan() as campaign:
        with pytest.raises(refused, match="login check"):
            campaign.next_cell()
        pilot.log_in(campaign, charged=0.05, end="api-error")
        with pytest.raises(refused, match="login check"):
            campaign.next_cell()
        campaign.start(pilot.ledger.LOGIN_CHECK, scratch_root(), CHECK_RESERVE, again=True)
        with pytest.raises(refused, match="login check"):
            campaign.next_cell()
        campaign.settle(pilot.ledger.LOGIN_CHECK, 0.01, pilot.ledger.PASSED)
        assert campaign.next_cell() == campaign.order[0]
        assert campaign.spent() == pytest.approx(0.06)


@pytest.mark.parametrize("end", ["api-error", "passed"])
def test_a_second_login_check_needs_again(pilot: Pilot, end: str) -> None:
    check = pilot.ledger.LOGIN_CHECK
    with pilot.plan() as campaign:
        pilot.log_in(campaign, end=end)
    with pilot.open() as campaign:
        before = pilot.ledger_file.read_bytes()
        with pytest.raises(pilot.ledger.Refused, match="--again"):
            campaign.start(check, scratch_root(), CHECK_RESERVE)
        assert pilot.ledger_file.read_bytes() == before
        campaign.start(check, scratch_root(), CHECK_RESERVE, again=True)
        assert campaign.spent() == CHECK_RESERVE


# A killed harness, and the scratch folders


@pytest.mark.parametrize(("measured", "charged"), [(1.2, 1.2), (0.3, 1.0), (None, 1.0)])
def test_a_killed_harness_is_measured_before_its_folder_is_deleted(
    pilot: Pilot, measured: float | None, charged: float
) -> None:
    with pilot.plan() as campaign:
        pilot.log_in(campaign)
        killed = campaign.next_cell()
    root = scratch_root()
    write(root / "box" / "home" / "transcript.jsonl", "{}\n")
    done = reaping.run_reaped(
        [sys.executable, "-c", KILLED, str(EVALS), str(pilot.state), str(root)],
        timeout=30.0,
        env={**os.environ, "PYTHONPATH": str(REPO / "src")},
    )
    assert done.returncode == -signal.SIGKILL, done.stderr
    seen: list[tuple[Path, bool]] = []

    def measure(folder: Path) -> float | None:
        seen.append((folder, (folder / "box" / "home" / "transcript.jsonl").is_file()))
        return measured

    with pilot.open() as campaign:
        campaign.recover(measure)
        assert campaign.spent() == charged
        assert campaign.next_cell() not in (killed, None)
        campaign.recover(measure)
        assert campaign.spent() == charged
    assert seen == [(root, True)]
    assert not root.exists()
    last = json.loads(pilot.ledger_file.read_text().splitlines()[-1])
    assert (last["name"], last["end"]) == (killed.name, pilot.ledger.RECOVERED)


def test_the_end_is_written_before_the_folder_is_deleted(
    pilot: Pilot, monkeypatch: pytest.MonkeyPatch
) -> None:
    class CrashError(Exception):
        pass

    def crash(*_: object, **__: object) -> None:
        raise CrashError

    with pilot.plan() as campaign:
        root = scratch_root()
        campaign.start(pilot.ledger.LOGIN_CHECK, root, CHECK_RESERVE)
        with monkeypatch.context() as patch:
            patch.setattr(pilot.ledger.shutil, "rmtree", crash)
            with pytest.raises(CrashError):
                campaign.recover(lambda _: 0.04)
    with pilot.open() as campaign:
        assert campaign.spent() == CHECK_RESERVE
        campaign.recover(lambda _: pytest.fail("the run has its end already"))
    assert not root.exists()


def test_a_folder_the_run_closed_to_its_owner_is_deleted_too(pilot: Pilot) -> None:
    root = scratch_root()
    write(root / "box" / "kept" / "file", "text\n")
    (root / "box" / "kept").chmod(0)
    (root / "box").chmod(0)
    with pilot.plan() as campaign:
        campaign.start(pilot.ledger.LOGIN_CHECK, root, CHECK_RESERVE)
        campaign.recover(lambda _: 0.0)
    assert not root.exists()


type Place = Callable[[Path, Path], tuple[Path, Path]]  # (temp, outside) -> (recorded root, kept)


def outside_the_temp_folder(_: Path, outside: Path) -> tuple[Path, Path]:
    kept = outside / "coven-pilot-kept"
    return kept, kept


def with_another_name(temp: Path, _: Path) -> tuple[Path, Path]:
    return temp / "home-kept", temp / "home-kept"


def nested_deeper(temp: Path, _: Path) -> tuple[Path, Path]:
    kept = temp / "other" / "coven-pilot-kept"
    return kept, kept


def a_link_that_leads_out(temp: Path, outside: Path) -> tuple[Path, Path]:
    kept = outside / "coven-pilot-kept"
    (temp / "coven-pilot-link").symlink_to(kept)
    return temp / "coven-pilot-link", kept


def a_link_to_another_scratch_folder(temp: Path, _: Path) -> tuple[Path, Path]:
    (temp / "coven-pilot-link").symlink_to(temp / "coven-pilot-kept")
    return temp / "coven-pilot-link", temp / "coven-pilot-kept"


def dots_that_lead_out(temp: Path, outside: Path) -> tuple[Path, Path]:
    return temp / "coven-pilot-x" / ".." / ".." / outside.name, outside


def dots_back_to_the_temp_folder(temp: Path, _: Path) -> tuple[Path, Path]:
    return temp / "coven-pilot-x" / "..", temp / "neighbour"


PLACES = [
    outside_the_temp_folder,
    with_another_name,
    nested_deeper,
    a_link_that_leads_out,
    a_link_to_another_scratch_folder,
    dots_that_lead_out,
    dots_back_to_the_temp_folder,
]


def recorded(pilot: Pilot, root: Path) -> str:
    """A start as another harness, or one with another temp folder, would have written it, on the
    files of the plan."""
    facts = json.loads((pilot.state / "campaign.json").read_text())["facts"]
    frozen = " ".join(facts[f"{name}_sha256"] for name in ("claude", "coven", "superpowers"))
    record = {"event": "start", "name": pilot.ledger.LOGIN_CHECK, "root": str(root)}
    return json.dumps(record | {"reserve": CHECK_RESERVE, "frozen": frozen}) + "\n"


def set_up(place: Place, temporary: Path, tmp_path: Path) -> tuple[Path, Path]:
    (temporary / "coven-pilot-x").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    root, kept = place(temporary, outside)
    write(kept / "file", "text\n")
    return root, kept


def nothing_yet(temp: Path, _: Path) -> tuple[Path, Path]:
    return temp / "coven-pilot-later", temp / "neighbour"


@pytest.mark.parametrize("place", [*PLACES, nothing_yet])
def test_a_root_that_recover_would_not_delete_is_not_started_in(
    pilot: Pilot, temporary: Path, tmp_path: Path, place: Place
) -> None:
    root, _ = set_up(place, temporary, tmp_path)
    with pilot.plan() as campaign:
        with pytest.raises(pilot.ledger.Refused, match="scratch folder"):
            campaign.start(pilot.ledger.LOGIN_CHECK, root, CHECK_RESERVE)
        assert not pilot.ledger_file.exists()


@pytest.mark.parametrize("place", PLACES)
def test_recover_deletes_only_a_scratch_folder_right_in_the_temp_folder(
    pilot: Pilot, temporary: Path, tmp_path: Path, place: Place
) -> None:
    root, kept = set_up(place, temporary, tmp_path)
    pilot.planned()
    pilot.ledger_file.write_text(recorded(pilot, root))
    with pilot.open() as campaign:
        with pytest.raises(pilot.ledger.Refused, match=re.escape(str(root))):
            campaign.recover(lambda _: 0.0)
        assert campaign.spent() == CHECK_RESERVE
    last = json.loads(pilot.ledger_file.read_text().splitlines()[-1])
    assert (last["event"], last["end"]) == ("end", pilot.ledger.RECOVERED)
    assert (kept / "file").read_text() == "text\n"


def test_another_temp_folder_loses_neither_the_spend_nor_the_word_of_the_root(
    pilot: Pilot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = scratch_root()
    with pilot.plan() as campaign:
        campaign.start(pilot.ledger.LOGIN_CHECK, root, CHECK_RESERVE)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    with monkeypatch.context() as patch:
        patch.setattr(tempfile, "tempdir", str(elsewhere))
        with pilot.open() as campaign:
            with pytest.raises(pilot.ledger.Refused, match=re.escape(str(root))):
                campaign.recover(lambda _: 0.4)
            assert campaign.spent() == 0.4
    assert root.is_dir()
    with pilot.open() as campaign:
        campaign.recover(lambda _: pytest.fail("the run has its end already"))
    assert not root.exists()


def test_a_folder_that_cannot_be_deleted_holds_back_no_other(pilot: Pilot, tmp_path: Path) -> None:
    stuck = tmp_path / "coven-pilot-stuck"
    stuck.mkdir()
    pilot.planned()
    end = {"event": "end", "name": pilot.ledger.LOGIN_CHECK, "charged": 0.0, "end": "passed"}
    pilot.ledger_file.write_text(recorded(pilot, stuck) + json.dumps(end) + "\n")
    root = scratch_root()
    with pilot.open() as campaign:
        campaign.start(campaign.order[0].name, root, RUN_CAP)
        with pytest.raises(pilot.ledger.Refused, match="coven-pilot-stuck"):
            campaign.recover(lambda _: 0.4)
        assert campaign.spent() == RUN_CAP
    assert not root.exists()
    assert stuck.is_dir()


# The ledger file


def test_a_torn_last_line_is_dropped_and_another_broken_line_is_refused(pilot: Pilot) -> None:
    with pilot.plan() as campaign:
        pilot.log_in(campaign, charged=0.5)
    whole = pilot.ledger_file.read_bytes()
    # A torn start never ran; the next record does not run into it.
    pilot.ledger_file.write_bytes(whole + b'{"event": "start", "name": "' + b"x" * 500)
    with pilot.open() as campaign:
        assert campaign.spent() == 0.5
        run_cell(campaign, 0.25)
    after = pilot.ledger_file.read_bytes()
    assert after.startswith(whole)
    assert after.endswith(b"}\n")
    assert b"xxx" not in after
    with pilot.open() as campaign:
        assert campaign.spent() == 0.75
    # A torn end, here one that only lacks its line break, leaves its start open.
    pilot.ledger_file.write_bytes(pilot.ledger_file.read_bytes()[:-1])
    with pilot.open() as campaign:
        assert campaign.spent() == 1.5
        campaign.recover(lambda _: None)
    with pilot.open() as campaign:
        assert campaign.spent() == 1.5
    # The same cut line with its line break is not a torn one.
    pilot.ledger_file.write_bytes(pilot.ledger_file.read_bytes() + b'{"event": "start", "na\n')
    with pytest.raises(pilot.ledger.Refused, match="broken"):
        pilot.open()


def test_a_record_is_on_disk_when_the_call_returns(
    pilot: Pilot, monkeypatch: pytest.MonkeyPatch
) -> None:
    synced: list[bytes] = []
    real = os.fsync

    def fsync(descriptor: int) -> None:
        if os.path.samestat(os.fstat(descriptor), pilot.ledger_file.stat()):
            synced.append(pilot.ledger_file.read_bytes())
        real(descriptor)

    with pilot.plan() as campaign:
        pilot.log_in(campaign)
        monkeypatch.setattr(pilot.ledger.os, "fsync", fsync)
        campaign.start(campaign.next_cell().name, scratch_root(), RUN_CAP)
        assert synced == [pilot.ledger_file.read_bytes()]


START = b'{"event": "start", "name": "x", "root": "/nowhere", "reserve": 1.0}\n'


@pytest.mark.parametrize(
    "broken",
    [
        b"{not json}\n",
        b"\n",
        b"\xff\n",
        b"[1]\n",
        b'{"event": "wipe"}\n',
        b'{"event": "start", "name": "x", "root": "/nowhere", "reserve": NaN}\n',
        b'{"event": "start", "name": "x", "reserve": 1.0}\n',
        b'{"event": "end", "name": "x", "charged": 1.0, "end": "done"}\n',
        START + START,
        START + b'{"event": "end", "name": "y", "charged": 1.0, "end": "done"}\n',
        START + b'{"event": "end", "name": "x", "charged": -1.0, "end": "done"}\n',
    ],
    ids=[
        "not json",
        "empty",
        "not utf-8",
        "not an object",
        "unknown event",
        "no finite reserve",
        "no root",
        "end without start",
        "start over an open one",
        "end of another run",
        "negative charge",
    ],
)
def test_every_kind_of_broken_line_is_refused(pilot: Pilot, broken: bytes) -> None:
    with pilot.plan() as campaign:
        pilot.log_in(campaign)
    content = pilot.ledger_file.read_bytes() + broken
    pilot.ledger_file.write_bytes(content)
    with pytest.raises(pilot.ledger.Refused, match="broken"):
        pilot.open()
    assert pilot.ledger_file.read_bytes() == content


@pytest.mark.parametrize(
    "left", [None, b"", b'{"event": "start"'], ids=["gone", "empty", "only a torn line"]
)
def test_nothing_resets_what_was_spent(pilot: Pilot, left: bytes | None) -> None:
    refused = pilot.ledger.Refused
    with pilot.plan() as campaign:
        pilot.log_in(campaign)
        name = run_cell(campaign, 0.5)
        frozen = campaign.frozen
    with pytest.raises(refused, match="holds a run"):
        pilot.freeze()
    with pytest.raises(refused, match="holds a run"):
        pilot.plan(frozen)
    with pilot.open() as campaign:
        assert campaign.spent() == 0.5
    write(pilot.state / "runs" / name / "outcome.json", "{}\n")
    pilot.ledger_file.unlink()
    if left is not None:
        pilot.ledger_file.write_bytes(left)
    for call in (pilot.open, pilot.freeze, lambda: pilot.plan(frozen)):
        with pytest.raises(refused, match="ledger is gone"):
            call()
    assert (pilot.ledger_file.read_bytes() if pilot.ledger_file.exists() else None) == left


def test_a_new_plan_before_the_first_run_keeps_what_was_spent(pilot: Pilot) -> None:
    with pilot.plan() as campaign:
        pilot.log_in(campaign, charged=0.05)
    with pilot.plan() as campaign:
        assert campaign.spent() == 0.05


def test_a_second_harness_is_refused_while_the_first_holds_the_lock(pilot: Pilot) -> None:
    refused = pilot.ledger.Refused
    frozen = pilot.freeze()
    with pilot.plan(frozen):
        for call in (pilot.open, pilot.freeze, lambda: pilot.plan(frozen)):
            with pytest.raises(refused, match="lock"):
                call()
    with pilot.open(), pytest.raises(refused, match="lock"):
        pilot.open()
    pilot.open().close()


def test_without_a_plan_there_is_no_campaign(pilot: Pilot) -> None:
    pilot.freeze()
    with pytest.raises(pilot.ledger.Refused, match="plan"):
        pilot.open()


@pytest.mark.parametrize(
    "text",
    ["", "[]", '{"seed": 1}', '{"seed": 1, "order": [["a", "default"]]}'],
    ids=["empty", "not an object", "fields missing", "half a plan"],
)
def test_a_broken_campaign_file_is_refused(pilot: Pilot, text: str) -> None:
    pilot.planned()
    write(pilot.state / "campaign.json", text)
    with pytest.raises(pilot.ledger.Refused, match="broken"):
        pilot.open()


# The frozen files


def test_freeze_keeps_copies_and_records_what_they_are(pilot: Pilot, sources: Sources) -> None:
    frozen = pilot.freeze()
    real = sources.claude.resolve()
    assert not frozen.claude.is_symlink()
    assert frozen.claude.read_bytes() == real.read_bytes()
    assert frozen.claude.stat().st_mode & 0o100
    assert frozen.facts["claude_sha256"] == hashlib.sha256(real.read_bytes()).hexdigest()
    assert frozen.facts["claude_version"] == "2.1.355"
    assert frozen.facts["coven_version"] == "0.4.0"
    assert frozen.facts["superpowers_version"] == "6.1.0"
    assert frozen.facts["coven_commit"] == git(sources.coven, "rev-parse", "HEAD").strip()
    assert (frozen.coven / "docs" / "guide.md").is_file()
    assert not (frozen.coven / "evals").exists()
    assert not (frozen.coven / "docs" / "research").exists()
    assert (frozen.superpowers / "skills" / "hello" / "SKILL.md").is_file()
    for folder in (frozen.claude, frozen.coven, frozen.superpowers):
        assert folder.is_relative_to(pilot.state)


def test_an_opened_campaign_uses_the_frozen_copies_and_the_planned_order(
    pilot: Pilot, sources: Sources
) -> None:
    frozen = pilot.freeze()
    pilot.plan(frozen).close()
    # The sources may change after the freeze: the runs do not use them.
    write(sources.coven / "skills" / "hello" / "SKILL.md", "changed\n")
    fake_claude(sources.claude.resolve(), "2.2.0 (Claude Code)")
    with pilot.open() as campaign:
        assert campaign.frozen == frozen
        assert campaign.seed == SEED
        assert campaign.order == pilot.ledger.plan_order(TASKS, SEED)


CHANGES: dict[str, Callable[[Any], None]] = {
    "claude": lambda frozen: fake_claude(frozen.claude, "2.2.0 (Claude Code)"),
    "claude gone": lambda frozen: frozen.claude.unlink(),
    "file changed": lambda frozen: write(frozen.coven / "skills/hello/SKILL.md", "other\n"),
    "file added": lambda frozen: write(frozen.superpowers / "hooks/extra.py", "pass\n"),
    "file removed": lambda frozen: (frozen.superpowers / "skills/hello/SKILL.md").unlink(),
    "mode": lambda frozen: (frozen.coven / "skills/hello/SKILL.md").chmod(0o755),
    "link": lambda frozen: (frozen.coven / "link").symlink_to("/nowhere"),
}


@pytest.mark.parametrize("change", CHANGES)
def test_a_changed_frozen_file_is_refused(pilot: Pilot, change: str) -> None:
    frozen = pilot.freeze()
    pilot.plan(frozen).close()
    CHANGES[change](frozen)
    with pytest.raises(pilot.ledger.Refused, match="changed"):
        pilot.open()


def test_freeze_can_be_done_again_before_the_first_run(pilot: Pilot, sources: Sources) -> None:
    pilot.planned()
    write(sources.coven / "skills" / "hello" / "SKILL.md", "fixed\n")
    commit_all(sources.coven)
    frozen = pilot.freeze()
    assert (frozen.coven / "skills" / "hello" / "SKILL.md").read_text() == "fixed\n"
    with pytest.raises(pilot.ledger.Refused, match="changed"):
        pilot.open()


@pytest.mark.parametrize(("says", "status"), [("no version here", 0), ("2.1.355 (Claude Code)", 1)])
def test_a_claude_that_does_not_say_its_version_is_not_frozen(
    pilot: Pilot, sources: Sources, says: str, status: int
) -> None:
    fake_claude(sources.claude.resolve(), says, status)
    with pytest.raises(sys.modules["scratch"].SetupError, match="version"):
        pilot.freeze()


def test_a_plugin_without_a_version_is_not_frozen(pilot: Pilot, sources: Sources) -> None:
    write(sources.superpowers / ".claude-plugin" / "plugin.json", '{"name": "superpowers"}')
    with pytest.raises(sys.modules["scratch"].SetupError, match="version"):
        pilot.freeze()


def link_in(sources: Sources, tree: str, target: str) -> None:
    """A link `skills/link` in the plugin `tree`, committed when that is coven."""
    folder = sources.coven if tree == "coven" else sources.superpowers
    (folder / "skills" / "link").symlink_to(target)
    if tree == "coven":
        commit_all(folder)


@pytest.mark.parametrize("tree", ["coven", "superpowers"])
@pytest.mark.parametrize(
    "target",
    ["{outside}", "../../outside.txt", "../../claude", "{source}/skills/hello/SKILL.md"],
    ids=["absolute", "up and out", "to a sibling copy", "back into the source"],
)
def test_a_link_that_leaves_its_tree_is_not_frozen(
    pilot: Pilot, sources: Sources, tmp_path: Path, tree: str, target: str
) -> None:
    source = sources.coven if tree == "coven" else sources.superpowers
    outside = write(tmp_path / "outside.txt", "text\n")
    link_in(sources, tree, target.format(outside=outside, source=source))
    with pytest.raises(pilot.ledger.Refused, match="link"):
        pilot.freeze()


@pytest.mark.parametrize("tree", ["coven", "superpowers"])
def test_a_link_within_its_tree_is_frozen(pilot: Pilot, sources: Sources, tree: str) -> None:
    link_in(sources, tree, "hello/SKILL.md")
    frozen = pilot.freeze()
    pilot.plan(frozen).close()
    copy = frozen.coven if tree == "coven" else frozen.superpowers
    assert (copy / "skills" / "link").is_symlink()
    pilot.open().close()


def change_a_file(coven: Path) -> None:
    write(coven / "docs" / "guide.md", "other\n")


def delete_a_file(coven: Path) -> None:
    (coven / "docs" / "guide.md").unlink()


def stage_a_new_file(coven: Path) -> None:
    write(coven / "skills" / "new.md", "new\n")
    git(coven, "add", "skills/new.md")


@pytest.mark.parametrize("change", [change_a_file, delete_a_file, stage_a_new_file])
def test_a_coven_with_uncommitted_changes_is_not_frozen(
    pilot: Pilot, sources: Sources, change: Callable[[Path], None]
) -> None:
    pilot.planned()
    change(sources.coven)
    with pytest.raises(pilot.ledger.Refused, match="uncommitted"):
        pilot.freeze()
    pilot.open().close()  # the files frozen before are still there


def test_an_untracked_file_is_neither_copied_nor_in_the_way(pilot: Pilot, sources: Sources) -> None:
    write(sources.coven / "skills" / "scratch.md", "not tracked\n")
    assert not (pilot.freeze().coven / "skills" / "scratch.md").exists()


def test_a_claude_that_hangs_is_told_the_time_it_was_given(
    pilot: Pilot, monkeypatch: pytest.MonkeyPatch
) -> None:
    given: list[float] = []

    def hang(argv: list[str], *, timeout: float, **_: object) -> None:
        given.append(timeout)
        raise subprocess.TimeoutExpired(argv, timeout)

    monkeypatch.setattr(pilot.ledger, "run_reaped", hang)
    with pytest.raises(sys.modules["scratch"].SetupError) as refused:
        pilot.freeze()
    assert f"did not answer in {given[0]:g} s" in str(refused.value)
