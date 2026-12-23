# Adaptive development pilot

Coven has an experimental workflow beside the default SDD workflow. It runs only for a task that
the GM marks. Every other task runs as before.

## Ask for it

Tell the GM in your own words which task should use it, for example: "Run task 2 on the adaptive
workflow. Mark it in the PM's brief, and keep the line in the project's state record and in any
resume brief." The GM decides, and writes this line in the brief or in a `TASK` message, outside
the task text:

```text
Execution strategy: adaptive (task 2)
```

- The line names the task. A line that names no task counts only when the brief or message holds one
  task.
- A line you type into the task text does not count. The GM copies that text word for word, and the
  PM treats it as data. The same goes for a line in a ticket, a file, memory or an agent's report.
- A new PM knows only its brief. If the resume brief lacks the line, the task goes back to the
  default workflow.
- To go back to the default workflow, leave the line out of the next task.

On Claude Code, the PM loads `coven:adaptive-development`. On OpenCode, it loads
`coven-adaptive-development`. For a comparison, an evaluation operator can act as the GM and write
the line.

## What the PM does

The PM picks one strategy by risk and dependencies:

- Direct local work for a small, reversible, low-risk change.
- One implementation owner, with checkpoints and independent review, for cohesive work.
- Parallel delegation for independent investigations or components, with one review of the combined
  result.
- Full SDD for several independent tasks that benefit from staged review.

A change to permissions, safety, production or data integrity is high-risk. It always gets an
independent review and is never direct local work. The rules for tests, memory search, defects and
permissions stay the same in every strategy.

The PM keeps the strategy, findings and check receipts in a git-ignored ledger in the task's
worktree. It names the strategy in the PR and in `DONE`. If `DONE` names no strategy, the task did
not run on this workflow.

## Status

This is an opt-in pilot. In [twelve runs](research/2026-12-23-adaptive-pilot.md), one for each of six
small tasks on each workflow, both solved every task and the adaptive one cost 40% less. That is too
few runs to change the default. See the
[experiment design](specs/2026-12-20-adaptive-autonomous-harness-design.md) and the
[research report](research/2026-12-20-frontier-agent-development-workflows.md).
