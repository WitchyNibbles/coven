# coven on OpenCode: aquelarre in the TUI

Status: approved by the user on 2026-12-05. A4 yes: cards show the plan if the live check finds
the todo list readable.
Task coven-0-3/4. Plan phase 4 of [the OpenCode research](../research/2026-11-22-coven-on-opencode.md)
("TUI plugin: status in a prompt slot, pane, toasts"; done when the band shows the live PMs).

## Why

On Claude Code the user sees the live project managers without asking the GM: aquelarre draws a
band above the prompt, a `/aquelarre` pane with one card per PM, and toasts when a PM asks, needs a
production step, finishes or dies (`plugins/aquelarre/README.md`). On OpenCode the GM runs PMs
since M2, but the user sees them only by asking the GM (`coven_pm_list`). This brings the same three
views to the GM's OpenCode TUI.

## What exists today

- **Claude Code mod** (`plugins/aquelarre/hooks/register.tsx`, 1265 lines, 4303 lines of tests). It
  runs `coven pm status` every 5 s with the pane open and every 10 s closed, reads each PM's plan
  from the Claude Code task folders, and shares one read between windows through a cache file. Cards
  are grouped as waits, problem, working and idle. It has three options (`language` en/es, `band`,
  `toasts`), and a PM's own session draws nothing.
- **OpenCode server plugin** (`opencode/src/pm/`). It already finds PM sessions by their coven
  metadata (`find.ts`: `pmRootsIn`, `covenOf`). It reads busy state and waiting asks across a PM's
  tree (`status.ts`, `busy.ts`) and knows the message prefixes (`prefixes.ts`). PMs keep a todo
  list with `todowrite` (`opencode/overrides/agents/project-manager.md:42`).
- **OpenCode 2.3.2 TUI plugin API** (packages/plugin/src/tui at tag v2.3.2):
  - slots: `prompt.footer.status`, `session.composer.top`, `session.panel`, `sidebar.content`,
    `home.footer.status` and `app`;
  - `ui.toast.show({title, message, variant, duration, sessionID})`, `ui.panel.open` and
    `ui.router.register`;
  - keymap commands with a slash name and a palette entry;
  - `data.session.*`, storage (`store`, `memory`) and `Context.options`.
  - The context gives no process, file system, env or clock, so the Claude Code way (spawn
    `coven pm status`, read task folders) cannot carry over.

## Decisions

PM calls, from the code and the API; the user can overturn any. The one marked **user** is asked
with this spec.

| # | Decision | Kind |
|---|---|---|
| A1 | The views read the coven server through the TUI's own `data.session` API, and reuse the server plugin's pure modules (`find.ts`, `prefixes.ts`, the busy and ask rules) by import, not by copy. No `coven` process and no cache file. | PM call |
| A2 | Same three views, same four groups, same three options (`language`, `band`, `toasts`), set in the profile's `tui.json` plugin options. `coven opencode setup` writes the entry. | PM call |
| A3 | A card shows the state, its age, what the PM waits on, and the last message out and in, all derived from the session's messages. Waits means a `QUESTION`, `PROD-STEP` or `DRAFT` sent with `coven_send` and no `ANSWER`, `APPROVED` or `DENIED` for that `project/task` after it. Problem means the last turn ended `failed` or `interrupted`, or a read failed. | PM call |
| A4 | The plan on each card (the PM's `todowrite` list) is shown when Task 0 finds the todo list readable through the TUI API; otherwise the card has no plan, as M2 D8 left it. | **user** |
| A5 | Toasts fire on a change between two reads: a new ask, a `DONE`, a `BLOCKED`, and a PM whose turn failed or whose session is gone. The first read after start raises none. | PM call |
| A6 | Refresh: an event subscription if the TUI API gives one, with a 60 s safety read; else a read every 5 s with the pane open and 10 s closed, as on Claude Code. Task 0 decides which. | PM call |
| A7 | The band goes in the slot Task 0 sees drawn directly above the prompt (`session.composer.top` or `prompt.footer.status`) and in `home.footer.status`. The pane is `session.panel`, opened by `/aquelarre`. | PM call |
| A8 | A live check (Task 0) in a scratch profile with the fake model, driven in tmux with `capture-pane` as the receipt, runs before any build. | PM call |

## Goals

1. In the GM's OpenCode TUI (`coven opencode gm`), a band shows how many PMs are working, waiting
   on the GM, in trouble or idle, and goes dim when none is working.
2. `/aquelarre` opens a pane with one card per live PM, grouped and ordered by urgency as on Claude
   Code.
3. Toasts tell the user when a PM asks, needs a production step, finishes, is blocked or dies.
4. `language`, `band` and `toasts` work as on Claude Code; a failed read shows the error and keeps
   the last cards.
5. Offline tests on the fake model prove the model behind the views; Task 0 and a final tmux run
   prove the drawing.

## Non-goals

- A Claude Code GM watching OpenCode PMs, or the other way round (M2 D1).
- Sharing one mod source between Claude Code and OpenCode: the host APIs differ, so only the words
  table and the grouping rules are shared (A1 covers the OpenCode side).
- Actions from the pane (stop, resume, message a PM). The GM does those.
- OpenCode 1.x.

## Anti-goals

- A view that shows a PM as fine when its read failed: a failed read is a problem, never idle.
- A toast storm: one toast per change, none at start, none for a read that only failed.
- The TUI slowed down by the reads: reads are async and never block input.
- The server password, a provider key or company configuration in the plugin, its options or its
  tests.

## Approaches

1. **A TUI plugin that reads the server through its own client** (picked). It uses the host API it
   is given, reuses the server plugin's pure rules, and has no new process or file. It costs a TUI
   build target in `opencode/`.
2. **The server plugin computes the circle; the TUI only draws it.** One reader, but 2.3.2 has no
   documented channel from a server plugin to a TUI plugin. A tool call would put the view in the
   model's context, and a file needs fs access the TUI context lacks.
3. **Port the Claude Code mod as is.** It needs `coven pm status` and the task folders. The TUI
   context has no process or fs, and `coven pm status` reads Claude sessions, not OpenCode ones.

## Design

### Model (pure, tested)

`opencode/src/tui/circle.ts` turns sessions, their last messages, statuses and todos into the
`Circle` and `Witch` shapes the Claude Code mod uses (`plugins/aquelarre/types`), except `id`,
which is the OpenCode session id. It runs over a `ReadDeps` interface, so tests feed it fixtures.
The groups, the urgency order, the plural words and the en/es table follow the Claude Code mod. The
table is copied once and pinned equal by a test that reads both files, until a second change makes
a shared module worth it.

### Views

- **Band:** one row, like the Claude Code band (`✦ 2 working · ◆ 1 waits on GM`). Dim when nothing
  is working. Hidden with `band: false`.
- **Pane:** cards as on Claude Code, sized to the panel width the slot gives. Empty state: "no
  project managers running". Error line under the title when the last read failed.
- **Toasts:** `ui.toast.show` with variant `warning` for asks and production steps, `success` for
  `DONE`, `error` for `BLOCKED` and deaths; off with `toasts: false`.

### Wiring

`coven opencode setup` adds the TUI plugin to the profile's `tui.json` with its options, beside the
server plugin. `coven opencode doctor` reports when the TUI plugin is not listed. The plugin's bundle
is built with the existing `opencode/` build and checked by its `node --test` suite.

### Live check (Task 0, A8)

In a scratch profile, offline, driven in tmux:
- the TUI plugin loads from `tui.json` under `coven opencode gm`;
- which slot draws directly above the prompt;
- a toast shows, a panel opens and a slash command registers;
- `data.session` lists sessions with their coven metadata and their messages;
- whether a todo list and an event subscription are reachable (A4, A6);
- whether timers run in the plugin runtime.

A slot, toast or session read that does not work stops the plan and comes back as a question.

## Error handling

- A read that rejects keeps the last cards, sets `error` to its first line, and marks the band
  with ✕.
- A session whose metadata cannot be read is skipped and counted in the error line.
- Renders never throw out of the plugin: a render error draws a one-line notice in the slot.

## Tests

- `node --test` on the model: grouping, waits from message pairs, problem on failed turns and
  failed reads, toast diffs (none at start, one per change), options, the en/es table parity with
  the Claude Code mod.
- An offline e2e on the fake model with a served scratch profile: a PM sends a `QUESTION`, and the
  model read through the real API shows it waiting; an `ANSWER` clears it.
- tmux `capture-pane` receipts for the band, the pane and a toast, taken at Task 0 and at the end;
  manual by nature, listed as such in the PR.

## Estimate

About 35-50 agent hours plus 2-4 hours of TTY checks: live check 4-6, model 10-14, views 10-14,
wiring and doctor 3-5, e2e 5-7, docs 3-4.

## Questions for the user

1. A4: should the cards show each PM's plan (its todo list), as on Claude Code? It needs the todo
   list readable from the TUI. Recommendation: yes if Task 0 finds it readable (about 3-5 h more);
   otherwise cards go without a plan, and the spec says so.

## Left to the builder

The file layout under `opencode/src/tui/`, the panel width handling, the exact band glyph spacing,
and the toast durations (Claude Code's are the default).

## CEO review (HOLD SCOPE)

Mode: HOLD SCOPE. This is phase 4 of the approved plan, with a fixed done-when. It is a port of a
mod the user already uses, so the review makes the port hold rather than reopening what it shows.

**Premise.** Without it, the user on OpenCode learns the PMs' state only by asking the GM. The
OpenCode hierarchy is new, so whether the user wants to watch it live is the real value test. The
band is the cheap half of that value, and the pane and toasts the rest.

**Alternatives.**

| Approach | Effort | Risk | Note |
|---|---|---|---|
| Minimal: band and toasts only, no pane | S-M, 18-26 h | Low | covers "the band shows the live PMs"; the pane is what the user opens least |
| The spec as written (parity) | M-L, 35-50 h | Med (TUI API is young) | picked |
| One shared mod for both hosts behind an adapter | XL | High | two host APIs with little overlap; nothing to share but words and rules |

Recommendation: the spec as written, since the user asked for "aquelarre", which on Claude Code
means all three views. The minimal row is the fallback if Task 0 finds no panel slot.

**Findings, by section.**

1. Architecture. One flow: a timer or event, then a read through `data.session`, then the model,
   then state in `storage.memory`, then the views. Shadow paths:
   - no sessions: the empty state;
   - a session with no coven metadata: not a PM, skipped;
   - a read that rejects: the error is kept with the last cards.
   No new process and no file.
2. Error map. A rejected read, a malformed message, a render throw and a missing slot each have a
   named outcome (see Error handling). Missing: what happens when the TUI attaches to a server that
   is not coven's. Ruled: no session has coven metadata, so the band shows the empty state, and
   doctor covers the wiring.
3. Security. Read-only on the API the TUI already holds. No credentials pass through the plugin.
   Message text in the cards is shown as text, never interpreted. Nothing new reaches a model.
4. Edge cases.
   - A PM name longer than the card: truncated with an ellipsis, as on Claude Code.
   - Two GM TUIs on one server: each reads on its own. That is acceptable at 5-10 s per read, and
     there is no shared cache since the TUI has no fs.
   - An `ANSWER` for another task does not clear an ask: the match is on `project/task`.
   - Clock skew does not apply, since ages come from server timestamps.
5. Code quality. The model is pure and imports the server plugin's rules. The en/es table is the
   one copy, pinned by a parity test (A1 notes the second-use rule).
6. Tests. Model unit tests, a fake-model e2e, and tmux receipts. Gap: a hot reload of the TUI
   plugin keeping its state. Closed by keeping the circle in `storage.memory`, plus a test that a
   second setup reads it back.
7. Observability. The band itself shows read errors (✕ and the error line). The plugin logs read
   failures through the host's logger, if the API gives one, else it logs nothing; Task 0 notes
   which.
8. State. `storage.memory` only, with no persisted store, since a restart re-reads the server.
9. API. The TUI plugin API at 2.3.2 is the contract. The version pin fixes it, and a pin bump
   re-runs Task 0.
10. Performance. One list plus one message read per PM per tick. At 10 PMs that is 11 reads per
    5 s on loopback. The reads are async and never on the input path.
11. UX. The same information order as on Claude Code: waiting first, then problems, working, idle.
    Theme colours come from the host theme keys, if 2.3.2 gives them (Task 0), else plain text with
    glyphs.

**Summary.** Mode HOLD SCOPE.
- Strongest challenges: a young TUI API, which Task 0 checks before any build; the todo list's
  reachability (A4, asked); and no shared cache between TUIs (acceptable).
- Accepted scope: the spec.
- Deferred: a shared mod source for both hosts, and pane actions.
- Not in scope: OpenCode 1.x, and cross-runtime watching.
