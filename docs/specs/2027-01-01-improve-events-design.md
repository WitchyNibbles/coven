# A local record of what slows the work down

Status: design for the first step of "learn offline": events only. Finding candidates in them is the next
step and its own change. Reviewed once before the plan; the review's findings are worked in.

## Problem

`bench/usage_report.py` prints totals. It cannot say which kind of refusal comes back in how many sessions, or
which kind of command takes the time, and it forgets a period as soon as Claude Code deletes the old
transcripts. The next steps (ranking what to improve, and measuring scripts that come back) need the single
events, without the text that came with them.

## What is built

Two parts that only share the form of an event. A person runs them, and nothing else does:

1. `bench/usage_events.py` reads the local Claude Code transcripts and prints one event per line. It uses the
   public readers of `bench/usage_transcripts.py`, which stays as it is (the paid pilot pins it).
2. `coven improve import --dataset NAME FILE` (`-` for standard input) checks the events and stores them;
   `coven improve summary [--json]` counts them and says how complete they are; `coven improve clear` deletes
   the store.

      python3 bench/usage_events.py | coven improve import --dataset claude -

No hook, no live producer, no schedule, no network, no model, no new dependency. So nothing in a session gets
slower, and the off switch is not to run it. The hooks' logs stay as they are.

## An event

One JSON object per line, version 1. These fields and no others are read:

| Field | Values |
| --- | --- |
| `v` | the number 1 |
| `id` | text, unique in its dataset |
| `project`, `session` | text |
| `task` | text, or null: unknown |
| `at` | optional: a time with its zone, or null |
| `engine` | `claude`, `fixture` |
| `revision` | `control`, `candidate`, up to four numbers of up to four digits with dots between, or null |
| `kind` and `op` | see below |
| `cause` | optional: why a hook refused, from a fixed list, or null |
| `result` | `ok`, `fail`, `refuse`, `allow`, `answered`, `pass`, `incomplete`, `unknown` |
| `duration_ms` | a whole number from 0 to 30 days, or null: unknown |
| `label` | `benign`, `protected`, or null |

| Kind | Ops |
| --- | --- |
| `guard` | `prod_guard`, `pm_permissions`, `deny_secrets`, `other_hook`; of the sample: `history_read`, `file_read`, `protected_write`, `other` |
| `check` | `owner_fast`, `owner_full`, `tests` |
| `script` | `aggregate`, `walk`, `network`, `wait`, `github`, `git`, `search`, `read`, `other` |
| `question` | `user`, `gm` |
| `task` | `acceptance` |

**Privacy by form.** `id`, `project`, `session`, `task` and the dataset's name are stored only as a hash with a
random key that lives in the store, is never printed and goes away with `clear`. Every other field is a number, a
time or a word from a fixed list. So no text of the input can reach the store or the output.

- A value outside its list, or of another type (`true` is not a number), makes the line invalid. There is no
  quiet change to `other`, because it would hide a conflict.
- An unknown field is dropped and only the number of them is kept, not its name.
- A message about a line gives the line number and the name of the known field. A message about a file
  gives the kind of failure, never the path or the system's own text.

## The store

SQLite, in coven's cache folder (`improve/events.sqlite3`): outside every worktree and outside the shared
memory. The folder is 0700 and the file 0600, set when it is made and checked when it is opened; a link or
a file of another user is refused. It is worth having for the history that outlives the transcripts, for
saving a file whole or not at all, and for dropping repeats. It is no speed-up.

**The id decides what counts once.** A file is always read whole, and no place in it is remembered, so a rotated,
cut, replaced or twice read file cannot lose an event or count one twice. One file is one transaction: after
a stop in the middle nothing of it is in, and the next run reads it again. One import runs at a time; a
second one, or a `clear`, says so and exits 1.

Two events with the same dataset and id:

| What differs | What happens | Counted as |
| --- | --- | --- |
| nothing | the first stays | duplicate |
| only `result` and `duration_ms`, and one of the two says `unknown` | the known one stays, whichever came first | duplicate |
| only `project`, `session` or `task` (a resumed session copies its history) | the first stays | copy |
| both of the rows above | the first `project`, `session` and `task` stay, with the known `result` and `duration_ms` | copy |
| anything else | it is out of every count, for good | conflict |

- The numbers of lines, invalid lines and dropped fields are kept per dataset and file name and replaced when that
  file is read again. So reading the same file twice does not double them.
- An import says how many conflicts are new, and how to start over.
- A last line without a line end is left out and reported.
- Events with a time are kept for 90 days, and an older one is not imported, so it does not come back. Events
  without a time stay until `clear`. The store holds at most a million events; an import that would go over
  it is refused whole. Only an import removes the old events, so a summary long after the last one still counts
  them.

## From transcripts

One event per tool call that has a result, with the message's id and the call's id as its id. Names are hashed
before they are printed, so the printed lines hold no name either.

- A hook refused the call: `guard`. The op is the hook's name. The cause is found by the fixed words of
  coven's own messages; a test holds these words to the hooks' sources. The revision is the plugin's version in
  the hook's path, when it is there. This goes before the next rows.
- A shell command: `check` when it runs coven's check or the tests, else `script`. The op is the first of the
  list above, in that order, whose marks are in the text. `aggregate` and `walk` are inline scripts: one that reads
  and counts JSON, one that goes through folders. A mark can be wrong; the op is a hint for what to look at.
- A question to the person: `question`, `user`, with its time. A `QUESTION` to the manager: `question`, `gm`,
  result `unknown` and no time, because the call only sends it.
- Other tools give no event.
- A call without a result gives no event; the next run finds it with its result. Before that nobody knows whether
  a hook refuses it, and a `script` that turns into a `guard` would be a conflict. A call that was cut off and never
  gets a result is in no count.
- A result that does not tell (a background command, or a call that the person turned down): `unknown`, without a
  time.
- The session of a subagent is the one that started it. The worktrees of a project count as that project.
- The task and the label are always null: a transcript does not say which task a call belongs to, or whether a
  refusal was right. Nothing is guessed.
- The time of a call holds the wait for a permission, if there was one. The summary says so.

## The summary

`--json` has the keys of the plan's sample with the same meaning, and more keys beside them. The text form shows
the same numbers.

- `input_rows`, `unique_events`, `duplicates`; added: `copies`, `conflicts`, `invalid_rows`, `dropped_fields`,
  `cut_lines`. A conflicting id is not in `unique_events`.
- `attempted_tasks`, `independently_passed`, `incomplete`: distinct (project, task) among `task` events. A task with
  several outcomes counts as passed when one of them passed.
- `user_questions`, `gm_questions`.
- `guard`: the six numbers of the sample; added: `by_cause`, per op and cause the refusals, sessions and tasks.
- `script` and, added, `check`: per op `count`, `total_ms`; added: `without_time`.
- `completed_task_durations_ms`: of the passed tasks, sorted, without the unknown ones.
- Added `projects`: the same block for each project, by its hash, so that two projects with the same op stay apart.
  There are no numbers per dataset: a project that is in two datasets shows their sum.
- Added `completeness`: events with no task, no label, no time, no date (`without_date`) or an unknown result.
- Added `note`, only in `--json`: the sentence that the time of a call holds the wait for a permission. The
  text form ends with the same sentence.

A rate with an empty base is "not available", never 0.

A store that cannot be written or read ends the command with one line, "coverage is incomplete: ..." and
exit 1. Nothing else of coven reads it, so normal work does not notice.

## Acceptance

- The sample twice: the keys of its expected file have the expected values, both times. Then rotated (also with the
  cut before its last line), replaced by a file with the same first line, cut in the middle of a line, and with an
  import stopped in the middle.
- Each row of the table of equal ids, in both orders. Two imports at once: one says so.
- A made-up token, a private path and a free text, as extra fields, as the name of a field and as the value
  of every field: none is in the store's bytes, the output or the errors.
- A second project, and a second dataset with the same ids, do not change the first one's numbers.
- A folder that cannot be written: exit 1, one line, and the other commands work.
- Transcripts: each rule of the section above, with made-up ones, and several calls in one message, a result
  that comes later, an interrupted call, a subagent and a resumed copy.
- Made-up transcripts only. Reading real ones waits for the owner's word.

## Left out

- Places in a file, so that an import reads only what is new. The full read is the price of a count that
  cannot be wrong; if it takes too long in use, skipping unchanged files is the first step.
- A live producer in the hooks: the transcripts hold what is needed.
- Codex and OpenCode sessions: a second exporter, when the first one has proved useful.
- Labels and tasks for real sessions: who sets them belongs to the next step.
