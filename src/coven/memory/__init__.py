"""The shared memory store: `coven memory init`, `save`, `sync`, `adopt` and `search`."""

from __future__ import annotations

import argparse
import contextlib
import os
import shlex
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from coven.codex import pinned
from coven.config import load_config
from coven.errors import CovenError, warn
from coven.memory import adopt, save, search, store

SEARCH_DESCRIPTION = (
    "Find the entries of the memory store that hold the words, with the line numbers. "
    "A word that starts with - goes after --, as in: coven memory search -- -force"
)


def _store_path(path: str | None) -> Path:
    return Path(path).expanduser() if path else load_config().memory_path


def run_init(args: argparse.Namespace) -> int:
    path = _store_path(args.path)
    if args.remote and (warning := store.remote_warning(args.remote)):
        warn(warning)
    store.init_store(path, args.remote)
    print(f"memory store ready at {path}")
    return 0


@contextlib.contextmanager
def _naming_the_codex_command(command: str) -> Iterator[None]:
    """A Codex session cannot write the store. Its user's rule lets one command line out, which
    differs per machine, so no skill can hold it: the refusal says it."""
    try:
        yield
    except store.ReadOnlyStore as error:
        coven = pinned.pinned_coven()
        if coven is None:
            raise
        line = shlex.join([*pinned.command_start(coven), "memory", command])
        raise CovenError(f"{error}; in Codex run this with the same arguments: {line}") from error


def run_save(args: argparse.Namespace) -> int:
    source = None if args.source is None else Path(args.source)
    with _naming_the_codex_command("save"):
        save.save(_store_path(None), args.entry, source, args.message, os.environ)
    print(f"{'deleted' if source is None else 'saved'} {args.entry}")
    return 0


def run_sync(_args: argparse.Namespace) -> int:
    path = _store_path(None)
    with _naming_the_codex_command("sync"):
        report = store.sync_store(path)
    for line in report:
        print(line)
    return 0


def register(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "memory", help="create, save to, sync, adopt or search the shared memory store"
    )
    commands = parser.add_subparsers(dest="memory_command", required=True, metavar="COMMAND")
    init = commands.add_parser("init", help="create the store (a git repo) and install its hook")
    init.add_argument("--path", help="the store's folder (default: memory_path of the config)")
    init.add_argument("--remote", help="a private git remote to set as origin")
    init.set_defaults(handler=run_init)
    save_parser = commands.add_parser("save", help="write or delete one entry and commit it")
    save_parser.add_argument(
        "entry",
        help="user/<name>.md or projects/<key>/<name>.md; not user/prod-*.md, "
        "user/coven-autonomy*.md or a *-state.md of a project, which the general manager writes",
    )
    change = save_parser.add_mutually_exclusive_group(required=True)
    change.add_argument(
        "--from", dest="source", metavar="FILE", help="the file that holds the entry's new text"
    )
    change.add_argument("--delete", action="store_true", help="delete the entry")
    save_parser.add_argument(
        "-m",
        dest="message",
        required=True,
        help="the commit message; one that starts with - is written -m=<text>",
    )
    save_parser.set_defaults(handler=run_save)
    sync = commands.add_parser("sync", help="fetch, rebase, rebuild indexes and push")
    sync.set_defaults(handler=run_sync)
    adopt_parser = commands.add_parser(
        "adopt", help="make an existing git memory store coven's store, in place"
    )
    adopt_parser.add_argument("path", help="the existing store's folder")
    adopt_parser.add_argument(
        "--yes", action="store_true", help="adopt it (without this, print the plan only)"
    )
    adopt_parser.set_defaults(handler=adopt.run)
    search_parser = commands.add_parser(
        "search",
        help="find the entries that hold the words, with line numbers (reads only)",
        description=SEARCH_DESCRIPTION,
    )
    search_parser.add_argument(
        "words", nargs="+", metavar="WORD", help="words to find, in any order and any case"
    )
    search_parser.add_argument(
        "--all", action="store_true", help="search every project, not only this one"
    )
    search_parser.set_defaults(handler=search.run)
