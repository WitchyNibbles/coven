# The guards read a path the way the kernel does — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use coven:subagent-driven-development to implement
> this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a path that reaches a protected place by way of `/proc`, `/dev/fd` or a link is refused
wherever the plain path is.

**Architecture:** one small module walks a path component by component. Each guard keeps its own
check and adds what the walk says, so an answer only moves towards a refusal.

**Tech Stack:** Python 3 stdlib hooks, pytest, `.coven/check.py`.

**Spec:** docs/specs/2026-12-24-guard-path-alias-design.md

## Global Constraints

- Base: main 1d52fe9. No verdict moves towards allow, in the corpus, in the guards' own tests or in
  a differential against 1d52fe9. Each changed check is "old answer or new answer".
- Tests first. They judge texts in process or through the hook's stdin. No test and no probe runs a
  judged command in a shell. Homes, stores and repositories are made up, under `tmp_path`.
- Harmless forms keep today's answer: `/dev/null`, `/dev/stdout`, `/dev/stderr`, `/dev/tty`, `>&2`,
  `2>&1`, `/dev/shm/x`, `cat /proc/cpuinfo > /tmp/x`, `ls -l /proc/self/fd`, `< /dev/stdin`,
  `mytool --stat /proc/self/status > /tmp/x`, `mytool --config /dev/stdin < x`,
  `mytool --out /dev/stdout`, `mytool -o /dev/fd/1`, `diff <(a) <(b)`, `//tmp/a.txt`.
- `echo x > /dev/fd/1` stays refused.
- The corpus table's verdicts are read from a run, never written by hand.
- A hook loads the module with `hook_support.sibling("path_walk")` on first use, inside its
  catch-all. When the file is missing, the call that needs it is refused.
- Each commit that changes a hook the Codex package ships renders `codex/content` again
  (`python -m coven.codex.content` through the repo's own environment).
- Changes stay small and local: two unmerged branches change `prod_guard.py`, `shell_words.py`,
  `wrapper_commands.py`, `pm_permissions.py` and `codex_tool_gate.py` too. In `codex_tool_gate.py`
  only `written()` changes.
- No suppressions, no personal paths or names. Lines up to 110 characters.
- Commit messages, comments and the changelog say what is closed, not how to get through.

## Review Focus

1. A project folder that holds an ordinary link, or a component with brackets (`app/[id]/x`), is
   judged as today unless the link leads to a protected place.
2. A command that only reads goes through `/proc` as today: `cat /proc/self/status`,
   `readlink /proc/123/cwd`, `ls -l /proc/123/cwd; kill 123`.
3. A link that loops, a path with a NUL, 60 globs in one word and a folder of 5,000 links end in an
   answer in well under a second.
4. A session in a git worktree, and one whose folder is reached through a link, push and read as
   today.
5. A word that starts with an unknown variable (`$X/a/b`) keeps today's answer: where it starts
   cannot be told, and the check that exists judges it.

---

### Task 1: The path walker

**Files:** Create `hooks/path_walk.py`, `tests/hooks/test_path_walk.py`,
`tests/hooks/path_spellings.py`. Modify `src/coven/codex/content.py` (`HOOK_FILES`), rendered
`codex/content/plugins/coven/hooks/path_walk.py`.

**Interfaces:** Produces

```python
class Place(NamedTuple):
    path: str         # absolute, one leading slash, no `..`, no link the walk could follow
    by_process: bool  # by a process's own link (cwd, root, fd/N with more after it), or not walkable
    in_proc: bool     # ends in /proc

def places(path: str, folder: str) -> frozenset[Place]: ...
```

`path_spellings.py` holds the data every later task's tests use: `CURRENT_FOLDER` (id → a spelling
of the current folder by name, `<pid>` standing for the test's own process), `links(base) ->
dict[str, str]` (makes the links in a made-up home and gives id → spelling), and `HARMLESS` (the
list of the constraints).

- [ ] Tests: each `CURRENT_FOLDER` and `links` spelling plus `/x` leads to `<folder>/x` with
  `by_process`; `/proc/<x>/root/etc/x` to `/etc/x` with `by_process`; `/dev/fd/3/x` has both flags;
  `/dev/fd/3`, `/dev/fd/1`, `/dev/stdin` and `/dev/stdout/` have `in_proc`; `/dev/stdout`,
  `/dev/stderr`, `/dev/null`, `/dev/tty` and `/dev/shm/x` have neither; `/proc/self/status` has only
  `in_proc`.
- [ ] Tests: `..` after a link goes to the parent of the link's target; a component that is not
  there stays; a dangling link leads to its target.
- [ ] Tests for patterns: a glob, `[^…]`, `$X`, `$$`, `${X}` and a backtick in a component count as
  each special name, each link and, when more path follows, each folder on the disk that they can
  match, and also stay as written. A pattern that starts with a dot and can match `..` climbs.
- [ ] Tests: Review Focus 3. A path of ordinary folders gives the same place as
  `os.path.realpath`, on a tree with links.
- [ ] Implement. `/proc` and `/dev` links are known by name, `/proc/self` stays as written, no
  file under `/proc` is read. Stdlib only.
- [ ] Add it to `HOOK_FILES`, render, run the package tests (`tests/codex/test_content.py`,
  `tests/codex/test_managed.py`).
- [ ] Commit `feat(hooks): walk a path the way the kernel does`.

### Task 2: The production guard

**Files:** Modify `hooks/prod_guard.py` (`_through_alias`, `_names_inside`, `_glob_hits`,
`_glob_parts`, `_changes_holder`, `_expanded_text_reaches`, `_is_zone_path`, `_tool_writes`,
`_zone_refusal`, module docstring), `tests/hooks/test_prod_guard.py`,
`tests/hooks/guard_corpus.py`, rendered copy.

**Interfaces:** Consumes `places`, `path_spellings`.

- [ ] Tests, spellings × write forms, for a role session, with the user folder reached from the
  session's own folder and after `cd ~`: `>`, `>>`, `tee`, `tee -a`, `cp`, `mv`, `install`, `ln -s`,
  `rm -rf`, `cat >`, `mytool --out W`, `mytool -oW`, and Write, Edit, MultiEdit, NotebookEdit and an
  MCP string. The same for the settings file, the plugins folder, coven's config, the store and the
  Codex settings, each with one shell form and one tool form.
- [ ] Tests, globs: through a link to home, one that matches the link's own name, one after two
  slashes, one through a process's root.
- [ ] Tests, a `cd` before: from a folder that is not protected, `cd ~` and then `cd /proc/self &&
  tee cwd/F`, `cd /proc/self/cwd && tee F`, `cd /dev/fd && tee ../cwd/F`, `cd /dev && tee
  fd/../cwd/F`, each also with `>` and `mytool --out`.
- [ ] Tests, bracket sets: `[^x]` and `[[:alpha:]]` for one letter of the protected name, in each
  protected place, as the last component and with more path after it, absolute and after `cd ~`:
  refused. `rm -rf /tmp/out/[^x]*`, `rm -f ./[[:digit:]]*.log` and `cd /tmp && rm -f [[:digit:]]*.log`
  keep today's answer; so does `rm -rf /tmp/[^x]*` with a made-up home that is not under `/tmp`.
- [ ] Tests, today's answers that stay: `HARMLESS`, Review Focus 1, 2 and 5, and a session with no
  role. Also, from real sessions, a process's folder as the operand of a reader:
  `for p in $(pgrep -f pytest); do readlink /proc/$p/cwd; done`,
  `for p in $(pgrep -f pytest); do echo "$p $(readlink /proc/$p/cwd)"; done; kill 123`,
  `[ "$(readlink /proc/$p/cwd)" = "$PWD" ] && kill $p`,
  `ls -l /proc/[0-9]*/cwd 2>/dev/null | grep worktrees > /tmp/x`,
  `for p in /proc/[0-9]*/cwd; do readlink "$p" 2>/dev/null; done | sort -u > /tmp/x`,
  `find /proc/123/cwd /proc/456/cwd -maxdepth 0 -printf '%l\n' > /tmp/x`.
- [ ] Rule 1 in `_through_alias` (old or walk). It also judges an edit tool's path.
- [ ] Rule 2 in `_names_inside`, on `_word_paths` and on the words `_expanded_text_reaches` splits,
  for the zone with `writes_inside`, globs included.
- [ ] Rule 3: a helper gives the places of a word (`~` and variables expanded as `_resolve` does; a
  word whose first component still has an expansion gives none). `_is_zone_path`, `_names_inside`,
  `_changes_holder`, `_expanded_text_reaches` and `_glob_hits` judge those places too. A place that
  still has a glob is judged as a glob, any other as a path. A place in one of the session's own
  scratch folders keeps its exemption.
- [ ] Rule 3, bracket sets: one helper matches a name against a glob component (today's reading or
  the walker's, which `path_walk.py` makes public), and the zone checks use it in place of their own
  `fnmatch` calls. In that reading a set that holds a class by name stands for any one character; what
  still holds a class after that is read as its literal start and then anything.
- [ ] Rule 3, a literal place found for a glob is judged exactly as that path written plainly, a parent of
  a protected place included.
- [ ] Cost: a glob may give some thousands of places. The roots are resolved once per word, not once
  per place. A test: a hook call with a glob over 3,000 folders answers within 2 s.
- [ ] The refusal says: "write the folder's own path, not one under /proc or /dev/fd", when only
  the walk caused it.
- [ ] A test that a guard folder without `path_walk.py` blocks (as
  `test_a_missing_shell_words_module_blocks`).
- [ ] Corpus rows tagged `"alias"`: one per class for each of the four guards, and the harmless
  twins. Later tasks move the other guards' slots.
- [ ] Commit `fix(guard): judge a path where the kernel opens it`.

### Task 3: The project manager's permissions

**Files:** Modify `hooks/pm_permissions.py` (`_after_cd`, `_git_step`, `_temp_file_problem`,
`_body_file_problem`, docstring), `tests/hooks/test_pm_permissions.py`, corpus, rendered copy.

- [ ] Tests, not approved: `cd W && git push`, `git -C W push`, two `-C`, in a subshell, with the
  call's folder not the hook's, for each spelling and link, where W is a second repository on
  `main` and the hook's own folder is on a feature branch; the same for `git fetch`, `git log` and
  `gh pr create`; `--body-file` through such a link, relative and absolute.
- [ ] Tests, `CDPATH` in the hook's environment: `cd sub && git push` is not approved, `cd ./sub &&
  git push` and `cd /abs/sub && git push` are as today.
- [ ] Pins for today's right answers: a plain and a linked folder, `link/..` in `cd` and in `-C`, a
  `.git` file, `cd -`, `$OLDPWD`, `~-`, `GIT_DIR=`, `GIT_WORK_TREE=`, `export GIT_DIR`,
  `--git-dir`, `--work-tree`, `-c remote…`, `-c push.default`, `-c core.worktree`, `--config-env`,
  `CDPATH=` in the text, `env -C`, `pushd`, `cd old new`, `cd -P`, a path as the remote.
- [ ] Rule 5. The answer to a refused line names the folder and says to write its own path.
- [ ] A test that the hook without `path_walk.py` does not approve a line with a `cd`.
- [ ] Commit `fix(pm): approve no push from a folder the hook may misread`.

### Task 4: Written files behind wrappers

**Files:** Modify `hooks/prod_guard.py` (`_program_only_reads`), `hooks/shell_words.py` (a public
name for `_written_by_argument` that takes the program's name and its arguments),
`tests/hooks/test_prod_guard.py`, corpus, rendered copies.

- [ ] Test, one table: wrappers (none, an assignment, `env X=1`, `env -i`, `env -u X`, `command`,
  `nice`, `nice -n 5`, `nice -5`, `timeout 5`, `timeout -k 1 5`, `timeout -s KILL 5`, `time`, `!`,
  `if … then`, `nohup`, `exec`, `xargs`, `sudo`, `setsid`, `stdbuf -oL`, and each pair of the first
  eleven) × programs that write (`tee`, `tee -a`, `/usr/bin/tee`, `cp`, `mv`, `install`, `ln -s`,
  `rm`, `touch`, `mkdir`, `truncate -s 0`, `dd of=`, `sed -i`, `sort -o`, `rsync`, `git log
  --output=`) × a file of the user folder: all refused.
- [ ] Test, harmless: each wrapper × `tee /tmp/x` and `/usr/bin/tee /tmp/x` in a pipe from a read
  of the user folder keeps today's answer.
- [ ] Test: the value glued to a short option (`sort -oFILE`, `curl -oFILE`, `mytool -oFILE`), with
  and without a wrapper, for each protected place: refused. `cut -d/ -f2`, `sed -e s/a/b/`,
  `gcc -I/usr/include`, `tar -C/tmp` and `mysql -p` keep today's answer.
- [ ] Rule 4: `_program_only_reads` judges the files `each.argument_writes` names and those the
  arguments of the program it found name. `_expanded_text_reaches` reads `_word_paths` of each
  word.
- [ ] Commit `fix(guard): judge what tee writes behind a wrapper`.

### Task 5: OpenCode's guard

**Files:** Modify `hooks/opencode_server_guard.py` (`check_word`, `_directory`),
`tests/hooks/test_opencode_server_guard.py`, corpus.

- [ ] Tests, closed: from the profile's scratch folder, each spelling to the server's password
  (read) and to the profile's config (write), in Bash and by Read, Write, Edit and Grep; a
  `workdir` through such a link; another process's environment by way of `/dev/fd/../`.
- [ ] Tests, as today: `/proc/cpuinfo`, `/proc/self/status`, `/dev/null`, `/dev/stdout`, an
  ordinary link inside the project.
- [ ] Rule 6, with the hint. A test that the hook without the module refuses.
- [ ] Commit `fix(opencode): close paths that go by a process's own link`.

### Task 6: The secrets hook and the Codex gate

**Files:** Modify `hooks/deny_secrets.py` (`target_hit`, `login_in_path`, `reaches_codex_home`),
`hooks/codex_tool_gate.py` (`written`), their tests, corpus, rendered copies.

- [ ] Tests, secrets: a Write, Edit and NotebookEdit through each spelling is refused; a Read of
  `auth.json` through each spelling from a Codex home is refused, and by `<link>/sub/../auth.json`;
  `cat` of it likewise; ordinary links and `/dev/null` as today.
- [ ] Rule 7. A test that the hook without the module refuses. Commit
  `fix(secrets): follow a path where the kernel opens it`.
- [ ] Tests, gate: a patch and a `view_image` through each spelling are refused where the plain path
  is. Rule 9, in `written()` only. Commit `fix(codex): hand the guard the file Codex opens`.

### Task 7: Secret files through a linked folder

**Files:** Modify `hooks/deny_secrets.py` (`text_hit` for a path), its tests, corpus, rendered copy.

- [ ] Tests: Read, Grep and Glob of `<link>/id_rsa` where `<link>` leads to `.ssh`, and of a link to
  a `.env` file, are refused; a link to `.env.example`, to an ordinary folder and a repository with
  a component `.envrc.d/` keep today's answer.
- [ ] Rule 8, by the places of the walk and `secret_in_target`. If this needs more than the one
  function, stop and report: it then becomes a task of its own.
- [ ] Commit `fix(secrets): refuse a secret file read through a linked folder`.

### Task 8: Documents

**Files:** Modify `CHANGELOG.md` (`## Unreleased`), `docs/known-gaps.md` (Production guard,
OpenCode, Guards).

- [ ] One changelog entry: what is refused now, in each hook, and what to write instead.
- [ ] Known gaps: the limits of the spec; the harmless commands rule 2 and rule 6 now refuse
  (`mytool --stat /proc/123/root/etc/os-release > /tmp/x`).
- [ ] Commit `docs(guard): say what the path fix closes and what it does not see`.

## Checks at the end

- A differential against 1d52fe9 over the corpus, the words of the guards' own tests and the
  spelling tables: nothing refused there is allowed here. The list of what moved goes into the PR as
  counts by class.
- `simplify`, the fast check, the final review (it is asked for spellings the tables lack), then
  `python3 .coven/check.py full --base "$(git merge-base HEAD main)"`.
