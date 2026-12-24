# Codex engine rules Implementation Plan (M2, PR 4)

> **For agentic workers:** REQUIRED SUB-SKILL: Use coven:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A restricted session cannot switch coven's Codex hooks off through `codex` itself or through Codex's settings, and no session reads the files that hold a Codex or Claude Code login.

**Architecture:** Three rules in the engines that Claude Code, OpenCode and Codex already share. `hooks/prod_guard.py` reads `codex` where it reads `claude`, and gains two protected places. `hooks/deny_secrets.py` gains two secret files. The Codex gate runs the same engines, so it needs no rule of its own.

**Tech Stack:** Python 3.12+ standard library.

**Spec:** [docs/specs/2026-12-20-codex-support-design.md](../specs/2026-12-20-codex-support-design.md), milestone M2, and "PR 4: engine rules" in [the M2 plan](2026-12-22-codex-memory-and-guard.md#pr-4-engine-rules). The owner said yes to the three rules on 2026-12-22, for Claude Code and OpenCode too.

## Global Constraints

- Python 3.12+, standard library only. `ruff` and `mypy` strict, no suppressions, no weakened rules, never `--no-verify`.
- Checks run as `python3 .coven/check.py fast <test paths>`; `full` only before a PR.
- A rule only refuses more. No call that is refused today becomes allowed, and no existing row of `tests/hooks/guard_corpus.py` changes its verdict.
- A plain session (no `COVEN_SESSION_ROLE`) meets only the rule of Task 4. Every refusal text ends the way its neighbour does today.
- After a change in `hooks/`, render the Codex copy with `uv run python -m coven.codex.content` and commit it with the change.
- No test starts a model, needs Codex installed, reads the real `~/.codex` or `~/.claude`, or writes `/etc`. Never run `codex` against the real home, and never `sudo`.
- No customer data, real hosts or secrets in tests and docs. No dollar amounts. Plain English.
- Commits carry no `Co-Authored-By` and no "Generated with" line.

## Review Focus

1. A person's everyday words with `codex` in them (this repo has a folder `codex/`, `coven codex doctor`, `git commit -m 'feat(codex): …'`): allowed, as before.
2. Other projects' `config.toml` and `hooks.json` (`hooks/hooks.json` in this repo, `.streamlit/config.toml`): a write stays allowed.
3. Another project's `auth.json` with no Codex home in the call: a read stays allowed.
4. A Codex home of another name through `CODEX_HOME`, also when a command sets the variable itself or uses its default.
5. A command that reads a login file through `cd`, quotes or the call's own folder: refused.

---

## Task 1: what the review of PR 3 left

Small repairs, no new behaviour.

**Files:**
- Modify: `codex/README.md:327`, `src/coven/codex/setup.py:962`, `src/coven/doctor.py:438`, `docs/plans/2026-12-22-codex-memory-and-guard.md`
- Test: `tests/codex/test_setup.py`

- [ ] **Step 1: Pin two states of doctor** in `tests/codex/test_setup.py`: the `no copy` case of `test_doctor_prints_no_command_that_would_block_every_user` and `test_doctor_prints_the_command_when_there_is_no_managed_copy` call `_set_up_guard()` after `_setup()` and still expect `UNGUARDED`, so that the verdict comes from the missing copy and not from the missing guard. Add `test_a_guard_that_takes_too_long_is_unknown`: with `guard.run_with_deadline` raising its `CovenError`, doctor prints a line that starts with `Production guard: unknown; ` and exits 1. Each must fail when the line it pins is taken out; say in the report how you saw that.
- [ ] **Step 2: Repair the texts and names.** `codex/README.md:327`: "It also leaves the trust entries" becomes "Undo also leaves the trust entries". `setup.py:962`: the local `guard` hides the imported module; name it `guard_lines`. `doctor.py`: `GuardSwitch.config: Any` gets the type its uses need (a `Protocol` with the attributes that are read), or `object` when nothing reads one. The M2 plan's line about `managed.removal_commands` says what the code does today.
- [ ] **Step 3:** `python3 .coven/check.py fast tests/codex/test_setup.py tests/test_doctor.py tests/test_readme.py`. Expected: pass. Commit `test(codex): pin two states of doctor`.

---

## Task 2: a restricted session starts no Codex

`codex exec --disable hooks`, `codex features disable hooks`, `codex plugin remove` and `codex mcp add` all leave the session that the guard judges. The rule for `claude` closes the same door.

**Files:**
- Modify: `hooks/prod_guard.py` (`CLAUDE_WORD` :460, `CLAUDE_VERSION_QUERIES` :484, `_runs_claude` :1449 to `_is_version_query` :1718, `_claude_code_rule` :6483, `_start_claude_rule` :6566, `BASH_RULES` :6790), its module docstring, `docs/known-gaps.md`, `README.md` where it lists what a project manager may not run, `agents/project-manager.md:265`, `CHANGELOG.md`
- Test: `tests/hooks/test_prod_guard.py`, `tests/hooks/test_codex_tool_gate.py`, `tests/hooks/guard_corpus.py`

**Interfaces:**
- The helpers take the program's name instead of holding it: `_starts(command: str, program: str) -> bool` replaces `_starts_claude`, and the helpers under it follow. `_command_views` and `programs` stay as they are.
- `STARTED_PROGRAMS: Final = ("claude", "codex")`. Version queries: `claude --version`, `claude -v`, `codex --version`; no other `codex` command.
- Refusals: `a '<role>' session cannot start codex sessions; ask the GM to start one`, rule name `codex-start`; `a '<role>' session cannot run @openai/codex; ask the GM`, rule name `installer`. The texts for `claude` do not change.

- [ ] **Step 1: Write the failing tests.**
  - `test_pm_cannot_start_codex`, one per line, refused with `cannot start codex sessions`: `codex`, `codex exec hi`, `codex exec --disable hooks hi`, `codex features disable hooks`, `codex plugin remove coven`, `codex mcp add x -- y`, `codex app-server`, `codex -V`, `codex --version; codex exec hi`, `echo $(codex --version)`, `codex --version 2>&1`, `CODEX_HOME=/tmp/x codex exec hi`, `HOME=/tmp/x codex exec hi`, `~/.local/bin/codex exec hi`, `timeout 5 codex exec hi`, `npx codex`, `sh -c 'codex exec hi'`, `cod"ex" exec hi`, `echo 'codex exec hi' | sh`, `$(which codex) exec hi`.
  - `test_pm_cannot_run_the_codex_package`, refused with `cannot run @openai/codex`: `npx @openai/codex exec hi`, `npm i -g @openai/codex@latest`, `npx @openai/co"dex"`, `bunx @openai/codex-linux-x64`.
  - `test_pm_may_name_codex`, allowed: `codex --version`, `which codex`, `command -v codex && git status`, `coven codex doctor`, `uv run coven codex doctor`, `cd codex && ls`, `ls codex | xargs wc -l`, `python3 codex/probes/x.py`, `uv run python -m coven.codex.content`, `git checkout -b feat/codex`, `git commit -m 'feat(codex): run codex exec'`, `rg -n 'codex exec' docs`, `for d in codex opencode; do ls $d; done`, `diff -r hooks codex/content/plugins/coven/hooks`, a quoted heredoc to `notes.md` whose body is `codex exec hi`.
  - `test_a_plain_session_may_start_codex`: `codex exec hi` with no role is allowed.
  - In `test_codex_tool_gate.py`: a `pm` call `codex features disable hooks` is refused, `codex --version` is allowed.
  - Two rows in `RULE_CALLS`, and corpus rows `codex-01` to `codex-08`, their verdicts read from a run.
- [ ] **Step 2: Run them.** Expected: the refusals fail, because the calls are allowed.
- [ ] **Step 3: Implement.** One loop over `STARTED_PROGRAMS` in one rule, no copy of a helper. `claude plugin validate|test` stays the exception of `claude` alone. The package is matched by its scoped name, because `codex` alone is a common word; it has no exception for local files.
- [ ] **Step 4:** Take the commands that are now refused out of the known gap "A session started with `COVEN_SESSION_ROLE=pm` may still run these", and add what stays open: a program that starts Codex under another name (a copy of the binary, an IDE).
- [ ] **Step 5:** `python3 .coven/check.py fast tests/hooks tests/codex/test_content.py tests/test_readme.py`. Expected: pass, and no existing corpus row changed. Commit `feat(guard): refuse codex to a restricted session`.

**A reviewer should try:** a daily command of this repo that is now refused; a start of `codex` that the rule for `claude` refuses and this one allows.

---

## Task 3: Codex's settings are a protected place

A project's `.codex/config.toml` can switch hooks off in the next session, and `/etc/codex` holds the managed hook.

**Files:**
- Modify: `hooks/prod_guard.py` (`_settings_zone` :2711 is the model, `_zones` :3003, `ZONE_VARIABLES` :830, `_default_value` :3491), its docstring, `docs/known-gaps.md`, `README.md` where it lists the protected places, `CHANGELOG.md`
- Test: `tests/hooks/test_prod_guard.py`, `tests/hooks/test_codex_tool_gate.py`, `tests/hooks/guard_corpus.py`

**Interfaces:**
- `codex_home() -> Path`: `CODEX_HOME`, or `~/.codex`, absolute. `CODEX_HOME` joins `ZONE_VARIABLES`, with the default `~/.codex`.
- `_codex_settings_zone()`: `config.toml` and `hooks.json` in `codex_home()`, in `~/.codex` and in any folder named `.codex`; label `Codex's settings files`, name `codex-settings`. As strict as Claude Code's settings files: a program whose text names one is refused, also when it only reads.
- `_codex_managed_zone()`: everything under `/etc/codex`; label `Codex's managed hooks (/etc/codex)`, name `codex-managed`. Bash may read it (`writes_only`), because doctor tells a person to look there.
- Order in `_zones`: store, config, Claude Code's settings, Codex's settings, Codex's managed hooks, plugins, Claude Code's folder.

- [ ] **Step 1: Write the failing tests.**
  - `codex_calls(repo, home)`, the shape of `claude_calls` (:5942): every one of its settings cases with `.codex` and `config.toml` or `hooks.json`, plus `$CODEX_HOME/config.toml`, `${CODEX_HOME:-~/.codex}/hooks.json`, `rm -rf .codex` in a project, and `cp x /etc/codex/requirements.toml`, `sudo rm -rf /etc/codex`, `cd /etc && rm -r codex`, `Write` to `/etc/codex/coven/prod_guard.py`. Refused to `pm`, allowed without a role.
  - `test_a_custom_codex_home_is_guarded_where_it_is`, as for `CLAUDE_CONFIG_DIR` (:6033), with a command that sets `CODEX_HOME` itself.
  - `test_pm_may_write_other_settings`, allowed: `Write` to `hooks/hooks.json`, `.streamlit/config.toml` and `/tmp/config.toml`; `echo '{}' > hooks/hooks.json`; `cd hooks && echo '{}' > hooks.json`; `echo 'see .codex/config.toml' >> notes.md`; `cat .codex/config.toml`; `cat /etc/codex/requirements.toml`; `ls /etc/codex/coven`; `ls /etc && ls codex`; `mkdir -p codex/etc`.
  - In `test_codex_tool_gate.py`: `echo x > .codex/config.toml` and `python3 -c "print(open('.codex/config.toml').read())"` move from `test_a_pm_session_may` to the refused ones. The two cases of `test_a_refused_write_to_the_codex_home_names_it` that write `config.toml` expect `Codex's settings files`; add the same two calls with `notes.md`, which still name the Codex home.
  - Two rows in `RULE_CALLS`, and corpus rows `codex-settings-01` to `-06`.
- [ ] **Step 2: Run them.** Expected: the refusals fail.
- [ ] **Step 3: Implement** the two zones and the variable. No new field in `_Zone`.
- [ ] **Step 4:** Correct the known gaps: the write to `.codex/config.toml` and `/etc/codex` leaves the list; "The production guard in Claude Code does not protect the Codex home" becomes what it now protects (`config.toml` and `hooks.json`) and what it does not (the plugin cache, rules files, a project's `.codex/rules`).
- [ ] **Step 5:** `python3 .coven/check.py fast tests/hooks tests/codex/test_content.py tests/test_readme.py`. Expected: pass, and no existing corpus row changed. Commit `feat(guard): protect Codex's settings from a restricted session`.

**A reviewer should try:** a write that `.claude/settings.json` refuses and `.codex/config.toml` allows; a project whose own `config.toml` or `hooks.json` can no longer be written.

---

## Task 4: no session reads a login file

Both files hold a token that starts sessions in the owner's name.

**Files:**
- Modify: `hooks/deny_secrets.py`, its docstring (the rule and its limits), `docs/known-gaps.md`, `README.md` where it names `.env` and `~/.ssh`, `CHANGELOG.md`
- Test: `tests/hooks/test_deny_secrets.py`, `tests/hooks/test_codex_tool_gate.py`, `tests/hooks/guard_corpus.py`

**Interfaces:**
- `.credentials.json` is a guarded name wherever it is a word, by the word rule of `.ssh`. `my.credentials.json` and `.credentials.json.md` pass.
- `auth.json` is a common name, so it counts only with a Codex home:
  - a path (Read, Grep, Glob) whose last part is `auth.json`, in a folder named `.codex` or in the Codex home (`CODEX_HOME`, or `~/.codex`), as written or with its links resolved;
  - a command with `auth.json` as a word of a path that also names `.codex`, `CODEX_HOME` or the Codex home's own path, or that runs from inside the Codex home.
- Both hold in the quotes and braces that the hook already reads. The names spelled across an expansion (`SPELLED_STEMS`) stay `.env` and `.ssh`.
- Write targets do not change: the rule is about reading, and a repo may keep a fixture of that name.
- The message is today's: `access to 'auth.json' is blocked (secrets)`.

- [ ] **Step 1: Write the failing tests**, with a made-up home:
  - refused: `Read` of `~/.claude/.credentials.json`, of `~/.codex/auth.json`, of `<CODEX_HOME>/auth.json` for a home of another name, and of a link to one; `Grep` with that path; `Glob` with the pattern `auth.json` in `~/.codex`; `cat ~/.codex/auth.json`; `cat "$CODEX_HOME"/auth.json`; `cat ${CODEX_HOME:-~/.codex}/auth.json`; `cd ~/.codex && cat auth.json`; `cat auth.json` with the call's folder in the Codex home; `cat ~/.codex/au"th".json`; `cp ~/.codex/{auth,config}.json /tmp`; `python3 -c "open('/x/.claude/.credentials.json')"`.
  - allowed: `Read` of `/proj/auth.json` and `/proj/src/auth.json`; `cat auth.json` in a project; `cat ~/.local/share/x/auth.json`; `rg -n 'auth.json' docs`; `git commit -m 'never read ~/.codex/auth.json'`; `cat ~/.codex/config.toml`; `ls ~/.codex`; `Write` to `tests/fixtures/.credentials.json` and to `/proj/auth.json`.
  - In `test_codex_tool_gate.py`: `cat ~/.codex/auth.json` is refused in a plain session.
  - Corpus rows `login-01` to `login-06`.
- [ ] **Step 2: Run them.** Expected: the refusals fail.
- [ ] **Step 3: Implement** beside `secret_name`, so that every reading of a command (`quoted_name`, `brace_hit`) goes through the same function.
- [ ] **Step 4:** The known gap about `$CODEX_HOME/auth.json` leaves the list. Say what stays: a search over the whole folder (`rg token ~/.codex`), a program that builds the path, and the keyring, which no hook sees.
- [ ] **Step 5:** `python3 .coven/check.py fast tests/hooks tests/codex/test_content.py tests/test_readme.py` and `npm test` in `opencode/`, whose shell and read calls go to the same hook. Expected: pass, and no existing corpus row changed. Commit `feat(guard): keep login files out of every session`.

**A reviewer should try:** an ordinary file called `auth.json` that can no longer be read; a plain spelling of either file that still can.
