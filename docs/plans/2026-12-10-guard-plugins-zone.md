# Guard: two false positives on Claude Code's plugins folder and the claude-code rule

Two read-only Bash calls from PM sessions were refused by `hooks/prod_guard.py`. Both reproduce
with `bin/coven guard explain --file F` on origin/main (f1d014c).

## Task 1: a `.claude` component deep in a path does not name the plugins folder's holder

Refused for a PM today ("cannot write to Claude Code's plugins folder"):

```
git show H:template/.opencode/plugins/reasoning-trim.js | diff -q - /home/g/.claude/worktrees/hf-inc/.opencode/plugins/reasoning-trim.js
git log -- plugins/x /home/g/.claude/w/y
```

Allowed today: the same `git show` piped into a diff of `/tmp/x.js`, and `diff` alone.

Cause: `_expanded_text_reaches` sets `cwd_moves` when `_names_parent` finds a component matching
a zone parent (`.claude`, the CLAUDE_CONFIG_DIR basename) in any word, at any depth. Then
`_relative_glob_names_zone` (also using `_names_parent`) counts any relative word with a
`plugins` component. `/home/g/.claude/worktrees/hf-inc` names a folder below `.claude`, not the
holder: from there `plugins/x` is `.claude/worktrees/hf-inc/plugins/x`, not the zone.

Fix (in `_names_parent`): a component that matches a parent names the holder only when no plain
literal component follows it in that word (the word ends there, or what follows has a glob
character or a `$`; `.` and empty parts are skipped). Except: when any word of the text has a
`..` component, keep today's reading (any depth), since a climb can lead back to the holder
(`cd ~/.claude/worktrees/x && rm -rf ../../plugins`). The settings zone shares `_names_parent`
and gets the same narrowing; a `settings.json` under `.claude/worktrees/x/` is not a settings
file of the `.claude` folder.

A symlink below `.claude` that leads to the holder is no different from one in `/tmp`: the
textual check never followed those.

Must stay refused (PM): `cd ~/.claude && rm -rf plugins`, `cd /p/.claude && rm -rf plugins`,
`git -C /p/.claude rm -r plugins`, `find ~/.claude -name plugins -delete`,
`cd /p/.claude/worktrees/x && rm -rf ../../plugins`, `cd /p/.claude/* && rm -rf plugins`,
writes to `~/.claude/plugins/...`, `$CLAUDE_CONFIG_DIR/plugins/...`, `/p/.claude/plugins/...`,
and the same shapes for `settings.json`.

Must pass (PM): the two commands above, `cat t/plugins/r.js /home/g/.claude/w/r.js` (already).

## Task 2: `claude-code` counts only as a whole name

Refused today ("cannot run claude-code"): `cat /home/g/apps/claude-code-guard.js`,
`echo claude-code-guard`.

Cause: `_claude_code_rule` tests `CLAUDE_PACKAGE in _without_data(command)`, a substring.

Fix: match `claude-code` with no name character (`[\w-]`) right before it, and not followed by a
letter or `_`, nor by `-` and a letter or `_`. So `@anthropic-ai/claude-code`,
`claude-code@1`, `claude-code/cli.js`, `claude-code-2.0.0.tgz` and `claude-code.js` still count;
`claude-code-guard.js`, `claude-codex`, `my-claude-code` do not. Every case of
`test_pm_cannot_run_claude_code` stays refused.
