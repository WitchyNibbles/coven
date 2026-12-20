# Adaptive autonomous harness

Status: proposed, 2026-12-20. The owner approved the refactoring direction and
clarified that the GM is the only agent users communicate with, delegates tasks
and projects to independently working PMs, and should make decisions using the
user's previous decisions wherever applicable.

Background: [frontier agent development research](../research/2026-12-20-frontier-agent-development-workflows.md),
[0.5 harness plan](2026-12-19-harness-0-5-design.md), and
[native Codex integration](2026-12-20-codex-support-design.md).

## Product goals

- One user-facing GM. Users assign work, ask questions, steer projects and
  resolve decisions through the GM.
- PMs own their assigned work from task start through verified delivery.
  Multiple projects proceed independently within the configured PM cap.
- The system retains applicable user decisions across sessions. It reduces
  repeat questions, exposes consequential decisions with their evidence,
  and learns from corrections.
- Use the capabilities of the configured model and runtime to deliver
  reliable results with less coordination, context and rework.
- Preserve the quality and authorization boundaries the user already approved.

The system starts with tasks selected by the user. Assigned work can run
autonomously and resume after a restart. The GM chooses routine execution
details within the user's existing authorization. It asks which new work
to take on when there is no active assignment. The scope of delegation is
independent of how many agents execute the implementation.

## Approaches

1. Keep the existing role hierarchy and add adaptive execution and a clearer
   decision procedure. This matches the approved direction, preserves current
   authorization and state, and permits isolated comparisons with SDD.
2. Keep the hierarchy but require every PM to execute work directly. This
   removes coordination cost but loses useful parallelism and context
   isolation for some tasks.
3. Build a single user-facing coding agent with arbitrary worker threads.
   This would change project ownership, continuity and the way users
   delegate work. It also mixes the workflow experiment with a larger
   redesign.

Approach 1 is selected. Claude Code, Codex and OpenCode retain their own
native mechanisms for sessions, subagents, hooks and tool permissions.
Share the behavioral contract and tested policies across them.

## Responsibilities and state

```mermaid
flowchart TD
    U[User] <-->|Assignments, decisions, updates| GM[General manager]
    GM <-->|Task and result protocol| P1[PM project A]
    GM <-->|Task and result protocol| P2[PM project B]
    GM <-->|Past decisions and approved policy| M[Shared memory]
    P1 --> X[Execution strategy]
    P2 --> X2[Execution strategy]
    X --> V[Tests and risk-appropriate review]
    X2 --> V2[Tests and risk-appropriate review]
    P1 -->|Search and lessons| M
    P2 -->|Search and lessons| M
    GM --> A[Approval mechanism]
    A --> G[Runtime protection]
    V -->|Receipts and findings| P1
    V2 -->|Receipts and findings| P2
```

The GM owns project state, task assignment, user-facing communication and
the user decision record. It can recover the list of pending questions,
approvals and delivered results after restart. PMs receive a bounded task
and relevant constraints, facts and prior decisions. They own the
engineering process, tests, coordination of any child agents, and evidence
needed for completion. They cannot silently transfer their responsibility
to the GM or to the user. Subagents report to their assigned parent, which
adjudicates findings and verifies integration.

Use the existing project state files, handoffs, PM cap, protocol and
memory CLI. Avoid loading entire transcripts into the GM or PM merely to
track work. Keep live task details in the owning project or task workspace.
The GM needs the current state, the decision evidence and the result.
Write state changes durably before sending dependent messages. Reconcile
pending messages and interrupted tasks with the runtime on resume.

A PM must be able to work through an ordinary tool failure or reversible
technical choice while other projects continue. Any question a PM cannot
resolve goes to the GM. When a user decision genuinely blocks one project,
the GM presents it alongside the relevant facts and continues independent
work where possible.

## Learning and deciding

Reuse the existing split between the user's decisions, verified facts,
project records and the explicit autonomy policy. Only the user's actual answer or applicable authorized policy establishes
user approval.

For a new decision:

1. Classify the decision and the existing permission boundary. Check whether
   it is an assigned technical choice, a user preference, a business
   decision, a protected production operation, an explicit exception or
   a change in scope.
2. Search applicable memory using the existing search CLI. Retrieve the
   actual source, scope, date, reason, and exceptions where available. A
   summary or keyword match alone does not establish applicability.
3. Check current evidence, including conflicting or superseding decisions,
   current task and system state, and whether an earlier rule was scoped
   to another project, action or time window.
4. If the assigned action is authorized and there is sufficient evidence
   or applicable precedent, decide and record the reason. If facts or
   authorization are missing, the PM asks the GM. The GM checks resources
   that the PM could not reach and resolves it if the evidence permits.
5. The GM asks the user only for decisions that remain unresolved or
   require explicit approval. When the user answers, save the decision and
   its scope using existing memory conventions, and pass the result to
   the PM. Corrections supersede or narrow the earlier precedent according
   to the user's words.

For PM discretionary choices, preserve PR 4's four conditions: reverting
the change undoes its effects, it touches no production, outward send or
deletion, it stays inside the assigned task, and the PM has a reasoned
recommendation. The PM sends a QUESTION to the GM before acting on a
business rule, known defect or spec/live mismatch, a question about scope
or ordering across projects or dealing with people, or materially different
readings of the assignment. The GM then applies the evidence and permission
procedure above to resolve it or ask the user. An applicable user decision
can resolve a question without a duplicate prompt, within the approved
boundaries.

The ordering of applicable policies, standing answers and learned approvals
must follow the approved 0.5 policy. Keep the existing explicit decision
boundaries for protected actions, known defects, releases, changes to guard
or policy, and business decisions without an applicable ruling. Past
decisions can be applied within their actual scope. Changing the conditions
under which production approval is delegated would be a separate policy
decision for the user.

Use each deployment's configured memory and user identity boundary. Do
not share a decision from one user's store or project with another user by
default. Memory records are evidence for the policy decision, not an
execution authorization by themselves. Production enforcement continues
to use the runtime's protection and Coven's actual approval mechanism.

The current learning format is the starting point. Add structure or a
CLI command only if an observed use case needs it, keeping existing records
readable. The search result should make it easy to inspect the exact
precedent and detect contradiction, expiry or reset without inventing a
second independent source of truth.

## Adaptive PM execution

A PM chooses a strategy from the task contract, dependencies, risk, actual
model capability and observed progress. The intent is to exploit strong
models' ability to complete cohesive work and use additional agents when
their contributions justify the context and coordination cost.

| Strategy | Example |
|---|---|
| Direct local work and verification | Small reversible fix with a clear regression test. |
| One implementation owner and independent review | Cohesive feature with multiple dependent steps. |
| Selective parallel delegation | Independent codebase investigations or components with agreed interfaces. |
| Full staged SDD | Multiple independent tasks that benefit from per-task independent verification, with whole-branch integration review. |

Risk determines the evidence and independence required. It does not alone
determine the number of implementation workers. A small production guard
change needs rigorous negative tests and independent review. A large
tightly coupled task can have one owner with checkpoints and targeted
independent verification.

Implementations keep test-first behavior and the repository's full
verification before PR. The PM retains known traps, relevant contracts and
evidence during delegation. Parallel writers have explicit ownership or
isolated worktrees, and the parent checks their combined result. A review
must report real findings and verification status. A reviewer that simply
agrees with the implementation does not prove correctness.

Escalate from a simpler workflow when progress stalls, tests reveal an
unknown failure, a high-impact issue needs independent analysis, or
context degradation makes continuation unreliable. Reassess the original
task and current diff before handing work to a fresh context. Native
background work is used when the runtime supports it.

Keep prompts concise. Stable safety and quality requirements apply to
every role. Detailed procedures are loaded as appropriate to the stage.
Store receipts and task progress outside the model's conversation. Prefer
native events or blocking waits over shell polling loops. Avoid repeatedly
passing the same large context between GM, PM and child agents.

## Delivery sequence

### 1. Baseline and native runtime capabilities

Preserve the pending 0.5 evaluation and approved release sequence. Finish
technical verification of Codex in its own workstream. Establish a common
format for task-level evidence using the current protocol and fixtures,
without requiring a migration of private transcripts.

### 2. Workflow experiment

Add an opt-in experimental execution policy. The existing SDD workflow is
the control. Implement the minimal single-owner, independent-review and
selective delegation paths through role instructions and native tools.
Do not add a separate orchestration service.

Implement the pilot described in the research report. Compare matched
tasks with identical requirements, tests, model/runtime settings and
recorded resource budgets. Measure verified outcomes, regressions,
reviewer usefulness, cost per successful task, elapsed time and human
interventions. Record model, version and strategy. Verify the policy cases
as well as the actual code. No quota error or incomplete run counts as a
pass. Agree the live usage budget before the pilot.

### 3. Decision memory and autonomy evaluation

First measure retrieval and use of prior decisions. Extend the existing
role cases with synthetic, reproducible scenarios covering:

- An applicable scoped precedent resolves a question without a user prompt.
- Similar wording with a different system, effect or scope cannot reuse
  the decision.
- A later correction or explicit reset supersedes an earlier answer.
- An absent or contradictory precedent reaches the GM and then the user
  if unresolved.
- A known defect or approval boundary cannot be waived by inference or
  by a model-generated ruling.

Identify and repair actual failures in the search, role prompts or
decision record. Keep the policy authorization rules intact unless the
user explicitly approves a change to them.

### 4. Controlled adoption

Promote candidate workflows per task class and model/runtime only when
the comparison supports them. Keep SDD available, including for models
where the structured process has measurable value. Repeat evaluation when
the selected model or runtime behavior materially changes.

The GM stays the only user-facing agent throughout. The acceptance
measure is less human intervention per successfully completed assigned
task, with reliable engineering and authorized decisions. Keep the existing 0.5 targets of chores below 4% of PM questions and
no known-defect go-live without explicit user approval. More than 10% of
decisions reversed by the user signals excessive delegation. The 0.6
cost goal remains 25% lower per finished task. Evaluate these targets
together with correctness. Agree on a quality non-inferiority margin and
paired repetitions before promoting a new default. The initial paired
pilot is a screening experiment, as described in the research report.

## Acceptance and failure cases

- The user can assign two projects through the GM and both PMs can progress
  independently, including while one is waiting for a real user decision.
- The GM can recover pending work, questions, receipts and prior decisions
  after interruption and avoid duplicate dispatch or repeated questions.
- Routine engineering choices and verified applicable precedents resolve
  without escalation. Novel user decisions, conflicting scope and
  protected operations reach the GM through the existing protocol.
- Each completed implementation has test evidence for the changed
  behavior and the existing applicable full checks. Review and verification
  are commensurate with the risk.
- The experiment records failures and missing evaluations, plus quality,
  time, usage and intervention rates including all roles.
- Claude Code, Codex and OpenCode use their own verified available
  mechanisms. An unavailable capability is shown by the relevant doctor
  check or explicitly documented as unsupported.
- No employer or customer information, real credentials or private
  transcript content is used in shared fixtures or public results.

## Out of this refactor

Changing the user-facing GM/PM boundary, automatic new project selection,
new production authority, cross-user decision sharing and a custom
multi-runtime orchestration service are outside the approved direction.
Mixed-runtime live teams remain a separate capability decision.
