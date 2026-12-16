# Guard: two false positives on Claude Code's plugins folder and the claude-code rule

Two read-only Bash calls from PM sessions were refused by `hooks/prod_guard.py`. Both reproduce
with `bin/coven guard explain --file F` on origin/main (f1d014c). This plan describes what
shipped.

## Task 1: a read at the end of a pipeline is a read whatever feeds it

Refused for a PM ("cannot write to Claude Code's plugins folder"):

```
git show H:template/.opencode/plugins/reasoning-trim.js | diff -q - /home/user/.claude/worktrees/hf-inc/.opencode/plugins/reasoning-trim.js
```

Allowed: the same `git show` piped into a diff of `/tmp/x.js`, and `diff` alone.

Cause: `diff` is a reader, so its operand `/home/user/.claude/worktrees/hf-inc/...` would be
blanked as a read. `_filters` blanks a read in a pipeline only when every other command of the
pipeline only prints, and `git show` does not. The operand then stayed in the text, its `.claude`
component counted as the folder that holds the plugins folder, and the relative
`.opencode/plugins/...` word of `git show` was read as a path in the plugins folder.

Fix, in `_filters`: only the commands after the reader get its output, so only they must print
(`_prints_only`). A command before the reader feeds its stdin, and is judged on its own words,
which stay unblanked unless it is a read itself. The order is read from each command's `start`.
No command in READ_COMMANDS acts on what it reads from stdin, and a `sed` counts as a reader
only when it prints and writes nothing.

Tests (PM): allowed, `git show H:t/plugins/r.js | diff -q - /home/user/.claude/worktrees/x/r.js`
and `git show H:t/x.js | diff - /home/user/.claude/plugins/p/x.js`. Refused, `diff
~/.claude/plugins/a b | xargs rm`, `cat ~/.claude/plugins/x | sh`, `rm -rf
~/.claude/plugins/x | cat ~/.claude/plugins/y`, `git show H:x | tee ~/.claude/plugins/y` and `echo
x | tee ~/.claude/plugins/y | cat ~/.claude/plugins/z`.

### Tried and reverted: narrowing `_names_parent`

The first version of this task narrowed `_names_parent`: a component that matches a holder
(`.claude`) named it only when no plain name followed it in its word, so
`/home/user/.claude/worktrees/x` was a folder below `.claude`, not the holder. It was reverted
(`b7ceb4e`) because a path below `.claude` can climb back to the holder without a literal `..`,
and main refused these while the narrowed version allowed them:

- `find <path below .claude> -maxdepth 0 -execdir rm -f settings.json ;` (also
  `settings.local.json` and `rm -rf plugins`), and the relative form
- `env -C "$(dirname <path below .claude>)" rm -f settings.json`, the backtick form, and
  `git -C $(dirname <path below .claude>) rm -q settings.json`
- `d=<path>/x; env -C "${d%/x}" rm -f settings.json`
- `x=.; env -C <path below .claude>/$x$x rm -rf plugins`
- `env -C <path below .claude>/${u:-..} rm -f settings.json`
- `dirname <path below .claude> | xargs -I{} env -C {} rm -f settings.json`

The textual check cannot tell where such a word ends up, so the holder keeps its any-depth
reading. `HOLDER_WRITES` in `tests/hooks/test_prod_guard.py` keeps all of these, and the shapes
that were already refused (`cd ~/.claude && rm -rf plugins`, `git -C /p/.claude rm -r plugins`,
`cd /p/.claude/worktrees/x && rm -rf ../../plugins`, writes to `~/.claude/plugins/...` and
`$CLAUDE_CONFIG_DIR/plugins/...`, and the same for `settings.json`), as PM-refused tests.

### Still refused: git is no reader

`git log -- plugins/x /home/user/.claude/w/y` stays refused, and so does the whole original
chained command (`git -C <path below .claude> status && git show H:... | diff -q - <path>`):
`git` is not in READ_COMMANDS, so its words stay as written and the `.claude` word still names
the holder next to a relative `plugins/...` word. `cat t/plugins/r.js /home/user/.claude/w/r.js`
is allowed (a reader holds both words).

## Task 2: a local file named like the package is no package

Refused today ("cannot run claude-code"): `cat /home/user/apps/claude-code-guard.js`.

Cause: `_claude_code_rule` tests `CLAUDE_PACKAGE in _without_data(command)`, a substring.

Fix: before the substring test, blank each occurrence that is a local file name with a source or
text extension (`CLAUDE_CODE_FILE`): `claude-code`, then `-` or `_`, then name characters, then
one of `js mjs cjs ts mts cts py md txt json log`, with no name character, `.`, `/` or `-` after
it, and no name character (`\w`, `.`, `-`) or `@anthropic-ai/` right before it. The blank is a
space, so the two halves around a file name cannot join into a new occurrence.

The exemption holds only when every command is a plain reader (`_plain_reads_only`): the scanner
(`_scanned_commands`) reads the command, every simple command's first word is a `READ_COMMANDS`
name written plainly (no quote, path, wrapper or assignment before it), and the text holds no
`$`, backtick, `<` or `>` (`WORD_FEEDERS`: substitution, process substitution, redirection).
Pipes between readers are fine: they only print. Any other command gets main's plain substring
test.

Why an allowlist: anything else can rebuild the package name from a file name, and a review
found that each blocklist let some of it through where main refused it. A first blocklist
(`$`, backtick, `|`, `<`, `>`, `{`, `xargs`) caught shell expansions such as
`f=claude-code-linux-x64.js; npm i @anthropic-ai/${f%.js}` and `$(basename ...)`, but not the
rebuilds that need no special character: an interpreter's string (`python3 -c`, `node -e`, `perl
-e`, `ruby -e` cutting `.js` off the name), sed's `e` flag or its `w` flag into a file run by `sh`
or `.`, and `parallel --er EE npm i @anthropic-ai/EE ::: claude-code-linux-x64.js`. A third-party
name run by npx (`npx claude-code-x.js`) is refused again too: npx is no reader.

A first version matched `claude-code` only as a whole name (no letter or `_` after it, nor `-`
and a letter). It let through Claude Code's platform packages (`@anthropic-ai/claude-code-linux-x64`
and the other `linux`, `darwin` and `win32` ones, which hold the native binary), `pip install
claude-code-sdk` and `@anthropic-ai/claude-code_x`, which main refused, so the name check was
dropped for the substring test with this exemption.

Still refused, as on main: the scope (`@anthropic-ai/claude-code`, `@anthropic-ai/claude-code-guard.js`),
`claude-code@1`, `claude-code/cli.js`, `claude-code-2.0.0.tgz`, `claude-code-guard.js.tgz`, the
tarball `anthropic-ai-claude-code-<version>.tgz` (also the platform ones), every platform
package in `npm i`, `yarn add`, `pnpm dlx` and `bunx` forms, a `find` over their folder, and the
names that only start or end like it (`claude-code-guard`, `claude-codex`, `my-claude-code`,
`claude-code_x`, `my-claude-code/x.js`: a folder, not a file, `my-claude-code-guard.js`: the name
does not start there), and every rebuild from a file name: an expansion, a substitution, a
brace list, a pipe or redirection into a non-reader, `xargs`, an interpreter, sed or parallel.

Tests (PM): allowed, `cat /home/user/apps/claude-code-guard.js`, `diff a/claude-code-guard.js
b/claude-code-guard.js`, `grep -n x opencode/.opencode/plugins/claude-code-guard.ts` and
`cat a/claude-code-guard.js | grep -n x | head -5`. Refused,
all of the above (`test_pm_cannot_rebuild_claude_code_from_a_file_name` holds the rebuilds).
