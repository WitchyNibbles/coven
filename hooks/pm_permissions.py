#!/usr/bin/env python3
"""PermissionRequest hook: answer a project manager's permission prompts, because no one is there.
(With `--pre-tool-use` the same script is the PreToolUse guard; see the end of this text.)

Reads the hook payload on stdin. A project manager (PM) is a background `claude --bg` session
started with COVEN_SESSION_ROLE=pm. Its launch profile makes `git push`, `git merge`, `git fetch`
and `gh` prompt even in bypassPermissions mode, and a PM would wait on the prompt until the user attaches.
This hook answers instead:

- A session whose COVEN_SESSION_ROLE is not exactly `pm` (unset, empty, `gm`...) gets nothing:
  exit 0 with no output, so its normal prompt shows. Only a PM session is ever decided for.
- In a PM session the hook always exits 0 and prints exactly one decision, and logs it with
  `hooklog.log_event` (the module next to this script). It approves a Bash command made only of
  `cd <dir>`, plain `git push` of a feature branch, plain `git fetch`, read-only git, the merge of
  the base into the PM's own branch where the user allowed it (and its `--abort`), `gh pr create`,
  `gh pr view` and `gh pr checks`, the PATCH of a pull request body with `gh api`, and `gh run view`
  and `gh run list`; it refuses everything else, with a message that sends the step to the GM (the user's main session).

Claude Code ignores exit 2 on this event, and fail-closed.sh, which starts the hook, turns every
other failure into exit 2: a hook that crashes leaves the prompt open, and the PM waits on it. So
the only way to fail closed is a deny decision on stdout: a bad payload, an internal error and a
check running past DEADLINE all print one.

A command is approved only when the whole text is understood. Any of the characters in FORBIDDEN
(control characters but tab, Unicode spaces, quotes, `$`, backticks, redirects, globs, comments,
braces, backslash) refuses it, and so does a word with a `~` other than `~` or `~/...` (bash
expands `~-`, `~+`, `~N`). The one redirect accepted is the word `2>&1` (stderr into stdout, set
off by spaces or tabs) as the last word of a git or gh segment; the one pipe accepted is the last
segment, `tail` or `head` with no option, `-n <N>` or `-<N>`, fed by a git or gh segment; after a
command that only reads, or a group of them in parentheses, the last two may be one of each. The
rest is tokenised like a shell would, split on `&&`, `||`, `;`, `|` and parentheses, and every
segment must be `cd` with one directory,
`gh pr create|view|checks ...` or `gh run view|list ...` (options as below), the one `gh api` call
below, or `git [-C dir] [--no-pager] <push|fetch|merge|read-only command> ...`.

Quotes are refused everywhere but in two places. The first is a quoted argument of a read-only git
command (not `git branch`), of `gh pr view`, `gh pr checks` or `gh run view`: a word in one pair of
quotes, or with a quoted part. The quotes may hold ASCII letters, digits, spaces and
`-_.,:;()/#?*&|<>[]{}+=@%^~'"` (never `$`, a backtick, a backslash, `!` or a control character), and
next to them in the word stand only letters, digits and `_.,:/@%+=-`. The hook hides the quoted text
from its split, so nothing in it is an operator or a blank, and then puts the word together exactly
as a shell does: `'--output=x'` and `--out'put'=x` meet the option lists as `--output=x`, and a
blank or a dash in a quoted value stays in the value. A quoted `--format` or `--pretty` may hold
only the placeholders of QUOTED_FORMAT, a `--jq` filter, quoted or not (`gh pr view|checks`),
only fields, strings and the functions of JQ_FILTER, with no `env` in it (jq prints the
environment), and every other quoted word of those two is a plain name. A quote in a command name, a
subcommand or anything before it, a push, a fetch, a merge, a branch or `gh api` is refused, and
`gh run list` takes no quote either.

The second is a title. `gh pr create --body "..."` is denied, and the message tells the PM to write
the body to a file and pass `--body-file <path>` (words with no quote, `$` or other metacharacter
are fine: `--title Add_login`, `--fill`). The one quoted thing approved there is the whole value of
the title option of `gh pr create` (`--title "..."`, `--title '...'`, `--title="..."`, `-t "..."`). Before
anything else reads the text, each such value is checked (ASCII letters, digits, spaces and
`-_.,:;()/#?!*&|<>[]{}+=@%^~` and the quote it is not wrapped in, so `"Don't"` and `'Say "hi"'`:
no `$`, backtick, backslash, control character or non-ASCII character, and not empty) and swapped for the control character TITLE_WORD, which the
original text may not hold. The quotes are then gone, the value is one word to the tokenizer, and a
`|` or `;` inside it splits nothing. The option parser (`_check_gh`) accepts a TITLE_WORD only as
the value of `--title` or `-t` of `gh pr create`; anywhere else (another option, `gh pr view`, a
non-gh command, after `--`) it refuses the command.

A `gh pr` command may not open a browser or an editor (`--web`, `-w`, `--editor`, `-e`: they hang a
background session; `gh pr checks --watch` is fine). It may name a repository (`--repo OWNER/NAME`,
`-R OWNER/NAME`, `--repo=OWNER/NAME`) only when it is the one the `origin` remote of every
directory it may run in names (case aside, read with git as a GitHub URL: `https://github.com/O/N`,
the scp form (`<user>@github.com:O/N`, user `git` only) or the ssh form
(`ssh://<user>@github.com/O/N`, user `git` only), with or without `.git`; the URL git uses after a
rewrite must agree); a missing origin, another host, another repository, a `HOST/OWNER/NAME`
value and any other spelling is refused. `--body-file` (`-F`), `--template` (`-T`) and `--recover`
are approved for a relative path with no `..` that resolves inside the payload's cwd (from every
directory a `cd` may lead to) and that deny-secrets' `target_hit` would not block, so a PM cannot
post a key file or `/etc/passwd` to a pull request. `--body-file` and `-F` alone are also approved
for an absolute path with no `..` whose realpath is inside the temp dir (`/tmp` and `$TMPDIR` of
the hook's environment, each after realpath; a `$TMPDIR` that is relative, `/`, the home directory
or above it is ignored; `tempfile` is not asked) and that, when the hook decides, is a regular file
and not a symlink, with one hard link, owned by the user running the hook, not writable by its
group or others, and not blocked by `target_hit`.

Two `gh run` commands are approved, to read CI: `gh run view <id>` with any of `--log`,
`--log-failed`, `--json <fields>` and `--job <id>`, and `gh run list` with any of `--branch <name>`,
`--limit <N>` and `--json <fields>`. An id and a limit are digits, the fields are letters and commas,
each option is spelled out with its value as the next word, and `--repo` follows the rule of `gh pr`.
GH_REPO, GH_HOST or GH_CONFIG_DIR in the hook's environment refuses either command, because gh
may read a different repository. Each must be its own command, after any `cd` and before a final
`tail` or `head`. Every other option
(`--web`, `--jq`, `--template`...) and command (`rerun`, `cancel`, `delete`, `download`, `watch`) is
refused; the GM re-runs a failed check once.

The read-only commands are merge-base, merge-tree, diff, log, show, status, rev-parse, rev-list,
ls-files, cat-file and branch (listing forms only). Each has an allow-list of options
(READ_ONLY_OPTIONS and the branch parser), never a deny-list: git accepts abbreviated long options
(`--out=f` for `--output=f`), and only an exact match passes. Nothing that writes a file, runs a
program (`--ext-diff`, `--textconv`), reads config or a repository from the command line (`-c`,
`--config-env`, `--git-dir`, `--work-tree`, `--namespace`) or reads a command list from stdin is on
a list, and a `%G` placeholder in `--format` or `--pretty` (git runs gpg for it) is refused.
A plain `git fetch [-q|--quiet] [<remote>] [<branch>...]` is approved: the remote (the one named,
else `branch.<b>.remote` of the current branch, else origin) must be a configured name of the
repository the command runs in (resolved like a push: `git -C <dir>`, `cd <dir> &&`, every
directory a `cd` may lead to); each branch must be a plain name (no `:`, `+`, `*`, `@`, `..`, no
`refs/`, `heads/`, `tags/` or `remotes/` prefix, not `tag`, no leading `-`); a remote that is a URL
or a path (`:`, `@` or a leading `/`) and every option but `-q` and `--quiet` are refused. The
remote's config must hold no `uploadpack`, `receivepack`, `vcs`, `tagopt`, `mirror`, `prune` or
`prunetags`, no `url.<base>.insteadOf` or `pushInsteadOf` that rewrites its URL or push URL, and
only fetch refspecs that write under `refs/remotes/<remote>/`; and `fetch.prune`,
`fetch.pruneTags`, `fetch.all`, `fetch.recurseSubmodules`, `submodule.recurse`, `core.sshCommand`
and `core.gitProxy` must be off or unset (each would prune, fetch more or run a program the command
does not show), except that a worktree whose top level holds a `.gitmodules` file needs
`fetch.recurseSubmodules` or `submodule.recurse` set to false (git's default is to fetch submodules
on demand, from URLs nothing here reads). A remote group (`remotes.<name>`) named like the remote
refuses it, because git resolves the group first and fetches every member. A variable assignment
before it (`GIT_DIR=x git fetch`) and a GIT_* variable in the hook's environment refuse it, as they
do a push. The hook only reads config: it never runs the fetch.

Both the push and the fetch also need every `remote.<name>.url` and `pushurl` of the remote to be
an `https://`, `ssh://` or `git://` URL with a plain host, or scp-like `[user@]host:path` with a plain host or ssh alias (REMOTE_URL).
Any other form is refused: `ext::` and `fd::` (any `<transport>::`) run a program, and `file://` or
a path reads the disk. A remote group named like the remote refuses a push as well.

Two merges are approved, each exactly as written here and as its own command (after any `cd`, with no
pipe): `git merge --no-edit <remote>/<base>` and `git merge --abort`. Every directory the command may
run in (resolved like a push) must pass these checks:

- `~/.config/coven/config.json`, read as the production guard reads it (guard_config.py), holds
  `"guard": "required"` and lists `<owner>/<repo>:<base>` in `pm_base_merge`, which only the user
  fills (`coven setup --pm-base-merge`); the repository is the one the URL of `<remote>` names on
  GitHub, case aside. A config that is missing, cannot be read or is not valid refuses.
- `<remote>` passes the checks a fetch makes of its remote: its URLs, group, variables, fetch
  refspecs and URL rewrites.
- It is a worktree with no merge in progress. Its current branch is local, is not a protected name,
  is not any listed base of this GitHub repository and is not the recorded default of any remote
  (`refs/remotes/*/HEAD`).
- Git itself reads `<remote>/<base>` as `refs/remotes/<remote>/<base>` and nothing else: a tag, a
  local branch, `refs/<remote>/<base>` or a file of that name in `.git` comes first in git's order.
  A fetch may bring such a tag, so it must be a command of its own.
- No `branch.<current>.mergeOptions`, `pull.twohead`, `merge.default`, `merge.<driver>.driver` or
  `core.worktree` is set: each changes what the merge does, or where.

`--abort` names no remote, so it needs the guard, one remote that is a listed repository and a branch
that is not protected nor one of its listed bases, and may run during a merge. A PM finishes a solved
merge with a plain `git commit`, which needs no approval. The GIT_* variables that refuse a push
refuse both.

One `gh api` call is approved, to rewrite a pull request's body: gh api -X PATCH
repos/<owner>/<repo>/pulls/<number> -F body=@<file> (`--method` for `-X`, `--field` for `-F`, the
three in any order, each option and its value as two words). `<owner>/<repo>` must be the repository
every directory the command may run in names as `origin` (the test of `gh pr --repo`), `<number>` is
digits, `-X` is exactly `PATCH`, and the only field is `body`, set from a file (`-f` and
`--raw-field` send the text as it is, so they are refused, and so is any other field: `base`,
`title`, `state`, `maintainer_can_modify`; a base retarget stays with the GM). The file passes the
checks of `gh pr create --body-file` (`_body_file_problem`: a relative path inside the worktree, or
an absolute path to a file the user owns under `/tmp` or `$TMPDIR`, with one link, not writable by
others, not a symlink), and neither passes with a `.git` component in its resolved path (a
repository's config would be sent to GitHub). No other option (`--hostname`, `-H`, `--input`, `--paginate`...), method,
endpoint or spelling is approved, and neither is a hook environment that holds GH_HOST, GH_CONFIG_DIR (gh would read another config) or
GIT_*. XDG_CONFIG_HOME is not checked: too much reads it, so it is not covered.

Every directory a push could run in is checked with git. A segment joined to the start of its list
(the command's start, or the last `;`) by `&&` alone runs only where the `cd` before it led: when
that `cd` fails, nothing after it runs, so `cd <dir> && git push` is checked in `<dir>` alone, and
`cd A && cd B && git push` in `B`. Any other segment may run where any earlier one did, so each
`cd` adds a candidate and none is dropped: after `;` (the push runs when the `cd` failed), and in
the rest of a list that holds a `||` or a `|` (`git status || cd X && git push` may skip the
`cd`). A command with a parenthesis is never narrowed: a subshell's `cd` ends at its `)`, and
a `;` inside it must not reset the chain, so every segment may run wherever any earlier one did.
The refusal of a push (SPLIT) names `git -C <worktree> push ...` and `cd <worktree> && git push ...`
as the ways to push in another directory, and says that a push after `cd <worktree>;`, `||` or a
pipe, or in a command with parentheses, is also checked in the current directory. A newline is
refused with the other control characters, so it never joins two commands.

A folder is approved only when the hook reads it as the shell will (path_walk.py walks it link by
link, as the kernel does). Refused, with a message that names the folder and asks for its own path:
a `cd`, a `git -C`, a body file, or a folder of the call, whose walk goes by a process's own link
(its folder, its root, an open file) or ends in /proc, since the hook is another process than the
command; a `cd` by a plain relative name while CDPATH is set in the hook's environment; a `..` after a
link where the text and the kernel lead to different repositories (`cd` goes by the first, `git -C`
by the second), the link by which $PWD names the call's folder included; and a word zsh may read as
more than a name (`cd +1`, a `^`). A `$TMPDIR` that depends on the process is ignored. Without
path_walk.py no line with a `cd`, a `git -C` or a body file is approved.

A `gh` segment keeps the wider reading: its `--repo` and file options are checked in every directory
any earlier segment may have reached.

The remote of a push (the one named, else the one git picks: branch.<b>.pushRemote,
remote.pushDefault, branch.<b>.remote, origin) must be a configured name; no configured push
refspec, mirror, receivepack, pushurl, vcs, URL rewrite (insteadOf), push option, followTags or
submodule recursion may widen or redirect the push; and every branch the push would update (named,
`HEAD`, a refspec destination such as `HEAD:main` or `feature:refs/heads/main`, or the current and
upstream branch of a bare `git push`) must not be main, master, pre, staging, develop, trunk,
production or the remote's default branch as recorded in refs/remotes/<remote>/HEAD (any letter
case), and must be a plain branch under refs/heads. A GIT_* variable in the hook's environment
(other than GIT_TERMINAL_PROMPT, GIT_EDITOR, GIT_PAGER, GIT_SEQUENCE_EDITOR) refuses every push: the
shell's git would read config the hook cannot see; the same variables refuse the read-only commands.

Limits: this is text analysis of one command, not a shell. It does not see aliases or functions
that shadow `git`, `gh` or `cd`, PATH, a CDPATH or a shell option that is not in the hook's
environment, variables a CLAUDE_ENV_FILE adds to the shell, a bind mount, a folder that changes
between the check and the run, the git hooks a push runs, or config that a push triggers beyond what
is checked here. A read-only
command is not checked against the repo's config (core.fsmonitor, diff drivers, a pager, a gpg
program): writing that config needs no prompt, so approving the command adds no power the session
lacks. For the same reason a merge is not checked for the git hooks it runs (core.hooksPath), a
filter, `commit.gpgSign`, `merge.verifySignatures` (gpg), `merge.autoStash` (git puts the changes
back) or `merge.ff` (a merge commit more or less, or a refusal), nor for what
`refs/remotes/<remote>/<base>` points at, which is what the last fetch, or the session, wrote there.
A merge does not update the submodules' folders, whatever submodule.recurse says. A word with a `~`
anywhere but its start stays refused, so `HEAD~1` goes to the GM. A push is approved by branch name
in every repo, whatever the remote's own protections.
Safety-check prompts skip hooks in Claude Code, so they still wait for the user.

The PreToolUse guard (`pm_permissions.py --pre-tool-use`, Bash only, PM sessions only): the ask
and deny rules of the PM profile match a command by prefix, so `git -C . push --force`,
`git --no-pager push origin main`, `command git push` and `bash -c "git push -f"` match none of
them and, in bypassPermissions mode, run with no prompt and no PermissionRequest. The guard reads
the command with its own scanner (`_scan`), as bash splits it: quoting is kept, so a quoted `;`
or `>` is a word and only unquoted text is an operator; a redirect and its target are dropped (a
descriptor only when written against the operator, `2>f`); comments are skipped; and
`$(...)`, backticks, `<(...)`, `>(...)` (not inside single quotes) and `$((...))` are read too.
It runs decide() when a simple command, in the command or in any substitution, is a `gh` command
or a git `push`, `merge`, `pull` or `send-pack` (after git's global options, assignments, `function NAME`
and `coproc`), under any wrappers it can follow (env, nice, nohup, time, timeout, command, exec,
builtin, sudo, xargs, with their options; xargs before git with no subcommand counts); a wrapper
it cannot follow, a shell, eval, trap, make or an exec wrapper (setsid, stdbuf...) whose words
hold `push`, `merge`, `send-pack`, `gh` or a git pull; a find whose `-exec` command is one of these; a
command name that expands (`$g`, `$(...)`) next to such a word or a git word; or a `$((...))`
that mentions one. A heredoc or here-string body is data, but for its unquoted-delimiter
substitutions, unless it feeds a command that reads commands (a shell, `source`, `.`, `eval`, a
shell as a word of an exec wrapper, parallel with no command or a git, shell or wrapper one,
make with `-f` and a stdin path, whose body is a makefile that must not mention git or a
push, a compound command or a command the guard cannot name): then
it is read as commands, and the command's own words must not mention git or a push. A grep
pattern such as `bash` is data. A shell fed by a pipe (in its own pipeline or group) or an
input redirect guards a text that mentions git, gh or a push. Text the scanner cannot follow (an
unbalanced quote or substitution, an unended heredoc, `$'..'`, nesting past MAX_NESTING) guards
it when it mentions one; "mentions" is read with quotes and backslashes removed. A word in a
commit message, a search pattern, a quoted string, a file name or a heredoc fed to cat does not
count. When a refused line mixes guarded and other simple commands, the refusal names up to three
of each, keeping an earlier `cd` with them. It checks guarded commands alone before suggesting
them, including a plain `git fetch` that triggers the ask rule. No such advice across lines,
with a `cd` outside an unbroken `&&` chain, a wrapper, substitution, heredoc or unknown word.
Nothing on the line runs. A refusal blocks the call (exit 2, the message on stderr, which holds in
bypassPermissions). Anything decide() approves, and every other command, prints nothing, so the
plain forms still reach the ask rule and this hook's PermissionRequest answer. No form of `git pull`
is approved. To bring in the base, fetch and merge in separate commands, where listed. A bad payload, an
internal error or a check past DEADLINE blocks too. It is best effort against an agent that
follows its role: GitHub branch protection on the default branch is the real wall.
"""

import contextlib
import functools
import importlib
import itertools
import json
import logging
import os
import re
import shlex
import signal
import stat
import subprocess
import sys
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum, auto
from pathlib import Path
from types import ModuleType
from typing import NamedTuple, NoReturn, TextIO

# `-I` leaves this folder off sys.path, so put it there for hook_support, the one module found so.
sys.path.insert(0, str(Path(__file__).resolve().parent))
# By name, not an import statement: ruff rejects one below code (E402) and suppressions are banned.
# A crash here would exit 2, which Claude Code ignores for a PermissionRequest: the permission
# prompt would stay open. So a broken or missing hook_support is kept and answered by main().
try:
    hook_support = importlib.import_module("hook_support")
    # The wrapper names and options, shared with the other guards (wrapper_commands.py).
    wrapper_commands = hook_support.sibling("wrapper_commands")
    # An older wrapper_commands without the shared assignment test is damaged: refuse, as for a
    # missing file, rather than approve a command the env-assignment rule cannot read.
    ASSIGNMENT: re.Pattern[str] = wrapper_commands.ASSIGNMENT
    # The last sentence of a refusal, and the causes that make it one about the form.
    ABOUT_THE_ACTION: str = hook_support.ABOUT_THE_ACTION
    UNREAD: str = hook_support.UNREAD
    FOLDER: str = hook_support.FOLDER
    MIXED: str = hook_support.MIXED
    SUPPORT_ERROR: str | None = None
except Exception as exc:
    logging.exception("coven pm-permissions: hook_support or wrapper_commands cannot be loaded")
    # Never used: main() refuses before any check runs. The tables are empty so that this module
    # still loads.
    hook_support = ModuleType("hook_support")
    wrapper_commands = ModuleType("wrapper_commands")
    vars(wrapper_commands).update(
        dict.fromkeys(
            (
                *("SHELLS", "SHELL_KEYWORDS", "WRAPPERS", "EXEC_WRAPPERS", "WALKED"),
                *("STDIN_PATHS", "INPUT_SOURCES", "SHELL_PREFIXES"),
            ),
            frozenset[str](),
        ),
        WRAPPER_SYNTAX={"parallel": None},
        ASSIGNMENT=re.compile(r"(?!)"),  # matches nothing
        # The shared walker and reads-its-input test refuse by default: no option can be
        # followed, and every receiver is read as running its stdin.
        option_words=lambda *_: None,
        unwrapped=lambda *_: None,
        Tail=lambda words, start: words[start:],
        runs_stdin_as_commands=lambda *_: True,
        READER_SYNTAX={},
    )
    ASSIGNMENT = wrapper_commands.ASSIGNMENT
    # Said by _refuse_damaged, with no hook_support to read it from.
    ABOUT_THE_ACTION = "This is about the action: do not reword or reroute it; send it to the GM."
    UNREAD = FOLDER = MIXED = ""
    SUPPORT_ERROR = type(exc).__name__

HOOK = "pm-permissions"
PREFIX = f"coven {HOOK}:"
ROLE_VAR = "COVEN_SESSION_ROLE"
PM_ROLE = "pm"
# A hook still running at Claude's hook timeout lets the call through, so the whole check has a
# deadline below it (a hanging git call), and each git call has its own timeout.
DEADLINE = 10.0
GIT_TIMEOUT = 3.0
USAGE = "pm_permissions.py takes no arguments but --pre-tool-use"
GUARD_ARG = "--pre-tool-use"
LOGGED_COMMAND_LIMIT = 200
PROTECTED = ("main", "master", "pre", "staging", "develop", "trunk", "production")
# The remote's own default branch is protected too, whatever it is called (see _remote_default).
PROTECTED_LABEL = ", ".join(PROTECTED) + ", or the remote's default branch"

DENIED = "a PM may not run this. Send it to the GM as a QUESTION or a PROD-STEP and carry on."
ESCALATE = f"{PREFIX} {DENIED} Why: {{reason}}."
SPLIT = (
    "Only plain pushes of feature branches and read-only git"
    " are approved automatically: run the push as its own command, for example git push -u origin"
    " <branch>, with no other commands, quotes, $ or redirects (only 2>&1 and a final | tail or"
    " | head are accepted). A push in another directory is approved as git -C <worktree> push -u"
    " origin <branch> or cd <worktree> && git push -u origin <branch> (a push after `cd <worktree>;`,"
    " `||` or a pipe, or in a command with parentheses, is also checked in the current directory)."
)
GH_HINT = (
    "gh pr create, gh pr view and gh pr checks are approved"
    " automatically when run on their own or after a cd, with no $, backtick or redirect (only"
    " 2>&1 and a final | tail or | head are accepted). A quote is approved only around the whole"
    " value of --title (or -t) of gh pr create, which must be a double- or single-quoted --title of"
    " ASCII letters, digits, spaces and plain punctuation, with no `$`, backtick, backslash or the"
    " quote it is wrapped in; gh pr view and gh pr checks also take a quoted --jq filter, as in --jq"
    " '.title'. Put the body in a file and pass --body-file <path>, a relative path"
    " inside the worktree or an absolute path to a file you own (one link, not writable by others)"
    " under /tmp or $TMPDIR. --repo (or -R) is approved only for the repository of this"
    " directory's origin remote."
)
UNCHECKED = (
    f"{PREFIX} could not check this request ({{why}}); refused. Send the step as a QUESTION."
    f" {ABOUT_THE_ACTION}"
)
DAMAGED = (
    f"{PREFIX} could not check this request (coven's hook files are damaged: {{error}}); refused."
    f" Reinstall the coven plugin, and send the step as a QUESTION. {ABOUT_THE_ACTION}"
)
# How many commands of each kind the refusal of a mixed line names; more are not judged.
MOST_NAMED = 3
FORCE_REASON = "a force push (--force, --force-with-lease, -f or a +refspec)"
TOO_SLOW = "the check took too long"

# What a refusal of a folder the hook may read differently from the shell says to do.
OWN_PATH = "write the folder's own path"

BASH = "Bash"
# The text of a command that runs a push: how a refused command is told apart from a non-push.
HOLDS_PUSH = re.compile(r"\bgit\b.*\bpush\b", re.DOTALL)
# The same for the gh commands that are approved.
HOLDS_GH_PR = re.compile(r"\bgh\s+pr\s+(?:create|view|checks)\b")
HOLDS_GH_RUN = re.compile(r"\bgh\s+run\b")
# A git merge (not merge-base, merge-tree or mergetool), for the refusal that names the two forms.
HOLDS_MERGE = re.compile(r"\bgit\s[^;&|\n]*?(?<![\w/-])merge(?![\w/-])")
# For the kind of a refusal (`_plain_segments`): a parameter with nothing but its name, what it is read
# as (a push of the current branch, and no folder but the one before), the quoted parts of a text,
# and what makes other words, or none, of the rest: a brace, a glob, a comment.
PLAIN_PARAMETER = re.compile(r"\$(?:\w+|\{\w+\})")
STAND_IN, FOLDER_STAND_IN = "HEAD", "."
QUOTED_TEXT = re.compile(r"""\\.|'[^']*'|"(?:[^"\\]|\\.)*\"""", re.DOTALL)
REMADE_TEXT = re.compile(r"[{*?\[]|(?<![^\s;&|()<>])#")
# Where a redirect of a command that is refused for its form may go: nowhere, a descriptor, or a
# plain file, relative or below /tmp, with no part that starts with a dot.
PLAIN_DESCRIPTOR = re.compile(r"[0-9]+|-")
PLAIN_FILE = re.compile(r"(?P<temp>/tmp/)?\w[\w.@%+,:=-]*(?:/\w[\w.@%+,:=-]*)*", re.ASCII)
SAME_SEPARATORS = {"\n": ";", "&": ";", "|&": "|"}


def _over_lines(word: str) -> str:
    """A pattern for `word` with line ends allowed between its letters, each with the tabs that `<<-`
    takes from the next line. A shell joins the lines that a backslash cuts, and QUOTE_CHARS leaves
    only the line end of such a cut, whatever the number of its backslashes."""
    return r"(?:\n\t*)*".join(word)


# What the PreToolUse guard looks for in the words of a command it cannot unwrap: a push, merge or
# send-pack word, or a gh word.
HOLDS_GUARDED = re.compile(
    rf"\b(?:{'|'.join(map(_over_lines, ('push', 'merge', 'send-pack')))})\b"
    rf"|(?<![\w.-]){_over_lines('gh')}(?![\w.-])"
)
# A git or gh word, for a command the guard cannot read.
HOLDS_GIT_OR_GH = re.compile(rf"(?<![\w.-])(?:{_over_lines('git')}|{_over_lines('gh')})(?![\w.-])")
# The letters of git and of pull, in any word: only then is a text read for a git pull.
HOLDS_GIT_LETTERS = re.compile(_over_lines("git"))
HOLDS_PULL_LETTERS = re.compile(_over_lines("pull"))
# The git subcommands the guard runs decide() for, and the characters that make a word something
# the shell expands into an unknown one (a subcommand, or a command name). `[` and `[[` are tests.
GUARDED_SUBCOMMANDS = frozenset({"push", "merge", "pull", "send-pack"})
EXPANDING = re.compile(r"[$`{*?\[~]")
TEST_COMMANDS = frozenset({"[", "[["})
# git's global options that take the next word as their value.
GIT_VALUED_OPTIONS = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env"}
)
# Shells, and the commands that run text as shell commands: a heredoc fed to one is commands.
SHELLS: frozenset[str] = wrapper_commands.SHELLS
COMMAND_READERS = SHELLS | {"source", ".", "eval"}
# The same among a wrapper's words: `.` there is a path (`flock . cat`), not the command.
WORD_READERS = COMMAND_READERS - {"."}
# The last word of a compound command (`{ bash; } <<EOF`, `while ...; done <<EOF`): what it runs
# with a heredoc is not one command the guard can name.
COMPOUND_ENDS = frozenset({"}", "done", "fi", "esac"})
# What a command a heredoc or a pipe feeds is, when it is not a name: none (a lone redirect, or a
# compound command), or unknown (a name that expands, or a wrapper the guard cannot unwrap).
NO_COMMAND = ""
UNKNOWN_COMMAND = "$"
# The receivers that may hold a file for the commands after them: a lone `exec` or an assignment (no
# command of their own), and a loop over it.
FILE_HOLDERS = frozenset({NO_COMMAND, "for", "select"})
# Commands that run the rest of their words as a command (or that make does): the names are
# wrapper_commands.WRAPPERS, without the words a shell puts before a command (SHELL_PREFIXES).
WRAPPERS: frozenset[str] = wrapper_commands.WRAPPERS - wrapper_commands.SHELL_KEYWORDS
# Commands that run the rest of their words as a command, with options the guard does not follow:
# a push, merge, send-pack or gh word among their words guards. find does so with an exec action.
EXEC_WRAPPERS: frozenset[str] = wrapper_commands.EXEC_WRAPPERS
FIND_ACTIONS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
SHELL_PREFIXES: frozenset[str] = wrapper_commands.SHELL_PREFIXES
# The words that open and close a group or compound command, at the start of a command: a pipe
# into one feeds every command inside it.
GROUP_OPENERS = frozenset({"{", "if", "while", "until", "for", "select", "case"})
# Each closer, and the openers it ends.
GROUP_CLOSERS = {
    "}": frozenset({"{"}),
    "fi": frozenset({"if"}),
    "done": frozenset({"while", "until", "for", "select"}),
    "esac": frozenset({"case"}),
}
# Reserved words bash reads after `time` (and `time -p`) and `coproc` (and `coproc NAME`).
RESERVED_PREFIXES = frozenset({"time", "coproc"})
TIME = frozenset({"time"})
TIME_OPTIONS = frozenset({"-p"})
COPROC = frozenset({"coproc"})
QUOTE_CHARS = re.compile(r"['\"\\]")
GH_PR_COMMANDS = frozenset({"create", "view", "checks"})
PIPE_SOURCES = frozenset({"git", "gh"})
# The gh commands that only read.
GH_READS = (["pr", "view"], ["pr", "checks"], ["run", "view"], ["run", "list"])
# The two `gh run` commands that are approved: the options that take no value, and those whose value
# is the next word, with what that word may be. `--repo` is read on its own, as for gh pr.
RUN_ID = re.compile(r"[0-9]+")
RUN_FIELDS = re.compile(r"[A-Za-z]+(?:,[A-Za-z]+)*")
RUN_FLAGS = {"view": frozenset({"--log", "--log-failed"}), "list": frozenset[str]()}
RUN_VALUED = {
    "view": {"--json": RUN_FIELDS, "--job": RUN_ID},
    "list": {
        "--json": RUN_FIELDS,
        "--limit": RUN_ID,
        "--branch": re.compile(r"[A-Za-z0-9._][A-Za-z0-9._/-]*"),
    },
}
RUN_FORMS = (
    "approved are gh run view <id> (with --log, --log-failed, --json <fields> or --job <id>) and gh"
    " run list (with --branch <name>, --limit <N> or --json <fields>), each as its own command, after"
    " a cd <dir> && or before a final | tail or | head if need be"
)
RERUN_REASON = "gh run rerun is the GM's: the GM re-runs a failed check once, so report the run id and the check"
# The one `gh api` call that is approved: the owner/repo of the endpoint is read from group 1.
API_SHAPE = "gh api -X PATCH repos/<owner>/<repo>/pulls/<number> -F body=@<file>"
API_ENDPOINT = re.compile(r"repos/([A-Za-z0-9-]+/[A-Za-z0-9._-]+)/pulls/[0-9]+")
API_METHOD_OPTIONS = frozenset({"-X", "--method"})
# Only -F and --field read `@<file>` (the raw-field options send the text as it is).
API_FIELD_OPTIONS = frozenset({"-F", "--field"})
API_ENVIRONMENT = ("GH_HOST", "GH_CONFIG_DIR")
REPO_REASON = "gh with --repo or -R would act on another repository"
TITLE_REASON = "a quote is approved only around the whole value of --title (or -t) of gh pr create"
PULL_REASON = (
    "a PM does not run git pull. To bring in the base, run git fetch <remote> <base> and then"
    " git merge --no-edit <remote>/<base>, each as its own command. Merge only where the repo"
    " and base are listed in pm_base_merge"
)
MERGE_FORMS = (
    "approved are git merge --no-edit <remote>/<base> and git merge --abort, each as its own command,"
    " with no pipe, on your own feature branch (in another folder: git -C <worktree> merge ... or cd"
    " <worktree> && git merge ...), in a repo listed with coven setup --pm-base-merge"
    " <owner>/<repo>:<base>; only the user may add one, and it needs the production guard"
)
INTERACTIVE_REASON = (
    "gh pr with --web, -w, --editor or -e opens a browser or an editor, which would hang a"
    " background session"
)
# The short options of gh pr create, view and checks that take a value: the rest of the word, or
# the next word, is that value.
SHORT_VALUED = frozenset("aBbFHlmprTtiq")
# The options whose value is a file gh reads (`--recover` is held to the same rule): the long
# names, and the short letters of --body-file and --template.
FILE_OPTIONS = frozenset({"--body-file", "--template", "--recover"})
SHORT_FILE_OPTIONS = frozenset("FT")
# Only a body may come from the temp dir (an absolute path); a template or a recovery file may not.
TEMP_FILE_OPTIONS = frozenset({"--body-file", "-F"})
# The conventional temp dir, always a root besides $TMPDIR (a hook may run without it set).
STANDARD_TEMP = os.path.join(os.sep, "tmp")
# Long options of gh pr create, view and checks that take a value (besides the file options and
# `--repo`, which are checked). A title option word right after one is that option's value, not a
# title option.
LONG_VALUED = frozenset(
    {
        "--assignee",
        "--base",
        "--body",
        "--head",
        "--label",
        "--milestone",
        "--project",
        "--reviewer",
        "--json",
        "--jq",
        "--interval",
    }
)
TITLE_OPTIONS = frozenset({"--title", "-t"})
# Besides the shell's own metacharacters: every control character but tab, DEL and the Unicode
# spaces. shlex splits words on space, tab, CR and LF only, so these would be read as part of a
# word by the hook and as something else by a shell or a tool.
FORBIDDEN = re.compile(
    r"[\x00-\x08\x0a-\x1f\x7f\x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000"
    r"`$<>\\#'\"*?\[\]{}]"
)
# `2>&1` as a word of its own (a space or tab, or an end, on both sides) is swapped for MERGED
# before the FORBIDDEN check; MERGED itself is refused in the original text, so it can only come
# from here, and only ever as a whole word.
MERGE_STDERR = re.compile(r"(?<![^ \t])2>&1(?![^ \t])")
MERGED = "\x01"
# The one quoted value an approved command may hold: the whole value of `--title`, `--title=` or
# `-t` of gh pr create, in one pair of quotes, as a word of its own. It is swapped for TITLE_WORD
# before the FORBIDDEN check and the split, so the hook never reads its text as shell. TITLE_WORD
# is a control character, refused in the original text, so it can only come from that swap.
TITLE_WORD = "\x02"
TITLE_OPTION = re.compile(
    r"""(?<![^ \t])(--title=|--title[ \t]+|-t[ \t]+)(?:'([^']*)'|"([^"]*)")(?![^ \t])"""
)
# What a title may hold: ASCII letters and digits, a space, and plain punctuation, and the quote it
# is not wrapped in (TITLE_OPTION ends the value at its own quote, so that one cannot occur). Never
# `$`, a backtick, a backslash, a control character or any non-ASCII character.
TITLE_CHARACTERS = re.compile(r"""[A-Za-z0-9 _.,:;()/#?!*&|<>\[\]{}+=@%^~'"-]*""")
# Any other quoted text. Each of its characters is swapped for one of a private range before the
# FORBIDDEN check and the split, so none of them is an operator, a blank or a pattern there, and a
# word still shows which part of it was quoted. The range is refused in the original text. A single
# quote right behind a closing one is no match: zsh may read the two as a quote inside the word.
QUOTED_PART = re.compile(r"""'([^']*)'(?!')|"([^"]*)\"""")
QUOTED_BASE = 0xE000
HIDE_QUOTED = {code: QUOTED_BASE + code for code in range(0x80)}
SHOW_QUOTED = {hidden: code for code, hidden in HIDE_QUOTED.items()}
HIDDEN = re.compile(r"[\ue000-\ue07f]")
# What the quotes may hold: what a title may, but for `!`, which an interactive shell may expand.
QUOTED_CHARACTERS = re.compile(r"""[A-Za-z0-9 _.,:;()/#?*&|<>\[\]{}+=@%^~'"-]""")
# A word with a quoted part: outside the quotes only characters that no shell expands. zsh reads a
# word that starts with `=` as the path of a program.
PARTLY_QUOTED = re.compile(r"(?!=)[A-Za-z0-9_.,:/@%+=\ue000-\ue07f-]+")
QUOTE_REASON = (
    "a quote is not allowed in an automatically approved command but around the title of gh pr"
    " create and in the arguments of read-only git (not branch), gh pr view, gh pr checks and gh run"
    " view"
)
# The gh commands that may have a quoted argument. Not `gh run list`: none of its values needs one.
QUOTED_GH_COMMANDS = frozenset({("pr", "view"), ("pr", "checks"), ("run", "view")})
# `--format` and `--pretty` with a quoted part: a built-in name, or a text of these placeholders.
# No other one: git runs gpg for `%G.` and git describe for `%(describe)`, and a name that is not
# built in is read from the config.
QUOTED_FORMAT = re.compile(
    r"oneline|short|medium|full|fuller|reference|raw"
    r"|(?:t?format:|(?=[^%]*%))(?:[^%]|%(?:[HhTtPpDdsfbBn]|[ac][nedDrtiIsh]))*"
)
# The words of gh pr view and gh pr checks that may come before a quoted one, besides an operand.
JQ_OPTIONS = frozenset({"--jq", "-q"})
JQ_VALUE = "--jq="
BEFORE_QUOTED_GH = JQ_OPTIONS | {"--json", "--repo", "-R"}
QUOTED_GH_WORD = re.compile(r"[A-Za-z0-9._][A-Za-z0-9._,/-]*")
QUOTED_GH_REASON = (
    "gh pr takes a quote only around a --jq (or -q) filter, or a plain name as an argument or as the"
    " next word after --json or --repo"
)
# A `--jq` filter, quoted or not: strings, fields, numbers, punctuation and these functions. The others
# print the environment (`env`) or read more input; `env` is refused inside any word as well. A name
# right behind a dot is a field and never a function: two readings of it would take exponential time.
JQ_FILTER = re.compile(
    r'(?!-)(?:"[A-Za-z0-9 ._,:|()\[\]{}-]*"'
    r"|\.[A-Za-z_][A-Za-z0-9_]*(?!\w)|[0-9]+(?!\w)|[ .,:|()\[\]{}-]"
    r"|(?<!\.)(?:add|all|and|any|contains|empty|endswith|first|join|keys|last|length|map|not|or"
    r"|reverse|select|sort|sort_by|startswith|tostring|type|unique)(?!\w))+"
)
JQ_ENVIRONMENT = "env"
TRIMMERS = frozenset({"tail", "head"})
TRIM_OPTIONS = re.compile(r"(?:-n [0-9]+|-[0-9]+)?")
SEPARATORS = frozenset({"&&", "||", ";", "|"})
PARENS = frozenset({"(", ")"})
# What breaks an `&&` chain until the next `;` in a command without parentheses: `a || cd X && git
# push` may run the push in the old directory. (With a parenthesis nothing is narrowed at all.)
TAINTING = frozenset({"||", "|"})
OPERATOR_CHARS = frozenset("();<>|&")
# The folders a `cd` never looks up in CDPATH, and the word zsh takes from its stack of folders.
SKIPS_CDPATH = re.compile(r"/|\.\.?(?:/|\Z)")
DIRECTORY_STACK = re.compile(r"\+[0-9]+")
# The guard's scanner. The shell's operators by length, longest first when read (`|&` is a pipe
# and a lone `&` runs in the background: both separate commands); the redirects among them; and
# the word written right before a redirect that names its descriptor: `2` in `2>&1`, `{fd}` in
# `{fd}>f` (with a space between, it is a word: `echo 2 >f`).
SCAN_OPERATORS = (
    frozenset({"<<-", "<<<", "&>>", ";;&"}),
    frozenset({"&&", "||", "|&", ";;", ";&", ">>", "<<", ">&", "<&", "&>", ">|", "<>"}),
    frozenset(OPERATOR_CHARS),
)
# Cut lines and the character after them. The shell joins the lines first, so an operator before the
# cut that makes one of LONGER_OPERATORS with that character is not whole.
AFTER_CUT_LINES = re.compile(r"(?:\\\n)+(.)")
LONGER_OPERATORS = SCAN_OPERATORS[0] | SCAN_OPERATORS[1] | {"<(", ">(", "(("}
REDIRECTS = frozenset({">", ">>", "<", "<<", "<<-", "<<<", ">&", "<&", "&>", "&>>", ">|", "<>"})
HEREDOCS = frozenset({"<<", "<<-"})
# They feed a command's stdin from a file or a descriptor. A here-string is read as a heredoc.
INPUT_REDIRECTS = frozenset({"<", "<&", "<>"})
PIPES = frozenset({"|", "|&"})
DESCRIPTOR = re.compile(r"\d+|\{[A-Za-z_]\w*\}")
BLANKS = frozenset(" \t")
# Runs of characters with no meaning to the scanner in each context, read in one step.
PLAIN_RUN = re.compile(r"[^ \t\n'\"\\$`;&|()<>\0]+")
DOUBLE_QUOTED_RUN = re.compile(r"[^\"\\$`\0]+")
PARAMETER_RUN = re.compile(r"[^}\\'\"$`\0]+")
BACKTICK_RUN = re.compile(r"[^`\\]+")
# A `$` the scanner does not follow. Anywhere: the old arithmetic `$[..]`, and a `$` that a backslash
# and a line end cut from what it starts, or a `$((` cut in its middle: the shell joins them first.
UNFOLLOWED_DOLLAR = re.compile(r"\$(?:\[|(?:\\\n)+[$({\[]|\((?:\\\n)+\()")
# Outside double quotes also `$'..'` and `$".."`, cut or not, and a process number that bash and zsh
# read apart: zsh starts an expansion or a `$'..'` at its second `$`.
UNFOLLOWED_BARE_DOLLAR = re.compile(r"\$(?:(?:\\\n)*['\"]|\$(?:\\\n)*[({\['\"])")
BODY_RUN = re.compile(r"[^\\$`]+")
PAREN = re.compile(r"[()]")
# What a backslash escapes inside double quotes, inside backticks and in an unquoted heredoc body.
DOUBLE_QUOTE_ESCAPES = frozenset('$`"\\\n')
BACKTICK_ESCAPES = frozenset("$`\\")
BODY_ESCAPE = re.compile(r"\\([\\$`])")
# How deep substitutions, `${...}` and heredocs fed to a shell may nest before the guard gives up
# on the reading and looks for a git or gh word instead.
MAX_NESTING = 8

REMOTE_NAME = re.compile(r"[A-Za-z0-9._-]+")
# The URL forms a remote may have: https://, ssh:// and git:// with a plain host, and scp-like
# [user@]host:path (no `::` anywhere). Nothing else: a `<transport>::` URL (ext::, fd::) runs a program, and file://
# and a path read the disk.
REMOTE_HOST = r"[A-Za-z0-9][A-Za-z0-9.-]*"
# The host of an scp-like URL may be an ssh alias (`github-work:org/repo.git`), so no user is
# needed; a path that starts with `//` is the tail of an unknown scheme (`ftp://host/x`).
SCP_HOST = r"[A-Za-z0-9_][A-Za-z0-9._-]*"
REMOTE_URL = re.compile(
    rf"(?:(?:https|ssh|git)://(?:[^@/\s]+@)?{REMOTE_HOST}(?::[0-9]+)?(?:/\S*)?"
    rf"|(?!\S*::)(?:[A-Za-z0-9_][A-Za-z0-9._-]*@)?{SCP_HOST}:(?!//)\S+)"
)
# `--repo OWNER/NAME`, and the three forms of a GitHub remote URL a repository can be read from.
REPO_VALUE = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+")
GITHUB_REMOTE = re.compile(
    r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
    r"([A-Za-z0-9-]+)/([A-Za-z0-9._-]+)",
    re.IGNORECASE,
)
HEADS = "refs/heads/"
# A destination starting with one of these is matched by git against more than refs/heads.
QUALIFIED_PREFIXES = ("refs/", "heads/", "tags/", "remotes/")
CURRENT_BRANCH_NAMES = frozenset({"HEAD", "@"})
SAFE_PUSH_DEFAULTS = frozenset({None, "simple", "current", "upstream", "tracking"})
SAFE_OPTIONS = frozenset(
    {
        "--set-upstream",
        "--quiet",
        "--verbose",
        "--progress",
        "--no-progress",
        "--porcelain",
        "--dry-run",
    }
)
SAFE_SHORT_OPTIONS = re.compile(r"-[uqvn]+")
FORCE_OPTIONS = frozenset({"--force", "--force-if-includes", "--force-with-lease"})
FORCE_SHORT_OPTIONS = re.compile(r"-[A-Za-z]*f[A-Za-z]*")
FORCE_WITH_LEASE_VALUE = "--force-with-lease="
# GIT_* variables that cannot change where a push goes or what it sends; any other one set in the
# hook's environment (GIT_DIR, GIT_CONFIG_COUNT/KEY_n/VALUE_n, GIT_CONFIG_PARAMETERS, GIT_NAMESPACE,
# GIT_SSH_COMMAND...) refuses a push, because the shell's git would see config the hook does not.
HARMLESS_GIT_VARIABLES = frozenset(
    {"GIT_TERMINAL_PROMPT", "GIT_EDITOR", "GIT_PAGER", "GIT_SEQUENCE_EDITOR"}
)
# Keys of the repo's effective config that send a push elsewhere or add to it, whatever their value.
# git lowercases the section and variable name of a key before it matches a --get-regexp pattern,
# so these patterns are lowercase and still catch `remote.origin.PushURL`.
REDIRECTING_CONFIG = (
    r"^(remote\..*\.(push|mirror|receivepack|pushurl|vcs)"
    r"|url\..*\.(pushinsteadof|insteadof)"
    r"|push\.pushoption)$"
)
# Boolean settings that widen a push when on (a value git cannot read as a boolean also refuses).
WIDENING_BOOLEANS = ("push.followTags", "submodule.recurse")
# The recurseSubmodules settings of a push and a fetch are a boolean or a word such as check or
# on-demand; only these values are off.
SUBMODULE_RECURSE_OFF = frozenset({"no", "false", "off", "0"})
# Settings that change what `git merge --no-edit <remote>/<base>` does: options nobody typed
# (--squash, -X theirs), another strategy (`ours` drops the base's changes), a merge driver (a
# program that decides the content of a file) and a worktree in another folder. Lowercase, as in
# REDIRECTING_CONFIG.
MERGE_CONFIG = (
    r"^(branch\..*\.mergeoptions|merge\..*\.driver|merge\.default|pull\.twohead|core\.worktree)$"
)
REMOTE_URL_KEYS = r"^remote\..*\.url$"
# The remote a push or a fetch uses when no setting names another.
DEFAULT_REMOTE = "origin"
# `git fetch` takes -q and --quiet and no other option. A branch to fetch is a plain name: this
# charset has no `:`, `+`, `*`, `@`, `~`, `^` or a leading `-`.
FETCH_QUIET = frozenset({"-q", "--quiet"})
FETCH_BRANCH = re.compile(r"[A-Za-z0-9._][A-Za-z0-9._/-]*")
# `remote.<name>.<variable>` settings that run a program, add tags or prune, or fetch more than the
# command says, whatever their value. `remote.<name>.url` and `fetch` are checked on their own.
FETCH_REMOTE_VARIABLES = frozenset(
    {"uploadpack", "receivepack", "vcs", "tagopt", "mirror", "prune", "prunetags"}
)
# Booleans that widen a fetch when on, and keys that run a program for any value.
FETCH_WIDENING_BOOLEANS = ("fetch.prune", "fetch.pruneTags", "fetch.all", "submodule.recurse")
FETCH_PROGRAM_KEYS = ("core.sshCommand", "core.gitProxy")


def _allowed(flags: str = "", valued: str = "", short: str = "") -> re.Pattern[str]:
    """The options a read-only command may have: the exact `flags`, `--name=value` for each name in
    `valued`, and anything fullmatching the `short` regex. An option separated from its value
    (`--output f`) or abbreviated (`--out=f`) matches none of them."""
    alternatives = [re.escape(flag) for flag in flags.split()]
    alternatives += [re.escape(name) + "=.*" for name in valued.split()]
    alternatives += [short] if short else []
    return re.compile("|".join(alternatives))


# Options of diff, log, show and rev-list. None writes a file (no --output), runs a program named
# on the command line (no --ext-diff, --textconv, --show-signature) or reads a list from stdin (no
# --stdin, --no-index). One thing on the list can still run gpg: a %G placeholder in --format or
# --pretty; _check_read_only refuses that.
REVISION_OPTIONS = _allowed(
    flags="""-p -u -s -w -b -a -W -g -i -n --patch --no-patch --raw --stat --shortstat --numstat
        --dirstat --summary --name-only --name-status --check --quiet --exit-code --cached --staged
        --minimal --patience --histogram --no-renames --find-renames --find-copies --no-color
        --color --no-ext-diff --no-textconv --no-prefix --function-context --merge-base
        --ignore-all-space --ignore-space-change --ignore-space-at-eol --ignore-blank-lines
        --ignore-cr-at-eol --text --binary --full-index --abbrev --word-diff --color-words
        --ignore-submodules --submodule --compact-summary --relative --oneline --graph --decorate
        --no-decorate --all --branches --tags --remotes --first-parent --merges --no-merges
        --reverse --follow --abbrev-commit --no-abbrev-commit --left-right --left-only
        --right-only --cherry-pick --cherry-mark --cherry --simplify-by-decoration
        --ancestry-path --full-history --topo-order --date-order --author-date-order --not
        --use-mailmap --no-mailmap --parents --children --count --objects --walk-reflogs
        --regexp-ignore-case --all-match --invert-grep --boundary --no-walk --notes --no-notes
        --dense --sparse --cc""",
    valued="""--stat --dirstat --color --word-diff --color-words --unified --diff-filter --relative
        --find-renames --find-copies --abbrev --src-prefix --dst-prefix --ignore-submodules
        --submodule --diff-algorithm --inter-hunk-context --stat-width --stat-name-width
        --stat-count --max-count --skip --since --until --after --before --author --committer
        --grep --date --format --pretty --decorate --min-parents --max-parents""",
    short=r"-[0-9]+|-n[0-9]+|-U[0-9]+|-[MC][0-9]*%?|-[SG].+",
)
READ_ONLY_OPTIONS = {
    "diff": REVISION_OPTIONS,
    "log": REVISION_OPTIONS,
    "show": REVISION_OPTIONS,
    "rev-list": REVISION_OPTIONS,
    "merge-base": _allowed(flags="--is-ancestor --all -a --octopus --independent --fork-point"),
    # --write-tree writes objects, never a ref.
    "merge-tree": _allowed(
        flags="""--write-tree --name-only --messages --no-messages -z --allow-unrelated-histories
            --merge-base""",
        valued="--merge-base",
    ),
    "status": _allowed(
        flags="""-s -b -z -sb --short --branch --long --porcelain --ignored --show-stash
            --ahead-behind --no-ahead-behind --untracked-files --no-renames --renames""",
        valued="--porcelain --untracked-files --ignored --ignore-submodules",
        short=r"-u(?:no|normal|all)?",
    ),
    "rev-parse": _allowed(
        flags="""--abbrev-ref --short --verify -q --quiet --symbolic-full-name --symbolic
            --show-toplevel --is-inside-work-tree --is-bare-repository --show-prefix --show-cdup
            --branches --tags --remotes --all""",
        valued="--abbrev-ref --short",
    ),
    "ls-files": _allowed(
        flags="""-c -m -o -d -s -u -i -t -z --cached --modified --others --deleted --stage
            --unmerged --ignored --killed --directory --no-empty-directory --exclude-standard
            --full-name --error-unmatch --deduplicate --eol --abbrev""",
        valued="--abbrev --with-tree",
    ),
    "cat-file": _allowed(flags="-t -s -e -p"),
}
APPROVED_SUBCOMMANDS = frozenset({"push", "fetch", "merge", "branch", *READ_ONLY_OPTIONS})
FORMAT_OPTIONS = ("--format=", "--pretty=")
SIGNATURE_PLACEHOLDER = "%G"  # git runs gpg to fill %G?, %GS, %GK...
BRANCH_FLAGS = re.compile(r"-[arv]+|--list|--all|--remotes|--verbose|--show-current")
BRANCH_REF_OPTIONS = frozenset({"--contains", "--merged"})  # each takes one ref


class PayloadError(ValueError):
    """The hook payload does not have the shape of a permission request."""


class DeadlineError(Exception):
    """The check ran past DEADLINE."""


class Unsupported(Exception):
    """The command is not a plain push this hook can check; the message says why. `cause` is what
    makes the refusal one about the form (hook_support.FORM_KINDS); None: about the action."""

    cause: str | None = None


class Unread(Unsupported):
    """A character, an operator or a word of the command that the hook does not read."""

    cause = UNREAD


class Unfollowed(Unsupported):
    """A folder in the command that the hook cannot follow; the message says how to write it."""

    cause = FOLDER


class Escalate(Exception):
    """The command is a push the hook will not approve; the GM decides. The message says why."""


class Refusal(NamedTuple):
    """A refusal before its last sentence, and the cause that may make it one about the form: only when
    its message shows a way, and only for a command that the hook approves when it is plain."""

    message: str
    cause: str | None = None


@dataclass(frozen=True)
class Call:
    tool: str
    command: str | None  # the Bash command; None for every other tool
    cwd: str


@dataclass(frozen=True)
class Segment:
    """The words of one command and the last separator token before it (`&&`, `||`, `;`, `|`, `(`
    or `)`; "" for the first segment). An empty part between two separators is skipped: in
    `(a) && b`, `b` follows `&&`, not `)`, and in `a | (b)`, `b` follows `(`, not `|`. Right after
    a group, `group` is where that starts among the segments: a pipe takes the text of all of it."""

    words: list[str]
    after: str
    group: int | None = None

    @property
    def piped(self) -> bool:
        """Whether a `|` directly precedes the segment."""
        return self.after == "|"


@dataclass(frozen=True)
class Folder:
    """One folder a command may run in, by every path the hook reads it as: after a link, a `..`
    leads elsewhere for `cd`, which goes by the text, than for the kernel. `by_pwd` is the path the
    shell itself knows it by, when it starts from a $PWD that goes by a link."""

    paths: tuple[str, ...]
    by_pwd: str | None = None

    def every_path(self) -> tuple[str, ...]:
        return self.paths if self.by_pwd is None else (*self.paths, self.by_pwd)

    def inside(self, target: str) -> "Folder":
        """The folder `git -C target` opens from this one, as the kernel reads it."""
        paths = tuple(dict.fromkeys(os.path.join(path, target) for path in self.paths))
        return Folder(paths, self.by_pwd and os.path.join(self.by_pwd, target))


@dataclass(frozen=True)
class GitStep:
    """One `git` segment: the subcommand, its arguments, and every directory it may run in."""

    directories: tuple[str, ...]
    subcommand: str
    arguments: tuple[str, ...]


@dataclass(frozen=True)
class Refspec:
    destination: str | None  # the branch updated; None: the current branch (HEAD, @)
    local: bool  # the name must also be a local branch (a refspec without a colon)


@dataclass(frozen=True)
class Push:
    remote: str | None
    refspecs: tuple[Refspec, ...]


@dataclass(frozen=True)
class ApiCall:
    """The words of a `gh api` call: its methods, endpoints and fields, each as often as given."""

    methods: tuple[str, ...]
    endpoints: tuple[str, ...]
    fields: tuple[str, ...]


@dataclass(frozen=True)
class Fetch:
    remote: str | None  # None: the default remote
    branches: tuple[str, ...]


def _past_deadline(_signum: int, _frame: object) -> NoReturn:
    raise DeadlineError


def _call(payload: Mapping[str, object]) -> Call:
    tool = payload.get("tool_name")
    if not isinstance(tool, str) or not tool:
        raise PayloadError("tool_name is missing")
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        raise PayloadError("tool_input is not an object")
    if tool != BASH:
        return Call(tool, None, "")
    command, cwd = tool_input.get("command"), payload.get("cwd")
    if not isinstance(command, str) or not command.strip():
        raise PayloadError("Bash without a command")
    if not isinstance(cwd, str) or not cwd:
        raise PayloadError("cwd is missing")
    return Call(tool, command, cwd)


def _is_home(word: str) -> bool:
    """`~` and `~/...` are the home directory; bash expands every other `~` form (`~-`, `~+`, `~N`,
    `~user`, `X=~/a`) to something the hook cannot know."""
    return word == "~" or (word.startswith("~/") and "~" not in word[1:])


def _split(text: str) -> list[str]:
    """The words of `text`, split like a shell does (quotes and backslashes resolved)."""
    splitter = shlex.shlex(text, posix=True, punctuation_chars=True)
    splitter.whitespace_split = True
    splitter.commenters = ""
    try:
        return list(splitter)
    except ValueError as exc:
        raise Unsupported(f"the command does not parse ({exc})") from None


def _hide_titles(command: str) -> str:
    """The command with each quoted title value (see TITLE_OPTION) swapped for TITLE_WORD, once its
    text is checked: Unsupported when it is empty or holds anything TITLE_CHARACTERS does not. Any
    other quote is left for the FORBIDDEN check, and whether TITLE_WORD sits in a `gh pr create`
    title option is checked where the words are parsed (`_check_gh`)."""

    def hide(found: re.Match[str]) -> str:
        text = found[2] if found[2] is not None else found[3]
        if not text:
            raise Unsupported("the --title text is empty")
        odd = next((char for char in text if not TITLE_CHARACTERS.fullmatch(char)), None)
        if odd is not None:
            raise Unread(f"{odd!r} is not allowed in a --title text of an approved command")
        return found[1] + TITLE_WORD

    return TITLE_OPTION.sub(hide, command)


def _hide_quotes(command: str) -> str:
    """The command with the inside of each pair of quotes in hidden characters (HIDE_QUOTED) and the
    quotes gone; Unsupported when it is empty or holds anything QUOTED_CHARACTERS does not. With no
    backslash and no `$` left outside, a shell pairs the quotes the same way; one without its pair
    is left for the FORBIDDEN check. Where a quote may stand is `_with_quotes`'s question."""

    def hide(found: re.Match[str]) -> str:
        text = found[1] if found[1] is not None else found[2]
        if not text:
            raise Unread("an empty pair of quotes is not allowed in an approved command")
        odd = next((char for char in text if not QUOTED_CHARACTERS.fullmatch(char)), None)
        if odd is not None:
            raise Unread(f"{odd!r} is not allowed in a quoted word of an approved command")
        return text.translate(HIDE_QUOTED)

    return QUOTED_PART.sub(hide, command)


def _tokens(command: str) -> list[str]:
    """The words of a command, for approving it: anything the hook cannot follow is Unsupported. A
    quoted part is still hidden in its word. (The guard reads a command with its own scanner,
    `_scan`.)"""
    for marker in (MERGED, TITLE_WORD, *HIDDEN.findall(command)):
        if marker in command:
            raise Unread(f"{marker!r} is not allowed in an automatically approved command")
    # The titles first: one that TITLE_OPTION sees inside other quotes leaves its TITLE_WORD there,
    # where no quoted word may hold it.
    text = MERGE_STDERR.sub(MERGED, _hide_quotes(_hide_titles(command)))
    found = FORBIDDEN.search(text.replace(MERGED, " ").replace(TITLE_WORD, " "))
    if found:
        raise Unread(f"{found[0]!r} is not allowed in an automatically approved command")
    words = _split(text)
    for word in words:
        if MERGED in word and word != MERGED:
            raise Unread("2>&1 is approved only as a word of its own")
        if TITLE_WORD in word and word not in (TITLE_WORD, f"--title={TITLE_WORD}"):
            raise Unread(TITLE_REASON)
        if "~" in word and not _is_home(word):
            raise Unread(f"{word} would be expanded by the shell, which the hook cannot follow")
    return words


def _is_operator(token: str) -> bool:
    """Whether the tokenizer meant `token` as a shell operator: a run of operator characters and
    nothing else. The empty word (`''`) and a quoted word that only starts with one (`"(a b)"`)
    are words."""
    return bool(token) and all(char in OPERATOR_CHARS for char in token)


def _joined(parts: Sequence[list[str]], breaks: Sequence[str]) -> list[Segment]:
    """The segments of the parts that are not empty, with the separators that stand between the
    parts. A `)` that closes no group counts as the end of one that holds all before it."""
    segments: list[Segment] = []
    opened: list[int] = []
    group: int | None = None
    for part, before, after in zip(parts, ["", *breaks], [*breaks, ""], strict=True):
        if part:
            segments.append(Segment(part, before, group))
            group = None
        if after == "(":
            opened.append(len(segments))
        elif after == ")":
            group = opened.pop() if opened else 0
    return segments


def _segments(tokens: Iterable[str]) -> list[Segment]:
    """The non-empty command segments. Parentheses only split: whatever bash would run is one of
    the segments, and an unbalanced pair is a syntax error that runs nothing. Any other operator is
    Unsupported."""
    parts: list[list[str]] = [[]]
    breaks: list[str] = []
    for token in tokens:
        if token in SEPARATORS or token in PARENS:
            breaks.append(token)
            parts.append([])
        elif _is_operator(token):
            raise Unread(f"the operator {token} is not approved automatically")
        else:
            parts[-1].append(token)
    for index, part in enumerate(parts):
        opens_after = index < len(breaks) and breaks[index] == "("
        closes_before = index > 0 and breaks[index - 1] == ")"
        if not part and not (opens_after or closes_before):
            raise Unread("the command has an empty part next to an operator")
    return _joined(parts, breaks)


def _first_argument(words: Sequence[str]) -> int | None:
    """Where the arguments start in a command that may have quoted ones; None for any other. Its
    name and subcommand are looked up as they stand, so a hidden character in them finds none."""
    if words[0] == "gh" and tuple(words[1:3]) in QUOTED_GH_COMMANDS:
        return 3
    if words[0] == "git":
        at = _git_subcommand_at(words[1:])
        if at is not None and words[1 + at] in READ_ONLY_OPTIONS:
            return at + 2
    return None


def _check_quoted_format(option: str) -> None:
    if not QUOTED_FORMAT.fullmatch(option.partition("=")[2]):
        raise Unsupported(
            f"{option} has a placeholder or a name that is not approved in quotes (a %G one runs"
            " gpg); approved are the built-in names, %H %h %T %t %P %p %D %d %s %f %b %B %n, and %a"
            " or %c with one of n e d D r t i I s h"
        )


def _check_filter(text: str) -> None:
    if JQ_ENVIRONMENT in text.casefold() or not JQ_FILTER.fullmatch(text):
        raise Unsupported(
            f"the --jq filter {text!r} is not approved: no env in any word (jq prints the"
            " environment), only .fields, strings, numbers, the punctuation . , : | ( ) [ ] { } -"
            " and the plain functions such as map, select, length and join"
        )


def _check_quoted_gh_word(previous: str, word: str) -> None:
    """A quoted word of `gh pr view` or `gh pr checks`, whose other options are free: it is the
    filter, or a plain name where gh reads no option and no filter."""
    if previous in JQ_OPTIONS:
        _check_filter(word)
    elif word.startswith(JQ_VALUE):
        _check_filter(word.removeprefix(JQ_VALUE))
    elif not QUOTED_GH_WORD.fullmatch(word) or (
        previous.startswith("-") and previous not in BEFORE_QUOTED_GH
    ):
        raise Unread(QUOTED_GH_REASON)


def _with_quotes(segment: Segment) -> Segment:
    """The segment with its quoted parts shown again: the words a shell makes, which the option
    lists then judge like any other. Unsupported for a quote that stands anywhere but in the
    arguments of the commands of QUOTE_REASON, and for what only a quoted word can say."""
    words = segment.words
    if not any(HIDDEN.search(word) for word in words):
        return segment
    start = _first_argument(words)
    if start is None or any(HIDDEN.search(word) for word in words[:start]):
        raise Unread(QUOTE_REASON)
    shown = [word.translate(SHOW_QUOTED) for word in words]
    for index in range(start, len(words)):
        if not HIDDEN.search(words[index]):
            continue
        if not PARTLY_QUOTED.fullmatch(words[index]):
            raise Unread(f"{shown[index]} holds more than plain characters outside the quotes")
        if words[:2] == ["gh", "pr"]:
            _check_quoted_gh_word(shown[index - 1], shown[index])
        elif shown[index].startswith(FORMAT_OPTIONS):
            _check_quoted_format(shown[index])
    return replace(segment, words=shown)


def _goes_by_process(path: str, folder: str = os.sep) -> bool:
    """Whether where `path`, read from `folder`, leads depends on the process that opens it, which
    is this hook here and another one when the command runs: it goes by a process's own link, or
    ends in /proc. Yes for what the walk cannot tell. An empty `path` is `folder` itself."""
    found = hook_support.sibling("path_walk").places(path, folder)
    return not found or any(place.by_process or place.in_proc for place in found)


def _checked_folder(word: str, folder: Folder) -> Folder:
    """`folder`, which the command names as `word`, once no path of it depends on the process."""
    if any(_goes_by_process("", path) for path in folder.every_path()):
        raise Unfollowed(
            f"where the folder {word} leads depends on the process that opens it (it goes by a"
            f" process's own link or ends in /proc), so the hook cannot check it: {OWN_PATH}"
        )
    return folder


def _start_folder(cwd: str) -> Folder:
    """The folder the call starts in. The shell names it by $PWD when that leads there too."""
    if not os.path.isabs(cwd):
        raise Unsupported(f"the call's folder {cwd} is not an absolute path: {OWN_PATH}")
    named = os.environ.get("PWD", "")
    by_pwd = None
    if named != cwd and os.path.isabs(named):
        with contextlib.suppress(OSError):
            by_pwd = named if os.path.samefile(named, cwd) else None
    start = Folder((cwd,), by_pwd)
    # A path with no link in it needs no walk, and neither does a command that stays there.
    if os.path.realpath(cwd) == cwd:
        return start
    try:
        return _checked_folder(cwd, start)
    except Unfollowed as exc:
        # Not about the form: the command does not name this folder, so no wording of it helps.
        raise Unsupported(str(exc)) from None


def _named_folder(word: str) -> str:
    """The word of a `cd` or a `git -C` as the shell hands it on; a `^` starts a pattern in zsh
    with EXTENDED_GLOB."""
    if "^" in word:
        raise Unfollowed(f"the shell may read {word} as a pattern: {OWN_PATH}")
    return os.path.expanduser(word)


def _after_cd(
    candidates: Collection[Folder],
    arguments: Sequence[str],
    known: dict[tuple[Folder, str], Folder],
) -> list[Folder]:
    """The folders a `cd` run in each of `candidates` leads to (the old ones are not among
    them: the caller decides whether a failed cd keeps them). `known` keeps where each folder and
    word led, for the next `cd` of the line."""
    if len(arguments) != 1 or arguments[0].startswith("-"):
        raise Unfollowed("cd is approved automatically only with one directory and no option")
    word = arguments[0]
    if DIRECTORY_STACK.fullmatch(word):
        raise Unfollowed(f"zsh reads cd {word} as an entry of its folder stack: {OWN_PATH}")
    target = _named_folder(word)
    if os.environ.get("CDPATH") and not SKIPS_CDPATH.match(target):
        raise Unfollowed(f"CDPATH is set, so cd {word} may lead to another folder: {OWN_PATH}")
    for folder in candidates:
        if (folder, word) not in known:
            known[folder, word] = _checked_folder(word, _moved(folder, target))
    return list(dict.fromkeys(known[folder, word] for folder in candidates))


def _moved(folder: Folder, target: str) -> Folder:
    """The folder a `cd` to `target` leads to. A symlink makes the shell's logical `..` differ from
    the filesystem's, so each path gives two."""
    paths: list[str] = []
    for path in folder.paths:
        joined = os.path.join(path, target)
        paths += [joined, os.path.normpath(joined)]
    by_pwd = folder.by_pwd and os.path.normpath(os.path.join(folder.by_pwd, target))
    # Where that is no folder, the shell falls back to the path as the kernel reads it.
    if by_pwd in paths or not (by_pwd and os.path.isdir(by_pwd)):
        by_pwd = None
    return Folder(tuple(dict.fromkeys(paths)), by_pwd)


def _repository(directory: str) -> str | None:
    """The repository of `directory`, the same for all its worktrees; None when git cannot say."""
    try:
        common = _git(directory, "rev-parse", "--git-common-dir")
    except Unsupported:
        return None
    return common and os.path.realpath(os.path.join(directory, common))


def _directories(folders: Iterable[Folder]) -> tuple[str, ...]:
    """Every directory to check for a command that may run in any of `folders`; Unsupported when
    the paths of one folder lead to more than one repository."""
    resolved = functools.cache(os.path.realpath)
    found: list[str] = []
    for folder in folders:
        found += folder.paths
        real = {resolved(path) for path in folder.paths}
        if folder.by_pwd is not None and resolved(folder.by_pwd) not in real:
            found.append(folder.by_pwd)
            real.add(resolved(folder.by_pwd))
        if len(real) == 1:
            continue
        repositories = {_repository(path) for path in real}
        if None in repositories or len(repositories) > 1:
            raise Unfollowed(
                f"{' and '.join(sorted(real))} are both readings of one folder (a .. after a link)"
                f" and not one repository: {OWN_PATH}"
            )
    return tuple(dict.fromkeys(found))


def _passing_over(any_folder: bool) -> contextlib.AbstractContextManager[None]:
    """Passes over a folder that the hook cannot follow, when any folder will do."""
    return contextlib.suppress(Unfollowed) if any_folder else contextlib.nullcontext()


def _git_step(
    words: Sequence[str], candidates: Iterable[Folder], *, any_folder: bool = False
) -> GitStep:
    """A `git` segment (the words after `git`) as a step; Unsupported when it is not a push or a
    read-only command. With `any_folder` a `-C` that cannot be followed is passed over."""
    arguments = list(words)
    folders = list(candidates)
    while arguments and arguments[0].startswith("-"):
        option = arguments.pop(0)
        if option == "-C" and arguments:
            word = arguments.pop(0)
            with _passing_over(any_folder):
                target = _named_folder(word)
                folders = [_checked_folder(word, folder.inside(target)) for folder in folders]
        elif option != "--no-pager":
            raise Unsupported(f"git option {option} is not approved automatically")
    subcommand = arguments[0] if arguments else ""
    if subcommand not in APPROVED_SUBCOMMANDS:
        raise Unsupported(f"git {subcommand} is not approved automatically")
    return GitStep(_directories(folders), subcommand, tuple(arguments[1:]))


def _without_merge(words: list[str]) -> tuple[list[str], bool]:
    """The words minus a trailing `2>&1`, and whether there was one; Unsupported when a `2>&1`
    comes anywhere else, or on a command that is not git or gh."""
    merged = words[-1] == MERGED
    body = words[:-1] if merged else words
    if not body or MERGED in body or (merged and body[0] not in PIPE_SOURCES):
        raise Unread("2>&1 is approved only as the last word of a git or gh command")
    return body, merged


def _trims(segment: Segment) -> bool:
    return segment.words[0] in TRIMMERS


def _only_reads(words: Sequence[str]) -> bool:
    """Whether these are the words of a git or gh command that reads; its options are checked apart."""
    if words[0] == "gh":
        return list(words[1:3]) in GH_READS
    return words[0] == "git" and _git_subcommand(words[1:]) in {"branch", *READ_ONLY_OPTIONS}


def _groups_only_read(segments: Sequence[Segment], first: int) -> bool:
    """Whether the source of a pipe at `first` only reads, and so does every command of each group
    that a later part of the pipe takes its text from. A `cd` there is no command that prints, and a
    `tail` or `head` in a pipe passes on what it gets."""
    starts = [each.group for each in segments[first + 1 :] if each.group is not None]
    return all(
        _only_reads(each.words) or each.words[0] == "cd" or (each.piped and _trims(each))
        for each in segments[min([first, *starts]) :]
    )


def _ends_in_trimmers(segments: Sequence[Segment], index: int) -> bool:
    """Whether the `tail` or `head` at `index` is the last part of a pipe from a git or gh segment,
    or one of the last two parts, one of each, of a pipe from one that only reads, or from a group
    of such ones (`_groups_only_read`)."""
    first = index
    while first and segments[first].piped and _trims(segments[first]):
        first -= 1
    trimmers = segments[first + 1 :]
    if segments[first].words[0] not in PIPE_SOURCES or len(trimmers) == 1:
        return segments[first].words[0] in PIPE_SOURCES
    names = [segment.words[0] for segment in trimmers if segment.piped]
    return (
        len(trimmers) == 2
        and sorted(names) == sorted(TRIMMERS)
        and _groups_only_read(segments, first)
    )


def _check_trim(segments: Sequence[Segment], index: int) -> None:
    """`tail` or `head` where `_ends_in_trimmers` lets it stand, with no option, -n N or -N."""
    words = segments[index].words
    if not _ends_in_trimmers(segments, index):
        raise Unsupported(f"{words[0]} is approved only as the last part of a pipe from git or gh")
    if not TRIM_OPTIONS.fullmatch(" ".join(words[1:])):
        raise Unsupported(f"{words[0]} is approved only with no option, -n <N> or -<N>")


def _temp_roots() -> list[str]:
    """The folders a body file may sit in: `/tmp` and `$TMPDIR` of the hook's environment, each
    after realpath. `tempfile.gettempdir()` is not asked: it writes a probe file and also reads
    TEMP and TMP. A `$TMPDIR` that is relative or depends on the process (`_goes_by_process`) has
    no fixed meaning, and one that is `/`, the home directory or any folder above it (after
    realpath) would make a temp dir of the home, so it is ignored."""
    home = os.path.realpath(Path.home())
    roots = [os.path.realpath(STANDARD_TEMP)]
    configured = os.environ.get("TMPDIR", "")
    if configured and os.path.isabs(configured):
        root = os.path.realpath(configured)
        above_home = os.path.commonpath([root, home]) == root  # or the home directory itself
        if not above_home and not _goes_by_process("", configured):
            roots.append(root)
    return list(dict.fromkeys(roots))


GIT_DIRECTORY = ".git"
INSIDE_GIT_DIRECTORY = "is inside a .git directory"
BY_PROCESS = (
    "goes by a process's own link or ends in /proc, so where it leads depends on the process that"
    f" opens it ({OWN_PATH})"
)


def _in_git_directory(path: str) -> bool:
    """Whether a path component of the resolved `path` is `.git` (any case: a case-insensitive
    file system reads `.GIT` as the same directory)."""
    return GIT_DIRECTORY in (part.casefold() for part in Path(path).parts)


def _temp_place_problem(value: str) -> str | None:
    """Why the absolute path `value` does not name a place in a temp dir, or None. No `..`, no step
    that depends on the process, and its realpath is inside a temp dir."""
    if ".." in value.split("/"):
        return "has a .. segment"
    if _goes_by_process(value):
        return BY_PROCESS
    real = os.path.realpath(value)
    if not any(os.path.commonpath([root, real]) == root for root in _temp_roots()):
        return "is not under the temp directory"
    return INSIDE_GIT_DIRECTORY if _in_git_directory(real) else None


def _temp_file_problem(value: str, cwd: str) -> str | None:
    """Why the absolute path `value` may not be a body file, or None. It is in a temp dir
    (`_temp_place_problem`); and now, at decision time, it is a regular file (a symlink is not one)
    with one hard link (a link to a file elsewhere would not be this file's own), owned by the user
    running the hook, that neither its group nor anyone else can write, and not one deny-secrets
    (`target_hit`) would block."""
    problem = _temp_place_problem(value)
    if problem:
        return problem
    try:
        info = os.lstat(value)
    except OSError:
        return "is not a file that exists"
    if not stat.S_ISREG(info.st_mode):
        return "is not a regular file"
    if info.st_nlink != 1:
        return "has more than one hard link"
    if info.st_uid != os.getuid():
        return "is not owned by the user running the hook"
    if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        return "can be written by its group or by others"
    if hook_support.sibling("deny_secrets").target_hit(value, cwd, Path.home()):
        return "names a file that holds secrets"
    return None


def _body_file_problem(
    value: str, cwd: str, directories: Sequence[str], temp_allowed: bool = False
) -> str | None:
    """Why `value` may not be read by a gh file option, or None. It is a relative path with no
    `..` that resolves inside `cwd` from every directory the command may run in, and that
    deny-secrets (`target_hit`, the check it makes of a Write or Edit target) would not block; or,
    when `temp_allowed` (a body file), an absolute path that `_temp_file_problem` accepts."""
    if not value or value in wrapper_commands.STDIN_PATHS:
        return "needs the path of a file (not stdin)"
    if temp_allowed and value.startswith("/"):
        return _temp_file_problem(value, cwd)
    if value.startswith(("/", "~")):
        return "is not a relative path"
    if ".." in value.split("/"):
        return "has a .. segment"
    root = os.path.realpath(cwd)
    guard = hook_support.sibling("deny_secrets")
    for directory in directories:
        if _goes_by_process(value, directory):
            return BY_PROCESS
        real = os.path.realpath(os.path.join(directory, value))
        if os.path.commonpath([root, real]) != root:
            return "leads outside the worktree"
        if _in_git_directory(os.path.relpath(real, root)):
            return INSIDE_GIT_DIRECTORY
        if guard.target_hit(value, directory, Path.home()):
            return "names a file that holds secrets"
    return None


def _check_file_option(name: str, value: str, cwd: str, directories: Sequence[str]) -> None:
    problem = _body_file_problem(value, cwd, directories, temp_allowed=name in TEMP_FILE_OPTIONS)
    if problem:
        raise Escalate(
            f"gh pr {name} {value!r} {problem}: write the file inside the worktree and pass its"
            " relative path, or for --body-file write it under /tmp or $TMPDIR and pass its"
            " absolute path (a regular file with one link that you own and no one else can write);"
            " a body is --body-file <path>"
        )


def _github_slug(url: str) -> str | None:
    """`owner/name` in lower case for a GitHub remote URL in one of the three forms
    `https://github.com/O/N(.git)`, the scp form (`<user>@github.com:O/N(.git)`) and the ssh form
    (`ssh://<user>@github.com/O/N(.git)`), where the user is `git` in both;
    None for any other text (another host, credentials, a port, a trailing path, a local path)."""
    found = GITHUB_REMOTE.fullmatch(url)
    if not found:
        return None
    name = found[2].removesuffix(".git")
    if not name.strip("."):
        return None
    return f"{found[1]}/{name}".casefold()


def _remote_slug(directory: str, remote: str) -> str | None:
    """The GitHub repository the remote `remote` of `directory` names, or None when there is no
    such remote or it is not a plain GitHub URL. Both the configured URL and the one git uses (after a
    URL rewrite, `insteadOf`) must name the same repository, and there must be one URL."""
    configured = _git(directory, "config", "--get-all", f"remote.{remote}.url")
    if not configured or len(configured.splitlines()) != 1:
        return None
    in_use = _git(directory, "remote", "get-url", remote)
    slug = _github_slug(configured)
    return slug if slug is not None and slug == _github_slug(in_use or "") else None


def _names_origin(value: str, directories: Sequence[str]) -> bool:
    """Whether `value` is `OWNER/NAME` naming the origin remote of every directory the command may
    run in (case aside). Escalate when a GIT_* variable in the environment can change what git
    reads."""
    if not REPO_VALUE.fullmatch(value):
        return False
    _refuse_git_environment()
    named = value.casefold()
    return all(_remote_slug(directory, DEFAULT_REMOTE) == named for directory in directories)


def _check_repo(value: str, directories: Sequence[str]) -> None:
    """`--repo`/`-R` is approved only as `OWNER/NAME` naming the origin remote of every directory
    the command may run in (case aside); anything else acts on another repository."""
    if not _names_origin(value, directories):
        raise Escalate(REPO_REASON)


def _check_long_option(
    option: str, pending: list[str], cwd: str, directories: Sequence[str]
) -> int:
    """One `--name[=value]` word, with its value taken from `pending` when it has none; 1 when it
    is `--title` with a quoted value, else 0."""
    name, equals, value = option.partition("=")
    if name in ("--web", "--editor"):
        raise Escalate(INTERACTIVE_REASON)
    if name == "--title":
        quoted = value == TITLE_WORD if equals else bool(pending) and pending[0] == TITLE_WORD
        if quoted and not equals:
            pending.pop(0)
        return int(quoted)
    if name == "--repo" or name in FILE_OPTIONS:
        file = value if equals else (pending.pop(0) if pending else "")
        if name == "--repo":
            _check_repo(file, directories)
        else:
            _check_file_option(name, file, cwd, directories)
    elif name in JQ_OPTIONS:
        _check_filter(value if equals else (pending.pop(0) if pending else ""))
    elif name in LONG_VALUED and not equals and pending and pending[0] in TITLE_OPTIONS:
        pending.pop(0)  # `--base --title`: gh reads `--title` as the base, so no title option here
    return 0


def _check_short_options(
    letters: str, pending: list[str], cwd: str, directories: Sequence[str]
) -> int:
    """The letters of one `-xyz` word, read the way gh's option parser does: a letter that takes a
    value ends the word, and the value is its rest or the next word. 1 when it is `-t` with a
    quoted title, else 0. `-R` is read only as a word of its own."""
    for position, letter in enumerate(letters):
        if letter == "R":
            if letters != "R":
                raise Escalate(REPO_REASON)
            _check_repo(pending.pop(0) if pending else "", directories)
            return 0
        if letter in "we":
            raise Escalate(INTERACTIVE_REASON)
        if letter in SHORT_VALUED:
            rest = letters[position + 1 :]
            # pflag drops one `=` after a short letter: `-F=path` has the value `path`.
            value = rest.removeprefix("=") if rest else (pending.pop(0) if pending else "")
            if letter in SHORT_FILE_OPTIONS:
                _check_file_option(f"-{letter}", value, cwd, directories)
            if f"-{letter}" in JQ_OPTIONS:
                _check_filter(value)
            return int(letter == "t" and not rest and value == TITLE_WORD)
    return 0


def _refuse_api(reason: str) -> NoReturn:
    raise Escalate(f"gh api {reason} (approved only as {API_SHAPE})")


def _parse_api(arguments: Sequence[str]) -> ApiCall:
    """The words of a `gh api` call. Only `-X` and `--method` with a separate value, `-F` and
    `--field` with a separate value, and one word that is not an option (the endpoint) are
    understood; any other option, in any spelling (`-XPATCH`, `--method=PATCH`), is refused."""
    methods: list[str] = []
    endpoints: list[str] = []
    fields: list[str] = []
    pending = list(arguments)
    while pending:
        word = pending.pop(0)
        if word in API_METHOD_OPTIONS:
            methods.append(pending.pop(0) if pending else "")
        elif word in API_FIELD_OPTIONS:
            fields.append(pending.pop(0) if pending else "")
        elif word.startswith("-"):
            _refuse_api(f"option {word} is not approved")
        else:
            endpoints.append(word)
    return ApiCall(tuple(methods), tuple(endpoints), tuple(fields))


def _check_api_field(field: str, cwd: str, directories: Sequence[str]) -> None:
    """The one field, `body=@<file>`, whose file passes the checks of a `gh pr` body file."""
    key, _, value = field.partition("=")
    if key != "body":
        _refuse_api(f"field {key or field!r} is not approved: the only field is body")
    if not value.startswith("@"):
        _refuse_api("field body must read a file, as body=@<file>")
    path = value.removeprefix("@")
    problem = _body_file_problem(path, cwd, directories, temp_allowed=True)
    if problem:
        raise Escalate(
            f"gh api -F body=@{path} {problem}: write the file inside the worktree and pass its"
            " relative path, or write it under /tmp or $TMPDIR and pass its absolute path (a"
            " regular file with one link that you own and no one else can write)"
        )


def _check_gh_api(arguments: Sequence[str], cwd: str, directories: Sequence[str]) -> None:
    """A `gh api` segment (the words after `gh api`): only a PATCH of one pull request of this
    repository's own origin remote that sets its body from a file (API_SHAPE). The field is
    `body` and no other (a base retarget stays with the GM)."""
    if any(TITLE_WORD in word for word in arguments):
        raise Unread(TITLE_REASON)
    call = _parse_api(arguments)
    if call.methods != ("PATCH",):
        _refuse_api("needs -X PATCH (or --method PATCH) exactly once")
    endpoint = API_ENDPOINT.fullmatch(call.endpoints[0]) if len(call.endpoints) == 1 else None
    if endpoint is None:
        _refuse_api(
            f"needs one endpoint, repos/<owner>/<repo>/pulls/<number>, not {call.endpoints}"
        )
    if len(call.fields) != 1:
        _refuse_api("needs exactly one field, body=@<file>")
    for name in API_ENVIRONMENT:
        if name in os.environ:
            raise Escalate(
                f"{name} is set in the environment, which moves gh to another host or config"
            )
    if not _names_origin(endpoint[1], directories):
        _refuse_api(f"{call.endpoints[0]} is not a pull request of this repository's own origin")
    _check_api_field(call.fields[0], cwd, directories)


def _refuse_run(reason: str) -> NoReturn:
    raise Escalate(f"{reason}; {RUN_FORMS}")


def _run_operands(command: str, arguments: Sequence[str], directories: Sequence[str]) -> list[str]:
    """The words of `gh run view` or `gh run list` that are neither an option nor its value, once
    every option is one of RUN_FLAGS or RUN_VALUED, spelled out in full with its value as the next
    word, or a `--repo` that passes the rule of gh pr."""
    operands: list[str] = []
    pending = list(arguments)
    while pending:
        word = pending.pop(0)
        name, equals, value = word.partition("=")
        if word == "-R" or name == "--repo":
            _check_repo(value if equals else (pending.pop(0) if pending else ""), directories)
        elif word in RUN_VALUED[command]:
            value = pending.pop(0) if pending else ""
            if not RUN_VALUED[command][word].fullmatch(value):
                _refuse_run(f"gh run {command} {word} {value!r} is not a plain value")
        elif not word.startswith("-"):
            operands.append(word)
        elif word not in RUN_FLAGS[command]:
            _refuse_run(f"gh run {command} option {word} is not approved automatically")
    return operands


def _check_gh_run(arguments: Sequence[str], directories: Sequence[str]) -> None:
    """A `gh run` segment (the words after `gh run`): only `view <id>` and `list`, which read."""
    if any(TITLE_WORD in word for word in arguments):
        raise Unread(TITLE_REASON)
    command = arguments[0] if arguments else ""
    if command == "rerun":
        raise Escalate(RERUN_REASON)
    if command not in RUN_FLAGS:
        _refuse_run(f"gh run {command}".rstrip() + " is not approved automatically")
    for name in ("GH_REPO", *API_ENVIRONMENT):
        if name in os.environ:
            _refuse_run(f"{name} is set in the environment, so gh may read another repository")
    operands = _run_operands(command, arguments[1:], directories)
    if command == "view" and not (len(operands) == 1 and RUN_ID.fullmatch(operands[0])):
        _refuse_run("gh run view needs one run id, in digits")
    if command == "list" and operands:
        _refuse_run(f"gh run list takes no {operands[0]!r}")


def _check_gh(arguments: Sequence[str], cwd: str, directories: Sequence[str]) -> None:
    """A `gh` segment (the words after `gh`): only `pr create`, `pr view` and `pr checks`, the
    PATCH of a pull request body (`_check_gh_api`), and reading a CI run (`_check_gh_run`). The
    shell metacharacters were refused with the whole text, but for a quoted title, which arrives
    here as TITLE_WORD: it must be the value of `--title` or `-t` of `pr create`, and nowhere
    else. Options are free but for `--repo`/`-R` (only this directory's origin), a browser or
    editor (`--web`, `--editor`), the filter of `--jq` and `-q` (`_check_filter`), and the file
    options (`--body-file`, `--template`, `--recover`, `-F`, `-T`), which read a file the PM can
    post."""
    if arguments[:1] == ["api"]:
        _check_gh_api(arguments[1:], cwd, directories)
        return
    if arguments[:1] == ["run"]:
        _check_gh_run(arguments[1:], directories)
        return
    if len(arguments) < 2 or arguments[0] != "pr" or arguments[1] not in GH_PR_COMMANDS:
        name = " ".join(["gh", *arguments[:2]])
        raise Escalate(f"{name} is not approved automatically")
    quoted_titles = sum(word.count(TITLE_WORD) for word in arguments)
    if quoted_titles and arguments[1] != "create":
        raise Unread(TITLE_REASON)
    pending = list(arguments[2:])
    consumed = 0
    while pending:
        option = pending.pop(0)
        if option == "--":
            break
        if option.startswith("--"):
            consumed += _check_long_option(option, pending, cwd, directories)
        elif option.startswith("-") and option != "-":
            consumed += _check_short_options(option[1:], pending, cwd, directories)
    if consumed != quoted_titles:
        raise Unread(TITLE_REASON)


def _chain_after(
    separator: str,
    possible: Collection[Folder],
    chained: Collection[Folder] | None,
    narrowing: bool,
) -> Collection[Folder] | None:
    """Where an `&&` segment runs, given the separator before the segment: the first segment and
    one after `;` run wherever any earlier one may have; `||` and `|` taint the list (None) until
    the next `;`; `&&` keeps the chain. Without `narrowing` (the command has a parenthesis, whose
    subshell's `cd` ends at its `)`) every segment runs wherever any earlier one may have."""
    if not narrowing:
        return None
    if separator in ("", ";"):
        return possible
    return None if separator in TAINTING else chained


def _is_merge(words: Sequence[str]) -> bool:
    return words[0] == "git" and _git_subcommand(words[1:]) == "merge"


def _refuse_company(segments: Sequence[Segment]) -> None:
    """A `gh run` command and a git merge are approved only as their own command, after any `cd`: a
    fetch before a merge may bring a tag that git then reads for `<remote>/<base>`, after the hook
    has looked. A final `tail` or `head`, or both, may follow a gh run, but not a merge, which a
    closed pipe could stop halfway."""
    commands = [segment.words for segment in segments if segment.words[0] != "cd"]
    if len(commands) > 1 and any(_is_merge(words) for words in commands):
        raise Escalate(f"git merge next to another command or a pipe is refused; {MERGE_FORMS}")
    commands = [words for words in commands if words[0] not in TRIMMERS]
    if len(commands) > 1 and any(words[:2] == ["gh", "run"] for words in commands):
        _refuse_run("gh run next to another command is not approved automatically")


def _plan(command: str, cwd: str) -> list[GitStep]:
    """The git steps of a command, read from its text (see `_steps`)."""
    tokens = _tokens(command)
    narrowing = not any(token in PARENS for token in tokens)
    segments = [_with_quotes(segment) for segment in _segments(tokens)]
    return _steps(segments, cwd, narrowing=narrowing)


def _steps(
    segments: Sequence[Segment], cwd: str, *, narrowing: bool, any_folder: bool = False
) -> list[GitStep]:
    """The git steps of a command made only of `cd`, gh pr segments, git segments and the last
    `| tail`/`| head`. Every cd and gh segment is checked here; the git steps are returned. With
    `any_folder`, for the kind of a refusal, a folder that the hook cannot follow is passed over: the
    command is judged in the one before it."""
    # Every folder a segment so far may have run in or moved to, once each, in order.
    possible = {_start_folder(cwd): None}
    # Where an `&&` segment runs; None once the list is tainted.
    chained: Collection[Folder] | None = possible
    known: dict[tuple[Folder, str], Folder] = {}
    steps: list[GitStep] = []
    for index, segment in enumerate(segments):
        chained = _chain_after(segment.after, possible, chained, narrowing)
        folders = possible if chained is None else chained
        words, _ = _without_merge(segment.words)
        if words[0] != "gh" and any(TITLE_WORD in word for word in words):
            raise Unread(TITLE_REASON)
        if words[0] in TRIMMERS and segment.piped:
            _check_trim(segments, index)
        elif segment.piped:
            raise Unsupported(f"a pipe into {words[0]} is not approved automatically")
        elif words[0] == "cd":
            moved = list(folders)
            with _passing_over(any_folder):
                moved = _after_cd(folders, words[1:], known)
            possible = possible | dict.fromkeys(moved)
            chained = None if chained is None else moved
        elif words[0] == "gh":
            _check_gh(words[1:], cwd, _directories(possible))
        elif words[0] == "git":
            steps.append(_git_step(words[1:], folders, any_folder=any_folder))
        elif ASSIGNMENT.match(words[0]):
            raise Unsupported(
                f"{words[0]} sets an environment variable for the command, which is not approved"
                " automatically (a GIT_* one changes where git reads config or runs programs)"
            )
        else:
            raise Unsupported(f"the command runs {words[0]}, not only git, gh pr and cd")
    if not segments:
        raise Unsupported("the command has no command")
    _refuse_company(segments)
    return steps


def _branch_name(ref: str) -> str:
    """The branch a destination names; Unsupported for tags, other refs and ambiguous names."""
    name = ref.removeprefix(HEADS)
    if not name or name.startswith(QUALIFIED_PREFIXES):
        raise Unsupported(f"pushing to {ref} is not approved automatically")
    return name


def _refspec(spec: str) -> Refspec:
    if spec.startswith("+"):
        raise Escalate(FORCE_REASON)
    if spec in CURRENT_BRANCH_NAMES:
        return Refspec(None, local=False)
    if ":" not in spec:
        return Refspec(_branch_name(spec), local=True)
    source, _, destination = spec.partition(":")
    if not source:
        raise Escalate(f"git push refspec {spec} (a delete) is not approved automatically")
    if not destination or ":" in destination or destination in CURRENT_BRANCH_NAMES:
        raise Unsupported(f"the refspec {spec} cannot be checked")
    return Refspec(_branch_name(destination), local=False)


def _refuse_option(option: str) -> None:
    if option in SAFE_OPTIONS or SAFE_SHORT_OPTIONS.fullmatch(option):
        return
    if (
        option in FORCE_OPTIONS
        or option.startswith(FORCE_WITH_LEASE_VALUE)
        or FORCE_SHORT_OPTIONS.fullmatch(option)
    ):
        raise Escalate(FORCE_REASON)
    raise Escalate(f"git push option {option} is not approved automatically")


def _refuse_protected(
    branches: Iterable[str], remote_default: str | None = None, action: str = "pushing to"
) -> None:
    protected = PROTECTED if remote_default is None else (*PROTECTED, remote_default.casefold())
    for branch in branches:
        if branch.casefold() in protected:
            raise Escalate(f"{action} {branch} (protected: {PROTECTED_LABEL})")


def _parse_push(arguments: Sequence[str]) -> Push:
    """The remote and refspecs of a push's arguments, after refusing options and force."""
    positional: list[str] = []
    options_ended = False
    for argument in arguments:
        if options_ended or argument == "-" or not argument.startswith("-"):
            positional.append(argument)
        elif argument == "--":
            options_ended = True
        else:
            _refuse_option(argument)
    if "tag" in positional[1:]:
        raise Escalate("git push tag <name> pushes a tag, not a branch")
    refspecs = tuple(_refspec(spec) for spec in positional[1:])
    named = (spec.destination for spec in refspecs if spec.destination is not None)
    _refuse_protected(named)
    return Push(positional[0] if positional else None, refspecs)


def _git(directory: str, *args: str) -> str | None:
    """Stdout of `git -C <directory> ...`; None when git exits 1 (config, rev-parse and
    symbolic-ref say "not found" that way). Unsupported when git is missing, slow or fails."""
    try:
        proc: subprocess.CompletedProcess[str] = hook_support.run_reaped(
            ["git", "-C", directory, *args], timeout=GIT_TIMEOUT
        )
    except subprocess.TimeoutExpired:
        raise Unsupported(f"git timed out after {GIT_TIMEOUT:g} s") from None
    except OSError as exc:
        raise Unsupported(f"cannot run git: {exc}") from None
    if proc.returncode == 1:
        return None
    if proc.returncode != 0:
        raise Unsupported(f"git cannot read the repository at {directory}")
    return proc.stdout.strip()


def _current_branch(directory: str) -> str:
    branch = _git(directory, "symbolic-ref", "--quiet", "--short", "HEAD")
    if not branch:
        raise Unsupported("HEAD is detached, so the current branch cannot be resolved")
    return _branch_name(branch)


def _default_branches(directory: str) -> list[str]:
    """The branches a push without refspecs updates: the current one and its upstream."""
    if _git(directory, "config", "--get", "push.default") not in SAFE_PUSH_DEFAULTS:
        raise Unsupported("push.default pushes more than the current branch")
    current = _current_branch(directory)
    upstream = _git(directory, "config", "--get", f"branch.{current}.merge")
    return [current, _branch_name(upstream)] if upstream else [current]


def _require_local_branch(directory: str, branch: str) -> None:
    if _git(directory, "rev-parse", "--verify", "--quiet", HEADS + branch) is None:
        raise Unsupported(f"{branch} is not a local branch")


def _updated_branches(directory: str, refspecs: Sequence[Refspec]) -> list[str]:
    if not refspecs:
        return _default_branches(directory)
    branches = []
    for spec in refspecs:
        if spec.destination is None:
            branches.append(_current_branch(directory))
            continue
        if spec.local:
            _require_local_branch(directory, spec.destination)
        branches.append(spec.destination)
    return branches


def _push_remote(directory: str) -> str:
    """The remote a bare `git push` uses, resolved as git does."""
    branch = _current_branch(directory)
    for key in (f"branch.{branch}.pushRemote", "remote.pushDefault", f"branch.{branch}.remote"):
        found = _git(directory, "config", "--get", key)
        if found:
            return found
    return DEFAULT_REMOTE


def _configured_remote(directory: str, name: str) -> str:
    """`name`, once it is known to be a configured remote of the repository at `directory`, and
    not also a remote group: git resolves `remotes.<name>` before a remote of that name, so the
    command would reach the group's other remotes, whose config nothing here checks."""
    if not REMOTE_NAME.fullmatch(name) or not _git(
        directory, "config", "--get", f"remote.{name}.url"
    ):
        raise Unsupported(f"{name} is not a configured remote")
    for key in ("url", "pushurl"):
        for url in (
            _git(directory, "config", "--get-all", f"remote.{name}.{key}") or ""
        ).splitlines():
            if not REMOTE_URL.fullmatch(url):
                raise Unsupported(
                    f"remote.{name}.{key} is not an https://, ssh://, git:// or user@host:path URL"
                )
    if _git(directory, "config", "--get", f"remotes.{name}") is not None:
        raise Unsupported(
            f"remotes.{name} makes {name} a remote group, which reaches remotes that are not checked"
        )
    return name


def _check_remote(directory: str, remote: str | None) -> str:
    """The name of the remote the push goes to, once it is known to be a configured one."""
    return _configured_remote(directory, _push_remote(directory) if remote is None else remote)


def _remote_default(directory: str, remote: str) -> str | None:
    """The default branch of `remote` as the clone last recorded it (refs/remotes/<remote>/HEAD,
    set by clone or `git remote set-head`): a local read, with no network. None when not recorded."""
    ref = _git(directory, "symbolic-ref", "--quiet", f"refs/remotes/{remote}/HEAD")
    prefix = f"refs/remotes/{remote}/"
    return ref[len(prefix) :] if ref and ref.startswith(prefix) else None


def _check_configuration(directory: str) -> None:
    if _git(directory, "config", "--get-regexp", REDIRECTING_CONFIG):
        raise Unsupported(
            "configured push targets, mirrors or URL rewrites change where a push goes"
        )
    for key in WIDENING_BOOLEANS:
        if _git(directory, "config", "--type=bool", "--get", key) == "true":
            raise Unsupported(f"{key} is on, which pushes more than the command says")
    recurse = _git(directory, "config", "--get", "push.recurseSubmodules")
    if recurse is not None and recurse.lower() not in SUBMODULE_RECURSE_OFF:
        raise Unsupported("push.recurseSubmodules pushes more than the command says")


def _check_in(directory: str, push: Push) -> None:
    remote = _check_remote(directory, push.remote)
    _check_configuration(directory)
    _refuse_protected(
        _updated_branches(directory, push.refspecs), _remote_default(directory, remote)
    )


def _refuse_git_environment() -> None:
    for name in sorted(os.environ):
        if name.startswith("GIT_") and name not in HARMLESS_GIT_VARIABLES:
            raise Escalate(f"{name} is set in the environment, which can change what git does")


def _check_push(step: GitStep) -> None:
    push = _parse_push(step.arguments)
    for directory in step.directories:
        _check_in(directory, push)


def _check_fetch_branch(name: str) -> None:
    if (
        not FETCH_BRANCH.fullmatch(name)
        or name == "tag"
        or name.startswith(QUALIFIED_PREFIXES)
        or ".." in name
        or "//" in name
        or name.endswith(("/", "."))
    ):
        raise Escalate(
            f"git fetch {name} is not a plain branch name (no refspec, +, *, refs/, tag or"
            " leading -)"
        )


def _parse_fetch(arguments: Sequence[str]) -> Fetch:
    """The remote and branches of a fetch's arguments, after refusing every option but -q and
    --quiet, a remote that is a URL or a path, and a branch that is not a plain name."""
    positional: list[str] = []
    for argument in arguments:
        if argument in FETCH_QUIET:
            continue
        if argument.startswith("-"):
            raise Escalate(
                f"git fetch option {argument} is not approved automatically (only -q or --quiet)"
            )
        positional.append(argument)
    remote = positional[0] if positional else None
    # `:` and `@` cover `://`, `user@host` and `host:path`.
    if remote is not None and (":" in remote or "@" in remote or remote.startswith("/")):
        raise Escalate(f"git fetch {remote} names a URL or a path, not a configured remote")
    branches = tuple(positional[1:])
    for branch in branches:
        _check_fetch_branch(branch)
    return Fetch(remote, branches)


def _fetch_remote(directory: str) -> str:
    """The remote a `git fetch` with no remote uses, resolved as git does: the current branch's
    own remote, else origin."""
    branch = _git(directory, "symbolic-ref", "--quiet", "--short", "HEAD")
    found = _git(directory, "config", "--get", f"branch.{branch}.remote") if branch else None
    return found or DEFAULT_REMOTE


def _remote_settings(directory: str, remote: str) -> dict[str, list[str]]:
    """The effective `remote.<remote>.*` config: each variable (lower case, as git prints it) and
    its values."""
    settings: dict[str, list[str]] = {}
    prefix = f"remote.{remote}."
    for line in (_git(directory, "config", "--get-regexp", r"^remote\.") or "").splitlines():
        key, _, value = line.partition(" ")
        if key.startswith(prefix):
            settings.setdefault(key[len(prefix) :], []).append(value)
    return settings


def _check_fetch_refspecs(remote: str, refspecs: Iterable[str]) -> None:
    """Every fetch refspec must write under `refs/remotes/<remote>/`, and only there."""
    inside = f"refs/remotes/{remote}/"
    for spec in refspecs:
        destination = spec.removeprefix("+").partition(":")[2]
        if (
            not destination.startswith(inside)
            or ":" in destination
            or ".." in destination.split("/")
        ):
            raise Escalate(f"remote.{remote}.fetch {spec} writes outside {inside}")


def _check_url_rewrites(directory: str, remote: str) -> None:
    """A `url.<base>.insteadOf` or `pushInsteadOf` that applies to the remote makes the URL git
    uses differ from the configured one: the first for the fetch URL, the second for the push URL."""
    configured = _git(directory, "config", "--get-all", f"remote.{remote}.url") or ""
    pushed = _git(directory, "config", "--get-all", f"remote.{remote}.pushurl") or configured
    if _git(directory, "remote", "get-url", "--all", remote) != configured:
        raise Escalate(f"a url.<base>.insteadOf rewrites the URL of remote {remote}")
    if _git(directory, "remote", "get-url", "--push", "--all", remote) != pushed:
        raise Escalate(f"a url.<base>.pushInsteadOf rewrites the push URL of remote {remote}")


def _has_gitmodules(directory: str) -> bool:
    """Whether the top level of the worktree `directory` is in holds a `.gitmodules` file."""
    top = _git(directory, "rev-parse", "--show-toplevel")
    return bool(top) and os.path.isfile(os.path.join(top or "", ".gitmodules"))


def _check_fetch_remote(directory: str, remote: str) -> None:
    """The remote's own config: nothing that changes what a fetch of it does or where it writes."""
    settings = _remote_settings(directory, remote)
    changing = sorted(FETCH_REMOTE_VARIABLES & settings.keys())
    if changing:
        raise Escalate(f"remote.{remote}.{changing[0]} is set, which changes what a fetch does")
    _check_fetch_refspecs(remote, settings.get("fetch", []))
    _check_url_rewrites(directory, remote)


def _check_fetch_configuration(directory: str, remote: str) -> None:
    _check_fetch_remote(directory, remote)
    for key in FETCH_WIDENING_BOOLEANS:
        if _git(directory, "config", "--type=bool", "--get", key) == "true":
            raise Escalate(f"{key} is on, which fetches more than the command says")
    for key in FETCH_PROGRAM_KEYS:
        if _git(directory, "config", "--get", key) is not None:
            raise Escalate(f"{key} is set, which runs a program the command does not show")
    recurse = _git(directory, "config", "--get", "fetch.recurseSubmodules")
    if recurse is not None and recurse.lower() not in SUBMODULE_RECURSE_OFF:
        raise Escalate("fetch.recurseSubmodules fetches more than the command says")
    # Unset, git fetches submodules on demand (fetch.recurseSubmodules, then submodule.recurse), so
    # a worktree with submodules needs one of them set to false.
    if (
        recurse is None
        and _has_gitmodules(directory)
        and _git(directory, "config", "--type=bool", "--get", "submodule.recurse") != "false"
    ):
        raise Escalate(
            "the worktree has a .gitmodules file, and git fetches submodules on demand unless"
            " fetch.recurseSubmodules or submodule.recurse is set to false"
        )


def _check_fetch(step: GitStep) -> None:
    fetch = _parse_fetch(step.arguments)
    for directory in step.directories:
        name = fetch.remote if fetch.remote is not None else _fetch_remote(directory)
        _check_fetch_configuration(directory, _configured_remote(directory, name))


def _parse_merge(arguments: Sequence[str]) -> tuple[str, str] | None:
    """The remote and the base of `--no-edit <remote>/<base>`, or None for `--abort`; any other
    arguments are refused."""
    words = list(arguments)
    if words == ["--abort"]:
        return None
    if len(words) == 2 and words[0] == "--no-edit" and not words[1].startswith("-"):
        remote, _, base = words[1].partition("/")
        if remote and base:
            return remote, base
    given = " ".join(words) or "no argument"
    raise Escalate(f"git merge is not approved automatically with {given}")


def _listed_base_merges() -> frozenset[tuple[str, str]]:
    """The (repository in lower case, base) pairs the user listed in coven's config; Escalate when
    the config cannot be used or has no guard."""
    config = hook_support.sibling("guard_config")
    try:
        entries, latch = config.read_base_merges()
    except (config.ConfigError, RuntimeError) as exc:  # RuntimeError: no home folder
        raise Escalate(f"coven's config cannot be used ({exc})") from None
    if not latch:
        raise Escalate('coven\'s config has no "guard": "required"')
    pairs = (entry.partition(":") for entry in entries)
    return frozenset((slug.casefold(), base) for slug, _, base in pairs)


def _merge_in_progress(directory: str) -> bool:
    """Whether a merge waits for its commit in the worktree `directory` is in; Escalate when it is
    in none (a bare repository, a `.git` folder)."""
    found = _git(directory, "rev-parse", "--is-inside-work-tree", "--git-path", "MERGE_HEAD") or ""
    inside, _, marker = found.partition("\n")
    if inside != "true":
        raise Escalate(f"{directory} is not a worktree")
    return os.path.lexists(os.path.join(directory, marker))


def _remote_defaults(directory: str) -> Iterable[str]:
    """Read all recorded defaults together. Git omits dangling symbolic refs from for-each-ref,
    so ask symbolic-ref about configured remotes missing from the result."""
    heads = _git(directory, "for-each-ref", "--format=%(refname) %(symref)", "refs/remotes/**/HEAD")
    remotes = _git(directory, "remote")
    if heads is None or remotes is None:
        raise Unsupported("git cannot read the remote default branches")
    missing = set(remotes.splitlines())
    for line in heads.splitlines():
        ref, _, target = line.partition(" ")
        prefix = ref.removesuffix("HEAD")
        if target.startswith(prefix):
            missing.discard(prefix.removeprefix("refs/remotes/").removesuffix("/"))
            yield target.removeprefix(prefix)
    for remote in sorted(missing):
        default = _remote_default(directory, remote)
        if default is not None:
            yield default


def _own_branch(directory: str, bases: Collection[str]) -> str:
    """The local branch, unless protected, a listed base or any remote's recorded default."""
    branch = _current_branch(directory)
    _require_local_branch(directory, branch)
    _refuse_protected([branch], action="merging into")
    for default in _remote_defaults(directory):
        _refuse_protected([branch], default, action="merging into")
    if branch.casefold() in (base.casefold() for base in bases):
        raise Escalate(f"the current branch {branch} is the base itself")
    return branch


def _check_merge_configuration(directory: str, branch: str) -> None:
    keys = _git(directory, "config", "--name-only", "--get-regexp", MERGE_CONFIG) or ""
    for key in keys.splitlines():
        if not key.startswith("branch.") or key == f"branch.{branch}.mergeoptions":
            raise Escalate(f"{key} is set, which changes what a merge does")


def _check_merged_name(directory: str, remote: str, base: str) -> None:
    """`<remote>/<base>` must be the remote's branch to git and nothing else. Git itself is asked:
    it prints the one ref it reads the name as (a symbolic ref's target), and nothing when several
    match (a tag, a local branch, `refs/<remote>/<base>` or a file of that name in .git, all of
    which it would pick first)."""
    name = f"{remote}/{base}"
    ref = _git(directory, "rev-parse", "--verify", "--quiet", "--symbolic-full-name", name)
    if ref is None:
        raise Escalate(f"{name} is not known here: run git fetch {remote} {base} first, on its own")
    if ref != f"refs/remotes/{name}":
        raise Escalate(
            f"git reads {name} as another ref ({ref or 'several have that name'}), not only as the"
            " remote's branch"
        )


def _check_base_merge(
    directory: str, remote: str, base: str, listed: Collection[tuple[str, str]]
) -> None:
    if _merge_in_progress(directory):
        raise Escalate(
            "a merge is already in progress: solve it and finish with a plain git commit, or back"
            " out with git merge --abort"
        )
    _check_fetch_remote(directory, _configured_remote(directory, remote))
    slug = _remote_slug(directory, remote)
    if slug is None:
        raise Escalate(f"the URL of remote {remote} is not one GitHub repository")
    if (slug, base) not in listed:
        raise Escalate(f"{slug}:{base} is not listed in pm_base_merge of coven's config")
    bases = {name for repo, name in listed if repo == slug}
    _check_merge_configuration(directory, _own_branch(directory, bases))
    _check_merged_name(directory, remote, base)


def _check_merge_abort(directory: str, listed: Collection[tuple[str, str]]) -> None:
    """`--abort` names no remote: one of the repository's remotes must be a listed repo."""
    _merge_in_progress(directory)  # for its worktree check: with no merge, git says so itself
    bases: set[str] = set()
    for line in (_git(directory, "config", "--get-regexp", REMOTE_URL_KEYS) or "").splitlines():
        slug = _github_slug(line.partition(" ")[2])
        bases.update(base for repo, base in listed if repo == slug)
    if not bases:
        raise Escalate("no remote of this repository is listed in pm_base_merge of coven's config")
    _own_branch(directory, bases)


def _check_merge(step: GitStep) -> None:
    """Any refusal names the two approved forms."""
    try:
        _refuse_git_environment()
        source = _parse_merge(step.arguments)
        listed = _listed_base_merges()
        for directory in step.directories:
            if source is None:
                _check_merge_abort(directory, listed)
            else:
                _check_base_merge(directory, *source, listed)
    except (Escalate, Unsupported) as exc:
        raise Escalate(f"{exc}; {MERGE_FORMS}") from None


def _options_before_paths(arguments: Sequence[str]) -> Iterable[str]:
    """The options of a command's arguments: what starts with `-` before a `--`."""
    for argument in arguments:
        if argument == "--":
            return
        if argument.startswith("-") and argument != "-":
            yield argument


def _check_branch_listing(arguments: Sequence[str]) -> None:
    """`git branch` may only list: its flags, and a ref after --contains or --merged. A bare word
    would create a branch (or be a pattern, for --list): both are refused."""
    pending: str | None = None
    for argument in arguments:
        if pending is not None and not argument.startswith("-"):
            pending = None
        elif argument in BRANCH_REF_OPTIONS:
            if pending is not None:
                raise Escalate(f"git branch {pending} needs a ref")
            pending = argument
        elif BRANCH_FLAGS.fullmatch(argument):
            if pending is not None:
                raise Escalate(f"git branch {pending} needs a ref")
        elif argument.startswith("-"):
            raise Escalate(f"git branch option {argument} is not approved automatically")
        else:
            raise Escalate(f"git branch argument {argument} is not approved automatically")
    if pending is not None:
        raise Escalate(f"git branch {pending} needs a ref")


def _check_read_only(step: GitStep) -> None:
    if step.subcommand == "branch":
        _check_branch_listing(step.arguments)
        return
    allowed = READ_ONLY_OPTIONS[step.subcommand]
    for option in _options_before_paths(step.arguments):
        if not allowed.fullmatch(option):
            raise Escalate(f"git {step.subcommand} option {option} is not approved automatically")
        if option.startswith(FORMAT_OPTIONS) and SIGNATURE_PLACEHOLDER in option:
            raise Escalate(f"{option} has a {SIGNATURE_PLACEHOLDER} placeholder, which runs gpg")


def _check_step(step: GitStep) -> None:
    if step.subcommand == "merge":
        _check_merge(step)
        return
    _refuse_git_environment()
    if step.subcommand == "push":
        _check_push(step)
    elif step.subcommand == "fetch":
        _check_fetch(step)
    else:
        _check_read_only(step)


def _approved_forms(command: str) -> str:
    if HOLDS_PUSH.search(command):
        return SPLIT
    if HOLDS_GH_PR.search(command):
        return GH_HINT
    if HOLDS_GH_RUN.search(command):
        return RUN_FORMS + "."
    if HOLDS_MERGE.search(command):
        return MERGE_FORMS + "."
    return ""


def _with_kind(message: str, cause: str | None = None) -> str:
    """The refusal with its last sentence: whether it is about the action or about the form."""
    told: str = hook_support.with_kind(message, cause)
    return told


def _check_target(redirect: str, target: "Token", *, moved: bool) -> None:
    """Unsupported when a redirect may write to, or read, a place that another hook protects. A
    relative file counts as plain only in a text that changes no folder (`moved`)."""
    if target.kind is TokenKind.WORD and not target.quoted:
        if redirect in {">&", "<&"} and PLAIN_DESCRIPTOR.fullmatch(target.text):
            return
        plain = PLAIN_FILE.fullmatch(target.text)
        if target.text == os.devnull or (plain and (plain["temp"] or not moved)):
            return
    raise Unsupported("a redirect to a place that may be protected")


def _check_targets(tokens: Sequence["Token"]) -> None:
    """`_check_target` for each redirect of a scanned text."""
    moved = any(token.kind is TokenKind.WORD and token.text == "cd" for token in tokens)
    for token, target in itertools.pairwise(tokens):
        if token.kind is TokenKind.REDIRECT:
            _check_target(token.text, target, moved=moved)


def _plain_words(tokens: Sequence["Token"]) -> list[str]:
    """The words a shell makes of one command, with no redirect and each plain parameter read as a
    stand-in; Unsupported when there is more to it, as for a parameter in an option. A format meets
    the list of the quoted ones. The `--` of a gh command is left out, so that every word after it is
    judged as an option too."""
    commands = _simple_commands(tokens)
    if len(commands) != 1 or commands[0].heredocs or not commands[0].words:
        raise Unsupported("not one plain command")
    words: list[str] = []
    for word in commands[0].words:
        folder = words[:1] == ["cd"] or (words[:1] == ["git"] and words[-1] == "-C")
        if folder and PLAIN_PARAMETER.search(word):
            words.append(FOLDER_STAND_IN)
        elif word.startswith("-") and "$" in word:
            raise Unsupported("an option of unknown value")
        else:
            words.append(PLAIN_PARAMETER.sub(STAND_IN, word))
    if any("$" in word for word in words):
        raise Unsupported("a word of unknown value")
    for word in words:
        if word.startswith(FORMAT_OPTIONS):
            _check_quoted_format(word)
    return [word for word in words if word != "--"] if words[0] == "gh" else words


def _plain_segments(command: str) -> list[Segment]:
    """The commands of a text in the very words a shell makes of them (`_plain_words`), whatever the
    quotes, backslashes and line ends in it. Unsupported for a text that runs another one, whose
    words only the shell can tell, or that has a redirect to any but a plain file
    (`_check_targets`)."""
    scanned = _scan(command)
    bare = PLAIN_PARAMETER.sub("", QUOTED_TEXT.sub("", command))
    if scanned.substitutions or scanned.arithmetic or REMADE_TEXT.search(bare):
        raise Unsupported("a word of unknown value")
    if any(mark in command for mark in (MERGED, TITLE_WORD)):
        raise Unsupported("a character the hook marks words with")
    tokens = [*scanned.tokens, Token(TokenKind.SEPARATOR, ";")]
    _check_targets(tokens)
    parts: list[list[str]] = []
    breaks: list[str] = []
    part: list[Token] = []
    for token in tokens:
        if token.kind is not TokenKind.SEPARATOR:
            part.append(token)
            continue
        separator = SAME_SEPARATORS.get(token.text, token.text)
        if separator not in SEPARATORS | PARENS:
            raise Unsupported(f"the operator {token.text}")
        if part or separator != ";":  # a line end after `&&` goes on with the list
            parts.append(_plain_words(part) if part else [])
            breaks.append(separator)
        part = []
    return _joined(parts, breaks[:-1]) if parts else []


def _approved_when_plain(command: str, cwd: str) -> bool:
    """Whether the hook approves what the text does once it is written plainly, in a folder that it
    can follow: the same checks, on the words a shell makes of it."""
    try:
        segments = _plain_segments(command)
        narrowing = not any(segment.after in PARENS for segment in segments)
        for step in _steps(segments, cwd, narrowing=narrowing, any_folder=True):
            _check_step(step)
    except (Escalate, Unsupported):
        return False
    return True


def _unsupported(command: str, reason: Unsupported) -> Refusal:
    """The refusal of a command the hook cannot read or check, with the forms it does approve."""
    if _mentions_pull(command):
        return Refusal(ESCALATE.format(reason=PULL_REASON))
    forms = _approved_forms(command)
    shows_a_way = bool(forms) or reason.cause == FOLDER
    return Refusal(
        f"{ESCALATE.format(reason=reason)} {forms}".rstrip(), reason.cause if shows_a_way else None
    )


def _preview(command: str) -> str:
    """Name a command without copying a long argument or letting a cd hide the command."""
    directory, _, part = command.rpartition(" && ")
    if len(directory) > 24:
        command = f"{directory[:21]}... && {part}"
    return f"`{command if len(command) <= 60 else command[:57] + '...'}`"


def _mixed_refusal(command: str, cwd: str) -> str | None:
    """Only for a readable mix. Recheck each guarded command in its directory, with its exact
    quotes and redirects. A lone command with its cd prefix cannot itself be a mix. The refusal is
    about the form when every guarded command was judged and may run on its own; of the others it
    only says that this hook does not judge them. Else each refused one is about the action,
    whatever its cause: it stands last, with its own sentence."""
    try:
        plain, guarded = _separate_commands(_scan(command))
    except Unsupported:
        return None
    if not plain or not guarded:
        return None
    names = ", ".join(_preview(part) for part in plain[:MOST_NAMED])
    if len(plain) > MOST_NAMED:
        names += f" and {len(plain) - MOST_NAMED} more"
    allowed = [f"{PREFIX} Nothing on this line ran. This hook does not judge {names}."]
    refused = []
    for part in guarded[:MOST_NAMED]:
        refusal = _refusal(part, cwd)
        if refusal is None:
            allowed.append(
                f"You may run {_preview(part)} on its own, under the same conditions."
                f" {_approved_forms(part)}".rstrip()
            )
        else:
            reason = refusal.message.removeprefix(f"{PREFIX} {DENIED} Why: ")
            refused.append(
                _with_kind(f"Refused {_preview(part)}. {reason} It is a QUESTION or a PROD-STEP.")
            )
    if not refused:
        return _with_kind(" ".join(allowed), MIXED if len(guarded) <= MOST_NAMED else None)
    return " ".join(allowed + refused)


def _refusal(command: str, cwd: str) -> Refusal | None:
    """Why the whole of a command is refused; None to approve it."""
    try:
        for step in _plan(command, cwd):
            _check_step(step)
    except Escalate as exc:
        return Refusal(ESCALATE.format(reason=exc))
    except Unsupported as exc:
        return _unsupported(command, exc)
    return None


def decide(call: Call) -> str | None:
    """None to approve the call, else the message that refuses it."""
    if call.command is None:
        return _with_kind(ESCALATE.format(reason=f"{call.tool} asks for permission"))
    refusal = _refusal(call.command, call.cwd)
    if refusal is None:
        return None
    mixed = _mixed_refusal(call.command, call.cwd)
    if mixed:
        return mixed
    message, cause = refusal
    about_the_form = cause is not None and _approved_when_plain(call.command, call.cwd)
    return _with_kind(message, cause if about_the_form else None)


def _git_subcommand_at(arguments: Sequence[str]) -> int | None:
    """Where the subcommand stands in the words after `git`: the first that is not a global option
    or its value."""
    words = enumerate(arguments)
    for index, word in words:
        if word in GIT_VALUED_OPTIONS:
            next(words, None)
        elif not word.startswith("-"):
            return index
    return None


def _git_subcommand(arguments: Sequence[str]) -> str:
    index = _git_subcommand_at(arguments)
    return "" if index is None else arguments[index]


class TokenKind(Enum):
    WORD = auto()
    SEPARATOR = auto()  # `;`, `&`, `&&`, `||`, a pipe, `;;`, `;&`, `;;&`, `(`, `)` or a newline
    REDIRECT = auto()


@dataclass
class Heredoc:
    """A heredoc: its delimiter as the shell reads it, whether any part of that was quoted (then
    the body is not expanded), whether it is `<<-` (leading tabs dropped), and the body, read
    once its line ends."""

    delimiter: str
    quoted: bool
    strip_tabs: bool
    body: str = ""


@dataclass(frozen=True)
class Token:
    """A word (its text with the quotes removed; a substitution in it stays as written), or an
    operator. Only unquoted text forms an operator, so a quoted `;` or `>` is a word, and only an
    unquoted word can be a reserved word (`"}"` and `\\}` are commands). A heredoc operator carries
    its heredoc, delimiter and body."""

    kind: TokenKind
    text: str
    heredoc: Heredoc | None = None
    quoted: bool = False  # any part of the word was quoted
    offset: int = 0  # start of a separator in Scanned.source, to recheck the original command
    files: tuple[int, ...] = ()  # where in Scanned.source the inside of each `<(` or `=(` starts

    def is_reserved(self, words: Collection[str]) -> bool:
        """Whether the token is an unquoted word among `words`."""
        return self.kind is TokenKind.WORD and not self.quoted and self.text in words


@dataclass(frozen=True)
class Scanned:
    """A command as the guard reads it: its text, its tokens, the scanned text of every command
    and process substitution in it (in a heredoc body too), the text of each `$((...))`, and
    whether it is the inside of a `>(`, which reads what a command around it writes."""

    source: str
    tokens: list[Token]
    substitutions: list["Scanned"]
    arithmetic: list[str]
    reads_output: bool = False


def _operator_at(text: str, pos: int) -> str:
    """The longest shell operator at `pos`, where an operator character is. Unsupported when the
    operator goes on after a cut (`<`, a backslash and a line end, `<`)."""
    for size, operators in zip((3, 2, 1), SCAN_OPERATORS, strict=True):
        candidate = text[pos : pos + size]
        if candidate in operators:
            cut = AFTER_CUT_LINES.match(text, pos + size)
            if cut and candidate + cut[1] in LONGER_OPERATORS:
                raise Unsupported("an operator is cut over two lines")
            return candidate
    raise Unsupported(f"no operator at {pos}")


class _Scanner:
    """Reads shell text the way bash splits it, for the guard: one pass over `text` from `start`,
    no regex backtracking. See `_scan`."""

    def __init__(self, text: str, depth: int, start: int = 0) -> None:
        if depth > MAX_NESTING:
            raise Unsupported(f"the command nests more than {MAX_NESTING} levels")
        self.text = text
        self.depth = depth
        self.start = start
        self.pos = start
        self.tokens: list[Token] = []
        self.starts: dict[int, bool] = {}  # whether a word at each token index starts a command
        self.substitutions: list[Scanned] = []
        self.arithmetic: list[str] = []
        self.pending: list[Heredoc] = []  # heredocs whose body starts after the next newline
        self.parens = 0
        self.cases = 0  # `case` commands open: a `)` in one ends a pattern, not the `$(`
        self.braces = 0  # `${` open inside the one being read
        self.files: list[int] = []  # Token.files of the word being read

    def scan(self, closing: bool = False) -> Scanned:
        """The tokens to the end of the text or, when `closing`, to the `)` that closes the `$(`,
        `<(` or `>(` this scanner reads the inside of."""
        text = self.text
        while self.pos < len(text):
            char = text[self.pos]
            if char in BLANKS:
                self.pos += 1
            elif text.startswith("\\\n", self.pos):
                self.pos += 2
            elif char == "#":
                end = text.find("\n", self.pos)
                self.pos = len(text) if end == -1 else end
            elif char == "\n":
                self._newline()
            elif closing and char == ")" and not self.parens and not self.cases:
                return self._closed()
            elif char in OPERATOR_CHARS and not self._at_process_substitution():
                self._operator()
            else:
                self._word()
        if closing:
            raise Unsupported("a $(, <( or >( is not closed")
        if self.pending:
            raise Unsupported("a heredoc has no end")
        return self._result(self.pos)

    def expansions(self) -> None:
        """Reads the text as an unquoted heredoc body: quotes are plain characters, and only the
        substitutions and `${...}` are found."""
        text = self.text
        while self.pos < len(text):
            run = BODY_RUN.match(text, self.pos)
            if run:
                self.pos = run.end()
            elif text[self.pos] == "\\":
                self.pos += 2
            elif text[self.pos] == "$":
                self._dollar(in_double=True)
            else:
                self._backtick(in_double=False)

    def _result(self, end: int) -> Scanned:
        source = self.text[self.start : end]
        return Scanned(source, self.tokens, self.substitutions, self.arithmetic)

    def _closed(self) -> Scanned:
        if self.pending:
            raise Unsupported("a heredoc is not ended inside its $(")
        end = self.pos
        self.pos += 1
        return self._result(end)

    def _at_process_substitution(self) -> bool:
        return self.text[self.pos] in "<>" and self.text.startswith("(", self.pos + 1)

    def _newline(self) -> None:
        self.tokens.append(Token(TokenKind.SEPARATOR, "\n", offset=self.pos - self.start))
        self.pos += 1
        for heredoc in self.pending:
            self._read_body(heredoc)
        self.pending = []

    def _operator(self) -> None:
        operator = _operator_at(self.text, self.pos)
        self.pos += len(operator)
        if operator == "(":
            self.parens += 1
        elif operator == ")" and self.parens:
            self.parens -= 1
        if operator not in REDIRECTS:
            self.tokens.append(
                Token(TokenKind.SEPARATOR, operator, offset=self.pos - self.start - len(operator))
            )
            return
        heredoc = self._heredoc(strip_tabs=operator == "<<-") if operator in HEREDOCS else None
        self.tokens.append(Token(TokenKind.REDIRECT, operator, heredoc=heredoc))

    def _heredoc(self, strip_tabs: bool) -> Heredoc:
        while self.pos < len(self.text) and self.text[self.pos] in BLANKS:
            self.pos += 1
        if self.pos == len(self.text) or self.text[self.pos] in "\n;&|()<>":
            raise Unsupported("a heredoc has no delimiter")
        delimiter, quoted = self._read_word()
        heredoc = Heredoc(delimiter, quoted, strip_tabs)
        self.pending.append(heredoc)
        return heredoc

    def _read_body(self, heredoc: Heredoc) -> None:
        """The body of `heredoc`, from here to its delimiter line, which is skipped too."""
        lines: list[str] = []
        while self.pos < len(self.text):
            line = self._body_line(joins=not heredoc.quoted)
            if heredoc.strip_tabs:
                line = line.lstrip("\t")
            if line == heredoc.delimiter:
                heredoc.body = "\n".join(lines)
                if not heredoc.quoted:
                    self._scan_body(heredoc.body)
                return
            if self.depth and line.startswith(heredoc.delimiter):
                raise Unsupported("bash ends a heredoc inside $( at a line such as EOF)")
            lines.append(line)
        raise Unsupported("a heredoc has no end")

    def _body_line(self, joins: bool) -> str:
        """The next line, with the lines a backslash-newline joins to it (as bash reads an
        unquoted heredoc before it compares a line with the delimiter)."""
        pieces: list[str] = []
        while True:
            end = self.text.find("\n", self.pos)
            end = len(self.text) if end == -1 else end
            piece = self.text[self.pos : end]
            self.pos = end + 1
            trailing = len(piece) - len(piece.rstrip("\\"))
            if not (joins and trailing % 2 and self.pos < len(self.text)):
                pieces.append(piece)
                return "".join(pieces)
            pieces.append(piece[:-1])

    def _scan_body(self, body: str) -> None:
        """The substitutions of an unquoted heredoc body, which run whoever reads the body."""
        scanner = _Scanner(body, self.depth + 1)
        scanner.expansions()
        self.substitutions.extend(scanner.substitutions)
        self.arithmetic.extend(scanner.arithmetic)

    def _word(self) -> None:
        starts_a_command = self._at_command_start()
        self.files = []
        text, quoted = self._read_word()
        at = self.text[self.pos : self.pos + 1]
        if at == "(" and (text == "=" or text.endswith("==")):  # zsh's `=(`; `a=(` is an array
            self.files.append(self.pos + 1 - self.start)
        descriptor = not quoted and at in ("<", ">") and DESCRIPTOR.fullmatch(text)
        if not (descriptor and not self._at_process_substitution()):
            word = Token(TokenKind.WORD, text, quoted=quoted, files=tuple(self.files))
            self.tokens.append(word)
        if starts_a_command and not quoted:
            if text == "case":
                self.cases += 1
            elif text == "esac" and self.cases:
                self.cases -= 1

    def _at_command_start(self) -> bool:
        """Whether the next word starts a command: first, after an operator (`(` too), or after
        `!`, `{`, `then`, `do` and the like, or `time`, `time -p`, `coproc` and `coproc NAME`
        there. A reserved word counts only there, and only unquoted (`\\time` and `time "-p"` are
        commands; coproc's NAME may be quoted). Each index is decided once (`time time ...`)."""
        index = len(self.tokens)
        walked: list[int] = []
        starts = True
        while index:
            if index in self.starts:
                starts = self.starts[index]
                break
            last = self.tokens[index - 1]
            if last.kind is TokenKind.SEPARATOR or last.is_reserved(SHELL_PREFIXES):
                break
            walked.append(index)
            before = self.tokens[index - 2] if index > 1 else None
            if last.is_reserved(RESERVED_PREFIXES):
                index -= 1
            elif before and (
                (before.is_reserved(TIME) and last.is_reserved(TIME_OPTIONS))
                or before.is_reserved(COPROC)
            ):
                index -= 2
            else:
                starts = False
                break
        self.starts.update(dict.fromkeys(walked, starts))
        return starts

    def _read_word(self) -> tuple[str, bool]:
        """The next word's text, quotes removed, and whether any part of it was quoted."""
        parts: list[str] = []
        quoted = False
        text = self.text
        while self.pos < len(text):
            char = text[self.pos]
            run = PLAIN_RUN.match(text, self.pos)
            if run:
                parts.append(run.group())
                self.pos = run.end()
            elif text.startswith("\\\n", self.pos):
                self.pos += 2
            elif char in "\\'\"":
                parts.append(self._quoted(char))
                quoted = True
            elif char in "$`" or self._at_process_substitution():
                if char == "<":
                    self.files.append(self.pos + 2 - self.start)
                parts.append(self._expansion(char, in_double=False))
            elif char == "\0":
                raise Unsupported("the command holds a NUL")
            else:
                break  # a blank, a newline or an operator ends the word
        return "".join(parts), quoted

    def _quoted(self, char: str) -> str:
        if char == '"':
            return self._double()
        if char == "\\":
            if self.pos + 1 == len(self.text):
                raise Unsupported("a backslash ends the command")
            self.pos += 2
            return self.text[self.pos - 1]
        end = self.text.find("'", self.pos + 1)
        if end == -1:
            raise Unsupported("a single quote is not closed")
        value = self.text[self.pos + 1 : end]
        self.pos = end + 1
        return value

    def _double(self) -> str:
        parts: list[str] = []
        text = self.text
        self.pos += 1
        while self.pos < len(text):
            char = text[self.pos]
            run = DOUBLE_QUOTED_RUN.match(text, self.pos)
            if run:
                parts.append(run.group())
                self.pos = run.end()
            elif char == '"':
                self.pos += 1
                return "".join(parts)
            elif char == "\\":
                escaped = text[self.pos + 1 : self.pos + 2]
                escapes = bool(escaped) and escaped in DOUBLE_QUOTE_ESCAPES
                parts.append(escaped.strip("\n") if escapes else char)
                self.pos += 2 if escapes else 1
            elif char in "$`":
                parts.append(self._expansion(char, in_double=True))
            else:
                raise Unsupported("the command holds a NUL")
        raise Unsupported("a double quote is not closed")

    def _expansion(self, char: str, in_double: bool) -> str:
        if char == "$":
            return self._dollar(in_double)
        if char == "`":
            return self._backtick(in_double)
        return self._substitution(self.pos + 2)  # `<(` or `>(`

    def _dollar(self, in_double: bool) -> str:
        """`$$`, `$(...)`, `$((...))`, `${...}` or a plain `$`, read from the `$`. `$$` is the
        process number, so in double quotes its second `$` starts nothing: the `(` in `"$$("` is a
        plain character. Unsupported for the forms of UNFOLLOWED_DOLLAR and, outside double quotes,
        of UNFOLLOWED_BARE_DOLLAR: the shell ends a word elsewhere than this scanner would."""
        unfollowed = UNFOLLOWED_DOLLAR.match(self.text, self.pos)
        if unfollowed or (not in_double and UNFOLLOWED_BARE_DOLLAR.match(self.text, self.pos)):
            raise Unsupported(
                "the command uses $'..' or $\"..\" quoting, $[..], a $$ before a bracket or quote,"
                " or a $ cut from the rest by a line end"
            )
        follower = self.text[self.pos + 1 : self.pos + 2]
        if follower == "$":
            self.pos += 2
            return "$$"
        if self.text.startswith("$((", self.pos):
            return self._arithmetic()
        if follower == "(":
            return self._substitution(self.pos + 2)
        if follower == "{":
            return self._parameter(in_double)
        self.pos += 1
        return "$"

    def _substitution(self, inner: int) -> str:
        """A `$(`, `<(` or `>(` substitution: its inside is scanned as commands."""
        start = self.pos
        scanner = _Scanner(self.text, self.depth + 1, inner)
        scanned = scanner.scan(closing=True)
        self.substitutions.append(replace(scanned, reads_output=self.text[start] == ">"))
        self.pos = scanner.pos
        return self.text[start : self.pos]

    def _arithmetic(self) -> str:
        start, depth = self.pos, 2
        for paren in PAREN.finditer(self.text, start + 3):
            depth += 1 if paren.group() == "(" else -1
            if not depth:
                self.arithmetic.append(self.text[start + 3 : paren.start() - 1])
                self.pos = paren.end()
                return self.text[start : self.pos]
        raise Unsupported("a $(( is not closed")

    def _parameter(self, in_double: bool) -> str:
        """A `${...}`, to its first unquoted `}` (bash does not nest a bare `{`), with the quotes
        and substitutions inside it. A single quote inside one inside double quotes is read
        differently by bash and zsh, so it is Unsupported."""
        start = self.pos
        self.braces += 1
        if self.braces > MAX_NESTING:
            raise Unsupported(f"the command nests more than {MAX_NESTING} levels")
        self.pos += 2
        text = self.text
        while self.pos < len(text):
            char = text[self.pos]
            run = PARAMETER_RUN.match(text, self.pos)
            if run:
                self.pos = run.end()
            elif char == "}":
                self.pos += 1
                self.braces -= 1
                return text[start : self.pos]
            elif char == "\\":
                self.pos += 2
            elif char == "'" and in_double:
                raise Unsupported("a single quote inside ${...} inside double quotes")
            elif char in "'\"":
                self._quoted(char)
            elif char in "$`":
                self._expansion(char, in_double)
            else:
                raise Unsupported("the command holds a NUL")
        raise Unsupported("a ${ is not closed")

    def _backtick(self, in_double: bool) -> str:
        """A backtick substitution: its inside, once the backslashes that escape a backtick, `$`
        or `\\` (and `"` inside double quotes) are undone, is scanned as commands."""
        start = self.pos
        text = self.text
        pos = start + 1
        chars: list[str] = []
        while pos < len(text):
            run = BACKTICK_RUN.match(text, pos)
            if run:
                chars.append(run.group())
                pos = run.end()
                continue
            if text[pos] == "`":
                inner = _Scanner("".join(chars), self.depth + 1)
                self.substitutions.append(inner.scan())
                self.pos = pos + 1
                return text[start : self.pos]
            escaped = text[pos + 1 : pos + 2]
            escapes = bool(escaped) and (
                escaped in BACKTICK_ESCAPES or (in_double and escaped == '"')
            )
            chars.append(escaped if escapes else "\\")
            pos += 2 if escapes else 1
        raise Unsupported("a backtick is not closed")


def _scan(text: str, depth: int = 0) -> Scanned:
    """A command as bash splits it (see `_Scanner`): Unsupported for what the guard cannot follow
    (an unclosed quote, substitution or `${`, a heredoc with no end, a `$` form such as `$'..'` or
    `$[..]`, an operator cut over two lines, a backslash at the very end, a NUL, nesting past
    MAX_NESTING)."""
    return _Scanner(text, depth).scan()


@dataclass
class SimpleCommand:
    """One command of a scanned list: its words (no redirect or target), the heredocs fed to it (a
    here-string is one, its word the body), whether a pipe feeds it (or the group or compound
    command it is in), whether an input redirect does, and the files the text makes for it
    (Token.files): as a word or its input, and as the input of a group it is in."""

    words: list[str] = field(default_factory=list)
    heredocs: list[Heredoc] = field(default_factory=list)
    piped: bool = False
    fed: bool = False
    files: list[int] = field(default_factory=list)
    group_files: list[int] = field(default_factory=list)


class _Position(Enum):
    """Where the next word of a command is, for a reserved word: where bash reads one (first, or
    after shell prefixes and openers such as `! {` and `if {`), right after `time` (`-p` may
    come), `coproc` (a NAME may come) or `function` (its NAME comes), or past them all."""

    RESERVED = auto()
    AFTER_TIME = auto()
    AFTER_COPROC = auto()
    AFTER_FUNCTION = auto()
    PAST = auto()


RESERVED_OPENERS = SHELL_PREFIXES | GROUP_OPENERS
NEXT_POSITION = {
    "time": _Position.AFTER_TIME,
    "coproc": _Position.AFTER_COPROC,
    "function": _Position.AFTER_FUNCTION,
}


class _CommandStart:
    """Follows the first words of the command being read, one word at a time."""

    def __init__(self) -> None:
        self.position = _Position.RESERVED
        self.prefixes_only = True  # every word so far is a shell prefix or an opener

    def opens(self) -> bool:
        """Whether an opener here opens a group: also after `time`, `time -p`, `coproc`, `coproc
        NAME` and `function NAME`."""
        return self.position in (
            _Position.RESERVED,
            _Position.AFTER_TIME,
            _Position.AFTER_COPROC,
        )

    def read(self, word: Token) -> None:
        """Moves past `word`. A quoted word is never reserved, but it may be a NAME."""
        position = self.position
        opener = word.is_reserved(RESERVED_OPENERS)
        named = position is _Position.AFTER_FUNCTION or (
            position is _Position.AFTER_COPROC and not opener
        )
        if named or (position is _Position.AFTER_TIME and word.is_reserved(TIME_OPTIONS)):
            self.position = _Position.RESERVED
        elif self.opens() and opener:
            self.position = _Position.RESERVED
        elif self.opens() and not word.quoted:
            self.position = NEXT_POSITION.get(word.text, _Position.PAST)
        else:
            self.position = _Position.PAST
        self.prefixes_only = self.prefixes_only and opener


class _CommandList:
    """Splits tokens into simple commands, and follows which open groups a pipe feeds."""

    def __init__(self) -> None:
        self.start = _CommandStart()  # the first words of the last command
        self.commands = [SimpleCommand()]
        # Each open group's opener, whether a pipe feeds it, and the index of its first command.
        self.groups: list[tuple[str, bool, int]] = []
        self.closed: int | None = None  # the first command of the group the last command closes
        self.target: str | None = None  # the redirect whose target the next word is

    def read(self, tokens: Sequence[Token]) -> list[SimpleCommand]:
        for token in tokens:
            if token.kind is TokenKind.WORD:
                self._word(token)
            elif token.kind is TokenKind.REDIRECT:
                self._redirect(token)
            else:
                self._separator(token.text)
        return [each for each in self.commands if each.words or each.heredocs or each.files]

    def _in_a_piped_group(self) -> bool:
        return any(piped for _, piped, _ in self.groups)

    def _word(self, word: Token) -> None:
        current = self.commands[-1]
        target, self.target = self.target, None
        if target in INPUT_REDIRECTS and word.files and self.closed is not None:
            for reader in self.commands[self.closed :]:
                reader.group_files.extend(word.files)
        elif target is None or target in INPUT_REDIRECTS:
            current.files.extend(word.files)
        if target == "<<<":
            # The outer shell expands it as an unquoted body (its substitutions are read already).
            current.heredocs.append(Heredoc("", quoted=False, strip_tabs=False, body=word.text))
        elif target is None:
            self._open_or_close(current, word)
            self.start.read(word)
            current.words.append(word.text)

    def _open_or_close(self, current: SimpleCommand, word: Token) -> None:
        """An unquoted reserved word at the start of a command opens or closes a group. A closer
        ends only the open group it matches: otherwise every group stays open, and a pipe into
        one still feeds the commands after it."""
        if word.is_reserved(GROUP_OPENERS) and self.start.opens():
            self.groups.append((word.text, current.piped, len(self.commands) - 1))
        elif word.is_reserved(GROUP_CLOSERS) and self.start.prefixes_only:
            self.closed = self.groups.pop()[2] if self._closes(word.text) else 0

    def _closes(self, closer: str) -> bool:
        return bool(self.groups) and self.groups[-1][0] in GROUP_CLOSERS[closer]

    def _redirect(self, token: Token) -> None:
        current = self.commands[-1]
        # A heredoc's delimiter is already read; any other redirect takes the next word.
        self.target = None if token.heredoc else token.text
        if token.heredoc:
            current.heredocs.append(token.heredoc)
        current.fed = current.fed or token.text in INPUT_REDIRECTS

    def _separator(self, text: str) -> None:
        # An operator where a target belongs is a syntax error: read on, past the redirect.
        self.target = None
        current = self.commands[-1]
        self.closed = None
        if text == "(":
            piped = current.piped or self._in_a_piped_group()
            self.groups.append((text, piped, len(self.commands) - 1))
        elif text == ")" and self.groups and self.groups[-1][0] == "(":
            self.closed = self.groups.pop()[2]  # in a case, a `)` ends a pattern
        if current.words or current.heredocs or current.fed:
            piped = text in PIPES or self._in_a_piped_group()
            self.commands.append(SimpleCommand(piped=piped))
            self.start = _CommandStart()
        else:  # an empty command: a newline continues the list, and `| (` still pipes
            current.piped = current.piped or text in PIPES


def _simple_commands(tokens: Sequence[Token]) -> list[SimpleCommand]:
    """The commands between the separators, with each redirect and its target (the word right
    after it) left out. A newline right after `|`, `&&` or `||` continues the list."""
    return _CommandList().read(tokens)


def _plain_part(tokens: Sequence[Token]) -> list[str]:
    """The words of one simple command, when no wrapper or expansion hides what it runs."""
    commands = _simple_commands(tokens)
    if len(commands) != 1 or commands[0].heredocs or not commands[0].words:
        raise Unsupported("not one simple command")
    words = commands[0].words
    name = os.path.basename(words[0])
    if name in WRAPPERS | COMMAND_READERS | RESERVED_OPENERS | {"find", "pushd", "popd"}:
        raise Unsupported("a wrapper or compound command")
    if _unwrapped(words).command != words or any(EXPANDING.search(token.text) for token in tokens):
        raise Unsupported("a word or command of unknown value")
    return words


def _separate_commands(scanned: Scanned) -> tuple[list[str], list[str]]:
    """The original commands of each kind. Read them all, or give no advice."""
    if scanned.substitutions or scanned.arithmetic or "\n" in scanned.source:
        raise Unsupported("the line contains a substitution or newline")
    chained = all(t.text == "&&" for t in scanned.tokens if t.kind is TokenKind.SEPARATOR)
    plain: list[str] = []
    guarded: list[str] = []
    directories: list[str] = []
    start = first = 0
    end = Token(TokenKind.SEPARATOR, "", offset=len(scanned.source))
    for index, token in enumerate([*scanned.tokens, end]):
        if token.kind is not TokenKind.SEPARATOR:
            continue
        if token.text and token.text not in SEPARATORS:
            raise Unsupported("not a simple list")
        words = _plain_part(scanned.tokens[first:index])
        source = scanned.source[start : token.offset].strip(" \t")
        if words[0] == "cd":
            if not chained or len(words) != 2 or words[1].startswith("-"):
                raise Unsupported("cannot tell where the next command runs")
            directories.append(source)
        else:
            needs_check = words[:2] == ["git", "fetch"] or _segment_is_guarded(words)
            group = guarded if needs_check else plain
            group.append(" && ".join([*directories, source]))
        first, start = index + 1, token.offset + len(token.text)
    return plain, guarded


# The wrappers whose options the guard follows to the command they run are wrapper_commands.WALKED
# (their tables list every option; the walk is wrapper_commands.unwrapped). An option not listed
# (`env -S`, `sudo -s`, `sudo -h`) is not followed, and the wrapper's words are checked for a push,
# merge, send-pack or gh word instead (HOLDS_GUARDED). The other wrappers (EXEC_WRAPPERS) are not
# walked: their words are checked whole.
# GNU parallel's options, to find the command it adds what it reads to. An option not listed means
# the guard cannot tell where that command is.
PARALLEL_SYNTAX: object = wrapper_commands.WRAPPER_SYNTAX["parallel"]
# su and script run a command only when given one with -c or --command; pm reads `--session-command`
# as no command, which the shared reads-its-input test does not (Ruling s2-6).
COMMAND_STRING_ONLY = frozenset({"su", "script"})


_unwrapped = wrapper_commands.unwrapped


def _expands(name: str) -> bool:
    """Whether the shell expands a command name into one the guard cannot know (`$g`, `$(...)`)."""
    return name not in TEST_COMMANDS and bool(EXPANDING.search(name))


def _pull_in_words(words: Sequence[str]) -> bool:
    """A wrapper can put its own arguments before git. Check the git subcommand in place."""
    return any(
        os.path.basename(word) == "git"
        and _git_subcommand(wrapper_commands.Tail(words, index + 1)) == "pull"
        for index, word in enumerate(words)
    )


def _mentions_pull(text: str, depth: int = 0) -> bool:
    """Read command strings too. A bare pull could be docker's, or the branch in `git log pull`."""
    plain = QUOTE_CHARS.sub("", text)
    if not (HOLDS_PULL_LETTERS.search(plain) and HOLDS_GIT_LETTERS.search(plain)):
        return False
    try:
        scanned = _scan(text, depth)
    except Unsupported:
        return True
    if scanned.substitutions or scanned.arithmetic:
        return True
    for command in _simple_commands(scanned.tokens):
        if command.heredocs or _pull_in_words(command.words):
            return True
        for word in command.words:
            if word != text and _mentions_pull(word, depth + 1):
                return True
    return False


def _holds_a_guarded_word(command: Sequence[str]) -> bool:
    # The quotes inside a word (`bash -c "git pu''sh"`) are the inner shell's to resolve.
    text = " ".join(command)
    return bool(HOLDS_GUARDED.search(QUOTE_CHARS.sub("", text))) or _mentions_pull(text)


def _mentions_a_guarded_word(text: str) -> bool:
    """Whether text the guard cannot read as commands holds a git, gh, push, merge or send-pack
    word, once its quotes and backslashes are removed (`g''it`, `\\git`), also over lines."""
    plain = QUOTE_CHARS.sub("", text)
    return bool(HOLDS_GIT_OR_GH.search(plain) or HOLDS_GUARDED.search(plain))


def _find_actions(words: Sequence[str]) -> list[list[str]]:
    """The commands a find runs with -exec, -execdir, -ok or -okdir: each action's words up to its
    `;`, or a `+` right after `{}`; to the end when neither comes."""
    actions: list[list[str]] = []
    index = 0
    while index < len(words):
        if words[index] not in FIND_ACTIONS:
            index += 1
            continue
        end = index + 1
        while end < len(words) and not (
            words[end] == ";" or (words[end] == "+" and words[end - 1] == "{}")
        ):
            end += 1
        actions.append(list(words[index + 1 : end]))
        index = end + 1
    return actions


def _segment_is_guarded(words: Sequence[str], depth: int = 0) -> bool:
    """A command that runs gh, or a git push, merge, pull or send-pack, under any wrappers; a wrapper
    the guard cannot unwrap, or a shell, eval or make, whose words hold such a word; a command
    name that expands, next to such a word or a git word; xargs running git with no subcommand;
    a find whose exec action is such a command."""
    inner = _unwrapped(words)
    command = inner.command
    if not command:
        return False
    name = os.path.basename(command[0])
    if not inner.followed:
        return _holds_a_guarded_word(command)
    if inner.unsure and _holds_a_guarded_word(command):
        return True  # read as the program too: a path in it may end in git
    if name == "gh":
        return True
    if name == "git":
        subcommand = _git_subcommand(command[1:])
        expands = bool(EXPANDING.search(subcommand))
        return (
            subcommand in GUARDED_SUBCOMMANDS or expands or (inner.stdin_words and not subcommand)
        )
    if _expands(command[0]):
        return _mentions_a_guarded_word(" ".join(command))
    if name == "find" and depth < MAX_NESTING:
        return any(_segment_is_guarded(action, depth + 1) for action in _find_actions(command))
    if name == "find":  # a find in a find's action, past MAX_NESTING
        return _holds_a_guarded_word(command)
    runs_its_words = name in WRAPPERS or name in EXEC_WRAPPERS
    return runs_its_words and _holds_a_guarded_word(command)


def _receiver(words: Sequence[str]) -> str:
    """The name of the command that reads a simple command's stdin, under its wrappers; NO_COMMAND
    for none or a compound command, UNKNOWN_COMMAND when it expands, a wrapper stops the reading,
    or a wrapper under xargs takes its command from stdin."""
    inner = _unwrapped(words)
    if not inner.followed or inner.unsure:
        return UNKNOWN_COMMAND
    if not inner.command:
        return UNKNOWN_COMMAND if inner.stdin_words else NO_COMMAND
    if _expands(inner.command[0]):
        return UNKNOWN_COMMAND
    name = os.path.basename(inner.command[0])
    return NO_COMMAND if name in COMPOUND_ENDS else name


def _reads_commands(words: Sequence[str], receiver: str, depth: int = 0) -> bool:
    """Whether a command may run what it reads on stdin: a shell, `source`, `.` or `eval`, an
    unknown one, a wrapper with options the guard does not follow that names a shell, `source`
    or `eval` among its words (`stdbuf -oL bash`), or a find whose exec action is one of these
    (it inherits find's stdin). Another command's words are its own data (`grep -c bash`)."""
    if receiver in COMMAND_READERS or receiver == UNKNOWN_COMMAND:
        return True
    if receiver == "find" and depth < MAX_NESTING:
        actions = _find_actions(_unwrapped(words).command)
        return any(_reads_commands(action, _receiver(action), depth + 1) for action in actions)
    if receiver == "find":  # a find in a find's action, past MAX_NESTING
        return True
    if receiver == "parallel":
        return _parallel_runs_its_input(_unwrapped(words).command)
    if receiver == "make":
        return bool(wrapper_commands.runs_stdin_as_commands(_unwrapped(words).command))
    if receiver not in EXEC_WRAPPERS:
        return False
    if any(os.path.basename(word) in WORD_READERS for word in words):
        return True
    command = _unwrapped(words).command
    if _exec_wrapper_has_no_command(command, receiver):
        return True
    inner = _exec_wrapper_command(command, receiver)
    if not inner:
        return False
    # The command it runs reads the pipe as well (`doas su`); past MAX_NESTING, refuse.
    return depth >= MAX_NESTING or _reads_commands(inner, _receiver(inner), depth + 1)


def _has_command_string(command: Sequence[str]) -> bool:
    """Whether a wrapper's options give it a command string (`-c`, `-qc`, `--command`)."""
    return any(
        word.partition("=")[0] == "--command"
        or (word.startswith("-") and not word.startswith("--") and "c" in word)
        for word in command[1:]
    )


def _exec_syntax(name: str) -> object | None:
    """The options of an exec wrapper the guard does not walk: the reader table (screen) first,
    then the wrapper table."""
    syntax: object | None = wrapper_commands.READER_SYNTAX.get(
        name, wrapper_commands.WRAPPER_SYNTAX.get(name)
    )
    return syntax


def _exec_wrapper_has_no_command(command: Sequence[str], name: str) -> bool:
    """Whether an exec wrapper the guard does not walk runs no command of its own, so it starts a
    shell that reads its stdin (`doas -s`, `script -q /dev/null`, `screen -`). The shared test
    answers first; pm's own rule only adds refusals to it: options the guard cannot follow count
    as no command, `--session-command` is no command string (su, script), and a wrapper with no
    table of its options (`ssh -p 22 host`, `nsenter -t 1 -m`, `chroot --userspec a:b /r`) may
    start one whatever its words say, so it reads its stdin."""
    if wrapper_commands.runs_stdin_as_commands(command):
        return True
    if name in COMMAND_STRING_ONLY:
        return not _has_command_string(command)
    syntax = _exec_syntax(name)
    if syntax is not None:
        start = wrapper_commands.option_words(syntax, command, 1)
        return start is None or start >= len(command)
    return True


def _exec_wrapper_command(command: Sequence[str], name: str) -> list[str]:
    """The words of the command an exec wrapper the guard does not walk runs, as far as its
    options can be followed; empty for a wrapper that takes a command string or has no table."""
    syntax = _exec_syntax(name)
    if name in COMMAND_STRING_ONLY or syntax is None:
        return []
    start = wrapper_commands.option_words(syntax, command, 1)
    return [] if start is None else list(command[start:])


def _parallel_runs_its_input(command: Sequence[str]) -> bool:
    """parallel runs each line it reads as a command when it has none of its own (or options the
    guard cannot follow), and adds what it reads to its command's words: a git, gh, shell,
    eval, wrapper or expanding command then runs it, as under xargs."""
    start = wrapper_commands.option_words(PARALLEL_SYNTAX, command, 1)
    if start is None or start == len(command) or command[start] in wrapper_commands.INPUT_SOURCES:
        return True
    name = os.path.basename(command[start])
    runs_words = name in WRAPPERS or name in EXEC_WRAPPERS or name in ("git", "gh")
    return runs_words or name in COMMAND_READERS or _expands(command[start])


def _expands_into_commands(heredoc: Heredoc) -> bool:
    """Whether an unquoted body (or a here-string) has an expansion and mentions a guarded word:
    the outer shell expands it before a shell reads it as commands."""
    expands = not heredoc.quoted and ("$" in heredoc.body or "`" in heredoc.body)
    return expands and _mentions_a_guarded_word(heredoc.body)


def _script_readings(heredoc: Heredoc) -> set[str]:
    """A body as a shell that reads it may get it: as written and, for an unquoted delimiter, with the
    level of backslashes removed that the outer shell takes. Both count, so this only adds refusals."""
    body = heredoc.body
    return {body} if heredoc.quoted else {body, BODY_ESCAPE.sub(r"\1", body)}


def _made_file_is_guarded(files: Iterable[int], source: str, depth: int) -> bool:
    """Whether what stands inside one of `files` (Token.files) holds a guarded word: what it prints is
    text the guard cannot see. One whose end is not found is read to the end of `source`."""
    for start in files:
        try:
            inside = _Scanner(source, depth + 1, start).scan(closing=True).source
        except Unsupported:
            inside = source[start:]
        if _mentions_a_guarded_word(inside):
            return True
    return False


def _takes_commands(scanned: Scanned) -> bool:
    """Whether a command in the text, or in a substitution in it, may run what it reads."""
    commands = _simple_commands(scanned.tokens)
    return any(_reads_commands(each.words, _receiver(each.words)) for each in commands) or any(
        _takes_commands(inner) for inner in scanned.substitutions
    )


def _hands_on_a_push(scanned: Scanned, commands: Sequence[SimpleCommand], depth: int) -> bool:
    """Whether a shell, `source`, `eval` or an unknown command may read text with a guarded word from
    another command: inside a `>(...)`, or in a file the text makes and that a lone `exec`, a
    variable or a loop's list holds for the commands after it."""
    outputs = [inner for inner in scanned.substitutions if inner.reads_output]
    if any(map(_takes_commands, outputs)) and _mentions_a_guarded_word(scanned.source):
        return True
    held = False
    for command in commands:
        receiver = _receiver(command.words)
        if held and _reads_commands(command.words, receiver):
            return True
        held = held or (
            receiver in FILE_HOLDERS and _made_file_is_guarded(command.files, scanned.source, depth)
        )
    return False


def _command_runs_its_input(command: SimpleCommand, source: str, depth: int) -> bool:
    receiver = _receiver(command.words)
    runs = _reads_commands(command.words, receiver)
    # A pipe or a file gives text the guard cannot see: the line's own words must not mention git. A
    # coprocess always reads a pipe.
    fed = command.piped or command.fed or "coproc" in command.words
    if runs and fed and _mentions_a_guarded_word(source):
        return True
    if runs and _made_file_is_guarded([*command.files, *command.group_files], source, depth):
        return True
    # A script given in the words (`bash -c 'git $(cat)'`) reads a heredoc as data for it.
    if runs and command.heredocs and _mentions_a_guarded_word(" ".join(command.words)):
        return True
    # What an expansion in an unquoted body prints becomes part of the commands (`x=$(echo gh)`).
    if runs and any(_expands_into_commands(heredoc) for heredoc in command.heredocs):
        return True
    # A makefile is not shell (`@gh`, `-gh`): its text must not mention git, gh or a push.
    if receiver == "make":
        return runs and any(_mentions_a_guarded_word(heredoc.body) for heredoc in command.heredocs)
    return (runs or receiver == NO_COMMAND) and any(
        _text_is_guarded(script, depth + 1)
        for heredoc in command.heredocs
        for script in _script_readings(heredoc)
    )


def _runs_its_input(scanned: Scanned, commands: Sequence[SimpleCommand], depth: int) -> bool:
    """Whether a command runs text the guard has not read as commands yet: a heredoc or a
    here-string fed to a shell, `source`, `eval`, a compound command or an unknown command (its
    body is checked as commands, and its words must not mention git or a push), or a shell or an
    unknown command fed by a pipe (in its pipeline or group) or an input redirect, in a text that
    mentions git, gh or a push, or given a file the text makes with such a word."""
    if any(_command_runs_its_input(command, scanned.source, depth) for command in commands):
        return True
    return _hands_on_a_push(scanned, commands, depth)


def _scanned_is_guarded(scanned: Scanned, depth: int) -> bool:
    if any(_mentions_a_guarded_word(text) for text in scanned.arithmetic):
        return True
    if any(_scanned_is_guarded(inner, depth + 1) for inner in scanned.substitutions):
        return True
    commands = _simple_commands(scanned.tokens)
    if any(_segment_is_guarded(command.words) for command in commands):
        return True
    return _runs_its_input(scanned, commands, depth)


@functools.cache
def _text_is_guarded(text: str, depth: int) -> bool:
    """Whether a text at a depth holds a guarded command. The answers are kept for one call
    (`_is_guarded`): each level of nested heredocs reads its body in two ways, which mostly give the
    texts another reading gave."""
    try:
        scanned = _scan(text, depth)
    except Unsupported:
        return _mentions_a_guarded_word(text)
    return _scanned_is_guarded(scanned, depth)


def _is_guarded(command: str) -> bool:
    """Whether the guard must run decide() on a command: a simple command that is a push, merge, pull,
    send-pack or gh command (see `_segment_is_guarded`), in the command, in any substitution in
    it, or in a heredoc fed to a shell (see `_runs_its_input`); a `$((...))` with a git or gh
    word; or text the scanner cannot follow that holds a git or gh word. A word in a message, a
    pattern, a file name, a quoted string or a heredoc fed to cat is not one."""
    _text_is_guarded.cache_clear()
    return _text_is_guarded(command, 0)


@dataclass(frozen=True)
class Decision:
    """The answer to one request: `message` is None to approve, else the refusal's text. `tool` and
    `command` say what was asked, when the payload could be read. `guard` is set for the
    PreToolUse guard, which never approves: it answers with silence or a refusal."""

    message: str | None
    tool: str | None = None
    command: str | None = None
    guard: bool = False


def _verdict(message: str | None) -> str:
    """The hook's one stdout line: allow for None, else deny with the message."""
    decision = (
        {"behavior": "allow"} if message is None else {"behavior": "deny", "message": message}
    )
    return json.dumps(
        {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}
    )


def _guarding(argv: Sequence[str]) -> bool:
    return list(argv) == [GUARD_ARG]


def run(argv: Sequence[str], stdin: TextIO) -> Decision:
    """The hook's decision for one request; main() prints it, once, after the alarm is off."""
    guard = _guarding(argv)
    try:
        if argv and not guard:
            raise PayloadError(USAGE)
        payload = hook_support.loads(stdin.read())
        if not isinstance(payload, dict):
            raise PayloadError("payload is not an object")
        call = _call(payload)
    except ValueError as exc:  # PayloadError, bad JSON or nesting past the limit
        return Decision(UNCHECKED.format(why=f"bad input: {exc}"), guard=guard)
    if guard and not (call.command and _is_guarded(call.command)):
        return Decision(None, call.tool, call.command, guard=True)
    return Decision(decide(call), call.tool, call.command, guard)


def _checked(argv: Sequence[str], stdin: TextIO) -> Decision:
    """run() under the deadline, disarmed before anything else; any other error refuses the call.
    Nothing is printed in here, so a late alarm cannot add a second document to stdout."""
    signal.setitimer(signal.ITIMER_REAL, DEADLINE)  # interrupts a hanging git call
    try:
        try:
            return run(argv, stdin)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
    except DeadlineError:
        raise
    # Fail closed on any error (closed stdin, a broken sibling module, a bug): without a decision
    # the prompt stays open.
    except Exception as exc:
        logging.exception("coven %s: internal error; refusing", HOOK)
        return Decision(UNCHECKED.format(why=f"internal error {exc!r}"), guard=_guarding(argv))


def _record(decision: Decision) -> None:
    """Log the decision. The log is best effort: a broken one must not change the answer."""
    command = decision.command
    record = {
        "decision": "allow" if decision.message is None else "deny",
        "tool": decision.tool,
        "command": command if command is None else command[:LOGGED_COMMAND_LIMIT],
        "message": decision.message,
    }
    try:
        hook_support.sibling("hooklog").log_event(HOOK, record)
    except Exception:
        logging.exception("coven %s: could not write the hook log", HOOK)


def _answer(decision: Decision) -> int:
    """Log the decision, then print it; the exit code. The guard approves nothing: silence lets the
    call reach the ask rule, and a refusal is exit 2 with the message on stderr (as deny-secrets
    blocks), which holds in bypassPermissions mode too."""
    if decision.guard and decision.message is None:
        return 0
    _record(decision)
    if decision.guard:
        print(decision.message, file=sys.stderr)
        return 2
    print(_verdict(decision.message))
    return 0


def _refuse_damaged(argv: Sequence[str], error: str) -> int:
    """Refuse a PM session's request because hook_support is unusable. It leans on nothing else in
    hooks/: not the log, not a sibling."""
    message = DAMAGED.format(error=error)
    if _guarding(argv):
        print(message, file=sys.stderr)
        return 2
    print(_verdict(message))
    return 0


def main(
    argv: Sequence[str] | None = None,
    stdin: TextIO | None = None,
    environ: Mapping[str, str] | None = None,
) -> int:
    if (os.environ if environ is None else environ).get(ROLE_VAR) != PM_ROLE:
        return 0  # not a PM session: stay out of the way
    args = sys.argv[1:] if argv is None else argv
    if SUPPORT_ERROR is not None:
        return _refuse_damaged(args, SUPPORT_ERROR)
    previous = signal.signal(signal.SIGALRM, _past_deadline)
    try:
        decision = _checked(args, sys.stdin if stdin is None else stdin)
    # The one-shot alarm can land anywhere in _checked, its error handler included: still refuse.
    except DeadlineError:
        decision = Decision(UNCHECKED.format(why=TOO_SLOW), guard=_guarding(args))
    finally:
        signal.signal(signal.SIGALRM, previous)  # _checked disarmed the timer already
    return _answer(decision)


def cli() -> int:
    """main() for the command line, with a last catch: an uncaught exception prints no decision,
    which leaves the prompt open."""
    try:
        return main()
    except DeadlineError:
        return _answer(Decision(UNCHECKED.format(why=TOO_SLOW), guard=_guarding(sys.argv[1:])))


if __name__ == "__main__":
    sys.exit(cli())
