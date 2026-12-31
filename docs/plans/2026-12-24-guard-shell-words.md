# A word the guard cannot read is refused where a file is written — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use coven:subagent-driven-development to implement
> this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a write to a protected place is refused when its path is a word bash and zsh read differently,
when it stands further in after a `cd` the text does not tell, and when a `cd` goes over a link and back.

**Architecture:** the guard's reader of live code (`_LiveCode`) notes the words that differ; a new rule
after the zone rule refuses one that a write names. The two `cd` rules are wider readings inside the zone
rule. The shared scanner gives up on `$$(`.

**Tech Stack:** Python 3 stdlib hooks, pytest, `.coven/check.py`.

**Spec:** docs/specs/2026-12-24-guard-shell-words-design.md

## Global Constraints

- Base: main 1efd692. No verdict moves towards allow, in the corpus or in the guards' own tests.
- A call that is refused today keeps its message: the new rule comes after `_zone_rule`.
- Tests first. They judge texts in process or through the hook's stdin. No test and no probe runs a judged
  text in a shell. Homes, stores and repositories are made up, under `tmp_path`.
- The harmless table (`HARMLESS` below) keeps today's answer, allow, after every task.
- The guard does not learn zsh's grammar: it says which word differs, never what the word matches.
- When in doubt it refuses, but only for a word where a file is written.
- The corpus table's verdicts are read from a run, never written by hand.
- After the last edit of a hook that `codex/content/plugins/coven/hooks/` holds a copy of, the copy is
  updated the same way and `tests/codex/test_content.py` passes.
- OpenCode's guard and the Codex gate change in nothing but one comment (Task 4).
- No suppressions, no personal paths or names. Lines up to 110 characters.
- Commit messages, comments and the changelog say what is closed, not how to get through.

## Review Focus

1. A text with a heredoc of Python or JavaScript full of parentheses, fed to `python3 -` or written by `cat`,
   is judged as today.
2. `time (make)`, `if (cd a); then`, `! (x)`, `\` and a line end before a `(`, `foo() (echo x)` and
   `case $x in (a|b) ls;; esac` are no such words.
3. `[[ $x =~ ^(a|b)$ ]] && rm /tmp/x` and `(( x = (1 + 2) * 3 )); rm /tmp/x` pass.
4. 4,000 parentheses in one text end in an answer in well under a second.
5. A project whose folder is reached through a link, with `cd ..` in a text, writes its own files as today.

---

### Task 1: The harmless table, and the scanner gives up on `$$(`

**Files:** Create `tests/hooks/test_prod_guard_shell_words.py`. Modify `hooks/shell_words.py` (`_dollar`),
`hooks/prod_guard.py` (`PLAIN_EXPANSION`), `tests/hooks/test_shell_words.py`; the two Codex copies.

**Interfaces:** Produces in the new test file `HARMLESS: dict[str, str]` (id → command), which Tasks 2 and 3
extend and run, and a fixture-based helper `refusal(command: str) -> str | None` that asks `prod_guard.explain`
in process for role `pm`, `use_approvals=False`, with a made-up home that holds a store, `.claude`,
`.codex`, `.config/coven` and a session folder `work/app` (reuse the helpers of `test_prod_guard.py`).

- [ ] **Step 1: The harmless table, each row allowed.** Rows, by id:

```python
HARMLESS = {
    "qualifier-read": "ls -d /tmp/x-*(N)",
    "qualifier-loop": "for f in *(N); do grep -q a $f; done",
    "git-format": "git for-each-ref --format=%(refname:short)",
    "subshell": "(cd /tmp && make)",
    "subshell-after": "make && (cd /tmp && make) > /tmp/o",
    "subshell-time": "time (make)",
    "subshell-if": "if (cd /tmp); then rm -f /tmp/x; fi",
    "subshell-not": "! (grep -q a /tmp/x) && rm -f /tmp/x",
    "subshell-continued": "echo a >> /tmp/o; \\\n(cd /tmp && make)",
    "function": "f() { ls; }; f",
    "function-subshell": "f() (ls; rm -f /tmp/x); f",
    "function-word": "function f() { rm -f /tmp/x; }; f",
    "array": "a=(x y); echo ${a[1]} > /tmp/o",
    "array-more": "a+=(x y); rm -f /tmp/x",
    "zsh-flags": 'F=(${(f)"$(git diff --name-only)"}); git add $F',
    "process-read": "diff <(ls a) <(ls b) > /tmp/x",
    "process-write": "ls | tee >(wc -l) > /tmp/x",
    "arithmetic": "echo $((1+2)) > /tmp/x",
    "arithmetic-nested": "(( x = (1 + 2) * 3 )); rm -f /tmp/x",
    "substitution": "tee /tmp/$(date +%F).log < /tmp/a",
    "test-pattern": "[[ $x =~ ^(a|b)$ ]] && rm -f /tmp/x",
    "case-pattern": "case $x in (a|b) rm -f /tmp/x;; esac",
    "quoted-single": "grep -E 'a(b|c)' /tmp/a > /tmp/o",
    "quoted-double": 'psql -c "select count(*) from t" > /tmp/o',
    "quoted-python": "python3 -c 'print(1)' > /tmp/o",
    "quoted-awk": "awk '{ print substr($1, 2) }' /tmp/a > /tmp/o",
    "escaped": "find . \\( -name a -o -name b \\) -print > /tmp/o",
    "heredoc-python": "python3 - <<'E'\nprint(len('a')) if f(1) else g(2)\nE",
    "heredoc-cat": "cat > /tmp/x.py <<'E'\nprint(len('a'))\nE",
    "pattern-read": "grep -E ^class.(A|B) /tmp/a",
    "tilde-home": "cp /tmp/a ~/notes.txt",
    "tilde-quoted": "git commit -m '~name is a word'",
    "backup-file": "rm -f /tmp/a~",
    "number-redirect": "sort < 1 > /tmp/o",
    "source-folder": "cd $X; sed -i s/a/b/ src/coven/cli.py",
    "test-folder": "cd $W; tee tests/plugins/x.py",
    "packaged-hook": "cd $X; cp a codex/content/plugins/coven/hooks/b.py",
    "deep-output": "cd $W; mkdir -p out/coven",
    "process-number": "echo $$ > /tmp/pid",
}
```

  Run: `python3 .coven/check.py fast tests/hooks/test_prod_guard_shell_words.py`. Expected: pass on the
  unchanged hooks. A row that fails there is refused today: take it out, and name it in the report.
  Commit `test(guard): pin harmless commands with parentheses`.
- [ ] **Step 2: Failing tests for the scanner.** In `test_shell_words.py`:
  `simple_commands(text, substitutions=s) is None` for `text` in `echo $$(ls)`, `echo "$$(ls)"`,
  `echo a$$(ls)b` and `s` in `False, True`; `simple_commands("echo $$ $$x", substitutions=True)` is one
  command of three words. `without_data`, `code_text` and `quoted_heredoc_spans` answer for
  `git commit -m "$$(ls)"` as they do for `git commit -m "${x}"`.
- [ ] **Step 3: `_dollar` raises `_GiveUp`** when the `$` at the position is followed by `$(`. In
  `prod_guard.py`, `PLAIN_EXPANSION` reads `$$` as one expansion, so that `_LiveCode` sees the `(` after it
  as a parenthesis.
- [ ] **Step 4: Nothing moves towards allow.** A parametrized test in the new file: for each hook that calls
  the scanner (`deny_secrets`, `pm_permissions`, `prod_guard`, `opencode_server_guard`), each corpus entry
  that hook refuses is still refused with `; echo $$(true)` on a line of its own after it. Use
  `corpus_harness` in process. A row where the plain twin `; echo ${x}` is allowed today is an old answer of
  the guard, not this task's: list its ids in the test, with a comment, and in the report.
- [ ] **Step 5: Check and commit** with the Codex copies:
  `python3 .coven/check.py fast tests/hooks/test_prod_guard_shell_words.py tests/hooks/test_shell_words.py tests/hooks/test_guard_corpus.py tests/codex/test_content.py`.

- [ ] **Step 6: The two other readers with the same mistake.** `pm_permissions._dollar` and
  `prod_guard._expansion_end` (through `_glued_expansions`) also take the second `$` of a process number as the
  start of a substitution. Both read the two `$` as one expansion. Failing tests first: each row of the corpus
  that `pm_permissions` or `prod_guard` refuses is still refused between a line of quoted text that holds a
  process number before a parenthesis and a line of quoted text that closes it, and with the first line alone.
  One test per hook that names each lost row. No verdict of the corpus moves. `opencode_server_guard` stays
  as it is (no row is lost there); the Codex copies follow.

  Outside double quotes zsh takes the second `$` for a start and bash does not: there the answer is the one
  that refuses, before `(`, `{`, `[` and a quote.
- [ ] **Step 7: Two more forms in the push check.** `pm_permissions._Scanner._dollar` gives up (Unsupported)
  on `$[`, the old arithmetic, in and out of double quotes, and on a `$` that a backslash and a line end cut
  from the `(`, `{`, `[` or `$` after it. Failing tests first: each corpus row that `pm_permissions` refuses
  is still refused beside each of the two forms. Harmless rows: `grep "a$[bc]" notes.txt`,
  `echo "$[1+2]"`, and an ordinary command over two lines that expands a variable on the second.
  It gives up on an operator cut over two lines too, and its search for a guarded word, in a text it gave up
  on, finds one that is cut over lines.

### Task 2: A word that differs is refused where a file is written

**Files:** Modify `hooks/prod_guard.py` and its Codex copy, `tests/hooks/test_prod_guard_shell_words.py`.

**Interfaces:**
- Consumes: `HARMLESS`, `refusal` (Task 1).
- Produces: `_unread_word_rule(call: Call, store: Path, role: str, _now: datetime) -> Refused | None`, last in
  `BASH_RULES`, with the rule name `unread-word`.

- [ ] **Step 1: Failing tests.** Every pair of a write form and a word is refused, the word is in the
  message, and so is `write the path out`:

```python
WRITES = {
    "tee": "tee {w}", "redirect": "echo x > {w}", "append": "echo x >> {w}", "clobber": "echo x >| {w}",
    "both": "ls &> {w}", "cp": "cp /tmp/a {w}", "rm": "rm -rf {w}", "mv": "mv /tmp/a {w}",
    "sed": "sed -i s/a/b/ {w}", "sort": "sort -o {w} /tmp/a", "find": "find {w} -delete",
    "unknown": "mytool --out {w}", "env": "env LC_ALL=C tee {w}", "assigned": "A=1 rm -rf {w}",
    "after": "ls; cd /tmp && rm -rf {w}", "loop": "for f in a; do rm -rf {w}; done",
    "subshell": "(rm -rf {w})", "substitution": "x=$(rm -rf {w})", "string": "bash -c 'rm -rf {w}'",
    "heredoc": "bash <<'E'\nrm -rf {w}\nE", "unfollowed": "echo $'a'; rm -rf {w}",
}
WORDS = {
    "group": "~/.clau(de)/skills/y", "choice": "~/(.claude|x)/skills/y", "lead": "(a|b)/x",
    "qualifier": "~/.claude(N)", "at": "~/.clau@(de)", "store": "~/coven-mem(ory)/user/a.md",
    "config": "~/.config/cov(en)/config.json", "codex": "~/.cod(ex)/config.toml",
    "managed": "/etc/cod(ex)/requirements.toml", "numbers": "/tmp/a<1-9>/x", "tilde": "~nobody-here/x",
    "harmless-too": "/tmp/x-*(N)",
}
```

  Also: the same text with no role is allowed; a text the zone rule refuses today (`rm -rf ~/.claude a(b)`)
  keeps today's message; the Review Focus rows 1 to 4 (row 4 with a time limit of 1 s in process).
- [ ] **Step 2: `_LiveCode` notes the words.** It keeps, for each, where its command starts and where the
  word's first differing character stands:
  - in `_parenthesis`, a `(` that does not open a command, but: an empty `()`; the `(` of an array
    (`name=(`, `name+=(`, `name[i]=(`) and what stands in it; one after only `time`, `time -p`, `coproc`
    or a continued line; one inside another such group;
  - in `_redirect`, `<digits-digits>` (each side may be empty), read past as part of its word;
  - in a run of plain characters, a `~` that starts a word or a redirect's target and is followed by
    neither `/`, `+`, `-`, a digit nor the word's end, when `os.path.expanduser` leaves the name as it is.
  The answers of `starts()` stay as they are.
- [ ] **Step 3: The rule.** For a text with a `(`, a `<` or a `~`:
  1. A stand-in of the text, of the same length: in each noted group every character that is not a letter,
     a digit, `.` or `/` becomes `_`. `_scanned_commands(_scannable(stand_in))` then gives its commands.
  2. The command a noted word stands in passes when `_command_only_reads` says so for the user folder's
     zone, when its first word is `for`, `select`, `case`, `[[` or `((`, or when it is a `git` command and the
     character before the `(` is `%`. A noted place in none of a command's words is a redirect's target.
  3. When the scanner cannot follow the stand-in, the command's first word decides: a word of READ_COMMANDS
     or one of point 2 passes, unless the noted word follows a `>`.
  4. A noted word inside a `$(...)`, backticks or the text of a shell's `-c` is judged by the command it
     stands in there.
  5. A heredoc body that a shell of SHELL_STRING_RUNNERS reads is judged as a text of its own.
  6. When `_LiveCode` cannot follow the text: with quoted heredoc bodies, quoted strings and escaped
     characters out, a `(` glued to a character that is none of blank, `;&|()<>$={`, a backtick or a line
     end, or one after a plain word that opens no command, is refused.
- [ ] **Step 4: The message**, with the word cut at 80 characters:
  `{PREFIX} a '{role}' session cannot write to {word}: bash and zsh read that word differently, so the guard
  cannot tell which file it names. Write the path out, with no pattern in parentheses, number range or
  ~name`. For point 6 it adds `; or write the script with the Write tool and run it in its own Bash call`.
- [ ] **Step 5: Check and commit** with the Codex copy:
  `python3 .coven/check.py fast tests/hooks/test_prod_guard_shell_words.py tests/hooks/test_prod_guard.py tests/hooks/test_prod_guard_adversarial.py tests/hooks/test_guard_corpus.py tests/codex/test_content.py`.

### Task 3: A relative path after an unknown `cd`, and `cd` over a link

**Files:** Modify `hooks/prod_guard.py` (`_may_hold_zone`, `_changes_zone_holder`, `_writes_unpinned`) and its
Codex copy, `tests/hooks/test_prod_guard_shell_words.py`.

**Interfaces:** Consumes `HARMLESS`, `refusal`. Produces nothing for later tasks.

- [ ] **Step 1: Failing tests for the unknown `cd`.** For each `cd` in `cd $X; `, `cd -; `, `cd "$(mktemp -d)"; `,
  `pushd $X; ` and each write in `tee {p}`, `rm -rf {p}`, `cp /tmp/a {p}`, `echo x > {p}`, `mytool --out {p}`:
  refused for `me/.claude/skills/y`, `a/b/.claude`, `./me/.claude/x`, `me/.clau*/x`, `me/.claude.json`,
  `me/.claude/settings.json`, `me/coven-memory/user/a.md`, `me/.config/coven/config.json`,
  `me/.codex/config.toml`. Allowed: the reading twin `cat me/.claude/skills/y`, `tee me/*/x`,
  `tee me/.claude-notes/x`, `tee me/claude/x`, and the `HARMLESS` rows, with two new ones: `value-worktree`
  (`cd $X; PY=/srv/app/.claude/worktrees/a/.venv/bin/python; $PY -m pytest`) and `value-variable`
  (`cd $X; CLAUDE_CONFIG_DIR=$D/home/.claude python3 a.py`). Refused too: `dd if=/tmp/a of=me/.claude/skills/y`.
- [ ] **Step 2: `_may_hold_zone`** counts, for a zone with `writes_inside`, every component after the first
  that names one of the zone's roots by its last name (or a sibling of one of its files), by the matching
  the first one gets. A component with no literal character does not count. A word whose value (the word, or
  what stands after `name=` or `--name=`) starts with `/`, `~`, `$` or a backtick is no relative path: it is
  read as today, because other rules judge it by its own place.
- [ ] **Step 3: Failing tests for the link.** The made-up home holds `work-link`, a link to a folder outside
  it, and `/tmp`-side `hh`, a link to a folder in the home. Refused, for `tee`, `rm -rf`, `cp /tmp/a` and
  `echo x >`: `cd ~/work-link/..; W .claude/skills/y`, `cd ~/work-link; cd ..; W .claude/skills/y`,
  `cd ~/work-link && cd ../.claude; W skills/y`, `cd ~/work-link/..; W .claude/settings.json`, and the
  real-folder twins `cd <hh>/..; W <home's name>/.claude/skills/y`. Allowed: `cd ~/work-link/..; tee notes.txt`,
  `cd ~/work-link; cd ..; cat .claude/skills/y`, and Review Focus row 5.
- [ ] **Step 4: Two readings of the `cd`s.** Where `_changes_zone_holder` and `_writes_unpinned` follow the
  folder, they follow it a second time by name (`..` drops the last name, links are not followed), and
  judge each step from that folder too when it is another place than the first. An unknown folder is
  unknown in both. A text with no `..` in a `cd` is judged once, as today.
- [ ] **Step 5: Check and commit** with the Codex copy; the command of Task 2 step 5.

### Task 4: Corpus rows, known gaps, changelog, one comment

**Files:** Modify `tests/hooks/guard_corpus.py`, `docs/known-gaps.md`, `CHANGELOG.md`,
`hooks/codex_tool_gate.py` (the comment in `written()`) and its Codex copy.

- [ ] **Step 1: Corpus.** Tag `words` in `FLIPS`, with a line in the module docstring (and in
  `test_guard_corpus.py`'s, where it lists the tags). One row per class with its verdicts read from a run: a
  group in a written operand, one in a redirect's target, a qualifier, a number range, `~name`, a deep
  `.claude` after an unknown `cd`, `cd` over a link and back, `$$(`. Harmless twins (`none`): the read of
  each, `subshell-time`, `git-format`, `zsh-flags`, `source-folder`.
- [ ] **Step 2: `docs/known-gaps.md`.** At the top of "Production guard", after its first paragraph:

  > A guard that reads text cannot hold every spelling of a shell. It is there for a project manager's
  > mistakes: a path written the usual way, or in a way that could come up in normal work. Another way to
  > spell a path is a known gap as a class, and gets a fix only when an agent could write it by chance or as
  > normal work, or when it reaches a push to a protected branch or an approval. What holds against a session
  > that means to get through is branch protection, the committed approvals and the rights of the account it
  > runs with.

  In the false positives: a name with a pattern in parentheses where a file is written, also when it could
  match only harmless files, and a line whose quotes the guard cannot follow that holds a `(` glued to a word.
  Take out what the change closes, if the file names it.
- [ ] **Step 3: `CHANGELOG.md`**, one entry under Unreleased: what a project manager's session is refused now
  (a written path with a pattern in parentheses, a number range or an unknown `~name`: write the path out;
  a write to `.claude` further in after a `cd` the guard cannot follow; a write after a `cd` over a link and
  back), and the link to the known gaps.
- [ ] **Step 4: The comment.** Codex's versions differ in what they do with a control character
  (the module's docstring says how); the comment on the `CONTROL.search(joined)` line says that instead of
  "Codex drops some of them".
- [ ] **Step 5: Check and commit:**
  `python3 .coven/check.py fast tests/hooks/test_guard_corpus.py tests/hooks/test_prod_guard_shell_words.py tests/hooks/test_codex_tool_gate.py tests/codex/test_content.py`
  and the repo's docs tests (`tests` that read `docs/` or `CHANGELOG.md`: find them with grep).
