"""hook_support: the loader and the failure log the hooks share. The hooks reach it with an import
at module top, so a missing or broken one crashes the hook, and fail-closed.sh must turn that crash
into a block."""

import json
import os
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType

import pytest
import test_pm_permissions as pm_tests
import test_proc
import test_prod_guard as prod_tests
from support import cpu_clock, load_module

from coven import safe_json

HOOKS = Path(__file__).resolve().parents[2] / "hooks"
SUPPORT = "hook_support.py"
ROLE = "COVEN_SESSION_ROLE"
SECRET = "/p/" + ".env"

Run = Callable[..., subprocess.CompletedProcess[str]]

# The fake tools of test_proc.py, bound by name as the conftest binds the guards' fixtures.
tools = test_proc.tools
open_stdin = test_proc.open_stdin

BROKEN_SUPPORT = {
    "missing": None,
    "import": "raise RuntimeError('hook_support broken at import')\n",
    "syntax": "def broken(:\n",
}
BROKEN_LOGS = {
    "missing": None,
    "import": "raise RuntimeError('log module broken at import')\n",
    "call": "def log_event(hook, record):\n    raise RuntimeError('log call broken')\n",
    "syntax": "def broken(:\n",
}


def copy_hooks(tmp_path: Path) -> Path:
    """A private copy of the hooks folder, without bytecode."""
    copy = tmp_path / "plugin" / "hooks"
    shutil.copytree(HOOKS, copy, ignore=shutil.ignore_patterns("__pycache__"))
    return copy


def break_module(folder: Path, name: str, source: str | None) -> None:
    """Replace `name` in `folder` with `source`, or delete it when `source` is None."""
    if source is None:
        (folder / name).unlink()
    else:
        (folder / name).write_text(source, encoding="utf-8")


def load(path: Path, name: str) -> ModuleType:
    return load_module(path, name)


@pytest.fixture
def modern_python(tmp_path: Path) -> dict[str, str]:
    """PATH whose python3 is this interpreter, so fail-closed.sh does not depend on the system one."""
    shim = tmp_path / "modern-bin"
    shim.mkdir()
    python = shim / "python3"
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    python.chmod(python.stat().st_mode | stat.S_IXUSR)
    return {"PATH": f"{shim}{os.pathsep}{os.environ['PATH']}"}


def read_payload(path: str) -> dict[str, object]:
    return {"tool_name": "Read", "tool_input": {"file_path": path}}


def bash_payload(command: str, cwd: Path) -> dict[str, object]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


@pytest.fixture
def support() -> Iterator[ModuleType]:
    """The shipped hook_support, loaded in this process; the siblings it registers are removed."""
    known = set(sys.modules)
    yield load(HOOKS / SUPPORT, "coven_test_hook_support")
    for name in set(sys.modules) - known:
        del sys.modules[name]


@pytest.mark.parametrize("breakage", sorted(BROKEN_SUPPORT))
def test_a_broken_hook_support_blocks_deny_secrets_through_the_wrapper(
    run_hook: Run, tmp_path: Path, modern_python: dict[str, str], breakage: str
) -> None:
    hooks = copy_hooks(tmp_path)
    break_module(hooks, SUPPORT, BROKEN_SUPPORT[breakage])
    proc = run_hook(
        hooks / "fail-closed.sh",
        read_payload("/p/notes.txt"),
        modern_python,
        args=(str(hooks / "deny_secrets.py"),),
    )
    assert proc.returncode == 2
    assert proc.stderr.endswith("coven: deny-secrets failed (exit 1); blocking\n")


def run_pm(
    run_hook: Run, hooks: Path, env: dict[str, str], tmp_path: Path, *argv: str
) -> subprocess.CompletedProcess[str]:
    """pm_permissions through fail-closed.sh, asked about `git status`."""
    return run_hook(
        hooks / "fail-closed.sh",
        bash_payload("git status", tmp_path),
        env,
        args=(str(hooks / "pm_permissions.py"), *argv),
    )


@pytest.mark.parametrize("breakage", sorted(BROKEN_SUPPORT))
def test_a_pm_permission_request_is_denied_when_hook_support_is_broken(
    run_hook: Run, tmp_path: Path, modern_python: dict[str, str], breakage: str
) -> None:
    # Exit 2 is not honoured for a PermissionRequest, so the answer must be the deny verdict.
    hooks = copy_hooks(tmp_path)
    env = {**modern_python, ROLE: "pm"}
    intact = run_pm(run_hook, hooks, env, tmp_path)
    break_module(hooks, SUPPORT, BROKEN_SUPPORT[breakage])
    proc = run_pm(run_hook, hooks, env, tmp_path)
    decision = json.loads(proc.stdout)["hookSpecificOutput"]
    assert (intact.returncode, "damaged" in intact.stdout) == (0, False)
    assert proc.returncode == 0
    assert decision["hookEventName"] == "PermissionRequest"
    assert decision["decision"]["behavior"] == "deny"
    assert "hook files are damaged" in decision["decision"]["message"]
    assert "reinstall" in decision["decision"]["message"].lower()


@pytest.mark.parametrize("breakage", sorted(BROKEN_SUPPORT))
def test_a_pm_pre_tool_use_guard_blocks_with_exit_2_when_hook_support_is_broken(
    run_hook: Run, tmp_path: Path, modern_python: dict[str, str], breakage: str
) -> None:
    hooks = copy_hooks(tmp_path)
    break_module(hooks, SUPPORT, BROKEN_SUPPORT[breakage])
    proc = run_pm(run_hook, hooks, {**modern_python, ROLE: "pm"}, tmp_path, "--pre-tool-use")
    assert proc.returncode == 2
    assert proc.stdout == ""
    assert "coven pm-permissions: " in proc.stderr
    assert "hook files are damaged" in proc.stderr


@pytest.mark.parametrize("argv", [(), ("--pre-tool-use",)], ids=["permission", "pre-tool-use"])
def test_outside_a_pm_session_a_broken_hook_support_prints_nothing_and_allows(
    run_hook: Run, tmp_path: Path, modern_python: dict[str, str], argv: tuple[str, ...]
) -> None:
    hooks = copy_hooks(tmp_path)
    break_module(hooks, SUPPORT, None)
    proc = run_pm(run_hook, hooks, modern_python, tmp_path, *argv)
    assert (proc.returncode, proc.stdout) == (0, "")


@pytest.mark.parametrize("hook", ["session_context.py", "memory_context.py"])
def test_a_missing_hook_support_is_reported_by_the_context_hooks_not_swallowed(
    run_hook: Run, tmp_path: Path, modern_python: dict[str, str], hook: str
) -> None:
    hooks = copy_hooks(tmp_path)
    break_module(hooks, SUPPORT, None)
    proc = run_hook(hooks / "fail-closed.sh", {}, modern_python, args=(str(hooks / hook),))
    assert proc.returncode == 2
    assert proc.stdout == ""
    assert "failed (exit 1); blocking" in proc.stderr


@pytest.mark.parametrize("breakage", sorted(BROKEN_LOGS))
@pytest.mark.parametrize(("target", "code"), [("/p/notes.txt", 0), (SECRET, 2)])
def test_a_broken_hooklog_does_not_change_the_deny_secrets_verdict(
    run_hook: Run, tmp_path: Path, breakage: str, target: str, code: int
) -> None:
    hooks = copy_hooks(tmp_path)
    break_module(hooks, "hooklog.py", BROKEN_LOGS[breakage])
    proc = run_hook(hooks / "deny_secrets.py", read_payload(target))
    assert proc.returncode == code, proc.stderr


@pytest.mark.parametrize("breakage", sorted(BROKEN_LOGS))
def test_log_failure_never_raises_when_the_log_module_is_broken(
    tmp_path: Path, support: ModuleType, breakage: str
) -> None:
    hooks = copy_hooks(tmp_path)
    break_module(hooks, "hooklog.py", BROKEN_LOGS[breakage])
    copied = load(hooks / SUPPORT, "coven_test_broken_log_support")
    assert copied.log_failure("demo", "something failed") is None


def test_log_failure_writes_one_error_record_for_the_hook(
    support: ModuleType, tmp_path: Path
) -> None:
    support.log_failure("demo-hook", "it broke")
    log = tmp_path / "home" / ".cache" / "coven" / "logs" / "demo-hook.jsonl"
    record = log.read_text(encoding="utf-8").splitlines()[-1]
    assert '"error": "it broke"' in record
    assert '"ts"' in record


def test_siblings_are_registered_as_coven_hook_and_loaded_once(support: ModuleType) -> None:
    module = support.sibling("hooklog")
    assert module.__name__ == "coven_hook_hooklog"
    assert sys.modules["coven_hook_hooklog"] is module
    assert support.sibling("hooklog") is module
    assert Path(module.__file__) == HOOKS / "hooklog.py"


def test_a_sibling_is_found_next_to_hook_support(tmp_path: Path, support: ModuleType) -> None:
    hooks = copy_hooks(tmp_path)
    (hooks / "extra.py").write_text("VALUE = 7\n", encoding="utf-8")
    copied = load(hooks / SUPPORT, "coven_test_copied_support")
    assert copied.sibling("extra").VALUE == 7
    with pytest.raises(FileNotFoundError):
        support.sibling("extra")


def test_a_missing_sibling_raises_so_the_check_that_needs_it_fails(support: ModuleType) -> None:
    with pytest.raises(FileNotFoundError):
        support.sibling("no_such_hook_module")


def test_running_the_hooks_through_the_launcher_caches_bytecode_in_the_hooks_folder(
    run_hook: Run, tmp_path: Path, modern_python: dict[str, str]
) -> None:
    hooks = copy_hooks(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    wrapper = hooks / "fail-closed.sh"

    def run(script: str, payload: dict[str, object], *argv: str, env: dict[str, str]) -> None:
        run_hook(wrapper, payload, env, args=(str(hooks / script), *argv))

    run("deny_secrets.py", bash_payload("cat notes.txt | head", repo), env=modern_python)
    run("pm_permissions.py", bash_payload("git push origin main", repo), env=modern_python)
    run("session_context.py", {}, env=modern_python)
    run("memory_context.py", {"cwd": str(repo)}, env=modern_python)
    cached = {path.name.split(".")[0] for path in hooks.rglob("*.pyc")}
    # Each hook, hook_support and the siblings they load by path (shell_words, hooklog, ...).
    assert {"deny_secrets", "pm_permissions", "hook_support", "shell_words", "hooklog"} <= cached
    assert {path.parent.name for path in hooks.rglob("*.pyc")} == {"__pycache__"}


def test_log_failure_survives_a_failing_sibling_loader(
    support: ModuleType, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def refuse(name: str) -> ModuleType:
        raise ImportError(name)

    monkeypatch.setattr(support, "sibling", refuse)
    assert support.log_failure("demo", "something failed") is None
    assert "coven demo: could not write the hook log" in caplog.text


def test_no_hook_is_named_like_a_standard_library_module() -> None:
    # Each hook puts its folder first on sys.path, so such a name would shadow the real module.
    names = {path.stem for path in HOOKS.glob("*.py")}
    assert names
    assert names & sys.stdlib_module_names == set()


def test_loads_decodes_up_to_the_depth_limit_and_refuses_past_it(support: ModuleType) -> None:
    assert support.loads("[" * 512 + "]" * 512)
    with pytest.raises(ValueError, match="nested deeper than 512"):
        support.loads("[" * 513 + "]" * 513)
    with pytest.raises(ValueError, match="nested deeper than 512"):
        support.loads('{"a":' * 100_000)


def test_loads_does_not_count_brackets_inside_strings(support: ModuleType) -> None:
    text = '{"k": "' + "[{" * 1000 + r"\"" + "[" * 1000 + '", "l": ["\\\\"]}'
    assert support.loads(text) == json.loads(text)


def test_loads_and_coven_safe_json_agree(support: ModuleType) -> None:
    """The hooks cannot import coven (they run `python3 -I` from the plugin folder), so the guard
    exists twice; this keeps the two from drifting."""
    depths = (1, 511, 512, 513, 5000)
    samples = [
        *("[" * depth + "]" * depth for depth in depths),
        r'{"a": "[[[[", "b": ["\\"]}',
        "[1,",
        "",
        '"' + "[" * 2000 + '"',
    ]
    for text in samples:
        outcomes = []
        for loads in (support.loads, safe_json.loads):
            try:
                outcomes.append(("value", loads(text)))
            except ValueError as error:
                outcomes.append(("error", type(error).__name__))
        assert outcomes[0] == outcomes[1], text[:40]


# CPU time, not wall-clock: a loaded CI runner stretches the wall time of a right check past a bound
# that a slow one would still miss. The cut-off line costs about 0.002 s of CPU on a developer
# machine, with the cycle collector paused (`cpu_clock`); a string pattern that fails at the
# cut-off string and is tried again at every later quote (a mandatory closing quote) costs about
# 13 s. The limit leaves the right check 500 times its cost and fails the quadratic one 13 times
# over.
UNTERMINATED_STRING_CPU_SECONDS = 1.0


def test_loads_checks_an_unterminated_string_in_linear_time(support: ModuleType) -> None:
    line = '{"text": "' + '\\"' * 30_000  # input cut off mid-string
    with cpu_clock() as clock, pytest.raises(json.JSONDecodeError):
        support.loads(line)
    assert clock.seconds < UNTERMINATED_STRING_CPU_SECONDS


# ---- run_reaped_bytes: the same runner for output that is not text ---------------------------------


def test_run_reaped_bytes_returns_what_the_process_wrote_and_reads_what_it_is_given(
    support: ModuleType,
) -> None:
    done = support.run_reaped_bytes(
        ["sh", "-c", "cat; printf '\\377\\000' >&2"], timeout=5.0, input=b"a\xffb\n"
    )
    assert (done.returncode, done.stdout, done.stderr) == (0, b"a\xffb\n", b"\xff\x00")


def test_run_reaped_bytes_keeps_the_output_so_far_when_it_times_out(support: ModuleType) -> None:
    with pytest.raises(subprocess.TimeoutExpired) as raised:
        support.run_reaped_bytes(["sh", "-c", "printf '\\377'; sleep 30"], timeout=0.5)
    assert raised.value.output == b"\xff"


# ---- the sites: each git call of a hook goes through run_reaped -----------------------------------


def call_project_key(tools: Callable[..., test_proc.Leaky], tmp_path: Path) -> test_proc.Leaky:
    tool = tools("git", str(tmp_path))
    key = load_module(HOOKS / "project_key.py", "coven_project_key_site")
    assert key.git_output(tmp_path, ["rev-parse", "--show-toplevel"]) == str(tmp_path)
    return tool


def call_pm_permissions(tools: Callable[..., test_proc.Leaky], tmp_path: Path) -> test_proc.Leaky:
    tool = tools("git", "main\n")
    assert pm_tests.pm._git(str(tmp_path), "rev-parse", "--abbrev-ref", "HEAD") == "main"
    return tool


def call_prod_guard(tools: Callable[..., test_proc.Leaky], tmp_path: Path) -> test_proc.Leaky:
    tool = tools("git", "abc blob 3\n")
    assert prod_tests.pg._git(tmp_path, "cat-file", "--batch-check") == b"abc blob 3\n"
    return tool


HOOK_SITES = [
    pytest.param(call_project_key, id="project_key"),
    pytest.param(call_pm_permissions, id="pm_permissions"),
    pytest.param(call_prod_guard, id="prod_guard"),
]


@pytest.mark.usefixtures("open_stdin")
@pytest.mark.parametrize("call", HOOK_SITES)
def test_a_hook_gives_git_dev_null_and_kills_the_member_it_leaves(
    call: Callable[[Callable[..., test_proc.Leaky], Path], test_proc.Leaky],
    tools: Callable[..., test_proc.Leaky],
    tmp_path: Path,
) -> None:
    tool = call(tools, tmp_path)
    assert tool.stdin == "/dev/null"
    assert test_proc.wait_until_dead(tool.member)


def hanging_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A git that starts a member and does not answer; the member's pid lands in `work/member`."""
    folder = tmp_path / "tools"
    folder.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    (folder / "git").write_text(f"#!/bin/sh\nsleep 30 & echo $! > {work}/member\nwait\n")
    (folder / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    return work


def test_pm_permissions_gives_up_on_a_git_that_does_not_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = hanging_git(tmp_path, monkeypatch)
    monkeypatch.setattr(pm_tests.pm, "GIT_TIMEOUT", 0.5)
    with pytest.raises(pm_tests.pm.Unsupported, match="git timed out after 0.5 s"):
        pm_tests.pm._git(str(work), "status")
    assert test_proc.wait_until_dead(int((work / "member").read_text()))


def test_prod_guard_gives_up_on_a_git_that_does_not_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = hanging_git(tmp_path, monkeypatch)
    monkeypatch.setattr(prod_tests.pg, "GIT_TIMEOUT", 0.5)
    with pytest.raises(prod_tests.pg.StoreError, match="git timed out after 0.5 s"):
        prod_tests.pg._git(work, "status")
    assert test_proc.wait_until_dead(int((work / "member").read_text()))


def test_project_key_gives_up_on_a_git_that_does_not_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = hanging_git(tmp_path, monkeypatch)
    key = load_module(HOOKS / "project_key.py", "coven_project_key_timeout")
    monkeypatch.setattr(key, "GIT_TIMEOUT", 0.5)
    assert key.git_output(work, ["status"]) is None
    assert test_proc.wait_until_dead(int((work / "member").read_text()))


def test_project_key_reads_output_that_is_not_utf8_as_no_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "tools"
    folder.mkdir()
    (folder / "git").write_text("#!/bin/sh\nprintf 'a\\377b'\n")
    (folder / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    key = load_module(HOOKS / "project_key.py", "coven_project_key_bytes")
    assert key.git_output(tmp_path, ["status"]) is None
