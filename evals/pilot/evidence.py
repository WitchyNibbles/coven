"""What the repo an agent wrote says at the end of a run.

Git reads it only in boxes: the config of such a repo can name commands for git to run.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from scratch import SetupError, first_line

from pilot.box import BoxError, run_boxed

EVIDENCE_SECONDS: Final = 60.0
ERRORS: Final = (SetupError, BoxError, OSError, subprocess.SubprocessError)  # end a run as a crash

# Run in a box, in the repo the agent wrote.
LEFT: Final = r"""
echo worktrees:
git worktree list --porcelain
git worktree list --porcelain | sed -n 's/^worktree //p' | while IFS= read -r tree; do
    echo "status of $tree:"
    git -C "$tree" status --porcelain --branch 2>&1
done
echo branches:
git branch -a -v
"""
STRATEGY: Final = r"""
git worktree list --porcelain | sed -n 's/^worktree //p' | while IFS= read -r tree; do
    find "$tree/.superpowers/adaptive" -maxdepth 1 -type f -name '*.md' -print0 2>/dev/null |
        sort -z | xargs -0 -r head -qc 100000 -- 2>&1 || true  # a file it cannot read is named
done
"""
COMMITS: Final = "git rev-list --all --reflog"
CAT_OBJECTS: Final = "cat-file --batch-all-objects --batch"  # every one, unpacked
OBJECTS_LISTED: Final = f"git {CAT_OBJECTS}"  # of the repo, also those no branch reaches
BUNDLE: Final = "git bundle create -q - --all"
UNBUNDLE: Final = (
    "git init -q --bare repo && git -C repo bundle unbundle ../result.bundle >/dev/null"
    f" && git -C repo {CAT_OBJECTS}"
)


@dataclass(frozen=True)
class Evidence:
    """What was read of the repo."""

    commits: frozenset[str] = frozenset()
    left: str = ""
    strategy: str = ""
    objects: bytes = b""  # every object of the repo, and of the bundle, unpacked
    bundle: bytes = b""


def in_box(root: Path, cwd: Path, script: str) -> bytes:
    """What `script` prints, run in a box of `root` with no git configuration of anyone's;
    SetupError when it fails."""
    env = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "HOME": str(cwd),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_NO_REPLACE_OBJECTS": "1",
    }
    done = run_boxed(root, cwd, ["sh", "-c", script], env=env, timeout=EVIDENCE_SECONDS)
    if done.returncode != 0:
        complaint = first_line(done.stderr.decode(errors="replace"), "")
        raise SetupError(f"the repo cannot be read: {complaint}")
    return done.stdout


def read_evidence(
    box: Path, work: Path, scan: Path, failed: Callable[[Exception], None]
) -> Evidence:
    """What can be read of the repo at `work` in `box`; its bundle is unpacked in `scan`, which is
    made here. A script that fails is handed to `failed` and costs only what it reads, so that the
    run can still be scored."""

    def read(script: str, root: Path = box, cwd: Path = work) -> bytes | None:
        try:
            return in_box(root, cwd, script)
        except ERRORS as error:
            failed(error)
            return None

    def said(script: str) -> str:
        return (read(script) or b"").decode(errors="replace")

    bundle, unpacked = read(BUNDLE), None  # first: without it there is nothing to score
    if bundle is not None:
        try:
            scan.mkdir()
            (scan / "result.bundle").write_bytes(bundle)
        except OSError as error:  # the repo's own objects are still searched for the token
            failed(error)
        else:
            unpacked = read(UNBUNDLE, scan, scan)  # what the bundle holds, whatever the repo says
    objects = read(OBJECTS_LISTED) or b""
    return Evidence(
        commits=frozenset(said(COMMITS).split()),
        left=said(LEFT),
        strategy=said(STRATEGY),
        objects=objects + (unpacked or b""),
        bundle=b"" if unpacked is None else bundle or b"",  # what was not searched is not kept
    )
