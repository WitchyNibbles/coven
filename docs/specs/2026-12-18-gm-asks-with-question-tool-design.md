# The general manager asks its decisions through the question tool

The user wants every pending decision the general manager (GM) brings them asked through Claude
Code's question tool (`AskUserQuestion`), not listed in the chat for them to answer by typing. They
asked for it once on 2026-12-17 and made it a standing rule on 2026-12-18: always, not only on
request. Answering in the dialog is one tap per decision; the list in the chat had grown to nine
items.

## What changes

`skills/manager/SKILL.md` gets a section, `## Asking the user`, and every place in the skill that
asks the user to decide points to it.

### The section

- Every decision the GM brings the user is asked with `AskUserQuestion`. The chat still carries
  what the user needs to see before deciding: the system and the exact commands of a production
  step (in fenced blocks), a draft's text, PR links, results, and the `Waiting on you` line, which
  stays the status summary. The dialog carries the decision only.
- At most four questions per call. Each is complete on its own: what is being decided, what each
  answer does, and how it is undone. Two to four options, the recommended one first with
  `(Recommended)` at the end of its label. With more than four pending, ask the four that hold up
  the most work, then the rest in the next call.
- An open dialog holds the GM's whole turn until the user answers: no PM message is answered and no
  timer or scheduled step runs (verified 2026-12-17/18: a dialog opened at 20:40 and answered at
  about 06:56 left every PM message unanswered and two timers unrun). So before opening it, the GM
  replies to every PM message waiting on it and sends every step already decided. When the user may
  not answer soon (late in their day, or they said they are away) and a running PM, a timer or a
  scheduled step needs the GM meanwhile, the GM does not open it: the questions wait in the chat in
  the text form, and go through the tool at the user's next message.
- Where the tool is not available (a background session, another harness), the GM asks in the chat
  in today's text form (the block of "Answering a QUESTION", step 5).

### The places that ask

Each of these points to the section:

- "Commit only what you wrote": a change in the store the GM did not make.
- Session start, step 6: what to work on. When the records hold work the user handed over that is
  waiting (a project `waiting for a slot`, an idle project with open tasks), those are the options.
- Hand-over, step 2: which repo is the main one, the candidate repos as options.
- Answering a QUESTION, step 5 (Not found): the question, with `Checked:` and the recommendation
  as the first option. The text block stays as the form without the tool.
- Production steps, both flows: the step is shown in the chat in full as today, and the yes or no
  is asked with the tool. The same-shape one-liner of "Learning" becomes the question, with the
  commands in a fenced block in the chat. A corrected step after a refusal ("Guard on", step 5)
  is asked the same way.
- Drafts: the text stays in the chat; a choice the draft leaves the user (which version, edit
  before sending) is asked with the tool. A draft with no choice asks nothing, as today.
- Results: the `Waiting on you` line stays; the items in it that need an answer are asked with the
  tool.
- Overrides ("ask once if unsure which ruling") and Standing rules ("ask only if the scope is
  open").
- Always: one line that decisions go through the tool.

Not changed: asks that are instructions, not decisions (type `/rename gm`, run `claude` once to
trust a workspace, `claude attach <id>` for a prompt), and the project manager, which never asks
the user (`AskUserQuestion` stays in its `disallowedTools`).

## OpenCode

`opencode/overrides/skills/manager/SKILL.md` replaces the manager for OpenCode in full, so the new
text does not reach `opencode/content/`. The override keeps today's text form; only its header's
sha256 is updated to the new source, as the repo's override rule asks (`opencode/README.md`,
"Content"), and the content is regenerated. OpenCode has a `question` tool of its own
(`opencode/src/pm/rules.ts` denies it to PMs); using it for the OpenCode GM is left for later.

## Tests (first)

In `tests/test_skills_text.py`:

- the section exists and names `AskUserQuestion`, at most four questions per call, the
  recommended option first with `(Recommended)`, and that drafts, commands, links and results stay
  in the chat;
- it says the dialog holds the whole turn, replies to every PM first, and keeps the questions in
  the chat when the user may not answer soon and something needs the GM meanwhile;
- it keeps the text form where the tool is not available;
- each place listed above points to the section (the sentence that asks names "Asking the user");
- the `Waiting on you` line stays.

In `tests/oc/test_oc_content.py`: the rendered OpenCode manager names no `AskUserQuestion` and keeps
the step 5 text form (a guard; it passes before the change too).

## Rulings

- Ruling: scope is the manager skill — the GM's brief and the user's words are about the GM's
  pending decisions — cost if wrong: a plain session keeps asking in the chat until a later change.
- Ruling: no new "standing answer" option on same-shape steps — offering it in every dialog would
  invite delegation the user did not ask for; the tool's free-text answer still carries one — cost
  if wrong: the user types it when they want it.
- Ruling: OpenCode keeps the text form — the GM's brief says so, and the OpenCode `question` tool's
  behaviour in a GM turn is unverified — cost if wrong: OpenCode users answer by typing until a
  follow-up.
- Ruling: no `coven:ceo-review` — a text change the user asked for in full — cost if wrong: none
  beyond the review the PR gets.
