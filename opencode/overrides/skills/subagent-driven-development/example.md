<!-- opencode override of skills/subagent-driven-development/example.md sha256:14c0d190a7c37cbc20bcf2f7826fb446e357dc1e24c79d9ad75fddf92f51e262 -->
# A worked example

It shows the rules of [SKILL.md](SKILL.md) on two tasks. The script names stand for the full
commands given there.

## Example Workflow

```
You: I'm using Subagent-Driven Development to execute this plan.

[Setup: worktree verified]
[Read plan file once: docs/superpowers/plans/feature-plan.md]
[Resolve workspace: sdd-workspace docs/superpowers/plans/feature-plan.md — no ledger inside, fresh start]
[Create todos for all tasks]

Task 1: Hook installation script

[Run task-brief for Task 1; dispatch the implementer (`subagent`, `agent: "implementer"`) with brief + report paths + context; ledger its `sessionID`; `await_agents` on it]

Implementer: NEEDS_CONTEXT - the brief says to install the hook in ~/.config/example-tool/hooks/,
  but the code only loads hooks from ~/.local/share/example-tool/hooks/. Following the brief
  builds a hook that never runs.

[Ledger: Ruling: install where the code loads hooks — the spec asks for a hook that runs —
  one path to change if wrong]
You: "Use ~/.local/share/example-tool/hooks/."
[Re-dispatch with the ruling (`subagent` with its `sessionID`); `await_agents` on it]

Implementer: [Later]
  - Implemented install-hook command
  - Added tests, 5/5 passing
  - Self-review: Found I missed --force flag, added it
  - Committed

[Run review-package PLAN_FILE BASE HEAD; dispatch task reviewer (`agent: "reviewer"`) with the printed path; `await_agents` on it]
Task reviewer: Spec ✅ - all requirements met, nothing extra.
  Strengths: Good test coverage, clean. Issues: None. Task quality: Approved.

[Ledger: Task 1: complete (commits a1b2c3d..d4e5f6a, review clean)]

Task 2: Recovery modes

[Run task-brief for Task 2; dispatch the implementer (`subagent`, `agent: "implementer"`) with brief + report paths + context; ledger its `sessionID`; `await_agents` on it]

Implementer: [Later]
  - Added verify/repair modes
  - 8/8 tests passing
  - Committed

[Run review-package PLAN_FILE BASE HEAD; dispatch task reviewer (`agent: "reviewer"`) with the printed path; `await_agents` on it]
Task reviewer: Spec ❌:
  - Missing: Progress reporting (spec says "report every 100 items")
  Issues (Important): Magic number (100)

[Fix round 1: resume the implementer (`subagent` with its `sessionID`) with both findings; `await_agents` on it]
Implementer: Added progress reporting, extracted PROGRESS_INTERVAL constant.
  Re-ran test/recovery.test.js — 10/10 passing. Fix report appended.

[Run review-package PLAN_FILE FIX_BASE HEAD; dispatch scoped re-review (`agent: "reviewer"`); `await_agents` on it]
Re-reviewer: Missing progress reporting — ADDRESSED (src/recovery.js:41).
  Magic number — ADDRESSED (src/recovery.js:7). New breakage: none.
  Verdict: all findings addressed.

[Ledger: Task 2: fix round 1/5 (2 addressed, 0 open; commits d4e5f6a..b7c8d9e)]
[Ledger: Task 2: complete (commits d4e5f6a..b7c8d9e, review clean)]

...

[After all tasks]
[Run review-package PLAN_FILE MERGE_BASE HEAD; dispatch the final code review with `agent: "final-reviewer"`, no model named; `await_agents` on it]
Final reviewer: All requirements met. Deferred minors triaged: none block merge.

[Collect every ledger line with `Ruling:` for the final message]
You: Rulings I made:
  1. Task 1: install where the code loads hooks — the spec asks for a hook that runs —
     one path to change if wrong

[Delete this plan's workspace — the record now lives in git]

Done! Using superpowers:finishing-a-development-branch.
```
