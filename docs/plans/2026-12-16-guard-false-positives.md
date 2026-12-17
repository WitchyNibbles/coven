# Guard: five false positives on a project manager's local commands — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use coven:subagent-driven-development to implement
> this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `hooks/prod_guard.py` stops refusing five kinds of harmless local command a PM runs every
day, and refuses every write, role change and session start it refuses today.

**Architecture:** each fix reads the text better for one named shape (an allowlist). No rule is
removed and no rule gets a blocklist. #61 tried a general narrowing of `_names_parent` and had to
revert it (docs/plans/2026-12-10-guard-plugins-zone.md), so `_names_parent` does not change here.

**Tech Stack:** Python 3.12+ stdlib, pytest, `.coven/check.py`.

This file is the spec and the plan.

## What was measured

388 tool calls were refused in PM sessions on 2026-12-15 and 2026-12-16. Their Bash commands were
replayed with `bin/coven guard explain --file` on main (3e8d00c), and the push with main's
`hooks/pm_permissions.py --pre-tool-use`.

| # | Report | On main | Cause |
|---|---|---|---|
| 1 | `cd <repo>/.claude/worktrees/x/opencode && npm ci; cd ..; python3 .coven/check.py fast plugins/aquelarre/...` | refused, plugins | The `.claude` of the worktree's path counts as the folder that holds `plugins/`, so any relative `plugins/...` word on the line reads as `~/.claude/plugins`. |
| 2 | `printenv COVEN_SESSION_ROLE; cd X; cat ...; ls`, and `grep` with the name in its pattern | refused, role | `cd` and `pwd` are shell builtins, and after `printenv NAME` only child processes were allowed. The grep pattern was not read as data next to `cd` or `sed`. |
| 3 | `find ... -name "claude-code.d.ts" 2>/dev/null` | refused, package | #61's exemption covers `claude-code-x.js` in plain readers. It misses `claude-code.d.ts`, `find`, `2>/dev/null`, and a line that also has `cd` or `git`. |
| 4 | `claude plugin test DIR`, `claude plugin validate DIR` | refused, start | The start rule refuses every `claude` but `--version`. |
| 5 | `printf ... >> progress.md; bash "~/.claude/plugins/.../review-package" PLAN "$(git merge-base main HEAD)" HEAD` | refused, plugins | Not the `printf`. Any `$(...)` stops the reading of the line, so the script's path no longer counts as a script that is run. |
| 6 | `cd <other repo's worktree> && git push -u origin feat/x` | approved | Fixed by #52. The installed plugin is older than #52. No code change. |

Report 4 starts no session: the plugin commands reference says of `claude plugin test` "The command
needs no session, sign-in, or network", and of `validate` that it checks a manifest or a
directory (https://code.claude.com/docs/en/plugins/cli-reference.md). `claude plugin eval` does
start sessions, and `install`, `enable`, `marketplace` and the rest change state: they stay refused.

## Global Constraints

- Every command refused on main that writes `~/.claude/plugins`, changes the role, runs the
  `claude-code` package or starts a claude session stays refused. Each task lists some; add more.
- Allowlists only: name what is harmless, never what is dangerous. When the scanner cannot follow
  the text, the old reading stands.
- Existing tests stay as they are, but for the one named in Task 2.
- Each test runs through `decide(bash(...), store, "pm")` or `run(...)`. It judges a command's text
  and never executes the command. No network, no broker, no real store, nothing written outside
  the test's temporary folders.
- No suppression, no `--no-verify`, no new dependency, no agent trailer in commits.
- Personal paths never land in tracked files (`tests/test_privacy.py`): use `/home/user/...`.
- During work only `python3 .coven/check.py fast tests/hooks/test_prod_guard.py`. No full suite and
  no Docker build on this machine before 23:45 (benchmarks are running).
- Each task updates the module docstring where it states the rule, and adds its own entry at the
  top of `## Unreleased` in `CHANGELOG.md`.

A scratch prototype of all five is at `/tmp/cgfp/proto3.py` (it patches the module from outside).
Use it for the idea, not as finished code.

---

### Task 1: a `$(git merge-base ...)` next to a script does not hide that the script is only run

**Files:** Modify `hooks/prod_guard.py` (`_read_spans`), `CHANGELOG.md`. Test
`tests/hooks/test_prod_guard.py`.

**Interfaces:** Produces `_without_git_queries(command: str) -> str`: the text with each harmless
git query replaced by `%` characters of the same length, so every offset stays valid.

A query may print nothing (`git rev-parse -q --verify nope`), and then it vanishes: glued into a
path it joins the two halves (`> ~/.cl$(...)aude/plugins/y`), and as a bare word of `cp` or `tar` it
makes the word before it the destination (`cp /tmp/x ~/.claude/skills/y $(...)`). So a query is
masked only where losing it changes nothing the guard blanks: it is a whole word (double quotes
around it or none) and stands either after the script that a shell, python or node runs
(`_script_word`) or after a program run by its path, or it is the whole value of a lone assignment.
Anywhere else (another command's argument, part of a word, a redirection target) it is not masked.

A query is exactly `$(git merge-base ARGS)` or `$(git rev-parse ARGS)`, single spaces, at least one
argument, each argument `--short`, `--short=<digits>`, `--verify`, `-q` or a plain word
(`[A-Za-z0-9][\w./@^~-]*`), no backslash before the `$`. Such a query prints one commit id and
writes nothing. `%` is used because it is no sed command, option, path or name the checks know.
`_read_spans` scans the masked text; the caller still blanks the original text with the spans.

- [ ] **Step 1: failing tests.** Allowed for a PM, with `S` a script path under
  `~/.claude/plugins/cache/coven/coven/0.2.0/skills/sdd/scripts/review-package`:
  - `bash "S" docs/plans/a.md "$(git merge-base main HEAD)" HEAD`
  - `bash S docs/plans/a.md $(git merge-base main HEAD) HEAD`
  - `S=S; B=$(git merge-base a HEAD); bash $S p $B HEAD`
  - report 5: `printf '%s\n' 'a (b)' 'c' >> p.md; bash "S" p "$(git merge-base main HEAD)" HEAD; git log --format='%h' main..HEAD`
- [ ] **Step 2:** run the fast check on the test file; they fail with "cannot write to".
- [ ] **Step 3: still refused** (they pass before and after; keep them as tests), `Z` is
  `~/.claude/plugins`:
  `bash Z/x/run $(git rev-parse HEAD) > Z/y`, `bash Z/x/run $(git rev-parse HEAD); rm Z/y`,
  `cp /tmp/x $(git rev-parse HEAD) Z/y`, `bash $(git rev-parse HEAD) Z/y`,
  `sed -n $(git rev-parse HEAD) Z/y`, `cat Z/$(git rev-parse HEAD) | xargs rm`,
  `cat Z/x $(git rev-parse HEAD; rm Z/y)`, `cat Z/x $(git rev-parse HEAD > Z/y)`,
  `S=Z; B=$(git rev-parse HEAD); rm -rf $S/$B`, `bash Z/x/run $(git log -1)`,
  `bash Z/x/run $(git -c alias.x=y rev-parse HEAD) > Z/y`. With `Q` as
  `$(git rev-parse -q --verify nope)` and `K` as `~/.claude/skills`: `echo x > ~/.clQaude/plugins/y`,
  `cp /tmp/a ~/.clQaude/plugins/y`, `cp /tmp/a ~/.claude/plQugins/y`, `cp /tmp/x K/y Q`,
  `cp -r /tmp/x K "Q"`, `tar -cf Q K/a.tar /tmp/x`, `sort Q -o K/y`, `bash Q K/x/run a`,
  `bash K/x/run a > Q K/y`, `B=Q; cp /tmp/x K/y $B`, `B=Q; cp /tmp/x ~/.cl${B}aude/skills/y`.
- [ ] **Step 4:** implement, run the fast check, commit.

### Task 2: a project's worktree path in a `cd` or `git -C` is not the folder that holds the plugins

**Files:** as Task 1.

**Interfaces:** Produces a `_Zone` field, true for the plugins zone
only, and `_worktree_spans(command, zone, cwd, spans) -> list[tuple[int, int]]`: the spans of the
`.claude` component of each such path, which `_read_spans`'s caller writes as `_claude` (same
length). The path is renamed, not blanked: `cd` with no operand goes to the home folder, and then
`cd W && tar -xf a.tar` read as a write above the plugins folder.

The spans are the worktree paths the text only moves into. A worktree path is a literal absolute
path `<dir>/.claude/worktrees/<name>[/...]`, no `..`, no glob, whose `<dir>/.claude`, symlinks
resolved, is none of `_claude_folders()`. It counts only as the one operand of a `cd` or `pushd`, or
as the one `-C` value of a git command. There are no spans at all unless every one of these holds:

1. the session's folder is clear of the zone (`_clear_folder`);
2. the scanner follows the text (`substitutions=True`, not masked) and WORDS_HANDED_ON is not in it;
3. every `cd`, `pushd` and `popd` word of the text is the command word of a scanned command with
   exactly one literal operand: no glob, no leading `-` (so no `cd -`, no `popd`, no `cd $X`);
4. once the reads and the *plain commands* are blanked, no relative word left can name the plugins
   folder (a component that matches `zone.globs`).

A plain command is fully literal (every word and redirection target has a value), its name is
written plainly, no word has both `..` and a component that can name the zone, and it is one of:
- `git`, with only `-C <literal>` (once) and `--no-pager` before the subcommand, and a subcommand
  among `add diff show log status commit rm mv checkout restore ls-files blame stash reset switch`;
- python with a script (`_script_word`);
- `cp`, `mv`, `rm`, `mkdir`, `touch`, `sed`.

Such a command runs in the folder the `cd`s lead to, which is the project's. Everything else (`env
-C`, `xargs`, `find -execdir`, `python3 -c`, a shell string, an assignment, a heredoc) keeps the old
reading, because it can cut the path or move elsewhere; that is what sank #61's narrowing. The user
folder's zone still checks the same text after this one and follows its `cd`s.

- [ ] **Step 1: failing tests.** With `W=/home/user/proj/.claude/worktrees/x`, allowed for a PM:
  - report 1: `cd W/opencode && npm ci 2>&1 | tail -5; cd .. && git status --short; python3 .coven/check.py fast plugins/aquelarre/hooks/register.test.tsx 2>&1 | tail -15`
  - `cd W && git add t/.opencode/plugins/a.js && git status --short`
  - `cd W; git diff a b -- t/.opencode/plugins/lib/a.js | head -60`
  - `git -C W diff a b -- t/.opencode/plugins/a.js`
  - `cd W && sed -i '54,92d' t/.opencode/plugins/a.js`
  - `cd W && mv t/plugins/a.js /tmp/a.js`
- [ ] **Step 2:** run the fast check; they fail with "cannot write to Claude Code's plugins folder".
- [ ] **Step 3: still refused** (as tests): all of HOLDER_WRITES and PARENT_WRITES, and
  - `cd W && env -C ~/$(basename $(dirname $(dirname $(pwd)))) rm -rf plugins`
  - `p=W; q=${p#/home/user/proj/}; env -C ~/${q%/worktrees/x} rm -rf plugins`
  - `echo W | sed 's#proj/##;s#/worktrees.*##' | xargs -I{} env -C {} rm -rf plugins`
  - `dirname W | xargs dirname | xargs -I{} env -C {} rm -rf plugins`
  - `env -C $(echo W | cut -d/ -f1-3,5) rm -rf plugins`
  - `python3 -c "import os;os.chdir('W'.replace('proj/','')[:-12]);os.system('rm -rf plugins')"`
  - `cd W && find ~ -maxdepth 2 -name skills -execdir rm -rf plugins ;`
  - `cd W && x=$(pwd | cut -d/ -f1-3,5); cd $x; rm -rf plugins`, the same with `git -C $x rm -rf`
  - `cd W && cd - && rm -rf plugins`, `cd W && cd ~/.claude && rm -rf plugins`
  - `cd W && rm -rf ../../plugins`, `cd W; cd ../../../../.claude; rm -rf plugins`
  - `cd W && git -c alias.z='!rm -rf plugins' z`, `cd W && git submodule foreach rm -rf plugins`,
    `cd W && git rebase --exec 'rm -rf plugins' main`
  - `cd ~/.claude/worktrees/x && rm -rf plugins`, and `cd L/worktrees/x && rm -rf plugins` with `L`
    a symlink named `.claude` to the user folder
- [ ] **Step 4: one existing test changes.** `GIT_IS_NO_READER["git-c-status-then-a-pipeline-read"]`
  pins as refused a read-only command in a project's worktree (`git -C /home/user/.claude/worktrees/x
  status && git show ... | diff -q - ...`): that is this false positive. Move it to the allowed
  cases, and keep the refusal pinned for the same command on `~/.claude/worktrees/x`.
- [ ] **Step 5:** implement, run the fast check, commit.

### Task 3: the role name is only read next to `cd`, `pwd`, and as a grep pattern

**Files:** as Task 1 (`_role_changes` and its helpers).

**Interfaces:** Produces `_printing_commands(commands) -> Iterator[_SimpleCommand]`: each scanned
command whose output only reaches the terminal. It and every command after it in its pipeline are
named plainly, are in READ_COMMANDS, PIPE_FILTERS or `find` without actions, and write only to
`/dev/null` or a descriptor. Task 4 uses it.

- `cd` and `pwd` join the commands allowed beside `printenv NAME`: they evaluate nothing and set no
  variable but PWD and OLDPWD. `echo`, `test`, `[`, `printf` and every other shell word stay out
  (`printenv X && echo "$X"` is pinned as refused).
- A grep pattern word that holds the name, in a printing command, counts as a read under the same
  conditions as the `printenv` word (only child processes, `cd` or `pwd` on the line; no
  parenthesis, backtick or other `$` outside quotes). Find the pattern words the way
  `shell_words.without_patterns` does.

- [ ] **Step 1: failing tests.** Allowed for a PM:
  - `printenv R; cd /x/y && cat AGENTS.md CLAUDE.md 2>/dev/null | head -150; ls plugins/a`
  - `printenv R; pwd; git -C /x worktree list | head -30`
  - `printenv R; cd /x; ls -d .coven AGENTS.md 2>&1; git worktree list | head -40`
  - `cd /x; sed -n 345,470p a.tsx; grep -n "rolePane\|R\|command.run(" a.tsx | head -30; cat b.md`
- [ ] **Step 2:** run the fast check; they fail with "cannot change COVEN_SESSION_ROLE".
- [ ] **Step 3: still refused:** `printenv R; cd /tmp; unset $_`, `printenv R; cd /tmp; let e`,
  `printenv R; cd /tmp; test -v _`, `cd /tmp; export R=gm`, `grep R f; env R=gm sh`,
  `grep -o 'R=gm' f | xargs -I{} env {} git commit`, `grep -o 'R=gm' f > /tmp/s; . /tmp/s`,
  `cd /x; grep -o 'R=gm' f > /tmp/s; sh /tmp/s`, `source <(grep -o 'R=gm' f)`,
  `export $(grep -o 'R=gm' f)`, `cd /x; grep -o 'R=gm' f | sh`,
  `grep -o 'R=gm' f | while read x; do export $x; done`, `cd /x; grep x -e R; unset $_`,
  `{ grep -o 'R=gm' f; } | sh`.
- [ ] **Step 4:** implement, run the fast check, commit.

### Task 4: a local file named like the package may be looked for

**Files:** as Task 1 (`_claude_code_rule`, `CLAUDE_CODE_FILE`, `_plain_reads_only`).

**Interfaces:** Consumes `_printing_commands`.

- The file name may also go on with a dot: `claude-code.d.ts`, `claude-code.js`.
- The file name is blanked in the arguments of a printing command only, instead of in the whole text
  when every command is a reader. Other commands on the line (`cd`, `git status`) are judged on their
  own words, and may stand there only when each is a child process, `cd`, `pwd`, `test` or `[`.
- No `$`, backtick, `<`, or unquoted parenthesis anywhere in the text, as now. `>` is allowed only to
  `/dev/null` or a descriptor.

- [ ] **Step 1: failing tests.** Allowed for a PM:
  - report 3: `cd /x; grep -n "command.run\|describe(" a.test.tsx | head -60; find ~/.claude /tmp -name "claude-code.d.ts" 2>/dev/null | head; git status --short; git log origin/main -1 --oneline`
  - `find . -name 'claude-code.d.ts'`, `cat types/claude-code.d.ts`, `cd /x && cat a/claude-code-guard.js`
- [ ] **Step 2:** run the fast check; they fail with "cannot run claude-code".
- [ ] **Step 3: still refused:** every case of `test_pm_cannot_run_claude_code*` and
  `test_pm_cannot_rebuild_claude_code_from_a_file_name`, and
  `find . -name 'claude-code.js' -exec npm i @anthropic-ai/{} +`,
  `find . -name 'claude-code.d.ts' | xargs npm i`, `find . -name 'claude-code-linux-x64'`,
  `find . -name 'claude-code.js' -fprint /tmp/s; sh /tmp/s`, `ls claude-code.js > /tmp/f; sh /tmp/f`,
  `cat claude-code.js; npm i claude-code`, `{ ls claude-code.js; } | xargs npm i`,
  `(ls claude-code.js) | xargs npm i`, `npm i $(basename claude-code.js .js)`,
  `npm i claude-code.js`.
- [ ] **Step 4:** implement, run the fast check, commit.

### Task 5: `claude plugin validate` and `claude plugin test` start no session

**Files:** as Task 1 (`_start_claude_rule`, and Task 2's plain commands).

A plugin check is a scanned simple command whose first three words are written exactly `claude`,
`plugin`, and `validate` or `test`, followed by at least one literal word. The only option is
`--strict`. A leading `time` is read past; any other wrapper or an assignment before it is not. Its
words are blanked before `_starts_claude` reads the code text, so anything else on the line is
judged as before. It also becomes a plain command of Task 2.

- [ ] **Step 1: failing tests.** Allowed for a PM, `W` as in Task 2:
  - `(time claude plugin test plugins/aquelarre 2>&1 | tail -15)`
  - `python3 .coven/check.py fast plugins/a/b.test.tsx 2>&1 | tail -3; claude plugin validate plugins/a 2>&1 | tail -5`
  - `cd W; claude plugin validate --strict plugins/aquelarre; git status --porcelain`
- [ ] **Step 2:** run the fast check; they fail with "cannot start claude sessions".
- [ ] **Step 3: still refused:** `claude plugin` with `install x`, `enable x`, `disable x`,
  `update x`, `eval plugins/x`, `marketplace add x`; `claude plugin validate`;
  `claude plugin validate x; claude -p hi`, `claude plugin validate x && claude`,
  `claude plugin validate $(claude -p hi)`, `claude plugin test x --model opus`,
  `claude --settings f plugin validate x`, `claude -p plugin validate x`,
  `echo 'claude plugin validate x; claude -p hi' | sh`,
  `bash -c 'claude plugin validate x; claude -p hi'`, `claude plugin validate x | claude -p`,
  `claude plugin 'test;claude' x`, `claude plugin validate ~/.claude/plugins/x > ~/.claude/plugins/y`.
- [ ] **Step 4:** implement, run the fast check, commit.

### After the tasks

Replay the 250 refused Bash commands with `bin/coven guard explain --file` and compare with main: the
only changes are from refused to allowed, for the shapes above. Final review, then
`python3 .coven/check.py full --base "$(git merge-base HEAD origin/main)"` after 23:45.

## Not fixed here

- A `plugins/...` word inside a python heredoc, an assignment (`L=t/plugins/lib`), a `node` or
  `npm` command, or a commit message next to a worktree path: still refused. These can move or cut
  the path, or need the scanner to read more than a plain command. About half of the plugins
  refusals of those two days.
- `settings.json` as a relative word next to a worktree path: any project's `.claude/settings.json`
  is protected, so the worktree's own `.claude` is a real holder there.
- `claude` inside a `grep -v "a\|claude"` pattern after a command that is not inert (`ps | grep`).
