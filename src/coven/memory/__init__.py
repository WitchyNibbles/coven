"""The shared memory store: `coven memory init`, `sync`, `adopt` and `search`."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from coven.config import load_config
from coven.errors import warn
from coven.memory import adopt, search, store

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


def run_sync(_args: argparse.Namespace) -> int:
    path = _store_path(None)
    for line in store.sync_store(path):
        print(line)
    return 0


def register(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "memory", help="create, sync, adopt or search the shared memory store"
    )
    commands = parser.add_subparsers(dest="memory_command", required=True, metavar="COMMAND")
    init = commands.add_parser("init", help="create the store (a git repo) and install its hook")
    init.add_argument("--path", help="the store's folder (default: memory_path of the config)")
    init.add_argument("--remote", help="a private git remote to set as origin")
    init.set_defaults(handler=run_init)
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
