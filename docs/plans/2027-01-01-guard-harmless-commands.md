# The guard lets some harmless commands pass: plan

**Spec:** `docs/specs/2027-01-01-guard-harmless-commands-design.md`. It is the authority; where this
plan and the spec differ, the spec holds.

## Constraints for every task

- A case is text for the hook's own functions, with a made-up home. No test or script runs one.
- No existing refusal case changes its answer, but for the 19 plain reads of the store or the plugins
  folder that rule 1 turns round (the spec's table under Tests names them). Any other test that would
  have to change is a stop, not an edit.
- A rule is an allow-list. A text the hook cannot read is refused as before.
- Every loosened form has its dangerous twin in the same table, and at least as many refused rows as
  passing ones.
- `hooks/` is the source. `codex/content/plugins/coven/hooks/` is rendered by
  `uv run python -m coven.codex.content`.
- The repo is public: made-up names only, and no text that says how to get around a guard.
- One commit for each rule, its tests in the same commit.

## Task 1: the production guard (rules 1, 2 and 4)

Files: `hooks/prod_guard.py`, `tests/hooks/guard_corpus.py` or the file beside it that holds such rows,
`tests/hooks/test_prod_guard.py`, the rendered copies.

- [ ] Rule 1. The store and the plugins folder are also asked through a zone that has the reading
  flags of `_claude_folder_zone` (`readers`, `copy_reads`, `cd_reads`, `loop_reads`, `shell_reads`) and
  `writes_inside`, and that is used for one question only: does the whole text only read. A yes lets
  the text pass for that zone. The store's own flags stay as they are.
  Pass: `cat`, `sed -n`, `grep -rn ... | head`, `rg`, `ls`, `find -name`, a redirect to
  `/dev/null`, a glob after a `cd` that reaches the store.
  Refused: each write, move, link and delete; a redirect to any other file; `cp`, `tee` and `uniq`; a
  variable, an assignment or a loop; `rg -z` and `diff -l`; `sed -i` and sed's `w`; `find` with an action;
  `xargs rm`; `sort -o`; a script in the store; a file of the store handed to a shell, in one step or
  two; git in the store; a read beside a test run; `tar` with `--remove-files` or `TAR_OPTIONS`;
  `rsync --remove-source-files`; `rg --pre`; an interpreter that opens a store file.
- [ ] The question is asked once for each call. Count the calls in a test, as the tests on the guard's cost do.
- [ ] Rule 2. The glob test of the config and settings zones is left out when the whole text only
  reads, `_cds_clear` holds and no part of the glob word can name the holder.
  Pass: a recursive grep over `src/coven/**/*.py`; `ls s*` after a `cd` to a worktree below `.claude`.
  Refused: the same `ls s*` in `.claude` itself, `cat .c*/s*.json`, `cat .claude/s*.json`, the files by
  name, a glob in a text with a brace, a program that is not on rule 1's list, any write by a glob.
- [ ] Rule 4. A quoted search pattern of `grep` or `rg` is set aside also when the other commands of the line
  are `git ls-files` or a `find` whose every word is on a list of tests (`-name`, `-iname`, `-path`,
  `-type`, `-maxdepth`, `-mindepth`, `-not`, `-o`, parentheses, `-print`, `-newer`, `-size`, `-mtime`).
  Refused, each in its own row: `-fprint`, `-fprintf`, `-fls`, `-ok`, `-okdir`, `-exec`, `-execdir`, `-delete`,
  `-files0-from`, a made-up test that is not on the list; the same pattern with a `| sh` behind it; a listing
  piped into the program; the program after a `;`.
- [ ] Every rule's rows judged for each of the roles the guard holds, and for the GM and a plain session
  as before.

## Task 2: the project manager's hook (rule 3)

Files: `hooks/pm_permissions.py`, `tests/hooks/test_pm_permissions.py` and the corpus rows, the copies.

- [ ] A quoted word, or one with a quoted part, becomes the word bash makes of it, and then meets the
  option lists of an unquoted one. Only in the arguments that the spec names.
  Pass: `git log --format='%h %s' -3`, `git log --grep="a b" main`, and a `--jq` filter of
  `gh pr view` and `gh pr checks`, each next to a command the hook judges today.
  Refused: `'--output=x'`, `--out'put'=x`, `"-O<program>"`, `'--ext-diff'`, `'--textconv'`, `'--web'`,
  `'--repo' other/repo`, `--format='%G?'`, `--template`, a quoted command name or subcommand, any quote in a
  push, fetch, merge, branch or `gh api`; `$`, a backtick, a backslash or a newline in the quotes; an
  unclosed quote; a `--jq` filter with `env` in any case; a second command after the closing quote; a
  redirect glued to it.
- [ ] Options that an unquoted word cannot hold today are the risk here: for each option of the
  read-only lists that takes a value, a row with a quoted value that holds a space, so that the value
  never turns into an option or an operand.
- [ ] `head` then `tail`, or `tail` then `head`, each with the one count the hook allows today. Refused: a third
  one, one with a file name, and either one followed by `sh` or `tee`.

## Task 3: the kind of a refusal (rule 5), docs

Files: both hooks, one shared place for the two sentences, `agents/project-manager.md` and its
override when its words differ, `docs/known-gaps.md`, `CHANGELOG.md`, the copies.

- [ ] Every refusal of both hooks ends with one of the two sentences. A test walks the rules of both
  hooks and the whole corpus: a refusal with no kind, or with two, fails.
- [ ] The short list of the form kind is written out in one place; a refusal that is not on it is about the
  action. A test adds a rule that names no kind and expects the action sentence.
- [ ] Each form refusal shows a way to the same effect: a test for each entry of the list hands the shown way
  to the hook and expects it to pass.
- [ ] `docs/known-gaps.md`: the false positives that are gone are taken out, and what stays refused
  though harmless is named.

## At the end

- [ ] The old and the new hooks on the whole corpus and the table: every changed answer, by rule.
- [ ] The time of a judged call before and after, on the same texts.
- [ ] `coven:final-reviewer` on the whole branch.
