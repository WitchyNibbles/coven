# `/aquelarre` answers with the PM list as text

## Problem

`/aquelarre` run from Claude Desktop over Remote Control answers "The aquelarre is open.": the
terminal placed the pane, and Desktop shows none. The command's text reply is the only part that
reaches every surface, and it does not carry the list. When no surface places the pane, the reply
drops the reason the engine gave.

## Decision

The reply is today's first line plus the list, read from the same `circle` state the pane draws,
after the read the command already makes. The pane, the band and the toasts do not change.

```
The aquelarre is open.
◆ 1 waits ⋆ ✕ 1 problem ⋆ ✦ 1 working ⋆ ○ 1 paused · ↻ 12:00:05

- ◆ tower · waits on the GM · since 09:00 · QUESTION #2: waiting for an answer
- ✕ magic · process dead · 2h · BLOCKED #1: no repo access
- ✦ coven · working · 3m · Write the failing test
- ○ sleepy · paused · 14m · DONE #2: hooks moved

⋆ 3 done · 1 stopped
```

- One line per live PM, in the pane's order, with the pane's words: glyph, name, state word, the
  card's right edge (since when it waits, else its age), then what it is doing or waiting on.
- What it is doing: the current plan step when the PM is working or paused and has one. Any other
  PM (waits, has a problem, or has no current step) gives the message its card shows, with the
  not-delivered mark and the count of other items it waits on.
- That last part is cut to 100 characters, so a long message does not fill the transcript.
- A list line starts with `- `: a surface that renders the reply as Markdown keeps one PM per line,
  and the terminal still reads well.
- The other states use the pane's texts: still reading, no PMs, no one working, and a failed read
  (its error, then the last known list with the time it was read). A project manager's own session
  never reads, so it gets the pane's role sentence.
- When the pane is not placed, the first line carries the engine's reason in parentheses.
- Everything is in the configured language.

## Always, not only with a remote surface

The list is always in the reply. The terminal and Desktop can be attached to one session at once,
and a transcript written with only the terminal attached is read later from another computer, so
what is attached when the command runs does not say who will read the reply. The cost is a few
lines in the terminal's transcript, only when the person runs the command.

## Not in scope

- A pane on Desktop over Remote Control: the surface decides whether it places panes.
- A reply that updates itself: it is a snapshot, with the time of its read.
- Waiting for a read that a timer or another window already started: the reply then shows the last
  known list and its time. The list is usually seconds old, and up to about a minute when nothing had
  changed (`SAFETY_MS`). In the first moments of a session it shows "Reading the PMs…".
