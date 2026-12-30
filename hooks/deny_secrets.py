#!/usr/bin/env python3
"""PreToolUse hook: block tool calls that touch .env files or ~/.ssh, or that read a login file.

Reads the hook payload on stdin. Exit 2 blocks the call and shows stderr to the agent.
Unparseable input and unexpected errors are blocked too (fail closed). The plugin runs this script
through fail-closed.sh, which turns a crash before main() (a syntax error, a failed import, a
Python older than 3.12) into exit 2 as well; any other non-zero exit would let the tool call through.

It matches text, not meaning. Every string of the call is searched for `.env…` or `.ssh` as a
separate word. A name glued to a letter, digit, `.`, `_` or `-` (`secrets.env`) passes, and so does
a regex that escapes the dot of such a name (a backslash between `app` and `.env`); a backslash
before a name that starts a word does not. A name after a `)` or `]` that closes a call or an index
on a name (`rows[0].env`, `load().env`) passes too, when the group holds only letters, digits, `_`,
`.`, `,` and `-`; one after a shell expansion (`$(…)`, `$name[…]`), a bare group, or a group with
a quote, blank or bracket in it (`cfg["k"].env`) does not. This holds for Read, Grep, Glob and Bash
text, not for a write target.

A Bash call is checked a little differently: its `description` is never run, so it is skipped, and
its `command` is checked without the parts that are only data, found by the shell_words module
next to this script: the message of `git commit|tag|merge` and `gh pr|issue|release`, a `grep`,
`rg` or `git grep` pattern, and a quoted-delimiter heredoc fed to `cat`, `tee` or a message
command given `-F -` (or the like) when the line has no pipe. A command the scanner cannot follow
(`$(...)`, backticks, comments, process substitution, `((`, a function or alias definition, `eval`,
`hash` and the like, an unquoted heredoc, a wrapper or assignment before the command) is checked
whole. This stops accidents, not a determined agent: a heredoc written to a file and run in a later
command passes, as a Write would.

A Bash command is read as the shell reads its words as well as written. A word with a brace is
read as the words it makes (`.{en,x}v` is `.env` and `.xv`); one that cannot be expanded (more
than 64 words, a range with a variable) is refused. The quotes are removed (`.e"n"v` and
`~/.s"s"h` are `.env` and `~/.ssh`, and so is the text of an ANSI-C string with its escapes read;
a `.env.example` joined from quotes is refused like the plain one), and each expansion (`$name`,
`${...}`, `$(...)`, a backtick pair) is taken as any text. A word is refused when its literal parts
around an expansion could spell a name, with the name's first and last characters literal and an
expansion between (`.e${y}nv`, `.${y}sh`); or when the expansion could end or start a name: at
least two literal characters that start one (`.e`, `.ss`) before an expansion that is followed by
the end of the word or a character no name has (`.e$y`, `.ss${h}/id_rsa`), or an expansion where a
name starts, then at least two literal characters that end one (`${x}nv`, `${x}sh`). The text
inside an expansion is read the same way as a command. A Grep `glob` and a Glob `pattern` are read
as written and as the words their braces make, and are refused when the braces cannot be expanded.

No session reads a login file: Claude Code's `.credentials.json` and Codex's `auth.json` hold a
token that starts sessions in the owner's name. `.credentials.json` is a guarded name wherever it
is a word, by the rule for `.ssh` (`my.credentials.json` and `.credentials.json.md` pass).
`auth.json` is a name many projects have, so it counts only with a Codex home: `~/.codex`, and
CODEX_HOME when it is set and not empty.

- A Read, Grep or Glob path is refused when it is, or links to, a `.credentials.json`, or an
  `auth.json` directly in a folder named `.codex` or in a Codex home (also one that is itself a
  link). A relative path is read from the call's `cwd`. The path is also judged where the kernel
  opens it (path_walk.places: each link and `..` in turn, a process's own folder read as the
  call's), every component a name and none a pattern. An `auth.json` in a folder that cannot be
  told (a file some process holds open, a walk with no end) is refused.
- A Bash command is refused when it has `auth.json` as a word and it names `.codex` (a word, as
  `.ssh`), `CODEX_HOME` or a Codex home's own path, runs in one (its `cwd` or `workdir`), or has a
  word that leads into one from there, by its text or where the kernel opens it. This is judged
  over the whole command, so a project's `auth.json` beside another word for the Codex home is
  refused too (`ls .codex; cat auth.json`).

Both names are read through quotes and braces as above, but not spelled across an expansion. The
write tools (Edit, Write, NotebookEdit, MultiEdit, so a Codex patch too) are not checked for them;
a Bash command that is refused above is refused also when it writes. These reads get through: a
search or a copy of a whole folder (`rg token ~/.codex`, `tar c ~/.codex`), a program that builds
the path, a glob (`auth.*`), a link to a login file that a Bash command names otherwise, `cd` steps
that only a shell can follow, another case or a DOS short name on a filesystem that takes it, and
the keyring, which no hook sees.

An Edit, Write, NotebookEdit or MultiEdit call is checked by the path it writes to and nothing
else: its `file_path` and `notebook_path`. What it writes (`content`, `old_string`, `new_string`,
`edits`, `new_source`) and any other key are skipped, so a README that tells you to `cat .env`
can be written. A call with neither key, or with one that is not a non-empty string, is blocked.
The target is checked as written and with its leading and trailing blanks stripped (Claude trims
it), then made absolute from the payload's `cwd` both with the home directory expanded from `~`,
`$HOME` or `${HOME}` and without, with `..`, `//` and `/./` collapsed, then with its symlinks
resolved (the file and every parent; a dangling link gives the text it points to), then where the
kernel opens it, as a login file's path above. Each form is matched in any case and case-folded too
(`.ENV`, `~/.SSH/config`), since a filesystem that ignores case (WSL's `/mnt/c`, macOS) takes them
for `.env` and `.ssh`. It is blocked when a form has:

- a `.ssh` component (the word rule above, so `notes.ssh.md` passes);
- a component that can be the DOS short name drvfs gives `.env…` or `.ssh` (`ENV~1`, `ENV~1.LOC`,
  `ENVRC~1`, `SSH~1`); every `ENV…~N` and `SSH…~N` name is refused, a false alarm accepted;
- an env file as its basename: `.env`, `.envrc`, or a name starting `.env.`, `.env-` or `.env_`
  (`.environment.yml`, `.envoy.yaml`, `secrets.env` and a directory such as `.environment/` or
  `.env/` pass), unless it is a template: its last `.`, `-` or `_` separated part is `example`,
  `sample`, `template` or `dist` (`.env.example`, `.env.local.example`, `.env-sample`), while
  `.env.example.local` is refused;
- a path under `/proc`, where `/proc/self` is this hook's process, not Claude's, so the hook
  cannot tell what Claude would write to; and so when the kernel, by the walk above, would end in
  `/proc` or go by a process's own link (its folder, its root, a file it holds open);
- a symlink loop, whose end cannot be checked (fail closed).

A name reached through a symlink is reported as written, with where it resolves. The text of a read
and of a Bash command stays case-sensitive for `.env…` and `.ssh`.

A Read, Grep or Glob path is refused too when a link or a `..` in it leads to a `.ssh` component or
an env file by the rules above, in any case, with its links resolved or where the kernel opens it. A
DOS short name met only there does not count. The refusal gives the name it leads to. A link to a
template, or to a folder such as `.envrc.d/`, passes.

A DOS short name of `.env…` or `.ssh` is also
refused, in any case, as a component of a Read, Grep or Glob path and as a component of a word of
a Bash command (its data parts blanked, as for `.env`; words split at blanks, quotes, `;`, `&`,
`|`, parentheses, `<`, `>`, `=`, `:`, `,`, braces and backslashes): `cat /mnt/c/p/ENV~1` and
`ls SSH~1` are refused, `git log HEAD~1` passes.

A template may be read too: a Read path, or a Grep or Glob path argument (`path`, a Glob pattern,
a Grep `glob`), whose basename is an env template by the rule above passes the `.env…` word rule
for that basename, when the path checked as a write target would be (so a template under `.ssh`,
under `/proc`, or that links to `.env` is still refused). Claude Code refuses an Edit, and a Write
to an existing file, that the session has not Read first, so an agent updates an existing template
by reading it, then editing or writing it. Every other env file stays refused to Read, and a Bash
command that names a template (`cat .env.example`) still is.

Limits. This is defence in depth, not a boundary; these get through:

- a Read or a Bash command that spells `.env` or `.ssh` in another case (`.ENV`), which on a
  filesystem that ignores case reaches the same file: only a write target, and where a link of a
  read leads, are matched in any case;
- a Bash command that reaches an env file or `.ssh` by a link, and a relative read in a `cwd` that
  is itself in `.ssh`: only their text is checked for those names;
- a write into a folder of env files named otherwise, such as cookiecutter's `.envs/`: only the
  basename counts;
- a write through a hard link, or to a symlink made after the check (a race);
- an interpreter payload, such as a `python3 -c "..."` string, that builds a path;
- a variable glued to the name (`$d.env`, where `d` ends in `/`), which reads `dir/.env`; a name
  whose expansion has a name character after it (`.e$y.txt`, `.e${y}x`, where `y` is `nv`), or a
  single literal character beside it (`.$y`, `$x.env`): any word could be one, so only a cut of two
  or more characters at a name's start or end, and the literal parts around an expansion, are read.
  The cut is refused for words that mean no secret too (`${x}nvm`, `${dir}env`, `.s$n`, `.en$LANG`);
- a glob that matches a secret name (`.en?`, `.e?v`, `.en[v]`, `.e*`): only the braces of Grep's
  `glob` and Glob's `pattern` are expanded, so a shell glob in a Bash command is not read.

The hook's matcher in hooks.json is `Read|Grep|Glob|Bash|Write|Edit|NotebookEdit|MultiEdit`;
`MultiEdit` is there for older Claude Code versions that still offer that tool.
"""

import errno
import functools
import importlib
import logging
import os
import re
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import NamedTuple, Protocol

# `-I` leaves this folder off sys.path, so put it there for hook_support, the one module found so.
sys.path.insert(0, str(Path(__file__).resolve().parent))
# By name, not an import statement: ruff rejects one below code (E402) and suppressions are banned.
hook_support = importlib.import_module("hook_support")

HOOK = "deny-secrets"
ENV_FILE = re.compile(r"(?<![\w.\-])(?<![\w.\-]\\)(\.env[\w.\-]*)(?=$|[^\w.\-])")
SSH_DIR = re.compile(r"(?<![\w.\-])(?<![\w.\-]\\)(\.ssh)(?=$|[^\w.\-])")
# The two files that hold a login, which starts sessions in the owner's name: Claude Code's and
# Codex's. Only a read is refused: a repo may keep a fixture of either name.
CREDENTIALS = ".credentials.json"
CREDENTIALS_FILE = re.compile(r"(?<![\w.\-])(?<![\w.\-]\\)(\.credentials\.json)(?=$|[^\w.\-])")
# `auth.json` is a name many projects have: it counts only with a Codex home.
AUTH = "auth.json"
AUTH_FILE = re.compile(r"(?<![\w.\-])(?<![\w.\-]\\)(auth\.json)(?=$|[^\w.\-])")
CODEX_FOLDER = ".codex"
CODEX_DIR = re.compile(r"(?<![\w.\-])(?<![\w.\-]\\)(\.codex)(?=$|[^\w.\-])")
CODEX_HOME_NAME = re.compile(r"(?<![A-Za-z0-9_])CODEX_HOME(?![A-Za-z0-9_])")
# The names looked for in every string of a call, and in what a Bash command says.
SECRET_WORDS = (ENV_FILE, SSH_DIR, CREDENTIALS_FILE)
# A home directory as a command spells it: `$HOME`, `${HOME}`, or `~` as a word or its start.
HOME_IN_COMMAND = re.compile(r"\$\{HOME\}|\$HOME(?!\w)|(?<![\w.\-/])~(?=$|[/\s\"';&|()<>])")
# A `)` or `]` before a name closes a call or an index when the bracket opens right after a name
# (`load(`, `rows[`) that is not a shell variable (`$rows[`, zsh's subscript), and holds only
# letters, digits, `_`, `.`, `,` and `-`: anything else (a quote, a blank, `#`, `|`, a newline)
# could hide the real opener of a `$(...)` or be a zsh glob qualifier (`x(#c0)`, `x(|)`).
GROUP_OPENING = {
    ")": re.compile(r"\([\w.,\-]*\Z"),
    "]": re.compile(r"\[[\w.,\-]*\Z"),
}
NAME_CHAR = re.compile(r"\w")
# `$name`, or `$~name`, `$=name`, `$^name` and the like (zsh parameter flags between `$` and the name).
SHELL_VARIABLE = re.compile(r"\$[^\w\s]*\w+\Z")
HOME_VARIABLE = re.compile(r"^(?:\$\{HOME\}|\$HOME(?!\w))")
PROC = "/proc"
BY_PROCESS = "proc: where it leads depends on the process that opens it, or cannot be followed"
PATH_KEYS = frozenset({"file_path", "notebook_path", "path"})
WRITERS = frozenset({"Edit", "Write", "NotebookEdit", "MultiEdit"})
TARGET_KEYS = ("file_path", "notebook_path")
# A write target is matched in any case: on a filesystem that ignores case (WSL's /mnt/c, macOS)
# `.ENV` is `.env`. Reads and Bash stay case-sensitive.
SSH_DIR_ANY_CASE = re.compile(SSH_DIR.pattern, re.IGNORECASE)
# drvfs (WSL's /mnt/c) opens `.env` as `ENV~1`, `.env.local` as `ENV~1.LOC`, `.ssh` as `SSH~1`.
# Matched in a write target and a Read, Grep or Glob path; `ENVIRO~1` and the like are refused too.
SHORT_STEMS = ("env", "ssh")
SHORT_FILLER = 5  # characters between the stem and the `~`
SHORT_EXTENSION = 3  # characters of the extension after the `.`
SHORT_NAME = re.compile(
    rf"(?:{'|'.join(SHORT_STEMS)})[^/~]{{0,{SHORT_FILLER}}}~\d+(?:\.[^/]{{0,{SHORT_EXTENSION}}})?",
    re.IGNORECASE,
)
# What splits a Bash command into the words a short name is looked for in, as for `.env`.
SHELL_WORD_BREAK = re.compile(r"[\s\"'`;&|()<>=:,{}\\]+")
# What cuts a Bash command into the words a brace is read in: blanks and the operators, but not the
# quotes, the backslash, `,` or the braces, which `shell_words.brace_words` reads itself.
BRACE_WORD_SPLIT = re.compile(r"[\s;&|()<>`]+")
UNREADABLE_BRACES = "a brace word it cannot expand"
BRACE_WORD_SHOWN = 40
# The basenames a write target counts as an env file by, case-folded (`.environment.yml` is not).
ENV_NAMES = frozenset({".env", ".envrc"})
ENV_PREFIXES = (".env.", ".env-", ".env_")
# Templates by convention, which agents create and update: an env name whose last `.`, `-` or
# `_` separated part is one of these may be written (`.env.local.example`, `.env-sample`).
ENV_PART = re.compile(r"[._-]")
ENV_TEMPLATE_PARTS = frozenset({"example", "sample", "template", "dist"})
SEARCH_PATTERNS = frozenset({("Glob", "pattern"), ("Grep", "glob")})
PATH, TEXT, COMMAND = "path", "text", "command"
BRACES = "braces"  # a Glob pattern or Grep glob that holds a brace the guard cannot expand

# What a Bash command is read as besides its text (`readings`): its words after quote removal, an
# expansion standing for any text. A name is looked for in both, so `.e"n"v` and `.e${y}nv` are
# read as `.env`.
WILD = "\0"  # in a reading: an expansion, which may be any text
FILLER = "_"  # in the reading the name patterns read: one character in place of an expansion
QUOTE_OR_EXPANSION = re.compile(r"""['"\\$`]""")
# `$name`, `$1`, `$?`, `$$` and the like, with the zsh flags (`$~name`, `$=name`) before them. A
# name glued to digits and letters is taken whole (`$yv`), the stricter side: it is any text.
EXPANSION = re.compile(r"\$[~=^+]*(?:\w+|[@*#?$!\-])")
DOUBLE_QUOTE_ESCAPES = frozenset('$`"\\\n')
GROUP_CLOSERS = {"(": ")", "{": "}", "[": "]"}  # `$(...)`, `${...}` and `$[...]`
NAME_PART = re.compile(r"[\w.\-]")
STEM_IN_PATTERN = re.compile(r"\(\\(\.\w+)")
# The names spelled across an expansion, read from the name patterns above: each stem, and whether a
# name character may not follow it (`.ssh` is a name of its own: `.sshd` is another; `.env` goes on
# to any `.env…`).
SPELLED_STEMS = tuple(
    (found[1], "[\\w.\\-]*" not in pattern.pattern)
    for pattern in (ENV_FILE, SSH_DIR)
    if (found := STEM_IN_PATTERN.search(pattern.pattern))
)
CUT_RUN = 2  # literal characters of a stem (at its start or end) that an expansion may follow
WILD_RUN = re.compile(f"{WILD}+")
# `${x:-WORD}`, `${x-WORD}`, `${x:=WORD}`, `${x=WORD}`, `${x:+WORD}`, `${x+WORD}`: the name (or `$1`,
# `$@`, an element `x[0]`) and the operator whose word may be the text of the expansion.
DEFAULT_GROUP = re.compile(r"\$\{(?:[A-Za-z_]\w*|\d+|[@*?$!#-])(?:\[[^\]]*\])?:?[-=+]")
# What ends a word of shell text, and what a word may be and still leave a command to come.
WORD_ENDS = frozenset(" \t\n;&|()<>")
COMMAND_STARTS = frozenset("\n;&|(")
WORD_MARKS = frozenset("'\"\\$`")  # a word with one of these in it is no keyword


class Checked(NamedTuple):
    text: str
    kind: str  # PATH: a path or glob; TEXT: any other string of a tool call; COMMAND: Bash code
    # (BRACES: a search pattern with a brace that cannot be expanded, which is refused as it is)


class Hit(NamedTuple):
    name: str
    reason: str


def strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


@functools.cache
def _shell_words() -> ModuleType:
    """The shell_words module next to this script, loaded once."""
    module: ModuleType = hook_support.sibling("shell_words")
    return module


@functools.cache
def _path_walk() -> ModuleType:
    """The path_walk module next to this script, loaded once."""
    module: ModuleType = hook_support.sibling("path_walk")
    return module


def _without_data() -> Callable[[str], str]:
    function: Callable[[str], str] = _shell_words().without_data
    return function


def is_absolute_form(text: str) -> bool:
    return text.startswith(("/", "~/")) or text == "~" or bool(HOME_VARIABLE.match(text))


def joined(base: object, text: str) -> str:
    """`text` as a search finds it: relative to the search path `base`, when it is relative."""
    if not isinstance(base, str) or not base or is_absolute_form(text):
        return text
    return f"{base}/{text}"


def checked_strings(payload: dict[str, object]) -> Iterator[Checked]:
    """The text of the call to search: all of it, except that a Bash call's description is
    skipped and its command is cut down to the parts that are not data."""
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input", {})
    if not isinstance(tool_input, dict):
        yield from (Checked(text, TEXT) for text in strings(tool_input))
        return
    for key, value in tool_input.items():
        if not isinstance(value, str):
            yield from (Checked(text, TEXT) for text in strings(value))
        elif tool == "Bash" and key == "command":
            yield Checked(_without_data()(value), COMMAND)
        elif tool == "Bash" and key == "description":
            continue
        elif (tool, key) in SEARCH_PATTERNS:
            yield from search_pattern(tool_input.get("path"), value)
        else:
            yield Checked(value, PATH if key in PATH_KEYS else TEXT)


def search_pattern(base: object, pattern: str) -> Iterator[Checked]:
    """A Glob `pattern` or Grep `glob` as written, then as each word its braces make (the shell's
    brace expansion, as for a command word), each relative to the search path `base`; a pattern
    whose braces cannot be expanded is refused as it is."""
    yield Checked(joined(base, pattern), PATH)
    made = _shell_words().brace_words(pattern, one_word=True)
    if made is None:
        yield Checked(pattern, BRACES)
    elif made != [pattern]:
        yield from (Checked(joined(base, one), PATH) for one in made)


def write_targets(tool_input: object) -> list[str]:
    """The paths a writing tool writes to (`file_path`, `notebook_path`); `[]` when it has none,
    or when one of them is not a path, so the call is blocked."""
    if not isinstance(tool_input, dict):
        return []
    values = [tool_input[key] for key in TARGET_KEYS if key in tool_input]
    if not all(isinstance(value, str) and value for value in values):
        return []
    return values


def short_name(path: str) -> str | None:
    """A component of `path` that can be the DOS short name of a `.env…` file or of `.ssh`."""
    return next((part for part in path.split("/") if SHORT_NAME.fullmatch(part)), None)


def is_env_file(basename: str) -> bool:
    """A basename is an env file: `.env`, `.envrc`, or `.env.`, `.env-` or `.env_` and more, in
    any case."""
    folded = basename.casefold()
    return folded in ENV_NAMES or folded.startswith(ENV_PREFIXES)


def is_env_template(basename: str) -> bool:
    """Its last `.`, `-` or `_` separated part says it is a template (`.env.local.example`)."""
    return ENV_PART.split(basename.casefold())[-1] in ENV_TEMPLATE_PARTS


def _secret_in_spelling(path: str) -> str | None:
    ssh = SSH_DIR_ANY_CASE.search(path)
    if ssh:
        return ssh.group(1)
    short = short_name(path)
    if short:
        return short
    basename = os.path.basename(path)
    return basename if is_env_file(basename) and not is_env_template(basename) else None


def secret_in_target(path: str) -> str | None:
    """The guarded name a write target has, in any case and also case-folded (`.ßh` is `.ssh`):
    a `.ssh` component, a short name, or a `.env…` basename that is not exactly a template. A
    directory named like `.env…` does not count."""
    for spelling in dict.fromkeys((path, path.casefold())):
        name = _secret_in_spelling(spelling)
        if name:
            return name
    return None


def _normal(path: str) -> str:
    normal = os.path.normpath(path)
    return "/" + normal.lstrip("/") if normal.startswith("//") else normal


@functools.cache  # the process lives for one call, and changes neither a link nor its own folder
def _resolved(path: str) -> str | None:
    try:
        return os.path.realpath(path)
    except (ValueError, OSError):
        return None


def _forms(path: str) -> Iterator[str]:
    """A path as written (`//`, `/./` and `..` collapsed) and, when it differs, with its
    symlinks resolved. A relative one is resolved from the working directory."""
    normal = _normal(path)
    yield normal
    resolved = _resolved(normal)
    if resolved is not None and resolved != normal:
        yield resolved


class _Place(Protocol):
    """A path_walk.Place: where a path may lead."""

    @property
    def path(self) -> str: ...

    @property
    def by_process(self) -> bool: ...

    @property
    def in_proc(self) -> bool: ...


def _places(path: str, folder: str) -> frozenset[_Place]:
    """Where the kernel may open `path`, read from `folder`, when its text may not say: a tool takes
    each component as a name, so none is read as a pattern. Empty for a path with no link and no
    `..`, whose `_forms` say it all. A path the walk cannot tell gives a place in doubt."""
    whole = os.path.join(folder, path)
    if whole == _resolved(whole) and not whole.startswith(PROC + "/"):
        return frozenset()
    walk = _path_walk()
    start = folder or _resolved("") or os.sep
    # The walk reads patterns in its path and none in its folder. A process's own folder in such a
    # path is then in doubt.
    named = ("", os.path.join(start, path)) if walk.PATTERN.search(path) else (path, start)
    found: frozenset[_Place] = walk.places(*named)
    return found or frozenset({walk.Place(whole, by_process=True, in_proc=True)})


def _in_doubt(place: _Place) -> bool:
    """The walk was not followed to its end, or it ends by a process's own link inside /proc: which
    folder that is cannot be told."""
    return place.by_process and place.in_proc


def _home_expanded(word: str, home: Path) -> str:
    """`word` with a leading `~`, `$HOME` or `${HOME}` replaced by the home directory."""
    if word == "~" or word.startswith("~/"):
        return str(home) + word[1:]
    return HOME_VARIABLE.sub(lambda _: str(home), word)


def target_paths(target: str, cwd: object, home: Path) -> list[str]:
    """The absolute paths a write target can stand for, from the call's `cwd`: as written and with
    its blanks stripped (Claude trims it), each with the home directory expanded and not (Claude
    expands `~` but not `$HOME`)."""
    base = cwd if isinstance(cwd, str) and cwd.startswith("/") else os.getcwd()
    spellings = dict.fromkeys((target, target.strip()))
    paths = (os.path.join(base, path) for s in spellings for path in (_home_expanded(s, home), s))
    return list(dict.fromkeys(paths))


def _loops(path: str) -> bool:
    """Following `path`'s symlinks loops (the kernel's ELOOP); `realpath` then stops short."""
    try:
        os.stat(path)
    except OSError as error:
        return error.errno == errno.ELOOP
    return False


def form_hit(path: str) -> Hit | None:
    """What one absolute, normalised form of a write target names: a secret, or `/proc`, where
    `/proc/self` (and so `cwd`, `root`, `fd`) is this hook's process, not Claude's, so what the
    hook would resolve is not what Claude writes."""
    name = secret_in_target(path)
    if name:
        return Hit(name, "secrets")
    if path == PROC or path.startswith(PROC + "/"):
        return Hit(path, "proc: /proc/self there is the hook's own process, not Claude's")
    if _loops(path):
        return Hit(path, "a symlink loop: where it leads cannot be checked")
    return None


def target_hit(target: str, cwd: object, home: Path) -> Hit | None:
    """What writing `target` reaches: checked as written, made absolute (`..`, `//` and `/./`
    collapsed) in each way `target_paths` gives, with its symlinks resolved, and where the kernel
    opens it."""
    for spelling in dict.fromkeys((target, target.strip())):
        name = secret_in_target(spelling)
        if name:
            return Hit(name, "secrets")
    paths = target_paths(target, cwd, home)
    forms = [list(_forms(path)) for path in paths]
    for normal, *_ in forms:
        hit = form_hit(normal)
        if hit:
            return hit
    for form in (form for _, *resolved in forms for form in resolved):
        hit = form_hit(form)
        if hit:
            return Hit(target, f"{hit.reason}: it resolves into a guarded place, {form}")
    for place in (place for path in paths for place in _places(path, os.sep)):
        if place.by_process or place.in_proc:
            return Hit(target, BY_PROCESS)
        hit = form_hit(place.path)
        if hit:
            return Hit(target, f"{hit.reason}: it leads to a guarded place, {place.path}")
    return None


def write_hit(payload: dict[str, object], home: Path) -> Hit | None:
    """Edit, Write, NotebookEdit and MultiEdit: only the paths they write to are checked."""
    targets = write_targets(payload.get("tool_input"))
    if not targets:
        return Hit(str(payload.get("tool_name")), "no file_path or notebook_path to check")
    for target in targets:
        hit = target_hit(target, payload.get("cwd"), home)
        if hit:
            return hit
    return None


def is_template_path(path: str, cwd: object, home: Path) -> bool:
    """A Read, Grep or Glob path whose basename is an env template, and that nothing secret is
    reached through: as a write target, none of its forms (resolved too) is guarded."""
    basename = os.path.basename(path)
    if not (is_env_file(basename) and is_env_template(basename)):
        return False
    return target_hit(path, cwd, home) is None


def _opener(text: str, close: int) -> int | None:
    """The index of the bracket that `text[close]` (`)` or `]`) closes, when only name characters
    lie between them."""
    opening = GROUP_OPENING[text[close]].search(text, 0, close)
    return opening.start() if opening else None


def closes_call_or_index(text: str, close: int) -> bool:
    """The `)` or `]` at `close` ends a call or an index on a name (`load()`, `rows[0]`,
    `a[0][1]`), not a shell expansion (`$(x)`, `$name[1]`) or a group (`(x)`, `<(x)`). Each group
    holds only name characters, so a quote, blank or bracket in it means the opener found is not
    the real one (`$(true 'a(').env`) and the name stays refused."""
    while True:
        opener = _opener(text, close)
        if opener is None or opener == 0:
            return False
        before = text[opener - 1]
        if before not in GROUP_OPENING:
            # zsh drops a backslash-newline before it reads the line (`$\<NL>x[1,0]` is `$x[1,0]`).
            joined_before = text[:opener].replace("\\\n", "")
            return bool(NAME_CHAR.match(before)) and not SHELL_VARIABLE.search(joined_before)
        close = opener - 1


def follows_call_or_index(text: str, start: int) -> bool:
    """The match at `start` is an attribute of a call or an index (`rows[0].env`)."""
    return start > 0 and text[start - 1] in GROUP_OPENING and closes_call_or_index(text, start - 1)


def unglued_match(pattern: re.Pattern[str], text: str) -> re.Match[str] | None:
    """The first match of `pattern` that is not an attribute of a call or an index."""
    matches = pattern.finditer(text)
    return next((m for m in matches if not follows_call_or_index(text, m.start())), None)


def secret_name(
    text: str, kind: str, patterns: tuple[re.Pattern[str], ...] = SECRET_WORDS
) -> str | None:
    """The guarded name in one string: a word of one of `patterns` (an env file, `.ssh` or
    `.credentials.json`; an attribute of a call or an index does not count), or a short name in a
    path or in a word of a command."""
    for pattern in patterns:
        match = unglued_match(pattern, text)
        if match:
            return match.group(1)
    words = {PATH: [text], COMMAND: SHELL_WORD_BREAK.split(text)}.get(kind, [])
    return next(filter(None, map(short_name, words)), None)


@dataclass
class _Group:
    """A part of the text read apart: the root, or the inside of a `$(...)`, `${...}`, `$[...]` or
    backtick pair. `quote` is the quote it is in (`'`, `"`, or none); `depth` counts the brackets
    opened inside it, which its closer must not be taken for."""

    opener: str = ""
    closer: str = ""
    quote: str = ""
    depth: int = 0
    chars: list[str] = field(default_factory=list)
    # The default of `${x:-WORD}` read inline: its chars are the group it is in, and it is no
    # reading of its own.
    inline: bool = False
    # What a `$(...)` group knows of the shell text in it, word by word, so that a `)` that ends a
    # case pattern, or sits in a comment, is not taken for its close.
    word: str = ""  # the unquoted word being read ("" between words)
    command: bool = True  # the next word starts a command
    awaiting: int = 0  # `case` words whose `in` has not come
    arms: int = 0  # `case ... in` bodies that are open
    pattern: bool = False  # a case pattern is being read: its `)` is its own
    comment: bool = False  # in a comment, up to the end of the line
    # The reader cannot be sure where this `$(...)` group closes: a `case` sits inside a bracket of
    # it (its arm's `)` is read as the bracket's), or a `<<` is in it (a heredoc's body is text).
    unsure: bool = False
    # The word the group ends in goes on in text the reader cannot place: it is read as an
    # expansion, up to the next blank.
    slot: bool = False


class _Reader:
    """One pass over a command's text: quotes removed as the shell removes them, each expansion
    replaced by WILD, and the inside of an expansion read as a text of its own."""

    def __init__(
        self, text: str, *, tracking: bool = True, defaults: bool = False, slots: bool = False
    ) -> None:
        """`tracking`: a `$(...)` group follows the case patterns and comments in it. `defaults`: the
        word of `${x:-WORD}` and its like is part of the text around it, in place of the expansion.
        `slots`: the rest of the word a group the reader is unsure of ends in is any text."""
        self.text = text
        self.tracking = tracking
        self.defaults = defaults
        self.slots = slots
        self.at = 0
        self.root = _Group()
        self.open = [self.root]
        self.closed: list[_Group] = []

    def readings(self) -> list[str]:
        while self.at < len(self.text):
            self._step(self.open[-1], self.text[self.at])
        groups = [self.root, *self.closed, *(each for each in self.open[1:] if not each.inline)]
        return ["".join(group.chars) for group in groups]

    def _close(self) -> None:
        group = self.open.pop()
        if not group.inline:
            self.closed.append(group)
        if group.unsure and self.slots:
            self.open[-1].slot = True

    def _step(self, group: _Group, char: str) -> None:
        if not group.slot:
            self._read(group, char)
            return
        kept, quoted = len(group.chars), bool(group.quote)
        self._read(group, char)
        if char.isspace() and not quoted:
            group.slot = False
        else:  # the chars of a word the reader cannot place are the expansion's: its WILD stands
            del group.chars[kept:]

    def _read(self, group: _Group, char: str) -> None:
        if group.quote != "'" and char in WORD_MARKS:
            group.word += char
        if group.quote == "'":
            if char == "'":
                group.quote = ""
            else:
                group.chars.append(char)
            self.at += 1
        elif char == "\\":
            self._backslash(group)
        elif char == '"':
            group.quote = "" if group.quote else '"'
            self.at += 1
        elif char == "'" and not group.quote:
            group.quote = "'"
            self.at += 1
        elif char == "`":
            self._backtick(group)
        elif char == "$":
            self._dollar(group)
        else:
            self._plain(group, char)

    def _backslash(self, group: _Group) -> None:
        follower = self.text[self.at + 1 : self.at + 2]
        if group.quote and follower not in DOUBLE_QUOTE_ESCAPES:
            group.chars.append("\\")  # in double quotes a backslash escapes only these
            self.at += 1
            return
        group.chars.append("" if follower == "\n" else follower)
        self.at += 2

    def _backtick(self, group: _Group) -> None:
        self.at += 1
        if group.closer == "`":
            self._close()
        else:
            self._enter("", "`", group)

    def _dollar(self, group: _Group) -> None:
        follower = self.text[self.at + 1 : self.at + 2]
        if self.defaults and (match := DEFAULT_GROUP.match(self.text, self.at)):
            self.at = match.end()
            self.open.append(_Group("{", "}", chars=group.chars, inline=True))
        elif follower in GROUP_CLOSERS:
            self.at += 2
            self._enter(follower, GROUP_CLOSERS[follower], group)
        elif follower == "'" and not group.quote:
            self._ansi_c(group)
        elif follower == '"' and not group.quote:
            self.at += 1  # `$"..."` is a translated string: read as the double quotes
        elif match := EXPANSION.match(self.text, self.at):
            group.chars.append(WILD)
            self.at = match.end()
        else:
            group.chars.append("$")
            self.at += 1

    def _enter(self, opener: str, closer: str, group: _Group) -> None:
        group.chars.append(WILD)
        self.open.append(_Group(opener, closer))

    def _ansi_c(self, group: _Group) -> None:
        end = self.at + 2
        while end < len(self.text) and self.text[end] != "'":
            end += 2 if self.text[end] == "\\" else 1
        group.chars.append(_shell_words().ansi_c_text(self.text[self.at + 2 : end]))
        self.at = end + 1

    def _plain(self, group: _Group, char: str) -> None:
        self.at += 1
        if group.closer == ")" and not group.quote and self.tracking and self._follow(group, char):
            return
        if group.quote or not group.closer or char not in (group.opener, group.closer):
            group.chars.append(char)
        elif char == group.opener:
            group.depth += 1
            group.chars.append(char)
        elif group.depth:
            group.depth -= 1
            group.chars.append(char)
        else:
            self._close()

    def _follow(self, group: _Group, char: str) -> bool:
        """Read `char`, unquoted in a `$(...)` group, as shell text: the words, so that a `case` and
        its `in` are known, and a comment. True when the char is dealt with here and is no close or
        opener of the group: a comment's own, a `)` that ends a case pattern."""
        if group.comment:
            group.chars.append(char)
            group.comment = char != "\n"
            return True
        if char == "#" and not group.word:
            group.comment = True
            group.chars.append(char)
            return True
        if char == "<" and group.chars[-1:] == ["<"]:
            group.unsure = True
        if char not in WORD_ENDS:
            group.word += char
            return False
        self._end_word(group)
        if char == ")" and not group.depth and group.arms and group.pattern:
            group.pattern = False
            group.command = True
            group.chars.append(char)
            return True
        if char in COMMAND_STARTS:
            group.command = True
        if char in ";&" and group.chars[-1:] == [";"]:
            group.pattern = bool(group.arms)  # `;;`, `;&` and `;;&` end a case arm
        return False

    def _end_word(self, group: _Group) -> None:
        """The unquoted word just read in a `$(...)` group: `case` at the start of a command waits
        for its `in`, `in` opens a body, `esac` closes one; a keyword such as `then` leaves a
        command to come, any other word does not."""
        word, group.word = group.word, ""
        if not word:
            return
        if group.command and word == "case":
            group.unsure = group.unsure or group.depth > 0
            group.awaiting += 1
            group.command = False
        elif group.awaiting and word == "in":
            group.awaiting -= 1
            group.arms += 1
            group.pattern = True
            group.command = False
        elif group.command and group.arms and word == "esac":
            group.arms -= 1
            group.pattern = False
            group.command = False
        else:
            group.command = word in _shell_words().COMPOUND_PREFIXES


def readings(text: str) -> list[str]:
    """The texts a Bash command says: first the command with its quotes removed and each expansion
    (`$name`, `${...}`, `$(...)`, `$[...]`, a backtick pair, `$'...'` with an escape the guard
    cannot read) as WILD, then the inside of each `$(...)`, `${...}` and backtick pair the same
    way. One pass, so a long line costs a long line; an unterminated quote or group runs to the
    end of the text. A `$(...)` group closes at its own `)`: a `)` that ends a case pattern or
    sits in a comment does not close it."""
    return _Reader(text).readings()


def other_readings(text: str) -> list[str]:
    """The readings of the text that `readings` does not give, each one more pass over it: with
    every `$(...)` closed at its first `)` as the reader once read it (a case or a comment is read
    in a way the reader cannot be sure of, so the old reading stays beside the new), with the rest
    of a word that follows a group the reader is unsure of (a `case` in a bracket, a `<<`) as an
    expansion, and with the
    word of `${x:-WORD}`, `${x-WORD}`, `${x:=WORD}`, `${x=WORD}` and the `+` forms in place of the
    expansion: the shell gives the word when `x` has no value."""
    found: list[str] = []
    if "case" in text or "#" in text:
        found += _Reader(text, tracking=False).readings()
    if "case" in text or "<<" in text:
        found += _Reader(text, slots=True).readings()
    if DEFAULT_GROUP.search(text):
        found += _Reader(text, defaults=True).readings()
    return found


@functools.cache
def all_readings(text: str) -> tuple[str, ...]:
    """`readings` and `other_readings` of a text, read once: a command is looked at more than once."""
    return (*readings(text), *other_readings(text))


def starts_name(reading: str, at: int) -> bool:
    """A name may start at `reading[at]`: not glued to a name character before it (an expansion
    before it may end in a blank or a slash)."""
    return at == 0 or reading[at - 1] == WILD or not NAME_PART.fullmatch(reading[at - 1])


def spells_across_an_expansion(reading: str, stem: str, *, closed: bool) -> bool:
    """`stem` could be the text of `reading` when each expansion in it is any text, with a literal
    first and last character and an expansion between them (`.e${y}nv`, `.${y}sh`): the literal
    parts around an expansion. A name that starts or ends in an expansion (`$d.env`, `.e$y`) is
    not read: any word could be one. `closed`: a name character after it goes on the name."""
    live: set[tuple[int, bool]] = set()  # (stem characters read, an expansion among them)
    complete = False
    for at, char in enumerate(reading):
        if complete and (not closed or char == WILD or not NAME_PART.fullmatch(char)):
            return True
        complete = False
        following: set[tuple[int, bool]] = set()
        if char == WILD:
            for read, _ in live:
                following.update((more, True) for more in range(read, len(stem)))
        else:
            for read, expanded in live:
                if char == stem[read] and read + 1 < len(stem):
                    following.add((read + 1, expanded))
                elif char == stem[read]:
                    complete = complete or expanded
            if char == stem[0] and starts_name(reading, at):
                following.add((1, False))
        live = following
    return complete


def ends_a_name(reading: str, at: int) -> bool:
    """A name ends before `reading[at]`: the end of the text, or a character a name has none of."""
    return at >= len(reading) or not NAME_PART.fullmatch(reading[at])


def cut_by_an_expansion(reading: str, stem: str, *, closed: bool) -> bool:
    """An expansion could end or start `stem`, with at least CUT_RUN literal characters of it
    beside the expansion: a name cut off at the expansion that ends it (`.e$y`, `.ss${h}/id_rsa`:
    the literal start of a name, then an expansion that is followed by a character no name has), or
    one that starts it (`${x}nv`, `${x}sh`: an expansion where a name starts, then its literal end).
    A name that goes on after the expansion (`.e${y}x`) is not read, nor is a shorter run
    (`$base.$ext`), nor one glued to a name before it (`x.e$y`)."""
    for run in WILD_RUN.finditer(reading):
        for length in range(CUT_RUN, len(stem)):
            first = run.start() - length
            if (
                first >= 0
                and reading.startswith(stem[:length], first)
                and starts_name(reading, first)
            ):
                if ends_a_name(reading, run.end()):
                    return True
            tail = stem[len(stem) - length :]
            if starts_name(reading, run.start()) and reading.startswith(tail, run.end()):
                if not closed or ends_a_name(reading, run.end() + length):
                    return True
    return False


class _ShortName:
    """The states of a DOS short name of `stem` (`env~1`, `enviro~2.loc`), counted along the name:
    the stem's letters, then its filler, then the `~`, the digits and the extension."""

    def __init__(self, stem: str) -> None:
        self.stem = stem
        self.letters = len(stem)
        self.last_filler = self.letters + SHORT_FILLER
        self.tilde = self.last_filler + 1
        self.digits = self.tilde + 1
        self.last = self.digits + 1 + SHORT_EXTENSION

    def step(self, state: int, char: str) -> int | None:
        """The state after one more char, or None when the name cannot go on."""
        if state < self.letters:
            return state + 1 if char == self.stem[state] else None
        if state <= self.last_filler:
            if char == "~":
                return self.tilde
            return state + 1 if state < self.last_filler and char != "/" else None
        return self._after_the_tilde(state, char)

    def _after_the_tilde(self, state: int, char: str) -> int | None:
        if state == self.tilde:
            return self.digits if char.isdecimal() else None
        if state == self.digits and char.isdecimal():
            return self.digits
        if state == self.digits:
            return self.digits + 1 if char == "." else None
        return state + 1 if state < self.last and char != "/" else None

    def reach(self, state: int) -> range:
        """The states an expansion (any text without a slash or a tilde) can reach from `state`."""
        return range(state, (self.last_filler if state <= self.last_filler else self.last) + 1)


def spells_a_short_name(part: str, stem: str) -> bool:
    """`part` (a component of a path, in lower case, each expansion in it any text without a slash
    or a tilde) could be a DOS short name of `stem` with its `~` and at least CUT_RUN letters of the
    stem written out: `e${x}v~1`, `en$x~1`, `${x}nv~1`. Each state holds the most letters of the
    stem written out on the way to it."""
    name = _ShortName(stem)
    live = {0: 0}
    for char in part:
        following: dict[int, int] = {}
        for state, written in live.items():
            if char == WILD:
                targets = [(each, written) for each in name.reach(state)]
            else:
                moved = name.step(state, char)
                targets = [] if moved is None else [(moved, written + (state < name.letters))]
            for target, count in targets:
                following[target] = max(following.get(target, 0), count)
        live = following
    return any(state >= name.digits and written >= CUT_RUN for state, written in live.items())


def spelled_short_name(reading: str) -> str | None:
    """A component of a word of the reading that spells a short name across an expansion in it."""
    for word in SHELL_WORD_BREAK.split(reading):
        if WILD not in word:
            continue
        for part in word.split("/"):
            folded = part.casefold()
            if WILD in part and any(spells_a_short_name(folded, stem) for stem in SHORT_STEMS):
                return part.replace(WILD, "*")
    return None


def spelled_name(reading: str) -> str | None:
    """The guarded name that a reading spells across an expansion in it, or None."""
    if WILD not in reading:
        return None
    for stem, closed in SPELLED_STEMS:
        if spells_across_an_expansion(reading, stem, closed=closed) or cut_by_an_expansion(
            reading, stem, closed=closed
        ):
            return stem
    return spelled_short_name(reading)


def quoted_name(text: str, patterns: tuple[re.Pattern[str], ...] = SECRET_WORDS) -> str | None:
    """A guarded name in a Bash text that its quotes or an expansion in it hide: in one of its
    `readings`, with each expansion as one name character (what `secret_name` reads: a short name
    `ENV${y}~1` too), or spelled across an expansion in it."""
    if not QUOTE_OR_EXPANSION.search(text):
        return None
    for reading in all_readings(text):
        name = secret_name(reading.replace(WILD, FILLER), COMMAND, patterns)
        name = name or spelled_name(reading)
        if name:
            return name
    return None


def brace_hit(command: str, patterns: tuple[re.Pattern[str], ...] = SECRET_WORDS) -> Hit | None:
    """A word of a command that holds a brace, read as the words the shell makes of it
    (shell_words.brace_words): a guarded name in one of them, or a word that cannot be expanded
    (more than the cap, a range that holds a variable), which is refused."""
    expand = _shell_words().brace_words
    for word in filter(lambda part: "{" in part, BRACE_WORD_SPLIT.split(command)):
        made: list[str] | None = expand(word)
        if made is None:
            return Hit(f"{word[:BRACE_WORD_SHOWN]}...", UNREADABLE_BRACES)
        name = next(filter(None, (command_name(one, patterns) for one in made)), None)
        if name:
            return Hit(name, "secrets")
    return None


def command_name(text: str, patterns: tuple[re.Pattern[str], ...] = SECRET_WORDS) -> str | None:
    """The guarded name in a Bash text: as written, or as its quotes and expansions read."""
    return secret_name(text, COMMAND, patterns) or quoted_name(text, patterns)


def codex_homes(home: Path) -> tuple[str, ...]:
    """Codex's home folders, `~/.codex` and CODEX_HOME when it is set and not empty, each as
    written, with its links resolved and where the kernel opens it. One that cannot be made absolute
    is left out: the name `.codex` still guards."""
    found: list[str] = []
    for folder in filter(None, (str(home / CODEX_FOLDER), os.environ.get("CODEX_HOME"))):
        try:
            found.extend(_forms(os.path.abspath(folder)))
            places = _places(folder, os.getcwd())
            found.extend(place.path for place in places if not _in_doubt(place))
        except OSError:  # a relative one, and the working directory is gone
            continue
    return tuple(dict.fromkeys(found))


def is_codex_login_folder(folder: str, home: Path) -> bool:
    """An `auth.json` directly in `folder` is a login: the folder is named `.codex` or is a Codex
    home. A `**` at its end may stand for no folder at all."""
    while os.path.basename(folder) == "**":
        folder = os.path.dirname(folder)
    return os.path.basename(folder) == CODEX_FOLDER or folder in codex_homes(home)


def login_in_path(path: str, folder: str, home: Path) -> str | None:
    """The login file that a Read, Grep or Glob path names or links to, from the call's `folder`:
    `.credentials.json`, or `auth.json` directly in a Codex home, or in a folder that cannot be
    told."""
    for spelling in dict.fromkeys((path, path.strip())):
        expanded = _home_expanded(spelling, home)
        places = _places(expanded, folder)
        for form in (*_forms(os.path.join(folder, expanded)), *(place.path for place in places)):
            parent, name = os.path.split(form)
            if name == CREDENTIALS or (name == AUTH and is_codex_login_folder(parent, home)):
                return name
        if _names_a_login_in_doubt(expanded, places):
            return AUTH
    return None


def secret_by_link(path: str, folder: str, home: Path) -> str | None:
    """The `.env…` file or `.ssh` that a Read, Grep or Glob path leads to from the call's `folder`,
    by a link or a `..`, in any case. The path's own text is `secret_name`'s to judge. A short name
    met on the way is no secret: a folder of any kind may have it."""
    for spelling in dict.fromkeys((path, path.strip())):
        expanded = _home_expanded(spelling, home)
        _, *resolved = _forms(os.path.join(folder, expanded))
        for form in (*resolved, *(place.path for place in _places(expanded, folder))):
            full_names = ("" if short_name(part) else part for part in form.split("/"))
            name = secret_in_target("/".join(full_names))
            if name:
                return name
    return None


def _names_a_login_in_doubt(path: str, places: frozenset[_Place]) -> bool:
    """`path` is an `auth.json` whose folder the walk cannot tell. Any other name in doubt keeps the
    answer of its forms: most of /proc is harmless to read."""
    return os.path.basename(path) == AUTH and any(map(_in_doubt, places))


def command_spellings(command: str) -> Iterator[str]:
    """A Bash command in each way the hook reads it: as written and as the words its braces make,
    each also with its quotes removed and each expansion as one name character."""
    expand = _shell_words().brace_words
    words = (word for word in BRACE_WORD_SPLIT.split(command) if "{" in word)
    for text in (command, *(made for word in words for made in expand(word) or [])):
        yield text
        if QUOTE_OR_EXPANSION.search(text):
            yield from (reading.replace(WILD, FILLER) for reading in all_readings(text))


def names_codex_home(text: str, homes: tuple[str, ...]) -> bool:
    """`text` says `.codex`, `CODEX_HOME` or the own path of a Codex home."""
    if unglued_match(CODEX_DIR, text) or CODEX_HOME_NAME.search(text):
        return True
    return any(re.search(rf"(?<![\w.\-]){re.escape(each)}(?![\w.\-])", text) for each in homes)


def is_in_codex_home(path: str, homes: tuple[str, ...]) -> bool:
    """`path` is a folder named `.codex` or a Codex home, or lies in a Codex home."""
    return os.path.basename(path) == CODEX_FOLDER or any(
        path == each or path.startswith(each.rstrip("/") + "/") for each in homes
    )


def reaches_codex_home(command: str, folder: str, workdir: object, home: Path) -> bool:
    """A command that names a Codex home, that runs in one (the call's `folder` or `workdir`), or
    that has a word which leads into one from the call's folder, or names an `auth.json` in a folder
    that cannot be told."""
    homes = codex_homes(home)
    texts = [HOME_IN_COMMAND.sub(lambda _: str(home), text) for text in command_spellings(command)]
    if any(names_codex_home(text, homes) for text in texts):
        return True
    ran_in = _home_expanded(workdir, home) if isinstance(workdir, str) else ""
    words = (word for text in texts for word in SHELL_WORD_BREAK.split(text))
    paths = dict.fromkeys(filter(None, (folder, ran_in, *words)))
    return any(_leads_into_codex_home(path, folder, homes) for path in paths)


def _leads_into_codex_home(path: str, folder: str, homes: tuple[str, ...]) -> bool:
    if any(is_in_codex_home(form, homes) for form in _forms(os.path.join(folder, path))):
        return True
    places = _places(path, folder)
    return _names_a_login_in_doubt(path, places) or any(
        is_in_codex_home(place.path, homes) for place in places
    )


def codex_login(command: str, folder: str, workdir: object, home: Path) -> Hit | None:
    """`auth.json` in a command that reaches a Codex home."""
    name = command_name(command, (AUTH_FILE,))
    hit = Hit(name, "secrets") if name else brace_hit(command, (AUTH_FILE,))
    return hit if hit and reaches_codex_home(command, folder, workdir, home) else None


def text_hit(checked: Checked, cwd: object, workdir: object, home: Path) -> Hit | None:
    """A guarded word (an env file, `.ssh`, `.credentials.json`) in one string of a Read, Grep,
    Glob or Bash call, or a short name in one of its paths or as a word of its command (the data
    parts blanked). The basename of a path that is an env template is left out. A word of a command
    that holds a brace is read as the names it expands to too, and a command as its quotes and
    expansions read it (`quoted_name`). A guarded file is also found through a link of a path
    (`login_in_path`, `secret_by_link`), and Codex's `auth.json` with a Codex home (`codex_login`)."""
    text = checked.text
    if checked.kind == BRACES:
        return Hit(f"{text[:BRACE_WORD_SHOWN]}...", UNREADABLE_BRACES)
    if checked.kind == PATH and is_template_path(text, cwd, home):
        text = os.path.dirname(text)
    folder = cwd if isinstance(cwd, str) and cwd.startswith("/") else ""
    name = secret_name(text, checked.kind)
    if not name and checked.kind == PATH:
        name = login_in_path(checked.text, folder, home) or secret_by_link(
            checked.text, folder, home
        )
    if name:
        return Hit(name, "secrets")
    if checked.kind != COMMAND:
        return None
    name = quoted_name(text)
    if name:
        return Hit(name, "secrets")
    return brace_hit(text) or codex_login(text, folder, workdir, home)


def blocked(payload: dict[str, object]) -> Hit | None:
    home = Path.home()
    if payload.get("tool_name") in WRITERS:
        return write_hit(payload, home)
    tool_input = payload.get("tool_input")
    workdir = tool_input.get("workdir") if isinstance(tool_input, dict) else None
    for checked in checked_strings(payload):
        secret = text_hit(checked, payload.get("cwd"), workdir, home)
        if secret:
            return secret
    return None


def run() -> int:
    try:
        payload = hook_support.loads(sys.stdin.read())
        if not isinstance(payload, dict):
            raise ValueError("payload is not an object")
    except ValueError as exc:
        print(f"coven {HOOK}: could not parse hook input ({exc}); blocking", file=sys.stderr)
        hook_support.log_failure(HOOK, f"could not parse hook input ({exc})")
        return 2
    hit = blocked(payload)
    if hit:
        print(f"coven {HOOK}: access to '{hit.name}' is blocked ({hit.reason})", file=sys.stderr)
        return 2
    return 0


def main() -> int:
    try:
        return run()
    # Fail closed on any error (closed stdin, a broken sibling module, a bug): Claude treats every
    # exit code but 2 as non-blocking.
    except Exception as exc:
        print(f"coven {HOOK}: internal error ({exc!r}); blocking", file=sys.stderr)
        logging.exception("coven %s: internal error; blocking", HOOK)
        hook_support.log_failure(HOOK, f"internal error ({exc!r})")
        return 2


if __name__ == "__main__":
    sys.exit(main())
