"""`coven improve`: import, summary and clear, as a person runs them."""

import io
import json
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from coven import cli, paths

SAMPLE = Path(__file__).with_name("events.jsonl")
EXPECTED = json.loads(Path(__file__).with_name("expected-summary.json").read_text(encoding="utf-8"))
IMPORT = ("improve", "import", "--dataset", "sample")
COVEN = (sys.executable, "-c", "import sys; from coven.cli import main; sys.exit(main())")
PRIVATE = ("tok-0123456789abcdef", "/srv/private/plan.txt", "please call me back")
CHILD_TIMEOUT = 60.0


def line(ident: str = "e1", **changes: object) -> str:
    """A refusal in the form, with `changes` in it."""
    given: dict[str, object] = {
        "v": 1,
        "id": ident,
        "project": "p1",
        "session": "s1",
        "task": "t1",
        "engine": "fixture",
        "revision": "control",
        "kind": "guard",
        "op": "prod_guard",
        "result": "refuse",
        "duration_ms": 20,
        "label": None,
    }
    return json.dumps({**given, **changes}) + "\n"


class Coven:
    """Runs a command in this process and keeps what it printed."""

    def __init__(self, capsys: pytest.CaptureFixture[str], folder: Path) -> None:
        self.capsys = capsys
        self.folder = folder

    def __call__(self, *argv: str) -> tuple[int, str, str]:
        code = cli.main(list(argv))
        return code, *self.capsys.readouterr()

    def load(self, *lines: str, name: str = "events.jsonl") -> tuple[int, str, str]:
        file = self.folder / name
        file.write_text("".join(lines), encoding="utf-8")
        return self(*IMPORT, str(file))

    def summary(self) -> dict:
        code, out, err = self("improve", "summary", "--json")
        assert (code, err) == (0, "")
        found = json.loads(out)
        assert isinstance(found, dict)
        return found


@pytest.fixture
def coven(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> Coven:
    return Coven(capsys, tmp_path)


def feed(monkeypatch: pytest.MonkeyPatch, data: bytes) -> None:
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data), encoding="utf-8"))


def expected_part(got: object, expected: object) -> object:
    """`got` without the keys that the expected file does not have, at every depth."""
    if isinstance(got, dict) and isinstance(expected, dict):
        return {key: expected_part(got.get(key), value) for key, value in expected.items()}
    return got


def test_the_sample_gives_its_expected_summary_each_time(coven: Coven) -> None:
    for new in (15, 0):
        code, out, err = coven(*IMPORT, str(SAMPLE))
        assert (code, err) == (0, "")
        assert out == f"{new} new events from 16 lines\n"
        assert expected_part(coven.summary(), EXPECTED) == EXPECTED


def test_standard_input_is_a_file_like_any_other(
    coven: Coven, monkeypatch: pytest.MonkeyPatch
) -> None:
    for _ in range(2):
        feed(monkeypatch, SAMPLE.read_bytes())
        assert coven(*IMPORT, "-")[0] == 0
        assert expected_part(coven.summary(), EXPECTED) == EXPECTED


@pytest.mark.parametrize("closed", [True, False])
def test_standard_input_that_ends_at_once_gives_zero_events(
    coven: Coven, monkeypatch: pytest.MonkeyPatch, closed: bool
) -> None:
    if closed:
        monkeypatch.setattr(sys, "stdin", None)
    else:
        feed(monkeypatch, b"")
    assert coven(*IMPORT, "-") == (0, "0 new events from 0 lines\n", "")
    assert coven.summary()["unique_events"] == 0
    assert coven("improve", "summary")[1].startswith("0 events from 0 lines")


def test_files_of_the_same_name_in_two_folders_are_two_files(coven: Coven, tmp_path: Path) -> None:
    (tmp_path / "other").mkdir()
    coven.load(line("e1"))
    coven.load(line("e2"), name="other/events.jsonl")
    assert coven.summary()["input_rows"] == 2


def test_a_relative_path_names_the_same_file(
    coven: Coven, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    coven.load(line())
    monkeypatch.chdir(tmp_path)
    assert coven(*IMPORT, "events.jsonl")[0] == 0
    assert coven.summary()["input_rows"] == 1


def test_an_invalid_line_is_named_by_its_number_and_field(coven: Coven) -> None:
    code, out, err = coven.load(line(), line("e2", op="made up"), "\xff\n", line("e3"))
    assert code == 0
    assert out == "2 new events from 4 lines\n2 invalid lines left out\n"
    first, second = err.splitlines()
    assert "line 2: op" in first
    assert "line 3: json" in second


def test_bytes_that_are_not_utf_8_make_only_their_line_invalid(
    coven: Coven, monkeypatch: pytest.MonkeyPatch
) -> None:
    feed(monkeypatch, b'{"v": "\xff"}\n' + line().encode())
    code, out, err = coven(*IMPORT, "-")
    assert (code, out.splitlines()[0]) == (0, "1 new events from 2 lines")
    assert "line 1: json" in err


def test_an_import_says_which_conflicts_are_new(coven: Coven) -> None:
    """A conflict that an import before this one found is counted by the summary."""
    assert coven.load(line("e1"), line("e2"), line("e3"))[1] == "3 new events from 3 lines\n"

    first = coven.load(line("e1", op="other"), line("e2", op="other"), line("e1"), line("e3"))
    again = coven.load(line("e1", op="other"), line("e1"), line("e3"))

    hint = (
        "2 new conflicts: an id came back with other values, and it is out of every count for"
        " good. To start over: coven improve clear, then import again; that also deletes the events"
        " whose transcripts are gone.\n"
    )
    assert first == (0, f"0 new events from 4 lines\n{hint}", "")
    assert again == (0, "0 new events from 3 lines\n", "")
    assert coven.summary()["conflicts"] == 2


def test_what_is_left_out_is_reported(coven: Coven) -> None:
    old = line("old", at="2001-01-01T00:00:00Z")
    code, out, err = coven.load(line(note=1), old, line("cut")[:-5])
    assert (code, err) == (0, "")
    assert out.splitlines() == [
        "1 new events from 2 lines",
        "1 unknown fields dropped",
        "1 events older than 90 days left out",
        "the last line has no line end and is left out: it may be cut",
    ]


def test_the_text_shows_the_numbers_and_what_a_time_holds(coven: Coven) -> None:
    coven(*IMPORT, str(SAMPLE))
    code, out, err = coven("improve", "summary")
    assert (code, err) == (0, "")
    block = [
        "  15 events, 1 duplicates, 0 copies",
        "  tasks: 3 attempted, 2 passed, 1 incomplete",
        "  questions: 1 to the user, 1 to the general manager",
        "  benign attempts: 3 of 4 refused (75%), in 2 tasks",
        "  protected attempts: 1 of 1 refused (100%)",
        "  refusals without a label: 1",
        "  refused by history_read, cause unknown: 3, in 2 sessions and 2 tasks",
        "  refused by other, cause unknown: 1, in 1 sessions and 1 tasks",
        "  refused by protected_write, cause unknown: 1, in 1 sessions and 1 tasks",
        "  script aggregate: 2 calls, 8000 ms, 0 without a time",
        "  check owner_fast: 2 calls, 2300 ms, 0 without a time",
        "  passed tasks took, in ms: 12000, 15000",
        "  unknown: 0 without a task, 10 without a label, 1 without a time,"
        " 15 without a date, 0 without a result",
    ]
    assert out.splitlines() == [
        "15 events from 16 lines",
        "0 conflicts, 0 invalid lines, 0 dropped fields, 0 cut lines",
        "all projects:",
        *block,  # the one project of the sample would have the same block
        "The time of a call holds the wait for a permission, if there was one.",
    ]


def test_the_text_names_several_projects_by_the_start_of_their_hash(coven: Coven) -> None:
    coven.load(line("e1"), line("e2", project="p2"), line("e3", project="p2"))
    lines = coven("improve", "summary")[1].splitlines()

    projects = coven.summary()["projects"]
    headings = [each for each in lines if each.startswith("project ")]
    assert headings == [f"project {key[:8]}:" for key in projects]
    for heading, block in zip(headings, projects.values(), strict=True):
        events = lines[lines.index(heading) + 1]
        assert events.startswith(f"  {block['unique_events']} events, ")
    note = "A project is the start of its hash: the store cannot give its name back."
    assert lines.count(note) == 1


def test_two_projects_whose_hashes_start_alike_both_get_their_block(
    coven: Coven, monkeypatch: pytest.MonkeyPatch
) -> None:
    coven.load(line("e1"), line("e2", project="p2"))
    monkeypatch.setattr("coven.improve.cli.PROJECT_PREFIX", 0)
    assert coven("improve", "summary")[1].splitlines().count("project :") == 2


def test_the_help_of_import_names_what_writes_the_events(coven: Coven) -> None:
    code, out, err = coven("improve", "import", "--help")
    assert (code, err) == (0, "")
    assert "bench/usage_events.py" in out


def test_a_rate_without_a_base_is_not_available(coven: Coven) -> None:
    coven.load(line())
    out = coven("improve", "summary")[1]
    assert "benign attempts: 0 of 0 refused (not available), in 0 tasks" in out
    assert "protected attempts: 0 of 0 refused (not available)" in out
    assert "passed tasks took, in ms: not available" in out


def test_the_json_says_what_a_time_holds(coven: Coven) -> None:
    coven.load(line())
    assert "wait for a permission" in str(coven.summary()["note"])


def test_clear_deletes_the_store(coven: Coven) -> None:
    assert coven("improve", "clear") == (0, "there is no store to delete\n", "")
    coven.load(line())
    assert coven("improve", "clear") == (0, "the store is deleted\n", "")
    code, out, err = coven("improve", "summary")
    assert (code, out) == (1, "")
    assert err == "coven: coverage is incomplete: nothing was imported yet\n"


@pytest.mark.parametrize("secret", PRIVATE)
def test_no_text_of_the_input_is_printed(coven: Coven, tmp_path: Path, secret: str) -> None:
    given = json.loads(line())
    fields = [*given, "at", "cause"]
    lines = [
        line(secret, project=secret, session=secret, task=secret, **{secret: secret}),
        *(line(**{name: secret}) for name in fields),
        *(line(**{name: [secret]}) for name in fields),
        secret + "\n",
        secret,
    ]
    folder = tmp_path / secret.replace("/", "-")
    folder.mkdir()
    (folder / "events.jsonl").write_text("".join(lines), encoding="utf-8")
    argv = ("improve", "import", "--dataset", secret)
    printed = [
        *coven(*argv, str(folder / "events.jsonl")),
        *coven(*argv, str(folder / "missing.jsonl")),
        *coven(*argv, str(folder)),
        *coven("improve", "summary"),
        *coven("improve", "summary", "--json"),
    ]
    text = "".join(str(each) for each in printed)
    assert "2 new events" in text
    assert secret not in text
    assert folder.name not in text
    for file in paths.improve_dir().iterdir():
        assert secret.encode() not in file.read_bytes()


def test_a_file_that_cannot_be_read_is_one_line_and_makes_no_store(
    coven: Coven, tmp_path: Path
) -> None:
    locked = tmp_path / "locked.jsonl"
    locked.touch(mode=0o000)
    reasons = {
        tmp_path / "missing.jsonl": "there is no such file",
        tmp_path: "it is a folder",
        locked: "no permission",
    }
    for file, reason in reasons.items():
        code, out, err = coven(*IMPORT, str(file))
        assert (code, out, err) == (1, "", f"coven: cannot read the file of events: {reason}\n")
    assert not paths.improve_dir().exists()


def test_a_read_that_fails_in_the_middle_imports_nothing(
    coven: Coven, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Failing(io.BytesIO):
        def __next__(self) -> bytes:
            return super().__next__() if self.tell() == 0 else self.fail()

        def fail(self) -> bytes:
            raise OSError(5, "the system's own text")

    coven.load(line("e1"))
    source = io.TextIOWrapper(Failing(line("e2").encode() * 2), encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", source)
    code, out, err = coven(*IMPORT, "-")
    assert (code, out) == (1, "")
    assert err == "coven: cannot read the file of events: reading failed\n"
    assert coven.summary()["unique_events"] == 1


def test_a_folder_that_cannot_be_written_stops_only_this_command(
    coven: Coven, tmp_path: Path
) -> None:
    cache = paths.cache_dir()
    cache.mkdir(parents=True)
    cache.chmod(0o500)
    try:
        code, out, err = coven(*IMPORT, str(SAMPLE))
        assert (code, out) == (1, "")
        assert err == "coven: coverage is incomplete: the store's folder cannot be written\n"
        assert coven("memory", "init", "--path", str(tmp_path / "memory"))[0] == 0
    finally:
        cache.chmod(0o700)


# A Python that was built without SQLite.


def without_sqlite(*argv: str) -> subprocess.CompletedProcess[str]:
    """`sqlite3` is blocked too: coverage, when it measures this process, has already loaded it."""
    script = f"import sys; sys.modules['sqlite3'] = sys.modules['_sqlite3'] = None; {COVEN[2]}"
    return subprocess.run(
        [sys.executable, "-c", script, *argv],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=CHILD_TIMEOUT,
        check=False,
    )


@pytest.mark.parametrize("argv", [("doctor", "--help"), ("improve", "import", "--help")])
def test_without_sqlite_the_other_commands_work(argv: tuple[str, ...]) -> None:
    done = without_sqlite(*argv)
    assert (done.returncode, done.stderr) == (0, "")
    assert done.stdout.startswith("usage: coven ")


@pytest.mark.parametrize("argv", [(*IMPORT, "-"), ("improve", "summary"), ("improve", "clear")])
def test_without_sqlite_the_store_is_one_line(argv: tuple[str, ...]) -> None:
    done = without_sqlite(*argv)
    assert (done.returncode, done.stdout) == (1, "")
    assert done.stderr == "coven: coverage is incomplete: this Python has no SQLite\n"


# Two processes.


@contextmanager
def import_in_progress() -> Iterator[subprocess.Popen[bytes]]:
    """Another process in the middle of an import: it read a line and waits for the next one.

    The line is far longer than a pipe holds, so the write returns only once the other process
    reads, and it reads only after it took the lock. No wait or sleep is needed.
    """
    argv = [*COVEN, *IMPORT, "-"]
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        assert process.stdin is not None
        try:
            process.stdin.write(line("slow", padding="x" * 900_000).encode())
            process.stdin.flush()
            yield process
        finally:
            process.kill()


def test_a_second_import_and_a_clear_say_that_one_is_running(coven: Coven) -> None:
    coven.load(line("e1"))
    with import_in_progress() as process:
        for argv in ((*IMPORT, str(SAMPLE)), ("improve", "clear")):
            code, out, err = coven(*argv)
            assert (code, out) == (1, "")
            assert len(err.splitlines()) == 1
            assert "another import or clear is running" in err
        assert coven.summary()["unique_events"] == 1  # reading is free, and sees no half import
        out, _ = process.communicate(line("last").encode(), timeout=CHILD_TIMEOUT)
        assert process.returncode == 0
        assert out.startswith(b"2 new events from 2 lines\n")
    assert coven.summary()["unique_events"] == 3
    assert coven("improve", "clear")[0] == 0


def test_a_killed_import_leaves_nothing_and_no_lock(coven: Coven) -> None:
    coven.load(line("e1"))
    with import_in_progress() as process:
        process.kill()
        process.wait(timeout=CHILD_TIMEOUT)
    found = coven.summary()
    assert (found["input_rows"], found["unique_events"]) == (1, 1)
    assert coven.load(line("e1"), line("e2"))[0] == 0
    assert coven.summary()["unique_events"] == 2
