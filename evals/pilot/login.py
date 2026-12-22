"""The one paid check before the first run: a short message with the frozen CLI and the real token,
through the real door, in a box."""

from __future__ import annotations

import contextlib
import math
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from bench_readers import as_object
from scratch import first_line, read_token

from coven.proc import start_group, stop_group
from pilot.box import STOP_GRACE, box_argv, door, forwarded, forwarder_bind
from pilot.campaign import billed, recovered
from pilot.keep import LEAKED, Keeper
from pilot.ledger import LOGIN_CHECK, PASSED, Config, Frozen
from pilot.meter import measured_cost, records
from pilot.play import box_environment, listen, settled, token_pipe
from pilot.preflight import require_preflight

_SHARE: Final = 0.05  # of the cap of a run: what is reserved, and the CLI's own budget
_MODEL: Final = "haiku"
_MESSAGE: Final = "Reply with the single word: ready."
_SECONDS: Final = 300
_FAILED: Final = "failed"


def _command(box: Path, budget: float) -> list[str]:
    floored = math.floor(round(budget * 10_000, 4)) / 10_000
    return [
        *(str(box / "claude"), "-p", "--model", _MODEL, "--tools", ""),
        *("--setting-sources", "project", "--strict-mcp-config"),
        *("--output-format", "stream-json", "--verbose"),
        *("--max-budget-usd", f"{floored:.4f}"),
        _MESSAGE,
    ]


def _ask(root: Path, frozen: Frozen, token: str, budget: float) -> int:
    """One session in the empty `root`; its stream and stderr go to `root/host`, and what it says
    is its exit code."""
    box, host = root / "box", root / "host"
    home, work, socket = box / "home", box / "work", box / "door.sock"
    for folder in (home, work, host, root / "keep"):
        folder.mkdir(parents=True)
    places = {frozen.claude: box / "claude", **forwarder_bind(socket)}
    with (
        (host / "stream.jsonl").open("wb") as stream,
        (host / "stderr").open("wb") as errors,
        door(socket),
        token_pipe(token) as token_fd,
        box_argv(
            box,
            work,
            forwarded(socket, _command(box, budget), fds=(token_fd,)),
            read_only=places,
        ) as boxed,
    ):
        process = start_group(
            boxed.argv,
            stdout=stream,
            stderr=errors,
            env=box_environment(home, {}, token_fd),
            pass_fds=(*boxed.pass_fds, token_fd),
        )
        try:
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=_SECONDS)
        finally:
            code = stop_group(process, STOP_GRACE)
    return code


def _replied(lines: Sequence[Mapping[str, object]]) -> bool:
    """Whether a model answered. A refusal of the CLI's own comes as a `<synthetic>` one."""
    models = (
        as_object(line.get("message")).get("model")
        for line in lines
        if line.get("type") == "assistant"
    )
    return any(isinstance(model, str) and model.startswith("claude-") for model in models)


def _why(lines: Sequence[Mapping[str, object]], stderr: str, code: int, token: str) -> str:
    said = [str(line.get("result") or "") for line in lines if line.get("type") == "result"]
    for text in (*reversed(said), stderr):
        if reason := first_line(text, token):
            return reason
    return f"the session ended without a reply, exit code {code}"


def _read_if_there(file: Path) -> bytes:
    return file.read_bytes() if file.exists() else b""


def login_check(state: Path, caps: Config, token_file: Path | None, *, again: bool) -> str:
    """Why the check failed; "" when a real model replied, also when the budget then ended it.

    The ledger holds the attempt from before its start, and a second one needs `again`.
    """
    with recovered(state, caps) as campaign:
        require_preflight(state)
        token = read_token(token_file)
        reserve = _SHARE * caps.run_cap
        with billed(campaign, state, LOGIN_CHECK, reserve, again=again) as bill:
            code = _ask(bill.root, campaign.frozen, token, reserve)
            host = bill.root / "host"
            stream = _read_if_there(host / "stream.jsonl")
            faults: list[str] = []
            keeper = Keeper(
                token, bill.root / "box" / "home", host, bill.root / "keep", faults.append
            )
            keeper.session()
            lines = list(records(stream))
            stderr = _read_if_there(host / "stderr").decode(errors="replace")
            if keeper.leaked:
                why = f"{LEAKED}: revoke it and log in again"
            elif faults:  # what was not searched may hold the token
                why = faults[0]
            elif _replied(lines):
                why = ""
            else:
                why = _why(lines, stderr, code, token)
            bill.measured = measured_cost(bill.root)
            bill.settled = settled(listen(stream), bill.measured)
            bill.end = _FAILED if why else PASSED
    return why
