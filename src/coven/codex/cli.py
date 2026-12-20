"""Native Codex installation commands."""

from __future__ import annotations

import argparse
from typing import Any

from coven.codex import setup


def _setup(args: argparse.Namespace) -> int:
    return setup.setup(yes=args.yes, undo=args.undo)


def _doctor(_args: argparse.Namespace) -> int:
    return setup.doctor()


def register(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "codex", help="set up and check native Codex development content"
    )
    commands = parser.add_subparsers(dest="codex_command", required=True, metavar="COMMAND")
    configure = commands.add_parser(
        "setup", help="install or undo native Codex development content"
    )
    configure.add_argument("--yes", action="store_true", help="apply the requested changes")
    configure.add_argument("--undo", action="store_true", help="remove Coven-owned content")
    configure.set_defaults(handler=_setup)
    doctor = commands.add_parser("doctor", help="check the native plugin and roles")
    doctor.set_defaults(handler=_doctor)
