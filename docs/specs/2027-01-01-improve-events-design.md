# A local record of what slows the work down

Status: design for the first step of "learn offline": events only. Finding candidates in them is the next
step and its own change.

## Problem

`bench/usage_report.py` reads every transcript again on each run and prints totals. It cannot say which
kind of refusal comes back in how many sessions, or which kind of command takes the time, and it forgets a
period as soon as Claude Code deletes the old transcripts. The next steps (ranking what to improve, and
measuring scripts that come back) need the single events, without the text that came with them.

## What is built

A command that a person runs, and nothing else:

- `coven improve import` reads the local Claude Code transcripts, from where it stopped the last time.
- `coven improve import --events FILE` reads a file of events in the form below.
- `coven improve summary [--json]` counts what the store holds and says how complete it is.
- `coven improve clear` deletes the store.

No hook, no live producer, no schedule, no network, no model, no new dependency. So nothing in a session gets
slower, and the off switch is not to run it. `bench/` and the hooks' logs stay as they are; the transcript
reader of `bench/` is pinned by the paid pilot and is not changed.

## An event

One JSON object per line, version 1. These fields and no others are read:

| Field | Values |
| --- | --- |
| `v` | 1 |
| `id` | text, unique in its source |
| `project`, `session`, `task` | text; `task` may be null: unknown |
| `engine` | `claude`, `codex`, `opencode`, `fixture` |
| `revision` | `control`, `candidate`, a version number, or null |
| `kind` | `guard`, `check`, `script`, `question`, `task` |
| `op` | a name from the fixed list of its kind, else `other` |
| `result` | `ok`, `fail`, `refuse`, `allow`, `answered`, `pass`, `incomplete`, `unknown` |
| `duration_ms` | a whole number from 0, or null: unknown |
| `label` | `benign`, `protected`, or null |

**Privacy by form.** `id`, `project`, `session` and `task` are stored only as a hash. Every other field is a
number or a word from a fixed list, so no text of the input can reach the store, the summary or an error
message. An unknown field is dropped and counted. An `op` that is not in the list becomes `other`. Any other
value outside its list makes the line invalid. A message about a bad line gives its line number and the
name of the field, never the value. A hash of a name can be guessed by someone who knows the name: the store
is private to the user and is never uploaded.

## The store

SQLite, in coven's cache folder (`improve/events.sqlite3`): outside every worktree and outside the shared
memory. The folder is 0700 and the file 0600, set when it is made and checked when it is opened; a link or
a file of another user is refused.

- An event and the place reached in its file are saved in one transaction. After a stop in the middle, the
  next run starts from the last saved place.
- **The id decides what counts once, and the place only saves reading.** So a wrong or lost place costs time and
  never a wrong count.
- A place belongs to the content of a file (a hash of its first line), not to its name. A log that was
  rotated goes on under its new name, and the new file starts at the beginning. A file shorter than its place,
  or whose place is not after a line end, is read again from the start.
- A last line without a line end is not read yet.
- The same id with the same content is a duplicate. With other content it is a conflict: the event is kept out of
  every count, and the summary says how many there are.
- Events are kept for 90 days (`--keep-days`), by the day they happened, or by the day of the import when
  the source has no time. An older event is not imported, so it does not come back.

## From transcripts

One event per tool call that has ended, with the native id of the call:

| Call | Kind | Op |
| --- | --- | --- |
| refused by a hook | `guard` | the hook's name, if it is one of coven's |
| a shell command | `check` when it runs coven's check or the tests, else `script` | the program's name from a fixed list (`git`, `gh`, `rg`, `python`, ...) |
| a question to the person, or a `QUESTION` to the manager | `question` | `user` or `gm` |

- The label is always null and the task is always null: a transcript does not say whether a refusal was right,
  or which task a call belongs to. The summary says so. Nothing is guessed.
- A call without a result keeps the place in front of it until the conversation goes on; then its result
  is `unknown`.
- A resumed session copies its history. The same call in a second transcript is a copy, not a conflict: the
  first one read stays.

## The summary

The counts that the sample of the plan names: input lines, events, duplicates, conflicts, tasks (attempted,
passed, incomplete), questions to the person and to the manager, guard decisions by label with the
number of tasks touched, scripts by op with count and total time, and the time of completed tasks. Added to
it: refusals by op with the number of sessions, and the completeness: lines not read, fields dropped,
events with no task, no label or no time. A rate with an empty base is "not available", never 0.

A store that cannot be written or read ends the command with one line and exit 1. Nothing else of coven reads
it, so normal work does not notice.

## Acceptance

- The sample events twice: 15 events, and the same summary as its expected file. Then with the file rotated, cut in
  the middle of a line, stopped between two runs, and with a conflicting id.
- A made-up token, a private path and a free text, as extra fields and as the value of every field: none is in the
  store's bytes, the output or the errors.
- A second project with the same op does not change the first one's counts.
- A store in a folder that cannot be written: exit 1, one line, and the other commands work.
- Made-up transcripts only. Reading real ones with this command waits for the owner's word.

## Left out

- A live producer in the hooks: the transcripts hold what is needed. It comes back only if they do not.
- Codex and OpenCode sessions: a second source, when the first one has proved useful.
- Labels and tasks: who sets them belongs to the next step.
