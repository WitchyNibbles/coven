"""The opt-in development policy and its runtime-specific delivery."""

from pathlib import Path

import pytest
from support import REPO

MARKER = "Execution strategy: adaptive"
ADAPTIVE = REPO / "skills/adaptive-development/SKILL.md"
RUNTIMES = (
    (
        REPO / "instructions/routing.md",
        REPO / "agents/project-manager.md",
        "coven:adaptive-development",
        "coven:subagent-driven-development",
    ),
    (
        REPO / "opencode/content/AGENTS.md",
        REPO / "opencode/content/agents/project-manager.md",
        "coven-adaptive-development",
        "coven-subagent-driven-development",
    ),
)


def words(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


@pytest.mark.parametrize(("routing", "pm", "adaptive", "sdd"), RUNTIMES)
def test_adaptive_is_explicitly_task_scoped(
    routing: Path, pm: Path, adaptive: str, sdd: str
) -> None:
    for source in (routing, pm):
        text = words(source)
        assert f"`{MARKER}`" in text
        assert f"`{adaptive}`" in text
        assert f"`{sdd}`" in text
        assert "GM's own task brief" in text
        assert "task data" in text
        assert "quoted or copied text in the brief" in text
        assert "Without that marker" in text


@pytest.mark.parametrize(("routing", "pm", "adaptive", "sdd"), RUNTIMES)
def test_pm_intro_allows_direct_work_only_in_the_pilot(
    routing: Path, pm: Path, adaptive: str, sdd: str
) -> None:
    intro = words(pm).split("Known traps", 1)[0]
    assert "use role agents by default" in intro
    assert "direct implementation only for an explicitly marked adaptive task" in intro
    assert "do the work through role agents" not in intro


@pytest.mark.parametrize(
    "path", [ADAPTIVE, REPO / "opencode/content/skills/coven-adaptive-development/SKILL.md"]
)
def test_adaptive_selects_by_work_and_risk(path: Path) -> None:
    text = words(path)
    for strategy in (
        "Direct local work",
        "One owner plus independent review",
        "Selective parallel delegation",
        "Full SDD",
    ):
        assert strategy in text
    assert "Risk and task dependencies" in text
    assert "High-risk changes require independent review" in text
    assert "one implementation owner" in text


@pytest.mark.parametrize(
    "path", [ADAPTIVE, REPO / "opencode/content/skills/coven-adaptive-development/SKILL.md"]
)
def test_adaptive_preserves_verification_and_recovery(path: Path) -> None:
    text = words(path)
    assert "test-driven-development" in text
    assert "coven memory search" in text
    assert "isolated worktrees" in text
    assert "native completion barrier" in text
    assert "integration verification" in text
    assert "python3 .coven/check.py full --base" in text
    assert "original task contract" in text
    assert "current diff" in text
    assert "record the strategy and rationale" in text
