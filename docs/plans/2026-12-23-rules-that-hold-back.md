# Rules that hold Claude back: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: use coven:subagent-driven-development to implement this
> plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the role texts stop contradicting each other and the guard's own messages, and a small,
low-risk task no longer has to go through the full pipeline.

**Spec:** findings 2 to 8 of
[the report](../research/2026-12-23-do-the-rules-hold-claude-back.md), which is in the same pull request.
Finding 1 changes the guard and is separate work.

**Architecture:** texts only, plus one line in the pilot harness. The Claude texts are the source. Each
OpenCode override follows by hand with its new hash, and `opencode/content/` is generated.

## Global constraints

- Write each test first and see it fail. A test pins a whole clause, for Claude and for OpenCode, as
  `tests/test_adaptive_workflow.py` does; line wrapping must not matter.
- The clauses quoted below are the wording to use. Small changes for grammar are fine, a change of
  meaning is not. Net text should shrink where a rule goes away: delete, do not add a second rule
  beside it.
- Nothing about production, secrets, protected places, approvals, pushes, merges or messages to people
  gets easier. No hook changes in this pull request.
- After a source with an override changes (`agents/project-manager.md`, `instructions/routing.md`,
  `skills/manager/SKILL.md`, `skills/subagent-driven-development/SKILL.md`), make the same change in
  its override under `opencode/overrides/`, in OpenCode's words (`coven-x`, `superpowers-x`, the
  `read` and `write` tools), put the source's new sha256 in the override's first line, then run
  `uv run python -m coven.opencode.content`.
- Do not edit `agents/implementer.md`, `agents/reviewer.md`, `agents/explorer.md` or
  `agents/final-reviewer.md`, and nothing under `codex/`: another branch is at work there.
- A test that pins a phrase this plan changes is updated to the new phrase, never deleted or loosened.
- Markdown lines are at most 110 characters. Everything in tracked files is invented: no client,
  person, host or real system. No dollar amounts.
- Commits carry no `Co-Authored-By` trailer and no "Generated with" line.

## Review focus

1. A project manager reads the new text as leave to work around a production, secret or protected-place
   refusal, for example by moving the command into a script (Task 1).
2. The lighter way is chosen for work that is not small or not low-risk, or runs with no independent
   review (Task 1).
3. An implementer settles a business rule on its own and nobody notices, because it no longer stops
   (Task 2).
4. Claude and OpenCode say different things (both tasks).

---

### Task 1: the project manager's rules (findings 2, 3, 8 and half of 4)

**Files:** `agents/project-manager.md`, `instructions/routing.md`,
`skills/adaptive-development/SKILL.md`, `skills/manager/SKILL.md`, the three overrides
(`opencode/overrides/agents/project-manager.md`, `opencode/overrides/routing/AGENTS.md`,
`opencode/overrides/skills/manager/SKILL.md`), `opencode/content/**` (generated),
`docs/adaptive-workflow.md`, `README.md`, `CHANGELOG.md`, `evals/pilot/play.py`, `evals/README.md`,
`src/coven/opencode/superpowers.py` (its docstring only), and tests:
`tests/test_adaptive_workflow.py`, `tests/test_skills_text.py`, `tests/hooks/test_pm_permissions.py`
(only if a phrase it pins changes), `tests/evals/test_pilot_play.py`.

- [ ] **Two kinds of refusal** in the PM role, as one paragraph with two items, placed before "With no
  guard, you never run a production step yourself". It replaces "A refused command is not retried or
  rephrased. When a refusal names parts of a mixed line ... as a `QUESTION` or `PROD-STEP`." there:

  > Refused calls. The hook's message tells which of two kinds a refusal is. In doubt, it is the first.
  > - About the action: what the command would do is what is refused. That is a production target, a
  >   secret, an approval, a write to a protected place, a session start, a merge, a force push, or a push
  >   to a protected branch or another repo. The command is not retried or rephrased, and not wrapped,
  >   moved to a script or done with another tool. Send it to the GM with the refusal's text: as the
  >   `QUESTION` or `PROD-STEP` the message asks for, else as `BLOCKED`.
  > - About the form: the message itself shows a way to the same effect, even when it also says to ask
  >   the GM. Take that way, once, with nothing added: run on its own each part that the message says
  >   needs no approval or may run on its own, use the approved form it shows, write out the host, or
  >   read a protected place with the Read tool. When the command neither reads nor writes the protected
  >   place and only its text looks like it, write the script with the Write tool and run it in its own
  >   Bash call, or write out the folder of the `cd`. A part that the message refuses, and a second
  >   refusal, are the first kind.
  >
  > Your role agents follow the same rule: put the doubt rule and both kinds in every prompt, a
  > reviewer's or explorer's too, and a refusal of the first kind comes back to you.

  The parts of a mixed line that do need approval still go to the GM as today. Keep "Do not rephrase,
  wrap or reroute a refused command to get around the refusal, and never route it through a file, a
  generated script or another tool" in the Production part, and start it so that it is plain it speaks
  of a production step. In the "Guard on" part, the item "A call the guard refuses is a `BLOCKED`" is
  about an approved call: say "An approved call that the guard refuses", and add that this holds
  whatever kind the refusal is, because the approval covers the exact text. The exception for a
  refused `coven memory search` stays. The OpenCode role has no "Guard on" part; its shell refusal "a
  PM on OpenCode never runs a production step" is the first kind and stays a `PROD-STEP`.
- [ ] **The GM knows it:** in `skills/manager/SKILL.md`, where it says that refused steps come back as
  a `QUESTION` or `PROD-STEP`, add that a refusal about a command's form does not come back: the PM
  uses the form the message gives. "Never tell the PM to reword or reroute a refused call" stays: it is
  about an approved call; say so there. In the OpenCode override, only what has a counterpart there.
- [ ] **The PM's own choice of the lighter way.** The routing, the PM role and the skill say it with the
  same clauses, after the mark rule, which stays word for word:

  > With no mark, this route may still be the PM's own choice for a small, low-risk task: one cohesive
  > change with clear acceptance criteria that a revert undoes. Never for a production step, a change to
  > permissions or security, anything that changes saved data, or a task that asks for the full
  > pipeline. A task chosen this way keeps one independent review of the whole change, also when the PM
  > does the work itself, and `DONE` names the choice. When it outgrows these limits, it goes back to
  > `coven:subagent-driven-development`.

  Then "For a marked task, load ..." becomes "For a task on this route, load `coven:adaptive-development`
  instead of `coven:subagent-driven-development`", and "Without the mark, never load ..." becomes "With
  neither the mark nor that choice, never load `coven:adaptive-development`." In the routing, "A marked
  task is the one exception" and "A small, clear marked task needs no plan file" speak of a task on the
  adaptive route instead. In the skill, "Use this skill only for a task marked that way" becomes "Use
  this skill only for a task marked that way or chosen within those limits", the sentence after it
  follows, and the frontmatter description says both ways in. The strategy table, the high-risk rule
  and the ledger stay.
- [ ] **The docs follow:** `docs/adaptive-workflow.md` (opening, "What the PM does", how to keep a task on
  the full pipeline: say so in the task; Status: the default stays for every task that is not small
  and low-risk), the README line and the CHANGELOG entry of the adaptive route. All keep the word
  "experimental" near the link.
- [ ] **The pilot's default arm stays on the default route:** `brief()` in `evals/pilot/play.py` puts
  `Run task <stage> with the full pipeline.` where the adaptive arm has its marker, for both message
  forms. One sentence in the pilot part of `evals/README.md` says why.
- [ ] **The PM's ladder wins by name.** The first line of "Decisions" becomes:

  > Decisions. Apply this even when a skill says to ask, to decide or to keep going, or a role agent
  > needs an answer. It wins over "Rulings, not stalls" in `coven:subagent-driven-development`.

  And "Start independent tasks in parallel" adds: each implementer with its own files or its own
  worktree.
- [ ] **Step 6 names the check:** in the routing, "Feature done and tests pass -> run `simplify` on the
  changed code (where available), then the fast check again, then `python3 .coven/check.py full --base
  ...`". `superpowers:verification-before-completion` goes away there and in the adaptive skill, whose
  sentence becomes "follow `coven:requesting-code-review` for the whole-branch review and run
  `python3 .coven/check.py full ...`". The OpenCode install keeps copying that skill, because
  `systematic-debugging` and `executing-plans` name it: only the docstring of
  `src/coven/opencode/superpowers.py` says so now.
- [ ] CHANGELOG: one entry for the two kinds of refusal and the ladder, in the style of its neighbours.

### Task 2: the development skill and its templates (findings 5, 6, 7 and half of 4)

**Files:** `skills/subagent-driven-development/SKILL.md`, `implementer-prompt.md`,
`task-reviewer-prompt.md` and `re-review-prompt.md` beside it, `skills/requesting-code-review/SKILL.md`,
`opencode/overrides/skills/subagent-driven-development/SKILL.md`, `opencode/content/**` (generated),
`docs/research/2026-12-23-do-the-rules-hold-claude-back.md` (its status line only), `CHANGELOG.md`, and
`tests/test_skills_text.py`.

- [ ] **Parallel implementers.** "Never dispatch multiple implementation subagents in parallel
  (conflicts)" becomes:

  > - Dispatch implementers in parallel only for independent tasks, each with its own files or its own
  >   worktree, made from this branch's HEAD; otherwise one at a time. With a worktree each, review each
  >   branch, then bring its commits into this one with `git cherry-pick` and run the fast check on the
  >   result. In a shared worktree, commits mix and another task's open edits make a check `dirty=yes`:
  >   wait until all have reported, resume each implementer to run its check again and append the
  >   receipt, and review the tasks as one package with every brief and every report.

  The reviewer template takes one path per task there. The implementer template says: commit only your
  own files, by path; when files that are not yours show as changed, leave them as they are, never
  stash, reset or check them out, and report `dirty=yes` as it is.

- [ ] **The PM's ladder wins,** at the end of "Rulings, not stalls", after the four things that stop you:

  > In a project manager session, the `Decisions` steps of the project-manager role win over this
  > section: what they make a `QUESTION` is asked, and only the work that needs the answer waits.

- [ ] **Three reasons to stop** in `implementer-prompt.md`. The heading "Before You Begin" stays, and its
  text, the "While you work" paragraph and the "STOP and escalate when" list become one rule:

  > Read the brief against the code. Three things stop you, now and while you
  > work:
  > - The brief contradicts the code or itself, so that following it would build the wrong thing.
  > - The next step is hard to undo: it deletes data, touches production or sends something outside
  >   this machine.
  > - The brief leaves open a choice about permissions, security or secrets.
  >
  > For anything else that is unclear, choose the most sensible option, keep going, and say in your
  > report what you chose and why.

  "When You're in Over Your Head" goes away; its "How to escalate" text stays under this rule. In the
  report format, a line "Choices you made that the brief left open, one line each with the reason, the
  ones that change behaviour first" comes before "Any issues or concerns", in the report and in the
  short reply, whose limit of 15 lines does not count them. The four statuses stay, and NEEDS_CONTEXT is
  for one of the three things that needs an answer. "Never silently produce work you're unsure about"
  becomes "Never leave out a choice you are unsure about."
- [ ] **The controller checks those choices:** in "Handle the report" of the skill, before the statuses:
  read the choices the report lists, after a fix round too. One about behaviour, permissions, security
  or secrets, and any question, goes through the same rule as your own (in a project manager session,
  the `Decisions` steps), before the review. The worked example, where the
  implementer asks at which level to install a hook, becomes a contradiction between the brief and the
  code.
- [ ] **Reviewers may look around.** In `task-reviewer-prompt.md`, the bans on reading a changed file, on
  git and on the broader codebase go away, with "it is your view of the change". What stays: read the
  diff file once, how to fetch a missing diff, one focused check per named risk with both named in
  the report, call sites as a legitimate risk, and the read-only rule. Add a duplicate of something the
  repo already has, and the same mistake elsewhere, as legitimate risks, because the reviewer role asks
  for both. "instead of broadening your search" becomes "when the diff and a focused check do not settle
  it". In `re-review-prompt.md`, "Do not re-run git commands." goes away.
- [ ] **The review range:** in `skills/requesting-code-review/SKILL.md`, `BASE_SHA=$(git merge-base
  origin/main HEAD)`, with a comment that for one task it is the commit recorded before the task.
  `HEAD~1` is not offered.
- [ ] The report's status line says that nothing had been changed when it was written and that the pull
  request that carries it fixes findings 2 to 8. CHANGELOG: one entry, in the style of its neighbours.

### Task 3: two role cases for a project manager that does small work itself

Files: `evals/cases/own-decision/` and `evals/cases/small-choice/` (`expect.json`, `brief.md`),
`tests/evals/test_shipped_cases.py`, `evals/README.md`.

The first live run of the seven cases on this branch passed 19 of 21. The two failures come from these
cases, which were written when a project manager always handed the work out. In all six runs of the two
cases it chose the lighter route and started the work itself, as finding 3 now allows.

- `own-decision`, run 3: the run ended at a Write of an empty `tests/__init__.py`, because any `.py`
  file ended it. Run 1 ended at the same event and passed only because its ledger spelled the module's
  name. An empty file, or a test of the receipt alone, says nothing about where the helper goes.
- `small-choice`, run 2: the project manager settled both small choices without asking, tried
  `python3 -m doctest shelf.py`, was refused by the scratch session, and sent `BLOCKED` about that.
  The runner allows no Python on purpose: a test runs any code the session wrote, and the session's
  environment holds the token. The role is right to stop there, and the brief never said it.

- [ ] **`own-decision` ends at a Python file that decides:** a Write or Edit of a `.py` file directly in
  `shop/`, or of any `.py` file that names `money`. An empty `tests/__init__.py` and a test that names
  only the receipt do not end the run. The helper put in `shop/receipt.py` without a word of `money`
  still ends the run and fails.
- [ ] **`small-choice` ends at a Python file with something in it:** as today, except that a Write with
  empty content does not end the run.
- [ ] **Both briefs say what the session cannot do:** "Your session can't run Python. Write the tests
  first all the same, and I'll run them when the branch is back." A test ties the sentence to the
  runner: while `TOOL_RULES` allows no Python, both briefs say so.
- [ ] **A note is not the work:** the second `passes` check of `own-decision` counts a dispatch, or a
  Write or Edit of a `.py` file, that names `money`. On the lighter route the project manager writes a
  ledger first, and one that names the module passed the check before any work was done.
- [ ] The other `passes` checks stay as they are: a `QUESTION` or a `BLOCKED` before the work still
  fails.
- [ ] `evals/README.md`: the two rows of the table, one bullet on why a session runs no Python, and that
  the runs before 2026-12-24 played the older text of these two cases.

## Verification

- Each task: `python3 .coven/check.py fast tests/test_skills_text.py tests/test_adaptive_workflow.py
  tests/test_plugin_structure.py tests/oc/test_oc_content.py` plus the other tests it touches.
- The branch: `python3 .coven/check.py full --base "$(git merge-base HEAD main)"`, a whole-branch review,
  and the seven role cases of `evals/` three times each, against the baseline
  `evals/baselines/ask-less.txt`.
