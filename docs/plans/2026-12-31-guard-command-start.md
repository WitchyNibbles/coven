# The guard finds the program where the shell does — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use coven:subagent-driven-development to implement
> this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a guarded command is refused whatever kind of word stands in front of its program, and a role
session cannot start coven or claude without its environment.

**Architecture:** one more view of the text, cut into words as the shell cuts it and only in live code, is
judged beside the views the guard has. The second lock is a rule of its own that reads the words of the text.

**Tech Stack:** Python 3 stdlib hooks, pytest, `.coven/check.py`.

**Spec:** docs/specs/2026-12-31-guard-command-start-design.md

## Global Constraints

- No verdict moves towards allow, in the corpus or in the guard's own tests. The views of today stay.
- A call that is refused today keeps its message.
- Tests first. They judge texts in process or through the hook's stdin. No test and no probe runs a judged
  text in a shell. Homes, stores and repositories are made up, under `tmp_path`.
- The corpus table's verdicts are read from a run, never written by hand.
- After the last edit of a hook that `codex/content/plugins/coven/hooks/` holds a copy of, the copy is
  updated the same way and `tests/codex/test_content.py` passes.
- OpenCode's guard and the Codex gate do not change.
- At most 10 harmless real commands newly refused by a rule; above that, stop and report the shapes.
- The deadline tests stay green; the longest texts of the timing tests take at most twice as long.
- No suppressions, no personal paths or names. Lines up to 110 characters.
- Commit messages, comments, specs and the changelog say what is closed, not how to get through.

## Review Focus

1. A commit message, a comment, a search pattern and a quoted heredoc that name a guarded command pass.
2. Test runs, `git log` and `ls` behind each kind of word in front pass.
3. A text whose quotes do not close is refused when a guarded command may stand in it, and never crashes.
4. A text of 6,000 characters made of words in front ends in an answer well inside the deadline.
5. Taking the environment away in front of a program that is not coven or claude passes, also when an
   argument of it only mentions them.

---

### Task 1: The added view, in every reader that looks for a program

**Files:** Modify `hooks/prod_guard.py` (`_command_views`, `_host_problem`, `_bash_touches`), its Codex copy,
`tests/hooks/guard_corpus.py`. Create `tests/hooks/test_prod_guard_command_start.py`.

**Interfaces:** Produces `_shell_cut(text: str) -> str`: `text`, equally long, in which each blank and
separator that the shell does not cut at in live code is `_`; the text of a shell's `-c` is read with its own
quotes; what is not live is left as it is; a text `_LiveCode` cannot follow is treated as live everywhere.
The test file produces `IN_FRONT: dict[str, str]` (kind → the words in front), which Task 2 uses.

- [ ] **Step 1: Failing tests** in the new file, with the helper `refusal(command: str) -> str | None` of
  `test_prod_guard_shell_words.py` (import or share it, do not copy it):
  - `test_a_guarded_command_is_refused_behind_each_word_in_front`: every kind of `IN_FRONT` with every row of
    `GUARDED` (the spec's "What must be refused"), alone and inside a text handed to a shell. Asserts the same
    rule as the row has with nothing in front.
  - `test_a_harmless_command_passes_behind_each_word_in_front`: every kind with every row of `HARMLESS`.
  - `test_a_guarded_command_named_as_data_passes`: the spec's third list.
  - `test_shell_cut_keeps_the_length`: `len(_shell_cut(text)) == len(text)` for every text of the tables.
- [ ] **Step 2: Run them.** The first fails for the rules that lose the program; the others pass.
- [ ] **Step 3: Implement** `_shell_cut` on what `_LiveCode` already reads, and judge its view beside the
  others in the three readers named above. A reader that already cuts words as the shell does needs nothing:
  the tests say which do.
- [ ] **Step 4: Corpus rows,** one per kind and its harmless twin, verdicts read from a run.
- [ ] **Step 5: Counts.** The real commands before and after, by rule, as counts and shapes only.
- [ ] **Step 6: Check, copy, commit.** `python3 .coven/check.py fast` with the new file,
  `tests/hooks/test_guard_corpus.py`, `tests/hooks/test_prod_guard_shell_words.py`,
  `tests/codex/test_content.py` and the deadline tests.

### Task 2: The second lock on the role

**Files:** Modify `hooks/prod_guard.py`, its Codex copy, `tests/hooks/guard_corpus.py`,
`tests/hooks/test_prod_guard_command_start.py`.

**Interfaces:** Produces `_role_lost_rule(call: Call, _store: Path, role: str, _now: datetime) ->
Refused | None`, rule name `role-lost`, judged after every other rule and after the added pass, so that no
call refused before it changes its message. Message:
`f"{PREFIX} a '{role}' session cannot start {program} without its environment: its role is not seen there;
ask the GM"`, with `program` one of `coven`, `claude`.

- [ ] **Step 1: Failing tests:** `test_a_role_session_cannot_start_coven_or_claude_without_its_environment`
  (each way `env` writes it; `coven` and `claude` by each kind of name the guard knows; each also behind
  every kind of `IN_FRONT`; each with
  Task 1's view switched off by monkeypatch, so that the lock is proven to stand alone);
  `test_taking_the_environment_away_from_another_program_passes` (also with coven or claude only named in an
  argument); `test_unsetting_the_role_stays_refused` (rule `role-change`, as today).
- [ ] **Step 2: Run them.** The first fails.
- [ ] **Step 3: Implement** the rule on the words of the text, with `wrapper_commands.py`'s syntax of `env`.
- [ ] **Step 4: Corpus rows, counts, check, copy, commit** as in Task 1.

### Task 3: The public texts

**Files:** Modify `CHANGELOG.md`, `docs/known-gaps.md`.

- [ ] **Step 1:** The changelog, under "Unreleased": commands behind some assignments were not read, and a role
  session cannot start coven or claude without its environment.
- [ ] **Step 2:** The known gaps lose the line on assignments, and gain the class "other ways to start a
  program without the session's environment".
- [ ] **Step 3:** `python3 .coven/check.py fast tests/test_readme.py tests/test_skills_text.py
  tests/test_privacy.py`, commit.
