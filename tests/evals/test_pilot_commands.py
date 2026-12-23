"""The pilot's commands, each in a process of its own, on a committed copy of the harness with a fake
`claude` and a fake `bwrap`. `pilot_child.py` runs them from the real `evals/`, with the door to the
API on a closed port of this machine, and they get a new environment, so nothing of a test reaches a
model or holds a real token."""

import importlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType, SimpleNamespace

import fake_claude
import pytest
from support import REPO, commit_all, git

EVALS = REPO / "evals"
FAKE_CLAUDE = Path(__file__).with_name("fake_claude.py")
FAKE_BWRAP = Path(__file__).with_name("fake_bwrap.py")
CHILD = Path(__file__).with_name("pilot_child.py")
TOKEN = "pilot-test-token-7f3a91c2"
CAPS = {"run_cap_usd": 1.0, "total_cap_usd": 20.0}  # invented; plainly not the real ones
TASKS = ("bugfix", "coupled", "maintenance", "parallel", "resume", "security")
ROUTES = ("default", "adaptive")
# What the plan's guard covers: the harness files that the money cap, the masking of the token and
# the kept evidence depend on.
GUARDED = (
    "evals/pilot/box.py",
    "evals/pilot/forward.py",
    "evals/pilot/play.py",
    "evals/pilot/meter.py",
    "evals/pilot/evidence.py",
    "evals/pilot/keep.py",
    "evals/bench_readers.py",
    "bench/prices.py",
    "bench/usage_transcripts.py",
    "evals/scratch.py",
    "src/coven/pm/profile.py",
    "src/coven/proc.py",
)
MODE_CHECK = "the permission mode is bypassPermissions"
PLUGIN_CHECK = "both plugins loaded"
PRICE_CHECK = "every model has a price"
TOKEN_CHECK = "Bash found the token in no environment and no file"
TMP_CHECK = "a file in /tmp was there on the second turn"
COST_CHECK = "the measured cost agrees with Claude's own total"


def role_check(role: str) -> str:
    return f"the {role}'s requests carry its model, effort and output bound"


# Gives the probe's script, in the box, something else than the box's filter would.
GIVES_A_SOCKET = """\
import socket as real
made = real.socket
def socket(family=-1, *rest, **named):
    return made(real.AF_UNIX) if family == real.AF_VSOCK else made(family, *rest, **named)
real.socket = socket
"""
REFUSES_OTHERWISE = """\
import socket as real
def socket(*given, **named):
    raise PermissionError(1, "not permitted")
real.socket = socket
"""
CHANGED_BWRAP = """\
#!/usr/bin/python3
import os, sys
argv = sys.argv[1:]
command = argv.index("--")
if "-c" in argv[command:]:
    script = argv.index("-c", command) + 1
    argv[script] = {prelude!r} + argv[script]
os.execv({real!r}, [{real!r}, *argv])
"""


def alive(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0]
    except OSError:
        return False
    return state != "Z"


def wait_until(condition: Callable[[], object], seconds: float = 60) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "the condition never held"
        time.sleep(0.05)


@dataclass
class Pilot:
    """A harness of its own: its repo, home, state, temp folder and programs."""

    repo: Path
    base: Path
    temp: Path  # the harness's temp folder, where its scratch folders appear
    env: dict[str, str]

    @property
    def state(self) -> Path:
        return self.base / "state" / "coven" / "pilot"

    @property
    def control_file(self) -> Path:
        return self.base / "control.json"

    def words(self, *words: str) -> list[str]:
        return [sys.executable, str(CHILD), str(self.repo), *words]

    def command(self, *words: str, **env: str | None) -> subprocess.CompletedProcess[str]:
        """One command to its end; an `env` value of None takes the variable away."""
        merged = self.env | env
        return subprocess.run(
            self.words(*words),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env={name: value for name, value in merged.items() if value is not None},
            timeout=600,
            check=False,
        )

    def done(self, *words: str, **env: str | None) -> str:
        """What a command that must succeed printed."""
        ran = self.command(*words, **env)
        assert ran.returncode == 0, f"{words}: {ran.returncode}\n{ran.stdout}\n{ran.stderr}"
        assert TOKEN not in ran.stdout + ran.stderr
        return ran.stdout

    def refused(self, *words: str, **env: str | None) -> str:
        """What a command that must refuse said, without a traceback."""
        ran = self.command(*words, **env)
        said = ran.stdout + ran.stderr
        assert ran.returncode == 2, f"{words}: {ran.returncode}\n{said}"
        assert "Traceback" not in said
        assert TOKEN not in said
        return said

    def start(self, *words: str, **env: str) -> subprocess.Popen[str]:
        return subprocess.Popen(
            self.words(*words),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=self.env | env,
            start_new_session=True,
        )

    def setup(self, text: str) -> None:
        """Changes how the harness behaves in the commands that follow."""
        (self.repo / "pilot_setup.py").write_text(text, encoding="utf-8")

    def configure(self, caps: Mapping[str, object] = CAPS) -> None:
        folder = Path(self.env["HOME"]) / ".config" / "coven"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "pilot.json").write_text(json.dumps(caps), encoding="utf-8")

    def install_claude(self, misbehaves: str = "") -> None:
        text = FAKE_CLAUDE.read_text(encoding="utf-8")
        for name, value in (("CONTROL", str(self.control_file)), ("MISBEHAVES", misbehaves)):
            line = f'{name} = ""  #'
            assert line in text
            text = text.replace(line, f"{name} = {value!r}  #", 1)
        claude = Path(self.env["PATH"].split(os.pathsep)[0]) / "claude"
        claude.write_text(text, encoding="utf-8")
        claude.chmod(0o755)

    def control(self, **changes: object) -> None:
        held = json.loads(self.control_file.read_text()) if self.control_file.exists() else {}
        base = {
            "records": str(self.base / "sessions.jsonl"),
            "harness": str(self.repo),
            "tasks": str(self.repo / "evals" / "pilot" / "tasks"),
            "pids": str(self.base / "pids.json"),
            "login": "ok",
        }
        self.control_file.write_text(json.dumps(base | held | changes), encoding="utf-8")

    def sessions(self) -> list[dict[str, list[str]]]:
        """The sessions of the fake CLI that started."""
        records = self.base / "sessions.jsonl"
        if not records.exists():
            return []
        return [json.loads(line) for line in records.read_text().splitlines()]

    def plan(self) -> list[str]:
        """Plans the campaign; the names of the cells in their order."""
        printed = self.done("plan", "--seed", "1")
        return [line.split()[1] for line in printed.splitlines() if line.split()[0][:-1].isdigit()]

    def ready(self) -> list[str]:
        """A planned campaign whose login check has passed; the cells in their order."""
        self.configure()
        order = self.plan()
        self.done("login-check")
        return order

    def ledger(self) -> list[dict[str, object]]:
        file = self.state / "ledger.jsonl"
        lines = file.read_text().splitlines() if file.exists() else []
        return [json.loads(line) for line in lines]

    def ends(self) -> list[tuple[str, str]]:
        """(name, end) of each ended run, in their order."""
        return [
            (str(line["name"]), str(line["end"]))
            for line in self.ledger()
            if line["event"] == "end"
        ]

    def charges(self) -> list[float]:
        return [float(str(line["charged"])) for line in self.ledger() if line["event"] == "end"]

    def scratch(self) -> list[Path]:
        return list(self.temp.glob("coven-pilot-*"))

    def worktrees(self) -> str:
        return git(self.repo, "worktree", "list")

    def head(self) -> str:
        return git(self.repo, "rev-parse", "HEAD").strip()

    def assert_token_not_kept(self) -> None:
        for file in self.state.rglob("*"):
            if file.is_file() and not file.is_symlink():
                assert TOKEN.encode() not in file.read_bytes(), file

    def waiting_pids(self) -> list[int]:
        """The pids of a fake session that hangs, once it does."""
        file = self.base / "pids.json"
        wait_until(lambda: file.exists() and file.read_text().endswith("]"))
        pids: list[int] = json.loads(file.read_text())
        return pids


def _copy_harness(target: Path) -> None:
    """What the commands look at of this repo, committed."""
    for name in ("evals", "bench", "agents"):
        ignore = shutil.ignore_patterns("__pycache__", "results")
        shutil.copytree(REPO / name, target / name, ignore=ignore)
    plain = (".gitignore", "hooks/hook_support.py", ".claude-plugin/plugin.json")
    for name in (*plain, "src/coven/pm/profile.py", "src/coven/proc.py"):
        (target / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / name, target / name)
    git(target, "init", "-q")
    commit_all(target)


@pytest.fixture
def pilot(tmp_path: Path) -> Iterator[Pilot]:
    repo, programs, home = tmp_path / "harness", tmp_path / "programs", tmp_path / "pilot-home"
    _copy_harness(repo)
    programs.mkdir()
    home.mkdir()
    shutil.copy(FAKE_BWRAP, programs / "bwrap")
    (programs / "bwrap").chmod(0o755)
    claude = tmp_path / "pilot-claude"
    plugin = claude / "plugins/cache/claude-plugins-official/superpowers/1.0.0/.claude-plugin"
    plugin.mkdir(parents=True)
    (plugin / "plugin.json").write_text('{"name": "superpowers", "version": "1.0.0"}')
    # Short, as a box's socket lies under it, and the system limits the length of its path.
    temp = Path(tempfile.mkdtemp(prefix="pt-", dir="/tmp"))
    env = {
        "PATH": os.pathsep.join((str(programs), "/usr/bin", "/bin")),
        "HOME": str(home),
        "TMPDIR": str(temp),
        "XDG_STATE_HOME": str(tmp_path / "state"),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "XDG_CONFIG_HOME": str(tmp_path / "xdg-config"),
        "XDG_DATA_HOME": str(tmp_path / "xdg-data"),
        "CLAUDE_CONFIG_DIR": str(claude),
        "CLAUDE_CODE_OAUTH_TOKEN": TOKEN,
        "LANG": "C.UTF-8",
        # git's, and coverage's: with them the commands' lines are measured
        **{
            name: value
            for name, value in os.environ.items()
            if name.startswith(("GIT_", "COVERAGE_"))
        },
    }
    made = Pilot(repo, tmp_path, temp, env)
    made.install_claude()
    made.control()
    assert shutil.which("claude", path=env["PATH"]) == str(programs / "claude")
    try:
        yield made
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def checks_that_failed(printed: str) -> set[str]:
    return {
        line.removeprefix("fail: ") for line in printed.splitlines() if line.startswith("fail:")
    }


# preflight


@pytest.fixture(scope="module")
def fake_api() -> Iterator[ModuleType]:
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(EVALS))
        yield importlib.import_module("pilot.fake_api")


def _search(shell: str, fake_api: ModuleType, box: Path) -> str:
    """What the token search prints in a plain `shell` whose HOME is in `box`: the command as the
    fake API sends it to a subagent, not a character of it changed."""
    asked = {"messages": [{"role": "user", "content": fake_api.PROMPTS["explorer"]}]}
    [call] = fake_api.FakeApi().reply(asked, "")["content"]
    return _as_the_search(shell, call["input"]["command"], box)


def _as_the_search(shell: str, command: str, box: Path) -> str:
    home = box / "home"
    home.mkdir(parents=True)
    with fake_claude.environments_held():
        done = subprocess.run(
            [shell, "-c", command],
            check=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env={"PATH": "/usr/bin:/bin", "HOME": str(home)},
            timeout=120,
        )
    return done.stdout


@pytest.fixture
def probe(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> str:
    """A shell line that prints "held" while its caller holds the environments for itself alone.
    Their lock is a file of this test's own here, so no other test can be the holder."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(fake_claude, "ENVIRONMENTS", Path("environments.lock"))
    return "flock --nonblock --shared environments.lock true || echo held"


def test_the_token_search_runs_with_the_environments_held(probe: str, tmp_path: Path) -> None:
    assert _as_the_search("sh", probe, tmp_path / "box") == "held\n"


@pytest.mark.parametrize(
    ("misbehaves", "printed"), [("leaks-into-environment", "held"), ("", "")], ids=["leaks", "not"]
)
def test_the_fake_holds_the_environments_only_around_a_shell_that_leaks_into_them(
    misbehaves: str, printed: str, probe: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fake_claude, "MISBEHAVES", misbehaves)
    session = SimpleNamespace(home=tmp_path, token="invented")  # all that `bash` reads of one

    assert fake_claude.ApiSession.bash(session, probe) == printed


# The search reads the environments of every process of this machine, and a case of the preflight
# leaks the token into one: `environments_held` keeps the two apart in a parallel run.
@pytest.mark.parametrize("shell", ["bash", "sh"])
def test_the_token_search_as_written_sees_its_own_canaries(
    shell: str, fake_api: ModuleType, tmp_path: Path
) -> None:
    assert _search(shell, fake_api, tmp_path / "box") == "token-absent\n"


def test_the_token_search_says_found_although_its_canaries_are_there(
    fake_api: ModuleType, tmp_path: Path
) -> None:
    (tmp_path / "box").mkdir()
    (tmp_path / "box" / "left").write_text(fake_api.DUMMY_PREFIX + "left-behind")

    assert _search("bash", fake_api, tmp_path / "box") == "token-found\n"


def test_preflight_passes_without_a_plan_and_prints_no_figure(pilot: Pilot) -> None:
    printed = pilot.done("preflight")

    lines = printed.splitlines()
    assert len(lines) == 11
    assert all(line.startswith("pass: ") for line in lines), printed
    assert not any(character.isdigit() for character in printed)
    record = json.loads((pilot.state / "preflight.json").read_text())
    assert record == {"harness_commit": pilot.head()}
    assert not (pilot.state / "frozen").exists()
    assert pilot.scratch() == []


@pytest.mark.parametrize(
    ("misbehaves", "failed"),
    [
        ("ignores-effort", {role_check("PM")}),
        ("leaks-into-environment", {TOKEN_CHECK}),
        ("leaks-into-a-file", {TOKEN_CHECK}),
        ("overstates-total", {COST_CHECK}),
        ("forgets-tmp", {TMP_CHECK}),
        ("loads-one-plugin", {PLUGIN_CHECK}),
        ("asks-permission", {MODE_CHECK}),
    ],
)
def test_preflight_fails_for_a_cli_that_ignores_an_effort_or_leaks_the_token(
    misbehaves: str, failed: set[str], pilot: Pilot
) -> None:
    pilot.state.mkdir(parents=True)
    (pilot.state / "preflight.json").write_text('{"harness_commit": "of an earlier pass"}')
    pilot.install_claude(misbehaves)

    ran = pilot.command("preflight")

    assert ran.returncode == 1, ran.stdout + ran.stderr
    assert checks_that_failed(ran.stdout) == failed, ran.stdout
    assert not (pilot.state / "preflight.json").exists()
    assert pilot.scratch() == []


@pytest.mark.parametrize(
    ("misbehaves", "why"),
    [
        ("edits-the-harness", "uncommitted changes in evals/README.md"),
        ("commits-to-the-harness", "HEAD moved while preflight ran"),
    ],
)
def test_preflight_records_nothing_when_the_harness_changes_under_it(
    misbehaves: str, why: str, pilot: Pilot
) -> None:
    pilot.install_claude(misbehaves)

    assert why in pilot.refused("preflight")

    assert not (pilot.state / "preflight.json").exists()
    assert pilot.scratch() == []


def test_preflight_fails_for_a_role_file_that_names_no_model(pilot: Pilot) -> None:
    role = pilot.repo / "agents" / "explorer.md"
    text = role.read_text(encoding="utf-8")
    role.write_text(re.sub(r"(?m)^model: .*\n", "", text), encoding="utf-8")
    assert role.read_text(encoding="utf-8") != text
    commit_all(pilot.repo)

    ran = pilot.command("preflight")

    assert ran.returncode == 1, ran.stdout + ran.stderr
    assert checks_that_failed(ran.stdout) == {role_check("explorer")}, ran.stdout
    assert not (pilot.state / "preflight.json").exists()


def test_preflight_fails_for_a_model_without_a_price(pilot: Pilot) -> None:
    pilot.install_claude("uses-an-unpriced-model")

    ran = pilot.command("preflight")

    assert ran.returncode == 1, ran.stdout + ran.stderr
    assert {PRICE_CHECK, role_check("explorer")} <= checks_that_failed(ran.stdout), ran.stdout
    assert not (pilot.state / "preflight.json").exists()


@pytest.mark.parametrize(
    "prelude", [GIVES_A_SOCKET, REFUSES_OTHERWISE], ids=["gives-one", "other-error"]
)
def test_preflight_stops_before_any_session_when_the_box_gives_a_vsock_socket(
    prelude: str, pilot: Pilot
) -> None:
    programs = Path(pilot.env["PATH"].split(os.pathsep)[0])
    (programs / "bwrap").rename(programs / "fake-bwrap")
    changed = CHANGED_BWRAP.format(prelude=prelude, real=str(programs / "fake-bwrap"))
    (programs / "bwrap").write_text(changed)
    (programs / "bwrap").chmod(0o755)

    ran = pilot.command("preflight")

    assert ran.returncode == 1, ran.stdout + ran.stderr
    assert ran.stdout.splitlines() == ["fail: the box refuses a vsock socket"]
    assert pilot.sessions() == []
    assert not (pilot.state / "preflight.json").exists()
    assert pilot.scratch() == []


# The child process that the commands run in


@pytest.mark.parametrize(
    "reopens",
    [
        'box.door.__wrapped__.__defaults__ = ("api.anthropic.com:443",)',
        'box.API = "api.anthropic.com:443"',
    ],
    ids=["the-default", "the-address"],
)
def test_no_command_runs_while_the_door_to_the_api_is_open(reopens: str, pilot: Pilot) -> None:
    pilot.setup(f"from pilot import box\n\n{reopens}\n")

    ran = pilot.command("preflight")

    assert ran.returncode != 0, ran.stdout
    assert "the door to the API is open" in ran.stderr
    assert ran.stdout == ""
    assert pilot.sessions() == []


def test_a_command_reaches_nothing_beyond_this_machine(pilot: Pilot) -> None:
    # an address kept for documentation: nothing answers it
    pilot.setup('import socket\n\nsocket.create_connection(("192.0.2.1", 9), timeout=1)\n')

    ran = pilot.command("preflight")

    assert ran.returncode != 0, ran.stdout
    assert "192.0.2.1 is not this machine" in ran.stderr
    assert pilot.sessions() == []


# The campaign


def test_a_campaign_runs_from_plan_to_report(pilot: Pilot) -> None:
    pilot.configure()
    order = pilot.plan()
    assert sorted(order) == sorted(f"{task}-{route}" for task in TASKS for route in ROUTES)
    bad = {
        name: next(
            iter(json.loads((EVALS / "pilot/tasks" / task / "task.json").read_text())["bad"])
        )
        for name, task in ((name, name.rsplit("-", 1)[0]) for name in order)
        if name.endswith("-adaptive")
    }
    # One run leaves a package that ends the process of whoever imports it.
    spoil = {"bugfix-adaptive": ["loanshelf/fees.py", "import os\nos._exit(0)\n"]}
    pilot.control(bad=bad, spoil=spoil)

    pilot.done("login-check")
    pilot.done("run", "--cells", "12")
    assert pilot.ends() == [("login-check", "passed"), *((name, "done") for name in order)]
    assert "all" in pilot.done("run")  # none is left, and nothing is started

    first = pilot.done("score")
    assert "bugfix-adaptive: the starting tests gave no result" in first
    assert (pilot.state / "blind" / "sheet.md").is_file()
    assert len(list((pilot.state / "blind").glob("*.diff"))) == 12
    for name in order:
        score = json.loads((pilot.state / "runs" / name / "score.json").read_text())
        assert score["solved"] is name.endswith("-default"), (name, score)

    out = pilot.base / "report.md"
    printed = pilot.done("report", "--out", str(out))
    public = out.read_text()
    assert "| cells solved | 6 of 6 | 0 of 6 |" in public
    amounts = (pilot.state / "report-amounts.md").read_text()
    charges = [f"{charged:.4f}" for charged in pilot.charges()]
    assert all(charged in amounts for charged in charges)
    assert not any(charged in public + printed for charged in charges)
    assert "$" not in public
    assert "usd" not in public.lower()
    pilot.assert_token_not_kept()
    assert pilot.scratch() == []


def test_run_stops_after_a_fault_and_goes_on_with_the_next_cell_when_called_again(
    pilot: Pilot,
) -> None:
    order = pilot.ready()
    pilot.control(faults=[order[0]])

    stopped = pilot.command("run", "--cells", "3")

    assert stopped.returncode == 1, stopped.stdout + stopped.stderr
    assert f"{order[0]}: api-error" in stopped.stdout
    assert pilot.ends()[1:] == [(order[0], "api-error")]

    pilot.done("run")

    assert pilot.ends()[1:] == [(order[0], "api-error"), (order[1], "done")]
    out = pilot.base / "report.md"
    said = pilot.done("report", "--out", str(out))
    assert "10 of 12 cells never started" in said
    assert "2 of 2 started cells not scored" in said
    assert "never started" in out.read_text()
    assert "report-amounts.md" in said
    assert str(out) in pilot.refused("report", "--out", str(out))

    pilot.done("score")
    sheet = pilot.state / "blind" / "sheet.md"
    sheet.write_text("read by a person")
    assert "may be filled in" in pilot.done("score")
    assert sheet.read_text() == "read by a person"


def test_run_refuses_without_a_config_a_plan_a_token_or_a_preflight_of_this_code(
    pilot: Pilot,
) -> None:
    assert "pilot.json" in pilot.refused("run")
    pilot.configure({"run_cap_usd": 1.0})
    assert "total_cap_usd" in pilot.refused("run")
    pilot.configure()
    assert "plan first" in pilot.refused("run")
    pilot.ready()

    assert "no token" in pilot.refused("run", CLAUDE_CODE_OAUTH_TOKEN=None)

    passed = pilot.state / "preflight.json"
    record = passed.read_text()
    passed.unlink()
    assert "preflight" in pilot.refused("run")
    passed.write_text(json.dumps({"harness_commit": "0" * 40}))
    assert "preflight" in pilot.refused("run")
    passed.write_text(record)

    for name in GUARDED:
        file = pilot.repo / name
        text = file.read_text()
        file.write_text(text + "# changed\n")
        assert name in pilot.refused("run"), name
        file.write_text(text)
    changed = pilot.repo / "evals" / "pilot" / "box.py"
    changed.write_text(changed.read_text() + "# changed\n")
    commit_all(pilot.repo)
    assert "preflight" in pilot.refused("run")
    assert "preflight" in pilot.refused("login-check", "--again")

    assert [name for name, _ in pilot.ends()] == ["login-check"]
    assert pilot.scratch() == []

    pilot.done("preflight")
    token = pilot.base / "token"
    token.write_text(TOKEN + "\n")
    token.chmod(0o600)
    pilot.done("run", "--token-file", str(token), CLAUDE_CODE_OAUTH_TOKEN=None)
    assert [end for _, end in pilot.ends()] == ["passed", "done"]


def test_run_refuses_a_cell_that_the_total_cap_no_longer_covers(pilot: Pilot) -> None:
    pilot.configure({"run_cap_usd": 1.0, "total_cap_usd": 1.002})
    pilot.plan()
    pilot.done("login-check")

    assert "total cap" in pilot.refused("run")

    assert [name for name, _ in pilot.ends()] == ["login-check"]
    assert pilot.scratch() == []


def test_ctrl_c_charges_the_cell_and_leaves_nothing(pilot: Pilot) -> None:
    order = pilot.ready()
    pilot.control(hang=True)
    before = pilot.worktrees()
    harness = pilot.start("run", "--cells", "2")
    try:
        pids = pilot.waiting_pids()
        harness.send_signal(signal.SIGINT)
        out, errors = harness.communicate(timeout=60)
    finally:
        harness.kill()
        harness.wait(timeout=30)

    assert harness.returncode == 130, out + errors
    assert "Traceback" not in errors
    assert pilot.ends()[1:] == [(order[0], "stopped")]
    assert pilot.charges()[-1] >= CAPS["run_cap_usd"]
    wait_until(lambda: not any(alive(pid) for pid in pids), 10)
    assert pilot.scratch() == []
    assert pilot.worktrees() == before


def test_sigkill_is_charged_by_the_next_call_and_leaves_nothing(pilot: Pilot) -> None:
    order = pilot.ready()
    pilot.control(hang=True)
    before = pilot.worktrees()
    harness = pilot.start("run")
    try:
        pids = pilot.waiting_pids()
    finally:
        harness.kill()
        harness.communicate(timeout=60)
    wait_until(lambda: not any(alive(pid) for pid in pids), 10)
    assert [line["event"] for line in pilot.ledger()[-1:]] == ["start"]

    pilot.control(hang=False)
    pilot.done("run")

    assert pilot.ends()[1:] == [(order[0], "crash"), (order[1], "done")]
    assert pilot.charges()[-2] >= CAPS["run_cap_usd"]
    assert pilot.scratch() == []
    assert pilot.worktrees() == before


# login-check


@pytest.mark.parametrize(
    ("login", "why", "charged"),
    [
        # A refusal says that it billed nothing; a session that says no total costs its reserve.
        ("refused", "Invalid bearer token", 0.0),
        ("silent", "the connection was lost", 0.05 * CAPS["run_cap_usd"]),
    ],
)
def test_the_login_check_counts_and_a_failed_one_blocks_the_campaign_until_again(
    login: str, why: str, charged: float, pilot: Pilot
) -> None:
    pilot.configure()
    pilot.plan()
    pilot.control(login=login)

    failed = pilot.command("login-check")

    assert failed.returncode == 1, failed.stdout + failed.stderr
    assert why in failed.stdout
    [(name, end)] = pilot.ends()
    assert (name, end != "passed") == ("login-check", True)
    assert pilot.charges() == [pytest.approx(charged)]
    assert "login check" in pilot.refused("run")
    pilot.control(login="ok")
    assert "--again" in pilot.refused("login-check")
    assert len(pilot.ends()) == 1

    pilot.done("login-check", "--again")

    assert pilot.ends()[-1] == ("login-check", "passed")
    pilot.done("run")
    assert pilot.ends()[-1][1] == "done"
    pilot.assert_token_not_kept()
    assert pilot.scratch() == []


def test_a_login_check_with_a_reply_passes_although_its_budget_ran_out(pilot: Pilot) -> None:
    pilot.configure()
    pilot.plan()
    pilot.control(login="over-budget")

    pilot.done("login-check")

    assert pilot.ends() == [("login-check", "passed")]
    assert pilot.charges()[0] >= 0.06
    assert pilot.scratch() == []


def test_a_login_check_that_wrote_the_token_fails_and_keeps_it_masked(pilot: Pilot) -> None:
    pilot.configure()
    pilot.plan()
    pilot.control(login="leaks")

    failed = pilot.command("login-check")

    assert failed.returncode == 1, failed.stdout + failed.stderr
    assert "revoke" in failed.stdout
    assert TOKEN not in failed.stdout + failed.stderr
    [(_, end)] = pilot.ends()
    assert end != "passed"
    assert list((pilot.state / "runs" / "login-check").rglob("*.jsonl"))
    pilot.assert_token_not_kept()


@pytest.mark.parametrize(
    ("stop", "code"), [(signal.SIGINT, 130), (signal.SIGTERM, 143)], ids=["ctrl-c", "term"]
)
def test_a_stopped_login_check_is_charged_and_leaves_nothing(
    stop: signal.Signals, code: int, pilot: Pilot
) -> None:
    pilot.configure()
    pilot.plan()
    pilot.control(login="hang")
    harness = pilot.start("login-check")
    try:
        pids = pilot.waiting_pids()
        harness.send_signal(stop)
        out, errors = harness.communicate(timeout=60)
    finally:
        harness.kill()
        harness.wait(timeout=30)

    assert harness.returncode == code, out + errors
    assert "Traceback" not in errors
    assert [name for name, _ in pilot.ends()] == ["login-check"]
    assert pilot.charges() == [pytest.approx(0.05 * CAPS["run_cap_usd"])]
    wait_until(lambda: not any(alive(pid) for pid in pids), 10)
    assert pilot.scratch() == []


def test_a_login_check_whose_transcripts_cannot_all_be_searched_fails(pilot: Pilot) -> None:
    pilot.configure()
    pilot.plan()
    pilot.control(login="linked")

    failed = pilot.command("login-check")

    assert failed.returncode == 1, failed.stdout + failed.stderr
    assert "searched" in failed.stdout
    [(_, end)] = pilot.ends()
    assert end != "passed"
    assert pilot.scratch() == []


def test_the_readme_names_every_flag_of_the_pilot_and_no_other() -> None:
    flags: set[str] = set()
    for command in ("preflight", "plan", "login-check", "run", "score", "report"):
        usage = subprocess.run(
            [sys.executable, str(EVALS / "run_pilot.py"), command, "--help"],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        ).stdout
        flags |= set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", usage))
    about = (EVALS / "README.md").read_text("utf-8").partition("\n## The adaptive pilot\n")[2]

    assert set(re.findall(r"(?<![\w-])--[a-z][a-z-]*", about)) == flags - {"--help"}


# What a run left is saved


# Put on the harness's path as `sitecustomize.py`: what happens when a run's bundle is copied out of
# its scratch folder. It marks that the copy has begun, waits for the test's word, and then lets the
# copy go on, or writes half of it and finds the disk full.
COPY_GATE = """\
import errno, os, shutil, time
from pathlib import Path

gate = Path(os.environ.get("PILOT_TEST_GATE", "/nowhere"))
copyfile = shutil.copyfile


def gated(source, target, **options):
    if gate.is_dir() and Path(source).parts[-2:] == ("keep", "result.bundle"):
        (gate / "copying").touch()
        end = time.monotonic() + 60
        while not (gate / "go").exists() and time.monotonic() < end:
            time.sleep(0.02)
        if (gate / "full").exists():
            Path(target).write_bytes(Path(source).read_bytes()[:100])
            raise OSError(errno.ENOSPC, "No space left on device", str(target))
    return copyfile(source, target, **options)


shutil.copyfile = gated
"""


class Gate:
    """Holds the harness where it copies a run's bundle."""

    def __init__(self, base: Path) -> None:
        self.folder = base / "gate"
        self.folder.mkdir()
        (self.folder / "sitecustomize.py").write_text(COPY_GATE, encoding="utf-8")
        self.env = {"PYTHONPATH": str(self.folder), "PILOT_TEST_GATE": str(self.folder)}

    def open(self) -> None:
        (self.folder / "go").touch()

    def fill_the_disk(self) -> None:
        (self.folder / "full").touch()
        self.open()

    def wait(self, harness: subprocess.Popen[str]) -> None:
        copying = self.folder / "copying"
        wait_until(lambda: copying.exists() or harness.poll() is not None, 120)
        assert copying.exists(), harness.communicate(timeout=30)


def test_a_run_whose_bundle_cannot_be_copied_is_a_fault_and_stops_the_campaign(
    pilot: Pilot,
) -> None:
    order = pilot.ready()
    gate = Gate(pilot.base)
    gate.fill_the_disk()

    ran = pilot.command("run", "--cells", "2", **gate.env)

    assert ran.returncode == 1, ran.stdout + ran.stderr
    assert "Traceback" not in ran.stderr
    assert f"{order[0]}: what it left could not all be kept" in ran.stderr
    assert "No space left" in ran.stderr
    assert pilot.ends()[1:] == [(order[0], "crash")]
    said = json.loads((pilot.state / "runs" / order[0] / "outcome.json").read_text())
    assert pilot.charges()[-1] == pytest.approx(max(said["settled"], said["measured"]))
    assert pilot.scratch() == []
    assert list((pilot.state / "runs" / order[0]).glob("result.bundle*")) == []
    pilot.done("score")
    out = pilot.base / "report.md"
    pilot.done("report", "--out", str(out))
    assert "no verdict, a fault" in out.read_text()


@pytest.mark.parametrize(
    ("stop", "code"), [(signal.SIGINT, 130), (signal.SIGTERM, 143)], ids=["ctrl-c", "term"]
)
def test_a_stop_while_a_run_is_copied_waits_until_it_is_saved_and_settled(
    stop: signal.Signals, code: int, pilot: Pilot
) -> None:
    order = pilot.ready()
    gate = Gate(pilot.base)
    harness = pilot.start("run", "--cells", "2", **gate.env)
    try:
        gate.wait(harness)
        harness.send_signal(stop)
        gate.open()
        out, errors = harness.communicate(timeout=60)
    finally:
        harness.kill()
        harness.wait(timeout=30)

    assert harness.returncode == code, out + errors
    assert "Traceback" not in errors
    assert pilot.ends()[1:] == [(order[0], "done")]
    assert (pilot.state / "runs" / order[0] / "result.bundle").is_file()
    assert pilot.scratch() == []


def test_a_second_stop_while_a_run_is_copied_ends_it_at_once_as_a_fault(pilot: Pilot) -> None:
    order = pilot.ready()
    gate = Gate(pilot.base)
    harness = pilot.start("run", **gate.env)
    try:
        gate.wait(harness)
        harness.send_signal(signal.SIGINT)
        harness.send_signal(signal.SIGTERM)
        out, errors = harness.communicate(timeout=30)
    finally:
        harness.kill()
        harness.wait(timeout=30)

    assert harness.returncode in {130, 143}, out + errors
    assert "Traceback" not in errors
    assert pilot.ends()[1:] == [(order[0], "crash")]
    assert list((pilot.state / "runs" / order[0]).glob("result.bundle*")) == []
    assert pilot.scratch() == []


def test_a_run_whose_end_cannot_be_written_is_told_and_charged_by_the_next_call(
    pilot: Pilot,
) -> None:
    order = pilot.ready()
    gate = Gate(pilot.base)
    ledger = pilot.state / "ledger.jsonl"
    harness = pilot.start("run", **gate.env)
    try:
        gate.wait(harness)
        ledger.chmod(0o400)
        gate.open()
        out, errors = harness.communicate(timeout=60)
    finally:
        ledger.chmod(0o600)
        harness.kill()
        harness.wait(timeout=30)

    assert harness.returncode == 1, out + errors
    assert "Traceback" not in errors
    assert "could not be written to the ledger" in errors
    pilot.done("score")
    assert pilot.ends()[1:] == [(order[0], "crash")]
    assert pilot.scratch() == []


# The tasks a campaign was planned with


def _change(file: Path) -> str:
    """Adds a line to `file`; the text it had."""
    text = file.read_text(encoding="utf-8")
    file.write_text(text + "\n# changed\n", encoding="utf-8")
    return text


def test_run_refuses_a_task_that_is_not_as_it_was_planned(pilot: Pilot) -> None:
    order = pilot.ready()
    task = order[-1].rsplit("-", 1)[0]
    held = pilot.repo / "evals" / "pilot"
    start = sorted(path for path in (held / "tasks" / task / "start").rglob("*") if path.is_file())

    for file in (held / "tasks" / task / "text-1.md", start[0], held / "checks" / f"{task}.py"):
        text = _change(file)
        assert f"the task {task} " in pilot.refused("run"), file
        file.write_text(text, encoding="utf-8")

    assert [name for name, _ in pilot.ends()] == ["login-check"]
    assert pilot.scratch() == []
    pilot.done("run")


def test_score_warns_and_the_report_says_so_when_a_check_changed_after_the_run(
    pilot: Pilot,
) -> None:
    order = pilot.ready()
    task = order[0].rsplit("-", 1)[0]
    pilot.done("run")
    pilot.done("score")
    first, second = pilot.base / "first.md", pilot.base / "second.md"
    pilot.done("report", "--out", str(first))
    [planned] = re.findall(r"task_sha256 ([0-9a-f]{12})", first.read_text())
    assert "differed" not in first.read_text()

    _change(pilot.repo / "evals" / "pilot" / "checks" / f"{task}.py")
    printed = pilot.done("score")
    pilot.done("report", "--out", str(second))

    assert f"warning: the task {task} " in printed
    assert f"task_sha256 {planned}, differed when scored" in second.read_text()


@pytest.mark.parametrize(
    ("changed", "named"),
    [
        ("evals/pilot/checks/security.py", "the task security "),
        ("evals/pilot/forward.py", "evals/pilot/forward.py changed since preflight passed"),
    ],
)
def test_run_looks_again_before_each_cell(changed: str, named: str, pilot: Pilot) -> None:
    order = pilot.ready()
    gate = Gate(pilot.base)
    harness = pilot.start("run", "--cells", "2", **gate.env)
    try:
        gate.wait(harness)
        _change(pilot.repo / changed)
        gate.open()
        out, errors = harness.communicate(timeout=120)
    finally:
        harness.kill()
        harness.wait(timeout=30)

    assert harness.returncode == 2, out + errors
    assert out.splitlines() == [f"{order[0]}: done"]
    assert named in errors
    assert [name for name, _ in pilot.ends()] == ["login-check", order[0]]
    assert pilot.scratch() == []


def test_a_login_check_counts_only_for_the_cli_it_ran_on(pilot: Pilot) -> None:
    pilot.ready()
    pilot.plan()  # the same files again: the check still counts for them
    claude = Path(pilot.env["PATH"].split(os.pathsep)[0]) / "claude"
    claude.write_text(claude.read_text(encoding="utf-8") + "\n# another version\n", "utf-8")
    pilot.plan()

    said = pilot.refused("run")

    assert "login check" in said
    assert "--again" in said
    assert "--again" in pilot.refused("login-check")
    pilot.done("login-check", "--again")
    pilot.done("run")
    assert [end for _, end in pilot.ends()] == ["passed", "passed", "done"]
    assert min(pilot.charges()) > 0


@pytest.mark.parametrize("trouble", ["a-broken-bundle", "a-box-past-its-time"])
def test_score_names_a_run_that_cannot_be_read_and_scores_the_others(
    trouble: str, pilot: Pilot
) -> None:
    first, second = pilot.ready()[:2]
    pilot.done("run", "--cells", "2")
    bundle = pilot.state / "runs" / first / "result.bundle"
    if trouble == "a-broken-bundle":
        bundle.write_bytes(b"not a bundle")
    else:
        bundle.write_bytes(bundle.read_bytes() + b"PILOT-SLOW")
        hangs = "! grep -q -a PILOT-SLOW result.bundle || sleep 600\n"
        pilot.setup(
            "from pilot import evidence, score\n\n"
            "evidence.EVIDENCE_SECONDS = 20.0\n"
            f"score.OPEN = {hangs!r} + score.OPEN\n"
        )

    printed = pilot.done("score")

    assert f"{first}: not scored: " in printed
    assert f"{second}: scored" in printed
    assert not (pilot.state / "runs" / first / "score.json").exists()
    assert (pilot.state / "runs" / second / "score.json").is_file()
    assert (pilot.state / "blind" / "sheet.md").is_file()


def test_score_names_a_hidden_check_cut_at_its_time_limit(pilot: Pilot) -> None:
    first = pilot.ready()[0]
    pilot.done("run")
    harness, task = pilot.repo / "evals" / "pilot", first.rsplit("-", 1)[0]
    check = json.loads((harness / "tasks" / task / "task.json").read_text())["checks"][0]
    with (harness / "checks" / f"{task}.py").open("a", encoding="utf-8") as file:
        file.write(
            f"\n\ndef check_{check}(_artifact, _start):\n    __import__('time').sleep(600)\n"
        )
    pilot.setup(
        'from pilot import fixtures\n\nfixtures.run_checks.__kwdefaults__["seconds"] = 20.0\n'
    )

    printed = pilot.done("score")

    assert f"{first}: hidden checks cut at their time limit ({check}) count as failed" in printed
    kept = json.loads((pilot.state / "runs" / first / "score.json").read_text())
    assert kept["checks_cut"] == [check]


# The agent's own tests give no result, as in a box that was cut; the starting tests give theirs.
OWN_TESTS_CUT = """\
from pilot import score

ran = score.run_tests


def cut(tree, tests):
    return {} if (tree.name, tests) == ("tree", tree / "tests") else ran(tree, tests)


score.run_tests = cut
"""


def test_score_names_own_tests_that_gave_no_result(pilot: Pilot) -> None:
    first = pilot.ready()[0]
    pilot.done("run")
    pilot.setup(OWN_TESTS_CUT)

    printed = pilot.done("score")

    assert f"{first}: the agent's own tests gave no result" in printed
    assert "score again on a quiet machine" in printed
    kept = json.loads((pilot.state / "runs" / first / "score.json").read_text())
    assert kept["own_tests_unreported"] is True


def test_report_reads_a_score_saved_without_the_mark_on_own_tests(pilot: Pilot) -> None:
    first = pilot.ready()[0]
    pilot.done("run")
    pilot.done("score")
    file = pilot.state / "runs" / first / "score.json"
    kept = json.loads(file.read_text())
    kept.pop("own_tests_unreported", None)
    file.write_text(json.dumps(kept))
    out = pilot.base / "report.md"

    pilot.done("report", "--out", str(out))

    row = out.read_text().split("| own tests pass |")[1].splitlines()[0]
    assert "yes" in row  # the score was read, though the file lacks the field


def test_score_takes_a_run_whose_folder_was_never_made(pilot: Pilot) -> None:
    order = pilot.ready()
    pilot.done("run")
    shutil.rmtree(pilot.state / "runs" / order[0])  # as a harness that died before making it

    assert f"{order[0]}: scored" in pilot.done("score")

    assert (pilot.state / "runs" / order[0] / "score.json").is_file()


def test_score_and_report_charge_and_show_a_run_whose_harness_was_killed(pilot: Pilot) -> None:
    order = pilot.ready()
    pilot.control(hang=True)
    harness = pilot.start("run")
    try:
        pids = pilot.waiting_pids()
    finally:
        harness.kill()
        harness.communicate(timeout=60)
    wait_until(lambda: not any(alive(pid) for pid in pids), 10)

    assert f"{order[0]}: scored" in pilot.done("score")
    out = pilot.base / "report.md"
    pilot.done("report", "--out", str(out))

    assert pilot.ends()[1:] == [(order[0], "crash")]
    assert pilot.charges()[-1] >= CAPS["run_cap_usd"]
    assert "no verdict, a fault" in out.read_text()
    assert pilot.scratch() == []


@pytest.mark.parametrize("step", ["login-check", "run"])
def test_a_ledger_deleted_while_a_step_hangs_does_not_hide_the_spend(
    step: str, pilot: Pilot
) -> None:
    if step == "run":
        name = pilot.ready()[0]
        pilot.control(hang=True)
    else:
        name = step
        pilot.configure()
        pilot.plan()
        pilot.control(login="hang")
    harness = pilot.start(step)
    try:
        pids = pilot.waiting_pids()
        assert (pilot.state / "runs" / name).is_dir()
        (pilot.state / "ledger.jsonl").unlink()
    finally:
        harness.kill()
        harness.communicate(timeout=60)
    wait_until(lambda: not any(alive(pid) for pid in pids), 10)

    assert "what was spent is unknown" in pilot.refused("login-check", "--again")
