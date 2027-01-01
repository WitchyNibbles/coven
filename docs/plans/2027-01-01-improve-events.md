# A local record of what slows the work down

**Goal:** single events from local transcripts, without their text, in a private store that counts each one once.

**Spec:** `docs/specs/2027-01-01-improve-events-design.md`. It decides; this plan says where things go.

## Constraints

- Standard library only. Python 3.12 and later. `bench/usage_transcripts.py`, `bench/prices.py`, `hooks/` and the
  hooks' logs do not change.
- No text of the input in the store, the output or an error, in any form.
- Tests use made-up transcripts and temporary homes (`HOME`, `XDG_CACHE_HOME`, `CLAUDE_CONFIG_DIR`) only. Nobody runs
  the new commands on the real cache or the real transcripts.
- Every test checks behaviour through the command or the public function, and fails when that behaviour breaks.

## Review focus

Inputs that the spec implies and that are likely to bite:

1. A line of several megabytes, or JSON nested thousands deep: an invalid line, no traceback (`coven.safe_json`).
2. `NaN`, `1e400`, `true`, a list or a lone surrogate where a name or a number belongs: an invalid line.
3. Standard input that ends at once, or a file with no valid line: 0 events, exit 0, and the summary says so.
4. A store written by a later version, or a file that is no database: one line and exit 1; it is not overwritten.
5. A reader that closes the pipe early (`| head`): no traceback from the exporter.

## Task 1: the event form, the store and the command

Files: new `src/coven/improve/__init__.py`, `events.py`, `store.py`, `cli.py`; `src/coven/cli.py` (one more entry in
`COMMANDS`); `src/coven/paths.py` (`improve_dir()`); new `tests/improve/test_events.py`, `test_store.py`,
`test_improve_cli.py`; the sample as `tests/improve/events.jsonl` and `expected-summary.json`; README (one row, where
the commands are listed) and CHANGELOG.

- `events.py`: `Event` (frozen dataclass, the fields of the spec), `parse(line: str) -> Parsed`, where `Parsed` holds
  the event and the number of dropped fields, and `InvalidEvent(CovenError)` that names a known field or `json`. The
  fixed lists are public constants: `OPS: Mapping[str, tuple[str, ...]]` by kind, `CAUSES`, `RESULTS`, `LABELS`, `ENGINES`.
  `CAUSES` is `production`, `approval`, `protected_place`, `secret`, `session_start`, `push_or_merge`, `unreadable`, `other`.
- `store.py`: `Store.open(path, *, create: bool)` with the checks of folder, file and owner; `add(dataset, file, lines, now)
  -> Added` in one transaction; `summary() -> Summary`; `clear()`. Hashes: HMAC-SHA256 with the store's key over
  `<field>\0<dataset>\0<text>` for `id`, and `<field>\0<text>` for the others, so that a project is the same one in two
  datasets. `PRAGMA user_version` is 1. The lock is `flock` on a file beside the store, held for a whole import or
  `clear`, and never waited for.
- `cli.py`: `register(subparsers)`, the three commands, the text and the JSON form.

Steps: the sample's expected numbers as a failing test first; then each row of the table of equal ids in both orders;
then privacy; then the files and the lock; then the command.

## Task 2: events from the transcripts

Files: new `bench/usage_events.py`, `tests/test_usage_events.py`.

- `events(projects: Path) -> Iterator[dict[str, object]]` and `main(argv) -> int` with `--projects DIR` (the default of
  `usage_report.py`). It uses `read_record`, `blocks`, `as_object`, `timestamp` and `REFUSAL` of `usage_transcripts`,
  `what_it_does` of `usage_commands`, and needs no change in them.
- The marks of the script ops and the words of the causes are two tables at the top, each in the order that decides.
- The tests check every printed line with `coven.improve.events.parse`: none is invalid, and none has a dropped field.
- One test takes the refusals that the hooks really print for a handful of commands (judged by the hooks' own
  functions, nothing is run) and expects the right cause, so that a reworded message fails here.
- One test goes the whole way: made-up transcripts, the exporter, the import twice, the summary.

Steps: one test per rule of the spec's section "From transcripts", first failing, then the rule.

## At the end

`coven:final-reviewer` on the branch, `check.py full` in CI, the PR. It says what was not done: no real transcript was
read, so neither the time of a full read nor the share of wrong marks is known.
