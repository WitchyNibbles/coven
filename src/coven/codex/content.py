"""Render Coven's skills, roles and hooks into a local Codex marketplace."""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
from typing import Final

from coven import paths
from coven.codex.pinned import PINNED_PATH
from coven.content import split_frontmatter

CONTENT: Final = paths.root() / "codex" / "content"
SKILLS: Final = (
    "ceo-review",
    "clean-code",
    "grill-me",
    "office-hours",
    "project-standard",
    "shared-memory",
)
ROLES: Final = ("explorer", "implementer", "reviewer", "final-reviewer")
PACKAGE: Final = Path("plugins/coven")
HOOKS: Final = Path("hooks/hooks.json")
# The engines of `hooks/` that the plugin ships, copied byte for byte.
HOOK_FILES: Final[tuple[str, ...]] = (
    "codex_session.py",
    "codex_thread.py",
    "codex_tool_gate.py",
    "deny_secrets.py",
    "fail-closed.sh",
    "guard_config.py",
    "hook_support.py",
    "hooklog.py",
    "launch.py",
    "memory_context.py",
    "path_walk.py",
    "pm_permissions.py",
    "prod_guard.py",
    "prod_guard_gate.py",
    "project_key.py",
    "shell_words.py",
    "wrapper_commands.py",
)


def _command_line(hook: str) -> str:
    """How Codex starts a hook of the plugin. Hooks run outside the sandbox, so `sh` and all it
    runs come from system folders."""
    return (
        f"/usr/bin/env PATH={PINNED_PATH} /bin/sh "
        f'"${{PLUGIN_ROOT}}/hooks/fail-closed.sh" "${{PLUGIN_ROOT}}/hooks/{hook}"'
    )


HOOK_EVENTS: Final = {
    "hooks": {
        # No `onFailure`: a session start that blocks sends no request and says nothing. The limit
        # is 0 because `memory_context.py` already stops at 8,000 characters, and Codex would cut
        # the middle.
        "SessionStart": [
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": _command_line("codex_session.py"),
                        "timeout": 30,
                    },
                    {
                        "type": "command",
                        "command": _command_line("memory_context.py"),
                        "timeout": 30,
                        "additionalContextLimit": 0,
                    },
                ]
            }
        ],
        # No `matcher`: the gate judges every tool. By default Codex runs the call of a hook that
        # fails or takes too long.
        "PreToolUse": [
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": _command_line("codex_tool_gate.py"),
                        "timeout": 60,
                        "onFailure": "block",
                    }
                ]
            }
        ],
    }
}
# What the memory skill says for Claude Code, and what it says for Codex, whose sandbox cannot
# write the store: only `coven memory save` and `sync` write it from there, by the pinned line of
# `pinned.py`, which the skill cannot hold.
MEMORY_WORDING: Final = (
    (  # Codex loads no routing instructions, so no memory rule is loaded ahead of this skill.
        """The routing instructions keep the short memory rules that are always loaded. This skill holds the
rest of the protocol.
""",
        "This skill holds the rules of the memory store.\n",
    ),
    ("`/coven:setup`", "`coven setup`"),
    ("that turn out wrong with `git rm`.", "that turn out wrong."),
    (
        """- **One commit per change:**
  `git -C <store> add <files> && git -C <store> commit -m "memory: <add|update|remove> <slug>"`,
  with `<files>` relative to the store (or absolute), for example
  `git -C <store> add user/<name>.md`. The store's pre-commit hook refuses text that looks like a
  token and rebuilds the indexes, so never use `--no-verify`. On an `index.lock` error, retry once,
  then tell the user.
""",
        """- **One commit per change:** Write the entry to a file in the project or the temporary folder.
  Run `coven memory save projects/<key>/<name>.md --from <file> -m 'memory: add <slug>'`, or
  `--delete` instead of `--from <file>`, and then `coven memory sync`. Codex's sandbox keeps the
  store read-only, so the command prints `the store is read-only here` and the start of the command
  to run instead. Run that start with the same arguments, and use it for `memory save` and
  `memory sync` for the rest of the session. Keep that command plain: no `cd`, variable, pipe or
  redirect, or Codex runs it in the sandbox. If it still fails there, ask for approval to run it
  outside. The store's pre-commit hook refuses text that looks like a token and rebuilds the
  indexes. `save` refuses `systems/` entries, `user/prod-*.md`, `user/coven-autonomy*.md` and
  `projects/<key>/*-state.md`: only the general manager writes those.
""",
    ),
    ("the `coven:manager` skill writes", "the general manager writes"),
    ("entry with the Read tool.", "entry by reading its file."),
)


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
    return _description(metadata["description"], rel), body


def _description(value: str, source: Path) -> str:
    """Decode the simple quoted scalars used in source frontmatter."""
    if value.startswith('"'):
        try:
            decoded = json.loads(value)
        except ValueError as error:
            raise ContentError(f"{source}: invalid quoted description") from error
        if not isinstance(decoded, str) or not decoded.strip():
            raise ContentError(f"{source}: expected a nonempty description")
        return decoded
    if value.startswith("'"):
        if not value.endswith("'") or not value[1:-1].strip():
            raise ContentError(f"{source}: invalid quoted description")
        return value[1:-1].replace("''", "'")
    return value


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
        "hooks": f"./{HOOKS.as_posix()}",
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
    if name == "shared-memory":
        for old, new in MEMORY_WORDING:
            body = _replace(body, old, new, rel)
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
        _write(
            folder / "agents/openai.yaml",
            'interface:\n  display_name: "Grill me"\n'
            '  short_description: "Work through a design with focused questions"\n'
            "policy:\n  allow_implicit_invocation: false\n",
        )


def _hooks(repo: Path, out: Path) -> None:
    package = out / PACKAGE
    _write(package / HOOKS, _json_text(HOOK_EVENTS))
    for name in HOOK_FILES:
        rel = Path("hooks") / name
        try:
            shutil.copy2(repo / rel, package / rel)
        except OSError as error:
            raise ContentError(f"{rel}: {error}") from error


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


def _validate_output(repo: Path, out: Path) -> None:
    root = repo.resolve()
    target = out.resolve()
    canonical = root / "codex/content"
    if (
        root.is_relative_to(target)
        or (target.is_relative_to(root) and target != canonical)
        or out.is_symlink()
    ):
        raise ContentError(f"{out}: output would replace source or is a symlink")
    if not target.exists():
        return
    if not target.is_dir():
        raise ContentError(f"{out}: output must be a directory")
    if not any(target.iterdir()):
        return
    marker = target / ".agents/plugins/marketplace.json"
    try:
        manifest = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ContentError(f"{out}: output is not an existing Coven marketplace") from error
    if not isinstance(manifest, dict) or manifest.get("name") != "coven-native":
        raise ContentError(f"{out}: output is not an existing Coven marketplace")


def render_content(repo: Path, out: Path) -> None:
    """Build fresh content before replacing the output, including removing stale files."""
    _validate_output(repo, out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        stage = Path(temp) / "content"
        _manifests(repo, stage)
        _hooks(repo, stage)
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
