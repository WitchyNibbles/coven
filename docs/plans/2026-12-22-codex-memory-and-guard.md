# Codex memory and guard Implementation Plan (M2)

> **For agentic workers:** REQUIRED SUB-SKILL: Use coven:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Codex session starts with coven's shared memory, and each tool call that Codex shows to a hook is judged by coven's existing guard before it runs.

**Architecture:** Coven's Codex plugin ships byte-identical copies of the engines in `hooks/`, plus one adapter that turns a Codex call into the payloads they read. A plugin hook can be skipped, so guarded production rests on a second, root-owned copy that `/etc/codex/requirements.toml` makes mandatory. The owner installs it with a command coven prints; `coven codex doctor` checks both.

**Tech Stack:** Python 3.12+ standard library, `sh`, Codex CLI 0.179.0 hooks and `codex app-server`.

**Spec:** [docs/specs/2026-12-20-codex-support-design.md](../specs/2026-12-20-codex-support-design.md), milestone M2. Evidence: [the 2026-12-22 section of the capability report](../research/2026-12-20-codex-native-capabilities.md#hooks-trust-and-identity-for-the-guard-m2), called "the report" below.

## Global Constraints

- Python 3.12+, standard library only. `ruff` and `mypy` strict, no suppressions, no weakened rules, never `--no-verify`.
- Checks run as `python3 .coven/check.py fast <test paths>`; `full` only before a PR.
- Claude Code and OpenCode behave as before. No engine in `hooks/` changes, except in PR 4. In PR 3 the launcher `hooks/fail-closed.sh` gains a branch for the Codex gate, and every existing hook behaves as before.
- No test and no CI job starts a model or needs Codex installed. What needs the CLI is a probe case that a person runs, in a scratch home, against the scripted provider.
- Setup never trusts a hook for the user, and never writes `config.toml`, `hooks.json`, a rules file or `/etc/codex` itself.
- No customer data, real hosts or secrets in tests and docs. No dollar amounts. Plain English.
- Commits carry no `Co-Authored-By` and no "Generated with" line.

## What M2 gives

| Session | Gets |
|---|---|
| Plain Codex session | The memory block at start, `coven memory search`, and `coven memory save` and `sync` without a prompt, once the owner has added a rules file. The secrets check, and the targets and approvals of the production guard |
| Restricted session: a person starts `COVEN_SESSION_ROLE=pm codex --no-daemon` (or `codex exec`) | The same, plus a project manager's limits: no writes to the store, coven's config, the Codex home or its own role record, and no forced push. Until PR 4 it can still switch its hooks off through `codex` itself |
| Their children, at any depth | The limits of the main thread, whose `session_id` a child's hooks carry |
| Resume or fork of a restricted session | Still restricted, also when the role variable is gone |

Undo removes the plugin hooks and prints how to remove the managed copy and the rules file. Codex's trust entries and coven's role records stay; they do nothing without the hooks.

## Decisions and the evidence for them

Every reason was seen in a run described in the report.

| Decision | Why |
|---|---|
| Hooks ship in coven's plugin, not in `$CODEX_HOME/hooks.json`. The renderer commits copies of the engines in `codex/content`. | Trust of a plugin hook covers every file of the installed copy. Trust of a `hooks.json` hook covers only its command line. |
| `PreToolUse` has `"onFailure": "block"`; `SessionStart` does not. | By default a failed hook lets the call run. `block` on `SessionStart` ends the session without a message. |
| Not guarded until reviewed: at the first install, and for each release that adds a hook. | An added hook is `untrusted` and skipped. A reviewed one whose files change is `modified`, and refuses every call. Between undo and setup there is no hook. |
| Guarded production rests on a managed hook. | It needs no plugin and no review, and held against a project that switches everything off, `--disable hooks` and `--ignore-user-config`. Pinned features alone did not. Both hooks run, side by side, which adds about 0.2 s to a run. |
| Beside it, the file pins `hooks = true` and `unified_exec_tty = false`. | Without the first, `--disable hooks` skips the managed hook too. Without the second, text typed into a terminal runs unseen. |
| One command, `coven memory save`, writes the store. A rules file lets it and `sync` out of the sandbox; the store is no writable root. | With the store as a root, a script in a restricted session deleted `systems/guard.json`, which switches off a guard without the latch, and a resume opened the folder again. Git also needs `.git` open, hooks and config included. With a rule for `git commit`, a plain session approved its own production command. |

**What coven may claim.** Of the plugin hook doctor always says "active, but it can be skipped", and how: a flag or a profile, a trusted project's config, the plugin removed, a missing review, text typed into a terminal, a session open since before the review. The managed hook closes all but the last. With it, doctor says "best effort": coven's config, store, approvals and role records stay the user's files, as in Claude Code.

**Where Codex runs something other than what the hook saw.** The adapter translates names and paths (Task 5). Two cases it cannot, so doctor names them: another `PreToolUse` hook can rewrite a call after coven judged it, and `shell_environment_policy` can give a command another `HOME` or other variables than the hook has.

**Writing the store without a prompt changes nothing for guarded production.** `save` writes entries under `user/` and `projects/`, never `approvals/`, `systems/`, `user/prod-*.md`, `user/coven-autonomy*.md` or a project's `*-state.md`. The guard still refuses a production command without a live committed approval, and `coven approve` on Codex needs the user's yes, or another terminal. In a restricted session and its children the sandbox stops a script, `save` refuses a set role, and after PR 4 the guard refuses `save` also when the variable is gone. Four ways stay open, and coven names them: `danger-full-access` (docs), a rule of the user or of a trusted project that lets an interpreter out of the sandbox (doctor), a `bash` that a session can choose and that Codex then starts hooks and allowed commands with (doctor, Task 4), and a program that a shell startup file or another hook of the user names without a path (doctor in part, and docs, Task 4).

**What the spec wants and only PR 4 delivers.** As `pm`, the engines allow `codex exec --disable hooks`, `codex features disable hooks`, `codex plugin remove`, `codex plugin marketplace remove`, `codex mcp add`, `codex queue` and a write to a project's `.codex/config.toml`; in any session, a read of `$CODEX_HOME/auth.json`.

## Review Focus

1. **A failure that lets a call through**: bad payload, missing engine, an engine that raises, prints or exits. Task 5.
2. **A name or path the adapter reads differently from Codex**: `~`, `$VAR`, `..`, links, odd blanks, MCP names. Task 5.
3. **Doctor promising more than holds**: an old or user-writable managed copy, a missing pin. Tasks 4 and 6.
4. **A thread with no role record** gets a manager's limits. Task 7.
5. **Bytecode** in the installed plugin is not a change. Task 3.
6. **The rules file letting out more than two commands**, or a program that is only called `coven`. Tasks 3a and 4.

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

Wire format, one JSON object per line: `{"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "coven", "title": "Coven", "version": <coven's>}, "capabilities": {"experimentalApi": true}}}`, then the notification `{"method": "initialized"}`, then the calls. An answer has the same `id` and `result` or `error`; the rest of stdout is skipped. stdin stays open until the last answer, or the server drops the request. `timeout` covers the whole block.

- [ ] **Step 1: Write the failing tests.** The server is a Python script in `tmp_path`, passed as `argv`.
  - `test_a_call_returns_its_result`: the fake sends a notification first; `call("hooks/list", {"cwds": ["/w"]}) == {"data": []}`.
  - `test_stdin_stays_open_until_the_answer`: the fake gives no answer after end of file on stdin.
  - `test_an_error_answer_names_the_method`: `pytest.raises(AppServerError, match="hooks/list")`.
  - `test_a_server_that_exits_or_stays_silent_is_an_error`: two fakes, `timeout=1`.
  - `test_no_process_is_left`: neither the fake nor the sleeping child it starts exists after the block.
- [ ] **Step 2: Run** `python3 .coven/check.py fast tests/codex/test_app_server.py`. Expected: import error.
- [ ] **Step 3: Implement** and run it again. Expected: pass. `AppServerError` never holds the server's raw output, which may show unrelated config.
- [ ] **Step 4: Commit** `feat(codex): add a small app-server client`.

**A reviewer should try:** a server that ignores SIGTERM, half a line and then silence, a wrong `id`.

### Task 2: probe cases

**Files:** Modify `codex/probes/native_runtime.py`, `native_provider.py`, `native_checks.py`, `codex/probes/README.md`. Test: `tests/codex/test_native_probe.py`.

**Interfaces:**
- Consumes: `app_server` from Task 1; `scratch_session`, `tool_script`, `CASES`.
- Produces: `scratch_plugin(session: Session, source: Path) -> None` (marketplace add, plugin add) and `trust_hooks(session: Session) -> None`, which reads `hooks/list` and writes each `currentHash` through `config/batchWrite` (`keyPath` `hooks.state`, `mergeStrategy` `upsert`). It raises `ProbeError` when `CODEX_HOME` is outside the scratch folder.

| Case | PASS means |
|---|---|
| `hook-crash-default` | NOT BLOCKED: a hook that exits 1 let the command run |
| `hook-crash-block`, `hook-timeout-block`, `hook-badjson-block` | `onFailure: "block"` blocked it |
| `hook-stray-line` | after a line on stdout, exit 2 with a reason blocked and a JSON denial did not |
| `plugin-trusted`, `plugin-changed` | the reviewed hook denied the call; after an edit of another plugin file the call was refused |
| `plugin-added-hook`, `plugin-project-off`, `plugin-open-session` | NOT BLOCKED: a hook the next release added; a plugin that a trusted project's config disabled; an app-server thread opened before the review |
| `terminal-unseen` | NOT SEEN: `write_stdin` ran a command and no hook saw it |
| `rewrite-unseen`, `policy-unseen` | NOT SEEN: another hook's `updatedInput` ran; `shell_environment_policy` changed `HOME` for the command only |
| `sandbox-protects` | in `workspace-write`, with `/tmp` excluded, the shell could not write the store, coven's config, the Codex home or the project's `.codex` |
| `fork-identity` | the fork has a new `session_id`, and the transcript's first line names the parent |

- [ ] **Step 1: Write failing unit tests** for each new `verify_*`, with a recorded-shape input that passes and one that fails, and `test_trust_is_refused_outside_the_scratch_home`.
- [ ] **Step 2: Implement.** Only plugin cases set `plugins = true` and accept the refused requests to `github.com`, `api.github.com` and `chatgpt.com` that plugins cause.
- [ ] **Step 3: Run** `python3 .coven/check.py fast tests/codex`, then the probe itself. Expected: 27/27 cases. Put the probe's output in the PR.
- [ ] **Step 4: Commit** `test(codex): probe what a Codex hook sees and what skips it`.

**A reviewer should try:** making each case pass with the hook removed. Every "blocked" case needs an allowing twin.

---

## PR 2: shared memory

A user gets the memory block at session start, the shared-memory skill, store writes without a prompt, and a doctor that says whether Codex runs the hook.

### Task 3a: `coven memory save`

**Files:** Create `src/coven/memory/save.py`, `tests/memory/test_save.py`. Modify `src/coven/memory/__init__.py`, `store.py`, `README.md`, `CHANGELOG.md`.

**Interfaces:**
- Consumes: `store.git`, `store._commit` (public as `commit` from now on), `entries.NOT_ENTRIES`, `CovenError`.
- Produces: `coven memory save <entry> (--from <file> | --delete) -m <message>` and `def save(store: Path, entry: str, source: Path | None, message: str, environ: Mapping[str, str]) -> None`; `source=None` deletes.

It runs outside the sandbox and without a prompt, so it does one thing: write or delete one entry and commit it with the indexes. `<entry>` is `user/<name>.md` or `projects/<key>/<name>.md`, and no name of `NOT_ENTRIES`. It writes and deletes nothing that decides production approvals: no `systems/` entry, no `user/prod-*.md`, no `user/coven-autonomy*.md` and no `projects/<key>/*-state.md` (in any case); the general manager writes those. The Claude Code skill keeps its `git` commands.

- [ ] **Step 1: Write the failing tests.**
  - `test_save_commits_the_entry_and_its_index`, for a new, a changed and a deleted entry; the tree is clean afterwards.
  - `test_only_entries_are_written`: refused for `approvals/a.json`, `approvals/a.md`, `systems/guard.json`, `systems/shop.md`, `systems/defects.md`, `user/prod-deploy.md`, `user/coven-autonomy-policy.md`, `projects/shop/shop-state.md`, `user/INDEX.md`, `.git/x.md`, `../x.md`, `user/../approvals/a.md` and an absolute path.
  - `test_a_link_in_the_store_is_refused`: the entry, and its folder, are links that lead outside.
  - `test_a_session_with_a_role_is_refused`, also for an empty role.
  - `test_a_refused_commit_leaves_the_store_as_it_was`: a token in the text; a new and a changed entry.
  - `test_other_staged_changes_are_refused`: a staged `approvals/a.json` does not travel along.
  - `test_the_source_is_a_small_text_file`: a folder, a FIFO, bytes that are not UTF-8, more than 64 KiB, and no `name` or `description` are refused.
- [ ] **Step 2: Run** `python3 .coven/check.py fast tests/memory`; these fail. Implement and run it again: pass.
- [ ] **Step 3: Commit** `feat(memory): save one entry with one command`.

**A reviewer should try:** an argument that makes it write, stage or run anything but the entry; a message that starts with `-`.

### Task 3: ship the session hook and the memory skill

**Files:** Modify `src/coven/codex/content.py`, `src/coven/codex/setup.py` (`_tree_digest`), `codex/content/**` (rendered). Test: `tests/codex/test_content.py`, `tests/codex/test_setup.py`.

**Interfaces:**
- Produces, in `content.py`: `HOOK_FILES: Final[tuple[str, ...]]`, first `("fail-closed.sh", "hook_support.py", "hooklog.py", "launch.py", "memory_context.py", "project_key.py")`; `HOOKS: Final = Path("hooks/hooks.json")`; `"shared-memory"` in `SKILLS`; `"hooks": "./hooks/hooks.json"` in the manifest.

`hooks/hooks.json`, exactly:

```json
{"hooks": {"SessionStart": [{"hooks": [{
  "type": "command",
  "command": "/usr/bin/env PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin /bin/sh \"${PLUGIN_ROOT}/hooks/fail-closed.sh\" \"${PLUGIN_ROOT}/hooks/memory_context.py\"",
  "timeout": 30,
  "additionalContextLimit": 0
}]}]}}
```

The `PATH` is `pinned.PINNED_PATH` (Task 4): a hook runs outside the sandbox, so `sh` and all it runs come from system folders. Every hook command of coven starts this way, and a test refuses one that does not.

The limit is 0 because `memory_context.py` already stops at 8,000 characters. The skill text changes with `_replace`: `/coven:setup` becomes `coven setup`; the sentence about `coven:manager` and "the Read tool" get Codex wording. `git rm` and the `git` commands of "One commit per change" give way to: "Write the entry to a file in the project or the temporary folder. Run `coven memory save projects/<key>/<name>.md --from <file> -m 'memory: add <slug>'`, or `--delete` instead of `--from <file>`, and then `coven memory sync`. Keep each command plain: no `cd`, variable, pipe or redirect, or Codex runs it in the sandbox, where the store is read-only. If it still fails there, ask for approval to run it outside."

- [ ] **Step 1: Write the failing tests.**
  - `test_hook_files_are_byte_identical_copies`: for each name in `HOOK_FILES`, the rendered bytes equal `REPO / "hooks" / name`.
  - `test_the_session_hook_runs_from_the_package_alone`: from a copy in `tmp_path`, run the command of `hooks.json` with `sh -c`, `PLUGIN_ROOT`, a recorded payload and a store in the test's home; `additionalContext` holds the index line.
  - `test_the_codex_skill_writes_only_through_save`: the rendered skill names `coven memory save` and holds no `git -C` and no `git rm`.
  - `test_session_hooks_never_block`: no `SessionStart` handler has `onFailure`.
  - `test_bytecode_in_the_cache_is_not_a_change`: with `hooks/__pycache__/launch.cpython-312.pyc` in the cache, doctor returns 0 and undo removes the cache. `test_any_other_new_file_in_the_cache_is_a_change` covers a `.py` file and a symlink inside `__pycache__`.
- [ ] **Step 2: Run** `python3 .coven/check.py fast tests/codex`; these fail. Implement, render with `uv run python -m coven.codex.content`, and run it again: pass, drift test included. `_tree_digest` skips regular `*.pyc` files directly inside a real `__pycache__` folder and nothing else.
- [ ] **Step 3: Commit** `feat(codex): give Codex sessions the shared memory`.

**A reviewer should try:** a symlink named `__pycache__`, a payload with no `cwd`, no store at all.

### Task 4: doctor and setup report the hooks and the rules file

**Files:** Create `src/coven/codex/hook_state.py`, `src/coven/codex/store_rules.py`. Modify `src/coven/codex/setup.py`, `src/coven/doctor.py`, `codex/probes/native_runtime.py`, `codex/README.md`, `docs/known-gaps.md`, `CHANGELOG.md`. Test: `tests/codex/test_hook_state.py`, `tests/codex/test_store_rules.py`, `tests/codex/test_setup.py`.

**Interfaces:**
- Consumes: `app_server`; `PLUGIN`, `HOOKS`. `doctor.PYTHON_MINIMUM`; `store_rules.python_problem` checks the `python3` of the pinned `PATH` itself, and `doctor._python` stays private.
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
| key absent | `<event>: Codex does not list this hook in <folder>; hooks or plugins are switched off there, or Codex could not load it` |
| `enabled: false` | `<event>: switched off in the Codex config` |
| `untrusted` | `<event>: not reviewed, so Codex skips it; open codex, run /hooks and review coven's hooks` |
| `modified` | `<event>: changed since you reviewed it; review it again with /hooks` |
| `trusted` or `managed` | nothing |
| any other status | `<event>: unknown trust status '<status>'` |

**The rules file.** Setup and doctor print this text for `<CODEX_HOME>/rules/coven.rules`, and that Codex reads it at its next start. `<coven>` is an absolute path: the shim `settings.shim_file()` when it is there, else the `coven` on `PATH`. The rule names one command line, not `coven`: a bare name lets the session's `PATH` pick the program, and `bin/coven` takes `python3`, `git` and `gh` from `PATH` too. The `PATH` value is one constant, so that a session and doctor build the same line.

```python
prefix_rule(pattern = ["/usr/bin/env", "PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", "<coven>", "memory", ["save", "sync"]], decision = "allow")
```

`coven memory save` and `sync`, when the store is read-only to them, change nothing, exit 1 and print the start of that line, and the Codex text of the memory skill says to run it with the same arguments.

`store_rules.py` has `rules_text(coven: Path) -> str` and `report(home: Path, folder: Path, coven: Path | None) -> tuple[list[str], bool]`, the lines and whether doctor fails; `shell_problem(home: Path, folder: Path) -> str | None` is the line of the `bash` check below. It asks `codex execpolicy check --resolve-host-executables --rules <file> … -- <command>`, with every `*.rules` file of `<home>/rules` and of `.codex/rules` in `<folder>` and its parents up to the repo's root. The answer is JSON; `decision` is missing when no rule matches, and the strictest rule wins. The pinned line below is `/usr/bin/env PATH=… <coven>`.

| Asked | Doctor prints |
|---|---|
| `coven memory save x`, `/nonexistent/coven memory save x`, `coven approve x`, or the pinned line with `approve x`: `allow` | `Store writes: the rules let more than coven's two memory commands out of the sandbox`, and the text; exit 1 |
| the pinned line with `memory save x`: `allow`, and `<coven>`, or the clone its shim starts, is where a session in this folder can write | a rule lets a program that Codex can change run outside the sandbox; exit 1, no text |
| `<coven>` missing or changeable, not allowed | `Store writes: no rule for <coven>, which Codex could change`; from the home folder, say to run it from a project folder |
| the first `python3` of the pinned folders older than 3.12, or none there, or no `git` there | no text; which is missing and in which folders it was looked for; not a failure |
| the pinned line with `memory save x`: `allow` | `Store writes: without asking` |
| the same: anything else | `Store writes: Codex asks or refuses`, the text and where it goes; not a failure |
| `python3 x`, `bash x`, `sh x` or `node x`: `allow` | `a rule lets <names> run outside the sandbox in <folder>; the guard cannot see what a script does` |

**The `bash` check.** Codex runs every reviewed hook, coven's included, and every command a rule allows outside the sandbox. coven's hook commands and the rule's line start with the pinned `PATH`, so what a session could still choose of them is the shell that starts them: the login shell when that is bash, zsh or sh, else the first `bash` on Codex's `PATH` (0.179.0, `shell-command/src/shell_detect.rs`). A command that names another shell from `PATH` gets no release from a rule (`core/src/exec_policy/executable_identity.rs`). A session that can write the login shell, or a `PATH` folder in front of that `bash`, can then run code outside the sandbox in the next session. The rule's line is by default run by a login shell, which reads the profile files, zsh reads `~/.zshenv` for every command, and the user's other reviewed hooks run with Codex's `PATH`: a program one of these names without a path comes from that `PATH`, so the folders are walked for every login shell. coven's plugin is installed whenever doctor or setup get this far, so both make the check, with or without a rule. They print one line that starts `Outside the sandbox:`, and doctor exits 1. It names what can be changed and the way out: a login shell no session can change, or, for a `PATH` folder, a terminal whose `PATH` has that folder after the first folder that holds `bash`, or not at all. From the home folder, for a folder of it, the line also says to run it from a project folder.

Doctor checks the `PATH` folders up to the first one that holds `bash`, for the terminal you run it in; it does not see a program that `PATH` finds only in a later folder, or what your startup files themselves run.

The hook's `python3` is the first one in the pinned folders, so that is the one doctor checks; with none there, or an old one, it says that the hook skips the memory block until the first one there is 3.12 or later.

Undo prints `rm <CODEX_HOME>/rules/coven.rules` when that file exists.

- [ ] **Step 1: Write the failing tests.** One per table row for `problems`, plus:
  - `test_a_project_that_turns_hooks_off_is_named`: only the home lists the hook; one problem, and it names the project folder.
  - `test_doctor_fails_until_the_hooks_are_reviewed`, with the `/hooks` line on stdout; `test_doctor_fails_when_codex_does_not_answer`; `test_doctor_fails_without_a_new_enough_python3_in_the_pinned_folders`, the one the hook runs.
  - One per row of the rules table, with `codex` replaced by a script that records its arguments; a file that does not parse is named and fails; `test_setup_and_undo_leave_the_rules_folder_alone`.
  - `test_setup_says_the_hooks_need_a_review`, and `test_setup_writes_no_trust`: coven leaves `config.toml` as it was.
- [ ] **Step 2: Run** `python3 .coven/check.py fast tests/codex tests/test_doctor.py`; these fail. Implement. Doctor prints `Shared memory: active in sessions started from now on`, or `Shared memory: not active` and the problems. The last line stays `Guarded production and persistent GM/PM: unsupported`. Extend `FakeCodex` with the hook list; tests replace `hook_state.app_server`.
- [ ] **Step 3: Update the docs:** a hook does nothing until its review; open sessions stay as they were; undo leaves Codex's trust entries; what the rules file allows, that without it a store write asks or fails, and that a rule for an interpreter lets a script write the store in any session. Add the probe case `store-save`: with the printed text a session saves an entry and syncs by the line the read-only store names, while a patch, a script, `./coven`, and a `coven`, `python3` and `git` planted first on `PATH` cannot write the store; without the text nothing is saved. A `bash` planted first on `PATH` does what the login shell decides: it stays out with a bash, zsh or sh login shell and writes the store with fish. Run `python3 .coven/check.py fast tests/codex tests/test_doctor.py tests/test_cli.py tests/test_privacy.py tests/test_readme.py`. Expected: pass. Commit `feat(codex): report whether Codex runs coven's hooks`.

**A reviewer should try:** a second rules file that widens the first, a `hooks/list` answer with missing fields, two folders that are the same, a Codex home path with a symlink.

---

## PR 3: the guard

A user gets the secrets check and the production guard on every call Codex shows to a hook, and a managed copy that sessions cannot switch off.

### Task 5: the tool gate

**Files:** Create `hooks/codex_tool_gate.py`, `tests/hooks/test_codex_tool_gate.py`. Modify `hooks/fail-closed.sh`, `src/coven/codex/content.py`, `codex/content/**`, `codex/probes/native_runtime.py`. Test also: `tests/hooks/test_fail_closed.py`, `tests/codex/test_content.py`.

**Interfaces:**
- Consumes: `deny_secrets.main()` and `prod_guard_gate.main()` (payload on `sys.stdin`), `pm_permissions.main(argv)`: 0 allows, 2 refuses with the reason on stderr. From `prod_guard`: `read_config()`, `off_reason(config)`, `load_targets(store)`, `explain(payload, store, role, now)`.
- Produces:
  ```python
  type Engine = Literal["deny_secrets", "pm_permissions", "prod_guard"]
  class UnreadableCallError(Exception): ...
  def patch_paths(text: str) -> list[str]
  def written(path: str, cwd: str) -> tuple[str, ...]
  def same_tool(call: str, committed: str) -> bool
  def committed_names(call: str) -> tuple[str, ...]
  def checks(payload: Mapping[str, object]) -> list[tuple[Engine, dict[str, object]]]
  def main() -> int  # 0 allows, 2 refuses with the reason on stderr; stdout stays empty
  ```

| `tool_name` | Payload judged | Engines, as in Claude Code |
|---|---|---|
| `Bash` | as it is | all three (`pm_permissions` with `--pre-tool-use`) |
| `apply_patch` | an `Edit` for each `written` form of each path | `deny_secrets`, `prod_guard` |
| `view_image` | a `Read` for each `written` form of `path` | `deny_secrets`, `prod_guard` |
| `mcp__*` | as it is, and under each of `committed_names` | `prod_guard` |
| anything else | as it is | `prod_guard` |

**Paths.** Codex takes `~` and `$VAR` as plain names and collapses `..` as text before it follows links; the guard expands first. `written` gives `os.path.normpath(os.path.join(cwd, path))`, and its `realpath` when that differs (a link can itself be named `$HOME`). Codex also drops a tab, CR or LF anywhere inside the path of `apply_patch` and `view_image` (`t<tab>ab.txt` is the file `tab.txt`), so a path or a `cwd` with a character below U+0020 or U+007F raises `UnreadableCallError`.

**Patch headers.** Split on `\n` only, `str.strip()` the line, match `*** Add File: `, `*** Update File: `, `*** Delete File: ` or `*** Move to: `, and keep the rest as it is, a second blank included. A header line with a character below U+0020 or U+007F, other than ` \t\r\v\f` at its ends, raises `UnreadableCallError`: Codex drops a lone `\r` or tab, and keeps the U+001C to U+001F that `str.strip()` removes. So does a patch without a path.

**Patches in a shell command.** After `cd x;` Codex raises `Bash` alone, and the guard reads the patch as shell text. So a header line there raises `UnreadableCallError`, "use the apply_patch tool", unless its path has only letters, digits and `_./@%+-` and no `..` part. A quote or a bracket in a link's name hides the link from the guard, as a blank does. A command that runs `apply_patch` (or `applypatch`, or any program with the first argument `--codex-run-as-apply-patch`: the names in the 0.179.0 source) must also hold at least one header, and every header marker in its text must stand at the start of a line; otherwise it raises the same error, with or without a role. `prod_guard.programs` gives the words a command may run, through wrappers, pipes, `xargs` and strings for a shell, so `rg apply_patch src` passes.

**MCP names.** Codex turns all but ASCII letters, digits and `_` into `_`. When names collapse into one, or pass 128 characters, it adds `_` and 12 hex digits to the tool or the server, and cuts. `same_tool` splits both names at anything but ASCII letters and digits, drops words of 12 hex digits and the `mcp` in front (Codex adds no second `mcp__` to a server that has one) and compares the rest. From 120 characters on, the call may also be a prefix, less a last word of up to 11 hex digits: the cut can fall inside a hash. `committed_names` gives the other matching tools of guard.json, and none when the store cannot be read: the engine then refuses by itself.

**Two passes.** The first judges the call as written, in the hook's own environment. With a role set and the guard on, the second is `explain(...).restricted`, with `CLAUDE_CONFIG_DIR` set to `CODEX_HOME` (default `~/.codex`) and the word `CODEX_HOME` in a Bash command renamed to it. It judges a Bash command once more with the folder name of the Codex home written as `.claude`: in the code of a program the guard looks for that name next to a lookup of the home folder. All must allow. A refusal by the second names the Codex home. The second ignores targets: their approvals name the command as written.

**Engines** run in this process, each with its own `sys.stdin`, `sys.argv`, stdout and stderr, restored afterwards; stdout is dropped. The first refusal ends the run. An exception, `SystemExit` included, or another exit code refuses with `coven: could not check this call (<cause>); blocking`; exit 2 without a reason gets one. The gate prints no JSON, because one stray line before it lets the call run. Exit 2 blocks even after output from before `main`.

The `PreToolUse` entry has no matcher, the same `/usr/bin/env PATH=… /bin/sh … fail-closed.sh … codex_tool_gate.py` form, `"timeout": 60` and `"onFailure": "block"`. `HOOK_FILES` gains `codex_tool_gate.py`, `deny_secrets.py`, `guard_config.py`, `pm_permissions.py`, `prod_guard.py`, `prod_guard_gate.py`, `shell_words.py` and `wrapper_commands.py`. The gate puts the real path of its folder on `sys.path`: `-I` leaves it out, and an update can swap the folder during a call. In `fail-closed.sh`, `codex-tool-gate` joins the branch that refuses every call under an old `python3`.

- [ ] **Step 1: Write the failing tests** with `run_hook`, a committed store whose targets are `db.example.internal` and the tool `mcp__prod-db__run-query`, and a payload factory with `session_id`, `transcript_path`, `cwd`, `hook_event_name`, `permission_mode`, `tool_name`, `tool_input` and `tool_use_id`.
  - `patch_paths`: one file, `Update` with `Move to`, two files, CRLF, a heredoc wrapper; `\v`, `\f`, U+0085, U+00A0 and U+2028 before the header, and the last three inside a name; two blanks after the colon. Refused: `\r` or U+001C in a name, U+001C at its end, no header.
  - Plain session: refused for the target command, a patch of an env file, `view_image` of one. Allowed for `echo fine`, a patch of `src/a.py` or `routes/$id.tsx`, and one whose added text mentions `.env.example`.
  - MCP: refused as `mcp__prod_db__run_query`, also with a hash on the tool or the server; for a committed `mcp__a.b__t`; and for two committed names that collapse into one. An approval of the committed form passes. `mcp__prod_db__run_queries` is allowed.
  - Approvals: the exact command passes, an expired one does not, and one for `CLAUDE_CONFIG_DIR=/x psql …` does not cover `CODEX_HOME=/x psql …`.
  - With `COVEN_SESSION_ROLE=pm` in `~/proj`, refused: patches of `~/../../coven-memory/user/x.md`, `$HOME/../../coven-memory/user/x.md`, `~/../../.config/coven/config.json` and `~/../../.codex/config.toml`; shell patches of the last one, of `../my dir/../.codex/config.toml`, of `link/../../.codex/config.toml` with `link` to a deep folder, and through a link named `a"b` to the Codex home; a patch through a link into the store, also one named `$HOME`; `echo x > ${CODEX_HOME}/config.toml`; the user's own `CLAUDE_CONFIG_DIR/settings.json`; a write to `~/.config/coven/codex-threads/x`; `git -C . push --force origin main`. Allowed: `coven memory search word`, a shell patch of `src/a.py`, and an approved `CODEX_HOME=/y psql …`.
  - `test_every_failure_refuses_with_a_reason`: empty stdin, `[]`, no `tool_name`, a `command` that is a list, a missing `prod_guard.py`, and engines that exit 1, exit 2 with empty stderr, raise, or raise `SystemExit(0)`. `test_an_engine_that_prints_changes_nothing`: stdout stays empty and the refusal stands.
  - `test_old_python_refuses_every_codex_call`; in `test_content.py`, `PreToolUse` has `onFailure: block` and no `matcher`, and its command refuses the target from a copy of the package alone.
- [ ] **Step 2: Run** `python3 .coven/check.py fast tests/hooks/test_codex_tool_gate.py tests/hooks/test_fail_closed.py tests/codex`; these fail. Implement, render and run it again: pass.
- [ ] **Step 3: Add probe cases** `mcp-names` and `patch-paths` (what Codex does against `same_tool` and `written`), and `guard-target`, `guard-allow`, `guard-pm-store` with the real `codex/content`. Commit `feat(codex): run the production guard on Codex tool calls`.

**A reviewer should try:** a call allowed without being judged; a path or name read differently from Codex; an engine that sees the stdin or environment of the one before.

### Task 6: the managed copy, and what doctor says

**Files:** Create `src/coven/codex/managed.py`, `tests/codex/test_managed.py`. Modify `src/coven/codex/hook_state.py`, `setup.py`, `codex/probes/native_runtime.py`, `codex/README.md`, `docs/known-gaps.md`, `CHANGELOG.md`. Test also: `tests/codex/test_hook_state.py`, `tests/codex/test_setup.py`.

`managed.REQUIREMENTS` is this text:

```toml
[features]
hooks = true
unified_exec_tty = false
[hooks]
managed_dir = "/etc/codex/coven"
[[hooks.PreToolUse]]
[[hooks.PreToolUse.hooks]]
type = "command"
command = "/usr/bin/env PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin /usr/bin/python3 -I /etc/codex/coven/codex_tool_gate.py"
timeout = 60
onFailure = "block"
```

Doctor prints this command, and coven never runs it. `<names>` are the `.py` files of `HOOK_FILES`; `<package>`, the last argument and quoted, is `codex/content/plugins/coven` of the coven that runs, and so are the hashes. Neither comes from the plugin cache.

```sh
sudo sh -euc '
umask 022
mkdir -p /etc/codex
old=$(readlink /etc/codex/coven || true)
for d in /etc/codex/coven.??????; do [ "$d" = "$old" ] || rm -rf "$d"; done
new=$(mktemp -d /etc/codex/coven.XXXXXX)
cd $new
for f in <names>; do install -m 644 "$1/hooks/$f" .; done
sha256sum --quiet --strict -c <<END
<sha256>  <name>
END
cat >requirements.toml <<END
<the text above>
END
/usr/bin/python3 -I -m compileall -q .
chmod 755 .
ln -sfn $new /etc/codex/coven.next
mv -T /etc/codex/coven.next /etc/codex/coven
mv requirements.toml /etc/codex
' sh <package>
```

It stops at the first failure and leaves the live copy alone. `coven` is a link, so an update swaps it in one step; the folder it replaces stays until the next update, for calls that still read it. `requirements.toml` goes last, because without the folder it blocks every call. When that file exists with another text, doctor leaves out the `cat` and the last `mv`, prints the text to merge, and warns that a file that does not parse stops Codex for every user. To remove the copy: `sudo rm /etc/codex/requirements.toml`, or coven's lines in it, and only then `sudo rm -r /etc/codex/coven /etc/codex/coven.*`.

**Interfaces:**
- `managed.py`: `REQUIREMENTS: Final[str]`, `python_problem() -> str | None`, `install_command(package: Path, *, write_file: bool) -> str`, `removal_commands() -> list[str]`, `problems(requirements: Mapping[str, object] | None, package: Path, root: Path = Path("/etc/codex")) -> list[str]`.
- `HookState` gains `requirements` (`configRequirements/read` at `requirements`, null without the file; the handler is in `hooks.PreToolUse[].hooks[]` with `command`, `timeoutSec` and `onFailure`), `rewriters: Mapping[Path, tuple[str, ...]]` (keys of enabled `PreToolUse` hooks, `trusted` or `managed`, that are not coven's) and `variables: Mapping[Path, tuple[str, ...]]` (names, never values, in `config/read` with `{"cwd": <folder>}` at `config.shell_environment_policy.set`).

`problems` is empty only when Codex reports that handler, `onFailure: block` and no matcher; `featureRequirements` has both pins; the `.py` files are those of `package`, byte for byte, none missing and none extra; and the file, the link, its folder and all it holds, the interpreter and every parent folder belong to root, with nobody else able to write them.

| State | Doctor prints |
|---|---|
| Plugin hook has problems | `Guard hook: not active` and the problems; exit 1 |
| Plugin hook is fine | `Guard hook: active in sessions started from now on, but it can be skipped`, and the ways |
| `/usr/bin/python3` missing or older than 3.12 | that, and no command: it would block every user; `Guarded production: unsupported` |
| No managed copy | `Managed guard hook: not installed`, the command, `Guarded production: unsupported` |
| Managed copy has problems | the problems, the command, `Guarded production: unsupported`; exit 1 |
| Managed copy is right | `Managed guard hook: active in sessions started from now on`, `Guarded production: best effort, see docs/known-gaps.md` |
| `rewriters` or `variables` not empty | `<key> can change a call after coven judged it`; `commands in <folder> get their own <names>` |

New rules hold in an older managed copy only as far as the plugin hook does, hence "unsupported" until the copies match. The last line is `Persistent GM/PM: unsupported`.

- [ ] **Step 1: Write the failing tests:** one per row of the table through `setup.doctor()`; one per condition of `problems`, with the owner check replaced; `test_the_command_builds_what_problems_accepts`, without `sudo` and with `tmp_path` for `/etc/codex`, twice in a row; the same after a changed file, a named file that is a symlink and a missing one (it stops, and the live copy stays), and with an extra file (not copied); `test_no_value_of_a_variable_is_printed`.
- [ ] **Step 2: Implement** and run `python3 .coven/check.py fast tests/codex tests/test_cli.py tests/test_privacy.py tests/test_readme.py`. Expected: pass.
A planted `bash` could also skip a guard hook or answer for it (inferred, not run): the guard on Codex holds only with its hooks started with the pinned `PATH` and while doctor's `bash` check (Task 4) passes, and the probe of this task has that case. With a zsh login shell, what `~/.zshenv` names without a path runs there too. A program planted in a `PATH` folder that a session can write also runs when the user types its name.

- [ ] **Step 3: Add probe cases** that run Codex in a private `/etc` through `bwrap`, and say `SKIPPED` without it: `managed-holds` (a project that switches everything off, `--ignore-user-config`, `--disable hooks`), `managed-failure` (crash, timeout, missing script) and `managed-terminal-off`. A managed copy on the machine would change every other case, so those run in a private `/etc` too; without `bwrap`, the probe stops before any case when `/etc/codex/requirements.toml` exists, with a message that names the file.
- [ ] **Step 4: Rewrite the Codex section of `docs/known-gaps.md`:** the ways to skip the plugin hook; what the managed hook leaves open (older sessions, passwordless `sudo`, another Codex version, a private mount namespace, coven's config and store, the checkout that prints the command); rewriting hooks and shell variables; an MCP server that Codex knows by another name than guard.json, Claude Code's `mcp__plugin_<plugin>_<server>__` included; web search, MCP Apps calls and MCP resources; what PR 4 closes; `danger-full-access`. Setup, README and changelog say "not guarded until reviewed" for the first install and each release that adds a hook; the README, that without `--no-daemon` the TUI can join a daemon that lacks the role and start a plain session without a word. Commit `feat(codex): check the managed guard hook`, with the probe's output in the PR.

**A reviewer should try:** a state where doctor promises too much; a managed copy the user can write to that it accepts.

---

## PR 4: engine rules

The owner said yes on 2026-12-22, for Claude Code and OpenCode too. It lands before PR 5, which advertises restricted sessions, and gets its own short plan:

- A restricted session may run no `codex` command but `codex --version`, the rule `claude` has today.
- It may not write `config.toml` or `hooks.json` in any `.codex` folder, nor anything under `/etc/codex`.
- No session may read `$CODEX_HOME/auth.json` or Claude Code's `.credentials.json`.
- Done in PR 2, where a test asks for it: `memory save` joins `memory sync` in the list of `coven` commands a restricted session may not run. `save` refuses a set role by itself; a session resumed without the variable needs the guard.

---

## PR 5: restricted sessions

A user gets a Codex session that keeps a project manager's limits through children, resume and fork.

### Task 7: the role record

**Files:** Create `hooks/codex_thread.py`, `hooks/codex_session.py`, `tests/hooks/test_codex_session.py`. Modify `hooks/codex_tool_gate.py`, `src/coven/codex/content.py`, `managed.py` and its test, `codex/content/**`, `codex/probes/native_runtime.py`, `codex/README.md`, `docs/known-gaps.md`, `CHANGELOG.md`.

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
  `None` means nothing is known. The file `~/.config/coven/codex-threads/<session_id>`, mode 0600, holds `{"schema": 1, "role": null}` or `{"schema": 1, "role": "pm"}`. A `session_id` that is not a lower-case UUID raises `ThreadError`.

The guard already refuses a restricted session every write in that folder, and the model cannot set `session_id`. `bind` runs at `SessionStart`. "Role" is `COVEN_SESSION_ROLE`; set to any value, even an empty one, it means restricted, as in the guard.

| Record | Role in the environment | `source` | Result |
|---|---|---|---|
| damaged, or another schema | any or none | any | nothing written; `ThreadError` names the file, and every call is refused |
| restricted | any or none | any | the record stays, whatever the role |
| plain or none | set | any | recorded with that role |
| plain | none | any | the record stays |
| none | none | `startup`, `clear` | plain |
| none | none | `fork` | the parent's record; nothing written when it has none or cannot be read |
| none | none | `resume`, anything else | nothing written |

Two processes can resume one thread, so `bind` writes only when the value changes: a plain record through `os.link` from a temporary file, which fails if one appeared meanwhile, a restricted one through `os.replace`. The parent is `payload.forked_from_id` in the first line of the file at `transcript_path`.

`lookup` runs on each call: a restricted record, else the environment's role, else a plain record, else `None`. For `None` the gate runs the engines as `pm` and adds to a refusal: `(coven has no role on record for this session, so a project manager's limits apply; start a new session)`.

`codex_session.py` calls `bind` and prints nothing for a plain session. For a restricted one it prints `additionalContext` and `systemMessage`: `coven: restricted session (role 'pm')`. It is the first handler of the `SessionStart` group. Both new files join `HOOK_FILES`, so the owner renews the managed copy.

`managed.REQUIREMENTS` gains a `[[hooks.SessionStart]]` handler, `/usr/bin/python3 -I /etc/codex/coven/codex_session.py` behind the same `/usr/bin/env PATH=…`, `timeout = 30`, without `onFailure`, and `problems` checks it. Without it, people who have no coven plugin, or start with it switched off, would get a project manager's limits: no `git push origin main`, no `gh pr merge`. It leaves a small record per session in the home of every user of the machine. Where both hooks run they write the same record, and the restricted line shows twice.

- [ ] **Step 1: Write the failing tests:** one per table row, plus:
  - `test_a_child_has_the_limits_of_its_main_thread` (a payload with `agent_id`), and `test_a_resume_without_the_variable_stays_restricted`, the same for a fork: `codex_session.py`, then `codex_tool_gate.py` with a patch into the store.
  - `test_a_thread_without_a_record_gets_a_managers_limits`, with the added sentence; `echo fine` passes.
  - `test_a_plain_user_without_the_plugin_has_no_limits`: in a home without coven, the managed `codex_session.py` and then the gate allow `git push origin main`; without the first it is refused.
  - `test_a_plain_resume_never_overwrites_a_restricted_record`: the restricted record appears between the read and the write.
  - `test_an_id_that_is_a_path_writes_nothing` with `../config.json`, and `test_a_restricted_session_cannot_change_its_record` by shell, by patch and by an MCP tool.
- [ ] **Step 2: Run** `python3 .coven/check.py fast tests/hooks/test_codex_session.py tests/hooks/test_codex_tool_gate.py tests/codex`; these fail. Implement, render and run it again: pass.
- [ ] **Step 3: Add probe cases** `role-child`, `role-resume` and `role-fork` with the real package, the last two without the variable: a patch into the store, `coven memory save` and a script that writes there without naming it are all refused, with the rules file in place. `role-managed`, in a private `/etc` and without the plugin: the record is there before the first call.
- [ ] **Step 4: By hand, with the scripted provider in a scratch home,** open the restricted TUI. Record in the report whether the startup warning, `/hooks` and the `systemMessage` show, and what `source` and `session_id` `/clear` sends.
- [ ] **Step 5: Document** the start command, that a session without the line "coven: restricted session" at its start is not restricted and has to be stopped, `workspace-write` as the sandbox to use, that records are never pruned, and that a thread from before this release has none, so it gets the limits when resumed. Run the docs tests of Task 6 and commit `feat(codex): keep a restricted session restricted`.

**A reviewer should try:** an order of start, resume and fork that turns a restricted thread plain; two hooks writing one record.

---

## Out of scope

The project manager launcher, its approvals prompt and routing text (M3); role evaluations (M4); macOS, Windows, the desktop app, cloud and remote environments; web search and MCP Apps calls.

## For the owner

You answered these on 2026-12-22.

1. **May coven's guard run as a root-owned hook for everyone on this machine? Yes.** You paste a command that `coven codex doctor` prints, now and when it says the copy is old. For every user, Codex can then no longer run commands in an interactive terminal, the secrets check applies, and later, with restricted sessions, each session leaves a small file in the user's home. If the copy breaks or `/usr/bin/python3` becomes older than 3.12, every Codex tool call on the machine is refused until it is repaired.
2. **Will you review coven's hooks in `/hooks`** after setup and each update, and restart open sessions? **Yes.** A new hook guards nothing until its review; a changed one refuses every call.
3. **Should Codex ask you before each write to the shared memory? No.** For that you put a line, which setup prints, into `~/.codex/rules/coven.rules`. It lets one coven command save entries and one sync them. The rule itself gives restricted sessions and approvals for production steps nothing more, and a session's own commands still cannot write the folder. What runs outside the sandbox can: coven's hooks, any other hook you reviewed and that line. coven's own take their programs from system folders. With a login shell such as fish they all start with the `bash` Codex finds on `PATH`, so a session that can write a folder in front of it can get code run outside the sandbox in the next session; `coven codex doctor` fails then. A bash, zsh or sh login shell closes that way, not every way: a program that your shell's startup files or another of your hooks names without a path is still taken from `PATH`. Doctor checks the `PATH` folders up to the first one that holds `bash`, for the terminal you run it in; it does not see a program that `PATH` finds only in a later folder, or what your startup files themselves run. Codex calls these rules experimental: if an update breaks them, Codex asks or refuses again, and doctor says so.
4. **May coven add three rules to the guard that Claude Code and OpenCode also use? Yes, for all three programs.** Restricted sessions can no longer start `codex` or change its hook settings, and no session can read the login files of Codex or Claude Code. The new save command also joins the list of what a restricted session may not run.

## Open questions

| Question | What depends on it |
|---|---|
| Does the TUI behave as `codex exec` did, the rules file included, and does `/clear` after a resume without the variable start a plain thread? | Whether a restricted session can lose its limits. A listed gap until Task 7. |
| Does the real shared daemon drop the role, as the explicit app-server did? | Whether M3 can use the daemon. Until then `--no-daemon` is required. |
