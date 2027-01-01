"""Judge one tool call in the test's own process, with the answer that the hook run as a script gives.

A hook started as a process costs a Python start and, for a script of 10,000 lines, its compilation.
`judge` runs the loaded module instead and returns the same `CompletedProcess`. A new process also
starts with nothing remembered and takes what it changed with it, so `judge` empties the caches
of the hook's modules first and puts the state of this process back afterwards.

`test_in_process.py` asks the same calls both ways. What tests the process itself (its arguments, its
stdin, a PATH, another copy of the hook's files) stays a process: `run_hook` of conftest.py.
"""

import contextlib
import functools
import gc
import inspect
import io
import json
import logging
import os
import signal
import subprocess
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import ModuleType
from typing import TypeIs

HOOKS = Path(__file__).resolve().parents[2] / "hooks"
# What the hooks handle themselves: the deadline, and the signals that end a git call's group.
SIGNALS = (signal.SIGALRM, signal.SIGTERM, signal.SIGHUP)

type Cache = functools._lru_cache_wrapper[object]


def hook_modules(hook: ModuleType) -> list[ModuleType]:
    """`hook` and every loaded module of the hooks folder: one that `sys.modules` names, that a
    variable holds, or that a loader remembers. `sys.modules` alone is not enough: another copy of a
    hook may since have put its own sibling there under the same name."""
    reached: dict[int, ModuleType] = {}
    named = [each for each in list(sys.modules.values()) if isinstance(each, ModuleType)]
    waiting = [hook, *(each for each in named if is_of_the_hooks(each))]
    while waiting:
        module = waiting.pop()
        if id(module) not in reached:
            reached[id(module)] = module
            waiting += [each for each in modules_held(module) if is_of_the_hooks(each)]
    return list(reached.values())


def is_of_the_hooks(module: ModuleType) -> bool:
    return os.path.dirname(vars(module).get("__file__") or "") == str(HOOKS)


def modules_held(module: ModuleType) -> list[ModuleType]:
    """The modules in the variables of `module` and in what its loaders remember."""
    values = list(vars(module).values())
    loaders = [each for each in values if is_cache(each) and is_loader(each)]
    # A `functools.cache` keeps its answers in a dict that only the garbage collector shows.
    kept = [each for each in gc.get_referents(*loaders) if isinstance(each, dict)]
    answers = [answer for each in kept for answer in each.values()]
    return [each for each in (*values, *answers) if isinstance(each, ModuleType)]


def caches(hook: ModuleType) -> list[Cache]:
    """Every cache of a function or a method in the hook's modules, found by looking, so that a new
    one is never missed. Not the loaders of a sibling module: a new process would load the same
    code, and the module's own caches are in the list."""
    return [
        value
        for module in hook_modules(hook)
        for holder in (module, *(each for each in vars(module).values() if isinstance(each, type)))
        for value in vars(holder).values()
        if is_cache(value) and not is_loader(value)
    ]


def is_cache(value: object) -> TypeIs[Cache]:
    return isinstance(value, functools._lru_cache_wrapper)


def is_loader(cache: Cache) -> bool:
    """Whether the cached function returns a module."""
    return inspect.get_annotations(cache.__wrapped__).get("return") is ModuleType


@contextlib.contextmanager
def state_put_back() -> Iterator[None]:
    """Undo what a call may leave in this process: the environment, the working folder, the umask,
    the signal handlers, the timer, `sys` and the root logger."""
    environment, folder = dict(os.environ), os.getcwd()
    mask = os.umask(0o077)
    os.umask(mask)
    handlers = {number: signal.getsignal(number) for number in SIGNALS}
    path, argv, streams = list(sys.path), sys.argv, (sys.stdin, sys.stdout, sys.stderr)
    root = logging.getLogger()
    logged_by, level = list(root.handlers), root.level
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)  # before its handler goes
        for number, handler in handlers.items():
            signal.signal(number, handler)
        root.handlers[:] = logged_by
        root.setLevel(level)
        sys.path[:], sys.argv = path, argv
        sys.stdin, sys.stdout, sys.stderr = streams
        os.umask(mask)
        os.chdir(folder)
        if dict(os.environ) != environment:
            os.environ.clear()
            os.environ.update(environment)


def _written(stream: io.TextIOWrapper) -> str:
    """What the hook wrote, as `subprocess.run(text=True)` reads it."""
    stream.flush()
    stream.seek(0)
    return io.TextIOWrapper(io.BytesIO(stream.buffer.read()), encoding="utf-8").read()


def judge(
    hook: ModuleType,
    payload: object,
    env: Mapping[str, str] | None = None,
    *,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    """The answer of `hook`, a loaded module, to `payload` (sent as JSON, or a raw string) on its
    stdin. `env` is added to the test's own environment, as `run_hook` does."""
    script = str(hook.__file__)
    text = payload if isinstance(payload, str) else json.dumps(payload)
    stdin = io.TextIOWrapper(io.BytesIO(text.encode()), encoding="utf-8")
    stdout = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
    stderr = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", errors="backslashreplace")
    for cache in caches(hook):
        cache.cache_clear()
    with state_put_back():
        os.environ.update(env or {})
        if cwd is not None:
            os.chdir(cwd)
        sys.argv = [script]
        sys.stdin, sys.stdout, sys.stderr = stdin, stdout, stderr
        # pytest's own handlers would take the traceback that a new process writes to stderr.
        root = logging.getLogger()
        root.handlers[:] = []
        root.setLevel(logging.WARNING)
        code: int = getattr(hook, "cli", hook.main)()  # what the script runs
    return subprocess.CompletedProcess([script], code, _written(stdout), _written(stderr))
