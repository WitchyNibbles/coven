"""Public renderer contract and generated content parity."""

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from isolation import require_scratch_home
from support import REPO

from coven.codex.content import HOOK_FILES, ContentError, render_content
from coven.codex.pinned import PINNED_PATH
from coven.memory.store import ReadOnlyStore, require_writable
from coven.proc import run_reaped

SKILLS = {
    "ceo-review",
    "clean-code",
    "office-hours",
    "grill-me",
    "project-standard",
    "shared-memory",
    "native-development",
}
ROLES = {"coven-explorer", "coven-implementer", "coven-reviewer", "coven-final-reviewer"}


def _tree(root: Path) -> dict[Path, bytes]:
    return {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def _sources(tmp_path: Path) -> Path:
    for source in ("skills", "agents", "hooks", ".claude-plugin", "codex/overrides"):
        shutil.copytree(REPO / source, tmp_path / source)
    return tmp_path


def test_marketplace_package_and_role_metadata(tmp_path: Path) -> None:
    out = tmp_path / "output"
    render_content(REPO, out)
    marketplace = json.loads((out / ".agents/plugins/marketplace.json").read_text())
    assert marketplace["name"] == "coven-native"
    plugin = marketplace["plugins"][0]
    assert plugin["name"] == "coven"
    assert plugin["source"] == {"source": "local", "path": "./plugins/coven"}
    assert plugin["policy"] == {"installation": "AVAILABLE", "authentication": "ON_INSTALL"}
    package = out / plugin["source"]["path"]
    manifest = json.loads((package / ".codex-plugin/plugin.json").read_text())
    assert manifest["name"] == "coven"
    assert manifest["skills"] == "./skills/"
    assert manifest["hooks"] == "./hooks/hooks.json"
    assert (
        manifest["version"]
        == json.loads((REPO / ".claude-plugin/plugin.json").read_text())["version"]
    )
    assert {path.parent.name for path in (package / "skills").glob("*/SKILL.md")} == SKILLS
    assert {path.stem for path in (out / "agents").glob("*.toml")} == ROLES
    for role in ROLES:
        role_file = out / "agents" / f"{role}.toml"
        agent = tomllib.loads(role_file.read_text())
        assert agent["name"] == role
        assert agent["description"]
        assert agent["developer_instructions"].strip()
        assert set(agent) == {"name", "description", "developer_instructions"}


def test_roles_retain_canonical_body_with_codex_tool_names(tmp_path: Path) -> None:
    out = tmp_path / "output"
    render_content(REPO, out)
    for name in ("reviewer", "final-reviewer"):
        agent = tomllib.loads((out / f"agents/coven-{name}.toml").read_text())
        source = (REPO / f"agents/{name}.md").read_text().split("---\n", 2)[2]
        assert agent["developer_instructions"] == source
    explorer = tomllib.loads((out / "agents/coven-explorer.toml").read_text())
    assert (
        "report them with exact file paths and line numbers" in explorer["developer_instructions"]
    )
    assert "Glob, Read" not in explorer["developer_instructions"]
    implementer = tomllib.loads((out / "agents/coven-implementer.toml").read_text())
    assert "write the failing test, watch it fail" in implementer["developer_instructions"]
    assert "coven:native-development" in implementer["description"]
    assert "coven:subagent-driven-development" not in implementer["description"]


def test_role_toml_round_trip_special_characters(tmp_path: Path) -> None:
    source = _sources(tmp_path / "repo")
    body = '\nIt\'s "quoted". C:\\temporary\\file.\nUnicode: 🕯.\n'
    (source / "agents/reviewer.md").write_text(
        "---\nname: reviewer\ndescription: Review a developer's code.\n---\n" + body,
        encoding="utf-8",
    )
    out = tmp_path / "out"
    render_content(source, out)
    agent = tomllib.loads((out / "agents/coven-reviewer.toml").read_text())
    assert agent["description"] == "Review a developer's code."
    assert agent["developer_instructions"] == body


def test_missing_source_does_not_replace_existing_output(tmp_path: Path) -> None:
    source = _sources(tmp_path / "repo")
    out = tmp_path / "out"
    render_content(source, out)
    original = _tree(out)
    (source / "skills/clean-code/SKILL.md").unlink()
    with pytest.raises(ContentError, match="clean-code/SKILL.md"):
        render_content(source, out)
    assert _tree(out) == original


@pytest.mark.parametrize("source_text", ["Body only", "---\nname: reviewer\n---\nBody"])
def test_bad_role_metadata_fails_with_source_name(tmp_path: Path, source_text: str) -> None:
    source = _sources(tmp_path / "repo")
    (source / "agents/reviewer.md").write_text(source_text)
    with pytest.raises(ContentError, match="agents/reviewer.md"):
        render_content(source, tmp_path / "out")


def test_generated_is_fresh_and_deterministic(tmp_path: Path) -> None:
    out = tmp_path / "output"
    render_content(REPO, out)
    original = _tree(out)
    (out / "obsolete").write_text("old")
    render_content(REPO, out)
    assert _tree(out) == original == _tree(REPO / "codex/content")


def test_only_shipped_skill_and_role_references(tmp_path: Path) -> None:
    out = tmp_path / "output"
    render_content(REPO, out)
    for path in out.rglob("*"):
        if path.suffix not in {".md", ".toml"}:
            continue
        text = path.read_text()
        assert set(re.findall(r"\bcoven:([a-z][a-z-]+)", text)) <= SKILLS, path
        assert "superpowers:" not in text, path
    grill_policy = out / "plugins/coven/skills/grill-me/agents/openai.yaml"
    assert "allow_implicit_invocation: false" in grill_policy.read_text()
    native = (out / "plugins/coven/skills/native-development/SKILL.md").read_text()
    assert all(role in native for role in ROLES)
    assert "independent review" in native
    assert "test-first" in native
    assert "native" in native
    assert "wait" in native
    assert "permission" in native


def test_renderer_refuses_source_or_ancestor_as_output(tmp_path: Path) -> None:
    source = _sources(tmp_path / "repo")
    originals = _tree(source)
    for output in (source, source / "skills", tmp_path):
        with pytest.raises(ContentError, match="output"):
            render_content(source, output)
        assert _tree(source) == originals


def test_renderer_refuses_unrelated_nonempty_output(tmp_path: Path) -> None:
    output = tmp_path / "unrelated"
    output.mkdir()
    original = output / "keep.txt"
    original.write_text("someone else's file")
    with pytest.raises(ContentError, match="output"):
        render_content(REPO, output)
    assert original.read_text() == "someone else's file"


def test_skill_description_decodes_quoted_source(tmp_path: Path) -> None:
    out = tmp_path / "output"
    render_content(REPO, out)
    skill = out / "plugins/coven/skills/clean-code/SKILL.md"
    description = next(
        line for line in skill.read_text().splitlines() if line.startswith("description:")
    )
    decoded = json.loads(description.partition(":")[2])
    assert decoded.startswith("Use when writing")
    assert not decoded.endswith('"')


def test_grill_me_native_metadata_has_interface(tmp_path: Path) -> None:
    out = tmp_path / "output"
    render_content(REPO, out)
    metadata = (out / "plugins/coven/skills/grill-me/agents/openai.yaml").read_text()
    assert "interface:\n" in metadata
    assert "  display_name:" in metadata
    assert "  short_description:" in metadata
    assert "  allow_implicit_invocation: false" in metadata


def _package(tmp_path: Path) -> Path:
    render_content(REPO, tmp_path / "output")
    return tmp_path / "output/plugins/coven"


def _groups(package: Path, event: str) -> list[dict[str, list[dict[str, object]]]]:
    hooks = json.loads((package / "hooks/hooks.json").read_text())["hooks"]
    return list(hooks[event])


def _session_handlers(package: Path) -> list[dict[str, object]]:
    return [handler for group in _groups(package, "SessionStart") for handler in group["hooks"]]


def _run_packaged(
    package: Path, event: str, payload: dict[str, object], programs: Path
) -> list[subprocess.CompletedProcess[str]]:
    """Run each hook of `event` by its own command line, with the files of `package` alone."""
    python = programs / "python3"
    programs.mkdir()
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" -S "$@"\n')
    python.chmod(0o755)
    [group] = _groups(package, event)
    env = {**os.environ, "PLUGIN_ROOT": str(package)}
    # The test's own python3 stands before the pinned folders.
    commands = [
        str(handler["command"]).replace(PINNED_PATH, f"{programs}:{PINNED_PATH}")
        for handler in group["hooks"]
    ]
    return [
        run_reaped(["sh", "-c", command], input=json.dumps(payload), env=env, timeout=60)
        for command in commands
    ]


def test_hook_files_are_byte_identical_copies(tmp_path: Path) -> None:
    package = _package(tmp_path)
    for name in HOOK_FILES:
        assert (package / "hooks" / name).read_bytes() == (REPO / "hooks" / name).read_bytes(), name


def test_the_session_hooks_run_from_the_package_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = tmp_path / "installed"
    shutil.copytree(_package(tmp_path), package)
    store = tmp_path / "store"
    for folder, line in (
        ("user", "- [Tea](likes-tea.md): they like tea"),
        ("projects/app", "- [Build](build.md): how it builds"),
    ):
        (store / folder).mkdir(parents=True)
        (store / folder / "INDEX.md").write_text(line + "\n")
    config = require_scratch_home() / ".config/coven/config.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"memory_path": str(store)}))
    project = tmp_path / "app"
    project.mkdir()
    # The fields of the SessionStart payload that Codex 0.179.0 was seen to send.
    payload = {
        "hook_event_name": "SessionStart",
        "source": "startup",
        "session_id": "0199c000-0000-7000-8000-000000000001",
        "cwd": str(project),
        "transcript_path": str(tmp_path / "rollout.jsonl"),
    }

    monkeypatch.setenv("COVEN_SESSION_ROLE", "pm")

    role, memory = _run_packaged(package, "SessionStart", payload, tmp_path / "bin")

    assert role.returncode == 0, role.stderr
    assert json.loads(role.stdout)["systemMessage"] == "coven: restricted session (role 'pm')"
    record = config.parent / "codex-threads" / str(payload["session_id"])
    assert json.loads(record.read_text()) == {"schema": 1, "role": "pm"}
    assert memory.returncode == 0, memory.stderr
    context = json.loads(memory.stdout)["hookSpecificOutput"]["additionalContext"]
    assert "- [Tea](likes-tea.md): they like tea" in context
    assert "- [Build](build.md): how it builds" in context


def test_the_tool_gate_refuses_a_target_from_the_package_alone(tmp_path: Path) -> None:
    package = tmp_path / "installed"
    shutil.copytree(_package(tmp_path), package)
    store = require_scratch_home() / "coven-memory"
    (store / "systems").mkdir(parents=True)
    target = {"system": "orders-db", "kind": "production", "match": [r"db\.example\.internal"]}
    (store / "systems/guard.json").write_text(json.dumps({"targets": [target]}))
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "test"]):
        subprocess.run(["git", "-C", str(store), *args], check=True, capture_output=True)
    payload = {
        "hook_event_name": "PreToolUse",
        "session_id": "0199c000-0000-7000-8000-000000000001",
        "cwd": str(tmp_path),
        "tool_name": "Bash",
        "tool_input": {"command": "psql -h db.example.internal"},
    }

    [done] = _run_packaged(package, "PreToolUse", payload, tmp_path / "bin")

    assert done.returncode == 2
    assert "'orders-db' is production" in done.stderr
    assert done.stdout == ""


def test_the_tool_gate_judges_every_call_and_blocks_when_it_fails(tmp_path: Path) -> None:
    [group] = _groups(_package(tmp_path), "PreToolUse")
    assert "matcher" not in group
    [handler] = group["hooks"]
    assert handler["onFailure"] == "block"
    assert handler["timeout"] == 60


def _commands(package: Path) -> list[str]:
    hooks = json.loads((package / "hooks/hooks.json").read_text())["hooks"]
    return [str(h["command"]) for groups in hooks.values() for g in groups for h in g["hooks"]]


def test_every_hook_command_takes_its_programs_from_the_pinned_folders(tmp_path: Path) -> None:
    """Codex runs a hook outside the sandbox, with the PATH it was started with: a session that can
    write a folder of it would otherwise choose the hook's `sh`, `python3` and `git`."""
    start = f"/usr/bin/env PATH={PINNED_PATH} /bin/sh "
    for package in (_package(tmp_path), REPO / "codex/content/plugins/coven"):
        commands = _commands(package)
        assert commands
        assert all(command.startswith(start) for command in commands), commands


def test_session_hooks_never_block(tmp_path: Path) -> None:
    handlers = _session_handlers(_package(tmp_path))
    assert handlers
    assert all("onFailure" not in handler for handler in handlers)


def test_codex_does_not_cut_the_memory_block(tmp_path: Path) -> None:
    [_, memory] = _session_handlers(_package(tmp_path))
    assert "memory_context.py" in str(memory["command"])
    assert memory["additionalContextLimit"] == 0


def test_the_role_is_recorded_before_the_other_hooks_of_a_start(tmp_path: Path) -> None:
    first, *_ = _session_handlers(_package(tmp_path))
    assert "codex_session.py" in str(first["command"])
    assert first["timeout"] == 30


def test_the_codex_skill_writes_only_through_save(tmp_path: Path) -> None:
    skill = (_package(tmp_path) / "skills/shared-memory/SKILL.md").read_text()
    assert "coven memory save" in skill
    assert "git -C" not in skill
    assert "git rm" not in skill
    assert "the Read tool" not in skill
    # what save refuses is the general manager's
    assert "`user/prod-*.md`" in skill
    assert "`user/coven-autonomy*.md`" in skill


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_the_codex_skill_says_to_run_the_line_a_read_only_store_prints(tmp_path: Path) -> None:
    store = tmp_path / "store"
    store.mkdir()
    store.chmod(0o555)
    try:
        with pytest.raises(ReadOnlyStore) as refused:
            require_writable(store)
    finally:
        store.chmod(0o755)
    opening = str(refused.value).split(" (")[0]

    skill = (_package(tmp_path) / "skills/shared-memory/SKILL.md").read_text()
    words = " ".join(skill.split())

    assert f"`{opening}`" in words  # the words the CLI prints, so the session knows them
    assert "Run that start with the same arguments" in words
    assert "for the rest of the session" in words


def test_the_codex_skill_names_no_rules_that_codex_does_not_load(tmp_path: Path) -> None:
    skill = (_package(tmp_path) / "skills/shared-memory/SKILL.md").read_text()
    assert "routing instructions" not in skill
    assert "always loaded" not in skill


def test_a_missing_hook_file_does_not_replace_existing_output(tmp_path: Path) -> None:
    source = _sources(tmp_path / "repo")
    out = tmp_path / "out"
    render_content(source, out)
    original = _tree(out)
    (source / "hooks/launch.py").unlink()
    with pytest.raises(ContentError, match=r"hooks/launch\.py"):
        render_content(source, out)
    assert _tree(out) == original
