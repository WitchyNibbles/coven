"""wrapper_commands: the one wrapper name and option table that prod_guard, opencode_server_guard and
pm_permissions read. The table follows the real programs (the man page of this machine where there
is one, else the upstream page named in `wrapper_commands.py`), so an option an old copy listed
wrongly is corrected here, and the word after a flag is still the command. How each guard follows
the table is its own; the corpus (`test_guard_corpus.py`) pins the verdicts."""

import io
import itertools
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import NamedTuple

import corpus_harness as harness
import pytest
from support import cpu_clock, load_module

table = harness.TABLES["wrapper_commands"]
opencode = harness.TABLES["opencode_server_guard"]
pm = harness.TABLES["pm_permissions"]
prod = harness.TABLES["prod_guard"]

# The wrappers pm_permissions followed before the table was shared, with a table that listed every
# option it followed.
PM_WALKED = {
    "env",
    "nice",
    "nohup",
    "builtin",
    "time",
    "timeout",
    "command",
    "exec",
    "sudo",
    "xargs",
}
# The names of the three old copies: prod's WRAPPERS, pm's WRAPPERS and EXEC_WRAPPERS, and the
# keys of opencode's OPTION_SYNTAX. Every one is a name of the shared table.
OLD_PROD = {
    *("exec", "env", "nohup", "command", "builtin", "sudo", "doas", "setsid", "time", "timeout"),
    *("xargs", "nice", "stdbuf", "watch", "parallel", "npx", "bunx", "script", "screen", "tmux"),
    *("flock", "systemd-run", "runuser", "su", "busybox", "chrt", "ionice", "taskset", "strace"),
    *("ltrace", "unbuffer", "unshare", "setpriv", "eval", "coproc", "{", "}", "!", "if", "then"),
    *("else", "elif", "do", "while", "until", "sh", "bash", "zsh", "dash", "fish", "ksh", "ash"),
    *("hush", "csh", "tcsh"),
}
OLD_PM = {
    *("bash", "sh", "zsh", "dash", "ksh", "mksh", "ash", "fish", "csh", "tcsh", "eval", "exec"),
    *("builtin", "xargs", "env", "command", "nohup", "time", "sudo", "nice", "timeout", "make"),
    *("trap", "setsid", "stdbuf", "ionice", "flock", "taskset", "chrt", "unshare", "nsenter"),
    *("script", "doas", "su", "runuser", "chroot", "watch", "strace", "ltrace", "nocache"),
    *("unbuffer", "faketime", "firejail", "systemd-run", "sg", "numactl", "cgexec", "parallel"),
    *("proxychains", "proxychains4", "torsocks", "pkexec", "ssh", "busybox"),
}
OLD_OPENCODE = {
    *("env", "exec", "command", "builtin", "nice", "nohup", "time", "timeout", "sudo", "doas"),
    *("stdbuf", "setsid", "ionice", "xargs", "watch", "unbuffer", "npx", "bunx", "pnpx", "taskset"),
    *("chrt", "flock", "unshare", "setpriv", "runuser", "strace", "ltrace", "parallel"),
    *("systemd-run", "busybox"),
}


@pytest.mark.parametrize("name", sorted(OLD_PROD | OLD_PM | OLD_OPENCODE))
def test_every_name_of_an_old_copy_is_a_wrapper_of_the_table(name: str) -> None:
    assert name in table.WRAPPERS


@pytest.mark.parametrize("name", sorted(table.WRAPPER_SYNTAX))
def test_every_name_with_a_table_is_a_wrapper(name: str) -> None:
    assert name in table.WRAPPERS


def test_the_table_has_every_name_opencode_walked_past() -> None:
    assert set(table.WRAPPER_SYNTAX) >= OLD_OPENCODE


def test_the_walked_names_are_the_ten_pm_followed_and_each_has_a_table() -> None:
    assert table.WALKED == PM_WALKED
    assert table.WALKED <= set(table.WRAPPER_SYNTAX)


@pytest.mark.parametrize("name", sorted(table.WALKED - {"nohup", "builtin", "nice"}))
def test_a_full_table_lists_flags(name: str) -> None:
    """`nohup` and `builtin` have no option, and `nice`'s are -n and a number."""
    assert table.WRAPPER_SYNTAX[name].flags


@pytest.mark.parametrize("name", sorted(table.WRAPPER_SYNTAX))
def test_an_option_is_valued_or_a_flag_never_both_and_starts_with_a_dash(name: str) -> None:
    syntax = table.WRAPPER_SYNTAX[name]
    assert not syntax.flags & syntax.valued
    assert all(option.startswith("-") for option in syntax.flags | syntax.valued)


@pytest.mark.parametrize(
    "name", ["nsenter", "chroot", "nocache", "faketime", "firejail", "sg", "numactl", "cgexec"]
)
def test_a_name_in_no_old_walk_is_a_wrapper_but_has_no_table(name: str) -> None:
    assert name in table.WRAPPERS
    assert name in table.EXEC_WRAPPERS
    assert name not in table.WALKED
    assert name not in table.WRAPPER_SYNTAX


def test_the_union_adds_the_names_one_copy_had() -> None:
    added = {"make", "trap", "pnpx", "mksh", "nsenter", "chroot", "nocache", "faketime", "firejail"}
    added |= {"sg", "numactl", "cgexec", "proxychains", "proxychains4", "torsocks", "pkexec", "ssh"}
    assert added <= table.WRAPPERS
    assert "mksh" in table.SHELLS
    assert "hush" in table.SHELLS


def test_the_shell_words_before_a_command_are_not_pm_wrappers() -> None:
    assert not table.SHELL_KEYWORDS & pm.WRAPPERS
    assert pm.WRAPPERS | table.SHELL_KEYWORDS == table.WRAPPERS


# One line per option of the table that an old copy had wrongly or that was added from the real
# program: the program, the option, and what its man page says. `page` is the page read on this
# machine, or the upstream page when the program is not installed.
class Option(NamedTuple):
    name: str
    option: str
    page: str


VALUED = [
    Option("sudo", "--host", "sudo(8): -h host, --host=host"),
    Option("sudo", "--chroot", "sudo(8): -R directory, --chroot=directory"),
    Option("sudo", "--role", "sudo(8): -r role, --role=role"),
    Option("sudo", "--type", "sudo(8): -t type, --type=type"),
    Option("sudo", "--other-user", "sudo(8): -U user, --other-user=user"),
    Option("sudo", "--command-timeout", "sudo(8): -T timeout, --command-timeout=timeout"),
    Option("sudo", "--close-from", "sudo(8): -C num, --close-from=num"),
    Option("xargs", "--max-chars", "xargs(1): -s max-chars, --max-chars=max-chars"),
    Option("xargs", "--process-slot-var", "xargs(1): --process-slot-var=name"),
    Option("stdbuf", "--output", "stdbuf(1): -o, --output=MODE"),
    Option("stdbuf", "-e", "stdbuf(1): -e, --error=MODE"),
    Option("chrt", "-T", "chrt(1): -T, --sched-runtime nanoseconds"),
    Option("chrt", "-D", "chrt(1): -D, --sched-deadline nanoseconds"),
    Option("flock", "--wait", "flock(1): -w, --wait, --timeout seconds"),
    Option("unshare", "--setgroups", "unshare(1): --setgroups allow|deny"),
    Option("unshare", "--map-group", "unshare(1): --map-group=gid|name"),
    Option("unshare", "--boottime", "unshare(1): --boottime offset"),
    Option("runuser", "--session-command", "runuser(1): --session-command=command"),
    Option("systemd-run", "-H", "systemd-run(1): -H, --host="),
    Option("systemd-run", "--nice", "systemd-run(1): --nice="),
    Option("systemd-run", "--service-type", "systemd-run(1): --service-type="),
    Option("ionice", "--classdata", "ionice(1): -n, --classdata level"),
    Option("watch", "-q", "watch(1): -q, --equexit <cycles>"),
    Option("timeout", "-s", "timeout(1): -s, --signal=SIGNAL"),
    Option("nice", "--adjustment", "nice(1): -n, --adjustment=N"),
    Option("env", "-C", "env(1): -C, --chdir=DIR"),
    Option("parallel", "--joblog", "GNU parallel manual: --joblog logfile (not installed here)"),
]
# An option a copy listed as valued and the program takes no separate value for: a flag, so the
# word after it is the command.
NOT_VALUED = [
    Option("ionice", "-t", "ionice(1): -t, --ignore takes no value"),
    Option("watch", "-d", "watch(1): -d, --differences[=permanent] takes its value glued on"),
    Option("runuser", "-l", "runuser(1): -, -l, --login takes no value"),
    Option("systemd-run", "-G", "systemd-run(1): -G, --collect takes no value"),
    Option("xargs", "--max-lines", "xargs(1): -l[max-lines], --max-lines[=max-lines]"),
    Option("xargs", "--eof", "xargs(1): -e[eof-str], --eof[=eof-str]"),
    Option("unshare", "--mount", "unshare(1): -m, --mount[=file]"),
    Option("sudo", "-h", "sudo(8): -h alone is --help; its host is glued on"),
]


@pytest.mark.parametrize("entry", VALUED, ids=lambda entry: f"{entry.name} {entry.option}")
def test_an_option_the_program_gives_a_value_is_valued(entry: Option) -> None:
    assert entry.option in table.WRAPPER_SYNTAX[entry.name].valued, entry.page


@pytest.mark.parametrize("entry", NOT_VALUED, ids=lambda entry: f"{entry.name} {entry.option}")
def test_an_option_the_program_takes_no_value_for_is_not_valued(entry: Option) -> None:
    assert entry.option not in table.WRAPPER_SYNTAX[entry.name].valued, entry.page


@pytest.mark.parametrize(
    ("name", "option"),
    [("timeout", "-p"), ("timeout", "-f"), ("sudo", "-s"), ("sudo", "-i"), ("sudo", "-h")]
    + [("env", "-S"), ("env", "--split-string"), ("xargs", "-l"), ("xargs", "--max-lines")],
)
def test_an_option_a_guard_cannot_follow_is_in_neither_set(name: str, option: str) -> None:
    """`timeout` has no -p and no -f; the others run a shell, a string, or take a value only
    glued on, so a guard that sees one reads the wrapper's words whole."""
    syntax = table.WRAPPER_SYNTAX[name]
    assert option not in syntax.flags
    assert option not in syntax.valued


# --- the word after a flag is the command --------------------------------------------------


@pytest.mark.parametrize(
    "words",
    [
        ["ionice", "-t", "opencode", "db"],
        ["watch", "-d", "opencode", "db"],
        ["runuser", "-l", "opencode", "db"],
        ["systemd-run", "-G", "opencode", "db"],
        ["xargs", "--max-lines", "opencode", "db"],
        ["sudo", "-h", "opencode", "db"],
    ],
)
def test_opencode_reads_the_word_after_a_flag_as_the_command(words: list[str]) -> None:
    unwrapped, start = opencode._unwrap(words)
    assert unwrapped[start] == "opencode"


@pytest.mark.parametrize(
    "words",
    [
        ["ionice", "-c", "3", "opencode", "db"],
        ["sudo", "--host", "h", "opencode", "db"],
        ["sudo", "--role", "r", "-u", "root", "opencode", "db"],
        ["xargs", "--max-chars", "10", "opencode", "db"],
        ["xargs", "--process-slot-var", "S", "opencode", "db"],
        ["chrt", "-T", "5", "0", "opencode", "db"],
        ["flock", "--wait", "5", "lock", "opencode", "db"],
        ["unshare", "--setgroups", "deny", "opencode", "db"],
        ["systemd-run", "-H", "h", "opencode", "db"],
        ["stdbuf", "--output", "L", "opencode", "db"],
        ["parallel", "--joblog", "j", "opencode", "db"],
    ],
)
def test_opencode_goes_past_an_option_the_program_gives_a_value(words: list[str]) -> None:
    unwrapped, start = opencode._unwrap(words)
    assert unwrapped[start] == "opencode"


def readings(words: list[str]) -> list[tuple[str, ...]]:
    """The commands opencode judges for `words`: the one the table gives, then one for each valued
    option read as a flag."""
    argv = opencode.Argv(tuple(words))
    return [argv.command, *(each.command for each in argv.loose_readings)]


@pytest.mark.parametrize(
    "words",
    [
        ["chrt", "-D", "opencode", "db"],
        ["chrt", "--sched-deadline", "opencode", "db"],
        ["chrt", "-P", "opencode", "db"],
        ["chrt", "--sched-period", "opencode", "db"],
        ["chrt", "-T", "opencode", "db"],
        ["chrt", "--sched-runtime", "opencode", "db"],
        ["flock", "--wait", "opencode", "db"],
        ["sudo", "-u", "root", "chrt", "-D", "opencode", "db"],
        ["env", "-i", "flock", "--wait", "opencode", "db"],
    ],
)
def test_opencode_also_reads_a_valued_option_as_a_flag(words: list[str]) -> None:
    """The table follows the program (`chrt -D` takes a number of nanoseconds), but opencode also
    reads the option as a flag, as it did before the table: the word the option swallowed then
    stays in the words the command is judged from (`db` runs with `opencode` named in them), where
    the table's own reading leaves no command."""
    assert readings(words)[0] == ()
    assert ("db",) in readings(words)


def test_opencode_reads_an_option_with_no_bare_value_once() -> None:
    assert readings(["sudo", "-u", "-x", "ls"]) == [("ls",)]
    assert readings(["ls", "-u", "root"]) == [("ls", "-u", "root")]
    assert readings(["chrt", "-f", "10", "ls"]) == [("ls",)]


def test_opencode_reads_each_valued_option_in_turn() -> None:
    words = ["nice", "-n", "5", "timeout", "-k", "9", "5", "ls"]
    assert readings(words) == [("ls",), ("5", "timeout", "-k", "9", "5", "ls"), ("5", "ls")]


@pytest.mark.parametrize(
    ("words", "command"),
    [
        (["sudo", "-u", "root", "--host", "h", "git", "push"], ["git", "push"]),
        (["sudo", "--chroot", "/r", "git", "push"], ["git", "push"]),
        (["xargs", "--max-chars", "10", "git", "push"], ["git", "push"]),
        (["timeout", "-k", "5", "-s", "KILL", "9", "git", "push"], ["git", "push"]),
        (["env", "-i", "-u", "X", "A=1", "git", "push"], ["git", "push"]),
        (["nice", "-n", "5", "git", "push"], ["git", "push"]),
    ],
)
def test_pm_follows_a_walked_wrapper_through_the_table(
    words: list[str], command: list[str]
) -> None:
    unwrapped = pm._unwrapped(words)
    assert unwrapped.followed
    assert unwrapped.command == command


@pytest.mark.parametrize(
    "words",
    [
        ["xargs", "--max-lines", "1", "git", "push", "-f"],
        ["xargs", "--eof", "x", "git", "push", "-f"],
        ["sudo", "-s", "git", "push", "-f"],
        ["env", "-S", "git push -f"],
        ["timeout", "-p", "5", "git", "push", "-f"],
    ],
)
def test_pm_reads_the_words_of_an_option_the_table_leaves_out_whole(words: list[str]) -> None:
    assert not pm._unwrapped(words).followed
    assert pm._segment_is_guarded(words)


@pytest.mark.parametrize(
    "name", ["nsenter", "chroot", "nocache", "faketime", "firejail", "sg", "numactl", "cgexec"]
)
def test_pm_reads_a_name_in_no_old_walk_whole_and_never_walks_it(name: str) -> None:
    words = [name, "-x", "git", "push", "-f"]
    assert pm._unwrapped(words).command[0] == name
    assert pm._segment_is_guarded(words)


@pytest.mark.parametrize("name", ["npx", "bunx", "pnpx", "tmux", "screen"])
def test_pm_judges_the_names_the_union_adds_as_wrappers(name: str) -> None:
    assert name in pm.EXEC_WRAPPERS
    assert pm._segment_is_guarded([name, "git", "push", "-f"])


def test_pm_reads_parallel_through_the_table() -> None:
    shared = table.WRAPPER_SYNTAX["parallel"]
    assert (pm.PARALLEL_SYNTAX.flags, pm.PARALLEL_SYNTAX.valued) == (shared.flags, shared.valued)
    assert pm._parallel_runs_its_input(["parallel", "-j", "2", "echo", "x"]) is False
    assert pm._parallel_runs_its_input(["parallel", "-l", "2", "echo", "x"]) is True


# --- prod: the read-only unwrapping --------------------------------------------------------


class Word(NamedTuple):
    raw: str
    value: str


def words_of(*words: str) -> list[Word]:
    return [Word(each, each.strip("'\"")) for each in words]


@pytest.mark.parametrize(
    ("words", "end"),
    [
        (("timeout", "5", "grep"), 2),
        (("timeout", "-k", "5", "-s", "KILL", "9m", "grep"), 6),
        (("nice", "grep"), 1),
        (("nice", "-n", "5", "grep"), 3),
        (("nice", "-5", "grep"), 2),
        (("env", "-i", "LC_ALL=C", "grep"), 3),
        (("env", "-u", "X", "grep"), 3),
        (("command", "grep"), 1),
    ],
)
def test_prod_reads_past_the_options_it_followed_before(words: tuple[str, ...], end: int) -> None:
    assert prod._wrapper_end(words_of(*words)) == end


@pytest.mark.parametrize(
    "words",
    [
        ("timeout", "--signal", "TERM", "5", "grep"),
        ("timeout", "-v", "5", "grep"),
        ("timeout", "x", "grep"),
        ("nice", "--adjustment=5", "grep"),
        ("nice", "-n", "x", "grep"),
        ("env", "grep"),
        ("env", "-C", "d", "grep"),
        ("env", "-S", "grep x"),
        ("env", "-u", "$X", "grep"),
        ("env", "FOO=1", "grep"),
        ("command", "-v", "grep"),
        ("sudo", "grep"),
        ("grep", "x"),
    ],
)
def test_prod_reads_past_nothing_else(words: tuple[str, ...]) -> None:
    assert prod._wrapper_end(words_of(*words)) == 0


def test_prod_reads_nice_past_one_option_only() -> None:
    """A second option is one it does not read past (`nice -n 5 -n 3`)."""
    assert prod._wrapper_end(words_of("nice", "-n", "5", "-n", "3", "grep")) == 0
    assert prod._wrapper_end(words_of("nice", "-5", "-n", "3", "grep")) == 0


# --- the shared option walker and the reads-its-input test ---------------------------------------

# The new names pm reads (it no longer reads MAKE_GLUED_FILE or COMMAND_STRING_OPTIONS, so its
# damaged-hooks stub does not define them).
NEW_NAMES = (
    "option_words",
    "READER_SYNTAX",
    "STDIN_PATHS",
    "INPUT_SOURCES",
    "runs_stdin_as_commands",
)


@pytest.mark.parametrize(
    ("name", "words", "end"),
    [
        ("nice", ["nice", "-5", "sh"], 2),  # the numeric option is read: the command is `sh`
        ("nice", ["nice", "-n", "5", "sh"], 3),
        ("nice", ["nice", "-n5", "sh"], 2),
        ("nice", ["nice", "--adjustment=5", "sh"], 2),
        ("nice", ["nice", "sh"], 1),
        ("nice", ["nice"], 1),
        ("nice", ["nice", "--", "-5"], 2),
        ("timeout", ["timeout", "-s", "KILL", "5", "sh"], 4),
        ("env", ["env", "-u", "X", "A=1", "sh"], 4),
        ("sudo", ["sudo", "-u", "me", "ls"], 3),
        ("sudo", ["sudo", "-n", "A=1", "ls"], 3),
        ("sudo", ["sudo", "-h", "h", "ls"], None),  # an option the table does not list
        # env reads a lone dash after the end of its options, and any word with a `=` as a variable
        ("env", ["env", "--", "-", "ls"], 3),
        ("env", ["env", "-i", "--", "-", "A=1", "ls"], 5),
        ("env", ["env", "--", "ls", "-"], 2),
        ("env", ["env", "a.b=1", "x y=1", "ls"], 3),
        ("env", ["env", "--", "-x=1", "ls"], 3),
        ("env", ["env", "a.b=1", "-n", "ls"], 2),  # no option of env's follows a variable
        ("sudo", ["sudo", "a.b=1", "ls"], 2),
        # sudo reads options again after a variable
        ("sudo", ["sudo", "A=1", "-u", "me", "ls"], 4),
        ("sudo", ["sudo", "a.b=1", "-n", "B=2", "--", "ls"], 5),
        ("sudo", ["sudo", "A=1", "-Z", "ls"], None),
        # a path or a word that expands may be the program: the walk stops at it
        ("env", ["env", "/a=b", "ls"], 1),
        ("env", ["env", "a.b=/x", "ls"], 1),
        ("env", ["env", "$X=1", "ls"], 1),
        ("sudo", ["sudo", "/a=b", "ls"], 1),
        # no other wrapper takes a variable, nor a dash after the end of its options
        ("nice", ["nice", "a.b=1", "ls"], 1),
        ("nice", ["nice", "--", "-", "ls"], 2),
        ("nice", ["nice", "-n"], None),  # a valued option with no value
        ("nice", ["nice", "-x", "sh"], None),
        ("nice", ["nice", "--unknown", "sh"], None),
    ],
)
def test_the_walker_returns_where_the_command_starts(
    name: str, words: list[str], end: int | None
) -> None:
    assert table.option_words(table.WRAPPER_SYNTAX[name], words, 1) == end
    assert table.option_words(table.WRAPPER_SYNTAX[name], tuple(words), 1) == end


@pytest.mark.parametrize(
    ("words", "unsure"),
    [
        (["env", "/a=b", "ls"], True),
        (["env", "a.b=/x", "ls"], True),
        (["nice", "env", "-i", "$X=1", "ls"], True),
        (["sudo", "./a=b", "ls"], True),
        (["sudo", "A=1", "-D/x", "ls"], True),
        (["sudo", "A=1", "-u$X", "ls"], True),
        (["sudo", "/a=b", "ls"], False),  # sudo runs it
        (["nice", "/a=b", "ls"], False),
        (["env", "A=1", "ls", "/a=b"], False),
        (["/a=b", "ls"], False),
    ],
)
def test_the_walk_says_when_the_program_may_be_a_later_word(words: list[str], unsure: bool) -> None:
    assert table.unwrapped(words).unsure is unsure


@pytest.mark.parametrize("name", sorted(table.WRAPPER_SYNTAX))
@pytest.mark.parametrize(
    "rest",
    [
        [],
        ["ls"],
        ["-n", "5", "ls"],
        ["-5", "ls"],
        ["-s", "ls"],
        ["-x", "ls"],
        ["--", "ls"],
        ["--user=x", "ls"],
        ["--user", "x", "ls"],
        ["-u", "x", "A=1", "ls"],
        ["-qc", "ls"],
        ["-"],
        ["-j2", "echo"],
        ["-n"],
    ],
)
def test_pm_follows_a_walked_wrapper_as_the_shared_walker_does(name: str, rest: list[str]) -> None:
    """pm's `_unwrapped` reads the options with the shared walker and nothing else: the command it
    finds is where the walker says the options end (xargs with no command runs echo)."""
    words = [name, *rest]
    end = table.option_words(table.WRAPPER_SYNTAX[name], words, 1)
    unwrapped = pm._unwrapped(words)
    if name not in table.WALKED:
        assert unwrapped.command == words
    elif end is None:
        assert not unwrapped.followed
        assert unwrapped.command == words
    elif name == "xargs" and end == len(words):
        assert unwrapped.command == ["echo"]
    else:
        assert unwrapped.command == words[end:]


def test_the_readers_table_names_sudo_doas_and_screen() -> None:
    assert set(table.READER_SYNTAX) == {"sudo", "doas", "screen"}


def test_sudo_reads_its_shell_options_as_flags_and_nothing_else_differs() -> None:
    shared, reader = table.WRAPPER_SYNTAX["sudo"], table.READER_SYNTAX["sudo"]
    assert reader.flags == shared.flags | {"-s", "-i", "--shell", "--login"}
    assert reader.valued == shared.valued
    assert reader.assignments is shared.assignments


def test_doas_is_its_wrapper_entry_with_no_flags() -> None:
    """`doas -n ls` is no command: the stricter guard reads `-n` as an option it cannot follow."""
    assert table.READER_SYNTAX["doas"] == table.WRAPPER_SYNTAX["doas"]
    assert table.READER_SYNTAX["doas"].flags == frozenset()


def test_screen_is_the_letters_pm_had() -> None:
    screen = table.READER_SYNTAX["screen"]
    assert screen.flags == {"-", *(f"-{letter}" for letter in "aAdDfFilLmMOqQrRUvVxZ")}
    assert screen.valued == {f"-{letter}" for letter in "cehpsStTX"}


def test_the_shell_starters_are_six_names_each_with_the_options_of_its_program() -> None:
    assert table.SHELL_STARTERS == {"chroot", "unshare", "pkexec", "firejail", "sg", "nsenter"}
    assert set(table.SHELL_STARTER_SYNTAX) == table.SHELL_STARTERS


def test_a_shell_starter_takes_the_operands_its_program_does() -> None:
    operands = {name: table.SHELL_STARTER_SYNTAX[name].operands for name in table.SHELL_STARTERS}
    assert operands == {
        "chroot": 1,
        "sg": 1,
        "unshare": 0,
        "pkexec": 0,
        "firejail": 0,
        "nsenter": 0,
    }


def test_the_shell_starters_leave_the_wrapper_and_reader_tables_as_they_were() -> None:
    """pm and prod read WRAPPER_SYNTAX and READER_SYNTAX to follow a wrapper: a name added there
    would move their verdicts toward allow."""
    assert not table.SHELL_STARTERS & set(table.READER_SYNTAX)
    assert not {"chroot", "sg", "nsenter", "pkexec", "firejail"} & set(table.WRAPPER_SYNTAX)
    assert table.WRAPPER_SYNTAX["unshare"].flags == frozenset()


def test_unshare_reads_the_options_of_its_page() -> None:
    syntax = table.SHELL_STARTER_SYNTAX["unshare"]
    assert syntax.valued == table.WRAPPER_SYNTAX["unshare"].valued
    assert {"-m", "-r", "--fork", "--mount-proc", "--kill-child"} <= syntax.flags


def test_the_small_tables_are_the_ones_the_guards_had() -> None:
    """The guards read the shared tables: pm and prod hold no copy of them."""
    assert table.STDIN_PATHS == {"-", "/dev/stdin", "/dev/fd/0", "/proc/self/fd/0"}
    assert table.MAKE_GLUED_FILE.pattern == r"-[A-Za-z]*f(?P<path>.+)"
    assert table.INPUT_SOURCES == {":::", "::::", ":::+", "::::+"} == prod.INPUT_SOURCES


READS_STDIN = [
    # A shell: unknown means yes; a stdin redirect, `-`, `-s` or a stdin script too.
    ["sh"],
    ["bash"],
    ["/bin/sh"],
    ["bash", "-x"],
    ["bash", "-s"],
    ["bash", "-"],
    ["bash", "-o", "pipefail"],
    ["bash", "/dev/stdin"],
    ["bash", "<in"],
    ["bash", "<", "in"],
    ["bash", "-s", "-c", "ls"],
    # A shell given `-c` whose string starts with a shell reads stdin (Ruling s2-5).
    ["sh", "-c", "sh"],
    ["bash", "-c", "bash -s"],
    ["bash", "-lc", "/bin/sh"],
    ["sh", "-o", "pipefail", "-c", "zsh"],
    # A `-c` string is read whole: a command in it that runs a shell reads stdin, after a wrapper,
    # a `;`, an `&&`, a `|` or a subshell, with its quotes dropped (hole 1).
    ["sh", "-c", "exec sh"],
    ["sh", "-c", "true; sh"],
    ["sh", "-c", "(sh)"],
    ["sh", "-c", "exec  sh"],
    ["bash", "-c", "true;sh"],
    ["bash", "-c", "true && sh"],
    ["bash", "-c", "ls | sh"],
    ["bash", "-c", "{ sh; }"],
    ["bash", "-c", "if true; then sh; fi"],
    ["bash", "-c", "env A=1 nice -n 5 sh"],
    ["bash", "-c", "time sudo -s"],
    ["bash", "-lc", "exec sh"],
    # The string is the first operand after `-c`, past options and `--` (fix round 1).
    ["sh", "-c", "--", "exec sh"],
    ["sh", "-c", "-x", "exec sh"],
    ["bash", "-c", "-l", "sh"],
    ["bash", "-c", "-o", "pipefail", "exec sh"],
    ["bash", "-c", "--norc", "--", "exec sh"],
    ["sh", "-c", "-", "exec sh"],
    ["sh", "-c", "--"],  # no string: it cannot be read
    ["sh", "-c", "-x"],
    ["bash", "-c"],
    # A glued cluster takes its option values first, letter by letter (fix round 2).
    ["bash", "-co", "posix", "sh"],
    ["bash", "-lco", "posix", "sh"],
    ["bash", "-ceo", "pipefail", "sh"],
    ["bash", "-cO", "extglob", "sh"],
    ["bash", "-oc", "posix", "sh"],
    ["bash", "-coO", "posix", "extglob", "sh"],
    ["bash", "+co", "posix", "sh"],
    ["bash", "-co", "2>&1", "posix", "sh"],  # a redirect is not a value
    ["bash", "-eo", "pipefail", "-c", "sh"],
    ["bash", "-eo", "pipefail", "-o", "posix", "-c", "sh"],
    ["bash", "--rcfile", "file", "-c", "sh"],
    ["bash", "-c", "-eo", "pipefail", "sh"],  # glued and separate forms agree
    ["bash", "-c", "-oe", "pipefail", "sh"],
    ["bash", "-co"],  # the values run out
    ["bash", "-co", "posix"],
    ["bash", "-coO", "posix", "extglob"],
    ["bash", "-c", "-o"],
    ["bash", "-eo"],
    ["bash", "-c5", "ls"],  # a letter it cannot read
    ["sh", "-c", "sh -c 'exec sh'"],
    ["su", "-c", "su"],
    ["su", "-c", "sudo -s"],
    ["su", "-c", "true; sh"],
    ["su", "-c", "exec bash"],
    ["su", "-cexec sh"],
    ["su", "--command=su"],
    ["su", "--session-command", "sudo -s"],
    ["runuser", "-u", "x", "-c", "su"],
    ["script", "-qc", "su", "/dev/null"],
    ["script", "-qc", "sudo -s", "/dev/null"],
    ["script", "-qc", "exec sh", "/dev/null"],
    # A string it cannot read counts as running stdin (hole 1).
    ["sh", "-c", "$x"],
    ["su", "-c", "$(cat)"],
    ["su", "-c", "ls $x"],
    ["sh", "-c", "exec 'sh"],
    ["su", "-c", "'ls"],
    ["sh", "-c", "env -S 'x y' ls"],  # an option the table cannot follow
    ["sh", "-c", "env -- - sh"],
    ["sh", "-c", "env a.b=1 sh"],
    ["sh", "-c", "sudo A=1 -n sh"],
    ["sh", "-c", "env /a=b sh"],  # a variable for env: the program is a later word
    # An empty word where the command is due cannot be read as a program (final fix 1).
    ["sh", "-c", "nice ''"],
    ["sh", "-c", "''"],
    ["su", "-c", "env A=1 ''"],
    ["script", "-qc", "timeout 5 ''", "/dev/null"],
    # xargs and parallel run the lines they read as the command a wrapper or a shell lacks (final
    # fix 3): the same rule as the top-level `| xargs -I{} sh -c {}`, inside a -c string.
    ["script", "-qc", "xargs -I{} sh -c {}", "/dev/null"],
    ["script", "-qc", "xargs -I% sh -c %", "/dev/null"],  # no `{}`: the string is just a word
    ["script", "-qc", "xargs -I@ bash -c @", "/dev/null"],
    ["sh", "-c", "xargs sh -c"],
    ["su", "-c", "xargs -0 bash"],
    ["sh", "-c", "xargs sh"],
    ["sh", "-c", "xargs env"],
    ["sh", "-c", "xargs -n1 -P4 nice -n 5"],
    ["sh", "-c", "xargs sudo -n"],
    ["sh", "-c", "xargs sudo -u me env A=1"],
    ["sh", "-c", "xargs sh -c 'echo hi'"],
    ["sh", "-c", "env A=1 xargs sh"],
    ["sh", "-c", "true; xargs sh"],
    ["sh", "-c", "sudo xargs -I{} sh -c {}"],
    ["su", "-c", "xargs -0 -I{} bash -c {}"],
    ["script", "-qc", "ls | xargs sh", "/dev/null"],
    ["sh", "-c", "xargs -e sh"],  # an option the table cannot follow: it fails closed
    ["sh", "-c", "xargs --bogus ls"],
    ["sh", "-c", "xargs eval"],
    ["sh", "-c", "parallel sh -c {}"],
    ["su", "-c", "parallel -j2 env"],
    ["script", "-qc", "parallel sudo", "/dev/null"],
    # eval always.
    ["eval"],
    ["eval", "ls"],
    # make: only a makefile read from stdin.
    ["make", "-f", "-"],
    ["make", "--file=-"],
    ["make", "-f-"],
    ["make", "-sf/dev/stdin"],
    ["make", "--makefile=/dev/fd/0"],
    # su, runuser and script: no command string, or one that starts a shell.
    ["su"],
    ["su", "-"],
    ["su", "-l", "root"],
    ["su", "-c", "sh"],
    ["su", "-c", "bash -s"],
    ["su", "--command", "sh"],
    ["su", "--command=sh"],
    ["su", "--session-command", "sh"],
    ["su", "--session-command=/bin/sh"],
    ["su", "-c"],
    ["runuser", "x"],
    ["runuser", "-u", "x", "ls"],
    ["script"],
    ["script", "-q", "/dev/null"],
    ["script", "-c", "sh"],
    ["script", "-qc", "sh", "/dev/null"],
    ["script", "-qc"],
    ["su", "-c", "ls"],
    ["su", "--session-command", "ls"],
    ["su", "--command=ls", "root"],
    ["script", "-qc", "ls", "/dev/null"],
    ["script", "-c", "ls"],
    ["su", "-c", "--", "su"],
    ["script", "-qc", "--", "/dev/null"],
    ["su", "-c", "ls -l"],
    ["su", "-c", "xargs -n1 -P2 echo"],
    ["script", "-qc", "xargs -n1 grep x", "/dev/null"],
    ["su", "-c", "env A=1 nice -n 5 ls"],
    ["su", "-c", "sudo -u me ls"],
    ["su", "-c", ""],
    ["runuser", "-u", "x", "-c", "ls"],
    ["script", "-qc", "ls | wc", "/dev/null"],
    ["runuser", "-c", "ls", "x"],
    ["runuser", "--command=ls", "x"],
    # Rule 3: any command string, whatever it says (pm's Ruling s2-6, now the shared one).
    ["runuser", "-u", "x", "--", "ls"],
    ["su", "root", "-c", "ls"],
    ["script", "--command=ls", "/dev/null"],
    ["script", "-qcls", "/dev/null"],
    ["/usr/bin/runuser", "-c", "ls"],
    # Rule 4: a program that starts a shell when it is given no command.
    ["chroot", "/r"],
    ["chroot", "--userspec=a:b", "/r"],
    ["chroot", "--groups", "g", "/r"],
    ["chroot", "/r", ">out"],
    ["chroot"],
    ["unshare"],
    ["unshare", "-r"],
    ["unshare", "--fork", "--pid", "--mount-proc"],
    ["unshare", "-S", "0"],
    ["unshare", "--bogus"],  # an option the table does not list: no command (the stricter side)
    ["pkexec"],
    ["pkexec", "--user", "x"],
    ["pkexec", "--keep-cwd"],
    ["pkexec", "--bogus"],
    ["firejail"],
    ["firejail", "--quiet"],
    ["firejail", "--net=eth0", "ls"],  # an option the table does not list
    ["sg", "grp"],
    ["sg", "-", "grp"],
    ["sg"],
    ["nsenter"],
    ["nsenter", "-t", "1", "-m"],
    ["nsenter", "--target=1", "--mount"],
    ["nsenter", "-a", "-t", "1"],
    ["nsenter", "--bogus"],
    ["/usr/sbin/chroot", "/r"],
    # A starter given an explicit shell: the command it starts is the receiver (the final review).
    ["pkexec", "sh"],
    ["pkexec", "--user", "x", "bash", "-s"],
    ["sg", "grp", "sh"],
    ["firejail", "--quiet", "sh"],
    ["nsenter", "-a", "sh"],
    ["nsenter", "-t", "1", "-m", "--", "sh"],
    ["unshare", "-r", "sh"],
    ["chroot", "/r", "sh"],
    ["chroot", "--userspec=a:b", "/r", "zsh", "-"],
    # A wrapper between the starter and the shell (the re-review): the walk of the started command
    # goes past it, as it does for a command string.
    ["pkexec", "env", "sh"],
    ["pkexec", "nice", "sh"],
    ["pkexec", "env", "FOO=1", "sh"],
    ["pkexec", "nice", "-n", "5", "sh"],
    ["pkexec", "--user", "x", "env", "-i", "sh", "-s"],
    ["chroot", "/r", "sudo", "sh"],
    ["chroot", "/r", "env", "sh"],
    ["chroot", "/r", "exec", "sh"],
    ["chroot", "/r", "time", "sh"],
    ["chroot", "/r", "env", "chroot", "/r", "nice", "sh"],
    ["unshare", "-r", "env", "sh"],
    ["nsenter", "-a", "sudo", "-s"],
    ["firejail", "--quiet", "env", "sh"],
    ["sg", "grp", "env", "sh"],
    # sg runs its command through `/bin/sh -c`: `-c` after the group, or one operand with a space.
    ["sg", "grp", "-c", "sh"],
    ["sg", "grp", "sh -s"],
    ["sg", "grp", "-c", "exec sh"],
    ["sg", "grp", "-c", "true; sh"],
    ["sg", "grp", "-c", "env sh"],
    ["sg", "grp", "-c"],
    ["sg", "grp", "-c", "$x"],
    ["sg", "-", "grp", "-c", "sh"],
    ["chroot", "/r", "su"],
    ["chroot", "/r", "sudo", "-s"],
    ["chroot", "/r", "eval", "x"],
    ["chroot", "/r", "busybox", "sh"],
    ["pkexec", "sh", "-c", "sh"],
    ["pkexec", "sh", "-c", "$x"],
    ["chroot", "/r", "unshare", "-r", "sh"],  # a starter that starts a starter
    ["chroot", "/r", "chroot", "/r"],
    ["busybox", "chroot", "/r", "sh"],
    ["/usr/bin/pkexec", "/bin/sh"],
    # busybox reads its first operand as the receiver.
    ["busybox", "login"],
    ["busybox", "sh"],
    ["busybox", "ash"],
    ["busybox", "hush"],
    ["busybox", "bash", "-s"],
    ["busybox", "su"],
    ["busybox", "chroot", "/r"],
    ["busybox", "--", "sh"],
    ["busybox", "busybox", "sh"],
    ["/bin/busybox", "login", "-f", "x"],
    # sudo, doas and screen with no command after their options.
    ["sudo"],
    ["sudo", "-s"],
    ["sudo", "-i"],
    ["sudo", "--shell"],
    ["sudo", "--login"],
    ["sudo", "-n"],
    ["sudo", "-u", "me"],
    ["sudo", "A=1"],
    ["sudo", "<in", "ls"],
    ["sudo", ">out"],  # a redirect is not a command
    ["sudo", ">", "out"],
    ["sudo", ">out", "A=1"],
    ["sudo", ">", "out", "A=1", "<in"],
    ["doas", "A=1"],  # nor is an assignment
    ["parallel", "A=1"],
    ["parallel", ">out"],
    ["parallel", ">", "out"],
    ["parallel", ">out", "A=1", ":::", "a"],
    ["sudo", "-h", "h", "ls"],  # `-h` is not an option the table can follow
    ["doas"],
    ["doas", "-s"],
    ["doas", "-n", "ls"],  # Review Focus 2
    ["doas", "-u", "root", "-n", "ls"],
    ["screen"],
    ["screen", "-"],
    ["screen", "-dmS", "x"],
    ["screen", "-d", "-m"],
    # parallel with no command.
    ["parallel"],
    ["parallel", "-j", "2"],
    ["parallel", ":::", "a"],
    ["parallel", "-l", "2", "echo"],  # an option the table leaves out: no command
]

READS_NO_STDIN = [
    [],
    ["cat"],
    ["grep", "-c", "bash"],
    ["nice", "-5", "sh"],  # the guard walks `nice` itself: the receiver is `sh`
    ["env", "sh"],
    ["source"],
    # A shell with a command string that is no shell, or a script.
    ["bash", "-c", "ls"],
    ["bash", "-lc", "ls"],
    ["bash", "-c", "git status", "-s"],
    ["sh", "script.sh"],
    ["bash", ">out", "script.sh"],
    # make without -f -.
    ["make"],
    ["make", "-C", "x"],
    ["make", "-f", "Makefile"],
    ["make", "--file=Makefile"],
    ["make", "-sf", "Makefile"],
    # A `-c` string that runs no shell keeps its verdict (hole 1, Review Focus 1).
    ["sh", "-c", "cat"],
    ["sh", "-c", "ls; cat"],
    ["sh", "-c", "env -- - ls"],
    ["sh", "-c", "env a.b=1 ls"],
    ["sh", "-c", "sudo A=1 -n ls"],
    ["sh", "-c", "echo sh"],
    ["sh", "-c", "--", "ls"],
    ["sh", "-c", "-x", "ls"],
    ["bash", "-c", "-l", "cat"],
    ["sh", "-c", "", "exec sh"],  # an empty string is the string
    ["bash", "-c", "-o", "pipefail", "ls"],
    ["bash", "-co", "posix", "ls"],
    ["bash", "-lco", "posix", "ls"],
    ["bash", "-ceo", "pipefail", "ls"],
    ["bash", "-cO", "extglob", "ls"],
    ["bash", "-oc", "posix", "ls"],
    ["bash", "-coO", "posix", "extglob", "ls"],
    ["bash", "-eo", "pipefail", "-c", "ls"],
    ["bash", "--rcfile", "file", "-c", "ls"],
    ["bash", "-c", "-eo", "pipefail", "ls"],
    ["sh", "-c", "{ ls; }"],  # a brace is no expansion
    ["sh", "-c", "(ls)"],
    ["sh", "-c", "if true; then ls; fi"],
    ["sh", "-c", "git commit -m 'su -c su'"],
    ["sh", "-c", "xargs ls"],  # the lines are the arguments of a command that is no wrapper
    ["sh", "-c", "xargs"],  # no command: xargs runs echo
    ["sh", "-c", "xargs -0 -n1"],
    ["sh", "-c", "xargs -0 rm"],
    ["sh", "-c", "xargs sudo -u me ls"],
    ["sh", "-c", "xargs env A=1 ls"],
    ["sh", "-c", "xargs nice -n 5 grep x"],
    ["sh", "-c", "env A=1 xargs ls"],
    ["sh", "-c", "ls | xargs ls"],
    ["sh", "-c", "parallel echo"],
    ["sh", "-c", "parallel -j2 ls"],
    ["sh", "-c", "git commit -m 'xargs sh'"],
    ["sh", "-c", "ls ''"],  # an empty argument is no command
    ["sh", "-c", "grep -v '' f"],
    # A command after the options keeps its verdict (Review Focus 1).
    ["sudo", "-u", "me", "ls"],
    ["sudo", "A=1", "ls"],
    ["sudo", "-s", "ls"],
    ["sudo", ">out", "ls"],
    ["sudo", ">", "out", "ls"],
    ["sudo", ">out", "A=1", "ls"],
    ["doas", "A=1", "ls"],
    ["parallel", ">out", "echo"],
    ["parallel", "A=1", "echo"],
    ["doas", "-u", "x", "cat"],
    ["doas", "cat"],
    ["screen", "-dmS", "x", "ls"],
    ["screen", "ls"],
    ["parallel", "echo"],
    ["parallel", "-j", "2", "echo"],
    ["parallel", "-j2", "echo"],
    ["parallel", "--", "echo"],
    # A program that starts a shell only when it is given no command.
    ["chroot", "/r", "ls"],
    ["chroot", "--userspec=a:b", "/r", "ls"],
    ["chroot", "--skip-chdir", "/r", "ls"],
    ["unshare", "-r", "cat"],
    ["unshare", "--mount", "--fork", "ls"],
    ["unshare", "-rf", "ls"],
    ["unshare", "--map-user=1", "--", "ls"],
    ["pkexec", "ls"],
    ["pkexec", "--user", "x", "ls"],
    ["pkexec", "sh", "script.sh"],  # a shell given a script reads that, not its input
    ["pkexec", "sh", "-c", "ls"],
    ["sg", "grp", "cat"],
    ["chroot", "/r", "env"],
    ["chroot", "/r", "chroot", "/r", "ls"],
    ["chroot", "/r", "chroot", "/r", "chroot", "/r", "chroot", "/r", "ls"],
    ["nsenter", "-a", "ls"],
    ["firejail", "ls"],
    ["firejail", "--quiet", "ls"],
    ["sg", "grp", "ls"],
    ["sg", "grp", "-c", "ls"],
    ["pkexec", "env", "ls"],
    ["pkexec", "nice", "ls"],
    ["pkexec", "env", "FOO=1", "ls"],
    ["chroot", "/r", "sudo", "ls"],
    ["chroot", "/r", "env", "ls"],
    ["chroot", "/r", "exec", "ls"],
    ["chroot", "/r", "time", "ls"],
    ["chroot", "/r", "env", "chroot", "/r", "nice", "ls"],
    ["sg", "grp", "ls -l"],
    ["sg", "grp", "-c", "ls -l"],
    ["sg", "grp", "-c", "cat"],
    ["sg", "grp", "-c", "true; ls"],
    ["sg", "grp", "env", "ls"],
    ["nsenter", "-t", "1", "-m", "ls"],
    ["nsenter", "--target", "1", "--", "ls"],
    ["busybox", "cat"],
    ["busybox", "sh", "-c", "ls"],
    ["busybox", "ls", "-l"],
    ["busybox"],
]


@pytest.mark.parametrize("words", READS_STDIN, ids=" ".join)
def test_a_receiver_that_runs_its_stdin_as_commands(words: list[str]) -> None:
    assert table.runs_stdin_as_commands(words) is True


@pytest.mark.parametrize("words", READS_NO_STDIN, ids=lambda words: " ".join(words) or "empty")
def test_a_receiver_that_does_not(words: list[str]) -> None:
    assert table.runs_stdin_as_commands(words) is False


def test_a_path_receiver_is_read_by_its_basename() -> None:
    assert table.runs_stdin_as_commands(["/usr/bin/sudo", "-s"]) is True
    assert table.runs_stdin_as_commands(["/usr/bin/sudo", "-u", "me", "ls"]) is False
    assert table.runs_stdin_as_commands(["/usr/bin/make", "-f", "-"]) is True


def test_a_nice_numeric_option_is_walked_to_the_receiver() -> None:
    """A guard walks `nice -5 sh` with `option_words` and passes the receiver's words on."""
    words = ["nice", "-5", "sh"]
    end = table.option_words(table.WRAPPER_SYNTAX["nice"], words, 1)
    assert end == 2
    assert table.runs_stdin_as_commands(words[end:]) is True
    words = ["nice", "-5", "cat"]
    end = table.option_words(table.WRAPPER_SYNTAX["nice"], words, 1)
    assert table.runs_stdin_as_commands(words[end:]) is False


@pytest.mark.parametrize(
    "words",
    [
        [""],
        ["", ""],
        ["sh", ""],
        ["bash", "", "-c"],
        ["bash", "-c", ""],
        ["su", ""],
        ["su", "-c", ""],
        ["script", "-"],
        ["sudo", "--"],
        ["sudo", "-"],
        ["sudo", "--", "-"],
        ["-"],
        ["--"],
        ["screen", "-S"],
        ["make", "-f"],
        ["make", "--"],
        ["make", "-f", ""],
        ["parallel", "-j"],
        ["parallel", "--", ":::"],
        ["doas", "-u"],
        ["bash", "-o"],
        ["bash", "+o"],
        ["bash", ">"],
        ["bash", "<"],
        ["sudo", "<"],
        ["eval", ""],
    ],
)
def test_the_test_is_total(words: list[str]) -> None:
    assert isinstance(table.runs_stdin_as_commands(words), bool)


@pytest.mark.parametrize(
    "words",
    [
        ("sudo", "-n"),
        ("bash", "-c", "ls"),
        ("su", "-c", "ls"),
    ],
)
def test_a_tuple_reads_as_a_list(words: tuple[str, ...]) -> None:
    assert table.runs_stdin_as_commands(words) == table.runs_stdin_as_commands(list(words))


@pytest.mark.parametrize(
    "words",
    [
        ["sudo", *["-n"] * 100_000, "ls"],
        ["doas", *["-u", "x"] * 50_000, "ls"],
        ["bash", *["-o", "pipefail"] * 50_000],
        ["su", *["-l"] * 100_000],
        ["make", *["-C", "x"] * 50_000],
        ["parallel", *["-j", "2"] * 50_000],
        ["screen", *["-d"] * 100_000],
        ["busybox", *["busybox"] * 100_000, "ls"],
        ["/bin/busybox", *["-x"] * 100_000],
        ["unshare", *["-r"] * 100_000, "ls"],
        ["nsenter", *["-t", "1"] * 50_000, "ls"],
        ["pkexec", *["env", "-i"] * 50_000, "ls"],
        ["chroot", "/r", *["nice", "-n", "1"] * 50_000, "ls"],
        ["sg", "grp", "-c", "true; " * 20_000 + "ls"],
    ],
    ids=lambda words: words[0],
)
def test_the_test_reads_each_word_once(words: list[str]) -> None:
    """No clock: a walk that read the words more than once each would not end on this input."""
    assert isinstance(table.runs_stdin_as_commands(words), bool)


# CPU time, not wall-clock: a loaded CI runner stretches the wall time of a right read past a bound
# that a slow one would still miss. The right read stops at the depth cap and costs under 0.001 s
# of CPU on a developer machine. The read this test exists to catch walks the whole chain and
# copies the words at each hop (what `Tail` avoids): about 0.8 s for the chroot chains and 2.1 s
# for pkexec-unshare (the busybox, env and nice chains raise RecursionError first, after 0.15 to
# 0.2 s). The limit leaves the right read over 100 times its cost and fails the slow ones 7 times
# over or more.
CHAIN_CPU_SECONDS = 0.1


@pytest.mark.parametrize(
    ("words", "reads"),
    [
        (["chroot", "/r"] * 20_000 + ["ls"], True),  # past the depth cap: a shell
        (["chroot", "/r"] * 20_000 + ["sh"], True),
        (["chroot", "/r", "busybox"] * 20_000 + ["ls"], True),  # past the depth cap: a shell
        (["pkexec", "unshare", "-r"] * 20_000 + ["sh"], True),
        (["chroot", "/r", "env"] * 20_000 + ["ls"], True),  # past the depth cap: a shell
        (["pkexec", "nice"] * 20_000 + ["sh"], True),
    ],
    ids=["chroot-ls", "chroot-sh", "chroot-busybox", "pkexec-unshare", "chroot-env", "pkexec-nice"],
)
def test_a_chain_of_starters_is_read_in_linear_time_and_never_raises(
    words: list[str], reads: bool
) -> None:
    with cpu_clock() as clock:
        result = table.runs_stdin_as_commands(words)
    assert clock.seconds < CHAIN_CPU_SECONDS
    assert result is reads


# CPU time, not wall-clock: a loaded CI runner stretches the wall time of a right read past a bound
# that a slow one would still miss. The right read costs under 0.001 s of CPU on a developer
# machine. The read this test exists to catch backtracks: make's glued file pattern with a path
# that may not hold a newline fails at the word's last character and gives back one character
# at a time, about 0.4 s on the make-ffff word (4 times as long each time the word doubles). The
# limit leaves the right read over 100 times its cost and fails that read 4 times over. The su
# and script words are not read at all (those two run a shell whatever their options), so they
# only guard that none ever is.
LONG_WORD_CPU_SECONDS = 0.1


@pytest.mark.parametrize(
    ("words", "reads"),
    [
        (["su", "-" + "c" * 12_000 + "\n"], True),  # `-ccc...`, then a newline
        (["su", "-" + "x" * 12_000 + "c\n"], True),
        (["make", "-" + "f" * 12_000 + "\n"], False),
        (["make", "-" + "f" * 12_000 + "-"], True),
        (["script", "-" + "q" * 12_000], True),
    ],
    ids=["su-cccc", "su-xxxc", "make-ffff", "make-ffff-stdin", "script-qqqq"],
)
def test_a_long_word_is_read_in_linear_time(words: list[str], reads: bool) -> None:
    """A backtracking pattern takes four times as long each time the word doubles."""
    with cpu_clock() as clock:
        result = table.runs_stdin_as_commands(words)
    assert clock.seconds < LONG_WORD_CPU_SECONDS
    assert result is reads


def test_pm_refuses_through_its_stub_when_wrapper_commands_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no wrapper_commands to load, pm loads its damaged-hooks stub: every new name pm reads
    is there and refuses (or is empty), and main() answers a pm request with a refusal."""
    lone = tmp_path / "lone"
    lone.mkdir()
    (lone / "hook_support.py").write_text(
        "def sibling(name):\n    raise ImportError(name)\n", encoding="utf-8"
    )
    (lone / "pm_permissions.py").write_text(
        (Path(pm.__file__).resolve()).read_text(encoding="utf-8"), encoding="utf-8"
    )
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.delitem(sys.modules, "hook_support", raising=False)
    damaged = load_module(lone / "pm_permissions.py", "coven_pm_damaged", register=True)
    monkeypatch.delitem(sys.modules, "coven_pm_damaged")
    assert damaged.SUPPORT_ERROR is not None
    stub = damaged.wrapper_commands
    assert stub.runs_stdin_as_commands(["cat"]) is True
    assert stub.runs_stdin_as_commands([]) is True
    assert stub.option_words(stub.READER_SYNTAX, ["sudo"], 1) is None
    for name in ("READER_SYNTAX", "STDIN_PATHS", "INPUT_SOURCES"):
        assert not getattr(stub, name)
    assert all(hasattr(stub, name) for name in NEW_NAMES)
    payload = {"tool_name": "Bash", "tool_input": {"command": "git status"}, "cwd": str(tmp_path)}
    code = damaged.main([], io.StringIO(json.dumps(payload)), {damaged.ROLE_VAR: damaged.PM_ROLE})
    decision = json.loads(capsys.readouterr().out)["hookSpecificOutput"]["decision"]
    assert code == 0
    assert decision["behavior"] == "deny"
    assert "hook files are damaged" in decision["message"]


def _nested(depth: int, innermost: str) -> list[str]:
    """`sh -c` given `depth` strings, each holding the next as `exec sh -c '...'` (a string that
    starts a shell is read as one at once), then `innermost`."""
    text = innermost
    for _ in range(depth - 1):
        text = "exec sh -c " + "'" + text.replace("'", "'\\''") + "'"
    return ["sh", "-c", text]


@pytest.mark.parametrize(("depth", "reads"), [(1, False), (7, False), (8, False), (9, True)])
def test_a_command_string_is_read_eight_strings_deep(depth: int, reads: bool) -> None:
    """`ls` is no reader at any depth, so the verdict past the bound is the fail-closed one."""
    assert table.runs_stdin_as_commands(_nested(depth, "ls")) is reads


@pytest.mark.parametrize("depth", [1, 5, 8, 9, 10])
def test_a_shell_nested_in_command_strings_reads_stdin_at_any_depth(depth: int) -> None:
    assert table.runs_stdin_as_commands(_nested(depth, "exec sh")) is True


# CPU time, not wall-clock, with the cycle collector paused (`cpu_clock`): a loaded CI runner
# stretches the wall time of a right read past a bound that a slow one would still miss, and a
# collection pass costs what the worker's heap holds, not what the read does. The right read of a
# command string costs 0.4 to 0.9 s of CPU on a developer machine (most of it the scanner's; the
# dearest is xargs-sudo). The reads these cases exist to catch are quadratic: a copy of the words
# after each wrapper (what `Tail` avoids) costs about 24 s for sudo and env, 44 s for xargs-sudo and
# 48 to 49 s for nice and xargs; a look over the commands before each one costs 20 to 23 s for
# semicolons. The limit leaves the right read over 5 times its cost, since a CI runner was seen to
# take 3 times as long, and fails the slow ones 4 times over. The strings are as long as that spread
# needs: a slow read grows with the square of the length and the right one with the length, so
# longer strings widen the spread and shorter ones close it.
STRING_CPU_SECONDS = 5.0


@pytest.mark.parametrize(
    "words",
    [
        ["sh", "-c", "nice " * 100_000 + "ls"],
        ["sh", "-c", "sudo -n " * 50_000 + "ls"],
        ["sh", "-c", "env A=1 " * 50_000 + "ls"],
        ["sh", "-c", "; ".join(["ls"] * 50_000)],
        ["sh", "-c", "xargs " * 100_000 + "ls"],
        ["sh", "-c", "xargs sudo -n " * 38_000 + "ls"],
    ],
    ids=["nice", "sudo", "env", "semicolons", "xargs", "xargs-sudo"],
)
def test_a_long_command_string_is_read_in_linear_time(words: list[str]) -> None:
    with cpu_clock() as clock:
        result = table.runs_stdin_as_commands(words)
    assert result is False
    assert clock.seconds < STRING_CPU_SECONDS


@pytest.fixture
def damaged_shell_words(monkeypatch: pytest.MonkeyPatch) -> None:
    """shell_words cannot be loaded, and the log line that says so has not been written yet."""

    def missing(name: str) -> None:
        raise ImportError(name)

    damaged = ModuleType("hook_support")
    vars(damaged)["sibling"] = missing
    monkeypatch.setitem(sys.modules, "hook_support", damaged)
    monkeypatch.setattr(table, "_SCANNER_FAILURES", itertools.count())  # none logged yet


@pytest.mark.usefixtures("damaged_shell_words")
def test_a_damaged_shell_words_makes_a_command_string_run_stdin(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A `-c` string the scanner cannot read counts as running stdin, so a missing or broken
    shell_words refuses: a string that starts a shell needs no scanner and is as it was, and su's
    string is not read at all."""
    assert table.runs_stdin_as_commands(["su", "-c", "ls"]) is True
    assert table.runs_stdin_as_commands(["sh", "-c", "cat"]) is True
    assert table.runs_stdin_as_commands(["sh", "-c", "sh"]) is True
    assert table.runs_stdin_as_commands(["sh", "script.sh"]) is False
    assert "shell_words cannot be loaded" in caplog.text


@pytest.mark.usefixtures("damaged_shell_words")
def test_a_damaged_shell_words_is_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    for _ in range(3):
        assert table.runs_stdin_as_commands(["sh", "-c", "ls"]) is True
    assert caplog.text.count("shell_words cannot be loaded") == 1


@pytest.mark.parametrize(
    ("words", "replacement", "taken"),
    [
        (["-S", "sh -s"], ["sh", "-s"], 2),
        (["-iS", "sh -s"], ["-i", "sh", "-s"], 2),
        (["-iSsh -s"], ["-i", "sh", "-s"], 1),
        (['-S"sh -s" x'], ["sh -s", "x"], 1),  # env reads the quotes in its own string
        (["--split-string=sh -s"], ["sh", "-s"], 1),
        (["--split=sh -s"], ["sh", "-s"], 1),
        (["--split-string", "sh -s", "x"], ["sh", "-s"], 2),
    ],
)
def test_an_env_split_string_is_replaced_by_its_words(
    words: list[str], replacement: list[str], taken: int
) -> None:
    assert table.split_env_string(words, 0) == (replacement, taken)


@pytest.mark.parametrize(
    "words", [["-uS"], ["-i"], ["ls"], ["--other=x"], ["-S"], ["--split-string"], ["-iS"]]
)
def test_a_word_that_splits_no_env_string_is_not_replaced(words: list[str]) -> None:
    assert table.split_env_string(words, 0) is None
