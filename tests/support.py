"""Constants and helpers shared by the tests; fixtures live in the conftest files."""

import fcntl
import gc
import importlib.util
import os
import resource
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import pytest
import reaping

REPO = Path(__file__).resolve().parents[1]
# The skills the spec ships (its "Skills" table); a test keeps this equal to the `skills/` folders.
SHIPPED_SKILLS = frozenset(
    {
        "setup",
        "manager",
        "shared-memory",
        "handoff",
        "project-standard",
        "clean-code",
        "ceo-review",
        "office-hours",
        "grill-me",
        "subagent-driven-development",
        "adaptive-development",
        "requesting-code-review",
        "systems-map",
    }
)
CHECK = REPO / "standard/check.py"
# The standard's Python modules: `check.py` and the siblings it loads from its own directory.
CHECK_MODULES = (
    "check.py",
    "check_mod.py",
    "check_parts.py",
    "check_python.py",
    "check_repo.py",
    "check_stages.py",
    "check_ts.py",
)


# The `check_env` a module returns to run the real runner: `run_check` copies it, never edits it.
REAL_RUNNER: dict[str, str | None] = {"COVEN_CHECK_RUNNER": None}


def load_module(
    path: Path, name: str, *, register: bool = False, restore_path: bool = False
) -> ModuleType:
    """Import the file at `path` as module `name`, writing no bytecode next to it.

    `register` puts the module in `sys.modules` before it runs (what a dataclass or a sibling
    that imports it by name needs). `restore_path` puts `sys.path` back afterwards, for a module
    that inserts its own folder. Whatever else the file imports stays imported.
    """
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path} as {name}")
    module = importlib.util.module_from_spec(spec)
    if register:
        sys.modules[name] = module
    path_before, bytecode_before = list(sys.path), sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = bytecode_before
        if restore_path:
            sys.path[:] = path_before
    return module


def cpu_seconds() -> float:
    """User plus system CPU time of this process and of its finished children, in seconds.

    The speed tests bound the CPU a call costs, not its wall-clock time: a loaded CI runner
    stretches the wall time of a right call past any bound that a slow one would still miss.
    """
    usages = (resource.getrusage(who) for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN))
    return sum(usage.ru_utime + usage.ru_stime for usage in usages)


@dataclass
class CpuClock:
    """The CPU seconds a `cpu_clock()` block spent; read it after the block."""

    seconds: float = 0.0


@contextmanager
def cpu_clock() -> Iterator[CpuClock]:
    """Record in `clock.seconds` the CPU time spent in the block, with the cycle collector paused.

    A collection pass costs what the whole heap holds (0.17 s in a full test worker), not what the
    call under test does: its pauses would land in the bound of whichever test they interrupt.
    The collector is put back as it was, enabled or not, when the block ends.
    """
    clock = CpuClock()
    was_enabled = gc.isenabled()
    gc.disable()
    before = cpu_seconds()
    try:
        yield clock
    finally:
        clock.seconds = cpu_seconds() - before
        if was_enabled:
            gc.enable()


def best_time(call: Callable[[], object], runs: int = 3) -> float:
    """The least CPU time, in seconds, of `runs` calls of `call`, each read with `cpu_clock`.

    Most speed tests compare the best time of a small input with that of a large one (growth, not
    a fixed bound). A busy machine stretches the wall-clock time of the large input more than that
    of the small one, because it runs for longer; it changes the CPU time much less.
    """
    times = []
    for _ in range(runs):
        with cpu_clock() as clock:
            call()
        times.append(clock.seconds)
    return min(times)


def receipt(out: subprocess.CompletedProcess[str]) -> str:
    """The receipt line: the last line `check.py` printed."""
    return out.stdout.splitlines()[-1]


# A pyproject.toml that passes the standard's settings stage (shared by the check tests).
GOOD: dict = {
    "project": {"name": "demo", "requires-python": ">=3.12", "dependencies": []},
    "tool": {
        "ruff": {
            "extend": ".coven/ruff.toml",
            "src": ["src"],
            "target-version": "py312",
            "lint": {"extend-select": ["N"]},
        },
        "mypy": {
            "strict": True,
            "enable_error_code": [
                "ignore-without-code",
                "possibly-undefined",
                "truthy-bool",
                "redundant-expr",
                "exhaustive-match",
            ],
            "files": ["src"],
        },
        "pytest": {"ini_options": {"strict": True, "filterwarnings": ["error"]}},
        "coverage": {"run": {"branch": True}},
    },
}


def _value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_value(item) for item in value) + "]"
    assert isinstance(value, str)
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return '"' + escaped.replace("\n", "\\n").replace("\r", "\\r") + '"'


def dump_toml(data: dict, prefix: tuple[str, ...] = ()) -> str:
    """A tiny TOML writer: nested tables, strings, booleans and lists of those."""
    scalars = [(k, v) for k, v in data.items() if not isinstance(v, dict)]
    tables = [(k, v) for k, v in data.items() if isinstance(v, dict)]
    out = []
    if prefix:
        out.append("[" + ".".join(f'"{p}"' if "-" in p else p for p in prefix) + "]")
    out.extend(f"{k if '-' not in k else chr(34) + k + chr(34)} = {_value(v)}" for k, v in scalars)
    text = "\n".join(out) + "\n"
    for key, table in tables:
        text += "\n" + dump_toml(table, (*prefix, key))
    return text


CORE = "def add(a: int, b: int) -> int:\n    return a + b\n"
TEST_CORE = "from pkg.core import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"


# Building a test repo takes well under a second; a minute is a call that is stuck.
GIT_TIMEOUT = 60.0


def git(root: Path, *args: str) -> str:
    argv = ["git", *args]
    done = reaping.run_reaped(argv, timeout=GIT_TIMEOUT, cwd=root)
    if done.returncode != 0:
        raise subprocess.CalledProcessError(done.returncode, argv, done.stdout, done.stderr)
    return done.stdout


def commit_all(root: Path) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "change")


@contextmanager
def _exclusive(directory: Path) -> Iterator[None]:
    """Holds `<directory>.lock` exclusively, so parallel workers do the cached work one at a time."""
    lock = directory.with_name(directory.name + ".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)  # released when the file closes, crashes included
        yield


def install_once(home: Path, install: Callable[[Path], None]) -> None:
    """Runs `install(home)` unless `home/installed` says an earlier run finished it.

    Workers that wait for the lock find the marker and skip the work.
    """
    marker = home / "installed"
    with _exclusive(home):
        if not marker.is_file():
            install(home)
            marker.write_text("")


FIXTURES = REPO / "tests/fixtures"


# `npm ci` fetches a fixture's whole tree; ten minutes is far above a slow network, far below a hang.
NPM_CI_TIMEOUT = 600.0


def npm_ci(fixture: Path, home: Path) -> None:
    for file in ("package.json", "package-lock.json"):
        shutil.copy(fixture / file, home / file)
    try:
        done = reaping.run_reaped(
            ["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"],
            timeout=NPM_CI_TIMEOUT,
            cwd=home,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"npm ci did not finish in {NPM_CI_TIMEOUT:g} s")
    if done.returncode != 0:
        pytest.fail(f"npm ci failed: {done.stderr[-2000:]}")


# A TypeScript project that passes every stage (shared by the TypeScript stage tests). The test
# runner decides the layout: c8 + node:test keeps tests in `test/`, Vitest next to the code.
TS_INDEX = "export function add(a: number, b: number): number {\n  return a + b;\n}\n"
TS_SUB = "export function sub(a: number, b: number): number {\n  return a - b;\n}\n"
TS_TSCONFIG = {
    "c8": (
        '{{\n  "extends": ["{base}"],\n  "compilerOptions": {{\n    "target": "es2022",\n'
        '    "module": "nodenext",\n    "noEmit": true,\n    "allowJs": true,\n'
        '    "types": ["node"],\n'
        '    "allowImportingTsExtensions": true,\n    "erasableSyntaxOnly": true\n  }},\n'
        '  "include": ["src", "test", "eslint.config.mjs"]\n}}\n'
    ),
    "vitest": (
        '{{\n  "extends": ["{base}"],\n  "compilerOptions": {{\n    "target": "es2022",\n'
        '    "module": "nodenext",\n    "noEmit": true,\n    "allowJs": true\n  }},\n'
        '  "include": ["src", "eslint.config.mjs", "vitest.config.mjs"]\n}}\n'
    ),
}
TS_FIXTURES = {"c8": "ts-project", "vitest": "ts-vitest"}
# Config files are linted too, so the tsconfig compiles them. The base types its
# own export, so a plain spread is not an unsafe `any` even where .coven/ cannot resolve
# typescript-eslint (a project below the repo root).
VITEST_CONFIG = 'export default {\n  test: { coverage: { include: ["src/**"] } },\n};\n'
ESLINT_CONFIG = 'import coven from "{up}/eslint.config.mjs";\n\nexport default [{own}...coven];\n'
# A project at the repo root keeps the standard's own files out of its lint (`eslint .`).
ROOT_IGNORES = '{ ignores: [".coven/"] }, '


def ts_test(runner: str, function: str, args: str, result: int) -> tuple[str, str]:
    """A test file for `function` (from src/<function>.ts): its path in the project and its text."""
    if runner == "vitest":
        return f"src/{function}.test.ts", (
            'import { expect, test } from "vitest";\n\n'
            f'import {{ {function} }} from "./{function}.js";\n\n'
            f'test("{function}", () => {{\n  expect({function}({args})).toBe({result});\n}});\n'
        )
    return f"test/{function}.test.ts", (
        'import assert from "node:assert/strict";\nimport { test } from "node:test";\n\n'
        f'import {{ {function} }} from "../src/{function}.ts";\n\n'
        f'void test("{function}", () => {{\n  assert.equal({function}({args}), {result});\n}});\n'
    )


def write_ts_project(
    app: Path, node_modules: Path, repo: Path, runner: str = "c8", *, check_js: bool = False
) -> None:
    """A TypeScript project at `app` that passes every stage, using `repo`'s one `.coven/`.

    `node_modules` (installed from the runner's fixture) is linked in and ignored by git.
    `check_js` makes tsc type-check the JavaScript files too, the standard's ESLint base included.
    """
    (repo / ".coven").mkdir(exist_ok=True)
    for name in ("tsconfig.base.json", "eslint.config.mjs"):
        shutil.copy(REPO / "standard/typescript" / name, repo / ".coven" / name)
    up = Path(os.path.relpath(repo / ".coven", app)).as_posix()
    up = up if up.startswith("../") else f"./{up}"  # a bare `.coven/...` names a package
    (app / "src").mkdir(parents=True)
    for name in ("package.json", "package-lock.json"):
        shutil.copy(FIXTURES / TS_FIXTURES[runner] / name, app / name)
    tsconfig = TS_TSCONFIG[runner].format(base=f"{up}/tsconfig.base.json")
    if check_js:
        tsconfig = tsconfig.replace('"allowJs": true', '"allowJs": true,\n    "checkJs": true')
    (app / "tsconfig.json").write_text(tsconfig)
    own = ROOT_IGNORES if app == repo else ""
    (app / "eslint.config.mjs").write_text(ESLINT_CONFIG.format(up=up, own=own))
    (app / "src/add.ts").write_text(TS_INDEX)
    path, text = ts_test(runner, "add", "1, 2", 3)
    (app / path).parent.mkdir(exist_ok=True)
    (app / path).write_text(text)
    if runner == "vitest":
        (app / "vitest.config.mjs").write_text(VITEST_CONFIG)
    (app / "node_modules").symlink_to(node_modules, target_is_directory=True)
    ignore = repo / ".gitignore"
    ignore.write_text((ignore.read_text() if ignore.is_file() else "") + "node_modules\n")


PROC_LINE = 'PROC_ROOT = Path("/proc")'


def neutral_hook(store_path: Path) -> None:
    """Point the installed hook's ancestor walk at a folder without processes.

    The real process tree may or may not run under a session role (a test run from a project
    manager does), and a hook that git starts as a subprocess cannot be monkeypatched. The role
    refusal itself is tested in process with a fake /proc.
    """
    hook = store_path / ".git" / "hooks" / "pre-commit"
    text = hook.read_text(encoding="utf-8")
    assert PROC_LINE in text
    hook.write_text(text.replace(PROC_LINE, 'PROC_ROOT = Path("/nonexistent-coven-proc")'))
