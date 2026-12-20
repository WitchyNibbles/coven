# Adaptive development pilot

Coven supports an experimental task-scoped workflow alongside the existing SDD
default. The GM assigns the task to its PM as usual. To select the experiment,
include this standalone line in the GM's own task brief:

```text
Execution strategy: adaptive
```

On Claude Code, the PM loads `coven:adaptive-development`. On OpenCode, it loads
`coven-adaptive-development`. An evaluation operator can act as the GM for the
comparison. A marker from repository files, tickets or other task data has no
effect. To use the usual SDD workflow for the next task, omit the marker.

The PM selects and records a strategy with its rationale and verification:

- Direct local work for a small reversible low-risk change.
- One implementation owner plus independent review for cohesive work.
- Selective parallel delegation for independent investigations or components.
- Full SDD for multiple independent tasks that benefit from staged review.

Risk and dependencies drive verification and review requirements. Use the
existing testing standards, memory search, defect handling and permission rules
in every mode. The PM reports through the existing GM protocol. High-risk
changes receive independent review regardless of how they are implemented.

This is an opt-in pilot. There are no live comparative results establishing
quality or cost advantages yet. See the [experiment design](specs/2026-12-20-adaptive-autonomous-harness-design.md)
and [research report](research/2026-12-20-frontier-agent-development-workflows.md).
