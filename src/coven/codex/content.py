"""Render Coven's development skills and roles into a local Codex marketplace."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
from typing import Final

from coven import paths
from coven.content import split_frontmatter

CONTENT: Final = paths.root() / "codex" / "content"
SKILLS: Final = ("ceo-review", "clean-code", "grill-me", "office-hours", "project-standard")
ROLES: Final = ("explorer", "implementer", "reviewer", "final-reviewer")
PACKAGE: Final = Path("plugins/coven")


class ContentError(Exception):
    """Native content cannot be generated from the source."""


def _read(repo: Path, rel: Path) -> str:
    try:
        return (repo / rel).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ContentError(f"{rel}: {error}") from error


def _source(repo: Path, rel: Path, name: str) -> tuple[str, str]:
    try:
        front, body = split_frontmatter(_read(repo, rel))
    except ValueError as error:
        raise ContentError(f"{rel}: {error}") from error
    metadata = {}
    for key in ("name", "description"):
        matches = [line.partition(":")[2].strip() for line in front if line.startswith(f"{key}:")]
        if len(matches) != 1 or not matches[0]:
            raise ContentError(f"{rel}: expected one nonempty {key}")
        metadata[key] = matches[0]
    if metadata["name"] != name:
        raise ContentError(f"{rel}: expected name {name}")
    return metadata["description"], body


def _replace(text: str, old: str, new: str, source: Path) -> str:
    if old not in text:
        raise ContentError(f"{source}: source changed; review the Codex adaptation of {old!r}")
    return text.replace(old, new)


def _json_text(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _string(value: str) -> str:
    # TOML and JSON basic strings use the same escapes here. TOML rejects raw DEL and
    # surrogate escape pairs, so leave Unicode scalar values intact and escape DEL.
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def _version(repo: Path) -> str:
    rel = Path(".claude-plugin/plugin.json")
    try:
        manifest = json.loads(_read(repo, rel))
    except ValueError as error:
        raise ContentError(f"{rel}: {error}") from error
    if not isinstance(manifest, dict):
        raise ContentError(f"{rel}: expected a JSON object")
    version = manifest.get("version")
    if not isinstance(version, str) or not version.strip():
        raise ContentError(f"{rel}: expected a nonempty version")
    return version


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _manifests(repo: Path, out: Path) -> None:
    marketplace = {
        "name": "coven-native",
        "plugins": [
            {
                "name": "coven",
                "source": {"source": "local", "path": "./plugins/coven"},
                "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                "category": "Productivity",
            }
        ],
    }
    manifest = {
        "name": "coven",
        "version": _version(repo),
        "description": "Coven's native development skills for Codex",
        "skills": "./skills/",
    }
    _write(out / ".agents/plugins/marketplace.json", _json_text(marketplace))
    _write(out / PACKAGE / ".codex-plugin/plugin.json", _json_text(manifest))


def _skill(repo: Path, out: Path, name: str, root: Path) -> None:
    rel = root / name / "SKILL.md"
    description, body = _source(repo, rel, name)
    if name == "office-hours":
        description = _replace(
            description, "superpowers:brainstorming", "a separate design review", rel
        )
    folder = out / PACKAGE / "skills" / name
    # JSON string quoting is valid YAML and avoids punctuation in plain scalars.
    _write(
        folder / "SKILL.md",
        f"---\nname: {name}\ndescription: {_string(description)}\n---\n{body}",
    )
    for source in sorted((repo / root / name).rglob("*")):
        if source.is_file() and source != repo / rel:
            target = folder / source.relative_to(repo / root / name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    if name == "grill-me":
        _write(folder / "agents/openai.yaml", "policy:\n  allow_implicit_invocation: false\n")


def _role(repo: Path, out: Path, name: str) -> None:
    rel = Path("agents") / f"{name}.md"
    description, body = _source(repo, rel, name)
    if name == "explorer":
        body = _replace(body, "(`rg`, Glob, Read)", "(`rg` and native file-reading tools)", rel)
        description = _replace(
            description, "Read-only explorer.", "Explorer instructed to avoid edits.", rel
        )
    if name == "implementer":
        description = _replace(
            description, "coven:subagent-driven-development", "coven:native-development", rel
        )
        body = _replace(
            body,
            'Refactor per the routing instructions\' "Writing code" section.',
            "Follow repository instructions for refactoring. Do not start further subagents.",
            rel,
        )
    agent = f"coven-{name}"
    _write(
        out / "agents" / f"{agent}.toml",
        f"name = {_string(agent)}\n"
        f"description = {_string(description)}\n"
        f"developer_instructions = {_string(body)}\n",
    )


def render_content(repo: Path, out: Path) -> None:
    """Build fresh content before replacing the output, including removing stale files."""
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        stage = Path(temp) / "content"
        _manifests(repo, stage)
        for skill in SKILLS:
            _skill(repo, stage, skill, Path("skills"))
        _skill(repo, stage, "native-development", Path("codex/overrides/skills"))
        for role in ROLES:
            _role(repo, stage, role)
        if out.exists():
            shutil.rmtree(out)
        stage.rename(out)


def main() -> int:
    render_content(paths.root(), CONTENT)
    print(f"rendered native Codex content into {CONTENT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
