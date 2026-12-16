# Guards phase 2, slice 3a: the listed holes — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use coven:subagent-driven-development to implement
> this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** close every allow listed in `docs/known-gaps.md` "Guards: the shared lexing layer" with a
local rule in the guard or shared module that causes it, moving no verdict toward allow.

**Architecture:** the corpus pins today's verdicts and tags the rows this slice moves; then one task
per cause: the shared scanner (`shell_words`), the shared reads-its-input test
(`wrapper_commands`), opencode's pipe rule, prod's own readers, deny_secrets. A slice differential
against main closes it.

**Tech Stack:** Python 3 stdlib hooks, pytest, `.coven/check.py`.

**Spec:** docs/specs/2026-11-27-guard-shared-lexer-2-design.md ("Design notes for slice 3a", rules
1-7, Rulings s3-1..s3-3).

## Global Constraints

- Base: main 4f7961e. No verdict moves toward allow, in the corpus, the guards' own tests, or a
  differential against 4f7961e. Every move toward refuse is listed in the workspace's `flips.md`
  (command, guard, old verdict, new verdict) for the PR table.
- pm's approval path (`_split`, `_tokens`, `_segments`, `_plan`, `FORBIDDEN`) does not change: the
  differential shows 0 changes there.
- A corpus verdict is read from a run, never written by hand. Corpus tuples are
  `(deny, pm, prod, opencode)`.
- The false refusals of Ruling s3-2 stay refused (`screen '<in' cat`, `doas '<in' ls`,
  `parallel ::: ls` in opencode, the fail-closed `-c` cases, 17 wrappers in opencode).
- Linear time; prod 20 s deadline and 2 s gate, pm 10 s deadline, opencode 5 s plugin timeout.
- Fail closed: an exception in shared code is a refusal in each guard; pm's damaged-hooks stub
  defines every name pm reads at load.
- No suppressions. No company LiteLLM configuration, no personal paths or user names.
- Probes never run pytest on a file outside `tests/` with `-p conftest`; scratch scripts run with
  `HOME=/tmp/<scratch> XDG_CONFIG_HOME=/tmp/<scratch>/.config`. Never split or disguise a word to
  pass a guard refusal; write a probe with Write/Edit or skip it.
- CHANGELOG under `## Unreleased`.

## Review Focus

1. A pipe into a compound feeds only that compound: `echo x | (cat); sh` and
   `echo x | { cat; }; sh` keep today's verdict for the `sh` after the `;` (it is not piped).
2. A command string read as reading its input refuses only where a guarded body is piped:
   `su -c ls` and `runuser -c ls` alone, and `echo hi | su -c ls`, keep today's verdict.
3. A shell starter with a command keeps today's verdict: `echo x | chroot /r ls`,
   `| unshare -r cat`, `| sg grp -c cat`, `| busybox cat`.
4. prod's env reading: `env -iS'ls -l'` with nothing piped and `env -S'ls' file` keep today's
   verdict; only a piped guarded body into a split string that starts a shell moves.
5. deny_secrets: `cat .e"n"v.example`, `cat .e${y}nv.example` and other names that are not secrets
   after joining keep today's verdict (the secret-name patterns decide, not the quotes).

---

### Task 1: Corpus tag and pins for slice 3a

**Files:** Modify `tests/hooks/guard_corpus.py`, `tests/hooks/test_guard_corpus.py` (docstring).

**Interfaces:** Produces flip tag `"s3a"` in `FLIPS` ("slice 3a of phase 2: the listed holes"), used
by Tasks 2-6.

- [ ] Step 1: add `"s3a"` to `FLIPS`; describe it in both docstrings.
- [ ] Step 2: re-tag `"s3a"` the `gap-` rows this slice closes: `gap-oc-nice-doas-n`,
  `gap-oc-assign-doas-n`, `gap-oc-sudo-u-doas-n`, `gap-oc-runuser-c-ls`, `gap-oc-paren-sh`,
  `gap-oc-paren-sudo-s`, `gap-oc-if-sh`, `gap-pm-busybox-login`, `gap-deny-*` (4 rows),
  `gap-prod-subst-sh`, `gap-prod-eval-cat`, the `chroot`/`unshare`/`pkexec`/`firejail`/`sg`/
  `nsenter` rows for prod and opencode, and the `gap-prod-env-*` rows.
- [ ] Step 3: add rows, verdicts read from a run of today's guards, for each Review Focus line and
  for the same shapes with each guard's guarded tail where missing: `echo 'claude -p hi' | (sh)`,
  `| { sh; }`, `| while read l; do sh; done`, `echo 'git push -f origin main' | (sh)`,
  `| runuser -c ls` for pm and prod, `| busybox sh`, `| chroot /r ls`. Tag `"s3a"` where a rule of
  the spec moves a slot, `"none"` otherwise.
- [ ] Step 4: `python3 .coven/check.py fast tests/hooks/test_guard_corpus.py`; commit
  `test(hooks): the corpus pins slice 3a's holes as they are today`.

### Task 2: A pipe into a compound feeds every command inside it (rule 1)

**Files:** Modify `hooks/shell_words.py` (`_commands`, ~718-760). Test:
`tests/hooks/test_shell_words.py`, corpus rows from Task 1.

**Interfaces:** `simple_commands(text)` keeps its signature; `Command.after_pipe` is True for every
command inside a compound that a pipe feeds, up to the compound's close (`)`, `}`, `fi`, `done`,
`esac`).

- [ ] Step 1: failing tests in `test_shell_words.py`:
  `test_a_pipe_into_a_subshell_feeds_its_commands` (`echo x | (sh)`: the `sh` command has
  `after_pipe` True), the same for `{ sh; }`, `if true; then sh; fi`, `while read l; do sh; done`,
  and `test_a_pipe_into_a_compound_ends_at_its_close` (`echo x | (cat); sh`: `sh` has `after_pipe`
  False).
- [ ] Step 2: run them, see them fail.
- [ ] Step 3: track compound depth after a pipe in `_commands`; a group opened right after a pipe
  marks its commands `after_pipe` until its matching close. Nested compounds inherit.
- [ ] Step 4: `python3 .coven/check.py fast tests/hooks/test_shell_words.py
  tests/hooks/test_guard_corpus.py tests/hooks/test_prod_guard.py
  tests/hooks/test_opencode_server_guard.py tests/hooks/test_deny_secrets.py`; update moved corpus
  rows from a run (tag `"s3a"`), add them to `flips.md`.
- [ ] Step 5: commit `fix(hooks): a pipe into a compound feeds every command inside it`.

### Task 3: The shared test reads command strings and shell starters (rules 3 and 4)

**Files:** Modify `hooks/wrapper_commands.py` (`_command_string_reads_stdin` ~574, `_reads_stdin`
~641, a new name set beside `READER_SYNTAX`), `hooks/pm_permissions.py` (stub only, if a new name
is read at load). Test: `tests/hooks/test_wrapper_commands.py`.

**Interfaces:** `runs_stdin_as_commands(words: Sequence[str]) -> bool` keeps its signature. New
module constant `SHELL_STARTERS: frozenset[str] = {"chroot", "unshare", "pkexec", "firejail", "sg",
"nsenter"}`; `busybox` reads its first operand as the receiver.

- [ ] Step 1: failing tests: `runs_stdin_as_commands(["runuser", "-c", "ls"])`,
  `(["su", "-c", "ls"])`, `(["script", "-qc", "ls", "/dev/null"])` are True;
  `(["chroot", "/r"])`, `(["unshare"])`, `(["pkexec"])`, `(["firejail"])`, `(["sg", "grp"])`,
  `(["nsenter", "-t", "1", "-m"])`, `(["busybox", "login"])`, `(["busybox", "sh"])` are True;
  `(["chroot", "/r", "ls"])`, `(["unshare", "-r", "cat"])`, `(["busybox", "cat"])` are False;
  an option the table does not list (`(["unshare", "--bogus"])`) is True.
- [ ] Step 2: run them, see them fail.
- [ ] Step 3: implement: any command string makes su/runuser/script True (pm's Ruling s2-6 rule);
  a `SHELL_STARTERS` name is True when `option_words` with its `WRAPPER_SYNTAX` entry plus its
  operand count (chroot 1, sg 1, others 0) leaves no command; busybox recurses on its applet's
  words, and `login` is read as a shell.
- [ ] Step 4: fast check on `test_wrapper_commands.py`, the corpus and the three guards' tests;
  update moved corpus rows from a run, add them to `flips.md`.
- [ ] Step 5: commit `fix(hooks): command strings and shell starters read their input`.

### Task 4: opencode asks the shared test on walked words too (rule 2)

**Files:** Modify `hooks/opencode_server_guard.py` (`_runs_stdin_as_shell` ~1133-1141, `_bodies`
~1144). Test: `tests/hooks/test_opencode_server_guard.py`.

**Interfaces:** Consumes `wrapper_commands.option_words` and the walk pm uses in `_unwrapped`
(pm_permissions.py ~1831) — reuse the shared walker, do not copy pm's code.

- [ ] Step 1: failing tests: `echo 'opencode db' | nice -5 doas -n ls`,
  `| A=1 doas -n ls`, `| sudo -u x doas -n ls` are refused; `| nice -5 cat` and
  `| sudo -u x cat` keep today's verdict.
- [ ] Step 2: run, see them fail.
- [ ] Step 3: `_runs_stdin_as_shell` returns True when the test says yes on the words as written
  OR on the words after the shared walk (wrappers, their options, assignments).
- [ ] Step 4: fast check on the opencode tests and the corpus; corpus rows and `flips.md`.
- [ ] Step 5: commit `fix(hooks): opencode reads a receiver behind a wrapper with the shared walk`.

### Task 5: prod reads every env split form and unnamed receivers (rules 5 and 6)

**Files:** Modify `hooks/prod_guard.py` (`SPLIT_STRING` ~330, `_split_env_strings` ~1275,
`_command_head` ~1229, `_runs_stdin` pipe rule). Test: `tests/hooks/test_prod_guard.py`.

- [ ] Step 1: failing tests: `echo 'claude -p hi' | env -S'sh -s'`, `| env -iS'sh -s'`,
  `| env --split-string='sh -s'` refused; `echo 'claude -p hi' | $(echo sh)` and
  `| $x` refused; `eval "$(cat)" < x.txt; echo claude -p hi` refused; Review Focus 4 lines keep
  today's verdict; `eval ls` alone keeps today's verdict.
- [ ] Step 2: run, see them fail.
- [ ] Step 3: implement: split env's string in a cluster holding `S` (rest of the word, or the next
  word) and after `--split-string=`, as opencode reads it; a piped receiver whose first word holds an
  expansion reads its input; `eval` with a stdin redirect or a substitution in its words refuses
  when the line holds a guarded body.
- [ ] Step 4: fast check on the prod tests, adversarial tests and the corpus; corpus rows and
  `flips.md`.
- [ ] Step 5: commit `fix(hooks): prod reads glued env strings and receivers it cannot name`.

### Task 6: deny_secrets joins quoted and spliced names (rule 7)

**Files:** Modify `hooks/deny_secrets.py` (`text_hit` ~379 and the Grep/Glob paths). Test:
`tests/hooks/test_deny_secrets.py`.

- [ ] Step 1: failing tests: `cat .e"n"v`, `cat .{"en",x}v`, `cat ~/.s"s"h/id_rsa`,
  `cat .e${y}nv` refused; Grep with `glob=".{en,x}v"` and Glob with `pattern=".{en,x}v"` refused;
  an unexpandable brace in Grep's glob refused; Review Focus 5 lines keep today's verdict.
- [ ] Step 2: run, see them fail.
- [ ] Step 3: implement: test each word's `shell_words` value after quote removal as well as its
  text; for a word with an expansion, test its literal parts joined with the expansion read as any
  text (a pattern match, the stricter side); run Grep's `glob` and Glob's `pattern` through
  `brace_words`, None refusing.
- [ ] Step 4: fast check on the deny tests and the corpus; corpus rows and `flips.md`.
- [ ] Step 5: commit `fix(hooks): deny-secrets joins quoted and spliced names and expands globs`.

### Task 7: Docs and the slice differential

**Files:** Modify `docs/known-gaps.md`, `CHANGELOG.md`.

- [ ] Step 1: differential: a throwaway script under `/tmp/<scratch>` (scratch HOME and
  XDG_CONFIG_HOME) runs every corpus command, the slice 2 generated families and the guards' test
  commands through the four guards at `git archive 4f7961e` and at HEAD; expected: 0 moves toward
  allow, pm's approval path unchanged; every move toward refuse is in `flips.md`.
- [ ] Step 2: known-gaps: drop the closed holes, keep the Ruling s3-2 false refusals and the timing
  note, say slice 3b (one tree) is next.
- [ ] Step 3: CHANGELOG under `## Unreleased`: one entry for slice 3a listing the closed shapes and
  the refusal count per guard from the differential.
- [ ] Step 4: `python3 .coven/check.py fast tests/test_readme.py tests/hooks/test_guard_corpus.py`
  (and any docs test the change touches); commit `docs(hooks): slice 3a closes the listed holes`.
