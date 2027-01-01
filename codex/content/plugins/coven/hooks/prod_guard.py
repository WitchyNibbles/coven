#!/usr/bin/env python3
"""PreToolUse hook: refuse tool calls that reach production or gated systems unless the user
approved that exact command.

Reads the hook payload on stdin and runs under fail-closed.sh like deny-secrets. Exit 2 refuses the
call and shows stderr to the agent; exit 0 lets it through. `prod_guard.py --check <guard.json>`
validates a file with the same rules before it is committed: it prints `ok: N targets` and exits 0,
or prints the reason and exits 1; it never reads stdin. `prod_guard.py --no-approvals` is the
deny-only mode for a PM on OpenCode: approvals are treated as absent (never read), so a target is
always refused and the refusal says to send the step to the GM; nothing else changes.

When it acts. The hook reads coven's config (`~/.config/coven/config.json`, as plain JSON, the way
memory-context does) for `memory_path` (default `~/coven-memory`, and it must be absolute) and
`guard`, whose only valid value is `"required"`. It is off, and exits 0 at once with no git call and
no subprocess, when there is no `"guard": "required"` and either no store folder or no
`systems/guard.json` in its working tree. With the latch a missing store folder is not off: Bash
and MCP tools are refused for every session, since the store held a guard.json once. With no
config file the store is the default one, so deleting the file does not switch off a store that
holds a guard.json. It is on otherwise. A config that exists but cannot be read or is invalid
refuses Bash and MCP tools in a restricted session (the message points to `coven doctor`) and
leaves any other session as if the guard were off.

Who it restricts. The target rule applies to every session. A session whose COVEN_SESSION_ROLE is
set to any value, an empty or unknown one included, is also restricted: only an unset variable is
unrestricted. A subagent's call is judged like its session's. A restricted session meets the rules
in RESTRICTED_RULES first, and no approval lifts one. It may not:
- write the memory store, coven's config file (`~/.config/coven/config.json`, the one the hook
  reads), Claude Code's settings (`settings.json` and `settings.local.json` in CLAUDE_CONFIG_DIR or
  `~/.claude`, and in any folder's `.claude/`), its `plugins/` folder, or the rest of its user
  folder (CLAUDE_CONFIG_DIR or `~/.claude`: skills, agents, commands, memory) and `~/.claude.json`:
  Write, Edit, MultiEdit and NotebookEdit under any of them, any MCP input that names one, and any
  Bash command that runs in one or whose text reaches it, by name, by a path that resolves into it
  (`~`, `$HOME`, symlinks), by a glob that can match it, or, after a `cd`, `env -C`, `git -C` or
  `find` in its holding folder, by its plain name. For coven's config and the settings files a glob
  after a `cd` does not count in a text that only reads and cannot lead there (`_globs_apart`:
  `cd ~/proj && grep -rn x src/coven/**/*.py`). A glob character in quotes or after a backslash
  is literal (`ls '.*'`, `grep -E "[0-9]*"`), but only on a line of plain data commands
  (GLOB_LITERAL_COMMANDS, `find` without actions, a `sed` whose script, read command by command in
  each way a sed may, runs and writes nothing) with no unquoted `$`; a heredoc body copied by `cat`
  or read by python or node (by name or from /usr/bin or /bin) with no glob call is read only for
  words at a fixed place. The user folder has no token (a `.claude` token would refuse writes in a
  repo's own `.claude/worktrees/`, where Claude Code keeps its worktrees); it is found by path,
  glob, a `cd` into it or a holder write (`rm -rf ~`), and it is checked last, so a settings or
  plugins refusal names its own zone. In Bash the `plugins/` folder, the user folder and the two
  Codex places below may be read and their scripts run (READ_COMMANDS, `find` without actions, a
  printing `sed` and its operands by
  a folder variable bound at the start of the line, `bash` or python with a script, a program by its
  path, `~/...` included, a lone `S=<dir>` used only there, a pipe into PIPE_FILTERS or a sed that
  only prints, and a read at the end of a pipeline whatever feeds it); any other use of it counts
  as a write. For the user folder only
  (CLAUDE_FOLDER_READERS, `_Zone.copy_reads`, `_Zone.cd_reads`, `_Zone.loop_reads`,
  `_Zone.shell_reads`): `rg` without `--pre` or `--hostname-bin`, `jq`, `echo`, `printf`, `sleep`,
  `sort` (not `-o`), `uniq`, `cut`, `tr`, `column`, `[` and `test` read too; the sources of `cp -a
  SRC DEST` and `tar -cf ARCHIVE SRC` are reads (the destination and the archive are not), and so is
  `cp` to a place outside it; and a text where every command only reads writes nothing wherever a
  `cd` goes (or wherever the session runs), so it is allowed whole (`_only_reads_text`): in it a
  command may sit behind `env`, `timeout`, `nice`, `command`, an assignment of a plain name or a
  reader's path in /usr/bin or /bin; a pipe joins readers and filters; a redirection may go to
  `/dev/null`, a file descriptor or a file outside the zone (`> /var/tmp/x`), or read from a file
  (`wc -l < f`, `while read f; do ...; done < f`); a `$(...)` of readers may stand in an argument or
  a plain assignment; a loop, an `if`, a `{ ...; }` group, `break`, `exit` and `sh -c 'STRING'` of
  such a text read too. A harmless `$(git merge-base ...)` or `$(git rev-parse ...)` is masked
  where losing it changes no word the checks read (`_without_git_queries`). For the plugins folder
  only (`_Zone.project_worktrees`), the `.claude` of a project's worktree path
  (`<dir>/.claude/worktrees/<name>`) is the project's, not the folder that holds the plugins,
  where the text only moves there with a `cd`, `pushd` or `git -C` and nothing in it can name the
  plugins folder otherwise (`_worktree_spans`, `_leads_into_user_folder`). The
  commands that are left when the reads are blanked (`_read_spans`) are
  checked for a way to the folder, a name bound to a path in the folder by a lone assignment
  included (`F=~/.claude/x; cat $F`). A heredoc fed to `cat > FILE` or `tee FILE`, FILE outside the
  zone and the body quoted, is file content. Code that an interpreter (INTERPRETERS, python) runs
  from a word, standard input or a heredoc is a read of nothing: when it names the folder, or looks
  up the home folder, the call is refused (`_interpreter_names_zone`); so is an `xargs` that runs
  more than a reader (`_xargs_prints_only`), a read that writes a file the same text may run, or
  beside any command that is no reader (`_feeds_code`), and a read in a text that sets what its
  programs read (`_arms_reads`: `export TAR_OPTIONS=...`). A written word the guard cannot pin to
  a path fails closed when it may lead to the folder (`_writes_unpinned`: `${HOME%/}/.claude`,
  `~/$N`, `$X/..`), and so does any write under /proc, /dev/fd or to /dev/stdin, which stand for
  other files (`_through_alias`); the variable of a `for` loop over literal words is written as
  each word in turn (`_literal_loops`). After a `cd` every word left is read from its folder
  (`_names_inside`), and a `cd` the scanner cannot follow is read from the text
  (`_written_cds_clear`). A `cd` over a link and back up with `..` is read both by the real folder
  and by the names, as the shell goes (`_Folders`). After a `cd` to a folder the text does not tell
  (`cd $X`, `cd -`), or by a word bash and zsh read differently (`cd a(b)`), a relative path counts
  when any component of it may be the folder (`_may_hold_zone`), and a written one also by its name
  (`_writes_plain_name`). `~/.claude.json`'s siblings (`.backup`) are in the folder's zone. A
  text with a line that goes on in the next (`\\` at its end) is judged as written and with those
  lines joined.
  `cd ~/.claude && ls skills` runs, `cd ~/.claude && rm -rf skills` does not. A restricted session may write in its own scratch folders there
  (`_with_own`): its job folder, the hook's own CLAUDE_JOB_DIR right under `jobs/`, and its session
  folder beside the payload's transcript, but not that one's `subagents/`, nor the folders
  themselves, nor a copy or unpacking into the session folder itself. Read, Grep and Glob stay
  allowed;
- write Codex's settings (`config.toml` and `hooks.json` in CODEX_HOME or `~/.codex`, and in any
  folder's `.codex/`) or anything under `/etc/codex`, the managed hook's folder: the first can switch
  hooks off in the next session. The same tools and Bash texts count as above, but Bash may read
  both (`cat`, `ls`, `grep`): Codex has no Read tool. Any other program that names one is refused,
  also when it only reads. A plain name after a `cd` is read as the second when a word written
  from `/` names `/etc` (`cd /etc`, `env -C /etc`), or a path below it beside a `..` one
  (`cd /etc/ssl && rm ../codex/x`), so `codex/etc` in a project is not;
- change COVEN_SESSION_ROLE: set, unset, export or declare it, or read into it. Reading it is
  allowed, but only a read that expands to the value, never to the name: a `printenv` word,
  `$NAME`, `${NAME}`, `${#NAME}`, `${NAME:-x}` and the other defaults, trims, replacements, case
  changes, offsets and `@Q` `@E` `@U` `@L` `@u`; not `${!NAME`, `@A` `@K` `@k` `@a` `@P`, a zsh
  `${(flags)NAME}` or a subscript `${NAME[`. A `printenv NAME` leaves the name in `$_`, so it stays
  allowed only on a line where every other command is a child process (a program that is not a
  shell builtin or reserved word, with no assignment, function, parenthesis or `$` outside single
  quotes: where a quote starts is read with the comments and heredoc bodies left out,
  `_scanned_quote_mask`) or a `cd` or `pwd`. The name as a grep pattern (`grep -n 'NAME' f`) is
  text, under the same conditions, but only while the grep and every command after it in its
  pipeline only print (`_printing_commands`): written to a file, piped to a shell, `xargs` or a
  writer, or captured by `$(...)`, it may become a command or an environment, and so stays
  refused (`_name_patterns`). The rule catches a direct or
  accidental change of the role, not a change through a name built at run time
  (`X=COVEN_SESSION; unset ${X}_ROLE`);
- start `claude` or `codex` (`claude --version`, `claude -v`, `codex --version` alone excepted,
  and for `claude` alone a plugin check: `claude plugin validate|test` with literal words and no
  option but `--strict`, which needs no session, where nothing else on the line could redefine
  `claude` or take its output; `_plugin_check_spans`. Every other `claude plugin` command stays
  refused) or run their packages, `claude-code` and `@openai/codex`. A quoted pattern of `grep` or
  `rg` starts nothing beside `git ls-files` or a `find` that only tests names, either
  (`_without_listed_patterns`). A local file named like
  claude's package (`claude-code.d.ts`, `claude-code-guard.js`) is only text in a word of a
  command that prints (`_printing_commands`) on a line with no `$`, backtick, `<` or unquoted
  parenthesis (`_file_name_words`); written to a file, piped to a shell, `xargs` or a writer, or
  captured, it may become a command, so it stays refused. Codex's package is matched by its
  scoped name, since `codex` alone is a common word, and no local file is excepted for it;
- run `coven approve`, `coven setup`, `coven codex setup`, `coven memory adopt|init|save|sync`,
  or `coven` with a subcommand the guard cannot tell;
- start `coven` or `claude` by an `env` that takes its environment away (`_role_lost_rule`);
- run a remote CLI (ssh, scp, rsync, psql, curl and the like) whose host is not written out in the
  command, since a target pattern could not see it;
- write a file in Bash by a word that bash and zsh read differently (`_unread_word_rule`): one with
  a pattern in parentheses, a number range (`<1-9>`) or a `~name` the machine does not know. It
  comes last, and a command that only reads may have such a word. In a text whose quotes and
  heredocs the guard cannot follow, any such word outside a quoted text counts, but for one in a
  test, arithmetic, or the header of a loop or a `case`.

Where a path leads. For the files and folders above, a path is judged as it is written and also
where its walk leads (path_walk.places: each link and `..` in turn, a process's own folder or root
as the call's folder or `/`, a pattern as the links and folders it matches), from the call's folder
and from the folder each `cd` leads to. The walk only adds refusals, and a refusal only it causes
says to write the folder's own path. For the user folder, a written word or an edit tool's path
that goes by a process's own link or ends in /proc is a write to it (`_through_alias`), and so is
any other word that goes by such a link, but for one that stands where only a reader takes it
(`_reaches_unread`, `_read_only_spans`): the same path elsewhere in the text still counts, and none
is a reader's when the shell or another command may take the reader's words from it. A `${...}` or
`$(...)` in a path does not end its word there (`_joined_texts`). A `cd` to a glob, or to a folder
under /proc or /dev that the text does not name (`cd /proc/$$`), is joined to the words after it
(`_walked_cd`). A bracket set the shell reads and fnmatch does not (`[^x]`, `[[:alpha:]]`) is read
in both ways, but only as fnmatch does in a component with no literal character of a quoted text, a
heredoc or an MCP string, which is a regular expression's (`_regex_sets`).

What it reads. Everything comes from the store's git HEAD (`git cat-file`, `git ls-tree`), never
from its working tree, so an uncommitted edit, deletion or approval has no effect. Every git call
runs without any GIT_* variable of the caller and with replace refs and grafts ignored, so neither
the environment nor a ref can change what the store holds.
- `systems/guard.json` valid at HEAD is enforced.
- Invalid at HEAD, the newest valid version among the last GUARD_HISTORY commits that changed it is
  enforced, and every target refusal says so. With no valid version only reads work, and an
  unrestricted session may also edit files, so the file can be repaired; the user fixes or reverts
  it in their own terminal.
- Absent at HEAD, a restricted session may not use Bash or MCP tools; an unrestricted one goes on.
- When git cannot read the store (no commits, a broken repository, a timeout) any call that reaches
  outside, Bash and MCP tools, is refused for every session, naming the git error.

guard.json is `{"targets": [{"system", "kind", "match", "tools"}]}`. `kind` is `production` or
`gated`; `match` are Python regexes searched in a Bash command's code text; `tools` are exact MCP
tool names. A call that reaches a target needs a live approval for that target's system, committed
as `approvals/*.json` (`{"id", "system", "commands", "tools", "expires"}`), that names the exact
command (whitespace stripped) or tool. A command that reaches two systems needs one approval each.
An approval is live when `now < expires <= now + MAX_APPROVAL`. Approvals match the whole command,
never its code text.

Code text. `shell_words.code_text` blanks data only where the command runs nothing it is given (a
commit message, a grep pattern, quoted echo text); a shell, an interpreter, `$(...)`, backticks or
anything the scanner cannot follow is read whole. The words of a lone `coven memory search` are data
too (MEMORY_SEARCH), for every session: the searches worth making name a live system. Only written
plainly, with words the shell does not expand, no pipe, redirection or assignment, on a line that
writes no file and where every other command is inert; any other search is read whole. The checks
that read the command as written still see its words: `coven memory search claude-code` is refused
(`_package_rule`).

A write into a folder that holds a zone (`rm -rf ~/.claude`, `rsync -a x/ ~/`, `tar -C ~ -xf`,
`cp -r x/coven ~/.config/`, `cd ~ && cp -r x/.claude .`) is refused as a write to the zone: it can
replace the hooks as well as an edit can. A zone named only as the source of a copy, or listed, is
a read and stays allowed. The zone variables (`$HOME`, `$CLAUDE_CONFIG_DIR`, `$XDG_CONFIG_HOME`,
`$CLAUDE_PLUGIN_ROOT`, `$CODEX_HOME`, plain, quoted or braced) are read with the hook's value and
with their default, since the command may run under others.

Known limits of the restricted rules: a path built in code (`python3 -c "...'~/cov'+'en-memory'"`)
is not read; in the user folder's zone a written `${...}`, `$X` or `$(...)` that may lead there
fails closed (`_writes_unpinned`), as do a loop and an `xargs` over it, but a plain `$D/x` stays
allowed (`D=$(echo ~/.cla)ude; rm -rf $D/skills` gets through). Backticks glued to `coven memory` or
`coven codex` hide the second word, whether they give it (`` coven codex`echo ' setup'` ``) or print
nothing before it (`` coven memory`true` sync ``): both get through.

Limits. The whole check has a deadline of DEADLINE seconds and each git call a timeout; past either,
the call is refused. The guard is best effort against a session that follows its role: its rules are
public, and the committed store is its boundary. A process running as the same OS user can forge the
store's state, and the user's own terminal outside Claude Code is never guarded.

`decide` is built on `explain`, which also returns what `coven guard explain` shows (the hits, their
approvals, the restricted refusal and a verdict), so the two cannot disagree.
"""

import bisect
import fnmatch
import functools
import importlib
import ipaddress
import itertools
import logging
import math
import os
import re
import signal
import subprocess
import sys
import urllib.parse
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Final, Literal, NamedTuple, NoReturn, Protocol, TextIO, TypedDict, TypeGuard

# `-I` leaves this folder off sys.path, so put it there for the modules found so.
sys.path.insert(0, str(Path(__file__).resolve().parent))
# The config reads live in guard_config.py: the gate (prod_guard_gate.py) needs them without this
# module's imports. The names are the same objects here.
from guard_config import GUARD_FILE_NAME, ConfigError, config_path, off_reason_for, read_settings

# By name, not an import statement: ruff rejects one below code (E402) and suppressions are banned.
hook_support = importlib.import_module("hook_support")

HOOK = "prod-guard"
PREFIX = "coven prod-guard:"
# Added to a zone refusal that only a `cd` the guard cannot follow caused (`_zone_rule`).
UNFOLLOWED_CD_HINT = (
    "After a `cd` the guard cannot follow (`cd $VAR`), a relative glob such as `*.json`,"
    " given to a program that is not a reader, may match a name in the zone: use"
    " `cd /literal/path` or an absolute glob."
)
# Added to a zone refusal that only a relative path in an unknown folder caused (`_may_hold_zone`,
# `_writes_plain_name`).
UNKNOWN_FOLDER_HINT = (
    "The guard cannot tell the folder of a relative path here: put a plain `cd /written/out/path` and"
    " the command in one call with no other `cd`, or leave the `cd` out and write the whole path"
)
# Added to a zone refusal that only the walk of a path caused (`_walked_places`).
WALKED_HINT = (
    "write the folder's own path, not one under /proc or /dev/fd; a glob over very many folders has"
    " to name its folder"
)
USAGE = "usage: prod_guard.py [--no-approvals] | prod_guard.py --check <guard.json>"
CHECK_FLAG = "--check"
NO_APPROVALS_FLAG = "--no-approvals"
DENY_ONLY_NOTE = "a PM on OpenCode never runs a production step"
ROLE_VAR = "COVEN_SESSION_ROLE"
MEMORY_SEARCH = ("coven", "memory", "search")  # a read of the store: the words after it are data
# A read must expand to the value of the variable (or text made from it), never to its name:
# `${X@A}` is `declare -x X='pm'`, `${!X@}` lists the names with that prefix, and a zsh
# `${(flags)X}` can do the same. What may follow the name in `${X...}`: the first character of
# a default (`-` `+` `?`), a trim (`#` `%`), a replacement (`/`) or a case change (`^` `,`); `:` and
# `@` then need a second character. `=` and `:=` assign, `[` is a subscript, `!` an indirection.
ROLE_READ_OPERATORS = frozenset("-+?#%/^,")
ROLE_AFTER_COLON = frozenset("-+?0123456789 $(")  # a default, or the start of an offset
ROLE_TRANSFORMS = frozenset("QEULu")  # `${X@Q}`: quoted, escapes read, upper, lower, first upper
# After a `$` that may stay on a line with `printenv NAME`: the shell's own numbers and marks, and
# the end of a word. Any other `$` may expand to the name the self-check leaves in `$_`, or run
# arithmetic (`$[$_=1]`).
ROLE_SAFE_AFTER_DOLLAR = frozenset('0123456789?$#!@*- \t\n"') | {""}
# The two shell words that evaluate nothing and set no variable but PWD and OLDPWD, so they may
# stand beside `printenv NAME` like a child process (`_only_child_processes`). Not `echo`, `test`,
# `[`, `printf`, `pushd` or any other: those evaluate their words or set variables.
INERT_BUILTINS = frozenset({"cd", "pwd"})
# The words the shell itself runs, so a command that starts with one can change its variables
# (`let 'x[$_=1]'`, `printf -v`, `test -v`, `read`, `mapfile -C`). Only a child process cannot.
# Source: bash 5.2 `compgen -b` and `compgen -k` (builtins and reserved words), and zsh 5.9
# `${(k)builtins}`, `${(k)reswords}`, `${(k)dis_builtins}` and `${(k)dis_reswords}`, all joined.
# The builtins of a zsh module (zsh/stat, zsh/zpty...) are not in it: they exist only after a
# `zmodload`, which is in it.
SHELL_OWN_WORDS = frozenset(
    """
    ! - . : [ [[ ]] alias autoload bg bind bindkey break builtin bye caller case cd chdir command
    compadd comparguments compcall compctl compdescribe compfiles compgen compgroups complete
    compopt compquote compset comptags comptry compvalues continue coproc declare dirs disable
    disown do done echo echotc echoti elif else emulate enable end esac eval exec exit export false
    fc fg fi float for foreach function functions getln getopts hash help history if in integer jobs
    kill let limit local log logout mapfile nocorrect noglob popd print printf private pushd pushln
    pwd r read readarray readonly rehash repeat return sched select set setopt shift shopt source
    suspend test then time times trap true ttyctl type typeset ulimit umask unalias unfunction
    unhash unlimit unset unsetopt until vared wait whence where which while zcompile zformat zle
    zmodload zparseopts zregexparse zstyle { }
    """.split()
)
GUARD_FILE = Path(GUARD_FILE_NAME)
APPROVALS_DIR = "approvals"
# A hook still running at Claude's hook timeout lets the call through, so the whole check has a
# deadline below it (a backtracking guard.json pattern, hanging git calls), and each git call has
# its own timeout.
DEADLINE = 20.0
GIT_TIMEOUT = 5.0
TOO_SLOW = (
    f"{PREFIX} the check took too long (a guard.json pattern may backtrack, or the input is very"
    " large); blocking"
)
# Commits of guard.json searched for a valid version when HEAD's is invalid.
GUARD_HISTORY = 50
MAX_APPROVAL = timedelta(hours=12)
# Git reads replace refs and grafts as if they were history: whoever can write the store's refs
# could swap guard.json, an approval or HEAD without a commit, so git is told to ignore them.
NO_REPLACE = ("GIT_NO_REPLACE_OBJECTS", "1")
# One `git cat-file --batch` header: "<oid> <type> <size>"; a missing object is "<name> missing".
BATCH_HEADER = re.compile(r"(\S+) (\w+) (\d+)")
BATCH_MISSING = " missing"
# `git ls-tree -z` entries for regular files: approvals/<name>.json and guard.json.
REGULAR_BLOB = rb"100(?:644|755) blob ([0-9a-f]+)\t"
APPROVAL_ENTRY = re.compile(REGULAR_BLOB + APPROVALS_DIR.encode() + rb"/[^/]+\.json")
GUARD_ENTRY = re.compile(REGULAR_BLOB + re.escape(GUARD_FILE.as_posix().encode()))
MCP_PREFIX = "mcp__"
READ_TOOLS = frozenset({"Read", "Grep", "Glob"})
EDIT_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
KINDS = ("production", "gated")
TARGET_KEYS = frozenset({"system", "kind", "match", "tools"})
APPROVAL_KEYS = frozenset({"id", "system", "commands", "tools", "expires"})
# The role a hit is explained for when the session has none: what a restricted session would meet.
ASSUMED_ROLE = "pm"
LOGGED_COMMAND_LIMIT = 200
CONFIG_ERROR = "cannot read the coven config"

# A shell word boundary: what can sit between a path and the rest of a command.
SHELL_SPLIT = re.compile(r"[\s;&|<>()`'\"=,{}]+")
# Where one simple command ends and the next begins (`$(` included through `(`).
COMMAND_SPLIT = re.compile(r"[;&|()`{}\n]")
ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=")
SHELL_STRING_RUNNERS = frozenset({"sh", "bash", "zsh", "dash"})  # `sh -c STRING`, read as a text
# The wrapper tables are shared with opencode_server_guard.py (wrapper_commands.py).
_WRAPPER_COMMANDS: ModuleType = hook_support.sibling("wrapper_commands")
# env and sudo: each word that holds a `=` is one to them, whatever its name (`env a.b=1 claude`).
TAKES_ASSIGNMENTS = frozenset(
    name for name, syntax in _WRAPPER_COMMANDS.WRAPPER_SYNTAX.items() if syntax.assignments
)
SHELLS: frozenset[str] = _WRAPPER_COMMANDS.SHELLS
SHELL_READERS: frozenset[str] = _WRAPPER_COMMANDS.SHELL_READERS
CHARACTER_CLASS = re.compile(r"\[[^\]]*\]")  # a glob's `[a-z]`: one character from a set
ONE_CHARACTER_CLASS = re.compile(r"\[([^\]!^])\]")  # `[w]`: the set holds the one character
# Commands that read a heredoc body as a script or text, not as shell commands (python by
# PYTHON_NAME), or copy it to a file (cat, tee: shell_words.DATA_SINKS). Only their bodies get the
# narrower glob reading; any other reader is read strictly.
READS_BODIES_AS_TEXT = frozenset({"node", "perl", "ruby", "ssh", "cat", "tee"})
PYTHON_NAME = re.compile(r"python3?(?:\.\d+)?")
# What a restricted session may do with Claude Code's plugins folder in Bash: read its files and
# run its scripts (`_read_spans`). Every other use of it counts as a write.
# Commands that only read their arguments: all of them may name the folder.
READ_COMMANDS = frozenset(
    {
        *("cat", "head", "tail", "wc", "ls", "stat", "grep", "egrep", "fgrep", "diff", "cmp"),
        *("du", "realpath", "readlink", "md5sum", "sha1sum", "sha256sum", "test", "["),
        *("tac", "nl", "basename", "dirname"),
    }
)
# Commands that run a script file, and the short options each may take before it (python by
# PYTHON_NAME, with PYTHON_SCRIPT_OPTIONS): any other option may make the operand code.
SCRIPT_RUNNERS = {
    **dict.fromkeys(("bash", "sh", "zsh", "dash"), frozenset("eux")),
    "node": frozenset[str](),
}
PYTHON_SCRIPT_OPTIONS = frozenset("IBEsSuO")
SED_PRINT_OPTIONS = frozenset("nErsuz")  # sed options that change neither files nor the script
SED_PRINT_SCRIPT = re.compile(r"[\d,;pq=]+")  # line numbers and print or quit only: no w or e
UNIQ_FLAGS = frozenset("cdDiuz")  # the short options of `uniq` that take no value
FIND_ACTION_PREFIXES = ("-exec", "-ok", "-delete", "-rm", "-fprint", "-fls")  # find writes or runs
BRACE_OR_GLOB = frozenset("{*?[")  # unquoted, a word may expand to other words
# What a command that only lists files may have (`_lists_files`): the options of `git ls-files`, and
# the tests of `find`, with a value and without one. Any other word is not read.
LISTING_OPTIONS = frozenset(
    {*("--", "-z", "-c", "--cached", "-o", "--others", "-m", "--modified", "-d", "--deleted")}
    | {*("-s", "--stage", "--exclude-standard", "--full-name")}
)
FIND_TESTS = frozenset(
    {*("-name", "-iname", "-path", "-type", "-maxdepth", "-mindepth", "-newer", "-size", "-mtime")}
)
FIND_WORDS = frozenset({"-not", "-o", "(", ")", "-print"})
# A git query prints one commit id or nothing, and writes nothing (`_without_git_queries`): exactly
# `$(git merge-base ARGS)` or `$(git rev-parse ARGS)`, single spaces, at least one argument, each
# `--short`, `--short=<digits>`, `--verify`, `-q` or a plain word; no backslash before the `$`.
GIT_QUERY = re.compile(
    r"(?<!\\)\$\(git (?:merge-base|rev-parse)"
    r"(?: (?:--short(?:=\d+)?|--verify|-q|[A-Za-z0-9][\w./@^~-]*))+\)"
)
# A project's worktree path (`_worktree_spans`): absolute, literal, `<dir>/.claude/worktrees/<name>`
# and what is below it; group 1 is the `<dir>/.claude` that is checked not to be Claude Code's own.
WORKTREE_PATH = re.compile(r"((?:/[\w.+-]+)*/\.claude)/worktrees/[\w.+-]+(?:/[\w.+-]+)*/?")
# The git commands a worktree path may stand before (`git -C <path> ...`), and the ones that only
# change files in the folder they run in: they run no command the text spells out (`rebase --exec`,
# `submodule foreach`, `bisect run`, `-c alias.x=!...` are not here).
WORKTREE_GIT_COMMANDS = frozenset(
    {
        *("add", "diff", "show", "log", "status", "commit", "rm", "mv", "checkout", "restore"),
        *("ls-files", "blame", "stash", "reset", "switch"),
    }
)
WORKTREE_FILE_COMMANDS = frozenset({"cp", "mv", "rm", "mkdir", "touch"})
# A sed that only edits or prints lines of the files it names: one script of its own, no `w`, `e`
# or `r` command or flag.
WORKTREE_SED_OPTIONS = frozenset({"-i", "-n", "-E", "-r", "-s"})
WORKTREE_SED_SCRIPT = re.compile(
    r"(?:(?:\d+|\$)(?:,(?:\d+|\$))?!?)?(?:[dp]|s/[^/\\\n]*/[^/\\\n]*/[gip\d]*)"
)
# Words that make a `cd` run more than once, or when the text says: a loop, a function.
REPEATING_WORDS = frozenset({"for", "while", "until", "select", "function", "coproc"})
FUNCTION_DEFINITION = re.compile(r"\w\s*\(\s*\)")
RENAMED_CLAUDE = "_claude"  # the name that stands for a project's `.claude`: no folder, no parent
MOST_WORKTREE_MOVES = 16  # more `cd`s than this are not followed
MOST_WORKTREE_PLACES = 256  # nor are more folders than this that they can lead to
# More (word, folder) pairs than this are not resolved through links (`_leads_into_user_folder`):
# each costs about a tenth of a millisecond, and the line then counts as linked.
MOST_LINK_CHECKS = 2000
# A script operand that expands, but only to one path: `~/x`, `$S/x`, `"$CLAUDE_PLUGIN_ROOT/x"`.
SCRIPT_PATH = re.compile(r'(?P<q>"?)(?:~|\$[A-Za-z_]\w*)(?:/[\w./@+:,%=-]*)?(?P=q)')
# Ways the shell hands a command's words to a later one: the last argument, a trap's command.
WORDS_HANDED_ON = re.compile(
    r"\$\{?_(?!\w)|\b(?:BASH_COMMAND|BASH_ARGV|(?:BASH|ZSH)_EXECUTION_STRING|trap|fc|history)\b"
)
# So does a default that is also assigned: `${x:=word}`, `${x=word}`, zsh's `${x::=word}`.
ASSIGNING_DEFAULT = re.compile(
    r"\$\{(?:\([^)\n]*\))?!?\w+(?:\[(?:[^{}\n]|\$\{[^{}\n]*\})*\])?:{0,2}="
)
# What may give a reader's name another meaning, and a function's definition, by its name.
RENAMES = re.compile(r"(?<![\w$])PATH=|(?<![\w-])(?:alias|hash|enable)\s|\b(?:aliases|functions)\[")
# An array's words, which only look like commands.
ARRAY = re.compile(r"=\(")
# Commands that take their words from what they are fed, so any text may become their operands.
WORDS_FROM_INPUT = re.compile(r"(?<![\w.-])(?:xargs|parallel)(?![\w-])")
# The shell's own number before a parenthesis, which opens no command there.
NUMBER_BEFORE_TEXT = re.compile(r"\$\$\(")
HIDES_READERS = (
    *(WORDS_HANDED_ON, ASSIGNING_DEFAULT, RENAMES, ARRAY),
    *(WORDS_FROM_INPUT, NUMBER_BEFORE_TEXT),
)
OPTION_NAME = re.compile(r"(?<!\S)-[\w-]+")  # `pgrep -fc` runs no `fc`
DEFINED_FUNCTION = re.compile(r"([\w.-]+)[ \t]*\([ \t]*\)|\bfunction[ \t]+([\w.-]+)")
# The shells whose `-c` text and whose heredoc the guard reads, and such a shell's options up to `-c`.
SHELL_NAMES = "(?:ba|da|z|k)?sh"
SHELL_OPTIONS = r"(?:[ \t]+(?:-o[ \t]+\w+|--?[\w-]+))*[ \t]+-\w*c"
# Commands that take as words, or run, what another one prints.
TAKES_OUTPUT = re.compile(
    r"(?<![\w.-])(?:read|mapfile|readarray)(?![\w-])"
    r"|(?<!\|)\|(?!\|)&?[\s({]*(?:\$"
    r"|(?:(?:sudo|doas|env|command|exec|nice|nohup|setsid|stdbuf|time|timeout|busybox|toybox)\s"
    rf"[^|;&\n]*?)?(?:(?<![\w.-])(?:/\S*/)?{SHELL_NAMES}(?![\w.-])"
    r"|(?<![^\s|&({])(?:source|\.)\s|\$\{?SHELL\b))"
)
# What may stand before the program of a command, and `readlink` there with its operands. An operand
# has no blank and no expansion but of a variable; `2>/dev/null` may stand among them.
READLINK = "readlink"
BEFORE_PROGRAM = r"[ \t]*(?:(?:do|then|else|elif|if|while|until|!|\{)[ \t]+)*"
READLINK_COMMAND = re.compile(
    BEFORE_PROGRAM + r"readlink(?P<operands>(?:[ \t]+(?:2>(?:&1|[ \t]*/dev/null)"
    r"""|(?:\$\{\w+\}|"(?:\$\{\w+\}|[^\s"'\\`(){}])*"|'[^\s"'\\`(){}]*'|[^\s"'\\`;|&<>(){}])+))+)"""
)
# What the live code of a text is made of (`_LiveCode`): the program of a command not reached yet, a
# `case` there, a shell there up to the text of its `-c`, a run of characters with no meaning of
# their own, and the expansions and quotes that are read past in one step.
AT_PROGRAM = re.compile(BEFORE_PROGRAM)
FUNCTION_BODY = re.compile(r"\s*\{")
CASE_WORD = re.compile(r"(case|esac)(?![^\s;&|)])")
SHELL_TEXT_OPTION = re.compile(
    BEFORE_PROGRAM + r"""(?:\w+=[^\s'"$`\\]*[ \t]+)*"""
    r"(?:(?:timeout|nice)(?:[ \t]+(?:-[\w=.-]+|\d[\w.]*))*[ \t]+)*"
    rf"(?:/(?:usr/)?bin/)?{SHELL_NAMES}{SHELL_OPTIONS}[ \t]+"
)
CODE_RUN = re.compile(r"[^\\'\"$`#<>();&|\n]+")
QUOTED_RUN = re.compile(r"[^\\\"$`]+")
PLAIN_EXPANSION = re.compile(
    r"""\$\$|\$\(\([^()'"`\\]*\)\)|\$\{(?:[^{}"'`\\]|\$\{[^{}"'`\\]*\})*\}|\$(?![({'"])"""
)
# A process number that bash and zsh read apart outside quotes: zsh starts an expansion or a `$'..'`
# at the second `$`.
NUMBER_READ_APART = re.compile(r"\$\$[({\['\"]")
IN_BACKTICKS = re.compile(r"(?:[^\\`]|\\.)*", re.DOTALL)
HEREDOC_START = re.compile(
    r"<<(?P<tabs>-?)[ \t]*(?P<quote>(?P<pair>['\"])|\\)?(?P<end>[\w.-]+)(?(pair)(?P=pair))"
    r"(?=[ \t\n;&|<>()]|\Z)"
)
GROUP_CLOSERS = frozenset({"}", "done", "fi", "esac"})  # a compound command's last word
# Commands a read may pipe into: they only print what they read, so no path is acted on.
PIPE_FILTERS = frozenset(
    {
        "cat",
        "head",
        "tail",
        "wc",
        "grep",
        "egrep",
        "fgrep",
        "cut",
        "tr",
        "nl",
        "tac",
        "sort",
        "uniq",
    }
)
CLASS_ESCAPE = re.compile(r"\\[wWdDsS]")  # a regex's `\w`: it can match any one name character
# Commands that run their arguments as a command, so `<wrapper> ... claude` starts claude (the
# names are wrapper_commands.WRAPPERS). A command string (`sh -c`, `su -c`, `script -c`) is read as
# the option's value, quotes dropped.
WRAPPERS: frozenset[str] = _WRAPPER_COMMANDS.WRAPPERS
POSITIONAL_WRAPPERS: frozenset[str] = _WRAPPER_COMMANDS.POSITIONAL_WRAPPERS
ANYWHERE_WRAPPERS: frozenset[str] = _WRAPPER_COMMANDS.ANYWHERE_WRAPPERS
# Commands that run a program named later in their arguments (wrapper_commands.LAUNCHERS). The
# head walk reads one as a wrapper. Where one has a run word (LAUNCHER_RUN_WORDS), every word
# between the launcher and that word is skipped, whatever options it holds (`poetry -C dir run`);
# else a subcommand word may follow it (LAUNCHER_COMMANDS) and, for direnv, a directory. The
# coven-writer check also reads every word after one as a program it may run.
LAUNCHER_RUN_WORDS: Mapping[str, frozenset[str]] = _WRAPPER_COMMANDS.LAUNCHER_RUN_WORDS
LAUNCHERS: frozenset[str] = _WRAPPER_COMMANDS.LAUNCHERS
PYTHON = re.compile(r"python[\d.]*")
LAUNCHER_COMMANDS = frozenset({"run", "exec", "tool", "develop", "x"})
DIRECTORY_LAUNCHERS = frozenset({"direnv"})  # `direnv exec <dir> <program>`
# A redirect, which may sit before a command's name (`>out claude`), and a bare redirect operator,
# whose target is the next word (`> /dev/null claude`): `_due_after` and `_arguments` read it. It
# matches malformed operators too, so that no program after one is missed; `_TextMap.program` has its
# own, READ_PAST_OPERATOR. `&>` reaches the head as `>`: `&` splits.
REDIRECT = re.compile(r"\d*(?:<|>|&>)")
REDIRECT_OPERATOR = re.compile(r"\d*(?:<<-|[<>]{1,3}[&|]?|&>{1,2})")
# A redirect's operator with the digits that belong to it (`0<`, not the 2 of `a2>`), in the parts
# `_redirects_apart` writes it from. The `&` and `|` around it end no command.
REDIRECT_PARTS = re.compile(r"((?<!\S)\d+)?(?:&(?=>))?([<>]+)[&|]?")
# The file of a redirect, one word with whatever its quotes and backslashes hold.
REDIRECT_FILE = re.compile(
    r"""(?<=[<>])([&|]?[ \t]*)(?:'[^']*'|"(?:\\.|[^"\\])*"|\\.|[^\s'"\\;&|<>()`])+"""
)
CHANGE_DIR = frozenset({"cd", "pushd"})
# The words that run a shell's own command, whatever an alias or a function of its name does,
# with the options that change nothing about it (`command -v cd` runs no `cd`).
OWN_COMMAND = frozenset({"command", "builtin", "-p", "--"})
# A `cd` or `pushd` word of a text, quotes and all, bounded as SHELL_SPLIT bounds a word ...
CD_WORD = re.compile(r"(?<![^\s;&|<>()`'\"=,{}])(?:cd|pushd)(?![^\s;&|<>()`'\"=,{}])")
# ... and the one operand it may have for `_written_cds_clear`: a literal path from `/` or `~/`
# (a quoted `~` is literal: not from `~/`; for a `~name` see CD_LITERAL), maybe in quotes, that no
# other text goes on with and no other operand follows (zsh's `cd old new` swaps a part of the
# folder) before the command ends.
CD_OPERAND = re.compile(
    r"[ \t]+(?:--[ \t]+)?(?:(?P<q>['\"])(?P<quoted>/[\w./@+%:,=-]*)(?P=q)"
    r"|(?P<bare>(?:/|~(?![\w.@+%:,=-]))[\w./@+%:,=-]*))(?=['\"`]?[ \t]*(?:$|[\n;&|)]))"
)
# The start of a literal operand of `cd` for `_clear_cd`: what stands after a `~` before the first `/`
# names a user's folder or one the shell remembers.
CD_LITERAL = re.compile(r"/|~(?:/|\Z)")
# Characters that continue a name: the store's name counts only as a whole token without them.
NAME_CHARS = "A-Za-z0-9_.-"
LOOKUP_OPTIONS = frozenset({"-v", "-V"})  # `command -v claude` only looks claude up
# Commands that print where claude is, and the openers of a command substitution, whose output
# can land in command position.
LOOKUPS = frozenset({"which", "command", "type", "whence", "whereis"})
SUBSTITUTIONS = ("$(", "`")
# COMMAND_SPLIT keeping the delimiters, which tell whether a pipe feeds the next command.
COMMAND_PARTS = re.compile(f"({COMMAND_SPLIT.pattern})")
# A redirect of stdin (`<file`, `<<<`, `<<EOF`), and what `sh <(...)` and `< <(...)` leave in the
# command once `(` splits it. What sources stdin as a script, and what runs its input as commands.
STDIN_REDIRECT = re.compile(r"0?<")
STDIN_FILES = ("/dev/stdin", "/dev/fd/", "/proc/self/fd/")
SOURCES = frozenset({"source", "."})


# The programs that run what stdin holds as shell text when their options leave no command to run
# (sudo, doas and screen), or that always start a shell (su, runuser and script), or start one
# when given no command (SHELL_STARTERS: chroot, unshare and the like; busybox, by its applet), or
# that read their program from stdin (make `-f -`, eval): wrapper_commands.runs_stdin_as_commands
# decides each from the words as the receiver is given them, read when this module loads so that a
# copy of wrapper_commands without it fails closed.
_RUNS_STDIN_AS_COMMANDS: Callable[[Sequence[str]], bool] = _WRAPPER_COMMANDS.runs_stdin_as_commands
_Tail: Callable[[Sequence[str], int], Sequence[str]] = _WRAPPER_COMMANDS.Tail
_SPLIT_ENV_STRING: Callable[[Sequence[str], int], tuple[list[str], int] | None] = (
    _WRAPPER_COMMANDS.split_env_string
)
# Each of these holds the rest's words (busybox's applet may be another busybox).
FIRST_ONLY_READERS = frozenset({"su", "runuser", "script", "make", "busybox"})
EVAL = "eval"
SHELL_STARTERS: frozenset[str] = _WRAPPER_COMMANDS.SHELL_STARTERS
STDIN_READERS = frozenset(
    {*_WRAPPER_COMMANDS.READER_SYNTAX, *FIRST_ONLY_READERS, *SHELL_STARTERS, EVAL}
)
INPUT_RUNNERS: frozenset[str] = _WRAPPER_COMMANDS.INPUT_RUNNERS
PARALLEL = "parallel"
ENV, SPLIT_LETTER, SPLIT_STRING = "env", "S", "split-string"  # `env -S 'cmd args'`
# parallel's argument separators: the words after one are its inputs, and maybe its commands.
INPUT_SOURCES: frozenset[str] = _WRAPPER_COMMANDS.INPUT_SOURCES
PLACEHOLDER, PLACEHOLDER_WORD = "{}", "_"
# The programs that start a session, which a restricted session may not start: a new session would
# leave the one the guard judges.
STARTED_PROGRAMS: Final = ("claude", "codex")
# Each as a whole word: not `.claude`, `claude-code-guide` or `codex_x`.
PROGRAM_WORDS = {
    "claude": re.compile(r"(?<![\w.-])claude(?![\w.-])"),
    # Before a `/` it is a folder (`src/codex/a.py`). Claude Code's own program is in such a folder.
    "codex": re.compile(r"(?<![\w.-])codex(?![\w./-])"),
}
# In an address (`https://...`) that folder counts again: a shell may be given what it serves. Each
# address is one match up to the next blank, so that a text with many of them is read once.
ADDRESS = re.compile(r"://\S*")
CODEX_IN_ADDRESS = re.compile(r"(?<![\w.-])codex/")
# A folder of tests for codex is no program where pytest is the program and the folder one of its
# plain operands (`python -m pytest tests/codex`). The ways to start pytest are this short list:
# any other word before it may take `pytest` as a value and run the word after. (The walk over a
# command's head ends at a `pytest` with no option before it: that one needs no exception.) No
# quote, backslash or expansion may stand before the folder: the words are the ones the shell reads.
CODEX_TESTS = re.compile(r"(?<=[ \t])(?:[\w.~-]*/)*tests?/codex(?=[ \t]|$)", re.ASCII)
PYTEST_CALL = re.compile(
    r"[ \t]*(?:env[ \t]+)?(?:[A-Za-z_]\w*=[\w.,:/-]*[ \t]+)*(?:timeout[ \t]+\d+[ \t]+)?"
    r"(?:uv[ \t]+run[ \t]+--frozen|(?:uv[ \t]+run[ \t]+)?(?:[\w./-]*/)?python[\d.]*[ \t]+-m)"
    r"[ \t]+pytest(?:[ \t]+[\w.,:=/~-]+)+(?=[ \t]|$)",
    re.ASCII,
)
# Something else on the line may redefine what runs the tests, or read their words back and run them.
# So no folder is set aside on a line that is not plain: one with a group, an expansion other than
# `$?`, a heredoc, a `~name`, a name with a subscript, or a word that can do either.
NOT_PLAIN = re.compile(
    r"[(){}`]|\$(?!\?)|<<|~(?![/\s]|$)|\w\["
    r"|alias|function|hash|trap|eval|source|xargs|coproc|enable",
    re.IGNORECASE,
)
# `npx @anthropic-ai/claude-code`. Searched in the command without its data parts (a commit message,
# a PR body, a search pattern), so that `--body "... https://claude.com/claude-code"` passes.
CLAUDE_PACKAGE = "claude-code"
# A local file named like the package, with a source or text extension (`claude-code-guard.js`,
# `claude-code.d.ts`), is no package: in a word of a printing command (`_file_name_words`) it is
# blanked before the check, so that `cat apps/claude-code-guard.js` and `find . -name
# claude-code.d.ts` pass. The name must start there: `my-claude-code-x.js` and the tarball
# (`anthropic-ai-claude-code-<version>.tgz`) are no such file. The scope
# (`@anthropic-ai/claude-code-guard.js`) and the platform packages
# (`@anthropic-ai/claude-code-linux-x64`, which hold the native binary) stay refused. The blank is
# a space, so the two halves around a file name never join into a name.
CLAUDE_CODE_FILE = re.compile(
    rf"(?<![\w.-])(?<!@anthropic-ai/){CLAUDE_PACKAGE}(?:[-_.][\w.-]*)?"
    r"\.(?:js|mjs|cjs|ts|mts|cts|py|md|txt|json|log)(?![\w./-])"
)
# Substitution, process substitution and input redirection: a text holding one may feed a file name
# to a command, so it gets no file-name blanking (`_file_name_words`). A `>` is judged by where it
# goes (`_printing_commands`).
WORD_FEEDERS = frozenset("$`<")
# What may stand beside a search for a file name: a child process, `cd`, `pwd`, and `test` or `[`,
# which only test the file (`_only_child_processes`).
FILE_SEARCH_BUILTINS = INERT_BUILTINS | {"test", "["}
# Codex's package, by its scoped name: `codex` alone is a common word. No local file is set aside
# for it, as CLAUDE_CODE_FILE does for claude's.
CODEX_PACKAGE = "@openai/codex"
# The plain version queries start no session: the start rule skips them, and only them.
VERSION_QUERIES = (("claude", "--version"), ("claude", "-v"), ("codex", "--version"))
# `claude plugin validate|test PATH...` reads a plugin's folder and starts no session (the docs: it
# needs no session, sign-in or network). Only `--strict` is let through as an option: `validate`
# also has `--json`, which stays refused too. Any other `claude plugin` command (`install`,
# `enable`, `update`, `eval`, `marketplace`) changes state or starts sessions.
PLUGIN_CHECK_HEAD = ("claude", "plugin")
PLUGIN_CHECK_COMMANDS = frozenset({"validate", "test"})
PLUGIN_CHECK_OPTION = "--strict"
# What may stand beside a plugin check, which a redefined `claude` (a function, an alias, a changed
# PATH) would turn into anything: a child process, `cd`, `pwd`, `test`, `[` and `echo`, which set
# no name the shell runs (`_only_child_processes`).
PLUGIN_CHECK_BUILTINS = FILE_SEARCH_BUILTINS | {"echo"}
# The options of `time` (POSIX `-p`, and `--`): the word after them is what it runs, so a shell
# word, an assignment or a redefinition there is judged like any other command's.
TIME_OPTIONS = frozenset({"-p", "--"})
LINE_CONTINUATION = "\\\n"
# What separates words on one shell line. Python's str.split() also splits on characters bash keeps
# inside a word (\v, \x1c) and on a newline, which makes `--version` a second command.
LINE_BLANKS = re.compile(r"[ \t]+")
GLOB_CHARS = frozenset("*?[")
# The path glued behind several short options (`-qO$HOME/x`): from the first character after the
# letters that can start one.
GLUED_PATH = re.compile(r"-[A-Za-z0-9]{2,}([/~$.].*)", re.DOTALL)
# The git commands whose `-S` and `-G` take a text to look for in the changes.
PICKAXE_COMMANDS = frozenset({"log", "diff", "show"})
# The options of git before its subcommand that `_glued_text_option` reads past, and how many words
# each takes; the options of `git stash push` without a value.
GIT_LEADING_OPTIONS = {"-C": 2, "-c": 2, "--no-pager": 1}
STASH_PUSH_LETTERS = "Sakpqu"
# The options that name the folder a command runs in (`env -C`, `sudo -D`, `make --directory`) or
# writes its files in (`curl --output-dir`).
FOLDER_OPTIONS = frozenset({"-C", "-D", "--chdir", "--directory", "--output-dir"})
# What may end a `cd` before the next command: a subshell, `||`, a pipe, the background.
PASSING_CD = re.compile(r"[)|]|(?<![&>])&(?![&>])")
# One unit of a glob: a `[...]` class, a backslash escape, or any other character.
GLOB_UNIT = re.compile(r"\[[!^]?\]?[^\]]*\]|\\.|.", re.DOTALL)
UNIT_OUTSIDE_A_CLASS = re.compile(r"\\.|.", re.DOTALL)
# A bracket set the shell reads and fnmatch does not: a negated one (`[^`) or one with a class by name.
SHELL_SET = re.compile(r"\[\^|\[[^\]\[/]*\[[:=.]")
# A whole set, its classes by name read as such, and a component of a word that may hold some. In
# one, what is no literal character: a set, a wildcard, a quote, a regular expression's escape (`\\n`).
# The `!` or `^` of a negated set is never given back (`?+`): the set's body could take it too, and a
# match that fails would try both ways for each set.
WHOLE_SET = r"\[[!^]?+\]?(?:\[[:=.][^\]\[\n]{0,32}\]|[^\]\[\n]|\[(?![:=.])){0,255}\]"
SET_COMPONENT = re.compile(rf"(?:{WHOLE_SET}|\\.|[^\s;&|<>()`=,{{}}/\\\[])+")
NO_LITERAL = re.compile(rf"(?:{WHOLE_SET}|\\\w|[*?'\"])+")
# A heredoc: its delimiter's word, the rest of its line, and its body.
HEREDOC_BODY = re.compile(
    r"(?<!<)<<(?!<)(?P<tabs>-)?[ \t]*(['\"\\]?)(?P<end>[\w.-]+)\2[^\n]*\n"
    r"(?P<body>.*?)(?:^(?(tabs)\t*)(?P=end)$|\Z)",
    re.DOTALL | re.MULTILINE,
)
# An escaped character, or the shell's own number, maybe on two lines, and what may follow a number
# that a reader could take for the start of an expansion (`_number_readings`).
ESCAPE_OR_NUMBER = re.compile(r"\\.|\$(?:\\\n)*\$", re.DOTALL)
AFTER_NUMBER = re.compile(r"(?:\\\n)*[({]")
# The expansions that a split at braces and parentheses cuts out of their word (`_joined_texts`):
# `${p}`, then `$(...)` and backticks.
BRACED_EXPANSION = re.compile(r"\$\{[^{}]*\}")
SUBSTITUTION = re.compile(r"\$\([^()]*\)|`[^`]*`")
BACKTICKS_IN_A_PATH = re.compile(r"(/[^\s`;&|/]*)`([^`]*)`")
# What stands for one of them in a joined text: a variable no environment sets.
UNKNOWN_PART = "$__coven_unknown"
# What the scanner does not follow, for the reader scan alone (`_scannable`): a braced variable,
# arithmetic, a process substitution and `[[ ]]`, and what each of the last two is scanned as.
UNSCANNED = re.compile(
    rf"{BRACED_EXPANSION.pattern}|\$\(\([^()]*\)\)|<\(|(?<![^\s;&|(])\[\[(?=\s)|(?<=\s)\]\](?![^\s;&|)])"
)
SCANNED_FORMS = {"<(": "$(", "[[": "[ ", "]]": "] "}
# Remote CLIs whose host a restricted session must write out in the command, and their
# names as whole words, for a text a shell reads from stdin.
REMOTE_CLIS = frozenset(
    {"ssh", "scp", "sftp", "rsync", "nc", "psql", "pg_dump", "pg_restore", "mysql", "sqlcmd"}
    | {"curl", "wget"}
)
REMOTE_WORD = re.compile(rf"(?<![\w.-])(?:{'|'.join(sorted(REMOTE_CLIS))})(?![\w.-])")
# Variables a remote CLI reads its host (or its proxy) from: one set on the line to a value that
# may expand makes a remote CLI named in the command a problem.
HOST_VARS = frozenset(
    {"PGHOST", "PGHOSTADDR", "DATABASE_URL", "SQLCMDSERVER", "MYSQL_HOST", "PGSERVICE"}
    | {"http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "all_proxy"}
    | {"ftp_proxy", "FTP_PROXY"}
    | {"SQLCMDINI", "PGSYSCONFDIR"}  # a file of commands or a service file, which name hosts
)
# Where a URL's authority ends: curl, libpq and wget end it at the first `/`, `?` or `#`.
AUTHORITY_END = re.compile(r"[/?#]")
SCHEME_MARK, DEFAULT_SCHEME = "://", "http://"  # curl and wget read `host/x` as `http://host/x`
# Commands that set the names they are given from input the guard cannot see (`read h`,
# `printf -v h`, zsh's `print -v h`), and the loop that binds its name to each of its words.
INPUT_BINDERS = frozenset({"read", "mapfile", "readarray", "getopts", "select", "printf", "print"})
LOOP = "for"
PRINTF_VARIABLE = "-v"  # `printf -vNAME` and zsh's `print -vNAME` set NAME
VARIABLE_PRINTERS = frozenset({"printf", "print"})
ARRAY_OPEN = "("  # right after `name=` or `name+=`: an array assignment
READ_ARRAY = "a"  # `read -raNAME` sets the array NAME
# After one of these first words, or a `&`, `|` or `(` before a command, an assignment may not run
# (or may run in a subshell): it can keep a name non-literal, never make it literal.
COMPOUND_WORDS = frozenset(
    {"if", "then", "else", "elif", "do", "while", "until", "for", "select", "case", "{", "!"}
)
# The keywords that open a simple command before its own first word (`then h=x`, `do ssh $h`).
LEADING_KEYWORDS = COMPOUND_WORDS - {LOOP, "select"}
# Commands that take every quoted word as data: none expands a glob in one or runs one as code, so
# a glob character in quotes is literal on a line of these alone (`_quotes_stay_literal`; find,
# sed and rg by their own checks). Any other command, a wrapper or a keyword (`for`, `do`) keeps
# the strict reading.
GLOB_LITERAL_COMMANDS = frozenset(
    {
        *("cd", "pwd", "ls", "cat", "head", "tail", "wc", "grep", "egrep", "fgrep", "echo"),
        *("printf", "cut", "tr", "sort", "uniq", "nl", "tac", "jq", "diff", "cmp", "stat"),
        *("test", "[", "true", "false", ":"),
    }
)
# GNU sed: short options that take no value (`-i` takes the rest of its word as a suffix), and
# long ones. Any other (`-f`, `-l`, `--file`, `--posix`, an abbreviation) stops the reading.
SED_FLAG_LETTERS = frozenset("nErsuzb")
SED_LONG_FLAGS = frozenset(
    {"quiet", "silent", "regexp-extended", "separate", "unbuffered", "null-data", "binary"}
)
# The start of the option by which it changes its files.
SED_IN_PLACE = re.compile(rf"-[{''.join(sorted(SED_FLAG_LETTERS))}]*i|--i")
# GNU sed commands, by what follows their letter. `e`, `w`, `W` (run a command, write a file),
# `v` and any other letter are none of these: the script counts as one that may run.
SED_BARE_COMMANDS = frozenset("=dDgGhHnNpPxzF}")
SED_NUMBER_COMMANDS = frozenset("lLqQ")  # an optional number
SED_TEXT_COMMANDS = frozenset("aic")  # text to the end of the line, `\` + newline going on
SED_FILE_COMMANDS = frozenset("rR")  # a file name to the newline, a backslash or not
SED_LABEL_COMMANDS = frozenset("btT:")
SED_SUBSTITUTE_FLAGS = frozenset("gpiImM0123456789")  # not `e` (run) or `w` (write)
SED_COMMAND_ENDS = frozenset({"", ";", "\n", "}", "#"})
# Calls that expand a glob in a python or node heredoc body: such a body is read strictly.
GLOB_CALLS = ("glob", "fnmatch", "__import__", "importlib")  # an import by a built name too
BODY_COPIERS = frozenset({"cat", "tee"})  # read a heredoc body only to copy it
# Where a heredoc reader named by its path is the program its name says: a system bin folder a
# session cannot write (not `~/`, nor `/usr/local/bin/`, which Homebrew leaves writable).
TRUSTED_READER_FOLDERS = ("/usr/bin/", "/bin/")
CONDITIONAL_MARKS = frozenset("&|(")
BINDING = re.compile(r"([A-Za-z_]\w*)(\+?)=")
# A sed operand by a folder variable (`$CM/a.md`, `"$CM/a.md"`), and the plain path such a
# variable may be bound to (`/x`, `~/x`, `$HOME/x`: no blank, quote or glob); see _bound_folders.
FOLDER_OPERAND = re.compile(r'(?P<q>"?)\$(?P<name>[A-Za-z_]\w*)(?:/[\w./@+:,%=-]*)?(?P=q)')
FOLDER_VALUE = re.compile(r"(?:~|\$HOME)?/[\w./@+:,%=-]*")
# A bare mention of IFS or HOME (not `$IFS`) may set it: `$CM` may then split into an option.
SPLIT_VARIABLE = re.compile(r"(?<![\w$])(?:IFS|HOME)(?!\w)")
# Builtins that set a variable by a name given as a word, which may be built at run time
# (`read $n$m`): a line with one binds no folder variable.
NAME_SETTERS = frozenset(
    {
        "read",
        "printf",
        "print",
        "mapfile",
        "readarray",
        "getopts",
        "let",
        "typeset",
        "readonly",
        "unset",
        "wait",
        "coproc",
        "source",
        ".",
        "declare",
        "export",
        "local",
        "eval",
        "set",
    }
)
VARIABLE_ONLY = re.compile(r"""['"]?\$([A-Za-z_]\w*)['"]?""")
VARIABLE_REFERENCE = re.compile(r"\$\{?([A-Za-z_]\w*)")
PLAIN_REFERENCE = re.compile(r"\$([A-Za-z_]\w*)")  # `$NAME`, which a bound value can replace
SPLITTING = frozenset(" \t\n*?[")  # in an unquoted value: it splits or globs
EXPANDING = frozenset("$`*?[]{}~")  # in a word whose value is unknown: this part may expand
# Wrappers that run a command string given after an option holding `c` (`sh -c`, `su -lc`).
COMMAND_STRING_RUNNERS: frozenset[str] = _WRAPPER_COMMANDS.COMMAND_STRING_RUNNERS
MAX_SHELL_DEPTH = 3  # command strings inside command strings, followed this deep
# ssh's `-o` settings that name a host, and those that run a command (read as a command string).
HOST_SETTINGS = frozenset({"hostname", "proxyjump"})
COMMAND_SETTINGS = frozenset({"proxycommand", "localcommand", "knownhostscommand"})
SETTING = re.compile(r"""['"]?\s*([A-Za-z]+)\s*[=\s]\s*(.*)""", re.DOTALL)
REMOTE_SCHEMES = ("rsync://", "scp://")
ALIAS = "alias"
ALIAS_TABLE = re.compile(r"(?:BASH_ALIASES|aliases|galiases|saliases)[\[+=]")
# A heredoc and its delimiter word (not a `<<<` here-string). One with no quote in its delimiter
# expands its body, which the scanner does not read: the refusal then names the fix.
HEREDOC = re.compile(r"(?<!<)<<-?[ \t]*([^\s;&|<>()]+)")
QUOTE_MARKS = frozenset("'\"\\")
UNFOLLOWED = "cannot tell where its host comes from"
UNQUOTED_HEREDOC = (
    "cannot read an unquoted heredoc; quote the heredoc delimiter, as in <<'EOF', so the guard"
    " can read it"
)
BLANKS = " \t"
COMMAND_BLANKS = frozenset(" \t\n")  # in a word in command position: a command string

# What sits at the top of the memory store: a `*` before one of these after a cd can reach into it.
STORE_ENTRIES = (".git", "systems", "approvals", "projects", "user", "handoffs")
# What sits in coven's config folder: a `*` before one of these after a cd can reach into it.
CONFIG_ENTRIES = ("config.json", "owned.json")
# Claude Code's folder, the settings files it reads there and in every project, and its plugins.
CLAUDE_FOLDER = ".claude"
SETTINGS_FILES = ("settings.json", "settings.local.json")
PLUGINS_FOLDER = "plugins"
PLUGIN_ENTRIES = ("cache", "marketplaces", "data", "installed_plugins.json")
# Codex's home, the settings files it reads there and in every project, and the machine folder
# that holds coven's managed hook, with what coven puts at its top.
CODEX_FOLDER = ".codex"
CODEX_SETTINGS_FILES = ("config.toml", "hooks.json")
CODEX_MANAGED = Path("/etc/codex")
CODEX_MANAGED_ENTRIES = ("requirements.toml", "coven")
# Claude Code's user folder as a whole, and its state file in the home folder: what sits at the top
# of the folder, for a bare `*` before one after a cd.
CLAUDE_JSON = ".claude.json"
CLAUDE_FOLDER_ENTRIES = (
    *("CLAUDE.md", "settings.json", "settings.local.json", "keybindings.json", ".credentials.json"),
    *("agents", "skills", "commands", "hooks", "output-styles", "plugins", "projects", "todos"),
    *("history.jsonl", "shell-snapshots", "statsig"),
)
# A session's own scratch folders in the user folder: its background job's folder, which Claude
# Code names in the hook's CLAUDE_JOB_DIR (`<folder>/jobs/<id>`), and the folder beside its
# transcript (`<folder>/projects/<project>/<session id>.jsonl`), but for its subagents' transcripts.
JOB_VARIABLE = "CLAUDE_JOB_DIR"
JOBS_FOLDER = "jobs"
PROJECTS_FOLDER = "projects"
TRANSCRIPT_SUFFIX = ".jsonl"
SUBAGENTS_FOLDER = "subagents"
SESSION_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
JOB_NAME = re.compile(rf"(?<!\w){JOB_VARIABLE}(?!\w)")
JOB_REFERENCE = re.compile(rf"\$\{{{JOB_VARIABLE}\}}|\${JOB_VARIABLE}(?!\w)")
# What may stand right before and right after a `$CLAUDE_JOB_DIR` that starts a word and expands
# as the hook has it: not zsh's `$CLAUDE_JOB_DIR:h` or `$CLAUDE_JOB_DIR[1]`, nor `x$CLAUDE_JOB_DIR`.
JOB_WORD_BEFORE = frozenset(' \t\n"=<>(;|&')
JOB_WORD_AFTER = frozenset("/ \t\n\"';&|)<>")
# What a written word may hold that the guard does not follow (`_may_name_zone`): a parameter,
# command or arithmetic expansion, a backtick, or a brace expansion.
UNPINNED_EXPANSION = re.compile(r"\$|`|\{[^{}]*(?:,|\.\.)[^{}]*\}")
# The text of those expansions, each read as a glob's `*` to see what a word may spell
# (`.cl${X}aude` may be `.claude`).
EXPANSION_TEXT = re.compile(r"\$\{[^}]*\}|\$\([^)]*\)|`[^`]*`|\$\w+|\$.|[{},]")
# A written word's leading current folder, which the guard knows where the text's `cd`s go.
CURRENT_FOLDER = re.compile(r"^(?:\$PWD|\$\{PWD\}|~\+)(?=/|$)")
# What may stand before a name that is still the same file.
CURRENT_DOTS = re.compile(r"^(?:\./+)+")
# A word, or the value after its `name=` or `--name=`, that does not start in the current folder.
NOT_RELATIVE = re.compile(r"(?:(?:--)?[\w-]+=)?[/~$`]")
# Folders whose paths stand for others (`/proc/self/cwd`, `/dev/fd/3`, `/dev/stdin`), and the
# files of /dev a write may still go to: a stream or the terminal. The rest of /dev names no file
# a write could reach the zone by: `/dev/shm` is a folder like /tmp, `/dev/tcp/HOST/PORT` a socket.
ALIAS_FOLDERS = ("/proc", "/dev/fd", "/dev/stdin")
# The folders below which a process's own folder may be named (`_walked_cd`).
PROCESS_PLACES = ("/proc", "/dev")
DEV_WRITABLE = frozenset({"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty"})
# A word of a text that holds a brace expansion (`{a,b}`, `{1..3}`, nested too; `_brace_members`),
# matched only from its start: a long word is scanned once.
BRACE_WORD = re.compile(r"(?<![^\s;&|()<>`])[^\s;&|()<>`]*\{[^\s;&|()<>`]*")
# A text with none of these holds no expansion to glue.
GLUABLE = frozenset("$`{")
# What `_glued_expansions` keeps in an expansion's word: blanks, separators, parentheses, braces
# and backticks, as private-use characters.
GLUED = str.maketrans({char: chr(0xE000 + at) for at, char in enumerate(" \t\n;&|(){}`<>")})
UNGLUED = str.maketrans({chr(0xE000 + at): char for at, char in enumerate(" \t\n;&|(){}`<>")})
# What the user folder's zone adds to READ_COMMANDS: `rg` (it writes no file), and the commands
# that only print or do nothing, which a path may follow (`echo $CLAUDE_CONFIG_DIR`). A reader of
# PROGRAM_READERS has options that run a program (`rg --pre CMD` runs CMD on each file).
CLAUDE_FOLDER_READERS = frozenset(
    {
        *("rg", "jq", "echo", "printf", "true", "false", "pwd", "sleep", ":"),
        *("break", "continue", "exit"),  # a loop's or a text's end
        *("sort", "uniq", "cut", "tr", "column"),
    }
)
# Readers that read no file: what they print is their own words, which another command may take.
ECHOES = frozenset({"echo", "printf"})
PROGRAM_READERS = frozenset({"rg"})
# Readers that read every word as a pattern, a name or text to print, never as a command or a number
# (not `test`, `printf` or `exit`): a `$(` or a backtick quoted in one of their words runs nothing.
QUOTED_TEXT_READERS = frozenset(
    {
        *("cat", "head", "tail", "wc", "ls", "stat", "grep", "egrep", "fgrep", "diff", "cmp"),
        *("du", "realpath", "readlink", "md5sum", "sha1sum", "sha256sum", "tac", "nl"),
        *("basename", "dirname", "rg", "jq", "echo", "sort", "uniq", "cut", "tr", "column"),
        *("find", "sed"),
    }
)
PROGRAM_OPTIONS = ("--pre", "--hostname-bin")
# The options of `cp` that neither link, name a folder nor take a value, and of `tar` that create
# an archive of its operands: `cp -a SRC DEST` and `tar -cf ARCHIVE SRC` read their sources.
COPY_OPTIONS = frozenset("arRpvfniuPHxdT")
ARCHIVE_OPTIONS = frozenset("czjJvfpPha")
RUNS_COMMAND = re.compile(r"\$\(|`|[<>]\(")  # a command substitution or a process substitution
# Commands whose code is a word, a file's body or standard input: the guard cannot tell what that
# code writes, so a zone with `shell_reads` refuses it when it names the zone (python by
# PYTHON_NAME).
INTERPRETERS = frozenset(
    {*("node", "perl", "ruby", "awk", "gawk", "mawk", "nawk", "sqlite3", "php", "lua", "deno")}
)
# Commands that make the paths they are given, outside CHANGES_OPERANDS.
PATH_CREATORS = frozenset({"touch", "mkdir"})
# What an `xargs` that only prints may run, for the user folder zone: readers that no option or
# operand xargs appends makes write or run anything (not sed, sort, find, whose options GNU reads
# anywhere: an appended `-i`, `-o x` or `-delete`) ...
XARGS_READERS = frozenset(
    {*("cat", "head", "tail", "wc", "ls", "stat", "grep", "egrep", "fgrep", "basename")}
    | {*("dirname", "realpath", "readlink", "du", "md5sum", "sha1sum", "sha256sum", "echo")}
)
# ... and the xargs options it may have: flags, and options with a value (glued or the next word).
# Any other (`-I`, `-i`, `--replace`, `-a`, `-E`, `-p`) stops the reading.
XARGS_FLAGS = frozenset("0rtx")
XARGS_VALUED = frozenset("nLPsd")
XARGS_LONG_FLAGS = frozenset({"null", "no-run-if-empty", "verbose", "exit"})
XARGS_LONG_VALUED = frozenset({"max-args", "max-lines", "max-procs", "max-chars", "delimiter"})
# What runs code from a file or standard input, by name: a file a read writes in the same text may
# be what it runs (`echo 'rm -rf ~/.claude' > /tmp/s; sh /tmp/s`), as may a program by its path.
CODE_RUNNERS = frozenset(
    {*SHELL_READERS, *INTERPRETERS, *SCRIPT_RUNNERS, "xargs", "exec", "nohup", "setsid", "env"}
    | {*("stdbuf", "watch", "flock", "chrt", "ionice", "taskset", "strace", "ltrace")}
)
# How code finds a home folder without writing it down: with `.claude` in the same code, it names
# the zone.
HOME_LOOKUP = re.compile(r"expanduser|Path\.home|homedir|HOME|getpwuid|getpass")
# A path with a `..` component, which may lead out of the folder a `cd` went to.
UP_PATH = re.compile(r"(?:^|/)\.\.(?:/|$)")
# A redirection target that is a file descriptor.
DESCRIPTOR_TARGET = re.compile(r"\d+|-")
# A variable a read may set (a loop's, `read`'s, an assignment's): a plain name that no program
# or the shell reads for what it does (the search path, the field separator, the home folder, a
# start-up file, the loader). zsh ties a lower-case array to some of them (`path` is PATH), so
# those count in both cases.
PLAIN_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
ZSH_TIED_NAMES = ("PATH", "CDPATH", "FPATH", "MANPATH", "MODULE_PATH", "MAILPATH", "FIGNORE")
# zsh runs NULLCMD for a redirection with no command (`< f`, a bare heredoc), READNULLCMD for a
# lone `< f`; it runs a prompt's `$(...)`, the functions its hook arrays name, and reads ZDOTDIR's
# startup files in a zsh it starts.
NULL_COMMANDS = ("NULLCMD", "READNULLCMD")
ZSH_HOOK_NAMES = (
    *("precmd_functions", "preexec_functions", "chpwd_functions", "periodic_functions"),
    *("zshaddhistory_functions", "zshexit_functions", "ZDOTDIR"),
    *("PROMPT", "PROMPT2", "PROMPT3", "PROMPT4", "RPROMPT", "RPROMPT2", "RPS1", "RPS2"),
)
BLOCKED_NAMES = frozenset(
    {*("PATH", "IFS", "HOME", "CDPATH", "ENV", "SHELL", "PWD", "OLDPWD", "TMPDIR", "USER")}
    | {*("PROMPT_COMMAND", "PS1", "PS2", "PS3", "PS4", "GLOBIGNORE", "FIGNORE", "MAIL", "LOGNAME")}
    | {*ZSH_TIED_NAMES, *(name.lower() for name in ZSH_TIED_NAMES)}
    | {*NULL_COMMANDS, *ZSH_HOOK_NAMES}
)
BLOCKED_PREFIXES = (
    "BASH",
    "LD_",
    "DYLD_",
    "GIT_",
    "CLAUDE",
    "PYTHON",
    "NODE_",
    "XDG_",
    "SHELLOPTS",
)
# What reads a variable's value as a name or a number, and so runs the command substitutions in a
# subscript of it (`D='a[$(rm x)]'`): an expansion that reads a name (NAME_EXPANSION: `${!D}`, a
# subscript `${a[D]}` or zsh's `$a[D]`, an offset `${x:D}`) or a number (ARITHMETIC_EXPANSION:
# `$((D))`, `$[D]`), a test's `-v` or `-R`, one of its number comparisons (zsh's test evaluates
# both sides), and the commands zsh gives a number (NUMBER_COMMANDS: `break $n`; `printf %d $n` by
# NUMBER_CONVERSION). What a word holds that is a number: an integer, a special parameter, a
# variable (VARIABLE_WORD) the text only sets to one, a count (`$(grep -c x f)`: COUNT_OPTIONS).
NAME_EXPANSION = re.compile(r"\$\{!|\$\{?#?\w+\[(?![@*]\]|\d+\])|\$\{#?\w+:(?![-=+?])")
ARITHMETIC_EXPANSION = re.compile(r"\$\(\(([^()]*)\)\)|\$\[([^\]]*)\]|\$\(\(|\$\[")
VARIABLE_WORD = re.compile(r'"?\$(?:\{(\w+)\}|(\w+)|[?#$!])"?')
SUBSTITUTION_WORD = re.compile(r'"?\$\(.*\)"?', re.DOTALL)
COUNTERS = frozenset({"grep", "egrep", "fgrep", "wc"})
COUNT_OPTIONS = frozenset("lcwm")  # wc's, which with no file print numbers alone
TEST_COMMANDS = frozenset({"test", "["})
NAME_TESTS = frozenset({"-v", "-R"})
NUMBER_TESTS = frozenset({"-eq", "-ne", "-lt", "-le", "-gt", "-ge"})
TEST_WORDS = frozenset({"!", "(", ")", "-a", "-o"})
NUMBER_COMMANDS = frozenset({"break", "continue", "exit", "return", "shift"})
NUMBER_CONVERSION = re.compile(r"%[-+ #0'\d.*]*[diouxXeEfFgGaA]")
INTEGER = re.compile(r"-?\d+")
# What a read may set or export for the programs it runs: their language, time zone, terminal,
# output width and colours, nothing a program runs by (`TAR_OPTIONS`, `RIPGREP_CONFIG_PATH`,
# `LESSOPEN`); and in front of a command, with a plain value (`LC_ALL=C grep`).
READ_NAME = re.compile(r"LC_[A-Z]+|LANG|LANGUAGE|TZ|COLUMNS|LINES|NO_COLOR|TERM|GREP_COLORS?")
READ_ENVIRONMENT = re.compile(rf"(?:{READ_NAME.pattern})=[\w.@:+-]*")
# The options of `sort` that name no file or program, and of `read` that only change how it reads.
SORT_OPTION = re.compile(r"-(?:[bdfghiMnRrsuVzcCm]+|[kt]\S*|S\S*)|--(?:reverse|unique|stable)")
READ_OPTIONS = frozenset("rs")
TIMEOUT_DURATION = re.compile(r"\d+(?:\.\d+)?[smhd]?")
# The words that open a command inside a compound one, and those that close it.
COMMAND_OPENERS = frozenset(
    {"if", "then", "elif", "else", "do", "while", "until", "!", "{", "time"}
)
COMPOUND_CLOSERS = frozenset({"done", "fi", "}", "esac"})
# The programs of a text that only reads, for the zones that ask `_only_reads_apart`. None takes an
# output file as an operand, makes a path or sets a variable. The options of `find`, `grep`, `sed` and
# `sort` are judged by what each may have (`_lists_files`, GREP_OPTION, `_sed_reads`, SORT_OPTION).
PLAIN_READERS = frozenset(
    {
        *("cat", "head", "tail", "wc", "ls", "stat", "grep", "egrep", "fgrep", "find", "sed"),
        *("sort", "cmp", "jq", "cut", "tr", "column", "nl", "tac", "du", "realpath"),
        *("readlink", "basename", "dirname", "md5sum", "sha1sum", "sha256sum"),
        *("echo", "true", "pwd", "cd"),
    }
)
GREPS = frozenset({"grep", "egrep", "fgrep"})
GREP_OPTION = re.compile(
    r"-[ABCEFGHILPRabcehilmnoqrsvwx\d]+|--(?:include|exclude|exclude-dir|color)=.*"
)
# Words that bash and zsh read differently (`_unread_word_rule`): a parenthesis that opens no command,
# array or function, zsh's number range `<1-9>`, and a `~name` for a name the machine does not know.
NUMBER_RANGE = re.compile(r"<\d*-\d*>")
HOME_NAME = re.compile(r"~([^/+\-\d\s;&|()<>'\"`$\\][^/\s;&|()<>'\"`$\\]*)")
MAY_READ_APART = re.compile(rf"\(|{NUMBER_RANGE.pattern}|{HOME_NAME.pattern}")
# What a `(` that opens commands may stand after in its command, the two ways to name a function
# before one, and the start of a command that sets arrays.
BEFORE_SUBSHELL = re.compile(
    r"(?:\s|\\\n|(?:do|then|else|elif|if|while|until|!|\{|coproc|time(?:[ \t]+-p)?)(?=[\s\\(]))*"
)
TIME_WORD = re.compile(r"time[ \t]+(?:-p[ \t]+)?")
NAMED_FUNCTION = re.compile(r"\s*function[ \t]+[^\s()]+\s*")
EMPTY_GROUP = re.compile(r"\(\s*\)")
ARRAY_NAME = re.compile(r"[A-Za-z_]\w*(?:\[.*\])?\+?=", re.DOTALL)
ARRAY_COMMAND = re.compile(
    r"[A-Za-z_]\w*(?:\[[^\]]*\])?\+?=|(?:declare|export|float|integer|local|private|readonly|typeset)\s"
)
# The start of a short loop up to its words, `for x (a b) ls`, or to its body, `for x do ls; done`,
# and the end of a `case` header.
SHORT_LOOP = re.compile(r"(?:for|select)\b(?:[ \t]+(?!(?:in|do)\b)\w+)*[ \t]*")
LOOP_BODY = re.compile(r"(?<=[ \t])(?:do|\{)(?=[\s\\(])")
CASE_HEADER_END = re.compile(r"(?:\sin|(?<!\sin)\s\{)\s*\Z")
# A test's `[[` and `]]`, the latter where a word starts; what may stand before a `(` in one that
# is no pattern; and what lets a test go on over a line end, before it and after it.
TEST_OPEN = re.compile(r"\[\[(?=[\s\\(])")
TEST_CLOSE = re.compile(r"\]\](?=[\s;&|()<>]|\\\n|\Z)")
BEFORE_TEST_GROUP = re.compile(r"(?:(?<!\S)(?:\[\[|!)|&&|\|\|)\s*\Z")
LONE_AND = re.compile(r"(?<!&)&(?!&)")
TEST_STOP = re.compile(rf"[;\n]|{LONE_AND.pattern}|(?<=[\s)]){TEST_CLOSE.pattern}")
BEFORE_TEST_LINE = ("&&", "||", "[[", "!", "(")
AFTER_TEST_LINE = ("&&", "||", "]]", ")")
# The first words of a header that takes a pattern and writes no file: a loop's or a `case`'s.
PATTERN_HEADS = frozenset({"for", "select", "case"})
# A program after what `_wrapper_end` reads past as a plain assignment, and a word's plain characters.
PROGRAM_WORD = re.compile(rf"\s*(?:{READ_ENVIRONMENT.pattern}[ \t]+)*(?P<name>[^\s;&|()<>]+)")
WORD_RUN = re.compile(r"[^\s;&|()<>]+")
NOT_IN_A_NAME = re.compile(r"[^\w./]")
# Readers that write a file they are given, so none of their words is only read.
WRITING_READERS = frozenset({"tee", "cp"})
# A shell and its options up to the text of its `-c`, behind any wrapper; and, as a whole word, a
# shell, and a pipe into one, for a heredoc's body.
FED_SHELLS = SHELL_STRING_RUNNERS | {"ksh"}
BEFORE_SHELL_TEXT = re.compile(rf"(?:^|[\s/;&|()`'\"\\]){SHELL_NAMES}['\"]?{SHELL_OPTIONS}[ \t]*\Z")
BEFORE_SHELL_TEXT_LIMIT = 200  # characters looked at for one
SHELL_WORD = re.compile(rf"(?<![^\s/;&|()`'\"\\]){SHELL_NAMES}(?![^\s;&|)`'\"])")
# What may stand before a command's program, and the rest of such a word: an assignment, a redirect.
ASSIGNED = re.compile(r"[A-Za-z_]\w*(?:\[[^\]\s]*\])?\+?=")
READ_PAST_OPERATOR = re.compile(r"\d*(?:<<[<-]?|<[>&]?|>[>&|]?|&>>?)[ \t]*")
WORD_BLANKS = re.compile(r"(?:[ \t]|\\\n)*")
REST_OF_WORD = re.compile(
    r"(?:'[^']*'|\"(?:[^\"\\]|\\.)*\"|`[^`]*`|\$\{[^}\n]{0,200}\}|\\.|[^\s;&|()<>'\"`\\])*",
    re.DOTALL,
)
PIPE = re.compile(r"\|&?")
COMMAND_END = re.compile(r"[;&|\n]")
# Where a command may start in a line whose quoted strings and innermost parentheses are taken out.
COMMAND_CUT = re.compile(r"(?<![<>])[;&|(](?!>)")
INNER_PARENTHESES = re.compile(r"\([^()]*\)")
# What a command may stand right behind in one: a group, a test, a loop's `do` or a `{`.
HEADER_CLOSE = re.compile(r"\)|(?<!\S)(?:\]\]|do|\{)(?=\s)")
# A shell that runs a script file: what a heredoc gives it is that script's input, no commands.
RUNS_SCRIPT = re.compile(
    rf"(?:[\w.~/-]*/)?{SHELL_NAMES}(?:[ \t]+-[eux]+)*[ \t]+(?!/dev/|/proc/)(?=[^\s;&|()<>]*[./])[\w.~/$]"
)
SHELL_CARRIERS = WRAPPERS | {"ssh"}  # run the shell that one of their words names
ARGUMENT_CARRIERS = frozenset({"xargs", "parallel"})  # what is piped into one is words, no commands
IN_DOUBLE_QUOTES = re.compile(r'\\([$`"\\\n])')
IN_BODY = re.compile(r"\\([$`\\\n])")  # a heredoc's body or backticks
# A part of a word: quoted, escaped or plain.
WORD_PART = re.compile(
    r"\$?'(?P<single>[^']*)'|\$?\"(?P<double>(?:[^\"\\]|\\.)*)\"|\\(?P<escaped>.)"
    r"|(?P<plain>[^\s;&|()<>'\"\\]+)",
    re.DOTALL,
)
BODY_TABS = re.compile(r"^\t+", re.MULTILINE)
# For a text `_LiveCode` does not follow: its quoted strings, escaped characters and comments, and a
# parenthesis that is not an empty pair.
OPAQUE = re.compile(
    r"\$'(?:[^'\\]|\\.)*'|'[^']*'|\"(?:[^\"\\]|\\.)*\"|\\.|(?<![^\s;&|(])#[^\n]*", re.DOTALL
)
# For `_shell_cut`. A text with none of these is left as it is.
MAY_HOLD_A_CUT = re.compile(r"""['"\\`{]|\$\(|\]=|\+=""")
# What ends a word for a reader that drops the quotes: for one that splits at braces and backticks too,
# for the walk of a command's head, and in quotes, where the braces of a variable stay.
CUTS_A_WORD = re.compile(r"[\s;&|()]")
CUTS_A_FRONT_WORD = re.compile(r"[\s;&|(){}`]")
CUTS_A_FLAT_WORD = re.compile(r"[\s;&|()<>]")
CUTS_IN_QUOTES = re.compile(r"\$\{\w+(?::?-[^{}\s;&|()]*)?\}|(?P<cut>[\s;&|(){}`])")
BRACED = re.compile(r"\$\{([^{}]*)\}")
# The name of an assignment, to an item or one that adds too, and what a plain name does not hold.
FRONT_ASSIGNMENT = re.compile(r"([A-Za-z_]\w*(?:\[[^\]\n]*\])?\+?)=")
NOT_IN_A_VARIABLE = re.compile(r"\W")
# In a text whose code is not known: the value of an assignment, the file of a redirect, and a quoted
# value after an option or the file of a lock, but no text an option hands to a shell; also a quoted
# assignment right behind env or sudo, whose name may hold a blank.
FRONT_WORD = re.compile(
    r"""(?:(?<![\w$])(?P<name>[A-Za-z_]\w*(?:\[[^\]\n]*\])?\+?)=|(?<=[<>])[&|]?[ \t]*"""
    r"""|(?:(?<=\benv[ \t])|(?<=\bsudo[ \t]))(?=['"][^'"=]*=)"""
    r"""|(?P<option>(?<!\S)(?:--?(?!split|-?(?:command|call|run[ \t]))[\w-]*[^\WcS]|flock)[ \t]+)(?=\$?['"]))"""
    r"""(?P<value>(?:\$'(?:\\.|[^'\\])*'|'[^']*'|"(?:\\.|[^"\\])*"|\\"(?:[^"\\]|\\[^"])*\\\""""
    r"""|\$\([^()]*\)|\$\{[^{}]*\}|`[^`]*`|\\.|[^\s'"\\;&|<>()`])+)""",
    re.DOTALL,
)
UNFOLLOWED_IN_A_WORD = re.compile(r"\$'(?:[^'\\]|\\.)*'|\\\n", re.DOTALL)
OPENS_A_QUOTE = re.compile(r"\$?['\"]")
ANY_ESCAPE = re.compile(r"\\(.)", re.DOTALL)
# A word, once no quote in the text holds a cut; the item an assignment names may hold blanks.
FLAT_WORD = re.compile(r"(?:(?<!\S)[A-Za-z_]\w*\[[^\]\n;&|]*\]\+?=)?[^\s;&|()]+")
MOST_CUTS = 6  # a text handed to a shell in a text handed to one, followed this deep
# The wrappers that run the words after them as a text that a shell reads again, and those that run the
# string given to an option: one with a `c` (`_holds_c`), or one of COMMAND_OPTIONS.
RUNS_WORDS_AS_TEXT = frozenset({EVAL, "trap", "watch", "ssh", PARALLEL, "sg", *ANYWHERE_WRAPPERS})
STRING_OPTION_RUNNERS = COMMAND_STRING_RUNNERS | {"npx", "bunx", "pnpx", "sg", "nix-shell"}
COMMAND_OPTIONS = frozenset({"--command", "--call", "--run"})
# For `_lost_start`. `env` as a word with others after it, however its quotes are written.
QUOTE_MARK_RUN = r"(?:\\\n|['\"\\])*"
ENV_WORD = re.compile(
    rf"(?<![\w.$-])e{QUOTE_MARK_RUN}n{QUOTE_MARK_RUN}v{QUOTE_MARK_RUN}(?=[ \t<>])"
)
# A `$(...)`, with parentheses in it four deep, and a part of a word wherever the reading starts: a quote
# that nothing closes ends a string that was opened before.
INNERMOST = r"\([^()]*+\)"
IN_INNERMOST = rf"\((?:[^()]++|{INNERMOST})*+\)"
WHOLE_SUBSTITUTION = rf"\$\((?:[^()]++|\((?:[^()]++|{IN_INNERMOST})*+\))*+\)"
GIVEN_PART = re.compile(
    r"\$'(?P<ansi>(?:\\.|[^'\\])*+)'|\$?'(?P<single>[^']*+)'"
    rf"|\$?\"(?P<double>(?:\\.|{WHOLE_SUBSTITUTION}|[^\"\\])*+)\""
    rf"|(?P<expansion>{WHOLE_SUBSTITUTION}|`[^`]*+`|\$\{{[^{{}}]*+\}})"
    r"|\\(?P<escaped>.)|(?P<plain>[^\s;&|()<>'\"`\\$]++|\$)|(?P<closes>['\"])",
    re.DOTALL,
)
BETWEEN_COMMANDS = re.compile(r"[\s;&|()<>`\\]+")
# What a text in quotes loses when the command that is given it hands it on: a quote written in a string
# of its own kind, an escape, and env's own blank in the string of its `-S`.
QUOTED_ONCE_MORE = re.compile(r"""'\\''|'"'"'|\\(?P<escaped>[$`"\\])|(?P<blank>\\_)""")
COMMAND_ENDS = re.compile(r"(?<!\|)(?P<pipe>\|&?)(?!\|)|[;&|()`\n]")
IGNORE_ENVIRONMENT = "--ignore-environment"
# env's options that take a value: those of the shared table and, of newer and other systems' versions,
# `-a`, `-P`, `-L` and `-U`.
ENV_VALUED: frozenset[str] = _WRAPPER_COMMANDS.WRAPPER_SYNTAX[ENV].valued | {
    *("-a", "--argv0", "-P", "-L", "-U")
}
LOST_PROGRAMS: Final = ("coven", "claude")
# The options of a runner whose value is the project's folder: it may have the name of a program.
PROJECT_OPTIONS = tuple([option] for option in sorted(FOLDER_OPTIONS | {"--project"}))
# Once the words after the `env`s of a text come to more characters than this, no further one is read,
# and a text that names coven or claude is refused.
MOST_READ_AGAIN = 100_000
# python's options up to a `-m`, whose module may be glued on, and those that take the next word.
PYTHON_MODULE = re.compile(r"-[A-Za-bd-ln-zA-VY-Z]*m(?P<module>.*)", re.DOTALL)
PYTHON_VALUED = re.compile(r"-[A-Za-z]*[WX]|--check-hash-based-pycs")
HERE_STRING = "<<<"
GROUP = re.compile(r"\((?!\s*\))")
GROUP_OR_TEST = re.compile(rf"{GROUP.pattern}|{TEST_OPEN.pattern}")
# A `${...}` that `_LiveCode` reads past and that may hold such a word: commands for the newer shells
# (`${ ls; }`), or a value with one in it. The flags of a `${(f)x}` are none.
FULL_BRACES = re.compile(r"\$\{(?:[\s|]|[^(}{][^}{]*[(<~])")
WORD_START_NAME = re.compile(rf"(?<![^\s;&|<>(]){HOME_NAME.pattern}")
SHOWN_WORD = 80  # characters of a refused word in the message
# A `for` loop over literal words (`_literal_loops`): the names its variable may have (lowercase,
# none the shell sets itself, as zsh does `reply` or `match`), the words the guard writes in for it
# (no expansion, glob, quote, blank or `~`, and no `..` component), the loops it counts to find
# where one ends, and the builtins that may set a variable besides `NAME=` (NAME_SETTERS, zsh's own,
# and those that change how a value expands).
LOOP_NAME = re.compile(r"[a-z][a-z0-9_]*")
# A name as a whole word of a text: no name character or `-` before it.
WHOLE_NAME = re.compile(r"(?<![\w-])\w+")
SHELL_SET_NAMES = frozenset({"reply", "match", "mbegin", "mend", "status", "pipestatus", "argv"})
LOOP_VALUE = re.compile(r"[\w./@+:,%=-]+")
LOOP_OPENERS = frozenset({LOOP, "while", "until", "select"})
LOOP_END = "done"
# A lone `[` (test's other name: never a glob, no `]` in its word), which the scanner gives up on
# unless it is written `\[`, as the shell reads it; `[[` stays unread.
LONE_BRACKET = re.compile(r"(?<![^\s;&|(])\[(?=\s)")
LOOP_SETTERS = NAME_SETTERS | {
    *("select", "trap", "alias", "vared", "zparseopts", "zstat", "sysread", "zformat"),
    *("zregexparse", "pcre_match", "strftime", "ztcp", "zsocket", "zselect", "integer", "float"),
    *("private", "emulate", "setopt", "enable", "zmodload", "autoload", "functions"),
}
# Variables that can name a zone, and what a session may have set them to instead of the hook's
# own value: the default of each (the plugin root is a folder under the plugins folder).
ZONE_VARIABLES = (
    *("HOME", "CLAUDE_CONFIG_DIR", "CLAUDE_PLUGIN_ROOT", "XDG_CONFIG_HOME"),
    "CODEX_HOME",
)
# Expansions in a written word whose value is a folder the guard cannot pin: the current folder
# where it does not know it, the last one, the directory stack (`~-`, `~1`), and a zone variable
# or CLAUDE_JOB_DIR read with an operator (`${HOME%/}`, `${CLAUDE_JOB_DIR:-x}`). A plain zone
# variable is expanded each way (`_expansions`).
FOLDER_EXPANSION = re.compile(
    r"\$\{?(?:PWD|OLDPWD)\b|^~[-+\d]|"
    rf"\$\{{[#!]?(?:{'|'.join((*ZONE_VARIABLES, JOB_VARIABLE))})[^}}\w]"
)
ZONE_VARIABLE = re.compile(
    rf"\$(?:\{{({'|'.join(ZONE_VARIABLES)})(?::?[-=?+]([^}}]*))?\}}|({'|'.join(ZONE_VARIABLES)})(?!\w))"
)
PLUGIN_ROOT_DEFAULT = ("cache", "plugin")
# Commands whose every operand, or whose last one (the destination), they change or replace.
CHANGES_OPERANDS = frozenset(
    {"rm", "rmdir", "unlink", "mv", "ln", "chmod", "chown", "chgrp", "truncate", "shred", "tee"}
)
CHANGES_DESTINATION = frozenset({"cp", "install", "rsync"})
CHANGES_FILES = CHANGES_OPERANDS | CHANGES_DESTINATION | {"find", "tar", "unzip"}
# IFS named other than in an expansion (`$IFS`, `${IFS}`), and zsh's ways to split words as sh does.
IFS_NAMED = re.compile(r"(?<![\w$\{])IFS\b")
WORD_SPLIT_OPTION = re.compile(r"shwordsplit")
SPLITTING_EMULATION = re.compile(r"\bemulate\b(?:\s+-\S+)*\s+(?:sh|ksh)\b")
NULL_DEVICE = "/dev/null"  # input from it is no text
STANDARD_INPUT = re.compile(r"-|/dev/stdin|/dev/fd/0|/proc/[^/]+/fd/0")
# A `file://` URL, its host left out: the path is what an MCP tool opens.
FILE_URL = re.compile(r"file://(?:localhost)?(/[^\s'\"]*)")
URL_SCHEME = re.compile(r"[A-Za-z][\w+.-]*://")
BLANK = re.compile(r"\s")
TARGET_DIRECTORY = re.compile(r"(?:-t|--target-directory=?)(.*)")
# A redirect in a text's words, its file glued on or in the next word (`2>/dev/null`, `> x`, `2>&1`,
# `<<<x`): no operand of the command it is on.
REDIRECT_WORD = re.compile(r"(?:\d+|&)?(?:<<<|<<-?|<>|<&|>&|>>|>\||<|>)(.*)")
OUTPUT_REDIRECT = re.compile(r"\d*>>?\|?(.*)")
FIND_ACTIONS = frozenset(
    {
        *("-delete", "-rm", "-exec", "-execdir", "-ok", "-okdir"),
        *("-fprint", "-fprint0", "-fprintf", "-fls"),
    }
)
# Fields whose value is a path in the built-in edit tools.
PATH_KEYS = frozenset({"file_path", "notebook_path", "path"})

# The coven subcommands a restricted session may not run, each as the words the user types: those
# that write the memory store or coven's config, and those that write the Codex home (CODEX_HOME).
# `memory` and `codex` take a second word: only the ones named here write.
STORE_WRITING_SUBCOMMANDS = frozenset(
    {"approve", "setup", "memory adopt", "memory init", "memory save", "memory sync"}
)
CODEX_HOME_SUBCOMMANDS = frozenset({"codex setup"})
REFUSED_SUBCOMMANDS = STORE_WRITING_SUBCOMMANDS | CODEX_HOME_SUBCOMMANDS
NESTED_COMMANDS = frozenset(name.split()[0] for name in REFUSED_SUBCOMMANDS if " " in name)
# The coven CLI as a word, once a path, `-m` and a `__main__` are dropped: a uvx or pipx spec
# (`coven@latest`, `coven==1.2`, `coven[x]`) names it too.
COVEN_PROGRAM = re.compile(r"coven(?:[\[@=<>~!].*)?")
MAIN_SUFFIXES = ("/__main__.py", ".__main__", "/")
MODULE_LETTER = "m"  # python -m, alone or inside a short option cluster (`-Imcoven`)
# `${NAME}`, which COMMAND_SPLIT would cut at its braces, read as a word holding `$`.
BRACED_PARAMETER = re.compile(r"\$\{[^{}]*\}")
BRACED_STAND_IN = "$_"
ANSI_C_QUOTE = "$'"  # `$'\x73etup'`: escapes build the word
BRACE_EXPANSION = re.compile(r"\{(?=[^\s}])")  # `{setup,}`, not a `{ ...; }` group
# Delimiters after which a simple command goes on: its first words came from a substitution or
# a brace word (`$(echo coven) setup`, `` `which coven` setup ``).
CONTINUED = frozenset(")`}")
BACKTICK = "`"
UNTOLD_SUBCOMMAND = (
    "with a subcommand it cannot tell"
    " (it may be approve, setup, codex setup or memory adopt|init|save|sync)"
)


class PayloadError(ValueError):
    """The hook payload does not have the shape of a tool call."""


class StoreError(Exception):
    """git cannot read the memory store's committed files (no commits, failing, too slow, odd
    output)."""


class GuardError(Exception):
    """guard.json is unusable: not JSON, the wrong shape, a bad regex or kind, or unreadable."""


class DeadlineError(Exception):
    """The check ran past DEADLINE."""


def _past_deadline(_signum: int, _frame: object) -> NoReturn:
    raise DeadlineError


class Target(TypedDict):
    system: str
    kind: str
    match: list[str]
    tools: list[str]


class Enforced(NamedTuple):
    targets: list[Target] | None  # None: no guard.json committed at HEAD
    invalid_head: str | None = None  # why HEAD's guard.json is invalid, when an older one is used


@dataclass(frozen=True)
class Approval:
    id: str
    system: str
    commands: list[str]
    tools: list[str]
    expires: datetime


class GuardConfig(NamedTuple):
    store: Path
    latch: bool  # `"guard": "required"`: the store held a guard.json once, so it must keep one


class Bash(NamedTuple):
    command: str
    # The command with its data blanked (shell_words.code_text): what the target patterns read.
    code: str


@dataclass(frozen=True)
class Call:
    tool: str
    bash: Bash | None  # None for every tool but Bash
    tool_input: Mapping[str, object]
    cwd: str  # the session's working directory, or this process's when the payload has none
    transcript: str | None = None  # the payload's transcript_path, when it is a string
    cut: bool = False  # judged with its words cut as the shell cuts them (`_shell_cut`)


@dataclass(frozen=True)
class Hit:
    """One way a call reaches a target, and the live approval that grants it (None: it needs one)."""

    system: str
    kind: str  # the target's kind: production or gated
    via: Literal["command", "tool"]
    trigger: str  # the first pattern that matched, or the tool's name
    approval: Approval | None


type Verdict = Literal["allowed", "refused for a PM", "refused for every session"]


@dataclass(frozen=True)
class Explanation:
    """What the guard decides for one call, and why."""

    call: Call
    hits: list[Hit]
    restricted: str | None  # the refusal a restricted session meets, whatever this session is
    note: str  # said after a target refusal: an older guard.json is enforced
    message: str | None  # why this session's call is refused; None: allowed
    verdict: Verdict
    unreadable: str | None = None  # why the store or config could not be read
    system: str | None = None  # what the refusal of this session is about: see Refused


# --- config ---


def config_file() -> Path:
    """`~/.config/coven/config.json`: where `coven.paths.config_dir()` and memory-context look."""
    return Path(config_path())


def read_config() -> GuardConfig:
    """The store and latch of coven's config (guard_config.read_settings, which the gate reads
    too). With no config file that is the default store and no latch, so deleting the file cannot
    switch off a store that holds a guard.json. ConfigError when the file cannot be read or holds
    something else than expected."""
    store, latch = read_settings()
    return GuardConfig(Path(store), latch)


def off_reason(config: GuardConfig) -> str | None:
    """Why the guard is off for this config, or None when it is on. One stat or two, no git."""
    return off_reason_for(str(config.store), config.latch)


# --- guard.json ---


def _string_list(value: object) -> TypeGuard[list[str]]:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _target(item: object, where: str) -> Target:
    if not isinstance(item, dict):
        raise GuardError(f"{where} is not an object")
    unknown = sorted(set(item) - TARGET_KEYS)
    if unknown:
        raise GuardError(f"{where} has unknown key(s) {', '.join(unknown)}")
    system, kind = item.get("system"), item.get("kind")
    if not isinstance(system, str) or not system:
        raise GuardError(f"{where} needs a non-empty 'system'")
    if not isinstance(kind, str) or kind not in KINDS:
        raise GuardError(f"{where} 'kind' must be one of {', '.join(KINDS)}")
    match, tools = item.get("match", []), item.get("tools", [])
    if not _string_list(match) or not _string_list(tools):
        raise GuardError(f"{where} 'match' and 'tools' must be lists of strings")
    for pattern in match:
        try:
            re.compile(pattern)
        except re.error as exc:
            raise GuardError(f"{where} has a bad regex {pattern!r}: {exc}") from None
    return Target(system=system, kind=kind, match=list(match), tools=list(tools))


def _parse_targets(text: str, path: Path) -> list[Target]:
    try:
        raw = hook_support.loads(text)
    except ValueError as exc:
        raise GuardError(f"{path}: not valid JSON: {exc}") from None
    if not isinstance(raw, dict) or set(raw) != {"targets"} or not isinstance(raw["targets"], list):
        raise GuardError(f'{path}: must be an object {{"targets": [...]}}')
    return [_target(item, f"{path}: target {index}") for index, item in enumerate(raw["targets"])]


def check_file(path: Path) -> str:
    """`ok: N targets` for a guard.json file that follows the rules the committed one follows;
    GuardError otherwise."""
    if path.is_symlink():
        raise GuardError(f"{path}: cannot read: not a regular file")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise GuardError(f"{path}: cannot read: {exc}") from None
    return f"ok: {len(_parse_targets(text, path))} targets"


# --- the store, read through git at HEAD ---


def _git(store: Path, *args: str, stdin: bytes | None = None) -> bytes:
    """git's stdout, run on the store's own repository (never one found above it or named by the
    environment), with every GIT_* variable of the caller dropped and replace refs ignored.
    StoreError when git is missing, fails or times out."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env[NO_REPLACE[0]] = NO_REPLACE[1]
    try:
        proc: subprocess.CompletedProcess[bytes] = hook_support.run_reaped_bytes(
            ["git", f"--git-dir={store / '.git'}", *args],
            input=stdin,
            timeout=GIT_TIMEOUT,
            env=env,
        )
    except subprocess.TimeoutExpired:
        raise StoreError(f"git timed out after {GIT_TIMEOUT:g} s") from None
    except OSError as exc:
        raise StoreError(f"cannot run git: {exc}") from None
    if proc.returncode != 0:
        lines = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise StoreError(lines[-1] if lines else f"git exited with {proc.returncode}")
    return proc.stdout


def _head(store: Path) -> str:
    """The commit HEAD points to; StoreError in a store without a folder or without commits."""
    if not store.is_dir():
        raise StoreError(f"the folder {store} does not exist")
    out = _git(store, "cat-file", "--batch-check", stdin=b"HEAD\n")
    header = out.decode("utf-8", errors="replace").strip()
    if header == "HEAD" + BATCH_MISSING:
        raise StoreError("the store has no commits")
    match = BATCH_HEADER.fullmatch(header)
    if match is None or match[2] != "commit":
        raise StoreError(f"unexpected git cat-file output {header[:80]!r}")
    return match[1]


def _objects(store: Path, names: Sequence[str]) -> list[bytes]:
    """The content of each git object name; StoreError when one does not exist."""
    out = _git(store, "cat-file", "--batch", stdin="".join(f"{name}\n" for name in names).encode())
    contents: list[bytes] = []
    start = 0
    for _name in names:
        end = out.find(b"\n", start)
        header = out[start:end].decode("utf-8", errors="replace")
        match = BATCH_HEADER.fullmatch(header)
        if match is None:
            raise StoreError(f"unexpected git cat-file output {header[:80]!r}")
        size = int(match[3])
        contents.append(out[end + 1 : end + 1 + size])
        start = end + 1 + size + 1  # the content ends with a newline
    return contents


def _guard_text_at(store: Path, commit: str) -> str | None:
    """guard.json as committed in `commit`; None when that commit has none."""
    listing = _git(store, "ls-tree", "-z", commit, "--", GUARD_FILE.as_posix())
    if not listing:
        return None
    path = store / GUARD_FILE
    match = GUARD_ENTRY.fullmatch(listing.rstrip(b"\0"))
    if match is None:
        raise GuardError(f"{path}: cannot read: not a regular file in HEAD")
    (content,) = _objects(store, [match[1].decode()])
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise GuardError(f"{path}: cannot read: {exc}") from None


def _targets_at(store: Path, commit: str) -> list[Target] | None:
    """The targets committed in `commit`; None without guard.json, GuardError if it is unusable."""
    text = _guard_text_at(store, commit)
    return None if text is None else _parse_targets(text, store / GUARD_FILE)


def _last_valid_targets(store: Path, head: str) -> list[Target] | None:
    """The newest valid guard.json among the last GUARD_HISTORY commits that changed it."""
    log = _git(
        store,
        "log",
        f"--max-count={GUARD_HISTORY}",
        "--format=%H",
        head,
        "--",
        GUARD_FILE.as_posix(),
    )
    for commit in log.decode().split():
        try:
            targets = _targets_at(store, commit)
        except GuardError:
            continue
        if targets is not None:
            return targets
    return None


def load_targets(store: Path) -> Enforced:
    """The targets enforced at the store's HEAD: HEAD's own, or the last valid version's (with
    the reason HEAD's is invalid). `targets` is None without a committed guard.json. StoreError
    when git cannot read the store; GuardError when HEAD's guard.json is invalid and no earlier
    version is valid."""
    head = _head(store)
    try:
        return Enforced(_targets_at(store, head))
    except GuardError as exc:
        fallback = _last_valid_targets(store, head)
        if fallback is None:
            raise
        return Enforced(fallback, str(exc))


def _expiry(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        expires = datetime.fromisoformat(value)
    except ValueError:
        return None
    return expires if expires.utcoffset() is not None else None


def _approval(raw: object) -> Approval | None:
    """The approval record, or None when it does not follow the schema exactly."""
    if not isinstance(raw, dict) or set(raw) != APPROVAL_KEYS:
        return None
    ident, system, commands, tools = raw["id"], raw["system"], raw["commands"], raw["tools"]
    expires = _expiry(raw["expires"])
    if not isinstance(ident, str) or not isinstance(system, str) or expires is None:
        return None
    if _string_list(commands) and _string_list(tools):
        return Approval(ident, system, commands, tools, expires)
    return None


def _approval_records(store: Path) -> Iterator[Approval]:
    listing = _git(store, "ls-tree", "-z", "HEAD", "--", f"{APPROVALS_DIR}/")
    entries = (APPROVAL_ENTRY.fullmatch(entry) for entry in listing.split(b"\0"))
    oids = [match[1].decode() for match in entries if match]
    if not oids:
        return
    for content in _objects(store, oids):
        try:
            approval = _approval(hook_support.loads(content.decode("utf-8")))
        except ValueError:
            continue  # an unreadable approval approves nothing
        if approval is not None:
            yield approval


def approvals(store: Path) -> list[Approval]:
    """The approvals committed at HEAD as regular files approvals/*.json that follow the schema,
    live or not; StoreError when git cannot read them."""
    return list(_approval_records(store))


def is_live(approval: Approval, now: datetime) -> bool:
    """Whether an approval is in force: not expired, and ending at most MAX_APPROVAL from now."""
    return now < approval.expires <= now + MAX_APPROVAL


# --- the payload ---


def _call(payload: Mapping[str, object]) -> Call:
    tool, tool_input = payload.get("tool_name"), payload.get("tool_input")
    if not isinstance(tool, str) or not tool:
        raise PayloadError("no tool_name")
    if not isinstance(tool_input, dict):
        raise PayloadError("tool_input is not an object")
    cwd = payload.get("cwd")
    where = cwd if isinstance(cwd, str) and cwd else os.getcwd()
    found = payload.get("transcript_path")
    transcript = found if isinstance(found, str) else None
    if tool != "Bash":
        return Call(tool, None, tool_input, where, transcript)
    command = tool_input.get("command")
    if not isinstance(command, str):
        raise PayloadError("a Bash call without a command")
    return Call(tool, _bash_text(command), tool_input, where, transcript)


def _bash_text(command: str) -> Bash:
    """A Bash command and its code text. The PM's read-only self-check is blanked as a lone
    command, and so is a memory search with the words it looks up."""
    code: str = _shell_words().code_text(
        command, lone=("printenv", ROLE_VAR), lone_data=MEMORY_SEARCH
    )
    return Bash(command, code)


def _reaches_out(call: Call) -> bool:
    """Bash and MCP tools: the calls that can reach a system the guard cannot see without the store."""
    return call.bash is not None or call.tool.startswith(MCP_PREFIX)


# --- the rules for restricted sessions ---


class Refused(NamedTuple):
    """A refusal and what it is about: the target system, or the short stable name of the rule
    (`role-change`, `store-write`, `unreadable-store`...). The hook log records the name. `cause` is
    one of hook_support's for a refusal that is not plainly about the action."""

    message: str
    system: str
    cause: str | None = None

    def told(self, role: str | None) -> str:
        """The whole refusal, as a session with this COVEN_SESSION_ROLE reads it."""
        return _with_kind(self.message, role, self.cause)


def _with_kind(message: str, role: str | None, cause: str | None = None) -> str:
    """The refusal with its last sentence: whether it is about the action or about the form."""
    told: str = hook_support.with_kind(message, cause, has_gm=role is not None)
    return told


type Rule = Callable[[Call, Path, str, datetime], Refused | None]


def _shell_words() -> ModuleType:
    """The shell_words scanner next to this file, loaded on first use inside the guard's catch-all,
    so a missing or broken module blocks."""
    module: ModuleType = hook_support.sibling("shell_words")
    return module


@functools.cache
def _path_walk() -> ModuleType:
    """path_walk, loaded as `_shell_words` loads its sibling, once: it keeps what it has walked."""
    module: ModuleType = hook_support.sibling("path_walk")
    return module


def _without_data(command: str) -> str:
    """shell_words.without_data: the command without its narrow data parts."""
    result: str = _shell_words().without_data(command)
    return result


def _without_patterns(command: str) -> str:
    """shell_words.without_patterns: the command with only its grep-like pattern words blanked."""
    result: str = _shell_words().without_patterns(command)
    return result


def _strings(value: object) -> Iterator[str]:
    """Every string value in an MCP tool input, at any depth and under any key: an MCP tool may
    name its path field anything (`destination`), and a path may hold spaces."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _resolve(text: str, cwd: str) -> str | None:
    """`text` as a real path (~ and $VARS expanded, relative to cwd); None if it cannot be one."""
    if "\0" in text:
        return None
    return os.path.realpath(os.path.join(cwd, os.path.expandvars(os.path.expanduser(text))))


def _by_name(text: str, cwd: str) -> str | None:
    """`text` as `_resolve` reads it, but for the links: a `..` drops the name before it, as in a
    shell's `cd`."""
    if "\0" in text:
        return None
    return os.path.normpath(os.path.join(cwd, os.path.expandvars(os.path.expanduser(text))))


# How a path is read from a folder: `_resolve` or `_by_name`.
type _Lead = Callable[[str, str], str | None]


def _inside(path: str | None, root: str) -> bool:
    return path is not None and (path == root or path.startswith(root.rstrip(os.sep) + os.sep))


def _unquoted(text: str) -> str:
    """text with quotes and backslashes dropped, as the shell drops them (`cl''aude` is claude):
    first every backslash-newline (a line continuation), then a `$` right before a quote (`$'x'`,
    `$"x"`), then the quotes and backslashes themselves."""
    joined = text.replace(LINE_CONTINUATION, "").replace("$'", "'").replace('$"', '"')
    return joined.replace("'", "").replace('"', "").replace("\\", "")


def _basename(word: str) -> str:
    return word.rsplit("/", 1)[-1]


@dataclass(frozen=True)
class _Due:
    """What the next word in a simple command's head may be, other than its command."""

    value: bool = False  # the word before is an option: this one may be its value
    positional: bool = False  # a wrapper's positional argument is due (timeout's duration)
    target: bool = False  # the word before is a bare redirect operator: this one is its target
    launched: bool = False  # a launcher came before: its subcommand word (`run`) may follow
    assigned: bool = False  # env or sudo came before: any word with a `=` may be an assignment


def _launches(name: str) -> bool:
    """Whether a command named `name` runs a program named later in its arguments."""
    return name in LAUNCHERS or bool(PYTHON.fullmatch(name))


def _due_after(due: _Due, word: str) -> _Due | None:
    """What may follow `word` in a simple command's head; None when `word` is a command other
    than a wrapper, whose arguments are data."""
    name = _basename(word)
    if due.target:
        return replace(due, target=False)
    if due.launched and word in LAUNCHER_COMMANDS:  # `uv run`, `mise exec`, `nix develop`
        return due
    if name in WRAPPERS:
        return _Due(positional=name in POSITIONAL_WRAPPERS, assigned=name in TAKES_ASSIGNMENTS)
    if _launches(name):
        return _Due(positional=name in DIRECTORY_LAUNCHERS, launched=True)
    if REDIRECT.match(word):  # `>out`, `2>&1`, or a bare `>` before its target
        return replace(due, target=bool(REDIRECT_OPERATOR.fullmatch(word)))
    if word.startswith("-"):
        return replace(due, value=True)
    if due.value:
        return replace(due, value=False)
    if due.positional:
        return replace(due, positional=False)
    return due if _may_assign(due, word) or word[:1].isdigit() else None


def _may_assign(due: _Due, word: str) -> bool:
    """Whether `word` may be an assignment: as the shell names one, quoted too, since env takes
    `"A=1"`, or behind env and sudo with any name (`a.b=1`)."""
    return bool(ASSIGNMENT.match(_unquoted(word))) or (due.assigned and "=" in word)


class _Head(NamedTuple):
    indices: list[int]
    # The words ran out with only wrappers, options and values: the command comes from elsewhere
    # (`xargs env` runs its input).
    open: bool


def _run_word(words: Sequence[str], index: int, unfound: set[str]) -> int | None:
    """The index of the run word (`run`, `exec`, `--`, `-c`) of a launcher at `index`, or None.
    A launcher with no run word ahead joins `unfound`, so no later one of its kind searches
    again and the walk stays linear."""
    name = _basename(words[index])
    if name not in LAUNCHER_RUN_WORDS or name in unfound:
        return None
    found = next(
        (i for i in range(index + 1, len(words)) if words[i] in LAUNCHER_RUN_WORDS[name]), None
    )
    if found is None:
        unfound.add(name)
    return found


def _command_head(words: Sequence[str], *, any_name: bool = True) -> _Head:
    """The indices of a simple command's head: its wrappers with their options, values,
    assignments and redirects, up to and including its first command other than a wrapper. Without
    `any_name`, an assignment that only env or sudo takes for one is that command (`env ./a=b`).

    Linear on purpose: a backtracking regex could outlast the hook timeout, and a hook that does
    not exit 2 lets the call through."""
    head: list[int] = []
    due = _Due()
    skip_to = -1  # the run word of a launcher before: the walk goes on after it
    unfound: set[str] = set()  # launchers with no run word ahead
    for index, word in enumerate(words):
        if index <= skip_to:
            head.append(index)  # between a launcher and its run word: its options and values
            continue
        if index and _basename(words[index - 1]) == "command" and word in LOOKUP_OPTIONS:
            return _Head(head, open=False)  # `command -v claude` only looks claude up
        head.append(index)
        if _basename(word) in ANYWHERE_WRAPPERS:
            return _Head([*head, *range(index + 1, len(words))], open=False)
        run_word = _run_word(words, index, unfound)
        if run_word is not None:
            skip_to = run_word
            due = _Due(positional=_basename(word) in DIRECTORY_LAUNCHERS, launched=True)
            continue
        after = _due_after(due, word)
        if after is None:
            return _Head(head, open=False)
        due = after if any_name else replace(after, assigned=False)
    return _Head(head, open=True)


def _command_candidates(words: Sequence[str]) -> list[int]:
    """The indices, in order, of the words in a simple command's head that the shell may run as
    its command: every head word but a wrapper's own name. That is each word after an option
    (which may be the option's value), the word where the walk stops, and, stricter than those
    two, a wrapper's positional argument, an assignment, a redirect and its target, and every word
    after `tmux`. `ssh` is a wrapper of the shared table (it runs the command it is given) and
    also a remote CLI whose host is judged, so its own name stays a candidate."""
    head = _command_head(words).indices
    return [
        index
        for index in head
        if _basename(words[index]) not in WRAPPERS or _basename(words[index]) in REMOTE_CLIS
    ]


def _split_env_strings(words: Sequence[str]) -> list[str]:
    """`words` with a `-S` or `--split-string=` glued to a word after env dropped, so the command
    string it starts reads as words (`env -S'claude -p'`, quotes dropped, gives `claude -p`)."""
    split: list[str] = []
    after_env = False
    for word in words:
        rest = _after_split_option(word) if after_env else None
        split.append(rest or word)
        after_env = after_env or _basename(word) == ENV
    return split


def _runs_command(segment: str, program: str) -> bool:
    """Whether one simple command runs `program`, maybe through wrappers such as `sudo -u me`.
    Quotes and backslashes are dropped as the shell drops them."""
    words = _split_env_strings(_unquoted(segment).split())
    return any(_basename(words[index]) == program for index in _command_candidates(words))


def _without_tests_folder(segment: str) -> str:
    """One simple command with each folder of tests for codex that pytest is given as an operand
    (`PYTEST_CALL`) under another name; unchanged when pytest is not its program."""
    call = PYTEST_CALL.match(segment)
    if call is None:
        return segment
    return CODEX_TESTS.sub("tests", call[0]) + segment[call.end() :]


def _backtick_segment(before: str, fed: bool, run: str, inside: bool) -> tuple[str, bool]:
    """The simple command a backtick cuts off, with the backtick kept at its end, so that what the
    cut hides is read as `$(` leaves it (`eval `cat``, `| `echo sh``): the text before the
    backtick, fed as it was; or, with no text before it, the backtick alone as the command, fed
    when a pipe (or a compound a pipe fed) comes right before it."""
    if before.strip():
        return f"{before} `", fed
    piped = run[:1] == "|" and run[:2] != "||"
    return "`", piped or inside


def _fed_segments(text: str) -> Iterator[tuple[str, bool]]:
    """Each simple command in `text`, and whether the one before feeds its stdin: a pipe (`|`,
    `|&`, also into a subshell, `| (sh)`), not `||`, or an output process substitution
    (`> >(sh)`). A pipe into a compound (`| (a; sh)`, `| if x; then sh; fi`) feeds every command
    after its first to the end of the text: the close is not looked for, so a command after the
    compound counts as fed too (the stricter side). A newline or a comment after a pipe leaves
    the pipe open (`| # c`, newline, `sh`). An empty `{}` (xargs' and find's placeholder)
    stays a word: it groups nothing."""
    parts = COMMAND_PARTS.split(text.replace(PLACEHOLDER, PLACEHOLDER_WORD))
    run, before = "", ""
    fed = False
    inside = False  # a pipe fed a compound
    bare = False  # the segment before had only `!` or `time`: a `(` or `{` next opens a compound
    for index, part in enumerate(parts):
        if index % 2:
            if part == "`":
                yield _backtick_segment(parts[index - 1], fed, run, inside)
            run += part  # the delimiters between two simple commands
        elif part.strip():
            piped = run[:1] == "|" and run[:2] != "||"
            opens, next_bare = (
                _shell_words().compound_start(_unquoted(part).split(), braces=False)
                if piped
                else (False, False)
            )
            if piped:
                opens = opens or "(" in run or "{" in run
            else:
                opens = bare and set(run) <= {"(", "{"}
            inside = inside or opens
            fed = piped or inside or (run.endswith("(") and before.rstrip().endswith(">"))
            yield part, fed
            run, before, bare = "", part, next_bare
            if piped and part.lstrip().startswith("#"):
                run = "|"  # a comment after a pipe: the shell reads on, the next line is fed


def _is_fed(words: Sequence[str], fed: bool) -> bool:
    """Whether a command with `words` has stdin given to it: by a pipe (`fed`) or a redirect."""
    return fed or any(STDIN_REDIRECT.match(word) for word in words)


def _feeds_shell(words: Sequence[str], shell: int, fed: bool) -> bool:
    """Whether the shell at `shell` in `words`, maybe fed by a pipe, runs what stdin holds."""
    tail = words[shell:]
    return _is_fed(tail[1:], fed) and _RUNS_STDIN_AS_COMMANDS(tail)


def _feeds_a_stdin_reader(words: Sequence[str], head: _Head, fed: bool) -> bool:
    """Whether a program in the head of a simple command runs what stdin holds as shell text, and
    stdin is given to the command. A wrapper's options are read to the command it runs
    (`sudo -s ls` runs `ls`), and the walk goes on to a reader that command is (`sudo su`).
    Only the first su, runuser, script or make is read: it holds the words of any later one, and
    reading each would be quadratic."""
    if not _is_fed(words, fed):
        return False
    seen: set[str] = set()
    for index in head.indices:
        name = _basename(words[index])
        if name not in STDIN_READERS or (name in seen and name in FIRST_ONLY_READERS):
            continue
        seen.add(name)
        if _RUNS_STDIN_AS_COMMANDS(_Tail(words, index)):
            return True
    return False


def _sources_stdin(rest: Sequence[str]) -> bool:
    """Whether `source` or `.` given the words `rest` reads stdin or a process substitution."""
    return bool(rest) and (rest[0].startswith(STDIN_FILES) or bool(STDIN_REDIRECT.match(rest[0])))


def _runs_its_input(names: Sequence[str], head: _Head) -> bool:
    """Whether xargs or parallel runs its input as a command: only wrappers, options and values
    follow it (`xargs env`, `xargs -I{} sh -c {}`), or it is a bare `parallel`."""
    runner = next((index for index, name in enumerate(names) if name in INPUT_RUNNERS), None)
    if runner is None or not head.open:
        return False
    return names[runner] == PARALLEL or any(
        name in WRAPPERS and name not in REMOTE_CLIS for name in names[runner + 1 :]
    )  # `xargs ssh` is a remote CLI with its host from the input, not a wrapper run


def _runs_stdin(segment: str, fed: bool) -> bool:
    """Whether one simple command runs a program it reads from stdin or its input: a shell fed
    by a pipe or a stdin redirect, `source` of stdin, or xargs and parallel running their input.
    Only the first shell or `source` in the head counts: it is the one given the words after.
    Read twice: by whitespace with the quotes dropped, and by the words the scanner makes of it
    (`sh -c 'exec  sh'` has the one string `exec  sh`), for a command string the shared test
    reads whole."""
    return _words_run_stdin(_unquoted(segment).split(), fed) or any(
        _words_run_stdin(words, fed) for words in _scanned_words(segment)
    )


def _scanned_words(segment: str) -> Iterator[list[str]]:
    """The words of each simple command the scanner reads in `segment`, quotes dropped (a word
    that may expand as written). A segment it cannot follow comes as its whitespace words as
    written. That is what a `;`, `&` or `(` inside a string leaves: `sh -c 'true; sh'` is cut into
    `sh -c 'true` and `sh'`, and the shared test then reads `'true` as a string that cannot be
    followed, which counts as running stdin."""
    commands = _shell_words().simple_commands(segment)
    if commands is None:
        yield segment.split()
        return
    for command in commands:
        values = _WRAPPER_COMMANDS.scanned_values(command)
        yield [
            word.raw if value is None else value
            for word, value in zip(command.words, values, strict=True)
        ]


def _is_unnamed(word: str) -> bool:
    """Whether `word`, the last of a command's head, is a command name that holds an expansion
    (not an assignment or a redirect: `A=$x` names no command)."""
    return (
        _holds_expansion(word)
        and not ASSIGNMENT.match(_unquoted(word))
        and not REDIRECT.match(word)
    )


def _holds_expansion(word: str) -> bool:
    """Whether `word` holds `$` or a backtick: a name or a text the guard cannot read as written."""
    return "$" in word or "`" in word


def _env_split_words(words: Sequence[str]) -> list[str] | None:
    """`words` with each env split string after an `env` read as the words it holds (`env
    -iS'sh -s'` gives `env -i sh -s`, as opencode reads it), a string a string holds too; None when
    no word splits one. One pass: a split word is replaced once, by words that are read in turn."""
    pending = list(reversed(words))
    split_words: list[str] = []
    after_env, found = False, False
    while pending:
        word = pending.pop()
        split = _SPLIT_ENV_STRING([word, *pending[-1:]], 0) if after_env else None
        if split is None:
            split_words.append(word)
            after_env = after_env or _basename(word) == ENV
            continue
        replacement, taken = split
        del pending[len(pending) - (taken - 1) :]
        pending.extend(reversed(replacement))
        found = True
    return split_words if found else None


def _words_run_stdin(words: Sequence[str], fed: bool) -> bool:
    """`_runs_stdin` for the words of one simple command, read as written and, when an `env`
    holds a split string, with the string split."""
    if _head_runs_stdin(words, fed):
        return True
    split = _env_split_words(words)
    return split is not None and _head_runs_stdin(split, fed)


def _hides_text(words: Sequence[str], head: _Head, names: Sequence[str]) -> bool:
    """Whether the head holds an `eval` with an expansion in the words after it (`eval "$(cat)"`):
    it runs text the guard cannot see. Only the first `eval` is read: it holds the words of any
    later one."""
    first = next(
        (index for index, name in zip(head.indices, names, strict=True) if name == EVAL), None
    )
    return first is not None and any(_holds_expansion(word) for word in words[first + 1 :])


def _head_runs_stdin(words: Sequence[str], fed: bool) -> bool:
    """`_words_run_stdin` for the words as they are. The last word of the head is judged, so both
    words that may be the program are asked about: `env ./a=$x cat`. Mostly they are the same one."""
    head, as_named = (_command_head(words, any_name=any_name) for any_name in (True, False))
    return _reads_stdin_at(words, head, fed) or (
        as_named != head and _reads_stdin_at(words, as_named, fed)
    )


def _reads_stdin_at(words: Sequence[str], head: _Head, fed: bool) -> bool:
    """`_head_runs_stdin` for one head of the words."""
    names = [_basename(words[index]) for index in head.indices]
    if names and not names[-1] and _is_fed(words, fed):
        return True  # an empty word (`nice ''`) is no program it can follow, as an expansion is not
    if names and _is_fed(words, fed) and _is_unnamed(words[head.indices[-1]]):
        return True  # `| $x`, `| $(echo sh)`: a receiver it cannot name reads its input
    if _hides_text(words, head, names):
        return True
    shell = next((i for i, name in zip(head.indices, names, strict=True) if name in SHELLS), None)
    if shell is not None and _feeds_shell(words, shell, fed):
        return True
    if _feeds_a_stdin_reader(words, head, fed):
        return True
    if names and names[-1] in SOURCES and _sources_stdin(words[head.indices[-1] + 1 :]):
        return True
    return _runs_its_input(names, head)


def _names_program(text: str, program: str) -> bool:
    """Whether `program` is a whole word in `text`, quotes dropped or not."""
    word = PROGRAM_WORDS[program]
    return any(
        word.search(view) or (program == "codex" and _has_codex_address(view))
        for view in (text, _unquoted(text))
    )


def _has_codex_address(text: str) -> bool:
    """Whether an address in `text` holds a folder named codex."""
    return any(CODEX_IN_ADDRESS.search(address) for address in ADDRESS.findall(text))


def _looks_up(segment: str, program: str) -> bool:
    """Whether one simple command looks `program` up (`which claude`, `command -v codex`)."""
    names = [_basename(word) for word in _unquoted(segment).split()]
    lookup = next((index for index, name in enumerate(names) if name in LOOKUPS), None)
    return lookup is not None and program in names[lookup + 1 :]


def _is_plain_line(command: str) -> bool:
    """Whether `command`, as written and with its quotes dropped and its lines joined, holds nothing
    that may run the words of another command on it (`NOT_PLAIN`)."""
    joined = _unquoted(command.replace(LINE_CONTINUATION, ""))
    return not (NOT_PLAIN.search(command) or NOT_PLAIN.search(joined))


def _view_starts(text: str, program: str, said: str, *, plain: bool) -> bool:
    """Whether a simple command in `text` runs `program`, but for a folder of tests on a `plain`
    line (`_without_tests_folder`); or a lookup of it sits next to a substitution, which can put its
    path in command position (`$(which claude) -p`, or through a variable), while a bare lookup
    passes; or `program` is a word of `said`, the text with its words as written, where a shell runs
    what stdin holds (`echo 'codex exec hi' | sh`)."""
    segments = COMMAND_SPLIT.split(text)
    commands = [_without_tests_folder(segment) for segment in segments] if plain else segments
    if any(_runs_command(command, program) for command in commands):
        return True
    substitutes = any(opener in text for opener in SUBSTITUTIONS)
    if substitutes and any(_looks_up(segment, program) for segment in segments):
        return True
    return _names_program(said, program) and any(
        _runs_stdin(segment, fed) for segment, fed in _fed_segments(text)
    )


def _redirects_apart(text: str) -> str:
    """`text` with a blank before each redirect, and without the `&` and `|` of its operator, so
    that it cuts no command and is a word of its own, as for the shell (`claude<f`, `>|f claude`).
    Quotes are not read: `sh -c 'claude<f'` runs what is in them."""
    return REDIRECT_PARTS.sub(r" \1\2", text)


def _command_views(command: str) -> tuple[str, ...]:
    """The texts to look for a command in: `command` with its line continuations kept and joined,
    both again with their redirects apart, and so with a plain word for the file of each redirect
    (`<'my file' claude`: read without its quotes, a file with a blank is two words). Joined,
    `cla\\` newline `ude` is claude; kept, a newline after an escaped backslash (`echo a\\\\`
    newline `claude`) or after one in a comment still ends a command."""
    views = (command, command.replace(LINE_CONTINUATION, ""))
    plain = (REDIRECT_FILE.sub(r"\1_", view) for view in views)
    return tuple(dict.fromkeys((*views, *map(_redirects_apart, (*views, *plain)))))


def _starts(command: str, program: str, said: str | None = None) -> bool:
    """Whether `command` starts `program` in any of its views (`_command_views`). `said` is the
    command as written when `command` is its `_shell_cut`."""
    plain = _is_plain_line(said or command)
    return any(
        _view_starts(view, program, said or view, plain=plain) for view in _command_views(command)
    )


def programs(command: str) -> Iterator[tuple[str, ...]]:
    """The words of a Bash command that it may run as a program, each with the word after it, read
    as `_starts` reads them, as written and with its words cut as the shell cuts them, with the
    redirects and without. Every word counts where a shell runs what stdin holds. For
    codex_tool_gate.py."""
    code = _bash_text(command).code
    cut = _braces_joined(_judged_cut(code, command))
    for view in dict.fromkeys((*_command_views(code), *_command_views(cut))):
        for segment in COMMAND_SPLIT.split(view):
            split = _unquoted(segment).split()
            for words in map(_split_env_strings, (split, _without_redirects(split))):
                yield from (tuple(words[at : at + 2]) for at in _command_candidates(words))
        if any(_runs_stdin(segment, fed) for segment, fed in _fed_segments(view)):
            words = SHELL_SPLIT.split(_unquoted(code))
            yield from (tuple(words[index : index + 2]) for index in range(len(words)))


def _is_version_query(command: str) -> bool:
    """Whether the whole command is one of VERSION_QUERIES, on one line."""
    words = tuple(command.split())
    one_line = tuple(LINE_BLANKS.split(command.strip(" \t\n")))
    return words in VERSION_QUERIES and one_line == words


class _Written(Protocol):
    """A word or part of one: the text as written, and its value (None when it may expand)."""

    @property
    def raw(self) -> str: ...

    @property
    def value(self) -> str | None: ...


class _ShellWord(_Written, Protocol):
    """A shell_words.Word, at text[start:end], with the text of each plain `$(...)` it holds."""

    @property
    def substitutions(self) -> tuple[str, ...]: ...

    @property
    def start(self) -> int: ...

    @property
    def end(self) -> int: ...


class _Heredoc(Protocol):
    """A shell_words heredoc: where its body is in the text."""

    @property
    def body(self) -> tuple[int, int]: ...


class _SimpleCommand(Protocol):
    """A shell_words.Command: its words, its heredocs, the files it writes and its other
    redirection targets, whether it writes a file at all, and whether a pipe joins it to another
    command."""

    @property
    def words(self) -> list[_ShellWord]: ...

    @property
    def heredocs(self) -> list[_Heredoc]: ...

    @property
    def write_paths(self) -> list[str | None]: ...

    @property
    def redirect_inputs(self) -> list[str | None]: ...

    @property
    def input_files(self) -> list[str | None]: ...

    @property
    def argument_writes(self) -> list[str | None]: ...

    @property
    def writes(self) -> bool: ...

    @property
    def in_pipeline(self) -> bool: ...

    @property
    def after_pipe(self) -> bool: ...

    @property
    def start(self) -> int: ...

    @property
    def end(self) -> int: ...


class _Bodies(Protocol):
    """A shell_words.HeredocBodies: the line with its bodies blanked, the bodies, their readers."""

    @property
    def rest(self) -> str: ...

    @property
    def bodies(self) -> list[str]: ...

    @property
    def readers(self) -> list[str | None]: ...


class _HostProblem(NamedTuple):
    cli: str
    why: str


def _names(text: str) -> frozenset[str]:
    """Option names written as one blank-separated text (`"h --host"`)."""
    return frozenset(text.split())


@dataclass(frozen=True)
class _CliSyntax:
    """How one remote CLI's arguments are written, and which of them name its host. An option is
    named by its letter (`J`) or by its long name (`--host`)."""

    values: str  # short options that take a value (glued or the next word)
    hosts: frozenset[str] = frozenset()  # options whose value names a host (ssh's -J)
    long_values: frozenset[str] = frozenset()  # other long options that take the next word
    first_host: bool = False  # the first positional is the host
    urls: bool = False  # every positional is a URL, read as http:// when it has no scheme
    conninfo: bool = False  # the host positional is a libpq URL or conninfo: judged whole
    scripts: frozenset[str] = frozenset()  # options whose value holds commands the CLI runs
    connect: re.Pattern[str] | None = None  # a meta-command in them that picks a new host
    remote_positionals: bool = False  # each positional in remote form (`host:path`) names a host
    no_host: str = ""  # flags after which no positional is a host (nc -l, -U)
    settings: bool = False  # `-o` takes ssh settings, some of which name a host
    commands: str = ""  # short options whose value is a command string (sftp's -D)
    glued: str = ""  # short options whose value, if any, is glued (mysql's -pPASSWORD)
    files: frozenset[str] = frozenset()  # options that read hosts the command does not show
    globs: str = ""  # characters the CLI expands in a host it is given (curl's {a,b} and [1-3])
    globoff: frozenset[str] = frozenset()  # options that turn those globs off (curl's -g)


# Each tool's own short options: psql's -t and pg_dump's -c and -v take no value, so a table
# shared between them would read the host after them as the option's value.
PG_HOSTS = _names("h d --host --dbname")
PG_LONG = _names("--file --format --jobs --port --role --schema --exclude-schema --username")
PG_TABLES = _names("--table --exclude-table --superuser --section --snapshot --filter")
CURL_HOSTS = _names(
    "x --url --proxy --connect-to --resolve --preproxy --proxy1.0 --socks4 --socks4a --socks5"
    " --socks5-hostname --doh-url --dns-servers"
)
CURL_LONG = _names(
    "--data --data-ascii --data-binary --data-raw --data-urlencode --header --request --user"
    " --output --max-time --connect-timeout --retry --cacert --cert --key --form --user-agent"
    " --referer --cookie --cookie-jar --write-out --upload-file --range --json --unix-socket"
    " --oauth2-bearer --proxy-user --aws-sigv4 --limit-rate --max-filesize --max-redirs"
    " --retry-delay --retry-max-time --output-dir --dump-header --trace --trace-ascii --stderr"
    " --url-query --form-string --cert-type --key-type --capath --pass --proto --interface"
    " --netrc-file --time-cond --speed-limit --speed-time --continue-at --quote --ciphers"
    " --proxy-header --request-target"
)
WGET_LONG = _names(
    "--header --user --password --post-data --post-file --output-document --output-file"
    " --directory-prefix --tries --timeout --wait --user-agent --referer --load-cookies"
    " --save-cookies --http-user --http-password --body-data --method --limit-rate --level"
    " --accept --reject --domains --ca-certificate --certificate --private-key --append-output"
)
CLI_SYNTAX = {
    "ssh": _CliSyntax(
        "BbcDEeFIiJLlmOoPpQRSWw", hosts=_names("J W"), first_host=True, settings=True
    ),
    "scp": _CliSyntax("cDFiJloPSX", hosts=_names("J"), remote_positionals=True, settings=True),
    "rsync": _CliSyntax("ef", long_values=_names("--rsh --rsync-path"), remote_positionals=True),
    "sftp": _CliSyntax(
        "BbcDFiJloPRSsX", hosts=_names("J"), first_host=True, settings=True, commands="D"
    ),
    "nc": _CliSyntax("ceIiMmOPpqsTVwXx", hosts=_names("x"), first_host=True, no_host="lU"),
    "psql": _CliSyntax(
        "cdfFhLoPpRTUv",
        hosts=PG_HOSTS,
        long_values=PG_LONG
        | _names("--command --field-separator --log-file --output --pset --record-separator")
        | _names("--set --table-attr --variable"),
        first_host=True,
        conninfo=True,  # `?host=`, and a `?` or `#` before an `@`, move the host
        scripts=_names("c --command v --set --variable"),  # `-v h=$H -c '\c - - :h'`
        connect=re.compile(r"\\c(?:onnect)?(?![A-Za-z])"),  # not \copy or \conninfo
    ),
    "pg_dump": _CliSyntax(
        "dEefFhjnNpStTUZ",
        hosts=PG_HOSTS,
        long_values=PG_LONG
        | PG_TABLES
        | _names("--compress --encoding --extension --exclude-table-data --lock-wait-timeout"),
        first_host=True,
        conninfo=True,  # `?host=`, and a `?` or `#` before an `@`, move the host
    ),
    "pg_restore": _CliSyntax(  # its positional is the archive file
        "dfFhIjLnNpPStTU",
        hosts=PG_HOSTS,
        long_values=PG_LONG | PG_TABLES | _names("--function --index --trigger --use-list"),
    ),
    "mysql": _CliSyntax(
        "DehPSu",
        hosts=_names("h --host --dns-srv-name"),
        long_values=_names("--database --execute --port --socket --user --protocol"),
        remote_positionals=True,  # `mysql://user@host/db`
        glued="p",
        scripts=_names("e --execute"),
        connect=re.compile(r"(?i)\bconnect\b|\\r(?![A-Za-z])"),  # `connect db host`, or `\r`
    ),
    "sqlcmd": _CliSyntax(
        "dioPQqSU",
        hosts=_names("S --server"),
        long_values=_names("--query --initial-query"),
        scripts=_names("Q q --query --initial-query"),
        connect=re.compile(r"(?i):connect\b"),
    ),
    "curl": _CliSyntax(
        "AbcCdDeEFHKmorTuUwXxYyz",
        hosts=CURL_HOSTS,
        long_values=CURL_LONG,
        urls=True,
        files=_names("K --config --variable"),  # --variable fills the URL of --expand-url
        globs="{[",
        globoff=_names("g --globoff"),
    ),
    "wget": _CliSyntax(
        "aABDeIilOoPQRtTUwX",
        hosts=_names("e B --execute --base"),
        long_values=WGET_LONG,
        urls=True,
        files=_names("i --input-file --input-metalink --config"),
    ),
}


class _Piece(NamedTuple):
    """A word, or the part of one that holds a host: its value (None when it may expand), and
    its text as written."""

    value: str | None
    raw: str


class _CliArgs(NamedTuple):
    flags: str  # short flags that take no value
    values: list[tuple[str, _Piece]]  # (option letter or long name, value)
    positionals: list[_ShellWord]
    expanding: list[str]  # option words whose option name may expand into any option
    longs: list[str]  # long option names as written (`--globoff`)


class _Bindings:
    """What each variable name holds at this point of the line: True for a literal, False for
    anything else (absent: unbound, so it may come from the environment)."""

    def __init__(self) -> None:
        self.literal: dict[str, bool] = {}
        self.values: dict[str, str] = {}  # the one literal value a name surely holds here
        self.conditional = False  # an assignment from here on may not run, or not in this shell

    def bind(
        self, name: str, literal: bool, *, conditional: bool, value: str | None = None
    ) -> None:
        """A conditional binding keeps a literal name literal only when its new value is literal
        too, and never makes a name literal. Only an unconditional binding of a known value
        gives the name one value to read it through."""
        kept = self.literal.get(name, False) if conditional else True
        self.literal[name] = literal and kept
        if self.literal[name] and not conditional and value is not None:
            self.values[name] = value
        else:
            self.values.pop(name, None)

    def substitute(self, inner: str, *, quoted: bool) -> str | None:
        """`inner` (a word's text, or what its double quotes hold) with each `$NAME` replaced by
        the value NAME surely holds; None when a name has no such value, something else in it
        may expand, or, unquoted, a value would split or glob."""
        names = PLAIN_REFERENCE.findall(inner)
        if not names or "${" in inner or any(name not in self.values for name in names):
            return None
        if EXPANDING.intersection(PLAIN_REFERENCE.sub("", inner)):
            return None
        if not quoted and any(SPLITTING.intersection(self.values[name]) for name in names):
            return None
        return PLAIN_REFERENCE.sub(lambda match: self.values[match[1]], inner)

    def holds_literal(self, raw: str) -> bool:
        """Whether `raw` is exactly `$NAME` or `"$NAME"` with NAME bound to a literal."""
        match = VARIABLE_ONLY.fullmatch(raw)
        return match is not None and self.literal.get(match[1], False)

    def from_input(self, raw: str) -> bool:
        """Whether `raw` names a variable bound to something other than a literal."""
        return any(self.literal.get(name) is False for name in VARIABLE_REFERENCE.findall(raw))


def _text(word: _ShellWord) -> str:
    """A word as the walk reads it: its value, or as written when that may expand or is empty."""
    return word.value or word.raw


def _is_literal(piece: _Piece, bindings: _Bindings) -> bool:
    if piece.value is not None or bindings.holds_literal(piece.raw):
        return True
    return not EXPANDING.intersection(piece.raw)


def _host_part(text: str) -> str:
    """The part of a word that names its host. In `host:path` or `user@host:path` it is the host.
    In a URL it is the scheme and the whole authority (`scheme://user:password@host:port`): a
    value that may expand there may move the host (`http://$H#@x/`, `http://x\\@$H/`), while
    the path, query and fragment after it may hold anything."""
    scheme, separator, rest = text.partition(SCHEME_MARK)
    if not separator:
        return text.split("/", 1)[0].split(":", 1)[0].rpartition("@")[2]
    return scheme + separator + _unbracketed(AUTHORITY_END.split(rest, 1)[0])


def _unbracketed(authority: str) -> str:
    """A URL authority with the brackets dropped around an IPv6 literal host (`[::1]:8080`), which
    are no curl URL glob; any other bracket stays."""
    user, at, host = authority.rpartition("@")
    inner, closed, after = host[1:].partition("]")
    if not host.startswith("[") or not closed:
        return authority
    try:
        ipaddress.IPv6Address(inner)
    except ValueError:
        return authority
    return user + at + inner + after


def _as_url(text: str) -> str:
    """A URL as curl and wget read it: one with no scheme is an http:// URL (`localhost:$PORT/x`
    has `localhost:$PORT` for its authority)."""
    return text if SCHEME_MARK in text else DEFAULT_SCHEME + text


def _host_piece(word: _ShellWord, *, url: bool = False) -> _Piece:
    """A word's host part; `url` reads it as a URL even when it has no scheme. A word that is
    only a variable (`"$URL"`) stays whole: it is literal only when the line binds it to one."""
    if word.value is not None:
        return _Piece(word.value, word.value)
    as_url = url and not VARIABLE_ONLY.fullmatch(word.raw)
    return _Piece(None, _host_part(_as_url(word.raw) if as_url else word.raw))


def _is_remote_form(text: str) -> bool:
    """`host:path` (no `/` before the first `:`), `rsync://...` or `scp://...`."""
    colon = text.find(":")
    return text.startswith(REMOTE_SCHEMES) or (colon >= 0 and "/" not in text[:colon])


def _option_text(word: _ShellWord) -> str:
    """An argument as an option parser reads it: its value, or, when that may expand, the word
    without its quotes (`"--host=$H"` and `"-S$H"` are options too)."""
    return word.value if word.value is not None else _unquoted(word.raw)


def _option_label(option: str) -> str:
    return option if option.startswith("--") else f"-{option}"


def _short_cluster(
    words: Sequence[_ShellWord], index: int, syntax: _CliSyntax
) -> tuple[str, tuple[str, _Piece] | None, bool]:
    """A cluster of short options (`-vJ host`, `-p2222`): its flags, the option that takes a
    value with that value (glued, or the next word unless it takes only a glued one), and
    whether the next word was used."""
    word = words[index]
    text = _option_text(word)
    for offset, letter in enumerate(text[1:], start=2):
        if letter not in syntax.values + syntax.glued:
            continue
        flags = text[1 : offset - 1]
        if offset < len(text):
            if word.value is not None:
                return flags, (letter, _Piece(text[offset:], text[offset:])), False
            # as written when the option letters are (`-c"\c ..."` keeps its `\c`)
            plain = word.raw.startswith(text[:offset])
            return flags, (letter, _Piece(None, (word.raw if plain else text)[offset:])), False
        if letter in syntax.glued or index + 1 >= len(words):
            return flags, None, False
        following = words[index + 1]
        return flags, (letter, _Piece(following.value, following.raw)), True
    return text[1:], None, False


def _long_name(name: str, syntax: _CliSyntax) -> str:
    """A long option's full name. getopt_long and curl take an unambiguous prefix (`--ho` for
    `--host`): a prefix of an option that reads hosts is read as that option, strictest first."""
    if name in syntax.long_values | syntax.hosts | syntax.files:
        return name
    for group in (syntax.files, syntax.hosts):
        full = next((option for option in sorted(group) if option.startswith(name)), None)
        if full is not None:
            return full
    return name


def _option(
    words: Sequence[_ShellWord], index: int, syntax: _CliSyntax
) -> tuple[str, tuple[str, _Piece] | None, bool]:
    """One option word: its option names as written (short flags, or a long name), the option
    that takes a value with that value (`--host=h`, `--host h`), and whether the next word was
    used."""
    text = _option_text(words[index])
    if not text.startswith("--"):
        return _short_cluster(words, index, syntax)
    name, equals, rest = text.partition("=")
    full = _long_name(name, syntax)
    if equals:
        if words[index].value is not None:
            return name, (full, _Piece(rest, rest)), False
        written = words[index].raw.partition("=")[2]  # keeps `\c` in `--command="\c ..."`
        return name, (full, _Piece(None, written)), False
    if full not in syntax.long_values | syntax.hosts | syntax.files or index + 1 >= len(words):
        return name, None, False
    following = words[index + 1]
    return name, (full, _Piece(following.value, following.raw)), True


def _cli_args(words: Sequence[_ShellWord], syntax: _CliSyntax) -> _CliArgs:
    """A remote CLI's arguments, split as its option parser splits them."""
    flags, values, positionals, expanding, longs = "", [], [], [], []
    index, options = 0, True
    while index < len(words):
        word = words[index]
        text = _option_text(word)
        if not options or not text.startswith("-") or text == "-":
            positionals.append(word)
        elif text == "--":
            options = False
        else:
            named, value, used_next = _option(words, index, syntax)
            if text.startswith("--"):
                longs.append(named)
            else:
                flags += named
            values += [value] if value else []
            if word.value is None and EXPANDING.intersection(named):  # `-"$O"`, `--"$O"`
                expanding.append(word.raw)
            index += used_next
        index += 1
    return _CliArgs(flags, values, positionals, expanding, longs)


def _setting(piece: _Piece) -> tuple[str, _Piece] | None:
    """An ssh `-o` setting's name in lower case and its value (`HostName=h`, `ProxyJump h`)."""
    match = SETTING.fullmatch(_written(piece))
    if match is None:
        return None
    return match[1].lower(), _Piece(match[2] if piece.value is not None else None, match[2])


def _settings(args: _CliArgs, syntax: _CliSyntax, names: frozenset[str]) -> Iterator[_Piece]:
    """The values of a remote CLI's `-o` settings named in `names`."""
    for letter, piece in args.values if syntax.settings else ():
        setting = _setting(piece) if letter == "o" else None
        if setting is not None and setting[0] in names:
            yield setting[1]


def _option_hosts(args: _CliArgs, syntax: _CliSyntax) -> Iterator[_Piece]:
    """The hosts a remote CLI's options name: -J, --host and the like, and ssh's host
    settings."""
    yield from (piece for option, piece in args.values if option in syntax.hosts)
    yield from _settings(args, syntax, HOST_SETTINGS)


def _host_value_problem(piece: _Piece, syntax: _CliSyntax, bindings: _Bindings) -> str | None:
    """Why a host value is not written out: it may expand, or the CLI expands it into hosts no
    target pattern sees whole (curl's `{a,b}` and `[1-3]`)."""
    if not _is_literal(piece, bindings):
        return f"{piece.raw} may expand"
    if set(syntax.globs) & set(_host_part(_as_url(piece.raw) if syntax.urls else piece.raw)):
        return f"{piece.raw} expands into hosts"
    return None


def _host_positionals(args: _CliArgs, syntax: _CliSyntax) -> list[_ShellWord]:
    """The positionals that name a host, as a host, a URL or a connection string."""
    if syntax.urls:
        return args.positionals
    if syntax.first_host and not set(syntax.no_host) & set(args.flags):
        return args.positionals[:1]
    return []


def _bound_value(word: _ShellWord, bindings: _Bindings) -> tuple[str, str] | None:
    """A word whose value may expand, read through the values the line binds its names to: the
    text it holds (inside its double quotes, if it is one double-quoted string) and its value;
    None when it holds other quotes or escapes, or cannot be read so."""
    raw = word.raw
    quoted = len(raw) >= 2 and raw[0] == raw[-1] == '"'
    inner = raw[1:-1] if quoted else raw
    if QUOTE_MARKS.intersection(inner) or "`" in inner:
        return None
    value = bindings.substitute(inner, quoted=quoted)
    return None if value is None else (inner, value)


def _url_host(url: str) -> str | None:
    """The host of a URL: after the last `@` of its authority, before its port; None when a `\\`
    in the authority may hide it."""
    rest = url.partition(SCHEME_MARK)[2]
    authority = AUTHORITY_END.split(rest, 1)[0]
    if "\\" in authority:
        return None
    host_port = authority.rpartition("@")[2]
    if host_port.startswith("["):
        return host_port.partition("]")[0] + "]"
    return host_port.split(":", 1)[0]


def _built_host_problem(raw: str, inner: str, value: str, syntax: _CliSyntax) -> str | None:
    """Why a URL read through bound values does not show its host: a name in it moves the host
    (`localhost:$PORT` with PORT=`1@pro-db`) or builds it with other text (`$H-db`), or, for a
    libpq URL, sets it in the query. A name that is the whole word or the whole host is fine:
    its value, host and all, is written out where the line binds it."""
    if PLAIN_REFERENCE.fullmatch(inner):
        return None
    if syntax.conninfo and (SCHEME_MARK not in inner or "$" in inner.partition("?")[2]):
        return f"{raw} may set its host through a variable"
    url_inner, url_value = (_as_url(inner), _as_url(value)) if syntax.urls else (inner, value)
    host = _url_host(url_inner)
    if host is not None and PLAIN_REFERENCE.fullmatch(host):
        return None
    if host is None or host != _url_host(url_value):
        return f"{raw} builds or moves its host through a variable"
    return None


def _host_positional_problem(
    word: _ShellWord, syntax: _CliSyntax, bindings: _Bindings
) -> str | None:
    """Why a host positional is not written out. A URL (curl, wget, a libpq URL) whose value may
    expand is read through the values the line binds its names to, when it can be; otherwise a
    libpq positional counts whole and a URL by its scheme and authority."""
    bound = _bound_value(word, bindings) if word.value is None else None
    if (syntax.urls or syntax.conninfo) and bound is not None:
        inner, value = bound
        why = _built_host_problem(word.raw, inner, value, syntax)
        return why or _host_value_problem(_Piece(value, value), syntax, bindings)
    if syntax.conninfo:
        whole = _Piece(word.value, _written(word))
        return _host_value_problem(whole, syntax, bindings)
    return _host_value_problem(_host_piece(word, url=syntax.urls), syntax, bindings)


def _positional_problem(args: _CliArgs, syntax: _CliSyntax, bindings: _Bindings) -> str | None:
    """Why a host among a remote CLI's positionals is not written out, or None."""
    for word in _host_positionals(args, syntax):
        why = _host_positional_problem(word, syntax, bindings)
        if why:
            return why
    for word in args.positionals if syntax.remote_positionals else ():
        if word.value is not None:
            continue
        if _is_remote_form(word.raw) and not _is_literal(_host_piece(word), bindings):
            return f"{word.raw} may expand"
        if bindings.from_input(word.raw):  # `read src`, then `rsync "$src" /d`
            return f"{word.raw} may hold a host"
    return None


def _option_commands(args: _CliArgs, syntax: _CliSyntax) -> Iterator[_Piece]:
    """The command strings a remote CLI's options give it: sftp's -D, and ssh settings that run
    a command (`ProxyCommand`, `LocalCommand`, `KnownHostsCommand`)."""
    yield from (piece for letter, piece in args.values if letter in syntax.commands)
    yield from _settings(args, syntax, COMMAND_SETTINGS)


def _connect_problem(args: _CliArgs, syntax: _CliSyntax) -> str | None:
    """A connect meta-command (`\\c`, `connect`, `:connect`) among the commands a database CLI
    is given, where one of those commands may expand (`-c "\\c - - $H"`, or `-v h=$H` with
    `-c '\\c - - :h'`)."""
    if syntax.connect is None:
        return None
    given = [piece for option, piece in args.values if option in syntax.scripts]
    connects = any(syntax.connect.search(_written(piece)) for piece in given)
    expanding = next((piece.raw for piece in given if piece.value is None), None)
    if connects and expanding is not None:
        return f"{expanding} may expand where a connect command picks the host"
    return None


def _written(piece: _Written) -> str:
    """A word or part of one as known: its value, or its text as written when that may expand."""
    return piece.value if piece.value is not None else piece.raw


def _fed_connect_problem(text: str, said: str) -> _HostProblem | None:
    """A database CLI fed on stdin (a pipe, a here-string or a heredoc) on a line that holds a
    connect meta-command and a `$`: the input may connect to a host the line does not show. `said` is
    the text with its words as written."""
    if "$" not in said:
        return None
    for segment, fed in _fed_segments(text):
        words = _unquoted(segment).split()
        for index in _command_candidates(words):
            name = _basename(words[index])
            syntax = CLI_SYNTAX.get(name)
            connect = syntax.connect if syntax else None
            if connect and (fed or "<<" in segment) and connect.search(said):
                return _HostProblem(name, "its input may connect to a host that may expand")
    return None


def _option_problem(args: _CliArgs, syntax: _CliSyntax, bindings: _Bindings) -> str | None:
    """Why a remote CLI's options may reach a host not written out: an option name that may
    expand into any option, an option that reads hosts from elsewhere (curl's -K, wget's -i),
    or a host option whose value is not written out."""
    if args.expanding:
        return f"{args.expanding[0]} may expand into any option"
    why = _connect_problem(args, syntax)
    if why:
        return why
    for option, _piece in args.values:
        if option in syntax.files:
            return f"{_option_label(option)} reads hosts the command does not show"
    for piece in _option_hosts(args, syntax):
        why = _host_value_problem(piece, syntax, bindings)
        if why:
            return why
    return None


def _cli_host_problem(
    name: str, words: Sequence[_ShellWord], bindings: _Bindings, depth: int
) -> _HostProblem | None:
    """The host problem of remote CLI `name` given the words after it: a host that is not
    written out, or one in a command its settings run (`-o ProxyCommand=...`)."""
    syntax = CLI_SYNTAX[name]
    args = _cli_args(words, syntax)
    if syntax.globoff.intersection([*args.flags, *args.longs]):
        syntax = replace(syntax, globs="")  # `curl -g`: no URL globs in this command
    why = _option_problem(args, syntax, bindings)
    if why:
        return _HostProblem(name, why)
    for piece in _option_commands(args, syntax):
        found = _nested_problem(name, piece, depth)
        if found:
            return found
    why = _positional_problem(args, syntax, bindings)
    return None if why is None else _HostProblem(name, why)


def _unfollowed_problem(text: str, said: str) -> _HostProblem | None:
    """For a text the scanner cannot follow: a remote CLI the wrapper walk finds in command
    position, quotes dropped, or one named anywhere in a text that defines an alias (`alias
    s='TERM=x ssh $h'`, `builtin alias`, `BASH_ALIASES[s]=`), whose value runs as a command. A
    remote CLI named elsewhere (a commit message) is no problem. `said` is the text with its words as
    written."""
    commands = [segment.split() for segment in COMMAND_SPLIT.split(_unquoted(text))]
    named = REMOTE_WORD.search(_unquoted(said))
    if named and any(_defines_alias(words) for words in commands):
        return _HostProblem(named[0], "an alias may run it with any host")
    for words in commands:
        for index in _command_candidates(words):
            if _basename(words[index]) in REMOTE_CLIS:
                return _HostProblem(_basename(words[index]), _unfollowed_reason(text))
    return None


def _defines_alias(words: Sequence[str]) -> bool:
    """Whether a simple command defines an alias: `alias` among its candidates, or an assignment
    to bash's or zsh's alias table."""
    candidates = [_basename(words[index]) for index in _command_candidates(words)]
    return ALIAS in candidates or any(ALIAS_TABLE.match(word) for word in words)


def _unfollowed_reason(text: str) -> str:
    """Why the scanner could not follow `text`, as far as it names a fix: unquoted heredocs, and
    nothing else, when quoting their delimiters lets the scanner follow the line."""
    quoted = HEREDOC.sub(_quote_delimiter, text)
    if quoted == text or _shell_words().simple_commands(quoted) is None:
        return UNFOLLOWED
    return UNQUOTED_HEREDOC


def _quote_delimiter(match: re.Match[str]) -> str:
    """A heredoc operator with its delimiter quoted, unless it is quoted already."""
    delimiter = match[1]
    if QUOTE_MARKS.intersection(delimiter):
        return match[0]
    return match[0][: match.start(1) - match.start(0)] + f"'{delimiter}'"


def _stdin_problem(text: str, said: str) -> _HostProblem | None:
    """A remote CLI named in `said`, the text with its words as written, where a shell runs what stdin
    holds (`echo "ssh $h" | sh`)."""
    named = REMOTE_WORD.search(_unquoted(said))
    if named and any(_runs_stdin(segment, fed) for segment, fed in _fed_segments(text)):
        return _HostProblem(named[0], "a shell runs what its input holds")
    return None


def _command_string_problem(
    words: Sequence[_ShellWord], head: Sequence[int], depth: int
) -> _HostProblem | None:
    """The host problem of a command string a wrapper in the head runs (`sh -c '...'`,
    `su -c '...'`), followed MAX_SHELL_DEPTH deep; one whose value may expand is read as text."""
    texts = [_text(word) for word in words]
    for index in head:
        name = _basename(texts[index])
        if name not in COMMAND_STRING_RUNNERS:
            continue
        given = next((j + 1 for j in range(index + 1, len(texts) - 1) if _holds_c(texts[j])), None)
        if given is not None:
            return _nested_problem(name, words[given], depth)
    return None


def _after_split_option(text: str) -> str | None:
    """What follows env's `-S` glued in a cluster (`-S'...'`, `-iS'...'`) or `--split-string=`
    (or an abbreviation of it); None for any other word."""
    if text.startswith("--"):
        name, equals, rest = text[2:].partition("=")
        return rest if equals and name and SPLIT_STRING.startswith(name) else None
    if text.startswith("-") and SPLIT_LETTER in text:
        return text[text.index(SPLIT_LETTER) + 1 :]
    return None


def _env_split_string(word: _ShellWord) -> _Written:
    """The command string an env option word holds: the word without a glued `-S` or
    `--split-string=`, or the word itself."""
    raw = _after_split_option(word.raw)
    if raw is None:
        return word
    value = None if word.value is None else _after_split_option(word.value)
    return _Piece(value, raw)


def _parallel_problem(
    words: Sequence[_ShellWord], head: Sequence[int], depth: int
) -> _HostProblem | None:
    """The host problem of each word after a `:::` (or `::::`, `:::+`) given to parallel, which
    may run it as a command (`parallel ::: "ssh $h uptime"`)."""
    texts = [_text(word) for word in words]
    runner = next((i for i in head if _basename(texts[i]) == PARALLEL), None)
    if runner is None:
        return None
    start = next((i for i in range(runner + 1, len(texts)) if texts[i] in INPUT_SOURCES), None)
    for word in words[start + 1 :] if start is not None else ():
        found = None if _text(word) in INPUT_SOURCES else _nested_problem(PARALLEL, word, depth)
        if found:
            return found
    return None


def _nested_problem(runner: str, word: _Written, depth: int) -> _HostProblem | None:
    """The host problem of a command string `runner` runs; one whose value may expand is read
    as text the scanner cannot follow."""
    if word.value is None:
        return _unfollowed_problem(word.raw, word.raw)
    if depth >= MAX_SHELL_DEPTH:
        return _HostProblem(runner, f"command strings nested more than {MAX_SHELL_DEPTH} deep")
    return _host_problem(word.value, depth + 1)


def _holds_c(text: str) -> bool:
    """A short option cluster with `c` in it (`-c`, `-lc`, `-ec`)."""
    return text.startswith("-") and not text.startswith("--") and "c" in text


def _host_var_problem(
    words: Sequence[_ShellWord], head: Sequence[int], bindings: _Bindings
) -> _HostProblem | None:
    """A host variable (`PGHOST`) set to a value that may expand, for a simple command that
    names a remote CLI anywhere (a command string it runs inherits the variable): set in its
    head (`PGHOST=$H psql`, `env PGHOST=$H psql`) or, failing that, earlier on the line."""
    named = REMOTE_WORD.search(" ".join(_unquoted(word.raw) for word in words))
    if named is None:
        return None
    own: dict[str, bool] = {}
    for index in head:
        match = BINDING.match(_unquoted(words[index].raw))
        if match and match[1] in HOST_VARS:
            own[match[1]] = words[index].value is not None and not match[2]
    for name in sorted(HOST_VARS):
        if not own.get(name, bindings.literal.get(name, True)):
            return _HostProblem(named[0], f"{name} is set to a value that may expand")
    return None


def _remote_cli_problem(
    words: Sequence[_ShellWord], bindings: _Bindings, depth: int
) -> _HostProblem | None:
    """The host problem of one simple command that is not a binding: a host variable that may
    expand, through a command string (`sh -c '...'`, or any candidate holding a blank, as in
    `parallel 'ssh {}'`, `watch "ssh $h"` or `env -S '...'`), through xargs or parallel, or in a
    remote CLI's own arguments."""
    texts = [_text(word) for word in words]
    head = _command_head(texts).indices
    found = (
        _host_var_problem(words, head, bindings)
        or _command_string_problem(words, head, depth)
        or _parallel_problem(words, head, depth)
    )
    if found:
        return found
    names = [_basename(text) for text in texts]
    for index in _command_candidates(texts):
        name = _basename(texts[index])
        if COMMAND_BLANKS.intersection(texts[index]):
            given = _env_split_string(words[index]) if ENV in names[:index] else words[index]
            found = _nested_problem(_basename(texts[0]), given, depth)
            if found:
                return found
            continue
        if name not in REMOTE_CLIS:
            continue
        if any(_basename(texts[i]) in INPUT_RUNNERS for i in head if i < index):
            return _HostProblem(name, "xargs/parallel supplies its arguments")
        found = _cli_host_problem(name, words[index + 1 :], bindings, depth)
        if found:
            return found
    return None


def _bind_assignments(
    command: str, words: Sequence[_ShellWord], bindings: _Bindings, *, conditional: bool
) -> bool:
    """Bind the names of an assignment-only command (`h=x`, `h+=y`); False for any other. An
    append is never literal: it builds a value no target pattern sees whole (`h=192.0.2.;
    h+=10`), and neither is an array (`h=(...)`, which the scanner splits at its `(`): `$h`
    expands to its words in zsh."""
    matches = [BINDING.match(word.raw) for word in words]
    if not words or not all(matches):
        return False
    for word, match in zip(words, matches, strict=True):
        if match:
            array = command[word.end : word.end + 1] == ARRAY_OPEN
            literal = word.value is not None and not match[2] and not array
            value = word.value[len(match[0]) :] if word.value is not None else None
            bindings.bind(match[1], literal, conditional=conditional, value=value)
    return True


def _bind_inputs(words: Sequence[_ShellWord], bindings: _Bindings, *, conditional: bool) -> bool:
    """Bind the names a `for` loop or an input binder (`read h`) sets; False for any other."""
    texts = [_text(word) for word in words]
    head = _command_head(texts)
    if head.open:
        return False
    stop = head.indices[-1]  # the command the walk stops at
    name, rest = _basename(texts[stop]), words[stop + 1 :]
    loop_name = rest[0].value if rest else None
    if name == LOOP and loop_name is not None:
        listed = len(rest) > 1 and rest[1].value == "in"
        literal = listed and all(word.value is not None for word in rest[2:])
        bindings.bind(loop_name, literal, conditional=conditional)
        return True
    if name not in INPUT_BINDERS:
        return False
    for word in rest:
        bound = _input_name(name, _text(word))
        if bound is not None:
            bindings.bind(bound, False, conditional=conditional)
    return True


def _bind_prefix(words: Sequence[_ShellWord], bindings: _Bindings) -> None:
    """Bind the names of a command's prefix assignments (`h=$x :`) to a non-literal: dash keeps
    them when the command is a special builtin."""
    for word in words:
        match = BINDING.match(word.raw)
        if match is None:
            return
        bindings.bind(match[1], False, conditional=False)


def _input_name(binder: str, value: str) -> str | None:
    """The name an input binder's argument sets: the word itself (`read h`), or the name glued
    to printf's or zsh print's `-v` (`-vh`) or after `a` in a read option cluster (`-rah`). For
    an array element (`read h[0]`) it is the name before the `[`."""
    if binder in VARIABLE_PRINTERS and value.startswith(PRINTF_VARIABLE):
        value = value[len(PRINTF_VARIABLE) :]
    elif binder == "read" and value.startswith("-"):
        value = value.partition(READ_ARRAY)[2]
    name = value.partition("[")[0]
    return name if name.isidentifier() else None


def _leading_count(words: Sequence[_ShellWord]) -> int:
    """How many words open the command with a compound keyword (`then`, `do`, `{`)."""
    count = 0
    while count < len(words) and _text(words[count]) in LEADING_KEYWORDS:
        count += 1
    return count


def _may_not_bind(command: str, words: Sequence[_ShellWord], lead: int) -> bool:
    """Whether a binding in this simple command may not hold for the commands after it: it
    follows a compound keyword (`then h=x`) or a `&`, `|` or `(` earlier on the line, or runs in
    the background or in a pipeline (`h=x &`, `h=x | cat`)."""
    before = command[: words[0].start]
    after = command[words[-1].end :].lstrip(BLANKS)
    detached = after[:1] in ("&", "|") and after[:2] not in ("&&", "||")
    return lead > 0 or detached or bool(CONDITIONAL_MARKS & set(before))


def _line_problem(
    command: str, commands: Sequence[Sequence[_ShellWord]], depth: int
) -> _HostProblem | None:
    """The first host problem among a line's simple commands, binding names in line order."""
    bindings = _Bindings()
    for words in commands:
        if not words:
            continue
        lead = _leading_count(words)
        conditional = bindings.conditional or _may_not_bind(command, words, lead)
        body = words[lead:]
        bound = _bind_assignments(command, body, bindings, conditional=conditional) or _bind_inputs(
            body, bindings, conditional=conditional
        )
        if not bound:
            found = _remote_cli_problem(words, bindings, depth)
            if found:
                return found
            _bind_prefix(body, bindings)
        bindings.conditional = bindings.conditional or _text(words[0]) in COMPOUND_WORDS
    return None


def _host_problem(command: str, depth: int = 0, *, said: str | None = None) -> _HostProblem | None:
    """Why a remote CLI's host in `command` is not written out in it, or None.

    A command the scanner cannot follow is a problem only where the wrapper walk finds a remote
    CLI in command position. Otherwise each simple command is read in line order: an
    assignment-only command binds a name to a literal when its value is known, and so does `for
    NAME in` words that are all known; `read`, `mapfile`, `select` and the like bind theirs to
    input. A host is written out when its value is known, or when it is exactly `$NAME` with NAME
    bound to a literal; for `host:path`, `user@host` and `scheme://host/` only the host counts.
    `said` is the command as written when `command` is its `_shell_cut`."""
    split = command if said is None else _braces_joined(command)
    said = said or command
    found = _stdin_problem(split, said) or _fed_connect_problem(split, said)
    if found:
        return found
    commands = _shell_words().simple_commands(command)
    if commands is None:
        return _unfollowed_problem(split, said)
    return _line_problem(command, [command.words for command in commands], depth)


class _Own(NamedTuple):
    """A session's own scratch folder inside a zone (its real path), the names right below it
    that stay the zone's (a session folder's `subagents`), and whether it is the job folder."""

    folder: str
    kept: tuple[str, ...] = ()
    job: bool = False


class _Zone(NamedTuple):
    """A place a restricted session may not write: what a Bash or MCP text can name it by."""

    roots: tuple[Path, ...]  # the folders and files it is
    label: str  # how the refusal names it
    name: str  # the rule name the log holds
    tokens: frozenset[str]  # names that count wherever they are a whole token in a text
    globs: frozenset[str]  # names a relative component may stand for after a `cd`
    entries: tuple[str, ...]  # what sits at its top: a bare `*` before one can reach in
    parents: tuple[str, ...] = ()  # the folders that may hold it: a name counts when one is named
    suffixes: tuple[tuple[str, ...], ...] = ()  # paths in any folder that end in these parts
    writes_only: bool = False  # Bash may read it and run its files: only a write counts
    readers: frozenset[str] = frozenset()  # commands besides READ_COMMANDS that only read it
    copy_reads: bool = False  # a copy or an archive only reads the sources it names
    cd_reads: bool = False  # a `cd` into it is no write when the text only reads
    loop_reads: bool = False  # a `for` loop over it is no write when the text only reads
    shell_reads: bool = False  # a read may follow a wrapper, hold a `$(...)`, read a `<` file
    writes_inside: bool = False  # a changed word inside it counts, not only a root or its holder
    own_folders: bool = False  # the session may write in its own scratch folders inside it
    own: tuple[_Own, ...] = ()  # those folders, for one call (`_with_own`)
    # Files whose siblings `<file>.<anything>` (a backup: `~/.claude.json.backup`) are in it too.
    siblings: tuple[Path, ...] = ()
    # A project's worktree path in a `cd` or `git -C` only moves there (`_worktree_spans`).
    project_worktrees: bool = False
    # A glob that cannot lead to it is no name of it in a text that only reads (`_globs_apart`).
    globs_apart: bool = False
    # Whether a path is judged where its walk leads too (`_walked_places`); off, a second look
    # tells whether only the walk caused a refusal.
    walks: bool = True
    # Whether a word that goes by a process's own link counts wherever it leads (`_counts_links`);
    # off for the look at a whole text, its readers' operands included (`_reaches_unread`).
    links: bool = True
    # Whether a relative path in an unknown folder counts when it can name the zone
    # (`_may_hold_zone`, `_writes_plain_name`); off for a second look that tells whether only that
    # caused a refusal.
    unknown_folders: bool = True
    # The file names that `_writes_plain_name` looks for.
    plain_names: frozenset[str] = frozenset()


def _store_zone(store: Path) -> _Zone:
    names = frozenset({store.name, os.path.basename(os.path.realpath(store))})
    return _Zone(
        (store,), f"the memory store ({store})", "store-write", names, names, STORE_ENTRIES
    )


def _config_zone() -> _Zone:
    """coven's config file and its folder: the memory path and the guard latch live there."""
    folder = config_file().parent
    token = f"{folder.parent.name}/{folder.name}"
    return _Zone(
        (folder,),
        f"coven's config ({config_file()})",
        "config-write",
        frozenset({token}),
        frozenset({folder.name}),
        CONFIG_ENTRIES,
        (folder.parent.name,),
        globs_apart=True,
        plain_names=frozenset({config_file().name}),
    )


def claude_dir() -> Path:
    """Claude Code's user folder: CLAUDE_CONFIG_DIR, or `~/.claude`."""
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(os.path.abspath(configured)) if configured else Path.home() / CLAUDE_FOLDER


def _claude_folders() -> tuple[Path, ...]:
    """Claude Code's user folder as this hook sees it, and the default one: a command may run
    under another CLAUDE_CONFIG_DIR than the hook's."""
    return tuple(dict.fromkeys((claude_dir(), Path.home() / CLAUDE_FOLDER)))


def _settings_zone() -> _Zone:
    """Claude Code's settings files, the user's and any project's: they register the hooks."""
    folders = _claude_folders()
    return _Zone(
        tuple(folder / name for folder in folders for name in SETTINGS_FILES),
        "Claude Code's settings files",
        "claude-settings",
        frozenset(f"{CLAUDE_FOLDER}/{name}" for name in SETTINGS_FILES),
        frozenset(SETTINGS_FILES),
        (),
        (CLAUDE_FOLDER, *(folder.name for folder in folders)),
        tuple((CLAUDE_FOLDER, name) for name in SETTINGS_FILES),
        globs_apart=True,
        plain_names=frozenset(SETTINGS_FILES),
    )


def codex_home() -> Path:
    """Codex's home folder: CODEX_HOME, or `~/.codex`."""
    configured = os.environ.get("CODEX_HOME")
    return Path(os.path.abspath(configured)) if configured else Path.home() / CODEX_FOLDER


def _codex_settings_zone() -> _Zone:
    """Codex's settings files, the user's and any project's: they can switch its hooks off. Codex
    has no Read tool, so Bash may read them (`cat`); any other program that names one is
    refused."""
    folders = tuple(dict.fromkeys((codex_home(), Path.home() / CODEX_FOLDER)))
    return _Zone(
        tuple(folder / name for folder in folders for name in CODEX_SETTINGS_FILES),
        "Codex's settings files",
        "codex-settings",
        frozenset(f"{CODEX_FOLDER}/{name}" for name in CODEX_SETTINGS_FILES),
        frozenset(CODEX_SETTINGS_FILES),
        (),
        (CODEX_FOLDER, *(folder.name for folder in folders)),
        tuple((CODEX_FOLDER, name) for name in CODEX_SETTINGS_FILES),
        writes_only=True,
    )


def _codex_managed_zone() -> _Zone:
    """The folder of the managed hook, which belongs to root and runs in every Codex session. Bash
    may read it: doctor tells a person to look there."""
    return _Zone(
        (CODEX_MANAGED,),
        f"Codex's managed hooks ({CODEX_MANAGED})",
        "codex-managed",
        frozenset({str(CODEX_MANAGED)}),
        frozenset({CODEX_MANAGED.name}),
        CODEX_MANAGED_ENTRIES,
        (str(CODEX_MANAGED.parent),),
        writes_only=True,
    )


def _plugins_zone() -> _Zone:
    """Claude Code's plugins folder: it holds the installed hooks themselves, and the skills'
    own scripts, which a session runs by path. Bash may read and run what it holds."""
    folders = _claude_folders()
    return _Zone(
        tuple(folder / PLUGINS_FOLDER for folder in folders),
        f"Claude Code's plugins folder ({folders[0] / PLUGINS_FOLDER})",
        "claude-plugins",
        frozenset({f"{CLAUDE_FOLDER}/{PLUGINS_FOLDER}"}),
        frozenset({PLUGINS_FOLDER}),
        PLUGIN_ENTRIES,
        (CLAUDE_FOLDER, *(folder.name for folder in folders)),
        writes_only=True,
        project_worktrees=True,
    )


def _claude_folder_zone() -> _Zone:
    """All of Claude Code's user folder and its `.claude.json`: skills, agents, commands, memory
    and the rest. It has no token: a `.claude` token would refuse every write in a repo's own
    `.claude` folder, where Claude Code keeps its worktrees. Bash may read it (rg too, and a `cd`
    into it when the text only reads) and run its scripts."""
    folders = _claude_folders()
    files = tuple(dict.fromkeys(parent / CLAUDE_JSON for parent in (Path.home(), claude_dir())))
    return _Zone(
        (*folders, *files),
        f"Claude Code's user folder ({folders[0]}) and {files[0]}",
        "claude-folder",
        frozenset(),
        frozenset({CLAUDE_FOLDER, CLAUDE_JSON, *(folder.name for folder in folders)}),
        CLAUDE_FOLDER_ENTRIES,
        writes_only=True,
        readers=CLAUDE_FOLDER_READERS,
        copy_reads=True,
        cd_reads=True,
        loop_reads=True,
        shell_reads=True,
        writes_inside=True,
        own_folders=True,
        siblings=files,
    )


def _job_folder(folders: Iterable[Path]) -> _Own | None:
    """The session's job folder: the hook's own CLAUDE_JOB_DIR (a command cannot set it), when it
    is an absolute path whose real path sits right under a user folder's `jobs/`."""
    value = os.environ.get(JOB_VARIABLE, "")
    if not os.path.isabs(value):
        return None
    real = Path(os.path.realpath(value))
    if any(real.parent == Path(os.path.realpath(folder / JOBS_FOLDER)) for folder in folders):
        return _Own(str(real), job=True)
    return None


def _session_folder(transcript: str | None, folders: Iterable[Path]) -> _Own | None:
    """The folder beside the session's transcript, its `subagents/` kept: when the payload's
    transcript_path is an absolute, normal path `<folder>/projects/<project>/<session id>.jsonl`
    and that folder's real path is where it says."""
    if transcript is None or not os.path.isabs(transcript):
        return None
    path = Path(transcript)
    if os.path.normpath(transcript) != transcript or path.suffix != TRANSCRIPT_SUFFIX:
        return None
    if not SESSION_ID.fullmatch(path.stem):
        return None
    real = Path(os.path.realpath(path.with_suffix("")))
    projects = {Path(os.path.realpath(folder / PROJECTS_FOLDER)) for folder in folders}
    if real.name != path.stem or real.parent.parent not in projects:
        return None
    return _Own(str(real), (SUBAGENTS_FOLDER,))


def _live_dollars(text: str) -> set[int]:
    """Where a `$` of a Bash text starts an expansion: not in single quotes, not after a
    backslash."""
    live: set[int] = set()
    quote = ""
    index = 0
    while index < len(text):
        char = text[index]
        if quote == "'":
            quote = "" if char == "'" else quote
        elif char == "\\":
            index += 1
        elif char == '"':
            quote = "" if quote else '"'
        elif char == "'" and not quote:
            quote = "'"
        elif char == "$":
            live.add(index)
        index += 1
    return live


def _job_references(text: str) -> list[tuple[int, int]]:
    """The spans of the `$CLAUDE_JOB_DIR` and `${CLAUDE_JOB_DIR}` of a Bash text that the shell
    expands to the hook's value as a word's first part: a live `$` (`_live_dollars`), after what
    starts a word (JOB_WORD_BEFORE) and before what ends one or its first component
    (JOB_WORD_AFTER). Not `'$CLAUDE_JOB_DIR'`, `\\$CLAUDE_JOB_DIR`, `x$CLAUDE_JOB_DIR` or zsh's
    `$CLAUDE_JOB_DIR:h`."""
    live = _live_dollars(text)
    return [
        match.span()
        for match in JOB_REFERENCE.finditer(text)
        if match.start() in live
        and (match.start() == 0 or text[match.start() - 1] in JOB_WORD_BEFORE)
        and (match.end() == len(text) or text[match.end()] in JOB_WORD_AFTER)
    ]


def _odd_job_mention(text: str) -> bool:
    """Whether a Bash text names CLAUDE_JOB_DIR otherwise than by `_job_references`, as written or
    with its quotes dropped (`${CLAUDE_JOB_DIR%/*}`, `'$CLAUDE_JOB_DIR'`, `$CLAUDE_JOB""_DIR`)."""
    named = len(JOB_NAME.findall(text))
    return named > len(_job_references(text)) or len(JOB_NAME.findall(_unquoted(text))) != named


def _job_variable_kept(command: str) -> bool:
    """Whether a Bash text leaves CLAUDE_JOB_DIR as the hook has it: it names it only by
    `_job_references` (`_odd_job_mention`), and when it does no builtin may set a name given as a
    word (NAME_SETTERS: `read`, `export`, `eval`...)."""
    if not any(JOB_NAME.search(text) for text in (command, _unquoted(command))):
        return True
    if _changes_word_splitting(command):
        return False
    return not _odd_job_mention(command) and not NAME_SETTERS.intersection(_words_of(command))


def _changes_word_splitting(command: str) -> bool:
    """Whether a Bash text may change how the shell splits an unquoted expansion: it names IFS
    other than by expanding it (`IFS=/`, `unset IFS`, `local IFS`), or turns on zsh's
    SH_WORD_SPLIT (`setopt shwordsplit`, any case, `_` ignored) or a mode that has it
    (`emulate sh`, `emulate -L ksh`). `$CLAUDE_JOB_DIR` then splits into words that are no job
    folder (`cd ~; IFS=/; rm -rf $CLAUDE_JOB_DIR/x` removes `.claude`)."""
    text = _unquoted(command)
    return bool(
        IFS_NAMED.search(text)
        or WORD_SPLIT_OPTION.search(text.replace("_", "").lower())
        or SPLITTING_EMULATION.search(text)
    )


def _with_own(zone: _Zone, call: Call) -> _Zone:
    """The zone with this call's own scratch folders (`_job_folder`, `_session_folder`), for a
    zone with `own_folders` and a Bash or edit call; an MCP tool gets none. A Bash text that may
    change CLAUDE_JOB_DIR (`_job_variable_kept`) gets no job folder."""
    if not zone.own_folders or (call.bash is None and call.tool not in EDIT_TOOLS):
        return zone
    folders = _claude_folders()
    job = _job_folder(folders)
    if call.bash is not None and not _job_variable_kept(call.bash.command):
        job = None
    session = _session_folder(call.transcript, folders)
    return zone._replace(own=tuple(own for own in (job, session) if own is not None))


def _job_written_out(call: Call, zone: _Zone) -> Call:
    """A Bash call with its `$CLAUDE_JOB_DIR` and `${CLAUDE_JOB_DIR}` that the shell expands
    (`_job_references`) written as the job folder, when the zone has one (`_with_own`): the checks
    then follow a `cd` there and see what a path leaves it for."""
    job = next((own for own in zone.own if own.job), None)
    if call.bash is None or job is None:
        return call
    command = call.bash.command
    for start, end in reversed(_job_references(command)):
        command = command[:start] + job.folder + command[end:]
    return replace(call, bash=_bash_text(command))


def _in_own(path: str | None, zone: _Zone) -> bool:
    """Whether a resolved path is one of the zone's own scratch folders or inside one, below none
    of its kept names."""
    if path is None:
        return False
    for own in zone.own:
        if path == own.folder:
            return True
        if _inside(path, own.folder):
            return Path(path).relative_to(own.folder).parts[0] not in own.kept
    return False


def _is_own_folder(path: str | None, zone: _Zone) -> bool:
    """Whether a resolved path is one of the zone's own scratch folders itself."""
    return any(path == own.folder for own in zone.own)


class _Place(Protocol):
    """A path_walk.Place: somewhere a path may lead."""

    @property
    def path(self) -> str: ...

    @property
    def by_process(self) -> bool: ...

    @property
    def in_proc(self) -> bool: ...


class _Real(NamedTuple):
    """A zone's roots and sibling files as real paths, and the folders of the sibling files."""

    roots: tuple[str, ...]
    siblings: tuple[str, ...]
    holders: tuple[tuple[str, ...], ...]


@functools.cache  # for one call: `explain` clears it, since a link may change before the next
def _real(zone: _Zone) -> _Real:
    return _Real(
        tuple(os.path.realpath(root) for root in zone.roots),
        tuple(os.path.realpath(file) for file in zone.siblings),
        tuple(Path(os.path.realpath(file.parent)).parts for file in zone.siblings),
    )


def _root_parts(zone: _Zone) -> list[tuple[str, ...]]:
    """The components of the zone's roots, as written and as real paths: once each, since the two
    are most often the same."""
    written = [root.parts for root in zone.roots]
    return list(dict.fromkeys(written + [Path(root).parts for root in _real(zone).roots]))


def _walked_places(word: str, folder: str, zone: _Zone) -> frozenset[_Place]:
    """Where a word, read from `folder`, may lead (path_walk.places), `~` and variables expanded
    as `_resolve` expands them. Nothing for a word whose first component still has an expansion,
    where it starts being unknown, nor for a zone that does not walk."""
    if not zone.walks or "\0" in word:
        return frozenset()
    walk = _path_walk()
    expanded = os.path.expandvars(os.path.expanduser(word))
    if walk.EXPANSION.search(expanded.partition("/")[0]):
        return frozenset()
    found: frozenset[_Place] = walk.places(expanded, folder)
    return found


def _walks_by_alias(word: str, folder: str, zone: _Zone) -> bool:
    """Whether the walk of a written word goes by a process's own link or ends in /proc."""
    return any(place.by_process or place.in_proc for place in _walked_places(word, folder, zone))


@functools.cache  # for one call, as `_real`: a word's places are judged again as a changed word
def _places_hit(places: frozenset[_Place], zone: _Zone, judged: str | None = None) -> bool:
    """Whether a walked place is in the zone: one that still has a glob is matched as a glob, any
    other judged as a path (`_in_zone`). `judged` is a path the caller has judged already."""
    paths = {place.path for place in places} - {judged}
    if not paths:
        return False
    roots = _root_parts(zone)
    for path in filter(None, paths):
        if not GLOB_CHARS.intersection(path):
            if _in_zone(path, zone):
                return True
            continue
        parts = (os.sep, *path[1:].split(os.sep))  # a place is absolute and normal already
        reaches = _parts_reach(parts, roots) or _parts_reach_sibling(parts, zone)
        if reaches and not _glob_in_own(path, os.sep, zone):
            return True
    return False


def _places_hold(places: Iterable[_Place], zone: _Zone, judged: str | None = None) -> bool:
    """Whether a walked place with no glob, as a changed word, is what `_changes_holder` refuses
    of a path written plainly: a root of the zone or a folder that holds one, or for a zone with
    `writes_inside` a path in it."""
    paths = {place.path for place in places} - {judged}
    return any(
        _is_root_or_parent(path, zone) or (zone.writes_inside and _in_zone(path, zone))
        for path in paths
        if path and not GLOB_CHARS.intersection(path)
    )


def _quotes_and_bodies(command: str) -> tuple[bytearray, list[tuple[int, int]]]:
    """The quote mask of a command (`_scanned_quote_mask`; where the scanner cannot follow it, one
    that reads its heredoc bodies as plain text), and where those bodies are: all that follows the
    first `<<` when a heredoc is not of the plain form HEREDOC_BODY reads."""
    bodies = [each.span("body") for each in HEREDOC_BODY.finditer(command)]
    if len(HEREDOC.findall(_blank(command, bodies))) != len(bodies):
        bodies = [(command.index("<<"), len(command))]
    if mask := _scanned_quote_mask(command):
        return mask, bodies
    mask, fits = _skipping_quote_mask(command, bodies)
    return mask if fits else _quote_mask(command), bodies


def _regex_sets(command: str, *, shell: bool = True) -> list[tuple[int, str]]:
    """The sets of a text that only fnmatch's reading may count for (`_readings`), each with
    where it starts, spelled so that only fnmatch reads it (`_spelled_for_fnmatch`): those of a
    component with no literal character (NO_LITERAL) where the shell expands no glob: in a quoted
    text or a heredoc's body, and anywhere in a text that is no `shell` text (an MCP tool's). In a
    regular expression such a component would name any place."""
    if not SHELL_SET.search(command):
        return []
    mask, bodies = _quotes_and_bodies(command)
    return [
        (at, spelled)
        for part in SET_COMPONENT.finditer(command)
        if SHELL_SET.search(part[0]) and NO_LITERAL.fullmatch(part[0])
        for found in CHARACTER_CLASS.finditer(part[0])
        for at in [part.start() + found.start()]
        if not shell or mask[at] != PLAIN or _within(at, bodies)
        for spelled in [_spelled_for_fnmatch(found[0])]
        if spelled != found[0]
    ]


def _spelled_for_fnmatch(found: str) -> str:
    """A set as fnmatch reads it (up to its first `]`) with its characters in another order, the
    same for fnmatch, in which it no longer looks like a set the shell reads otherwise
    (SHELL_SET)."""
    inner = found[1:-1]
    if inner.startswith("!") or not SHELL_SET.search(found + ":"):
        return found
    kept = inner.lstrip("!^").replace("[", "")
    if not kept:
        return found
    if kept.endswith("-"):  # still no range
        kept = "-" + kept[:-1]
    moved = inner[: len(inner) - len(inner.lstrip("!^"))] + "[" * inner.count("[")
    return f"[{kept}{moved}]"


def _with_sets(text: str, sets: Iterable[tuple[int, str]], command: str) -> str:
    """The text of a command, at the same offsets as `command`, with each of `sets` (`_regex_sets`)
    written in where it still stands as in the command."""
    chars = list(text)
    for at, spelled in sets:
        end = at + len(spelled)
        if text[at:end] == command[at:end]:
            chars[at:end] = spelled
    return "".join(chars)


def _readings(part: str) -> tuple[str, ...]:
    """The ways a glob component is read: as fnmatch reads it, and for one with a set the shell
    reads differently (SHELL_SET) and no expansion also as the walk reads it."""
    if not SHELL_SET.search(part):
        return (part,)
    walk = _path_walk()
    if walk.EXPANSION.search(part):
        return (part,)
    return (part, walk.fnmatch_pattern(part))


def _closed(pattern: str) -> str:
    """The same pattern for fnmatch, with each `[` that no `]` closes written `[[]`. fnmatch takes
    such a one literally, but only after a search to the end: a run costs the square of its length."""
    start = pattern.find("[")
    while start != -1:
        first = start + 1
        first += pattern.startswith("!", first)
        first += pattern.startswith("]", first)  # a `]` in the first place is in the set
        end = pattern.find("]", first)
        if end == -1:  # then no later `[` is closed either
            return pattern[:start] + pattern[start:].replace("[", "[[]")
        start = pattern.find("[", end + 1)
    return pattern


@functools.lru_cache(maxsize=1024)  # one component is matched against thousands of names
def _closed_readings(part: str) -> tuple[str, ...]:
    return tuple(_closed(reading) for reading in _readings(part))


def _matches(name: str, part: str) -> bool:
    """Whether the glob component `part` matches `name` in one of its readings (`_readings`). One
    with no glob character has only itself as a reading, and matches only that name."""
    if GLOB_CHARS.isdisjoint(part):
        return name == part
    return any(fnmatch.fnmatchcase(name, reading) for reading in _closed_readings(part))


def _glob_in_own(word: str, base: str, zone: _Zone) -> bool:
    """Whether a glob, read from `base`, stays in one of the zone's own scratch folders: it has no
    `..`, and the folders before its first glob component are inside one (`_in_own`), or are one
    whose kept names (`subagents`) that component cannot match."""
    if not zone.own or UP_PATH.search(word):
        return False
    parts = _glob_parts(word, base)
    at = next((i for i, part in enumerate(parts) if GLOB_CHARS.intersection(part)), len(parts))
    if at == len(parts):
        return False
    prefix = _resolve(os.path.join(*parts[:at]), os.sep)
    for own in zone.own:
        if prefix == own.folder:
            return not _matches_any(own.kept, parts[at])
    return _in_own(prefix, zone)


def _glob_hits(word: str, base: str, zone: _Zone, roots: Sequence[tuple[str, ...]]) -> bool:
    """`_glob_reaches`, or one that can match a sibling of a zone file (`_glob_reaches_sibling`),
    but not for a glob that stays in an own scratch folder (`_glob_in_own`); or a place its walk
    leads to is in the zone (`_places_hit`)."""
    reaches = _glob_reaches(word, base, roots) or _glob_reaches_sibling(word, base, zone)
    if reaches and not _glob_in_own(word, base, zone):
        return True
    return _places_hit(_walked_places(word, base, zone), zone)


def _climbed(word: str) -> str:
    """A glob word with each component that can match `..` read as `..`: bash before 5.2 matches
    it with `.*`, so `.*/.claude` in `~/proj` is `~/.claude`. Only a component that starts with a
    literal dot can, as only such a glob matches a name that starts with one."""
    return "/".join(
        ".." if part.startswith(".") and _climbs(part) else part for part in word.split("/")
    )


def _climbs(part: str) -> bool:
    return bool(GLOB_CHARS.intersection(part)) and _matches("..", part)


def _climbing_hits(word: str, base: str, zone: _Zone) -> bool:
    """Whether a glob word that is written, as it climbs (`_climbed`), reaches the zone
    (`_glob_hits`), for a zone with `writes_inside`."""
    climbed = _climbed(word)
    roots = [root.parts for root in zone.roots]
    return zone.writes_inside and climbed != word and _glob_hits(climbed, base, zone, roots)


def _glob_reaches_sibling(word: str, base: str, zone: _Zone) -> bool:
    """Whether a glob word can match a sibling of a zone file (`~/.claude.json.*`), or a path
    inside one: its folder parts match the file's folder and the next part can start with the
    file's name and a dot (`_can_start_with`)."""
    return _parts_reach_sibling(_glob_parts(word, base), zone)


def _parts_reach_sibling(pattern: Sequence[str], zone: _Zone) -> bool:
    """`_glob_reaches_sibling` of a glob's components."""
    for file, folder in zip(zone.siblings, _real(zone).holders, strict=True):
        if (
            len(pattern) > len(folder)
            and all(_matches(name, part) for name, part in zip(folder, pattern, strict=False))
            and any(
                _can_start_with(reading, f"{file.name}.")
                for reading in _readings(pattern[len(folder)])
            )
        ):
            return True
    return False


def _glob_units(pattern: str) -> list[str]:
    """The units of a glob (GLOB_UNIT). No class closes after the last `]`, so none is looked for
    there: each `[` of an open run would cost a search to the end."""
    end = pattern.rfind("]") + 1
    return GLOB_UNIT.findall(pattern[:end]) + UNIT_OUTSIDE_A_CLASS.findall(pattern[end:])


def _can_start_with(pattern: str, prefix: str) -> bool:
    """Whether some name that starts with `prefix` matches the glob `pattern` (read as fnmatch
    reads it: a leading `*` can match a dot)."""
    units = _glob_units(pattern)

    @functools.cache
    def extends(at: int, done: int) -> bool:
        if done == len(prefix):
            return True
        if at == len(units):
            return False
        unit = units[at]
        if unit == "*":
            return extends(at + 1, done) or extends(at, done + 1)
        char = prefix[done]
        if len(unit) == 2 and unit[0] == "\\":  # an escaped character is itself
            matched = char == unit[1]
        else:
            matched = unit == "?" or fnmatch.fnmatchcase(char, unit)
        return matched and extends(at + 1, done + 1)

    return extends(0, 0)


def _zones(store: Path) -> tuple[_Zone, ...]:
    """The places a restricted session may not write, in the order a refusal names them: the
    user folder last, so a settings or plugins refusal names its own zone."""
    return (
        _store_zone(store),
        _config_zone(),
        _settings_zone(),
        _codex_settings_zone(),
        _codex_managed_zone(),
        _plugins_zone(),
        _claude_folder_zone(),
    )


def _glob_parts(word: str, base: str) -> tuple[str, ...]:
    """The components of a glob word read from `base`, `~` and variables expanded."""
    return Path(
        os.path.normpath(os.path.join(base, os.path.expandvars(os.path.expanduser(word))))
    ).parts


def _glob_reaches(word: str, cwd: str, roots: Sequence[tuple[str, ...]]) -> bool:
    """Whether a glob word can match a root, one of its parents, or a path inside it."""
    return _parts_reach(_glob_parts(word, cwd), roots)


def _parts_reach(pattern: Sequence[str], roots: Iterable[tuple[str, ...]]) -> bool:
    """`_glob_reaches` of a glob's components, the last ones first: most paths differ from a root
    there and share the start."""
    for root in roots:
        depth = min(len(pattern), len(root))
        if all(_matches(root[i], pattern[i]) for i in reversed(range(depth))):
            return True
    return False


def _without_classes(part: str) -> str:
    """The glob component without its classes (CHARACTER_CLASS), looked for up to the last `]`
    only, as in `_glob_units`."""
    end = part.rfind("]") + 1
    return CHARACTER_CLASS.sub("", part[:end]) + part[end:]


def _has_no_literal(part: str) -> bool:
    """Whether a glob component is only `*`, `?` and `[...]` classes: it can match almost any name.
    A class of one character (`[w]`) matches only that character, so it is a literal."""
    return set(_without_classes(ONE_CHARACTER_CLASS.sub(r"\1", part))) <= {"*", "?"}


def _matches_any(names: Iterable[str], part: str) -> bool:
    return any(_matches(name, part) for name in names)


def _part_names_zone(
    parts: Sequence[str], index: int, zone: _Zone, *, in_body: bool, parent_named: bool
) -> bool:
    """Whether component `index` can be the zone's own folder. A bare `*` can be any
    directory, so it counts only when the next component can be one of its entries
    (`*/.git/HEAD`, `*/systems/...`), not for `rm -rf *`, `*/node_modules` or `*/*.py`. In a
    heredoc body a component with no literal character (`[a-z]*`, `?*`) is as loose as a bare `*`
    and is read the same way. A zone named by a common word (`coven`) counts a component that can
    be its name only when the text also names the folder that holds it, or an entry follows
    (a bare `*` as that entry: `_rooted_folder_may_hold`)."""

    def bare(component: str) -> bool:
        return _has_no_literal(component) if in_body else set(component) == {"*"}

    part = parts[index]
    entry_next = any(
        _matches_any(zone.entries, after)
        and (not bare(after) or parent_named or _rooted_folder_may_hold(parts[:index], zone))
        for after in parts[index + 1 : index + 2]
    )
    if bare(part):
        return entry_next
    return _matches_any(zone.globs, part) and (parent_named or entry_next)


def _rooted_folder_may_hold(before: Sequence[str], zone: _Zone) -> bool:
    """Whether the components before the zone's name allow a bare `*` after it to be one of its
    entries, when nothing names the holding folder. A folder written from `/` (`/etc`) has to be
    the component right before (`etc/codex/*`, `*/codex/*`): `codex/*` is a project's own folder.
    A zone held by a plain name has no such condition."""
    rooted = [os.path.basename(parent) for parent in zone.parents if os.path.isabs(parent)]
    return not rooted or any(
        _matches(name, component) for name in rooted for component in before[-1:]
    )


def _names_parent(words: Iterable[str], zone: _Zone) -> bool:
    """Whether some word of the text can name a folder that holds the zone (`~/.config`), or the
    words can climb to one written from `/` (`_climbs_to`)."""
    words = tuple(words)
    return any(_may_name_folder(word, parent) for word in words for parent in zone.parents) or any(
        _climbs_to(words, parent) for parent in zone.parents if os.path.isabs(parent)
    )


def _climbs_to(words: Sequence[str], folder: str) -> bool:
    """Whether a relative word goes up with `..` while the text names a path below the folder,
    where it can go up from (`cd /etc/ssl && rm ../codex/*`, `env -C /etc/ssl ...`). Only the
    start of such a path that has as many parts as the folder is compared with it: every folder
    above a deep path, spelled out, costs time with the square of its depth."""
    paths = [path for word in words for path in _word_paths(word)]
    goes_up = any(".." in path.split("/") for path in paths if not path.startswith(("/", "~", "$")))
    if not goes_up:
        return False
    depth = len(Path(folder).parts)
    named = (Path(os.path.normpath(path)).parts for path in paths if os.path.isabs(path))
    return any(
        len(parts) > depth and _matches(folder, str(Path(*parts[:depth]))) for parts in named
    )


def _may_name_folder(word: str, folder: str) -> bool:
    """Whether a word can name a holding folder: a name by any component of the word, a folder
    written from `/` (`/etc`) only by that path (`cd /etc`, `--chdir=/etc`, not `codex/etc`)."""
    if os.path.isabs(folder):
        return any(
            os.path.isabs(path) and _matches(folder, os.path.normpath(path))
            for path in _word_paths(word)
        )
    return any(_matches(folder, part) for part in word.split("/") if part)


def _relative_glob_names_zone(
    words: Sequence[str], zone: _Zone, *, in_body: bool = False, beside: Sequence[str] = ()
) -> bool:
    """A relative glob, or for a zone with a holding folder a plain name, with a component that
    can be the zone's own folder: after a `cd` (or `env -C`, `git -C`, `find`) the session cwd no
    longer tells where a relative path points. For a holding folder written from `/`, a word is
    also read as where it ends up (`etc/ssl/../codex` is `etc/codex`). The holding folder may be
    named `beside` the words, by others of the text."""
    parent_named = not zone.parents or _names_parent((*words, *beside), zone)
    rooted = any(os.path.isabs(parent) for parent in zone.parents)
    for word in words:
        if word.startswith(("/", "~", "$")):
            continue
        if not zone.parents and not GLOB_CHARS.intersection(word):
            continue
        spellings = (word, os.path.normpath(word)) if rooted else (word,)
        if any(
            _part_names_zone(parts, index, zone, in_body=in_body, parent_named=parent_named)
            for parts in (
                [part for part in spelling.split("/") if part not in ("", ".", "..")]
                for spelling in spellings
            )
            for index in range(len(parts))
        ):
            return True
    return False


def _words_of(text: str) -> list[str]:
    return [word for word in SHELL_SPLIT.split(_unquoted(text)) if word]


def _body_words(body: str) -> list[str]:
    """The words of a heredoc body, quotes dropped first (`co''ven-m*` is `coven-m*`), a regex class
    escape (`\\w \\W \\d \\D \\s \\S`) read as the `?` it can match."""
    return _words_of(CLASS_ESCAPE.sub("?", body))


def _reads_body_as_text(reader: str | None) -> bool:
    """Whether a command (named by its first word) reads a heredoc body as a script or text, not
    as shell commands: a listed interpreter, by basename. A reader the guard cannot name is not."""
    if reader is None:
        return False
    name = _basename(reader)
    return name in READS_BODIES_AS_TEXT or bool(PYTHON_NAME.fullmatch(name))


def _keeps_quotes_literal(words: Sequence[_ShellWord]) -> bool:
    """Whether one simple command takes its quoted words as data, never as a glob it expands or
    code it runs: a GLOB_LITERAL_COMMANDS command by its plain name, `find` with no action and
    no word that may expand to one (`-e{xec,xec}`), `sed` whose scripts run nothing
    (`_sed_prints_only`), and `rg` with no command option and no brace."""
    name, args = words[0].value, words[1:]
    raws = [word.raw for word in args]
    if name == "find":
        return not (
            _may_expand(args)
            or any(_unquoted(raw).startswith(FIND_ACTION_PREFIXES) for raw in raws)
        )
    if name == "sed":
        return _sed_prints_only(args)
    if name == "rg":
        return not any(raw.startswith(("--pre", "--hostname")) or "{" in raw for raw in raws)
    return name in GLOB_LITERAL_COMMANDS


def _sed_scripts(args: Sequence[_ShellWord]) -> list[str] | None:
    """The scripts of a GNU sed command: each `-e` or `--expression` value, or else its first
    operand. None when one may be another: a word that may expand, an `-f` script file, an
    option SED_FLAG_LETTERS or SED_LONG_FLAGS does not list, or an `-e` after the first operand
    (with POSIXLY_CORRECT set, sed reads it as a file and the operand as the script)."""
    scripts: list[str] = []
    operands: list[str] = []
    words = iter(args)
    for word in words:
        value = word.value
        if value is None:
            return None
        if value == "--":
            rest = [each.value for each in words]
            if any(each is None for each in rest):
                return None
            operands += [each for each in rest if each is not None]
            break
        if value == "-" or not value.startswith("-"):
            operands.append(value)
            continue
        script = _sed_option_script(value, words)
        if script is None:
            return None
        if script:
            if operands:
                return None
            scripts.append(script[0])
    return scripts or operands[:1] or None


def _sed_option_script(value: str, words: Iterator[_ShellWord]) -> list[str] | None:
    """The script an option word of sed gives (`-e x`, `-nex`, `--expression=x`): one, none for
    a flag, None for an option `_sed_scripts` does not take. Takes the next word when the
    script is in it."""
    if value.startswith("--"):
        name, equals, attached = value[2:].partition("=")
        if name == "expression":
            return [attached] if equals else _next_value(words)
        return [] if name in SED_LONG_FLAGS and not equals else None
    for at, letter in enumerate(value[1:], start=1):
        if letter == "e":
            attached = value[at + 1 :]
            return [attached] if attached else _next_value(words)
        if letter == "i":
            return []  # the rest of the word is the backup suffix
        if letter not in SED_FLAG_LETTERS:
            return None
    return []


def _next_value(words: Iterator[_ShellWord]) -> list[str] | None:
    word = next(words, None)
    return None if word is None or word.value is None else [word.value]


class _SedRuns(Exception):
    """A sed script may run a command or write a file, or it cannot be read."""


class _SedScript:
    """A reader of one GNU sed script, its `-e` parts joined by newlines as sed joins them.

    Where sed versions may read a regex apart (does `[/]` end at the `/`? does a backslash
    escape inside `[...]`?), `brackets` and `bracket_escapes` pick one reading; a script counts
    as printing only when every reading finds nothing that runs (`_sed_runs_nothing`)."""

    def __init__(self, text: str, *, brackets: bool, bracket_escapes: bool) -> None:
        self.text = text
        self.at = 0
        self.brackets = brackets
        self.bracket_escapes = bracket_escapes

    def peek(self) -> str:
        return self.text[self.at : self.at + 1]

    def take(self) -> str:
        char = self.peek()
        self.at += len(char)
        return char

    def skip(self, chars: str) -> None:
        while self.peek() and self.peek() in chars:
            self.at += 1

    def digits(self) -> bool:
        start = self.at
        while self.peek().isdigit():
            self.at += 1
        return self.at > start

    def text_to_line_end(self) -> None:
        """The text of `a`, `i` or `c`: up to a newline no backslash escapes."""
        while self.peek() and self.peek() != "\n":
            if self.take() == "\\":
                self.take()

    def to_newline(self) -> None:
        """A comment or a file name: up to the next newline, whatever comes before it."""
        while self.peek() and self.peek() != "\n":
            self.at += 1

    def delimited(self, delimiter: str, *, regex: bool = False) -> None:
        """A regex or a replacement: up to `delimiter`, a backslash escaping the next character
        and, in a regex read with `brackets`, a `[...]` holding it; an unescaped newline or the
        end of the script is an error in sed."""
        while (char := self.take()) != delimiter:
            if char in ("", "\n"):
                raise _SedRuns
            if char == "\\" and not self.take():
                raise _SedRuns
            if char == "[" and regex and self.brackets:
                self.bracket()

    def bracket(self) -> None:
        """The rest of a `[...]` after its `[`: a first `]` (after an optional `^`) is literal,
        and `[:x:]`, `[.x.]`, `[=x=]` nest."""
        if self.peek() == "^":
            self.take()
        if self.peek() == "]":
            self.take()
        while (char := self.take()) != "]":
            if char in ("", "\n"):
                raise _SedRuns
            if char == "\\" and self.bracket_escapes and not self.take():
                raise _SedRuns
            if char == "[" and self.peek() in (":", ".", "="):
                end = self.take() + "]"
                close = self.text.find(end, self.at)
                if close == -1 or "\n" in self.text[self.at : close]:
                    raise _SedRuns
                self.at = close + len(end)

    def label(self) -> None:
        """A label: read to its shortest end (a blank, `;`, `}`), so whatever sed may read as
        commands after it is read as commands here too."""
        while self.peek() and self.peek() not in " \t\n;}":
            self.at += 1

    def end_of_command(self) -> None:
        self.skip(" \t")
        if self.peek() not in SED_COMMAND_ENDS:
            raise _SedRuns

    def address(self) -> bool:
        """One address (`3`, `0~4`, `$`, `/re/I`, `\\%re%`); False when none is here."""
        char = self.peek()
        if char.isdigit():
            self.digits()
            if self.peek() == "~":
                self.take()
                self.digits()
            return True
        if char == "$":
            self.take()
            return True
        if char not in ("/", "\\"):
            return False
        self.take()
        delimiter = self.take() if char == "\\" else "/"
        if delimiter in ("", "\n", "\\"):
            raise _SedRuns
        self.delimited(delimiter, regex=True)
        self.skip("IM")
        return True

    def addresses(self) -> None:
        if not self.address() or self.peek() != ",":
            return
        self.take()
        self.skip(" \t")
        if self.peek() in ("+", "~"):
            self.take()
            if not self.digits():
                raise _SedRuns
        elif not self.address():
            raise _SedRuns

    def command(self) -> None:
        letter = self.take()
        if letter in SED_BARE_COMMANDS:
            self.end_of_command()
        elif letter == "{":
            pass
        elif letter in SED_NUMBER_COMMANDS:
            self.skip(" \t")
            self.digits()
            self.end_of_command()
        elif letter in SED_TEXT_COMMANDS:
            self.text_to_line_end()
        elif letter in SED_FILE_COMMANDS:
            self.to_newline()
        elif letter in SED_LABEL_COMMANDS:
            self.skip(" \t")
            self.label()
            self.end_of_command()
        elif letter in ("s", "y"):
            delimiter = self.take()
            if delimiter in ("", "\n", "\\"):
                raise _SedRuns
            self.delimited(delimiter, regex=letter == "s")
            self.delimited(delimiter)
            if letter == "s":
                self.skip("".join(SED_SUBSTITUTE_FLAGS))
            self.end_of_command()
        else:
            raise _SedRuns

    def read(self) -> None:
        while True:
            self.skip(" \t\n;")
            if not self.peek():
                return
            if self.peek() == "#":
                self.to_newline()
                continue
            self.addresses()
            self.skip(" \t")
            while self.peek() == "!":
                self.take()
                self.skip(" \t")
            self.command()


def _sed_runs_nothing(script: str) -> bool:
    """Whether a GNU sed script, read whole, has no `e`, `w` or `W` command, no `e` or `w` flag
    of `s`, and only commands the reader knows: it may only print. It must hold in each way a
    sed may read a regex (`_SedScript`); anything it cannot read counts as one that may run."""
    readings = ((False, False), (True, False), (True, True))
    try:
        for brackets, bracket_escapes in readings:
            _SedScript(script, brackets=brackets, bracket_escapes=bracket_escapes).read()
    except _SedRuns:
        return False
    return True


def _sed_prints_only(args: Sequence[_ShellWord]) -> bool:
    """Whether a sed command, by its arguments, only prints: its scripts can be told
    (`_sed_scripts`) and, read whole, run nothing and write no file (`_sed_runs_nothing`)."""
    scripts = _sed_scripts(args)
    return scripts is not None and _sed_runs_nothing("\n".join(scripts))


def _quotes_stay_literal(command: str) -> bool:
    """Whether every command on the line takes its quoted words as data (`_keeps_quotes_literal`),
    so a glob character in quotes is literal to the end. Not when the scanner cannot follow the
    line (shell_words.simple_commands)."""
    commands: list[_SimpleCommand] | None = _shell_words().simple_commands(command)
    if commands is None:
        return False
    return all(_keeps_quotes_literal(each.words) for each in commands if each.words)


def _globbing_code(bash: Bash) -> str:
    """A Bash call's code text as its glob checks read it: a glob character the shell keeps
    literal (in quotes, after a backslash) is masked (shell_words.without_quoted_globs), so `ls
    '.*'` names no folder. The mask is read from the command as written, since the code text
    blanks a heredoc body newlines and all, which hides where the body ends, and copied onto the
    code text, which has the same length. Only on a line of plain data commands
    (`_quotes_stay_literal`): where a command may run a quoted word or read it as a glob
    (`bash -c '...'`, `python3 -c "glob.glob(...)"`, `xargs`, `git rm '...'`, `for d in '...'`),
    it is read as a glob as ever. Nor on a line with an unquoted `$` (without_quoted_globs gives
    up there), which may hand a quoted word back to the shell unquoted (`d='.c*'; ls $d`)."""
    if not _quotes_stay_literal(bash.command):
        return bash.code
    masked: str = _shell_words().without_quoted_globs(bash.command)
    mark: str = _shell_words().LITERAL_GLOB_MARK
    return "".join(
        mark if now != was and kept == was else kept
        for was, now, kept in zip(bash.command, masked, bash.code, strict=True)
    )


def _text_bodies(command: str) -> _Bodies | None:
    """The heredoc bodies of a line when every command that reads one reads it as text
    (`_reads_body_as_text`) and no word on the rest of the line is a shell reader; None
    otherwise, or when the scanner cannot follow the line (shell_words.heredoc_bodies). A line
    with no heredoc gives the line and no bodies."""
    found: _Bodies | None = _shell_words().heredoc_bodies(command)
    if found is None or not all(_reads_body_as_text(reader) for reader in found.readers):
        return None
    if SHELL_READERS.intersection(_basename(word) for word in _words_of(found.rest)):
        return None
    return found


def _plain_bodies(found: _Bodies) -> bool:
    """Whether no heredoc body may expand a relative glob of its own: each is copied (`cat`,
    `tee`) or read by python or node, by name or by a path in TRUSTED_READER_FOLDERS, with no glob call
    in any body (GLOB_CALLS)."""
    globbing = any(call in body for body in found.bodies for call in GLOB_CALLS)
    names = [
        _basename(reader)
        if reader is not None and ("/" not in reader or reader.startswith(TRUSTED_READER_FOLDERS))
        else None
        for reader in found.readers
    ]
    return all(
        name in BODY_COPIERS
        or (not globbing and name is not None and (name == "node" or PYTHON_NAME.fullmatch(name)))
        for name in names
    )


def _shell_glob_words(command: str) -> list[str]:
    """The words of a Bash command's glob text that the shell may expand from the working
    folder: all of them, but in a heredoc body that is copied, or read by python or node with no
    glob call (`_plain_bodies`), only a word that starts at a fixed place (`/`, `~`, `$`). A
    relative regex in a script (`r'(a).*'`) is not a shell glob; the body's relative words are
    read after a `cd` by `_bash_glob_names_zone`."""
    found = _text_bodies(command)
    if found is None or not _plain_bodies(found):
        return _words_of(command)
    fixed = [
        word
        for body in found.bodies
        for word in _body_words(body)
        if word.startswith(("/", "~", "$"))
    ]
    return [*_words_of(found.rest), *fixed]


def _bash_glob_names_zone(command: str, zone: _Zone) -> bool:
    """`_relative_glob_names_zone` for a Bash command's glob text (`_globbing_code`), with a
    narrower reading of a grep pattern and of a heredoc body.

    A pattern word of `grep`, `egrep`, `fgrep`, `rg` or `git grep` is blanked first
    (shell_words.without_patterns): the command searches with it, so `[A-Za-z]*` in it is a
    regex. Only the pattern: a file operand, an unquoted glob (`grep c* a.txt`, which the shell
    expands) and a pattern the scanner cannot read (`"$(...)"`) are read as ever. This check is
    the only one that blanks them: the name checks in `_text_reaches` read the whole text.

    The leniency for a body is an allowlist: only when every command that reads one is python,
    node, perl, ruby, ssh, or cat or tee (which copy it to a file for one of them to run later;
    READS_BODIES_AS_TEXT). Its body is a script, a remote command or file content, so a regex in
    it (`[A-Za-z_]*`, `\\w*`) is no shell glob: a component with no literal character counts
    only as a bare `*` does, and one with a literal (`c*-memory`, `[c]*`: a class of one
    character is a literal) counts as ever. The body is read with its quotes dropped, as the
    shell would, and `\\w \\W \\d \\D \\s \\S` read as `?`.

    A real shell glob can still get into a body through a program that runs what it is given
    (`os.system` in a python body), or through a file copied by `cat` or `tee` and run by a name
    SHELL_READERS does not list (`ash`, `./x`). Such a pass reaches no further than a bare `*`
    does outside a body.

    Everything else is read as ever: a body read by any other command or by one the guard cannot
    name, a line with one of the SHELL_READERS names as a word, a pipe, an unquoted heredoc, or
    anything the scanner cannot follow (shell_words.heredoc_bodies)."""
    blanked = _without_patterns(command)
    found = _text_bodies(blanked)
    if found is None:
        return _relative_glob_names_zone(_words_of(blanked), zone)
    body_words = [word for body in found.bodies for word in _body_words(body)]
    return _relative_glob_names_zone(_words_of(found.rest), zone) or _relative_glob_names_zone(
        body_words, zone, in_body=True
    )


def _names_token(text: str, names: Iterable[str]) -> bool:
    """Whether one of `names` is in `text` with no name character right before or after it."""
    return any(
        re.search(f"(?<![{NAME_CHARS}]){re.escape(name)}(?![{NAME_CHARS}])", text) for name in names
    )


def _default_value(name: str) -> str:
    """What a variable holds when the command sets it itself: the usual place, and for the plugin
    root a folder under the plugins folder, which it is whatever the hook's own value."""
    home = Path.home()
    return {
        "HOME": str(home),
        "CLAUDE_CONFIG_DIR": str(home / CLAUDE_FOLDER),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "CLAUDE_PLUGIN_ROOT": str(claude_dir().joinpath(PLUGINS_FOLDER, *PLUGIN_ROOT_DEFAULT)),
        "CODEX_HOME": str(home / CODEX_FOLDER),
    }[name]


def _expanded(text: str, *, default: bool) -> str:
    """`text` with the zone variables written out, plain, quoted or braced (`${NAME:-word}` too),
    from the hook's environment or from their defaults."""

    def value(match: re.Match[str]) -> str:
        name = match[1] or match[3]
        found = _default_value(name) if default else os.environ.get(name, "")
        return found or match[2] or ""

    return ZONE_VARIABLE.sub(value, text)


def _expansions(text: str, glob_text: str) -> list[tuple[str, str]]:
    """The text as written and with its brace expansions written out (`_brace_expanded`), each
    as it is and with its zone variables expanded each way, each with its glob text expanded the
    same way: the check reads them all, since the command may run under other values than the
    hook sees."""
    sources = [(text, glob_text)]
    braced, braced_glob = _brace_expanded(text), _brace_expanded(glob_text)
    if braced is not None and braced_glob is not None:
        sources.append((braced, braced_glob))
    pairs = [
        pair
        for plain, globbing in sources
        for pair in (
            (plain, globbing),
            (_expanded(plain, default=False), _expanded(globbing, default=False)),
            (_expanded(plain, default=True), _expanded(globbing, default=True)),
        )
    ]
    return list(dict.fromkeys(pairs))


def _operands(args: Sequence[str]) -> list[str]:
    """The words that are not options: everything after `--`, and a lone `-` (standard input or
    output, an operand to every command)."""
    found: list[str] = []
    options = True
    for word in args:
        if options and word == "--":
            options = False
        elif not options or not word.startswith("-") or word == "-":
            found.append(word)
    return found


def _without_redirects(words: Sequence[str]) -> list[str]:
    """A command's words but its redirects (REDIRECT_WORD), and the file of one whose operator
    stands alone (`2> /dev/null`)."""
    return [words[index] for index in _outside_redirects(words)]


def _outside_redirects(words: Sequence[str]) -> list[int]:
    """The indices of `_without_redirects`."""
    found: list[int] = []
    redirected = False
    for index, word in enumerate(words):
        if redirected:
            redirected = False
        elif match := REDIRECT_WORD.fullmatch(word):
            redirected = not match[1]
        else:
            found.append(index)
    return found


def _target_directory(args: Sequence[str]) -> list[str]:
    """The folder given as `-t DIR`, `-tDIR`, `--target-directory DIR` or `=DIR`."""
    for index, word in enumerate(args):
        match = TARGET_DIRECTORY.fullmatch(word)
        if match:
            return [match[1]] if match[1] else list(args[index + 1 : index + 2])
    return []


def _option_folders(args: Sequence[str], short: str, long: str | None = None) -> list[str]:
    """The folders of tar's `-C DIR` and unzip's `-d DIR`: the option alone, glued to its folder,
    or a letter in a cluster (`-xCf DIR file`: the words after it), and `--directory`."""
    found: list[str] = []
    for index, word in enumerate(args):
        if long and word.startswith(long + "="):
            found.append(word.partition("=")[2])
        elif long and word == long:
            found += args[index + 1 : index + 2]
        elif word.startswith("-") and not word.startswith("--") and short in word[1:]:
            glued = word.partition(short)[2]
            found += [glued] if glued else []
            found += [] if glued and not glued.isalpha() else args[index + 1 : index + 3]
        elif index == 0 and not word.startswith("-") and short in word and word.isalpha():
            found += args[index + 1 : index + 3]  # tar's old style: `tar xCf DIR file`
    return found


def _unpacks_here(args: Sequence[str], short: str, long: str) -> list[str]:
    """`["."]` when an archive command unpacks into the current folder: tar with its extract
    option, unzip unless it only lists, prints or tests (`-l`, `-p`, `-t`, `-v`, `-z`)."""
    letters = "".join(word[1:] for word in args if word.startswith("-") and word[:2] != "--")
    if long == "":
        return [] if set(letters) & set("lptvz") else ["."]
    old_style = bool(args) and not args[0].startswith("-") and short in args[0]
    return ["."] if short in letters or long in args or old_style else []


def _find_targets(args: Sequence[str]) -> list[str]:
    """The places `find` starts from, when it deletes or runs something."""
    if not FIND_ACTIONS.intersection(args):
        return []
    start = next((i for i, word in enumerate(args) if word[:1] in "-(!"), len(args))
    return list(args[:start])


def _replaced_operands(words: Sequence[str], index: int) -> list[str]:
    """The words a command at `index` changes in themselves: what it deletes, moves, links or
    changes the mode of, and where a `find` that acts starts."""
    name, args = _basename(words[index]), words[index + 1 :]
    if name in CHANGES_OPERANDS:
        return [*_operands(args), *_target_directory(args)]
    return _find_targets(args) if name == "find" else []


def _command_targets(words: Sequence[str], index: int, plain: Sequence[int]) -> list[str]:
    """The words a command at `index` changes or replaces: what it deletes, moves, links or
    changes the mode of (`_replaced_operands`), the destination of a copy, the folder an archive
    unpacks into. A destination is told by its place, so the words are read without the redirects too:
    with their quotes dropped, one may be a name as well (`'>x'`). `plain` is `_outside_redirects` of
    the words: asked for each command of a crowd, it would be quadratic."""
    name = _basename(words[index])
    if name not in CHANGES_FILES:
        return []
    if name in CHANGES_OPERANDS or name == "find":
        return _replaced_operands(words, index)
    args = tuple(words[index + 1 :])
    behind = plain[bisect.bisect_right(plain, index) :]
    readings = dict.fromkeys((args, tuple(words[at] for at in behind)))
    return [target for each in readings for target in _destinations(name, each)]


def _destinations(name: str, args: Sequence[str]) -> list[str]:
    """Where a copy or an archive command `name` with the words `args` writes."""
    if name in CHANGES_DESTINATION:
        return _target_directory(args) or _operands(args)[-1:]
    if name == "tar":
        return _option_folders(args, "C", "--directory") or _unpacks_here(args, "x", "--extract")
    if name == "unzip":
        return _option_folders(args, "d") or _unpacks_here(args, "", "")
    return []


def _redirect_targets(words: Sequence[str]) -> list[str]:
    """The files a simple command's output redirections write."""
    found: list[str] = []
    for index, word in enumerate(words):
        match = OUTPUT_REDIRECT.fullmatch(word)
        if match is None:
            continue
        target = match[1] or "".join(words[index + 1 : index + 2])
        if target and not target.startswith("&"):
            found.append(target)
    return found


class _Step(NamedTuple):
    """One simple command of a text: the words it changes or replaces, those it changes in
    themselves (`replaced`), the links it makes (`links`), all its words, and whether it moves the
    session to another folder (`folder` is where, None when that cannot be told). `bare` is
    whether its text held no quote or backslash, so that a word that reads as a redirect is one
    (`'>x'` is a name). `unread` is whether `folder` may be another one than the shell's
    (`_unread_cd`)."""

    targets: list[str]
    moves: bool = False
    folder: str | None = None
    replaced: tuple[str, ...] = ()
    links: tuple[str, ...] = ()
    words: tuple[str, ...] = ()
    bare: bool = True
    unread: bool = False


def _step(words: Sequence[str], *, bare: bool = True, cut: bool = False) -> _Step:
    own = _runs_own_cd(words)
    words = words[own:]
    targets = _redirect_targets(words)
    replaced: list[str] = []
    links: list[str] = []
    plain = _outside_redirects(words)
    for index in _runnable(words):
        targets += _command_targets(words, index, plain)
        replaced += _replaced_operands(words, index)
        if _basename(words[index]) == "ln":
            links += _operands(words[index + 1 :])
    found = _Step(
        targets, replaced=tuple(replaced), links=tuple(links), words=tuple(words), bare=bare
    )
    first = _basename(words[0]) if words else ""
    if first in CHANGE_DIR:
        operands = _cd_operands(found)
        return found._replace(
            moves=True,
            folder=operands[0] if operands else "~",
            unread=cut or own > 0 or _unread_cd(words[1:]),
        )
    # `popd`, or a `cd` further in (`(cd x; ...)`, `env -C`): the folder is not followed.
    return found._replace(moves=first == "popd" or bool(CHANGE_DIR.intersection(words)))


def _runs_own_cd(words: Sequence[str]) -> int:
    """How many words of OWN_COMMAND stand before a `cd`, `pushd` or `popd`: `command cd x` is a
    `cd`. 0 when none does."""
    at = next((at for at, word in enumerate(words) if word not in OWN_COMMAND), 0)
    return at if at and words[at] in {*CHANGE_DIR, "popd"} else 0


def _unread_cd(words: Sequence[str]) -> bool:
    """Whether bash and zsh read a word of a `cd` differently (`_unread_word`), by a number range or
    a `~name` the machine does not know. One with a parenthesis is cut there (`_write_targets`)."""
    homes = (HOME_NAME.match(word) for word in words)
    return any(home and _unknown_home(home[1]) for home in homes) or any(
        NUMBER_RANGE.search(word) for word in words
    )


def _write_targets(text: str) -> list[_Step]:
    """The simple commands of a text, in order, with what each changes or replaces: the operands
    of rm, mv, ln, chmod and the like, the destination of cp, install and rsync, the folder tar
    and unzip unpack into, a redirect's file, and what tee writes. A copy's source is only read.
    One that a parenthesis or a backtick ends may go on after it (`cd a(b)/c`)."""
    steps: list[_Step] = []
    end = -1
    for segment in COMMAND_SPLIT.split(text):
        end += 1 + len(segment)
        steps.append(
            _step(
                _split_env_strings(_unquoted(segment).split()),
                bare=not QUOTE_MARKS.intersection(segment),
                cut=text.startswith(("(", "`"), end),
            )
        )
    return steps


def _is_root_or_parent(path: str, zone: _Zone) -> bool:
    """Whether a resolved path is a root of the zone or a folder that holds one (`~`, `~/.claude`),
    or a `.claude` folder, which holds the settings files of its project."""
    for root, resolved in zip(zone.roots, _real(zone).roots, strict=True):
        for place in {str(root), resolved}:
            if path == place or place.startswith(path.rstrip(os.sep) + os.sep):
                return True
    parts = Path(path).parts
    return any(
        len(suffix) > 1 and parts[-len(suffix) + 1 :] == suffix[:-1] for suffix in zone.suffixes
    )


def _holder_names(zone: _Zone) -> set[str]:
    """The names of the folders that hold the zone, below the home folder: what a relative
    operand can name after a `cd` that moved the session somewhere unknown."""
    home = Path.home().parts
    names: set[str] = {suffix[0] for suffix in zone.suffixes}
    if zone.writes_inside:
        names.update(root.name for root in zone.roots)
    for root in zone.roots:
        parts = root.parts[:-1]
        names.update(parts[len(home) :] if parts[: len(home)] == home else parts[1:])
    return names


def _may_hold_zone(target: str, zone: _Zone) -> bool:
    """Whether a relative operand, after a `cd` to somewhere unknown, can be a folder that holds
    the zone: `.`, `..`, or a name or glob that can stand for one of its holders (`.claude`,
    `.c*`, `.*`), not a bare `*`. For a zone with `writes_inside` also one with a root's name
    further in (`me/.claude/x`), but for a value that is not relative (NOT_RELATIVE:
    `PY=/srv/app/.claude/x`), which is judged by its own place."""
    if not zone.unknown_folders:
        return False
    parts = [part for part in target.split("/") if part not in ("", ".", "..")]
    if not parts or _may_be_one_of(_holder_names(zone), parts[0], zone):
        return True
    if not zone.writes_inside or NOT_RELATIVE.match(target):
        return False
    roots = {root.name for root in zone.roots}
    return any(_may_be_one_of(roots, part, zone) for part in parts[1:])


def _may_be_one_of(names: Iterable[str], part: str, zone: _Zone) -> bool:
    """Whether a relative component, not a bare `*`, can be one of the names or a sibling of a zone
    file (`_names_sibling`)."""
    return not _has_no_literal(part) and (_matches_any(names, part) or _names_sibling(part, zone))


def _names_sibling(part: str, zone: _Zone) -> bool:
    """Whether a relative component that starts with a literal dot, as a sibling's name does,
    can name a sibling of a zone file (`.claude.json.*`, `.claude.json.bak`)."""
    return part.startswith(".") and any(
        _can_start_with(reading, f"{file.name}.")
        for file in zone.siblings
        for reading in _readings(part)
    )


class _Folders(NamedTuple):
    """The folder a text's `cd`s lead to (None: unknown) in two readings: `real` follows each link,
    `named` goes by the names, as a shell does (`cd link/..` is where the link is). `places` are the
    folders to judge a command from: both, or one when they are one place. After a `cd` the guard
    cannot read (`_Step.unread`) the second is unknown. An unknown `real` leaves both unknown."""

    real: str | None
    named: str | None
    places: tuple[str | None, ...]

    def after(
        self, step: _Step, follow: Callable[[str | None, str | None, _Lead], str | None]
    ) -> "_Folders":
        """The folders after a `cd` step, by `_after_cd` or `_after_pinned_cd`."""
        real = follow(self.real, step.folder, _resolve)
        if real is None:
            return UNKNOWN_FOLDERS
        named = None if step.unread else follow(self.named, step.folder, _by_name)
        # only a `..` parts the two, and `realpath` costs time with the depth of the folder
        parts = len(self.places) > 1 or UP_PATH.search(step.folder or "") is not None
        one_place = named is not None and (not parts or os.path.realpath(named) == real)
        return _Folders(real, named, (real,) if one_place else (real, named))


UNKNOWN_FOLDERS = _Folders(None, None, (None,))


def _starting(cwd: str) -> _Folders:
    return _Folders(cwd, cwd, (cwd,))


def _changes_zone_holder(text: str, cwd: str, zone: _Zone) -> bool:
    """Whether something in the text changes or replaces a root of the zone or a folder holding
    one, or for a zone with `writes_inside` names a path inside it (`_names_inside`) or writes a
    word the guard cannot pin that may name it (`_writes_unpinned`). The folder a relative word
    is read from follows the `cd`s of the text in two readings (`_Folders`); after one that cannot
    be followed (`cd "$X"`, `cd -`), a relative operand counts when it can name a holder, or by its
    name (`_writes_plain_name`, `_text_writes_plain_name`). Where the walk of the `cd`s ends
    elsewhere (`_walked_cd`), each step is judged from there too, and for a zone with
    `writes_inside` a relative word written in a folder reached by a process's own link counts. The
    text is read cut at the braces of a `${...}`, whose value may be empty or run a command, and
    with each in its word (`_text_readings`)."""
    if _steps_change_holder(_write_targets(text), cwd, zone):
        return True
    if _text_writes_plain_name(text, cwd, zone):
        return True
    if any(
        _steps_change_holder([_restored(step) for step in _write_targets(reading)], cwd, zone)
        for reading in _text_readings(text)
    ):
        return True
    return zone.writes_inside and _writes_unpinned(text, cwd, zone)


def _steps_change_holder(steps: Iterable[_Step], cwd: str, zone: _Zone) -> bool:
    """`_changes_zone_holder` of the simple commands of a text, which starts in the folder `cwd`."""
    follow = _after_pinned_cd if zone.writes_inside else _after_cd
    folders = _starting(cwd)
    walked = _Walked(cwd)
    for step in steps:
        if any(_step_reaches(step, folder, zone) for folder in folders.places):
            return True
        elsewhere = zone.walks and walked != _Walked(folders.real)
        if elsewhere and (
            _step_reaches(walked.step(step), walked.folder, zone)
            or _reaches_ahead(step, walked, zone)
        ):
            return True
        if zone.writes_inside and walked.by_process and _writes_relative([step]):
            return True
        if step.moves:
            folders = folders.after(step, follow)
            walked = _walked_cd(walked, step.folder, zone)
    return False


def _step_reaches(step: _Step, current: str | None, zone: _Zone) -> bool:
    """`_changes_zone_holder` of one simple command that runs in the folder `current`."""
    if any(_changes_holder(target, current, zone) for target in step.targets):
        return True
    if current is None and _writes_plain_name(step, zone):
        return True
    if zone.own and _changes_own(step, current, zone):
        return True
    if not zone.writes_inside:
        return False
    if any(_names_inside(word, current, zone) for word in step.words):
        return True
    if current and _creates_climbing(step, current, zone):
        return True
    return any(_through_alias(word, current, zone) for word in _step_writes(step))


def _writes_plain_name(step: _Step, zone: _Zone) -> bool:
    """Whether a step in a folder the text does not tell writes one of the zone's `plain_names`."""
    if not zone.plain_names or not zone.unknown_folders:
        return False
    written = (*step.targets, *_edited_in_place(step.words))
    return any(CURRENT_DOTS.sub("", word) in zone.plain_names for word in written)


def _text_writes_plain_name(text: str, cwd: str, zone: _Zone) -> bool:
    """Whether a step of the text, its `cd`s followed from `cwd`, writes one of the zone's
    `plain_names` (`_writes_plain_name`). Quotes are not read here, so no other word may count."""
    if not zone.plain_names or ">" not in text:
        return False
    folders = _starting(cwd)
    for step in _write_targets(_redirects_apart(text)):
        if None in folders.places and _writes_plain_name(step, zone):
            return True
        if step.moves:
            folders = folders.after(step, _after_cd)
    return False


def _edited_in_place(words: Sequence[str]) -> list[str]:
    """The operands of a `sed` that changes its files, its script among them."""
    at = next((at for at in _runnable(words) if _basename(words[at]) == "sed"), None)
    if at is None:
        return []
    args = words[at + 1 :]
    return _operands(args) if any(SED_IN_PLACE.match(word) for word in args) else []


class _Walked(NamedTuple):
    """Where the walk says the session is after the `cd`s of a text: its folder (None: unknown),
    the targets of `cd`s since then that may be more than one, which relative words go through,
    and whether it got there by a process's own link."""

    folder: str | None
    ahead: str = ""
    by_process: bool = False

    def word(self, word: str) -> str:
        """`word` as named from `folder`."""
        if not self.ahead or word.startswith(("/", "~", "-", "$")):
            return word
        return os.path.join(self.ahead, word)

    def step(self, step: _Step) -> _Step:
        """`step` with each of its relative words but the program's named from `folder`."""
        return step._replace(
            targets=[self.word(word) for word in step.targets],
            replaced=tuple(map(self.word, step.replaced)),
            links=tuple(map(self.word, step.links)),
            words=(*step.words[:1], *map(self.word, step.words[1:])),
        )


def _reaches_ahead(step: _Step, walked: _Walked, zone: _Zone) -> bool:
    """Whether a word of a step that runs behind a `cd` to more than one folder leads into the zone:
    named from the target, it is judged by each place it may lead to (`_places_hit`), and by a
    process's own link where that counts (`_counts_links`)."""
    folder = walked.folder
    if folder is None or not walked.ahead:
        return False
    return any(
        _places_hit(places, zone)
        or (_counts_links(zone) and any(place.by_process for place in places))
        for word in step.words[1:]
        for path in _word_paths(word)
        for places in [_walked_places(walked.word(path), folder, zone)]
    )


def _walked_cd(walked: _Walked, target: str | None, zone: _Zone) -> _Walked:
    """Where the walk says `cd target` leads: a folder when it has one place; a target kept for the
    words after it when it is a glob, or holds an expansion and may lead to a folder of
    PROCESS_PLACES (`/proc/$$`); else unknown. After an unknown folder, a target from `/` or `~` is
    followed again."""
    if target is None or target == "-":
        return _Walked(None)
    written = walked.word(_pinned(target, walked.folder))
    relative = not os.path.expandvars(os.path.expanduser(written)).startswith("/")
    if walked.folder is None and relative:
        return _Walked(None)
    folder = walked.folder or os.sep
    if relative and any(_inside(folder, top) for top in PROCESS_PLACES):
        written = os.path.join(folder, written)  # below it even an unknown first name is walked
    if GLOB_CHARS.intersection(written) and not _path_walk().EXPANSION.search(written):
        return walked._replace(folder=folder, ahead=written)
    places = _walked_places(written, folder, zone)
    by_process = (walked.by_process and relative) or any(place.by_process for place in places)
    paths = {place.path for place in places}
    path = next(iter(paths)) if len(paths) == 1 else ""
    if path and not _path_walk().PATTERN.search(path):
        return _Walked(path, by_process=by_process)
    if not by_process and any(_inside(place, top) for place in paths for top in PROCESS_PLACES):
        return _Walked(folder, ahead=written)
    return _Walked(None, by_process=by_process)


def _writes_unpinned(text: str, cwd: str, zone: _Zone) -> bool:
    """Whether a text writes a word the guard does not follow that may name the zone
    (`_may_name_zone`), or one whose leading current folder, written out (`_pinned`), is a holder
    of the zone or in it, or goes by such a `cd` to a write of a file (`_writes_files`), or writes a relative word after a
    `cd old new` (`_swaps_folder`). Its command substitutions and brace expansions stay in their
    words (`_glued_expansions`), and its heredoc bodies read as text or code are no commands of it
    (`_without_text_bodies`). Each way to read its process numbers counts (`_number_readings`)."""
    shell = _without_text_bodies(text, zone)
    return any(
        _steps_write_unpinned(
            [_restored(step) for step in _write_targets(_glued_expansions(reading))], cwd, zone
        )
        for reading in _number_readings(shell)
    )


def _steps_write_unpinned(steps: Sequence[_Step], cwd: str, zone: _Zone) -> bool:
    """`_writes_unpinned` of the simple commands of a text, which starts in the folder `cwd`."""
    folders = _starting(cwd)
    for index, step in enumerate(steps):
        if any(
            _unpinned_word(word, current, zone)
            for current in folders.places
            for word in _step_writes(step)
        ):
            return True
        if step.moves:
            if any(_unpinned_cd(step, current, zone) for current in folders.places) and (
                _writes_files(steps[index + 1 :])
            ):
                return True
            if _swaps_folder(step) and _writes_relative(steps[index + 1 :]):
                return True
            folders = folders.after(step, _after_pinned_cd)
    return False


def _unpinned_cd(step: _Step, current: str | None, zone: _Zone) -> bool:
    """Whether a `cd` step goes to a folder the guard does not follow that may name the zone."""
    if not step.folder:
        return False
    folder = _pinned(step.folder, current)
    return not _followed(folder) and _may_name_zone(folder, current, zone)


def _swaps_folder(step: _Step) -> bool:
    """Whether a step is a `cd` or `pushd` with two operands, its redirects none
    (`_cd_operands`: `cd x 2>/dev/null` has one): zsh's `cd old new` goes to the current
    folder with `old` replaced by `new`, an older bash to the first."""
    words = step.words
    return bool(words) and _basename(words[0]) in CHANGE_DIR and len(_cd_operands(step)) == 2


def _cd_operands(step: _Step) -> list[str]:
    """A `cd` step's operands, but its redirects (`_without_redirects`) when its text is `bare`:
    in a quoted text a word that reads as a redirect may be a quoted name."""
    words = step.words[1:]
    return _operands(_without_redirects(words) if step.bare else words)


def _writes_files(steps: Sequence[_Step]) -> bool:
    """Whether a step writes a file: a word it writes is no stream or terminal (DEV_WRITABLE)."""
    return any(word not in DEV_WRITABLE for step in steps for word in _step_writes(step))


def _writes_relative(steps: Sequence[_Step]) -> bool:
    """Whether a step writes a word relative to the folder it runs in (not from `/` or `~`)."""
    return any(not word.startswith(("/", "~")) for step in steps for word in _step_writes(step))


def _through_alias(word: str, current: str | None, zone: _Zone) -> bool:
    """Whether a written word goes, by its walk, by a process's own link or ends in /proc
    (`_walks_by_alias`), or, as written or as a real path, is in a folder of ALIAS_FOLDERS but
    for a stream or a terminal (DEV_WRITABLE): `/proc/self/cwd/x` is where the shell is."""
    base = current or os.sep
    if _walks_by_alias(word, base, zone):
        return True
    path = os.path.normpath(os.path.join(base, os.path.expanduser(word)))
    if path in DEV_WRITABLE:
        return False
    places = (path, _resolve(word, base))
    return any(_inside(place, folder) for place in places for folder in ALIAS_FOLDERS)


def _scanned_commands(text: str) -> list[_SimpleCommand] | None:
    """The simple commands of a text with its plain `$(...)` kept in their words
    (shell_words.simple_commands with `substitutions`); None when the scanner cannot follow it."""
    commands: list[_SimpleCommand] | None = _shell_words().simple_commands(text, substitutions=True)
    return commands


def _without_text_bodies(text: str, zone: _Zone) -> str:
    """`text` with the heredoc bodies blanked that a command in no pipe reads as text or code
    (`_reads_body_as_text`: python's, `cat`'s); as it is when the scanner cannot follow it. A
    piped one stays: `cat <<E | sh` runs its body."""
    commands = _scanned_commands(text)
    if commands is None:
        return text
    spans = [
        heredoc.body
        for each in commands
        if each.words and not each.in_pipeline
        if _reads_body_as_text(_program_name(each.words[0], zone))
        for heredoc in each.heredocs
    ]
    return _blank(text, spans)


def _step_writes(step: _Step) -> tuple[str, ...]:
    """The words a step changes, replaces or links."""
    return (*step.targets, *step.replaced, *step.links)


def _unpinned_word(word: str, current: str | None, zone: _Zone) -> bool:
    """Whether a written word the guard does not follow may name the zone (`_may_name_zone`),
    or its leading current folder, written out (`_pinned`), makes it a holder or a path in it."""
    pinned = _pinned(word, current)
    if not _followed(pinned):
        return _may_name_zone(pinned, current, zone)
    return pinned != word and _changes_holder(pinned, current, zone)


def _number_readings(text: str) -> list[str]:
    """`text` as written and, where a process number stands before a parenthesis or a brace (`$$(`,
    `$${`), with that number written out as digits, of the same length. In double quotes the shell
    starts no expansion there, but a reader that takes the second `$` for the start of one reads
    what follows, up to a `)` or `}`, as a part of one word. Outside quotes zsh does start one and
    bash does not, so the text as written stays too, and a caller judges both."""

    def written_out(found: re.Match[str]) -> str:
        number = found[0][0] == "$" and AFTER_NUMBER.match(text, found.end())
        return "0" * len(found[0]) if number else found[0]

    return list(dict.fromkeys((text, ESCAPE_OR_NUMBER.sub(written_out, text))))


def _glued_expansions(text: str, *, variables: bool = False) -> str:
    """`text` with its `$(...)`, backtick and `${...}` expansions and its brace expansions glued
    (GLUED): their blanks, separators, parentheses and braces as private characters, so that
    COMMAND_SPLIT and a split at blanks keep each in its word (`"$(dirname ~/x)/.claude"`). With
    `variables`, the `${...}` alone."""
    found: list[str] = []
    closers = {} if variables else _brace_closers(text)
    index = 0
    while index < len(text):
        skipped = variables and not text.startswith("${", index)
        end = index if skipped else _expansion_end(text, index, closers)
        found.append(text[index:end].translate(GLUED) if end > index else text[index])
        index = max(end, index + 1)
    return "".join(found)


def _text_readings(text: str) -> list[str]:
    """The readings of `text` by `_glued_expansions` that differ from it, each once."""
    if not GLUABLE.intersection(text):
        return []
    readings = [_glued_expansions(text, variables=True)] if "${" in text else []
    return [glued for glued in dict.fromkeys((*readings, _glued_expansions(text))) if glued != text]


def _expansion_end(text: str, index: int, closers: Mapping[int, int]) -> int:
    """Where an expansion of `_glued_expansions` that starts at `index` ends; `index` when none
    starts there. `closers` is `_brace_closers` of the text."""
    pairs = {"$(": ("(", ")"), "${": ("{", "}")}
    opener = text[index : index + 2]
    if opener in pairs:
        start, close = pairs[opener]
        depth = 0
        for at in range(index + 1, len(text)):
            depth += (text[at] == start) - (text[at] == close)
            if depth == 0:
                return at + 1
        return len(text)
    if text[index] == "`":
        close_at = text.find("`", index + 1)
        return len(text) if close_at < 0 else close_at + 1
    if index not in closers:
        return index
    group = text[index : closers[index] + 1]
    return index + len(group) if "," in group or ".." in group else index


def _brace_closers(text: str) -> dict[int, int]:
    """Where the brace that closes each `{` of `text` stands, nested braces counted, as
    shell_words.closing_brace tells it of one: none for a brace that a blank comes before."""
    closers: dict[int, int] = {}
    opened: list[int] = []
    for at, char in enumerate(text):
        if char.isspace():
            opened.clear()
        elif char == "{":
            opened.append(at)
        elif char == "}" and opened:
            closers[opened.pop()] = at
    return closers


def _brace_members(word: str) -> list[str] | None:
    """shell_words.brace_words: the words the shell makes of a word by its brace expansions
    (`a{b,c}d` is `abd acd`, `{1..3}` is `1 2 3`); `[word]` when it has none. None when the guard
    cannot tell them: more than shell_words.BRACE_MEMBERS, a range that holds an expansion, or a
    word that holds more than shell_words.BRACE_MEMBERS braces (minified JSON)."""
    result: list[str] | None = _shell_words().brace_words(word)
    return result


def _brace_expanded(text: str) -> str | None:
    """`text` with each word that holds a brace expansion (BRACE_WORD) written as the words it
    makes (`_brace_members`), as the shell runs it; None when a word makes words the guard cannot
    tell or more than shell_words.BRACE_MEMBERS."""
    found: list[str] = []
    last = 0
    for match in BRACE_WORD.finditer(text):
        members = _brace_members(match[0])
        if members is None:
            return None
        found += [text[last : match.start()], " ".join(members)]
        last = match.end()
    return "".join(found) + text[last:]


def _restored(step: _Step) -> _Step:
    """A step of a glued text (`_glued_expansions`) with its words as written."""

    def back(word: str) -> str:
        return word.translate(UNGLUED)

    return step._replace(
        targets=[back(word) for word in step.targets],
        folder=None if step.folder is None else back(step.folder),
        replaced=tuple(map(back, step.replaced)),
        links=tuple(map(back, step.links)),
        words=tuple(map(back, step.words)),
    )


def _pinned(word: str, current: str | None) -> str:
    """A word with its leading `$PWD`, `${PWD}` or `~+` written as the folder `current`, when the
    guard knows it (CURRENT_FOLDER)."""
    if current is None:
        return word
    return CURRENT_FOLDER.sub(lambda _match: current, word)


def _followed(word: str) -> bool:
    """Whether the guard reads a word as the shell does: it has no expansion of UNPINNED_EXPANSION or
    FOLDER_EXPANSION, and no brace expansion (`_brace_members`)."""
    if UNPINNED_EXPANSION.search(word) or FOLDER_EXPANSION.search(word):
        return False
    return _brace_members(word) == [word]


def _after_pinned_cd(current: str | None, folder: str | None, lead: _Lead = _resolve) -> str | None:
    """Where the session is after `cd folder` (`_after_cd`) with its leading current folder
    written out (`_pinned`); None when the guard does not follow the folder (`_followed`)."""
    if folder is None:
        return None
    pinned = _pinned(folder, current)
    return _after_cd(current, pinned, lead) if _followed(pinned) else None


def _may_name_zone(word: str, current: str | None, zone: _Zone) -> bool:
    """Whether a word the guard does not follow may name the zone or a folder that holds it: a
    word its brace expansion makes may (`_member_may_name_zone`), or makes more than the guard
    reads (`_brace_members`), or it has a folder expansion the guard cannot pin
    (FOLDER_EXPANSION) or a root's name (`.claude`), or a component of it may
    (`_part_may_name_zone`)."""
    members = _brace_members(word)
    if members is None:
        return True
    if members != [word]:
        return any(_member_may_name_zone(member, current, zone) for member in members)
    if FOLDER_EXPANSION.search(word) or any(root.name in word for root in zone.roots):
        return True
    parts = word.split("/")
    unknown = False  # whether an expansion names a folder before this component
    for index, part in enumerate(parts):
        followed = not UNPINNED_EXPANSION.search(part)
        if unknown and part == "..":
            return True
        if not followed and _part_may_name_zone(parts[:index], part, current, zone, unknown):
            return True
        unknown = unknown or not followed
    return False


def _member_may_name_zone(member: str, current: str | None, zone: _Zone) -> bool:
    """Whether a word a brace expansion makes may name the zone (`_may_name_zone`), or, when the
    guard follows it, changes a holder of the zone or a path in it, or may alias a folder."""
    if not _followed(member):
        return _may_name_zone(member, current, zone)
    return _changes_holder(member, current, zone) or _through_alias(member, current, zone)


def _part_may_name_zone(
    before: Sequence[str], part: str, current: str | None, zone: _Zone, unknown: bool
) -> bool:
    """Whether a component with an expansion, its expansions read as `*` (EXPANSION_TEXT), may
    be `..`, or be a holder's name or a sibling's (`.cl${X}aude`) where the folder before it is
    unknown, or whether the folder before it holds the zone or is in it (`~/$N`, `/$X`)."""
    unknown = unknown or (not before and part.startswith(("$", "`")))  # `$D/x`: D is anywhere
    glob = EXPANSION_TEXT.sub("*", part)
    if not _has_no_literal(glob):
        if _matches("..", glob):
            return True
        named = _matches_any(_holder_names(zone), glob) or _names_sibling(glob, zone)
        if named and (unknown or current is None):
            return True
    if unknown:
        return False
    prefix = "/".join(before) if before else "."
    if current is None and not prefix.startswith(("/", "~")):
        return False
    resolved = _resolve(prefix or os.sep, current or os.sep)
    return resolved is not None and (_is_root_or_parent(resolved, zone) or _in_zone(resolved, zone))


def _creates_climbing(step: _Step, current: str, zone: _Zone) -> bool:
    """Whether a `touch` or `mkdir` (PATH_CREATORS) makes a path through a glob that, as it climbs
    (`_climbing_hits`), reaches the zone: `touch .*/.claude/x` one folder below home."""
    words = step.words
    return (
        bool(words)
        and _basename(words[0]) in PATH_CREATORS
        and any(_climbing_hits(word, current, zone) for word in _operands(words[1:]))
    )


def _word_paths(word: str) -> list[str]:
    """The paths a word may name: itself, what follows its `=` (`of=x`, `--output=x`) and what
    follows a short option's letter (`-ox`); never an option."""
    found = [word, word.partition("=")[2]]
    if word.startswith("-") and not word.startswith("--"):
        found.append(word[2:])
    return [path for path in found if path and not path.startswith("-")]


def _glued_names(text: str) -> list[str]:
    """The values glued to the short options of a text, but those with a glob: the shell reads a
    glob in `-o*.x` as one of the whole word, never of the value alone. Which letter of a cluster
    takes the value is not known: it is read after the first letter, and from where a path starts
    after several (GLUED_PATH)."""
    found: dict[str, None] = {}
    for word in _words_of(text):
        if len(word) > 2 and word.startswith("-") and not word.startswith("--"):
            found[word[2:]] = None
            if path := GLUED_PATH.match(word):
                found[path[1]] = None
    return [value for value in found if not GLOB_CHARS.intersection(value)]


def _glued_reaches(text: str, glob_text: str, cwd: str, zone: _Zone, *, moved: bool) -> bool:
    """Whether a value glued to a short option (`_glued_names`), read as a word of its own, names
    the zone or leads into it, for a text whose words were judged as written. `moved` tells that
    the text runs, or may go, elsewhere than `cwd`. A search pattern or a message is no path: when
    a value counts, the ones that are neither (`_glued_text_spans`) are judged alone."""
    glued = _glued_names(text)
    if not glued or not _glued_names_zone(glued, glob_text, cwd, zone, moved=moved):
        return False
    paths = _glued_names(_blank(text, _glued_text_spans(text)))
    return paths == glued or _glued_names_zone(paths, glob_text, cwd, zone, moved=moved)


def _glued_names_zone(
    glued: Sequence[str], glob_text: str, cwd: str, zone: _Zone, *, moved: bool
) -> bool:
    """Whether one of the values names the zone, resolves or walks into it, or does so after a
    `cd` or from a holding folder that the text or a value names (`make -C.config`)."""
    if any(_names_token(name, zone.tokens) or _leads_in(name, cwd, zone) for name in glued):
        return True
    if not glued or not zone.parents or not (moved or _names_parent(glued, zone)):
        return False
    words = _words_of(_without_patterns(glob_text))
    plain = [word for word in words if not GLOB_CHARS.intersection(word)]
    # one of the two must be a glued value: the plain words alone were judged as written
    return _relative_glob_names_zone(glued, zone, beside=plain) or (
        _names_parent(glued, zone) and _relative_glob_names_zone(plain, zone, beside=glued)
    )


def _clustered_names(words: Iterable[str], zone: _Zone) -> list[str]:
    """The relative values glued behind several option letters that start with a name on the way to
    the zone (`coven/x` of `-sSLocoven/x`): the letters before one do not tell where it starts."""
    places = {*map(str, zone.roots), *_real(zone).roots}
    names = {part for place in places for part in Path(place).parts}
    found: dict[str, None] = {}
    for word in words:
        if not word.startswith("-") or GLOB_CHARS.intersection(word):
            continue
        first = word.partition("/")[0]
        for name in names:
            at = len(first) - len(name)
            if at > 2 and first.endswith(name) and first[1:at].isalnum():
                found[word[at:]] = None
    return list(found)


def _clusters_reach(text: str, glob_text: str, cwd: str, zone: _Zone, *, known: bool) -> bool:
    """Whether a value of `_clustered_names` leads into the zone from a folder its command may run
    in. The name alone is no sign, since any letters may end in it; only where the folder cannot be
    told is the value judged as one glued to a single letter is. A search pattern or a message is
    no path (`_glued_text_spans`)."""
    followed = _starting(cwd) if known else UNKNOWN_FOLDERS
    folders = [*followed.places]
    judged = _blank(text, _glued_text_spans(text)).replace(LINE_CONTINUATION, "")
    passing = PASSING_CD.search(judged) is not None
    for segment, step in zip(COMMAND_SPLIT.split(judged), _write_targets(judged), strict=True):
        words = _words_of(segment)
        if names := _clustered_names(words, zone):
            by_option = (_folders_by_option(words, folder) for folder in followed.places)
            for folder in (*folders, *itertools.chain.from_iterable(by_option)):
                if folder is None:
                    if _glued_names_zone(names, glob_text, cwd, zone, moved=True):
                        return True
                elif any(_leads_in(name, folder, zone) for name in names):
                    return True
        if step.moves:
            followed = followed.after(step, _after_pinned_cd)
            # a folder off the way to the zone is dropped: the list stays short in a long text
            stays = [
                folder
                for folder in folders
                if folder not in followed.places
                and (folder is None or _is_root_or_parent(folder, zone))
            ]
            folders = [*(stays if passing else ()), *followed.places]
    return False


def _folders_by_option(words: Sequence[str], current: str | None) -> list[str | None]:
    """The folders a command's own options may run it in (FOLDER_OPTIONS), read from `current`.
    The words are split at `=` (`_words_of`), so `--chdir=x` is two."""
    named = [after for option, after in itertools.pairwise(words) if option in FOLDER_OPTIONS]
    named += [word[2:] for word in words if word.startswith("-C") and len(word) > 2]
    return [_after_pinned_cd(current, folder) for folder in named if folder != "-"]


def _glued_text_spans(text: str) -> list[tuple[int, int]]:
    """Where in a text the options are that hold a search pattern or a message glued on
    (`_glued_text_option`), behind the wrappers the guard reads past too. Empty when the scanner
    cannot follow the text."""
    spans: list[tuple[int, int]] = []
    for each in _scanned_commands(_scannable(text)) or []:
        words = _unwrapped(_proper_words(each.words))
        # the shell leaves the `{}` of `xargs -I{}` as it is
        values = [word.value or (word.raw if word.raw in ("{}", "-I{}") else "") for word in words]
        # `words` is always the tail of the list, so the difference in length is where it starts
        while (start := _program_after(values, len(values) - len(words))) is not None:
            words = _unwrapped(words[start - len(values) :])
        option = _glued_text_option(words)
        if option is not None:
            spans += [
                (word.start, word.end) for word in words[1:] if option.fullmatch(word.value or "")
            ]
    return spans


def _program_after(values: Sequence[str], at: int) -> int | None:
    """Where the program starts that the `sudo` or `xargs` at `at` runs, past the wrapper's own
    options; a word with an expansion is empty in `values`. None for another word, for an option the
    wrapper's table does not list or with an empty value (an expansion may be several words), and
    where nothing follows."""
    if at >= len(values) or values[at] not in ("sudo", "xargs"):
        return None
    # an assignment is left to `_unwrapped`, which reads past the harmless ones only
    syntax = replace(_WRAPPER_COMMANDS.WRAPPER_SYNTAX[values[at]], assignments=False)
    start: int | None = _WRAPPER_COMMANDS.option_words(syntax, values, at + 1)
    if start is None or start >= len(values) or "" in values[at:start]:
        return None
    return start


def _glued_text_option(words: Sequence[_ShellWord]) -> re.Pattern[str] | None:
    """The options of a command that hold a text glued on: the pattern of a grep and of `git log
    -S`, the message of `git commit` and `gh pr create`; None for a command with none. The letters
    before the text's are ones without a value, so a file (`grep -f`, `git commit -F`) is none."""
    shell_words = _shell_words()
    name = words[0].value if words else None
    if name in shell_words.SEARCH_LETTERS:
        return _text_after(shell_words.SEARCH_LETTERS[name], "e")
    if name == "gh" and shell_words.is_gh_action(words, shell_words.GH_ACTIONS):
        return _text_after((), "btn")
    if name != "git":
        return None
    at = 1
    while at < len(words) and (taken := GIT_LEADING_OPTIONS.get(words[at].value or "")):
        at += taken
    subcommand, *after = [word.value for word in words[at : at + 2]] or [None]
    if subcommand == "stash" and after == ["push"]:
        return _text_after(STASH_PUSH_LETTERS, "m")
    if subcommand == "grep":
        return _text_after(shell_words.GIT_GREP_LETTERS, "e")
    if subcommand in shell_words.GIT_MESSAGE_COMMANDS:
        return _text_after(shell_words.GIT_MESSAGE.quiet_letters, "m")
    return _text_after((), "SG") if subcommand in PICKAXE_COMMANDS else None


def _text_after(quiet: Iterable[str], letters: str) -> re.Pattern[str]:
    """A short option word: letters of `quiet`, then one of `letters` with its text glued on."""
    before = f"[{''.join(sorted(quiet))}]*" if quiet else ""
    return re.compile(f"-{before}[{letters}].+", re.DOTALL)


def _counts_links(zone: _Zone) -> bool:
    """Whether a word that goes by a process's own link counts for the zone, wherever it leads."""
    return zone.writes_inside and zone.links


def _walks_in(word: str, current: str | None, zone: _Zone) -> bool:
    """What the walk adds for a word of a command, read from the folder `current`: that a path of
    the word (`_word_paths`) goes by a process's own link, where that counts (`_counts_links`); for
    any zone, that a walked place of a path with no glob is in it. A relative path after a `cd` that
    cannot be followed is not walked."""
    for path in _word_paths(word) if zone.writes_inside else [word]:
        if current is None and not path.startswith(("/", "~", "$")):
            continue
        places = _walked_places(path, current or os.sep, zone)
        if not places:
            continue
        if _counts_links(zone) and any(place.by_process for place in places):
            return True
        if not GLOB_CHARS.intersection(path):
            judged = _resolve(path, current or os.sep)
            if _places_hit(places, zone, judged):
                return True
    return False


def _leads_in(word: str, folder: str, zone: _Zone) -> bool:
    """Whether a word, read from `folder`, is in the zone by its text or by its walk."""
    return _in_zone(_resolve(word, folder), zone) or _walks_in(word, folder, zone)


def _joined_texts(text: str) -> list[str]:
    """`text` with each expansion that a split at braces and parentheses cuts out of its word
    written as one variable (UNKNOWN_PART), so `/proc/${p}/cwd` is one word: first the braced
    ones alone, which keeps the words of a `$(...)`, then substitutions too, in each way to read
    its process numbers (`_number_readings`)."""
    braced = [BRACED_EXPANSION.sub(UNKNOWN_PART, reading) for reading in _number_readings(text)]
    substituted = [SUBSTITUTION.sub(UNKNOWN_PART, joined) for joined in braced]
    return [joined for joined in dict.fromkeys((*braced, *substituted)) if joined != text]


def _joined_by_process(text: str, cwd: str, zone: _Zone) -> bool:
    """Whether a path that holds such an expansion (`_joined_texts`) goes by a process's own link."""
    return any(
        place.by_process
        for joined in _joined_texts(text)
        for word in _words_of(joined)
        if UNKNOWN_PART in word
        for path in _word_paths(word)
        for place in _walked_places(path, cwd, zone)
    )


def _names_inside(word: str, current: str | None, zone: _Zone) -> bool:
    """Whether a word that is no glob names a path in the zone (`_word_paths`, `_in_zone`), read
    from the folder `current`. After a `cd` that cannot be followed (None), a relative path counts
    when a part of it can name the zone or a folder that holds it (`_may_hold_zone`), not a bare
    `.` or `..`. Also true when the walk of the word adds it (`_walks_in`). Globs are the glob
    checks' to judge."""
    if _walks_in(word, current, zone):
        return True
    for path in _word_paths(word):
        if GLOB_CHARS.intersection(path):
            continue
        if current is None and not path.startswith(("/", "~", "$")):
            named = any(part not in ("", ".", "..") for part in path.split("/"))
            if named and _may_hold_zone(path, zone):
                return True
        elif _in_zone(_resolve(path, current or os.sep), zone):
            return True
    return False


def _changes_own(step: _Step, current: str | None, zone: _Zone) -> bool:
    """Whether a step changes one of the session's own scratch folders in itself (`rm -rf`, `mv`,
    `chmod` of it), makes a link inside one, which a later write could go through, or copies,
    moves or unpacks into one with kept names (`_fills_kept`)."""
    base = current or os.sep
    known = [word for word in (*step.replaced, *step.links) if current or word.startswith("/")]
    into = [word for word in step.targets if current or word.startswith("/")]
    return (
        any(_is_own_folder(_resolve(word, base), zone) for word in known)
        or any(_in_own(_resolve(word, base), zone) for word in step.links if word in known)
        or any(_fills_kept(_resolve(word, base), zone) for word in into)
    )


def _fills_kept(path: str | None, zone: _Zone) -> bool:
    """Whether a resolved destination is an own scratch folder with kept names itself (the
    session's, whose `subagents/` is kept): what a copy, a sync or an archive puts there has
    names the guard does not see (`cp -r /tmp/subagents <folder>`)."""
    return any(path == own.folder and own.kept for own in zone.own)


def _after_cd(current: str | None, folder: str | None, lead: _Lead = _resolve) -> str | None:
    """Where the session is after `cd folder`, a real path or one by `_by_name`; None when that
    cannot be told."""
    if current is None or folder is None or folder == "-" or "$" in folder:
        return None
    return None if GLOB_CHARS.intersection(folder) else lead(folder, current)


def _changes_holder(target: str, current: str | None, zone: _Zone) -> bool:
    """Whether a changed word is a root of the zone or a folder that holds one, read from the
    folder `current` (None: unknown, so a relative word counts when it can name a holder)."""
    if current is None and not target.startswith(("/", "~", "$")):
        return _may_hold_zone(target, zone)
    base = current or os.sep
    if GLOB_CHARS.intersection(target):
        roots = [root.parts for root in zone.roots]
        return (
            _glob_hits(target, base, zone, roots)
            or _climbing_hits(target, base, zone)
            or _places_hold(_walked_places(target, base, zone), zone)
        )
    resolved = _resolve(target, base)
    if resolved is None:
        return False
    if _is_root_or_parent(resolved, zone) or (zone.writes_inside and _in_zone(resolved, zone)):
        return True
    return _places_hold(_walked_places(target, base, zone), zone, resolved)


class _Where(NamedTuple):
    """Where a text runs: its folder, whether that is known (False when it may run elsewhere than
    `cwd`: an MCP tool's own working directory), and whether every `cd` of the text goes to a
    folder that cannot lead to the zone (`_cds_clear`), so a relative glob after it does not
    count; or whether the text only reads and no glob of it can lead there (`_globs_apart`)."""

    cwd: str
    known: bool = True
    cds_clear: bool = False
    globs_apart: bool = False


def _text_reaches(text: str, where: _Where, zone: _Zone, *, glob_text: str | None = None) -> bool:
    """Whether a command-like text reaches the zone as written or with its variables expanded
    each way (ZONE_VARIABLES: `${CLAUDE_CONFIG_DIR}`, `$HOME`, `$CODEX_HOME`...).
    `glob_text` is the same text as its glob checks read it (`_globbing_code`); by default the
    text itself."""
    return any(
        _expanded_text_reaches(variant, where, zone, glob_text=globbing)
        for variant, globbing in _expansions(text, text if glob_text is None else glob_text)
    )


def _expanded_text_reaches(text: str, where: _Where, zone: _Zone, *, glob_text: str) -> bool:
    """Whether a command-like text names the zone, has a word that resolves into it (~, $VARS,
    symlinks), or has a glob that can match it, a parent of it or a path inside it, or changes
    or replaces the zone or a folder that holds it.

    `where.known` is False when the text may run elsewhere than `where.cwd`: a relative glob that
    can name the zone's directory then counts without a `cd`.

    The store's directory name counts wherever it is a whole token (`'coven-memory'`,
    `/coven-memory/`, `env -C ~ rm -rf coven-memory`, a Python path built from parts), but not
    inside a longer name (`coven-memory-notes`, `mycoven-memory`). A short, generic store name
    therefore blocks ordinary commands: doctor warns about it.

    A Bash command's globs are read from its glob text (`_globbing_code`: a quoted glob character
    is literal) and, in a heredoc body read as text, only from words at a fixed place
    (`_shell_glob_words`). Names, paths and writes are read from the text as written."""
    cwd, cwd_known = where.cwd, where.known
    if _names_token(text, zone.tokens) or _names_token(_unquoted(text), zone.tokens):
        return True
    roots = _root_parts(zone)
    words = _words_of(text)
    cwd_moves = (
        not cwd_known
        or (bool(CHANGE_DIR.intersection(words)) and not where.cds_clear)
        or bool(zone.parents and _names_parent(_words_of(glob_text), zone))
    )
    globs_count = cwd_moves and not where.globs_apart
    if globs_count and (
        _bash_glob_names_zone(glob_text, zone)
        if cwd_known
        else _relative_glob_names_zone(words, zone)
    ):
        return True
    globs = _shell_glob_words(glob_text) if cwd_known else words
    if any(GLOB_CHARS.intersection(word) and _glob_hits(word, cwd, zone, roots) for word in globs):
        return True
    if any(_leads_in(word, cwd, zone) for word in words):
        return True
    if _glued_reaches(text, glob_text, cwd, zone, moved=cwd_moves):
        return True
    if _clustered_names(words, zone) and _clusters_reach(
        text, glob_text, cwd, zone, known=cwd_known
    ):
        return True
    if _counts_links(zone) and _joined_by_process(text, cwd, zone):
        return True
    return _commands_reach(text, cwd, zone)


def _commands_reach(text: str, cwd: str, zone: _Zone) -> bool:
    """Whether a command of the text changes or replaces the zone or a folder that holds it
    (`_changes_zone_holder`)."""
    if _changes_zone_holder(text, cwd, zone):
        return True
    # a path that a backtick cuts, read as its `$(...)` twin is
    dollars = BACKTICKS_IN_A_PATH.sub(r"\1$(\2)", text) if zone.walks else text
    return dollars != text and _changes_zone_holder(dollars, cwd, zone)


def _in_zone(path: str | None, zone: _Zone) -> bool:
    """Whether a resolved path is one of the zone's roots, inside one, a sibling of a zone file
    (`<file>.<anything>`), or ends in its suffixes; not when it is one of the session's own
    scratch folders or inside one (`_in_own`)."""
    if path is None or _in_own(path, zone):
        return False
    real = _real(zone)
    if any(_inside(path, root) for root in real.roots):
        return True
    if any(path.startswith(f"{file}.") for file in real.siblings):
        return True
    parts = Path(path).parts
    return any(parts[-len(suffix) :] == suffix for suffix in zone.suffixes)


def _blank(text: str, spans: Iterable[tuple[int, int]]) -> str:
    """`text` with each span replaced by spaces (same length)."""
    chars = list(text)
    for start, end in spans:
        chars[start:end] = " " * (end - start)
    return "".join(chars)


def _option_letters(word: _ShellWord) -> str | None:
    """The letters of a short option word (`-nE` gives `nE`); None for any other word."""
    value = word.value
    if value is None or not value.startswith("-") or value.startswith("--") or value == "-":
        return None
    return value[1:]


def _bare(raw: str) -> str:
    """The characters of a word as written outside quotes and not escaped: those the shell may
    still read as a brace or a glob."""
    kept: list[str] = []
    quote: str | None = None
    index = 0
    while index < len(raw):
        char = raw[index]
        if quote is not None:
            if char == quote:
                quote = None
            elif quote == '"' and char == "\\":
                index += 1
        elif char in "'\"":
            quote = char
        elif char == "\\":
            index += 1
        else:
            kept.append(char)
        index += 1
    return "".join(kept)


def _may_expand(words: Sequence[_ShellWord]) -> bool:
    """Whether a word may expand to other words, an option among them (`{-i,x}`, `*` by a file
    named `-i`, `$v`)."""
    return any("$" in word.raw or BRACE_OR_GLOB.intersection(_bare(word.raw)) for word in words)


def _script_word(name: str, args: Sequence[_ShellWord]) -> _ShellWord | None:
    """The script file a shell, python or node runs (`bash -x f`, `python3 -I f`): its first
    operand, after short options from SCRIPT_RUNNERS only. None for any other command, any other
    option (`-c`, `-m`, `-e`, `--eval=` make the operand code or a module), standard input (`-`),
    or an operand that expands to anything but one path (SCRIPT_PATH: not `{-c,code}`, a glob, or
    `$Y-c$IFS"code"`)."""
    allowed = PYTHON_SCRIPT_OPTIONS if PYTHON_NAME.fullmatch(name) else SCRIPT_RUNNERS.get(name)
    if allowed is None:
        return None
    for word in args:
        value = word.value
        if value is None:
            return word if SCRIPT_PATH.fullmatch(word.raw) else None
        if not value.startswith("-"):
            return word
        if value.startswith("--") or value == "-" or not set(value[1:]) <= allowed:
            return None
    return None


def _sed_files(args: Sequence[_ShellWord], folders: Iterable[str] = ()) -> list[_ShellWord]:
    """The files `sed` only reads: the operands after its script, when its options are only
    SED_PRINT_OPTIONS (no `-i`, no `-e` or `-f`, nothing that takes a value), its script only
    prints (SED_PRINT_SCRIPT: no `w` or `e` command), and no word may expand (`_may_expand`) or,
    after the script, starts with `-` (GNU sed reads an option there too). A word that starts
    with a name of `folders` (`$CM/a.md`, `_bound_folders`) expands to a path, never an option."""
    names = frozenset(folders)
    if _may_expand([word for word in args if not _in_folder(word, names)]):
        return []
    index = 0
    while index < len(args) and (letters := _option_letters(args[index])) is not None:
        if not set(letters) <= SED_PRINT_OPTIONS:
            return []
        index += 1
    if index >= len(args):
        return []
    script, files = args[index].value, list(args[index + 1 :])
    if script is None or not SED_PRINT_SCRIPT.fullmatch(script):
        return []
    if any(_unquoted(word.raw).startswith("-") for word in files):
        return []
    return files


def _find_acts(args: Sequence[_ShellWord]) -> bool:
    """Whether a `find` has an action (FIND_ACTION_PREFIXES: `-delete`, `-exec`, `-fprint` and
    the like) or a word that may expand to one (`_may_expand`)."""
    return _may_expand(args) or any(
        _unquoted(word.raw).startswith(FIND_ACTION_PREFIXES) for word in args
    )


def _find_reads(args: Sequence[_ShellWord]) -> list[_ShellWord]:
    """Every word of a `find` that has no action (`_find_acts`)."""
    return [] if _find_acts(args) else list(args)


def _reader_acts(name: str, args: Sequence[_ShellWord]) -> bool:
    """Whether a reader of a zone's `readers` may write a file or run a program given these
    arguments: `sort` with an option that names a file or a program (`-o`, `--compress-program`),
    `uniq` with two operands (the second is its output), `printf -v NAME` or `-vNAME` (it sets a
    variable: `_printed_names`), or `_runs_program`."""
    if name == "sort":
        return not _sort_reads(args)
    if name == "uniq":
        return not _uniq_reads(args)
    if name in VARIABLE_PRINTERS:
        return bool(_printed_names(args))
    return _runs_program(name, args)


def _expands_to_option(words: Sequence[_ShellWord]) -> bool:
    """Whether a word may expand to something that starts with `-`: it may expand (`_may_expand`)
    and does not start with `/` or `~`, which expand to a path."""
    return _may_expand([word for word in words if not word.raw.startswith(("/", "~"))])


def _sort_reads(args: Sequence[_ShellWord]) -> bool:
    """Whether the options of `sort` only change how it sorts (SORT_OPTION: not `-o`, `-T`,
    `--output` or `--compress-program`, nor an abbreviation of one), and no word may be one."""
    if _expands_to_option(args):
        return False
    return all(
        SORT_OPTION.fullmatch(_unquoted(word.raw))
        for word in args
        if _unquoted(word.raw).startswith("-")
    )


def _uniq_reads(args: Sequence[_ShellWord]) -> bool:
    """Whether `uniq` has at most one operand (the second one is where it writes), every word
    after a `--` and a lone `-` one (`uniq a -- -out`, `uniq - out`)."""
    operands = _operands([_unquoted(word.raw) for word in args])
    return len(operands) <= 1 and not _expands_to_option(args)


def _runs_program(name: str, args: Sequence[_ShellWord]) -> bool:
    """Whether a reader of a zone's `readers` may run a program: an option of PROGRAM_OPTIONS
    (`rg --pre`), or a word that may expand to one (`_expands_to_option`). Only a PROGRAM_READERS
    command has such options."""
    return name in PROGRAM_READERS and (
        any(_unquoted(word.raw).startswith(PROGRAM_OPTIONS) for word in args)
        or _expands_to_option(args)
    )


def _copy_operands(args: Sequence[_ShellWord]) -> list[_ShellWord] | None:
    """The operands of `cp`, when its options are only COPY_OPTIONS letters; None otherwise."""
    options = [word for word in args if _unquoted(word.raw).startswith("-")]
    if any(
        letters is None or not set(letters) <= COPY_OPTIONS
        for letters in map(_option_letters, options)
    ):
        return None
    return [word for word in args if word not in options]


def _copy_sources(name: str, args: Sequence[_ShellWord]) -> list[_ShellWord]:
    """The sources of `cp` (every operand but the last, which is where it writes) and of `tar`
    creating an archive (`tar -cf ARCHIVE SRC...`: every operand after the archive), when its
    options are only COPY_OPTIONS or ARCHIVE_OPTIONS letters and no word may expand to an option
    or to another destination (`_may_expand`; a word that starts with `~` is a path). Nothing
    otherwise: `cp -t DIR`, `cp -l`, `tar -x`, `--remove-files` write or link."""
    if _may_expand([word for word in args if not word.raw.startswith("~")]):
        return []
    if name == "cp":
        operands = _copy_operands(args)
        return [] if operands is None else operands[:-1]
    cluster = (args[0].value or "").removeprefix("-") if args else ""
    operands = list(args[1:])
    if "c" not in cluster or not set(cluster) <= ARCHIVE_OPTIONS:
        return []
    if any(_unquoted(word.raw).startswith("-") for word in operands):
        return []
    return operands[1:] if "f" in cluster else operands


def _command_reads(
    words: Sequence[_ShellWord], zone: _Zone, folders: Iterable[str] = ()
) -> list[_ShellWord]:
    """The words of one simple command that only read or run a file: a program run by its path
    (`./x`, `"/abs/x"`, `~/x`), every argument of READ_COMMANDS and of the zone's `readers` that
    write and run no program (`_reader_acts`), of `find` without actions and the files of a
    printing `sed` (`_sed_files`, given `folders`; for a zone with `shell_reads`, `_sed_reads`),
    the script a shell, python or node runs (`_script_word`), and for a zone with `copy_reads` the
    sources of a copy or an archive (`_copy_sources`). A zone with `shell_reads` reads past the
    wrappers in front of the command (`_unwrap`). The arguments of a program that is run are never
    among them, nor an assignment (`X+=/a/b`)."""
    words = _unwrap(words, zone)
    if not words or BINDING.match(words[0].raw):
        return []
    name = _program_name(words[0], zone)
    args = words[1:]
    if name is None:
        return []
    if "/" in name:
        return [words[0]]
    if name in READ_COMMANDS:
        return list(args)
    if name in zone.readers:
        return [] if _reader_acts(name, args) else list(args)
    if zone.copy_reads and name in ("cp", "tar"):
        return _copy_sources(name, args)
    if name == "find":
        return _find_reads(args)
    if name == "sed":
        return (_sed_reads(args) or []) if zone.shell_reads else _sed_files(args, folders)
    script = _script_word(name, args)
    return [script] if script else []


def _reader_operands(
    words: Sequence[_ShellWord], zone: _Zone, names: frozenset[str]
) -> Sequence[_ShellWord]:
    """The operands of a simple command of `names` that reads files or names (READ_COMMANDS, `find`
    with no action, the zone's `readers` but ECHOES when they write and run nothing); none for
    another."""
    name = _program_name(words[0], zone) if words else None
    return _command_reads(words, zone) if name in names - ECHOES else []


def _reader_spans(
    text: str, commands: Sequence[_SimpleCommand], zone: _Zone, names: frozenset[str]
) -> list[tuple[int, int]]:
    """Where in `text`, which the scanner reads as `commands`, the operands of its readers of
    `names` are (`_reader_operands`), those of the commands in its `$(...)` too; a `$(...)` in an
    operand is judged by its own commands."""
    spans: list[tuple[int, int]] = []
    for each in commands:
        # a set: a command may have thousands of words
        words = _unwrap(_proper_words(each.words), zone)
        operands = set(_reader_operands(words, zone, names))
        # what a substitution prints is a word of this command: a name only when it reads or prints
        name = _program_name(words[0], zone) if words else None
        shown = operands or (name in ECHOES and not _reader_acts(name, words[1:]))
        inside = names if shown else names & {READLINK}
        for word in each.words:
            bodies: list[tuple[int, str]] = []
            end = word.start
            for body in word.substitutions:
                at = text.find(body, end, word.end)
                if at < 0:
                    break
                bodies.append((at, body))
                end = at + len(body)
            for at, body in bodies:
                inner = _reader_spans(body, _scanned_commands(body) or [], zone, inside)
                spans += [(at + start, at + stop) for start, stop in inner]
            if word in operands and len(bodies) == len(word.substitutions):
                starts = [word.start, *(at + len(body) for at, body in bodies)]
                stops = [*(at for at, _ in bodies), word.end]
                spans += zip(starts, stops, strict=True)
    return spans


def _scannable(command: str) -> str:
    """`command` with what the scanner does not follow and need not (UNSCANNED: `${...}`,
    `$((...))`, `<(...)`, `[[ ]]`) written in a form it does, of the same length, so a place in one
    is the same place in the other."""

    def plain(found: re.Match[str]) -> str:
        text = found[0]
        if text.startswith("$"):
            return "$" + "_" * (len(text) - 1)
        return SCANNED_FORMS[text]

    return UNSCANNED.sub(plain, command)


def _read_only_spans(command: str, zone: _Zone) -> list[tuple[int, int]]:
    """Where in a command the words are that only a reader takes: the operands of `readlink` at the
    start of a command (`_readlink_spans`), those the scanner finds (`_reader_spans`), and the words
    of a `for` header whose variable only readers use. None of them when the shell hands a command's
    words on, a name may mean another command, a word may be an array's, a command takes its words
    from its input or a `$$(` stands in it (HIDES_READERS); only `readlink`'s when the text takes
    what a command prints as words (TAKES_OUTPUT), since the other readers print the names they are
    given."""
    plain = _unquoted(command)
    named = OPTION_NAME.sub("-", plain)
    if any(rule.search(named) for rule in HIDES_READERS):
        return []
    defined = {
        name for found in DEFINED_FUNCTION.finditer(plain) for name in found.groups() if name
    }
    readers = {READLINK} if TAKES_OUTPUT.search(plain) else READ_COMMANDS | zone.readers | {"find"}
    if defined & (SHELLS | WRAPPERS):
        return []
    names = frozenset(readers) - defined
    spans = _readlink_spans(command) if READLINK in names else []
    scanned = _scannable(command)
    commands = _scanned_commands(scanned)
    if commands is None:
        return spans
    spans += _reader_spans(scanned, commands, zone, names)
    rest = _blank(command, spans)
    # how often each name stands in the command and outside its readers' operands, counted once
    mentions, outside = (Counter(WHOLE_NAME.findall(text)) for text in (command, rest))
    for each in commands:
        words = _proper_words(each.words)
        if len(words) > 3 and words[0].value == LOOP and words[2].value == "in":
            variable = words[1].raw
            if mentions[variable] > outside[variable] == 1:
                spans.append((words[3].start, words[-1].end))
    return spans


def _readlink_spans(command: str) -> list[tuple[int, int]]:
    """Where in a command the operands of `readlink` are, wherever in its live code it starts a
    command (`_LiveCode`), also where the scanner does not follow the text."""
    if READLINK not in command:
        return []
    return [
        found.span("operands")
        for start, end in _LiveCode(command).starts()
        if (found := READLINK_COMMAND.match(command, start, end))
    ]


class _Apart(NamedTuple):
    """A word that bash and zsh read differently: where its first such character stands, where the
    group or the number range ends (`at` for a `~name`), where the word and its command start, and
    the text the command stands in (the whole one, a `$(...)`, a shell's `-c`)."""

    at: int
    end: int
    word: int
    command: int
    text: tuple[int, int] = (0, 0)


@functools.lru_cache(maxsize=1024)
def _unknown_home(name: str) -> bool:
    """Whether `~name` is the home folder of nobody the machine knows, kept for one call (`explain`
    clears it)."""
    try:
        return os.path.expanduser(f"~{name}") == f"~{name}"
    except ValueError:  # a name no system call takes
        return True


def _program_start(text: str, command: int) -> int:
    """Where the first word of the command at `command` starts, after the words that open one."""
    found = AT_PROGRAM.match(text, command)
    return found.end() if found else command


def _unescaped(text: str, escape: re.Pattern[str]) -> str:
    """`text` with the backslash of each `escape` taken out, a continued line joined."""
    return escape.sub(lambda found: found[1].strip("\n"), text)


def _script(body: str, heredoc: re.Match[str]) -> str:
    """A heredoc's body as its command gets it."""
    if heredoc["tabs"]:
        body = BODY_TABS.sub("", body)
    return body if heredoc["quote"] else _unescaped(body, IN_BODY)


def _unquoted_word(text: str, at: int) -> str:
    """The word at `at` without its quotes, as its command gets it but for the expansions in it."""
    parts: list[str] = []
    while part := WORD_PART.match(text, at):
        double = part["double"]
        parts.append(
            _unescaped(double, IN_DOUBLE_QUOTES)
            if double is not None
            else part[part.lastgroup or 0]
        )
        at = part.end()
    return "".join(parts)


def _before_shell_text(text: str, start: int, at: int) -> bool:
    """Whether the quote at `at` opens the text of a shell's `-c`, whatever stands before the shell
    in the command that starts at `start`."""
    before = text[max(start, at - BEFORE_SHELL_TEXT_LIMIT) : at]
    return before.rstrip(BLANKS).endswith("c") and bool(BEFORE_SHELL_TEXT.search(before))


def _test_goes_on(text: str, line_end: int) -> bool:
    """Whether a test may go on over the line end at `line_end`."""
    before = text[max(line_end - SHOWN_WORD, 0) : line_end].rstrip()
    after = text[line_end : line_end + SHOWN_WORD].lstrip()
    return before.endswith(BEFORE_TEST_LINE) or after.startswith(AFTER_TEST_LINE)


class _TextMap:
    """What `_Words` and the heredocs of one text look up in it, each found once: a long text may
    ask thousands of times. In a text that is not `followed`, a test, arithmetic or a loop's words
    exempt nothing when commands may run inside them."""

    def __init__(self, text: str, *, followed: bool = False) -> None:
        self.text = text
        self._followed = followed
        self._test_stop = 0
        self._programs: dict[int, tuple[int, str]] = {}

    @functools.cached_property
    def closes(self) -> dict[int, int]:
        """Where each `(` is closed, quotes not read: right for a stretch that holds none."""
        found: dict[int, int] = {}
        opened: list[int] = []
        for each in re.finditer(r"[()]", self.text):
            if each[0] == "(":
                opened.append(each.start())
            elif opened:
                found[opened.pop()] = each.start()
        return found

    def exempts(self, start: int, end: int) -> bool:
        """Whether the test, arithmetic or loop header from `start` to `end` exempts its words."""
        return self._followed or RUNS_COMMAND.search(self.text, start, end) is None

    def arithmetic_end(self, at: int) -> int:
        """Where the `((...))` ends whose second parenthesis stands at `at`; 0 when it exempts
        nothing, or these are two subshells, or may be: a quote or a separator in them."""
        close = self.closes.get(at, 0)
        if (
            at == 0
            or not close
            or self.text[at - 1] != "("
            or self.text[close + 1 : close + 2] != ")"
        ):
            return 0
        holds = any(self.text.find(char, at, close) >= 0 for char in "\"'`\\;\n")
        return 0 if holds or not self.exempts(at, close) else close + 1

    def test_end(self, at: int) -> int:
        """Where the test at `at` ends in a text without quotes; `at` when nothing closes it or it
        exempts nothing."""
        if at < self._test_stop:  # a test before it met no `]]` up to there
            return at
        for found in TEST_STOP.finditer(self.text, at + 2):
            if found[0] == "]]":
                return found.end() if self.exempts(at, found.start()) else at
            if found[0] in ";&" or not _test_goes_on(self.text, found.start()):
                self._test_stop = found.start()
                return at
        self._test_stop = len(self.text)
        return at

    @functools.cached_property
    def _shells(self) -> list[int]:
        return [found.start() for found in SHELL_WORD.finditer(self.text)]

    @functools.cached_property
    def _piped_shells(self) -> list[int]:
        return [found.start() for found in PIPE.finditer(self.text) if self._pipes_to_shell(found)]

    def _pipes_to_shell(self, pipe: re.Match[str]) -> bool:
        at, name = self.program(pipe.end())
        carries = name in SHELL_CARRIERS - ARGUMENT_CARRIERS
        return name in FED_SHELLS or (
            carries and _any_between(self._shells, at, self._command_end(at, len(self.text)))
        )

    def _command_end(self, at: int, line_end: int) -> int:
        found = COMMAND_END.search(self.text, at, line_end)
        return found.start() if found else line_end

    def program(self, command: int) -> tuple[int, str]:
        """Where the program of the command at `command` stands and its name, without its quotes
        and its folder: after the assignments and redirects a shell reads before one."""
        if command not in self._programs:
            at = _program_start(self.text, command)
            while True:
                blanks = WORD_BLANKS.match(self.text, at)
                at = blanks.end() if blanks else at
                if redirect := READ_PAST_OPERATOR.match(self.text, at):
                    at = self._word_end(redirect.end())
                elif ASSIGNED.match(self.text, at):
                    at = self._word_end(at)
                else:
                    break
            self._programs[command] = at, _basename(_unquoted_word(self.text, at))
        return self._programs[command]

    def _word_end(self, at: int) -> int:
        """Where the word at `at` ends, its quotes and its `$(...)` in it."""
        while True:
            rest = REST_OF_WORD.match(self.text, at)
            at = rest.end() if rest else at
            close = self.closes.get(at)
            if close is None or self.text[at - 1] not in "$<>=":
                return at
            at = close + 1

    def feeds_shell(self, command: int, opener: tuple[int, int], line_end: int) -> bool:
        """Whether one of FED_SHELLS reads the body of the heredoc that `opener` starts in the
        command at `command`: the command is one, runs one or is a compound with one in it, or its
        output goes into one on the line."""
        at, name = self.program(command)
        if name in FED_SHELLS:
            known = opener[0] if at < opener[0] else line_end
            return RUNS_SCRIPT.match(self.text, at, known) is None
        end = self._command_end(opener[1], line_end)
        if name in SHELL_CARRIERS and _any_between(self._shells, command, end):
            return True
        if name in {"", "[[", *COMPOUND_CLOSERS} and _any_between(self._shells, 0, opener[0]):
            return True
        copies = name in BODY_COPIERS or not _reads_body_as_text(name)
        return copies and _any_between(self._piped_shells, opener[1], line_end)


def _any_between(places: Sequence[int], start: int, end: int) -> bool:
    """Whether one of the sorted `places` is in text[start:end]."""
    at = bisect.bisect_left(places, start)
    return at < len(places) and places[at] < end


# What an open parenthesis holds for `_Words`, when it is no noted group (the group's place in the
# list): commands, nothing (`f()`), what is read past (an array, a group in another), or a part of a
# test, `[[ (a) ]]`.
HOLDS_COMMANDS, HOLDS_NOTHING, READ_PAST, HOLDS_TEST = -1, -2, -3, -4


class _Words:
    """The words of one text or one `$(...)` as `_LiveCode` reads past them: where the command and
    the word start, also inside a subshell that `_Level.starts` does not follow, and the words that
    bash and zsh read differently (`apart`). A test and arithmetic hold none."""

    def __init__(self, found: _TextMap, at: int, end: int) -> None:
        self._map = found
        self._end = end  # of the text, wherever its quote or backtick closes it
        self._text = found.text
        self.apart: list[_Apart] = []
        self.command = self._word = at
        self.starts = [at]  # of each command
        self._groups: list[int] = []
        self._function = -1  # where the `()` after a function's name ends
        self._held: list[_Apart] = []  # the words of a test, noted when nothing closes it
        self._in_test = False  # between the `[[` that is the command and its `]]`
        self._loop_words = -1  # where the words of the short loop that is the command may start

    def _in_word(self) -> bool:
        return bool(self._groups) and self._groups[-1] != HOLDS_COMMANDS

    def _program(self) -> int:
        program = _program_start(self._text, self.command)
        while timed := TIME_WORD.match(self._text, program):
            program = _program_start(self._text, timed.end())
        return program

    def start(self, at: int) -> None:
        """A command starts at `at`."""
        self.finish()
        self.command = self._word = at
        self.starts.append(at)
        self._in_test, self._loop_words = False, -1

    def finish(self) -> None:
        """Note the words of a test that nothing closed."""
        self.apart += self._held
        self._held.clear()

    def _note(self, word: _Apart) -> None:
        (self._held if self._in_test else self.apart).append(word)

    def enter(self) -> None:
        """Take note of the test or the short loop that the command may be. A loop's body starts a
        command of its own."""
        program = self._program()
        while loop := SHORT_LOOP.match(self._text, program):
            body = LOOP_BODY.match(self._text, loop.end())
            if body is None:
                self._loop_words = loop.end()
                return
            self.start(body.end())
            program = self._program()
        self._in_test = TEST_OPEN.match(self._text, program) is not None

    def run(self, at: int, end: int) -> None:
        """Read past plain characters: blanks end a word, and a `~name` may start one."""
        if self._in_word():
            return
        while self._in_test and (close := self._test_close(at, end)):
            at = close
            if self._map.exempts(self.command, at):
                self._held.clear()
            self.start(at)
            self.enter()
        if "~" in self._text[at:end]:
            self._names(at, end)
        self._word = max(self._word, *(self._text.rfind(blank, at, end) + 1 for blank in BLANKS))

    def _starts_word(self, at: int, run: int) -> bool:
        """Whether a word starts at `at`, in the plain characters from `run` on."""
        return self._text[at - 1] in BLANKS if at > run else at == self._word

    def _test_close(self, at: int, end: int) -> int:
        """Where the test ends in the plain characters from `at` to `end`; 0 when it goes on."""
        start = self._text.find("]]", at, end)
        while start >= 0:
            closes = start + 2 == self._end or TEST_CLOSE.match(self._text, start)
            if closes and self._starts_word(start, at):
                return start + 2
            start = self._text.find("]]", start + 1, end)
        return 0

    def _names(self, at: int, end: int) -> None:
        for found in HOME_NAME.finditer(self._text, at, end):
            start = found.start()
            if self._starts_word(start, at) and _unknown_home(found[1]):
                self._note(_Apart(start, start, start, self.command))

    def continued(self, at: int) -> None:
        """A line continued between two words does not start the next one."""
        if at == self._word and self._text.startswith(LINE_CONTINUATION, at):
            self._word = at + len(LINE_CONTINUATION)

    def separate(self, at: int) -> None:
        """Read past the `;`, `&`, `|` or line end at `at`; one of `>&`, `>|` and `&>` ends no
        command."""
        if self._in_word():
            return
        char = self._text[at]
        if self._in_test and self._joins_test(at):
            self._word = at + 1
        elif at > 0 and char in "&|" and self._text[at - 1] in "<>":
            self._word = at + 1
        elif not self._text.startswith("&>", at):
            self.start(at + 1)

    def _joins_test(self, at: int) -> bool:
        """Whether the character at `at` is of a `&&` or `||`, or a line end that a test may hold."""
        char = self._text[at]
        if char == "\n":
            return _test_goes_on(self._text, at)
        return char in "&|" and char in (self._text[at - 1], self._text[at + 1 : at + 2])

    def redirect(self, after: int) -> None:
        """A redirect's target may start at `after`."""
        if not self._in_word():
            self._word = after

    def glued(self, at: int, end: int) -> None:
        """Note the `(` at `at` when it is glued to a whole operator (`>>(`, `&>(`): it starts the
        target there, where one after a lone `>` or `<` starts a process."""
        if not self._in_word() and at > 1 and self._text[at - 2] in "<>&":
            self.apart.append(_Apart(at, end, at, self.command))

    def numbers(self, at: int, end: int) -> None:
        """Note the number range at `at`."""
        if not self._in_word():
            self._note(_Apart(at, end, self._word, self.command))

    def parenthesis(self, at: int) -> None:
        if self._text[at] == ")":
            self._close(at + 1)
        else:
            self._groups.append(self._opened(at))

    def _opened(self, at: int) -> int:
        """What the `(` at `at` opens."""
        if self._in_test and not self._in_word():
            self._note(_Apart(at, at, self._word, self.command))
            before = self._text[max(at - SHOWN_WORD, 0) : at]
            return HOLDS_TEST if BEFORE_TEST_GROUP.search(before) else READ_PAST
        if self._in_word() or self._map.arithmetic_end(at):
            return READ_PAST
        if self._opens_commands(at):
            self.start(at + 1)
            return HOLDS_COMMANDS
        if EMPTY_GROUP.match(self._text, at):
            return HOLDS_NOTHING
        if self._opens_array(at):
            return READ_PAST
        self.apart.append(_Apart(at, at, self._word, self.command))
        return len(self.apart) - 1

    def _opens_commands(self, at: int) -> bool:
        """Whether the `(` at `at` opens a subshell or a function's body."""
        if BEFORE_SUBSHELL.fullmatch(self._text, self.command, at):
            return True
        if self._function >= 0 and not self._text[self._function : at].strip():
            return True
        return NAMED_FUNCTION.fullmatch(self._text, self.command, at) is not None

    def _opens_array(self, at: int) -> bool:
        return (
            self._text[at - 1] == "="
            and ARRAY_COMMAND.match(self._text, self._program()) is not None
            and ARRAY_NAME.fullmatch(self._text, self._word, at) is not None
        )

    def _close(self, after: int) -> None:
        """Read past the `)` before `after`. A command starts there after a subshell, a `case`'s
        pattern, the words of a short loop, and a function's `()` when its `{` follows."""
        held = self._groups.pop() if self._groups else HOLDS_COMMANDS
        if held == HOLDS_NOTHING:
            self._function = after
            starts = FUNCTION_BODY.match(self._text, after) is not None
        elif held >= 0:
            self.apart[held] = group = self.apart[held]._replace(end=after)
            starts = group.at == group.word and self._ends_header(group.at)
        else:
            starts = held == HOLDS_COMMANDS
        if starts:
            self.start(after)
        elif held == HOLDS_TEST:
            self._word = after

    def _ends_header(self, at: int) -> bool:
        """Whether the group at `at` is a `case`'s first pattern or the words of a short loop."""
        program = self._program()
        if self._text.startswith("case", program):
            return (
                CASE_HEADER_END.search(self._text[max(program, at - SHOWN_WORD) : at]) is not None
            )
        return at == self._loop_words


class _UnreadError(Exception):
    """Where the code of a text ends cannot be told."""


@dataclass
class _Level:
    """What `_LiveCode` has met in one text or one `$(...)`: where a command starts, the open
    parentheses (each with whether commands stand in it) and how many of them hold none, the open
    `case`s, and the heredocs whose bodies follow the line, each with where its command starts; and
    its words (`_Words`)."""

    starts: list[int]
    words: _Words
    groups: list[bool] = field(default_factory=list)
    patterns: int = 0
    cases: int = 0
    heredocs: list[tuple[re.Match[str], int]] = field(default_factory=list)


class _ReadText(NamedTuple):
    """A text or a `$(...)` that `_LiveCode` followed, and where each command in it starts."""

    start: int
    end: int
    commands: list[int]


class _Handed(NamedTuple):
    """A text a shell reads that `_LiveCode` does not: where it stands, and which characters a
    backslash escapes in it before that shell gets it (None: none)."""

    start: int
    end: int
    escape: re.Pattern[str] | None


@dataclass
class _WordParts:
    """What `_LiveCode` has met of the words of a text, for `_shell_cut`: the texts it followed; the
    quotes, escapes and expansions, in which a shell cuts no word; the `$(...)`, backticks and
    `<(...)`, delimiters and all; and the texts a shell reads that it does not."""

    texts: list[_ReadText] = field(default_factory=list)
    whole: list[tuple[int, int]] = field(default_factory=list)
    inner: list[tuple[int, int]] = field(default_factory=list)
    handed: list[_Handed] = field(default_factory=list)

    def counts(self) -> tuple[int, int, int, int]:
        """How much is noted so far, for `cut_back`."""
        return len(self.texts), len(self.whole), len(self.inner), len(self.handed)

    def cut_back(self, counts: tuple[int, int, int, int]) -> None:
        """Forget what was noted since `counts`: of a text that could not be followed to its end."""
        texts, whole, inner, handed = counts
        del self.texts[texts:], self.whole[whole:], self.inner[inner:], self.handed[handed:]


class _LiveCode:
    """Where a shell text starts a command that the shell runs: in the text itself, inside its
    `$(...)`, backticks and unquoted heredoc bodies, and in the text of a shell's `-c`, which is
    read as a text of its own, with its own quotes. Nowhere else: not in a quoted text, a comment or
    a quoted heredoc. A text that it cannot follow to its end starts none.

    On the way it notes the words that bash and zsh read differently (`apart`) and what the words are
    made of (`parts`)."""

    def __init__(self, text: str, *, followed: bool = True) -> None:
        self._text = text
        self._starts: list[tuple[int, int]] = []  # each with where the text it stands in ends
        self._map = _TextMap(text, followed=followed)
        self._apart: list[_Apart] = []
        self._texts: list[str] = []
        self.parts = _WordParts()

    def starts(self) -> list[tuple[int, int]]:
        self._own_text(0, len(self._text))
        return self._starts

    def apart(self) -> tuple[list[_Apart], list[str]] | None:
        """The words that bash and zsh read differently, and the texts a shell reads that this
        reader does not, as that shell gets them: a heredoc's body, a `-c` text behind a wrapper,
        in double quotes or not followed. None when the whole text is not followed."""
        try:
            self._code(0, len(self._text), within=len(self._text))
        except (_UnreadError, RecursionError):
            return None
        return self._apart, self._texts

    def _own_text(
        self, start: int, end: int, until: int | None = None, given: str | None = None
    ) -> None:
        """Read text[start:end] as a text of its own, up to `until` when what follows is not known.
        `given` is that text as the shell gets it, when it is another."""
        known = len(self._starts), len(self._apart), len(self._texts)
        noted = self.parts.counts()
        try:
            self._code(start, end if until is None else until, within=end)
            followed = given is None
        except (_UnreadError, RecursionError):
            del self._starts[known[0] :]
            followed = False
        if not followed:
            del self._apart[known[1] :], self._texts[known[2] :]
            self.parts.cut_back(noted)
            self._texts.append(self._text[start:end] if given is None else given)
            self.parts.handed.append(_Handed(start, end, None))

    def _code(self, at: int, end: int, *, closes: str = "", within: int = 0) -> int:
        """Read code from `at` up to `end`, or to the `)` that `closes` a `$(`; gives where it ends.
        `within` is where its text ends when that is known only up to `end`."""
        start = at
        level = _Level([at], _Words(self._map, at, end))
        while at < end:
            self._command_start(at, end, level)
            char = self._text[at]
            if run := CODE_RUN.match(self._text, at, end):
                level.words.run(at, run.end())
                at = run.end()
            elif char in ";&|\n":
                at = self._separator(at, end, level)
            elif char == ")" and closes and not level.groups and not level.cases:
                break
            elif char in "()":
                at = self._parenthesis(at, level)
            elif char in "<>":
                at = self._redirect(at, end, level)
            elif char == "#":
                at = self._comment(at, end)
            else:
                at = self._word_part(at, end, level)
        open_yet = level.heredocs or level.groups or level.cases
        if at > end or (closes and at == end) or (open_yet and within <= end):
            raise _UnreadError
        self._starts += [(start, max(at, within)) for start in level.starts]
        starts = sorted({*level.starts, *level.words.starts})
        self.parts.texts.append(_ReadText(start, max(at, within), starts))
        level.words.finish()
        self._apart += [each._replace(text=(start, at)) for each in level.words.apart]
        return at

    def _command_start(self, at: int, end: int, level: _Level) -> None:
        """Take note of what a command that starts at `at` opens."""
        if at == level.starts[-1]:
            self._count_case(at, end, level)
        if at == level.words.command:
            level.words.enter()

    def _word_part(self, at: int, end: int, level: _Level) -> int:
        """Read past a quote or an expansion; one that holds the line end which starts a heredoc's
        body is not followed, nor is a process number that the shells read apart."""
        if NUMBER_READ_APART.match(self._text, at, end):
            raise _UnreadError
        after = self._expansion(at, end, level.starts[-1])
        level.words.continued(at)
        if level.heredocs and "\n" in self._text[at:after]:
            raise _UnreadError
        return after

    def _count_case(self, at: int, end: int, level: _Level) -> None:
        """Note a `case` or `esac` that is the program of the command that starts at `at`."""
        before = AT_PROGRAM.match(self._text, at, end)
        if before and (word := CASE_WORD.match(self._text, before.end(), end)):
            level.cases += 1 if word[1] == "case" else -1

    def _separator(self, at: int, end: int, level: _Level) -> int:
        """Read past a `;`, `&`, `|` or line end, and the heredoc bodies that a line end starts."""
        if self._text[at] == "\n" and level.heredocs:
            after = self._bodies(at + 1, end, level.heredocs)
            level.heredocs = []
            level.starts.append(after)
            level.words.start(after)
            return after
        level.words.separate(at)
        redirects = at > 0 and self._text[at - 1] in "<>"  # `>&`, `>|`
        if not level.patterns and not redirects:
            level.starts.append(at + 1)
        return at + 1

    def _parenthesis(self, at: int, level: _Level) -> int:
        """Read past a parenthesis: one at a program, the `)` of a `case` pattern and that of a
        function before its `{` start a command; an array's or a pattern's do not."""
        after = at + 1
        level.words.parenthesis(at)
        if self._text[at] == "(":
            opens = AT_PROGRAM.fullmatch(self._text, level.starts[-1], at) is not None
            level.groups.append(opens)
            level.patterns += not opens
        elif level.groups:
            level.patterns -= not level.groups.pop()
            opens = self._text[at - 1] == "(" and FUNCTION_BODY.match(self._text, after) is not None
        elif level.cases > 0:
            opens = True
        else:
            raise _UnreadError
        if opens:
            level.starts.append(after)
        return after

    def _redirect(self, at: int, end: int, level: _Level) -> int:
        """Read past `<` or `>`, the operator and delimiter of a heredoc, a `<(...)`, or a number
        range as zsh reads it."""
        if self._text.startswith("(", at + 1):
            after = self._code(at + 2, end, closes=")") + 1
            self.parts.inner.append((at, after))
            level.words.glued(at + 1, after)
            return after
        if numbers := NUMBER_RANGE.match(self._text, at, end):
            level.words.numbers(at, numbers.end())
            # bash reads the end of `<1-9>(...)` as a `>(...)`, whose commands it runs
            return at + 1 if self._text.startswith("(", numbers.end()) else numbers.end()
        level.words.redirect(at + 1)
        if self._text.startswith("<<<", at):
            return at + 3
        if not self._text.startswith("<<", at):
            return at + 1
        heredoc = HEREDOC_START.match(self._text, at, end)
        if heredoc is None:
            raise _UnreadError
        level.heredocs.append((heredoc, level.words.command))
        return heredoc.end()

    def _comment(self, at: int, end: int) -> int:
        """Read past a comment. A `#` anywhere but after a plain blank or separator, or after a
        line that is continued, is not followed."""
        before = self._text[max(at - 2, 0) : at]
        if before and (before[-1] not in " \t;&|\n" or before[:-1] == "\\"):
            raise _UnreadError
        line_end = self._text.find("\n", at, end)
        return end if line_end < 0 else line_end

    def _bodies(self, at: int, end: int, heredocs: Sequence[tuple[re.Match[str], int]]) -> int:
        """Read past the bodies of `heredocs`, which start at `at`: an unquoted one is expanded,
        and one with a line that is continued is not followed."""
        stop, line = at, at - 1
        for heredoc, command in heredocs:
            start = at
            while True:
                line_end = self._text.find("\n", at, end)
                stop = end if line_end < 0 else line_end
                body_line = self._text[at:stop]
                if (body_line.lstrip("\t") if heredoc["tabs"] else body_line) == heredoc["end"]:
                    break
                if line_end < 0 or (not heredoc["quote"] and body_line.endswith("\\")):
                    raise _UnreadError
                at = line_end + 1
            if not heredoc["quote"]:
                self._expanded(start, at, closes="")
            if self._map.feeds_shell(command, heredoc.span(), line):
                self._texts.append(_script(self._text[start:at], heredoc))
                escape = None if heredoc["quote"] else IN_BODY
                self.parts.handed.append(_Handed(start, at, escape))
            at = stop + 1
        return stop

    def _expansion(self, at: int, end: int, start: int) -> int:
        """Read past the quote, the expansion or the escaped character at `at`, in a command that
        starts at `start`."""
        text = self._text
        char = text[at]
        if char == "\\":
            if text[at + 1 : at + 2] == "\n" and text[at - 1] not in " \t":
                raise _UnreadError  # two lines joined inside a word
            if not text.startswith(LINE_CONTINUATION, at):
                self.parts.whole.append((at, at + 2))
            return at + 2
        if found := PLAIN_EXPANSION.match(text, at, end):
            self.parts.whole.append(found.span())
            return found.end()
        if char == "`" or text.startswith("$(", at):
            after = self._substitution(at, end)
            self.parts.inner.append((at, after))
            return after
        if text.startswith('$"', at):
            return at + 1
        if char not in ("'", '"'):
            raise _UnreadError
        return self._quoted(at, end, start)

    def _substitution(self, at: int, end: int) -> int:
        """Read past the `$(...)` or the backticks at `at`."""
        if self._text[at] == "`":
            return self._backticks(at, end)
        return self._code(at + 2, end, closes=")") + 1

    def _quoted(self, at: int, end: int, start: int) -> int:
        """Read past the quoted string at `at`, which may be the text of a shell's `-c`."""
        text = self._text
        char = text[at]
        close = (
            text.find("'", at + 1, end) if char == "'" else self._expanded(at + 1, end, closes='"')
        )
        if close < 0:
            raise _UnreadError
        self.parts.whole.append((at, close + 1))
        if SHELL_TEXT_OPTION.fullmatch(text, start, at):
            # in double quotes the text is known only up to its first expansion or escape
            known = QUOTED_RUN.match(text, at + 1, close) if char == '"' else None
            until = close if char == "'" else known.end() if known else at + 1
            given = self._shell_text(at, close)
            whole = until == close and given == text[at + 1 : close]
            self._own_text(at + 1, close, until, None if whole else given)
        elif _before_shell_text(text, start, at):
            self._texts.append(self._shell_text(at, close))
        return close + 1

    def _shell_text(self, at: int, close: int) -> str:
        """The text of a shell's `-c`, whose word starts with the quoted string from `at` to `close`,
        as the shell gets it: the word may go on after the string."""
        inside = self._text[at + 1 : close]
        if self._text[at] == '"':
            inside = _unescaped(inside, IN_DOUBLE_QUOTES)
        return inside + _unquoted_word(self._text, close + 1)

    def _expanded(self, at: int, end: int, *, closes: str) -> int:
        """Read a text in which only expansions are live, from `at` to the quote that closes it, or
        to `end` for a heredoc's body; gives where it ends."""
        while at < end:
            char = self._text[at]
            if char == closes:
                return at
            if run := QUOTED_RUN.match(self._text, at, end):
                at = run.end()
            elif char == '"' or (char == "$" and self._text[at + 1 : at + 2] in ("'", '"')):
                at += 1
            else:
                at = self._expansion(at, end, at)
        if closes or at > end:
            raise _UnreadError
        return at

    def _backticks(self, at: int, end: int) -> int:
        """Read past the command in backticks at `at`: a text of its own, unless it holds an escape,
        which is undone before it is read."""
        inside = IN_BACKTICKS.match(self._text, at + 1, end)
        stop = inside.end() if inside else end
        if stop >= end:
            raise _UnreadError
        if "\\" not in self._text[at:stop]:
            self._own_text(at + 1, stop)
        else:
            self._texts.append(_unescaped(self._text[at + 1 : stop], IN_BODY))
            self.parts.handed.append(_Handed(at + 1, stop, IN_BODY))
        return stop + 1


@functools.lru_cache(maxsize=16)  # each rule and each zone asks for a call's text again
def _shell_cut(text: str, depth: int = 0, *, operands: bool = False) -> str:
    """`text`, equally long, with `_` for each blank and separator at which the shell cuts no word: in
    live code (`_LiveCode`) those in quotes, in an expansion or behind a backslash. A reader that drops
    the quotes and splits at blanks then finds the program behind any word that may stand in front of
    one. A text a shell runs in it (`sh -c '...'`, `eval`, a heredoc for a shell) is read with its own
    quotes, and what is no code is left as it is. In front of a program an assignment is written as a
    plain one (`A[0]=`, `A+=`), and what follows a `$(...)` in its word as blanks, since such a reader
    cuts there. The braces of a `${NAME}` or `${NAME:-word}` stay where no program follows: some readers
    know a variable by them, and `_braces_joined` writes them over for the others.

    An option in front may take no value, so that the word after it is the program (`sudo -E rm`): with
    `operands`, what stands behind the first word that names one of CHANGES_FILES stays as it is.

    A text that cannot be followed is taken for live code everywhere (`_cut_anywhere`)."""
    if not MAY_HOLD_A_CUT.search(text):
        return text
    for spelling in _plain_spellings(text) if depth < MOST_CUTS else ():
        code = _LiveCode(spelling)
        if code.apart() is not None:
            return _CutWords(text, spelling, code.parts, depth, operands=operands).written()
    return _cut_anywhere(text)


def _plain_spellings(text: str) -> Iterator[str]:
    """`text`, and equally long with what `_LiveCode` does not follow in a word written as what it does:
    a `$'...'` as a `'...'` with no quote in it, and a line end behind a backslash as letters where it
    joins two parts of a word, else as blanks. Outside its quoted strings first, then anywhere: a
    `"$(...)"` holds code too."""

    def plain(found: re.Match[str]) -> str:
        whole = found[0]
        if whole.startswith("$'"):
            return "_'" + re.sub(r"[\\']", "_", whole[2:-1]) + "'"
        if whole != LINE_CONTINUATION:
            return whole
        before, after = text[: found.start()][-1:], text[found.end() :][:1]
        inside = before and after and not CUTS_A_WORD.search(before + after)
        return "__" if inside else "  "

    yield text
    yield from dict.fromkeys(each.sub(plain, text) for each in (OPAQUE, UNFOLLOWED_IN_A_WORD))


def _cut_anywhere(text: str) -> str:
    """`_shell_cut` of a text whose code is not known: every value that may stand in front of a
    program is one word, wherever it is."""

    def whole(found: re.Match[str]) -> str:
        name = NOT_IN_A_VARIABLE.sub("_", found["name"] or "")
        before = found[0][len(name) : found.start("value") - found.start()]
        if found["option"]:  # or an argument of the program (`rm -rf "${HOME}"`)
            value = CUTS_IN_QUOTES.sub(lambda cut: "_" if cut["cut"] else cut[0], found["value"])
        else:
            value = CUTS_A_FRONT_WORD.sub("_", found["value"])
        return name + before + value

    return FRONT_WORD.sub(whole, text)


class _CutWords:
    """`_shell_cut` of a text that `_LiveCode` followed in some `spelling` of it, equally long."""

    def __init__(
        self, text: str, spelling: str, parts: _WordParts, depth: int, *, operands: bool
    ) -> None:
        self._text, self._depth, self._parts, self._operands = text, depth, parts, operands
        self._inner = frozenset(parts.inner)
        self._spelling = spelling.replace(LINE_CONTINUATION, "  ")  # between two words
        self._written = list(text)
        # the words a shell reads as a text of its own: where, and where each character it gets is
        self._quoted: list[tuple[int, int, list[int]]] = []

    def written(self) -> str:
        self._join_whole()
        for read, spans in self._by_text():
            flat = self._flat(read, spans)
            inner = [span for span in spans if span in self._inner]
            for command, following in itertools.pairwise((*read.commands, read.end)):
                start, end = command - read.start, max(command, following) - read.start
                line_end = flat.find("\n", start, end)
                words = FLAT_WORD.finditer(flat, start, end if line_end < 0 else line_end)
                self._command([(read.start + each.start(), each[0]) for each in words], inner)
        self._read_handed()
        return "".join(self._written)

    def _join_whole(self) -> None:
        """Write `_` for each cut in the quotes, but not in the `$(...)` in them."""
        whole = bytearray(len(self._text))
        spans = [(start, -end, 1) for start, end in self._parts.whole]
        spans += [(start, -end, 0) for start, end in self._parts.inner]
        spans += [(read.start, -read.end, 0) for read in self._parts.texts]
        for start, back, joins in sorted(spans):
            whole[start:-back] = bytes([joins]) * (-back - start)
        for found in CUTS_IN_QUOTES.finditer(self._text):
            if found["cut"] and whole[found.start()]:
                self._written[found.start()] = "_"

    def _by_text(self) -> list[tuple[_ReadText, list[tuple[int, int]]]]:
        """Each text that was followed, with the quotes and expansions of its own words in order: not
        those of a text in it."""
        texts = sorted(self._parts.texts, key=lambda read: (read.start, -read.end))
        found: list[tuple[_ReadText, list[tuple[int, int]]]] = [(read, []) for read in texts]
        opened: list[int] = []
        following = 0
        spans = sorted((*self._parts.whole, *self._inner), key=lambda span: (span[0], -span[1]))
        for span in spans:
            while following < len(texts) and texts[following].start <= span[0]:
                opened.append(following)
                following += 1
            while opened and texts[opened[-1]].end <= span[0]:
                opened.pop()
            if opened:
                found[opened[-1]][1].append(span)
        return found

    def _flat(self, read: _ReadText, spans: Iterable[tuple[int, int]]) -> str:
        """The text, equally long, with nothing in it that cuts a word where the shell cuts none."""
        parts, at = [], read.start
        for start, end in spans:
            if start >= at:
                piece = self._spelling[start:end]
                parts += [self._spelling[at:start], CUTS_A_FLAT_WORD.sub("_", piece)]
                at = end
        return "".join([*parts, self._spelling[at : read.end]])

    def _command(self, flat: Sequence[tuple[int, str]], inner: Sequence[tuple[int, int]]) -> None:
        """Write the words in front of the program of a command, and take note of those a shell reads
        as a text. `flat` are its words (`_flat`) with where each stands, `inner` the `$(...)` and the
        like of the text's own words."""
        if flat and flat[0][1] == "function":
            flat = flat[2:]  # its name: what follows opens its body
        words = [_plainly_named(_unquoted(word)) for _, word in flat]
        places = [(start, start + len(word)) for start, word in flat]
        head = _command_head(words)
        texts = set(_handed_words(words, head))
        for index in texts:
            start, end = places[index]
            given = _given_places(self._text, start, _inner_of(inner, start, end))
            self._quoted.append((start, end, given))
        changes = (index for index in head.indices if _basename(words[index]) in CHANGES_FILES)
        program = next(changes, len(words)) if self._operands else len(words)
        for index in head.indices if head.open else head.indices[:-1]:
            if index not in texts and index < program:
                start, end = places[index]
                self._front_word(start, end, _inner_of(inner, start, end))

    def _front_word(self, start: int, end: int, inner: Sequence[tuple[int, int]]) -> None:
        """Write a word in front of a program so that no part of it is read as one."""
        if assigned := FRONT_ASSIGNMENT.match(self._text, start, end):
            name = NOT_IN_A_VARIABLE.sub("_", assigned[1])
            self._written[start : start + len(name)] = name
        if end - start > 1:  # not the `{` that opens a group
            for index in range(start, inner[0][0]):
                if self._text[index] in "{}`":
                    self._written[index] = "_"
        for (_, at), (following, _) in itertools.pairwise(inner):
            for index in range(at, following):
                if self._text[index] not in "'\"":
                    self._written[index] = " " if following == end else "_"

    def _read_handed(self) -> None:
        """Write each text a shell reads as `_shell_cut` reads it on its own."""
        handed = [
            (start, end, _unescaped_places(self._text, start, end, escape))
            for start, end, escape in self._parts.handed
        ]
        read_to = 0
        for start, end, places in sorted(
            (*self._quoted, *handed), key=lambda each: (each[0], -each[1])
        ):
            if start < read_to:
                continue
            read_to = end
            given = "".join(self._text[at] for at in places)
            self._written[start:end] = self._text[start:end]
            read = _shell_cut(given, self._depth + 1, operands=self._operands)
            for at, was, cut in zip(places, given, read, strict=True):
                if cut != was:
                    self._written[at] = cut


def _inner_of(inner: Sequence[tuple[int, int]], start: int, end: int) -> list[tuple[int, int]]:
    """Those of the sorted spans `inner` that stand in the word text[start:end] and in no other of
    them, and the word's end as an empty one."""
    found, at = [], start
    for index in range(bisect.bisect_left(inner, (start, start)), len(inner)):
        opened, closed = inner[index]
        if opened >= end:
            break
        if opened >= at:
            found.append((opened, closed))
            at = closed
    return [*found, (end, end)]


def _plainly_named(word: str) -> str:
    """`word` with the name of an assignment to an item, or of one that adds, as a plain name."""
    assigned = FRONT_ASSIGNMENT.match(word)
    if assigned is None:
        return word
    return NOT_IN_A_VARIABLE.sub("_", assigned[1]) + word[assigned.end(1) :]


def _unescaped_places(text: str, start: int, end: int, escape: re.Pattern[str] | None) -> list[int]:
    """Where the characters of text[start:end] stand that are left once each `escape` is undone, a
    continued line joined (`_unescaped`)."""
    dropped: set[int] = set()
    for found in escape.finditer(text, start, end) if escape else ():
        dropped.update(range(found.start(), found.end() if found[1] == "\n" else found.start(1)))
    return [at for at in range(start, end) if at not in dropped]


def _given_places(text: str, start: int, inner: Iterable[tuple[int, int]]) -> list[int]:
    """Where the characters stand that a command gets of the word at `start`: no quote of it, no
    backslash that escapes, no line end that one joins. The spans `inner` (`_inner_of`) are kept as
    they are."""
    places: list[int] = []
    at, quote = start, ""  # the quote that is open: `'`, `"`, `$'` or `$"`
    for opened, closed in inner:
        while at < opened:
            escapes = IN_DOUBLE_QUOTES if quote.endswith('"') else ANY_ESCAPE
            opens = None if quote else OPENS_A_QUOTE.match(text, at)
            if opens:
                at, quote = opens.end(), opens[0]
            elif quote and text[at] == quote[-1]:
                at, quote = at + 1, ""
            elif quote != "'" and escapes.match(text, at):
                places += [] if text[at + 1] == "\n" else [at + 1]
                at += 2
            else:
                places.append(at)
                at += 1
        places += range(opened, closed)
        at = closed
    return places


def _handed_words(words: Sequence[str], head: _Head) -> Iterator[int]:
    """The indices of the words of one simple command that a shell reads as a text of its own: the
    string of a `sh -c`, `su -c` and the like and a shell's here-string, wherever that stands, the
    string of an `env -S`, and what is given to a wrapper that runs its words as a text
    (RUNS_WORDS_AS_TEXT), but the value of an option."""
    in_head = set(head.indices)
    strings = splits = shell = False
    valued: frozenset[str] | None = None  # the options of the last wrapper of RUNS_WORDS_AS_TEXT
    for index, word in enumerate(words):
        before = words[index - 1] if index else ""
        if (
            ((shell or strings) and (_holds_c(before) or before in COMMAND_OPTIONS))
            or (shell and (word.startswith(HERE_STRING) or before.endswith(HERE_STRING)))
            or (splits and (_after_split_option(word) or _wants_split_string(before)))
            or (valued is not None and before not in valued)
        ):
            yield index
        name = _basename(word)
        shell = shell or name in SHELLS
        strings = strings or (index in in_head and name in STRING_OPTION_RUNNERS)
        splits = splits or (index in in_head and name == ENV)
        if index in in_head and name in RUNS_WORDS_AS_TEXT:
            syntax = _WRAPPER_COMMANDS.WRAPPER_SYNTAX.get(name)
            valued = syntax.valued if syntax else frozenset()


def _wants_split_string(option: str) -> bool:
    """Whether env's `option` takes the next word as its split string (`-S`, `-iS`, `--split`)."""
    if option.startswith("--"):
        return len(option) > 2 and SPLIT_STRING.startswith(option[2:])
    return _after_split_option(option) == ""


def _braces_joined(cut: str) -> str:
    """A `_shell_cut`, equally long, for a reader that splits at braces too: those of a `${...}` as
    `_`. The other readers know a variable by them."""
    return BRACED.sub(r"$_\1_", cut)


def _judged_cut(text: str, command: str, *, operands: bool = False) -> str:
    """`_shell_cut` for `text`, what the guard judges of `command`: where that is the command with parts
    of it written over, what the whole command tells of the rest."""
    if len(text) != len(command):
        return _shell_cut(text, operands=operands)
    cuts = _shell_cut(command, operands=operands)
    return "".join(
        cut if own == was else own for own, was, cut in zip(text, command, cuts, strict=True)
    )


class _UnreadWord(NamedTuple):
    """A word where a file may be written that bash and zsh read differently, and whether the guard
    followed the text it stands in."""

    word: str
    followed: bool


def _word_shown(text: str, start: int, at: int, closes: Mapping[int, int]) -> str:
    """The word at `start` whose first differing character is at `at`, to its end or SHOWN_WORD."""
    end = at
    while end < min(len(text), start + SHOWN_WORD):
        if part := NUMBER_RANGE.match(text, end) or WORD_RUN.match(text, end):
            end = part.end()
        elif text[end] == "(" and end in closes:
            end = closes[end] + 1
        else:
            break
    return " ".join(text[start : max(end, at + 1)].split())[:SHOWN_WORD]


def _target_operator(text: str, start: int, word: int) -> str:
    """`>` when the word at `word`, in the command that starts at `start`, is where a redirect
    writes, `<` when it is what one reads, else empty."""
    at = word
    while at > start and (text[at - 1] in BLANKS or text.startswith(LINE_CONTINUATION, at - 2)):
        at -= 1 if text[at - 1] in BLANKS else 2
    if at > start and text[at - 1] in "|&!":
        at -= 1
        return ">" if at > start and text[at - 1] == ">" else ""
    return text[at - 1] if at > start and text[at - 1] in "<>" else ""


class _ReadCommands:
    """The commands of one text, for its words that bash and zsh read differently (`places`): which
    of them only read. The scanner reads the text with each such word written as a plain one."""

    def __init__(
        self, text: str, span: tuple[int, int], places: Sequence[_Apart], zone: _Zone, cwd: str
    ) -> None:
        self._text, self._zone, self._cwd = text, zone, cwd
        self._offset, end = span
        self._commands = _scanned_commands(_scannable(self._plain(places, end)))
        self._words = sorted(
            (word.start, word.end, at)
            for at, each in enumerate(self._commands or ())
            for word in each.words
        )
        self._starts = sorted(
            (each.start, at) for at, each in enumerate(self._commands or ()) if each.start >= 0
        )
        self._reads: dict[int, bool] = {}

    def _plain(self, places: Sequence[_Apart], end: int) -> str:
        """The text, of the same length, with every group and number range read as letters."""
        parts, at = [], self._offset
        for place in places:
            if place.at >= at:
                group = NOT_IN_A_NAME.sub("_", self._text[place.at : place.end])
                parts += [self._text[at : place.at], group]
                at = place.end
        return "".join([*parts, self._text[at:end]])

    def allows(self, place: _Apart) -> bool:
        """Whether no file is written by the word at `place`: it is no target of a redirect that
        writes, and its command only reads, takes a pattern there (PATTERN_HEADS) or is a git
        command with a format (`%(refname)`). A command the scanner does not follow, or gives as
        a part of another one, is judged by its first word."""
        operator = _target_operator(self._text, place.command, place.word)
        if operator == ">":
            return False
        head = PROGRAM_WORD.match(self._text, _program_start(self._text, place.command))
        name = head["name"] if head else ""
        if name in PATTERN_HEADS or (name == "git" and self._text[place.at - 1] == "%"):
            return True
        if self._commands is None:
            return name in READ_COMMANDS
        at = self._command_at(place, input_file=operator == "<")
        if at is None:
            return False
        first = _proper_words(self._commands[at].words)[:1]
        # the scanner reads a loop's header and its first command as one
        headed = first and first[0].value in PATTERN_HEADS
        if headed or not self._starts_at(self._commands[at], place.command):
            return name in READ_COMMANDS
        return self._is_git_format(at, place) or self._only_reads(at)

    def _is_git_format(self, at: int, place: _Apart) -> bool:
        """Whether the word at `place` is a format (`%(refname)`) among the words of the git that the
        command at `at` runs, behind any wrappers and assignments."""
        if self._commands is None or self._text[place.at - 1] != "%":
            return False
        words = self._commands[at].words
        program = _WRAPPER_COMMANDS.unwrapped([word.value or word.raw for word in words]).command
        start = words[-len(program)].start if program else 0
        return program[:1] == ["git"] and place.at - self._offset >= start

    def _starts_at(self, scanned: _SimpleCommand, command: int) -> bool:
        """Whether the scanner's command starts where `_LiveCode` has its start, but for blanks."""
        start, end = sorted((scanned.start + self._offset, command))
        return not self._text[start:end].strip()

    def _command_at(self, place: _Apart, *, input_file: bool) -> int | None:
        """Which command has the word at `place`, or reads it as its input; None for no command."""
        start = place.word - self._offset
        if input_file:
            found = bisect.bisect_right(self._starts, (start, len(self._words) + 1)) - 1
            return self._starts[found][1] if found >= 0 else None
        # past every word that starts there, one that ends the text too
        after = place.at - self._offset, len(self._text) + 1
        found = bisect.bisect_right(self._words, after) - 1
        if found < 0 or place.at - self._offset >= self._words[found][1]:
            return None
        return self._words[found][2]

    def _only_reads(self, at: int) -> bool:
        if at not in self._reads and self._commands is not None:
            each = self._commands[at]
            words = _unwrap(_proper_words(each.words), self._zone)
            name = _program_name(words[0], self._zone) if words else None
            self._reads[at] = name not in WRITING_READERS and _command_only_reads(
                each, self._zone, self._cwd
            )
        return self._reads[at]


def _written_apart(text: str, places: Sequence[_Apart], zone: _Zone, cwd: str) -> str | None:
    """The first of the words at `places` that stands where a file is written."""
    ordered = sorted(places)
    texts: dict[tuple[int, int], list[_Apart]] = {}
    for place in ordered:
        texts.setdefault(place.text, []).append(place)
    for span, own in texts.items():
        first, last = (bisect.bisect_left(ordered, (at,)) for at in span)
        commands = _ReadCommands(text, span, ordered[first:last], zone, cwd)
        for place in own:
            if not commands.allows(place):
                return _word_shown(text, place.word, place.at, _TextMap(text).closes)
    return None


def _hidden(found: re.Match[str]) -> str:
    """Letters in the place of what was found."""
    return "Q" * len(found[0])


class _Unfollowed:
    """A text `_LiveCode` does not follow, with what the guard can still tell is no code taken out:
    quoted heredoc bodies, quoted strings, escaped characters and comments."""

    def __init__(self, text: str) -> None:
        self._text = text
        self._map = _TextMap(text)
        self.texts: list[str] = []  # what a shell reads in it as a text of its own
        self._bodies: list[tuple[int, int]] = []  # unquoted: each searched on its own
        self._code = OPAQUE.sub(self._opaque, self._without_heredocs())
        self._plain = _TextMap(self._code)
        self._loop = -1, False  # the last loop asked for, and whether it exempts its words

    def _without_heredocs(self) -> str:
        """The text with its heredocs blanked, operator and body: a quote in one pairs with none
        outside."""
        spans = []
        for found in HEREDOC_BODY.finditer(self._text):
            start, end = found.span("body")
            if found.end() == end:  # its end is not told: what follows may be code
                continue
            opener = found.start(), found.end("end") + (found[2] in {"'", '"'})
            spans += [opener, (start, end)]
            commands = self._commands(opener[0])
            if any(self._map.feeds_shell(each, opener, start - 1) for each in commands):
                self.texts.append(_unescaped(self._text[start:end], IN_BODY))
            elif not found[2]:
                self._bodies.append((start, end))
        return _blank(self._text, spans)

    def _commands(self, opened: int) -> Iterator[int]:
        """Where the command of the heredoc that is opened at `opened` may start on its line: at the
        last separator, or behind a header after it (`for f (a b) bash`) when a shell stands there."""
        line = self._text.rfind("\n", 0, opened) + 1
        code = OPAQUE.sub(_hidden, self._text[line:opened])
        cuts = COMMAND_CUT.finditer(INNER_PARENTHESES.sub(_hidden, code))
        command = max((found.end() for found in cuts), default=0)
        yield line + command
        program, _ = self._map.program(line + command)
        for found in HEADER_CLOSE.finditer(code, command):
            if line + found.end() > program:
                program, name = self._map.program(line + found.end())
                if name in FED_SHELLS | SHELL_CARRIERS:
                    yield line + found.end()

    def _opaque(self, found: re.Match[str]) -> str:
        """What stands for a quoted string, an escaped character or a comment."""
        whole = found[0]
        before = self._text[max(found.start() - 1, 0) : found.start()]
        between = whole == LINE_CONTINUATION and before in {"", *" \t\n;&|"}
        if between or whole.startswith("#"):
            return " " * len(whole)
        if whole[0] in "'\"" and _before_shell_text(self._text, 0, found.start()):
            self.texts.append(_unquoted_word(self._text, found.start()))
        elif whole.startswith('"') and whole != self._text and ("$(" in whole or "`" in whole):
            self.texts.append(whole)
        return "Q" * len(whole)

    def word(self) -> str | None:
        """The first word in it that bash and zsh may read differently, wherever it stands but in
        a test, arithmetic, or the header of a loop or a `case` (PATTERN_HEADS)."""
        braces = FULL_BRACES.search(self._code)
        read = None if braces else _LiveCode(self._code, followed=False).apart()
        if read is None:
            found = [(0, self._code, _first_apart(self._code))]
        else:
            places, texts = read
            self.texts += texts
            written = (each.at for each in places if not self._in_a_header(each))
            found = [(0, self._code, min(written, default=None))]
        bodies = ((start, self._text[start:end]) for start, end in self._bodies)
        found += [(start, body, _first_apart(body)) for start, body in bodies]
        for offset, part, at in found:
            if at is not None:
                start = 1 + max(part.rfind(char, 0, at) for char in " \t\n;&|()<>")
                return _word_shown(self._text, offset + start, offset + at, self._map.closes)
        return None

    def _in_a_header(self, place: _Apart) -> bool:
        head = PROGRAM_WORD.match(self._code, _program_start(self._code, place.command))
        if head is None or head["name"] not in PATTERN_HEADS:
            return False
        if _target_operator(self._code, place.command, place.word) == ">":
            return False
        return head["name"] == "case" or self._loop_exempts(place)

    def _loop_exempts(self, place: _Apart) -> bool:
        """Whether the loop that `place` stands in the header of exempts its words, found once."""
        if self._loop[0] != place.command:
            ends = (self._code.find(each, place.end) for each in ";\n")
            end = min((each for each in ends if each >= 0), default=len(self._code))
            self._loop = place.command, self._plain.exempts(place.command, end)
        return self._loop[1]


def _first_apart(code: str) -> int | None:
    """Where a text that is not followed first holds what bash and zsh may read differently."""
    names = (found.start() for found in WORD_START_NAME.finditer(code) if _unknown_home(found[1]))
    places = [
        *itertools.islice(_PlainCode(code).groups(), 1),
        *(found.start() for found in itertools.islice(NUMBER_RANGE.finditer(code), 1)),
        *itertools.islice(names, 1),
    ]
    return min(places, default=None)


class _PlainCode:
    """A text whose code cannot be followed, read by what stands right before each parenthesis."""

    def __init__(self, code: str) -> None:
        self._code = code
        self._map = _TextMap(code)
        self._cuts = [found.end() for found in re.finditer(r"[;&|()\n]", code)]
        self._backticks = [found.start() for found in re.finditer("`", code)]
        self._found = -1, -1  # the last command asked for, and its program

    def groups(self) -> Iterator[int]:
        """Each `(` that is a part of a word: one that opens no command, array or arithmetic."""
        read_past = 0
        for found in GROUP_OR_TEST.finditer(self._code):
            at = found.start()
            if at < read_past:
                continue
            if found[0] == "[[":
                if at == self._program(max(self._command(at), read_past)):
                    read_past = self._map.test_end(at)
            elif arithmetic := self._map.arithmetic_end(at):
                read_past = arithmetic
            elif not self._opens(at):
                yield at

    def _opens(self, at: int) -> bool:
        before = at
        while before and self._code[before - 1] in BLANKS:
            before -= 1
        last, operator = (
            self._code[max(before - 1, 0) : before],
            self._code[max(before - 2, 0) : before],
        )
        glued = before == at
        if last in "\n;(":  # or the text's start
            return True
        if last in "&|":
            return operator[0] not in "<>"
        if last in "<>":  # `>(ls)` is a process, `>>(a|b)` and `> (a|b)` a target
            return glued and (len(operator) == 1 or operator[0] not in "<>&")
        if last == ")":
            return not self._ends_an_expansion(before - 1)
        if last == "`":
            return bisect.bisect_left(self._backticks, before) % 2 == 1
        if glued and last in "${=":
            return self._glued_opens(at, last)
        return not glued and self._after_an_opener(at)

    def _ends_an_expansion(self, close: int) -> bool:
        """Whether the `)` at `close` ends a `$(...)`, a `<(...)` or an array: a word's end."""
        opened = self._opened_by.get(close, 0)
        return opened > 0 and self._code[opened - 1] in "$<>="

    @functools.cached_property
    def _opened_by(self) -> dict[int, int]:
        return {close: opened for opened, close in self._map.closes.items()}

    def _command(self, at: int) -> int:
        found = bisect.bisect_right(self._cuts, at)
        return self._cuts[found - 1] if found else 0

    def _program(self, command: int) -> int:
        """Where the program of the command at `command` starts, looked for once."""
        if self._found[0] != command:
            self._found = command, _program_start(self._code, command)
        return self._found[1]

    def _glued_opens(self, at: int, last: str) -> bool:
        """`$(ls)`, the flags of a `${(f)x}` and an array's `a=(x)`, but no `{(a),b}` or
        `of=(a)`."""
        if last == "{":
            return self._code[max(at - 2, 0)] == "$"
        if last == "=":
            program = _program_start(self._code, self._command(at))
            word = 1 + max(self._code.rfind(char, program, at) for char in BLANKS)
            array = ARRAY_NAME.fullmatch(self._code, max(word, program), at)
            return array is not None and ARRAY_COMMAND.match(self._code, program) is not None
        return True

    def _after_an_opener(self, at: int) -> bool:
        """Whether only words that open a command stand before the `(` in its command, or it is a
        `case`'s first pattern or the arithmetic of a loop."""
        command = self._command(at)
        if BEFORE_SUBSHELL.fullmatch(self._code, command, at):
            return True
        head = PROGRAM_WORD.match(self._code, _program_start(self._code, command), at)
        if head is None or head["name"] not in {"case", "for"}:
            return False
        if head["name"] == "for":
            return self._code.startswith("((", at)
        return CASE_HEADER_END.search(self._code, command, at) is not None


def _unread_word(text: str, zone: _Zone, cwd: str, depth: int = 0) -> _UnreadWord | None:
    """The first word of a command text, or of a text a shell reads in it, that bash and zsh read
    differently and that stands where a file is written. In a text the guard cannot follow, any such
    word counts; past MAX_SHELL_DEPTH, also one in quotes."""
    if not MAY_READ_APART.search(text):
        return None
    read = _LiveCode(text).apart() if depth < MAX_SHELL_DEPTH else None
    if read is not None:
        places, texts = read
        word = _written_apart(text, places, zone, cwd)
    elif depth < MAX_SHELL_DEPTH:
        unfollowed = _Unfollowed(text)
        word, texts = unfollowed.word(), unfollowed.texts
    else:
        at, texts = _first_apart(text), []
        word = None if at is None else _word_shown(text, at, at, {})
    if word is not None:
        return _UnreadWord(word, followed=read is not None)
    inner = (_unread_word(each, zone, cwd, depth + 1) for each in texts)
    return next((found for found in inner if found is not None), None)


def _within(at: int, spans: Iterable[tuple[int, int]]) -> bool:
    return any(start <= at < end for start, end in spans)


def _pipelines(commands: Sequence[_SimpleCommand]) -> Iterator[list[_SimpleCommand]]:
    """The commands in runs joined by pipes; a command with no pipe is a run of its own."""
    run: list[_SimpleCommand] = []
    for command in commands:
        if run and not command.after_pipe:
            yield run
            run = []
        run.append(command)
    if run:
        yield run


def _filters(run: Sequence[_SimpleCommand], reader: _SimpleCommand, zone: _Zone) -> bool:
    """Whether every command of a pipeline after the reader only prints what it reads
    (`_prints_only`), so no path the reader prints is acted on (`| xargs rm`, `| sh`,
    `| sed 's/^/rm /e'`). A command before the reader only feeds its input: it is judged on its
    own words, which stay unblanked unless it is a read itself."""
    return all(
        command.start <= reader.start or _prints_only(command.words, zone) for command in run
    )


def _prints_to_the_terminal(each: _SimpleCommand) -> bool:
    """Whether one simple command, taken alone, is named plainly (no quote, backslash or path in
    its name, no assignment before it), is a command of READ_COMMANDS or PIPE_FILTERS or a `find`
    without actions (`_find_acts`), and writes no file but `/dev/null` (a descriptor like `>&2` is
    no file). A `sort` or `uniq` has no word that may expand to more; a `sort` has only the
    options of `_sort_reads` (one may run a program or name a file), a `uniq` those of
    `_uniq_prints`."""
    words = each.words
    if not words or each.writes:
        return False
    name = words[0]
    if name.value is None or name.value != name.raw:
        return False
    if name.value == "find":
        return not _find_acts(words[1:])
    args = words[1:]
    if name.value in ("sort", "uniq") and (
        _may_expand(args) or any(word.value is None for word in args)
    ):
        return False
    if name.value == "sort" and not _sort_reads(args):
        return False
    if name.value == "uniq" and not _uniq_prints(args):
        return False
    return name.value in READ_COMMANDS or name.value in PIPE_FILTERS


def _uniq_prints(args: Sequence[_ShellWord]) -> bool:
    """Whether a `uniq` only prints: at most one operand (`_uniq_reads`; the second is its output
    file) and no option but those that take no value (UNIQ_FLAGS, or a count `-1`). An option it
    does not list is no proof: it may name the output (`--output=f`)."""
    values = [word.value or "" for word in args]
    return _uniq_reads(args) and all(
        set(value[1:]) <= UNIQ_FLAGS or value[1:].isdigit()
        for value in values
        if value.startswith("-") and value != "-"
    )


def _printing_commands(commands: Sequence[_SimpleCommand]) -> Iterator[_SimpleCommand]:
    """The commands of a scanned text whose output only reaches the terminal: the command itself
    and every command after it in its pipeline print (`_prints_to_the_terminal`), so nothing it
    prints is written to a file, handed to a program that acts on it (`| sh`, `| xargs`, `| tee`,
    `| while read`) or kept by the shell. A command that starts a pipeline is named only when the
    whole pipeline prints; a command in the middle, when the rest of it does. What the command
    reads or runs before it prints is not judged here: only where its output goes."""
    for run in _pipelines(commands):
        rest_prints = True  # whether every command after this one prints, found from the end
        named = []
        for each in reversed(run):
            rest_prints = rest_prints and _prints_to_the_terminal(each)
            named.append(rest_prints)
        for each, from_here in zip(run, reversed(named), strict=True):
            if from_here:
                yield each


def _prints_only(words: Sequence[_ShellWord], zone: _Zone) -> bool:
    """A PIPE_FILTERS command, or a sed whose scripts run nothing and write no file
    (`_sed_prints_only`), and for a zone with `shell_reads` one of its `readers` that writes and
    runs nothing (`_reader_acts`). A sed `-i` edits only its own operands, which are never blanked
    as reads."""
    if not words:
        return False
    if words[0].value in PIPE_FILTERS:
        return True
    if zone.shell_reads:
        name = _program_name(words[0], zone)
        if name in PIPE_FILTERS or (name in zone.readers and not _reader_acts(name, words[1:])):
            return True
        if name == "xargs" and _xargs_prints_only(words[1:], zone):
            return True
    return words[0].value == "sed" and _sed_prints_only(words[1:])


def _xargs_prints_only(args: Sequence[_ShellWord], zone: _Zone) -> bool:
    """Whether an `xargs`, by its arguments, only prints: options it knows (XARGS_FLAGS and the
    like), then a reader in XARGS_READERS by name or in TRUSTED_READER_FOLDERS. xargs appends the
    words it reads to that reader's own, so no word of them can make it write or run."""
    command = _xargs_command(args)
    return bool(command) and _program_name(command[0], zone) in XARGS_READERS


def _xargs_command(args: Sequence[_ShellWord]) -> Sequence[_ShellWord]:
    """The command an xargs runs, after the options `_xargs_option_length` reads; none when an
    option is not one of them."""
    at = 0
    while at < len(args):
        value = args[at].value
        if value is None:
            return []
        if value == "--":
            return args[at + 1 :]
        if not value.startswith("-"):
            return args[at:]
        length = _xargs_option_length(value)
        if length == 0:
            return []
        at += length
    return []


def _xargs_option_length(option: str) -> int:
    """How many words an xargs option takes, its value included; 0 for one it does not know."""
    if option.startswith("--"):
        name, equals, _ = option[2:].partition("=")
        if name in XARGS_LONG_FLAGS and not equals:
            return 1
        return (1 if equals else 2) if name in XARGS_LONG_VALUED else 0
    for at, letter in enumerate(option[1:], 1):
        if letter in XARGS_VALUED:
            return 1 if option[at + 1 :] else 2
        if letter not in XARGS_FLAGS:
            return 0
    return 1 if len(option) > 1 else 0


def _only_read(word: _ShellWord, command: str, spans: Sequence[tuple[int, int]]) -> bool:
    """Whether a lone assignment (`S=~/.claude/plugins/x`) binds a name whose every other mention
    in `command`, as a whole token in any form (`$S`, `${S}`, `export S`, a heredoc body), lies
    in `spans`, and whose value is one word that is not an option (or a `$(...)` that the
    caller found only reads: its text is no value)."""
    name, _, raw_value = word.raw.partition("=")
    value = _unquoted(raw_value)
    if not word.substitutions and (value.startswith("-") or COMMAND_BLANKS.intersection(value)):
        return False
    for match in re.finditer(rf"(?<!\w){re.escape(name)}(?!\w)", command):
        at = match.start()
        if not (word.start <= at < word.end or any(start <= at < end for start, end in spans)):
            return False
    return True


def _program_name(word: _ShellWord, zone: _Zone) -> str | None:
    """What a command word names: its value, and for a zone with `shell_reads` the name of a
    program in one of TRUSTED_READER_FOLDERS (`/usr/bin/grep` is `grep`)."""
    name: str | None = _shell_words().program_name(word)
    if name is not None and zone.shell_reads:
        for folder in TRUSTED_READER_FOLDERS:
            rest = name.removeprefix(folder)
            if rest != name and rest and "/" not in rest:
                return rest
    return name


# The options of a wrapper that `_wrapper_end` reads past, out of the ones its table lists
# (wrapper_commands.WRAPPER_SYNTAX): the ones that only limit or tidy what it runs. The others
# change where or how the command runs (`env -C`, `env -S`, `timeout --signal`, `command -v`), so
# a read that has one is not read past.
UNWRAPPED_OPTIONS: Mapping[str, frozenset[str]] = {
    "timeout": frozenset({"-k", "-s"}),
    "nice": frozenset({"-n"}),
    "env": frozenset({"-i", "-u"}),
    "command": frozenset(),
}
# `nice` is read past with one option (`nice -n 5`, `nice -5`), the others with any number.
ONE_OPTION = frozenset({"nice"})


class _WrapperSyntax(Protocol):
    """What `_wrapper_end` reads of a wrapper_commands.WrapperSyntax."""

    @property
    def flags(self) -> frozenset[str]: ...

    @property
    def valued(self) -> frozenset[str]: ...

    @property
    def operands(self) -> int: ...

    @property
    def assignments(self) -> bool: ...

    @property
    def numeric(self) -> bool: ...


def _reads_past_value(option: str, value: str) -> bool:
    """Whether `value` is one a read goes past after `option`: `env -u` takes a plain variable name
    (`_plain_name`), `nice -n` a number, `timeout -k` and `-s` any word."""
    if option == "-u":
        return _plain_name(value)
    return value.isdigit() if option == "-n" else True


def _followed_word(
    words: Sequence[_ShellWord], at: int, name: str, syntax: _WrapperSyntax
) -> int | None:
    """Where the words go on after the word at `at` of a wrapper's options when `_wrapper_end` reads
    past it: an option of UNWRAPPED_OPTIONS (with its value), a `-<number>` where the table says
    there is one, an assignment of READ_ENVIRONMENT where it says there are; None for any other."""
    word, followed = words[at], UNWRAPPED_OPTIONS[name]
    if word.value in followed & syntax.flags:
        return at + 1
    if word.value in followed & syntax.valued:
        reads = at + 1 < len(words) and _reads_past_value(word.value, words[at + 1].raw)
        return at + 2 if reads else None
    if syntax.numeric and _WRAPPER_COMMANDS.NUMERIC_OPTION.fullmatch(word.raw):
        return at + 1
    return at + 1 if syntax.assignments and READ_ENVIRONMENT.fullmatch(word.raw) else None


def _wrapper_end(words: Sequence[_ShellWord]) -> int:
    """Where the command a wrapper runs starts: after `timeout DURATION`, `nice [-n N]` or `env
    [-i] [-u NAME] [NAME=VALUE]` (READ_ENVIRONMENT), or `command` and the program it runs. 0 when
    the first word is none of them, or has an option or a value this does not read (`env -C`,
    `timeout --signal`, `command -v`). The wrapper's options are read through its table."""
    name = words[0].value or ""  # a word with no value is no wrapper
    syntax = _WRAPPER_COMMANDS.WRAPPER_SYNTAX.get(name)
    if name not in UNWRAPPED_OPTIONS or syntax is None:
        return 0
    at = 1
    while at < len(words) and (after := _followed_word(words, at, name, syntax)) is not None:
        at = after
        if name in ONE_OPTION:
            break
    for _ in range(syntax.operands):  # timeout's duration
        if at >= len(words) or not TIMEOUT_DURATION.fullmatch(words[at].raw):
            return 0
        at += 1
    if syntax.assignments and at == 1:  # a bare `env` is not read past
        return 0
    return 0 if at < len(words) and _unquoted(words[at].raw).startswith("-") else at


def _unwrap(words: Sequence[_ShellWord], zone: _Zone) -> Sequence[_ShellWord]:
    """The words of the command behind its wrappers (`_unwrapped`), for a zone with `shell_reads`;
    the words as they are for any other."""
    return _unwrapped(words) if zone.shell_reads else words


def _unwrapped(words: Sequence[_ShellWord]) -> Sequence[_ShellWord]:
    """The words of the command that follows what only sets its environment or limits it
    (READ_ENVIRONMENT assignments, `timeout`, `nice`, `env`: `_wrapper_end`); the words as they
    are where nothing follows."""
    while len(words) > 1:
        head = words[0]
        if BINDING.match(head.raw):
            follows = 1 if READ_ENVIRONMENT.fullmatch(head.raw) else 0
        else:
            follows = _wrapper_end(words)
        if not 0 < follows < len(words):
            break
        words = words[follows:]
    return words


def _plain_name(name: str) -> bool:
    """Whether a read may set the variable `name` (PLAIN_NAME, not in BLOCKED_NAMES or starting
    with one of BLOCKED_PREFIXES)."""
    return (
        PLAIN_NAME.fullmatch(name) is not None
        and name not in BLOCKED_NAMES
        and not name.startswith(BLOCKED_PREFIXES)
    )


def _outside_zone(target: str | None, zone: _Zone, cwd: str) -> bool:
    """Whether a file a command writes is `/dev/null` or a path from `/` or `~/`, as written and
    as each word its brace expansion makes (`_brace_members`), that is not in the zone: a path
    from a variable or relative to a `cd` is not read."""
    discard: str = _shell_words().DISCARD
    if target == discard:
        return True
    if target is None or (zone.writes_inside and _written_near_zone(target, cwd, zone)):
        return False
    members = _brace_members(target)
    return members is not None and all(
        word.startswith(("/", "~/")) and not _is_zone_path(word, cwd, zone)
        for word in (target, *members)
    )


def _written_near_zone(target: str, cwd: str, zone: _Zone) -> bool:
    """Whether a file a command writes may alias a folder (`_through_alias`), is a word the guard
    does not follow that may name the zone (`_unpinned_word`), or is an own scratch folder with
    kept names (`_fills_kept`)."""
    current = os.path.realpath(cwd)
    return (
        _through_alias(target, current, zone)
        or _unpinned_word(target, current, zone)
        or _fills_kept(_resolve(target, current), zone)
    )


def _writes_nothing(each: _SimpleCommand, zone: _Zone, cwd: str) -> bool:
    """Whether a simple command writes no file but `/dev/null` and one outside the zone
    (`_outside_zone`), and its other redirections only read a file or name a file descriptor
    (`2>&1`, `>&2`). A heredoc is data."""
    discard = _shell_words().DISCARD
    return (
        all(_outside_zone(target, zone, cwd) for target in each.write_paths)
        and all(target is not None for target in each.input_files)
        and all(
            target is not None and (target == discard or DESCRIPTOR_TARGET.fullmatch(target))
            for target in each.redirect_inputs
        )
    )


def _text_reads(text: str, zone: _Zone, cwd: str) -> bool:
    """Whether a command text only reads (`_reads_only`); not when the scanner cannot follow it
    (shell_words.simple_commands, with the plain `$(...)` of `Word.substitutions` read)."""
    commands = _scanned_commands(text)
    return (
        commands is not None
        and not _evaluates_unknown(commands, zone)
        and _reads_only(_bound_view(commands, _bound_paths(text, commands), zone), zone, cwd)
    )


def _substitutions_read(
    word: _ShellWord, zone: _Zone, cwd: str, *, quoted_text: bool = False
) -> bool:
    """Whether a word runs no command (RUNS_COMMAND) but plain `$(...)` that the scanner read
    whole, whose texts only read (`_text_reads`). With `quoted_text`, a word the scanner reads as
    a literal (`'a$(b)'`, `"x\\`y"`: a value, no substitution) runs nothing either."""
    if not RUNS_COMMAND.search(word.raw):
        return True
    if quoted_text and word.value is not None and not word.substitutions:
        return True
    whole = word.raw.count("$(") == len(word.substitutions) and not re.search(r"`|[<>]\(", word.raw)
    return whole and all(_text_reads(inner, zone, cwd) for inner in word.substitutions)


def _runs_no_quoted_text(words: Sequence[_ShellWord], zone: _Zone, cwd: str) -> bool:
    """Whether a command, for a zone with `shell_reads`, runs no command text its quoted words
    hold: after its wrappers (`_unwrap`, which re-read no word: not `eval` or `watch`) it is a
    reader of QUOTED_TEXT_READERS, or a shell whose `-c` text only reads (`_shell_string_reads`
    reads that text's own commands)."""
    if not zone.shell_reads:
        return False
    words = _unwrap(words, zone)
    name = _program_name(words[0], zone)
    if name in SHELL_STRING_RUNNERS:
        return _shell_string_reads(words[1:], zone, cwd)
    return name in QUOTED_TEXT_READERS


def _loop_header(words: Sequence[_ShellWord], zone: _Zone, cwd: str) -> bool:
    """Whether `for NAME in WORDS` lists words that only name files: NAME is a variable a read
    may set (`_plain_name`) and no word runs a command but reads (`_substitutions_read`)."""
    return (
        len(words) >= 3
        and words[2].value == "in"
        and _plain_name(words[1].raw)
        and all(_substitutions_read(word, zone, cwd) for word in words[3:])
    )


def _sed_reads(args: Sequence[_ShellWord]) -> list[_ShellWord] | None:
    """The files a `sed` reads, when it only prints: its options are only SED_PRINT_OPTIONS and
    `-e SCRIPT`, and its scripts print only (`_sed_runs_nothing`: a regex address, `s`, a range
    ending in `$`) and write no file. None otherwise: `-i`, `-f`, an `s` with the `w` or `e`
    flag, a file that starts with `-` or may expand to one (`_expands_to_option`)."""
    scripts: list[str] = []
    operands: list[_ShellWord] = []
    words = iter(args)
    for word in words:
        letters = _option_letters(word)
        if word.value == "-e":
            script = next(words, None)
            if script is None or script.value is None:
                return None
            scripts.append(script.value)
        elif letters is not None:
            if not set(letters) <= SED_PRINT_OPTIONS:
                return None
        else:
            operands.append(word)
            operands += words
    if not scripts and operands:
        first = operands.pop(0)
        if first.value is None:
            return None
        scripts.append(first.value)
    if not scripts or not _sed_runs_nothing("\n".join(scripts)):
        return None
    if _expands_to_option(operands) or any(
        _unquoted(word.raw).startswith("-") for word in operands
    ):
        return None
    return operands


def _copies_out(args: Sequence[_ShellWord], zone: _Zone, cwd: str) -> bool:
    """Whether `cp` only copies to a place outside the zone: its options are only COPY_OPTIONS,
    its last operand is the destination (`_outside_zone`), and no source may expand to an option."""
    operands = _copy_operands(args)
    return (
        operands is not None
        and len(operands) >= 2
        and not _expands_to_option(operands)
        and _outside_zone(operands[-1].value, zone, cwd)
    )


def _proper_words(words: Sequence[_ShellWord]) -> Sequence[_ShellWord]:
    """The words of a simple command after those that open a command in a compound one
    (COMMAND_OPENERS: `do`, `then`, `!`, `{`)."""
    while words and words[0].value in COMMAND_OPENERS:
        words = words[1:]
    return words


def _command_only_reads(each: _SimpleCommand, zone: _Zone, cwd: str) -> bool:
    """Whether a simple command writes and runs nothing, whatever its operands: after the words
    that open a command in a compound one (COMMAND_OPENERS), a closer of one, a `for` header
    (`_loop_header`), a lone assignment, maybe after `export`, of a plain name (`_plain_name`)
    that keeps no command text (`_keeps_command_text`), or a program that only reads
    (`_program_only_reads`). No word may run a command but a plain `$(...)` that only reads
    (`_substitutions_read`)."""
    words = _proper_words(each.words)
    if not words:  # zsh runs NULLCMD or READNULLCMD for a bare redirection
        return not (zone.shell_reads and any(name in os.environ for name in NULL_COMMANDS))
    quoted_text = _runs_no_quoted_text(words, zone, cwd)
    if not all(_substitutions_read(word, zone, cwd, quoted_text=quoted_text) for word in words):
        return False
    if zone.shell_reads and _sets_for_programs(words, exported=False):
        return False
    head = words[0].value
    if head in COMPOUND_CLOSERS:
        return len(words) == 1
    if head == "for":
        return _loop_header(words, zone, cwd)
    if head == "export":
        words = words[1:]
    if all(BINDING.match(word.raw) for word in words):
        kept = zone.shell_reads and any(map(_keeps_command_text, words))
        return not kept and all(map(_plain_assignment, words))
    return _program_only_reads(each, _unwrap(words, zone), zone, cwd)


def _program_only_reads(
    each: _SimpleCommand, words: Sequence[_ShellWord], zone: _Zone, cwd: str
) -> bool:
    """Whether a command, after its wrappers (`_unwrap`), is a program that only reads: a `cd`, a
    reader of READ_COMMANDS or of the zone's `readers` that writes and runs nothing
    (`_reader_acts`), a `find` without actions, a printing `sed` (`_sed_reads`: a `-i` is no
    print), a `read` of plain names, a `tee` or a `cp` to a place outside the zone, or for a zone
    with `shell_reads` an `xargs` that only prints (`_xargs_prints_only`). No command writes a file
    by an argument (`sort -o`) but `tee`: the files are the ones that program names, whatever is in
    front of it (`_files_by_argument`)."""
    name = _program_name(words[0], zone)
    if BINDING.match(words[0].raw) or name is None or "/" in name:
        return False
    args = words[1:]
    files = _files_by_argument(each, words)
    if name == "tee":
        return all(_outside_zone(file, zone, cwd) for file in files) and all(
            word.value in ("-a", None) or not word.value.startswith("-") for word in args
        )
    if files:
        return False
    if name == "read":
        return all(
            (_option_letters(word) or "x") in READ_OPTIONS or _plain_name(word.raw) for word in args
        )
    if name == "cp":
        return _copies_out(args, zone, cwd)
    if name in READ_COMMANDS or name in CHANGE_DIR:
        return True
    if name in SHELL_STRING_RUNNERS:
        return _shell_string_reads(args, zone, cwd)
    return _acting_reader_reads(name, args, zone)


def _files_by_argument(each: _SimpleCommand, words: Sequence[_ShellWord]) -> list[str | None]:
    """The files a simple command's arguments name for it to write (None: one that may expand):
    the ones the scanner finds under its first word, and the ones of `words`, the command after
    what the guard reads past (`_proper_words`, `_unwrap`), by its program's own name without its
    folder. Of these, a word that may expand is read as written, but `tee`'s, each of which is a
    file: `sort ~/a.txt` reads that file, and only an option names one to write."""
    if not words or words[0].value is None:
        return list(each.argument_writes)
    shell_words = _shell_words()
    name, args = _basename(words[0].value), words[1:]
    if name != "tee":
        args = [
            shell_words.Word(word.start, word.end, word.raw, word.value or _unquoted(word.raw))
            for word in args
        ]
    return [*each.argument_writes, *shell_words.written_by_argument(name, args)]


def _acting_reader_reads(name: str, args: Sequence[_ShellWord], zone: _Zone) -> bool:
    """Whether a reader that can also act, by its arguments, only reads: one of the zone's
    `readers` (`_reader_acts`), `find` (`_find_acts`), a printing `sed` (`_sed_reads`) or, for a
    zone with `shell_reads`, `xargs` (`_xargs_prints_only`)."""
    if name in zone.readers:
        return not _reader_acts(name, args)
    if name == "find":
        return not _find_acts(args)
    if name == "xargs":
        return zone.shell_reads and _xargs_prints_only(args, zone)
    return name == "sed" and _sed_reads(args) is not None


def _shell_string_reads(args: Sequence[_ShellWord], zone: _Zone, cwd: str) -> bool:
    """Whether `sh -c STRING` runs a text that only reads (`_text_reads`): the string a literal, and
    nothing else on the command, no option or argument that sets `$0`, `$1`, ..."""
    return (
        len(args) == 2
        and args[0].value == "-c"
        and args[1].value is not None
        and _text_reads(args[1].value, zone, cwd)
    )


def _reads_only(commands: Sequence[_SimpleCommand], zone: _Zone, cwd: str) -> bool:
    """Whether every command writes and runs nothing (`_command_only_reads`, `_writes_nothing`),
    so the text changes no file wherever a `cd` goes. A loop or an `if` is a few commands, each
    one judged on its own: its keywords run nothing."""
    return all(
        _writes_nothing(each, zone, cwd) and _command_only_reads(each, zone, cwd)
        for each in commands
    )


def _only_reads_text(command: str, zone: _Zone, cwd: str) -> bool:
    """Whether a Bash command, for a zone with `cd_reads` or `loop_reads`, only reads
    (`_reads_only`): it writes nothing wherever it goes, so it reaches the zone by no write. Not
    when a read writes a file that code of the text may run (`_feeds_code`), nor when the text
    sets what its programs read (`_arms_reads`)."""
    if not (zone.cd_reads or zone.loop_reads):
        return False
    commands = _scanned_commands(command)
    return (
        commands is not None
        and not _feeds_code(commands, zone, cwd)
        and not _arms_reads(commands, zone)
        and _text_reads(command, zone, cwd)
    )


def _arms_reads(commands: Sequence[_SimpleCommand], zone: _Zone) -> bool:
    """Whether a text, for a zone with `shell_reads`, sets a variable its programs may read
    (`_sets_for_programs`), every lone assignment exported after `set -a` or `set -o allexport`:
    `export TAR_OPTIONS=--remove-files` makes `tar -c` delete what it reads."""
    if not zone.shell_reads:
        return False
    every = any(_exports_all(_proper_words(each.words)) for each in commands)
    return any(_sets_for_programs(_proper_words(each.words), exported=every) for each in commands)


def _evaluates_unknown(commands: Sequence[_SimpleCommand], zone: _Zone) -> bool:
    """Whether a text, for a zone with `shell_reads`, may read a value it does not know to be a
    number (`_number_word`) as a variable's name or a number (`_evaluated_words`), which runs the
    command substitutions in its subscript: `D='a[$(rm x)]'; test -v "$D"` runs `rm x`. Its reads
    are then no reads."""
    if not zone.shell_reads:
        return False
    numbers = _number_names(commands)
    for each in commands:
        evaluated = _evaluated_words(_proper_words(each.words))
        if evaluated is None or not all(_number_word(word, numbers) for word in evaluated):
            return True
    return False


def _evaluated_words(words: Sequence[_ShellWord]) -> list[_ShellWord] | None:
    """The words a command reads as numbers: those with an arithmetic expansion, a test's number
    comparison's operands (`_test_operands`), a NUMBER_COMMANDS one's arguments and the
    arguments of a printf with a number conversion (`_printf_operands`). None when it reads a
    word as a variable's name (NAME_EXPANSION, a test's `-v`) or may read any word as one."""
    if any(NAME_EXPANSION.search(word.raw) for word in words):
        return None
    found = [word for word in words if ARITHMETIC_EXPANSION.search(word.raw)]
    name, args = (words[0].value if words else None), words[1:]
    operands: list[_ShellWord] | None = []
    if name in TEST_COMMANDS:
        operands = _test_operands(args)
    elif name in NUMBER_COMMANDS:
        operands = list(args)
    elif name == "printf":
        operands = _printf_operands(args)
    return None if operands is None else [*found, *operands]


def _test_operands(args: Sequence[_ShellWord]) -> list[_ShellWord] | None:
    """The words a `test` or `[` reads as numbers: with a number comparison (NUMBER_TESTS) every
    word but its operators. None when it names a variable (`-v`, `-R`: NAME_TESTS) or a word
    the guard cannot read stands where an operator does (`test "$O" "$D"`)."""
    words = list(args)
    if words[-1:] and words[-1].value == "]":
        words = words[:-1]
    while words[:1] and words[0].value == "!":
        words = words[1:]
    values = [word.value for word in words]
    operator = {2: values[:1], 3: values[1:2]}.get(len(values), [])
    if NAME_TESTS.intersection(values) or None in operator:
        return None
    if not NUMBER_TESTS.intersection(values):
        return []
    return [word for word in words if word.value not in {*NUMBER_TESTS, *TEST_WORDS}]


def _printf_operands(args: Sequence[_ShellWord]) -> list[_ShellWord] | None:
    """The words a printf may read as numbers, which zsh evaluates: those after a format with a
    number conversion (NUMBER_CONVERSION); None after a format the guard cannot read."""
    if args[:1] and args[0].value == "--":
        args = args[1:]
    if len(args) < 2:
        return []
    format_text = args[0].value
    if format_text is None:
        return None
    return list(args[1:]) if NUMBER_CONVERSION.search(format_text) else []


def _number_word(word: _ShellWord, numbers: frozenset[str]) -> bool:
    """Whether a word holds a number: an integer, a special parameter (`$?`, `$#`), a variable of
    `numbers`, a count (`_counts`), or arithmetic of these alone (`_number_arithmetic`)."""
    return _holds_number(word.raw, word.value, word.substitutions, numbers)


def _holds_number(
    raw: str, value: str | None, substitutions: Sequence[str], numbers: frozenset[str]
) -> bool:
    """`_number_word` of a word given as its text, its value and its substitutions' texts."""
    if value is not None:
        return INTEGER.fullmatch(value) is not None
    variable = VARIABLE_WORD.fullmatch(raw)
    if variable:
        name = variable[1] or variable[2]
        return name is None or name in numbers
    if SUBSTITUTION_WORD.fullmatch(raw) and len(substitutions) == 1:
        return _counts(substitutions[0])
    return _number_arithmetic(raw, numbers)


def _number_arithmetic(raw: str, numbers: frozenset[str]) -> bool:
    """Whether every arithmetic expansion of a word (ARITHMETIC_EXPANSION) has no expansion of
    its own and names only variables of `numbers`, and nothing else of the word expands."""
    rest = raw
    for match in ARITHMETIC_EXPANSION.finditer(raw):
        expression = match[1] if match[1] is not None else match[2]
        if expression is None or RUNS_COMMAND.search(expression) or "[" in expression:
            return False
        if not set(re.findall(r"[A-Za-z_]\w*", expression)) <= numbers:
            return False
        rest = rest.replace(match[0], "")
    return "$" not in rest and "`" not in rest


def _counts(text: str) -> bool:
    """Whether a substitution's text prints only numbers: every pipeline of it (`a || echo 0`)
    ends in a command that prints a count or an integer, or a test that prints nothing
    (`_prints_number`), maybe through filters that keep a number one (`_keeps_number`:
    `wc -l < f | tr -d ' '`)."""
    commands = _scanned_commands(text)
    if not commands:
        return False
    pipelines: list[list[Sequence[_ShellWord]]] = []
    for each in commands:
        words = _proper_words(each.words)
        if each.after_pipe and pipelines:
            pipelines[-1].append(words)
        else:
            pipelines.append([words])
    for pipeline in pipelines:
        while len(pipeline) > 1 and _keeps_number(pipeline[-1]):
            pipeline.pop()
        if not _prints_number(pipeline[-1]):
            return False
    return True


def _keeps_number(words: Sequence[_ShellWord]) -> bool:
    """Whether a command prints a number it is given as one or as nothing: a `tr -d` of one set
    (it only drops characters)."""
    values = [word.value for word in words]
    return len(values) == 3 and values[:2] == ["tr", "-d"] and values[2] is not None


def _prints_number(words: Sequence[_ShellWord]) -> bool:
    """Whether a command prints only a number or nothing: a `grep -c` of one file or of its
    input, a `wc` of its input with COUNT_OPTIONS alone, an `echo` of integers, a bare `true` or
    `:`, or a test that reads no word as a number or name (`[ -f x ]`)."""
    if not words:
        return False
    name, args = words[0].value, words[1:]
    if name == "echo":
        return all(INTEGER.fullmatch(word.value or "x") for word in args)
    if name in ("true", ":"):
        return not args
    if name in TEST_COMMANDS:
        return _evaluated_words(words) == []
    if name not in COUNTERS:
        return False
    letters = [_option_letters(word) for word in args if (word.value or "").startswith("-")]
    operands = [word for word in args if not (word.value or "x").startswith("-")]
    if any(letter is None for letter in letters):
        return False
    flags = set("".join(letter or "" for letter in letters))
    if name == "wc":
        return not operands and flags <= COUNT_OPTIONS
    return "c" in flags and len(operands) <= (1 if flags & {"e", "f"} else 2)


def _number_names(commands: Sequence[_SimpleCommand]) -> frozenset[str]:
    """The variables a text only sets to numbers (`_number_value` of each assignment, a copy of
    one of them too: `m=$n`), and by no other word: no command is given the name (`read n`,
    `for n`) or `-vNAME` (`printf -vn`)."""
    assigned: dict[str, list[_ShellWord]] = {}
    given: set[str] = set()
    for each in commands:
        for word in each.words:
            if match := BINDING.match(word.raw):
                assigned.setdefault(match[1], []).append(word)
            elif word.value is not None:
                given |= {word.value, word.value.removeprefix(PRINTF_VARIABLE)}
    candidates = {name: words for name, words in assigned.items() if name not in given}
    numbers: frozenset[str] = frozenset()
    while True:  # each round adds a name or ends: a name is never its own proof (`n=$n`)
        found = frozenset(
            name
            for name, words in candidates.items()
            if all(_number_value(word, numbers) for word in words)
        )
        if found == numbers:
            return numbers
        numbers = found


def _number_value(word: _ShellWord, numbers: frozenset[str]) -> bool:
    """Whether an assignment's value holds a number (`_holds_number`), knowing these variables
    hold numbers."""
    value = None if word.value is None else word.value.partition("=")[2]
    return _holds_number(word.raw.partition("=")[2], value, word.substitutions, numbers)


def _exports_all(words: Sequence[_ShellWord]) -> bool:
    """Whether a command is `set` with `-a` or `-o allexport`: each later assignment is exported."""
    if not words or words[0].value != "set":
        return False
    values = [word.value or "" for word in words[1:]]
    return "allexport" in values or any("a" in (_option_letters(word) or "") for word in words[1:])


def _sets_for_programs(words: Sequence[_ShellWord], *, exported: bool) -> bool:
    """Whether a command sets a name a program may read (`_arms_programs`): by an assignment
    alone, maybe after `export`, or by `printf -v NAME` (`-vNAME` too)."""
    if not words:
        return False
    head = words[0].value
    if head == "export":
        exported, words = True, words[1:]
    if words and all(BINDING.match(word.raw) for word in words):
        names = [match[1] for word in words if (match := BINDING.match(word.raw))]
    elif head in VARIABLE_PRINTERS:
        names = _printed_names(words[1:])
    else:
        return False
    return any(_arms_programs(name, exported=exported) for name in names)


def _printed_names(args: Sequence[_ShellWord]) -> list[str]:
    """The names `printf -v NAME` and `printf -vNAME` set."""
    found: list[str] = []
    for index, word in enumerate(args):
        value = word.value or ""
        if value == PRINTF_VARIABLE:
            found += [next_word.value or "" for next_word in args[index + 1 : index + 2]]
        elif value.startswith(PRINTF_VARIABLE):
            found.append(value.removeprefix(PRINTF_VARIABLE))
    return found


def _arms_programs(name: str, *, exported: bool) -> bool:
    """Whether setting `name` may change what a program does, not only how it prints (READ_NAME):
    when it is exported, set in the hook's environment (the shell then hands on the new value),
    or no name a read may set (`_plain_name`)."""
    if READ_NAME.fullmatch(name):
        return False
    return exported or name in os.environ or not _plain_name(name)


def _runs_code_from_file(each: _SimpleCommand, zone: _Zone) -> bool:
    """Whether a simple command may run code from a file or standard input: after its leading
    assignments and wrappers, a program by its path (but a reader in TRUSTED_READER_FOLDERS) or
    one the guard cannot name (`$RUN`), a CODE_RUNNERS or python program, or a `find` that runs a
    command. Not the closer of a compound command (`}`, `done`)."""
    words = _proper_words(each.words)
    while words and ASSIGNMENT.match(words[0].raw):
        words = words[1:]
    words = _unwrap(words, zone)
    if not words or words[0].raw in GROUP_CLOSERS:
        return False
    name = _program_name(words[0], zone)
    if name is None:
        return True
    base = _basename(name)
    if base == "xargs" and "/" not in name:
        return not _xargs_prints_only(words[1:], zone)
    if "/" in name or base in CODE_RUNNERS or PYTHON_NAME.fullmatch(base):
        return True
    return base == "find" and any(
        (word.value or "").startswith(("-exec", "-ok")) for word in words[1:]
    )


def _writes_text(each: _SimpleCommand, zone: _Zone) -> bool:
    """Whether a simple command writes a file (not /dev/null) with text it was given or read: any
    writer but code that runs (`_runs_code_from_file`: its output is its own), and a copy of
    what the text feeds it (`_copies_input`). The writer is the program after its wrappers
    (`_unwrap`, `_files_by_argument`)."""
    words = _unwrap(_proper_words(each.words), zone)
    if _copies_input(each, words):
        return True
    writes = each.writes or any(file != NULL_DEVICE for file in _files_by_argument(each, words))
    return writes and (_writes_for_many(each) or not _runs_code_from_file(each, zone))


def _copies_input(each: _SimpleCommand, words: Sequence[_ShellWord]) -> bool:
    """Whether a copy (CHANGES_DESTINATION: `cp`, `install`, `rsync`), its `words` read past its
    wrappers, may write what the text gives it: it is fed a heredoc, a here-string, a file or a
    pipe, or copies standard input (STANDARD_INPUT: `/dev/stdin`, `/proc/self/fd/0`, `-`)."""
    if not words or _basename(words[0].value or "") not in CHANGES_DESTINATION:
        return False
    fed = (
        bool(each.heredocs)
        or each.after_pipe
        or any(path != NULL_DEVICE for path in each.input_files)
        or any(not DESCRIPTOR_TARGET.fullmatch(target or "") for target in each.redirect_inputs)
    )
    return fed or any(STANDARD_INPUT.fullmatch(word.value or "") for word in words[1:])


def _writes_for_many(each: _SimpleCommand) -> bool:
    """Whether a simple command's redirection takes the output of other commands: the closer of a
    compound command (`} > f`, `done > f`, a subshell's `) > f`), or a bare `exec > f`."""
    words = [word.raw for word in _proper_words(each.words)]
    return each.writes and (not words or words[0] in GROUP_CLOSERS or words == ["exec"])


def _feeds_code(commands: Sequence[_SimpleCommand], zone: _Zone, cwd: str) -> bool:
    """Whether a text, for a zone with `shell_reads`, writes a file with text (`_writes_text`) and
    runs a command that may run that file: code (`_runs_code_from_file`), or any command that
    does not only read (`_command_only_reads`: `git commit` runs a hook, `crontab`, `at` and
    `npm run` a file's lines), but a compound command's closer (`} > f`: `_writes_for_many`),
    whose commands are judged on their own. What a read prints there, or a text names, may become
    a script (`ls -d ~/.claude/* | sed 's/^/rm -rf /' > /tmp/s; sh /tmp/s`)."""
    return (
        zone.shell_reads
        and any(_writes_text(each, zone) for each in commands)
        and any(
            _runs_code_from_file(each, zone)
            or not (_writes_for_many(each) or _command_only_reads(each, zone, cwd))
            for each in commands
        )
    )


def _read_runs(
    commands: Sequence[_SimpleCommand], zone: _Zone, *, feeding: bool
) -> Iterator[list[_SimpleCommand]]:
    """The runs of a text (`_pipelines`) whose reads may be blanked: in a text that feeds code
    (`feeding`, `_feeds_code`), not a run that writes a file with text (`_writes_text`), whose
    reads are what the file holds."""
    for run in _pipelines(commands):
        if not (feeding and any(_writes_text(each, zone) for each in run)):
            yield run


def _read_value(word: _ShellWord, zone: _Zone, cwd: str) -> bool:
    """Whether a lone assignment may be blanked as a read: its value runs nothing but `$(...)` that
    only read, of a plain name (`_only_reads_value`), and keeps no command text for later (a
    quoted or escaped `$(` or backtick, an ANSI-C `$'...'`), which a subscript of it would run."""
    if _keeps_command_text(word) or not _substitutions_read(word, zone, cwd):
        return False
    return not word.substitutions or _plain_assignment(word)


def _keeps_command_text(word: _ShellWord) -> bool:
    """Whether an assignment keeps command text for later, which a subscript of its name would
    run: a quoted or escaped `$(` (more than the word's own substitutions) or an ANSI-C `$'...'`,
    whose escapes may spell one."""
    return "$'" in word.raw or _unquoted(word.raw).count("$(") > len(word.substitutions)


def _only_reads_value(word: _ShellWord, zone: _Zone, cwd: str) -> bool:
    """Whether an assignment of a plain name (`_plain_assignment`) has only `$(...)` that read
    (`_substitutions_read`) in its value."""
    return _plain_assignment(word) and _substitutions_read(word, zone, cwd)


def _plain_assignment(word: _ShellWord) -> bool:
    """Whether an assignment (`X=...`, `X+=...`) sets a name a read may set (`_plain_name`)."""
    return _plain_name(word.raw.partition("=")[0].rstrip("+"))


def _binds_or_moves(each: _SimpleCommand) -> bool:
    """Whether a simple command sets a variable or changes the folder (`cd`, `pushd`, `for`,
    `read`, `printf -v`, an assignment), after the words that open a command in a compound one.
    Reading what such a command names does not make the rest of the text free of it: a name bound
    there is used later, and a `cd` moves where the relative words point."""
    words = _proper_words(each.words)
    words = words[_runs_own_cd([word.value or "" for word in words]) :]
    return not words or (
        words[0].value in {*CHANGE_DIR, "popd", "for", "read"}
        or (words[0].value in VARIABLE_PRINTERS and bool(_printed_names(words[1:])))
        or all(BINDING.match(word.raw) for word in words)
    )


def _blankable(each: _SimpleCommand, zone: _Zone, cwd: str) -> bool:
    """Whether a whole simple command, redirections and heredoc included, only reads
    (`_command_only_reads`, `_writes_nothing`) and binds no name and moves nowhere
    (`_binds_or_moves`), and no compound command closes on a redirection (`done < ~/x` feeds the
    loop): its text may be blanked, since nothing it names is acted on later."""
    return (
        bool(each.words)
        and each.words[0].value not in COMPOUND_CLOSERS
        and not _binds_or_moves(each)
        and _writes_nothing(each, zone, cwd)
        and _command_only_reads(each, zone, cwd)
    )


def _command_spans(
    commands: Sequence[_SimpleCommand], zone: _Zone, cwd: str, *, feeding: bool
) -> list[tuple[int, int]]:
    """The spans of the commands of a text that only read (`_blankable`), for a zone with
    `shell_reads`, each in a pipeline only when the commands after it only print (`_filters`), in
    a run whose reads may be blanked (`_read_runs`)."""
    return [
        (each.start, each.end)
        for run in _read_runs(commands, zone, feeding=feeding)
        for each in run
        if zone.shell_reads
        and (len(run) == 1 or _filters(run, each, zone))
        and _blankable(each, zone, cwd)
    ]


def _without_git_queries(command: str) -> str:
    """The text with each git query (GIT_QUERY) that is an opaque operand (`_operand_spans`)
    replaced by `%` characters of the same length, so every offset stays valid. `%` is no sed
    command, option, path or name the checks know. A query may print nothing, and then it is no
    word at all: it is masked only where losing it changes no word the checks read. Anywhere else
    it is left as written, and the old reading stands.

    The positions are read on the scanned commands of a text where each query is a `$(:   )` of
    its length: a plain substitution the scanner follows whatever the query's arguments hold."""
    queries = [(found.start(), found.end()) for found in GIT_QUERY.finditer(command)]
    if not queries:
        return command
    stand_in = GIT_QUERY.sub(lambda found: "$(:" + " " * (len(found[0]) - 4) + ")", command)
    commands = _shell_words().simple_commands(stand_in, substitutions=True)
    if commands is None:
        return command
    opaque = {span for each in commands for span in _operand_spans(each.words)}
    masked = command
    for start, end in queries:
        if (start, end) in opaque:
            masked = masked[:start] + "%" * (end - start) + masked[end:]
    return masked


def _operand_spans(words: Sequence[_ShellWord]) -> list[tuple[int, int]]:
    """The spans of the operands, in one simple command, that are a whole word (in double quotes
    or not) after the script a shell, python or node runs (`_script_word`) or after a program run
    by its path (not in TRUSTED_READER_FOLDERS: `/bin/cp` reads its words), or the whole value of a
    lone assignment (`B=$(...)`): nothing the checks read depends on such an operand."""
    words = _proper_words(words)
    if not words:
        return []
    if all(ASSIGNMENT.match(word.raw) for word in words):
        return _whole_values([(word, word.raw.index("=") + 1) for word in words])
    name = _shell_words().program_name(words[0])
    if name is None or ASSIGNMENT.match(words[0].raw):
        return []
    if "/" in name:
        after = [] if name.startswith(TRUSTED_READER_FOLDERS) else words[1:]
    else:
        script = _script_word(name, words[1:])
        at = next((i for i, word in enumerate(words) if word is script), len(words))
        after = words[at + 1 :]
    return _whole_values([(word, 0) for word in after])


def _whole_values(operands: Sequence[tuple[_ShellWord, int]]) -> list[tuple[int, int]]:
    """The spans of the operands' text from an offset (the value of an assignment), inside the
    double quotes it may have."""
    spans = []
    for word, offset in operands:
        quoted = len(word.raw) - offset > 1 and word.raw[offset] == word.raw[-1] == '"'
        spans.append((word.start + offset + quoted, word.end - quoted))
    return spans


def _read_spans(command: str, zone: _Zone, cwd: str) -> list[tuple[int, int]]:
    """The spans of a Bash command, as written, that only read or run a file (`_command_reads`,
    given the zone's `readers`), for a zone a session may read: blanked, they leave what writes.
    A read in a pipeline counts only when the commands after it only print (`_filters`); what feeds
    it does not matter. Then a lone assignment whose name is only used in those spans
    (`S=<dir>; bash $S/scripts/x`).

    None when the scanner cannot follow the command (shell_words.simple_commands), when the shell
    may hand a read's words to a later command (WORDS_HANDED_ON: `$_`, a trap's
    `$BASH_COMMAND`), or when a group, subshell, loop or `if` is piped, since its own commands
    are not marked as in the pipeline (`(find x) | xargs rm`): it is then read whole. So is a
    text that feeds code (`_feeds_code`) with a redirection that takes many commands' output
    (`_writes_for_many`); in one without, a run that writes such a file is not blanked
    (`_read_runs`).

    The text is scanned with the git queries that are opaque operands masked
    (`_without_git_queries`): the spans keep their offsets, and the caller blanks the original text
    with them."""
    scanned = _without_git_queries(command)
    if WORDS_HANDED_ON.search(scanned):
        return []
    commands: list[_SimpleCommand] | None = _shell_words().simple_commands(
        scanned, substitutions=zone.shell_reads
    )
    if commands is None or any(
        each.in_pipeline and (not each.words or each.words[0].raw in GROUP_CLOSERS)
        for each in commands
    ):
        return []
    feeding = _feeds_code(commands, zone, cwd)
    if feeding and any(_writes_for_many(each) for each in commands):
        return []
    if _arms_reads(commands, zone) or _evaluates_unknown(commands, zone):
        return []  # a read may then write: `export TAR_OPTIONS=--remove-files; tar -c ~/x`
    lone = [word for word in _lone_assignments(commands) if _read_value(word, zone, cwd)]
    folders = (
        _bound_paths(scanned, commands) if zone.shell_reads else _bound_folders(scanned, commands)
    )
    while True:  # a folder name whose every mention is not in a read is no folder: read again
        view = _bound_view(commands, folders, zone)
        spans = [
            (word.start, word.end)
            for run in _read_runs(view, zone, feeding=feeding)
            for reader in run
            if len(run) == 1 or _filters(run, reader, zone)
            if not zone.shell_reads or all(_substitutions_read(w, zone, cwd) for w in reader.words)
            for word in _command_reads(reader.words, zone, folders)
        ] + _command_spans(view, zone, cwd, feeding=feeding)
        kept = {name: word for name, word in folders.items() if _only_read(word, scanned, spans)}
        if kept == folders:
            break
        folders = kept
    return spans + _read_assignments(lone, scanned, spans)


def _worktree_spans(
    command: str, zone: _Zone, cwd: str, spans: Sequence[tuple[int, int]]
) -> list[tuple[int, int]]:
    """The spans of the `.claude` component of the project worktree paths (`_project_worktree`) a
    Bash text only moves into: the one operand of a `cd` or `pushd`, or the one `-C` value of a
    plain git command (`_plain_command`), when the word spells the path plainly
    (`_claude_component`). The caller writes each as `_claude` (`_renamed`), the same length: the
    path keeps its depth and still leads below the project, but no `.claude` names the folder
    holding the plugins: `cd <repo>/.claude/worktrees/x && git add t/plugins/a.js`.

    None at all (the old reading stands) unless every one of these holds: the session's folder is
    clear of the zone; the scanner follows the text and the shell hands none of its words on
    (WORDS_HANDED_ON, CDPATH); every `cd`, `pushd` and `popd` word of the text is the command word
    of a scanned command with one literal operand (`_move_operands`) and the places the moves can
    lead to, from the session's folder, are none that is or holds the folder (`_stays_off`); and
    once the reads (`spans`) and the plain commands are blanked, no word left can name the
    folder: a command that is not plain (`env -C`, `xargs`, `find -execdir`, `python3 -c`, a shell
    string, an assignment, a heredoc) may cut a path or run elsewhere."""
    start = os.path.realpath(cwd)
    if (
        not zone.project_worktrees
        or "/worktrees/" not in command
        or not _clear_folder(start, zone)
        or WORDS_HANDED_ON.search(command)
        or "CDPATH" in command
    ):
        return []
    commands = _scanned_commands(command)
    moves = None if commands is None else _move_operands(command, commands, zone)
    places = None if moves is None else _places(moves, cwd)
    if commands is None or moves is None or places is None or not _stays_off(places, zone):
        return []
    plain = [each for each in commands if _plain_command(each, zone)]
    parts = [_git_parts(_proper_words(each.words)) for each in plain]
    git_folders = [
        word
        for part in parts
        if part is not None and (word := part[0]) is not None
        if _project_worktree(word.value, zone)
    ]
    linked = bool(git_folders) and _leads_into_user_folder(
        commands, [*places, *(word.value or "" for word in git_folders)], zone
    )
    found = [word for word in moves if _project_worktree(word.value, zone)]
    found += [] if linked else git_folders
    if not found:
        return []
    blanks = [*spans, *((each.start, each.end) for each in plain)]
    if any(_may_be_plugins(word, zone) for word in _words_of(_blank(command, blanks))):
        return []
    return [span for word in found if (span := _claude_component(word)) is not None]


def _claude_component(word: _ShellWord) -> tuple[int, int] | None:
    """The span, in the text as written, of the `.claude` component of a project worktree path
    word, when the word spells the path plainly (bare, or in one pair of quotes); None otherwise,
    and then the old reading stands for it."""
    value = word.value
    found = None if value is None else WORKTREE_PATH.fullmatch(value)
    if value is None or found is None:
        return None
    for quote in ("", '"', "'"):
        if word.raw == f"{quote}{value}{quote}":
            start = word.start + len(quote) + found.end(1) - len(CLAUDE_FOLDER)
            return start, start + len(CLAUDE_FOLDER)
    return None


def _renamed(text: str, spans: Iterable[tuple[int, int]]) -> str:
    """`text` with each span that holds `.claude` written as RENAMED_CLAUDE, of the same length:
    the path still leads somewhere below its folder, and no word names the holder of the plugins.
    A span that holds anything else is left as written."""
    chars = list(text)
    for start, end in spans:
        if text[start:end] == CLAUDE_FOLDER:
            chars[start:end] = RENAMED_CLAUDE
    return "".join(chars)


def _project_worktree(value: str | None, zone: _Zone) -> bool:
    """Whether a literal word is a project's worktree path: `<dir>/.claude/worktrees/<name>` and
    below, absolute, no `..`, whose `<dir>/.claude` is none of Claude Code's user folders and which
    itself is clear of the zone (`_clear_folder`), symlinks resolved."""
    found = None if value is None else WORKTREE_PATH.fullmatch(value)
    if value is None or found is None or UP_PATH.search(value):
        return False
    return os.path.realpath(found[1]) not in _user_folders() and _clear_folder(
        os.path.realpath(value), zone
    )


def _may_be_plugins(word: str, zone: _Zone) -> bool:
    """Whether a component of a word can be the zone's folder (`plugins`, `plug*`, `*`)."""
    return any(_matches_any(zone.globs, part) for part in word.split("/") if part)


def _move_operands(
    command: str, commands: Sequence[_SimpleCommand], zone: _Zone
) -> list[_ShellWord] | None:
    """The operands of the `cd` and `pushd` commands of a text, in order; None unless every `cd`,
    `pushd` and `popd` word of it (`_words_of`: one in a quote, a heredoc or a `$(...)` counts) is
    the command word of a scanned command with exactly one literal operand that does not start
    with `-` and holds no glob character, and that operand is a project worktree path or relative
    (`..` too: `cd ..`, where a text with a loop or a function is not followed)."""
    named = [word for word in _words_of(command) if word in CHANGE_DIR or word == "popd"]
    words = [_proper_words(each.words) for each in commands]
    moves = [line for line in words if line and line[0].value in {*CHANGE_DIR, "popd"}]
    operands = [line[1] for line in moves if len(line) == 2]
    if len(named) != len(moves) or len(operands) != len(moves) or len(moves) > MOST_WORKTREE_MOVES:
        return None
    if any(line[0].value == "popd" for line in moves):
        return None
    for word in operands:
        value = word.value
        if value is None or word.substitutions or not value or value.startswith("-"):
            return None
        if GLOB_CHARS.intersection(value):
            return None
        if value.startswith("/") and not _project_worktree(value, zone):
            return None
    if any(UP_PATH.search(word.value or "") for word in operands) and (
        REPEATING_WORDS.intersection(_words_of(command)) or FUNCTION_DEFINITION.search(command)
    ):
        return None
    return operands


def _places(moves: Sequence[_ShellWord], cwd: str) -> set[str] | None:
    """The folders the `cd`s of a text can leave a command in, from the session's folder as written
    and as resolved (`cd ..` goes up the written path). A `cd` may fail or not run (`a && b`,
    `a || b`, a subshell), so each one is taken as a way to the next place or none. None when
    there are more than MOST_WORKTREE_PLACES."""
    places = {os.path.abspath(cwd), os.path.realpath(cwd)}
    for word in moves:
        value = word.value or ""
        reached = {os.path.normpath(os.path.join(place, value)) for place in places}
        places |= reached | {os.path.realpath(place) for place in reached}
        if len(places) > MOST_WORKTREE_PLACES:
            return None
    return places


def _user_folders() -> frozenset[str]:
    """Claude Code's user folders (`_claude_folders`), symlinks resolved."""
    return frozenset(os.path.realpath(folder) for folder in _claude_folders())


def _in_user_folder(path: str, zone: _Zone, folders: Iterable[str]) -> bool:
    """Whether a path, symlinks resolved, is inside the zone or one of the resolved user folders
    (`_user_folders`)."""
    real = os.path.realpath(path)
    return _in_zone(real, zone) or any(_inside(real, folder) for folder in folders)


def _leads_into_user_folder(
    commands: Sequence[_SimpleCommand], bases: Iterable[str], zone: _Zone
) -> bool:
    """Whether a word of the commands that may be the plugins folder (`_may_be_plugins`) leads,
    resolved from any of the `bases` with symlinks followed, into the zone or a user folder. A
    word is a command's word, the value after the `=` of an option (`--output=x/plugins/a`) or a
    target of a redirection. Why: `git -C W` reads its words from W and the shell writes a `>`
    target from the session's folder, and a link inside W (`cfgl` -> the user folder) makes
    `cfgl/plugins/a` the zone though no word names `.claude`. After a `cd W` the other checks
    follow the `cd`; they do not follow `-C`. Each distinct word and base is resolved once; above
    MOST_LINK_CHECKS pairs none is, and the answer is yes: the old refusal stands."""
    texts = [
        text
        for each in commands
        for text in (
            *(word.value for word in each.words),
            *each.write_paths,
            *each.argument_writes,
            *each.redirect_inputs,
            *each.input_files,
        )
        if text is not None
    ]
    texts += [text.partition("=")[2] for text in texts if text.startswith("-") and "=" in text]
    words = [text for text in dict.fromkeys(texts) if _may_be_plugins(text, zone)]
    folders = list(dict.fromkeys(bases))
    if len(words) * len(folders) > MOST_LINK_CHECKS:
        return True  # too many to resolve in time: the old reading stands
    user_folders = _user_folders()
    return any(
        _in_user_folder(os.path.join(base, text), zone, user_folders)
        for text in words
        for base in folders
    )


def _stays_off(places: Iterable[str], zone: _Zone) -> bool:
    """Whether none of the folders the `cd`s of a text can lead to (`_places`) is one of Claude
    Code's user folders or inside the zone."""
    user_folders = _user_folders()
    resolved = {os.path.realpath(place) for place in places}
    return not any(place in user_folders or _in_zone(place, zone) for place in resolved)


def _plain_command(each: _SimpleCommand, zone: _Zone) -> bool:
    """Whether a simple command runs in the folder it is given and moves nowhere else: fully
    literal (every word and redirection target has a value, no heredoc), its name written plainly,
    no word with both a `..` and a component that can be the zone's folder, and one of: a plain git
    command (`_git_command`), python with a script, a file command (WORKTREE_FILE_COMMANDS), a sed
    that only edits or prints lines (`_plain_sed`), or a plugin check (`_is_plugin_check`)."""
    words = _proper_words(each.words)
    targets = [*each.write_paths, *each.redirect_inputs, *each.input_files, *each.argument_writes]
    values = [word.value for word in words]
    if not words or each.heredocs or None in targets or None in values:
        return False
    texts = [text for text in (*values, *targets) if text is not None]
    if any(word.substitutions for word in words) or words[0].raw != values[0]:
        return False
    if any(UP_PATH.search(text) and _may_be_plugins(text, zone) for text in texts):
        return False
    name = values[0] or ""
    if name == "git":
        return _git_command(words, zone)
    if PYTHON_NAME.fullmatch(name):
        return _script_word(name, words[1:]) is not None
    if name == "sed":
        return _plain_sed(words[1:])
    return name in WORKTREE_FILE_COMMANDS or _is_plugin_check(words)


def _git_command(words: Sequence[_ShellWord], zone: _Zone) -> bool:
    """Whether a git command has only `-C <folder>` (once) and `--no-pager` before a subcommand of
    WORKTREE_GIT_COMMANDS, and its folder, if any, is a project worktree path or a relative one
    with no `..`, no glob and no leading `-`."""
    parts = _git_parts(words)
    if parts is None or parts[1] not in WORKTREE_GIT_COMMANDS:
        return False
    folder = parts[0]
    if folder is None:
        return True
    value = folder.value or ""
    relative = bool(value) and not value.startswith(("/", "-")) and not UP_PATH.search(value)
    return _project_worktree(value, zone) or (relative and not GLOB_CHARS.intersection(value))


def _git_parts(words: Sequence[_ShellWord]) -> tuple[_ShellWord | None, str | None] | None:
    """The `-C` word (None when there is none) and the subcommand of a git command whose options
    before the subcommand are only `-C <word>`, once, and `--no-pager`; None for any other
    command or option."""
    if not words or words[0].value != "git":
        return None
    args = list(words[1:])
    folder = None
    while args and args[0].value in ("-C", "--no-pager"):
        if args[0].value == "-C":
            if folder is not None or len(args) < 2:
                return None
            folder, args = args[1], args[2:]
        else:
            args = args[1:]
    return folder, args[0].value if args else None


def _plain_sed(args: Sequence[_ShellWord]) -> bool:
    """Whether a sed has only WORKTREE_SED_OPTIONS, then one script of WORKTREE_SED_SCRIPT, then
    files that do not start with `-`."""
    values = [word.value or "" for word in args]
    at = 0
    while at < len(values) and values[at].startswith("-"):
        if values[at] not in WORKTREE_SED_OPTIONS:
            return False
        at += 1
    return (
        at < len(values)
        and WORKTREE_SED_SCRIPT.fullmatch(values[at]) is not None
        and not any(value.startswith("-") for value in values[at + 1 :])
    )


def _read_assignments(
    lone: Sequence[_ShellWord], command: str, spans: Sequence[tuple[int, int]]
) -> list[tuple[int, int]]:
    """The spans of the lone assignments whose name only reads use (`_only_read`), given the spans
    that read and, as it grows, these: `J=<file>; n=$(grep -c x $J)` has the second's value in a
    read only once the second is one. A name assigned more than once (`n=$(grep ...)` in a loop
    and again after it) counts its other assignments as reads: they all go or none does."""
    found: list[tuple[int, int]] = []
    pending = list(lone)
    while True:
        more = [
            word
            for word in pending
            if _only_read(word, command, [*spans, *found, *_assignments_of(word, pending)])
        ]
        if not more:
            return found
        found += [(word.start, word.end) for word in more]
        pending = [word for word in pending if word not in more]


def _assignments_of(word: _ShellWord, words: Sequence[_ShellWord]) -> list[tuple[int, int]]:
    """The spans of the assignment words among `words` that set the name `word` sets."""
    name = word.raw.partition("=")[0]
    return [(each.start, each.end) for each in words if each.raw.partition("=")[0] == name]


def _in_folder(word: _ShellWord, names: frozenset[str]) -> bool:
    """Whether a word is `$NAME` or `$NAME/path`, maybe in double quotes, for a NAME in `names`."""
    match = FOLDER_OPERAND.fullmatch(word.raw)
    return match is not None and match["name"] in names


def _bound_folders(command: str, commands: Sequence[_SimpleCommand]) -> dict[str, _ShellWord]:
    """The names the line's first command binds to a folder (`CM=~/x/y; sed -n 1p $CM/a.md`), by
    the assignment word: `$CM/...` then expands to one word that starts with `/`, never to an
    option. Only when that command is lone assignments at the very start of the line (not in a
    group, a subshell or after a test), followed by `;`, `&&` or a newline (not `&` or `|`: a
    subshell), each value a plain path (FOLDER_VALUE: from `/`, `~/` or `$HOME/`, no blank or
    glob), each name assigned once, and on a line that sets neither IFS nor HOME and runs no
    NAME_SETTERS (`read $n$m` sets a name `_only_read` cannot see). The caller keeps only names
    whose every mention is in a read (`_only_read`)."""
    first = next((each for each in commands if each.words), None)
    if first is None or command[: first.words[0].start].strip():
        return {}
    if not all(ASSIGNMENT.match(word.raw) for word in first.words):
        return {}
    after = command[first.words[-1].end :].lstrip(" \t")
    if not (after.startswith(("&&", "\n")) or (after[:1] == ";" and after[1:2] not in (";", "&"))):
        return {}
    if SPLIT_VARIABLE.search(command) or any(
        word.value in NAME_SETTERS for each in commands for word in each.words
    ):
        return {}
    assigned = Counter(
        match[1] for each in commands for word in each.words if (match := BINDING.match(word.raw))
    )
    folders: dict[str, _ShellWord] = {}
    for word in first.words:
        name, _, value = word.raw.partition("=")
        if FOLDER_VALUE.fullmatch(value) and assigned[name] == 1:
            folders[name] = word
    return folders


def _lone_assignments(commands: Sequence[_SimpleCommand]) -> list[_ShellWord]:
    """The assignment words of the commands that are assignments only (`do n=$(ls)` too)."""
    return [
        word
        for each in commands
        if (words := _proper_words(each.words)) and all(ASSIGNMENT.match(w.raw) for w in words)
        for word in words
    ]


def _bound_paths(command: str, commands: Sequence[_SimpleCommand]) -> dict[str, _ShellWord]:
    """The names a text binds once, in a lone assignment of a plain path (FOLDER_VALUE) wherever
    it stands (`F=~/x; sed -n 1p $F`), by the assignment word: `$F` then expands to a word that
    starts with `/` or `~`, never an option, or to nothing. Each such name has no other mention
    than `$NAME` (`_references`: not `for NAME`, `read NAME`), and the text sets neither IFS nor
    HOME and runs no NAME_SETTERS. The caller keeps the names a reader alone uses (`_only_read`)."""
    if SPLIT_VARIABLE.search(command) or any(
        word.value in NAME_SETTERS for each in commands for word in each.words
    ):
        return {}
    assigned = Counter(
        match[1] for each in commands for word in each.words if (match := BINDING.match(word.raw))
    )
    paths: dict[str, _ShellWord] = {}
    for word in _lone_assignments(commands):
        name, _, value = word.raw.partition("=")
        if FOLDER_VALUE.fullmatch(value) and assigned[name] == 1 and _references(name, command):
            paths[name] = word
    return paths


def _references(name: str, command: str) -> bool:
    """Whether every mention of a name in a command, as a whole token, is `$NAME` or `${NAME`, but
    for its one assignment."""
    mentions = len(re.findall(rf"(?<!\w){re.escape(name)}(?!\w)", command))
    return mentions == 1 + len(re.findall(rf"\$\{{?{re.escape(name)}(?!\w)", command))


def _bound_view(
    commands: Sequence[_SimpleCommand], names: Mapping[str, _ShellWord], zone: _Zone
) -> list[_SimpleCommand]:
    """The commands with each word of a bound name (`_bound_paths`) read as its path, for a zone
    with `shell_reads`: no word is then an option. The others as they are."""
    if not zone.shell_reads or not names:
        return list(commands)
    paths = {name: word.raw.partition("=")[2] for name, word in names.items()}
    bound: list[_SimpleCommand] = _shell_words().bind_names(commands, paths)
    return bound


def _clear_folder(path: str | None, zone: _Zone) -> bool:
    """Whether a resolved folder is neither in the zone nor one that holds it (or is it)."""
    return (
        path is not None
        and not _in_zone(path, zone)
        and not any(_inside(os.path.realpath(root), path) for root in zone.roots)
    )


def _clear_cd(each: _SimpleCommand, cwd: str, zone: _Zone) -> bool:
    """Whether a `cd` or `pushd` has one literal operand, from `/` or `~/` or a lone `~` (after a
    `--`), that is a folder clear of the zone (`_clear_folder`)."""
    operands = [word for word in _proper_words(each.words)[1:] if word.value != "--"]
    if len(operands) != 1 or operands[0].value is None:
        return False
    return CD_LITERAL.match(operands[0].value) is not None and _clear_folder(
        _resolve(operands[0].value, cwd), zone
    )


def _cds_clear(command: str, cwd: str, zone: _Zone, climb: int) -> bool:
    """Whether the folder a Bash command starts in and each `cd` of its text lead nowhere near the
    zone, so a relative word after one names no part of it: by the scanned commands
    (`_scanned_cds_clear`), or, where the scanner cannot follow the text or a `cd` sits in a
    quoted string (`ssh h 'cd /x && ...'`), by the text itself with the `climb` folders above
    each cd's (`_written_cds_clear`, `_glob_climb`)."""
    if not _clear_folder(os.path.realpath(cwd), zone):
        return False
    return _scanned_cds_clear(command, cwd, zone) or _written_cds_clear(command, cwd, zone, climb)


def _scanned_cds_clear(command: str, cwd: str, zone: _Zone) -> bool:
    """Whether each `cd` of a text is clear (`_clear_cd`): every `cd` word of the text
    (`_words_of`: one in a quote or a heredoc counts) is the command word of a `cd` of the scanned
    text, and no word has a `..` component."""
    commands = _scanned_commands(command)
    if commands is None:
        return False
    if any(UP_PATH.search(_unquoted(word.raw)) for each in commands for word in each.words):
        return False
    moves = [
        each
        for each in commands
        if (words := _proper_words(each.words)) and words[0].value in CHANGE_DIR
    ]
    named = [word for word in _words_of(command) if word in CHANGE_DIR]
    return len(named) == len(moves) and all(_clear_cd(each, cwd, zone) for each in moves)


def _written_cds_clear(command: str, cwd: str, zone: _Zone, climb: int) -> bool:
    """Whether each `cd` of a text, read from the text as written, is clear: every `cd` or `pushd`
    word (CD_WORD, as many as `_words_of` finds, so `c''d` is none of them) has one literal
    operand from `/` or `~/` (CD_OPERAND) whose folder and the ones a glob may climb to
    (`_glob_climb`) are clear of the zone, there is no `popd`, and no word has a `..` component."""
    words = _words_of(command)
    if "popd" in words or any(UP_PATH.search(word) for word in words):
        return False
    found = list(CD_WORD.finditer(command))
    if len(found) != sum(word in CHANGE_DIR for word in words):
        return False
    for each in found:
        operand = CD_OPERAND.match(command, each.end())
        path = operand and (operand.group("quoted") or operand.group("bare"))
        if not path or path == "~" or not _clear_up(_resolve(path, cwd), climb, zone):
            return False
    return True


def _glob_climb(glob_text: str) -> int:
    """How many folders up a glob of a Bash call's glob text (reads blanked) may climb: bash
    before 5.2 matches `..` with `.*`, so `.*/.claude` after `cd ~/proj` is `~/.claude`. The most
    components in one word the shell may expand (`_shell_glob_words`) that climb (`_climbed`)."""
    return max(
        (_climbed(word).split("/").count("..") for word in _shell_glob_words(glob_text)),
        default=0,
    )


def _clear_up(folder: str | None, climb: int, zone: _Zone) -> bool:
    """Whether a folder and the `climb` folders above it are clear of the zone (`_clear_folder`)."""
    if folder is None:
        return False
    path = Path(folder)
    return all(_clear_folder(str(above), zone) for above in [path, *path.parents][: climb + 1])


def _globs_apart(command: str, cwd: str, zone: _Zone) -> bool:
    """Whether a text, for a zone with `globs_apart`, only reads (`_only_reads_apart`) and no glob of
    it can lead to the zone: each `cd` goes to a literal folder clear of it (`_cds_clear`)
    and not named like one that holds it, wherever that folder is, no other word can name such a
    folder (`.claude`, `.c*`) or names a file of the zone, and none holds a brace, which may make
    such a name. A bare `*` matches no name that starts with a dot."""
    commands = _scanned_commands(command) if GLOB_CHARS.intersection(command) else None
    if commands is None or "{" in command:
        return False
    lines = [_proper_words(each.words) for each in commands]
    moves = [line for line in lines if line and line[0].value in CHANGE_DIR]
    if len(moves) != sum(word in CHANGE_DIR for word in _words_of(command)):
        return False  # a `cd` in a quoted text
    if not _cds_clear(command, cwd, zone, _glob_climb(command)):
        return False
    operands = [word for move in moves for word in move[1:]]
    folders = {
        os.path.basename(place)
        for word in operands
        for place in _both_places(_unquoted(word.raw), cwd)
    }
    if folders.intersection((*zone.parents, *zone.globs)):
        return False
    if os.path.basename(os.path.realpath(cwd)) in zone.parents:
        return False  # where the text goes on after a `cd` that fails
    files = zone.entries or zone.globs  # the settings zone is its files, and has no entries
    rest = _blank(command, [(word.start, word.end) for word in operands])
    parts = {part for word in _words_of(rest) for part in word.split("/")}
    if any(
        part in files or (set(part) != {"*"} and _matches_any(zone.parents, part)) for part in parts
    ):
        return False
    return _only_reads_apart(command, cwd)


def _reads_plainly(words: Sequence[_ShellWord]) -> bool:
    """Whether a command is one of PLAIN_READERS by its plain name (no wrapper, assignment or loop),
    with no live `$`. A `find` has only the words of `_lists_files`. A `grep` has only options of
    GREP_OPTION, and no glob from a word's first character on, which may become an option."""
    if not words or words[0].value not in PLAIN_READERS:
        return False
    if any(_live_dollars(word.raw) for word in words):
        return False
    if words[0].value == "find":
        return _lists_files(words)
    return words[0].value not in GREPS or all(
        GREP_OPTION.fullmatch(_unquoted(word.raw))
        if _unquoted(word.raw).startswith("-")
        else _unquoted(word.raw)[:1] not in GLOB_CHARS or not _may_expand([word])
        for word in words[1:]
    )


def _both_places(path: str, cwd: str) -> list[str]:
    """Where a path leads by its names and by its links."""
    return [place for place in (_by_name(path, cwd), _resolve(path, cwd)) if place is not None]


@functools.cache
def _only_reads_apart(command: str, cwd: str) -> bool:
    """`_only_reads_text` for the zones that do not ask it for themselves, asked once for a call: of
    one zone that holds the user folder, coven's config and the settings files. Every command is a
    plain reader (`_reads_plainly`), and every word stands in the text as it is run: no `$` outside
    single quotes, no backtick. It writes no file the guard does not know or that is named like one
    of these places, wherever it is."""
    commands = _scanned_commands(command)
    if commands is None or "`" in command:
        return False
    if "$" in _blank(command, [(word.start, word.end) for c in commands for word in c.words]):
        return False  # in a redirect or a heredoc
    if not all(_reads_plainly(each.words) for each in commands):
        return False
    user, config, settings = _claude_folder_zone(), _config_zone(), _settings_zone()
    zone = user._replace(
        roots=(*user.roots, *config.roots, *settings.roots), suffixes=settings.suffixes
    )
    if not _only_reads_text(command, zone, cwd):
        return False
    tokens = config.tokens | settings.tokens
    return not any(
        file is None
        or any(_names_token(place, tokens) for place in (file, *_both_places(file, cwd)))
        for each in commands
        for file in each.write_paths
    )


def _runs_code(each: _SimpleCommand, zone: _Zone) -> bool:
    """Whether a simple command, after its wrappers, is an interpreter (INTERPRETERS, python by
    PYTHON_NAME) that takes its code from a word, standard input or a heredoc: not one that runs
    a script file (`_script_word`), which stays a read of that file."""
    words = _unwrap(_proper_words(each.words), zone)
    name = _program_name(words[0], zone) if words else None
    if name is None:
        return False
    name = _basename(name)
    known = name in INTERPRETERS or PYTHON_NAME.fullmatch(name) is not None
    return known and _script_word(name, words[1:]) is None


def _spellings(zone: _Zone) -> list[str]:
    """The ways a text may write the roots of the zone: as paths, from `~` and from `$HOME`."""
    home = Path.home()
    found: list[str] = []
    for root in zone.roots:
        found += [str(root), os.path.realpath(root)]
        if root.is_relative_to(home):
            rest = root.relative_to(home).as_posix()
            found += [f"~/{rest}", f"$HOME/{rest}", f"${{HOME}}/{rest}"]
    return found


def _code_names_zone(text: str, zone: _Zone) -> bool:
    """Whether code names the zone: a root written out (`_spellings`), `CLAUDE_CONFIG_DIR`, or
    `.claude` with a way to find the home folder (HOME_LOOKUP) in the same code."""
    return (
        any(spelling in text for spelling in _spellings(zone))
        or "CLAUDE_CONFIG_DIR" in text
        or (CLAUDE_FOLDER in text and HOME_LOOKUP.search(text) is not None)
    )


def _interpreter_names_zone(command: str, zone: _Zone) -> bool:
    """Whether a Bash command runs interpreter code that names the zone (`_runs_code`,
    `_code_names_zone`). The code is the text of the command and of the commands piped into or
    out of it, heredocs included (`cat <<'E' | python3 -`). Not a script file it runs, nor one
    written by `cat > FILE <<'E'` to run later. False when the scanner cannot follow the text:
    the other checks read it whole."""
    commands = _scanned_commands(command)
    if commands is None:
        return False
    return any(
        _code_names_zone(
            "\n".join(command[each.start : each.end] for each in run if each.words), zone
        )
        for run in _pipelines(commands)
        if any(_runs_code(each, zone) for each in run)
    )


def _bash_touches(call: Call, zone: _Zone, *, follow_cds: bool = False) -> bool:
    """A command run in the zone, or whose text reaches it. For a zone a session may read
    (`writes_only`), every word that only reads or runs a file is blanked first
    (`_read_spans`): what is left reaches it only by a write. With `follow_cds`, every `cd` of
    the text counts as one the guard can follow, from a start folder that is clear of the zone: what
    is asked is whether a `cd` it cannot follow is the only reason for a touch.

    A call with `cut` is judged by what its commands change alone (`_commands_reach`): how its words
    are cut tells where a program stands, and nothing about the names and paths in the text."""
    cwd = os.path.realpath(call.cwd)
    bash = _bash(call)
    if zone.writes_only and _only_reads_text(bash.command, zone, call.cwd):
        return False  # it writes nothing, in the zone or out of it
    if any(_inside(cwd, os.path.realpath(root)) for root in zone.roots) and not _in_own(cwd, zone):
        return True
    sets = _regex_sets(bash.command)
    code, glob_code = (
        _with_sets(each, sets, bash.command) for each in (bash.code, _globbing_code(bash))
    )
    if zone.writes_only:
        if zone.shell_reads and _interpreter_names_zone(bash.command, zone):
            return True
        spans = _read_spans(bash.command, zone, call.cwd)
        projects = _worktree_spans(bash.command, zone, call.cwd, spans)
        code, glob_code = _blank(code, spans), _blank(glob_code, spans)
        code, glob_code = _renamed(code, projects), _renamed(glob_code, projects)
    if zone.writes_inside and _odd_job_mention(code):
        return True  # CLAUDE_JOB_DIR used otherwise than as written out: where it goes is unknown
    clear = (follow_cds and _clear_folder(cwd, zone)) or (
        zone.shell_reads and _cds_clear(bash.command, call.cwd, zone, _glob_climb(glob_code))
    )
    apart = zone.globs_apart and _globs_apart(bash.command, call.cwd, zone)
    where = _Where(call.cwd, cds_clear=clear, globs_apart=apart)

    def reaches(blanked: Sequence[tuple[int, int]], judged: _Zone) -> bool:
        texts = (
            (_blank(code, blanked), _blank(glob_code, blanked)) if blanked else (code, glob_code)
        )
        variants = (_loop_variants(bash.command, *texts) if zone.writes_inside else []) or [texts]
        if call.cut:
            views = (
                view
                for text, _ in variants
                for operands in (False, True)
                for cut in [_judged_cut(text, bash.command, operands=operands)]
                for view in (cut, _with_braces(cut, text))
            )
            return any(_cut_reaches(view, call.cwd, judged) for view in dict.fromkeys(views))
        # as the shell joins a line that a backslash ends to the next: besides the text as written,
        # since it joins none in a comment, in single quotes or in a quoted heredoc. A line that
        # ends in an even number of backslashes is joined here too, though the shell joins none:
        # this reading can only refuse
        joined = [
            (text.replace(LINE_CONTINUATION, ""), globbing.replace(LINE_CONTINUATION, ""))
            for text, globbing in variants
            if LINE_CONTINUATION in text
        ]
        return any(
            _text_reaches(text, where, judged, glob_text=globbing)
            for text, globbing in (*variants, *joined)
        )

    return _reaches_unread(bash.command, zone, reaches)


def _cut_reaches(text: str, cwd: str, zone: _Zone) -> bool:
    """`_commands_reach` for a `_shell_cut`, as written and with its lines joined, with its variables
    expanded each way (`_expansions`)."""
    return any(
        _commands_reach(view, cwd, zone)
        for each in dict.fromkeys((text, text.replace(LINE_CONTINUATION, "")))
        for view, _ in _expansions(each, each)
    )


def _with_braces(cut: str, text: str) -> str:
    """`cut`, a `_shell_cut` of `text`, with the braces of each `${...}` as written: a folder is known by
    them, whatever operator or blank stands in them."""
    glued = _glued_expansions(text, variables=True)
    return "".join(
        was if was in "{}" and was != now else char
        for char, was, now in zip(cut, text, glued, strict=True)
    )


def _reaches_unread(
    command: str, zone: _Zone, reaches: Callable[[Sequence[tuple[int, int]], _Zone], bool]
) -> bool:
    """Whether a text reaches the zone, a word by a process's own link counting only outside the
    operands of readers (`_read_only_spans`). `reaches` judges the text with some spans blanked for a
    zone. By place, not by spelling: a path a reader takes counts where another command names it
    too, once loops and braces are written out as well. A text that does not reach the zone with
    every such word counted is not looked at again."""
    if not reaches((), zone):
        return False
    spans = _read_only_spans(command, zone) if _counts_links(zone) and zone.walks else []
    # with the readers' operands out first: that settles most refusals in two looks
    return not spans or reaches(spans, zone) or reaches((), zone._replace(links=False))


def _loop_variants(command: str, code: str, glob_code: str) -> list[tuple[str, str]]:
    """The code and glob texts with the variable of each loop over literal words
    (`_literal_loops`) written as each of its words in turn; none when there is no such loop or
    more than shell_words.BRACE_MEMBERS ways to write them."""
    loops = _literal_loops(command)
    cap: int = _shell_words().BRACE_MEMBERS
    if not loops or math.prod(map(len, loops.values())) > cap:
        return []
    variants: list[tuple[str, str]] = []
    for values in itertools.product(*loops.values()):
        texts = (code, glob_code)
        for name, value in zip(loops, values, strict=True):
            reference = _loop_reference(name)
            texts = (reference.sub(value, texts[0]), reference.sub(value, texts[1]))
        variants.append(texts)
    return variants


@functools.lru_cache(maxsize=1)  # a call's text is looked at more than once
def _literal_loops(command: str) -> Mapping[str, Sequence[str]]:
    """The variables of a Bash text's `for NAME in WORDS` loops whose every value the guard can
    write in, with those words: each word is literal (LOOP_VALUE), NAME is a LOOP_NAME the text
    names in no other word and sets no other way (`NAME=`, LOOP_SETTERS), and every mention of it
    is a plain `$NAME` the shell expands inside the loop's body (`_mentions_in_body`). None in a
    text with a heredoc, whose quoting `_live_dollars` does not read, or one that may change how a
    value splits (`_changes_word_splitting`). The scanner reads no `${...}`; a LONE_BRACKET is
    read as `\\[`."""
    command = LONE_BRACKET.sub(r"\\[", command)
    commands = _shell_words().simple_commands(command)
    if (
        commands is None
        or "<<" in command
        or LOOP_SETTERS.intersection(_words_of(command))
        or _changes_word_splitting(command)
    ):
        return {}
    named = Counter(word.value for each in commands for word in each.words)
    loops: dict[str, list[str]] = {}
    for at, each in enumerate(commands):
        words = each.words
        if len(words) < 4 or words[0].value != LOOP or words[2].value != "in":
            continue
        name, end = words[1].raw, _loop_end(commands, at)
        values = [_loop_value(word) for word in words[3:]]
        literal = [value for value in values if value is not None]
        if len(literal) < len(values) or end is None or named[name] != 1:
            continue
        if _loop_name_kept(command, name) and _mentions_in_body(
            command, name, (words[-1].end, end)
        ):
            loops[name] = literal
    return loops


def _loop_name_kept(command: str, name: str) -> bool:
    """Whether a loop variable's name is a LOOP_NAME the shell sets no value of itself, which a
    Bash text assigns nowhere (`NAME=`, `NAME+=`, `NAME[1]=`)."""
    if not LOOP_NAME.fullmatch(name) or name in SHELL_SET_NAMES:
        return False
    return not re.search(rf"(?<![\w$]){name}(?:\[[^\]]*\])?\+?=", command)


def _loop_value(word: _ShellWord) -> str | None:
    """A loop word the guard can write in for its variable: a literal LOOP_VALUE with no `..`
    component."""
    value = word.value
    if value is None or word.substitutions or not LOOP_VALUE.fullmatch(value):
        return None
    return None if ".." in value.split("/") else value


def _loop_end(commands: Sequence[_SimpleCommand], header: int) -> int | None:
    """Where the `done` that closes the loop of the command at `header` starts, counting the loops
    opened in its body (LOOP_OPENERS, after any COMMAND_OPENERS but those); None when the text
    does not close it."""
    depth = 0
    for each in commands[header + 1 :]:
        words = [word.value for word in each.words]
        if words[:1] == [LOOP_END]:
            if depth == 0:
                return each.words[0].start
            depth -= 1
        lead = next((word for word in words if word not in COMMAND_OPENERS - LOOP_OPENERS), None)
        depth += lead in LOOP_OPENERS
    return None


def _loop_reference(name: str) -> re.Pattern[str]:
    """`$NAME`, not glued to a word character, nor zsh's `$NAME[1]` or `$NAME:h`."""
    return re.compile(rf"\${name}(?![\w\[:])")


def _mentions_in_body(command: str, name: str, body: tuple[int, int]) -> bool:
    """Whether every `$NAME` of a Bash text is a `_loop_reference` (not zsh's `$NAME[1]`) the shell
    expands (`_live_dollars`) between the `body` offsets. Any other form (`$=NAME`, `$#NAME`) is
    left as an expansion the guard does not follow."""
    live = _live_dollars(command)
    mentions = re.finditer(rf"\${name}(?!\w)", command)
    plain = _loop_reference(name)
    return all(
        plain.match(command, mention.start())
        and mention.start() in live
        and body[0] <= mention.start() < body[1]
        for mention in mentions
    )


def _is_zone_path(text: str, cwd: str, zone: _Zone) -> bool:
    """Whether `text`, trimmed, is a path in the zone (a path may hold spaces), or a place its walk
    leads to is (`_places_hit`)."""
    path = text.strip()
    resolved = _resolve(path, cwd)
    return _in_zone(resolved, zone) or _places_hit(_walked_places(path, cwd, zone), zone, resolved)


def _string_reaches(text: str, cwd: str, zone: _Zone) -> bool:
    """An MCP input string that is a path in the zone, or whose words reach it as a Bash
    command's would: an MCP tool may run a command or a query, in a directory of its own. For
    the user folder a `file://` URL is read as its path, and a string that is a relative path
    (no blank, no other URL scheme) with a component that may be the folder or `.claude.json`
    (`.claude/x`, `../.claude.json`) counts: the tool's own folder may be home. A set in a
    component with no literal character is a regular expression's (`_regex_sets`)."""
    if zone.writes_inside:
        text = FILE_URL.sub(lambda url: urllib.parse.unquote(url[1]), text)
        if _relative_names_holder(text.strip(), zone):
            return True
    text = _with_sets(text, _regex_sets(text, shell=False), text)
    where = _Where(cwd, known=False)
    return _is_zone_path(text, cwd, zone) or _reaches_unread(
        text, zone, lambda blanked, judged: _text_reaches(_blank(text, blanked), where, judged)
    )


def _relative_names_holder(path: str, zone: _Zone) -> bool:
    """Whether a relative path has a component that names a root of the zone (`zone.globs`) or a
    sibling of one of its files (`.claude.json.bak`), as written: an MCP tool expands no glob."""
    if path.startswith(("/", "~", "$")) or URL_SCHEME.match(path) or BLANK.search(path):
        return False
    siblings = tuple(f"{file.name}." for file in zone.siblings)
    return any(part in zone.globs or part.startswith(siblings) for part in path.split("/"))


def _tool_writes(call: Call, zone: _Zone) -> bool:
    """An edit tool's file path in the zone, or for a zone with `writes_inside` one that goes by
    a process's own link or ends in /proc (`_walks_by_alias`), or any MCP input string that
    reaches it. An edit tool's `content` is never read: there free text is file content, not a
    command."""
    if call.tool in EDIT_TOOLS:
        return any(
            _is_zone_path(v, call.cwd, zone)
            or (zone.writes_inside and _walks_by_alias(v.strip(), call.cwd, zone))
            for key in PATH_KEYS
            if isinstance(v := call.tool_input.get(key), str)
        )
    if call.tool.startswith(MCP_PREFIX):
        return any(_string_reaches(t, call.cwd, zone) for t in _strings(call.tool_input))
    return False


def _zone_refusal(
    zone: _Zone,
    role: str,
    *,
    unfollowed_cd: bool = False,
    unknown_folder: bool = False,
    by_walk: bool = False,
) -> Refused:
    """The refusal of a zone, with a hint when only a `cd` the guard cannot follow caused it (by a
    glob or by a path after it), or only the walk of a path."""
    reach = (
        "nor reach it through MCP tools; in Bash it may only read it (cat, ls, grep, find) and run"
        " its scripts"
        if zone.writes_only
        else "nor reach it through Bash or MCP tools (use Read)"
    )
    message = (
        f"{PREFIX} a '{role}' session cannot write to {zone.label}, {reach}; only the GM session"
        " may. In Bash, glob-like text in a heredoc body or a script counts too"
        " (`**x**`, `.c*`): write the script with the Write tool and run it in its own Bash call"
    )
    if unfollowed_cd:
        message += ". " + UNFOLLOWED_CD_HINT
    if unknown_folder:
        message += ". " + UNKNOWN_FOLDER_HINT
    if by_walk:
        message += ". " + WALKED_HINT
    return Refused(message, zone.name, hook_support.PLACE)


def _bash(call: Call) -> Bash:
    """A Bash call's command and code text; none here is a bug, and the guard blocks on it."""
    if call.bash is None:
        raise TypeError("a Bash rule was given a call without a command")
    return call.bash


PLAIN, SINGLE, DOUBLE = 0, 1, 2


def _quote_mask(text: str) -> bytearray:
    """A mask of `text`: SINGLE for each character inside single quotes (or `$'...'`, where a
    backslash escapes the quote), DOUBLE inside double quotes, quotes included, else PLAIN. A
    character after a backslash is PLAIN. Every quote mark counts, a comment's or a heredoc body's
    too, so one of those may flip the mask for what follows and hide a real parenthesis, `$` or
    backtick: only `_scanned_quote_mask` knows where they are."""
    return _skipping_quote_mask(text, ())[0]


def _skipping_quote_mask(text: str, skipped: Sequence[tuple[int, int]]) -> tuple[bytearray, bool]:
    """`_quote_mask` that reads each of the `skipped` spans as plain text with no quote in it, and
    whether the spans fit the quotes: False when one starts inside a quote or inside a character
    the mask has already passed (a backslash that jumps over its start), so the mask and the spans
    do not agree on what is a quote. An empty span is none, so every jump moves forward; one that
    starts inside another is never entered and does not fit."""
    mask = bytearray(len(text))
    ends: dict[int, int] = {}
    for start, end in skipped:
        if end > start:
            ends[start] = max(end, ends.get(start, end))
    entered = 0
    quote = ""  # the quote that is open: `'`, `$'` or `"`
    at = 0
    while at < len(text):
        if at in ends:
            if quote:
                return mask, False
            entered += 1
            at = ends[at]
        else:
            at, quote = _mask_char(text, at, quote, mask)
    return mask, entered == len(ends)


def _mask_char(text: str, at: int, quote: str, mask: bytearray) -> tuple[int, str]:
    """Mark the character of `text` at `at` in `mask` (and what it escapes or opens), given the
    quote that is open; the position of the next character and the quote that is open then."""
    char = text[at]
    if quote in ("'", "$'"):
        mask[at] = SINGLE
        if char == "\\" and quote == "$'":
            at += 1
            if at < len(text):
                mask[at] = SINGLE
        elif char == "'":
            quote = ""
    elif char == "\\":
        at += 1
    elif quote == '"':
        mask[at] = DOUBLE
        quote = "" if char == '"' else quote
    elif char == "'" or (char == "$" and text[at + 1 : at + 2] == "'"):
        quote = "'" if char == "'" else "$'"
        mask[at : at + len(quote)] = bytes([SINGLE]) * len(quote)
        at += len(quote) - 1
    elif char == '"':
        quote = '"'
        mask[at] = DOUBLE
    return at + 1, quote


def _scanned_quote_mask(text: str) -> bytearray | None:
    """The quote mask of `text` with each comment and heredoc body read as the scanner reads it
    (shell_words.comment_spans, quoted_heredoc_spans), plain text with no quote in it: `# it's`
    opens nothing. None where nothing is proven: the scanner cannot follow the text, or its spans
    and the quotes disagree. A caller then keeps the old reading."""
    comments = _shell_words().comment_spans(text)
    bodies = _shell_words().quoted_heredoc_spans(text)
    if comments is None or bodies is None:
        return None
    mask, fits = _skipping_quote_mask(text, sorted([*comments, *bodies]))
    return mask if fits else None


def _brace_reads(text: str, name_end: int, *, length: bool) -> bool:
    """Whether what follows the name inside `${...}` expands to the value or text made from it:
    `}`, or one of the operators in ROLE_READ_OPERATORS, `:` and a default or an offset, `@` and a
    transform that quotes or changes case. Not an assignment (`=`, `:=`, zsh `::=`), a subscript
    (`[`: a scalar has no use for one, and an expansion in it may hide a `]`), or a transform that
    names the variable (`@A`, `@K`, `@a`, `@P`). In `${#X}` the length, nothing else may follow."""
    char, after = text[name_end : name_end + 1], text[name_end + 1 : name_end + 2]
    if char == "}":
        return True
    if length:
        return False
    if char == ":":
        return after in ROLE_AFTER_COLON
    if char == "@":
        return after in ROLE_TRANSFORMS and text[name_end + 2 : name_end + 3] == "}"
    return char in ROLE_READ_OPERATORS


def _role_read_start(text: str, at: int, quotes: bytearray) -> int | None:
    """Where the parameter expansion that reads the name at `text[at:]` starts (its `$`), None
    when that is not a plain read: the name is in single quotes, its `$` is escaped, it is part
    of a longer name, `${!X`, `${(flags)X` or another prefix stands before it, or what follows it
    is not a read (`_brace_reads`)."""
    name_end = at + len(ROLE_VAR)
    if at == 0 or quotes[at] == SINGLE or text[name_end : name_end + 1].replace("_", "a").isalnum():
        return None
    before = at - 1
    braced = text[before] != "$"
    length = braced and text[before] == "#"  # `${#X}`
    if length:
        before -= 1
    if braced:
        if before < 1 or text[before] != "{" or text[before - 1] != "$":
            return None
        before -= 1
    escaped = False
    run = before - 1
    while run >= 0 and text[run] == "\\":  # `\$X` is text, `\\$X` is a read
        escaped = not escaped
        run -= 1
    if escaped or (braced and not _brace_reads(text, name_end, length=length)):
        return None
    return before


def _printenv_words(commands: Sequence[_SimpleCommand]) -> list[tuple[int, int]]:
    """The span of each word that is the name, among the arguments of a simple command that
    starts with `printenv`."""
    return [
        (word.start, word.end)
        for command in commands
        if command.words and command.words[0].value == "printenv"
        for word in command.words[1:]
        if word.value == ROLE_VAR
    ]


def _only_child_processes(
    commands: Sequence[_SimpleCommand],
    inert: frozenset[str] = INERT_BUILTINS,
    past_time: bool = False,
) -> bool:
    """Whether every simple command starts with a literal word that the shell does not run itself
    (SHELL_OWN_WORDS, but for the `inert` ones) and is no assignment: only the shell can change its
    own variables, a child process cannot. A text that defines `cd` or `grep` (a function, an
    alias) has a parenthesis, `function`, `alias` or an assignment, each of which fails here. With
    `past_time` a plain `time` and its options (TIME_OPTIONS) before the command are read past, and
    the word after them is judged."""
    for command in commands:
        words = command.words
        if past_time and len(words) > 1 and words[0].raw == words[0].value == "time":
            words = words[1:]
            while words and words[0].value in TIME_OPTIONS:  # `time -p export PATH=x`
                words = words[1:]
        if words:
            first = words[0]
            if first.value is None or "=" in first.raw:
                return False
            if first.value in SHELL_OWN_WORDS and first.value not in inert:
                return False
    return True


def _name_patterns(code: str, commands: Sequence[_SimpleCommand]) -> list[tuple[int, int]]:
    """The spans of the grep pattern words, in the printing commands (`_printing_commands`) of a
    scanned text, that hold the role variable's name. Each command is cut from the text and read
    on its own with `shell_words.without_patterns`, which blanks the pattern words of `grep`,
    `egrep` and `fgrep` (`-e PATTERN`, `--regexp=PATTERN`, or the first operand when no option
    can follow it), and never a file operand, a word the shell expands, or anything after an
    option it does not know (`-f FILE`). A pattern with a blank in it gives one span for each
    part. A command with a heredoc is skipped: its span runs to the end of the body and covers the
    commands after it, so a place would be counted twice."""
    spans: list[tuple[int, int]] = []
    for each in _printing_commands(commands):
        text = code[each.start : each.end]
        if each.heredocs or ROLE_VAR not in _unquoted(text):
            continue
        blanked = _shell_words().without_patterns(text)
        at = 0
        while at < len(text):
            if text[at] == blanked[at]:
                at += 1
                continue
            end = at
            while end < len(text) and text[end] != blanked[end]:
                end += 1
            if ROLE_VAR in _unquoted(text[at:end]):
                spans.append((each.start + at, each.start + end))
            at = end
    return spans


def _may_run_in_the_shell(text: str, quotes: bytearray) -> bool:
    """Whether `text` has, outside single quotes, a parenthesis (a subshell, a function, `((`), a
    backtick, or a `$` that may expand to the word `printenv NAME` leaves in `$_` or run arithmetic
    (`$_`, `$((...))`, `$[...]`, `${...}`)."""
    for at, char in enumerate(text):
        if quotes[at] == SINGLE:
            continue
        if char == "`" or (char in "()" and quotes[at] == PLAIN):
            return True
        if char == "$" and text[at + 1 : at + 2] not in ROLE_SAFE_AFTER_DOLLAR:
            return True
    return False


def _role_changes(code: str) -> bool:
    """Whether the code text may set or unset the session role variable. Every place the name
    stands must read it: a word of a `printenv` command, a grep pattern in a printing command
    (`_name_patterns`: the name is text there), or a parameter expansion that expands to the value
    or text made from it (`$X`, `${X:-d}`, `${#X}`, `${X@Q}`; see `_brace_reads`), never to the
    name (`${X@A}`, `${!X@}`). This catches a direct or accidental change of the role, not a name
    built at run time.

    `printenv NAME` leaves the name in `$_`, and `grep NAME` may leave it there too, so either
    stays allowed only on a line where nothing but a child process runs (or a `cd` or `pwd`, which
    set no variable but PWD and OLDPWD): no other builtin, reserved word, assignment or function,
    no parenthesis, and no `$` outside single quotes that is not a read of the name itself. Else a
    later `let e`, `test -v` or `[[ ]]` may evaluate `$_` in the shell as arithmetic and assign it.
    A pattern is text only while it reaches the terminal: written to a file or piped on, it may
    become a command or an environment (`grep -o NAME=gm f | sh`)."""
    spelled = _unquoted(code)  # `unset COVEN_S''ESSION_ROLE`
    total = spelled.count(ROLE_VAR)
    if total == 0:
        return False
    commands = _shell_words().simple_commands(code)
    quotes = _scanned_quote_mask(code)
    if quotes is None:  # no proof of where a quote starts: no exemption below stands
        commands, quotes = None, _quote_mask(code)
    words = [] if commands is None else _printenv_words(commands)
    reads: list[tuple[int, int]] = []
    at = code.find(ROLE_VAR)
    while at >= 0:
        start = _role_read_start(code, at, quotes)
        if start is not None and not any(a <= at < b for a, b in words):
            reads.append((start, at + len(ROLE_VAR)))
        at = code.find(ROLE_VAR, at + 1)
    patterns = 0  # the places in grep patterns that are no read
    read_starts = [read for read, _ in reads]  # in text order
    for start, end in [] if commands is None else _name_patterns(code, commands):
        patterns += _unquoted(code[start:end]).count(ROLE_VAR)
        patterns -= bisect.bisect_left(read_starts, end) - bisect.bisect_left(read_starts, start)
    if total != len(reads) + len(words) + patterns:  # a place that is none of them, or split
        return True
    if not (words or patterns) or commands is None:
        return False
    blanked = list(code)
    for start, end in reads:
        blanked[start:end] = " " * (end - start)
    return not _only_child_processes(commands) or _may_run_in_the_shell("".join(blanked), quotes)


def _role_variable_rule(call: Call, _store: Path, role: str, _now: datetime) -> Refused | None:
    if _role_changes(_bash(call).code):
        return Refused(f"{PREFIX} a '{role}' session cannot change {ROLE_VAR}", "role-change")
    return None


def _names_a_file(word: _ShellWord) -> bool:
    """Whether a word's value is a literal that holds the package's name only as local files
    (CLAUDE_CODE_FILE): once they are blanked none is left. Read as the scanner gives it, quotes
    and backslashes dropped, so none hides what the program is given."""
    value = word.value
    if value is None:
        return False
    rest = CLAUDE_CODE_FILE.sub(" ", value)
    return rest != value and CLAUDE_PACKAGE not in rest


def _file_name_words(command: str) -> list[tuple[int, int]]:
    """The spans of the words that name a local file called like the package, among the arguments
    of the printing commands (`_printing_commands`) of `command`: a name that only reaches the
    terminal is text. An allowlist, not a list of dangerous characters: an interpreter's `-c`
    string, a sed `e` or `w` flag and parallel's replacement string rebuild a name from a file name
    without any special character, and a pipe, a file or a substitution carries it to them. So
    there are none: no `$`, backtick or `<`, no unquoted parenthesis, and every other command of
    the text is a child process, `cd`, `pwd`, `test` or `[` (FILE_SEARCH_BUILTINS), judged on its
    own words. Only the printing command itself writes no file but `/dev/null` (a descriptor is
    none): another command of the text may redirect, and its words stay as written."""
    if WORD_FEEDERS.intersection(command):
        return []
    quotes = _scanned_quote_mask(command)
    if quotes is None or any(
        char in "()" and quotes[at] == PLAIN for at, char in enumerate(command)
    ):
        return []
    commands = _scanned_commands(command)
    if commands is None or not _only_child_processes(commands, FILE_SEARCH_BUILTINS):
        return []
    return [
        (word.start, word.end)
        for each in _printing_commands(commands)
        for word in each.words[1:]
        if _names_a_file(word)
    ]


def _joins_the_package(command: str, code: str, package: str) -> bool:
    """Whether a word the shell gives to a command holds the package's name once its quotes and
    backslashes are dropped (`npx @anthropic-ai/claude"-code"`): the shell joins the pieces. Each
    word is read in `code` (the same text with its data and file names blanked), so a message or a
    note's body is no word. Where the scanner cannot follow the text, the whole code text is read
    that way."""
    commands = _scanned_commands(command)
    if commands is None:
        return package in _unquoted(code)
    return any(
        package in _unquoted(code[word.start : word.end])
        for each in commands
        for word in each.words
    )


def _package_rule(call: Call, _store: Path, role: str, _now: datetime) -> Refused | None:
    """The name of claude's or codex's package in the code text, as written or joined by the shell
    from quotes and backslashes (`_joins_the_package`). For claude's, a file name set aside
    (`_file_name_words`) must not hide a package written that way beside it."""
    command = _bash(call).command
    code = _without_data(command)
    for package, read in (
        (CLAUDE_PACKAGE, _blank(code, _file_name_words(command))),
        (CODEX_PACKAGE, code),
    ):
        if package in read or _joins_the_package(command, read, package):
            return Refused(f"{PREFIX} a '{role}' session cannot run {package}", "installer")
    return None


def _is_plugin_check(words: Sequence[_ShellWord]) -> bool:
    """Whether the words of a simple command are a plugin check: a plain `time` or none, then
    `claude`, `plugin` and `validate` or `test`, each written plainly (the raw word is the value:
    no quote or backslash), then literal words (no expansion), none an option but `--strict`, and
    at least one that is not an option. Any other wrapper, option or assignment before it, and any
    other word, is none."""
    at = 1 if words and words[0].raw == words[0].value == "time" else 0
    head = words[at : at + len(PLUGIN_CHECK_HEAD) + 1]
    if len(head) < len(PLUGIN_CHECK_HEAD) + 1 or any(word.raw != word.value for word in head):
        return False
    *names, command = (word.value for word in head)
    if tuple(names) != PLUGIN_CHECK_HEAD or command not in PLUGIN_CHECK_COMMANDS:
        return False
    operands = [word.value for word in words[at + len(head) :]]
    literal = [value for value in operands if value is not None]
    return (
        len(literal) == len(operands)
        and all(not value.startswith("-") or value == PLUGIN_CHECK_OPTION for value in literal)
        and any(value != PLUGIN_CHECK_OPTION for value in literal)
    )


def _closes_into_a_stream(command: str) -> bool:
    """Whether a `)`, in a quote or not, is followed by anything but the end of the text, `;`, a
    newline, `&&` or another `)`: `(...) | sh`, `(...) > f` and `f() {` take what a group prints or
    runs somewhere the scanner does not follow. Quotes are not read: a quote mark in a comment or a
    heredoc body would turn a real `)` into a quoted one."""
    for at, char in enumerate(command):
        if char == ")":
            after = command[at + 1 :].lstrip(" \t")
            if after and after[0] not in ";\n)" and not after.startswith("&&"):
                return True
    return False


def _plugin_check_spans(command: str) -> list[tuple[int, int]]:
    """The spans of the words of each plugin check (`_is_plugin_check`) in `command` that is a
    simple command of its own, with no heredoc and no file written, and whose output goes to the
    terminal only: every command after it in its pipeline prints (`_prints_to_the_terminal`).
    No span where the scanner cannot follow the text, where every other command is not a child
    process, `cd`, `pwd`, `test`, `[` or `echo` (PLUGIN_CHECK_BUILTINS: a function, an alias, an
    assignment or `export PATH=` may make `claude` anything), where any command has a heredoc, or
    where a group is piped or redirected (`_closes_into_a_stream`). A `$(...)` is no simple command
    of the scanner's list, so a check in one is never set aside."""
    commands = _scanned_commands(command)
    if (
        commands is None
        or any(each.heredocs for each in commands)
        or not _only_child_processes(commands, PLUGIN_CHECK_BUILTINS, past_time=True)
        or _closes_into_a_stream(command)
    ):
        return []
    return [
        (word.start, word.end)
        for run in _pipelines(commands)
        for at, each in enumerate(run)
        if not each.writes
        and _is_plugin_check(each.words)
        and all(_prints_to_the_terminal(later) for later in run[at + 1 :])
        for word in each.words
    ]


def _without_plugin_checks(command: str, code: str) -> str:
    """`code` (the same text, with its data blanked) with the plugin checks of `command` blanked."""
    if len(code) != len(command):
        return code
    return _blank(code, _plugin_check_spans(command))


def _lists_files(words: Sequence[_ShellWord]) -> bool:
    """Whether a command, written plainly, only prints names of files: `git ls-files` with options
    of LISTING_OPTIONS, or a `find` of literal folders whose every other word is a test of
    FIND_TESTS with its value or one of FIND_WORDS. Any other option may write or run something."""
    values = [word.value for word in words]
    given = [value for value in values if value is not None]
    if len(given) != len(values) or any(_holds_expansion(word.raw) for word in words):
        return False
    if [word.raw for word in words[:2]] == ["git", "ls-files"]:
        return all(not word.startswith("-") or word in LISTING_OPTIONS for word in given[2:])
    if not words or words[0].raw != "find":
        return False
    rest = iter(itertools.dropwhile(lambda word: word[:1] not in ("-", "("), given[1:]))
    return all(
        word in FIND_WORDS or (word in FIND_TESTS and next(rest, None) is not None) for word in rest
    )


def _without_listed_patterns(command: str) -> str:
    """`command` with the quoted patterns of its `grep` and `rg` commands blanked when nothing on the
    line could run them: where code_text blanks them with a plain `ls` in the place of each
    command that lists files (`_lists_files`). The command as it is otherwise."""
    if "find" not in command and "ls-files" not in command:
        return command
    commands = _scanned_commands(command) or []
    listings = [each.words for each in commands if _lists_files(each.words)]
    if not listings:
        return command
    plain = _blank(command, [(word.start, word.end) for words in listings for word in words])
    for words in listings:
        plain = f"{plain[: words[0].start]}ls{plain[words[0].start + 2 :]}"
    code: str = _shell_words().code_text(plain)
    searched = _without_patterns(command)
    patterns = [
        (word.start, word.end)
        for each in commands
        if each.words and each.words[0].value in ("grep", "rg")
        for word in each.words[1:]
        if word.raw.startswith(("'", '"'))
        and not code[word.start : word.end].strip()
        and not searched[word.start : word.end].strip()
    ]
    return _blank(command, patterns)


def _start_rule(call: Call, _store: Path, role: str, _now: datetime) -> Refused | None:
    """A start of one of STARTED_PROGRAMS in the code text: data on an inert line (a note's
    heredoc, a commit message) starts nothing, and neither does a search pattern beside a listing
    of files (`_without_listed_patterns`), a plain version query or, for claude alone, a plugin
    check (`claude plugin validate|test`, blanked before the text is read)."""
    bash = _bash(call)
    if _is_version_query(bash.command):
        return None
    code = bash.code if bash.code != bash.command else _without_listed_patterns(bash.command)
    for program in STARTED_PROGRAMS:
        said = code
        if program == "claude":
            said = _without_plugin_checks(bash.command, said)
        found = (
            _starts(_braces_joined(_judged_cut(said, bash.command)), program, said)
            if call.cut
            else _starts(said, program)
        )
        if found:
            return Refused(
                f"{PREFIX} a '{role}' session cannot start {program} sessions; the GM starts them",
                f"{program}-start",
            )
    return None


def _remote_host_rule(call: Call, _store: Path, role: str, _now: datetime) -> Refused | None:
    """A remote CLI whose host is not written out in the command. No approval lifts it: a target
    pattern cannot see a host the command does not name."""
    command = _bash(call).command
    problem = (
        _host_problem(_shell_cut(command), said=command) if call.cut else _host_problem(command)
    )
    if problem is None:
        return None
    return Refused(
        f"{PREFIX} a '{role}' session cannot run {problem.cli} with a host that is not written"
        f" out in the command ({problem.why}); write the host literally",
        "remote-host",
        hook_support.UNREAD,
    )


def _names_coven(word: str) -> bool:
    """Whether `word` names the coven CLI: by name, by path, as `-mcoven`, as its package
    directory or `__main__`, or as a uvx or pipx spec. In a short option cluster, what follows
    its `m` is a module name (`-Imcoven`)."""
    path = word
    if word.startswith("-") and not word.startswith("--") and MODULE_LETTER in word:
        path = word[word.index(MODULE_LETTER) + 1 :]
    for suffix in MAIN_SUFFIXES:
        path = path.removesuffix(suffix)
    return bool(COVEN_PROGRAM.fullmatch(_basename(path)))


def _arguments(words: Sequence[str], start: int) -> list[str]:
    """The words after index `start` that are not an option, a redirect or the target of a bare
    redirect operator: the subcommand a program at `start` is given, and what follows it."""
    found: list[str] = []
    target = False
    for word in words[start + 1 :]:
        if target:
            target = False
        elif REDIRECT.match(word):
            target = bool(REDIRECT_OPERATOR.fullmatch(word))
        elif not word.startswith("-"):
            found.append(word)
    return found


def _subcommand(words: Sequence[str], start: int) -> str | None:
    """The subcommand a program at `start` is given, with its own subcommand when it has them
    (`memory sync`)."""
    found = _arguments(words, start)
    if not found:
        return None
    return " ".join(found[:2]) if found[0] in NESTED_COMMANDS else found[0]


def _runnable(words: Sequence[str]) -> list[int]:
    """The indices of the words in one simple command that may run as a program: its command
    candidates, every word after a launcher candidate (`uv run`, `python -m`), and every word
    after parallel's `:::`, which it may run as commands."""
    candidates = _command_candidates(words)
    indices = list(candidates)
    # Any candidate, not only the last: in `sh -c uv run ...` uv sits in -c's value position.
    launcher = next((i for i in candidates if _launches(_basename(words[i]))), None)
    if launcher is not None:
        indices += range(launcher + 1, len(words))
    if PARALLEL in (_basename(words[index]) for index in _command_head(words).indices):
        start = next((i for i, word in enumerate(words) if word in INPUT_SOURCES), len(words))
        indices += range(start + 1, len(words))
    return indices


def _writer_at(
    words: Sequence[str], index: int, *, fed: bool, cut: bool, glued: bool
) -> str | None:
    """The refused subcommand a program at `index` runs, UNTOLD_SUBCOMMAND when coven runs
    one the text does not show, or None. A word holding `$` counts as coven when a refused
    subcommand follows it (`$g setup`); coven's own subcommand is untold when it holds `$`,
    when a backtick cuts the command before it or before its second word (but not one `glued`
    to the first word), or when xargs or parallel (`fed`) supplies the arguments. A coven name
    with an expansion glued after it (`coven${IFS}setup`) has an untold subcommand too."""
    word = words[index]
    name, dollar, _ = word.partition("$")
    if dollar and _names_coven(name):
        return UNTOLD_SUBCOMMAND
    named = _names_coven(word)
    if not named and not dollar:
        return None  # before the words after it are read: a long line may have many candidates
    sub = _subcommand(words, index)
    if not named:
        return sub if sub in REFUSED_SUBCOMMANDS else None
    if sub in REFUSED_SUBCOMMANDS:
        return sub
    untold_by_cut = cut and (sub is None or (sub in NESTED_COMMANDS and not glued))
    if fed or untold_by_cut or (sub is not None and "$" in sub):
        return UNTOLD_SUBCOMMAND
    return None


def _segment_writer(segment: str, *, continued: bool, cut: bool) -> str | None:
    """The refused subcommand one simple command runs, or None. One that goes on after a
    substitution (`continued`) runs whatever that printed, so a refused subcommand as its first
    words counts."""
    words = _split_env_strings(_unquoted(segment).split())
    first = _subcommand(words, -1)
    if continued and first in REFUSED_SUBCOMMANDS:
        return first
    head = _command_head(words).indices
    runner = next((i for i in head if _basename(words[i]) in INPUT_RUNNERS), len(words))
    # A backtick right after `memory` or `codex` (escaped or not) most often closes markdown
    # text; one that gives the second word follows a space or a quote.
    glued = segment.rstrip("\\").endswith(tuple(NESTED_COMMANDS))
    for index in _runnable(words):
        found = _writer_at(words, index, fed=runner < index, cut=cut, glued=glued)
        if found:
            return found
    return None


def _writer_segments(text: str) -> Iterator[tuple[str, bool, bool]]:
    """Each simple command in `text`, whether it goes on after a substitution or brace word, and
    whether a backtick cuts it. xargs' `{}` is read as a word; `${NAME}`, an ANSI-C string
    (`$'\\x73etup'`) and a brace expansion (`{setup,}`) as words holding `$`, whose value the
    guard does not work out."""
    plain = BRACED_PARAMETER.sub(BRACED_STAND_IN, text.replace(PLACEHOLDER, PLACEHOLDER_WORD))
    plain = plain.replace(ANSI_C_QUOTE, BRACED_STAND_IN + "'")
    plain = BRACE_EXPANSION.sub(BRACED_STAND_IN + "{", plain)
    parts = COMMAND_PARTS.split(plain)
    for index in range(0, len(parts), 2):
        before = parts[index - 1] if index else ""
        after = parts[index + 1] if index + 1 < len(parts) else ""
        yield parts[index], before in CONTINUED, after == BACKTICK


def _named_writer(text: str) -> str | None:
    """A refused subcommand named as a word in `text` that also names coven, or None."""
    tokens = [word for word in SHELL_SPLIT.split(_unquoted(text)) if word]
    pairs = (f"{first} {second}" for first, second in zip(tokens, tokens[1:], strict=False))
    named = sorted({*tokens, *pairs} & REFUSED_SUBCOMMANDS)
    if named and any(_names_coven(word) for word in tokens):
        return named[0]
    return None


def _candidate_expands(text: str) -> bool:
    """Whether a command candidate of a simple command in `text` holds `$` (`$g $s`)."""
    for segment in COMMAND_SPLIT.split(text):
        words = _unquoted(segment).split()
        if any("$" in words[index] for index in _command_candidates(words)):
            return True
    return False


def _line_writer(text: str, said: str) -> str | None:
    """A refused subcommand named in `said`, the text with its words as written, with coven, where
    the line may assemble the call from what it names: a command candidate holds `$`
    (`g=coven s=setup; $g $s`), or a shell runs what stdin holds (`echo 'coven setup' | sh`)."""
    named = _named_writer(said)
    if named is None:
        return None
    if _candidate_expands(text):
        return named
    if any(_runs_stdin(segment, fed) for segment, fed in _fed_segments(text)):
        return named
    return None


def _view_writer(text: str, said: str) -> str | None:
    found = (
        _segment_writer(segment, continued=continued, cut=cut)
        for reading in _number_readings(text)
        for segment, continued, cut in _writer_segments(reading)
    )
    return next(filter(None, found), None) or _line_writer(text, said)


def _coven_writer(code: str, said: str | None = None) -> str | None:
    """The refused coven subcommand `code` runs (UNTOLD_SUBCOMMAND when it runs coven with one
    it does not show), or None, in any view of it (`_command_views`). `said` is the code as written
    when `code` is its `_shell_cut`."""
    found = (_view_writer(view, said or view) for view in _command_views(code))
    return next(filter(None, found), None)


def _written_by(sub: str) -> str:
    """What a refused subcommand changes, as the refusal names it."""
    if sub in CODEX_HOME_SUBCOMMANDS:
        return "the Codex home"
    if sub == UNTOLD_SUBCOMMAND:
        return "the memory store, coven's config or the Codex home"
    return "the memory store or coven's config"


def _coven_writer_rule(call: Call, _store: Path, role: str, _now: datetime) -> Refused | None:
    """coven approve, setup and memory adopt|init|save|sync, which change the memory store or
    coven's config, and coven codex setup, which changes the Codex home, in a code position."""
    bash = _bash(call)
    sub = (
        _coven_writer(_braces_joined(_judged_cut(bash.code, bash.command)), bash.code)
        if call.cut
        else _coven_writer(bash.code)
    )
    if sub is None:
        return None
    return Refused(
        f"{PREFIX} a '{role}' session cannot run coven {sub}: it changes {_written_by(sub)}",
        "coven-write",
    )


def _refusing_zone(
    judged: Iterable[tuple[_Zone, Call]], touches: Callable[[Call, _Zone], bool]
) -> tuple[_Zone, Call, bool] | None:
    """The zone that refuses a call, the call as that zone judges it, and whether only the walk of
    a path made it refuse. A zone that refuses without the walk comes before any that needs it:
    the walk only adds refusals, and a call refused without it keeps its message."""
    walked = None
    for zone, call in judged:
        if touches(call, zone):
            if touches(call, zone._replace(walks=False)):
                return zone, call, False
            walked = walked or (zone, call, True)
    return walked


def _zone_rule(call: Call, store: Path, role: str, _now: datetime) -> Refused | None:
    """A Bash command that runs in, or whose text reaches, a place a restricted session may not
    write."""
    zones = (_with_own(each, call) for each in _zones(store))
    found = _refusing_zone(((zone, _job_written_out(call, zone)) for zone in zones), _bash_touches)
    if found is None:
        return None
    zone, written, by_walk = found
    # Only a zone with `shell_reads` follows a literal `cd`: for the others one never helps. Asked
    # with the walk only when it takes the walk to refuse, so another refusal keeps its message.
    asked = zone._replace(walks=by_walk)
    unfollowed = zone.shell_reads and not _bash_touches(written, asked, follow_cds=True)
    unknown = not _bash_touches(written, asked._replace(unknown_folders=False))
    return _zone_refusal(
        zone, role, unfollowed_cd=unfollowed, unknown_folder=unknown, by_walk=by_walk
    )


def _unread_word_rule(call: Call, _store: Path, role: str, _now: datetime) -> Refused | None:
    """A Bash command that writes a file by a word bash and zsh read differently: the guard cannot
    tell which file that is."""
    command = _bash(call).command
    if not MAY_READ_APART.search(command):
        return None
    zone = _with_own(_claude_folder_zone(), call)
    found = _unread_word(command, zone, call.cwd)
    if found is None:
        return None
    message = (
        f"{PREFIX} a '{role}' session cannot write to {found.word}: bash and zsh read that word"
        " differently, so the guard cannot tell which file it names. Write the path out, with no"
        " pattern in parentheses, number range or ~name"
    )
    if not found.followed:
        message += "; or write the script with the Write tool and run it in its own Bash call"
    return Refused(message, "unread-word", hook_support.UNREAD)


def _given_word(text: str, at: int) -> tuple[str | None, int]:
    """The word at `at` as its command gets it but for the expansions in it, and where it ends; None
    where no word stands, or only a quote that ends a string opened before."""
    parts: list[str] = []
    while part := GIVEN_PART.match(text, at):
        kind, at = part.lastgroup or "", part.end()
        if kind == "ansi":
            parts.append(_shell_words().ansi_c_text(part[kind]))
        elif kind == "double":
            parts.append(_unescaped(part[kind], IN_DOUBLE_QUOTES))
        elif kind != "closes":
            parts.append(part[kind])
    return ("".join(parts) if parts else None), at


def _given_words(text: str, at: int) -> Iterator[tuple[str, int]]:
    """The words from `at` to the end of the command, each as `_given_word` reads it and with where it
    ends. A redirect is one word with its file."""
    while True:
        blanks = WORD_BLANKS.match(text, at)
        start = blanks.end() if blanks else at
        operator = READ_PAST_OPERATOR.match(text, start)
        word, end = _given_word(text, operator.end() if operator else start)
        if operator:
            yield operator[0].strip() + (word or ""), end
        elif word is not None:
            yield word, end
        elif end == start:
            return
        at = end


def _given_commands(text: str) -> Iterator[list[str]]:
    """The words of each command of a text that a shell runs, its redirects left out: read with the
    quotes, and again cut at every separator, which also finds what stands in a `$(...)`."""
    at = 0
    while at < len(text):
        words: list[str] = []
        for word, end in _given_words(text, at):
            words.append(word)
            at = end
        yield [word for word in words if not REDIRECT.match(word)]
        between = BETWEEN_COMMANDS.match(text, at)
        at = between.end() if between else at + 1
    for segment in COMMAND_SPLIT.split(text):
        yield _without_redirects(_unquoted(segment).split())


def _seen_program(word: str) -> str | None:
    """`coven` or `claude` when `word` names it as a program: by name, by path, as a module or as a
    runner's spec. In a word with an expansion any name in it counts (`$(command -v coven)`)."""
    names = [name for name in SHELL_SPLIT.split(word.replace(":-", " ")) if name]  # `${X:-coven}`
    for name in names if _holds_expansion(word) else names[:1]:
        if _names_coven(name):
            return "coven"
        if _basename(name).partition("@")[0] == "claude":
            return "claude"
    return None


def _named_in(text: str) -> str | None:
    """The first of coven and claude that `text` names in any word, quotes dropped."""
    names = (_seen_program(word) for word in SHELL_SPLIT.split(_unquoted(text)))
    return next(filter(None, names), None)


def _after_python(words: Sequence[str]) -> Sequence[str]:
    """What python runs, given the words after its name: its module or its script, with the words after
    it. Nothing for a `-c`."""
    at = 0
    while at < len(words) and words[at].startswith("-"):
        if module := PYTHON_MODULE.fullmatch(words[at]):
            glued = module["module"]
            return [glued, *words[at + 1 :]] if glued else words[at + 1 :]
        if _holds_c(words[at]):
            return ()
        at += 2 if PYTHON_VALUED.fullmatch(words[at]) else 1
    return words[at:]


def _unread_program(word: str) -> bool:
    """Whether only the shell knows what stands at `word`, where a program may: variables for env, or
    the program."""
    return (
        _holds_expansion(word)
        and "=" not in word
        and not word.startswith("-")
        and _seen_program(word) is None
    )


def _past_unread(words: Sequence[str]) -> tuple[Sequence[str], bool]:
    """The words after the assignments and the unread words in front, and whether one was unread."""
    unread = False
    for at, word in enumerate(words):
        if _unread_program(word):
            unread = True
        elif "=" not in word or (unread and word.startswith("-")):  # as env reads them
            return words[at:], unread
    return (), unread


def _given_to_unread(words: Sequence[str]) -> Sequence[str]:
    """What an unread program runs, given the words after it: python's module or a shell's string behind
    its options, each of which may have a value. Nothing when neither is there."""
    for at, word in enumerate(words):
        if word.startswith("-"):
            if module := PYTHON_MODULE.fullmatch(word):
                glued = module["module"]
                return [glued, *words[at + 1 :]] if glued else words[at + 1 :]
            if _holds_c(word):
                return ["sh", *words[at:]]
        elif at == 0 or not words[at - 1].startswith("-"):
            break
    return ()


def _is_plain_argument(word: str) -> bool:
    """Whether a word after an unread one is taken for its argument: an option, or a path from the
    working folder that is neither in a `bin` folder nor a `__main__`."""
    folder, slash, name = word.rpartition("/")
    from_here = bool(slash) and not word.startswith(("/", "~", "$", "./", "../"))
    return word.startswith("-") or (
        from_here and _basename(folder) != "bin" and not name.startswith("__main__")
    )


def _program_started(words: Sequence[str], depth: int = 0) -> str | None:
    """`coven` or `claude` when a command with `words` may start it: as its program behind any wrapper,
    through a runner, or in a text that it hands to a shell. A word that is only an argument of
    another program starts nothing. Behind a word that only the shell can read, both are asked: it may
    hold variables for env, or be the program."""
    script = False  # whether the words are python's: an unread one is its script or its options
    for _ in range(MOST_CUTS):
        words, unread = _past_unread(words)
        found = _handed_start(words, depth)
        if unread and (script or _is_plain_argument(next(iter(words), ""))):
            words = _given_to_unread(words)
            found = found or _handed_start(words, depth)
        head = _command_head(words)
        python = next((i for i in head.indices if PYTHON.fullmatch(_basename(words[i]))), None)
        under = _WRAPPER_COMMANDS.unwrapped(words)
        # what is known to be an option's value is no program
        first = len(words) - len(under.command) if under.followed else 0
        programs = [
            index
            for index in _command_candidates(words)
            if index >= first
            and (python is None or index < python)
            and not words[index].startswith("-")
            and words[index - 1 : index] not in PROJECT_OPTIONS
            and not ASSIGNMENT.match(words[index])
        ]
        # a text handed to a shell names more than what it starts: `_handed_start` has read it
        texts = set(_handed_words(words, head))
        started = (_seen_program(words[index]) for index in programs if index not in texts)
        found = next(filter(None, started), None) or found
        behind = next((index for index in programs if _unread_program(words[index])), None)
        if found or (python is None and behind is None):
            return found
        script = python is not None
        words = words[behind:] if python is None else _after_python(words[python + 1 :])
    return _named_in(" ".join(words))


def _handed_start(words: Sequence[str], depth: int) -> str | None:
    """What a text that a command with `words` hands to a shell may start."""
    texts = (words[index] for index in _handed_words(words, _command_head(words)))
    return next(filter(None, (_text_starts(text, depth) for text in texts)), None)


def _text_starts(text: str, depth: int) -> str | None:
    """`_program_started` for each command of a text handed to a shell `depth` texts deep."""
    named = _named_in(text)
    if named is None or depth >= MOST_CUTS:
        return named
    found = (_program_started(words, depth + 1) for words in _given_commands(text))
    return next(filter(None, found), None)


def _takes_the_environment(option: str) -> bool:
    """Whether an option of env takes the environment away: `i` in a cluster, not as a value (`-ui`),
    or `--ignore-environment` or its start, which the versions of env accept from different lengths."""
    if option.startswith("--"):
        return IGNORE_ENVIRONMENT.startswith(option)
    return "i" in itertools.takewhile(lambda letter: f"-{letter}" not in ENV_VALUED, option[1:])


def _takes_next_word(option: str) -> bool:
    """Whether an option of env has its value in the next word (`-u X`, `--uns X`, `-iu X`)."""
    if option.startswith("--"):
        return any(name.startswith(option) for name in ENV_VALUED)
    valued = next((at for at, letter in enumerate(option) if f"-{letter}" in ENV_VALUED), None)
    return valued == len(option) - 1


class _EnvWords:
    """The words after an `env` that ends at `at`, in order, without the redirects; those of a `-S`
    string are put in front of the rest. `read_to` is how far the text was read."""

    def __init__(self, text: str, at: int) -> None:
        self._rest = _given_words(text, at)
        self._first: list[str] = []  # last one first
        self.redirects: list[str] = []
        self.read_to = at

    def next(self) -> str | None:
        if self._first:
            return self._first.pop()
        for word, end in self._rest:
            self.read_to = end
            if not REDIRECT.match(word):
                return word
            self.redirects.append(word)
        return None

    def put(self, *words: str) -> None:
        self._first.extend(reversed(words))

    def left_bare(self) -> list[str] | None:
        """What env is given to run, its assignments included; None when it keeps the environment. The
        options are read here, not by `option_words`: that one gives up at an option its table does not
        know, and what follows it may still take the environment away."""
        bare = False
        while (word := self.next()) is not None:
            if self._splits(word):
                continue
            if word == "--":
                word = self.next() or ""
                bare = bare or word == "-"
                self.put(*([] if word == "-" else [word]))
                break
            if word == "-":
                bare = True
                break
            if not word.startswith("-"):
                self.put(word)
                break
            bare = bare or _takes_the_environment(word)
            if _takes_next_word(word):
                self.next()
        return list(iter(self.next, None)) if bare else None

    def _splits(self, word: str) -> bool:
        """Put the words of the split string `word` starts, if it starts one."""
        split = _SPLIT_ENV_STRING([word, ""], 0)
        if split and split[1] > 1:
            split = _SPLIT_ENV_STRING([word, self.next() or ""], 0)
        self.put(*(split[0] if split else ()))
        return split is not None


def _quoting_views(text: str) -> Iterator[str]:
    """`text` as written and as a shell in a shell gets it, one level of its quoting after another, each
    with its continued lines and with them joined."""
    for _ in range(MOST_CUTS):
        yield from dict.fromkeys((text, text.replace(LINE_CONTINUATION, "")))
        inner = QUOTED_ONCE_MORE.sub(
            lambda found: found["escaped"] or (" " if found["blank"] else "'"), text
        )
        if inner == text:
            return
        text = inner


def _lost_start(code: str) -> str | None:
    """`coven` or `claude` when an `env` in `code` takes the environment away and may start it. Each `env`
    is read from where it stands, whatever is around it: what stands in front of it, and which word is
    the program of its command, is not asked."""
    unread = "coven" if ANSI_C_QUOTE in code else None  # its escapes may build either name
    mentioned = next((name for name in LOST_PROGRAMS if name in _unquoted(code)), unread)
    if mentioned is None:
        return None
    for text in _quoting_views(code):
        ends = [(end.start(), bool(end["pipe"])) for end in COMMAND_ENDS.finditer(text)]
        read = 0
        for env in ENV_WORD.finditer(text):
            if read > MOST_READ_AGAIN:
                return mentioned
            words = _EnvWords(text, env.end())
            given = words.left_bare()
            read += words.read_to - env.end()
            if given is None:
                continue
            found = _program_started(given)
            before = bisect.bisect_left(ends, (env.start(), False))
            piped = before > 0 and ends[before - 1][1]
            if found is None and _words_run_stdin([*given, *words.redirects], piped):
                found = _named_in(text)  # it runs its input: a pipe's, a heredoc's
            if found:
                return found
    return None


def _without_messages(bash: Bash) -> str:
    """The code text without its comments and, where the scanner follows the command, without its
    commit messages and search patterns (`_without_data`): also beside a command that is not inert or
    behind an assignment, for which the code text keeps them. A heredoc that is no message stays: a
    later command may run the file it is written to."""
    command, code = bash
    assigned: list[tuple[int, int]] = []
    written: list[tuple[int, int]] = []
    for each in _scanned_commands(command) or ():
        front = list(itertools.takewhile(lambda word: ASSIGNMENT.match(word.raw), each.words))
        assigned += [(word.start, word.end) for word in front]
        if any(word.value in _shell_words().DATA_SINKS for word in each.words[len(front) :][:1]):
            written += [heredoc.body for heredoc in each.heredocs]
    plain = _blank(command, [*assigned, *written])
    kept = (
        char if was == now else " "
        for char, was, now in zip(code, plain, _without_data(plain), strict=True)
    )
    return _blank("".join(kept), _shell_words().comment_spans(code) or ())


def _role_lost_rule(call: Call, _store: Path, role: str, _now: datetime) -> Refused | None:
    """A start of coven or claude by an `env` that takes the environment away: this guard is off where
    the role is not seen. It looks at the words of the code text alone, so that it holds where the
    rules that look for the program of a command miss it."""
    program = _lost_start(_without_messages(_bash(call)))
    if program is None:
        return None
    return Refused(
        f"{PREFIX} a '{role}' session cannot start {program} without its environment: its role is"
        " not seen there",
        "role-lost",
    )


# A restricted session's Bash checks, in order: the first refusal wins, but for one about the form
# (`_shown`). New checks are new rules.
# The coven writer rule stands before the start rule, which reads the `codex` of `coven codex setup`
# as a start in several forms (`env -i coven codex setup`): the writer rule says what it does.
BASH_RULES: tuple[Rule, ...] = (
    _role_variable_rule,
    _package_rule,
    _coven_writer_rule,
    _start_rule,
    _remote_host_rule,
    _zone_rule,
    _unread_word_rule,
)


# The rules that look for the program of a command. Once every rule has passed a call, they judge it
# again with its words cut as the shell cuts them (`Call.cut`): that only adds refusals, and a call
# refused without it keeps its message.
CUT_RULES: tuple[Rule, ...] = (_coven_writer_rule, _start_rule, _remote_host_rule, _zone_rule)


def _shown(refusals: Iterable[Refused | None]) -> Refused | None:
    """The refusal a call gets: the first, and no other is asked for when that is about the action. One
    about the form stands only when no other rule refuses the call, for its way would lead to that
    refusal: then the first about the action is shown, or else the same one with no way to take."""
    found = filter(None, refusals)
    first = next(found, None)
    if first is None or first.cause not in hook_support.FORM_KINDS:
        return first
    shown = first
    for other in found:
        if other.cause not in hook_support.FORM_KINDS:
            return other
        if other.system != first.system:
            shown = first._replace(cause=None)
    return shown


def _bash_refusals(
    call: Call, command: str, store: Path, role: str, now: datetime
) -> Iterator[Refused | None]:
    """What each rule says of a Bash command, in order, each asked only when its answer is wanted. The
    second lock on the role comes last, so that no other refusal changes its message."""
    for rule in BASH_RULES:
        yield rule(call, store, role, now)
    if _shell_cut(command) != command:
        cut = replace(call, cut=True)
        for rule in CUT_RULES:
            yield rule(cut, store, role, now)
    yield _role_lost_rule(call, store, role, now)


def _bash_refusal(call: Call, store: Path, role: str, now: datetime) -> Refused | None:
    """Why a restricted session may not run this Bash command (see `_shown`)."""
    if call.bash is None:
        return None
    return _shown(_bash_refusals(call, call.bash.command, store, role, now))


def _tool_refusal(call: Call, store: Path, role: str, _now: datetime) -> Refused | None:
    """Why a restricted session may not make this non-Bash call: it writes or reaches the memory
    store, coven's config, or Claude Code's settings and plugins."""
    if call.bash is not None:
        return None
    found = _refusing_zone(((_with_own(each, call), call) for each in _zones(store)), _tool_writes)
    if found is None:
        return None
    zone, _, by_walk = found
    return _zone_refusal(zone, role, by_walk=by_walk)


# The rules only a restricted session meets, tried in order before the target rule; each returns
# the refusal or None. No approval lifts one.
RESTRICTED_RULES: tuple[Rule, ...] = (_bash_refusal, _tool_refusal)


# --- the decision ---


def _restricted_refusal(call: Call, store: Path, role: str, now: datetime) -> Refused | None:
    for rule in RESTRICTED_RULES:
        refusal = rule(call, store, role, now)
        if refusal:
            return refusal
    return None


def _store_problem(store: Path, exc: StoreError) -> str:
    return f"cannot read the committed memory store at {store} ({exc})"


def _unreadable_store(store: Path, exc: StoreError) -> Refused:
    return Refused(
        f"{PREFIX} {_store_problem(store, exc)}; Bash and MCP tools are blocked until git can"
        " read it: run coven doctor",
        "unreadable-store",
    )


def _no_valid_guard(store: Path, exc: GuardError) -> Refused:
    return Refused(
        f"{PREFIX} {exc}; no earlier committed version is valid, so only reads work until the"
        f" user fixes or reverts it in their own terminal (git -C {store} revert HEAD)",
        "invalid-guard",
    )


def _fallback_note(enforced: Enforced) -> str:
    if enforced.invalid_head is None:
        return ""
    return (
        f"; the committed {GUARD_FILE} is invalid, so its last valid version is enforced"
        f" ({enforced.invalid_head})"
    )


def _triggers(call: Call, target: Target) -> Iterator[tuple[Literal["command", "tool"], str]]:
    """How this call reaches `target`: the first pattern its code text matches, and its tool name."""
    if call.bash is not None:
        code = call.bash.code
        pattern = next((p for p in target["match"] if re.search(p, code)), None)
        if pattern is not None:
            yield "command", pattern
    if call.tool in target["tools"]:
        yield "tool", call.tool


def _grants(approval: Approval, hit_system: str, via: str, call: Call, now: datetime) -> bool:
    """Whether a live approval of `hit_system` names the exact command (stripped) or tool."""
    if approval.system != hit_system or not is_live(approval, now):
        return False
    if via == "tool":
        return call.tool in approval.tools
    return call.bash is not None and call.bash.command.strip() in approval.commands


def _hits(
    call: Call, targets: Sequence[Target], store: Path, now: datetime, *, use_approvals: bool = True
) -> list[Hit]:
    """Every target the call reaches. Approvals are read only when it reaches one: StoreError.
    With `use_approvals` False they are treated as absent and never read."""
    reached = [(t, via, trigger) for t in targets for via, trigger in _triggers(call, t)]
    if not reached:
        return []
    found = approvals(store) if use_approvals else []
    return [
        Hit(
            target["system"],
            target["kind"],
            via,
            trigger,
            next((a for a in found if _grants(a, target["system"], via, call, now)), None),
        )
        for target, via, trigger in reached
    ]


def _target_refusal(
    hits: Sequence[Hit], note: str, *, use_approvals: bool = True
) -> Refused | None:
    """Why the call may not reach the targets it hits: no live approval names it for each."""
    needed = dict.fromkeys(
        (h.system, f"'{h.system}' is {h.kind}") for h in hits if h.approval is None
    )
    if not needed:
        return None
    deny_only = "" if use_approvals else f"; {DENY_ONLY_NOTE}"
    return Refused(
        f"{PREFIX} {' and '.join(text for _system, text in needed)}; this exact step needs the"
        f" user's approval (send a PROD-STEP; the GM approves it with coven approve){note}"
        f"{deny_only}",
        ",".join(dict.fromkeys(system for system, _text in needed)),
    )


@dataclass(frozen=True)
class _Reading:
    """What the store says about one call."""

    hits: list[Hit]
    note: str = ""
    everyone: Refused | None = None  # the refusal every session meets
    restricted_only: Refused | None = None  # the refusal only a restricted session meets
    unreadable: str | None = None  # why git could not read the store


def _no_valid_guard_reading(call: Call, store: Path, exc: GuardError) -> _Reading:
    """While no version of guard.json is valid, reads work; an unrestricted session may also edit,
    so the file can be repaired (a restricted one may not); everything else is refused."""
    if call.tool in READ_TOOLS:
        return _Reading([])
    refusal = _no_valid_guard(store, exc)
    if call.tool in EDIT_TOOLS:
        return _Reading([], restricted_only=refusal)
    return _Reading([], everyone=refusal)


def _read_store(call: Call, store: Path, now: datetime, *, use_approvals: bool = True) -> _Reading:
    out = _reaches_out(call)
    try:
        enforced = load_targets(store)
    except StoreError as exc:
        return _Reading(
            [],
            everyone=_unreadable_store(store, exc) if out else None,
            unreadable=_store_problem(store, exc),
        )
    except GuardError as exc:
        return _no_valid_guard_reading(call, store, exc)
    if enforced.targets is None:
        missing = Refused(
            f"{PREFIX} {GUARD_FILE} is missing from the committed store; the user has to put it back",
            "missing-guard",
        )
        return _Reading([], restricted_only=missing if out else None)
    note = _fallback_note(enforced)
    try:
        hits = _hits(call, enforced.targets, store, now, use_approvals=use_approvals)
    except StoreError as exc:
        # Only a call that reaches a target reads approvals: refuse it, whatever tool it is.
        return _Reading(
            [], note, everyone=_unreadable_store(store, exc), unreadable=_store_problem(store, exc)
        )
    refusal = _target_refusal(hits, note, use_approvals=use_approvals)
    return _Reading(hits, note, everyone=refusal)


def _verdict(everyone: Refused | None, restricted: Refused | None) -> Verdict:
    if everyone:
        return "refused for every session"
    return "refused for a PM" if restricted else "allowed"


def explain(
    payload: Mapping[str, object],
    store: Path,
    role: str | None,
    now: datetime,
    *,
    use_approvals: bool = True,
) -> Explanation:
    """What the guard decides for this tool call and why; PayloadError on a bad payload.

    `role` is COVEN_SESSION_ROLE: None (unset) is an unrestricted session; any value, empty or
    unknown included, restricts it. `restricted` is the refusal a restricted session meets even
    when `role` is None, and `message` is the refusal this session meets."""
    _real.cache_clear()
    _places_hit.cache_clear()
    _unknown_home.cache_clear()
    _only_reads_apart.cache_clear()
    call = _call(payload)
    reading = _read_store(call, store, now, use_approvals=use_approvals)
    rule = _restricted_refusal(call, store, ASSUMED_ROLE if role is None else role, now)
    restricted = rule or reading.restricted_only
    shown = _shown((rule, reading.restricted_only, reading.everyone))
    if restricted and shown is not restricted:
        restricted = restricted._replace(cause=None)  # its way leads to the refusal that is shown
    chosen = shown if role is not None else reading.everyone
    return Explanation(
        call,
        reading.hits,
        restricted.told(ASSUMED_ROLE) if restricted else None,
        reading.note,
        chosen.told(role) if chosen else None,
        _verdict(reading.everyone, restricted),
        reading.unreadable,
        chosen.system if chosen else None,
    )


def explain_without_config(
    payload: Mapping[str, object], exc: ConfigError, role: str | None
) -> Explanation:
    """What the guard decides for a tool call when coven's config cannot be read: a restricted
    session loses Bash and MCP tools, any other goes on as if the guard were off."""
    call = _call(payload)
    refusal = _config_refusal(exc, call)
    chosen = refusal if role is not None else None
    return Explanation(
        call,
        [],
        refusal.told(ASSUMED_ROLE) if refusal else None,
        "",
        chosen.told(role) if chosen else None,
        _verdict(None, refusal),
        str(exc),
        chosen.system if chosen else None,
    )


def decide(
    payload: Mapping[str, object], store: Path | None, role: str | None, now: datetime
) -> str | None:
    """The refusal for this tool call, or None to allow it; PayloadError on a bad payload.
    `store` None means the guard is off."""
    if store is None:
        _call(payload)
        return None
    return explain(payload, store, role, now).message


# --- the hook ---


def _payload(stdin: TextIO) -> dict[str, object]:
    try:
        payload = hook_support.loads(stdin.read())
    except ValueError as exc:
        raise PayloadError(str(exc)) from None
    if not isinstance(payload, dict):
        raise PayloadError("payload is not an object")
    return payload


def role_class(role: str | None) -> str:
    """`unset`, `pm` or `other`: what the log says about the session, never its raw role."""
    return "unset" if role is None else "pm" if role == "pm" else "other"


def _record(found: Explanation, role: str | None) -> None:
    """Log the decision. The log is best effort: a broken one must not change the answer."""
    command = found.call.bash.command if found.call.bash else None
    record = {
        "decision": "allow" if found.message is None else "deny",
        "role": role_class(role),
        "system": found.system,
        "tool": found.call.tool,
        "command": command if command is None else command[:LOGGED_COMMAND_LIMIT],
        "message": found.message,
    }
    try:
        hook_support.sibling("hooklog").log_event(HOOK, record)
    except Exception:
        logging.exception("coven %s: could not write the hook log", HOOK)


def _print_refusal(message: str, role: str | None) -> None:
    """For a refusal that no rule made: the guard could not judge the call at all."""
    print(_with_kind(message, role), file=sys.stderr)


def _refuse_bad_input(exc: PayloadError, role: str | None) -> int:
    _print_refusal(f"{PREFIX} could not parse hook input ({exc}); blocking", role)
    hook_support.log_failure(HOOK, f"could not parse hook input ({exc})")
    return 2


def _guard(store: Path, role: str | None, stdin: TextIO, *, use_approvals: bool) -> int:
    try:
        found = explain(
            _payload(stdin), store, role, datetime.now(UTC), use_approvals=use_approvals
        )
    except PayloadError as exc:
        return _refuse_bad_input(exc, role)
    _record(found, role)
    if found.message:
        print(found.message, file=sys.stderr)
        return 2
    return 0


def _config_refusal(exc: ConfigError, call: Call) -> Refused | None:
    """Why a restricted session may not make this call while the config cannot be read."""
    if not _reaches_out(call):
        return None
    return Refused(
        f"{PREFIX} {CONFIG_ERROR} ({exc}); Bash and MCP tools are blocked in this session: run"
        " coven doctor",
        "unreadable-config",
    )


def _unreadable_config(exc: ConfigError, role: str | None, stdin: TextIO) -> int:
    """A config that cannot be read: a restricted session loses Bash and MCP tools, any other
    session goes on as if the guard were off."""
    hook_support.log_failure(HOOK, f"{CONFIG_ERROR}: {exc}")
    if role is None:
        return 0
    try:
        call = _call(_payload(stdin))
    except PayloadError as bad:
        return _refuse_bad_input(bad, role)
    refusal = _config_refusal(exc, call)
    if refusal is None:
        return 0
    print(refusal.told(role), file=sys.stderr)
    return 2


def _check(argv: Sequence[str]) -> int:
    """`--check <guard.json>`: 0 and `ok: N targets` for a valid file, 1 and the reason if not.
    An option in place of the file (`--check --no-approvals`) is a usage error."""
    if len(argv) != 1 or argv[0].startswith("--"):
        print(f"{PREFIX} {USAGE}", file=sys.stderr)
        return 2
    try:
        print(check_file(Path(argv[0])))
    except GuardError as exc:
        print(f"{PREFIX} {exc}", file=sys.stderr)
        return 1
    return 0


def run(argv: Sequence[str], stdin: TextIO, environ: Mapping[str, str]) -> int:
    if argv[:1] == [CHECK_FLAG]:
        return _check(argv[1:])
    role = environ.get(ROLE_VAR)
    if list(argv) not in ([], [NO_APPROVALS_FLAG]):
        _print_refusal(f"{PREFIX} {USAGE}; blocking", role)
        return 2
    try:
        config = read_config()
    except ConfigError as exc:
        return _unreadable_config(exc, role, stdin)
    if off_reason(config) is not None:
        return 0
    return _guard(config.store, role, stdin, use_approvals=NO_APPROVALS_FLAG not in argv)


def _checked(argv: Sequence[str], stdin: TextIO, environ: Mapping[str, str]) -> int:
    """run() under the deadline, disarmed before anything else; any other error blocks the call."""
    signal.setitimer(signal.ITIMER_REAL, DEADLINE)  # interrupts re.search and git waits alike
    try:
        try:
            return run(argv, stdin, environ)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
    except DeadlineError:
        raise
    # Fail closed on any error (closed stdin, a broken sibling module, a bug): Claude treats every
    # exit code but 2 as non-blocking.
    except Exception as exc:
        _print_refusal(f"{PREFIX} internal error ({exc!r}); blocking", environ.get(ROLE_VAR))
        logging.exception("coven %s: internal error; blocking", HOOK)
        hook_support.log_failure(HOOK, f"internal error ({exc!r})")
        return 2


def _too_slow(environ: Mapping[str, str]) -> int:
    _print_refusal(TOO_SLOW, environ.get(ROLE_VAR))
    hook_support.log_failure(HOOK, "the check took too long")
    return 2


def main(
    argv: Sequence[str] | None = None,
    stdin: TextIO | None = None,
    environ: Mapping[str, str] | None = None,
) -> int:
    environ = os.environ if environ is None else environ
    previous = signal.signal(signal.SIGALRM, _past_deadline)
    try:
        return _checked(sys.argv[1:] if argv is None else argv, stdin or sys.stdin, environ)
    # The one-shot alarm can land anywhere in _checked, its error handler included: still block.
    except DeadlineError:
        return _too_slow(environ)
    finally:
        signal.signal(signal.SIGALRM, previous)  # _checked disarmed the timer already


def cli() -> int:
    """main() for the command line, with a last catch: an uncaught exception would exit 1, which
    lets the call through."""
    try:
        return main()
    except DeadlineError:
        return _too_slow(os.environ)


if __name__ == "__main__":
    sys.exit(cli())
