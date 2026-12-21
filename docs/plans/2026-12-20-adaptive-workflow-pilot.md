# Adaptive development pilot Implementation Plan

> **For agentic workers:** Use coven:subagent-driven-development or a single-owner execution process with independent review. Steps have checkboxes.

**Goal:** Ship a task-scoped, explicitly selected adaptive development workflow beside the unchanged default SDD control.

**Architecture:** Add one shared skill with native role names rewritten by the existing OpenCode generator. Route only tasks the GM marked with `Execution strategy: adaptive` to that skill. The GM continues assigning tasks and the PM owns execution. The experimental mode does not modify the production policy or existing role semantics.

**Tech Stack:** Markdown skills, Python content renderer, pytest.

**Spec:** docs/specs/2026-12-20-adaptive-autonomous-harness-design.md, delivery sequence 2.

## Global constraints

- Work in feat/adaptive-workflow. Do not edit the GM role. In the PM role and its OpenCode override, change only two places: the intro line about role agents gets an exception for the adaptive route, and a new paragraph after the software-work part describes that route. Keep all other role text, the description line included, as it is on main, and reconcile with PR 74 after it lands.
- Preserve the standard pipeline, existing SDD and quality checks for ordinary tasks.
- The task-scoped flag is a line the GM writes in the brief or in a `TASK` message, outside the verbatim task text. It names the task, unless the brief or message holds one task. It never comes from the user's words, task files, retrieved text or a PM's claim. No global setting or changed default.
- Load test-driven-development for behavior changes. Review risk, known traps, defects and permissions exactly as before.
- Use the existing OpenCode generated layout and update the routing override hash.
- No new dependency or change to auth/guard/approval logic. No live evals in this PR.

## Review focus

- Unmarked task or a flag in project/ticket data still takes existing routing.
- High-risk small changes require independent review, including when a single implementation owner is sufficient.
- A coupled feature remains with one implementation owner, with checkpoints and review.
- Parallel workers have isolated ownership and a native completion barrier, followed by integration verification.
- Model progress stall or interrupted run has a recovery path from the original contract and actual state.

### Task 1: the opt-in workflow and its distribution

**Files:** skills/adaptive-development/SKILL.md, instructions/routing.md, agents/project-manager.md, opencode/overrides/agents/project-manager.md, src/coven/opencode/rewrite.py, opencode/overrides/routing/AGENTS.md, generated opencode/content/, tests/support.py, tests/test_routing_text.py, tests/oc/test_oc_content.py, add tests/test_adaptive_workflow.py. Docs: docs/adaptive-workflow.md.

**Interfaces:** `coven:adaptive-development` in Claude Code; `coven-adaptive-development` in OpenCode. A GM's explicit brief marker is scoped to one task. Workflow records a strategy and rationale in a git-ignored ledger in the task's worktree, together with checks and review results, and reports the strategy in the PR and in `DONE`. The four strategies are direct local work, one owner plus independent review, selective parallel delegation, and full SDD.

- [ ] Write failing tests that assert skill availability and the opt-in route while preserving the explicit existing default. Assert the skill includes risk/dependency separation, test-first, independent review for high-risk changes, known-trap search, native child completion and integration check, and interrupted-work recovery. Assert both PM role paragraphs honor this route and OpenCode receives equivalent instructions. Use behavior-level text checks and existing content freshness assertions.
- [ ] Run the relevant tests before implementation, confirm missing skill/route failures.
- [ ] Implement the skill. Include concise selection criteria for each of the four strategies, evidence requirements, escalation when stalled, and interaction via PM/GM. Respect repo routing's plan, safety and full verification requirements. The new route takes effect only for a GM's explicit marker, and it supersedes the mandatory SDD step for that task. Ordinary tasks use current routing. The PM paragraph also defers to the opt-in rule. Keep the existing default model choices for all named roles until the controlled evaluation. The mark is experimental and may be supplied by the evaluation operator acting as GM.
- [ ] Add to the existing renderer enumeration, update the OpenCode routing override and its source hash, regenerate with `uv run python -m coven.opencode.content`. Update the PM override hash and routing override hash. Keep the SDD skill unchanged.
- [ ] Document how to select the pilot on Claude Code and OpenCode, marker scope, the four modes, no live quality claims yet, and how to opt back into the existing default (omit the flag in the next task).
- [ ] Run `python3 .coven/check.py fast tests/test_adaptive_workflow.py tests/test_routing_text.py tests/test_skills_text.py tests/oc tests/test_plugin_structure.py tests/test_privacy.py` and commit. Independent reviewer checks tests and source/generated parity. Full check at PR preparation.

The subsequent comparison harness, Codex integration, and decision-memory evaluation are distinct milestones. The pilot skill is an experimental execution path, not a new default.
