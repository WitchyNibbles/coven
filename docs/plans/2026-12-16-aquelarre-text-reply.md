# `/aquelarre` text reply Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use coven:subagent-driven-development to implement
> this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `/aquelarre` answers with the PM list as text, so it reads on any surface.

**Architecture:** The `command.run` hook in `plugins/aquelarre/hooks/register.tsx` already reads the
circle before it answers. It now also turns that `circle` state into text with the helpers the cards
use. What a card's message line says is pulled out of the JSX into one data function, which the card
and the text both use.

**Tech Stack:** TypeScript, Claude Code mod API, `claude plugin test`.

**Spec:** `docs/specs/2026-12-16-aquelarre-text-reply-design.md`

## Global Constraints

- The pane, band, widget and toasts draw exactly as before: no existing test changes.
- No second source: only the `circle` atom, after the read the command already makes. No new
  `$.process` or `$.fs` call.
- Every word comes from `TEXT`; both languages stay complete. Reuse existing entries; add one only
  when no existing one fits.
- No new dependency, no suppression, no weakened lint or type rule. No Co-Authored-By trailer or
  "Generated with" line.
- The live production guard reads every Bash command. A refused command is not reworded or rerouted:
  stop and report it. Read files whose name or content trips it with the Read tool.
- Never run `check.py full` or a Docker build: other benchmarks run on this machine until 23:45.

## Review Focus

1. The message logic has one home: the card and the text cannot disagree.
2. Waiting PM whose last message out is the awaited item shows that message; otherwise the awaited
   item with `waiting for an answer` and `+N more`.
3. A dead PM with a current plan step shows its message, not the step.
4. A failed read keeps the last list and shows the error; a first failed read shows only the error.
5. A role session's reply reads nothing and says so.

---

### Task 1: The text reply

**Files:**
- Modify: `plugins/aquelarre/hooks/register.tsx`
- Test: `plugins/aquelarre/hooks/register.test.tsx`
- Modify: `plugins/aquelarre/README.md` ("What it shows"), `CHANGELOG.md` ("Unreleased")

**Interfaces:**
- A pure data function for what a card's message line says (kind, refs, text, not delivered, how
  many others), used by `messageBody` and by the text.
- `replyText(state: Circle, t: Text): string`: the summary line with the read's time, one `- ` line
  per live PM, the resting line. Pure: no `$`.
- The `command.run` hook returns the first line, then `replyText`, or `t.rolePane` in a role session.

- [ ] **Step 1: Failing tests.** The test stage's `ui.open` answer becomes settable, so a test can
  answer `{ isPlaced: false, reason: 'no surface places panes' }`. Assert on the text
  `$.command.run` resolves with:
  - `MIXED`: the whole reply, line by line (order, words, edge, summary and time, resting counts);
  - the same list in Spanish;
  - a working PM with a current step shows the step; a dead PM with one shows its message;
  - a waiting PM: its awaited message, and the awaited item with `+1 more`;
  - an undelivered last message carries the not-delivered mark;
  - a message over 100 characters is cut with `…`;
  - no PMs; only resting PMs; a failed first read; a failed read after a good one;
  - a role session: the role sentence, and nothing touched;
  - not placed: the reason in parentheses, and the list still follows.
- [ ] **Step 2: See them fail** for the missing text: `claude plugin test plugins/aquelarre`.
- [ ] **Step 3: Implement.** Pull out the message data function first, as its own commit, with every
  existing test green. Then the reply.
- [ ] **Step 4: README and changelog,** one short entry each: the command also answers with the list
  as text, for surfaces that do not show the pane.
- [ ] **Step 5: Check** with
  `python3 .coven/check.py fast plugins/aquelarre/hooks/register.test.tsx` and
  `claude plugin validate plugins/aquelarre`, then commit.
