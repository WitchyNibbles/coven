<!-- opencode override of skills/subagent-driven-development/SKILL.md sha256:5a8b4503ddf0ff9a16428eacc235db2c0ef9967a065f4f5bc160634ccd26bb24 -->
---
name: subagent-driven-development
description: Use when executing implementation plans with independent tasks in the current session
---

<!-- Adapted from obra/superpowers @ bb92a77 (MIT), see LICENSE and the repo's NOTICE. coven changes: roles are the agents `implementer`, `reviewer` and `final-reviewer`; reviewers re-run targeted checks and verify `.coven/check.py` receipts; routine reviews leave the model out (the reviewer's configured model), final whole-branch reviews use `final-reviewer` and name no model. OpenCode changes: dispatch is the `subagent` tool, children are awaited with `await_agents`, fix rounds 1-3 resume the implementer by `sessionID`, scripts are called by the skill's base directory. -->

# Subagent-Driven Development

Execute the plan with a fresh implementer subagent per task, a task review (spec compliance + code
quality) after each, and a broad whole-branch review at the end.

Subagents never inherit your session's context or history: you construct exactly what they need.

**Narration:** between tool calls, narrate at most one short line — the ledger and the tool results
carry the record.

**Continuous execution:** execute all tasks from the plan without stopping. Do not pause to check in
with your human partner between tasks: no "Should I continue?" prompts, no progress summaries. The
only reasons to stop are the four named below, or all tasks complete.

**Rulings, not stalls.** A running plan does not wait on a human. Conflicts, ambiguities, plan
defects, a cap you would have asked to exceed — decide them. The spec is the binding authority, the
plan is its argument, and your judgment settles what neither answers. Record every decision in the
ledger as `Ruling: <what you decided> — <why> — <what it costs if wrong>`, and keep going.

Four things stop you, and only these: an irreversible or destructive operation; a security-sensitive
action; a side effect outside this worktree that norms say you ask about first (a merge, a push to a
shared branch, a publish); and a plan so broken that every path forward is a guess. For those, stop
and ask.

In a project manager session, the `Decisions` steps of the project-manager role win over this
section: what they make a `QUESTION` is asked, and only the work that needs the answer waits.

## When to Use

Use this skill when you have an implementation plan whose tasks are mostly independent. With no
plan, or with tightly coupled tasks, work by hand or brainstorm first. When your human partner chose
inline execution, or there is no subagent tool, use superpowers:executing-plans.

Two files beside this one are read on demand:

- When you are unsure how a step looks in practice (a question, a fix round, a ledger line), read
  [example.md](example.md): one short run from setup to finish.
- When you are unsure which step comes next, weigh inline execution against this skill, or feel like
  leaving out a review, a re-review or a ledger entry, read [process.md](process.md): the process as
  a diagram, the comparison, and the usual excuses with their answers.

## Setup

Ensure the work happens in an isolated workspace: use superpowers:using-git-worktrees to create one
or verify the existing one. Never start implementation on a main/master branch without your human
partner's explicit consent.

Conversation memory does not survive compaction, and controllers that lost their place have
dispatched whole completed task sequences again. Track progress in a ledger file, not only in todos.

- Each plan owns a workspace (`<base directory of this skill>` below is this skill's folder; the
  `skill` tool prints it as `Base directory for this skill: <dir>` when the skill loads): at skill
  start, run
  `bash "<base directory of this skill>/scripts/sdd-workspace" PLAN_FILE`. It prints the plan's git-ignored
  directory (under `<repo-root>/.superpowers/sdd/`), home to every artifact for THIS plan: ledger,
  briefs, reports, review packages. Another plan's directory is never yours to read or write.
- Check for this plan's ledger at `<workspace>/progress.md`. If its first line names your plan file,
  tasks with a `Task <N>: complete` line are DONE — do not re-dispatch them; resume at the first task
  without one. A task whose last line is a fix round is mid-loop: resume the loop at the next round.
  A ledger whose first line names a different plan file — or a stray ledger at the old flat path
  `.superpowers/sdd/progress.md` — is another plan's progress: leave it in place and start your own.
- Create the ledger with its identity as the first line: `# SDD ledger — plan: <plan file path>`.
- After compaction, trust the ledger and `git log` over your own recollection. `git clean -fdx`
  destroys the workspace; if that happens, recover from `git log`.

Read the plan once, note its context and Global Constraints, and create a todo per task with
`todowrite`. If the plan names a Spec, read that too: conflicts inside the plan resolve against it. A plan with no reachable
spec gets a ledger note saying so — rulings made without one are provisional.

Before dispatching Task 1, scan the plan once for conflicts, writing down what you checked as you
check it:

- tasks that contradict each other or the plan's Global Constraints
- anything the plan explicitly mandates that the review rubric treats as a defect (a test that
  asserts nothing, verbatim duplication of a logic block)

The scan's output is a table in the ledger, not a verdict. One row for every pair of tasks that share
a file or an interface: the two tasks, what one produces against what the other consumes, and what
you found. One row for every task: whether its own text agrees with itself — the tests it specifies
against the code it specifies, the files it creates against the files it later touches. "The scan is
clean" without those rows is not a scan you ran.

Rule on everything you find before execution begins — each finding against the plan text that
mandates it — and record the ruling beside its row. If the scan is clean, proceed without comment.
The review loop remains the net for conflicts that only emerge from implementation.

## Model Selection

Each agent runs on its configured model (`agents.<agent id>.model` in the profile config). The
`subagent` tool has no effort setting, so the one thing you can change for a task is `model`:

- Leave `model` out for a routine task, a transcription task (the plan holds the complete code), a
  routine task review or re-review.
- Name a more capable model for a task with design judgment, integration across many files, a
  review of a risky or subtle diff, such as a concurrency change, and the fresh implementer from
  fix round 4 on. If the profile has no more capable model, leave `model` out.

A model too weak for the task comes back as extra turns and fix rounds.

The final whole-branch review dispatches the `final-reviewer` agent (`agent: "final-reviewer"`)
and names no model: that agent's configured model applies. The explorer names none either.

Never dispatch an implementer or a reviewer under any other agent id: it would run on that agent's
own model or your session's, and lose the agent's rules.

## The Task Loop

**Batch small same-shape work.** When the plan lists several tasks that are each a small, independent
edit of the same kind — the same one-line fix, constant change, or field addition repeated across
files — compose ONE dispatch brief listing every file and its change, send the whole batch to a
single subagent, and review its diff as one unit. Reserve one-dispatch-per-task for work that needs
its own judgment, its own tests, or its own review surface.

Hand artifacts over as files: everything you paste into a dispatch prompt, and everything a subagent
prints back, stays in your context for the rest of the session.

**Dispatching and awaiting:** the `subagent` tool takes `agent` (the agent id), `description`,
`prompt`, an optional `model` and an optional `sessionID` (a follow-up to an existing child session).
It always runs in the background and returns the child's `sessionID` at once, not its report. Keep
each returned id in the ledger beside its role and task: the ids not yet reported are your pending
set. Before you read any report or act on a child's work, call
`await_agents({ids: <pending only>, mode: "all"})` — pass only the ids still pending (the result
lists them under `pending`); the tool keeps no cursor, so an id that already reported comes back at
once. `mode: "any"` returns as soon as one of several independent children has reported. The result
lists each child's `sessionID` and `state` under `done`; each child's report follows as a
`<subagent>` message. `completed`, `error` and `cancelled` are final.
A `running` or progress report is not a result. The child still has background work, and the wait
goes on. A child that ended with `ended-without-report` gave no status — its last text is in the
result's `report`; resume it with its `sessionID` and ask for the report. A child that came back as
`removed` is gone: dispatch a fresh child carrying the brief path, the report-file path and the
current HEAD.

**Waiting on dispatched subagents:** never poll `await_agents` with short timeouts, and never sit
in one silent, open-ended wait either. While you have local work — ledger updates, packaging the next
review, reading reports — keep working; child results arrive on their own. When you are genuinely
idle, wait in bounded stretches (five to ten minutes: pass `timeoutSeconds` of 300 to 600; a timeout
is a result with `timedOut: true` and the ids still pending, not an error), and between stretches
post one line of status and reconcile your live children: call `await_agents` again with the pending
ids, and chase any that finished without reporting.

### 1. Dispatch the implementer

Dispatch it with the `subagent` tool as `agent: "implementer"`, with a `description` and a `prompt`
made from the template [implementer-prompt.md](implementer-prompt.md). Record BASE (`git rev-parse HEAD`) before
dispatching — the review package and fix-round diffs need it.

- **Task brief:** before dispatching an implementer, run
  `bash "<base directory of this skill>/scripts/task-brief" PLAN_FILE N` — it extracts the task's full text to a
  uniquely named file and prints the path. The brief stays the single source of requirements: exact
  values (numbers, magic strings, signatures, test cases) appear only there. Your dispatch should
  contain: (1) one line on where this task fits in the project; (2) the brief path, introduced as
  "read this first — it is your requirements, with the exact values to use verbatim"; (3) interfaces
  and decisions from earlier tasks that the brief cannot know; (4) your resolution of any ambiguity
  you noticed in the brief; (5) the report-file path and report contract. Never make a subagent read
  the whole plan file.
- **Known traps:** before dispatching, run `coven memory search <words>` with the two or three words
  that name the tool, the command or the system the task uses, and once more with other words and
  `--all` when no entry fits (a lesson may stand under another project). Open an entry whose lines
  show a mistake this task could repeat. What applies goes into the implementer's prompt and the
  reviewer's under `## Known traps`: at most 5 lines, each the trap and how to avoid it. With none,
  leave the part out.
- **Report file:** name the implementer's report file after the brief (brief `…/task-N-brief.md` →
  report `…/task-N-report.md`) and put it in the dispatch prompt. The implementer writes the full
  report there and returns only status, commits, a one-line test summary, the choices the brief left
  open, and concerns.
- A dispatch prompt describes one task, not the session's history: paste no summaries of earlier
  tasks. A fresh subagent needs its task, its known traps, the refused-calls rule in a project
  manager session, the interfaces it touches, and the global constraints. Nothing else.
- The dispatch carries the no-subagents contract (it is in the implementer template): the implementer
  never dispatches subagents — not helpers, and never a reviewer. Review arrives from you, after the
  report. A reviewer that a worker started is a defect to flag, not extra assurance. Here
  `experimental.subagent_depth` is 1, so a subagent cannot start another subagent at all.
- If an earlier task parked a finding in the area this task touches, carry a pointer to that ledger
  entry in the dispatch.
- Record the implementer's `sessionID` from the dispatch result in the ledger — fix-loop rounds 1-3
  resume this child by passing it to `subagent` as `sessionID`.
- Dispatch implementers in parallel only for independent tasks, each with its own files or its own
  worktree, made from this branch's HEAD; otherwise one at a time. With a worktree each, review each
  branch, then bring its commits into this one with `git cherry-pick` and run the fast check on the
  result. In a shared worktree, commits mix and another task's open edits make a check `dirty=yes`:
  wait until all have reported, resume each implementer to run its check again and append the
  receipt, and review the tasks as one package with every brief and every report.

### 2. Handle the report

Read the choices the report lists, after a fix round too. One about behaviour, permissions, security
or secrets, and any question, goes through the same rule as your own (in a project manager session,
the `Decisions` steps), before the review.

Implementer subagents report one of four statuses:

**DONE:** make the review package and dispatch the task reviewer (step 3).

**DONE_WITH_CONCERNS:** read the concerns before proceeding. If they are about correctness or scope,
address them before review. If they're observations (e.g., "this file is getting large"), note them
and proceed to review.

**NEEDS_CONTEXT:** provide the missing context and re-dispatch.

**BLOCKED:** the implementer cannot complete the task. Assess the blocker:
1. If it's a context problem, provide more context and re-dispatch with the same model
2. If the task requires more reasoning, re-dispatch with a more capable model
3. If the task is too large, break it into smaller pieces
4. If the plan itself is wrong, rule on the correction, ledger it, and re-dispatch with the ruling carried in the dispatch

**Never** ignore an escalation or force the same model to retry without changes.

### 3. Review the task

Every review dispatch (task reviewer, re-review) uses the `reviewer` agent
(`agent: "reviewer"`); the template here is
[task-reviewer-prompt.md](task-reviewer-prompt.md). Per-task reviews are task-scoped gates; the broad
review happens once, at the end (Final Review).

Never skip the task review, and never accept a report missing either verdict — spec compliance AND
task quality are both required. Implementer self-review never replaces the task review.

- **Review package:** run
  `bash "<base directory of this skill>/scripts/review-package" PLAN_FILE BASE HEAD` and pass the reviewer the
  file path it prints (or, without bash: `git log --oneline`, `git diff --stat`, and `git diff -U10`
  for the range, redirected to one uniquely named file). The output never enters your own context. Use
  the BASE you recorded before dispatching the implementer — never `HEAD~1`, which silently drops all
  but the last commit of a multi-commit task. Never dispatch a task reviewer without a diff file.
- **Reviewer inputs:** the task reviewer gets three paths — the same brief
  file, the report file, and the review package — plus the global constraints
  that bind the task and the `## Known traps` lines its implementer got. When several tasks are
  reviewed as one package, it gets one brief path and one report path per task.
- The global-constraints block is the reviewer's attention lens. Copy the binding requirements
  verbatim from the plan's Global Constraints section or the spec: exact values, exact formats, and
  the stated relationships between components ("same layout as X", "matches Y"). Leave the process
  rules (YAGNI, test hygiene, review method) to the template.
- Do not add open-ended directives like "check all uses" or "run race tests if useful" without a
  concrete, task-specific reason.
- The reviewer re-runs the exact `python3 .coven/check.py fast <the implementer's test
  paths>` command the implementer pasted. Its receipt must show `exit=0`, `dirty=no`,
  `runner=uv`, and `sha=` equal to the reviewed HEAD; the implementer's receipt must match
  it on `exit=`, `format=`, `lint=`, `types=`, `tests=` and `coverage=`, and show
  `dirty=no` and `sha=` equal to the reviewed HEAD. A missing receipt, a
  mismatch, `runner=override`, or `tests=0` for a task that changed behaviour is a
  finding (`runner=uv` means every project ran its own locked tools: uv for Python, the
  lockfile's installed packages for TypeScript; `override` means `COVEN_CHECK_RUNNER`
  replaced them). The reviewer also runs every test file the diff adds or changes that the pasted
  command leaves out; an omitted test file the diff touches is a finding. In a repo
  without `.coven/`, the reviewer runs the repo's own test command for the named tests
  and reports exactly what it ran.
- Do not pre-judge findings — never instruct a reviewer to ignore or not flag a specific issue. If
  you believe a finding would be a false positive, let the reviewer raise it and adjudicate it in the
  review loop. If the prompt you are writing contains "do not flag," "don't treat X as a defect," "at
  most Minor," or "the plan chose" — stop: you are pre-judging.

The task reviewer may report "⚠️ Cannot verify from diff" items — requirements that live in unchanged
code or span tasks. They do not block the rest of the review, but you must resolve each one yourself
before marking the task complete. An item you confirm as a real gap is a failed spec review: it
enters the fix loop with the other findings.

### 4. The fix loop

The loop triggers when the review reports spec ❌, any Critical or Important finding, or a ⚠️ item you
confirmed as a real gap.

Before the loop starts, two routes leave it immediately:

- Minor findings never enter the loop. Record them in the progress ledger as you go
  (`Task <N>: minor (deferred): <one-liner>`), and point the final whole-branch review at that list so
  it can triage which must be fixed before merge.
- A finding labeled plan-mandated — or any finding that conflicts with what the plan's text requires —
  is yours to rule on: decide with the spec as the binding authority, and ledger the ruling before you
  act on it. Do not dismiss the finding because the plan mandates it, and do not dispatch a fix that
  contradicts the plan without a recorded ruling.

Everything else enters the loop and leaves it only fixed, or adjudicated at the cap. A fix round is
one fix dispatch plus one scoped re-review, however small the fix. Five rounds maximum per task:

**Rounds 1-3 — resume the original implementer.** Call `subagent` with `agent: "implementer"`, the
recorded `sessionID` and the open findings, verbatim, as the `prompt`; the resumed child is pending
again, so put its id back in your pending set and await it. If that session is gone (`removed`),
dispatch a fresh implementer carrying the brief path, the report-file path, and the findings.

**Rounds 4-5 — dispatch a fresh implementer on a more capable model** (per
Model Selection; a new `subagent` call with no `sessionID`), with the brief path, the report-file path, the open
findings, the `## Known traps` lines, and this framing: "A prior implementer attempted this task
[N] times; you own it now. Read the report file for what was tried."

**Every round, either way:** the implementer fixes, commits, re-runs the check on the tests covering
the amended code, appends its fix report to the same report file, and returns the short contract.
Name the covering test files in the fix message — a one-line fix does not need the whole suite.
Before re-dispatching the reviewer, confirm the fix report contains the covering test paths, the
check command line and the receipt line; dispatch the re-review once all three are present.

**The re-review is scoped.** Run
`bash "<base directory of this skill>/scripts/review-package" PLAN_FILE FIX_BASE HEAD`, where
FIX_BASE is the head the previous review saw, and dispatch
[re-review-prompt.md](re-review-prompt.md) with the findings list, the brief, the report file, and
the printed diff path. The re-reviewer verdicts each finding ADDRESSED or NOT ADDRESSED and flags new
breakage in the fix diff only. New Critical/Important breakage in the fix diff joins the open
findings list. Out-of-scope observations go to the ledger as deferred minors — they never extend the
loop.

**After each round,** append to the ledger:
`Task <N>: fix round <R>/5 (<X> addressed, <Y> open — <finding one-liners>; commits <a7>..<b7>)`

Never fix findings yourself in the controller session: controller fixes skip review.

**The breaker.** When round 5's re-review still leaves findings open, stop dispatching. Adjudicate
each open finding yourself:

- **The reviewer is wrong, or the point is contestable:** park it —
  `Task <N>: parked — <finding> — Ruling: <why the code stands>`. The final review sees both sides.
- **Real, but nothing downstream builds on it:** park it the same way, with a ruling that says it's
  real and deferred.
- **Real and load-bearing** — a later task builds on it, or it reveals a plan defect: never park it
  silently. Rule on the smallest change that unblocks the dependent work, ledger it as
  `Task <N>: Ruling: <finding> — <what you decided and why>`, and carry it into the next task's
  dispatch. With the ruling in the ledger, complete the task (step 5). Stop only when the defect
  leaves every path forward a guess.

Adjudicate only at the cap: earlier, to end a loop, is pre-judging with a different name. Every
adjudication is a ledger entry — a silent discard is forbidden, also of a finding you think is
obviously wrong.

### 5. Complete the task

When the review comes back clean — or every open finding is parked with a ruling at the cap — append
the completion line to the ledger in the same message as your other bookkeeping. A load-bearing
finding with its ruling in the ledger counts here like a parked one.

- `Task <N>: complete (commits <base7>..<head7>, review clean)`
- `Task <N>: complete (commits <base7>..<head7>, <K> parked or ruled on)` after a tripped breaker

Then mark the todo complete and move on. Never move to the next task while the review has open
Critical/Important issues that are neither fixed nor parked-with-ruling at the cap.

## Final Review

Run `bash "<base directory of this skill>/scripts/review-package" PLAN_FILE MERGE_BASE HEAD`
(MERGE_BASE = the commit the branch started from, e.g. `git merge-base main HEAD`) and include the
printed path in the final review dispatch. Dispatch the
`final-reviewer` agent as Model Selection says, using the template of
`coven:requesting-code-review`, [code-reviewer.md](../requesting-code-review/code-reviewer.md), which
requires the full-mode check receipt for the branch HEAD. Point it at the ledger's deferred-minor and
parked lines so it can triage which must be fixed before merge.

If the final whole-branch review returns findings, dispatch ONE fix subagent with the complete
findings list — not one fixer per finding. Then run exactly one scoped re-review of the fix wave on
the `reviewer` agent, over the fix range
(`bash "<base directory of this skill>/scripts/review-package" PLAN_FILE FIX_BASE HEAD`,
[re-review-prompt.md](re-review-prompt.md)). There is no second fix wave. Adjudicate any residual
findings as in the task loop's breaker: park with rulings, or rule on the load-bearing ones and
ledger what you decided. Only the four classes above stop you here. Residual load-bearing findings
surface to your human partner when finishing-a-development-branch presents the options.

## Finish

Before you delete anything, collect every ledger line containing `Ruling:` — preflight rulings, parked
findings, breaker adjudications, all of them — into your final message under "Rulings I made", in the
order you made them, each with what it costs if wrong. The list is exhaustive: if the ledger holds a
ruling, the list holds it. It is the only place where your human partner learns what you decided on
their behalf.

When the final whole-branch review is clean and its fixes are merged, delete this plan's workspace
(`rm -rf <workspace>`) — the git history is the record now. Sibling directories belong to other
plans; leave them alone.

Use superpowers:finishing-a-development-branch.
