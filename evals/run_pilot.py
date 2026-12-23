"""The commands of the adaptive pilot; `evals/README.md` says in which order to run them.

`preflight`, `plan`, `score` and `report` cost nothing. `login-check` and `run` spend money.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from pilot import campaign
from pilot.box import BoxError
from pilot.campaign import NotKept
from pilot.ledger import Refused
from pilot.login import login_check
from pilot.play import FAULTS
from pilot.preflight import Check, run_preflight
from pilot.results import score_campaign, write_report
from scratch import SetupError, UsageError, exit_on_signal

OK, FAILED, REFUSED, INTERRUPTED = 0, 1, 2, 130


def _print_checks(checks: Sequence[Check]) -> None:
    for check in checks:
        print(f"{'pass' if check.passed else 'fail'}: {check.name}")


def _preflight(_args: argparse.Namespace) -> int:
    state = campaign.state_folder()
    checks = run_preflight(state, campaign.files_to_prove(state))
    _print_checks(checks)
    return OK if all(check.passed for check in checks) else FAILED


def _plan(args: argparse.Namespace) -> int:
    checks, order = campaign.plan(campaign.state_folder(), campaign.config(), args.seed)
    _print_checks(checks)
    for number, cell in enumerate(order, start=1):
        print(f"{number}. {cell.name}")
    return OK if order else FAILED


def _login_check(args: argparse.Namespace) -> int:
    why = login_check(campaign.state_folder(), campaign.config(), args.token_file, again=args.again)
    print(f"the login check failed: {why}" if why else "the login check passed")
    return FAILED if why else OK


def _run(args: argparse.Namespace) -> int:
    runs = campaign.run_cells(
        campaign.state_folder(), campaign.config(), args.cells, args.token_file
    )
    played = 0
    for name, outcome in runs:
        played += 1
        print(f"{name}: {outcome.end}", flush=True)
        if outcome.end == "stopped":
            return INTERRUPTED
        if outcome.end in FAULTS:
            print(f"stopped after a fault: {outcome.facts.get('reason', 'no reason was given')}")
            return FAILED
    if not played:
        print("all cells of the plan were started")
    return OK


def _score(_args: argparse.Namespace) -> int:
    for line in score_campaign(campaign.state_folder(), campaign.config()):
        print(line)
    return OK


def _report(args: argparse.Namespace) -> int:
    for line in write_report(campaign.state_folder(), campaign.config(), args.out):
        print(line)
    return OK


def _positive(text: str) -> int:
    number = int(text)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="run_pilot.py", description=__doc__)
    commands = parser.add_subparsers(required=True)

    preflight = commands.add_parser("preflight", help="prove the box and the CLI, for free")
    preflight.set_defaults(command=_preflight)

    plan = commands.add_parser("plan", help="freeze the files, preflight them, set the order")
    plan.add_argument("--seed", type=int, required=True)
    plan.set_defaults(command=_plan)

    login = commands.add_parser("login-check", help="one paid message before the first run")
    login.add_argument("--again", action="store_true", help="only with the user's yes")
    login.add_argument("--token-file", type=Path)
    login.set_defaults(command=_login_check)

    run = commands.add_parser("run", help="play the next cells; paid")
    run.add_argument("--cells", type=_positive, default=1, metavar="N")
    run.add_argument("--token-file", type=Path)
    run.set_defaults(command=_run)

    score = commands.add_parser("score", help="score the runs and write the blind diffs")
    score.set_defaults(command=_score)

    report = commands.add_parser("report", help="write the public report to a new file")
    report.add_argument("--out", type=Path, required=True)
    report.set_defaults(command=_report)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        with exit_on_signal():
            return int(args.command(args))
    except (Refused, SetupError, UsageError, BoxError) as error:
        print(f"pilot: {error}", file=sys.stderr)
        return REFUSED
    except NotKept as error:
        print(f"pilot: {error}", file=sys.stderr)
        return FAILED
    except KeyboardInterrupt:
        return INTERRUPTED


if __name__ == "__main__":
    sys.exit(main())
