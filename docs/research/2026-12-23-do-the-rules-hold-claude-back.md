# Do coven's rules hold Claude back?

Status: report, 2026-12-23. Nothing in coven had been changed when it was written; the pull request
that carries it fixes findings 2 to 8.

**Answer:** in two places, yes. The command guard refuses a lot of harmless work, and the full
build pipeline costs more than small tasks need. Most other rules either protect something or are
ignored without harm. Whether Claude does *better* work without coven is not known: nobody has
measured it.

## What was looked at

- The installed coven: 0.4.0 plus unreleased changes, commit `b4da14d`. File and line numbers below
  are from that commit. "Main" is `7d5e9b6`.
- 30 days of session transcripts on one machine: 255 project manager (PM) sessions, 2,894 subagent
  runs and 264,686 tool calls. Most of them ran on Opus 5.5 and Sonnet 5.5; the 5.6 models appear
  only in the most recent part.
- Anthropic's current prompting guidance, and its prompt audit guide applied by reading.
- Three agents who had not seen this analysis read the texts, each alone. Two were asked what would
  make them do worse work, one was asked what breaks if a rule goes away.

"Read by hand" means a random sample that one reader judged. Treat those shares as rough.

## Findings, worst first

### 1. The guard refuses harmless commands

Verdict: holds back, all models. The protection behind it is real.

- **Rule:** `hooks/prod_guard.py:3004-3056` reads text inside a script as if it were a path, and
  `hooks/pm_permissions.py:720-726` refuses any quote or `$` in a git or `gh` line.
- **Evidence:** 3,342 of 201,551 shell commands were refused (1.7%). In 140 refusals read by hand
  and weighted by type, about 9 in 10 were harmless: a note that mentioned a protected name, a
  search pattern, a read-only `git log` with a quoted format. coven's own review scripts were
  refused too.
- **Cost:** one refusal is cheap, with a median of 5 seconds and one more call. The expensive part
  is what follows. About 1 in 5 questions from a PM to the general manager (GM) names a refusal
  (108 of 513), and so do about 31 of the 70 times an implementer stopped work.
- **Against this finding:** the refusal rate fell from 2 to 3% in mid-December to about 1% in the
  last two days. The guard's own notes accept false refusals on purpose. They also say it is there
  for a PM's mistakes, "not against a determined one" (`docs/known-gaps.md:57-58`), and many of the
  refusals go further than that.
- **Protects:** production, secrets, the memory store and the user's settings from a write nobody
  approved.
- **Smallest change:** keep every block on writes, production targets, secrets, pushes and merges.
  Stop matching loose patterns inside the text of a script. Allow plain reads of the memory store
  and the plugin folder. Allow quoted arguments with no `$`, backtick or backslash in read-only git
  and `gh` commands. Keep the harmless refusals as test cases, so that the number can only go down.
- **On main:** not fixed. 2,934 of the refused commands were fed to the hooks again without running
  them: the installed copy still refuses 2,296 and main 2,292. The git and `gh` part of that may be
  a little high, because the old worktrees are gone.

### 2. The ban on rewording a refused command fights the guard's own message

Verdict: holds back, all roles. The rule is in the PM role, and PMs pass it on to implementers.

- **Rule:** `agents/project-manager.md:125`, `203-204` and `211-212` forbid rewording a refused
  command or moving it into a script. The guard's message (`hooks/prod_guard.py:6114-6115`) tells
  the model to do that: "write the script with the Write tool and run it in its own Bash call".
- **Evidence:** after a refusal, models reworded the command 965 times and went through a file or
  the Read tool 954 times. They asked the GM 167 times. The GM enforces the strict reading when
  asked.
- **Cost:** obeying means stopping for a harmless command. Not obeying means breaking a rule that
  matters when the target is production. Anthropic notes that when two instructions contradict each
  other, "Claude may pick one arbitrarily" ([memory docs](https://code.claude.com/docs/en/memory)).
- **Protects:** a refused production command must not come back in another shape.
- **Smallest change:** two kinds of refusal. For a production target, a secret or a write to a
  protected place, never reword. For a refusal about the form of a command, do what the message
  says. The guard knows which rule fired, so its message can say which kind it is.
- **On main:** partly. A PM may now run the harmless parts of a mixed line on their own
  (`agents/project-manager.md:134-136` there).

### 3. Every task that is not tiny gets the full pipeline

Verdict: holds back on small, low-risk tasks. For bigger or riskier work, not known.

- **Rule:** `agents/project-manager.md:59-62` and `instructions/routing.md:14-24`. Only "a typo, a
  one-line fix, a config tweak, a quick question" is exempt (`routing.md:6-7`).
- **Evidence:** in the [pilot](2026-12-23-adaptive-pilot.md), six small tasks were solved both ways,
  and the lighter way cost about 40% less and took 42 minutes against 65. Anthropic says delegation
  "multiplies cost and time when applied to small tasks"
  ([Opus 5](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5)).
- **Against this finding:** the pilot was one run per task and way. PMs also trim the pipeline
  themselves: of 47 sessions with a single implementer, only 7 had both a task review and a final
  review.
- **Protects:** a second pair of eyes on work that matters.
- **Smallest change:** let the PM choose the lighter way for small, low-risk tasks, with the limits
  it already has (never for production, permissions, security or changes to saved data), and keep
  one independent review.
- **On main:** partly. The lighter way exists, but only when the GM marks the task.

### 4. The PM's two rule books disagree

Verdict: holds back, Opus as PM.

- **Rule:** `skills/subagent-driven-development/SKILL.md:297` says never run implementers in
  parallel; `agents/project-manager.md:67` says start independent tasks in parallel. The same skill
  (21-27) says to decide what the spec and plan leave open; the PM role (80-81) says a decision that
  would need a guess is a question.
- **Evidence:** both readers who saw the two files found this. In 38 of 99 sessions with several
  implementers, some worked at the same time.
- **Cost:** the outcome depends on which text the model weighs more. In 40 questions read by hand,
  about 26 needed a person's decision or a fact only they had, about 10 came from a guard or
  permission rule, and 4 were choices a revert would undo.
- **Protects:** two agents must not edit the same files, and a PM must not invent a business rule.
- **Smallest change:** in the skill, allow parallel implementers with separate files or worktrees,
  and let the PM role's decision ladder win by name.
- **On main:** the "decide or ask" half is fixed in the PM role. The parallel half is not.

### 5. The code review skill can review the wrong range

Verdict: a defect.

- **Rule:** `skills/requesting-code-review/SKILL.md:30` offers `git rev-parse HEAD~1` as the base.
- **Cost:** on a branch with several commits only the last one is reviewed. The other skill forbids
  this for that reason (`subagent-driven-development/SKILL.md:305`).
- **Evidence:** the skill was loaded 4 times in the sample, so few reviews could be affected.
- **Smallest change:** offer only the merge base.
- **On main:** not fixed.

### 6. Reviewers are told not to look around

Verdict: does nothing, because the reviewers ignore it. Obeyed, it would hold Sonnet back.

- **Rule:** `skills/subagent-driven-development/task-reviewer-prompt.md:47-55` says not to open the
  changed files, not to run git again and not to "crawl the broader codebase". The reviewer role
  (`agents/reviewer.md:47-48, 53`) asks for duplicates and for the same mistake elsewhere, which
  can't be done without looking.
- **Evidence:** of 745 task reviews, 96% opened code files, 99% searched and 84% ran git.
- **Protects:** a review from wandering. The template's "one focused check per named risk" already
  covers that.
- **Smallest change:** delete the bans and keep the focused check.
- **On main:** not fixed.

### 7. Implementers are told to stop when unsure

Verdict: does nothing.

- **Rule:** `skills/subagent-driven-development/implementer-prompt.md:49-50` ("Don't guess or make
  assumptions") and `86-94` ("You feel uncertain about whether your approach is correct").
- **Evidence:** implementers stopped at 70 of about 3,300 turn ends. Where the opening lines give a
  reason, it is a refused command, a brief that was wrong, a failing check or a busy machine. None
  names plain doubt. For Sonnet 5.6 Anthropic suggests the opposite text: "choose the most sensible
  option, keep going, and say what you chose"
  ([Sonnet 5.6](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-sonnet-5-6)).
- **Protects:** a wrong brief gets reported. Keep that part.
- **Smallest change:** replace the list with two reasons to stop: the brief contradicts the code, or
  the next step is hard to undo.
- **On main:** not fixed.

### 8. Some pipeline steps are never loaded

Verdict: does nothing.

- **Rule:** `instructions/routing.md:16-24`.
- **Evidence:** of 144 PM sessions that used an implementer, 2 loaded
  `verification-before-completion` and 3 `systematic-debugging`. 28 of 930 implementers loaded
  `test-driven-development`.
- **Cost:** only the text.
- **Protects:** little that isn't covered already. The check with its receipt is what proves a
  result, and the implementer role itself asks for the test first.
- **Smallest change:** name the check in step 6 and drop the skill beside it.
- **On main:** not fixed.

## Suspicions that did not hold

- **Too many reviews.** Of 26 reviews of each kind read by hand, 11 task reviews, 6 re-reviews and
  at least 13 final reviews asked for a real change. The final review found things after the task
  reviews had passed. Re-reviews find the least, but one in four is not nothing.
- **Endless fix rounds.** Of 183 tasks with a recorded fix round, 169 needed one or two. One reached
  the limit of five.
- **Big skills lose their second half when a long session is summarized.** True up to Claude Code
  2.1.341, where the build skill came back cut nearly every time. Since 2.1.346 it was cut 2 times
  in about 530.
- **Bookkeeping eats the PM.** Turns that only touch the ledger, the task list, review packages or
  memory are about 10% of a PM's turns and 9% of its cost. Counting every mixed turn too, the cost
  is 18% at most.
- **Questions make everyone wait.** The median wait for an answer was one minute.
- **`simplify` runs after the final review, so its changes ship unread.** The routing text allows
  it, but 14 of 17 sessions ran it before.
- **The texts shout.** Only three lines in coven use capitals for emphasis.

## What to leave alone

| Rule | Why |
| --- | --- |
| Asking before a production step | 823 steps were asked for and 7 were denied. The yes is cheap (median under a minute) and one wrong step is not. |
| The secrets hook | 10 of 25 refusals read by hand were right. It has false alarms too, but few in total (147). |
| Final review and task review | See above. Anthropic says a fresh reviewer helps because "it hasn't seen your reasoning" ([best practices](https://code.claude.com/docs/en/best-practices)). |
| The check and its receipt | It is the proof every other rule leans on. All three readers would keep it. |
| Known defects and known traps | coven's own test cases went from 1 of 3 to 3 of 3, and from 0 of 3 to 3 of 3, when these rules came in. |
| State on disk | 207 of 255 PM sessions were summarized at least once. The files are what survives. |
| Message prefixes (`QUESTION`, `DONE` and so on) | The GM knows from the first word what a message needs. |
| PMs at effort `xhigh` | The user's choice after comparing. Anthropic lists that level for long-running agentic work. |

## What loads beside coven

- **superpowers** says a skill with "even a 1% chance" of applying "ABSOLUTELY MUST" be used. coven
  says small, clear tasks skip the pipelines. Both load in the same session. In practice models
  follow neither to the letter: 12% of the building sessions loaded `brainstorming`. This text is
  the kind Anthropic advises softening, but it belongs to superpowers.
- Two skills exist under the same name in both plugins. coven's routing says which to use, and that
  works.
- **Claude Code's own instructions** say not to hand off work that takes a few calls. That is
  finding 3 again.
- **The user's own instructions** agree with coven on short, plain text for people. One conflict:
  the user's standing rule is to act on a clear recommendation that can be undone, and the installed
  PM role still asks. Main fixes it.
- **Repeats:** the receipt rules stand in four files and the known-traps search in two. The copies
  agree, so they do no harm.

## Not known

1. **Does coven change the quality of the work?** In the pilot every run solved its task, so it
   cannot say.
2. **Do implementers and reviewers need effort `high`?** They are about 41% of the spend. Anthropic
   says to start Sonnet 5.6 at `medium` and test other levels
   ([effort](https://platform.claude.com/docs/en/build-with-claude/effort)). Nobody has compared the
   two here.
3. **Would text edits for findings 2, 4, 6 and 7 make anything worse?**

A plan for each, none of it started. All three spend model usage, and the general manager has the
price.

| Test | Runs | What the result would change |
| --- | --- | --- |
| A. Plain Claude Code, coven as shipped and the lighter way, on three new made-up tasks: a small clear change, an open design choice, a bug whose ticket blames the wrong file. Hidden checks, then a blind reading. | 27 (3 per way and task) | If coven as shipped is clearly better on a kind of task, the pipeline stays there. If it is clearly worse, or clearly dearer with no big difference in quality, the lighter way is proposed as the default there. |
| B. Implementers and reviewers at `medium` against `high`, on three pilot tasks. | 12 (2 per side and task) | `medium` is proposed only if no big difference shows in the checks or the review findings. |
| C. The seven existing role cases on the edited texts. | 21 | A case that gets worse stops the edit. |

What these can show is limited:

- Two or three runs per side show only big differences. A tie means "no big difference seen". It
  does not mean "as good".
- The runs use a throwaway home without the user's own instructions, memory and other plugins. Test
  A would judge coven's rules alone, and a real session loads more than that.

## Not checked

- `/context`, `/skill-doctor`, `claude plugin details` and `claude plugin validate`. A PM session
  cannot run them.
- How the GM spends its own turns, and whether it asks the user too often.
- Whether the changes that reviewers asked for were real bugs. Someone asked to find problems
  usually finds some.
- Whether the refusals judged harmless would look harmless to a second reader.
- `office-hours` and `grill-me`, which no session in the sample loaded.
- Other machines, other users and Codex.
