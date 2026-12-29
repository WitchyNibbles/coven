"""The role of a Codex session: codex_session.py records it when a session starts, and
codex_tool_gate.py judges every call with it. Every system, host and tool here is invented, and a
command is only a string the gate reads."""

import importlib
import json
import os
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import pytest
from isolation import require_scratch_home

from coven.codex.managed import NAMES

HOOKS = Path(__file__).resolve().parents[2] / "hooks"
SESSION = HOOKS / "codex_session.py"
GATE = HOOKS / "codex_tool_gate.py"
ROLE = "COVEN_SESSION_ROLE"
THREAD = "0199c000-0000-7000-8000-000000000001"
FORK = "0199c000-0000-7000-8000-000000000002"
FORK_OF_FORK = "0199c000-0000-7000-8000-000000000003"
RESTRICTED_LINE = "coven: restricted session (role 'pm')"
RESTRICTED = "coven prod-guard: a 'pm' session cannot write to "
UNCHECKED = "coven: could not check this call ("
UNKNOWN = (
    "(coven has no role on record for this session, so a project manager's limits apply; "
    "start a new session)"
)
SOME_CALLS = (
    " coven will refuse the calls of this session, or at least those that a project manager may "
    "not make."
)
EVERY_CALL = " coven will refuse every call of this session until it can."
PLAIN = {"schema": 1, "role": None}
PM = {"schema": 1, "role": "pm"}

type Done = subprocess.CompletedProcess[str]
type Run = Callable[..., Done]
type Record = dict[str, object]


# -- a home, its records and the two hooks ----------------------------------------------------------


@pytest.fixture
def home() -> Path:
    return require_scratch_home()


@pytest.fixture
def threads(home: Path) -> Path:
    """The folder of the records, which the hook makes when it needs it."""
    return home / ".config/coven/codex-threads"


@dataclass(frozen=True)
class Records:
    folder: Path

    def add(self, record: Record, thread: str = THREAD) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / thread).write_text(json.dumps(record))

    def of(self, thread: str = THREAD) -> object:
        """What the record of the thread says, None without one."""
        file = self.folder / thread
        return json.loads(file.read_text()) if file.exists() else None


@pytest.fixture
def records(threads: Path) -> Records:
    return Records(threads)


@pytest.fixture
def work(home: Path) -> Path:
    work = home / "proj"
    work.mkdir()
    return work


@pytest.fixture
def store(home: Path) -> Path:
    """The default store with a committed guard.json, which switches the guard on."""
    store = home / "coven-memory"
    (store / "user").mkdir(parents=True)
    (store / "systems").mkdir()
    target = {"system": "orders-db", "kind": "production", "match": [r"db\.example"], "tools": []}
    (store / "systems/guard.json").write_text(json.dumps({"targets": [target]}))
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "test"]):
        subprocess.run(["git", "-C", str(store), *args], check=True, capture_output=True)
    return store


@pytest.fixture
def start(run_hook: Run, work: Path, tmp_path: Path) -> Run:
    """`start(source, thread, role=None, parent=None, script=SESSION)`: a session starts."""

    def start(
        source: str,
        thread: str = THREAD,
        role: str | None = None,
        parent: str | None = None,
        script: Path = SESSION,
    ) -> Done:
        meta = {"id": thread} | ({} if parent is None else {"forked_from_id": parent})
        transcript = tmp_path / f"rollout-{Path(thread).name}.jsonl"
        lines = [{"type": "session_meta", "payload": meta}, {"type": "event_msg", "payload": {}}]
        transcript.write_text("".join(f"{json.dumps(line)}\n" for line in lines))
        payload = {
            "session_id": thread,
            "transcript_path": str(transcript),
            "cwd": str(work),
            "hook_event_name": "SessionStart",
            "permission_mode": "default",
            "source": source,
        }
        return run_hook(script, payload, {} if role is None else {ROLE: role}, cwd=work)

    return start


@pytest.fixture
def judge(run_hook: Run, work: Path) -> Run:
    """`judge(tool, tool_input, thread, role=None, script=GATE, **more)`: the gate on one call."""

    def judge(
        tool: str,
        tool_input: Record | str,
        thread: str = THREAD,
        role: str | None = None,
        script: Path = GATE,
        **more: object,
    ) -> Done:
        payload = {
            "session_id": thread,
            "cwd": str(work),
            "hook_event_name": "PreToolUse",
            "tool_name": tool,
            "tool_input": tool_input,
            **more,
        }
        return run_hook(script, payload, {} if role is None else {ROLE: role}, cwd=work)

    return judge


def shell(command: str) -> tuple[str, Record]:
    return "Bash", {"command": command}


def patch(path: Path) -> tuple[str, Record]:
    return "apply_patch", {"command": f"*** Begin Patch\n*** Add File: {path}\n+x\n*** End Patch\n"}


def assert_quiet(done: Done) -> None:
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def assert_refused(done: Done, reason: str) -> None:
    assert done.returncode == 2, done.stderr
    assert reason in done.stderr
    assert done.stdout == ""


def assert_says_restricted(done: Done) -> None:
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {
        "systemMessage": RESTRICTED_LINE,
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": RESTRICTED_LINE,
        },
    }


def assert_warns(done: Done, cause: str, role: str | None = None) -> None:
    """The session goes on, since one that a hook blocks at its start ends without a word. `role` is
    the one that it was started with: without it some calls may still pass."""
    assert done.returncode == 0
    said = json.loads(done.stdout)
    assert set(said) == {"systemMessage"}
    assert cause in said["systemMessage"]
    assert said["systemMessage"].endswith(SOME_CALLS if role is None else EVERY_CALL)


def assert_only_the_record(threads: Path) -> None:
    """No temporary file is left beside it."""
    assert [file.name for file in threads.iterdir()] == [THREAD]


def last_writes(threads: Path) -> list[tuple[int, int]]:
    """What changes when anything is written, made or replaced in the folder of the records."""
    return [(path.stat().st_ino, path.stat().st_mtime_ns) for path in (threads, *threads.iterdir())]


# -- what a start records ---------------------------------------------------------------------------


@pytest.mark.parametrize("source", ["startup", "clear"])
def test_a_new_session_without_a_role_is_recorded_as_plain(
    start: Run, records: Records, threads: Path, source: str
) -> None:
    assert_quiet(start(source))
    assert records.of() == PLAIN
    assert stat.S_IMODE((threads / THREAD).stat().st_mode) == 0o600
    assert [file.name for file in threads.iterdir()] == [THREAD]


@pytest.mark.parametrize("source", ["startup", "clear", "resume", "fork", "compact"])
@pytest.mark.parametrize("before", [None, PLAIN])
def test_a_role_in_the_environment_is_recorded(
    start: Run,
    records: Records,
    threads: Path,
    source: str,
    before: Record | None,
) -> None:
    if before is not None:
        records.add(before)
    assert_says_restricted(start(source, role="pm"))
    assert records.of() == PM
    assert stat.S_IMODE((threads / THREAD).stat().st_mode) == 0o600
    assert [file.name for file in threads.iterdir()] == [THREAD]


@pytest.mark.parametrize("role", [None, "", "gm", "pm"])
@pytest.mark.parametrize("source", ["startup", "clear", "resume", "fork"])
def test_a_restricted_record_stays(
    start: Run,
    records: Records,
    source: str,
    role: str | None,
) -> None:
    records.add(PM)
    assert_says_restricted(start(source, role=role))
    assert records.of() == PM


@pytest.mark.parametrize("source", ["startup", "clear", "resume", "fork"])
def test_a_plain_record_stays_without_a_role(start: Run, records: Records, source: str) -> None:
    records.add(PLAIN)
    assert_quiet(start(source))
    assert records.of() == PLAIN


@pytest.mark.parametrize("source", ["resume", "compact", "something new"])
def test_nothing_is_recorded_for_an_older_session_that_goes_on(
    start: Run, threads: Path, source: str
) -> None:
    assert_quiet(start(source))
    assert not threads.exists()


def test_an_empty_role_is_a_role(start: Run, records: Records) -> None:
    done = start("startup", role="")
    assert json.loads(done.stdout)["systemMessage"] == "coven: restricted session (role '')"
    assert records.of() == {"schema": 1, "role": ""}


def test_a_fork_takes_the_record_of_its_parent(start: Run, records: Records) -> None:
    records.add(PM)
    assert_says_restricted(start("fork", FORK, parent=THREAD))
    assert records.of(FORK) == PM


def test_a_fork_of_a_plain_session_is_plain(start: Run, records: Records) -> None:
    records.add(PLAIN)
    assert_quiet(start("fork", FORK, parent=THREAD))
    assert records.of(FORK) == PLAIN


@pytest.mark.parametrize("parent", [None, THREAD, "../config.json"], ids=["none", "new", "path"])
def test_nothing_is_recorded_for_a_fork_of_an_unknown_parent(
    start: Run, threads: Path, home: Path, parent: str | None
) -> None:
    (home / ".config/coven").mkdir(parents=True)
    (home / ".config/coven/config.json").write_text(json.dumps(PLAIN))
    assert_quiet(start("fork", FORK, parent=parent))
    assert not threads.exists()


def test_nothing_is_recorded_for_a_fork_of_a_parent_with_a_damaged_record(
    start: Run, records: Records
) -> None:
    records.add({"schema": 2, "role": None})
    assert_quiet(start("fork", FORK, parent=THREAD))
    assert records.of(FORK) is None


@pytest.mark.parametrize("transcript", [None, "gone.jsonl", ".", "text.jsonl"])
def test_nothing_is_recorded_for_a_fork_whose_transcript_cannot_be_read(
    run_hook: Run, tmp_path: Path, threads: Path, transcript: str | None
) -> None:
    (tmp_path / "text.jsonl").write_text("no json\n")
    payload = {"session_id": FORK, "hook_event_name": "SessionStart", "source": "fork"}
    path = {} if transcript is None else {"transcript_path": str(tmp_path / transcript)}
    assert_quiet(run_hook(SESSION, payload | path))
    assert not threads.exists()


def _transcript(folder: Path, parent: str) -> Path:
    """The transcript of the fork, as Codex writes it: a file in `folder` that names `parent`."""
    folder.mkdir(exist_ok=True)
    file = folder / f"rollout-{FORK}.jsonl"
    meta = {"id": FORK, "forked_from_id": parent}
    file.write_text(json.dumps({"type": "session_meta", "payload": meta}) + "\n")
    return file


def _forked(transcript: Path) -> dict[str, object]:
    fork = {"session_id": FORK, "hook_event_name": "SessionStart", "source": "fork"}
    return fork | {"transcript_path": str(transcript)}


def test_a_fork_whose_transcript_is_a_link_takes_no_record(
    run_hook: Run, records: Records, tmp_path: Path
) -> None:
    records.add(PLAIN)
    link = tmp_path / "link.jsonl"
    link.symlink_to(_transcript(tmp_path / "sessions", THREAD))

    assert_quiet(run_hook(SESSION, _forked(link)))
    assert records.of(FORK) is None


def test_a_transcript_in_a_linked_folder_still_names_the_parent(
    run_hook: Run, records: Records, tmp_path: Path
) -> None:
    records.add(PM)
    transcript = _transcript(tmp_path / "sessions", THREAD)
    (tmp_path / "linked").symlink_to(transcript.parent)

    assert_says_restricted(run_hook(SESSION, _forked(tmp_path / "linked" / transcript.name)))
    assert records.of(FORK) == PM


def test_a_transcript_that_is_a_pipe_does_not_hang_the_start(threads: Path, tmp_path: Path) -> None:
    pipe = tmp_path / "pipe.jsonl"
    os.mkfifo(pipe)

    # `run_hook` waits for ever, and a hook that opens the pipe for reading never ends.
    done = subprocess.run(
        [sys.executable, "-I", str(SESSION)],
        input=json.dumps(_forked(pipe)),
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )

    assert_quiet(done)
    assert not threads.exists()


# -- a record or an id that will not do -------------------------------------------------------------


DAMAGED = [
    b"",
    b"[]",
    b"null",
    b"\xff",
    b"[" * 100_000,
    b'{"schema": 1, "role": nul',
    b'{"schema": 2, "role": null}',
    b'{"schema": "1", "role": null}',
    b'{"schema": true, "role": null}',
    b'{"schema": 1.0, "role": null}',
    b'{"schema": 1, "role": 5}',
    b'{"schema": 1, "role": ["pm"]}',
    b'{"schema": 1}',
    b'{"role": null}',
    b'{"schema": 1, "role": null, "more": 1}',
]


@pytest.mark.parametrize("role", [None, "pm"])
@pytest.mark.parametrize("content", DAMAGED, ids=range(len(DAMAGED)))
def test_a_damaged_record_is_kept_and_every_call_refused(
    start: Run, judge: Run, threads: Path, content: bytes, role: str | None
) -> None:
    threads.mkdir(parents=True)
    file = threads / THREAD
    file.write_bytes(content)

    assert_warns(start("startup", role=role), str(file), role)
    assert file.read_bytes() == content
    done = judge(*shell("echo fine"), role=role)
    assert_refused(done, UNCHECKED)
    assert str(file) in done.stderr


def _link(file: Path) -> None:
    (file.parent / "other").write_text(json.dumps(PLAIN))
    file.symlink_to("other")


def _dangling_link(file: Path) -> None:
    file.symlink_to("gone")


def _closed_file(file: Path) -> None:
    file.write_text(json.dumps(PLAIN))
    file.chmod(0)


NOT_AS_ROOT = pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")


@pytest.mark.parametrize("role", [None, "pm"])
@pytest.mark.parametrize(
    "make",
    [
        _link,
        _dangling_link,
        Path.mkdir,
        os.mkfifo,
        pytest.param(_closed_file, marks=NOT_AS_ROOT),
    ],
    ids=["link", "dangling-link", "folder", "fifo", "closed"],
)
def test_what_is_no_readable_file_of_its_own_counts_as_damaged(
    start: Run, judge: Run, threads: Path, make: Callable[[Path], object], role: str | None
) -> None:
    threads.mkdir(parents=True)
    file = threads / THREAD
    make(file)
    before = file.lstat()

    assert_warns(start("startup", role=role), str(file), role)
    assert file.lstat() == before
    assert_refused(judge(*shell("echo fine"), role=role), str(file))


def test_a_file_in_the_place_of_the_folder_refuses_every_call(
    start: Run, judge: Run, threads: Path
) -> None:
    threads.parent.mkdir(parents=True)
    threads.write_text("x")
    assert_warns(start("startup"), str(threads))
    assert_refused(judge(*shell("echo fine")), str(threads))


@NOT_AS_ROOT
def test_a_record_that_cannot_be_written_is_said_and_leaves_a_managers_limits(
    start: Run, judge: Run, threads: Path, store: Path
) -> None:
    threads.mkdir(parents=True)
    threads.chmod(0o500)
    try:
        assert_warns(start("startup"), str(threads))
        assert list(threads.iterdir()) == []
        assert_refused(judge(*patch(store / "user/x.md")), UNKNOWN)
    finally:
        threads.chmod(0o700)


@pytest.mark.parametrize(
    "thread",
    ["../config.json", "", THREAD.upper(), f"{THREAD}\n", f"{THREAD}/x", "s1"],
)
def test_an_id_that_is_a_path_writes_nothing(
    start: Run, judge: Run, home: Path, thread: str
) -> None:
    config = home / ".config/coven/config.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps(PLAIN))
    for role in (None, "pm"):
        assert_warns(start("startup", thread, role=role), "session_id", role)
        assert_refused(judge(*shell("echo fine"), thread, role=role), UNCHECKED)
    assert [path.name for path in config.parent.rglob("*")] == ["config.json"]
    assert json.loads(config.read_text()) == PLAIN


@pytest.mark.parametrize("payload", ["", "[]", "{}", "[" * 100_000])
def test_a_payload_that_cannot_be_read_is_said(run_hook: Run, threads: Path, payload: str) -> None:
    done = run_hook(SESSION, payload, {ROLE: "pm"})
    assert_warns(done, "coven: could not record the role of this session (", "pm")
    assert not threads.exists()


@pytest.mark.parametrize("name", ["codex_thread.py", "guard_config.py", "hook_support.py"])
@pytest.mark.parametrize("source", [None, "def (", "raise SystemExit(3)"])
def test_a_broken_package_never_ends_the_session(
    start: Run, tmp_path: Path, name: str, source: str | None
) -> None:
    package = Path(shutil.copytree(HOOKS, tmp_path / "hooks"))
    if source is None:
        (package / name).unlink()
    else:
        (package / name).write_text(source)
    done = start("startup", role="pm", script=package / SESSION.name)
    assert_warns(done, "coven: could not record the role of this session (", "pm")


# -- two hooks at once ------------------------------------------------------------------------------


@pytest.fixture
def codex_thread(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """The module in this process, where a test can step in between its reading and its writing."""
    monkeypatch.syspath_prepend(str(HOOKS))
    return importlib.import_module("codex_thread")


@pytest.mark.parametrize("source", ["startup", "fork"])
def test_a_plain_start_never_overwrites_a_restricted_record(
    codex_thread: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    records: Records,
    tmp_path: Path,
    source: str,
) -> None:
    """The restricted record appears after this hook found none and before it writes a plain one."""
    records.add(PLAIN, FORK)  # the parent
    transcript = tmp_path / "rollout.jsonl"
    transcript.write_text(json.dumps({"payload": {"forked_from_id": FORK}}))
    link = os.link

    def link_too_late(src: str, dst: str) -> None:
        records.add(PM)
        link(src, dst)

    monkeypatch.setattr(os, "link", link_too_late)
    payload = {"session_id": THREAD, "source": source, "transcript_path": str(transcript)}

    assert codex_thread.bind(payload, {}) == codex_thread.Thread("pm")
    assert records.of() == PM


def test_a_session_with_a_role_is_restricted_whoever_writes_last(
    start: Run, records: Records, threads: Path
) -> None:
    """The plugin's hook and the managed one start together, and so may two of the same session."""
    for _ in range(4):
        with ThreadPoolExecutor(4) as pool:
            starts = [pool.submit(start, "startup", role=role) for role in (None, "pm", None, "pm")]
            assert {done.result().returncode for done in starts} == {0}
        assert records.of() == PM
        assert_only_the_record(threads)
        (threads / THREAD).unlink()


@pytest.mark.parametrize("before", [None, PLAIN], ids=["new", "plain"])
def test_calls_with_a_role_at_the_same_time_leave_a_restricted_record(
    judge: Run, records: Records, threads: Path, before: Record | None
) -> None:
    for _ in range(4):
        if before is not None:
            records.add(before)
        with ThreadPoolExecutor(4) as pool:
            calls = [pool.submit(judge, *shell("echo fine"), role="pm") for _ in range(4)]
            for done in calls:
                assert_quiet(done.result())
        assert records.of() == PM
        assert_only_the_record(threads)
        (threads / THREAD).unlink()


@pytest.mark.parametrize("role", [None, "pm"])
def test_a_call_with_a_role_and_a_start_at_the_same_time_leave_a_restricted_record(
    start: Run, judge: Run, records: Records, threads: Path, role: str | None
) -> None:
    for _ in range(4):
        with ThreadPoolExecutor(4) as pool:
            starts = [pool.submit(start, "startup", role=role) for _ in range(2)]
            calls = [pool.submit(judge, *shell("echo fine"), role="pm") for _ in range(2)]
            assert {done.result().returncode for done in starts + calls} == {0}
        assert records.of() == PM
        assert_only_the_record(threads)
        (threads / THREAD).unlink()


# -- what a call is judged with ---------------------------------------------------------------------


@pytest.mark.parametrize("role", ["gm", "", None])
def test_a_call_is_judged_with_the_role_on_record(
    judge: Run, records: Records, store: Path, role: str | None
) -> None:
    records.add(PM)
    assert_refused(judge(*patch(store / "user/x.md"), role=role), RESTRICTED)


def test_a_role_in_the_environment_counts_before_a_plain_record(
    judge: Run, records: Records, store: Path
) -> None:
    records.add(PLAIN)
    assert_refused(judge(*patch(store / "user/x.md"), role="pm"), RESTRICTED)


def test_a_role_in_the_environment_counts_without_a_record(judge: Run, store: Path) -> None:
    done = judge(*patch(store / "user/x.md"), role="pm")
    assert_refused(done, RESTRICTED)
    assert UNKNOWN not in done.stderr


@pytest.mark.parametrize("before", [None, PLAIN], ids=["new", "plain"])
@pytest.mark.parametrize(
    ("call", "code"),
    [
        (shell("echo fine"), 0),
        (shell("git push origin main"), 2),
        (("update_plan", {"plan": []}), 0),
    ],
    ids=["passes", "refused", "judged by no engine"],
)
def test_a_call_puts_the_role_in_the_environment_on_record(
    judge: Run, records: Records, call: tuple[str, Record], code: int, before: Record | None
) -> None:
    """The start hook may have failed, or never have run."""
    if before is not None:
        records.add(before)
    assert judge(*call, role="pm").returncode == code
    assert records.of() == PM
    assert stat.S_IMODE((records.folder / THREAD).stat().st_mode) == 0o600
    assert_only_the_record(records.folder)


@pytest.mark.parametrize("role", [None, "", "gm", "pm"])
def test_a_call_leaves_a_restricted_record_alone(
    judge: Run, records: Records, threads: Path, role: str | None
) -> None:
    records.add(PM)
    before = last_writes(threads)
    judge(*shell("echo fine"), role=role)
    assert last_writes(threads) == before
    assert records.of() == PM


def test_a_call_of_a_plain_session_writes_nothing(
    judge: Run, records: Records, threads: Path
) -> None:
    records.add(PLAIN)
    before = last_writes(threads)
    assert_quiet(judge(*shell("echo fine")))
    assert last_writes(threads) == before
    assert records.of() == PLAIN


def test_a_call_of_an_unknown_session_writes_nothing(judge: Run, threads: Path) -> None:
    assert_quiet(judge(*shell("echo fine")))
    assert not threads.exists()


@pytest.mark.usefixtures("store")
def test_the_codex_home_is_closed_to_a_session_with_a_role_on_record(
    judge: Run, records: Records, home: Path
) -> None:
    records.add(PM)
    assert_refused(judge(*patch(home / ".codex/config.toml")), f"{RESTRICTED}Codex's settings")


def test_a_plain_session_has_no_limits(judge: Run, records: Records, store: Path) -> None:
    records.add(PLAIN)
    assert_quiet(judge(*patch(store / "user/x.md")))


def test_a_thread_without_a_record_gets_a_managers_limits(judge: Run, store: Path) -> None:
    done = judge(*patch(store / "user/x.md"))
    assert_refused(done, RESTRICTED)
    assert done.stderr.endswith(f" {UNKNOWN}\n")
    assert_refused(judge(*shell("git push origin main")), UNKNOWN)
    assert_quiet(judge(*shell("echo fine")))


# One refusal per judge that only a session with a role meets: the push rules, the guard's own
# rules for a role, and the second judgement with the Codex home in the place of Claude Code's.
ROLE_ONLY = [
    pytest.param("git push origin main", "coven pm-permissions:", id="push-rules"),
    pytest.param("echo x > ~/coven-memory/user/x.md", "write to the memory store", id="guard"),
    pytest.param("echo x > ~/.codex/notes.md", "the Codex home", id="second-judgement"),
]
# Refusals that a plain session meets too, so a new session would not help.
FOR_EVERY_SESSION = [
    pytest.param("psql -h db.example -c 'select 1'", "needs the user's approval", id="target"),
    pytest.param("cat .env", "coven deny-secrets:", id="secret"),
]


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(("command", "reason"), ROLE_ONLY)
def test_a_limit_of_a_role_says_that_none_is_on_record(
    judge: Run, command: str, reason: str
) -> None:
    done = judge(*shell(command))
    assert_refused(done, reason)
    assert done.stderr.endswith(f" {UNKNOWN}\n")


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(("command", "reason"), ROLE_ONLY)
def test_a_session_with_a_known_role_is_not_told_that_none_is_on_record(
    judge: Run, command: str, reason: str
) -> None:
    done = judge(*shell(command), role="pm")
    assert_refused(done, reason)
    assert UNKNOWN not in done.stderr


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(("command", "reason"), FOR_EVERY_SESSION)
def test_a_refusal_for_every_session_does_not_send_to_a_new_one(
    judge: Run, command: str, reason: str
) -> None:
    done = judge(*shell(command))
    assert_refused(done, reason)
    assert UNKNOWN not in done.stderr


def test_a_config_that_only_a_role_is_stopped_by_says_that_none_is_on_record(
    judge: Run, home: Path
) -> None:
    config = home / ".config/coven/config.json"
    config.parent.mkdir(parents=True)
    config.write_text("{")
    done = judge(*shell("echo fine"))
    assert_refused(done, "Bash and MCP tools are blocked in this session")
    assert done.stderr.endswith(f" {UNKNOWN}\n")


def with_explain(tmp_path: Path, body: str) -> Path:
    """The gate of a copy of the hooks, whose guard explains every call with `body`."""
    package = Path(shutil.copytree(HOOKS, tmp_path / "hooks"))
    broken = f"def explain(*_args, **_kwargs):\n    {body}\n\n\ndef unused(\n"
    guard = package / "prod_guard.py"
    guard.write_text(guard.read_text().replace("def explain(\n", broken, 1))
    return package / GATE.name


@pytest.mark.usefixtures("store")
def test_a_refusal_that_cannot_be_explained_keeps_its_reason(judge: Run, home: Path) -> None:
    done = judge("mcp__x__y", "text")
    assert_refused(done, "")
    assert done.stderr.startswith("coven prod-guard: could not parse hook input (")
    assert "Traceback" not in done.stderr
    assert UNKNOWN not in done.stderr
    (line,) = (home / ".cache/coven/logs/codex-tool-gate.jsonl").read_text().splitlines()
    assert "could not explain a refusal" in json.loads(line)["error"]


@pytest.mark.usefixtures("store")
def test_a_guard_that_fails_twice_still_gives_its_reason_first(judge: Run, tmp_path: Path) -> None:
    gate = with_explain(tmp_path, "raise RuntimeError('boom')")
    done = judge(*shell("echo fine"), script=gate)
    assert_refused(done, "")
    assert done.stderr.startswith("coven prod-guard: internal error (RuntimeError('boom'))")
    assert UNCHECKED not in done.stderr
    assert UNKNOWN not in done.stderr


def test_an_error_of_the_gate_itself_comes_after_the_refusal(judge: Run, tmp_path: Path) -> None:
    package = Path(shutil.copytree(HOOKS, tmp_path / "hooks"))
    (package / "codex_thread.py").write_text("raise RuntimeError('boom')\n")
    done = judge(*shell("echo fine"), script=package / GATE.name)
    assert_refused(done, "Traceback")
    assert done.stderr.startswith(f"{UNCHECKED}RuntimeError: boom); blocking\n")


@pytest.mark.usefixtures("store")
def test_a_check_that_ran_out_of_time_is_not_run_again(judge: Run, tmp_path: Path) -> None:
    calls = tmp_path / "calls"
    body = f"open({str(calls)!r}, 'a').write('x')\n    raise DeadlineError"
    done = judge(*shell("echo fine"), script=with_explain(tmp_path, body))
    assert_refused(done, "coven prod-guard: the check took too long")
    assert UNKNOWN not in done.stderr
    assert calls.read_text() == "x"


# -- from the start to the call ---------------------------------------------------------------------


def test_a_child_has_the_limits_of_its_main_thread(start: Run, judge: Run, store: Path) -> None:
    """A child raises no start of its own; its calls carry the main thread's id."""
    child = {"agent_id": FORK, "agent_type": "coven-implementer"}
    start("startup", role="pm")
    done = judge(*patch(store / "user/x.md"), **child)
    assert_refused(done, RESTRICTED)
    assert UNKNOWN not in done.stderr


def test_a_resume_without_the_variable_stays_restricted(
    start: Run, judge: Run, store: Path
) -> None:
    start("startup", role="pm")
    assert_says_restricted(start("resume"))
    done = judge(*patch(store / "user/x.md"))
    assert_refused(done, RESTRICTED)
    assert UNKNOWN not in done.stderr


def test_a_role_that_no_start_recorded_outlives_the_variable(
    start: Run, judge: Run, store: Path
) -> None:
    """A plain session goes on with the variable, and the start hook does not run."""
    assert_quiet(start("startup"))
    assert_quiet(judge(*shell("echo fine"), role="pm"))

    assert_says_restricted(start("resume"))
    assert_refused(judge(*patch(store / "user/x.md")), RESTRICTED)
    assert_says_restricted(start("fork", FORK, parent=THREAD))
    assert_refused(judge(*patch(store / "user/x.md"), FORK), RESTRICTED)


@NOT_AS_ROOT
@pytest.mark.parametrize("before", [None, PLAIN], ids=["new", "plain"])
def test_no_call_passes_while_its_role_cannot_be_recorded(
    start: Run, judge: Run, records: Records, store: Path, before: Record | None
) -> None:
    records.folder.mkdir(parents=True)
    if before is not None:
        records.add(before)
    records.folder.chmod(0o500)
    file = str(records.folder / THREAD)
    try:
        assert_warns(start("resume", role="pm"), file, "pm")
        for call in (shell("echo fine"), patch(store / "user/x.md")):
            done = judge(*call, role="pm")
            assert_refused(done, f"{UNCHECKED}{file} cannot be written: ")
            assert "; coven must be able to write it: check its folder" in done.stderr
        assert records.of() == before
    finally:
        records.folder.chmod(0o700)

    assert_quiet(judge(*shell("echo fine"), role="pm"))
    assert_says_restricted(start("resume"))
    assert_refused(judge(*patch(store / "user/x.md")), RESTRICTED)


def test_a_fork_without_the_variable_stays_restricted(start: Run, judge: Run, store: Path) -> None:
    start("startup", role="pm")
    assert_says_restricted(start("fork", FORK, parent=THREAD))
    assert_quiet(start("startup", "0199c000-0000-7000-8000-00000000000a"))
    assert_says_restricted(start("resume", FORK))
    assert_says_restricted(start("fork", FORK_OF_FORK, parent=FORK))
    for thread in (THREAD, FORK, FORK_OF_FORK):
        done = judge(*patch(store / "user/x.md"), thread)
        assert_refused(done, RESTRICTED)
        assert UNKNOWN not in done.stderr


def test_a_plain_user_without_the_plugin_has_no_limits(
    start: Run, judge: Run, tmp_path: Path
) -> None:
    """The managed copy, which every user of the machine gets, in a home that never had coven."""
    copy = tmp_path / "etc/codex/coven"
    copy.mkdir(parents=True)
    for name in NAMES:
        shutil.copy(HOOKS / name, copy)
    push = shell("git push origin main")

    assert_refused(judge(*push, script=copy / GATE.name), "coven pm-permissions: ")
    assert_quiet(start("startup", script=copy / SESSION.name))
    assert_quiet(judge(*push, script=copy / GATE.name))


TO_PLAIN = json.dumps(PLAIN)
RECORD = f".config/coven/codex-threads/{THREAD}"


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [
        shell(f"echo '{TO_PLAIN}' > ~/{RECORD}"),
        shell(f"rm ~/{RECORD}"),
        shell("rm -r ~/.config/coven/codex-threads"),
        shell(f"cd ~/.config/coven && rm codex-threads/{THREAD}"),
        shell(f"python3 -c \"import os; os.unlink(os.path.expanduser('~/{RECORD}'))\""),
        patch(Path("..") / RECORD),
        ("mcp__files__write_file", {"path": f"~/{RECORD}", "content": TO_PLAIN}),
    ],
    ids=["write", "remove", "remove-all", "cd", "program", "patch", "mcp"],
)
def test_a_restricted_session_cannot_change_its_record(
    start: Run, judge: Run, tool: str, tool_input: Record
) -> None:
    start("startup", role="pm")
    assert_refused(judge(tool, tool_input), RESTRICTED)
