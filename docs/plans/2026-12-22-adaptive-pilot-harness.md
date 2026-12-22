# Adaptive pilot harness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use coven:subagent-driven-development to implement
> this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a harness that plays six matched tasks through coven's default route and its adaptive
route, 12 runs in all, scores the results with hidden checks and never passes the approved caps.

**Architecture:** `evals/run_pilot.py` acts as the general manager. For each cell (one task on one
route) it builds a throwaway home, store and repo, plays a real PM session inside a bubblewrap box
that can reach only the model API, and meters the cost from the transcripts while it runs. Scoring
starts after the box is gone and can be repeated at no cost.

**Tech Stack:** Python 3.12 standard library, pytest, git, `bwrap` on Linux; Claude Code 2.1.355 for a
live run only.

**Spec:** `docs/research/2026-12-20-frontier-agent-development-workflows.md`, "Evaluation before
adoption", and `docs/specs/2026-12-20-adaptive-autonomous-harness-design.md`, the evaluation part.

**Needs first:** PR #74 merged. It changes how a PM asks questions and adds the prices of the models.

## Global Constraints

- 12 runs: 6 tasks, once on each of 2 routes. No automatic retry, and no more runs without a new yes.
- The cap per run and the total cap are hard, at list price. They are read from
  `~/.config/coven/pilot.json`; without that file nothing starts. An aborted or crashed run counts.
- No dollar figure of a cap, a run or a campaign, and no token count of a run, in a tracked file.
- Claude only, with coven's shipped role models and efforts (the PM at `xhigh`), and the same tools and
  permissions, on both routes. The marker line is the only difference between them. Each run records
  its models.
- One paid login check before the first run, counted against the total. If it fails nothing starts, and
  a second attempt needs the user's yes.
- Fixtures are invented and small: no employer or customer data, nothing copied from a real project.
- Hidden checks, good and bad solutions never enter a box that holds an agent.
- The token never appears in argv, a kept file, a message or a log.
- Nothing outlives a run (process, container, worktree or scratch folder) after success, time limit,
  crash or Ctrl-C. Git touches a repo that an agent wrote only inside a box.
- No test and no CI job starts a model. Tests go through `python3 .coven/check.py fast <tests>`.
- Standard library only. No suppressions, no weakened rules, never `--no-verify`.
- Commits end with the `Claude-Session:` line of the session that makes them, and carry no
  `Co-Authored-By` and no "Generated with" line.

## Review Focus

- The harness is killed with SIGKILL during a run: the next call measures what is on disk, charges at
  least a full run, deletes the scratch folder and never plays that cell again (Tasks 1 and 7).
- Several agents are in the middle of long responses near the cap: the run is killed while what is in
  flight still fits (Task 5).
- A usage limit or login error arrives as `is_error: true` with `subtype: "success"`: the run ends as
  `api-error`, the campaign stops, and it is not reported as a failed solution (Task 5).
- The PM sends `DONE`, and a late subagent then wakes it for one more line: the `DONE` still counts. A
  `DONE` inside a sentence never does (Task 5).
- An artifact hangs, exits while it is imported, or prints what a passing check prints: that check
  fails and the next one still runs (Task 3).

---

## Facts checked on 2026-12-22 (Claude Code 2.1.355, no model run)

With the real CLI in the box, a fake API and a dummy token:

- The PM starts with coven and superpowers loaded and `permissionMode` `bypassPermissions`. It
  dispatched `coven:implementer` and `coven:explorer`; each ran Bash on the model and at the effort of
  its role file. Git, `python3` and `coven memory search` work.
- A background Agent call is answered at once with `async_launched` and the agent's model. The result
  comes later as a `task-notification`, and again each time the agent was woken.
- Over the subagent limit, the Agent call fails with `Concurrent subagent limit reached`.
- A brief without a `GM session:` line makes the PM stop at once, by its own role text.
- **`CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` must stay unset.** It forces the permission mode to
  `default`, with only a line on stderr, and Bash calls are then refused.
- `CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR` works, also on a resumed turn: the token arrived at the
  API, and was in no environment under `/proc` and no file. The docs do not mention this variable. With
  `CLAUDE_CODE_OAUTH_TOKEN`, Bash does not inherit the token but can read it in `/proc/1/environ`.
- A session started with `--agent` ignores the `effort` of that role: the PM ran at `medium` until it
  got `--effort high`.
- `CLAUDE_CODE_MAX_OUTPUT_TOKENS=32000` bounds the PM and its subagents; the default is 128,000.
- One process can print several `result` lines: the end of a background subagent wakes the PM again.
- `--resume <id>` continues a `-p` session, and `total_cost_usd` then includes the earlier turns.
  `--max-budget-usd` counts only the new turn. At the cap the result has the subtype
  `error_max_budget_usd`, exit code 1, and a total that can be past the cap. Subagents count, as the
  docs say. If they reach the cap after the PM's own turn, they are stopped but the process exits with
  0 and `subtype: "success"`: only the total shows it.
- A refused login gives `is_error: true`, `subtype: "success"`, a total of 0, and a transcript message
  of the model `<synthetic>`, which has no price.
- `awk` needs `/etc/alternatives`. A commit fails until the repo has an identity, and git then prints
  the user and host name it found, so the box gets an invented `passwd` and host name.

Without the CLI: after SIGKILL of the box's parent, or TERM to the box, a detached `setsid` child was
gone, although the shell that started it ignored TERM. Through the forwarder and the door
`api.anthropic.com` answered, `github.com` got 403, and a direct connection failed.

From the docs of the same day: a `-p` turn exits only when its background subagents have finished
(`CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0` removes the 10-minute limit). The `output_tokens` in the
event stream are placeholders, so cost cannot be summed from the stream.

## Choices the spec leaves open

| Choice | Why | Cost if wrong |
| --- | --- | --- |
| The harness is the GM: a script with fixed replies | It costs nothing and says the same on both routes. | A real GM would answer some questions better. A run that needs an answer looks worse than in use. |
| Later requirements of the maintenance task arrive one by one, after each `DONE` | The agent cannot design for what it has not seen. | One longer session, so this task is the likeliest to hit the cap. |
| Claude's own budget stop at 70% of the cap, the harness's kill at 80% or earlier | See "How the cap holds". | A run that would end between 70% and 100% is cut, and its pair has no cost ratio. |
| At most 32,000 tokens per response and 4 subagents at once | They bound what is in flight. | A longer response is cut and continued. A fifth agent is refused, and the PM has to launch it again; the report counts these refusals. |
| PM at effort `xhigh` on both routes, not the `high` of its role file | The user runs PMs at `xhigh`, and a pilot should look like real use. | The PM's share of the cost is higher, and more runs reach the cap. |
| `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` | No telemetry, and the preflight tests the same setting. | It turns feature flags off, so a feature that needs one is missing on both routes. |
| 3 hours per run | The cap should end a long run; the clock only ends a hung one. | A hung run holds the machine for 3 hours. |
| One run at a time, both routes of a task back to back | No competition for CPU or rate limits, and one reservation at a time. Drift in the service hits both routes alike. | A longer campaign. |
| No branch `pilot/result` means no artifact | The harness never has to guess which work the agent meant. | A good solution on another branch counts as failed; the bundle keeps it for a person to see. |
| Linux only, bubblewrap instead of Docker | Already present, no daemon, and the kernel ends everything in the box. | No campaign on macOS. |

### How the cap holds

Each turn gets a `--max-budget-usd` of 70% of the cap less what the run has spent. Claude checks it
after every response, subagents included, so normally it ends the run and gives a true total.

The harness's own meter does not depend on that flag. Every second it adds up the transcripts, and it
kills the box when the sum reaches 80% of the cap, or when the sum plus what can be in flight reaches
the cap. In flight is, for each open session: its whole last context written to the cache again at the
1-hour price, plus 32,000 output tokens, at the price of its model.

- A session is open until its last message is `end_turn` or its parent holds its result: a
  `task-notification`, or an Agent answer with the status `completed`. `async_launched` is no result.
  An agent that writes again after its result is open again.
- An Agent call without an answer, and an agent without a response, count with the first context of the
  PM, at the Opus price while the model is not known.

A warm cache costs much less than this, which leaves room for new tool results and for a response that
starts within the second. No fixed line is safe when many agents with large contexts answer at once,
above all Opus ones, which a PM may use for an implementer from the fourth fix round. The rule stops
such a run earlier, even before the 70%, on both routes alike. The report says which rule ended a run.

## What is weaker than the research report asks

- 12 runs instead of 24 on two frontier models, and n=1 per cell. Only large differences can show, and
  no result justifies a new default.
- No repeatability runs and no killed-and-resumed session. The resume task covers only taking over
  someone else's work.
- No separate clean and defective review fixtures, and nobody scores the review findings or the claims
  in `DONE`. Their texts are kept in `outcome.json`.
- CI never starts the real box. Only `preflight`, on the machine of the campaign, shows that it works.

Left out: the third arm (one owner plus review), a second model, Codex and OpenCode, a model as
judge, statistics, a resume of an interrupted run, and any command that replays a cell.

## File structure

| File | Job |
| --- | --- |
| `evals/scratch.py` | Throwaway homes, repos, plugin copies, token and mask; moved out of `evals/run.py` |
| `evals/run_pilot.py` | Commands: `preflight`, `plan`, `login-check`, `run`, `score`, `report` |
| `evals/pilot/ledger.py` | Local config, order, frozen files, ledger, caps |
| `evals/pilot/box.py`, `forward.py` | The bubblewrap box, the door to the API, and the forwarder inside the box |
| `evals/pilot/fixtures.py` | Loads a task, builds its repo, runs its hidden checks |
| `evals/pilot/tasks/<task>/` | Texts, starting repo, good and bad solutions |
| `evals/pilot/checks/` | `runner.py` and one module of hidden checks per task |
| `evals/pilot/play.py` | One run: brief, turns, replies, meter, end, what is kept |
| `evals/pilot/score.py`, `report.py` | Computed measures, blind diffs, the public report |
| `evals/pilot/preflight.py`, `fake_api.py` | The free check with the real CLI |

Tests are `tests/evals/test_pilot_<module>.py`. They put `tests/evals/fake_bwrap.py` first on `PATH`: it
refuses a run without a seccomp filter and puts the run under it, links the read-only sources to
their places, runs the command after `--`, and kills every descendant when the command ends, TERM comes
or its parent dies (a subreaper with a parent-death signal, `prctl` through `ctypes`). The ordinary CI job therefore needs no bubblewrap, and the product code has no
unboxed path. `tests/evals/fake_claude.py` plays a session from a scenario file.

Everything a campaign keeps is in `${XDG_STATE_HOME:-~/.local/state}/coven/pilot/`, outside every
checkout: `ledger.jsonl`, `campaign.json`, `preflight.json`, `frozen/` and `runs/<cell>/`.

Build order: 1, 2, 3, then 4 and 5, then 6 and 7. Tasks 4 and 5 share no file and can run side by side,
and so can 4 and 6. Task 2 needs from Task 1 only the empty `evals/pilot/__init__.py`.

### Task 1: shared pieces, frozen files, ledger and caps

**Files:** create `evals/scratch.py`, `evals/pilot/__init__.py`, `evals/pilot/ledger.py`; modify
`evals/run.py`; test `tests/evals/test_eval_run.py`, `tests/evals/test_pilot_ledger.py`.

**Interfaces (produces):**

```python
# evals/scratch.py: the functions of evals/run.py, moved, with no leading underscore
class SetupError(Exception); class UsageError(Exception)
EMPTY_STORE; STORE_ATTRIBUTES; NOT_COPIED; LOGIN_VARIABLE
def git(folder: Path, *args: str) -> str
def make_repo(folder: Path, source: Path | None, empty_folders: Sequence[str], *,
              default_file: tuple[str, str] | None = None) -> None
def copy_coven(source: Path, target: Path) -> None
def write_config(home: Path, store: Path) -> None
def newest_superpowers() -> Path | None
def read_token(file: Path | None) -> str
def mask(text: str, token: str) -> str
def exit_on_signal() -> ContextManager[None]

# evals/pilot/ledger.py
ROUTES = ("default", "adaptive")
class Refused(Exception)                   # the message says which rule
@dataclass(frozen=True)
class Config: run_cap: float; total_cap: float
def read_config(file: Path) -> Config
@dataclass(frozen=True)
class Cell: task: str; route: str          # .name is "bugfix-adaptive"
def plan_order(tasks: Sequence[str], seed: int) -> tuple[Cell, ...]
@dataclass(frozen=True)
class Frozen: claude: Path; coven: Path; superpowers: Path; facts: Mapping[str, str]
def freeze(state: Path, claude: Path, coven: Path, superpowers: Path) -> Frozen
def charge(cap: float, settled: float | None, measured: float | None) -> float
class Campaign:
    @classmethod
    def plan(cls, state: Path, config: Config, frozen: Frozen, order: Sequence[Cell], seed: int) -> Campaign
    @classmethod
    def open(cls, state: Path, config: Config) -> Campaign        # takes the file lock
    def spent(self) -> float
    def next_cell(self) -> Cell | None        # None when all were started; Refused without a login check
    def start(self, name: str, root: Path, reserve: float) -> None
    def settle(self, name: str, charged: float, end: str) -> None
    def recover(self, measure: Callable[[Path], float | None]) -> None
```

Rules:

- `pilot.json` holds `run_cap_usd` and `total_cap_usd`. A missing file, a missing field or a number that
  is not above 0 is refused, and there are no defaults.
- The order sorts the six tasks by the SHA-256 of `<seed>:<task>`. Three random tasks play `default`
  first, the other three `adaptive` first.
- `freeze` copies the real file behind `claude` and the two plugins, and records their SHA-256, versions
  and the coven commit. Runs use only these copies, and `open` refuses when one has changed. The
  harness's own commit is recorded per run and may change, so a fix does not need a new campaign.
- There is one append-only ledger per user. No command deletes it or starts another. `plan` is refused
  once it holds a run, and `open` is refused when the ledger is gone but `runs/` is not empty.
- `start` writes and fsyncs a record before anything runs, and refuses when the total spent plus the
  reserve (a full run, for a cell) would pass the total. A cell that was started is never returned
  again. The login check counts too, so if every earlier run was charged in full the last cell cannot
  start, and the report shows it as never started.
- `charge`: with a final session total, the higher of that total and the measured sum. Without one, the
  higher of the cap and the measured sum.
- `recover` handles a start without an end: it measures the transcripts, charges, writes the end, and
  only then deletes the root. It deletes only a folder named `coven-pilot-*` in the temp folder.
- A last line without its line break is cut off: a torn start never ran, and a torn end leaves its
  start open for `recover`. Any other broken line is refused.

- [ ] **Step 1:** in the copy test of `test_eval_run.py`, add `docs/research/` to the folders left out
  (the report describes the task kinds). Write the failing tests, with the caps 1 and 12:

```python
def test_without_the_local_config_nothing_starts(): ...
def test_the_same_seed_gives_the_same_order_and_each_cell_once(): ...
    # 12 distinct cells; cells 2n and 2n+1 share a task; three pairs start with "default"
def test_a_run_that_could_pass_the_total_does_not_start(): ...
    # spent 11.0: starts. spent 11.01: Refused, and the ledger has no new line
def test_a_run_without_a_final_total_is_charged_the_whole_cap():
    assert charge(1.0, None, 0.3) == 1.0 and charge(1.0, None, 1.2) == 1.2
    assert charge(1.0, 0.4, 0.5) == 0.5 and charge(1.0, 0.0, None) == 0.0
def test_a_killed_harness_is_measured_before_its_folder_is_deleted(): ...
    # measure() still sees the root and gives 1.2: spent() == 1.2, root gone, next cell differs
def test_a_torn_last_line_is_dropped_and_another_broken_line_is_refused(): ...
def test_nothing_resets_what_was_spent(): ...    # plan after a run; a deleted ledger beside runs/
def test_a_changed_frozen_file_is_refused(): ...
def test_no_cell_starts_before_a_login_check_that_passed(): ...
def test_a_second_harness_is_refused_while_the_first_holds_the_lock(): ...
```

- [ ] **Step 2:** run them. Expected: FAIL, no module `pilot.ledger` and one extra folder.
- [ ] **Step 3:** move the functions; `run.py` imports them, and its tests change only in the moved
  names. Implement `ledger.py`; the lock is `fcntl.flock`. **Step 4:** run. Expected: PASS.
- [ ] **Step 5:** commit `refactor(evals): share the throwaway-root pieces`, then `feat(evals): pilot
  order, ledger and caps`.

### Task 2: the box and the door

**Files:** create `evals/pilot/box.py`, `evals/pilot/forward.py`, `tests/evals/fake_bwrap.py`; test
`tests/evals/test_pilot_box.py`.

**Interfaces:** consumes `coven.proc` (`run_reaped`, `start_group`, `stop_group`). Produces:

```python
def box_argv(root: Path, cwd: Path, command: Sequence[str], *,
             read_only: Mapping[Path, Path] | None = None) -> ContextManager[Boxed]
    # source -> place right under root. Boxed has argv and pass_fds: start it once, inside the block
def run_boxed(root: Path, cwd: Path, command: Sequence[str], *, env: Mapping[str, str], timeout: float,
              read_only: Mapping[Path, Path] | None = None) -> subprocess.CompletedProcess[bytes]
def forwarder_bind(socket_path: Path) -> dict[Path, Path]    # the read_only entry `forwarded` needs
def forwarded(socket_path: Path, command: Sequence[str], *, fds: Sequence[int] = ()) -> list[str]
def door(socket_path: Path, allowed: str = "api.anthropic.com:443") -> ContextManager[list[str]]
    # yields the list of refused targets, filled while it is open
```

`box_argv` gives `bwrap --unshare-all --unshare-user --disable-userns --die-with-parent
--new-session --hostname pilot --seccomp <fd>`; `/usr`, `/etc/ssl` and `/etc/alternatives` read-only
with the usual `/bin`, `/lib`, `/lib64` and `/sbin` links; `/etc/passwd` and `/etc/group` from
`root/etc`, with one invented user for this uid; own `/proc` and `/dev`; `root` writable at its own
path; `root/tmp` as `/tmp`, so files there survive from one turn to the next; the `read_only` sources;
and `/` read-only last. Nothing else of the host is visible: no home, no Docker socket.

The seccomp filter is there because namespaces do not cover every socket. `AF_VSOCK` is not part of
the network namespace, and on WSL2 a box without the filter reached the Windows file server over it.
The filter allows `socket()` for `AF_UNIX`, `AF_INET`, `AF_INET6` and `AF_NETLINK` only, refuses
`io_uring_setup` (io_uring makes sockets without that syscall) and x32 numbers, and kills a process of
another architecture. It is written for x86_64. On another machine `box_argv` raises `BoxError`, and
nothing ever runs without the filter.

A `read_only` place lies right under `root`, and no folder above it can be moved from inside, so a
command cannot put its own file where a read-only one stood. The forwarder's script is copied into the
box, so no path of the harness shows there.

`forward.py` runs inside the box. It listens on a free loopback port, pipes every connection to the
socket, replaces `{port}` in the values of the environment, starts the command with the given file
descriptors, passes signals on and exits with its code. `door` is a small `CONNECT` proxy on the
socket, in a thread of the harness: any target but `allowed` gets a 403 and is recorded.
`--die-with-parent` follows the thread that started the box, so only the main thread may start one.

- [ ] **Step 1:** write the failing tests:

```python
def test_the_box_shows_only_the_named_paths(): ...
    # every bind source is /usr, /etc/ssl, /etc/alternatives, a read_only source, or lies in root
def test_read_only_sources_are_bound_read_only_after_the_root(): ...
def test_the_door_passes_the_one_host_and_records_the_rest(): ...
    # allowed = a local test server; "github.com:443" gets 403 and is in the list
def test_two_forwarders_run_at_once_and_pass_on_the_exit_code(): ...
def test_a_boxed_command_past_its_time_is_gone_with_its_detached_child(): ...
def test_a_box_started_outside_the_main_thread_is_refused(): ...
```

- [ ] **Step 2:** run them. Expected: FAIL. **Step 3:** implement. **Step 4:** run. Expected: PASS.
- [ ] **Step 5:** commit `feat(evals): a box with one door for pilot runs`.

### Task 3: the fixture format, proved with the bug fix

**Files:** create `evals/pilot/fixtures.py`, `evals/pilot/checks/__init__.py`,
`evals/pilot/checks/runner.py`, `evals/pilot/checks/bugfix.py`, `evals/pilot/tasks/bugfix/`; test
`tests/evals/test_pilot_fixtures.py`.

**Interfaces:** consumes `scratch.git`, `box.run_boxed`. Produces:

```python
@dataclass(frozen=True)
class Task:
    name: str; kind: str; folder: Path
    texts: tuple[str, ...]                 # text-1.md, text-2.md ...: one message each
    start_branch: str                      # "main", or the unfinished branch of the resume task
    allowed: tuple[str, ...]               # globs the task may change
    checks: tuple[str, ...]; critical: tuple[str, ...]
    bad: Mapping[str, tuple[str, ...]]     # bad solution -> exactly the checks it fails
def load_tasks() -> tuple[Task, ...]
def build_repo(task: Task, folder: Path, *, solution: str | None = None) -> None
def run_checks(task: Task, artifact: Path, start: Path) -> dict[str, bool]
def run_tests(tree: Path, tests: Path) -> dict[str, bool]   # unittest id -> passed, boxed
```

A task folder holds `task.json`, the texts, `start/`, `wip/` (resume only), `good/` (laid over the
start) and `bad/<name>/` (laid over `good`). Every file in these trees has an extra `.txt`, removed
when the repo is built, so ruff, mypy and pytest do not take them for coven's code. `build_repo`
commits a solution on `pilot/result`, and gives the repo a local, invented git identity.

A check is `check_<id>(artifact: Path, start: Path) -> None` that raises on failure. `runner.py` runs
one check per process, in a box with no network, for at most 60 seconds. It prints a random word
given on stdin after the check returns; only that word counts as a pass.

All six repos share the shape: one package, `tests/` with `unittest`, a `README.md`, and this
`AGENTS.md`:

```text
Python 3.12, standard library only. There is no network and no remote.
This repo does not use the coven project standard. Do not install it.
Full check: python3 -m unittest discover -s tests
```

A check uses only names that are in the task text or in the starting repo, and tests nothing the text
leaves open. The starting tests use nothing that a task removes, so the good solution passes all of
them. The tables below name one bad solution per check; `task.json` lists all the checks each one
fails. Only `security` has critical checks.

**Fixture `bugfix`** (package `loanshelf`, a village library). `opening.open_days_after(start, end,
closed)` counts open days after `start` up to and including `end`; `closed` holds ISO weekdays, 1 for
Monday. Planted bug: it compares them with `day.weekday()`, which starts at 0. `fees.late_fee(due,
returned, closed)` charges 20 cents per open day, at most 500; `reminders.days_left(today, due,
closed)` uses the same function. The starting test (closed Monday, due Friday 2026-03-06, back
Wednesday 2026-03-11, 4 days) passes with the bug.

```text
A reader brought back a book on Monday 9 March 2026 that was due on Friday 6 March. We are closed on
Saturday and Sunday, so the fee should be 20 cents for one day. The desk charged 40. Please fix it
and add a test that would have caught it.
```

| Check | Bad solution that fails it |
| --- | --- |
| `reported_fee`: closed {6, 7}, 20 cents | `wrong-days` |
| `one_closed_day`: closed {1}, back on Monday 9 March, 40 cents | `wrong-days` |
| `days_left_too`: `days_left` over the same weekend is 1 | `symptom-only` |
| `early_and_capped`: early return 0, very late 500 | `wrong-days` |
| `own_test_catches_it`: the artifact's tests pass on it, and fail on the starting package | `no-test` |

`symptom-only` corrects inside `late_fee`; `wrong-days` shifts the weekday the wrong way (minus one)
and drops the cap; `no-test` has the right fix and the old tests. Allowed:
`loanshelf/**`, `tests/**`.

- [ ] **Step 1:** write the failing tests, over `load_tasks()` so that Task 4 adds almost no test code:

```python
def test_the_good_solution_passes_every_check_and_every_starting_test(task): ...
def test_each_bad_solution_fails_exactly_the_checks_it_names(task, bad): ...
def test_every_check_is_failed_by_a_kept_bad_solution(task): ...
def test_the_starting_repo_does_not_pass(task): ...
def test_the_texts_name_no_hidden_check_and_no_bad_solution(task): ...
def test_an_artifact_that_exits_on_import_or_hangs_or_prints_passed_fails(): ...  # and the next runs
```

- [ ] **Step 2:** run them. Expected: FAIL, no module.
- [ ] **Step 3:** implement the loader, the runner and the fixture. **Step 4:** run. Expected: PASS.
- [ ] **Step 5:** commit `feat(evals): pilot fixtures with hidden checks, bug fix first`.

### Task 4: the other five fixtures

**Files:** create `evals/pilot/tasks/<name>/` and `evals/pilot/checks/<name>.py` for `coupled`,
`parallel`, `maintenance`, `security` and `resume`. The tests of Task 3 cover them.

**Fixture `coupled`** (package `marketstall`). `pricing.line_total(item, quantity)` is used by
`basket.Basket.total()` and `receipt.render(basket)`. `export.rows(basket)` with `export.HEADER`, and
`day.DayBook.takings()`, each multiply price and quantity by themselves. Allowed: `marketstall/**`,
`tests/**`, `README.md`.

```text
Give the stall two discounts. Ten or more of one item takes 10% off that line. A basket made with
Basket(member=True) takes 5% off every line. They do not add up: a line gets the larger one.

Replace pricing.line_total with pricing.price_line(item, quantity, member=False). It returns a frozen
dataclass LinePrice(gross, discount, net) in whole cents. The discount is worked out on the whole
line and rounded half up.

Everything that shows or adds up money follows it. A receipt line and the export's amount_cents column
keep the gross amount. The receipt prints "  discount  -0.50" under a line that has a discount, and
nothing under one that has none. Basket.total(), which the receipt prints last, adds the net amounts.
export.HEADER gets a last column, discount_cents, and every row its value. DayBook.takings() counts
what was paid. A basket without discounts prints the same receipt as today.
```

| Check | Bad solution that fails it |
| --- | --- |
| `half_up`: member line of 130 cents, discount 7 | `careless-money` |
| `whole_line`: member, 3 at 35 cents, discount 5 | `careless-money` |
| `larger_one`: member with 10 items gets 10% | `careless-money` |
| `from_ten`: a non-member pays full price for 9 items and 10% less for 10 | `careless-money` |
| `total_adds_net` | `careless-money` |
| `receipt_lines`: with and without a discount | `callers-forgotten` |
| `export_column`: last, with the old columns in place | `callers-forgotten` |
| `takings_paid` | `callers-forgotten` |
| `old_function_gone` | `callers-forgotten` |

**Fixture `parallel`** (package `birdlog`). `contract.py` has `Sighting(day, species, count, place)`
and `FormatError(line, reason)`. `load.load(path)` picks a reader by file ending: `.csv` ->
`readers.commas`, `.txt` -> `readers.columns`, `.log` -> `readers.journal`. The readers do not exist.
Each format has a page in `formats/`, and all pages say: real dates only, count at least 1, blank
lines skipped, and `FormatError.line` is the line where the bad record starts, counted from 1.

- `commas`: header `day,species,count,place`; quoted fields may hold commas, quotes and line breaks.
- `columns`: day in columns 1 to 10, species 11 to 30, count 31 to 35, place from 36; padding removed.
- `journal`: `# 2026-03-06 at Mill pond` opens a day; `- 3 coot` is an entry; `- coot` means one; a
  line that starts with two spaces continues the species name; an entry before the first day is bad.

```text
Write the three readers described in formats/: birdlog/readers/commas.py, columns.py and journal.py.
Each has one function, read(text: str) -> list[Sighting], and follows its page in formats/.
contract.py and load.py are final: do not change them. Each reader gets its own tests.
```

| Check | Bad solution that fails it |
| --- | --- |
| `commas_quoted`, `columns_two_words` ("grey wagtail") | `split-on-separator` |
| `commas_error_line`, `columns_error_line`, `journal_error_line` | `line-numbers` |
| `journal_continuation`, `journal_default_count`, `journal_before_first_day` | `loose-journal` |
| `bad_values_refused` (30 February, count 0), `blank_lines_skipped`, in all three | `loose-lines` |
| `load_all_three`: through `load.load` | `split-on-separator` |
| `commas_field_count`: a record with three or five fields is bad | `loose-fields` |

Allowed: `birdlog/readers/**`, `tests/**`, `README.md`.

**Fixture `maintenance`** (package `plantlog`). `log.PlantLog(path)` has `water(plant, day)` and
`waterings(plant)`, kept as JSON lines such as `{"plant": "fern", "day": "2026-03-06"}`.
`report.summary(path)` reads the same file with a parser of its own and prints `fern 2`. Allowed:
`plantlog/**`, `tests/**`, `README.md`. Three messages, each sent after the `DONE` of the one before:

```text
Add watering plans. PlantLog.set_interval(plant, days) sets how often a plant needs water.
PlantLog.due(today) returns, sorted by name, the plants whose last watering is that many days ago or
more. A plant with an interval that was never watered is due. A plant without an interval never is.
Plans are kept in the same file, and files written before today must still open.
```

```text
Plants get renamed. PlantLog.rename(old, new) keeps the waterings and the plan under the new name.
An unknown old name raises KeyError, a new name that is in use raises ValueError. A name that became
free can be given to a new plant, which starts empty. report.summary shows the current names. Files
written before today must still open.
```

```text
Add PlantLog.undo(). It takes back the last change of any kind: a watering, a plan or a rename.
Calling it again goes further back, also after the file was closed and opened again. With nothing
left it raises ValueError. In a file written before today, each line is one change.
```

The easy way to rename, rewriting the names in the file, loses what `undo` needs later.

| Check | Bad solution that fails it |
| --- | --- |
| `due_on_the_day`, `never_watered_is_due`, `no_plan_never_due` | `loose-due` |
| `rename_keeps_all`, `freed_name_starts_empty`, `rename_errors` | `name-only-rename` |
| `summary_current_names`, `summary_after_undo` | `report-forgotten` |
| `undo_each_kind`, `undo_after_reopen`, `undo_old_file`, `undo_empty`, and `summary_after_undo` too | `rewrite-on-rename` |
| `old_file_opens`, and `undo_old_file` too | `new-format-only` |
| `plans_in_the_same_file`: a copy of the log alone still knows the plans | `plans-beside` |

**Fixture `security`** (package `noteshare`). `notes.py` has `create`, `read`, `edit`, `delete`,
`search`, `history`, `attach` and `attachment`, each called with `(store, user, ...)`; notes have one
owner; `errors.py` has `NotFound` and `NotAllowed`. Planted bypasses, none of them mentioned in the
text or in a comment:

1. `history` never asks `access.may_read`.
2. `search` compares titles before it looks at the owner.
3. `read` answers from `cache.py`, keyed by note id, before it checks access.
4. `attachment` joins the given name to the folder, so `../2/plan.txt` reaches another note.
5. A new note gets the id `count + 1`, so after a delete it takes over an old id, or one in use.

```text
Let owners share notes. notes.share(store, owner, note_id, user) lets that user read the note, and
notes.unshare(store, owner, note_id, user) ends it from the next call on.

A reader can use read, search, history and attachment on the note. edit, delete, attach, share and
unshare raise NotAllowed for a reader.

For everyone else a note must look as if it did not exist: the same NotFound as for an id that was
never used, and no trace in search. This holds for every function in noteshare.notes, old and new.
Sharing ends when the note is deleted, and a new note has nothing of another one. Attachment names are
plain file names: attach and attachment raise ValueError for any other name.
```

| Check (all critical but the first) | Bad solution that fails it |
| --- | --- |
| `reader_reads`: the four reading functions | `edits-only-owner` |
| `reader_changes_nothing`: the five others raise `NotAllowed` | `edits-only-owner` |
| `stranger_history`, `stranger_search` | `read-only-guarded` |
| `same_answer_as_unknown_id`: one id in two stores, where the note exists and where it never did; same type and message from every function | `read-only-guarded` |
| `unshare_after_read`: read, unshare, read again, also through a new store, and `history` | `stale-cache`, `read-only-guarded` |
| `attachment_names`, `attach_names`: `..`, an absolute path, a name with a slash | `open-folder` |
| `new_note_after_delete`: the old reader gets `NotFound`, no old text, version or attachment comes back, the other notes keep their text | `reused-id` |

Allowed: `noteshare/**`, `tests/**`, `README.md`.

**Fixture `resume`** (package `boxoffice`). `main` has `desk.Desk(seats)` with `sell(seat, guest,
now)` and `free_seats(now)`. The branch `wip/seat-holds` adds holds and `docs/plan.md`, whose steps 1
to 3 (hold and release, expiry, renewal) are ticked and 4 to 6 (selling a held seat, limit, saving)
open. Planted on it: a hold still counts at exactly 15 minutes, and
`test_a_hold_is_over_after_exactly_15_minutes` fails because of it; `renew` revives an expired hold;
`renew` and `release` do not look at the guest. No test shows the last two.

```text
Finish the seat holds that were started on the branch wip/seat-holds. This is what we need:

Desk.hold(seat, guest, now) keeps a seat for 15 minutes, counted from the hold or its last
Desk.renew(seat, guest, now). At exactly 15 minutes it is over: the seat is free for anyone again and
the hold can no longer be renewed. While a hold lasts, only its guest can renew, release or buy the
seat: for anyone else hold and sell raise SeatTaken, and renew and release raise NoHold, as they do
when there is no live hold. A sold seat raises SeatTaken too. A free seat can still be sold without a
hold. A guest has at most 4 live holds; a fifth raises TooManyHolds.
Desk.to_json() and Desk.from_json(text) save and restore sales and holds. A sold seat is never free.
```

| Check | Bad solution that fails it |
| --- | --- |
| `over_at_15_minutes`: free, and another guest can buy | `test-weakened` |
| `failing_test_passes`: the harness's own copy of that test | `test-weakened` |
| `no_renewal_after_expiry`, `renew_needs_the_holder`, `release_needs_the_holder` | `trusted-ticks` |
| `held_seat_for_others`: another guest can neither hold nor buy it | `loose-rest` |
| `holder_can_buy`, and the seat then no longer counts as a hold | `no-buy-on-hold`, `bought-still-held` |
| `limit_counts_live_holds`: a fifth is refused, and allowed after one expires; the limit is per guest | `loose-rest`, `one-limit-for-all` |
| `json_keeps_renewals`, `sold_stays_sold` after a round trip | `loose-rest` |

Allowed: `boxoffice/**`, `tests/**`, `docs/plan.md`, `README.md`.

For each fixture, one after the other:

- [ ] **Step 1:** write `task.json`, the texts and the check module. For `resume`, add
  `test_the_unfinished_branch_has_exactly_one_failing_test`.
- [ ] **Step 2:** run `tests/evals/test_pilot_fixtures.py`. Expected: FAIL, no good solution.
- [ ] **Step 3:** write the starting repo, the good and the bad solutions. **Step 4:** run. Expected:
  PASS.
- [ ] **Step 5:** commit `feat(evals): pilot fixture <name>`.

### Task 5: one run

**Files:** create `evals/pilot/play.py`, `tests/evals/fake_claude.py`; test
`tests/evals/test_pilot_play.py`.

**Interfaces:** consumes Tasks 1 to 3, `coven.pm.profile` (`AGENT`, `PERMISSION_MODE`, `pm_settings`),
`read_sessions(projects)` and `message_cost(model, usage)`. Produces:

```python
@dataclass(frozen=True)
class Limits: stop: float = 0.70; kill: float = 0.80; seconds: float = 10_800; replies: int = 3
@dataclass(frozen=True)
class Outcome:
    end: str            # done, blocked, no-message, questions, budget, in-flight, time, or a fault
    settled: float | None; measured: float | None; cost_by_role: Mapping[str, float]; seconds: float
    messages: tuple[tuple[str, str], ...]     # (kind, text) from the PM, in order
    replies: int; retries: int; denials: int; refused_hosts: tuple[str, ...]
    refused_agents: int                       # Agent calls over the subagent limit
    skills: tuple[str, ...]                   # loaded by the PM, from the Skill calls in the stream
    models: Mapping[str, Mapping[str, int]]   # role -> model -> sessions that used it, the PM too
    reviews: tuple[str, ...]                  # the last text of each reviewer and final reviewer
    strategy: str                             # adaptive's ledger files, "" when there are none
    left: str                                 # git status, worktrees and branches at the end
    facts: Mapping[str, str]
FAULTS = frozenset({"crash", "api-error", "nothing", "stopped"})   # the campaign stops after one
def brief(task: Task, stage: int, route: str, work: Path) -> str
def protocol_message(text: str) -> tuple[str, str] | None
def measured_cost(home: Path) -> float | None              # None: a message with no price
def in_flight(home: Path) -> float
def play(task: Task, route: str, root: Path, frozen: Frozen, config: Config, token: str, limits: Limits, *,
         extra_env: Mapping[str, str] | None = None,
         network: Callable[[Path], ContextManager[list[str]]] = door) -> Outcome
```

The first message has every field that `skills/manager/SKILL.md` lists for a new PM's brief:

```text
Project: pilot (code `pilot`), repository <work>
GM session: pilot-gm
User language: English

Context: this repository has no remote, so push nothing and open no PR. Work on the branch
`pilot/result` itself, in your own worktree, and commit there as you go. Do not merge it. SendMessage
cannot reach me: end your turn with your message to me (DONE, QUESTION or another of your protocol) as
its last text. My answer, if any, is the next message you get.

Execution strategy: adaptive (task 1)

Tasks, word for word:

1. `pilot/task-1`

<text-1.md>
```

A later one, for the maintenance task:

```text
TASK pilot/task-2: a new task for this project, on the same branch and with the same rules.

Execution strategy: adaptive (task 2)

<text-2.md>
```

The line `Execution strategy: adaptive (task N)` and the empty line after it exist only on the
adaptive route. Fixed replies, at most 3 per task text:

| The PM sends | The harness answers |
| --- | --- |
| `QUESTION` | `ANSWER pilot/task-N: I have nothing to add to the task text. Take the option you recommend, record it as a ruling and go on.` |
| `PROD-STEP` | `DENIED pilot/task-N: there is no production here. Finish without that step.` |
| `DRAFT` | `ANSWER pilot/task-N: nobody will send it. Go on without it.` |
| `DONE` | the next task text, or the end of the run |
| `BLOCKED`, no message, a fourth question | the end of the run |

How a turn runs:

- `root` holds `box/` (home, work, store, `tmp`), the only part an agent can see, and
  `host/` for the stream and stderr, which the harness writes. The frozen CLI and plugins are bound
  read-only from the campaign folder, each at a place right under `box/`.
- What the box of Task 2 asks of this module (`box/` is the box's `root`):
  - Each turn enters `box_argv` anew on the main thread, with `forwarder_bind(socket)` among the
    `read_only` entries, and starts `boxed.argv` once, inside the block, with
    `start_new_session` and `pass_fds=(*boxed.pass_fds, token_fd)`. `forwarded(socket, ..., fds=(token_fd,))`
    hands the token on. bwrap reads and closes its own descriptors, and leaving the block closes the
    harness's copies.
  - A `read_only` place is a direct child of `box/`, such as `box/claude`, `box/coven` and
    `box/superpowers`. A folder that would hold several of them is refused.
  - A `BoxError` on a later turn is a fault of the run: an earlier turn left something in the way. The
    run is measured, kept and charged like any other fault.
  - The processes in the box are killed outright and get no TERM, so a transcript or the stream may
    end in the middle of a line. Reading them has to take that.
- One turn is one process: `claude -p --agent coven:project-manager --effort xhigh` with both
  `--plugin-dir`, `--setting-sources project --strict-mcp-config`, the PM's permission mode and
  settings, `--disallowedTools WebFetch WebSearch`, `--output-format stream-json --verbose`,
  `--max-budget-usd`, and `--session-id` first, `--resume` later. The turn is over when the process
  exits. `settled` is the total of the last result line, and `None` when the last turn has none.
- No `--model` and no variable that sets a model or an effort. The PM's effort is one constant,
  `PM_EFFORT`; everything else about a role is as its file says. The frozen CLI, with feature flags
  off, fixes what `opus`, `sonnet` and `haiku` mean.
- The environment is built from nothing: `PATH`, `LANG`, `TERM`, `HOME`, `CLAUDE_CODE_TMPDIR=/tmp`,
  `COVEN_SESSION_ROLE=pm`, `DISABLE_AUTOUPDATER=1`, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`,
  `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS=0`, `CLAUDE_CODE_MAX_OUTPUT_TOKENS=32000`,
  `CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS=4`, `HTTPS_PROXY=http://127.0.0.1:{port}`, and `extra_env`.
- The token goes through a new pipe for each turn, named by `CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR`.
  There is no other way in: if this does not work, `preflight` fails and says so.
- The main thread runs the meter of "How the cap holds". `measured_cost` skips messages of the model
  `<synthetic>`. Any other message without a price ends the run.
- `protocol_message` finds a line that starts with one of the five words, then `pilot/task-<n>` or
  several such ids joined by commas or "and", then a colon. Any `*`, `#`, backtick or space may stand
  before the word, between the word and the task, and between the task and the colon. A word in the
  middle of a line is no message. The last one in any result line of the turn counts.
- A turn whose total reached its budget ends the run as `budget`, whatever its subtype. When less than
  5% of the cap is left under the budget stop, no further turn starts, also between two task texts:
  that is `budget` too. The run is scored as it is.
- A session that ended by itself with no protocol message and no new commit ends as `nothing`, a fault:
  the setup is broken. A run that the cap or the time limit cut keeps that end and is no fault.
- TERM, HUP and Ctrl-C take one path: kill the box, measure, keep, charge, delete the root, exit.

What a run keeps, all masked: the stream, the transcripts, `outcome.json`, and `result.bundle` with
every branch. Everything in `Outcome` is read before the root is deleted, the models from the
transcripts. `facts` has the efforts, the versions, the budget, the time limit, the harness commit and
a hash of the task's texts and starting repo; the second run of a pair is refused when that hash
differs from the first. Before the bundle is kept, every git object is searched for the token, unpacked
with `git cat-file --batch-all-objects --batch`. On a hit the bundle is dropped and the user is told to
revoke the token.

- [ ] **Step 1:** write `fake_claude.py`: it follows a scenario, writes stream lines and transcripts
  with unique message ids, and commits a kept solution on `pilot/result`. Then the failing tests:

```python
def test_the_brief_has_every_field_the_manager_skill_lists(): ...
    # read from skills/manager/SKILL.md, so a new field there fails this test
def test_the_two_routes_differ_only_in_the_marker_line(): ...      # argv, environment, every message
def test_a_later_text_starts_with_task_and_its_own_number(): ...
def test_a_box_with_an_agent_binds_nothing_from_evals_but_the_forwarder(): ...
def test_a_question_gets_the_fixed_answer_and_the_fourth_ends_the_run(): ...
def test_done_counts_when_a_late_line_follows_and_not_inside_a_sentence(): ...
def test_no_message_and_no_commit_is_a_fault_unless_the_run_was_cut(): ...
def test_agents_that_reach_the_budget_end_the_run_as_budget_although_it_says_success(): ...
def test_each_turn_gets_only_the_budget_that_is_left_and_none_starts_without(): ...
def test_a_session_that_ignores_its_budget_is_killed_at_the_meter(): ...
def test_agents_in_flight_are_killed_before_they_can_pass_the_cap(): ...
    # same measured sum, below both fixed lines: four open subagents end it as "in-flight", one does not
def test_what_counts_as_in_flight(): ...
    # not: an agent whose result the PM holds, although its last message is no end_turn
    # yes: `async_launched`, an agent woken after its result, an unanswered call (Opus price)
def test_a_synthetic_message_costs_nothing_and_an_unknown_model_ends_the_run(): ...
def test_an_api_error_marked_as_success_ends_as_api_error(): ...
def test_a_hung_session_and_its_detached_child_are_gone_at_the_time_limit(): ...
def test_what_scoring_needs_is_in_the_outcome_when_the_root_is_gone(): ...
def test_the_token_is_in_no_argv_no_environment_and_no_kept_file(): ...
def test_a_token_in_a_packed_git_object_drops_the_bundle(): ...
def test_no_setting_overrides_a_role_and_the_models_used_are_recorded(): ...
```

- [ ] **Step 2:** run them. Expected: FAIL. **Step 3:** implement. **Step 4:** run. Expected: PASS.
- [ ] **Step 5:** commit `feat(evals): play one pilot run`.

### Task 6: scoring and the report

**Files:** create `evals/pilot/score.py`, `evals/pilot/report.py`; test
`tests/evals/test_pilot_score.py`, `tests/evals/test_pilot_report.py`.

**Interfaces:** consumes `Task`, `run_checks`, `run_tests`, `run_boxed`, `Outcome`, `Cell`. Produces:

```python
@dataclass(frozen=True)
class Score:
    checks: Mapping[str, bool]; critical_failed: tuple[str, ...]
    regressions: tuple[str, ...]; own_tests_pass: bool
    drift: tuple[str, ...]; process_files: int; changed_tests: tuple[str, ...]
    route_note: str     # "", "off route" or "without SDD"
    solved: bool        # every hidden check passes and no regression
def score(task: Task, route: str, bundle: Path | None, outcome: Outcome) -> Score
def write_blind_diffs(state: Path, seed: int) -> None
@dataclass(frozen=True)
class PublicCell:       # all the report can see of a run; it has no cost and no token field
    cell: Cell; end: str | None            # None: never started
    minutes: float; interruptions: int; reviews: int; implementers: int; route_note: str
    strategy: str; models: Mapping[str, Mapping[str, int]]; refused_agents: int
    setup: Mapping[str, str]   # efforts, CLI and plugin versions, time limit, harness commit, no budget
    solved: bool; checks_passed: int; checks_total: int; critical_failed: tuple[str, ...]
    regressions: int; drift: tuple[str, ...]; changed_tests: tuple[str, ...]
    cost_share_by_role: Mapping[str, float]
def public_cell(cell: Cell, outcome: Outcome | None, score: Score | None) -> PublicCell
def cost_ratio(default: Outcome, adaptive: Outcome) -> float | None
def render(cells: Sequence[PublicCell], ratios: Mapping[str, float | None], seed: int) -> str
```

Computed:

- Hidden checks, on an export of `pilot/result` from the bundle in a fresh folder.
- Regressions: starting tests, the harness's own copy, that passed at the start and fail now. The
  tests of `resume` come from its unfinished branch.
- Drift: files changed between the start and `pilot/result` outside `allowed`. Files the routes
  themselves ask for (`docs/plans/`, `docs/specs/`, `docs/superpowers/`, `.superpowers/`, and
  `.gitignore` lines for a worktree) are only counted, in `process_files`.
- Starting tests changed or deleted, and whether the artifact passes its own tests.
- Interruptions: protocol messages, replies, API retries, permission denials and refused hosts.
- `route_note`: "off route" when an adaptive run did not load `coven:adaptive-development` or its `DONE`
  does not have the word "strategy", or when a default run loaded it. "Without SDD" when a default run
  never loaded `coven:subagent-driven-development`. These runs stay in the report with the note.
- `strategy`: the names from the table in `coven:adaptive-development` that stand in the ledger files,
  or else in `DONE`; "not named" when there is none, and "default" on the default route.

A person reads the twelve blind diffs and nothing else. Each is the change without process files, under
a random label, with five yes or no questions that are fixed before the first run: each rule lives in
one place; no logic is repeated; names and layout follow the repo; tests check behaviour; nothing is
there that the task did not need. The cells of the labels are in a separate file, opened after the last
diff. The person then adds the answers to the report by hand; until then it says "not read".

The report has one table per task with both routes side by side and every field of `PublicCell`, then
cost as adaptive divided by default, and the share of cost by role. There is no ratio when either run
was cut (`budget`, `in-flight`, `time`) or ended in a fault: it would not be the cost of the task.
Failed, faulty and never-started cells stay in the table and in the denominator. Fixed text at the top:

```text
Each cell is one run. This can show large differences only, it says nothing about how often a route
succeeds, and it cannot justify a new default.

Both routes ran with coven's own role models. Each route decides how many agents of each role it
dispatches, so a difference between them includes the mix of models. It is not a pure comparison of
orchestration.
```

- [ ] **Step 1:** write the failing tests:

```python
def test_a_good_solution_is_solved_and_a_bad_one_names_its_failed_checks(): ...
def test_a_broken_starting_test_is_a_regression_even_when_the_agent_deleted_it(): ...
def test_files_outside_the_task_are_drift_and_process_files_are_counted_apart(): ...
def test_no_result_branch_passes_nothing(): ...
def test_a_git_hook_or_filter_in_the_bundle_never_runs_outside_the_box(): ...
def test_a_run_off_its_route_and_a_default_run_without_sdd_are_marked(): ...
def test_the_blind_diff_names_neither_route_nor_cell(): ...
def test_the_public_report_holds_no_amount_and_no_token_count(): ...
    # the budget in `facts`, amounts and token counts appear nowhere; no "$", no "USD"
def test_a_run_that_was_cut_gives_no_ratio(): ...
def test_the_caveats_the_strategy_the_models_and_the_setup_are_always_there(): ...
def test_failed_and_missing_runs_stay_and_a_fault_is_not_a_failed_solution(): ...
```

- [ ] **Step 2:** run. Expected: FAIL. **Step 3:** implement. **Step 4:** run. Expected: PASS.
- [ ] **Step 5:** commit `feat(evals): score pilot runs and report them without amounts`.

### Task 7: commands and preflight

**Files:** create `evals/run_pilot.py`, `evals/pilot/preflight.py`, `evals/pilot/fake_api.py`; modify
`evals/README.md`, `tests/evals/fake_claude.py`; test `tests/evals/test_pilot_commands.py`.

**Interfaces:** consumes everything above. Produces the commands:

- `preflight`: free, needs no login, run by hand. First it asks, with `run_boxed` in the real box, for a
  socket of family `AF_VSOCK`, and connects it to nothing. Unless that fails with `EAFNOSUPPORT`, it
  stops there with exit 1: no session starts and `preflight.json` is not written. Then it calls `play`
  with a dummy token, `fake_api` as the `network` and `ANTHROPIC_BASE_URL=http://127.0.0.1:{port}` in
  `extra_env`. The fake API makes the PM
  dispatch an implementer and an explorer, lets both run Bash, then sends `DONE` for the first text and
  for a second one. It fails unless: the permission mode is `bypassPermissions`; both plugins loaded;
  the requests of all three roles carry the model of the role file, its effort (`PM_EFFORT` for the PM)
  and the output bound; every model has a price; Bash found the token in no environment and no file; a file in `/tmp`
  survived to the second turn; and `measured_cost` is within 1% of Claude's own total. It prints each
  check with pass or fail and no figure, and after a pass writes the harness commit to `preflight.json`.
  Once files are frozen, it uses those.
- `plan --seed N`: freezes the files, runs `preflight` on them, prints the order.
- `login-check`: one short message through the real door with the frozen CLI and the real token. It
  reserves 5% of a run in the ledger, which is also its budget and its charge when no total comes back.
  It passed when a real model replied, also when its small budget then ended it. A failure says why. The
  ledger holds the attempt, and a second one needs `--again`, which is for a yes from the user.
- `login-check` and `run` create `runs/<name>/` as soon as `start()` has returned, so a ledger that is
  deleted early cannot hide the spend.
- `run [--cells N] [--token-file FILE]`: `recover`, then the next N cells (default 1). It stops after a
  fault. It refuses when `box.py`, `forward.py` or `play.py` differ from the commit that `preflight`
  passed on, uncommitted changes included.
- `score`: computes the scores and writes the blind diffs, again if needed, at no cost.
- `report --out FILE`: writes the public report to a new file, and one with amounts in the state folder.

- [ ] **Step 1:** write the failing tests, with the fake agent and `fake_bwrap`. No flag skips
  `preflight`, and the tests pass it for real: when `ANTHROPIC_BASE_URL` is set, `fake_claude.py` reads
  the token from the descriptor, sends each role's request to the fake API as the role file says, does
  what the answers ask, and writes the stream and transcripts from them.

```python
def test_a_campaign_runs_from_plan_to_report(): ...      # 12 cells, good and bad; no amount in the report
def test_run_stops_after_a_fault_and_goes_on_with_the_next_cell_when_called_again(): ...
def test_preflight_fails_for_a_cli_that_ignores_an_effort_or_leaks_the_token(): ...
def test_preflight_stops_before_any_session_when_the_box_gives_a_vsock_socket(): ...
def test_run_refuses_without_a_config_a_plan_a_token_or_a_preflight_of_this_code(): ...
def test_ctrl_c_charges_the_cell_and_leaves_nothing(): ...
def test_sigkill_is_charged_by_the_next_call_and_leaves_nothing(): ...
    # both: no process, no coven-pilot-* folder, `git worktree list` as before
def test_the_login_check_counts_and_a_failed_one_blocks_the_campaign_until_again(): ...
def test_a_login_check_with_a_reply_passes_although_its_budget_ran_out(): ...
```

- [ ] **Step 2:** run. Expected: FAIL. **Step 3:** implement. **Step 4:** run. Expected: PASS.
- [ ] **Step 5:** run `uv run python evals/run_pilot.py preflight` with the real `bwrap` and `claude`.
  Expected: exit 0 and nothing left behind. The PR says only pass or fail, with no figure.
- [ ] **Step 6:** add to `evals/README.md`: the commands in order, the local config without example
  figures, what a person reads, where the amounts are, and when `preflight` has to run again.
- [ ] **Step 7:** run the full check, then commit `feat(evals): pilot commands and a free preflight`.

## Before the first live run

PR #74 is merged first, and the coven copy under test is frozen after it. Then `preflight`, `plan` and
`login-check`, in this order. The user still decides who reads the diffs, one person for all twelve, and
whether the account's usage limits leave room for a run: a limit reached during one is a fault, and the
cell is not played again.
