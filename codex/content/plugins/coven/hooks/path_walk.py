"""Where a path leads, walked one component at a time, as the kernel walks it.

`os.path.normpath` drops a `..` before it follows the link in front of it, and `os.path.realpath`
follows the links of the process that asks: `/proc/self/cwd` is then the hook's own folder, not the
folder of the shell a command runs in. A guard that has to know where a write lands walks the path
here instead. It only reads links and lists folders, and it reads nothing under /proc: the links
there are known by name.
"""

import fnmatch
import functools
import os
import re
from collections.abc import Callable, Iterator
from typing import NamedTuple

GLOB_CHARS = frozenset("*?[")
EXPANSION = re.compile(r"[$`]")  # a variable or a command's output: any text may stand there
CLASS_BY_NAME = re.compile(r"\[[:=.]")  # `[[:alpha:]]`, which fnmatch does not read
MOST_BRACKETS = 100  # fnmatch reads a run of `[` in the square of its length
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
MOST_STEPS = 20_000  # what a pattern that matches many links may cost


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


@functools.lru_cache(maxsize=8192)
def places(path: str, folder: str) -> frozenset[Place]:
    """The places `path`, read from `folder`, may lead to: one, or more when a component of `path`
    is a pattern (a glob, `$`, a backtick). `folder` and what a link holds are names, never
    patterns. `~` is the caller's to expand. Empty for a text that is no path (it holds a NUL)."""
    if "\0" in path:
        return frozenset()
    written = tuple(path.split("/"))
    ahead = () if path.startswith("/") else tuple(folder.split("/"))
    links_in = functools.cache(_links_in)  # a pattern asks about the same folder over and over
    found: set[Place] = set()
    todo = [_Step("/", ahead, at=0, by_process=False, links=0)]
    met: set[_Step] = set()
    taken = 0
    while todo:
        step = todo.pop()
        if step.links > MOST_LINKS:
            found.add(_in_doubt(step.here))
        elif not step.ahead and step.at == len(written):
            found.add(Place(step.here, step.by_process, _in_proc(step.here)))
        else:
            for after in _next_steps(step, written, folder, links_in):
                taken += 1
                if taken > MOST_STEPS:
                    return frozenset({*found, _in_doubt(step.here)})
                if _may_meet_another(step, after):
                    if after in met:
                        continue
                    met.add(after)
                todo.append(after)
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
    step: _Step, written: tuple[str, ...], folder: str, links_in: Callable[[str], list[str]]
) -> Iterator[_Step]:
    """The steps past the next component: one, or one for each name a pattern stands for."""
    if step.ahead:
        names, step = [step.ahead[0]], step._replace(ahead=step.ahead[1:])
    else:
        names, step = _names(step.here, written[step.at], links_in), step._replace(at=step.at + 1)
    for name in names:
        if name in ("", "."):
            yield step
        elif name == "..":
            yield step._replace(here=os.path.dirname(step.here))
        else:
            more = bool(step.ahead) or step.at < len(written)
            yield _entered(step, os.path.join(step.here, name), folder, more=more)


def _entered(step: _Step, path: str, folder: str, *, more: bool) -> _Step:
    """The step after the walk enters `path`: at the start of its target when it is a link. `more`:
    something follows it, if only a slash."""
    target: str | None
    if own := OWN_LINK.fullmatch(path):
        target, by_process = folder if own[1] == "cwd" else "/", True
    else:
        target = None if path in STREAMS and not more else _target(path)
        by_process = step.by_process or (more and OPEN_FILE.fullmatch(path) is not None)
    if target is None:
        return step._replace(here=path, by_process=by_process)
    here = "/" if target.startswith("/") else step.here
    return _Step(here, (*target.split("/"), *step.ahead), step.at, by_process, step.links + 1)


def _target(path: str) -> str | None:
    """What the link at `path` holds; None when it is no link, or one in /proc not named here."""
    if path in NAMED_LINKS:
        return NAMED_LINKS[path]
    if _in_proc(path):
        return None
    try:
        return os.readlink(path)
    except OSError:
        return None


def _names(here: str, part: str, links_in: Callable[[str], list[str]]) -> list[str]:
    """The names a component of the path may stand for in the folder `here`: itself, and for a
    pattern each special name and each link on the disk that it matches."""
    pattern = _pattern(part)
    if not GLOB_CHARS.intersection(pattern):
        return [part]
    candidates = {*_special_names(here), *links_in(here)}
    return [part, *sorted(name for name in candidates if fnmatch.fnmatchcase(name, pattern))]


def _pattern(part: str) -> str:
    """`part` as fnmatch is to read it. When fnmatch cannot read it all (an expansion, a class by
    name, very many brackets), its literal start and then anything; the start ends before a `[`,
    whose set may hold what cannot be read."""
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


def _links_in(here: str) -> list[str]:
    if _in_proc(here):
        return []
    try:
        with os.scandir(here) as entries:
            return [entry.name for entry in entries if entry.is_symlink()]
    except OSError:
        return []
