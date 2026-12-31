"""Where a path leads, walked one component at a time, as the kernel walks it.

A guard needs this to know where a write lands, which `os.path.normpath` and `os.path.realpath`, run
in the hook's own process, can each get wrong. The walk opens no file: it reads links and lists
folders, never under /proc, whose links are known by name. What one word may cost is bounded, and
what the walk cannot follow to its end it answers as in doubt.
"""

import contextlib
import fnmatch
import functools
import math
import os
import re
import sys
from collections.abc import Iterator
from typing import NamedTuple

GLOB_CHARS = frozenset("*?[")
PATTERN = re.compile(r"[*?\[$`]")  # what lets a word stand for other names than its own
EXPANSION = re.compile(r"[$`]")  # a variable or a command's output: any text may stand there
CLASS_BY_NAME = re.compile(r"\[[:=.]")  # `[[:alpha:]]`, which fnmatch does not read
# A bracket set that holds a class by name, with no expansion in it: `[[:digit:]]`, `[^[:space:]x]`.
_NAMED = r"\[(?::[a-z]+:|=[^\]$`]+=|\.[^\]$`]+\.)\]"
SET_WITH_A_CLASS = re.compile(rf"\[[!^]?\]?[^\[\]$`]*(?:{_NAMED}[^\[\]$`]*)+\]")
MOST_BRACKETS = 100  # fnmatch reads a run of `[` in the square of its length
LONGEST_PATTERN = 1024  # a name has 255 bytes at most, and compiling a huge pattern is slow
# Links whose target every process sees under its own /proc/self, by name: the answer is the same on
# a machine that lacks one of them.
NAMED_LINKS = {
    "/dev/fd": "/proc/self/fd",
    "/dev/stdin": "/proc/self/fd/0",
    "/dev/stdout": "/proc/self/fd/1",
    "/dev/stderr": "/proc/self/fd/2",
    "/proc/thread-self": "/proc/self/task/self",
    "/proc/net": "/proc/self/net",
    "/proc/mounts": "/proc/self/mounts",
}
# Streams that a write may end at: with anything after them, a slash included, they are links.
STREAMS = frozenset({"/dev/stdout", "/dev/stderr"})
PROCESS = r"/proc/[^/]+(?:/task/[^/]+)?"
# A process's own folder and root, and a file it holds open, which may be a folder.
OWN_LINK = re.compile(rf"{PROCESS}/(cwd|root)")
OPEN_FILE = re.compile(rf"{PROCESS}/fd/[^/]+")
PROCESS_FOLDER = re.compile(PROCESS)
MOST_LINKS = 40  # the kernel's own limit
# What one word may cost: steps along its places, names listed or matched for its patterns, and,
# for a word with a pattern, the characters of the texts walked to, summed over the steps. Past any
# of them, the walk stops in doubt.
MOST_STEPS = 20_000
MOST_NAMES = 100_000
MOST_TEXT = 4 * 1024 * 1024
LONGEST_WORD = 64 * 1024  # bytes; a longer word is not walked
LONGEST_OPENED = 4096  # the kernel opens no path this long, so nothing is read at or in one


class Place(NamedTuple):
    """Where a path may lead. `path` is absolute, with no `..` and no link the walk could follow; a
    component that is not there, or that is a pattern, stays as written. `by_process`: it goes by
    a process's own link (its folder, its root, an open file with more path after it). `in_proc`:
    it ends inside /proc, where a write may change a file that is open somewhere else. Both are set
    for a walk that could not be followed to its end; `path` is then a guess."""

    path: str
    by_process: bool
    in_proc: bool


class _Step(NamedTuple):
    here: str  # what is walked so far
    ahead: tuple[str, ...]  # names from the folder and from links, walked before the path's rest
    at: int  # the next component of the path
    by_process: bool
    links: int


class _SpentError(Exception):
    """A walk has cost as much as one word may."""


class _Matcher:
    """What the patterns of one walk stand for. It reads each component once, lists each folder
    once, matches each pattern against a folder once, and raises _SpentError past MOST_NAMES
    names."""

    def __init__(self) -> None:
        self._looked = 0
        self._parsed = functools.cache(_parse)
        self._matched = functools.cache(self._match)
        self._listed = functools.cache(self._list)

    def names(self, here: str, part: str, *, more: bool) -> list[str]:
        """The names the component `part` may stand for in the folder `here`: itself; for a
        pattern, `..` when it can climb, and each special name and link that it matches, and each
        folder too when `more` path follows."""
        pattern, climbs = self._parsed(part)
        if pattern is None:
            return [part]
        climbing = [".."] if climbs else []
        if len(here) >= LONGEST_OPENED:  # nothing there to match, and a long text is not kept
            return [part, *climbing]
        return [part, *climbing, *self._matched(here, pattern, more)]

    def _match(self, here: str, pattern: str, more: bool) -> list[str]:
        links, folders = self._listed(here)
        names = {*_special_names(here), *links, *(folders if more else ())}
        self._look(len(names))
        return sorted(name for name in names if fnmatch.fnmatchcase(name, pattern))

    def _list(self, here: str) -> tuple[list[str], list[str]]:
        """The links and the folders in `here`; none under /proc, which is not read."""
        links: list[str] = []
        folders: list[str] = []
        if _in_proc(here):
            return links, folders
        with contextlib.suppress(OSError), os.scandir(here) as entries:
            for entry in entries:
                self._look(1)
                if entry.is_symlink():
                    links.append(entry.name)
                elif entry.is_dir(follow_symlinks=False):
                    folders.append(entry.name)
        return links, folders

    def _look(self, count: int) -> None:
        self._looked += count
        if self._looked > MOST_NAMES:
            raise _SpentError


@functools.lru_cache(maxsize=8192)
def places(path: str, folder: str) -> frozenset[Place]:
    """The places `path`, read from `folder`, may lead to: one, or more when a component of `path`
    is a pattern (a glob, `$`, a backtick). A pattern stands for itself, for `..` when it starts
    with a dot and can match it, and for each special name, link and, when more path follows,
    folder that it matches. `folder` and what a link holds are names, never patterns. `~` is the
    caller's to expand.

    Empty for a text that is no path: one that cannot be a file name (a NUL, a lone surrogate), or
    one over LONGEST_WORD bytes with no pattern. In doubt for a `folder` that cannot be a file
    name, for a longer word with a pattern, and for a walk past MOST_LINKS links, MOST_STEPS steps,
    MOST_NAMES names or, for a word with a pattern, MOST_TEXT characters of walked text."""
    size = _size(path)
    if size is None:
        return frozenset()
    if _size(folder) is None or (size > LONGEST_WORD and PATTERN.search(path)):
        return frozenset({_in_doubt("/")})
    if size > LONGEST_WORD:
        return frozenset()
    return _walked(path, folder)


def named_places(path: str, folder: str) -> frozenset[Place]:
    """`places` of a path whose every component is a name, none a pattern, as a tool takes one."""
    if not PATTERN.search(path):
        return places(path, folder)
    # `places` reads patterns in its path and none in its folder, so all of it goes there. A
    # process's own folder in such a path is then in doubt.
    return places("", os.path.join(folder, path))


def _size(text: str) -> int | None:
    """The bytes of `text` as a file name; None when it cannot be one."""
    if "\0" in text:
        return None
    try:
        return len(os.fsencode(text))
    except UnicodeEncodeError:
        return None


def _walked(path: str, folder: str) -> frozenset[Place]:
    written = tuple(path.split("/"))
    ahead = () if path.startswith("/") else tuple(folder.split("/"))
    matcher = _Matcher()
    found: set[Place] = set()
    step = _Step("/", ahead, at=0, by_process=False, links=0)  # the last one walked from
    todo = [step]
    met: set[_Step] = set()
    taken = 0
    # only a word with a pattern can branch, and so build a long text over and over
    text_left = MOST_TEXT if PATTERN.search(path) else math.inf
    try:
        while todo:
            step = todo.pop()
            if step.links > MOST_LINKS:
                found.add(_in_doubt(step.here))
            elif not step.ahead and step.at == len(written):
                found.add(Place(step.here, step.by_process, _in_proc(step.here)))
            else:
                for after in _next_steps(step, written, folder, matcher):
                    taken += 1
                    text_left -= len(after.here)
                    if taken > MOST_STEPS or text_left < 0:
                        raise _SpentError
                    if _may_meet_another(step, after):
                        if after in met:
                            continue
                        met.add(after)
                    todo.append(after)
    except _SpentError:
        found.add(_in_doubt(step.here))
    return frozenset(found)


def _in_doubt(here: str) -> Place:
    """The answer for a walk that could not be followed to its end."""
    return Place(here, by_process=True, in_proc=True)


def _in_proc(path: str) -> bool:
    return f"{path}/".startswith("/proc/")


def _may_meet_another(before: _Step, after: _Step) -> bool:
    """Whether two walks can arrive at `after`: only by going up or through a link. A step one name
    deeper is not worth keeping to compare: a long path would cost the square of its length."""
    return after.links > before.links or len(after.here) < len(before.here)


def _next_steps(
    step: _Step, written: tuple[str, ...], folder: str, matcher: _Matcher
) -> Iterator[_Step]:
    """The steps past the next component: one, or one for each name a pattern stands for."""
    if step.ahead:
        part, step, is_name = step.ahead[0], step._replace(ahead=step.ahead[1:]), True
    else:
        part, step, is_name = written[step.at], step._replace(at=step.at + 1), False
    more = bool(step.ahead) or step.at < len(written)
    for name in [part] if is_name else matcher.names(step.here, part, more=more):
        if name in ("", "."):
            yield step
        elif name == "..":
            # interned: many steps up in a long path arrive at the same text, which is kept once
            yield step._replace(here=sys.intern(os.path.dirname(step.here)))
        else:
            yield _entered(step, os.path.join(step.here, name), folder, more=more)


def _entered(step: _Step, path: str, folder: str, *, more: bool) -> _Step:
    """The step after the walk enters `path`: at the start of its target when it is a link. `more`:
    something follows it, if only a slash."""
    target: str | None
    if own := OWN_LINK.fullmatch(path):
        target, by_process = folder if own[1] == "cwd" else "/", True
    else:
        target = None if not more and path in STREAMS else _target(path)
        by_process = step.by_process or (more and OPEN_FILE.fullmatch(path) is not None)
    if target is None:
        return step._replace(here=path, by_process=by_process)
    here = "/" if target.startswith("/") else step.here
    return _Step(here, (*target.split("/"), *step.ahead), step.at, by_process, step.links + 1)


def _target(path: str) -> str | None:
    """What the link at `path` holds; None when it is no link, or one in /proc not named here."""
    if path in NAMED_LINKS:
        return NAMED_LINKS[path]
    if len(path) >= LONGEST_OPENED or _in_proc(path):
        return None
    try:
        return os.readlink(path)
    except OSError:
        return None


def _parse(part: str) -> tuple[str | None, bool]:
    """A component as a pattern, None when it stands for its own name only; and whether that
    pattern can match `..`."""
    pattern = fnmatch_pattern(part)
    if not GLOB_CHARS.intersection(pattern):
        return None, False
    # sh, and bash before 5.2, match `..` with a pattern that starts with a dot
    return pattern, part.startswith(".") and fnmatch.fnmatchcase("..", pattern)


def fnmatch_pattern(part: str) -> str:
    """The component `part` as fnmatch is to read it. A pattern over LONGEST_PATTERN reads as
    anything. A set that holds a class by name stands for any one character. When fnmatch cannot
    read it all (an expansion, a class left after that, very many brackets), its literal start and
    then anything; the start ends before a `[`, whose set may hold what cannot be read."""
    if len(part) > LONGEST_PATTERN and PATTERN.search(part):
        return "*"
    part = SET_WITH_A_CLASS.sub("?", part)
    expansion = EXPANSION.search(part)
    if expansion or CLASS_BY_NAME.search(part) or part.count("[") > MOST_BRACKETS:
        start = part if expansion is None else part[: expansion.start()]
        part = f"{start.partition('[')[0]}*"
    return part.replace("[^", "[!")


def _special_names(here: str) -> Iterator[str]:
    """The names in `here` that the walk knows without reading the disk."""
    if here == "/":
        yield from ("proc", "dev")
    if here == "/proc":
        yield "self"
    if PROCESS_FOLDER.fullmatch(here):
        yield from ("cwd", "root", "fd", "task")
    yield from (os.path.basename(link) for link in NAMED_LINKS if os.path.dirname(link) == here)
