# Codex memory and guard Implementation Plan (M2)

> **For agentic workers:** REQUIRED SUB-SKILL: Use coven:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Codex session starts with coven's shared memory, and each tool call that Codex shows to a hook is judged by coven's existing guard before it runs.

**Architecture:** Coven's Codex plugin ships hooks next to its skills: rendered, byte-identical copies of the Python engines in `hooks/`, plus one adapter that turns a Codex call into the payloads those engines already read. Any failure of the adapter is a refusal, through `"onFailure": "block"`. `coven codex doctor` asks Codex itself which hooks it will run, and says what can still skip them.

**Tech Stack:** Python 3.12+ standard library, `sh`, Codex CLI 0.179.0 hooks and `codex app-server`.

**Spec:** [docs/specs/2026-12-20-codex-support-design.md](../specs/2026-12-20-codex-support-design.md), milestone M2. Evidence: [the 2026-12-22 section of the capability report](../research/2026-12-20-codex-native-capabilities.md#hooks-trust-and-identity-for-the-guard-m2), called "the report" below.

## Global Constraints

- Python 3.12+, standard library only. `ruff` and `mypy` strict, no suppressions, no weakened rules, never `--no-verify`.
- Checks run as `python3 .coven/check.py fast <test paths>`; `full` only before a PR.
- Claude Code and OpenCode behave as before. No engine in `hooks/` changes: no new guard rule and no second version of one.
- No test and no CI job starts a model or needs Codex installed. What needs the CLI is a probe case that a person runs, in a scratch home, against the scripted provider.
- Setup never trusts a hook for the user, and never writes `config.toml`, `hooks.json` or `/etc/codex` itself.
- No customer data, real hosts or secrets in tests and docs. No dollar amounts. Plain English.
- Commits carry no `Co-Authored-By` and no "Generated with" line.

## What M2 gives

| Session | Gets |
|---|---|
| Plain Codex session | The memory block at start, `coven memory search` (defect records included), the secrets check, and the production targets of `systems/guard.json` with the same approvals as in Claude Code. It may write the store; in `workspace-write` the user approves each write |
| Restricted session: a person starts `COVEN_SESSION_ROLE=pm codex --no-daemon` (or `codex exec`) | The same, plus the limits of a project manager: no writes to the store, coven's config, the Codex home or its own role record, and no forced push |
| Their children, at any depth | The limits of the main thread. A child's hooks carry the main thread's `session_id` |
| Resume or fork of a restricted session | Still restricted, also when the role variable is gone |

M2 has no project manager launcher; that is M3.

Setup installs the hooks as part of the plugin and ends by asking the user to review them. Doctor reports each hook as Codex sees it. Undo removes the hooks with the plugin. It leaves Codex's trust entries in `config.toml` and coven's role records, which do nothing without the hooks.

## Decisions and the evidence for them

"Run" is an experiment with the real CLI or the real engines, described in the report. "Code" was read in this repo.

| Decision | Why |
|---|---|
| Hooks ship in coven's plugin. `$CODEX_HOME/hooks.json` is not used. | Trust of a plugin hook covers every file of the installed copy, engines included. Trust of a `hooks.json` hook covers only its command line, so a replaced script stays trusted (run). |
| The engines are copied by the renderer into `codex/content` and committed. | The installed copy has to hold them for trust to cover them. `codex/content` is already marked generated, so the check skips it, and the drift test keeps the copies equal (code, scratch run). About 700 KB. |
| `PreToolUse` has `"onFailure": "block"`; `SessionStart` does not. | By default a failed hook lets the call run (run). `block` on `SessionStart` ends the session with no message and exit 0 (run), and memory must not stop a session. |
| After an update, tool calls are refused until the user reviews the hooks again. | This is what `block` does to a hook that was trusted and changed (run). The other choice is a guard that goes away in silence. |
| The adapter runs the engines in one process. | A shell and Python start cost 250 to 350 ms on the test machine; 50 edits judged in one process cost 1.1 s (run). |
| `CLAUDE_CONFIG_DIR` is set to the Codex home for the guard. | The existing rule for Claude Code's user folder then protects the Codex home (run). |
| The role lives in `~/.config/coven/codex-threads/<session_id>`. | The guard already refuses a restricted session every write to coven's config folder, this path included (run). The model cannot set `session_id` (run). |
| No `PermissionRequest` hook. | Under `never` Codex does not ask it (run). Under `on-request` a person is there to answer. It matters once M3 starts managers with nobody watching. |
| No routing text at session start. | Claude's text names skills the Codex package lacks. `native-development` holds the Codex workflow, and M3 decides on the rest. |

**The limit on what coven may claim.** On 0.179.0 a hook can be skipped without a message: by `--disable hooks`, by a trusted project's config, by disabling the plugin, or by never reviewing it. Text typed into a running terminal reaches no hook at all. Only a root-owned `/etc/codex/requirements.toml` closes the first two and the terminal (run). So doctor says guarded production is unsupported until that file is in place, and "best effort" after.

**What the spec asks for and M2 does not deliver.** No existing rule stops a restricted session from starting `codex` with its hooks off, or from reading the login file `$CODEX_HOME/auth.json` (run). Both need a rule in the shared engines, so they are listed as gaps and are item 4 for the owner.

## Review Focus

1. **A failure that lets a call through.** Garbage payload, missing engine file, old `python3`, an engine that raises or exits 1: each must end in a refusal with a nonempty reason. Pinned in Task 5.
2. **A patch path the adapter reads differently from Codex.** Leading blanks, CRLF, `Move to`, several files, a control character in a name. Pinned in Task 5.
3. **A thread with no role record** (hooks reviewed mid-way, disk full, old session resumed). It gets a manager's limits and a message that says why. Pinned in Task 7.
4. **Bytecode.** The hooks write `__pycache__` into the installed plugin, and doctor and undo must not report that as a changed package. Pinned in Task 3.
5. **A project that turns the hooks off for itself.** Doctor run inside it must say so, while the home folder looks fine. Pinned in Task 4.

## File structure

| File | Job |
|---|---|
| `src/coven/codex/app_server.py` (new) | A short-lived JSON-RPC client for `codex app-server` |
| `src/coven/codex/hook_state.py` (new) | What Codex says about coven's hooks, and what can skip them |
| `src/coven/codex/content.py` | Renders the hook files, `hooks.json` and the memory skill |
| `src/coven/codex/setup.py` | Digest without bytecode; doctor and setup print the hook state |
| `hooks/codex_tool_gate.py` (new) | `PreToolUse` adapter |
| `hooks/codex_thread.py`, `hooks/codex_session.py` (new) | The role record; the `SessionStart` hook that writes it |
| `hooks/fail-closed.sh` | One more name in the old-Python fallback |
| `codex/probes/*` | New cases for claims about the real CLI |

---

## PR 1: evidence

A user gets a probe that tells, after a Codex update, whether the facts the guard rests on still hold.

### Task 1: app-server client

**Files:** Create `src/coven/codex/app_server.py`. Test: `tests/codex/test_app_server.py`.

**Interfaces:**
- Consumes: `coven.proc.start_group`, `stop_group`, `signals_end_group`; `coven.errors.CovenError`.
- Produces:
  ```python
  class AppServerError(CovenError): ...
  class AppServer:
      def call(self, method: str, params: Mapping[str, object] | None = None) -> dict[str, object]: ...
  @contextmanager
  def app_server(argv: Sequence[str], *, cwd: Path, env: Mapping[str, str], timeout: float = 30) -> Iterator[AppServer]: ...
  ```

Wire format, one JSON object per line: `{"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "coven", "title": "Coven", "version": <coven's>}, "capabilities": {"experimentalApi": true}}}`, then the notification `{"method": "initialized"}`, then the calls. An answer has the same `id` and either `result` or `error`; anything else on stdout is skipped. stdin stays open until the last answer: the server drops the request when it closes (report). `timeout` is for the whole block.

- [ ] **Step 1: Write the failing tests.** The server is a Python script in `tmp_path`, passed as `argv`.
  - `test_a_call_returns_its_result`: the fake sends a notification first; `call("hooks/list", {"cwds": ["/w"]}) == {"data": []}`.
  - `test_stdin_stays_open_until_the_answer`: the fake checks stdin for end of file before it answers and exits without an answer if it finds it; the call succeeds.
  - `test_an_error_answer_names_the_method`: `pytest.raises(AppServerError, match="hooks/list")`.
  - `test_a_server_that_exits_or_stays_silent_is_an_error`: two fakes, `timeout=1`; `AppServerError`.
  - `test_no_process_is_left`: the fake starts a child that sleeps and prints its pid; after the block neither exists.
- [ ] **Step 2: Run** `python3 .coven/check.py fast tests/codex/test_app_server.py`. Expected: import error.
- [ ] **Step 3: Implement** the interface. `AppServerError` never holds the server's raw output, which may show unrelated config.
- [ ] **Step 4: Run it again.** Expected: pass.
- [ ] **Step 5: Commit** `feat(codex): add a small app-server client`.

**A reviewer should try:** a server that ignores SIGTERM, half a line and then silence, an answer with a wrong `id`.

### Task 2: probe cases

**Files:** Modify `codex/probes/native_runtime.py`, `native_provider.py`, `native_checks.py`, `codex/probes/README.md`. Test: `tests/codex/test_native_probe.py`.

**Interfaces:**
- Consumes: `app_server` from Task 1; `scratch_session`, `tool_script`, `CASES`.
- Produces: `scratch_plugin(session: Session, source: Path) -> None` (marketplace add, plugin add) and `trust_hooks(session: Session) -> None`, which reads `hooks/list` and writes each `currentHash` through `config/batchWrite` (`keyPath` `hooks.state`, `mergeStrategy` `upsert`). `trust_hooks` raises `ProbeError` unless `CODEX_HOME` is inside the session's scratch folder.

| Case | PASS means |
|---|---|
| `hook-crash-default` | NOT BLOCKED: a hook that exits 1 let the command run |
| `hook-crash-block`, `hook-timeout-block`, `hook-badjson-block` | `onFailure: "block"` blocked it |
| `plugin-untrusted` | NOT BLOCKED: a plugin hook nobody reviewed was skipped |
| `plugin-trusted` | the reviewed plugin hook denied the call |
| `plugin-changed` | after an edit of another file of the plugin, the call was refused |
| `terminal-unseen` | NOT SEEN: `write_stdin` ran a command and no hook saw it |
| `terminal-off` | with `unified_exec_tty = false`, Codex refused the terminal |
| `fork-identity` | the fork has a new `session_id`, and the transcript's first line names the parent |

- [ ] **Step 1: Write failing unit tests** for each new `verify_*`, with a recorded-shape input that passes and one that fails, and `test_trust_is_refused_outside_the_scratch_home`.
- [ ] **Step 2: Implement** the cases. Plugin cases set `plugins = true` only for themselves, and accept the refused requests to `github.com`, `api.github.com` and `chatgpt.com` that plugins cause (report); any other host still fails the case.
- [ ] **Step 3: Run** `python3 .coven/check.py fast tests/codex`, then the probe itself. Expected: 22/22 cases. Put the probe's output in the PR.
- [ ] **Step 4: Commit** `test(codex): probe hook failures, trust and terminals`.

**A reviewer should try:** making each case pass with the hook removed. Every "blocked" case needs an allowing twin.

---

## PR 2: shared memory

A user gets the memory block at the start of a Codex session, the shared-memory skill, and a doctor that says whether Codex will run coven's hook.

### Task 3: ship the session hook and the memory skill

**Files:** Modify `src/coven/codex/content.py`, `src/coven/codex/setup.py` (`_tree_digest`), `codex/content/**` (rendered). Test: `tests/codex/test_content.py`, `tests/codex/test_setup.py`.

**Interfaces:**
- Produces, in `content.py`: `HOOK_FILES: Final[tuple[str, ...]]`, first `("fail-closed.sh", "hook_support.py", "hooklog.py", "launch.py", "memory_context.py", "project_key.py")`; `HOOKS: Final = Path("hooks/hooks.json")`; `"shared-memory"` in `SKILLS`; `"hooks": "./hooks/hooks.json"` in the manifest.

`hooks/hooks.json`, exactly:

```json
{"hooks": {"SessionStart": [{"hooks": [{
  "type": "command",
  "command": "sh \"${PLUGIN_ROOT}/hooks/fail-closed.sh\" \"${PLUGIN_ROOT}/hooks/memory_context.py\"",
  "timeout": 30,
  "additionalContextLimit": 0
}]}]}}
```

The limit is 0 because `memory_context.py` already stops at 8,000 characters, and Codex's own limit counts differently.

The skill text changes with `_replace`: `/coven:setup` becomes `coven setup`; the sentence about `coven:manager` and "the Read tool" get Codex wording. Add under "One commit per change": "Codex's sandbox keeps the store read-only. Ask for approval to run the commit and `coven memory sync` outside it."

- [ ] **Step 1: Write the failing tests.**
  - `test_hook_files_are_byte_identical_copies`: for each name in `HOOK_FILES`, the rendered bytes equal `REPO / "hooks" / name`.
  - `test_the_session_hook_runs_from_the_package_alone`: copy the rendered plugin to `tmp_path`, set `PLUGIN_ROOT`, run the command from `hooks.json` with `sh -c`, the recorded `SessionStart` payload and a store in the test's home; `additionalContext` holds the index line. This fails when a sibling module is missing from `HOOK_FILES`.
  - `test_session_hooks_never_block`: no `SessionStart` handler has `onFailure`.
  - In `test_setup.py`, `test_bytecode_in_the_cache_is_not_a_change`: after setup, write `hooks/__pycache__/launch.cpython-312.pyc` in the cache; doctor returns 0 and undo removes the cache. `test_any_other_new_file_in_the_cache_is_a_change` keeps the present refusal.
- [ ] **Step 2: Run** `python3 .coven/check.py fast tests/codex`. Expected: these fail.
- [ ] **Step 3: Implement,** and render with `uv run python -m coven.codex.content`. `_tree_digest` skips `__pycache__` folders, as Codex's own hash does.
- [ ] **Step 4: Run it again.** Expected: pass, drift test included.
- [ ] **Step 5: Commit** `feat(codex): give Codex sessions the shared memory`.

**A reviewer should try:** a symlink named `__pycache__`, a payload with no `cwd`, no store at all (the session must start).

### Task 4: doctor and setup report the hooks

**Files:** Create `src/coven/codex/hook_state.py`. Modify `src/coven/codex/setup.py`, `src/coven/doctor.py`, `codex/README.md`, `docs/known-gaps.md`, `CHANGELOG.md`. Test: `tests/codex/test_hook_state.py`, `tests/codex/test_setup.py`.

**Interfaces:**
- Consumes: `app_server`; `PLUGIN`, `HOOKS`. `doctor._python` becomes public as `python_version(now: datetime) -> Outcome`, unchanged otherwise.
- Produces:
  ```python
  @dataclass(frozen=True)
  class ListedHook:
      key: str
      enabled: bool
      trust: str
  @dataclass(frozen=True)
  class HookState:
      hooks: Mapping[Path, tuple[ListedHook, ...]]  # per folder asked about
  def expected_keys(package: Path) -> tuple[str, ...]
  def load(home: Path, folders: Sequence[Path]) -> HookState
  def problems(state: HookState, expected: Sequence[str]) -> list[str]
  ```
  `load` runs `["codex", "app-server", "--stdio"]` with `CODEX_HOME` set to `home`.

Keys look like `coven@coven-native:hooks/hooks.json:session_start:0:0`. `hooks/list` takes `{"cwds": [...]}` and returns `{"data": [{"cwd", "hooks": [{"key", "enabled", "trustStatus", ...}], "warnings", "errors"}]}`. Doctor asks about the Codex home and the current folder.

| Codex says | Doctor prints |
|---|---|
| key absent | `<event>: Codex does not list this hook in <folder>; hooks or plugins are switched off there` |
| `enabled: false` | `<event>: switched off in the Codex config` |
| `untrusted` | `<event>: not reviewed, so Codex skips it; open codex, run /hooks and review coven's hooks` |
| `modified` | `<event>: changed since you reviewed it; review it again with /hooks` |
| `trusted` or `managed` | nothing |
| any other status | `<event>: unknown trust status '<status>'` |

- [ ] **Step 1: Write the failing tests.** One per table row for `problems`, plus:
  - `test_a_project_that_turns_hooks_off_is_named`: the home lists the hook, the project folder lists none; exactly one problem, and it names the project folder.
  - `test_doctor_fails_until_the_hooks_are_reviewed`: exit 1, and the `/hooks` line is on stdout.
  - `test_doctor_fails_when_codex_does_not_answer`: exit 1; the hook is never reported as active.
  - `test_doctor_fails_on_an_old_python3`: the hooks run the `python3` on `PATH`, which may differ from coven's own.
  - `test_setup_says_the_hooks_need_a_review`, and `test_setup_writes_no_trust`: the scratch `config.toml` is unchanged by coven.
- [ ] **Step 2: Run** `python3 .coven/check.py fast tests/codex tests/test_doctor.py`. Expected: fail.
- [ ] **Step 3: Implement.** Doctor prints `Shared memory: active` or `Shared memory: not active` with the problems below it. The last line stays `Guarded production and persistent GM/PM: unsupported`. Extend `FakeCodex` with the hook list; tests replace `hook_state.app_server`.
- [ ] **Step 4: Update the docs:** the review step, reviewing again after each update, undo leaving Codex's own trust entries in `config.toml`, and store writes needing an approval.
- [ ] **Step 5: Run** `python3 .coven/check.py fast tests/codex tests/test_doctor.py tests/test_cli.py tests/test_privacy.py tests/test_readme.py`. Expected: pass.
- [ ] **Step 6: Commit** `feat(codex): report whether Codex runs coven's hooks`.

**A reviewer should try:** a `hooks/list` answer with missing fields, two folders that are the same, a Codex home path with a symlink.

---

## PR 3: the guard

A user gets the secrets check and the production guard on every call Codex shows to a hook, and a doctor that lists what can skip them.

### Task 5: the tool gate

**Files:** Create `hooks/codex_tool_gate.py`, `tests/hooks/test_codex_tool_gate.py`. Modify `hooks/fail-closed.sh`, `src/coven/codex/content.py`, `codex/content/**`, `codex/probes/native_runtime.py`. Test also: `tests/hooks/test_fail_closed.py`, `tests/codex/test_content.py`.

**Interfaces:**
- Consumes: `deny_secrets.main() -> int` and `prod_guard_gate.main() -> int` (payload on `sys.stdin`), `pm_permissions.main(argv) -> int`. In all three, 0 allows, and 2 refuses with the reason on stderr.
- Produces:
  ```python
  type Engine = Literal["deny_secrets", "pm_permissions", "prod_guard"]
  class UnreadableCallError(Exception): ...
  def patch_paths(patch: str) -> list[str]
  def checks(payload: Mapping[str, object]) -> list[tuple[Engine, dict[str, object]]]
  def main() -> int  # always 0; a refusal is a JSON deny on stdout
  ```

Each engine sees the calls `hooks/hooks.json` gives it in Claude Code:

| `tool_name` | Payload judged | Engines |
|---|---|---|
| `Bash` | as it is; for `prod_guard`, `CODEX_HOME` in the command becomes `CLAUDE_CONFIG_DIR` | all three (`pm_permissions` with `--pre-tool-use`) |
| `apply_patch` | one `Edit` with `file_path` for each path in the patch | `deny_secrets`, `prod_guard` |
| `view_image` | `Read` with `file_path` from `path` | `deny_secrets`, `prod_guard` |
| `read_mcp_resource` | `mcp__<server>__read_mcp_resource`, same input; `-` in the server's name becomes `_`, as Codex does for its tools | `prod_guard` |
| anything else, `mcp__*` included | as it is | `prod_guard` |

Patch paths come from lines that, after leading blanks, start with `*** Add File: `, `*** Update File: `, `*** Delete File: ` or `*** Move to: `. Strip trailing blanks and one trailing `\r`. No path at all, or a control character inside one, raises `UnreadableCallError`: Codex drops a lone `\r` from the name, so the two would disagree.

The refusal is `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": <reason>}}`. The first refusal ends the run. Any exception, and any engine exit code but 0 and 2, refuses with `coven: could not check this call (<cause>); blocking`. `main` sets `CLAUDE_CONFIG_DIR` in its own environment to `CODEX_HOME`, or to `~/.codex` when unset.

The `PreToolUse` entry has no matcher, the same `sh … fail-closed.sh … codex_tool_gate.py` command form, `"timeout": 60` and `"onFailure": "block"`. `HOOK_FILES` gains `codex_tool_gate.py`, `deny_secrets.py`, `guard_config.py`, `pm_permissions.py`, `prod_guard.py`, `prod_guard_gate.py`, `shell_words.py` and `wrapper_commands.py`. In `fail-closed.sh`, `codex-tool-gate` joins the branch that refuses every call under an old `python3`; today an unknown name is allowed.

- [ ] **Step 1: Write the failing tests** with `run_hook`, a payload factory in the recorded shape, and a committed store whose target is `db.example.internal`.

```python
def recorded_call(tool: str, tool_input: dict[str, object], cwd: Path) -> dict[str, object]:
    return {
        "session_id": "01a29df7-1da5-7c11-aa1b-17bd72048e18",
        "turn_id": "01a29df7-1dd7-79b3-aa02-1b9021be9d94",
        "transcript_path": str(cwd / "rollout.jsonl"),
        "cwd": str(cwd),
        "hook_event_name": "PreToolUse",
        "model": "scripted",
        "permission_mode": "bypassPermissions",
        "tool_name": tool,
        "tool_input": tool_input,
        "tool_use_id": "exec-1",
    }
```

  - `patch_paths`: parametrized over one file, `Update` with `Move to` (both paths), two files, leading blanks, CRLF and a heredoc wrapper. `"*** Add File: a.txt\r*** Add File: b.txt"` and a patch with no header raise `UnreadableCallError`.
  - Plain session: refused for the target command, the target MCP tool, a patch of an env file and `view_image` of a key file. Allowed for `echo fine`, a patch of `src/a.py`, a patch whose added text mentions `.env.example`, and a `collaborationspawn_agent` message that mentions an env file.
  - `test_an_approved_command_passes_and_a_changed_one_does_not`: with a committed approval; an expired one is refused.
  - With `COVEN_SESSION_ROLE=pm`: refused for a patch into the store by absolute and by relative path, for `echo x > ${CODEX_HOME}/config.toml`, a write to `~/.config/coven/codex-threads/x`, `git -C . push --force origin main` and `true; apply_patch <<'EOF' …` into the store. `coven memory search word` is allowed.
  - `test_every_failure_refuses_with_a_reason`: empty stdin, `[]`, no `tool_name`, a `command` that is a list, a missing `prod_guard.py`, and an engine that exits 1. The reason is never empty.
  - `test_old_python_refuses_every_codex_call` in `test_fail_closed.py`.
  - In `test_content.py`: `PreToolUse` has `onFailure` equal to `block` and no `matcher`, and its command refuses the target command from a copy of the package alone.
- [ ] **Step 2: Run** `python3 .coven/check.py fast tests/hooks/test_codex_tool_gate.py tests/hooks/test_fail_closed.py tests/codex`. Expected: fail.
- [ ] **Step 3: Implement.** The engines read `sys.stdin` and `sys.argv`: give each its own `io.StringIO`, reset `sys.argv`, capture stderr with `contextlib.redirect_stderr`, and restore all of them.
- [ ] **Step 4: Run it again.** Expected: pass.
- [ ] **Step 5: Add probe cases** `guard-target`, `guard-allow` and `guard-pm-store`, which install the real `codex/content` in a scratch home, trust it there and make the call. Run the probe and put its output in the PR.
- [ ] **Step 6: Commit** `feat(codex): run the production guard on Codex tool calls`.

**A reviewer should try:** any way to make the hook print nothing for a call it did not judge; a patch Codex accepts and `patch_paths` reads differently; a second engine that sees the first one's stdin; a guard rule that slipped into the adapter.

### Task 6: doctor names what can skip the guard

**Files:** Modify `src/coven/codex/hook_state.py`, `src/coven/codex/setup.py`, `codex/README.md`, `docs/known-gaps.md`, `CHANGELOG.md`. Test: `tests/codex/test_hook_state.py`, `tests/codex/test_setup.py`.

**Interfaces:**
- Produces: `HookState` gains `features: Mapping[Path, Mapping[str, bool]]`, from `config/read` with `{"cwd": <folder>}` at `config.features` (only keys that are set somewhere), and `pins: Mapping[str, bool]`, from `configRequirements/read` at `requirements.featureRequirements` (`requirements` is null without the file). `def skip_paths(state: HookState) -> list[str]`.

| State | Doctor prints |
|---|---|
| `problems` not empty | `Guard hook: not active`, the problems, `Guarded production: unsupported`; exit 1 |
| No problems, `skip_paths` not empty | `Guard hook: active, but it can be skipped`, the ways, `Guarded production: unsupported`; exit 0 |
| Neither | `Guard hook: active and pinned`, `Guarded production: best effort, see docs/known-gaps.md`; exit 0 |

`skip_paths` returns a line for each of these that holds: `hooks` or `plugins` is not pinned to true (a flag or a project's config can switch it off); `unified_exec_tty` is not pinned to false (text typed into a terminal is not checked). The second line names `codex features disable unified_exec_tty` when the setting is not false in some folder. The last line of doctor is `Persistent GM/PM: unsupported`.

The pin, printed by doctor and in the README. Coven never writes it:

```toml
# /etc/codex/requirements.toml
[features]
hooks = true
plugins = true
unified_exec_tty = false
```

- [ ] **Step 1: Write the failing tests:** one per row of the state table through `setup.doctor()`, `test_a_pin_to_the_wrong_value_is_not_a_pin`, and `test_no_requirements_file_means_no_pins`.
- [ ] **Step 2: Implement** and run `python3 .coven/check.py fast tests/codex tests/test_cli.py tests/test_privacy.py tests/test_readme.py`. Expected: pass.
- [ ] **Step 3: Rewrite the Codex section of `docs/known-gaps.md`.** It lists: the ways to skip the hooks; terminals; web search and MCP Apps calls; `codex` started by a restricted session with hooks off or another `CODEX_HOME`; reading `$CODEX_HOME/auth.json`; `danger-full-access`; bytecode that another program of the same user plants in the plugin; and that a restricted session keeps its limits after a resume only from PR 4 on.
- [ ] **Step 4: Commit** `feat(codex): say what can skip the guard`.

**A reviewer should try:** any state where doctor's text promises more than the report shows.

---

## PR 4: restricted sessions

A user gets a Codex session with a project manager's limits that keeps them through children, resume and fork.

### Task 7: the role record

**Files:** Create `hooks/codex_thread.py`, `hooks/codex_session.py`, `tests/hooks/test_codex_session.py`. Modify `hooks/codex_tool_gate.py`, `src/coven/codex/content.py`, `codex/content/**`, `codex/probes/native_runtime.py`, `codex/README.md`, `docs/known-gaps.md`, `CHANGELOG.md`.

**Interfaces:**
- Produces, in `codex_thread.py`:
  ```python
  @dataclass(frozen=True)
  class Thread:
      role: str | None  # None: a plain session
  class ThreadError(Exception): ...
  def bind(payload: Mapping[str, object], environ: Mapping[str, str]) -> Thread | None
  def lookup(payload: Mapping[str, object], environ: Mapping[str, str]) -> Thread | None
  ```
  `None` means nothing is known. The file `~/.config/coven/codex-threads/<session_id>` holds `{"schema": 1, "role": null}` or `{"schema": 1, "role": "pm"}`. It is written through a temporary file and `os.replace`, mode 0600. A `session_id` that is not a lower-case UUID raises `ThreadError`.

`bind` runs at `SessionStart`. "Role" is `COVEN_SESSION_ROLE`; set to any value, even an empty one, it means restricted, as in the guard.

| Record | Role in the environment | `source` | Result |
|---|---|---|---|
| restricted | any or none | any | the record stays |
| plain or none | set | any | recorded with that role |
| plain | none | any | plain |
| none | none | `startup`, `clear` | plain |
| none | none | `fork` | the parent's record; nothing written when it has none or cannot be read |
| none | none | `resume`, anything else | nothing written |

The parent is `payload.forked_from_id` in the first line of the file at `transcript_path`.

`lookup` runs on each call: a restricted record, else the environment's role, else a plain record, else `None`. For `None` the gate runs the engines as `pm` and adds to a refusal: `(coven has no role on record for this session, so a project manager's limits apply; start a new session)`.

`codex_session.py` calls `bind` and prints nothing for a plain session. For a restricted one it prints `additionalContext` and `systemMessage`: `coven: restricted session (role 'pm')`. It is the first handler of the `SessionStart` group; `memory_context.py` stays as it is. Both new files join `HOOK_FILES`.

- [ ] **Step 1: Write the failing tests:** one per table row, plus:
  - `test_a_child_has_the_limits_of_its_main_thread`: a payload with `agent_id` and `agent_type`, and the main thread's `session_id`.
  - `test_a_resume_without_the_variable_stays_restricted` and the same for a fork, through `codex_session.py` and then `codex_tool_gate.py` with a patch into the store.
  - `test_a_thread_without_a_record_gets_a_managers_limits`: the store write is refused with the added sentence; `echo fine` passes.
  - `test_a_damaged_record_refuses_every_call`, and `test_an_id_that_is_a_path_writes_nothing` with `../config.json`.
  - `test_a_restricted_session_cannot_change_its_record`: by shell, by patch and by an MCP tool.
- [ ] **Step 2: Run** `python3 .coven/check.py fast tests/hooks/test_codex_session.py tests/hooks/test_codex_tool_gate.py tests/codex`. Expected: fail.
- [ ] **Step 3: Implement,** render, and run it again. Expected: pass.
- [ ] **Step 4: Add probe cases** `role-child`, `role-resume` and `role-fork` with the real package: the store write is refused each time, and the last two run without the variable.
- [ ] **Step 5: By hand, with the scripted provider in a scratch home,** open the TUI with `COVEN_SESSION_ROLE=pm codex --no-daemon`. Record in the report whether the startup warning, `/hooks` and the `systemMessage` show, and what `/clear` sends as `source` and `session_id`.
- [ ] **Step 6: Document** the start command, why `--no-daemon` (a daemon keeps the environment of whoever started it, so the role is lost, or sticks to every later session), `workspace-write` as the sandbox to use, and that records are never pruned (one small file per session). Run the docs tests of Task 6 and commit `feat(codex): keep a restricted session restricted`.

**A reviewer should try:** any order of start, resume and fork that turns a restricted thread plain; two hooks writing the same record at once.

---

## Out of scope

- Starting, listing or messaging project managers, their approvals prompt, and routing text: M3. Role evaluations: M4.
- macOS, Windows, the desktop app, cloud Codex, web search and MCP Apps calls. Docs and doctor keep calling persistent GM/PM unsupported.
- Any new rule in the engines (item 4 below), and permission profiles written by coven.

## For the owner

1. **Pin the hooks once as root** with the `/etc/codex/requirements.toml` above. Recommended: yes. Without it any project's config can switch the guard off without a message, and doctor keeps saying unsupported. It applies to every user of the machine.
2. **Review coven's hooks in `/hooks` after setup and after each coven update.** Recommended: accept it. Until the review after an update, Codex refuses every tool call. The alternative is that updates switch the guard off in silence.
3. **Store writes from Codex ask for an approval each time.** Recommended: keep it. Adding the store and its `.git` to `writable_roots` removes the question, and also removes the sandbox's protection from restricted sessions.
4. **Two new rules in the shared engines:** refuse `codex` to a restricted session, as `claude` is refused today, and refuse reads of the runtimes' login files. Recommended: yes, as one PR of its own before M3. They also change Claude Code and OpenCode, so they are not part of this plan. Until then both are listed gaps; in `workspace-write` a nested `codex` has no network.

## Open questions

| Question | What depends on it |
|---|---|
| Does the TUI behave as `codex exec` did: startup warning, `/hooks`, `systemMessage`? | The wording of the README and doctor. Step 5 of Task 7. |
| Does `/clear` after a resume without the variable start a plain thread? | Whether a restricted session can lose its limits that way. A listed gap until Task 7 answers it. |
| Does the real shared daemon drop the role, as the explicit app-server did? | The `--no-daemon` advice. It is safe either way. |
| Will `onFailure`, trust of plugin files and the transcript's first line stay as they are? `onFailure` is not on the hooks page. | The whole guard. The probe cases of PR 1 fail when one changes; run them for each new Codex version. |
