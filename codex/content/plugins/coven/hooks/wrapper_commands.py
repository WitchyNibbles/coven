"""The commands that run another command, by name and by option: what prod_guard.py,
opencode_server_guard.py and pm_permissions.py all read a shell line with.

One table, so that a wrapper one guard learns is a wrapper for the others too. Each hook loads this
module by path (`hook_support.sibling("wrapper_commands")`). The name sets say which words run
another command; `WRAPPER_SYNTAX` says how a wrapper's options are read (`sudo -u root claude`), as
the real program reads them. How each guard follows a wrapper (what an option it does not know
means) is its own.
"""

import importlib
import itertools
import logging
import os
import re
import shlex
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from types import ModuleType
from typing import Any, overload

# Shells, and busybox's shell applets (`busybox sh -c ...` names `sh`).
SHELLS = frozenset(
    {"sh", "bash", "zsh", "dash", "fish", "ksh", "mksh", "ash", "hush", "csh", "tcsh"}
)

# Words that read a heredoc body, a pipe, a `<<<` string or a process substitution as shell
# commands, or start a shell without naming one: a body fed to one of them is shell text, and its
# globs are real.
SHELL_READERS = frozenset(
    {
        *SHELLS,
        *("source", ".", "eval", "parallel", "make", "su", "sudo", "doas", "script"),
        *("screen", "tmux"),
    }
)

# The words a shell puts before a command (`if`, `!`, `{`): not a wrapper's own options.
SHELL_KEYWORDS = frozenset(
    {"if", "then", "else", "elif", "do", "while", "until", "!", "coproc", "{", "}"}
)

# Wrappers whose options the table lists in full (`flags` and `valued`), so that a guard that
# follows them to the command they run knows every option it meets: an option that is in neither
# is one it cannot follow, and it checks the wrapper's words whole instead. A name is added here
# only with its full table.
WALKED = frozenset(
    {
        *("exec", "env", "nohup", "command", "builtin", "sudo", "time", "timeout", "xargs", "nice"),
    }
)

# Wrappers that run the rest of their words as a command, with options the guards that do not
# follow them read as words (a push, merge, send-pack, gh or claude word among them counts). A
# name here may have a table in WRAPPER_SYNTAX (valued options only: opencode_server_guard reads
# it) without being in WALKED.
EXEC_WRAPPERS = frozenset(
    {
        *(
            "setsid",
            "stdbuf",
            "ionice",
            "flock",
            "taskset",
            "chrt",
            "unshare",
            "nsenter",
            "setpriv",
        ),
        *("script", "doas", "su", "runuser", "chroot", "watch", "strace", "ltrace", "nocache"),
        *("unbuffer", "faketime", "firejail", "systemd-run", "sg", "numactl", "cgexec"),
        *("parallel", "proxychains", "proxychains4", "torsocks", "pkexec", "ssh", "busybox"),
        *("npx", "bunx", "pnpx", "screen", "tmux"),
    }
)

# Commands that run their arguments as a command, so `<wrapper> ... claude` starts claude. `eval`,
# `make` and `trap` take a command string, or run recipes (make) that hold commands. A command
# string (`sh -c`, `su -c`, `script -c`) is read as the option's value, quotes dropped.
WRAPPERS = frozenset({*SHELLS, *SHELL_KEYWORDS, *WALKED, *EXEC_WRAPPERS, *("eval", "make", "trap")})

# Wrappers that take one positional argument before the command: timeout's duration, flock's lock
# file, chrt's priority, taskset's mask, su's and runuser's user, script's log file, chroot's new
# root, sg's group, ssh's host.
POSITIONAL_WRAPPERS = frozenset(
    {*("timeout", "flock", "chrt", "taskset", "su", "runuser", "script", "chroot", "sg", "ssh")}
)

# Wrappers whose command may follow any of their own words (`tmux new-session -d -s pm 'claude'`).
ANYWHERE_WRAPPERS = frozenset({"tmux", "screen"})

# Wrappers that run a command string given after an option holding `c` (`sh -c`, `su -lc`).
COMMAND_STRING_RUNNERS = frozenset({*SHELLS, "su", "runuser", "script", "flock"})


@dataclass(frozen=True)
class WrapperSyntax:
    """How a wrapper reads its words before the command it runs.

    `valued` are the options that take a value as the next word (a short option's value may be
    glued on, and a long one's follows `=`); `flags` the options that take none, listed only for a
    name in WALKED (and `parallel`, which pm_permissions reads) and `numeric` whether `-<number>`
    is an option (nice). `operands` is how many words follow the options (timeout's duration), and
    `assignments` whether `NAME=value` words may come next (env, sudo), and `options_again` whether
    options may follow one of those (sudo).

    An option whose value is itself a command line (`env -S`, `sudo -s`) is in neither set: a
    guard that sees it cannot tell where the command starts."""

    flags: frozenset[str] = frozenset()
    valued: frozenset[str] = frozenset()
    operands: int = 0
    assignments: bool = False
    numeric: bool = False
    options_again: bool = False


# A `-<number>` option, where `numeric` says one is an option (`nice -5 cmd`).
NUMERIC_OPTION = re.compile(r"-\d+")


def _syntax(
    flags: str = "",
    valued: str = "",
    operands: int = 0,
    assignments: bool = False,
    numeric: bool = False,
) -> WrapperSyntax:
    return WrapperSyntax(
        frozenset(flags.split()), frozenset(valued.split()), operands, assignments, numeric
    )


# Each entry names the page it was checked against: a man page of this machine (`man <name>`:
# util-linux, GNU coreutils, procps-ng, sudo, GNU time, bash's builtins) or, for a program that is
# not installed here, its upstream page, which is written as it was and was not read again.
# An option that one copy of the table had as valued and the program has as a flag is a flag.
WRAPPER_SYNTAX = {
    # env(1), coreutils: -u NAME, -C DIR. `-S STRING` and the `--*-signal[=SIG]` options are left
    # out: -S's value is a command line, and the signal ones are not followed.
    "env": _syntax(
        flags="- -i -0 -v --ignore-environment --null --debug",
        valued="-u --unset -C --chdir",
        assignments=True,
    ),
    # bash(1) builtin `exec [-cl] [-a name] [command [arguments]]`.
    "exec": _syntax(flags="-c -l", valued="-a"),
    # bash(1) builtin `command [-pVv] command [arg ...]`.
    "command": _syntax(flags="-p -v -V"),
    # bash(1): `builtin shell-builtin [arguments]`, no options.
    "builtin": _syntax(),
    # nohup(1), coreutils: only --help and --version.
    "nohup": _syntax(),
    # nice(1), coreutils: -n N, --adjustment=N; the legacy `-N` is a number.
    "nice": _syntax(valued="-n --adjustment", numeric=True),
    # time(1), GNU time: [-apqvV] [-f FORMAT] [-o FILE] and their long forms.
    "time": _syntax(
        flags="-p -a -v -q --append --verbose --portability --quiet",
        valued="-f -o --format --output",
    ),
    # timeout(1), coreutils: -k DURATION, -s SIGNAL, then DURATION; -v, --foreground and
    # --preserve-status take no value. It has no -p and no -f.
    "timeout": _syntax(
        flags="-v --verbose --preserve-status --foreground",
        valued="-s -k --signal --kill-after",
        operands=1,
    ),
    # sudo(8), sudo 1.9: -C -D -g -p -R -r -T -t -U -u and their long forms (--close-from,
    # --chdir, --group, --prompt, --chroot, --role, --command-timeout, --type, --other-user,
    # --user), and --host. `-h` alone is --help (its host is glued on, `-hHOST`, or follows
    # `--host`); `-e -i -l -s` run an editor, a shell or a listing, and are left out.
    "sudo": replace(
        _syntax(
            flags=(
                "-A -B -b -E -H -K -k -N -n -P -S -V -v --askpass --bell --background --preserve-env"
                " --set-home --remove-timestamp --reset-timestamp --non-interactive --stdin"
                " --preserve-groups"
            ),
            valued=(
                "-C -D -g -p -R -r -T -t -U -u --close-from --chdir --group --prompt --chroot --role"
                " --type --user --command-timeout --other-user --host"
            ),
            assignments=True,
        ),
        options_again=True,
    ),
    # xargs(1), findutils: -a -E -I -L -n -P -s -d (--arg-file, --max-args, --max-procs,
    # --max-chars, --delimiter, --process-slot-var) take a value. `-e`, `-i` and `-l` and their
    # long forms (--eof, --replace, --max-lines) take it only glued on (`-eEOF`, `--eof=EOF`), so
    # they are flags, and `-i` and `--replace` are listed so. `-e`, `-l`, `--eof` and `--max-lines`
    # are not: pm_permissions had the last two as valued, and as a flag the word after one would
    # be the command, which lets a push through that it refused; left out, it is read whole.
    "xargs": _syntax(
        flags=(
            "-0 -r -t -p -x -o -i --null --no-run-if-empty --verbose --interactive --exit"
            " --open-tty --replace"
        ),
        valued=(
            "-a -E -I -L -n -P -s -d --arg-file --max-args --max-procs --max-chars --delimiter"
            " --process-slot-var"
        ),
    ),
    # Below, valued options only (the guards that do not follow these wrappers read them as words).
    # doas(1), OpenBSD: -C config, -u user. Not installed here.
    "doas": _syntax(valued="-u -C"),
    # stdbuf(1), coreutils: -i -o -e MODE, --input --output --error.
    "stdbuf": _syntax(valued="-i -o -e --input --output --error"),
    # setsid(1), util-linux: -c -f -w are flags, it has no valued option.
    "setsid": _syntax(),
    # ionice(1), util-linux: -c class, -n level, -p PID, -P PGID, -u UID take a value; -t
    # (--ignore) is a flag, and was listed as valued.
    "ionice": _syntax(valued="-c -n -p -P -u --class --classdata --pid --pgid --uid"),
    # watch(1), procps-ng: -n seconds, -q cycles. `-d` (--differences[=permanent]) takes its value
    # only glued on: a flag, and was listed as valued.
    "watch": _syntax(valued="-n -q --interval --equexit"),
    # unbuffer, from expect: `unbuffer [-p] program [args]`. No man page here.
    "unbuffer": _syntax(),
    # npx(1) is `npm exec`: -p --package, -c --call (npm exec's own page). Not read again.
    "npx": _syntax(valued="-p --package -c --call"),
    # bunx, bun's docs: -p --package. Not installed as a page here, not read again.
    "bunx": _syntax(valued="-p --package"),
    # pnpx is `pnpm dlx` (pnpm's docs): --package/-p take a value; -c (--shell-mode) is a flag.
    "pnpx": _syntax(valued="-p --package"),
    # taskset(1), util-linux: `taskset mask command`; -a -c -p take no value.
    "taskset": _syntax(operands=1),
    # chrt(1), util-linux: `chrt [options] priority command`; -T -P -D (--sched-runtime,
    # --sched-period, --sched-deadline) take nanoseconds.
    "chrt": _syntax(valued="-T -P -D --sched-runtime --sched-period --sched-deadline", operands=1),
    # flock(1), util-linux: `flock [options] file command`; -c command, -E number, -w seconds
    # (--wait, --timeout) take a value.
    "flock": _syntax(valued="-w -E -c --timeout --wait --conflict-exit-code --command", operands=1),
    # unshare(1), util-linux: -S uid, -G gid, -R dir, -w dir, --propagation, --setgroups,
    # --map-user, --map-users, --map-group, --map-groups, --monotonic, --boottime take a value;
    # `--mount[=file]` and the other namespace options take one only with `=`.
    "unshare": _syntax(
        valued=(
            "-S -G -R -w --root --wd --setuid --setgid --propagation --setgroups --map-user"
            " --map-users --map-group --map-groups --monotonic --boottime"
        )
    ),
    # setpriv(1), util-linux: each of these takes a value.
    "setpriv": _syntax(
        valued=(
            "--reuid --regid --ruid --euid --rgid --egid --groups --inh-caps --bounding-set"
            " --ambient-caps --securebits --pdeathsig --selinux-label --apparmor-profile"
        )
    ),
    # runuser(1), util-linux: -u user, -g group, -G group, -s shell, -c command, -w list take a
    # value; `-l` (--login) is a flag, and was listed as valued.
    "runuser": _syntax(
        valued=(
            "-u -g -G -s -c -w --user --group --supp-group --shell --command --session-command"
            " --whitelist-environment"
        )
    ),
    # strace(1): -e expr, -o file, -p pid, -s size, -u user, -E var, -a column, -I n, -P path,
    # -S sortby, -X format, -b syscall, -O overhead, -U columns. Upstream page, not installed.
    "strace": _syntax(valued="-e -o -p -s -u -E -a -I -P -S -X -b -O -U --env --output"),
    # ltrace(1): -e -o -p -s -u -A -n -l. Upstream page, not installed.
    "ltrace": _syntax(valued="-e -o -p -s -u -A -n -l --output"),
    # systemd-run(1): -p property, -u unit, -E NAME=VALUE, -M machine, -H host take a value, with
    # --description, --slice, --uid, --gid, --nice, --service-type, --working-directory,
    # --expand-environment and the --on-* timers; `-G` (--collect) is a flag, and was listed as
    # valued. Flags such as -d -t -P -S -q -r --scope --user --system --wait --pty --pipe,
    # --on-clock-change and --on-timezone-change are not listed.
    "systemd-run": _syntax(
        valued=(
            "-p -u -E -M -H --property --unit --setenv --machine --host --slice --description"
            " --uid --gid --nice --service-type --working-directory --expand-environment"
            " --on-active --on-boot --on-startup --on-unit-active --on-unit-inactive"
            " --on-calendar --path-property --socket-property --timer-property"
        )
    ),
    # busybox: `busybox applet [args]`, no options of its own.
    "busybox": _syntax(),
    # GNU parallel's manual (not installed here): the options both old copies took a value for
    # (-j -a -S -N -n -L -P and their long forms) plus the long and short ones the manual gives a
    # required value (-C -E -I -d, --colsep, --joblog ...). `-l`, `-s`, `--max-lines` and
    # `--max-chars` are left out: the manual's form could not be told, and an option not listed
    # is read the refusing way. Its flags are the ones pm_permissions follows.
    "parallel": _syntax(
        flags=(
            "-0 -k -u -v -t -q -r -X -m -g --null --keep-order --ungroup --group --verbose --quote"
            " --dry-run --no-run-if-empty --progress --bar --eta --xargs --tag --line-buffer --lb"
            " --pipe --shuf --will-cite --plain"
        ),
        valued=(
            "-j -P -n -N -L -d -a -C -E -I -S --jobs --max-args --delimiter --arg-file --colsep"
            " --sshlogin --joblog --results --halt --timeout --delay --retries --tmpdir"
            " --workdir --wd --block --tagstring --header --env --memfree --load"
        ),
    ),
}

# A wrapper's options are read as the real program reads them; `option_words` is the one walk of
# them that the guards share (it was pm_permissions' `_option_words` and `_wrapped_start`).
# ASSIGNMENT is the one test for a `NAME=value` word, which pm_permissions reads too.
ASSIGNMENT = re.compile(r"[A-Za-z_]\w*(?:\[[^\]]*\])?\+?=")
# env and sudo take any word with a `=` for one, whatever stands before it, where the shell sees a
# program. A word with a `/`, or one the shell expands, may as well name the program: the walk stops
# at it (`Unwrapped.unsure`).
_NAMES_NO_PROGRAM = re.compile(r"[^/$`{*?\[~]*")


def _option_width(syntax: WrapperSyntax, word: str, following: int) -> int | None:
    """How many words the option `word` takes (itself and its value), or None when the wrapper
    may read it some other way. `following` is how many words come after it."""
    name, equals, _ = word.partition("=")
    long_value = bool(equals) and name.startswith("--")
    if word in syntax.flags or (long_value and (name in syntax.flags or name in syntax.valued)):
        return 1
    if word in syntax.valued:
        return 2 if following else None
    if syntax.numeric and NUMERIC_OPTION.fullmatch(word):
        return 1
    if word.startswith("--"):
        return None
    for position, letter in enumerate(word[1:], start=1):
        if f"-{letter}" in syntax.valued:
            return 1 if word[position + 1 :] else (2 if following else None)
        if f"-{letter}" not in syntax.flags:
            return None
    return 1


def _past_options(syntax: WrapperSyntax, words: Sequence[str], start: int) -> int | None:
    """The index of the first word from `start` that is no option of the wrapper, nor the value of
    one; None when an option is not in the table."""
    index = start
    while index < len(words):
        word = words[index]
        if word == "--":
            # env reads a lone dash here too, as its `-i`
            dash = (
                syntax.assignments and "-" in syntax.flags and "-" in words[index + 1 : index + 2]
            )
            return index + (2 if dash else 1)
        if not word.startswith("-") or (word == "-" and word not in syntax.flags):
            break
        taken = _option_width(syntax, word, len(words) - index - 1)
        if taken is None:
            return None
        index += taken
    return index


def option_words(syntax: WrapperSyntax, words: Sequence[str], start: int) -> int | None:
    """Where the command a wrapper runs starts, given where the words after its name start
    (`start`): the index of the first word after its options, its operands and its assignments.
    None when an option is not in the table, so the guard cannot tell where the command is."""
    index = _past_options(syntax, words, start)
    if index is None:
        return None
    index += syntax.operands
    while syntax.assignments and index < len(words):
        word = words[index]
        plain = _NAMES_NO_PROGRAM.fullmatch(word) is not None
        if ASSIGNMENT.match(word) or (plain and "=" in word):
            index += 1
        elif plain and syntax.options_again and word.startswith("-"):
            following = _past_options(syntax, words, index)
            if following is None or following == index:
                return following
            index = following
        else:
            break
    return index


def _may_read_on(syntax: WrapperSyntax, words: Sequence[str], stopped: int) -> bool:
    """Whether env or sudo may take the word at `stopped`, where `option_words` stopped, for a
    variable or for one of its options, and not for the program. sudo runs a path from the root,
    whatever it holds."""
    word = words[stopped] if stopped < len(words) else ""
    if not syntax.options_again:
        return syntax.assignments and "=" in word
    return word.startswith("-") or ("=" in word and not word.startswith("/"))


# env's short options that take a value, so an `S` after one in a cluster is that value (`-uS`),
# and its `--split-string`, which may be given as any unique prefix (`--split`).
ENV_VALUED = frozenset(
    option for option in WRAPPER_SYNTAX["env"].valued if not option.startswith("--")
)
SPLIT_STRING = "split-string"


def split_option(word: str) -> tuple[str, str | None] | None:
    """The flags that come before env's `-S` in the option word `word`, and the string glued on
    after it (None: the string is the next word). `-iS` gives ("-i", None), `-iS'sh -s'` gives
    ("-i", "sh -s"), `--split-string=x` and its abbreviations (`--split=x`) give ("", "x"). None
    for any other word, and for a cluster whose `S` is the value of a letter before it (`-uS`)."""
    if word.startswith("--"):
        name, equals, value = word[2:].partition("=")
        if not name or not SPLIT_STRING.startswith(name):
            return None
        return ("", value if equals else None)
    letters, found, glued = word[1:].partition("S")
    if not found or word[:1] != "-" or any(f"-{letter}" in ENV_VALUED for letter in letters):
        return None
    return (f"-{letters}" if letters else "", glued or None)


def string_words(value: str) -> list[str]:
    """The words env splits a string into, read as the shell would (or at blanks when it cannot)."""
    try:
        return shlex.split(value)
    except ValueError:
        return value.split()


def split_env_string(words: Sequence[str], index: int) -> tuple[list[str], int] | None:
    """`env -S 'a b'` at words[index]: the words that replace it, with the string split and the
    flags glued before the `S` kept (`-iS 'a b'` gives `-i`, `a`, `b`), and how many words of
    `words` they replace (the option and, unless the string is glued on, the string). None when
    the word is no split option, or its string is missing."""
    split = split_option(words[index])
    if split is None:
        return None
    flags, glued = split
    if glued is None:
        if index + 1 >= len(words):
            return None
        return ([*([flags] if flags else []), *string_words(words[index + 1])], 2)
    return ([*([flags] if flags else []), *string_words(glued)], 1)


# The words a shell puts before a command, without `coproc` (which `command_start` reads with its
# NAME).
SHELL_PREFIXES = SHELL_KEYWORDS - {"coproc"}


def command_start(words: Sequence[str], start: int = 0) -> int:
    """Where the command name is, from `start`: assignments, shell prefixes (`{`, `!`, `if`...),
    `function NAME` and `coproc` (with its NAME, before a `{`) come before it."""
    while start < len(words):
        word = words[start]
        if ASSIGNMENT.match(word) or word in SHELL_PREFIXES:
            start += 1
        elif word == "function":
            start += 2
        elif word == "coproc":
            start += 2 if words[start + 2 : start + 3] == ["{"] else 1
        else:
            break
    return start


@dataclass(frozen=True)
class Unwrapped:
    """The command under a command's wrappers: its words, whether every wrapper's options could be
    followed (else `command` is the wrapper that stopped the reading, with its words), whether
    xargs adds words it reads from stdin, and whether its first word may be a variable or an option
    for env or sudo (`/a=b`), so that the program is a later one."""

    command: list[str]
    followed: bool = True
    stdin_words: bool = False
    unsure: bool = False


def unwrapped(words: Sequence[str]) -> Unwrapped:
    """The command under the WALKED wrappers of `words`, with their options, assignments and shell
    prefixes walked past by `option_words`. One pass: linear in the number of words."""
    start = command_start(words)
    stdin_words = unsure = False
    while start < len(words):
        name = os.path.basename(words[start])
        if name not in WALKED:
            break
        syntax = WRAPPER_SYNTAX[name]
        inner = option_words(syntax, words, start + 1)
        if inner is None:
            return Unwrapped(list(words[start:]), followed=False, stdin_words=stdin_words)
        if name == "xargs" and command_start(words, inner) == len(words):
            return Unwrapped(["echo"], stdin_words=True)  # xargs with no command runs echo
        stdin_words = stdin_words or name == "xargs"
        unsure = unsure or _may_read_on(syntax, words, inner)
        start = command_start(words, inner)
    return Unwrapped(list(words[start:]), stdin_words=stdin_words, unsure=unsure)


# The programs `runs_stdin_as_commands` reads the options of, to find the command each runs. Three
# places read this table: the shared test, pm_permissions' `_exec_syntax` (which looks a name up
# here before WRAPPER_SYNTAX) and prod_guard's `STDIN_READERS` (its names). Both guards walk their
# other wrappers with WRAPPER_SYNTAX. sudo's shell options are flags here (`sudo -s` starts a shell, and a command
# after them is still its command); doas is its entry above, with no flags, so `doas -n ls` has no
# command it can follow (the stricter reading of pm_permissions and prod_guard); screen's letters
# are screen(1)'s, and a lone `-` reads the commands from stdin.
READER_SYNTAX: Mapping[str, WrapperSyntax] = {
    "sudo": replace(
        WRAPPER_SYNTAX["sudo"],
        flags=WRAPPER_SYNTAX["sudo"].flags | {"-s", "-i", "--shell", "--login"},
    ),
    "doas": WRAPPER_SYNTAX["doas"],
    "screen": WrapperSyntax(
        flags=frozenset({"-", *(f"-{letter}" for letter in "aAdDfFilLmMOqQrRUvVxZ")}),
        valued=frozenset(f"-{letter}" for letter in "cehpsStTX"),
    ),
}
# Programs that start a shell when they are given no command (`chroot NEWROOT`, `unshare`, `pkexec`,
# `firejail`, `sg GROUP`, `nsenter`), and so read their input as commands. `operands` is how many
# words their options leave before the command (chroot's new root, sg's group). Not entries of
# WRAPPER_SYNTAX or READER_SYNTAX: pm and prod follow a name found there to the command it runs,
# and these are asked only whether a command is left. An option a table does not list ends the
# walk with no command (the stricter side).
SHELL_STARTERS = frozenset({"chroot", "unshare", "pkexec", "firejail", "sg", "nsenter"})
SHELL_STARTER_SYNTAX: Mapping[str, WrapperSyntax] = {
    # chroot(1), coreutils: `chroot [OPTION] NEWROOT [COMMAND [ARG]...]`; --groups=G_LIST and
    # --userspec=USER:GROUP take a value, --skip-chdir none. With no command it runs $SHELL -i.
    "chroot": _syntax(flags="--skip-chdir", valued="--groups --userspec", operands=1),
    # unshare(1), util-linux: its entry above (the options that take a value) and the namespace
    # and mapping options that take none, or one only with `=` (`--mount[=file]`).
    "unshare": replace(
        WRAPPER_SYNTAX["unshare"],
        flags=frozenset(
            (
                *("-m", "-u", "-i", "-n", "-p", "-U", "-C", "-T", "-f", "-r", "-c"),
                *("--mount", "--uts", "--ipc", "--net", "--pid", "--user", "--cgroup", "--time"),
                *("--fork", "--map-root-user", "--map-current-user", "--map-auto", "--keep-caps"),
                *("--kill-child", "--mount-proc"),
            )
        ),
    ),
    # pkexec(1), polkit: `pkexec [--version] [--disable-internal-agent] [--help] [--keep-cwd]
    # [--user username] PROGRAM [ARGUMENTS...]`; with no PROGRAM it runs the user's shell. Not
    # installed here: its upstream page, not read again.
    "pkexec": _syntax(flags="--disable-internal-agent --keep-cwd", valued="--user"),
    # firejail(1): every option is one word, a value follows `=`; with no program it starts a shell.
    # Only the sandbox switches that take no value are listed: any other option is read as one
    # it cannot follow. Not installed here: its upstream page, not read again.
    "firejail": _syntax(
        flags=(
            "--quiet --noprofile --private --private-dev --private-tmp --nonewprivs --noroot"
            " --nosound --no3d --novideo --nodbus"
        )
    ),
    # sg(1), shadow: `sg [-] [group [-c] command]`: `-` and the group come before the command.
    "sg": _syntax(flags="-", operands=1),
    # nsenter(1), util-linux: -t PID, -G gid and -S uid take a value; the namespace options and
    # --root, --wd and --wdns take one only with `=`.
    "nsenter": _syntax(
        flags=(
            "-a -m -u -i -n -p -C -U -T -r -w -W -e -F -Z --all --mount --uts --ipc --net --pid"
            " --cgroup --user --time --root --wd --wdns --env --no-fork --follow-context"
            " --preserve-credentials"
        ),
        valued="-t -G -S --target --setgid --setuid",
    ),
}
# The paths a command reads its stdin from, and make's short options with a file glued on.
STDIN_PATHS = frozenset({"-", "/dev/stdin", "/dev/fd/0", "/proc/self/fd/0"})
# `-f-`, `-sf/dev/stdin`. DOTALL: without it a newline in the word ends `.+` early, and the
# pattern backtracks over every f of `-fff...f` (quadratic).
MAKE_GLUED_FILE = re.compile(r"-[A-Za-z]*f(?P<path>.+)", re.DOTALL)
# parallel's argument separators: the words after one are its inputs, and maybe its commands.
INPUT_SOURCES = frozenset({":::", "::::", ":::+", "::::+"})
# The programs that read lines and put them after the command they are given, so a wrapper or a
# shell that command is runs a line as the command (`xargs env`, `xargs -I{} sh -c {}`).
INPUT_RUNNERS = frozenset({"xargs", "parallel"})
# su, runuser and script start a shell, or run their command string through one: a string runs what
# it says, which no guard follows past its first word, so each reads its input as commands whatever
# its options (pm's Ruling s2-6, now the shared rule).
_SHELL_FRONTENDS = frozenset({"su", "runuser", "script"})
# How many command strings deep (`sh -c "sh -c 'su -c su'"`) a string is read; a deeper one counts
# as running stdin.
MAX_STRING_DEPTH = 8

_REDIRECT = re.compile(r"\d*(?:<|>|&>)")
_REDIRECT_OPERATOR = re.compile(r"\d*(?:[<>]{1,3}[&|]?|&>{1,2})")
_STDIN_REDIRECT = re.compile(r"0?<")
_STDIN_FILES = ("/dev/stdin", "/dev/fd/", "/proc/self/fd/")
_SHELL_LONG_VALUE_OPTIONS = frozenset({"--rcfile", "--init-file"})  # `bash --rcfile file`


def _starts_a_shell(text: str) -> bool:
    """Whether the first word of a command string names a shell (`sh`, `/bin/bash -s`)."""
    first = text.lstrip("'\"").split(maxsplit=1)
    return bool(first) and os.path.basename(first[0].rstrip("'\"")) in SHELLS


# Counts the failures to load shell_words, so that only the first one is logged: every `-c` string
# asks again.
_SCANNER_FAILURES = itertools.count()


def _shell_words() -> ModuleType | None:
    """The shell_words scanner next to this file, loaded on first use, or None when it cannot be
    (a missing or damaged copy): a caller then reads what it cannot parse as running stdin."""
    try:
        scanner: ModuleType = importlib.import_module("hook_support").sibling("shell_words")
    except Exception:
        if next(_SCANNER_FAILURES) == 0:
            logging.exception("coven wrapper_commands: shell_words cannot be loaded")
        return None
    return scanner


class Tail(Sequence[str]):
    """The words of a command from `start` on, read in place: a line of wrappers is then read in
    linear time, where a copy of the words for each one would be quadratic. The guards give one to
    the shared test, which copies only for a slice (a shell, su or make asks for the rest)."""

    def __init__(self, words: Sequence[str], start: int) -> None:
        self._words, self._start = words, start

    def __len__(self) -> int:
        return len(self._words) - self._start

    @overload
    def __getitem__(self, index: int) -> str: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[str]: ...

    def __getitem__(self, index: int | slice) -> str | Sequence[str]:
        if isinstance(index, slice):
            return self._words[self._start :][index]  # a copy: only a shell or su asks
        if not 0 <= index < len(self):
            raise IndexError(index)
        return self._words[self._start + index]


def scanned_values(command: Any) -> list[str | None]:
    """The words of a simple command the scanner read, quotes dropped; None for a word that may
    expand. A brace (`{ sh; }`) is a word the scanner calls unknown, but it is no expansion."""
    return [word.raw if word.raw in SHELL_KEYWORDS else word.value for word in command.words]


def _string_reads_stdin(text: str, depth: int) -> bool:
    """Whether a command string (the value of `sh -c`, `su -c`, `script -c`) runs a command that
    reads its stdin as shell commands: its first word is a shell, or a command in it (`exec sh`,
    `true; sh`, `(sh)`, `sudo -s`) is one, read at `depth` strings deep. A string it cannot read
    counts as running stdin: one the scanner cannot follow (an unbalanced quote, a `$(...)`), a
    word that expands (`sh -c "$x"`), or one nested past MAX_STRING_DEPTH."""
    if _starts_a_shell(text):
        return True
    scanner = _shell_words()
    commands = (
        None if scanner is None or depth > MAX_STRING_DEPTH else scanner.simple_commands(text)
    )
    if commands is None:
        return True
    for command in commands:
        values = scanned_values(command)
        words = [value for value in values if value is not None]
        if len(words) < len(values) or (words and _command_reads_stdin(words, depth)):
            return True
    return False


def _command_reads_stdin(words: Sequence[str], depth: int) -> bool:
    """Whether a simple command of a command string runs stdin as shell commands, itself or
    through the wrappers before the command it runs (`exec sh`, `env A=1 sudo -s`, `time sh`).
    Under xargs or parallel (`xargs env`, `xargs sh -c {}`) a shell, or a wrapper left with no
    command, runs the lines they read as one: the rule the guards apply to a top-level xargs."""
    index = 0
    under_input = False  # xargs or parallel came before: the lines they read follow the command
    owes_command = False  # the wrapper before runs under them: with no command left it runs a line
    while index < len(words):
        start = _command_index(words, index, assignments=True)
        if start is None:
            return owes_command or any(_STDIN_REDIRECT.match(word) for word in words[index:])
        name = os.path.basename(words[start])
        if not name:  # an empty word (`nice ''`) is no program it can follow
            return True
        if name in SHELL_KEYWORDS:
            index = start + 1
            continue
        if _reads_stdin(Tail(words, start), depth) or (under_input and name in SHELLS):
            return True
        syntax = READER_SYNTAX.get(name, WRAPPER_SYNTAX.get(name))
        if syntax is None:
            return under_input and name in WRAPPERS  # a wrapper it has no options for
        following = option_words(syntax, words, start + 1)
        if following is None or _may_read_on(syntax, words, following):
            return True  # an option or a word it cannot follow: it may run any command
        owes_command = under_input
        under_input = under_input or name in INPUT_RUNNERS
        index = following
    return owes_command


def _skip_redirects(words: Sequence[str], index: int) -> int:
    """The index of the first word from `index` that is not a redirect (or a redirect's target)."""
    while index < len(words) and _REDIRECT.match(words[index]):
        index += 2 if _REDIRECT_OPERATOR.fullmatch(words[index]) else 1
    return index


def _after_option(words: Sequence[str], index: int) -> int | None:
    """The index after the option word at `index` and the values it takes, in order: `--rcfile`
    takes one word, and each `o` or `O` of a short cluster takes one (`-o pipefail`, `-eo
    pipefail`, `-cO extglob`, `-oO a b`). None when the values run out or a letter of the
    cluster cannot be read."""
    word = words[index]
    if word[1:2] == "-":
        values = int(word in _SHELL_LONG_VALUE_OPTIONS)
    elif word[1:].isascii() and word[1:].isalpha():
        values = word.count("o") + word.count("O")
    else:
        return None
    index += 1
    for _ in range(values):
        index = _skip_redirects(words, index)
        if index >= len(words):
            return None
        index += 1
    return index


def _first_operand(words: Sequence[str], start: int) -> str | None:
    """The first operand of a shell's words from `start` (just after its `-c` and the values the
    cluster took): the command string, past option words (`-x`, `-l`, `-o pipefail`, `--norc`),
    redirects, and past `--` or `-` (which end the options). None when no operand follows or an
    option cannot be read."""
    index = _skip_redirects(words, start)
    while index < len(words):
        word = words[index]
        if word in ("--", "-"):
            return words[index + 1] if index + 1 < len(words) else None
        if word[:1] not in ("-", "+"):
            return word
        after = _after_option(words, index)
        if after is None:
            return None
        index = _skip_redirects(words, after)
    return None


def _shell_reads_stdin(words: Sequence[str], depth: int = 0) -> bool:
    """Whether a shell given the words after its name reads its program from stdin: a stdin
    redirect, `-` or `-s` before a `-c` or a script argument, or a script that is stdin
    (`/dev/stdin`, `/dev/fd/0`). A `-c` string is not stdin, unless it runs a shell
    (`sh -c sh`, `sh -c 'exec sh'`: `_string_reads_stdin`); the string is the first operand after
    `-c`, past the values its cluster takes, options and `--` (`bash -co posix sh`, `sh -c --
    'exec sh'`), and none counts as stdin. Words it cannot read count as stdin."""
    index = 0
    while index < len(words):
        word = words[index]
        if word == "-" or _STDIN_REDIRECT.match(word):
            return True
        if _REDIRECT.match(word):
            index += 2 if _REDIRECT_OPERATOR.fullmatch(word) else 1
        elif word[:1] not in ("-", "+"):
            return word.startswith(_STDIN_FILES)  # a script, which may be stdin itself
        elif word[1:2] != "-" and "s" in word:
            return True
        else:
            after = _after_option(words, index)
            if after is None:
                return True
            if word[1:2] != "-" and "c" in word:
                operand = _first_operand(words, after)
                return operand is None or _string_reads_stdin(operand, depth + 1)
            index = after
    return True


def _make_reads_stdin_file(words: Sequence[str]) -> bool:
    """Whether make's words name stdin as its makefile: a stdin path as a word, after `=`
    (`--file=-`), or glued on (`-f-`, `-sf/dev/stdin`)."""
    for word in words[1:]:
        if word.startswith("--"):
            path = word.partition("=")[2]
        else:
            glued = MAKE_GLUED_FILE.fullmatch(word)
            path = glued["path"] if glued else ""
        if word in STDIN_PATHS or path in STDIN_PATHS:
            return True
    return False


def _command_index(words: Sequence[str], index: int, assignments: bool) -> int | None:
    """Where the command is, from `index` (just after a wrapper's options), or None when none
    follows: redirects (`>out`, or a bare `>` and its target) and, with `assignments`, `NAME=value`
    words come before it, and a stdin redirect leaves none (the stricter side)."""
    while index < len(words):
        word = words[index]
        if _STDIN_REDIRECT.match(word):
            return None
        if _REDIRECT.match(word):
            index += 2 if _REDIRECT_OPERATOR.fullmatch(word) else 1
        elif assignments and ASSIGNMENT.match(word):
            index += 1
        else:
            return index
    return None


def _runs_no_command(name: str, words: Sequence[str]) -> bool:
    """Whether the words of sudo, doas or screen hold no command after their options: an option
    the table does not list, or nothing left but redirects (and assignments: doas has no entry
    for them, but `doas A=1` runs nothing)."""
    syntax = READER_SYNTAX[name]
    index = option_words(syntax, words, 1)
    assignments = syntax.assignments or name == "doas"
    return index is None or _command_index(words, index, assignments) is None


def _parallel_has_no_command(words: Sequence[str]) -> bool:
    """Whether parallel's words hold no command: none after its options and redirects and
    assignments, or arguments (`:::`) first, so it runs its input lines."""
    start = option_words(WRAPPER_SYNTAX["parallel"], words, 1)
    if start is None:
        return True
    index = _command_index(words, start, assignments=True)
    return index is None or words[index] in INPUT_SOURCES


def _sg_string_reads_stdin(words: Sequence[str], command: int, depth: int) -> bool | None:
    """Whether the command string sg gets at words[command] (just after its group) runs a shell on
    its input: sg(1) passes its command to `/bin/sh -c`, as `-c COMMAND` or as one operand, which
    may hold several words (`sg grp 'sh -s'`). None when the operand is a plain word, which the
    walk of the command it starts reads as it does for any starter."""
    if words[command] == "-c":
        if command + 1 >= len(words):
            return True  # a `-c` with no command: the stricter side
        return _string_reads_stdin(words[command + 1], depth + 1) or _command_reads_stdin(
            Tail(words, command + 1), depth + 1
        )
    if any(char.isspace() for char in words[command]):
        return _string_reads_stdin(words[command], depth + 1)
    return None


def _shell_starter_reads_stdin(words: Sequence[str], depth: int) -> bool:
    """Whether the shell starter at words[0] (`chroot /r`, `unshare`, `sg grp`) starts a shell on
    its input: no command is left after its options and operands, or the command it starts runs
    its input as commands (`pkexec sh`, `chroot /r su`, `pkexec env sh`, `chroot /r sudo sh`: the
    command is read past its wrappers, as a command string's is) or is a command string of sg's
    (`sg grp -c sh`). A starter that starts a starter is followed in this loop; each hop counts as
    one string deeper, and past MAX_STRING_DEPTH of them the line counts as running a shell (the
    stricter side, and a guard that asks this of every word of a line of starters reads each at
    most MAX_STRING_DEPTH words further on)."""
    start = 0
    while depth <= MAX_STRING_DEPTH:
        name = os.path.basename(words[start])
        if name not in SHELL_STARTERS:
            return _command_reads_stdin(Tail(words, start), depth + 1)
        index = option_words(SHELL_STARTER_SYNTAX[name], words, start + 1)
        command = None if index is None else _command_index(words, index, assignments=False)
        if command is None:
            return True
        if name == "sg" and (string := _sg_string_reads_stdin(words, command, depth)) is not None:
            return string
        start, depth = command, depth + 1
    return True


def _busybox_reads_stdin(words: Sequence[str], depth: int) -> bool:
    """Whether `busybox APPLET ...` reads its input as commands: the applet is the receiver, the
    first word after busybox that is no option (`busybox sh`, `busybox chroot /r`), `login` is a
    shell, and no applet is no program. One walk for a line of busyboxes, so each word is read
    once."""
    start: int | None = 0
    while start is not None and os.path.basename(words[start]) == "busybox":
        start = next(
            (at for at in range(start + 1, len(words)) if not words[at].startswith("-")), None
        )
    if start is None:
        return False
    if os.path.basename(words[start]) == "login":
        return True
    return _reads_stdin(Tail(words, start), depth)


def _reads_stdin(words: Sequence[str], depth: int) -> bool:
    """`runs_stdin_as_commands` for a receiver read `depth` command strings deep."""
    if not words:
        return False
    name = os.path.basename(words[0])
    if name in SHELLS:
        return _shell_reads_stdin(words[1:], depth)
    if name == "eval":
        return True
    if name == "make":
        return _make_reads_stdin_file(words)
    if name in _SHELL_FRONTENDS:
        return True
    if name in SHELL_STARTERS:
        return _shell_starter_reads_stdin(words, depth)
    if name == "busybox":
        return _busybox_reads_stdin(words, depth)
    if name in READER_SYNTAX:
        return _runs_no_command(name, words)
    return name == "parallel" and _parallel_has_no_command(words)


def runs_stdin_as_commands(words: Sequence[str]) -> bool:
    """Whether a program that is fed text runs it as shell commands, given the receiver's words
    (`words[0]` is its name or path, after a guard's own walk past `nice`, `env` and the like).

    True for a shell that reads its program from stdin, `eval`, `make` given a makefile from stdin,
    `su`, `runuser` and `script` whatever their options (a command string runs what it says, and
    no guard follows it past its first word), `sudo`, `doas` and `screen` with no command after
    their options, `parallel` with no command, a SHELL_STARTERS name (`chroot /r`, `unshare`) with
    no command after its options and operands, and `busybox` with `login` or a receiver that is
    one as its applet. A shell's `-c` string is read whole, up to MAX_STRING_DEPTH strings deep:
    `sh -c 'exec sh'` runs a shell, `sh -c ls` does not, and a string it cannot read (an
    expansion, an unbalanced quote) counts as running one. False for any other name: each guard
    keeps its own rule for those. Never raises."""
    return _reads_stdin(words, 0)


# Commands that run a program named later in their arguments (`uv run ssh`, `uvx`, `pipx run`,
# `python -m`, `poetry run`, `hatch run`, `pdm run`, `conda run -n env`, `mise exec --`, `direnv
# exec <dir>`, `nix-shell --run '...'`, `nix develop -c`, `nix shell <installable> -c`): the words
# after which the program comes.
LAUNCHER_RUN_WORDS = {
    **dict.fromkeys(("uv", "poetry", "hatch", "pdm", "conda"), frozenset({"run"})),
    "mise": frozenset({"--"}),
    "direnv": frozenset({"exec"}),
    "nix": frozenset({"-c", "--command"}),
    "nix-shell": frozenset({"--run", "--command"}),
}
LAUNCHERS = frozenset({"uvx", "pipx", *LAUNCHER_RUN_WORDS})
