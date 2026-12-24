"""The superpowers skills that coven's OpenCode profile needs, copied from the pinned clone or the
Claude plugin: those coven's routing names, and `verification-before-completion`, which
`systematic-debugging` and `executing-plans` name."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Final, NamedTuple

from coven import paths, safe_json
from coven.opencode.profile import Layout
from coven.opencode.rewrite import rename_skills

SKILLS: Final = (
    "brainstorming",
    "writing-plans",
    "test-driven-development",
    "systematic-debugging",
    "verification-before-completion",
    "using-git-worktrees",
    "finishing-a-development-branch",
    "executing-plans",
)
PLUGIN_PREFIX: Final = "superpowers@"
# The pinned upstream release `coven opencode install` clones: the tag, and the commit it must
# resolve to (a moved or forged tag fails the check).
REPO_URL: Final = "https://github.com/obra/superpowers"
PINNED_TAG: Final = "v7.0.2"
PINNED_SHA: Final = "22f0b463e7a5e579904dd6211a520321035526f7"
_FOLDER_PREFIX: Final = "superpowers-"


def folder_id(name: str) -> str:
    """The folder and skill id of the copied superpowers skill `name`."""
    return f"{_FOLDER_PREFIX}{name}"


def _install_paths(entry: object) -> list[Path]:
    """The `installPath` of each install in a plugin's entry: a list (version 2) or one object."""
    installs = entry if isinstance(entry, list) else [entry]
    found = (item.get("installPath") for item in installs if isinstance(item, dict))
    return [Path(path) for path in found if isinstance(path, str) and path]


def _read_plugins() -> dict[str, object]:
    """The `plugins` table of the installed-plugins file; empty when it cannot be read."""
    try:
        text = paths.installed_plugins_file().read_text(encoding="utf-8", errors="replace")
        data = safe_json.loads(text)
    except (OSError, ValueError):
        return {}
    plugins = data.get("plugins") if isinstance(data, dict) else None
    return plugins if isinstance(plugins, dict) else {}


def find() -> Path | None:
    """The `skills/` folder of the first superpowers install that has one, else `None`."""
    for key, entry in _read_plugins().items():
        if not key.startswith(PLUGIN_PREFIX):
            continue
        for install in _install_paths(entry):
            if (install / "skills").is_dir():
                return install / "skills"
    return None


class Source(NamedTuple):
    """The `skills/` folder setup copies from, and how to name it to the user."""

    skills: Path
    label: str


def source(layout: Layout) -> Source | None:
    """The pinned clone in the profile if it is there, else Claude Code's plugin, else `None`."""
    clone = layout.superpowers_dir(PINNED_TAG) / "skills"
    if clone.is_dir():
        return Source(clone, f"{PINNED_TAG} clone")
    plugin = find()
    return Source(plugin, "Claude Code plugin") if plugin is not None else None


def _copy_skill(source: Path, target: Path) -> None:
    """The skill's files; markdown gets only the skill-name rewrite, the rest is copied as is."""
    for file in sorted(path for path in source.rglob("*") if path.is_file()):
        destination = target / file.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if file.suffix == ".md":
            destination.write_text(
                rename_skills(file.read_text(encoding="utf-8")), encoding="utf-8"
            )
        else:
            shutil.copy2(file, destination)


def copy(source: Path | None, skills_dir: Path) -> list[str]:
    """Copy each of `SKILLS` into `skills_dir/superpowers-<name>/`; returns the names not found."""
    missing = []
    for name in SKILLS:
        if source is None or not (source / name / "SKILL.md").is_file():
            missing.append(name)
        else:
            _copy_skill(source / name, skills_dir / folder_id(name))
    return missing
