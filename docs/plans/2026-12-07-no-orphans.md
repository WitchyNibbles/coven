# No orphaned processes — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use coven:subagent-driven-development to implement
> this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** every process coven starts is reaped: stdin `/dev/null`, its own session, a timeout, and
the whole group killed at the end, also on failure. Tests prove nothing survives.

**Architecture:** a test-side reaper (child subreaper plus sweep) and `bash_proof` come first, so
every later task can prove its own sites. Then one runner per runtime (`coven.proc`,
`hooks/hook_support.py`, a detached spawn in TypeScript), call sites moved onto it, the check
runners, and the agent instructions.

**Tech Stack:** Python 3 stdlib (`subprocess`, `os.killpg`, `ctypes` prctl), pytest, TypeScript
(node `child_process`), `.coven/check.py`.

**Spec:** docs/specs/2026-12-07-no-orphans-design.md

## Global Constraints

- The rule (spec, rules 1-5). Every new or changed spawn passes `stdin=DEVNULL` (or writes its
  input), `start_new_session=True` (TypeScript: `detached: true`), a timeout, and kills the group
  (`os.killpg` / `process.kill(-pid)`) in a `finally` or exit path.
- Child subreaper is Linux only: guard it with `sys.platform == "linux"`. Elsewhere the group kill
  still applies.
- Every test that starts a process must leave none: `tests/reaping.py`'s session check enforces it.
  The probe lines it must cover: `cat <(cat)` with an open stdin pipe, `sleep 30 & true`,
  `setsid sleep 30 & true`, `( setsid sh -c 'sleep 30' & ); true`,
  `nohup sleep 30 >/dev/null 2>&1 & disown; true`, `exec < <(echo x); true <(cat)`.
- A real sleep in a test is at most 30 s and is always killed. A test finishes in under 5 s.
- `.coven/` is a copy of `standard/`: change `standard/` and sync the copy the way the repo's sync
  test expects.
- No behaviour change in the guards' verdicts. No suppressions, no `--no-verify`, no agent
  Co-Authored-By trailer or "Generated with" line.
- Never run `git gc`, `prune` or `reflog expire`.

## Review Focus

1. A double-forked `setsid` grandchild, whose parent died before the sweep: the sweep repeats
   until no adopted child is left.
2. A timeout on a group whose leader already exited while a member is still running: the group
   is still killed (`killpg` on the saved pgid, `ProcessLookupError` suppressed).
3. KeyboardInterrupt or another exception during `communicate`: the group dies, then the error
   propagates.
4. pytest-xdist: each worker is its own subreaper and checks its own adopted children.
5. A server stop whose leader ignores TERM: KILL to the group after the grace period.

---

### Task 1: The test-side reaper and `bash_proof`

**Files:**
- Create: `tests/reaping.py`
- Create: `tests/test_reaping.py`
- Modify: `tests/conftest.py` (session fixture)
- Modify: `tests/hooks/test_deny_secrets.py:1669-1690`, `tests/hooks/test_shell_words.py:~1585`
  (use `bash_proof` or `run_reaped` from `reaping`)

**Interfaces:**
- Produces: `reaping.become_subreaper() -> bool` (False when not Linux or prctl fails);
  `reaping.adopted() -> list[int]` (live children of this process, from `/proc/*/stat` ppid);
  `reaping.sweep(known: set[int] = frozenset()) -> list[int]` (KILL and reap adopted children not
  in `known`, repeat until none; returns the pids it killed);
  `reaping.run_reaped(argv, *, timeout: float, input: str | None = None, cwd=None, env=None) ->
  subprocess.CompletedProcess[str]` (stdin DEVNULL or input, own session, timeout raises
  `subprocess.TimeoutExpired` after the group kill, the group killed in `finally`, then `sweep`);
  `reaping.bash_proof(lines: list[str], *, timeout: float = 5.0, env=None, cwd=None) ->
  list[BashRun]`, with `BashRun(line, returncode | None, stdout, stderr, timed_out)`, running
  `bash --noprofile --norc -c <line>`; the CLI `python3 tests/reaping.py prove FILE` reads a JSON
  list of lines and prints a JSON list of `BashRun` dicts.

- [ ] Step 1: tests in `tests/test_reaping.py`. Each probe line from the Global Constraints goes
  through `bash_proof` and leaves `adopted() == []` and no process in its group. A `run_reaped`
  whose leader exits with a member still running leaves none. A timeout kills a `sleep 30`
  grandchild within the timeout plus 1 s. An exception raised mid-run (monkeypatch `communicate`)
  kills the group. The CLI round-trips 2 lines. Run them and watch them fail.
- [ ] Step 2: implement `tests/reaping.py`.
- [ ] Step 3: session fixture in `tests/conftest.py`: `become_subreaper()` at start. At the end,
  `sweep()`; when it killed anything, fail the session with the pids and their command lines (read
  `/proc/<pid>/cmdline` before the kill). Check that every conftest under `tests/` gets it, the way
  `isolation` is bound.
- [ ] Step 4: move the two real-bash tests onto `bash_proof` / `run_reaped`.
- [ ] Step 5: `python3 .coven/check.py fast tests/test_reaping.py tests/hooks/test_deny_secrets.py
  tests/hooks/test_shell_words.py`, then the whole suite once
  (`python3 .coven/check.py fast tests`) to find the tests that already leak. List each leaking
  test in the report; fix the ones whose site is test code, and leave the runtime ones to
  Tasks 2-4 (mark them `xfail(strict=True)` with the task named, and say so in the report).
- [ ] Step 6: commit `test: a reaper proves no test leaves a process behind`.

### Task 2: `coven.proc` and the CLI's call sites

**Files:**
- Create: `src/coven/proc.py`, `tests/test_proc.py`
- Modify: `src/coven/opencode/canary.py`, `src/coven/opencode/install.py` (`_run_npm`, `_run_git`
  stdin), `src/coven/opencode/serve.py` (`_terminate`), `src/coven/pm/rows.py`,
  `src/coven/project.py`, `src/coven/memory/store.py`, `src/coven/claude_version.py`,
  `src/coven/doctor.py`, `src/coven/opencode/runtime.py`,
  `src/coven/opencode/checks_isolation.py` (onto the shared runner)

**Interfaces:**
- Produces: `coven.proc.run_reaped(argv, *, timeout: float, input=None, cwd=None, env=None,
  text=True) -> subprocess.CompletedProcess` (rules 1-4, no subreaper);
  `coven.proc.start_group(argv, **popen_kwargs) -> subprocess.Popen` (own session, stdin DEVNULL);
  `coven.proc.stop_group(process, grace: float) -> int` (TERM the group, wait `grace`, KILL the
  group, reap; returns the exit code).
- Consumes: `tests/reaping.py` for the tests.

- [ ] Step 1: `tests/test_proc.py`: the same cases as Task 1's `run_reaped`, plus `stop_group`
  on a server whose leader ignores TERM and has a child. Write one parametrised test module that
  runs both `coven.proc.run_reaped` and `hook_support.run_reaped` (the latter lands in Task 3: add
  it to the parametrisation there).
- [ ] Step 2: implement `coven/proc.py`.
- [ ] Step 3: move each listed site onto it, test-first where the site has a test. canary and
  serve stop through `stop_group`; npm runs in a group with the group killed on timeout. Keep each
  site's timeout value; a site with none gets one named as a module constant.
- [ ] Step 4: `python3 .coven/check.py fast tests/test_proc.py tests/oc tests/pm
  tests/test_memory*.py tests/test_doctor*.py`; drop any Task 1 `xfail` this fixes.
- [ ] Step 5: commit `fix(cli): every process the CLI starts runs in its own group and is reaped`.

### Task 3: Hooks and the OpenCode plugin

**Files:**
- Modify: `hooks/hook_support.py` (`run_reaped`), `hooks/project_key.py`,
  `hooks/memory_pre_commit.py`, `hooks/pm_permissions.py` (the git call ~1231, not the approval
  path), `hooks/prod_guard.py` (~918)
- Modify: `opencode/src/guard.ts` (`runChild`: spawn `detached: true`, kill `-pid` on timeout and
  on finish if still alive), its tests under `opencode/test/`
- Test: `tests/test_proc.py` parametrisation, `tests/hooks/test_hook_support.py`, a test that
  `hooks/pm-shell-isolate.sh` leaves no process after a `sleep 30 & true` command (skip when
  `unshare` is unavailable, the way its other tests do)

- [ ] Step 1: failing tests: `hook_support.run_reaped` joins the shared parametrisation; the
  guard.ts timeout kills a grandchild (`sh -c 'sleep 30 & wait'` as the guard command); the PM
  wrapper pin.
- [ ] Step 2: implement, then move the hook git calls onto `run_reaped`, keeping their timeouts.
- [ ] Step 3: `python3 .coven/check.py fast tests/hooks tests/test_proc.py` and the opencode tests.
  The guards' corpus must show no verdict change.
- [ ] Step 4: commit `fix(hooks): hooks and the OpenCode guard reap every process they start`.

### Task 4: Checks, bench, test support, harness and CI

**Files:**
- Modify: `standard/check.py:~640`, `standard/check_stages.py:~86`, `standard/check_ts.py:~390,
  ~772`, `standard/check_mod.py:~39`, then the `.coven/` copies
- Modify: `bench/hook_cost.py:~159`, `tests/support.py:~176` (`npm ci`),
  `opencode/test/harness/process.ts`, `opencode/test/harness/server.ts`,
  `opencode/test/harness/enter.ts`, `ci/install-smoke/run.sh` (`timeout` on the network commands)

- [ ] Step 1: failing tests: a check stage whose tool leaves a `sleep 30 &` child leaves nothing,
  and a stage over `COVEN_CHECK_STAGE_TIMEOUT` (set to 1 s) is stopped with a message naming the
  stage. The harness `stop` kills a grandchild.
- [ ] Step 2: implement. `standard/` runs in other repos without `coven` installed, so it carries
  its own small runner (a function in `check_stages.py` that the others import). Stage timeout:
  3600 s default, `COVEN_CHECK_STAGE_TIMEOUT` overrides it.
- [ ] Step 3: `python3 .coven/check.py fast tests` (the whole suite: the session reaper must pass
  with no `xfail` left from Task 1).
- [ ] Step 4: commit `fix(standard): check stages, bench and test harnesses reap what they start`.

### Task 5: Agent instructions and docs

**Files:**
- Modify: `agents/implementer.md`, `agents/reviewer.md`, `agents/final-reviewer.md`,
  `agents/explorer.md`: one short rule. Every process the agent starts ends before it reports:
  stdin from `/dev/null`, under `timeout`, nothing left in the background. Running generated lines
  in a real shell goes through the repo's helper when there is one (`python3 tests/reaping.py
  prove FILE` in coven).
- Modify: `agents/project-manager.md` and `skills/manager/SKILL.md` (`PROD-STEP` text): a command
  on a remote host runs under `timeout` and starts nothing that keeps running.
- Modify: `CHANGELOG.md` (Unreleased), `docs/known-gaps.md` (non-Linux: no subreaper sweep).
- Test: whatever `tests/test_plugin_structure.py` checks for agent files. Add a test that each of
  the four agent files carries the rule, by a phrase.

- [ ] Step 1: failing test, then the text, then `python3 .coven/check.py fast tests`.
- [ ] Step 2: commit `docs(agents): every process an agent starts ends before it reports`.
