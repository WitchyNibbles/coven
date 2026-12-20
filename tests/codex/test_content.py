"""Public renderer contract and generated content parity."""

import json
import re
import shutil
import tomllib
from pathlib import Path

import pytest
from support import REPO

from coven.codex.content import ContentError, render_content

SKILLS = {
    "ceo-review",
    "clean-code",
    "office-hours",
    "grill-me",
    "project-standard",
    "native-development",
}
ROLES = {"coven-explorer", "coven-implementer", "coven-reviewer", "coven-final-reviewer"}


def _tree(root: Path) -> dict[Path, bytes]:
    return {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def _sources(tmp_path: Path) -> Path:
    for source in ("skills", "agents", ".claude-plugin", "codex/overrides"):
        shutil.copytree(REPO / source, tmp_path / source)
    return tmp_path


def test_marketplace_package_and_role_metadata(tmp_path: Path) -> None:
    render_content(REPO, tmp_path)
    marketplace = json.loads((tmp_path / ".agents/plugins/marketplace.json").read_text())
    assert marketplace["name"] == "coven-native"
    plugin = marketplace["plugins"][0]
    assert plugin["name"] == "coven"
    assert plugin["source"] == {"source": "local", "path": "./plugins/coven"}
    assert plugin["policy"] == {"installation": "AVAILABLE", "authentication": "ON_INSTALL"}
    package = tmp_path / plugin["source"]["path"]
    manifest = json.loads((package / ".codex-plugin/plugin.json").read_text())
    assert manifest["name"] == "coven"
    assert manifest["skills"] == "./skills/"
    assert (
        manifest["version"]
        == json.loads((REPO / ".claude-plugin/plugin.json").read_text())["version"]
    )
    assert {path.parent.name for path in (package / "skills").glob("*/SKILL.md")} == SKILLS
    assert {path.stem for path in (tmp_path / "agents").glob("*.toml")} == ROLES
    for role in ROLES:
        role_file = tmp_path / "agents" / f"{role}.toml"
        agent = tomllib.loads(role_file.read_text())
        assert agent["name"] == role
        assert agent["description"]
        assert agent["developer_instructions"].strip()
        assert set(agent) == {"name", "description", "developer_instructions"}


def test_roles_retain_canonical_body_with_codex_tool_names(tmp_path: Path) -> None:
    render_content(REPO, tmp_path)
    for name in ("reviewer", "final-reviewer"):
        agent = tomllib.loads((tmp_path / f"agents/coven-{name}.toml").read_text())
        source = (REPO / f"agents/{name}.md").read_text().split("---\n", 2)[2]
        assert agent["developer_instructions"] == source
    explorer = tomllib.loads((tmp_path / "agents/coven-explorer.toml").read_text())
    assert (
        "report them with exact file paths and line numbers" in explorer["developer_instructions"]
    )
    assert "Glob, Read" not in explorer["developer_instructions"]
    implementer = tomllib.loads((tmp_path / "agents/coven-implementer.toml").read_text())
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
    render_content(REPO, tmp_path)
    original = _tree(tmp_path)
    (tmp_path / "obsolete").write_text("old")
    render_content(REPO, tmp_path)
    assert _tree(tmp_path) == original == _tree(REPO / "codex/content")


def test_only_shipped_skill_and_role_references(tmp_path: Path) -> None:
    render_content(REPO, tmp_path)
    for path in tmp_path.rglob("*"):
        if path.suffix not in {".md", ".toml"}:
            continue
        text = path.read_text()
        assert set(re.findall(r"\bcoven:([a-z][a-z-]+)", text)) <= SKILLS, path
        assert "superpowers:" not in text, path
    grill_policy = tmp_path / "plugins/coven/skills/grill-me/agents/openai.yaml"
    assert "allow_implicit_invocation: false" in grill_policy.read_text()
    native = (tmp_path / "plugins/coven/skills/native-development/SKILL.md").read_text()
    assert all(role in native for role in ROLES)
    assert "independent review" in native
    assert "test-first" in native
    assert "native" in native
    assert "wait" in native
    assert "permission" in native
