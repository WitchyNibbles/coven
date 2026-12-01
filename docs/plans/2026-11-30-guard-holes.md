# Guard holes before slice 3 — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use coven:subagent-driven-development to implement
> this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** close three holes in which a guarded body piped into a program gets through: the `-c`
string first-word rule (shared, used by pm and prod), opencode's clustered options, and opencode's
unwrap depth.

**Architecture:** hole 1 is fixed in `hooks/wrapper_commands.py`, plus an additive reading in prod.
Holes 2 and 3 are fixed in `hooks/opencode_server_guard.py`. Each task writes its pins first, and
each pin fails on main.

**Tech Stack:** Python 3 stdlib hooks, pytest, `.coven/check.py`.

**Spec:** docs/specs/2026-11-30-guard-holes-design.md

## Global Constraints

- No verdict moves toward allow in the corpus, in the guards' own tests, or in a differential
  against main 624625b. pm's approval path (`_split`, `_tokens`, `_segments`, `_plan`,
  `FORBIDDEN`) shows 0 changes.
- A corpus verdict is read from a run, never written by hand. New rows get the tag `holes`, added
  to `FLIPS`, wherever a slot moved against main. Each pin fails on main.
- Fail closed: an unreadable `-c` string, an expansion, or depth past the bound means "runs stdin".
  A missing or damaged `wrapper_commands` or `shell_words` refuses in all three guards. pm's
  damaged-hooks stub defines every name pm reads at load.
- Linear time with the existing deadlines: prod 20 s, pm 10 s, opencode 5 s plugin timeout. A
  recursion has a depth bound of 8.
- Every move toward refuse is listed in the workspace's `flips.md`: command, guard, old verdict,
  new verdict.
- No suppressions. No company LiteLLM configuration, no personal paths or user names.
- CHANGELOG entries go under `## Unreleased`.

## Review Focus

1. Ordinary `-c` strings keep their verdict: `| su -c ls`, `| script -qc ls /dev/null`,
   `| sh -c 'cat'`, `| runuser -u x -c ls` stay as main has them in every guard.
2. Quoting: `| sh -c "exec sh"`, `| sh -c 'exec  sh'`, `| bash -c 'true;sh'`,
   `| su -c "sudo -s"` refuse in pm and prod. prod reads them from the raw segment.
3. Fail-closed strings: `| sh -c "$x"`, `| su -c "$(cat)"`, and an unbalanced quote refuse.
4. `| sudo -nu opencode db` stays refused in opencode, because both readings are checked.
5. A chain of 16 wrappers ending in `ls` keeps its verdict in opencode. A chain of 17 ending in
   `sh` refuses.

---

### Task 1: The shared test reads the whole `-c` string

**Files:** `hooks/wrapper_commands.py`, `hooks/prod_guard.py` (`_runs_stdin`, about 1379),
`tests/hooks/test_wrapper_commands.py`, `tests/hooks/test_prod_guard.py`,
`tests/hooks/test_pm_permissions.py`, `tests/hooks/guard_corpus.py`.

- [ ] Step 1: corpus rows, with each guard's tail, for `sh -c 'exec sh'`, `sh -c 'true; sh'`,
  `sh -c '(sh)'`, `su -c su`, `su -c 'sudo -s'`, `script -qc su /dev/null` and
  `script -qc 'sudo -s' /dev/null`. Add the controls from Review Focus 1-3. Add unit tests on
  `runs_stdin_as_commands` for the same words, one quoted value per `-c`. Run them on main and
  record that they fail.
- [ ] Step 2: `_starts_a_shell` stays as the fast path. When it says no, parse the value with
  `shell_words.simple_commands` and ask each command with `runs_stdin_as_commands` at depth + 1,
  up to a bound of 8. Return True when the parser returns None, a word is an expansion, or the
  bound is passed. Apply this to both `_shell_reads_stdin`'s `c` branch and
  `_command_string_reads_stdin`, including the glued `-qc` form and `--command`. Load
  `shell_words` with `hook_support.sibling`. Damaged-hooks behaviour: pm's stub and the
  fail-closed paths still refuse.
- [ ] Step 3: in prod's `_runs_stdin`, also parse the segment with the `shell_words` prod already
  loads, ask the shared test on those words, and OR the answer with the old whitespace reading.
- [ ] Step 4: differential against a `git archive` of 624625b, covering all four guards and pm's
  approval path, with the corpus plus generated `-c` strings (each shell, su, runuser and script,
  with each wrapper inside the string, `;`, `&&`, `|`, a subshell, quoting variants, expansions,
  and 0-2 options before `-c`). Expect 0 toward allow. Write the counts and lines to `flips.md`
  under "hole 1".
- [ ] Step 5: `python3 .coven/check.py fast tests/hooks/test_wrapper_commands.py tests/hooks/test_prod_guard.py tests/hooks/test_pm_permissions.py tests/hooks/test_guard_corpus.py tests/hooks/test_opencode_server_guard.py`;
  commit `fix(hooks): the shared reads-its-input test reads the whole -c string`.

### Task 2: opencode reads option clusters letter by letter

**Files:** `hooks/opencode_server_guard.py` (`_skip_options`, about 859), its tests, the corpus.

- [ ] Step 1: corpus rows for `sudo -nu x sh`, `sudo -Hnu x sh`, `env -iu A sh`, and the control
  `sudo -n -u x sh`. Add unit tests on the walk, plus `| sudo -nu opencode db` (Review Focus 4).
  Run them on main and record that they fail.
- [ ] Step 2: `_skip_options` reads a word starting with a single `-` letter by letter against the
  wrapper's entry. An unlisted letter is a flag (s2-2). A valued letter takes the glued rest, or
  the next word. When the cluster's valued letter takes the next word, that position joins
  `walk.loose`, so both readings are checked and `MAX_LOOSE_READINGS` still bounds them.
- [ ] Step 3: differential (opencode on a fake world, 624625b against the tree) with clusters of
  1-3 letters drawn from each wrapper's table, plus one unlisted letter, in front of a shell, `ls`
  and `opencode db`. Expect 0 toward allow. Write `flips.md` under "hole 2".
- [ ] Step 4: fast check on the opencode tests and the corpus; commit
  `fix(hooks): opencode reads an option cluster letter by letter`.

### Task 3: opencode refuses past its unwrap limit

**Files:** `hooks/opencode_server_guard.py` (`_walk`, about 923), its tests, the corpus.

- [ ] Step 1: corpus rows for 17 `nice ` words then `sh`, and for 17 of `exec`, `command`, `time`
  and `env A=1`. Tests for 16 wrappers then `ls` (verdict as on main) and 17 then `sh` (refused).
  Run them on main and record that they fail.
- [ ] Step 2: after the loop in `_walk`, if the word at the walk's index is a wrapper (in
  `OPTION_SYNTAX` or the runner names), raise
  `RefusedError("a command under more than 16 wrappers cannot be checked")`. Do not use for-else.
  Do the same in the unused `_unwrap` (about 950), or remove it if nothing calls it.
- [ ] Step 3: differential with chains of 15-18 of each wrapper, ending in `sh`, `ls` and
  `opencode db`. Expect 0 toward allow. Write `flips.md` under "hole 3".
- [ ] Step 4: fast check; commit `fix(hooks): opencode refuses a command under more than 16 wrappers`.

### Task 4: Docs and the branch differential

**Files:** `CHANGELOG.md`, `docs/known-gaps.md`.

- [ ] Step 1: CHANGELOG under `## Unreleased`: one line per hole, naming the guards that moved,
  and "No command that was refused before is allowed now" only if the differential shows 0.
- [ ] Step 2: known-gaps: drop holes 1-3 after re-probing each one, and keep item 4 (the
  `su -c su` chain timing) and slice 3's items.
- [ ] Step 3: differential over the whole branch against 624625b, covering all four guards and pm's
  approval path. Write the counts to `flips.md`.
- [ ] Step 4: `python3 .coven/check.py full --base 624625b` exits 0; commit
  `docs(hooks): known-gaps drops the -c string, cluster and unwrap-depth holes`.
