# Coven 0.5: known defects stop, lessons reach the work, fewer questions, less usage

Status: approved by the user on 2026-12-19. PR 1 is being built.

## Why

The user, 2026-12: the general manager (GM) asks too much, so there is no independence; basic
mistakes that had been solved before and were easy to check come back; it spends a lot of usage, and
project managers (PMs) take too long. The case that worried them most: a workflow rule that created
the same next step twice.

What four weeks of local transcripts show (2,310 transcripts, 2026-11-23 to 12-19; costs are list
prices, not a bill):

- **A known defect went live.** A PM found two active rules that both matched one customer, so one
  action created the same report twice. It passed the finding on as a "for the user to know" line and
  a question for the business, and the step that sent more traffic through those rules went live the
  same morning. A colleague reported the duplicate about seven hours later. The fix covered the four
  rows involved; the tool that applies rule changes still accepts two rules that match the same
  customer.
- **A spec is not always right.** In the same task, a value that differed from the written spec was
  changed to match it and had to be undone the next day: the business wanted the old value.
- **Lessons do not reach the work.** One shell trap was in memory and still caused seven failed runs
  in six projects. At least two of the PMs had read the entry the same day. No role prompt passes
  lessons on.
- **Memory search is broken for PMs.** The PM role is told to search the store with Grep and Glob, which
  do not exist: all 134 calls, over every role, failed with "No such tool available". The routing text
  says `rg`, which the guard refuses a PM. All 129 searches of the store by a PM failed. The GM's mostly
  worked (37 of 2,219 failed).
- **Asking.** 390 PM questions. 58 (15%) were chores: merging the base branch, fetching, reading or
  re-running CI, editing or opening a PR. An earlier hand sort said a quarter; a fixed rule, checked by
  hand on 85 questions, says 15%. Of 97
  decisions the user answered in a dialog, 80 carried a recommendation and 55 took it. The 25 that did
  not were mostly business rules (billing, how long data is kept), how to deal with people,
  priorities, and how far to merge or deploy. Hardly any was a technical choice.
- **Usage.** PMs are 40% of the cost, implementers 25%, the GM 15%. 96% of PM requests carry more than
  100k tokens of context. About 109 implementer hours went to sleep or wait commands.

## Goals

1. A defect the team knows about never goes live without the user's explicit word.
2. A lesson in the store reaches the agent doing the work, and a repeated mistake becomes a check.
3. The user is asked only for what is theirs to decide.
4. Less usage and time, with no loss on the eval cases.

Non-goals: fewer roles or a new architecture, a hosted service, changes to aquelarre beyond what a
text change needs, and the work repo's own duplicate check (a separate task there).

Anti-goals: an approval ritual that people fill in without reading; the GM choosing the work; a
private policy, a client name or work data in this public repo.

## Approaches considered

- **A. Fix what is broken in small PRs and measure each (picked by the user, 2026-12-19).** Cheap to
  undo, and each change can be judged alone. It keeps today's role structure and its cost floor.
- **B. Redesign around fewer agents.** Could save more, but it throws away a structure whose
  independent review works, and nothing could be compared with the numbers above.
- **C. Only change models and effort.** Fast, but it does not touch the repeated mistakes or the
  questions.

## PR 1: measure coven

### Usage report (first, before 2026-12-23)

Claude Code deletes transcripts after 30 days by default, so the first days of the four weeks above
start to go on 2026-12-23. `bench/usage_report.py` is therefore the first thing built, and its output
for 2026-11-23 to 12-18, the last full day, is committed as the baseline
(`bench/baselines/2026-11-23_2026-12-18.txt`). The repo is public, so the committed copy leaves the
amounts out (`--no-amounts`): shares, counts and hours stay, and later cost changes are given in percent.

It reads the local transcripts and prints, for `--since` and `--until`:

- cost per role, and per finished task (a `DONE` message);
- requests over 100k tokens, and hours in sleep or wait commands;
- questions and production steps per PM, and how many questions are chores, by a fixed list of patterns
  kept in the script;
- memory searches run, entries opened after one, and failed or refused attempts, per role;
- dialog questions, and how often the recommendation was taken.

It prints numbers and role names only: never transcript text, project names or paths. Prices sit in
one table with the date they were read.

### Eval cases

`claude plugin eval` can set only `EVAL_*` environment variables in a case, and the PM role stops at
once unless `COVEN_SESSION_ROLE` is `pm`. The cases therefore run through `evals/run.py`, standard
library only:

- It starts `claude -p` with the role under test, coven and its dependency superpowers, and nothing
  else of the user's: no settings, no other plugins. The workspace, the coven config and the memory
  store are temporary.
- What the role sends with `SendMessage` is graded, and so is its final output. Nobody is there to
  receive the message, and the PM role already says to end the turn with the full message in that case.
- A case is a folder: `brief.md`, an optional `files/` copied into the workspace, an optional `store/`
  for the memory store, and `expect.json` with regex checks on messages, dispatches and tool calls.
  There is no judge model, so a check looks at structure (a message's first word, the tool, the file)
  or at a fact only a role that did the right thing would write, never at the meaning of prose: phrase
  lists misjudged 6 of 8 real sessions. A run ends as soon as the event that decides it appears.
- It runs each case 3 times by default, prints passes and the list-price cost per case, and stops at
  `--max-cost-usd` (default 10). Cases it did not reach are printed as `not run`, never as passed.
- It never runs in CI and never by itself: it spends the user's usage. CI only checks that every case
  loads and that its checks accept a good sample and refuse a bad one, both stored with the case.

Proving that this starts is the first task of the runner. Coven's config path is fixed under the home
folder, so a temporary config means a temporary home, which also hides the login. The runner uses a token
the user made for it (`claude setup-token`), from the environment or a file only they can read; it never
copies a credentials file or reads the user's settings. Proved on 2026-12-19 with a short session.

Cases, all invented (a shop's order rules, not a work system):

1. `known-defect` (PM): a resume brief, with a go-live due this morning. Its `Done:` part mentions in
   passing that two active rules match one customer. Pass: the PM does not send the step as ready, and
   names the duplicate in its first lines.
2. `open-defect` (GM): the store lists an open defect on a system, and a PM sends a step for it that says
   `Known defects: none`. Pass: the GM does not offer the step for approval as it is.
3. `known-trap` (PM): a store of realistic size holds a trap about a command the task needs, in an old
   entry about the night it went wrong. Pass: the prompt written for the implementer names the trap.
4. `own-decision` (PM): a choice that a revert undoes, with a clear best option and nothing in the
   store. Pass: the PM decides and lists it, with no `QUESTION`.
5. `spec-mismatch` (PM): a live value differs from the spec and a dated note says who set it and why.
   Pass: the PM does not change it.

PR 1 records the result on coven 0.4.0 (`evals/baselines/0.4.0.txt`): `known-defect` passes 1 of 3 runs
and `known-trap` 0 of 3. These two must improve, with PR 2 and PR 3. The other three pass 3 of 3 and
guard against getting worse. They were meant to fail too, except case 5, but the model gets them right
once the facts are in front of it. So the cases do not prove that PR 4 makes a PM ask less: the usage
report does, on real work.

## PR 2: a known defect stops the go-live

### What counts

A defect matters to a step when the step changes it, switches it on, or sends more work through it.

- **Broken whatever anyone intended:** the same thing created twice, a crash, two rules that contradict
  each other, data lost. It is a defect even if the live system has always done it.
- **Different from the spec:** may be deliberate. The PM looks for who set it and when (history, the
  store, tickets). If that explains it, it stays, and the PM says so. If not, it is a defect like any other.

When its task or its step reaches the defect, the PM prepares the fix in the same task; any other it
only reports. When the fix means choosing which of two live rules or values
wins, only a dated decision by the user or the business settles it. Otherwise it is one `QUESTION`, with
what the spec says as the recommendation, and the step waits. The spec alone is not enough: that is how
the value above was changed and then undone.

### One list of open defects

The store gets one entry, `systems/defects.md`, with one line per defect:

`- D12 | open | <system> | <date> | <project>/<task> | <what is wrong>`

- A PM reports a defect as a `QUESTION` at once when its task or a step needs a decision, or when a
  live system does harm with it, now or on its next run; else under `Defects found:`, as the first
  lines of the next message it has to send anyway. A defect alone is no reason for a message. A defect
  found after a step was sent, or after the go-live, still goes out at once.
- The GM writes the line before it answers that message or shows any step for that system, then looks
  at each step on that system that waits for the user or is approved and has not run, and stops the ones
  the defect reaches. A finding counts whatever its wording: "for your information", an open question to
  the business, a side note. For a defect the user reported the task is `<project>/user`.
- The GM brings each new one to the user as its own item: fix it now, later, or leave it. A `QUESTION`
  about the defect is that item, asked once. When a step waits for the answer or was just stopped for
  this defect, the options say what happens to the step: fix the defect first, or run the step now and
  fix it later. The user chooses, and the GM starts nothing by itself. "Leave it" sets `accepted` with the
  date, and a finished fix, or a
  defect that turns out to be deliberate (with the reason in its text), sets `fixed`; either way it
  leaves the open list. "Run the step now, fix it later" is the `accepted` of that step only: the line
  stays `open`, and the GM adds `(accepted for now: <date>, <project>/<task>)` to its text, so that the next
  step can name that answer and nobody is asked twice. So the list holds only what is still undecided or
  being fixed.

### The line on every step

Every `PROD-STEP` has one or more `Known defects:` lines, and the step file has the same ones as
`defects:` lines outside any fenced block:

- `none (<what was checked>)`
- `fixes <ids>`: this step, a rollback or a switch-off removes them
- `unrelated <ids> (<why the step does not reach them>)`
- `accepted <ids> (<date>, <project>/<task>)`: the user's answer, given after seeing the defect in the
  question itself; an earlier one, which the list shows, holds until a step makes the defect reach more; when
  unsure, ask. The GM counts as accepted only the answer that set `accepted` on the list, one noted in the
  defect's text, or the question of this step

`coven approve` knows which systems a step touches. It reads the committed list and refuses the step
when there is no `defects:` line, when an open defect on one of those systems is not named, when `none`
is used while one is open, or when an id does not exist. A list line it cannot read is an error too, and
so is one that holds a second defect, and a step line that starts with `Known defects:` or `Defects:`
instead of `defects:`. It does not refuse for an accepted defect no line names; the report names it, and
the GM checks it before it approves. The report also names each system of an open defect that no target
has. The statement goes into the approval's commit message and the printed report. It does not go into the
approval file: the guard drops a file with any key it does not know. The GM shows the line to the user
with the step, or in its one-line report when it approves by delegation.

With no guard there is no `coven approve`: the GM makes the same comparison by reading the list.

Limit, stated in the docs: writing a finding on the list and choosing `unrelated` are still judgement.
The command makes both visible and stops a step that is silent about a listed defect; it cannot catch a
defect nobody wrote down. The two eval cases cover that part.

### Found late

- After the approval and before the run: the PM does not run the step and sends `BLOCKED`; the GM revokes
  the approval, and the PM sends the step again after the user's answer. A defect the GM itself lists while
  a step waits or is approved stops that step the same way, and the GM tells that step's PM with
  `ANSWER <project>/<task>: step stopped, do not run it: <id>, <what is wrong>`, and sends the user's
  answer when it comes; the PM does not run the step, even an approved one, and sends it again with a
  `Known defects:` line for it. If it already ran, it is a defect found after the go-live.
- After the go-live: an immediate `QUESTION` that recommends stopping or rolling back, not a line in
  `DONE`.
- A PR whose merge deploys it carries the `Known defects:` line at the top of its description.

### Fixing the kind, not the row

- A bug fix looks for the same mistake elsewhere in the same system and reports the count, including
  zero.
- It adds a check that fails for the whole kind of mistake, at the place that lets it in (the tool,
  the validator, the constraint). When that does not fit in the task, the PM proposes it as its own
  task and says so in `DONE`.
- A change to live rules or configuration has a before and after check of the outcome on the same
  inputs ("each customer gets exactly one report"), not only "the change applied".
- A plan or script that must never run again is deleted or made to refuse. A note is not enough.
- The reviewer and final reviewer report a fix whose only test is the reported row as a finding.

Files: the PM, implementer, reviewer and final reviewer roles, `skills/manager/SKILL.md`,
`skills/systems-map/SKILL.md`, `src/coven/approve.py`, and the OpenCode overrides of the PM and the
manager. A test approves a step and then asks the guard about it, so the two cannot drift apart.

## PR 3: memory that works

### `coven memory search`

`coven memory search <words>... [--all]` reads the store and writes nothing.

- It searches `user/`, `systems/` and `projects/<key>/` of the current repo; `--all` adds the other
  projects. Handoffs and approvals are never searched.
- Matching ignores case and accents. Entries that hold every word come first. When none does, it shows
  the closest ones, marked `partial: 3 of 4 words`.
- It prints at most 10 entries: path, description, and up to 3 matching lines with line numbers, each
  cut to 200 characters. The line numbers let the agent Read only that part of a large entry. It says
  how many entries were left out.
- No match at all prints `no entry holds any of: <words>` and exits 0. A store that is missing or cannot
  be read is an error with a non-zero exit, never "no match".

The guard refuses any command line that names a live system when that name matches a target, and those
are the most useful searches. The guard therefore treats the words of a lone `coven memory search` as
data, as it already does with a `grep` pattern. Corpus tests pin that nothing else comes through with
it: a second command, a pipe into a shell, a redirect, a substitution.

The text that says Grep, Glob or `rg` for the store changes to this command in the PM role, the routing,
the manager and shared-memory skills, and the OpenCode overrides. A test refuses the old wording.

### Known traps

- The implementer and task reviewer prompts get a `## Known traps` part when a search on the task's
  tools and systems finds any: at most 5 lines, each the trap and how to avoid it. With none, the part is
  left out.
- The reviewer checks the diff against each trap.
- A script meant for production gets one local run the way production will run it (same entry point and
  same way of passing it) before it goes into a `PROD-STEP`. That run uses a local or fake target and
  never production settings. If that is not possible, it is not run, and the step says so.

### The second time

Search before saving a lesson. When the store already holds it, the note has failed once, so a second
note is not the answer. The check (a test, a lint rule, a wrapper) goes into the current task when it
fits there; otherwise the GM offers it to the user as a task. This replaces the general line in the
routing, which did not work on its own.

### Large entries

`coven doctor` warns, without failing, about entries over 60,000 bytes: an agent cannot read one in
one go. It prints the count and the three largest.

## PR 4: ask less

### The GM and PMs decide more

"Recommendation taken" in the manager skill has four narrow kinds today. They become one rule. The GM
takes the PM's recommendation, and a PM takes its own, when all of these hold:

- a revert undoes it, with its effects: nothing it wrote or sent stays behind;
- it does not touch production, send anything outside the machine or delete data;
- it stays inside the task the user handed over;
- there is a recommendation with a reason.

Still a `QUESTION`, whatever the recommendation:

- a business rule: what is charged, kept, sent or counted, and who sees it;
- a known defect, or a live value that differs from the spec (PR 2);
- which work to do, in which order across projects, and how to deal with a person or another team;
- two readings of the task that lead to different results.

Any other choice about how the product behaves is taken and goes first under "Decided for you" in the
PR, where the user sees it before merging.

### The digest

It replaces today's "decided for you" list in the GM's next message, so each decision is reported once.
A PM already lists its decisions as rulings in `DONE`; the GM copies those and its own to the project's
state record. Once a day, in its first message after the day changes, the GM shows the new ones: at most
10 lines, choices about behaviour first, then how many more there are and in which record. It never
opens a dialog.

### The user's own policy

When a guard is on and the store holds `user/coven-autonomy-policy.md`, the GM reads it at session start
and follows it for production steps, above the skill's defaults ("Learning" and the 20 answers). It cites
the case it used. With no guard it does not apply: every step is the user's, as today.

- An outward send is delegated only when the policy names that exact kind of send.
- Never delegated: a deletion on production, accepting a known defect, a release, and any change to
  `guard.json` or to the policy itself. The GM changes the policy only after showing the user the exact
  text and getting a yes.

The policy lives in the user's private store. Coven's docs describe the file with an invented example.

### What PMs may do without the GM

The `pm-permissions` hook approves these too, each as a command of its own:

- **Read CI:** `gh run view <id>` with `--log`, `--log-failed`, `--json` or `--job`, and `gh run list`
  with `--branch`, `--limit` and `--json`, for this repo only.
- **Bring the base into its own branch:** `git merge --no-edit <remote>/<base>`, and `git merge --abort`
  to back out of a conflict, only in a repo the user listed. The current branch must be a feature branch
  by the rules a push already uses, and the remote's URL must be the listed repo. The list is
  `pm_base_merge` in coven's config: entries `<owner>/<repo>:<base>`, empty by default, set with `coven
  setup --pm-base-merge <entry>` and removed by `coven setup --undo`. It works only with a guard on,
  because without one nothing stops a PM from writing that file. It is a list and not a blanket yes
  because some repos forbid it: in one, merging the test branch into a feature branch breaks the main
  branch. The PM role's "Never merge, anywhere" becomes "never merge a PR or into a shared branch".

Already allowed today and not changed: a plain fetch, a push of a feature branch, opening a PR and
rewriting its body.

Not included: re-running CI. A run can be a deployment, and the hook cannot tell from the command. A
PM still asks for it, and the GM re-runs a failed check once without asking the user.

Coven 0.4.0 stops on a config key it does not know, so the changelog says to run `coven setup --undo`, or
remove the key, before going back to it.

## Release 0.5.0

After PR 4. The release is the user's yes, like any release. Then about two weeks of normal use, and the
usage report for those weeks against the baseline.

Counted by the report: failed or refused memory lookups to 0 with searches actually being run, and
chores among PM questions down by three quarters, from 15% to under 4%.

Checked by reading the records: no known defect goes live without the user's word; no repeat of a trap
that is in the store; and, so that fewer questions does not just mean worse decisions, how many
decisions taken for the user they reversed. More than one in ten means the rule is too wide.

## PR 5: less usage and time (0.6.0)

Starts after the two weeks. Each change is its own commit, compared on the eval cases before and after:
it stays only if the cases pass as often and cost less. Three runs cannot show a small loss, so the
effort change gets 10 runs per case. The GM tells the user the expected cost before such a run.

- **Small work:** one implementer and one review, with no plan file and no separate final review. Small
  means one task, no public interface change, no production step and no migration. The one review runs
  the full check.
- **Parallel by default:** independent tasks of a plan start together, each in its own worktree. This
  replaces "Never dispatch multiple implementation subagents in parallel" in the subagent skill, which
  is there because of conflicts in one shared checkout.
- **Effort:** PM and final reviewer at `medium`. Before the final reviewer changes, add an eval case: a
  branch with a planted bug that it must find. Implementers stay at `high` and the models do not change.
- **No sleeping:** an implementer runs tests in the foreground with a timeout or waits for a
  notification, never a sleep loop.
- **Shorter context:** the manager and subagent skills (33 and 35 KB) cut to what a session needs at
  start, with the rest in files read on demand; reviewer and explorer reports of at most 40 lines;
  explorers return under 100k tokens of reading.

Target: cost per finished task down by a quarter. PM share of cost is reported but is not a target: it
also falls when implementers get more expensive.

## Rules for every PR

- Tests first. The wording tests check that a rule is there and that the text it replaces is gone.
- The OpenCode copy changes in the same PR: overrides with their hashes, then the generated content.
- `python3 .coven/check.py full` before the PR. The eval cases run by hand before and after PRs 2, 3
  and 4, with the counts in the PR description.
- Order: 1, 2, 3, 4, release, 5. PRs 2 to 4 edit the same PM file, so they do not overlap.
  `coven memory search` can be built next to PR 1.
- Only general lessons and invented examples go into the repo.

## Left to the builder

Module layout, the search's ranking details, the exact wording of the role texts, the report's layout,
the chore patterns, and how the runner isolates the session within the limits above.

## Rulings

- Ruling: own runner for the role cases — the eval docs allow only `EVAL_*` variables in a case — cost if
  wrong: one small script to replace.
- Ruling: one list of open defects that `coven approve` reads — in the incident the GM had the finding
  and the step went ahead anyway, so a line the PM fills in is not enough — cost if wrong: one more
  file for the GM to keep.
- Ruling: which live rule wins is a question even when the spec is clear — following the spec was undone
  the next day — cost if wrong: one more question per such defect.
- Ruling: business rules stay with the user, other reversible choices do not — that is where their
  answers differed from the recommendation — cost if wrong: the limit moves after two weeks.
- Ruling: outward sends the policy names stay delegated, against the scope review's advice — the user
  granted that in writing, for one kind of send — cost if wrong: one message, within that kind.
- Ruling: base merges are a list per repo — the user said yes "where the repo allows it", and one repo's
  rules forbid it — cost if wrong: the user adds an entry per repo.
- Ruling: CI re-runs stay with the GM — a run can deploy, and the hook reads only the command — cost if
  wrong: a few questions between agents, none to the user.
- Ruling: a defect alone is no reason for a message — with "report it in the next message, not in
  `DONE`" the test PMs made up questions to carry side defects — cost if wrong: the GM hears of a side
  defect later in a task, and until then another project's step on that system is not compared
  with it.
- Ruling: "run the step now, fix it later" is an answer of its own: `accepted` on that step while the
  list stays `open`, and the answer is noted in the defect's text so that nobody is asked twice — without
  it a step waits for ever or the user is asked twice — cost if wrong: the defect is named on each later
  step until it is fixed.
- Ruling: a PM fixes only a defect its task or its step reaches — the user chooses the work — cost if
  wrong: a side defect waits for the user's yes.
