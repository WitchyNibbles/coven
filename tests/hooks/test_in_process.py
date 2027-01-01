"""`in_process.judge` gives the answer of the hook as it ships: the same calls, judged in this process
and by a real one. And it forgets what an earlier call left, as a new process does."""

import functools
import gc
import json
import logging
import os
import signal
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from unittest import mock

import pytest
import test_prod_guard as prod_tests
from corpus_harness import deny_secrets, pg
from in_process import (
    HOOKS,
    Cache,
    caches,
    hook_modules,
    is_cache,
    is_loader,
    is_of_the_hooks,
    judge,
)
from support import load_module
from test_prod_guard import PROD_COMMAND, ROLE, Run, approve, bash, tool

type Setup = Callable[[Path], object]


@dataclass(frozen=True)
class Call:
    """One tool call: `<home>` in its payload is the scratch home. `said` is a part of the refusal,
    empty for a call that is allowed."""

    payload: object
    said: str = ""
    role: str | None = None
    setup: Setup | None = None


def no_valid_guard(store: Path) -> None:
    prod_tests.git(store, "update-ref", "-d", "HEAD")
    prod_tests.invalid_guard(store)


def delete_guard(store: Path) -> None:
    prod_tests.configure(store, latch=True)
    (store / "systems/guard.json").unlink()
    prod_tests.commit(store)


def guard_off(store: Path) -> None:
    (store / "systems/guard.json").unlink()


def broken_config(_store: Path) -> None:
    prod_tests.write_config("{nope")


def no_commits(store: Path) -> None:
    prod_tests.git(store, "update-ref", "-d", "HEAD")


def expired(store: Path) -> None:
    approve(store, expires=prod_tests.in_hours(-1))


SETTINGS = "<home>/.claude/settings.json"
PROD_CALLS: dict[str, Call] = {
    "allowed": Call(bash("ls -la src")),
    "allowed-pm": Call(bash("git status && ls -la src"), role="pm"),
    "allowed-read": Call(tool("Read", file_path="<home>/proj/a.md"), role="pm"),
    "production": Call(bash(PROD_COMMAND), "is production"),
    "production-pm": Call(bash(PROD_COMMAND), "is production", "pm"),
    "production-other-role": Call(bash(PROD_COMMAND), "is production", "reviewer"),
    "gated": Call(bash("mail-cli send x"), "is gated"),
    "production-tool": Call(tool("mcp__orders__write"), "is production"),
    "approved": Call(bash(PROD_COMMAND), setup=approve),
    "approval-expired": Call(bash(PROD_COMMAND), "is production", setup=expired),
    "zone-unrestricted": Call(bash(f"rm {SETTINGS}")),
    "zone-pm": Call(bash(f"rm {SETTINGS}"), "cannot write to", "pm"),
    "zone-empty-role": Call(bash(f"rm {SETTINGS}"), "cannot write to", ""),
    "zone-other-role": Call(bash(f"rm {SETTINGS}"), "a 'x' session cannot write to", "x"),
    "zone-write": Call(tool("Write", file_path=SETTINGS, content="{}"), "cannot write to", "pm"),
    "zone-glob": Call(bash("rm ~/.cl*/settings.json"), "cannot write to", "pm"),
    "zone-not-ascii": Call(bash("rm ~/.claude/é.json"), "cannot write to", "pm"),
    "internal-error": Call(bash("rm ~/.claude/é\ud800"), "Traceback (most recent call", "pm"),
    "role-change": Call(bash(f"{ROLE}=x ls"), "cannot change", "pm"),
    "installer": Call(bash("npm i -g @anthropic-ai/claude-code"), "cannot run", "pm"),
    "session": Call(bash("claude -p hi"), "cannot start claude sessions", "pm"),
    "host-not-written": Call(bash('ssh "$X" uptime'), "with a host that is not written", "pm"),
    "coven-command": Call(bash("coven approve x"), "cannot run coven approve", "pm"),
    "without-environment": Call(bash("env -i coven doctor"), "without its environment", "pm"),
    "guard-off": Call(bash(PROD_COMMAND), setup=guard_off),
    "guard-deleted": Call(bash("ls"), setup=delete_guard),
    "guard-deleted-pm": Call(
        bash("ls"), "is missing from the committed store", "pm", setup=delete_guard
    ),
    "guard-deleted-read": Call(tool("Read", file_path="/tmp/x"), role="pm", setup=delete_guard),
    "no-valid-guard": Call(bash("ls"), prod_tests.NO_VALID_GUARD, setup=no_valid_guard),
    "last-valid-guard": Call(
        bash(PROD_COMMAND), "its last valid version is enforced", setup=prod_tests.break_guard
    ),
    "no-commits": Call(bash("ls"), "no commits", setup=no_commits),
    "config-broken": Call(bash("ls"), setup=broken_config),
    "config-broken-pm": Call(bash("ls"), "not valid JSON", "pm", broken_config),
    "payload-not-json": Call("not json", "could not parse hook input"),
    "payload-empty": Call("", "could not parse hook input"),
    "payload-array": Call([], "could not parse hook input"),
    "payload-too-deep": Call("[" * 600, "nested deeper than 512"),
    "payload-odd-call": Call({"tool_name": 3, "tool_input": {}}, "could not parse hook input"),
}
SECRET_CALLS: dict[str, Call] = {
    "allowed": Call(bash("ls -la src")),
    "allowed-write": Call(tool("Write", file_path="<home>/proj/a.md", content=".env")),
    "env": Call(bash("cat .env"), "access to '.env' is blocked (secrets)"),
    "ssh": Call(bash("ls ~/.ssh"), "access to '.ssh' is blocked"),
    "glob": Call(tool("Glob", pattern="**/.env*"), "is blocked"),
    "write": Call(tool("Write", file_path="<home>/.ssh/x", content=""), "is blocked"),
    "login": Call(tool("Read", file_path="<home>/.codex/auth.json"), "access to 'auth.json'"),
    "payload-not-json": Call("not json", "could not parse hook input"),
    "payload-array": Call([], "could not parse hook input"),
    "payload-too-deep": Call("[" * 600, "nested deeper than 512"),
}
CALLS = [
    *(pytest.param(pg, call, id=f"prod-{name}") for name, call in PROD_CALLS.items()),
    *(
        pytest.param(deny_secrets, call, id=f"secrets-{name}")
        for name, call in SECRET_CALLS.items()
    ),
]


def prepared(call: Call, store: Path) -> tuple[str, dict[str, str]]:
    """What the hook gets on stdin and in its environment, once the store is as the call needs."""
    if call.setup is not None:
        call.setup(store)
    text = call.payload if isinstance(call.payload, str) else json.dumps(call.payload)
    filled = text.replace("<home>", str(prod_tests.home()))
    return filled, {} if call.role is None else {ROLE: call.role}


def taken_log() -> list[dict[str, object]]:
    """The hook's log without the time of each record; the log starts empty again."""
    records = []
    for file in sorted(prod_tests.home().glob(".cache/coven/logs/*.jsonl")):
        records += [json.loads(line) for line in file.read_text().splitlines()]
        file.unlink()
    return [{key: value for key, value in record.items() if key != "ts"} for record in records]


@pytest.mark.parametrize(("hook", "call"), CALLS)
def test_a_call_gets_the_answer_of_the_hook_run_as_a_process(
    run_hook: Run, store: Path, hook: ModuleType, call: Call
) -> None:
    text, env = prepared(call, store)
    shipped = run_hook(Path(str(hook.__file__)), text, env)
    shipped_log = taken_log()
    judged = judge(hook, text, env)
    assert (judged.returncode, judged.stdout, judged.stderr) == (
        shipped.returncode,
        shipped.stdout,
        shipped.stderr,
    )
    assert taken_log() == shipped_log
    assert shipped.returncode == (2 if call.said else 0), shipped.stderr
    assert call.said in shipped.stderr


def test_a_bug_in_a_rule_is_reported_as_a_process_reports_it(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the traceback, which Python's root logger writes to stderr when nothing else took it."""

    def boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("bug")

    monkeypatch.setattr(pg, "explain", boom)
    done = judge(pg, bash("ls"))
    assert done.returncode == 2
    assert done.stderr.startswith(f"{prod_tests.PREFIX} internal error")
    assert "Traceback" in done.stderr


# -- nothing is remembered ----------------------------------------------------------------------------


def all_caches_of(modules: list[ModuleType]) -> list[Cache]:
    """Every live `functools` cache of a function written in `modules`, wherever it is kept."""
    gc.collect()
    written_in = {id(vars(module)) for module in modules}
    return [
        each
        for each in gc.get_objects()
        if is_cache(each) and id(getattr(each.__wrapped__, "__globals__", None)) in written_in
    ]


@pytest.mark.parametrize("hook", [pg, deny_secrets], ids=["prod", "secrets"])
def test_every_cache_of_the_hook_is_found(store: Path, hook: ModuleType) -> None:
    """A cache kept where `caches` does not look would answer a test with an earlier test's files."""
    judge(hook, bash("cat ~/.cl*/a && rm -rf ~/work/x"), {ROLE: "pm"})  # loads the siblings
    found = {id(cache) for cache in caches(hook)}
    missed = [
        cache
        for cache in all_caches_of(hook_modules(hook))
        if id(cache) not in found and not is_loader(cache)
    ]
    assert found
    assert missed == []


def loaded_from_the_hooks_folder() -> dict[str, ModuleType]:
    return {
        name: module
        for name, module in sys.modules.items()
        if isinstance(module, ModuleType) and is_of_the_hooks(module)
    }


@pytest.mark.parametrize("name", ["prod_guard", "deny_secrets"])
@mock.patch.dict(sys.modules)
def test_every_module_a_hook_loads_is_found(store: Path, name: str) -> None:
    """Also once another copy of a hook has put its own siblings into `sys.modules`: this one goes on
    with those it loaded."""
    for key in loaded_from_the_hooks_folder():
        del sys.modules[key]
    hook = load_module(HOOKS / f"{name}.py", "coven_fresh_hook", restore_path=True)
    judge(hook, bash("cat ~/.cl*/a && rm -rf ~/work/x"), {ROLE: "pm"})
    loaded = loaded_from_the_hooks_folder()
    siblings = [key for key in loaded if key.startswith("coven_hook_")]
    assert "coven_hook_shell_words" in siblings
    for key in siblings:
        del sys.modules[key]
    found = {id(each) for each in hook_modules(hook)}
    assert [key for key, module in loaded.items() if id(module) not in found] == []


@pytest.mark.parametrize("sibling", [False, True], ids=["the-hook", "a-sibling"])
@pytest.mark.parametrize("in_class", [False, True], ids=["function", "method"])
def test_a_new_cache_is_emptied_without_being_named(
    monkeypatch: pytest.MonkeyPatch, sibling: bool, in_class: bool
) -> None:
    judge(deny_secrets, bash("ls"))
    module = deny_secrets._shell_words() if sibling else deny_secrets
    remembered = functools.lru_cache(maxsize=4)(lambda _self: "first answer")
    remembered("call")
    added = type("Added", (), {"remembered": remembered}) if in_class else remembered
    monkeypatch.setattr(module, "added", added, raising=False)
    judge(deny_secrets, bash("ls"))
    assert remembered.cache_info().currsize == 0


def test_a_link_that_changes_between_two_calls_is_followed_again() -> None:
    project = prod_tests.project_dir()
    secrets = prod_tests.home() / ".ssh"
    secrets.mkdir()
    (project / "real").mkdir()
    link = project / "notes"
    read = {**tool("Read", file_path=str(link / "a")), "cwd": str(project)}
    answers = []
    for target in (project / "real", secrets, project / "real"):
        link.unlink(missing_ok=True)
        link.symlink_to(target)
        answers.append(judge(deny_secrets, read).returncode)
    assert answers == [0, 2, 0]


# -- nothing is left behind ---------------------------------------------------------------------------


def variables(modules: list[ModuleType]) -> dict[str, object]:
    """The module variables, and the attributes of the classes and functions written in the modules,
    each with what it holds now when a call could change that in place."""
    found: dict[str, object] = {}
    waiting: list[tuple[str, object]] = [(module.__name__, module) for module in modules]
    written_in = {module.__name__ for module in modules}
    looked_at: set[int] = set()
    while waiting:
        place, holder = waiting.pop()
        if id(holder) in looked_at:
            continue
        looked_at.add(id(holder))
        for name, value in vars(holder).items():
            if isinstance(value, ModuleType) or name == "__builtins__":
                continue
            if not callable(value):
                found[f"{place}.{name}"] = (id(value), repr(value))
            elif getattr(value, "__module__", None) in written_in and hasattr(value, "__dict__"):
                waiting.append((f"{place}.{name}", value))
    return found


@pytest.mark.parametrize(("hook", "call"), CALLS)
def test_a_call_changes_no_variable_of_the_hooks_modules(
    store: Path, hook: ModuleType, call: Call
) -> None:
    """`judge` puts none back: this is what allows it. A call that needs one is a process's work."""
    judge(hook, bash("cat ~/.cl*/a"), {ROLE: "pm"})  # loads the siblings
    text, env = prepared(call, store)
    modules = hook_modules(hook)
    before = variables(modules)
    judge(hook, text, env)
    assert variables(modules) == before


@pytest.mark.parametrize(
    ("kept", "links"),
    [
        ("links = {}", "links"),
        ("class _Seen:\n    links = {}", "_Seen.links"),
        ("class _Seen:\n    class Inner:\n        links = {}", "_Seen.Inner.links"),
        ("def _seen(): ...\n_seen.links = {}", "_seen.links"),
        ("class _Seen:\n    def find(self): ...\n    find.links = {}", "_Seen.find.links"),
    ],
    ids=["variable", "class", "inner-class", "function", "method"],
)
def test_what_a_hook_keeps_in_a_class_or_on_a_function_is_noticed(
    tmp_path: Path, kept: str, links: str
) -> None:
    script = tmp_path / "remembers.py"
    script.write_text(f"{kept}\ndef main():\n    {links}['a'] = 'b'\n    return 0\n")
    hook = load_module(script, "remembers")
    before = variables([hook])
    judge(hook, bash("ls"))
    assert variables([hook]) != before


def state() -> dict[str, object]:
    mask = os.umask(0o077)
    os.umask(mask)
    root = logging.getLogger()
    return {
        "environment": dict(os.environ),
        "folder": os.getcwd(),
        "umask": mask,
        "handlers": [
            signal.getsignal(each) for each in (signal.SIGALRM, signal.SIGTERM, signal.SIGHUP)
        ],
        "timer": signal.getitimer(signal.ITIMER_REAL),
        "sys": (list(sys.path), sys.argv, sys.stdin, sys.stdout, sys.stderr),
        "logging": (list(root.handlers), root.level),
    }


def test_what_a_call_changes_in_the_process_is_put_back(tmp_path: Path) -> None:
    hook = ModuleType("untidy")
    hook.__file__ = str(HOOKS / "untidy.py")
    seen = []

    def main() -> int:
        seen.extend([os.environ["GIVEN"], os.getcwd(), sys.argv, sys.stdin.read()])
        os.environ["LEFT"] = "x"
        del os.environ["HOME"]
        os.chdir("/")
        os.umask(0)
        signal.signal(signal.SIGALRM, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        signal.setitimer(signal.ITIMER_REAL, 600)
        sys.path.insert(0, "/left")
        logging.basicConfig(level=logging.DEBUG, force=True)
        raise RuntimeError("a hook that fails is cleaned up after as well")

    vars(hook)["main"] = main
    before = state()
    with pytest.raises(RuntimeError, match="cleaned up after"):
        judge(hook, "text", {"GIVEN": "value"}, cwd=tmp_path)
    assert seen == ["value", str(tmp_path), [hook.__file__], "text"]
    assert state() == before
