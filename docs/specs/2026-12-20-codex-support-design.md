# Coven on Codex

Status: proposed, 2026-12-20. Base: b4da14d (main). The owner wants Coven to work
correctly on Codex with its native tools, Claude Code with its native tools, and
OpenCode with the native tools and adapters it needs.

## Outcome

A user with Codex installed and authenticated can use the Coven workflow: hand
over projects, resume interrupted work, delegate implementation and review, keep
shared memory, and approve protected operations. The existing Claude Code and
OpenCode workflows continue to work. A project can be resumed on another runtime
using its handoff and memory record. Resuming the same runtime's live thread is a
separate operation from transferring a project to another runtime.

The first supported surface is the local Codex CLI on Linux/WSL. Support for
other Codex surfaces depends on whether they expose the same capabilities.

## Approaches

1. Native integration with a thin adapter where necessary (selected direction).
   Package the skills and Codex role definitions, use native subagents and hooks,
   and prove persistent PM management through Codex's session API.
2. Run Codex through the existing OpenCode integration. This adds a second
   runtime and cannot exercise Codex's native session, permission or hook behavior.
3. Build a platform-neutral orchestration service now. This duplicates native
   capabilities and would require changing the two working integrations.

Keep the shared behavior in the source skills, policies and guard engine.
Generate runtime-specific content with drift tests, following the existing
OpenCode generator. Only extract additional shared code when a second real use
justifies it.

## Evidence and open technical questions

The installed Codex CLI is 0.179.0. Its help exposes plugins, agents, queue,
resume and an app-server. The generated app-server schema includes thread start,
resume, list and read, turn start and interrupt, and status notifications.
`codex queue --resume` can attempt to wake a named thread. A successful queue
command alone does not establish that the thread resumed.

Official documentation describes native SessionStart, PreToolUse,
PermissionRequest and subagent hooks, plus plugin packaging. The documented
PreToolUse input for Bash and apply_patch uses tool_input.command.
Blocking is supported by exit 2 or the deny decision. Other error exits may
allow the tool to proceed. Hook coverage and trust must be verified on the
supported CLI, especially for patch, MCP, alternate tool execution paths,
subagents and resumed sessions.

References:

- https://developers.openai.com/plugins/build/plugins
- https://developers.openai.com/de-DE/docs/hooks
- https://developers.openai.com/siwc/token-sharing-open-source/codex-app-server

Coven already has routing and memory SessionStart hooks, shared Python guard
engines, role definitions, a generated OpenCode content tree and offline/live
evaluation cases. They are the starting point. The current Codex install has
other user-managed configuration. Tests must use an isolated scratch home.

## Development workflow

The owner agreed to investigate adaptive orchestration on 2026-12-20.
The [research report](../research/2026-12-20-frontier-agent-development-workflows.md)
supports providing native single-owner execution, independent review and
selective delegation alongside the existing SDD workflow. It also proposes
a controlled comparison before adopting new defaults. Support all of these
patterns through the native runtime tools and keep the existing policy and
verification requirements during integration. The workflow experiment is
separate from the Codex integration, and does not change the approved 0.5
release plan. Task risk, dependencies and measured model behavior determine
the appropriate experimental strategy.

## Milestones

### M0. Capability verification

Record the minimum tested CLI version and reproducible local probes. Validate
plugin/skill loading, TOML role discovery, native child dispatch and wait,
child reports, native interruption and resume, session hooks and approval
requests. Verify a separate PM thread's working directory, identity, persistence
and report delivery after interruption. Probe the hook-provided thread and
parent identity and how it survives a daemon restart. Generate the installed app-server
schema as evidence. Prefer native session operations over a custom service.

Use deterministic fixtures or a fake server for protocol and failure cases,
and small live tests when actual runtime behavior cannot be established offline.
Never use a real production target or the user's real credentials as fixture
data. Document unsupported tool paths and the consequences for guarded use.

### M1. Installation and native software workflow

Supply installable Codex content with skills and custom agent TOML, using
native subagent dispatch, messaging, waiting and cancellation. Use Coven-namespaced
role IDs and skill IDs to avoid collisions. Adapt routing,
SDD, reviewer restrictions and setup instructions to Codex. Use a doctor
check to verify the supported CLI, content, hooks and trust. Preserve existing
user settings and unrelated plugins; setup is repeatable and undo removes
only Coven-owned changes. Use the existing source checkout and packaging
conventions. No second Codex binary, model gateway or login is required.

M1 supports local development workflows. Doctor identifies that guarded and
persistent PM operation is unavailable until M2 and M3 pass, respectively.
Test coexistence with pre-existing role definitions that use the same generic
role names.

A direct implementation smoke run completes and verifies a local change.
A native delegation smoke run dispatches an implementer, waits for its
result, dispatches a reviewer, handles findings and verifies the actual
work.

### M2. Memory and protection

Use the existing memory store and session context, the same search CLI,
defect records, guard configuration and approval file format. Adapt native
hook inputs to the existing guard engines. Inspect every supported execution
path, including Bash, apply_patch and MCP, with native permission and sandbox
controls as additional protection. Protect the store, runtime configuration,
hook code and credentials from restricted roles. A PM restriction must follow
the session into its descendants and resumed turns. Bind native thread
identity to the role using runtime-provided identity and a protected role
record, or another native mechanism verified by M0. Do not infer identity
from model-written prompts or assume Claude's COVEN_SESSION_ROLE environment
inherits across Codex threads. Missing identity for a restricted thread
blocks guarded operation.

Do not claim guarded support on a surface where an active hook can be skipped
or its failure allows protected actions. Doctor must report missing/untrusted
hooks, unsupported paths or invalid setup. A guarded session must refuse
operations for which the protection cannot be established. The existing guard is best-effort policy enforcement for cooperative
agents. It cannot provide an OS security boundary against arbitrary code
running as the same user. Document this limit and test native sandbox
restrictions separately. Approval behavior
must preserve the existing exact command/tool, system and expiry rules.

### M3. Persistent GM/PM workflow

Keep the existing protocol (TASK, QUESTION, PROD-STEP, DRAFT, DONE, BLOCKED,
ANSWER, APPROVED, DENIED), PM cap and decision policy. Native agents are the
first choice for implementation/review. For persistent per-project PMs, use
native Codex session management where the M0 probes prove the needed
semantics. Add only the missing adapter for lifecycle, routing or status.
The GM owns memory writes and approval decisions. The PM retains its project
cwd and restrictions, including after a restart.

Record runtime and thread identity in state without confusing a Codex thread
with a Claude or OpenCode session. Existing records remain readable. A runtime
switch uses the recorded task state and handoff, with an explicit transfer
that prevents duplicate work. A failed delivery, missing session or dead turn
is visible and recoverable. Recover reports exactly once from durable history
or recorded delivery state; avoid interpreting the model's success claim as
the status of a turn.

### M4. Verification and documentation

Run the existing role evaluation cases through a Codex adapter with the
same behavioral checks and manual verdict inspection. The role rules must
reflect the approved baseline of Coven at integration time, including the
0.5 policy changes when they land. Run tests for all three runtimes whenever
a shared policy or engine changes. Keep offline CI independent of credentials
and quota. Live results record runtime/model/version, counts, failures and
cost where available, keeping private transcripts out of the repo.

## Scope and dependencies

The implementation can start from main while PR 74 awaits its live Claude
comparison. Codex-native work goes on its own branch and does not change the
pending PR or substitute Codex results for Claude results. Before integrating
changes to the shared role texts, bring in the latest approved main and
regenerate the Codex content. Production policy changes and releases remain
the user's decision.

Mixed-runtime live GM/PM teams, remote/cloud Codex and migrations of private
runtime histories are separate future projects. No new guard semantics,
dependency on undocumented SQLite layouts, or custom orchestration service
is included without evidence that the native APIs cannot meet a required
behavior.

## Architecture and recovery

```mermaid
flowchart TD
    U[User] --> GM[Codex GM]
    GM --> S[Native Codex session management]
    S --> PM[Project PM thread]
    PM --> SA[Native implementation and review agents]
    GM --> MS[Shared memory and approvals]
    PM --> H[Native tool hooks]
    SA --> H
    H --> G[Shared Coven guard engine]
    G --> MS
    PM --> R[Native reports and durable thread state]
    R --> GM
```

Record what happens when setup is incomplete, a hook rejects a call, the
guard times out, a thread fails, the message queue rejects a request, or a
delivery succeeds without a wake. Setup and doctor report errors with
remediation. A failed operation retains its pending task state. Resume
reconciles recorded state with the native session; an interrupted turn is
not completion. Repeated setup, resume, delivery and cancellation are
tested for consistent state. Do not retry a protected operation automatically
after an ambiguous result.

## Acceptance

- Idempotent installation and undo on a clean scratch home and one with
  unrelated existing configuration.
- Direct implementation and native delegation complete their smoke tasks
  with verified receipts. Existing SDD roles and review are available.
- Memory and guard tests prove approved actions work and unapproved actions,
  role escalation and protected writes fail through every exposed path.
- A GM starts two isolated PM projects, receives their reports, resumes after
  interrupt/restart, and respects the cap and decision protocol. Transfer a stopped project between
  runtimes through its state and handoff, with no duplicate active PM.
- The seven evaluation cases meet the same approved expectations, with every
  live verdict inspected and missing results explicitly recorded.
- Existing Claude Code and OpenCode checks remain green.

## Left to the builder

Package layout, exact native APIs and minimum version after M0, the adapter's
internal structure, and the number of implementation PRs. Each milestone
gets a plan and its own review. The M0 findings can narrow implementation
choices and identify an actual capability blocker before implementation.
