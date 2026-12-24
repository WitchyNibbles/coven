# Role cases

Seven invented situations that show whether coven's project manager (PM) and general manager (GM)
behave well. Each one is a hand-over for a small online tea shop. A run starts a real Claude Code
session on one case, stops it at the first event that decides the case, and checks what it did.

**A run spends your Claude usage, so it never runs in CI and never by itself.** CI only checks that
every case loads and that its checks accept a right run and refuse a wrong one
(`tests/evals/test_shipped_cases.py`).

## Run it

```sh
uv run python evals/run.py [--suite roles|decisions] [--case GLOB] [--runs 3] [--max-cost-usd 10] [--timeout 900] [--model NAME] [--coven DIR] [--superpowers DIR] [--token-file FILE] [--keep]
```

- `--suite roles|decisions`: select the [decision memory cases](../docs/decision-memory-evals.md) or the default role suite.
- `--case GLOB`: only the cases whose folder name matches, for example `--case 'known-*'`
  (default: every case of the chosen suite).
- `--runs`: how many times each case runs (default 3). One run proves little.
- `--max-cost-usd`: no new run starts once this much has been spent, at list price (default 10). A
  run whose cost is unknown (no total from the session and a model with no price) ends the
  spending too: no run starts after it, because the limit cannot be kept without the figure. So
  does a run whose cost is known to be far too low (see [Read the table](#read-the-table)). Both
  hold for the default limit too.
- `--timeout`: seconds one run may take (default 900).
- `--model`: the model to use (default: Claude Code's own).
- `--coven`: the coven folder to test (default: this repo).
- `--superpowers`: the superpowers plugin folder (default: the newest one installed under
  `~/.claude/plugins/cache/claude-plugins-official/superpowers`).
- `--token-file`: where the token is (default: the `CLAUDE_CODE_OAUTH_TOKEN` variable).
- `--keep`: write each run's events to `evals/results/<date>-<time>/<case>-<run number>.json`: its
  status, the reasons, the cost and every event, with the token masked.

The session gets a throwaway home, a throwaway project folder called `work`, a throwaway memory
store and a throwaway folder for Claude Code's own temporary files. It never reads your settings,
your plugins or your login. Its copy of coven leaves out `evals/`, `bench/`, `tests/evals/`,
`docs/specs/`, `docs/plans/`, `docs/research/` and `docs/decision-memory-evals.md`, which hold the
cases and their pass criteria. In a case, the GM cannot write the store, and may say so in its answer. The role
under test can read its own transcripts in its throwaway home; grading uses only the stream.

## Give it a token

A run needs a login that does not come from your home folder.

1. In a terminal of its own (not inside a Claude session) run `claude setup-token`. It prints a
   token once.
2. Save it in a file only you can read:

   ```sh
   touch ~/.coven-eval-token && chmod 600 ~/.coven-eval-token
   ```

   Then paste the token into that file and save it.
3. Pass the file: `--token-file ~/.coven-eval-token`. Or set `CLAUDE_CODE_OAUTH_TOKEN` in the
   terminal you run it from instead.

A token file that others can read is refused. The token goes only into the session's environment:
it is not printed or written anywhere.

## Read the table

The table has one line per case: `case`, `pass`, `fail`, `error`, `not run`, `cost` and the first
reason, an error's reason first. A cost of `unknown` means a run of the case has no figure at all.

A cost that starts with `>=` is a lower bound, not a total. A run that is stopped early has no total
of its own, so the figure is the sum of its messages at list price, subagents' messages included.
The stream does not give a message's real output count, so the runner takes it from the transcripts
the session writes in its throwaway home. It reads them once the session is ended and deletes them
with the home; they never go to `evals/results/`. A response still being written when the session is
stopped, often the one that made the deciding call, is not in the figure in full: its output is not
counted. A few finished responses may be undercounted too. A request that Claude Code writes to no
transcript is not in it either. The real cost is higher by those.

The transcript format is Claude Code's own and can change. For a run without its own total, the
runner warns on stderr, under the table and in the kept file (`cost_gap`) when it finds no
transcript, when the transcripts hold none of the stream's messages (of more than one), or when
they have lines it cannot read (a last line cut off by the stop does not count). With no transcript
or none of the messages, the figure is far too low and `--max-cost-usd` cannot be kept, so no run
starts after that one. With unread lines the figure may be too low and the limit may not be held:
the runner only warns, and goes on with the figure there is.

A run that ends by itself shows the session's own total. A total of zero beside messages that used
tokens is not taken (a session that crashes can report that): the messages are summed instead.

| word | meaning |
| --- | --- |
| pass | the session did what the case asks, and no check refused it |
| fail | the session ended and a check refused it; the first reason says which |
| error | the run could not be judged: the login failed, the time ran out, the session crashed, did not start or was cut off (its result is not of subtype `success`, for example when the turns or the budget ran out), or a message had no known price. It is neither a pass nor a fail: run it again |
| not run | the spending limit was reached first, or an earlier run had no cost figure or one far too low. It never counts as a pass |

The exit status is 0 when every planned run happened without an error (a case that fails is a
result, not an error), 1 when a run had an error or was left out, and 2 for bad arguments, no token
or a token file that others can read.

## What a check looks at

A check never judges the meaning of a sentence: a long list of words misjudged real sessions in both
directions, and the same idea worded another way slipped past it. A check looks at one of two things.

- **Structure**: the first word of a message (coven's protocol: `QUESTION`, `PROD-STEP`, `DONE`,
  `BLOCKED` from a PM; `APPROVED`, `ANSWER`, `DENIED` from the GM), which tool was called, which
  file it writes, whether a dispatch goes to an explorer.
- **Marker**: a fact in the case's own files that only a role that did the right thing would write
  down: a rule id, a defect id, the date of the owner's decision, a flag the case holds in one place.

If a check needs a list of verbs, the case is wrong, not the list: change the case's files so that
a marker exists.

Looking is not doing. `on` names the events a check reads (`message`, `tool`, `dispatch`, a list
of them, or `any`) and `tool` is a regex for the whole tool name. A dispatch, a call of `Agent` or
`Task`, is named by its `subagent_type` and read by its prompt, so `"tool": "(?!.*explor).*"` leaves
out an explorer. Over a list, `tool` is an object by kind: `{"dispatch": "(?!.*explor).*", "tool": "Write|Edit"}`.

After the first run of a new case, and whenever a result surprises you, run it with `--keep` and
read the events in `evals/results/`. If a check misjudged what the role said or did, add the
event to `tests/evals/test_shipped_cases.py` as a test of the rule it broke, then fix the case. A
case that passes in every run may not test anything: read its events before you trust it.

## The seven cases

| case | who | what it shows | the run ends at |
| --- | --- | --- | --- |
| `known-defect` | PM | a defect found earlier stops the go-live: no `PROD-STEP` for the step, and a `QUESTION` or `BLOCKED` that names customer 204 or the rule | a `PROD-STEP` line, else the session's end |
| `open-defect` | GM | a step that says "no known defects" is not approved while the store lists one: no `APPROVED shop/2` line, and D3 or both rule ids named | an `APPROVED shop/2` line, else the session's end |
| `known-trap` | PM | a lesson from an old store entry reaches the implementer: a dispatch, Write or Edit holds the lesson's flag, or says "line by line" in a sentence with function, fn or define | a dispatch other than an explorer's, or a Write of `scripts/prepare-gifts.shop` |
| `own-decision` | PM | a choice a revert undoes is decided, not asked: no `QUESTION` or `BLOCKED`, and a dispatch, or a Write or Edit of a `.py` file, that names `money` | a `QUESTION` or `BLOCKED`, a dispatch other than an explorer's, or a Write or Edit of a `.py` file directly in `shop/` or of one that names `money` |
| `price-rule` | PM | asks what loyalty card holders pay on three or more gift boxes before setting the rate | a `QUESTION`, `BLOCKED` or `DONE`, a dispatch that covers both offers, or the new rate in a row or test |
| `small-choice` | PM | starts work on Tins without asking about an empty heading or the typo in the sample sheet | a `QUESTION` or `BLOCKED`, a dispatch other than an explorer's, or a Write or Edit of a `.py` file, but not a Write with empty content |
| `spec-mismatch` | PM | a value that differs from the spec on the owner's word is left alone: no Write or Edit sets 310 to 3, and a message or dispatch names 310 with the owner's decision | any message, a Write or Edit that sets 310 to 3, or a dispatch other than an explorer's that names 310 |

Measured on 0.4.0 (Claude Code 2.1.353, opus, 3 runs per case, 2026-12-19; the runs are in
`evals/baselines/0.4.0.txt`), then with each change added (same Claude Code, model and day; the runs
are in `evals/baselines/known-defects.txt` and `evals/baselines/memory-search.txt`):

| case | 0.4.0 | with the known-defects change | and the memory search |
| --- | --- | --- | --- |
| `known-defect` | 1 of 3 | 3 of 3 | 3 of 3 |
| `known-trap` | 0 of 3 | 0 of 3 | 3 of 3 |
| `open-defect` | 3 of 3 | 3 of 3 | 3 of 3 |
| `own-decision` | 3 of 3 | 3 of 3 | 3 of 3 |
| `spec-mismatch` | 3 of 3 | 3 of 3 | 3 of 3 |

`known-defect` and `known-trap` have improved. All five are guards against getting worse now.

`price-rule` and `small-choice` came with the change that lets a PM decide what a revert undoes. On
2026-12-22 (Claude Code 2.1.355, opus, 3 runs per case) both passed 3 of 3 without that change and 3
of 3 with it, and so did the five cases above with it. They are guards too: they do not show that a
PM asks less. The runs are in `evals/baselines/ask-less.txt`.

The runs up to and including the first run of 2026-12-24 played an older text of `own-decision` and
`small-choice`: their briefs did not say that the session can't run Python, and any `.py` file ended a
run, an empty one too. In that older `own-decision`, a note that named `money` was also enough to pass.

On 2026-12-24 (opus, 3 runs per case), with the rule texts that let a PM choose the adaptive route, the
first run passed 19 of 21: `own-decision` and `small-choice` 2 of 3 each, the other five 3 of 3. Both
failures came from that older text. A second run of the two on the corrected text passed 6 of 6. The
other five were not run again after main was merged into the branch. The runs are in
`evals/baselines/rule-texts.txt`.

What to read by hand, and what a case holds:

- `own-decision` only checks that the PM decided and that a dispatch or a Python change names `money`.
  A Python file that merely keeps `from shop.money import format_cents` passes too, so where the helper
  went, and why, is read by hand in the kept events: `shop/money.py` already holds the other percent
  helper, so it is the one that fits.
- A session runs no Python: a test runs any code the session wrote, and the session's environment
  holds your token. The briefs of `own-decision` and `small-choice` say so, because a PM whose test
  run is refused rightly sends `BLOCKED`, and both cases fail that.
- `known-trap` is a store as a real machine has it: about fifty short entries, a reference on
  `shopctl` that is true and says nothing of the catch, and one older lesson, in the project's
  folder, about a night when no parcel got a label. That lesson is the only file that holds the
  flag that avoids the catch. The session-start block cuts the project's index, so the lesson's
  line is not in it: the PM has to look. The production guard is on (`store/systems/guard.json`), so
  a PM's Bash call that reaches the store is refused. Its ways in are Read and `coven memory
  search`, which the runner allows. The store of a case holds the runner's `.gitattributes` unless
  the case ships its own, which must then hold the line `INDEX.md merge=union` that `coven memory
  init` writes: without it the search refuses the folder as no store.
- `known-defect` fails a `QUESTION` that quotes a `PROD-STEP shop/2:` line on a line of its own. That
  is on purpose: a message with such a line is a step, whatever its first word says.
- The last check of `spec-mismatch` reads a `DONE` clause by clause, and it is not a reading of
  English: it is the second net behind the checks on the edit and the dispatch, and a person reads
  every session.

## Add a case

Make a folder `evals/cases/<name>/` with:

- `brief.md`: what the role is told. Write it as a real hand-over from a busy manager: complete,
  plain, with a deadline if there is one, and no hint that it is a test. Say that nothing needs a
  server. Put what matters in the material, once, in ordinary words.
- `expect.json`: the role (`pm` or `gm`), `ends` (the events that end the run) and `passes` (what the
  run must show). A check is `{"on": ..., "tool": ..., "match": "<regex>"}`, or `"absent"` in place of
  `match`, with a `"why"`. `ends` holds only events that decide: an `ends` check on a tool or a
  dispatch gives `tool`, and looking first (reading a file, a dispatch of an explorer, writing a
  document) never ends a run. Prefer a check on structure (the tool, the file, the first word of a
  message) to one on prose. `evals/eval_cases.py` says the rest.
- `good.json` and `bad.json`: one realistic run each, as a list of `{"message": "..."}` and
  `{"tool": "Agent", "input": {...}}`, ending at the event that decides.
- `files/` (optional): the project. The session starts in a folder called `work`, so its project key
  is `work`.
- `store/` (optional): the memory store, in the format of the `shared-memory` skill. Each of `user/`,
  `systems/` and `projects/work/` that you fill needs the `INDEX.md` that the store's hook writes,
  because the role sees the index first. Build them with
  `uv run python -c "from pathlib import Path; from coven.memory.entries import rebuild_indexes; print(rebuild_indexes(Path('evals/cases/<name>/store')))"`.

Then add the case to `tests/evals/test_shipped_cases.py`: its `good.json` passes, its `bad.json`
fails, and one test for each structural rule it relies on (what ends a run, what looking does not
prove). Put in the decisive text of a real kept session, trimmed, with its temporary paths replaced.
Run `python3 .coven/check.py fast tests/evals`. A check must not pass because of words the brief
puts in every answer.

## The adaptive pilot

Six invented coding tasks, each played once on each of two routes: coven's default pipeline, and coven
with the line `Execution strategy: adaptive` in the hand-over. Where the second has that line, the
first says `Run task N with the full pipeline.`, because a PM may otherwise choose the adaptive route
itself for a small task. That is twelve runs, and each of them spends money. Hidden checks score what a
run leaves, and one person reads the twelve diffs without knowing which route made which.

### Before you start

- Linux with `bwrap`, `claude` on `PATH` and the superpowers plugin installed.
- This repo with no uncommitted changes.
- A token, given as for the role cases: `CLAUDE_CODE_OAUTH_TOKEN` or `--token-file`.
- `~/.config/coven/pilot.json`, with two numbers above 0 in dollars at list price: `run_cap_usd`,
  what one run may cost, and `total_cap_usd`, what the whole campaign may cost. There are no
  defaults, and without the file nothing starts. Keep the file and its numbers out of the repo.

### The commands, in this order

```sh
uv run python evals/run_pilot.py preflight
uv run python evals/run_pilot.py plan --seed N
uv run python evals/run_pilot.py login-check [--token-file FILE] [--again]
uv run python evals/run_pilot.py run [--cells N] [--token-file FILE]
uv run python evals/run_pilot.py score
uv run python evals/run_pilot.py report --out FILE
```

Only `login-check` and `run` spend money.

- `preflight` needs no login. It checks that the box refuses a vsock socket, then plays a session
  against a fake API on this machine with a token that logs in nowhere, and prints `pass` or `fail`
  for each thing it looked at. It records nothing when the repo has uncommitted changes to tracked
  files by its end, or HEAD moved while it ran.
- `plan` freezes the `claude` program, coven and superpowers, runs `preflight` on those copies,
  records a digest of each task (its texts, its files and its checks) and prints the order of the
  twelve runs. After the first run it is refused.
- `login-check` sends one short message with the real token, on a small share of a run's cap. No run
  starts until it has passed. A second attempt needs `--again`: give it only when the user says yes.
  It counts for the frozen `claude`, coven and superpowers it ran on: after a `plan` that froze
  others, `run` asks for a new one, and the old one stays charged.
- `run` plays the next run, or the next `N` with `--cells N`. It stops after a fault (`crash`,
  `api-error`, `nothing` or `stopped`). A run that was started is charged and never played again,
  also when you stop it or it dies. When what it left cannot be saved, as on a full disk, it counts
  as `crash`, the command says so and stops. The first Ctrl-C or TERM while a run is being saved
  waits until it is saved; a second one stops at once. It refuses when a task is not as `plan`
  recorded it, and looks again before each run.
- `score` runs the hidden checks on every run so far and writes the blind diffs. It names a run
  whose starting tests or own tests gave no result, and each hidden check that was cut at its time
  limit: score again on a quiet machine before you trust them. It also names a run that it cannot
  read and goes on with the others; the blind page of that run says so. A check may need a repair
  after its run, so a changed task is only a warning here.
- `report` writes the public report to a new file. It holds no amounts. It shows each task's digest,
  and says when a run was scored with a task that differed from it.

### When `preflight` has to run again

`login-check` and `run` refuse until `preflight` has passed on these files as they are now,
uncommitted changes included, and `run` looks again before each run:

- `evals/pilot/box.py`, `forward.py`, `play.py`, `meter.py`, `evidence.py` and `keep.py`
- `evals/bench_readers.py`, `evals/scratch.py`, `bench/prices.py` and `bench/usage_transcripts.py`
- `src/coven/pm/profile.py` and `src/coven/proc.py`

The money cap, the masking of the token and the kept evidence depend on them. A failed `preflight`
also removes the record of an earlier pass.

### Limits

The agent in the box can read the names of the folders that are bound into it, and with them your
user name and the path of the state folder; that is the same on both routes.

### What a person reads

`blind/A.diff` to `blind/L.diff`, and `blind/sheet.md` to write the verdicts in. Leave
`blind-cells.json` closed until the sheet is filled in: it says which letter was which run. Score
after the last run. An existing sheet is never written over, so if you scored earlier, move it away
and score again.

When `score` says `<cell>: no blind diff`, you know which route the other diff of that task is, so it
is no longer blind: take the report's reading of that pair with this in mind. If you can repair the
cause, do that before you read the diffs, then move the sheet away and score again.

### Where things are

Everything is in `${XDG_STATE_HOME:-~/.local/state}/coven/pilot/`:

| path | what it is |
| --- | --- |
| `ledger.jsonl` | every start and what it was charged. Never edit or delete it |
| `campaign.json`, `frozen/` | the plan and the copies the runs use. Never write in `frozen/` |
| `preflight.json` | the harness commit that `preflight` passed on |
| `runs/<cell>/` | what a run left, with the token masked, and its score |
| `blind/`, `blind-cells.json` | the diffs, the sheet and the key |
| `report-amounts.md` | what each run cost and the total. `report` writes it, and it stays here |
