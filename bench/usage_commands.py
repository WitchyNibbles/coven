"""What the shell command of a Bash call does, as far as its text tells: run tests, only wait, or
other work; whether it may change a file; and the folder it goes to.

A command that waits and also does something else is UNCLEAR: the text does not say how long each
part took. A way to run tests that is not known here counts as WORK.

It does not load `simple_commands()` of `hooks/shell_words.py`: that one is tuned for the guard,
which gives up on a line it cannot follow and then checks all of it, while a count has to read
the loops and wrapped commands of everyday work.
"""

import re
import shlex
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from enum import Enum, auto


class Does(Enum):
    CHECK = auto()  # runs tests or coven's check
    WAIT = auto()
    WORK = auto()
    UNCLEAR = auto()


@dataclass(frozen=True)
class _Command:
    """A simple command, without what only starts it (`env`, `timeout 9`, `uv run`)."""

    words: Sequence[str]
    condition: str  # the word that opened the condition it is part of: `until`, `if`, or ""


@dataclass(frozen=True)
class _Starter:
    """A program that starts the one named after its options."""

    subcommands: frozenset[str] = frozenset()  # one of them has to come first
    valued: frozenset[str] = frozenset()  # the options whose value is the next word
    arguments: int = 0  # what it takes for itself before the program


# Some patterns here take time that grows with the square of the text. A longer one is not read.
LONGEST_READ = 10_000
# A command that names none of these neither runs tests nor waits; only the others are split.
HINT = re.compile(
    r"test|check\.py|jest|\b(?:tox|nox|sleep|until)\b|--watch\b|\btail\s[^|;&\n]*-(?:\w*[fF]|-follow)"
)
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?^\s*\2\s*$", re.DOTALL | re.MULTILINE)
# Quoted text and escaped marks come first, so a `#` in them starts no comment.
QUOTED_OR_COMMENT = re.compile(
    r"""('[^']*+'|"(?:\\.|[^"\\])*+"|\\.)|(?<![^\s;&|()])#[^\n]*""", re.DOTALL
)
# A line that goes on, a sum, and an output sent to another one: no command starts there.
NO_COMMAND = re.compile(r"\\\n|\$\(\([^()]*\)\)|\d*>&\s*[\d-]+|&>>?")
SUBSTITUTION = re.compile(r"\$\((.+)\)", re.DOTALL)
COMMAND_ENDS = ";&|()\n"
ASSIGNMENT = re.compile(r"\w+=")
CONDITION_STARTS = ("until", "while", "if", "elif")
CONDITION_ENDS = ("do", "then")
SHELL_WORDS = (*CONDITION_STARTS, *CONDITION_ENDS, "else", "!", "{", "time")

SHELLS = ("bash", "sh", "zsh")
SHELL_SCRIPT = re.compile(r"-[a-z]*c")
STARTERS = {
    "command": _Starter(),
    "exec": _Starter(),
    "nohup": _Starter(),
    "env": _Starter(valued=frozenset({"-u", "--unset", "-C", "--chdir"})),
    "timeout": _Starter(
        valued=frozenset({"-k", "--kill-after", "-s", "--signal"}),
        arguments=1,
    ),
    "npx": _Starter(valued=frozenset({"-p", "--package"})),
    "uvx": _Starter(valued=frozenset({"--from", "--with", "-p", "--python"})),
    "uv": _Starter(
        frozenset({"run"}),
        frozenset(
            {"--group", "--with", "--extra", "-p", "--python", "--package", "--project"}
            | {"--directory"}
        ),
    ),
    "poetry": _Starter(frozenset({"run"})),
    "coverage": _Starter(frozenset({"run"}), frozenset({"--source", "--rcfile"})),
}

PYTHON = re.compile(r"python[\d.]*")
PYTHON_VALUED = frozenset({"-W", "-X", "-c"})
RUNNERS = ("pytest", "py.test", "vitest", "jest", "tox", "nox", "unittest")
COVEN_CHECK = re.compile(r"(?:\S*/)?(?:\.coven|standard)/check\.py")
PACKAGE_MANAGERS = {
    "npm": frozenset({"--prefix", "-w", "--workspace"}),
    "pnpm": frozenset({"--filter", "-F", "-C", "--dir"}),
    "yarn": frozenset({"--cwd"}),
    "bun": frozenset({"--cwd"}),
}
PACKAGE_RUNS = ("run", "exec", "dlx", "x")
BUILDERS = ("go", "cargo", "make")

# Programs that end at once or read what is there. Next to a wait they take no time of their own.
TRIVIAL = frozenset(
    {"echo", "printf", "true", "false", ":", "test", "[", "[[", "cd", "for", "done", "fi", "}"}
    | {"break", "continue", "exit", "seq", "date", "set", "export"}
    | {"head", "tail", "grep", "cat", "ls", "wc", "pgrep", "ps", "jq"}
)
# Programs that ask another one whether it is ready, when they stand in a condition.
PROBES = frozenset({"curl", "gh", "nc", "pg_isready"})
FOLLOW = re.compile(r"-\w*[fF]|--follow(?:=.*)?")

# A redirect to a file (not to /dev or /tmp, where output goes), and the usual commands that write.
TO_OUTPUT = r"""["']?/(?:dev|tmp)/"""
WRITES = re.compile(
    rf"(?<![=>-])>>?(?![>&]|\s*{TO_OUTPUT})"
    rf"|\btee\s++(?:-a\s++)?+(?!{TO_OUTPUT}[^\s|;&]*+[ \t]*+(?:\Z|[|;&\n)]))"
    r"|\b(?:cp|mv|rm|patch|touch|ln|rsync)\s"
    r"|\b(?:sed|perl)\s(?:[^\n]*\s)?-(?:\w*i|-in-place)"
    r"|--fix\b|\bprettier\b|\b(?:ruff|cargo|npm|pnpm|yarn|bun)\s+(?:run\s+)?(?:format|fmt)\b"
    r"|\bgit\s[^\n]*\b(?:apply|am|checkout|switch|restore|reset|merge(?!-)|pull|rebase|stash|cherry-pick|revert)\b"
    r"|\b(?:npm|pnpm|yarn|bun|uv|pip)\s+(?:add|install|i|ci|sync|lock|remove)\b"
)
CHANGES_FOLDER = re.compile(r"(?<![\w./-])(?:cd|pushd|popd)(?![\w./-])")
GOES_TO = re.compile(r"""\s*cd\s+["']?([/~][^\s"';&|$`()]*)["']?[ \t]*(?:&&|;|\n|\Z)""")


def what_it_does(text: str) -> Does:
    if len(text) > LONGEST_READ:
        return Does.UNCLEAR
    if not HINT.search(text):
        return Does.WORK
    try:
        commands = list(_commands(text))
    except ValueError:  # a quote that never ends
        return Does.UNCLEAR
    checks = any(_runs_tests(command.words) for command in commands)
    if not any(_waits(command) for command in commands):
        return Does.CHECK if checks else Does.WORK
    idle = all(_waits(command) or _is_trivial(command) for command in commands)
    return Does.WAIT if idle and not checks else Does.UNCLEAR


def may_write(text: str) -> bool:
    return len(text) > LONGEST_READ or WRITES.search(text) is not None


def new_folder(text: str) -> str | None:
    """The folder the command goes to: None when it stays, "" when its text does not say."""
    changes = len(CHANGES_FOLDER.findall(text))
    if not changes:
        return None
    goes_to = GOES_TO.match(text)
    return goes_to[1] if goes_to and changes == 1 else ""


def _commands(text: str) -> Iterator[_Command]:
    """The simple commands of a shell text, those of a `bash -c` and a `$(...)` too, but not the
    lines of a here-document or a comment. Other quoted text stays one word. ValueError: a quote
    never ends."""
    condition = ""
    code = QUOTED_OR_COMMENT.sub(r"\1", HEREDOC.sub(r" \3\n", text))
    for words in _split(NO_COMMAND.sub(" ", code)):
        rest = list(words)
        while rest and (rest[0] in SHELL_WORDS or ASSIGNMENT.match(rest[0])):
            word = rest.pop(0)
            if word in CONDITION_STARTS:
                condition = word
            elif word in CONDITION_ENDS:
                condition = ""
        started = _started(rest)
        script = _shell_script(started)
        if script is None:
            yield _Command(started, condition)
        else:
            yield from _commands(script)
        for word in words:
            inner = SUBSTITUTION.search(word) if word != script else None
            if inner:
                yield from (_Command(found.words, condition) for found in _commands(inner[1]))


def _split(text: str) -> Iterator[list[str]]:
    lexer = shlex.shlex(text, posix=True, punctuation_chars=COMMAND_ENDS)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    words: list[str] = []
    for word in lexer:
        if word and not word.strip(COMMAND_ENDS):
            yield words
            words = []
        else:
            words.append(word)
    yield words


def _name(word: str) -> str:
    return word.rsplit("/", 1)[-1]


def _after_options(words: Sequence[str], valued: frozenset[str]) -> Sequence[str]:
    at = 0
    while at < len(words) and words[at].startswith("-"):
        at += 2 if words[at] in valued else 1
    return words[at:]


def _started(words: Sequence[str]) -> Sequence[str]:
    """The program that is started in the end, with its arguments."""
    while words:
        if ASSIGNMENT.match(words[0]):  # after `env`
            words = words[1:]
            continue
        started = _next_program(words)
        if started is None:
            return words
        words = started
    return words


def _next_program(words: Sequence[str]) -> Sequence[str] | None:
    """What the program of `words` starts; None when it does the work itself."""
    name = _name(words[0])
    if PYTHON.fullmatch(name):
        module = _after_options(words[1:], PYTHON_VALUED)
        return module if module and (_is_runner(module) or module[0] == "coverage") else None
    if name in PACKAGE_MANAGERS:
        script = _package_script(words)
        return script if script and _is_runner(script) else None
    starter = STARTERS.get(name)
    if starter is None:
        return None
    rest = _after_options(words[1:], starter.valued)
    if starter.subcommands:
        if not rest or rest[0] not in starter.subcommands:
            return None
        rest = _after_options(rest[1:], starter.valued)
    return rest[starter.arguments :]


def _package_script(words: Sequence[str]) -> Sequence[str]:
    """What npm and the like run: a script's name or a program, with its arguments."""
    valued = PACKAGE_MANAGERS[_name(words[0])]
    rest = _after_options(words[1:], valued)
    return _after_options(rest[1:], valued) if rest and rest[0] in PACKAGE_RUNS else rest


def _shell_script(words: Sequence[str]) -> str | None:
    """The text that `bash -c` runs."""
    if words and _name(words[0]) in SHELLS:
        for option, value in zip(words[1:], words[2:], strict=False):
            if not option.startswith("-"):
                break
            if SHELL_SCRIPT.fullmatch(option):
                return value
    return None


def _is_runner(words: Sequence[str]) -> bool:
    return _name(words[0]) in RUNNERS or COVEN_CHECK.fullmatch(words[0]) is not None


def _runs_tests(words: Sequence[str]) -> bool:
    if not words:
        return False
    name = _name(words[0])
    if name in PACKAGE_MANAGERS:
        script = _package_script(words)
        return bool(script) and (script[0] == "test" or script[0].startswith("test:"))
    if name in BUILDERS:
        return "test" in words[1:]
    return _is_runner(words) or (name == "node" and "--test" in words)


def _waits(command: _Command) -> bool:
    if command.condition == "until" and _is_trivial(command):
        return True
    if not command.words:
        return False
    name, arguments = _name(command.words[0]), command.words[1:]
    follows = name == "tail" and any(FOLLOW.fullmatch(word) for word in arguments)
    watches = name not in TRIVIAL and "--watch" in arguments  # `grep -- --watch` looks for it
    return name == "sleep" or follows or watches


def _is_trivial(command: _Command) -> bool:
    if not command.words:
        return True
    if any("`" in word for word in command.words):
        return False  # it runs another command, which is not read here
    name = _name(command.words[0])
    return name in TRIVIAL or (bool(command.condition) and name in PROBES)
