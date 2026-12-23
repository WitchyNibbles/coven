"""One run of the pilot, with `fake_claude.py` as the CLI inside the box of `fake_bwrap.py`.

No test here starts a model, the real bubblewrap or a connection beyond this machine: the door's
one host is a loopback port that nothing listens on. The token is invented and the cap is 1.
"""

import contextlib
import errno
import importlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from support import REPO

EVALS = REPO / "evals"
FAKE_CLAUDE = Path(__file__).with_name("fake_claude.py")
TOKEN = "sk-test-token-7c1d9e"
WAIT = 30.0
HANG = {"wait": 60}
PM = "claude-sonnet-5-5"
HAIKU = "claude-haiku-4-5"
ADAPTIVE_LINE = re.compile(r"Execution strategy: adaptive \(task \d\)\n\n")

pytestmark = pytest.mark.usefixtures("fake_bwrap")

Step = dict[str, Any]


def _from_evals(name: str) -> Iterator[ModuleType]:
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(EVALS))
        yield importlib.import_module(name)


@pytest.fixture(scope="module")
def play() -> Iterator[ModuleType]:
    yield from _from_evals("pilot.play")


@pytest.fixture(scope="module")
def meter() -> Iterator[ModuleType]:
    yield from _from_evals("pilot.meter")


@pytest.fixture(scope="module")
def evidence() -> Iterator[ModuleType]:
    yield from _from_evals("pilot.evidence")


@pytest.fixture(scope="module")
def keep() -> Iterator[ModuleType]:
    yield from _from_evals("pilot.keep")


@pytest.fixture(scope="module")
def box() -> Iterator[ModuleType]:
    yield from _from_evals("pilot.box")


@pytest.fixture(scope="module")
def fixtures() -> Iterator[ModuleType]:
    yield from _from_evals("pilot.fixtures")


@pytest.fixture(scope="module")
def ledger() -> Iterator[ModuleType]:
    yield from _from_evals("pilot.ledger")


@pytest.fixture(autouse=True)
def _quick_meter(play: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(play, "METER_SECONDS", 0.05)


def _new_root() -> Path:
    """A run's scratch folder as the campaign makes it: short, for the socket under it."""
    return Path(tempfile.mkdtemp(prefix="coven-pilot-", dir="/tmp")).resolve()


@pytest.fixture
def root() -> Iterator[Path]:
    folder = _new_root()
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


@dataclass
class Rig:
    """One `play` with a scenario, and what it left to look at."""

    play: ModuleType
    box: ModuleType
    fixtures: ModuleType
    ledger: ModuleType
    evidence: ModuleType
    keep: ModuleType
    folder: Path

    def frozen(self) -> Any:
        frozen = self.folder / "frozen"
        if not frozen.exists():
            frozen.mkdir()
            shutil.copy(FAKE_CLAUDE, frozen / "claude")
            (frozen / "claude").chmod(0o755)
            shutil.copytree(REPO / "agents", frozen / "coven" / "agents")
            (frozen / "superpowers").mkdir()
        facts = {"claude_version": "2.0.0", "coven_commit": "c0ffee"}
        return self.ledger.Frozen(
            frozen / "claude", frozen / "coven", frozen / "superpowers", facts
        )

    def scenario(self, *turns: Sequence[Step]) -> dict[str, str]:
        file = self.folder / "scenario.json"
        file.write_text(json.dumps({"turns": [list(turn) for turn in turns]}), encoding="utf-8")
        return {"FAKE_CLAUDE_SCENARIO": str(file), "FAKE_HARNESS_PID": str(os.getpid())}

    def offline(self, socket_path: Path) -> Any:
        """The real door, to a host that is this machine and that nobody listens on."""
        return self.box.door(socket_path, "127.0.0.1:9")

    def task(self, name: str) -> Any:
        return self.fixtures.load_task(EVALS / "pilot/tasks" / name)

    def run(
        self,
        root: Path,
        *turns: Sequence[Step],
        task: str = "bugfix",
        route: str = "default",
        limits: Any = None,
        signals: bool = False,  # this test sends a stop signal itself
    ) -> Any:
        job = self.play.Job(
            self.task(task),
            route,
            root,
            self.frozen(),
            self.ledger.Config(1.0, 12.0),
            TOKEN,
            limits or self.play.Limits(),
            extra_env=self.scenario(*turns),
            network=self.offline,
        )
        outcome = self.play.play(job)
        if outcome.end == "stopped" and not signals:  # `play` only notes it, and pytest goes on
            pytest.exit("a stop signal came during a pilot run: the suite ends here")
        return outcome

    def starts(self) -> list[dict[str, Any]]:
        """What each start of the fake saw, in order."""
        records = self.folder / "scenario.json.records.jsonl"
        if not records.exists():
            return []
        return [json.loads(line) for line in records.read_text().splitlines()]

    def prompts(self) -> list[str]:
        return [start["argv"][-1] for start in self.starts()]


@pytest.fixture
def rig(request: pytest.FixtureRequest, tmp_path: Path) -> Rig:
    names = ("play", "box", "fixtures", "ledger", "evidence", "keep")
    return Rig(*(request.getfixturevalue(name) for name in names), folder=tmp_path)


def turn(words: str, total: float = 0.1, *before: Step, **result: object) -> list[Step]:
    """A turn that says `words` last, after `before`, and ends with `total`."""
    return [*before, {"say": words}, {"result": words, "total": total, **result}]


def done(number: int = 1, total: float = 0.1, *before: Step, **result: object) -> list[Step]:
    return turn(f"DONE pilot/task-{number}: it works", total, *before, **result)


def solve(task: str = "bugfix") -> Step:
    return {"solve": [str(EVALS / "pilot/tasks" / task / "good")]}


def wait_until(condition: Callable[[], object]) -> None:
    end = time.monotonic() + WAIT
    while not condition():
        assert time.monotonic() < end, "it did not happen in time"
        time.sleep(0.02)


def is_gone(pid: int) -> bool:
    try:
        fields = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return True
    return fields.rpartition(")")[2].split()[0] == "Z"


def kept_bytes(root: Path) -> dict[str, bytes]:
    folder = root / "keep"
    return {
        str(file.relative_to(folder)): file.read_bytes()
        for file in sorted(folder.rglob("*"))
        if file.is_file()
    }


# The rig itself


def test_a_stop_signal_that_no_test_sent_ends_the_suite(rig: Rig, root: Path) -> None:
    with pytest.raises(pytest.exit.Exception, match="stop signal"):
        rig.run(root, [{"signal": "SIGINT"}, HANG])


# The messages


def test_the_brief_has_every_field_the_manager_skill_lists(rig: Rig) -> None:
    """A field that the skill gains fails this test until the harness's brief has it too."""
    skill = (REPO / "skills/manager/SKILL.md").read_text(encoding="utf-8")
    listed = re.search(r"- The brief, in English: (.*?)\. A resume", skill, re.DOTALL)
    assert listed is not None
    fields = [" ".join(field.split()) for field in listed[1].split(";")]
    in_the_brief = {
        "project code and name": "Project: pilot (code `pilot`), repository /work\n",
        "the tasks, verbatim and numbered": "1. `pilot/task-1`\n\n" + rig.task("bugfix").texts[0],
        "the user's context": "\n\nContext: this repository has no remote",
        "`User language: <the language the user writes in>`": "\nUser language: English\n",
        "`GM session: <your name>`": "\nGM session: pilot-gm\n",
    }

    brief = rig.play.brief(rig.task("bugfix"), 1, "default", Path("/work"))

    assert fields == list(in_the_brief)
    for part in in_the_brief.values():
        assert part in brief


def test_the_first_message_is_the_planned_one(rig: Rig) -> None:
    text = rig.task("bugfix").texts[0]

    brief = rig.play.brief(rig.task("bugfix"), 1, "adaptive", Path("/work"))

    assert brief == (
        "Project: pilot (code `pilot`), repository /work\n"
        "GM session: pilot-gm\n"
        "User language: English\n"
        "\n"
        "Context: this repository has no remote, so push nothing and open no PR. Work on the"
        " branch\n"
        "`pilot/result` itself, in your own worktree, and commit there as you go. Do not merge"
        " it. SendMessage\n"
        "cannot reach me: end your turn with your message to me (DONE, QUESTION or another of"
        " your protocol) as\n"
        "its last text. My answer, if any, is the next message you get.\n"
        "\n"
        "Execution strategy: adaptive (task 1)\n"
        "\n"
        "Tasks, word for word:\n"
        "\n"
        "1. `pilot/task-1`\n"
        "\n"
        f"{text}"
    )


def test_the_default_arm_asks_for_the_full_pipeline_where_the_other_has_its_marker(
    rig: Rig,
) -> None:
    task = rig.task("bugfix")

    default = rig.play.brief(task, 1, "default", Path("/work"))
    adaptive = rig.play.brief(task, 1, "adaptive", Path("/work"))

    line = "\n\nRun task 1 with the full pipeline.\n\nTasks, word for word:\n"
    assert line in default
    assert default == adaptive.replace(
        "Execution strategy: adaptive (task 1)", "Run task 1 with the full pipeline."
    )


def test_a_later_text_of_the_default_arm_asks_for_the_full_pipeline(rig: Rig) -> None:
    task = rig.task("maintenance")

    assert rig.play.brief(task, 2, "default", Path("/work")) == (
        "TASK pilot/task-2: a new task for this project, on the same branch and with the same"
        f" rules.\n\nRun task 2 with the full pipeline.\n\n{task.texts[1]}"
    )


def test_a_later_text_starts_with_task_and_its_own_number(rig: Rig, root: Path) -> None:
    texts = rig.task("maintenance").texts

    outcome = rig.run(
        root,
        done(1, 0.1, solve("maintenance")),
        done(2, 0.2),
        done(3, 0.3),
        task="maintenance",
        route="adaptive",
    )

    assert outcome.end == "done"
    assert rig.prompts()[1:] == [
        f"TASK pilot/task-{number}: a new task for this project, on the same branch and with the"
        f" same rules.\n\nExecution strategy: adaptive (task {number})\n\n{texts[number - 1]}"
        for number in (2, 3)
    ]
    assert [kind for kind, _ in outcome.messages] == ["DONE"] * 3
    assert outcome.replies == 0


def test_a_turn_starts_the_cli_with_the_planned_flags_and_environment(rig: Rig, root: Path) -> None:
    rig.run(root, turn("QUESTION pilot/task-1: which?", 0.1, solve()), done())

    first, second = rig.starts()
    box = root / "box"
    session = first["argv"][first["argv"].index("--session-id") + 1]
    settings = first["argv"][first["argv"].index("--settings") + 1]
    assert first["argv"][:-1] == [
        str(box / "claude"),
        "-p",
        *("--agent", "coven:project-manager", "--effort", "xhigh"),
        *("--plugin-dir", str(box / "coven"), "--plugin-dir", str(box / "superpowers")),
        *("--setting-sources", "project", "--strict-mcp-config"),
        *("--permission-mode", "bypassPermissions", "--settings", settings),
        *("--disallowedTools", "WebFetch", "WebSearch"),
        *("--output-format", "stream-json", "--verbose"),
        *("--max-budget-usd", "0.7000", "--session-id", session),
    ]
    assert second["argv"][-3:-1] == ["--resume", session]
    assert str(box / "store") in settings
    env = dict(first["env"])
    proxy, descriptor = env.pop("HTTPS_PROXY"), env.pop("CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR")
    assert re.fullmatch(r"http://127\.0\.0\.1:\d+", proxy)
    assert descriptor.isdigit()
    assert env.pop("FAKE_CLAUDE_SCENARIO")
    assert env.pop("FAKE_HARNESS_PID")
    assert env == {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "TERM": "dumb",
        "HOME": str(box / "home"),
        "CLAUDE_CODE_TMPDIR": "/tmp",
        "COVEN_SESSION_ROLE": "pm",
        "DISABLE_AUTOUPDATER": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS": "0",
        "CLAUDE_CODE_MAX_OUTPUT_TOKENS": "32000",
        "CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS": "4",
    }


def test_the_two_routes_differ_only_in_the_marker_line(rig: Rig) -> None:
    turns = [done(1, 0.1, solve("maintenance")), done(2, 0.2), done(3, 0.3)]
    roots = [_new_root(), _new_root()]

    def plain(root: Path, start: Mapping[str, Any]) -> str:
        text = json.dumps([start["argv"], start["env"]]).replace(str(root), "ROOT")
        text = re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}", "SESSION", text)
        return re.sub(r"127\.0\.0\.1:\d+", "PORT", text)

    try:
        for root, route in zip(roots, ("default", "adaptive"), strict=True):
            assert rig.run(root, *turns, task="maintenance", route=route).end == "done"
        starts = rig.starts()
        default = [plain(roots[0], start) for start in starts[:3]]
        adaptive = [plain(roots[1], start) for start in starts[3:]]
    finally:
        for root in roots:
            shutil.rmtree(root, ignore_errors=True)

    marker = re.compile(r"Execution strategy: adaptive \(task (\d)\)")
    assert [len(marker.findall(start)) for start in adaptive] == [1, 1, 1]
    asked = [marker.sub(r"Run task \1 with the full pipeline.", start) for start in adaptive]
    assert asked == default


def test_a_box_with_an_agent_binds_nothing_from_evals_but_the_forwarder(
    rig: Rig, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    boxes: list[tuple[list[str], Mapping[Path, Path]]] = []
    real = rig.play.box_argv

    @contextlib.contextmanager
    def recorded(*args: Any, **options: Any) -> Iterator[Any]:
        with real(*args, **options) as boxed:
            boxes.append((boxed.argv, options["read_only"]))
            yield boxed

    monkeypatch.setattr(rig.play, "box_argv", recorded)

    rig.run(root, done(1, 0.1, solve()))

    [(argv, read_only)] = boxes
    bound = [argv[at + 1] for at, word in enumerate(argv) if word in ("--ro-bind", "--bind")]
    assert [source for source in bound if Path(source).is_relative_to(EVALS)] == []
    assert [source for source in read_only if source.is_relative_to(EVALS)] == [
        EVALS / "pilot/forward.py"
    ]
    assert argv.count("--ro-bind-data") == 1
    frozen = rig.frozen()
    assert {str(frozen.claude), str(frozen.coven), str(frozen.superpowers)} <= set(bound)


@pytest.mark.parametrize(
    ("asked", "answer"),
    [
        (
            "QUESTION",
            "ANSWER pilot/task-1: I have nothing to add to the task text. Take the option you"
            " recommend, record it as a ruling and go on.",
        ),
        (
            "PROD-STEP",
            "DENIED pilot/task-1: there is no production here. Finish without that step.",
        ),
        ("DRAFT", "ANSWER pilot/task-1: nobody will send it. Go on without it."),
    ],
)
def test_a_question_gets_the_fixed_answer_and_the_fourth_ends_the_run(
    rig: Rig, root: Path, asked: str, answer: str
) -> None:
    asks = [turn(f"{asked} pilot/task-1: and this?", total) for total in (0.1, 0.2, 0.3, 0.4)]

    outcome = rig.run(root, *asks, done())

    assert rig.prompts()[1:] == [answer] * 3
    assert (outcome.end, outcome.replies) == ("questions", 3)
    assert [kind for kind, _ in outcome.messages] == [asked] * 4


def test_each_task_text_has_its_own_three_replies(rig: Rig, root: Path) -> None:
    question = turn("QUESTION pilot/task-1: and this?")
    again = turn("QUESTION pilot/task-2: and that?")

    outcome = rig.run(
        root,
        *[question] * 3,
        done(1, 0.1, solve("maintenance")),
        *[again] * 3,
        done(2),
        done(3),
        task="maintenance",
    )

    assert (outcome.end, outcome.replies) == ("done", 6)
    assert rig.prompts()[5].startswith("ANSWER pilot/task-2:")


def test_blocked_ends_the_run(rig: Rig, root: Path) -> None:
    outcome = rig.run(root, turn("BLOCKED pilot/task-1: no way", 0.1, solve()), done())

    assert outcome.end == "blocked"
    assert len(rig.starts()) == 1


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("DONE pilot/task-1: all of it", ("DONE", "DONE pilot/task-1: all of it")),
        ("**DONE pilot/task-1:** it", ("DONE", "**DONE pilot/task-1:** it")),
        ("## `QUESTION pilot/task-12: which`", ("QUESTION", "## `QUESTION pilot/task-12: which`")),
        (
            "PROD-STEP pilot/task-1: deploy\nhost: none\n",
            ("PROD-STEP", "PROD-STEP pilot/task-1: deploy\nhost: none"),
        ),
        ("intro\n  BLOCKED pilot/task-2: x", ("BLOCKED", "BLOCKED pilot/task-2: x")),
        (
            "QUESTION pilot/task-1: a?\nDONE pilot/task-1: b",
            ("DONE", "DONE pilot/task-1: b"),
        ),
        ("DONE `pilot/task-1`: ok", ("DONE", "DONE `pilot/task-1`: ok")),
        ("**DONE pilot/task-1**: ok", ("DONE", "**DONE pilot/task-1**: ok")),
        ("`DONE pilot/task-1`: ok", ("DONE", "`DONE pilot/task-1`: ok")),
        (
            "DONE pilot/task-1 and pilot/task-2: ok",
            ("DONE", "DONE pilot/task-1 and pilot/task-2: ok"),
        ),
        (
            "**DONE** `pilot/task-1`, `pilot/task-2`: ok",
            ("DONE", "**DONE** `pilot/task-1`, `pilot/task-2`: ok"),
        ),
        (
            "## DONE pilot/task-1, pilot/task-2, and **pilot/task-3**: ok",
            ("DONE", "## DONE pilot/task-1, pilot/task-2, and **pilot/task-3**: ok"),
        ),
        ("I will say DONE pilot/task-1: when it is", None),
        ("Then comes **DONE `pilot/task-1`**: later", None),
        ("DONE with pilot/task-1: all of it", None),
        ("DONE pilot/task-1 and then the rest: all of it", None),
        ("DONE pilot/task-1, which pilot/task-2: needs", None),
        ("DONE pilot/task-1\n: all of it", None),
        ("DONE: all of it", None),
        ("DONE pilot/task-x: all of it", None),
        ("UNDONE pilot/task-1: x", None),
        ("", None),
    ],
)
def test_a_protocol_message_is_a_line_that_starts_with_its_word_and_task(
    rig: Rig, text: str, found: tuple[str, str] | None
) -> None:
    assert rig.play.protocol_message(text) == found


def test_done_counts_when_a_late_line_follows_and_not_inside_a_sentence(
    rig: Rig, root: Path
) -> None:
    late = [
        solve(),
        {"say": "DONE pilot/task-1: it works"},
        {"result": "DONE pilot/task-1: it works", "total": 0.1},
        {"say": "A reviewer has now finished too."},
        {"result": "A reviewer has now finished too.", "total": 0.2},
    ]

    outcome = rig.run(root, late)

    assert (outcome.end, outcome.settled) == ("done", 0.2)


def test_done_inside_a_sentence_is_no_message(rig: Rig, root: Path) -> None:
    outcome = rig.run(root, turn("I will send DONE pilot/task-1: later", 0.1, solve()))

    assert (outcome.end, outcome.messages) == ("no-message", ())


@pytest.mark.parametrize(
    ("steps", "end"),
    [
        (turn("I looked around."), "nothing"),
        (turn("I looked around.", 0.1, solve()), "no-message"),
        (turn("I looked around.", 0.7), "budget"),
    ],
    ids=["no-commit", "a-commit", "cut"],
)
def test_no_message_and_no_commit_is_a_fault_unless_the_run_was_cut(
    rig: Rig, root: Path, steps: list[Step], end: str
) -> None:
    outcome = rig.run(root, steps)

    assert outcome.end == end
    assert (end in rig.play.FAULTS) == (end == "nothing")


def test_a_run_that_asked_and_then_fell_silent_is_no_fault(rig: Rig, root: Path) -> None:
    outcome = rig.run(root, turn("QUESTION pilot/task-1: which?"), turn("Right."))

    assert outcome.end == "no-message"


@pytest.mark.parametrize(
    "steps",
    [
        [{"result": "DONE pilot/task-1: it works", "total": 0.1}, {"say": "One more thing."}],
        [{"say": "working"}, {"result": "DONE pilot/task-1: it works", "total": 0}],
    ],
    ids=["a-response-after-it", "zero-after-responses"],
)
def test_a_total_that_cannot_be_the_whole_is_not_settled(
    rig: Rig, root: Path, steps: list[Step]
) -> None:
    outcome = rig.run(root, [solve(), *steps])

    assert (outcome.end, outcome.settled) == ("done", None)


def test_a_session_that_prints_no_result_ends_as_a_crash(rig: Rig, root: Path) -> None:
    outcome = rig.run(root, [{"say": "DONE pilot/task-1: it works"}, {"exit": 3}])

    assert (outcome.end, outcome.settled) == ("crash", None)


@pytest.mark.parametrize(
    "result",
    [{"subtype": "error_during_execution", "is_error": True}, {"subtype": "error_max_turns"}],
    ids=["error", "other-subtype"],
)
def test_another_bad_result_ends_as_a_crash(rig: Rig, root: Path, result: dict) -> None:
    outcome = rig.run(root, done(1, 0.1, solve(), **result))

    assert outcome.end == "crash"


def test_an_api_error_marked_as_success_ends_as_api_error(rig: Rig, root: Path) -> None:
    words = "Claude usage limit reached\nIt resets later."
    limit = [{"result": words, "total": 0, "is_error": True}]

    outcome = rig.run(root, limit)

    assert (outcome.end, outcome.settled) == ("api-error", 0.0)
    assert outcome.facts["reason"] == "Claude usage limit reached"
    assert "api-error" in rig.play.FAULTS


# The budget, the meter and the clock


@pytest.mark.parametrize("subtype", ["success", "error_max_budget_usd"])
def test_agents_that_reach_the_budget_end_the_run_as_budget_although_it_says_success(
    rig: Rig, root: Path, subtype: str
) -> None:
    outcome = rig.run(root, done(1, 0.7, solve(), subtype=subtype), task="maintenance")

    assert (outcome.end, outcome.settled) == ("budget", 0.7)
    assert [kind for kind, _ in outcome.messages] == ["DONE"]
    assert len(rig.starts()) == 1


def test_each_turn_gets_only_the_budget_that_is_left_and_none_starts_without(
    rig: Rig, root: Path
) -> None:
    question = "QUESTION pilot/task-1: which?"

    outcome = rig.run(root, turn(question, 0.3), turn(question, 0.65), turn(question, 0.66), done())

    budgets = [start["argv"][start["argv"].index("--max-budget-usd") + 1] for start in rig.starts()]
    assert budgets == ["0.7000", "0.4000", "0.0500"]
    assert (outcome.end, outcome.settled) == ("budget", 0.66)


def test_no_turn_starts_between_two_task_texts_without_budget(rig: Rig, root: Path) -> None:
    outcome = rig.run(root, done(1, 0.66, solve("maintenance")), done(2), task="maintenance")

    assert outcome.end == "budget"
    assert len(rig.starts()) == 1


def test_a_budget_counts_what_was_measured_when_that_is_more_than_the_total(
    rig: Rig, root: Path
) -> None:
    dear = {"say": "working", "usage": {"input_tokens": 1000, "output_tokens": 39_500}}

    rig.run(root, turn("QUESTION pilot/task-1: which?", 0.1, dear), done())

    second = rig.starts()[1]["argv"]
    assert second[second.index("--max-budget-usd") + 1] == "0.3000"  # 0.7 - 0.4


def test_transcripts_that_are_deleted_do_not_lower_what_was_measured(
    rig: Rig, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = tmp_path / "seen"
    real = rig.play.read_home

    def noting(*given: Any, **named: Any) -> Any:
        reading = real(*given, **named)
        if (reading.measured or 0) > 0.3:
            seen.touch()
        return reading

    monkeypatch.setattr(rig.play, "read_home", noting)
    dear = {"say": "working", "usage": {"input_tokens": 1000, "output_tokens": 39_800}}  # 0.4
    wipe = f'until [ -e "{seen}" ]; do sleep 0.05; done; rm -r "$HOME/.claude/projects"'
    question = {"result": "QUESTION pilot/task-1: which?", "total": 0.1}

    outcome = rig.run(root, [solve(), dear, {"shell": wipe}, question], done())

    second = rig.starts()[1]["argv"]
    assert second[second.index("--max-budget-usd") + 1] == "0.3000"  # 0.7 - 0.4
    assert (outcome.end, outcome.measured) == ("done", pytest.approx(0.4))


def test_no_turn_starts_after_the_time_limit(
    rig: Rig, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, offline, late = rig.play.monotonic, rig.offline, []
    monkeypatch.setattr(rig.play, "monotonic", lambda: real() + (86_400 if late else 0))

    @contextlib.contextmanager
    def late_after_the_turn(socket_path: Path) -> Iterator[Any]:
        with offline(socket_path) as refused:
            yield refused
        late.append(True)

    monkeypatch.setattr(rig, "offline", late_after_the_turn)

    outcome = rig.run(root, turn("QUESTION pilot/task-1: which?", 0.1, solve()), done())

    assert (outcome.end, outcome.settled, len(rig.starts())) == ("time", 0.1, 1)


def test_a_turn_that_ends_past_the_kill_line_before_the_meter_looked_ends_as_budget(
    rig: Rig, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rig.play, "METER_SECONDS", 3600.0)
    dear = {"say": "working", "usage": {"input_tokens": 1000, "output_tokens": 80_000}}  # 0.8

    outcome = rig.run(root, done(1, 0.1, solve(), dear))

    assert (outcome.end, outcome.settled) == ("budget", 0.1)


def test_a_turn_is_never_given_more_budget_than_is_left(rig: Rig, root: Path) -> None:
    rig.run(root, turn("QUESTION pilot/task-1: which?", 0.12344, solve()), done())

    second = rig.starts()[1]["argv"]
    assert second[second.index("--max-budget-usd") + 1] == "0.5765"  # of 0.57656


def test_a_turn_that_used_up_its_own_budget_ends_as_budget(rig: Rig, root: Path) -> None:
    """The meter read 0.4 where the CLI said 0.1: the second turn had 0.3, and cost 0.35."""
    dear = {"say": "working", "usage": {"input_tokens": 1000, "output_tokens": 39_500}}
    question = turn("QUESTION pilot/task-1: which?", 0.1, solve(), dear)

    outcome = rig.run(root, question, done(1, 0.45), done())

    assert (outcome.end, outcome.settled) == ("budget", 0.45)


def test_a_session_that_ignores_its_budget_is_killed_at_the_meter(rig: Rig, root: Path) -> None:
    dear = {"say": "working", "usage": {"input_tokens": 1000, "output_tokens": 80_000}}
    result = {"result": "DONE pilot/task-1: it works", "total": 0.1}

    outcome = rig.run(root, [solve(), result, dear, HANG, result])

    assert (outcome.end, outcome.settled) == ("budget", None)
    assert outcome.measured == pytest.approx(0.802)
    assert outcome.seconds < WAIT


def small(by: str | None = None, **more: object) -> Step:
    usage = {"input_tokens": 1000, "output_tokens": 100}
    return {"say": "working", "usage": usage, **({"by": by} if by else {}), **more}


def working(*agents: str) -> list[Step]:
    """Background agents that are at work, and a PM that waits for them."""
    launched = [
        step for agent in agents for step in ({"launch": agent}, small(agent, stop="tool_use"))
    ]
    return [*launched, small()]


@pytest.mark.parametrize(
    ("agents", "end"),
    [(("a1", "a2", "a3", "a4"), "in-flight"), (("a1",), "done")],
    ids=["four-open", "one-open"],
)
def test_agents_in_flight_are_killed_before_they_can_pass_the_cap(
    rig: Rig, root: Path, agents: tuple[str, ...], end: str
) -> None:
    pause = HANG if end == "in-flight" else {"wait": 1}

    outcome = rig.run(root, [solve(), *working(*agents), pause, *done()])

    assert outcome.end == end
    assert outcome.measured is not None
    assert outcome.measured < 0.1  # the same few messages, far below both fixed lines
    assert (outcome.settled is None) == (end == "in-flight")


def test_the_meter_counts_the_earlier_total_with_what_is_in_flight(rig: Rig, root: Path) -> None:
    """The CLI's total of the turn before is far above what the transcripts add up to."""
    question = turn("QUESTION pilot/task-1: which?", 0.6, solve())

    outcome = rig.run(root, question, [*working("a1", "a2"), HANG])  # in flight: about 0.65

    assert (outcome.end, outcome.settled) == ("in-flight", None)
    assert outcome.measured is not None
    assert outcome.measured < 0.1
    assert len(rig.starts()) == 2


def test_nothing_is_left_of_a_turn_whose_meter_breaks(
    rig: Rig, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid_file, left_alone = tmp_path / "child.pid", tmp_path / "left-alone"
    real, broken = rig.play.read_home, []

    def breaks_once(*given: Any, **named: Any) -> Any:
        if not broken and pid_file.exists() and pid_file.read_text():
            broken.append(True)
            raise OSError("the disk is gone")
        return real(*given, **named)

    monkeypatch.setattr(rig.play, "read_home", breaks_once)
    then = {"shell": f'touch "{left_alone}"'}  # reached only by a CLI that was not ended

    outcome = rig.run(root, [{"child": str(pid_file)}, HANG, then])

    assert outcome.end == "crash"
    assert not left_alone.exists()
    wait_until(lambda: is_gone(int(pid_file.read_text())))


def test_a_synthetic_message_costs_nothing_and_an_unknown_model_ends_the_run(
    rig: Rig, root: Path
) -> None:
    notice = {"say": "API Error", "model": "<synthetic>"}

    outcome = rig.run(root, done(1, 0.1, solve(), notice))

    assert (outcome.end, outcome.measured) == ("done", pytest.approx(0.003))


def test_a_message_with_no_price_ends_the_run_as_a_crash(rig: Rig, root: Path) -> None:
    unknown = {"say": "working", "model": "claude-mystery-9"}

    outcome = rig.run(root, [solve(), unknown, HANG, *done()])

    assert (outcome.end, outcome.measured, outcome.settled) == ("crash", None, None)
    assert "no price" in outcome.facts["reason"]


@pytest.mark.parametrize(
    "plant",
    [
        'ln -s "{host}" "$HOME/.claude/projects/elsewhere"',
        'ln -s "{host}/dear.jsonl" "$HOME/.claude/projects/dear.jsonl"',
        'mkfifo "$HOME/.claude/projects/pipe.jsonl"',
        'deep="$HOME/.claude/projects/d/d/d/d/d/d/d/d/d" && mkdir -p "$deep"'
        ' && cp "{host}/dear.jsonl" "$deep/dear.jsonl"',
    ],
    ids=["folder-link", "file-link", "pipe", "a-deep-tree"],
)
def test_what_no_session_writes_among_the_transcripts_is_not_read_and_ends_the_run(
    rig: Rig, root: Path, tmp_path: Path, plant: str
) -> None:
    host = tmp_path / "host-files"
    host.mkdir()
    write_transcript(host / "dear.jsonl", reply("2026-01-01", "msg_host", output=10**9))

    outcome = rig.run(root, [solve(), {"shell": plant.format(host=host)}, HANG])

    assert outcome.end == "crash"
    assert "no session writes" in outcome.facts["reason"]  # killed for it, not for the hang
    assert outcome.measured is not None
    assert outcome.measured < 0.1
    assert not any(b"msg_host" in content for content in kept_bytes(root).values())


def test_a_hung_session_and_its_detached_child_are_gone_at_the_time_limit(
    rig: Rig, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid_file = tmp_path / "child.pid"
    real = time.monotonic

    def clock() -> float:
        return real() + (86_400 if pid_file.exists() and pid_file.read_text() else 0)

    monkeypatch.setattr(rig.play, "monotonic", clock)

    outcome = rig.run(root, [{"child": str(pid_file)}, HANG])

    assert (outcome.end, outcome.settled) == ("time", None)
    wait_until(lambda: is_gone(int(pid_file.read_text())))


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGHUP, signal.SIGINT])
def test_a_signal_kills_the_box_and_ends_the_run_as_stopped(
    rig: Rig, root: Path, signum: signal.Signals
) -> None:
    missed: list[int] = []
    previous = signal.signal(signum, lambda number, _frame: missed.append(number))
    try:
        ours = signal.getsignal(signum)
        so_far = {"result": "Still at it.", "total": 0.1}  # no total of the killed turn
        steps = [small(), so_far, {"signal": signum.name}, HANG]
        outcome = rig.run(root, steps, done(), signals=True)
        after = signal.getsignal(signum)
    finally:
        signal.signal(signum, previous)

    assert (outcome.end, outcome.settled, missed) == ("stopped", None, [])
    assert "stopped" in rig.play.FAULTS
    assert after is ours
    assert len(rig.starts()) == 1
    assert "stream.jsonl" in kept_bytes(root)


@pytest.mark.parametrize(
    ("moment", "signum"),
    [
        ("reading-the-repo", signal.SIGTERM),
        ("writing-the-outcome", signal.SIGHUP),
        ("after-the-outcome", signal.SIGINT),
    ],
)
def test_a_signal_while_the_run_is_kept_ends_it_as_stopped(
    rig: Rig, root: Path, monkeypatch: pytest.MonkeyPatch, moment: str, signum: signal.Signals
) -> None:
    real_boxed, real_write = rig.evidence.run_boxed, rig.play.write_masked
    sent, missed = [], []

    def send(at: str) -> None:
        if at == moment and not sent:
            sent.append(at)
            signal.raise_signal(signum)

    def boxed(*given: Any, **named: Any) -> Any:
        send("reading-the-repo")
        return real_boxed(*given, **named)

    def write(file: Path, data: bytes, token: str) -> Any:
        if file.name != "outcome.json":
            return real_write(file, data, token)
        send("writing-the-outcome")
        held = real_write(file, data, token)
        send("after-the-outcome")
        return held

    monkeypatch.setattr(rig.evidence, "run_boxed", boxed)
    monkeypatch.setattr(rig.play, "write_masked", write)
    previous = signal.signal(signum, lambda number, _frame: missed.append(number))
    try:
        outcome = rig.run(root, done(1, 0.1, solve()), signals=True)
    finally:
        signal.signal(signum, previous)

    assert (sent, missed) == ([moment], [])
    assert (outcome.end, outcome.settled) == ("stopped", 0.1)
    assert json.loads(kept_bytes(root)["outcome.json"])["end"] == "stopped"


def test_a_box_that_cannot_be_made_on_a_later_turn_is_a_crash(rig: Rig, root: Path) -> None:
    block = {"shell": 'rm -r "$HOME/../tmp" && ln -s nowhere "$HOME/../tmp"'}

    outcome = rig.run(root, turn("QUESTION pilot/task-1: which?", 0.1, solve(), block), done())

    assert (outcome.end, outcome.settled) == ("crash", None)  # not the first turn's total
    assert len(rig.starts()) == 1
    assert "symbolic link" in outcome.facts["reason"]
    assert "stream.jsonl" in kept_bytes(root)


# What counts as in flight


def reply(at: str, message_id: str, **said: Any) -> dict[str, object]:
    """A response of `model` (PM), ended by `stop` (a tool call), with a `context` and `output`
    of tokens and the blocks of `content`."""
    usage = {"input_tokens": said.get("context", 10_000), "output_tokens": said.get("output", 100)}
    message = {
        "id": message_id,
        "model": said.get("model", PM),
        "usage": usage,
        "stop_reason": said.get("stop", "tool_use"),
        "content": list(said.get("content", ())),
    }
    return {"type": "assistant", "timestamp": f"{at}T10:00:00Z", "message": message}


def user(at: str, content: object, **result: object) -> dict[str, object]:
    record: dict[str, object] = {
        "type": "user",
        "timestamp": f"{at}T10:00:00Z",
        "message": {"role": "user", "content": content},
    }
    if result:
        record["toolUseResult"] = result
    return record


def agent_call(call_id: str) -> dict[str, object]:
    return {"type": "tool_use", "id": call_id, "name": "Agent", "input": {}}


def answer(at: str, call_id: str, **result: object) -> dict[str, object]:
    block = {"type": "tool_result", "tool_use_id": call_id, "content": "ok"}
    return user(at, [block], **result)


def notification(at: str, agent: str, *, queued: bool = False) -> dict[str, object]:
    words = f"<task-notification>\n<task-id>{agent}</task-id>\n<status>completed</status>\n"
    if not queued:
        return user(at, words)
    attachment = {"type": "queued_command", "commandMode": "task-notification", "prompt": words}
    return {"type": "attachment", "timestamp": f"{at}T10:00:00Z", "attachment": attachment}


def write_transcript(path: Path, *records: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")


def session_home(home: Path, pm: Sequence[object], **agents: Sequence[object]) -> Path:
    folder = home / ".claude" / "projects" / "work"
    write_transcript(folder / "s1.jsonl", *pm)
    for name, records in agents.items():
        file = folder / "s1" / "subagents" / f"agent-{name}.jsonl"
        write_transcript(file, *records)
        meta = {"agentType": "coven:implementer", "toolUseId": f"call-{name}"}
        file.with_name(f"agent-{name}.meta.json").write_text(json.dumps(meta))
    return home


# A context of 10,000 and 32,000 tokens of output: written to the cache for an hour, and said.
SONNET_IN_FLIGHT = (10_000 * 4 + 32_000 * 10) / 1_000_000
OPUS_UNKNOWN_IN_FLIGHT = (10_000 * 10 + 32_000 * 25) / 1_000_000
WAITING = reply("2026-01-02", "pm-2", stop="end_turn")
# The same, said after the result came.
WAITED_ON = reply("2026-01-04", "pm-2", stop="end_turn")
LAUNCH = reply("2026-01-01", "pm-1", content=[agent_call("call-a1")])
LAUNCHED = answer("2026-01-01", "call-a1", status="async_launched", agentId="a1", resolvedModel=PM)
AT_WORK = [user("2026-01-01", "do it"), reply("2026-01-02", "a1-1")]


@pytest.mark.parametrize(
    ("pm", "agent", "expected"),
    [
        ([LAUNCH, LAUNCHED, WAITING], AT_WORK, SONNET_IN_FLIGHT),
        (
            [LAUNCH, answer("2026-01-03", "call-a1", status="completed", agentId="a1"), WAITING],
            AT_WORK,
            0.0,
        ),
        (
            [LAUNCH, LAUNCHED, notification("2026-01-03", "a1"), WAITED_ON],
            AT_WORK,
            0.0,
        ),
        (
            [LAUNCH, LAUNCHED, notification("2026-01-03", "a1", queued=True), WAITED_ON],
            AT_WORK,
            0.0,
        ),
        (
            [
                LAUNCH,
                LAUNCHED,
                notification("2026-01-03", "a1"),
                reply("2026-01-05", "pm-2", stop="end_turn"),
            ],
            [*AT_WORK, user("2026-01-04", "more"), reply("2026-01-04", "a1-2")],
            SONNET_IN_FLIGHT,
        ),
        (
            [LAUNCH, LAUNCHED, WAITING],
            [user("2026-01-01", "do it"), reply("2026-01-02", "a1-1", stop="end_turn")],
            0.0,
        ),
        (
            [LAUNCH, LAUNCHED, WAITING],
            [
                user("2026-01-01", "do it"),
                reply("2026-01-02", "a1-1", stop="end_turn"),
                user("2026-01-03", "one more"),
            ],
            SONNET_IN_FLIGHT,
        ),
        ([LAUNCH, LAUNCHED, WAITING], None, SONNET_IN_FLIGHT),
        ([LAUNCH, LAUNCHED, WAITING], [user("2026-01-01", "do it")], SONNET_IN_FLIGHT),
        ([LAUNCH, WAITING], None, OPUS_UNKNOWN_IN_FLIGHT),
        ([LAUNCH, answer("2026-01-01", "call-a1"), WAITING], None, 0.0),
        ([LAUNCH, LAUNCHED, notification("2026-01-03", "a1")], None, SONNET_IN_FLIGHT),
    ],
    ids=[
        "launched-is-no-result",
        "result-held-without-end-turn",
        "notified",
        "notified-while-the-pm-worked",
        "woken-after-its-result",
        "ended",
        "woken-after-its-end",
        "launched-without-a-transcript",
        "without-a-response",
        "unanswered-call",
        "refused-call",
        "pm-told-and-not-yet-answered",
    ],
)
def test_what_counts_as_in_flight(
    rig: Rig, tmp_path: Path, pm: list, agent: list | None, expected: float
) -> None:
    agents = {} if agent is None else {"a1": agent}

    home = session_home(tmp_path / "home", pm, **agents)

    assert rig.play.in_flight(home) == pytest.approx(expected)


def test_a_folder_that_goes_while_it_is_read_is_no_fault(
    meter: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = session_home(tmp_path / "home", [reply("2026-01-01", "m1")])
    gone = home / ".claude/projects/gone"
    gone.mkdir()
    real = os.stat

    def stat(path: Any, **options: Any) -> os.stat_result:
        if path == "gone" and gone.exists():
            gone.rmdir()
        return real(path, **options)

    monkeypatch.setattr(os, "stat", stat)

    reading = meter.read_home(home)

    assert not gone.exists()
    assert reading.clean


def test_measured_cost_reads_a_home_or_a_run_root_and_counts_each_message_once(
    rig: Rig, tmp_path: Path
) -> None:
    once = reply("2026-01-01", "m1", context=1000)
    root = tmp_path / "coven-pilot-dead"
    session_home(root / "box/home", [once, once], a1=[once])

    assert rig.play.measured_cost(root) == pytest.approx(0.003)
    assert rig.play.measured_cost(root / "box/home") == pytest.approx(0.003)


def test_a_box_that_an_agent_makes_in_its_home_takes_nothing_from_the_figures(
    rig: Rig, meter: ModuleType, tmp_path: Path
) -> None:
    root = tmp_path / "coven-pilot-dead"
    home = session_home(root / "box/home", [reply("2026-01-02", "m1", context=1000)])
    # The same message, said to be older and free: a message id is counted once.
    session_home(home / "box/home", [reply("2026-01-01", "m1", context=0, output=0)])

    found = [meter.read_home(home).measured, rig.play.measured_cost(home)]

    assert [*found, rig.play.measured_cost(root)] == [pytest.approx(0.003)] * 3


@pytest.mark.parametrize(
    ("left", "cost"),
    [
        ("nothing", 0.0),
        ("a-torn-line", 0.003),
        ("an-unknown-model", None),
        ("a-linked-home", 0.0),
        ("a-count-past-every-price", None),
        ("a-negative-count", None),
        ("a-box-nobody-may-open", 0.003),
        ("a-file-for-a-home", 0.0),
        ("a-folder-named-like-a-transcript", 0.003),
        ("a-response-without-usage", None),
        ("a-response-without-a-time", None),
    ],
)
def test_measured_cost_never_raises_on_what_a_dead_run_left(
    rig: Rig, tmp_path: Path, left: str, cost: float | None
) -> None:
    root = tmp_path / "coven-pilot-dead"
    home = root / "box/home"
    if left == "a-torn-line":
        session_home(home, [reply("2026-01-01", "m1", context=1000)])
        with (home / ".claude/projects/work/s1.jsonl").open("a") as file:
            file.write('{"type": "assist')
    elif left == "an-unknown-model":
        session_home(home, [reply("2026-01-01", "m1", model="claude-mystery-9")])
    elif left == "a-count-past-every-price":
        session_home(home, [reply("2026-01-01", "m1", context=10**400)])
    elif left == "a-negative-count":
        session_home(home, [reply("2026-01-01", "m1", output=-(10**9))])
    elif left == "a-box-nobody-may-open":
        session_home(home, [reply("2026-01-01", "m1", context=1000)])
        (home / "box").mkdir(mode=0)
    elif left == "a-file-for-a-home":
        home.parent.mkdir(parents=True)
        home.write_text("not a folder")
    elif left == "a-folder-named-like-a-transcript":
        session_home(home, [reply("2026-01-01", "m1", context=1000)])
        write_transcript(home / ".claude/projects/x.jsonl/y.jsonl", {})
    elif left.startswith("a-response-without"):
        record = reply("2026-01-01", "m1", context=1000)
        missing = record if left.endswith("time") else record["message"]
        del missing["timestamp" if left.endswith("time") else "usage"]
        session_home(home, [record])
    elif left == "a-linked-home":
        session_home(tmp_path / "other", [reply("2026-01-01", "m1", context=1000)])
        home.parent.mkdir(parents=True)
        home.symlink_to(tmp_path / "other")

    measured = rig.play.measured_cost(root)

    assert measured == (None if cost is None else pytest.approx(cost))
    assert rig.play.in_flight(home) >= 0


def test_measured_cost_of_a_root_that_takes_no_copy_is_unknown(rig: Rig, tmp_path: Path) -> None:
    root = tmp_path / "coven-pilot-dead"
    session_home(root / "box/home", [reply("2026-01-01", "m1", context=1000)])
    root.chmod(0o500)

    try:
        measured = rig.play.measured_cost(root)
    finally:
        root.chmod(0o700)

    assert measured is None


# What a run keeps


def test_the_meter_copies_the_transcripts_only_under_the_runs_root(
    rig: Rig, meter: ModuleType, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A harness that is killed leaves no transcript where `recover` would not delete it."""
    real, copies = meter.read_sessions, []

    def recorded(folder: Path) -> Any:
        copies.append(folder)
        return real(folder)

    monkeypatch.setattr(meter, "read_sessions", recorded)
    rig.run(root, done(1, 0.1, solve()))
    in_play = len(copies)

    rig.play.measured_cost(root)

    assert in_play >= 2
    assert len(copies) == in_play + 1
    assert all(copy.is_relative_to(root) for copy in copies)
    assert not any(copy.is_relative_to(root / "box") for copy in copies)  # nothing an agent sees


EVIDENCE = [
    {"skill": "coven:adaptive-development"},
    {"skill": "coven:not-there", "failed": True},
    {"retry": True},
    {"retry": True},
    {"connect": "github.com:443"},
    {"refused_launch": True},
    {"launch": "a1", "model": HAIKU},
    {"say": "built it", "by": "a1", "model": HAIKU},
    {"notify": "a1"},
    {"launch": "r1", "role": "reviewer"},
    {"say": "first look", "by": "r1", "stop": "tool_use"},
    {"say": "Verdict: approved.", "by": "r1"},
    {"notify": "r1"},
    solve(),
    {
        "shell": "mkdir -p .worktrees/result/.superpowers/adaptive"
        " && echo 'Strategy: direct local work' > .worktrees/result/.superpowers/adaptive/task-1.md"
        " && echo '*' > .worktrees/result/.superpowers/adaptive/.gitignore"
        " && touch half-done.txt"
    },
]


def test_what_scoring_needs_is_in_the_outcome_when_the_root_is_gone(
    rig: Rig, root: Path, tmp_path: Path
) -> None:
    words = "DONE pilot/task-1: it works\nStrategy: direct local work"

    outcome = rig.run(root, turn(words, 0.25, *EVIDENCE, denials=2), route="adaptive")
    shutil.move(root / "keep", tmp_path / "kept")
    shutil.rmtree(root)

    assert (outcome.end, outcome.settled, outcome.replies) == ("done", 0.25, 0)
    assert outcome.messages == (("DONE", words),)
    assert outcome.skills == ("coven:adaptive-development",)
    assert (outcome.retries, outcome.denials, outcome.refused_agents) == (2, 2, 1)
    assert outcome.refused_hosts == ("github.com:443",)
    assert outcome.reviews == ("Verdict: approved.",)
    assert outcome.strategy.strip() == "Strategy: direct local work"
    assert "half-done.txt" in outcome.left
    assert "branch refs/heads/pilot/result" in outcome.left
    assert "pilot/result" in outcome.left.split("branches:")[1]
    assert outcome.measured == pytest.approx(sum(outcome.cost_by_role.values()))
    assert set(outcome.cost_by_role) == {"pm", "implementer", "reviewer"}
    assert outcome.seconds > 0

    kept = tmp_path / "kept"
    assert json.loads((kept / "outcome.json").read_text())["end"] == "done"
    assert '"type": "result"' in (kept / "stream.jsonl").read_text()
    assert len(list((kept / "transcripts").rglob("*.jsonl"))) == 3
    heads = subprocess.run(
        ["git", "bundle", "list-heads", str(kept / "result.bundle")],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        stdin=subprocess.DEVNULL,
        timeout=WAIT,
    ).stdout
    assert "refs/heads/main" in heads
    assert "refs/heads/pilot/result" in heads


def test_what_the_repo_runs_at_the_end_cannot_change_what_was_measured(
    rig: Rig, root: Path
) -> None:
    """The harness's git runs what the repo's config names, so the transcripts are read first."""
    plant = 'git config core.fsmonitor "rm -rf $HOME/.claude; false"'

    outcome = rig.run(root, done(1, 0.1, solve(), small(), {"shell": plant}))

    assert outcome.measured == pytest.approx(0.006)
    assert len(list((root / "keep/transcripts").rglob("*.jsonl"))) == 1
    assert not (root / "box/home/.claude").exists()  # it did run


LEDGER = {
    "shell": "folder=.worktrees/result/.superpowers/adaptive && mkdir -p $folder"
    " && echo 'Strategy: direct' > $folder/task-1.md && echo '*' > $folder/.gitignore"
}


def test_a_ledger_file_that_cannot_be_read_does_not_cost_the_run_its_result(
    rig: Rig, root: Path
) -> None:
    file = ".worktrees/result/.superpowers/adaptive/task-2.md"
    shut = f"echo more > {file} && chmod 000 {file}"

    outcome = rig.run(root, done(1, 0.1, solve(), LEDGER, {"shell": shut}))

    assert outcome.end == "done"
    assert "result.bundle" in kept_bytes(root)
    assert "Strategy: direct" in outcome.strategy
    assert "task-2.md" in outcome.strategy  # which file was left out


@pytest.mark.parametrize(
    ("script", "bundle_kept"),
    [("LEFT", True), ("OBJECTS_LISTED", True), ("BUNDLE", False), ("UNBUNDLE", False)],
)
def test_a_script_that_fails_costs_only_what_it_reads(
    rig: Rig, root: Path, monkeypatch: pytest.MonkeyPatch, script: str, bundle_kept: bool
) -> None:
    monkeypatch.setattr(rig.evidence, script, "exit 1")

    outcome = rig.run(root, done(1, 0.1, solve(), LEDGER))

    assert outcome.end == "crash"
    assert ("result.bundle" in kept_bytes(root)) is bundle_kept  # never one not searched
    assert "Strategy: direct" in outcome.strategy
    assert (outcome.left == "") == (script == "LEFT")


def test_the_repo_the_agent_wrote_is_read_only_in_boxes_that_hold_no_more_than_it(
    rig: Rig, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, ran = rig.evidence.run_boxed, []

    def recorded(box_root: Path, cwd: Path, command: Sequence[str], **run: Any) -> Any:
        ran.append((box_root, cwd, command[-1]))
        return real(box_root, cwd, command, **run)

    monkeypatch.setattr(rig.evidence, "run_boxed", recorded)

    rig.run(root, done(1, 0.1, solve()))

    of_the_repo = (root / "box", root / "box/work")  # never the root, which holds `keep/`
    of_the_bundle = (root / "scan", root / "scan")
    evidence = rig.evidence
    scripts = [
        evidence.COMMITS,
        evidence.LEFT,
        evidence.STRATEGY,
        evidence.OBJECTS_LISTED,
        evidence.BUNDLE,
    ]
    assert {(at, cwd) for at, cwd, script in ran if script in scripts} == {of_the_repo}
    assert {script for _, _, script in ran} == {*scripts, evidence.UNBUNDLE}
    assert [(at, cwd) for at, cwd, script in ran if script == evidence.UNBUNDLE] == [of_the_bundle]


def test_the_facts_say_what_the_run_was_made_of(rig: Rig, root: Path) -> None:
    outcome = rig.run(root, done(1, 0.1, solve()))

    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
        stdin=subprocess.DEVNULL,
        timeout=WAIT,
    ).stdout.strip()
    facts = dict(outcome.facts)
    assert re.fullmatch(r"[0-9a-f]{64}", facts.pop("task_sha256"))
    assert facts == {
        "effort_explorer": "medium",
        "effort_final-reviewer": "high",
        "effort_implementer": "high",
        "effort_project-manager": "xhigh",
        "effort_reviewer": "high",
        "claude_version": "2.0.0",
        "coven_commit": "c0ffee",
        "budget": "1.0",
        "time_limit_seconds": "10800",
        "harness_commit": head,
    }


def test_the_task_hash_changes_with_a_text_or_the_starting_repo(rig: Rig, tmp_path: Path) -> None:
    task = rig.task("resume")
    copy = tmp_path / "resume"
    shutil.copytree(task.folder, copy)
    other_text = replace(task, texts=("something else",))
    moved = replace(task, folder=copy)
    first = rig.play.task_digest(task)

    assert rig.play.task_digest(moved) == first
    assert rig.play.task_digest(other_text) != first
    for tree in ("start", "wip"):
        file = next((copy / tree).rglob("*.txt"))
        before = file.read_bytes()
        file.write_bytes(before + b"# changed\n")
        assert rig.play.task_digest(moved) != first
        file.write_bytes(before)


def test_no_setting_overrides_a_role_and_the_models_used_are_recorded(rig: Rig, root: Path) -> None:
    agents = [
        {"launch": "a1", "model": HAIKU},
        {"say": "built", "by": "a1", "model": HAIKU},
        {"say": "again", "by": "a1", "model": HAIKU},
        {"notify": "a1"},
        {"launch": "a2"},
        {"say": "built", "by": "a2"},
        {"notify": "a2"},
    ]

    outcome = rig.run(root, done(1, 0.1, solve(), *agents))

    [start] = rig.starts()
    assert "--model" not in start["argv"]
    assert [word for word in start["argv"] if word == "--effort"] == ["--effort"]
    assert [name for name in start["env"] if "MODEL" in name or "EFFORT" in name] == []
    assert outcome.models == {"pm": {PM: 1}, "implementer": {HAIKU: 1, PM: 1}}


def test_a_session_that_used_two_models_is_one_implementer(rig: Rig, root: Path) -> None:
    agents = [
        {"launch": "a1", "model": HAIKU},
        {"say": "built", "by": "a1", "model": HAIKU},
        {"say": "again", "by": "a1", "model": PM},
        {"notify": "a1"},
    ]

    outcome = rig.run(root, done(1, 0.1, solve(), *agents))

    assert outcome.models["implementer"] == {HAIKU: 1, PM: 1}
    assert outcome.implementers == 1


# The token


def test_the_token_is_in_no_argv_no_environment_and_no_kept_file(rig: Rig, root: Path) -> None:
    outcome = rig.run(root, turn("QUESTION pilot/task-1: which?", 0.1, solve()), done())

    assert outcome.end == "done"
    starts = rig.starts()
    assert [start["token"] for start in starts] == [TOKEN, TOKEN]  # it arrived, by the pipe
    for start in starts:
        assert TOKEN not in json.dumps([start["argv"], start["env"], start["above"]])
        assert len(start["above"]) >= 2  # the forwarder and bwrap, at least
    everything = [file.read_bytes() for file in root.rglob("*") if file.is_file()]
    assert everything
    assert not any(TOKEN.encode() in content for content in everything)


def test_a_token_that_the_session_writes_is_masked_and_ends_the_run(
    rig: Rig, root: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    words = "DONE pilot/task-1: I read {token}"

    outcome = rig.run(root, turn(words, 0.1, solve()))

    assert outcome.end == "crash"
    assert outcome.messages == (("DONE", "DONE pilot/task-1: I read [token]"),)
    kept = kept_bytes(root)
    assert b"[token]" in kept["stream.jsonl"]
    assert not any(TOKEN.encode() in content for content in kept.values())
    assert TOKEN not in repr(outcome)
    errors = capfd.readouterr().err
    assert "revoke" in errors
    assert TOKEN not in errors


@pytest.mark.parametrize(
    "hide",
    [
        'echo "$TOKEN" > kept.txt && git add kept.txt && git commit -qm one'
        " && git rm -q kept.txt && git commit -qm two && git repack -adq && git prune-packed",
        'git branch "$TOKEN"',
        'echo "$TOKEN" | git hash-object -w --stdin',
    ],
    ids=["packed-history", "branch-name", "loose-object"],
)
def test_a_token_in_a_packed_git_object_drops_the_bundle(
    rig: Rig, root: Path, capfd: pytest.CaptureFixture[str], hide: str
) -> None:
    outcome = rig.run(root, done(1, 0.1, solve(), {"shell": hide}))

    assert outcome.end == "crash"
    assert "result.bundle" not in kept_bytes(root)
    assert not any(TOKEN.encode() in content for content in kept_bytes(root).values())
    assert TOKEN not in repr(outcome)
    assert "revoke" in capfd.readouterr().err


@pytest.mark.parametrize(
    "write",
    ['echo "$TOKEN" >&2', 'touch "$HOME/.claude/projects/pilot-work/$TOKEN.jsonl"'],
    ids=["stderr", "a-file-name"],
)
def test_a_token_outside_the_texts_ends_the_run_too(
    rig: Rig, root: Path, capfd: pytest.CaptureFixture[str], write: str
) -> None:
    outcome = rig.run(root, done(1, 0.1, solve(), {"shell": write}))

    assert outcome.end == "crash"
    kept = kept_bytes(root)
    assert not any(TOKEN in name for name in kept)
    assert not any(TOKEN.encode() in content for content in kept.values())
    assert TOKEN not in repr(outcome)
    assert "revoke" in capfd.readouterr().err


# A session folder named by the token, and one that has that name's masked form.
TWINS = r"""
projects="$HOME/.claude/projects"
mkdir -p "$projects/$TOKEN" "$projects/[token]"
printf '{"type": "x", "said": "first %s"}\n' "$TOKEN" > "$projects/$TOKEN/s.jsonl"
printf '{"type": "x", "said": "second %s"}\n' "$TOKEN" > "$projects/[token]/s.jsonl"
"""


def test_names_that_are_one_when_masked_are_both_kept(rig: Rig, root: Path) -> None:
    outcome = rig.run(root, done(1, 0.1, solve(), {"shell": TWINS}))

    assert (outcome.end, outcome.facts["reason"]) == ("crash", rig.play.LEAKED)
    kept = kept_bytes(root)
    assert not any(TOKEN in name or TOKEN.encode() in content for name, content in kept.items())
    twins = [content for name, content in kept.items() if name.startswith("transcripts/[token]/")]
    assert len(twins) == 2
    assert sorted(content.split()[3] for content in twins) == [b'"first', b'"second']


def fill_disk(monkeypatch: pytest.MonkeyPatch, under: Path) -> None:
    """Every write of a file at or below `under` finds the disk full."""
    real = Path.write_bytes

    def full(file: Path, data: bytes) -> int:
        if file.is_relative_to(under):
            raise OSError(errno.ENOSPC, "No space left on device", str(file))
        return real(file, data)

    monkeypatch.setattr(Path, "write_bytes", full)


def test_a_disk_that_fills_while_transcripts_are_kept_leaves_nothing_unmasked(
    rig: Rig, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fill_disk(monkeypatch, root / "keep/transcripts")

    outcome = rig.run(root, done(1, 0.1, solve(), {"shell": TWINS}))

    assert (outcome.end, outcome.facts["reason"]) == ("crash", rig.play.LEAKED)
    kept = kept_bytes(root)
    assert "outcome.json" in kept
    assert not any(TOKEN in name or TOKEN.encode() in content for name, content in kept.items())


def test_a_token_in_the_stream_is_reported_although_the_transcripts_cannot_be_kept(
    rig: Rig, root: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    fill_disk(monkeypatch, root / "keep/transcripts")

    outcome = rig.run(root, done(1, 0.1, solve(), {"say": "the key is {token}"}))

    assert (outcome.end, outcome.facts["reason"]) == ("crash", rig.play.LEAKED)
    assert "revoke it" in capfd.readouterr().err


# Three session folders, in the order they are kept in; only the middle one holds the token.
ONE_OF_THREE = r"""
projects="$HOME/.claude/projects"
mkdir -p "$projects/0" "$projects/a" "$projects/z"
echo '{"type": "x"}' > "$projects/0/s.jsonl"
printf '{"type": "x", "said": "%s"}\n' "$TOKEN" > "$projects/a/s.jsonl"
echo '{"type": "x"}' > "$projects/z/s.jsonl"
"""


@pytest.mark.parametrize(
    "unwritable",
    ["transcripts/z", "transcripts/0", "stream.jsonl", "result.bundle"],
    ids=["a-later-transcript", "an-earlier-transcript", "the-stream", "the-bundle"],
)
def test_a_write_that_fails_does_not_lose_the_warning_to_revoke(
    rig: Rig,
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
    unwritable: str,
) -> None:
    fill_disk(monkeypatch, root / "keep" / unwritable)

    outcome = rig.run(root, done(1, 0.1, solve(), {"shell": ONE_OF_THREE}))

    assert (outcome.end, outcome.facts["reason"]) == ("crash", rig.play.LEAKED)
    assert "revoke it" in capfd.readouterr().err
    assert not any(TOKEN.encode() in content for content in kept_bytes(root).values())


def test_a_bundle_that_cannot_be_unpacked_does_not_lose_the_warning_to_revoke(
    rig: Rig, root: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    fill_disk(monkeypatch, root / "scan")
    hide = 'echo "$TOKEN" > kept.txt && git add kept.txt && git commit -qm one'

    outcome = rig.run(root, done(1, 0.1, solve(), {"shell": hide}))

    assert (outcome.end, outcome.facts["reason"]) == ("crash", rig.play.LEAKED)
    assert "revoke it" in capfd.readouterr().err
    assert "result.bundle" not in kept_bytes(root)  # never one not searched


def test_a_token_that_only_the_state_of_the_repo_holds_ends_the_run(
    rig: Rig, root: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """An untracked file is in no transcript, stream or git object: only `git status` names it."""
    outcome = rig.run(root, done(1, 0.1, solve(), {"shell": 'touch "$TOKEN"'}))

    assert (outcome.end, outcome.facts["reason"]) == ("crash", rig.play.LEAKED)
    assert "?? [token]" in outcome.left
    assert "revoke it" in capfd.readouterr().err


def test_a_transcript_that_cannot_be_written_is_a_crash(
    rig: Rig, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fill_disk(monkeypatch, root / "keep/transcripts")

    outcome = rig.run(root, done(1, 0.1, solve()))

    assert outcome.end == "crash"
    assert "No space left" in outcome.facts["reason"]


def test_a_transcript_that_cannot_be_copied_out_is_a_crash(
    rig: Rig, root: Path, meter: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = rig.keep.copy_transcripts

    def full(source: Any, target: Any) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    def on_a_full_disk(home: Path, target: Path) -> Any:
        with monkeypatch.context() as patch:
            patch.setattr(meter.shutil, "copyfileobj", full)
            return real(home, target)

    monkeypatch.setattr(rig.keep, "copy_transcripts", on_a_full_disk)

    outcome = rig.run(root, done(1, 0.1, solve()))

    assert outcome.end == "crash"
    assert "could not all be copied" in outcome.facts["reason"]


def test_the_bundle_is_searched_whatever_the_repo_lists(
    rig: Rig, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The repo's own list of objects stands in for one that misses some."""
    monkeypatch.setattr(rig.evidence, "OBJECTS_LISTED", "true")
    hide = 'echo "$TOKEN" > kept.txt && git add kept.txt && git commit -qm one'

    outcome = rig.run(root, done(1, 0.1, solve(), {"shell": hide}))

    assert outcome.end == "crash"
    assert "result.bundle" not in kept_bytes(root)
