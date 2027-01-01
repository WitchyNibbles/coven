"""The private store of events: one SQLite file that counts each event once.

The id decides what counts once. A file is always read whole, in one transaction, and what its last
reading held replaces what the reading before it held. So no place in a file is remembered, and a
rotated, cut or replaced file cannot lose an event or count one twice.

Names are stored as an HMAC with a random key that lives in the store and goes away with it. All
other values come from `coven.improve.events.parse`, which lets only numbers, times and words of
fixed lists through. No message here holds a path, a value or the system's own text.

One writer at a time: `open(create=True)` and `clear` take a lock beside the store before they
touch it, and never wait for it.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import hmac
import os
import secrets
import sqlite3
import stat
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum, auto
from pathlib import Path
from types import TracebackType
from typing import Final, NamedTuple, Self

from coven.errors import CovenError
from coven.improve.events import Event, InvalidEvent, parse

VERSION: Final = 1
KEPT: Final = timedelta(days=90)
MAX_EVENTS = 1_000_000
MAX_PROBLEMS: Final = 5  # the invalid lines that an import names; it counts the others
KEY_BYTES: Final = 32
PRIVATE_FOLDER: Final = 0o700
PRIVATE_FILE: Final = 0o600
OTHER_USERS: Final = 0o077
EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
UNKNOWN: Final = "unknown"
SIDE_FILES: Final = ("-journal", "-wal", "-shm")  # what SQLite puts beside its file

SCHEMA: Final = (
    "CREATE TABLE secret (key BLOB NOT NULL)",
    """CREATE TABLE files (
        n INTEGER PRIMARY KEY, dataset BLOB NOT NULL, name BLOB NOT NULL,
        lines INTEGER NOT NULL DEFAULT 0, invalid INTEGER NOT NULL DEFAULT 0,
        dropped INTEGER NOT NULL DEFAULT 0, cut INTEGER NOT NULL DEFAULT 0,
        UNIQUE (dataset, name))""",
    """CREATE TABLE events (
        n INTEGER PRIMARY KEY, dataset BLOB NOT NULL, id BLOB NOT NULL,
        project BLOB NOT NULL, session BLOB NOT NULL, task BLOB,
        at INTEGER, engine TEXT NOT NULL, revision TEXT, kind TEXT NOT NULL, op TEXT NOT NULL,
        cause TEXT, label TEXT, result TEXT NOT NULL, duration_ms INTEGER,
        UNIQUE (dataset, id))""",
    # How often the last reading of a file held an event: as it is stored, and from another place.
    """CREATE TABLE sightings (
        event INTEGER NOT NULL REFERENCES events ON DELETE CASCADE,
        file INTEGER NOT NULL REFERENCES files ON DELETE CASCADE,
        same INTEGER NOT NULL, copies INTEGER NOT NULL,
        PRIMARY KEY (event, file)) WITHOUT ROWID""",
    "CREATE TABLE conflicts (dataset BLOB, id BLOB, PRIMARY KEY (dataset, id)) WITHOUT ROWID",
)

SQLITE_REASONS: Final = {
    sqlite3.SQLITE_BUSY: "another process is using the store; run this again",
    sqlite3.SQLITE_LOCKED: "another process is using the store; run this again",
    sqlite3.SQLITE_READONLY: "the store cannot be written",
    sqlite3.SQLITE_CANTOPEN: "the store cannot be opened",
    sqlite3.SQLITE_PERM: "the store cannot be opened",
    sqlite3.SQLITE_FULL: "the disk is full",
    sqlite3.SQLITE_NOTADB: "the file is not a store of this command",
    sqlite3.SQLITE_CORRUPT: "the store is damaged",
}
OS_REASONS: Final = {
    errno.EACCES: "the store's folder cannot be written",
    errno.EPERM: "the store's folder cannot be written",
    errno.EROFS: "the store's folder cannot be written",
    errno.ENOSPC: "the disk is full",
    errno.ELOOP: "a link is in the place of the store",
}


class StoreError(CovenError):
    """The store cannot be read or written, so what it says is not everything that happened."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"coverage is incomplete: {reason}")


@dataclass(frozen=True, slots=True)
class Problem:
    """An invalid line: its number in the file, from 1, and the field that made it invalid."""

    line: int
    field: str


@dataclass(slots=True)
class Added:
    """What one import read. `problems` holds the first `MAX_PROBLEMS` invalid lines."""

    input_rows: int = 0
    new_events: int = 0
    new_conflicts: int = 0  # the ids that this import took out of every count
    invalid_rows: int = 0
    dropped_fields: int = 0
    cut_lines: int = 0
    expired_rows: int = 0
    problems: list[Problem] = field(default_factory=list)


@dataclass(slots=True)
class Refusals:
    refusals: int
    sessions: int
    tasks: int


@dataclass(slots=True)
class GuardCounts:
    benign_attempts: int = 0
    benign_refusals: int = 0
    distinct_tasks_with_benign_refusal: int = 0
    protected_attempts: int = 0
    protected_refusals: int = 0
    unlabeled_refusals: int = 0
    by_cause: dict[str, dict[str, Refusals]] = field(default_factory=dict)


@dataclass(slots=True)
class OpTime:
    """`total_ms` leaves out the `without_time` events whose time is unknown."""

    count: int = 0
    total_ms: int = 0
    without_time: int = 0


@dataclass(slots=True)
class Completeness:
    """Events that do not say something. The time is how long it took, the date is when."""

    without_task: int = 0
    without_label: int = 0
    without_time: int = 0
    without_date: int = 0
    unknown_result: int = 0


@dataclass
class Block:
    """The numbers of a set of events: of one project, or of all."""

    unique_events: int = 0
    duplicates: int = 0
    copies: int = 0
    attempted_tasks: int = 0
    independently_passed: int = 0
    incomplete: int = 0
    user_questions: int = 0
    gm_questions: int = 0
    guard: GuardCounts = field(default_factory=GuardCounts)
    script: dict[str, OpTime] = field(default_factory=dict)
    check: dict[str, OpTime] = field(default_factory=dict)
    completed_task_durations_ms: list[int] = field(default_factory=list)
    completeness: Completeness = field(default_factory=Completeness)


@dataclass
class Summary(Block):
    """All events, what the last reading of each file held, and a block for each project's hash."""

    input_rows: int = 0
    conflicts: int = 0
    invalid_rows: int = 0
    dropped_fields: int = 0
    cut_lines: int = 0
    projects: dict[str, Block] = field(default_factory=dict)


class _Relation(Enum):
    """What an event is to the stored one with its id."""

    SAME = auto()
    COPY = auto()  # of another project, session or task
    CONFLICT = auto()


class _Values(NamedTuple):
    """An event as it is stored, without its id."""

    place: tuple[bytes, bytes, bytes | None]
    nature: tuple[int | None, str, str | None, str, str, str | None, str | None]
    result: str
    duration_ms: int | None

    def relation_of(self, other: _Values) -> _Relation:
        one_is_unknown = (self.result == UNKNOWN) != (other.result == UNKNOWN)
        same_outcome = self[2:] == other[2:]
        if self.nature != other.nature or not (same_outcome or one_is_unknown):
            return _Relation.CONFLICT
        return _Relation.SAME if self.place == other.place else _Relation.COPY


class _Counted(NamedTuple):
    """An event as the summary reads it."""

    project: bytes
    session: bytes
    task: bytes | None
    at: int | None
    kind: str
    op: str
    cause: str | None
    label: str | None
    result: str
    duration_ms: int | None
    same: int
    copies: int


COUNTED_EVENTS: Final = """
    SELECT project, session, task, at, kind, op, cause, label, result, duration_ms,
           TOTAL(same), TOTAL(copies)
    FROM events LEFT JOIN sightings ON sightings.event = events.n GROUP BY events.n"""


class _Tally:
    """Counts events into a block; `finish` writes the numbers that need all of them."""

    def __init__(self, block: Block) -> None:
        self.block = block
        self._attempted: set[tuple[bytes, bytes]] = set()
        self._incomplete: set[tuple[bytes, bytes]] = set()
        self._passed: dict[tuple[bytes, bytes], int | None] = {}
        self._benign_refused: set[tuple[bytes, bytes]] = set()
        self._refused: dict[tuple[str, str], list[_Counted]] = {}

    def add(self, event: _Counted) -> None:
        block = self.block
        block.unique_events += 1
        block.duplicates += max(int(event.same) - 1, 0)
        block.copies += int(event.copies)
        missing = block.completeness
        missing.without_task += event.task is None
        missing.without_label += event.label is None
        missing.without_time += event.duration_ms is None
        missing.without_date += event.at is None
        missing.unknown_result += event.result == UNKNOWN
        if event.kind == "guard":
            self._add_guard(event)
        elif event.kind == "task":
            self._add_task(event)
        elif event.kind == "question":
            block.user_questions += event.op == "user"
            block.gm_questions += event.op == "gm"
        else:
            _add_time(block.script if event.kind == "script" else block.check, event)

    def _add_guard(self, event: _Counted) -> None:
        guard, refused = self.block.guard, event.result == "refuse"
        guard.benign_attempts += event.label == "benign"
        guard.benign_refusals += refused and event.label == "benign"
        guard.protected_attempts += event.label == "protected"
        guard.protected_refusals += refused and event.label == "protected"
        guard.unlabeled_refusals += refused and event.label is None
        if not refused:
            return
        self._refused.setdefault((event.op, event.cause or UNKNOWN), []).append(event)
        if event.label == "benign" and event.task is not None:
            self._benign_refused.add((event.project, event.task))

    def _add_task(self, event: _Counted) -> None:
        if event.task is None:  # of an unknown task nobody can say whether it was counted before
            return
        task = (event.project, event.task)
        self._attempted.add(task)
        if event.result == "incomplete":
            self._incomplete.add(task)
        if event.result == "pass":
            known = [ms for ms in (self._passed.get(task), event.duration_ms) if ms is not None]
            self._passed[task] = max(known, default=None)

    def finish(self) -> None:
        block = self.block
        block.attempted_tasks = len(self._attempted)
        block.independently_passed = len(self._passed)
        block.incomplete = len(self._incomplete - self._passed.keys())
        durations = self._passed.values()
        block.completed_task_durations_ms = sorted(ms for ms in durations if ms is not None)
        block.guard.distinct_tasks_with_benign_refusal = len(self._benign_refused)
        for (op, cause), events in sorted(self._refused.items()):
            block.guard.by_cause.setdefault(op, {})[cause] = Refusals(
                refusals=len(events),
                sessions=len({(event.project, event.session) for event in events}),
                tasks=len({(event.project, event.task) for event in events if event.task}),
            )
        block.script = dict(sorted(block.script.items()))
        block.check = dict(sorted(block.check.items()))


def _add_time(ops: dict[str, OpTime], event: _Counted) -> None:
    time = ops.setdefault(event.op, OpTime())
    time.count += 1
    time.total_ms += event.duration_ms or 0
    time.without_time += event.duration_ms is None


@contextlib.contextmanager
def _as_store_errors() -> Iterator[None]:
    """Turn a failure of the system or of SQLite into a `StoreError` without its text."""
    try:
        yield
    except OSError as error:
        reason = OS_REASONS.get(error.errno or 0, "the store's folder cannot be used")
        raise StoreError(reason) from None
    except sqlite3.Error as error:
        code = getattr(error, "sqlite_errorcode", 0) & 0xFF  # the low byte is the kind of failure
        raise StoreError(SQLITE_REASONS.get(code, "the database failed")) from None


def _exists(place: Path) -> bool:
    """False only when nothing is there, also no link. `os.path.lexists` says False as well when it
    may not look."""
    try:
        os.lstat(place)
    except FileNotFoundError:
        return False
    return True


def _require_private(place: Path, *, folder: bool) -> None:
    """Refuse a link, another user's folder or file, and one that other users may use."""
    what = "the store's folder" if folder else "the store's file"
    info = os.lstat(place)
    if stat.S_ISLNK(info.st_mode):
        raise StoreError(f"{what} is a link")
    if not (stat.S_ISDIR(info.st_mode) if folder else stat.S_ISREG(info.st_mode)):
        raise StoreError(f"something else is in the place of {what}")
    if info.st_uid != os.getuid():
        raise StoreError(f"{what} belongs to another user")
    if stat.S_IMODE(info.st_mode) & OTHER_USERS:
        raise StoreError(f"{what} is open to other users; take their rights away first")


def _lock(path: Path) -> int:
    """The descriptor that holds the writers' lock until it is closed. The file stays: whoever
    deleted it could take the lock away from under another writer."""
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW
    descriptor = os.open(path.with_suffix(".lock"), flags, PRIVATE_FILE)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(descriptor)
        raise StoreError("another import or clear is running; run this one again") from None
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _make_file(path: Path) -> None:
    with contextlib.suppress(FileExistsError):
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, PRIVATE_FILE))


@contextlib.contextmanager
def _transaction(database: sqlite3.Connection) -> Iterator[None]:
    database.execute("BEGIN IMMEDIATE")
    try:
        yield
        database.execute("COMMIT")
    finally:
        if database.in_transaction:
            database.execute("ROLLBACK")


def _require_version(database: sqlite3.Connection, *, create: bool) -> None:
    """Make the tables of a new store, or refuse a file that this version did not write."""
    (version,) = database.execute("PRAGMA user_version").fetchone()
    if version == VERSION:
        return
    if version > VERSION:
        raise StoreError("a later version of coven wrote the store; update coven")
    (tables,) = database.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
    if version != 0 or tables:
        raise StoreError("the file is not a store of this command")
    if not create:
        raise StoreError("nothing was imported yet")
    with _transaction(database):
        for statement in SCHEMA:
            database.execute(statement)
        database.execute("INSERT INTO secret VALUES (?)", (secrets.token_bytes(KEY_BYTES),))
        database.execute(f"PRAGMA user_version = {VERSION}")


def _microseconds(time: datetime) -> int:
    return (time - EPOCH) // timedelta(microseconds=1)


class Store:
    """An open store. Made by `open`; close it, or use it in a `with` block."""

    def __init__(self, database: sqlite3.Connection, key: bytes, lock: int | None) -> None:
        self._database = database
        self._key = key
        self._lock = lock

    @classmethod
    def open(cls, path: Path, *, create: bool) -> Store:
        """Open the store at `path` to read it, or with `create` to add to it as its one writer.

        A `StoreError` says what is wrong: no store yet, another writer, a link, a file of another
        user or one that others may read, or a file that this version cannot read.
        """
        lock = None
        try:
            with _as_store_errors():
                if create:
                    path.parent.mkdir(mode=PRIVATE_FOLDER, parents=True, exist_ok=True)
                elif not _exists(path):
                    raise StoreError("nothing was imported yet")
                _require_private(path.parent, folder=True)
                if create:
                    lock = _lock(path)
                    _make_file(path)
                _require_private(path, folder=False)
                return cls._connect(path, lock)
        except BaseException:
            if lock is not None:
                os.close(lock)
            raise

    @classmethod
    def _connect(cls, path: Path, lock: int | None) -> Store:
        place = f"{path.absolute().as_uri()}?mode=rw"  # never makes a file
        database = sqlite3.connect(place, uri=True, isolation_level=None)
        try:
            database.execute("PRAGMA foreign_keys = ON")
            _require_version(database, create=lock is not None)
            if lock is None:
                database.execute("PRAGMA query_only = ON")
            found = database.execute("SELECT key FROM secret").fetchone()
            if found is None:
                raise StoreError("the store is damaged")
            return cls(database, found[0], lock)
        except BaseException:
            database.close()
            raise

    @staticmethod
    def clear(path: Path) -> bool:
        """Delete the store with its key, also one that cannot be read; False when there is none."""
        with _as_store_errors():
            if not _exists(path.parent):
                return False
            _require_private(path.parent, folder=True)
            lock = _lock(path)
            try:
                # Before the store: a journal without it would be played into the next one.
                for suffix in SIDE_FILES:
                    path.with_name(path.name + suffix).unlink(missing_ok=True)
                existed = _exists(path)
                path.unlink(missing_ok=True)
                return existed
            finally:
                os.close(lock)

    def close(self) -> None:
        self._database.close()
        if self._lock is not None:
            os.close(self._lock)
            self._lock = None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self.close()

    def add(self, dataset: str, file: str, lines: Iterable[str], now: datetime) -> Added:
        """Store the events of a whole file, or nothing of it when anything fails.

        `file` names the file: a later reading of the same name replaces what this one counted.
        Each line keeps its line end, so that a last line without one is known to be cut.
        """
        with _as_store_errors(), _transaction(self._database):
            return _Import(self._database, self._key, dataset, now).read(file, lines)

    def summary(self) -> Summary:
        summary = Summary()
        total, projects = _Tally(summary), dict[bytes, _Tally]()
        with _as_store_errors():
            # One transaction, so that an import cannot end between the two readings.
            self._database.execute("BEGIN")
            try:
                for row in self._database.execute(COUNTED_EVENTS):
                    event = _Counted(*row)
                    total.add(event)
                    if event.project not in projects:
                        projects[event.project] = _Tally(Block())
                    projects[event.project].add(event)
                (
                    summary.input_rows,
                    summary.invalid_rows,
                    summary.dropped_fields,
                    summary.cut_lines,
                ) = self._database.execute(
                    "SELECT COALESCE(SUM(lines), 0), COALESCE(SUM(invalid), 0),"
                    " COALESCE(SUM(dropped), 0), COALESCE(SUM(cut), 0) FROM files"
                ).fetchone()
                (summary.conflicts,) = self._database.execute(
                    "SELECT COUNT(*) FROM conflicts"
                ).fetchone()
            finally:
                if self._database.in_transaction:
                    self._database.execute("ROLLBACK")
        for tally in (total, *projects.values()):
            tally.finish()
        summary.projects = {key.hex(): projects[key].block for key in sorted(projects)}
        return summary


class _Import:
    """One reading of a file, inside the transaction of `Store.add`."""

    def __init__(
        self, database: sqlite3.Connection, key: bytes, dataset: str, now: datetime
    ) -> None:
        self._database = database
        self._key = key
        self._dataset = dataset
        self._dataset_hash = self._hash("dataset", dataset)
        self._oldest = now - KEPT
        self._added = Added()
        self._stored = 0  # the events in the store; `read` starts it

    def _hash(self, *parts: str) -> bytes:
        # A name from the command line may hold bytes that are not UTF-8, as lone surrogates.
        text = "\0".join(parts).encode("utf-8", "surrogatepass")
        return hmac.digest(self._key, text, hashlib.sha256)

    def read(self, name: str, lines: Iterable[str]) -> Added:
        database, added = self._database, self._added
        file = self._start_file(name)
        database.execute("DELETE FROM events WHERE at < ?", (_microseconds(self._oldest),))
        self._stored = self._count("SELECT COUNT(*) FROM events")
        newest = self._count("SELECT COALESCE(MAX(n), 0) FROM events")
        for line in lines:
            if not line.endswith("\n"):
                added.cut_lines += 1
                continue
            added.input_rows += 1
            try:
                parsed = parse(line)
            except InvalidEvent as error:
                added.invalid_rows += 1
                if len(added.problems) < MAX_PROBLEMS:
                    added.problems.append(Problem(added.input_rows, error.field))
                continue
            added.dropped_fields += parsed.dropped_fields
            if parsed.event.at is not None and parsed.event.at < self._oldest:
                added.expired_rows += 1
                continue
            self._add_event(file, parsed.event)
        added.new_events = self._count("SELECT COUNT(*) FROM events WHERE n > ?", newest)
        database.execute(
            "UPDATE files SET lines = ?, invalid = ?, dropped = ?, cut = ? WHERE n = ?",
            (added.input_rows, added.invalid_rows, added.dropped_fields, added.cut_lines, file),
        )
        return added

    def _count(self, query: str, *values: int) -> int:
        return int(self._database.execute(query, values).fetchone()[0])

    def _start_file(self, name: str) -> int:
        """The file's number, with nothing left of its last reading."""
        key = (self._dataset_hash, self._hash("file", name))
        database = self._database
        database.execute("INSERT OR IGNORE INTO files (dataset, name) VALUES (?, ?)", key)
        query = "SELECT n FROM files WHERE dataset = ? AND name = ?"
        number = int(database.execute(query, key).fetchone()[0])
        database.execute("DELETE FROM sightings WHERE file = ?", (number,))
        return number

    def _values(self, event: Event) -> _Values:
        return _Values(
            place=(
                self._hash("project", event.project),
                self._hash("session", event.session),
                None if event.task is None else self._hash("task", event.task),
            ),
            nature=(
                None if event.at is None else _microseconds(event.at),
                event.engine,
                event.revision,
                event.kind,
                event.op,
                event.cause,
                event.label,
            ),
            result=event.result,
            duration_ms=event.duration_ms,
        )

    def _add_event(self, file: int, event: Event) -> None:
        database = self._database
        key = (self._dataset_hash, self._hash("id", self._dataset, event.id))
        conflict = "SELECT 1 FROM conflicts WHERE dataset = ? AND id = ?"
        if database.execute(conflict, key).fetchone():
            return
        new = self._values(event)
        found = database.execute(
            "SELECT n, project, session, task, at, engine, revision, kind, op, cause, label,"
            " result, duration_ms FROM events WHERE dataset = ? AND id = ?",
            key,
        ).fetchone()
        if found is None:
            self._see(file, self._insert(key, new), _Relation.SAME)
            return
        number, stored = found[0], _Values(found[1:4], found[4:11], found[11], found[12])
        relation = stored.relation_of(new)
        if relation is _Relation.CONFLICT:
            database.execute("DELETE FROM events WHERE n = ?", (number,))
            database.execute("INSERT INTO conflicts VALUES (?, ?)", key)
            self._stored -= 1
            self._added.new_conflicts += 1
            return
        if stored.result == UNKNOWN and new.result != UNKNOWN:
            database.execute(
                "UPDATE events SET result = ?, duration_ms = ? WHERE n = ?",
                (new.result, new.duration_ms, number),
            )
        self._see(file, number, relation)

    def _insert(self, key: tuple[bytes, bytes], new: _Values) -> int:
        if self._stored >= MAX_EVENTS:
            raise StoreError(
                f"the store would hold more than {MAX_EVENTS} events; nothing of the file is in it"
            )
        self._stored += 1
        done = self._database.execute(
            "INSERT INTO events (dataset, id, project, session, task, at, engine, revision, kind,"
            " op, cause, label, result, duration_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " ?, ?) RETURNING n",
            (*key, *new.place, *new.nature, new.result, new.duration_ms),
        )
        return int(done.fetchone()[0])

    def _see(self, file: int, event: int, relation: _Relation) -> None:
        copies = int(relation is _Relation.COPY)
        self._database.execute(
            "INSERT INTO sightings (event, file, same, copies) VALUES (?, ?, ?, ?) ON CONFLICT"
            " DO UPDATE SET same = same + excluded.same, copies = copies + excluded.copies",
            (event, file, 1 - copies, copies),
        )
