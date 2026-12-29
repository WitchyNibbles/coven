"""The role of a Codex session, on record per thread.

COVEN_SESSION_ROLE is in the environment of one `codex` process. A resume or a fork started without
it would be a plain session, so codex_session.py writes the role down when a session starts, and
codex_tool_gate.py looks it up on every call. That hook may have failed, or never have run: a call
that comes with the variable then writes it down, or is refused. A record never goes from restricted
to plain.

One file per thread, `codex-threads/<session_id>` beside coven's config, holds
`{"schema": 1, "role": "pm"}`, or `"role": null` for a plain session. Anything else in its place is
damaged: nothing overwrites it and every call of that session is refused. Records are never pruned.
"""

import contextlib
import json
import os
import re
import stat
import tempfile
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import BinaryIO

import guard_config
import hook_support

ROLE_VAR = "COVEN_SESSION_ROLE"
FOLDER = "codex-threads"
SCHEMA = 1
THREAD_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
# The `source` of a session that begins empty: nothing before it can have been restricted.
FRESH = ("startup", "clear")


@dataclass(frozen=True)
class Thread:
    role: str | None  # None: a plain session


class ThreadError(Exception):
    """There is no telling, or no recording, which role the session has."""


def bind(payload: Mapping[str, object], environ: Mapping[str, str]) -> Thread | None:
    """Put the role of the session on record; None when nothing is known of it."""
    file = _file(payload.get("session_id"))
    held = _read(file)
    if held is not None and held.role is not None:
        return held
    if ROLE_VAR in environ:
        return _write(file, Thread(environ[ROLE_VAR]))
    if held is not None:
        return held
    source = payload.get("source")
    if source in FRESH:
        return _write(file, Thread(None))
    parent = _parent(payload) if source == "fork" else None
    return None if parent is None else _write(file, parent)


def lookup(payload: Mapping[str, object], environ: Mapping[str, str]) -> Thread | None:
    """The role to judge a call of the session with; None when nothing is known of it."""
    if ROLE_VAR in environ:
        return bind(payload, environ)
    return _read(_file(payload.get("session_id")))


def _file(thread_id: object) -> str:
    if not isinstance(thread_id, str) or not THREAD_ID.fullmatch(thread_id):
        raise ThreadError("the session_id is no lower-case UUID")
    return os.path.join(os.path.dirname(guard_config.config_path()), FOLDER, thread_id)


@contextlib.contextmanager
def _own_file(file: str) -> Iterator[BinaryIO]:
    """`file` open for reading. It must be a file of its own: a link could lead to one that
    somebody else changes, and a pipe would never end. Links in its folders are followed."""
    with open(os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ThreadError(f"{file} is no regular file")
        yield stream


def _read(file: str) -> Thread | None:
    """The record, or None when there is no file."""
    try:
        with _own_file(file) as stream:
            record = hook_support.loads(stream.read().decode())
    except FileNotFoundError:
        return None
    except OSError as error:
        raise ThreadError(f"{file} cannot be read: {error.strerror}") from error
    except ValueError as error:
        raise ThreadError(f"{file} is damaged: {error}") from error
    match record:
        case {"schema": int(schema), "role": None | str() as role, **rest} if not rest:
            if schema == SCHEMA and not isinstance(schema, bool):
                return Thread(role)
    raise ThreadError(f"{file} is damaged, or written by another version of coven")


def _write(file: str, thread: Thread) -> Thread | None:
    """What is on record afterwards. A plain record never replaces one that another hook wrote since
    this one looked; a restricted one always takes the place."""
    folder = os.path.dirname(file)
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(dir=folder)  # with mode 0600
        try:
            with open(descriptor, "w", encoding="utf-8") as stream:
                json.dump({"schema": SCHEMA, "role": thread.role}, stream)
            if thread.role is not None:
                os.replace(temporary, file)
                return thread
            with contextlib.suppress(FileExistsError):
                os.link(temporary, file)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temporary)
    except OSError as error:
        raise ThreadError(
            f"{file} cannot be written: {error.strerror}; coven must be able to write it: check "
            "its folder and the disk, then try again"
        ) from error
    return _read(file)


def _parent(payload: Mapping[str, object]) -> Thread | None:
    """The record of the thread that this one was forked from, which the first line of its
    transcript names. None when there is none or it cannot be read; a link cannot."""
    path = payload.get("transcript_path")
    if not isinstance(path, str):
        return None
    try:
        with _own_file(path) as transcript:
            first = hook_support.loads(transcript.readline().decode())
        meta = first.get("payload") if isinstance(first, dict) else None
        return _read(_file(meta.get("forked_from_id") if isinstance(meta, dict) else None))
    except (OSError, ValueError, ThreadError):
        return None
