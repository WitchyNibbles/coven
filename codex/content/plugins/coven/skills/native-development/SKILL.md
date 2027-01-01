---
name: native-development
description: "Execute assigned local development work with test-first implementation, native Codex delegation where valuable, and verified results."
---

# Native development

Use this skill for a concrete task already assigned by the user or the
parent agent. Keep repository instructions, scope, user decisions,
permission boundaries and safety requirements in force.

## Choose a workflow

Read the task and applicable project instructions. Identify the acceptance
criteria, existing tests, relevant known failures and changed interfaces.

- For small reversible work, use one owner and run the applicable checks.
- For coupled changes, use one owner with checkpoints and independent review
  when the change materially affects behavior.
- For independent investigation or implementation workstreams, use native
  subagents with bounded ownership, preferably isolated worktrees for
  parallel writers. Agree interfaces and test the combined result.
- For high-impact changes such as permissions, production guard logic,
  important business rules or data integrity, require independent review
  and tests of negative and failure paths regardless of task size.

## Implement and verify

For behavior changes, use test-first implementation. Write the regression
test, demonstrate failure, implement the smallest complete change, run it
again and run the repository's required checks. Load `coven:clean-code`
when writing or reviewing Python or TypeScript. If the task requires a
design or plan, write one before starting implementation.

When delegating, use the native Codex subagent tools exposed by the current
session. Spawn `coven-explorer` for focused investigation,
`coven-implementer` for one bounded task from a written plan, and
`coven-reviewer` for independent task review. Use `coven-final-reviewer`
for a whole-branch review. Provide the task, acceptance criteria, owned
files, applicable constraints and expected verification evidence. Do not
assume a role file imposes sandbox or approval permissions; those are
inherited from the parent session.

Use the native agent messaging and waiting tools to steer and wait for
each child's result before taking dependent action. Close completed
threads using native controls. Do not introduce shell polling loops.
Before the review, after a fix round too, read the choices an
implementer's report lists: one about behavior, permissions, security or
secrets, and any question, is decided by the same rules as your own, by
the user or the parent agent where you may not decide it.
If delegation is unavailable, perform direct local work, report which
independent verification could not run, and do not claim it happened.

After a failed check, address the cause and rerun checks. When work stalls
or the session is interrupted, recover the original contract, inspect
the actual diff and the last checks, and continue without duplicating
completed work. A successful child report is not verification by itself.

For a repo with the Coven standard, use
`python3 .coven/check.py fast <relevant tests>` during development and
`python3 .coven/check.py full --base <base>` before a PR. Otherwise run the
repo's required checks. Report exact commands and receipts, commit only
within assigned authority, and say what remains unverified.
