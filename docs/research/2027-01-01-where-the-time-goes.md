# Where the time of coven's sessions goes

2027-01-01, coven 0.5.1. `bench/usage_report.py` now has a section "Time". It says where the elapsed
time of the sessions goes, so that a later change can be compared with the same report.

This document holds no real figures. Run the report on your own history to see yours.

## Run it

```bash
python3 bench/usage_report.py --since 2026-12-01 --until 2026-12-31 --no-amounts
python3 bench/session_text.py
```

Both run with the system `python3` and need no package. The days are in UTC, and both are counted in
full. `--no-amounts` takes the money out of the rest of the report. The section "Time" has none.

Claude Code deletes transcripts after 30 days by default. A window can be counted again only while
its transcripts exist, so keep the printed report.

## The kinds

Each second between the first and the last record of a session is in exactly one kind:

| Kind | What it holds |
| --- | --- |
| model | from a prompt or a tool result to the end of the next message of the model |
| work | inside any call that is not in a row below |
| checks | inside a command that runs tests or coven's check |
| repeated | a check with the same command as an earlier one in the session, with no possible edit or change of folder seen in between |
| polling | inside a command that only waits, such as `sleep` or `--watch` |
| person | inside a question dialog that the user answered |
| refused | inside a call that a hook refused |
| between turns | from the end of a turn to the prompt that starts the next one |
| unknown | everything else |

Calls can run side by side in one session. A second then goes to the first open kind in this order:
model, work, checks, repeated, polling, person, refused, between turns. A wait is counted only when
nothing useful ran next to it. The kinds of a session add up to its time. In the printed table the
column "checks" includes "repeated", so do not add both.

Between turns is the time in which a session has nothing to do. A subagent waits until its parent
writes again. A manager waits for an answer, a background task or the user. The row also holds the
time in which a session was closed, when it was resumed later in the same file.

An idle session costs no tokens, so this row is not a loss by itself. But after a long pause the
prompt cache may have expired, and then the next turn costs more.

A turn has ended when its last message makes no call and every call of the turn has its result. The
message may also give a reason for its stop. If that reason is not the end of the turn, the time
stays unknown. A message with no reason is accepted before a prompt, unless it holds only thinking.

Some turns start without a prompt. Then the last message must say that it ended the turn, and the
row stops at the first record after it. The rest is unknown, because the model was already writing
for a part of it. With no record in between, all of the time is unknown.

Unknown is never guessed into another kind. The report splits it by reason into unclear commands,
waits over two hours, calls with no result, and other. It holds:

- a call with no result, and a dialog with no answer
- the time from the end of the last turn to the last record of the file
- the time from a local slash command to the next prompt, because the model did not answer it
- a wait of more than two hours, because the machine probably slept
- a command that waits and also does something else, such as `make build && sleep 2`, because its
  text does not say how long each part took; a quick look such as `tail` or `grep` next to the wait
  does not count as something else
- a command that names a wait or a check and whose quotes never end
- a command of more than 10,000 characters, which is not read because a very long one could take a
  minute or more; it also counts as a possible edit
- the time before a message after an interruption or a line that cannot be read, or before a message
  that Claude Code wrote itself

## Totals and coverage

"Session s" adds up every session. "Elapsed s" counts the time that sessions share once. Two workers
that start together and take 10 and 6 seconds give 16 session seconds and 10 elapsed seconds.

An incomplete session stays in the count of attempted sessions. It is one whose last call has no
result, or whose file has a line that cannot be read. The report also gives the number of days with
no record. It does not see the sessions of Codex and OpenCode.

## What counts as polling

Every part of the command has to be a wait or a quick look at what is there. A question to another
program, such as `gh` or `curl`, counts as part of the wait only in the condition of a loop or an
`if`:

| Command | Kind |
| --- | --- |
| `gh pr checks 4 --watch` | polling |
| `until gh pr checks 4; do sleep 9; done` | polling |
| `sleep 60; tail -5 /tmp/log` | polling |
| `sleep 60; gh pr checks 4` | unknown |
| `while true; do gh pr checks 4; sleep 9; done` | unknown |
| `for i in 1 2 3; do gh pr checks 4 && break; sleep 9; done` | unknown |

So polling is a lower bound, and part of unknown is really waiting. Keep that in mind when you
compare two windows: a change of habit from `sleep 60; gh pr checks 4` to `gh pr checks 4 --watch`
looks like more polling, although the sessions may wait as long as before.

The report also has an older block on waiting, which did not change. Either figure can be the larger
one:

- The older one takes the whole time of a command whose text names a wait in a form it knows, also
  when the command does other work or only names the wait in a quoted text. It drops a wait of more
  than two hours, and it misses forms such as `sleep $DELAY`.
- Polling knows that form, but it takes only commands that do nothing but wait. It leaves out the
  seconds in which something more useful ran side by side.

## Limits

- **Refused calls are a lower bound.** A call counts as refused when its result is an error that
  starts with one of two wordings: `PreToolUse:<tool> hook error`, which
  [Claude Code's hooks reference](https://code.claude.com/docs/en/hooks) shows, or the prefix of
  coven's own hooks, such as `coven prod-guard:`. A refusal in other words is counted as the kind
  of call it was.
- **Checks are a lower bound.** The code knows the usual ways to run tests, also behind `timeout`,
  `env`, `uv run`, `poetry run`, `npx` or `bash -c`. Any other form, such as a script of the project
  that runs the tests, counts as work.
- Repeated checks can be too low. Every tool that is not known to be read-only counts as a possible
  edit, and so does a command that may write a file outside `/tmp`. A check that writes its own output
  there counts as an edit too. A `cd` to another folder, or to one that the text does not make clear,
  also starts the count again. The same check written in another way is not seen as the same.
- Repeated checks can also be too high. An edit made inside a script is not seen, and neither is an
  edit by an agent in the background that started before the first of the two checks.
- Only waits have the two-hour cut. If the machine slept during any other call, or while the model
  wrote, that time stays in its kind.
- The lines of a transcript are read in the order of the file. Lines out of time order can lose a
  call, and its time is then unknown or in another kind.
- A session counts in a window only when it has a record inside it. A call that spans the whole window
  leaves none, so that time is missing and its days are reported as days with no record.
- A command that runs in the background ends at once in the transcript, so its run time is not seen.
- Time at a permission prompt is inside the call, so it is not in "person".
- A subagent has its own transcript. While its parent waits for it, the parent's time is work.
- The last table says what a change could save at most. It does not say that a change would save it.

## Example with made-up sessions

SYNTHETIC: these figures come from the invented sessions in `tests/test_usage_time.py`. They say
nothing about real work. A test checks that this block is what the code prints.

```text
Time
  sessions attempted: 4, of them incomplete: 1 (a line that cannot be read, or the last call has no result)
  days of the window with no record: 0 of 1
  not seen: the sessions of Codex and OpenCode (only Claude Code's transcripts are read)

  role             sessions   session s   elapsed s
  pm                      1        1890        1890
  implementer             2         670         370
  reviewer                1         130         130
  total                   4        2690        1890
  session s adds up every session; elapsed s counts the time that sessions share once, so the first may be larger

Time by kind (session seconds; checks holds the repeated ones)
  role                 model      work    checks  repeated   polling   refused    person  between turns   unknown
  pm                     147         1         0         0       900         2       240            530        70
  implementer            429         1       240       120         0         0         0              0         0
  reviewer               100         0         0         0         0         0         0              0        30
  total                  676         2       240       120       900         2       240            530       100
  unknown by reason: unclear commands 70, waits over two hours 0, calls with no result 30, other 0
  refused calls: 1

Time that a change could save, at most (session hours, share of session time)
  polling               0.25   33.5%
  between turns         0.15   19.7%
  person                0.07    8.9%
  repeated checks       0.03    4.5%
  unknown               0.03    3.7%
  refused calls         0.00    0.1%
  do nothing            0.00    0.0%
```

## The text at the start of a session

`bench/session_text.py` runs the plugin's SessionStart hooks in a made-up home with an empty store.
For this checkout they add 8702 characters: 8419 from `session_context` (the routing text) and 283
from `memory_context`. This figure is measured, not synthetic, and is the same on every machine.
