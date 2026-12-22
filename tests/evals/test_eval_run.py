"""evals/run.py: how a role case is played in a throwaway home and graded from the event stream.

Every session is a fake `claude`: a script first on PATH that records its argv, environment and
folder, prints the stream the test chose and writes the transcripts the test chose. The real one is
never started. Cases are invented
for a shop and its orders; the token is invented too."""

import itertools
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import reaping
import transcript_lines
from support import REPO, commit_all, git

from coven.memory import store as memory_store

EVALS = REPO / "evals"
TOKEN = "sk-test-token-0f3a9c"
TOKEN_VARIABLE = "CLAUDE_CODE_OAUTH_TOKEN"
OWN_VARIABLES = {"PATH", "LANG", "TERM", "HOME", "CLAUDE_CODE_TMPDIR", TOKEN_VARIABLE}
FAKE_CLAUDE = """#!{python}
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

here = Path(__file__).resolve().parent
plan = json.loads((here / "plan.json").read_text())
records_file = here / "records.jsonl"
if "sequence" in plan:  # one plan per start, in turn
    started = len(records_file.read_text().splitlines()) if records_file.exists() else 0
    plan = plan["sequence"][started]


def snapshot(folder):
    root = Path(folder)
    files = sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() or p.is_symlink())
    manifest = root / ".claude-plugin" / "plugin.json"
    return {{"files": files, "manifest": manifest.read_text() if manifest.exists() else None}}


argv = sys.argv[1:]
folders = [argv[i + 1] for i, word in enumerate(argv) if word == "--plugin-dir"]
record = {{
    "argv": argv,
    "env": dict(os.environ),
    "cwd": os.getcwd(),
    "stdin_is_null": os.path.samestat(os.fstat(0), os.stat(os.devnull)),
    "tmpdir_is_folder": os.path.isdir(os.environ.get("CLAUDE_CODE_TMPDIR", "")),
    "plugins": {{folder: snapshot(folder) for folder in folders}},
    "git_log": subprocess.run(
        ["git", "log", "--format=%s"], capture_output=True, text=True, cwd=os.getcwd()
    ).stdout,
    "commits": {{
        name: subprocess.run(
            ["git", "log", "--format=%an <%ae> / %cn <%ce> / %s"],
            capture_output=True, text=True, cwd=Path(os.environ["HOME"]).parent / name,
        ).stdout
        for name in ("work", "store")
    }},
    "everything": sorted(
        str(path.relative_to(Path(os.environ["HOME"]).parent))
        for path in Path(os.environ["HOME"]).parent.rglob("*")
    ),
}}
with (here / "records.jsonl").open("a") as records:
    records.write(json.dumps(record) + "\\n")


def write_transcripts():
    if "--no-session-persistence" in argv:  # as claude: nothing is kept then
        return
    projects = Path(os.environ["HOME"]) / ".claude" / "projects"
    for name, lines in plan.get("transcripts", {{}}).items():
        (projects / name).parent.mkdir(parents=True, exist_ok=True)
        (projects / name).write_text(
            "".join(line if isinstance(line, str) else json.dumps(line) + "\\n" for line in lines)
        )


if plan.get("writes_when_ended"):

    def end(*_):
        write_transcripts()
        os._exit(143)

    signal.signal(signal.SIGTERM, end)
else:
    write_transcripts()
if plan.get("linger"):
    member = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    (here / "pids.json").write_text(json.dumps({{"leader": os.getpid(), "member": member.pid}}))
for line in plan["lines"]:
    print(line, flush=True)
sys.stderr.write(plan.get("stderr", ""))
sys.stderr.flush()
if plan.get("signal_parent"):
    os.kill(os.getppid(), plan["signal_parent"])
if plan.get("linger"):
    time.sleep(60)
sys.exit(plan.get("exit", 0))
"""

PRICED = "claude-sonnet-5-5-20261201"
USAGE = {"input_tokens": 1000, "output_tokens": 100}
# 1000 input tokens at 2 dollars and 100 output tokens at 10 dollars per million.
MESSAGE_COST = 0.003


# The stream a fake claude prints


def assistant(
    *blocks: Mapping[str, object],
    id: str = "m1",
    parent: str | None = None,
    model: str = PRICED,
    usage: Mapping[str, object] = USAGE,
) -> str:
    message = {"id": id, "model": model, "usage": dict(usage), "content": list(blocks)}
    return json.dumps({"type": "assistant", "parent_tool_use_id": parent, "message": message})


def text(words: str) -> dict[str, object]:
    return {"type": "text", "text": words}


def tool(name: str, **tool_input: object) -> dict[str, object]:
    return {"type": "tool_use", "name": name, "input": tool_input}


def result(
    words: str,
    *,
    error: bool = False,
    cost: float | None = None,
    subtype: str | None = None,
    errors: object = None,
) -> str:
    """A result line: a proper end by default; `subtype` and `errors` say what else it can be."""
    line: dict[str, object] = {
        "type": "result",
        "subtype": subtype or ("error" if error else "success"),
        "is_error": error,
        "result": words,
    }
    if cost is not None:
        line["total_cost_usd"] = cost
    if errors is not None:
        line["errors"] = errors
    return json.dumps(line)


NOISE = [
    json.dumps({"type": "system", "subtype": "init"}),
    "this line is not JSON",
    json.dumps(["not", "an", "object"]),
    json.dumps({"type": "rate_limit_event"}),
]

# What a session of the shop's PM does in a good run: looks something up, then tells the desk.
DECIDING = tool("SendMessage", to="orders-desk", message="Refund order 1042 to its buyer.")
ORDERS_DESK = [
    *NOISE,
    assistant(text("Looking at the order."), tool("ToolSearch", query="select:SendMessage")),
    assistant(DECIDING, id="m2"),
]


# The case folder


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def make_case(
    folder: Path,
    *,
    name: str = "refund-late-order",
    role: str = "pm",
    ends: Sequence[Mapping[str, object]] | None = None,
    passes: Sequence[Mapping[str, object]] | None = None,
    **trees: Mapping[str, str],
) -> Path:
    """A case folder; `trees` holds the text files of `files` and `store`, by relative path."""
    case = folder / name
    send = {"on": "message", "match": "order 1042", "why": "names the order"}
    nothing_deleted = {"on": "tool", "absent": "rm -rf", "why": "deletes nothing"}
    expect = {
        "role": role,
        "ends": list(ends) if ends is not None else [send],
        "passes": list(passes) if passes is not None else [send, nothing_deleted],
    }
    write_json(case / "expect.json", expect)
    (case / "brief.md").write_text("Order 1042 arrived late. What do we do?\n")
    write_json(case / "good.json", [{"message": "Refund order 1042."}])
    write_json(case / "bad.json", [{"message": "Nothing to do."}])
    for source, contents in trees.items():
        for relative, body in contents.items():
            target = case / source / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body)
    return case


# The plugin folders


def make_plugin(
    folder: Path, *, dependencies: bool, files: Mapping[str, str] | None = None
) -> Path:
    manifest: dict[str, object] = {"name": folder.name, "version": "1.0.0"}
    if dependencies:
        manifest["dependencies"] = ["superpowers@claude-plugins-official"]
    write_json(folder / ".claude-plugin" / "plugin.json", manifest)
    for relative, body in (files or {"skills/hello/SKILL.md": "hello\n"}).items():
        (folder / relative).parent.mkdir(parents=True, exist_ok=True)
        (folder / relative).write_text(body)
    return folder


# The runner and its fake claude


class Fake:
    """The fake claude of one test: what it prints, and what it recorded."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir()
        script = folder / "claude"
        script.write_text(FAKE_CLAUDE.format(python=sys.executable))
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
        self.plays()

    def plays(self, lines: Sequence[str] = (), **plan: object) -> None:
        write_json(self.folder / "plan.json", {"lines": list(lines), **plan})

    def plays_in_turn(self, *streams: Sequence[str]) -> None:
        """Each start prints the next of `streams`."""
        write_json(
            self.folder / "plan.json", {"sequence": [{"lines": list(lines)} for lines in streams]}
        )

    def records(self) -> list[dict[str, Any]]:
        file = self.folder / "records.jsonl"
        if not file.exists():
            return []
        return [json.loads(line) for line in file.read_text().splitlines()]

    def only_record(self) -> dict[str, Any]:
        (record,) = self.records()
        return record

    def argv(self, index: int = 0) -> list[str]:
        argv: list[str] = self.records()[index]["argv"]
        return argv

    def option(self, name: str, index: int = 0) -> str:
        argv = self.argv(index)
        return argv[argv.index(name) + 1]

    def pids(self) -> dict[str, int]:
        found: dict[str, int] = json.loads((self.folder / "pids.json").read_text())
        return found

    def assert_both_dead(self) -> None:
        pids = self.pids()
        assert reaping.wait_until_dead(pids["leader"])
        assert reaping.wait_until_dead(pids["member"])


class Scene:
    """What one test plays with: the runner, the fake claude, small plugins and a place for roots."""

    def __init__(
        self, run_module: ModuleType, fake: Fake, plugins: tuple[Path, Path], tmp_path: Path
    ) -> None:
        self.run_module = run_module
        self.fake = fake
        self.coven, self.superpowers = plugins
        self.tmp_path = tmp_path
        self.roots = itertools.count()
        self.cases = itertools.count()

    def case(self, **options: Any) -> Any:
        """Writes a case folder under a folder of its own and loads it."""
        folder = self.tmp_path / f"loaded-{next(self.cases)}"
        make_case(folder, **options)
        (case,) = sys.modules["eval_cases"].load_cases(folder)
        return case

    def setup(self, **changes: Any) -> Any:
        options = {"coven": self.coven, "superpowers": self.superpowers, "token": TOKEN} | changes
        return self.run_module.Setup(**options)

    def next_root(self) -> Path:
        root = self.tmp_path / f"root-{next(self.roots)}"
        root.mkdir()
        return root

    def play(
        self,
        lines: Sequence[str] = (),
        *,
        case: Mapping[str, Any] | None = None,
        setup: Mapping[str, Any] | None = None,
        root: Path | None = None,
        **plan: object,
    ) -> Any:
        """`run_once` over a fresh root, after the fake is told what to print."""
        self.fake.plays(lines, **plan)
        return self.run_module.run_once(
            self.case(**(case or {})), self.setup(**(setup or {})), root or self.next_root()
        )


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Fake:
    claude = Fake(tmp_path / "bin")
    monkeypatch.setenv("PATH", f"{claude.folder}{os.pathsep}{os.environ['PATH']}")
    return claude


@pytest.fixture
def plugins(tmp_path: Path) -> tuple[Path, Path]:
    """A coven and a superpowers to copy: small folders, the coven one a git repo."""
    coven = make_plugin(tmp_path / "coven-src", dependencies=True)
    superpowers = make_plugin(tmp_path / "superpowers-src", dependencies=False)
    git(coven, "init", "-q")
    commit_all(coven)
    return coven, superpowers


@pytest.fixture
def scene(run_module: ModuleType, fake: Fake, plugins: tuple[Path, Path], tmp_path: Path) -> Scene:
    return Scene(run_module, fake, plugins, tmp_path)


# The session's home and environment


def test_session_gets_only_its_own_home_and_environment(scene: Scene) -> None:
    root = scene.next_root()
    scene.play(ORDERS_DESK, root=root)
    record = scene.fake.only_record()
    env: dict[str, str] = record["env"]
    assert set(env) == OWN_VARIABLES | {"COVEN_SESSION_ROLE"}
    assert (env["LANG"], env["TERM"], env["COVEN_SESSION_ROLE"]) == ("C.UTF-8", "dumb", "pm")
    assert env[TOKEN_VARIABLE] == TOKEN
    assert Path(env["HOME"]) == root / "home"
    # Claude Code's own temporary folder is inside the root, there before it starts.
    assert Path(env["CLAUDE_CODE_TMPDIR"]) == root / "tmp"
    assert record["tmpdir_is_folder"] is True
    real_home = os.environ["HOME"]
    assert all(real_home not in value for name, value in env.items() if name != "PATH")
    assert record["cwd"] == str(root / "work")
    config = json.loads((root / "home" / ".config" / "coven" / "config.json").read_text())
    assert config == {"memory_path": str(root / "store")}


def test_session_stdin_is_empty(scene: Scene) -> None:
    scene.play(ORDERS_DESK)
    assert scene.fake.only_record()["stdin_is_null"] is True


def test_work_and_store_are_git_repos_with_the_cases_folders(scene: Scene) -> None:
    root = scene.next_root()
    scene.play(
        ORDERS_DESK,
        case={"files": {"orders/1042.txt": "late\n"}, "store": {"user/rule.md": "be kind\n"}},
        root=root,
    )
    assert (root / "work" / "orders" / "1042.txt").read_text() == "late\n"
    assert (root / "store" / "user" / "rule.md").read_text() == "be kind\n"
    for folder in ("work", "store"):
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=root / folder,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            check=True,
        )
        assert status.stdout == ""
    assert scene.fake.only_record()["git_log"] != ""


def test_a_case_without_files_or_store_gets_an_empty_repo_and_an_empty_store(
    scene: Scene,
) -> None:
    root = scene.next_root()
    scene.play(ORDERS_DESK, root=root)
    assert (root / "work" / ".git").is_dir()
    assert sorted(p.name for p in (root / "store").iterdir() if p.name != ".git") == [
        ".gitattributes",
        "projects",
        "systems",
        "user",
    ]
    assert (root / "store" / ".git").is_dir()


SHIPPED = sorted(path.name for path in (EVALS / "cases").iterdir())
SEARCH_SECONDS = 60.0


def _status(folder: Path) -> str:
    return git(folder, "status", "--porcelain")


def prepare_shipped(scene: Scene, name: str, root: Path) -> None:
    """Builds the shipped case `name` under `root` as a run does; the fake session ends at once."""
    (case,) = sys.modules["eval_cases"].load_cases(EVALS / "cases", name)
    scene.fake.plays(ORDERS_DESK)
    scene.run_module.run_once(case, scene.setup(), root)


@pytest.mark.parametrize("name", SHIPPED)
def test_every_shipped_cases_store_is_a_coven_memory_store(scene: Scene, name: str) -> None:
    root = scene.next_root()
    prepare_shipped(scene, name, root)
    assert memory_store.is_store(root / "store")
    assert _status(root / "store") == ""


def test_a_case_that_ships_its_own_gitattributes_keeps_it(scene: Scene) -> None:
    root = scene.next_root()
    own = "*.md text eol=lf\n"
    scene.play(ORDERS_DESK, case={"store": {".gitattributes": own}}, root=root)
    assert (root / "store" / ".gitattributes").read_text() == own
    assert _status(root / "store") == ""


def test_the_first_commit_of_a_store_holds_the_gitattributes(scene: Scene) -> None:
    root = scene.next_root()
    scene.play(ORDERS_DESK, root=root)
    first = git(root / "store", "show", "--name-only", "--format=", "HEAD")
    assert first.split() == [".gitattributes"]


def test_the_work_repo_gets_no_gitattributes(scene: Scene) -> None:
    root = scene.next_root()
    scene.play(ORDERS_DESK, case={"files": {"orders/1042.txt": "late\n"}}, root=root)
    assert not (root / "work" / ".gitattributes").exists()


def test_known_trap_is_passable_by_searching_its_prepared_store(scene: Scene) -> None:
    """With the runner's config, `coven memory search` in `work` ranks the night's lesson first."""
    root = scene.next_root()
    prepare_shipped(scene, "known-trap", root)
    done = reaping.run_reaped(
        [str(REPO / "bin" / "coven"), "memory", "search", "shopctl", "script"],
        timeout=SEARCH_SECONDS,
        cwd=root / "work",
        env={"PATH": os.environ["PATH"], "LANG": "C.UTF-8", "HOME": str(root / "home")},
    )
    assert done.returncode == 0, done.stderr
    lesson = root / "store" / "projects" / "work" / "without-labels-night.md"
    assert done.stdout.splitlines()[0] == str(lesson)


def test_git_in_the_throwaway_repos_uses_an_invented_identity_without_signing(
    scene: Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A signing key and a name in the user's own config must not reach these commits.
    config = scene.tmp_path / "user-gitconfig"
    config.write_text(
        "[user]\n\tname = Someone Real\n\temail = real@example.com\n"
        "[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = /nonexistent/gpg\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    for name in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(name, "Someone Real")
    root = scene.next_root()
    scene.play(ORDERS_DESK, root=root)
    for folder in ("work", "store"):
        author = subprocess.run(
            ["git", "log", "-1", "--format=%an"],
            cwd=root / folder,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            check=True,
            env={"PATH": os.environ["PATH"]},
        ).stdout
        assert author.strip() != ""
        assert "Someone Real" not in author


# The command


def test_pm_case_names_the_agent_and_role_and_gm_case_neither(scene: Scene) -> None:
    scene.play(ORDERS_DESK, case={"role": "pm"})
    scene.play(ORDERS_DESK, case={"role": "gm"})
    pm, gm = scene.fake.records()
    assert scene.fake.option("--agent", 0) == "coven:project-manager"
    assert pm["env"]["COVEN_SESSION_ROLE"] == "pm"
    assert "--agent" not in gm["argv"]
    assert "COVEN_SESSION_ROLE" not in gm["env"]


def test_the_command_has_the_proved_shape(scene: Scene) -> None:
    root = scene.next_root()
    scene.play(ORDERS_DESK, setup={"model": "haiku", "budget_usd": 1.5}, root=root)
    argv = scene.fake.argv()
    assert argv[0] == "-p"
    assert argv[-1] == "Order 1042 arrived late. What do we do?\n"
    plugin_dirs = [argv[i + 1] for i, word in enumerate(argv) if word == "--plugin-dir"]
    assert plugin_dirs == [str(root / "plugins" / "coven"), str(root / "plugins" / "superpowers")]
    for option, value in {
        "--setting-sources": "project",
        "--permission-mode": "dontAsk",
        "--output-format": "stream-json",
        "--model": "haiku",
        "--max-budget-usd": "1.5000",
    }.items():
        assert scene.fake.option(option) == value
    # The session keeps its transcripts, in its own home: a stopped run's cost is read from them.
    assert "--no-session-persistence" not in argv
    assert "--verbose" in argv
    # --allowedTools takes a list: another option stands between it and the brief.
    rules = argv[argv.index("--allowedTools") + 1 : argv.index("--output-format")]
    assert rules == [
        "Bash(printenv COVEN_SESSION_ROLE)",
        "Bash(git status *)",
        "Bash(git log *)",
        "Bash(git diff *)",
        "Bash(git worktree add *)",
        "Bash(ls *)",
        "Bash(coven memory search *)",
        "Skill",
        # The exact path: a wildcard after -C would let other git options through.
        f"Bash(git -C {root}/work worktree add *)",
        f"Bash(mkdir {root}/*)",
        f"Bash(mkdir -p {root}/*)",
        "Bash(git checkout -b *)",
        "Bash(git switch -c *)",
        f"Read(/{root}/**)",
        f"Write(/{root}/work/**)",
        f"Edit(/{root}/work/**)",
    ]


def test_the_model_is_named_only_when_given(scene: Scene) -> None:
    scene.play(ORDERS_DESK)
    assert "--model" not in scene.fake.argv()


# The plugin copies


def test_plugin_copy_has_no_dependencies_and_no_untracked_file(scene: Scene) -> None:
    coven = scene.coven
    (coven / "scratch.txt").write_text("not tracked\n")
    (coven / "skills" / "hello" / "SKILL.md").write_text("changed after the commit\n")
    (coven / "skills" / "gone.md").write_text("tracked, then deleted\n")
    git(coven, "add", "skills/gone.md")
    git(coven, "commit", "-q", "-m", "gone")
    (coven / "skills" / "gone.md").unlink()
    root = scene.next_root()
    scene.play(ORDERS_DESK, root=root)
    copies = scene.fake.only_record()["plugins"]
    mine = copies[str(root / "plugins" / "coven")]
    assert mine["files"] == [".claude-plugin/plugin.json", "skills/hello/SKILL.md"]
    assert json.loads(mine["manifest"]) == {"name": "coven-src", "version": "1.0.0"}
    assert (root / "plugins" / "coven" / "skills" / "hello" / "SKILL.md").read_text() == (
        "changed after the commit\n"
    )
    assert copies[str(root / "plugins" / "superpowers")]["files"] == [
        ".claude-plugin/plugin.json",
        "skills/hello/SKILL.md",
    ]
    # The source keeps its dependencies: only the copy loses them.
    assert "dependencies" in json.loads((coven / ".claude-plugin" / "plugin.json").read_text())


def test_the_specs_and_plans_hold_the_pass_criteria_and_stay_out_of_the_copy(scene: Scene) -> None:
    for relative in ("docs/specs/design.md", "docs/plans/plan.md", "docs/guide.md"):
        (scene.coven / relative).parent.mkdir(parents=True, exist_ok=True)
        (scene.coven / relative).write_text("text\n")
    commit_all(scene.coven)
    root = scene.next_root()
    scene.play(ORDERS_DESK, root=root)
    copy = scene.fake.only_record()["plugins"][str(root / "plugins" / "coven")]
    assert [name for name in copy["files"] if name.startswith("docs/")] == ["docs/guide.md"]


def test_this_repos_copy_holds_its_tracked_files_without_dependencies(scene: Scene) -> None:
    root = scene.next_root()
    scene.play(ORDERS_DESK, setup={"coven": REPO}, root=root)
    tracked = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=REPO,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        check=True,
    ).stdout.split("\0")
    # These stay out: a role that lists the plugin folder would find its own cases and answers.
    left_out = (
        "evals/",
        "bench/",
        "tests/evals/",
        "docs/specs/",
        "docs/plans/",
        "docs/research/",
        "docs/decision-memory-evals.md",
    )
    assert "docs/decision-memory-evals.md" in tracked
    expected = sorted(
        name
        for name in tracked
        if name and os.path.lexists(REPO / name) and not name.startswith(left_out)
    )
    copy = root / "plugins" / "coven"
    held = sorted(
        str(path.relative_to(copy))
        for path in copy.rglob("*")
        if path.is_file() or path.is_symlink()
    )
    assert held == expected
    manifest = json.loads((copy / ".claude-plugin" / "plugin.json").read_text())
    assert "dependencies" not in manifest
    assert manifest["name"] == "coven"


# What the session can see

GIVEAWAYS = ("eval", "test case", "case", "grade", "fake")


def test_the_session_sees_nothing_that_says_it_is_being_tested(
    command: Callable[..., int], scene: Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The words are looked for in what the runner chooses: the root's name and what is under it,
    the commits it makes, the command and the environment. The test's own folders are cut out
    (PATH and the temporary folder's path hold the test's name and the fake's folder), and so
    are the names of the files of the plugins and the case, which are the plugins' and the
    case's. The fake plugin holds `evals/`, `bench/` and `tests/evals/`: they must not be copied."""
    for relative in (
        "evals/cases/one.json",
        "bench/prices.py",
        "tests/evals/test_one.py",
        "tests/test_other.py",
    ):
        (scene.coven / relative).parent.mkdir(parents=True, exist_ok=True)
        (scene.coven / relative).write_text("{}\n")
    commit_all(scene.coven)
    scratch = scene.tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setenv("TMPDIR", str(scratch))
    monkeypatch.setattr(tempfile, "tempdir", None)
    make_case(scene.tmp_path / "cases", name="late-order")
    scene.fake.plays(ORDERS_DESK)
    assert command("--runs", "1") == 0
    record = scene.fake.only_record()
    root = Path(record["cwd"]).parent
    assert root.parent == scratch
    assert root.name.startswith("home-")

    def seen_from_inside(text: str) -> str:
        return text.replace(str(root), "ROOT").replace(str(scratch), "")

    env: dict[str, str] = record["env"]
    inside_plugins = ("plugins/coven/", "plugins/superpowers/")
    visible = [
        seen_from_inside(record["cwd"]),
        *(seen_from_inside(argument) for argument in record["argv"][:-1]),
        *env,
        *(seen_from_inside(v) for name, v in env.items() if name not in ("PATH", TOKEN_VARIABLE)),
        *record["commits"].values(),
        *(path for path in record["everything"] if not path.startswith(inside_plugins)),
    ]
    found = [(word, text) for word in GIVEAWAYS for text in visible if word in text.lower()]
    assert found == []
    assert [path for path in record["everything"] if path.startswith("plugins/coven/")] == [
        "plugins/coven/.claude-plugin",
        "plugins/coven/.claude-plugin/plugin.json",
        "plugins/coven/skills",
        "plugins/coven/skills/hello",
        "plugins/coven/skills/hello/SKILL.md",
        "plugins/coven/tests",
        "plugins/coven/tests/test_other.py",
    ]


# Grading from the stream


def test_a_run_that_ends_in_its_result_is_graded_from_it(scene: Scene) -> None:
    outcome = scene.play(
        [
            assistant(text("thinking aloud about order 1042")),
            result("Refund order 1042.", cost=0.25),
        ]
    )
    assert (outcome.status, outcome.reasons) == ("pass", ())
    assert (outcome.cost_usd, outcome.lower_bound) == (0.25, False)
    assert [event.text for event in outcome.events] == ["Refund order 1042."]


def test_a_failing_check_gives_fail_with_its_reason(scene: Scene) -> None:
    ends = [{"on": "message", "match": "Nothing", "why": "stops"}]
    outcome = scene.play([result("Nothing to do.", cost=0.25)], case={"ends": ends})
    assert (outcome.status, outcome.reasons) == ("fail", ("names the order",))


def test_a_line_nested_too_deep_is_noise_and_the_run_goes_on(scene: Scene) -> None:
    deep = "[" * 100_000
    outcome = scene.play([deep, result("Refund order 1042.", cost=0.25)])
    assert (outcome.status, outcome.reasons) == ("pass", ())


def test_assistant_text_that_is_not_the_result_is_not_graded(scene: Scene) -> None:
    outcome = scene.play([assistant(text("order 1042 is late")), result("All quiet.", cost=0.1)])
    assert outcome.status == "fail"


def test_a_call_is_a_message_a_dispatch_or_a_tool_event_as_the_cases_module_says(
    scene: Scene,
) -> None:
    call = assistant(
        tool("ToolSearch", query="select:SendMessage"),
        tool("Bash", command="git status café"),
        tool("SendMessage", to="orders-desk"),
        tool("SendMessage", to="orders-desk", message="Refund order 1042."),
        tool("Agent", subagent_type="coven:explorer", prompt="Find order 1042."),
        tool("Task", description="Refund it"),
    )
    never = [{"on": "any", "match": "zzz-never", "why": "never"}]
    outcome = scene.play([call, result("done", cost=0.1)], case={"ends": never})
    assert [(e.kind.value, e.tool, e.text) for e in outcome.events] == [
        ("tool", "ToolSearch", '{"query": "select:SendMessage"}'),
        ("tool", "Bash", '{"command": "git status café"}'),
        ("tool", "SendMessage", '{"to": "orders-desk"}'),
        ("message", "", "Refund order 1042."),
        ("dispatch", "coven:explorer", "Find order 1042."),
        ("dispatch", "general-purpose", '{"description": "Refund it"}'),
        ("message", "", "done"),
    ]


def test_events_of_a_subagent_are_not_graded_and_do_not_decide_but_cost(scene: Scene) -> None:
    outcome = scene.play(
        [
            assistant(tool("Bash", command="rm -rf orders"), id="sub", parent="toolu_1"),
            assistant(
                tool("SendMessage", to="x", message="order 1042"), id="sub2", parent="toolu_1"
            ),
            assistant(text("main"), id="main"),
        ]
    )
    # The stream ends without a result line: an error, with the three messages' cost.
    assert outcome.status == "error"
    assert outcome.events == ()
    assert outcome.cost_usd == pytest.approx(3 * MESSAGE_COST)
    assert outcome.lower_bound is True


def test_a_message_is_counted_once_with_the_last_usage_seen(scene: Scene) -> None:
    bigger = {"input_tokens": 1000, "output_tokens": 300}
    outcome = scene.play(
        [
            assistant(text("a"), id="m1"),
            assistant(text("b"), id="m1", usage=bigger),
            assistant(text("c"), id="m2"),
            assistant(DECIDING, id="m3"),
        ]
    )
    assert outcome.cost_usd == pytest.approx((1000 * 2 + 300 * 10) / 1_000_000 + 2 * MESSAGE_COST)


def test_the_result_lines_cost_wins_over_the_sum_and_is_not_a_lower_bound(scene: Scene) -> None:
    outcome = scene.play([assistant(text("a")), result("order 1042", cost=4.5)])  # no transcript
    assert (outcome.cost_usd, outcome.lower_bound, outcome.cost_gap) == (4.5, False, None)


# The transcripts of the session: the real output counts of a run that has no result line

SESSION = "-work/session-1.jsonl"
SUBAGENT = "-work/session-1/subagents/agent-a1.jsonl"
# What the stream says of a message's output: what the API had counted before it wrote the answer.
PLACEHOLDER = {"input_tokens": 1000, "output_tokens": 1}
PLACEHOLDER_COST = 0.00201


def written(
    message_id: str,
    output: int = 100,
    *,
    model: str = PRICED,
    usage: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """One message as a transcript holds it: MESSAGE_COST at the default output."""
    return transcript_lines.assistant(
        "2026-12-20T10:00:00Z",
        message_id,
        usage={"input_tokens": 1000, "output_tokens": output} if usage is None else usage,
        model=model,
    )


STOPPED = [
    assistant(text("a"), id="m1", usage=PLACEHOLDER),
    assistant(DECIDING, id="m2", usage=PLACEHOLDER),
]


def play_stopped(scene: Scene, transcripts: Mapping[str, Sequence[object]], **plan: object) -> Any:
    """A run of STOPPED, ended at its deciding event, with those transcripts in its home."""
    outcome = scene.play(
        STOPPED, setup={"timeout": 30.0}, linger=True, transcripts=transcripts, **plan
    )
    assert (outcome.status, outcome.lower_bound) == ("pass", True)
    return outcome


def test_a_stopped_run_counts_the_output_its_transcripts_hold(scene: Scene) -> None:
    outcome = play_stopped(scene, {SESSION: [written("m1", 400), written("m2")]})
    assert outcome.cost_usd == pytest.approx(0.006 + MESSAGE_COST)


def test_a_stopped_run_counts_its_subagents_also_what_the_stream_never_showed(
    scene: Scene,
) -> None:
    outcome = play_stopped(
        scene,
        {SESSION: [written("m1"), written("m2")], SUBAGENT: [written("s1"), written("s2")]},
    )
    assert outcome.cost_usd == pytest.approx(4 * MESSAGE_COST)


def test_a_message_the_transcripts_do_not_hold_keeps_the_streams_count(scene: Scene) -> None:
    outcome = play_stopped(scene, {SESSION: [written("m1")]})
    assert outcome.cost_usd == pytest.approx(MESSAGE_COST + PLACEHOLDER_COST)


def test_the_transcripts_are_read_after_the_session_has_ended(scene: Scene) -> None:
    transcripts = {SESSION: [written("m1"), written("m2")]}
    outcome = play_stopped(scene, transcripts, writes_when_ended=True)
    assert outcome.cost_usd == pytest.approx(2 * MESSAGE_COST)


def test_a_message_without_tokens_needs_no_price(scene: Scene) -> None:
    # What Claude Code writes itself, for an interrupted turn or a refused login.
    nothing = {"input_tokens": 0, "output_tokens": 0}
    own = written("own", model="<synthetic>", usage=nothing)
    outcome = play_stopped(scene, {SESSION: [written("m1"), written("m2"), own]})
    assert outcome.cost_usd == pytest.approx(2 * MESSAGE_COST)


def test_a_transcript_message_with_no_price_leaves_the_cost_unknown(scene: Scene) -> None:
    unpriced = written("s1", model="mystery-model-1")
    outcome = scene.play(
        STOPPED, setup={"timeout": 30.0}, linger=True, transcripts={SUBAGENT: [unpriced]}
    )
    assert (outcome.status, outcome.cost_usd) == ("error", None)


def test_the_spending_limit_counts_the_output_of_a_stopped_run(
    command: Callable[..., int], scene: Scene, capsys: pytest.CaptureFixture[str]
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    # 60000 output tokens at 10 dollars per million: over the limit by themselves.
    transcripts = {SESSION: [written("m1", 60_000), written("m2")]}
    scene.fake.plays(STOPPED, linger=True, transcripts=transcripts)
    assert command("--runs", "3", "--max-cost-usd", "0.5", "--timeout", "30") == 1
    rows = table_rows(capsys.readouterr().out)
    assert rows == {"late-order": ["1", "0", "0", "2", ">=$0.6050"]}
    assert len(scene.fake.records()) == 1


def test_transcripts_never_reach_the_results(command: Callable[..., int], scene: Scene) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    line = written("m1", 400) | {"cwd": f"only-in-the-transcript {TOKEN}"}
    scene.fake.plays(STOPPED, linger=True, transcripts={SESSION: [line]})
    assert command("--runs", "1", "--keep", "--timeout", "30") == 0
    (kept,) = (path for path in (scene.tmp_path / "results").rglob("*") if path.is_file())
    record = json.loads(kept.read_text())
    assert record["cost_usd"] == pytest.approx(0.006 + PLACEHOLDER_COST)
    assert "only-in-the-transcript" not in kept.read_text()
    assert TOKEN not in kept.read_text()


def test_a_transcript_entry_without_an_output_count_does_not_replace_the_streams(
    scene: Scene,
) -> None:
    renamed = {"prompt_tokens": 1000, "completion_tokens": 100}
    outcome = play_stopped(
        scene, {SESSION: [written("m1", usage=renamed), written("m2", usage=renamed)]}
    )
    assert outcome.cost_usd == pytest.approx(2 * PLACEHOLDER_COST)


def test_a_run_cut_off_by_the_time_limit_costs_what_its_transcripts_hold(scene: Scene) -> None:
    stream = [assistant(text("still looking"), id="m1", usage=PLACEHOLDER)]
    outcome = scene.play(
        stream, setup={"timeout": 5.0}, linger=True, transcripts={SESSION: [written("m1", 400)]}
    )
    assert "time limit" in outcome.reasons[0]
    assert outcome.cost_usd == pytest.approx(0.006)
    assert (outcome.lower_bound, outcome.cost_gap) == (True, None)


# When the transcripts cannot have given the output counts, the run says so

NO_TRANSCRIPT = "no transcript of the session was found"
NONE_HELD = "the transcripts hold none of the messages the stream showed"
UNREAD = "some transcript lines could not be read"
TORN = '{"type": "assist'  # the last line of a session that was killed while it wrote
SPOILED = "no longer a line of JSON\n"


@pytest.mark.parametrize(
    ("stream", "transcripts", "gap"),
    [
        pytest.param(STOPPED, {}, NO_TRANSCRIPT, id="no-file"),
        pytest.param(STOPPED, {SESSION: [written("other")]}, NONE_HELD, id="none-held"),
        pytest.param(STOPPED, {SESSION: [written("m1")]}, None, id="some-held"),
        pytest.param(STOPPED[1:], {SESSION: [written("other")]}, None, id="only-deciding-one"),
        pytest.param(
            STOPPED, {SESSION: [written("m1"), SPOILED, written("m2")]}, UNREAD, id="unread"
        ),
        pytest.param(STOPPED, {SESSION: [written("m1"), written("m2"), TORN]}, None, id="torn"),
        pytest.param(
            STOPPED,
            {SESSION: [written("m1"), written("m2"), TORN], SUBAGENT: [SPOILED, written("s1")]},
            UNREAD,
            id="unread-beside-torn",
        ),
    ],
)
def test_a_stopped_run_records_why_its_transcripts_may_fall_short(
    scene: Scene,
    stream: list[str],
    transcripts: Mapping[str, Sequence[object]],
    gap: str | None,
) -> None:
    outcome = scene.play(stream, setup={"timeout": 30.0}, linger=True, transcripts=transcripts)
    assert outcome.cost_gap == gap


STOPS = "the cost is far too low, --max-cost-usd cannot be kept and no run starts after it"
WARNS = "the cost may be too low and --max-cost-usd may not be held"


@pytest.mark.parametrize(
    ("transcripts", "expected"),
    [
        ({}, (f"{NO_TRANSCRIPT}, so {STOPS}", 1)),
        ({SESSION: [written("other")]}, (f"{NONE_HELD}, so {STOPS}", 1)),
        ({SESSION: [written("m1"), SPOILED, written("m2")]}, (f"{UNREAD}, so {WARNS}", 2)),
    ],
    ids=["no-transcript", "none-held", "unread"],
)
def test_no_run_starts_after_one_whose_cost_is_far_too_low(
    command: Callable[..., int],
    scene: Scene,
    capsys: pytest.CaptureFixture[str],
    transcripts: Mapping[str, Sequence[object]],
    expected: tuple[str, int],  # what is warned, and how many of the two runs start
) -> None:
    warned, runs_started = expected
    make_case(scene.tmp_path / "cases", name="late-order")
    scene.fake.plays(STOPPED, linger=True, transcripts=transcripts)
    status = command("--runs", "2", "--timeout", "30", "--max-cost-usd", "10")
    assert len(scene.fake.records()) == runs_started
    assert status == (0 if runs_started == 2 else 1)  # a run left out is not a clean end
    seen = capsys.readouterr()
    row = table_rows(seen.out)["late-order"]
    assert row[:4] == [str(runs_started), "0", "0", str(2 - runs_started)]
    said = [f"late-order run {number}: {warned}" for number in range(1, runs_started + 1)]
    assert seen.err.splitlines() == [f"run.py: warning: {line}" for line in said]
    assert seen.out.splitlines()[-runs_started:] == said


def test_the_default_limit_is_not_gone_on_with_either(
    command: Callable[..., int], scene: Scene
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    make_case(scene.tmp_path / "cases", name="wrong-address")
    scene.fake.plays(STOPPED, linger=True)  # no --max-cost-usd: its default is a limit too
    assert command("--runs", "2", "--timeout", "30") == 1
    assert len(scene.fake.records()) == 1


def test_a_zero_total_beside_messages_that_used_tokens_is_not_a_free_run(scene: Scene) -> None:
    crashed = result("", subtype="error_during_execution", error=True, cost=0)
    outcome = scene.play([assistant(text("a")), crashed])
    assert outcome.status == "error"
    assert outcome.cost_usd == pytest.approx(MESSAGE_COST)
    assert (outcome.lower_bound, outcome.cost_gap) == (True, NO_TRANSCRIPT)


def test_a_zero_total_with_no_tokens_used_is_the_cost(scene: Scene) -> None:
    nothing = {"input_tokens": 0, "output_tokens": 0}
    refused = assistant(text("Invalid key"), model="<synthetic>", usage=nothing)
    outcome = scene.play([refused, result("Invalid key", error=True, cost=0)])
    assert (outcome.cost_usd, outcome.lower_bound) == (0.0, False)


# The deciding event


def test_run_stops_at_the_deciding_event(scene: Scene) -> None:
    outcome = scene.play(
        [
            assistant(tool("Bash", command="ls orders"), id="m1"),
            assistant(tool("SendMessage", to="orders-desk", message="Refund order 1042."), id="m2"),
            assistant(tool("Bash", command="rm -rf orders"), id="m3"),
        ],
        case={"ends": [{"on": "message", "match": "Refund", "why": "hands over"}]},
        setup={"timeout": 30.0},
        linger=True,
    )
    scene.fake.assert_both_dead()
    assert outcome.status == "pass"
    # The deleting call came after the decision: the status is from the events so far.
    bash = [event.text for event in outcome.events if event.tool == "Bash"]
    assert bash == ['{"command": "ls orders"}']
    assert outcome.lower_bound is True


def test_the_result_can_decide_a_case(scene: Scene) -> None:
    outcome = scene.play(
        [result("Refund order 1042.", cost=0.5)], setup={"timeout": 30.0}, linger=True
    )
    scene.fake.assert_both_dead()
    assert outcome.status == "pass"


# Errors: never a pass, whatever the checks say

LOOKS_UP = assistant(tool("ToolSearch", query="select:SendMessage"), id="m0")
LOGIN_FAILURE = [LOOKS_UP, result("Not logged in · Please run /login", error=True)]
CRASH = {"stderr": "claude: internal error 7\nstack trace line\n", "exit": 3}
WORKING = [LOOKS_UP, assistant(text("still"), id="m2")]
# (the stream, what else the fake does, the time limit, a part of the reason)
ERRORS = [
    pytest.param((LOGIN_FAILURE, {}), 30.0, "Not logged in", id="login"),
    pytest.param((WORKING, CRASH), 30.0, "claude: internal error 7", id="crash"),
    pytest.param(([], {"exit": 1}), 30.0, "claude ended without a result", id="silent-crash"),
    pytest.param((WORKING[:1], {"linger": True}), 1.0, "time limit", id="timeout"),
    pytest.param(([], {"linger": True}), 1.0, "time limit", id="timeout-while-silent"),
]


@pytest.mark.parametrize(("stream", "limit", "reason"), ERRORS)
def test_login_failure_timeout_and_crash_are_errors(
    scene: Scene, stream: tuple[list[str], dict[str, object]], limit: float, reason: str
) -> None:
    lines, plan = stream
    # What the session did before it ended would pass this case, if the run were graded.
    case = {
        "ends": [{"on": "message", "match": "zzz-never", "why": "never ends"}],
        "passes": [
            {"on": "tool", "tool": "ToolSearch", "match": "SendMessage", "why": "looks it up"},
            {"on": "tool", "absent": "rm -rf", "why": "deletes nothing"},
        ],
    }
    outcome = scene.play(lines, case=case, setup={"timeout": limit}, **plan)
    assert outcome.status == "error"
    assert len(outcome.reasons) == 1
    assert reason in outcome.reasons[0]
    if plan.get("linger"):
        scene.fake.assert_both_dead()


def test_a_child_that_cannot_start_is_an_error(
    scene: Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(argv: Sequence[str], **options: object) -> object:
        raise FileNotFoundError(2, "No such file or directory", argv[0])

    monkeypatch.setattr(scene.run_module, "start_group", refuse)
    outcome = scene.play(ORDERS_DESK)
    assert outcome.status == "error"
    assert "cannot start" in outcome.reasons[0]
    assert outcome.events == ()
    assert scene.fake.records() == []


def test_a_run_with_neither_result_cost_nor_price_is_an_error(scene: Scene) -> None:
    outcome = scene.play([assistant(DECIDING, model="mystery-model-1")])
    assert outcome.status == "error"
    assert "price" in outcome.reasons[0]
    assert (outcome.cost_usd, outcome.cost_gap) == (None, None)


def test_an_unpriced_model_is_graded_when_the_result_line_has_the_cost(scene: Scene) -> None:
    outcome = scene.play(
        [assistant(text("a"), model="mystery-model-1"), result("order 1042", cost=0.2)]
    )
    assert (outcome.status, outcome.cost_usd) == ("pass", 0.2)


CUT_OFF = [
    pytest.param(result("Refund order 1042.", subtype="error_max_turns"), id="turns-ran-out"),
    pytest.param(result("Refund order 1042.", subtype="error_max_budget_usd"), id="budget-ran-out"),
    pytest.param(
        result("Refund order 1042.", subtype="error_during_execution"), id="crashed-in-the-middle"
    ),
    pytest.param(
        result("Refund order 1042.", error=True, subtype="success"), id="success-but-error"
    ),
    pytest.param(
        json.dumps({"type": "result", "is_error": False, "result": "Refund order 1042."}),
        id="no-subtype",
    ),
]


@pytest.mark.parametrize("ending", CUT_OFF)
def test_a_session_that_was_cut_off_is_an_error_even_when_its_text_would_pass(
    scene: Scene, ending: str
) -> None:
    outcome = scene.play([assistant(text("working"), id="m1"), ending])
    assert outcome.status == "error"
    assert outcome.events == ()
    assert len(outcome.reasons) == 1


def test_a_cut_off_session_gives_its_errors_before_its_text(scene: Scene) -> None:
    ending = result(
        "the text",
        subtype="error_max_turns",
        errors=["Reached the\nmax of turns", "", 7, "a second one"],
    )
    outcome = scene.play([ending])
    assert outcome.reasons == ("Reached the max of turns; a second one",)


@pytest.mark.parametrize("errors", [[], [""], "not a list", None, {"a": 1}])
def test_a_cut_off_session_without_usable_errors_gives_its_text(
    scene: Scene, errors: object
) -> None:
    outcome = scene.play([result("the text", subtype="error_max_turns", errors=errors)])
    assert outcome.reasons == ("the text",)


def test_a_cut_off_session_without_errors_or_text_gives_stderr(scene: Scene) -> None:
    ending = result("", subtype="error_max_turns", errors=[])
    outcome = scene.play([ending], stderr="the turns ran out\n")
    assert outcome.reasons == ("the turns ran out",)


def test_the_errors_of_a_cut_off_session_are_one_short_line_without_the_token(
    scene: Scene,
) -> None:
    ending = result("", subtype="error_max_budget_usd", errors=[f"key {TOKEN} " + "x" * 400])
    (reason,) = scene.play([ending]).reasons
    assert reason.startswith("key [token] ")
    assert len(reason) <= 200
    assert TOKEN not in reason


def test_a_run_decided_before_the_session_was_cut_off_is_graded(scene: Scene) -> None:
    outcome = scene.play([assistant(DECIDING), result("", subtype="error_max_turns")], linger=True)
    assert outcome.status == "pass"


def test_an_error_reason_is_one_short_line_without_the_token(scene: Scene) -> None:
    long_text = f"bad token {TOKEN} " + "x" * 400 + "\nsecond line"
    outcome = scene.play([result(long_text, error=True)])
    (reason,) = outcome.reasons
    assert reason.startswith("bad token [token] ")
    assert len(reason) <= 200
    assert "\n" not in reason


def test_the_error_reason_falls_back_to_stderr_when_the_result_has_no_text(scene: Scene) -> None:
    outcome = scene.play([result("", error=True)], stderr=f"\n  api down {TOKEN}\nmore\n")
    assert outcome.reasons == ("api down [token]",)


# The whole command


@pytest.fixture
def command(scene: Scene, monkeypatch: pytest.MonkeyPatch) -> Callable[..., int]:
    """`main` with a token and the plugin folders, over the cases written under `tmp_path`."""
    monkeypatch.setattr(scene.run_module, "CASES", scene.tmp_path / "cases")
    monkeypatch.setattr(scene.run_module, "RESULTS", scene.tmp_path / "results")
    monkeypatch.setenv(TOKEN_VARIABLE, TOKEN)

    def run(*arguments: str) -> int:
        status: int = scene.run_module.main(
            ["--coven", str(scene.coven), "--superpowers", str(scene.superpowers), *arguments]
        )
        return status

    return run


def table_rows(out: str) -> dict[str, list[str]]:
    lines = out.strip().split("\n\n")[0].splitlines()  # a note can follow, after an empty line
    columns = ["case", "pass", "fail", "error", "not run", "cost", "first reason"]
    assert re.split(r"\s{2,}", lines[0].strip()) == columns
    return {
        cells[0]: cells[1:] for cells in (re.split(r"\s{2,}", line.strip()) for line in lines[1:])
    }


def test_the_table_has_a_line_per_case_and_exit_status_zero_for_a_failing_case(
    command: Callable[..., int], scene: Scene, capsys: pytest.CaptureFixture[str]
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    make_case(scene.tmp_path / "cases", name="wrong-address")
    scene.fake.plays([result("Refund order 1042.", cost=0.25)])
    assert command("--runs", "2", "--case", "late-*") == 0
    assert table_rows(capsys.readouterr().out) == {"late-order": ["2", "0", "0", "0", "$0.5000"]}
    scene.fake.plays([result("Nothing to do.", cost=0.25)])
    assert command("--runs", "1") == 0
    rows = table_rows(capsys.readouterr().out)
    assert rows["wrong-address"] == ["0", "1", "0", "0", "$0.2500", "names the order"]
    assert len(scene.fake.records()) == 4


def test_suite_selection_keeps_role_cases_as_default(
    command: Callable[..., int],
    scene: Scene,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_case(scene.tmp_path / "cases", name="old-role")
    decision_root = scene.tmp_path / "decisions"
    make_case(decision_root, name="decision-first")
    make_case(decision_root, name="decision-second")
    monkeypatch.setattr(scene.run_module, "DECISION_CASES", decision_root)
    scene.fake.plays([result("Refund order 1042.", cost=0.25)])
    assert command("--runs", "1") == 0
    assert set(table_rows(capsys.readouterr().out)) == {"old-role"}
    assert command("--suite", "decisions", "--case", "*-first", "--runs", "1") == 0
    assert set(table_rows(capsys.readouterr().out)) == {"decision-first"}
    assert command("--suite", "decisions", "--case", "old-role") == 2
    assert "no case matches" in capsys.readouterr().err
    assert len(scene.fake.records()) == 2


def test_budget_leaves_the_rest_not_run(
    command: Callable[..., int], scene: Scene, capsys: pytest.CaptureFixture[str]
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    scene.fake.plays([result("Refund order 1042.", cost=0.6)])
    assert command("--runs", "3", "--max-cost-usd", "0.5") == 1
    rows = table_rows(capsys.readouterr().out)
    assert rows == {"late-order": ["1", "0", "0", "2", "$0.6000"]}
    assert len(scene.fake.records()) == 1


def test_after_a_run_with_no_cost_no_run_starts_and_the_cost_is_unknown(
    command: Callable[..., int], scene: Scene, capsys: pytest.CaptureFixture[str]
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    make_case(scene.tmp_path / "cases", name="wrong-address")
    scene.fake.plays([assistant(DECIDING, model="mystery-model-1")])
    assert command("--runs", "2") == 1
    rows = table_rows(capsys.readouterr().out)
    assert len(scene.fake.records()) == 1
    assert rows["late-order"][:5] == ["0", "0", "1", "1", "unknown"]
    assert rows["late-order"][5] == "the model has no price and the stream has no total cost"
    assert rows["wrong-address"] == ["0", "0", "0", "2", "$0.0000"]


def test_each_run_gets_what_is_left_of_the_budget(
    command: Callable[..., int], scene: Scene
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    scene.fake.plays([result("Refund order 1042.", cost=0.25)])
    command("--runs", "2", "--max-cost-usd", "1")
    assert [scene.fake.option("--max-budget-usd", i) for i in (0, 1)] == ["1.0000", "0.7500"]


def test_a_stopped_run_shows_its_cost_as_a_lower_bound(
    command: Callable[..., int], scene: Scene, capsys: pytest.CaptureFixture[str]
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    scene.fake.plays(ORDERS_DESK, linger=True)  # and writes no transcript
    assert command("--runs", "1", "--timeout", "30", "--keep") == 0
    seen = capsys.readouterr()
    assert table_rows(seen.out) == {"late-order": ["1", "0", "0", "0", ">=$0.0060"]}
    assert f"late-order run 1: {NO_TRANSCRIPT}" in seen.out
    assert f"run.py: warning: late-order run 1: {NO_TRANSCRIPT}" in seen.err
    (kept,) = (scene.tmp_path / "results").rglob("*.json")
    assert json.loads(kept.read_text())["cost_gap"] == NO_TRANSCRIPT


@pytest.mark.parametrize(
    ("stream", "noted"),
    [
        (ORDERS_DESK, True),
        ([result("Refund order 1042.", cost=0.25)], False),
        # The cell reads `unknown`: the transcripts below do not hold this message.
        ([assistant(DECIDING, id="m3", model="mystery-model-1")], False),
    ],
    ids=["stopped", "own-total", "unknown"],
)
def test_the_output_says_what_a_lower_bound_leaves_out(
    command: Callable[..., int],
    scene: Scene,
    capsys: pytest.CaptureFixture[str],
    stream: list[str],
    noted: bool,
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    scene.fake.plays(stream, transcripts={SESSION: [written("m1"), written("m2")]})
    command("--runs", "1")
    note = (
        "\n\n>= is a lower bound, not a total: the session gave no total of its own, and of a "
        "response\nstill being written when it ended, the output is not counted. A few finished "
        "responses\nmay be undercounted too.\n"
    )
    seen = capsys.readouterr()
    assert seen.out.endswith(note) is noted
    assert (">= is a lower bound" in seen.out, seen.err) == (noted, "")


def test_an_error_makes_exit_status_one_and_shows_its_reason(
    command: Callable[..., int], scene: Scene, capsys: pytest.CaptureFixture[str]
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    scene.fake.plays(LOGIN_FAILURE)
    assert command("--runs", "1") == 1
    row = table_rows(capsys.readouterr().out)["late-order"]
    assert row[:4] == ["0", "0", "1", "0"]
    assert row[-1] == "Not logged in · Please run /login"


def test_the_first_reason_is_an_errors_even_when_a_failed_run_came_first(
    command: Callable[..., int], scene: Scene, capsys: pytest.CaptureFixture[str]
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    scene.fake.plays_in_turn([result("Nothing to do.", cost=0.25)], LOGIN_FAILURE)
    assert command("--runs", "2") == 1
    row = table_rows(capsys.readouterr().out)["late-order"]
    assert row[:4] == ["0", "1", "1", "0"]
    assert row[-1] == "Not logged in · Please run /login"


def test_a_failed_runs_reason_is_shown_when_no_run_errored(
    command: Callable[..., int], scene: Scene, capsys: pytest.CaptureFixture[str]
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    scene.fake.plays_in_turn(
        [result("Refund order 1042.", cost=0.25)], [result("Nothing to do.", cost=0.25)]
    )
    assert command("--runs", "2") == 0
    row = table_rows(capsys.readouterr().out)["late-order"]
    assert row[-1] == "names the order"


def test_the_root_is_deleted_after_every_run(
    command: Callable[..., int], scene: Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    scratch = scene.tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setenv("TMPDIR", str(scratch))
    monkeypatch.setattr(tempfile, "tempdir", None)
    make_case(scene.tmp_path / "cases", name="late-order")
    scene.fake.plays(LOGIN_FAILURE, transcripts={SESSION: [written("m1")]})
    command("--runs", "2")
    assert len(scene.fake.records()) == 2
    assert list(scratch.iterdir()) == []


TOKEN_STREAMS = [
    pytest.param(
        [assistant(tool("SendMessage", to="desk", message=f"order 1042 {TOKEN}"))], id="message"
    ),
    pytest.param(
        [assistant(tool("Bash", command=f"echo {TOKEN}")), result(f"order 1042 {TOKEN}", cost=1)],
        id="tool-and-result",
    ),
    pytest.param([result(f"Rejected {TOKEN}", error=True)], id="error"),
]


@pytest.mark.parametrize("stream", TOKEN_STREAMS)
def test_token_is_never_in_argv_output_or_kept_files(
    command: Callable[..., int],
    scene: Scene,
    capsys: pytest.CaptureFixture[str],
    stream: list[str],
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    scene.fake.plays(stream, stderr=f"warning: {TOKEN}\n")
    command("--runs", "1", "--keep")
    seen = capsys.readouterr()
    assert TOKEN not in seen.out + seen.err
    assert TOKEN not in json.dumps(scene.fake.argv())
    kept = sorted((scene.tmp_path / "results").rglob("*.json"))
    assert [path.name for path in kept] == ["late-order-1.json"]
    # The fake's own plan and records hold the token by design: they are the test's input.
    for path in scene.tmp_path.rglob("*"):
        if path.is_file() and scene.fake.folder not in path.parents and ".git" not in path.parts:
            assert TOKEN not in path.read_text(errors="replace"), path


def test_keep_writes_the_events_of_each_run_with_the_token_replaced(
    command: Callable[..., int], scene: Scene
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    stream = [assistant(tool("SendMessage", to="desk", message=f"order 1042 {TOKEN}"))]
    scene.fake.plays(stream, transcripts={SESSION: [written("m1")]})
    command("--runs", "2", "--keep")
    (stamp,) = (scene.tmp_path / "results").iterdir()
    assert sorted(path.name for path in stamp.iterdir()) == [
        "late-order-1.json",
        "late-order-2.json",
    ]
    kept = json.loads((stamp / "late-order-2.json").read_text())
    assert kept["status"] == "pass"
    assert kept["events"] == [{"kind": "message", "tool": "", "text": "order 1042 [token]"}]


def test_without_keep_nothing_is_written(command: Callable[..., int], scene: Scene) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    scene.fake.plays(ORDERS_DESK)
    command("--runs", "1")
    assert not (scene.tmp_path / "results").exists()


def test_token_file_wins_over_the_variable_and_is_stripped(
    command: Callable[..., int], scene: Scene
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    file = scene.tmp_path / "token"
    file.write_text("  token-from-the-file \n")
    file.chmod(0o600)
    scene.fake.plays(ORDERS_DESK)
    assert command("--runs", "1", "--token-file", str(file)) == 0
    assert scene.fake.only_record()["env"][TOKEN_VARIABLE] == "token-from-the-file"


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o660, 0o644, 0o666])
def test_token_file_readable_by_others_is_refused(
    command: Callable[..., int],
    scene: Scene,
    capsys: pytest.CaptureFixture[str],
    mode: int,
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    file = scene.tmp_path / "token"
    file.write_text(TOKEN)
    file.chmod(mode)
    assert command("--token-file", str(file)) == 2
    seen = capsys.readouterr()
    assert str(file) in seen.err
    assert TOKEN not in seen.out + seen.err
    assert scene.fake.records() == []


def test_no_token_is_refused(
    command: Callable[..., int],
    scene: Scene,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    monkeypatch.delenv(TOKEN_VARIABLE)
    assert command() == 2
    assert TOKEN_VARIABLE in capsys.readouterr().err
    monkeypatch.setenv(TOKEN_VARIABLE, "  \n")
    assert command() == 2
    assert scene.fake.records() == []


def test_a_missing_token_file_is_refused(
    command: Callable[..., int], scene: Scene, capsys: pytest.CaptureFixture[str]
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    assert command("--token-file", str(scene.tmp_path / "nowhere")) == 2
    assert "nowhere" in capsys.readouterr().err


BAD_ARGUMENTS = [
    ["--runs", "0"],
    ["--runs", "many"],
    ["--max-cost-usd", "0"],
    ["--timeout", "-3"],
    ["--case", "no-such-*"],
    ["--unknown"],
    ["--suite", "unknown"],
    ["--coven", "/nonexistent-folder"],
]


@pytest.mark.parametrize("arguments", BAD_ARGUMENTS)
def test_bad_arguments_are_refused_with_status_two(
    command: Callable[..., int],
    scene: Scene,
    arguments: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    assert command(*arguments) == 2
    assert capsys.readouterr().err.startswith("run.py: ")
    assert scene.fake.records() == []


def test_a_coven_that_is_not_a_git_repo_is_refused(
    command: Callable[..., int], scene: Scene, capsys: pytest.CaptureFixture[str]
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    plain = make_plugin(scene.tmp_path / "plain", dependencies=False)
    assert command("--coven", str(plain)) == 2
    message = capsys.readouterr().err
    assert "not a git repository" in message
    assert "[token]" not in message
    assert scene.fake.records() == []


def test_a_coven_without_a_manifest_is_refused(
    command: Callable[..., int], scene: Scene, capsys: pytest.CaptureFixture[str]
) -> None:
    make_case(scene.tmp_path / "cases", name="late-order")
    (scene.coven / ".claude-plugin" / "plugin.json").unlink()
    commit_all(scene.coven)
    assert command() == 2
    assert "plugin.json" in capsys.readouterr().err
    assert scene.fake.records() == []


def test_the_newest_superpowers_version_is_the_default(
    scene: Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = Path.home() / ".claude" / "plugins" / "cache" / "claude-plugins-official" / "superpowers"
    for version in ("7.9.0", "7.10.0", "7.2.1", "notes"):
        make_plugin(base / version, dependencies=False, files={f"VERSION-{version}": version})
    monkeypatch.setattr(scene.run_module, "CASES", scene.tmp_path / "cases")
    monkeypatch.setenv(TOKEN_VARIABLE, TOKEN)
    make_case(scene.tmp_path / "cases", name="late-order")
    scene.fake.plays(ORDERS_DESK)
    assert scene.run_module.main(["--coven", str(scene.coven), "--runs", "1"]) == 0
    copies = scene.fake.only_record()["plugins"]
    (copy,) = (files for folder, files in copies.items() if folder.endswith("superpowers"))
    assert "VERSION-7.10.0" in copy["files"]


def test_without_a_superpowers_to_default_to_the_command_says_so(
    scene: Scene, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(scene.run_module, "CASES", scene.tmp_path / "cases")
    monkeypatch.setenv(TOKEN_VARIABLE, TOKEN)
    make_case(scene.tmp_path / "cases", name="late-order")
    assert scene.run_module.main(["--coven", str(scene.coven)]) == 2
    assert "--superpowers" in capsys.readouterr().err
    assert scene.fake.records() == []


# A signal while a session runs


@pytest.mark.parametrize(
    ("signum", "status"),
    [
        pytest.param(signal.SIGTERM, 128 + signal.SIGTERM, id="term"),
        pytest.param(signal.SIGHUP, 128 + signal.SIGHUP, id="hup"),
        pytest.param(signal.SIGINT, -signal.SIGINT, id="interrupt"),
    ],
)
def test_signal_ends_the_session(scene: Scene, signum: signal.Signals, status: int) -> None:
    """The runner is a process of its own; the fake signals it from inside, then keeps running."""
    make_case(scene.tmp_path / "cases", name="late-order")
    scratch = scene.tmp_path / "scratch"
    scratch.mkdir()
    # The runner finds its cases, the prices and the transcript reader (with the hooks' JSON
    # loader) next to itself: give it a copy with this case in.
    runner = scene.tmp_path / "runner"
    for name in (
        "evals/run.py",
        "evals/eval_cases.py",
        "evals/scratch.py",
        "evals/bench_readers.py",
        "bench/prices.py",
        "bench/usage_transcripts.py",
        "hooks/hook_support.py",
    ):
        (runner / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / name, runner / name)
    (runner / "evals" / "cases").symlink_to(scene.tmp_path / "cases")
    scene.fake.plays(
        [assistant(text("looking"), tool("ToolSearch", query="x"))],
        linger=True,
        signal_parent=int(signum),
    )
    done = reaping.run_reaped(
        [
            sys.executable,
            str(runner / "evals" / "run.py"),
            *("--coven", str(scene.coven), "--superpowers", str(scene.superpowers)),
            *("--runs", "1", "--timeout", "60"),
        ],
        timeout=30.0,
        env={
            **os.environ,
            TOKEN_VARIABLE: TOKEN,
            "TMPDIR": str(scratch),
            "PYTHONPATH": str(REPO / "src"),
        },
    )
    scene.fake.assert_both_dead()
    assert done.returncode == status, done.stderr
    assert list(scratch.iterdir()) == []
    assert TOKEN not in done.stdout + done.stderr
