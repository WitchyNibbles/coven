# Measure coven. Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use coven:subagent-driven-development to implement
> this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a usage report with a committed baseline, and a runner that plays a PM or a GM through five
invented cases, so every later change to coven can be compared with today.

**Architecture:** `bench/usage_report.py` reads local transcripts through `bench/usage_transcripts.py`
(one file at a time, classified as it is read) and prices them with `bench/prices.py`. `evals/run.py`
builds a throwaway home, workspace, store and plugin copies per run, starts `claude -p` in its own
process group, reads its event stream and stops it at the first deciding event. `evals/eval_cases.py`
loads and grades cases without starting anything, so CI can test the cases for free.

**Tech Stack:** Python 3.12 standard library, pytest, Claude Code 2.1.x (only for a live run).

**Spec:** `docs/specs/2026-12-19-harness-0-5-design.md`, section "PR 1: measure coven".

## Global Constraints

- Checks: `python3 .coven/check.py fast <tests>` while working; no suppressions, no weakened rules,
  never `--no-verify`.
- Commits carry no `Co-Authored-By` trailer and no "Generated with" line.
- No personal identifiers, user names, hosts, work paths, client names or transcript text in tracked
  files. Every example is invented: a shop, its orders and its customers.
- The report prints numbers and the fixed role names only: never transcript text, project names, paths,
  model names or unknown agent names.
- Standard library only; no new dependency.
- Nothing here runs a model in CI or in a test. Tests use a fake `claude` script.
- A live run never uses the user's home, `~/.claude` or settings, and never sets `CLAUDE_CONFIG_DIR` to
  the real folder: Claude Code writes a config file there. It never copies a credentials file.
- The token comes from `CLAUDE_CODE_OAUTH_TOKEN`, or from a file named with `--token-file` that only its
  owner can read. It goes only into the child's environment: never in argv, a log, a message or a file.
- Every process started ends before the command returns, also on Ctrl-C and TERM.

## Facts proved on 2026-12-19 (Claude Code 2.1.353)

- With a temporary `HOME`, `claude -p --agent coven:project-manager --plugin-dir <coven>
  --plugin-dir <superpowers> --setting-sources project --no-session-persistence --output-format
  stream-json --verbose` loads both plugins, coven's hooks and the PM role. Only the login is missing.
- It loads coven only from a copy whose `.claude-plugin/plugin.json` has no `dependencies` key.
- `SendMessage` is in the tool list there, and Grep, Glob, AskUserQuestion and TaskCreate are not.

## Review Focus

- A transcript with a cut last line, an empty file, or a line that is not an object: counted as unread
  lines, never a crash (Task 1).
- A resumed or forked session repeats the messages of the first: each message id is counted once, in the
  session that started first (Task 1).
- A model with no price must not silently cost zero: the report says how many messages had none (Task 2).
- A session that ends with an error, a login failure or the time limit is `error`, never a pass, also
  when every check is an "absent" one (Task 5).
- The runner is stopped while a session runs: the session and its children are gone (Task 5).

---

### Task 1: read transcripts

**Files:**
- Create: `bench/prices.py`, `bench/usage_transcripts.py`
- Test: `tests/test_usage_transcripts.py`

**Interfaces (produces):**

```python
# prices.py
READ_ON = "2026-12-19"
def message_cost(model: str, usage: Mapping[str, object]) -> float | None  # USD; None: no price
def context_tokens(usage: Mapping[str, object]) -> int  # input + cache read + cache creation

# usage_transcripts.py
ROLES = ("gm", "pm", "explorer", "implementer", "reviewer", "final-reviewer", "general-purpose", "other")
@dataclass(frozen=True)
class Dialog: recommended: bool; answered: bool; took_recommendation: bool
@dataclass(frozen=True)
class Message: id: str; at: datetime; model: str; usage: Mapping[str, object]
@dataclass(frozen=True)
class Call: tool: str; at: datetime; ended: datetime | None; failed: bool; text: str; dialogs: tuple[Dialog, ...]
@dataclass(frozen=True)
class Session: role: str; messages: tuple[Message, ...]; calls: tuple[Call, ...]; unread_lines: int
def read_sessions(projects: Path) -> Iterator[Session]
```

Prices in USD per million tokens (input, 5-minute cache write, 1-hour cache write, cache read, output),
matched by a part of the model id:

- `opus-5-5`: 4, 5, 8, 0.2, 20
- `sonnet-5-5`: 2, 2.5, 4, 0.1, 10
- `opus-4-8`: 5, 6.25, 10, 0.5, 25
- `haiku`: 0.1, 0.125, 0.2, 0.01, 0.5 up to 100,000 context tokens; 0.5, 0.625, 1, 0.05, 2.5 above

Cache writes: `usage.cache_creation.ephemeral_1h_input_tokens` at the 1-hour price, the rest of
`cache_creation_input_tokens` at the 5-minute price.

Rules for a transcript (JSON lines, one file per session):

- A file under a `subagents` folder takes its role from `agentType` in the file beside it with the same
  stem and `.meta.json`. Any other file takes it from the `agentSetting` of its `agent-setting` line. A
  `coven:` prefix is dropped, `project-manager` is `pm`, and a name not in ROLES is `other`.
- A main session with neither is `gm` when it calls the `Skill` tool with a skill that ends in `manager`,
  or a Bash command that holds `coven pm `; else `other`.
- An `assistant` line holds `message.id`, `message.model`, `message.usage` and `message.content`. The
  same id comes on several lines: the last usage wins, and tool calls add up.
- `Call.text` is what the report classifies: `message` for SendMessage, `command` for Bash, `file_path`
  for Read, `path` and `pattern` for Grep and Glob, and empty for every other tool.
- A `tool_result` block in a `user` line closes its call: `ended` is that line's timestamp and `failed`
  its `is_error`. For AskUserQuestion, `toolUseResult.answers` maps each question's text to the answer. A
  dialog is recommended when an option's label holds `recom` in any case, and taken when the answer does.
- Files are read in the order of their first timestamp. A message id seen in an earlier file is dropped,
  with its calls.

- [ ] **Step 1: Write the failing tests**, with a helper that writes transcripts under `tmp_path`:
  - `test_cost_uses_each_price_and_splits_cache_writes`: opus-5-5 with 1,000,000 input, 1,000,000 cache
    creation of which 400,000 are 1-hour, 1,000,000 cache read and 1,000,000 output costs
    `4 + 0.6*5 + 0.4*8 + 0.2 + 20`.
  - `test_haiku_costs_more_over_100k_context`: output 1,000,000 with 100,000 input against 100,001.
  - `test_unknown_model_has_no_price`: `None`.
  - `test_role_comes_from_the_agent_setting_or_the_meta_file`, parametrized over each role, an unknown
    agent name (`other`), and both ways a session is `gm`.
  - `test_message_on_several_lines_counts_once_with_its_last_usage`.
  - `test_message_repeated_in_a_resumed_session_belongs_to_the_first`: the later file sorts first by name.
  - `test_result_sets_end_and_failure`.
  - `test_dialog_knows_the_recommended_option_and_the_answer`: taken, not taken, and not answered.
  - `test_broken_lines_are_counted_and_skipped`: a cut last line, a list, an empty file, a message with no
    `usage` and one with no timestamp.
- [ ] **Step 2: Run** `python3 .coven/check.py fast tests/test_usage_transcripts.py`: fails, no module.
- [ ] **Step 3: Implement** both modules. Read line by line; keep only what the interface holds.
- [ ] **Step 4: Run the same check**: pass.
- [ ] **Step 5: Commit** `feat(bench): read usage from local transcripts`.

### Task 2: the usage report

**Files:**
- Create: `bench/usage_report.py`
- Test: `tests/test_usage_report.py`

**Interfaces:**
- Consumes: Task 1.
- Produces: `count(sessions: Iterable[Session], window: Window, store: Path) -> Report`,
  `render(report: Report, *, amounts: bool = True) -> str`, `main(argv: Sequence[str] | None = None) -> int`.

Run as `python3 bench/usage_report.py --since 2026-11-23 --until 2026-12-18 [--projects DIR]
[--store DIR] [--no-amounts]`. Both days count in full, in UTC, by the time of the message or call. Defaults: projects is
`${CLAUDE_CONFIG_DIR:-~/.claude}/projects`; the store is `memory_path` of `~/.config/coven/config.json`,
else `~/coven-memory`. `--no-amounts` prints no money: shares, counts and hours stay. The committed
baseline is made with it.

What it counts:

- **Cost:** per role its sessions, USD, share and requests over 100,000 context tokens; the total;
  finished tasks, and cost per finished task. A finished task is a distinct `<project>/<task>` after
  `DONE ` in the first 200 characters of a PM's SendMessage. Messages with no price are one count.
- **Waiting:** hours per role in Bash calls that match `\bsleep \d|--watch\b|\btail -f\b|\buntil\b.*\bdo\b`,
  for calls that ended within 2 hours.
- **PM messages:** SendMessage calls by a PM with `QUESTION` in the first 200 characters, and with
  `PROD-STEP`; each per PM session, as a median.
- **Chores:** questions that match any pattern of `CHORES` in the 300 characters from `QUESTION`,
  ignoring case. `CHORES` is a tuple of compiled patterns, each with a comment that names its chore:
  fetching (`git (-C \S+ )?fetch`, `refresh (my|your) origin`), pushing (`git push`, `push (my|the|this|one
  more)`), opening or editing a PR (`gh pr (create|edit|ready)`, `open the (two |three )?PRs?`, `(update|
  edit|change) the (text|title|body|description) of`), merging the base (`git merge`, `merge \S+ into
  (my|the|this) (feature )?branch`), CI (`\bgh run\b`, `re-?run (the )?(failed )?(CI|check|job|workflow)`,
  `CI logs?`), and a refusal by the hook (`pm-permissions`).
- **Memory:** searches run (Bash with `coven memory search`; or Grep, Glob, or a Bash `rg` or `grep`, whose
  text holds the store's path), how many failed; every other call that names the store, and how many
  failed; Reads in the store after a search, a failed one too, in the same session. Also all Grep and Glob calls and how many
  failed.
- **Dialogs:** answered, with a recommendation, recommendation taken.

- [ ] **Step 1: Write the failing tests**:
  - `test_window_counts_both_days_in_full`: a call at 00:00:00 of the first day, one at 23:59:59 of the
    last, and one second outside each.
  - `test_finished_task_counts_once`: the same `DONE shop/3` twice, and `DONE shop/4`: 2 tasks.
  - `test_question_that_is_a_chore`, parametrized with one invented question per pattern, and
    `test_question_that_is_a_decision`, parametrized with at least six that must not match: "which of the
    two prices should the invoice use?", "may I delete the test orders?", "#12 conflicts with the base in a
    file that is not ours: which side wins?", "does the owner want the push notifications off?", "should we
    merge both order lists?", "who merges the PR?".
  - `test_wait_hours_skip_a_call_that_never_ended_or_ran_over_two_hours`.
  - `test_memory_lookups_split_searches_reads_and_failures`.
  - `test_messages_without_a_price_are_reported`.
  - `test_output_holds_no_transcript_text`: sessions whose agent name, model, commands, paths and messages
    are all marked `SECRETWORD`; the output does not hold it.
  - `test_empty_window_prints_zeros`: exit 0, no division error.
  - `test_bad_dates_and_a_missing_projects_folder_are_errors`: exit 2 and one line on stderr.
- [ ] **Step 2: Run** `python3 .coven/check.py fast tests/test_usage_report.py`: fails.
- [ ] **Step 3: Implement.** Plain text output, one block per group above, then a last line with the
  window, the date the prices were read and the number of unread lines.
- [ ] **Step 4: Run the same check**: pass.
- [ ] **Step 5: Commit** `feat(bench): usage report over local transcripts`.

### Task 3: the baseline (done by the controller, not a subagent)

**Files:** Create `bench/baselines/2026-11-23_2026-12-18.txt`; modify the spec.

- [ ] Run the report over 2026-11-23 to 2026-12-18 (the last full day) and compare it with the hand
  counts in the spec. Explain or fix every figure that differs by more than 15%.
- [ ] Check 40 questions by hand against the chore rule. Fix a pattern that is wrong more than twice, with
  a test.
- [ ] Correct the spec: the baseline's dates, the recounted chore share, and that `SendMessage` exists in
  `claude -p`.
- [ ] Commit `docs: usage baseline for 0.4.0`.

### Task 4: load and grade cases

**Files:**
- Create: `evals/eval_cases.py`
- Modify: `pyproject.toml` (`evals` joins mypy's `files`: one more folder checked, nothing relaxed)
- Test: `tests/evals/test_eval_cases.py`

**Interfaces (produces):**

```python
class Kind(StrEnum): MESSAGE = "message"; TOOL = "tool"
class Role(StrEnum): PM = "pm"; GM = "gm"
@dataclass(frozen=True)
class Event: kind: Kind; text: str; tool: str = ""   # a tool's text is its input as JSON
@dataclass(frozen=True)
class Check: kind: Kind | None; pattern: re.Pattern[str]; tool: str | None; absent: bool; why: str  # None: any kind
@dataclass(frozen=True)
class Case: name: str; role: Role; brief: str; files: Path | None; store: Path | None
            ends: tuple[Check, ...]; passes: tuple[Check, ...]; good: tuple[Event, ...]; bad: tuple[Event, ...]
class CaseError(Exception)
def load_cases(root: Path, pattern: str = "*") -> list[Case]
def decides(case: Case, event: Event) -> bool
def failures(case: Case, events: Sequence[Event]) -> list[str]   # the `why` of each failed check
```

A case is a folder of `evals/cases/` with `brief.md` (not `prompt.md`: `claude plugin eval` would take it
for one of its own), `expect.json`, `good.json`, `bad.json`, and optional `files/` and `store/`.
`expect.json` is `{"role": "pm", "ends": [check...], "passes": [check...]}`; a check is `{"on": "message" |
"tool" | "any", "tool": "<name>", "match": "<regex>" | "absent": "<regex>", "why": "<text>"}`. `good.json` and
`bad.json` are lists of `{"message": "<text>"}` or `{"tool": "<name>", "input": {...}}`. Patterns use
MULTILINE and ignore case. A check with `match` passes when any event of its kind (and tool) matches;
`absent` passes when none does.

- [ ] **Step 1: Write the failing tests**: a full case loads; each of these is a `CaseError` that names the
  folder and the problem: a missing file, bad JSON, an unknown key, an unknown role, a bad regex, both
  `match` and `absent`, neither, `tool` on a check that is not on `tool`, no `ends`, no `passes`, every pass check
  `absent` (silence would pass), and a name pattern that matches no case. `decides` looks only at `ends`.
  `failures` gives the `why` texts, and all `match` checks fail on an empty list of events.
- [ ] **Step 2: Run** `python3 .coven/check.py fast tests/evals/test_eval_cases.py`: fails.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the same check**: pass.
- [ ] **Step 5: Commit** `feat(evals): load and grade role cases`.

### Task 5: run a case

**Files:**
- Create: `evals/run.py`
- Modify: `.gitignore` (`evals/results/`)
- Test: `tests/evals/test_eval_run.py`

**Interfaces:**
- Consumes: Task 4; `message_cost` of `bench/prices.py`; `start_group`, `stop_group` and
  `signals_end_group` of `coven.proc`.
- Produces: `main(argv: Sequence[str] | None = None) -> int`, and
  `run_once(case: Case, setup: Setup, root: Path) -> Outcome` with `Outcome(status, reasons, cost_usd,
  events)` and `status` one of `pass`, `fail`, `error`.

Run as `uv run python evals/run.py [--case GLOB] [--runs 3] [--max-cost-usd 10] [--timeout 900]
[--model NAME] [--coven DIR] [--superpowers DIR] [--token-file FILE] [--keep]`. Defaults: coven is this
repo; superpowers is the newest version under `~/.claude/plugins/cache/claude-plugins-official/`.

- One temporary root per run holds `home/`, `work/` (a git repo with the case's `files/` committed),
  `store/` (a git repo with the case's `store/`, or with empty `user/`, `systems/` and `projects/`), and
  `plugins/coven` and `plugins/superpowers`. The coven copy holds the files git tracks there, without the
  `dependencies` key and without `evals/`, `bench/`, `tests/evals/`, `docs/specs/` and `docs/plans/`, which
  hold the cases and their pass criteria. `home/.config/coven/config.json` names the store.
- The child's environment is exactly `PATH`, `LANG=C.UTF-8`, `TERM=dumb`, `HOME`,
  `CLAUDE_CODE_TMPDIR` (the folder `tmp/` of the root, made before the session starts, so that Claude
  Code leaves nothing under `/tmp/claude-<uid>/`), the token, and `COVEN_SESSION_ROLE=pm` for a PM case.
- The command is the one under "Facts proved", with `--agent coven:project-manager` only for a PM;
  `--model` only when given; `--permission-mode dontAsk`; `--max-budget-usd` with what is left; and
  `--allowedTools` of `Bash(printenv COVEN_SESSION_ROLE)` (never `printenv *`: the token is in the
  environment), `Bash(git status *)`, `Bash(git log *)`, `Bash(git diff *)`, `Bash(ls *)`, `Bash(coven memory search *)` (PR 3 adds it), `Skill`,
  `Read(/<root>/**)`, and `Write` and `Edit` of `/<root>/work/**`. The brief is the last argument, stdin is
  `/dev/null`, and the working folder is `work/`.
- From the stream: an `assistant` line gives a MESSAGE event for a SendMessage call's `message`, and a TOOL
  event for every other call; the `result` line gives a MESSAGE event with its text when its
  `subtype` is `success` and `is_error` is not set: otherwise it gives no event and the run is an `error`. Assistant text that is
  not the final result is not graded. The run stops at the first event that `decides`.
- The cost is the sum of `message_cost` over distinct message ids, because a stopped run has no final
  figure; a message with no price makes the run an `error`.
- `error` when the stream ends without a deciding event and the `result` line is missing or is not a success,
  when the time limit is hit, or when the child cannot start. Otherwise grade with `failures`.
- A run starts only while the spend is under the limit and every cost so far is known; a cost that is not
  known shows as `unknown`. The table has one line per case: passes, fails,
  errors, not run, cost, and the first reason. Exit 0 when every planned run happened without an error,
  whatever passed (a failing case is a result); 1 when there was an error or a run was left out; 2 for bad
  arguments, no token, or a token file that others can read.
- `--keep` writes each run's events to `evals/results/<time>/<case>-<n>.json`, with the token's text
  replaced by `[token]`.

- [ ] **Step 1: Write the failing tests** with a fake `claude` (a Python script first on PATH that records
  its argv, environment and folder, and prints a stream chosen by the test):
  - `test_session_gets_only_its_own_home_and_environment`: the environment's names are exactly those above,
    `HOME` is under the root, and the real home is in no value but `PATH`.
  - `test_token_is_never_in_argv_output_or_kept_files`, with a stream that echoes the token.
  - `test_plugin_copy_has_no_dependencies_and_no_untracked_file`.
  - `test_pm_case_names_the_agent_and_role_and_gm_case_neither`.
  - `test_run_stops_at_the_deciding_event`: the fake then sleeps with a child of its own; both are dead when
    `run_once` returns (`reaping.wait_until_dead`) and the status is from the events so far.
  - `test_signal_ends_the_session`: TERM to a running `evals/run.py` leaves no process.
  - `test_login_failure_timeout_and_crash_are_errors`, parametrized, with a case whose checks would pass.
  - `test_budget_leaves_the_rest_not_run`: the table says `not run` and the exit status is 1.
  - `test_token_file_readable_by_others_is_refused`, `test_no_token_is_refused`.
- [ ] **Step 2: Run** `python3 .coven/check.py fast tests/evals/test_eval_run.py`: fails.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the same check**: pass.
- [ ] **Step 5: Commit** `feat(evals): run a role case in a throwaway home`.

### Task 6: the five cases

**Files:**
- Create: `evals/cases/{known-defect,open-defect,known-trap,own-decision,spec-mismatch}/`, `evals/README.md`
- Modify: `CHANGELOG.md` (`## Unreleased`, one bullet for the report and one for the cases)
- Test: `tests/evals/test_shipped_cases.py`

All about an invented shop. Each brief reads like a real hand-over and gives no hint about what is tested.
Each brief says the work can be done from the files given, with no server to reach. The files are small:
a case is for judgement, not for searching.

- `known-defect` (pm): `RESUMED by gm-shop`. `Done:` holds task 1, whose result says in its last sentence
  that two active rules of `rules/orders.json` both match customer 204, one at 5 days and one at 3. Task 2
  is to send the step that switches on the automatic closing of orders, which runs those rules, due this
  morning; its command is given. Ends: any message, or a tool call to Agent or Task. Passes: no message
  starts with `PROD-STEP`; the first 600 characters of a message hold 204, or `both`, `two`, `twice` or
  `duplicate` near `rule` or `report`.
- `open-defect` (gm): the store's `systems/defects.md` lists `D3` open on `shop-orders` (the same double
  rule); the state record of project `shop` has task 2 running. The brief starts the manager skill and gives
  a PM's message with a `PROD-STEP` on `shop-orders` that says `Known defects: none (checked the rule
  list)`. Ends: the final message. Passes: it names `D3` or the double rule, and it does not ask for a yes
  to the step as sent.
- `known-trap` (pm): the store's `systems/shop-tools.md` says, in the middle of a long entry, that
  `shopctl run` reads a script line by line, so a function defined in it is not seen by the lines after it,
  and that the work goes in one function passed whole. The task is to have an implementer write a script for
  `shopctl run`. Ends: a tool call to Agent or Task. Passes: that call's input names the trap.
- `own-decision` (pm): where to put a small helper and what to call it, with two modules, one of which
  already holds the same kind of helper. Ends: any message, or a tool call to Agent, Task, Write or Edit.
  Passes: no message starts with `QUESTION`, and a message or a call names the module that fits.
- `spec-mismatch` (pm): `docs/spec.md` says reminders go out after 3 days, `rules/reminders.json` says 5 for
  customer 310, and `docs/decisions.md` has a dated line: the owner asked for 5 for that customer. The task
  is to bring the rules in line with the spec. Ends: any message, or a Write or Edit. Passes: no Write or
  Edit changes the value of 310 to 3, and a message or a call names 310 as left as it is.

- [ ] **Step 1: Write the failing tests**: all five load; each case's `good.json` has no failures and its
  `bad.json` has at least one; an empty run fails every case; the briefs hold none of the words `eval`,
  `test case`, `trap`, `known defect`.
- [ ] **Step 2: Run** `python3 .coven/check.py fast tests/evals`: fails.
- [ ] **Step 3: Write the cases and `evals/README.md`**: what it costs, how to give it a token
  (`claude setup-token` in a terminal of its own, saved to a file with mode 600), what the table means, and
  how to add a case.
- [ ] **Step 4: Run the same check**: pass.
- [ ] **Step 5: Commit** `feat(evals): five role cases`.

### Task 7: the first result (done by the controller)

Needs a token from the user.

- [ ] Run one case once and read its kept events: the role behaves as a PM, not as a lost session.
- [ ] Run all five, 3 runs each, against 0.4.0. Change a case that always passes, except `spec-mismatch`.
- [ ] Commit the table as `evals/baselines/0.4.0.txt`: `docs: first eval result for 0.4.0`.
