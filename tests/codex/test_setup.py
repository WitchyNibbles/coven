"""Codex setup uses the native CLI and owns only resources it creates."""

import fcntl
import json
import os
import pwd
import shutil
import subprocess
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from support import REPO, commit_all, git

from coven import cli
from coven.codex import hook_state, managed, pinned, runner, setup, store_rules
from coven.codex.app_server import AppServerError
from coven.errors import CovenError

MARKET = "coven-native"
PLUGIN = "coven@coven-native"


COVEN = Path("/opt/coven/bin/coven")


class FakeCodex:
    """Codex 0.179.0 as seen in a scratch home: `plugin add` replaces the whole cache with the
    source's version, `plugin list` reports the cached one, and both lists fail on a marketplace
    whose root is gone while both removals still work."""

    def __init__(self, home: Path, source: Path) -> None:
        self.home = home
        self.source = source
        self.market: Path | None = None
        self.installed = False
        self.enabled = True
        self.other_plugin = False
        self.keeps_cache = False
        self.package = "plugins/coven"
        self.version = self.source_version
        self.calls: list[list[str]] = []
        self.failure: list[str] | None = None
        self.malformed: list[str] | None = None
        self.cli_version = "codex-cli 0.179.0"
        self.trust = "trusted"
        self.trusts: dict[str, str] = {}  # of one event or one handler, in place of `trust`
        self.other_hooks: list[dict[str, object]] = []
        self.requirements: dict[str, object] | None = None
        self.variables: dict[str, dict[str, str]] = {}  # per folder
        self.decisions: dict[str, str] = {}
        self.no_app_server = ""
        self.hook_folders: list[list[str]] = []

    @property
    def source_version(self) -> str:
        manifest = self.source / "plugins/coven/.codex-plugin/plugin.json"
        return str(json.loads(manifest.read_text())["version"])

    @property
    def cache(self) -> Path:
        return self.home / "plugins/cache/coven-native/coven" / self.version

    def write_cache(self) -> None:
        self.version = self.source_version
        shutil.rmtree(self.cache.parent, ignore_errors=True)
        shutil.copytree(self.source / "plugins/coven", self.cache)

    def install(self) -> None:
        self.write_cache()
        self.installed = True

    def forget_marketplace(self) -> None:
        """`marketplace remove` by hand: Codex lists nothing and keeps the plugin cache."""
        self.market = None
        self.installed = False

    def response(self, args: list[str]) -> object:
        if args == ["plugin", "marketplace", "list", "--json"]:
            if self.market is None:
                return {"marketplaces": []}
            return {
                "marketplaces": [
                    {
                        "name": MARKET,
                        "root": str(self.market),
                        "marketplaceSource": {"sourceType": "local", "source": str(self.market)},
                    }
                ]
            }
        if args == ["plugin", "list", "--marketplace", MARKET, "--json"]:
            installed = (
                [
                    {
                        "pluginId": PLUGIN,
                        "version": self.version,
                        "installed": True,
                        "enabled": self.enabled,
                        "source": {"source": "local", "path": str(self.market / self.package)},
                        "marketplaceSource": {"sourceType": "local", "source": str(self.market)},
                    }
                ]
                if self.installed and self.market is not None
                else []
            )
            if self.other_plugin:
                installed.append({"pluginId": "other@coven-native"})
            return {"installed": installed, "available": []}
        if args == ["plugin", "marketplace", "add", str(self.source)]:
            self.market = self.source
            return {}
        if args == ["plugin", "add", PLUGIN, "--json"]:
            self.install()
            return {"pluginId": PLUGIN, "version": self.version, "installedPath": str(self.cache)}
        if args == ["plugin", "remove", PLUGIN, "--json"]:
            self.installed = False
            if not self.keeps_cache:
                shutil.rmtree(self.cache.parent, ignore_errors=True)
            return {"pluginId": PLUGIN}
        if args == ["plugin", "marketplace", "remove", MARKET, "--json"]:
            self.market = None
            return {"marketplaceName": MARKET, "installedRoot": None}
        pytest.fail(f"unexpected Codex invocation: {args}")

    def run(self, argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        assert argv[0] == "codex"
        args = argv[1:]
        self.calls.append(args)
        if args[:2] == ["execpolicy", "check"] and args != self.failure:
            return self.execpolicy(argv)
        if args == self.failure:
            return subprocess.CompletedProcess(argv, 1, "", "fake failure")
        if args == self.malformed:
            return subprocess.CompletedProcess(argv, 0, "malformed", "")
        if "list" in args and self.market is not None and not self.market.is_dir():
            gone = "marketplace root does not contain a supported manifest"
            stderr = (
                f"Error: failed to load marketplace(s):\n- `{MARKET}` at {self.market}: {gone}\n"
            )
            return subprocess.CompletedProcess(argv, 1, "", stderr)
        result = self.cli_version if args == ["--version"] else json.dumps(self.response(args))
        return subprocess.CompletedProcess(argv, 0, result, "")

    def execpolicy(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        decision = self.decisions.get(" ".join(argv[argv.index("--") + 1 :]))
        found = {"matchedRules": []} | ({"decision": decision} if decision else {})
        return subprocess.CompletedProcess(argv, 0, json.dumps(found), "")

    @contextmanager
    def app_server(self, *_argv: object, **_kwargs: object) -> Iterator["FakeCodex"]:
        if self.no_app_server:
            raise AppServerError(self.no_app_server)
        yield self

    def call(self, method: str, params: Mapping[str, object] | None = None) -> dict[str, object]:
        if method == "configRequirements/read":
            return {"requirements": self.requirements}
        assert params is not None
        if method == "config/read":
            policy = {"inherit": None, "set": self.variables.get(str(params["cwd"]))}
            return {"config": {"shell_environment_policy": policy}}
        assert method == "hooks/list"
        folders = params["cwds"]
        assert isinstance(folders, list)
        self.hook_folders.append(folders)
        hooks = [
            {"key": f"{PLUGIN}:hooks/hooks.json:{event}:0:{n}", "enabled": True, "eventName": name}
            | {
                "trustStatus": self.trusts.get(
                    f"{event}:0:{n}", self.trusts.get(event, self.trust)
                ),
                "command": "python3 x",
            }
            for event, name, handlers in (
                ("session_start", "sessionStart", 2),
                ("pre_tool_use", "preToolUse", 1),
            )
            for n in range(handlers)
        ]
        data = [
            {"cwd": folder, "hooks": hooks + self.other_hooks, "warnings": [], "errors": []}
            for folder in folders
        ]
        return {"data": data}


@pytest.fixture
def native(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeCodex:
    source = tmp_path / "source/codex/content"
    shutil.copytree(REPO / "codex/content", source)
    home = tmp_path / "config"
    home.mkdir()
    fake = FakeCodex(home, source)
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setattr(setup.paths, "root", lambda: source.parent.parent)
    monkeypatch.setattr(runner, "run_reaped", fake.run)
    monkeypatch.setattr(pinned, "pinned_coven", lambda: COVEN)
    monkeypatch.setattr(pinned, "starts_this_version", lambda _coven: True)
    # A bash account and a PATH of system folders: what this machine has must not decide a test.
    monkeypatch.setattr(pwd, "getpwuid", lambda _uid: SimpleNamespace(pw_shell="/bin/bash"))
    monkeypatch.setenv("PATH", os.defpath)
    system = tmp_path / "system"  # stands for the folders of the rule's PATH
    system.mkdir()
    for name in ("python3", "git"):
        (system / name).write_text("#!/bin/sh\n")
        (system / name).chmod(0o755)
    monkeypatch.setattr(store_rules, "SEARCHED", str(system))
    # tmp_path is inside the real one, and `system` must be out of a session's reach.
    monkeypatch.setattr(store_rules, "TEMPORARY", (str(tmp_path / "tmp"),))
    monkeypatch.setattr(hook_state, "app_server", fake.app_server)
    # What this machine has in /etc/codex, and its python, must not decide a test either.
    monkeypatch.setattr(managed, "ROOT", tmp_path / "etc/codex")
    interpreter = tmp_path / "usr-python3"
    interpreter.write_text("#!/bin/sh\n")
    interpreter.chmod(0o755)
    monkeypatch.setattr(managed, "PYTHON", interpreter)
    monkeypatch.setattr(managed, "_others_can_write", lambda _path: False)
    (tmp_path / "work").mkdir()
    monkeypatch.chdir(tmp_path / "work")
    return fake


def _setup(*extra: str) -> int:
    return cli.main(["codex", "setup", "--yes", *extra])


def _role(fake: FakeCodex, name: str = "coven-reviewer.toml") -> Path:
    return fake.home / "agents" / name


def _change_source(fake: FakeCodex) -> None:
    """A change to the package that stays valid, so only the ownership record can refuse it."""
    skill = fake.source / "plugins/coven/skills/native-development/SKILL.md"
    skill.write_text(skill.read_text() + "\nOne more rule.\n")


def _record_path(fake: FakeCodex) -> Path:
    return fake.home / "coven-native-ownership.json"


def _owned(fake: FakeCodex) -> tuple[bool, bool, list[str]]:
    record = json.loads(_record_path(fake).read_text())
    return record["market"], record["plugin"], record["roles"]


def _existing_role(fake: FakeCodex) -> Path:
    path = _role(fake)
    path.parent.mkdir(exist_ok=True)
    shutil.copy2(fake.source / "agents" / path.name, path)
    return path


def _existing_marketplace(fake: FakeCodex) -> None:
    fake.market = fake.source


def _existing_plugin(fake: FakeCodex) -> None:
    fake.install()


def test_dry_runs_do_not_call_native_or_write(native: FakeCodex) -> None:
    assert cli.main(["codex", "setup"]) == 0
    assert cli.main(["codex", "setup", "--undo"]) == 0
    assert not native.calls
    assert not list(native.home.iterdir())


def test_install_repeat_doctor_undo(native: FakeCodex, capsys: pytest.CaptureFixture[str]) -> None:
    assert _setup() == 0
    assert _role(native).is_file()
    assert native.installed
    assert _setup() == 0
    assert native.calls.count(["plugin", "add", PLUGIN, "--json"]) == 1
    assert cli.main(["codex", "doctor"]) == 0
    output = capsys.readouterr().out
    assert "local development" in output
    assert "unsupported" in output
    assert _setup("--undo") == 0
    assert not native.installed
    assert native.market is None
    assert not _role(native).exists()
    assert _setup("--undo") == 0


def test_preexisting_identical_resources_preserved(native: FakeCodex) -> None:
    role = _existing_role(native)
    native.market = native.source
    native.install()
    assert _setup() == 0
    assert _setup("--undo") == 0
    assert role.exists()
    assert native.installed
    assert native.market == native.source
    assert not _role(native, "coven-explorer.toml").exists()


@pytest.mark.parametrize(
    ("kind", "refusal"),
    [
        ("different", "role collision; preserve the existing file"),
        ("symlink", "expected a regular file, no symlinks"),
        ("marketplace", "marketplace name is registered to another root"),
    ],
)
def test_conflicts_before_native_mutation(
    native: FakeCodex, kind: str, refusal: str, capsys: pytest.CaptureFixture[str]
) -> None:
    if kind == "marketplace":
        native.market = native.source.parent
    else:
        path = _role(native)
        path.parent.mkdir()
        if kind == "symlink":
            path.symlink_to(native.source / "agents" / path.name)
        else:
            path.write_text("custom")
    assert _setup() == 1
    assert refusal in capsys.readouterr().err
    assert not native.installed
    assert ["plugin", "marketplace", "add", str(native.source)] not in native.calls
    assert not _role(native, "coven-explorer.toml").exists()


def test_interrupted_native_install_is_recoverable(native: FakeCodex) -> None:
    native.failure = ["plugin", "add", PLUGIN, "--json"]
    assert _setup() == 1
    assert native.market == native.source
    native.failure = None
    assert _setup() == 0
    assert _setup("--undo") == 0
    assert native.market is None


def test_undo_preserves_changed_role_and_cache(native: FakeCodex) -> None:
    assert _setup() == 0
    _role(native).write_text("user change")
    (native.cache / "extra").write_text("user change")
    assert _setup("--undo") == 1
    assert _role(native).read_text() == "user change"
    assert native.installed
    assert native.market == native.source


@pytest.mark.parametrize("case", ["disabled", "stale", "version", "malformed"])
def test_doctor_refuses_bad_native_state(native: FakeCodex, case: str) -> None:
    assert _setup() == 0
    if case == "disabled":
        native.enabled = False
    elif case == "version":
        native.version = "0.1.0"
    elif case == "stale":
        (native.cache / "extra").write_text("changed")
    else:
        native.malformed = ["plugin", "marketplace", "list", "--json"]
    assert cli.main(["codex", "doctor"]) == 1


def _bytecode(fake: FakeCodex) -> Path:
    """What Python leaves in the installed copy once a hook has run."""
    path = fake.cache / "hooks/__pycache__/launch.cpython-312.pyc"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"compiled")
    return path


def test_bytecode_in_the_cache_is_not_a_change(native: FakeCodex) -> None:
    assert _setup() == 0
    _bytecode(native)
    assert cli.main(["codex", "doctor"]) == 0
    assert _setup("--undo") == 0
    assert not native.cache.exists()


def _source_file_beside_bytecode(fake: FakeCodex) -> None:
    _bytecode(fake).with_name("launch.py").write_text("raise SystemExit\n")


def _link_beside_bytecode(fake: FakeCodex) -> None:
    _bytecode(fake).with_name("hooklog.cpython-312.pyc").symlink_to(fake.source / "agents")


def _linked_bytecode_folder(fake: FakeCodex) -> None:
    elsewhere = _bytecode(fake).parent.rename(fake.home / "elsewhere")
    (fake.cache / "hooks/__pycache__").symlink_to(elsewhere)


def _bytecode_outside_its_folder(fake: FakeCodex) -> None:
    _bytecode(fake).rename(fake.cache / "hooks/launch.pyc")


def _bytecode_in_a_deeper_folder(fake: FakeCodex) -> None:
    deeper = _bytecode(fake).parent / "more"
    deeper.mkdir()
    (deeper / "launch.pyc").write_bytes(b"compiled")


@pytest.mark.parametrize(
    "change",
    [
        _source_file_beside_bytecode,
        _link_beside_bytecode,
        _linked_bytecode_folder,
        _bytecode_outside_its_folder,
        _bytecode_in_a_deeper_folder,
    ],
)
def test_any_other_new_file_in_the_cache_is_a_change(
    native: FakeCodex, change: Callable[[FakeCodex], None]
) -> None:
    assert _setup() == 0
    change(native)
    assert cli.main(["codex", "doctor"]) == 1
    assert _setup("--undo") == 1
    assert native.cache.is_dir()


def test_older_cli_refused(native: FakeCodex) -> None:
    native.cli_version = "codex-cli 0.178.0"
    assert _setup() == 1
    assert not native.installed


def test_source_changed_requires_undo_then_setup(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    _change_source(native)
    assert _setup() == 1
    assert "native package changed; run coven codex setup --undo" in capsys.readouterr().err
    assert _setup("--undo") == 0
    assert not native.installed


def _bump_source(fake: FakeCodex) -> None:
    manifest = fake.source / "plugins/coven/.codex-plugin/plugin.json"
    manifest.write_text(json.dumps({**json.loads(manifest.read_text()), "version": "99.0.0"}))


@pytest.mark.parametrize("change", [_change_source, _bump_source])
def test_undo_removes_a_cache_codex_refreshed_from_the_recorded_root(
    native: FakeCodex, change: Callable[[FakeCodex], None]
) -> None:
    assert _setup() == 0
    change(native)
    native.install()
    assert _setup("--undo") == 0
    assert not native.cache.exists()
    assert native.market is None
    assert not _record_path(native).exists()


def _edit_cache(fake: FakeCodex) -> None:
    (fake.cache / "extra").write_text("user change")


def _relabel_cache(fake: FakeCodex) -> None:
    fake.cache.rename(fake.cache.with_name("98.0.0"))
    fake.version = "98.0.0"


def _break_source(fake: FakeCodex) -> None:
    shutil.rmtree(fake.source / "plugins/coven")


@pytest.mark.parametrize("spoil", [_edit_cache, _relabel_cache, _break_source, _change_source])
def test_undo_preserves_a_refreshed_cache_that_matches_neither_record_nor_package(
    native: FakeCodex, spoil: Callable[[FakeCodex], None], capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    _bump_source(native)
    native.install()
    spoil(native)
    native.calls.clear()
    assert _setup("--undo") == 1
    error = capsys.readouterr().err
    assert str(native.cache.parent) in error
    assert "run codex plugin remove coven@coven-native, then undo again" in error
    assert native.cache.is_dir()
    assert not [call for call in native.calls if "remove" in call]
    assert _owned(native) == (True, True, [])


def test_undo_preserves_a_plugin_from_another_source_in_the_marketplace(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    native.package = "plugins/fork"
    assert _setup("--undo") == 1
    error = capsys.readouterr().err
    assert f"comes from {native.source / 'plugins/fork'}" in error
    assert "run codex plugin remove coven@coven-native, then undo again" in error
    assert native.installed
    assert native.cache.is_dir()


def test_undo_finishes_after_the_plugin_is_removed_by_hand(native: FakeCodex) -> None:
    assert _setup() == 0
    _edit_cache(native)
    assert _setup("--undo") == 1
    native.response(["plugin", "remove", PLUGIN, "--json"])
    assert _setup("--undo") == 0
    assert native.market is None
    assert not _record_path(native).exists()


def test_corrupt_record_fails_without_mutation(native: FakeCodex) -> None:
    record = native.home / "coven-native-ownership.json"
    record.write_text('{"bad": true}')
    assert _setup() == 1
    assert _setup("--undo") == 1
    assert record.read_text() == '{"bad": true}'
    assert not native.installed


def test_undo_preserves_marketplace_with_unrelated_plugin(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    native.other_plugin = True
    assert _setup("--undo") == 1
    assert "does not own: other@coven-native;" in capsys.readouterr().err
    assert native.market == native.source


def test_undo_preserves_orphan_cache(native: FakeCodex) -> None:
    assert _setup() == 0
    native.installed = False
    (native.cache / "extra").write_text("changed")
    assert _setup("--undo") == 1
    assert native.market == native.source
    assert (native.cache / "extra").exists()


def test_doctor_refuses_corrupt_record(native: FakeCodex) -> None:
    assert _setup() == 0
    (native.home / "coven-native-ownership.json").write_text("{}")
    assert cli.main(["codex", "doctor"]) == 1


def test_invalid_source_role_fails_before_native_mutation(native: FakeCodex) -> None:
    (native.source / "agents/coven-reviewer.toml").write_text('name = "wrong"\n')
    assert _setup() == 1
    assert not native.calls


def test_missing_source_skill_fails_before_native_mutation(native: FakeCodex) -> None:
    (native.source / "plugins/coven/skills/native-development/SKILL.md").unlink()
    assert _setup() == 1
    assert not native.calls


def test_timeout_leaves_recoverable_record(
    native: FakeCodex,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = native.run

    def timeout(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if argv[1:3] == ["plugin", "add"]:
            raise subprocess.TimeoutExpired(argv, 30)
        return original(argv, **kwargs)

    monkeypatch.setattr(runner, "run_reaped", timeout)
    assert _setup() == 1
    assert native.market == native.source
    monkeypatch.setattr(runner, "run_reaped", original)
    assert _setup("--undo") == 0
    assert native.market is None


def _interrupted_add(fake: FakeCodex) -> None:
    """`plugin add` wrote the cache and died before Codex recorded the plugin."""
    fake.failure = ["plugin", "add", PLUGIN, "--json"]
    assert _setup() == 1
    fake.failure = None
    fake.write_cache()


def _removed_marketplace(fake: FakeCodex) -> None:
    assert _setup() == 0
    fake.forget_marketplace()


ORPHANS = [_interrupted_add, _removed_marketplace]


@pytest.mark.parametrize("orphan", ORPHANS)
def test_setup_reinstalls_over_owned_orphan_cache(
    native: FakeCodex, orphan: Callable[[FakeCodex], None]
) -> None:
    orphan(native)
    native.calls.clear()
    assert _setup() == 0
    assert ["plugin", "add", PLUGIN, "--json"] in native.calls
    assert native.installed
    assert _setup("--undo") == 0
    assert not native.cache.exists()


@pytest.mark.parametrize("orphan", ORPHANS)
def test_undo_removes_owned_orphan_cache(
    native: FakeCodex, orphan: Callable[[FakeCodex], None]
) -> None:
    orphan(native)
    assert _setup("--undo") == 0
    assert not native.cache.exists()
    assert native.market is None
    assert not _record_path(native).exists()


@pytest.mark.parametrize("orphan", ORPHANS)
def test_doctor_asks_for_setup_over_owned_orphan_cache(
    native: FakeCodex,
    orphan: Callable[[FakeCodex], None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    orphan(native)
    capsys.readouterr()
    assert cli.main(["codex", "doctor"]) == 1
    assert "run setup" in capsys.readouterr().err


@pytest.mark.parametrize("command", [["setup", "--yes"], ["setup", "--yes", "--undo"], ["doctor"]])
def test_changed_orphan_cache_is_preserved_and_named(
    native: FakeCodex, command: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    _removed_marketplace(native)
    (native.cache / "extra").write_text("user change")
    native.calls.clear()
    capsys.readouterr()
    assert cli.main(["codex", *command]) == 1
    assert str(native.cache) in capsys.readouterr().err
    assert (native.cache / "extra").read_text() == "user change"
    assert ["plugin", "add", PLUGIN, "--json"] not in native.calls
    assert ["plugin", "remove", PLUGIN, "--json"] not in native.calls


@pytest.mark.parametrize("command", [["setup", "--yes"], ["doctor"]])
def test_unowned_orphan_cache_is_refused_and_named(
    native: FakeCodex, command: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    native.write_cache()
    assert cli.main(["codex", *command]) == 1
    assert f"{native.cache.parent}: Coven plugin has an unowned cache" in capsys.readouterr().err
    assert native.cache.is_dir()


def test_undo_reports_orphan_cache_that_codex_left(native: FakeCodex) -> None:
    _removed_marketplace(native)
    native.keeps_cache = True
    assert _setup("--undo") == 1
    assert _record_path(native).exists()


def test_later_undo_keeps_what_the_user_installed_after_a_partial_undo(
    native: FakeCodex,
) -> None:
    assert _setup() == 0
    _role(native).write_text("user change")
    assert _setup("--undo") == 1
    assert _owned(native) == (False, False, ["coven-reviewer.toml"])
    native.market = native.source
    native.install()
    shutil.copy2(native.source / "agents/coven-explorer.toml", _role(native).parent)
    native.calls.clear()
    assert _setup("--undo") == 1
    assert native.installed
    assert native.market == native.source
    assert _role(native, "coven-explorer.toml").is_file()
    assert not [call for call in native.calls if "remove" in call]


def test_undo_releases_resources_that_are_already_gone(native: FakeCodex) -> None:
    assert _setup() == 0
    _role(native).write_text("user change")
    _role(native, "coven-explorer.toml").unlink()
    native.forget_marketplace()
    shutil.rmtree(native.cache)
    assert _setup("--undo") == 1
    assert _owned(native) == (False, False, ["coven-reviewer.toml"])


def test_undo_stopped_between_roles_records_each_removal(
    native: FakeCodex, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _setup() == 0
    unlink = Path.unlink

    def stop_at_implementer(path: Path, missing_ok: bool = False) -> None:
        if path.name == "coven-implementer.toml":
            raise OSError("stopped")
        unlink(path, missing_ok)

    monkeypatch.setattr(Path, "unlink", stop_at_implementer)
    assert _setup("--undo") == 1
    assert _owned(native) == (True, True, ["coven-implementer.toml", "coven-reviewer.toml"])
    monkeypatch.setattr(Path, "unlink", unlink)
    assert _setup("--undo") == 0
    assert not _record_path(native).exists()


def test_undo_stopped_at_marketplace_removal_records_the_plugin_removal(
    native: FakeCodex,
) -> None:
    assert _setup() == 0
    native.failure = ["plugin", "marketplace", "remove", MARKET, "--json"]
    assert _setup("--undo") == 1
    assert _owned(native) == (True, False, [])
    native.failure = None
    assert _setup("--undo") == 0
    assert native.market is None
    assert not _record_path(native).exists()


def test_doctor_refuses_a_source_that_differs_from_the_record(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    _change_source(native)
    assert cli.main(["codex", "doctor"]) == 1
    assert "native package changed; undo before setup" in capsys.readouterr().err


def _run_from(checkout: Path, fake: FakeCodex, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Run coven from a new copy, as after a plugin update; its content root."""
    content = checkout / "codex/content"
    shutil.copytree(fake.source, content)
    monkeypatch.setattr(setup.paths, "root", lambda: checkout)
    return content


def _keep_root(_fake: FakeCodex) -> None:
    pass


def _delete_root(fake: FakeCodex) -> None:
    shutil.rmtree(fake.source.parent.parent)


def _link_root_to_the_new_checkout(fake: FakeCodex) -> None:
    old = fake.source.parent.parent
    shutil.rmtree(old)
    old.symlink_to(setup.paths.root())


def _link_root_to_a_deleted_checkout(fake: FakeCodex) -> None:
    old = fake.source.parent.parent
    shutil.rmtree(old)
    old.symlink_to(old.with_name("moved-then-deleted"))


@pytest.mark.parametrize(
    "leave",
    [
        _keep_root,
        _delete_root,
        _link_root_to_the_new_checkout,
        _link_root_to_a_deleted_checkout,
    ],
)
def test_undo_from_another_checkout_then_setup_there(
    native: FakeCodex,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    leave: Callable[[FakeCodex], None],
) -> None:
    assert _setup() == 0
    content = _run_from(tmp_path / "other-checkout", native, monkeypatch)
    leave(native)
    assert _setup("--undo") == 0
    assert native.market is None
    assert not native.cache.exists()
    assert not list((native.home / "agents").iterdir())
    assert not _record_path(native).exists()
    native.source = content
    assert _setup() == 0
    assert native.market == content


def test_undo_recognises_the_root_that_a_dangling_symlink_leads_to(native: FakeCodex) -> None:
    assert _setup() == 0
    _link_root_to_a_deleted_checkout(native)
    native.market = native.source.resolve()
    assert _setup("--undo") == 0
    assert native.market is None
    assert not _record_path(native).exists()


def test_an_undo_that_stopped_still_knows_the_root_as_recorded(native: FakeCodex) -> None:
    assert _setup() == 0
    _link_root_to_a_deleted_checkout(native)
    native.failure = ["plugin", "remove", PLUGIN, "--json"]
    assert _setup("--undo") == 1
    assert _owned(native) == (True, True, [])
    native.failure = None
    assert _setup("--undo") == 0
    assert native.market is None
    assert not _record_path(native).exists()


@pytest.mark.parametrize("command", [["setup", "--yes"], ["doctor"]])
def test_another_checkout_is_told_the_recorded_root(
    native: FakeCodex,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    command: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _setup() == 0
    _run_from(tmp_path / "other-checkout", native, monkeypatch)
    native.calls.clear()
    assert cli.main(["codex", *command]) == 1
    error = capsys.readouterr().err
    assert str(native.source) in error
    assert "coven codex setup --undo --yes" in error
    assert not native.calls


def test_undo_with_a_deleted_root_preserves_a_changed_cache(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    (native.cache / "extra").write_text("user change")
    _delete_root(native)
    assert _setup("--undo") == 1
    error = capsys.readouterr().err
    assert str(native.cache) in error
    assert "codex plugin remove coven@coven-native" in error
    assert (native.cache / "extra").read_text() == "user change"
    assert native.market == native.source


@pytest.mark.parametrize("name", ["other", "coven"])
def test_undo_with_a_deleted_root_keeps_a_marketplace_with_a_plugin_coven_does_not_own(
    native: FakeCodex, name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    if name == "coven":
        assert _setup() == 0
        native.failure = ["plugin", "marketplace", "remove", MARKET, "--json"]
        assert _setup("--undo") == 1
        native.failure = None
        native.install()
    else:
        assert _setup() == 0
        (native.cache.parent.parent / name / "1.0.0").mkdir(parents=True)
    _delete_root(native)
    capsys.readouterr()
    assert _setup("--undo") == 1
    error = capsys.readouterr().err
    assert "marketplace preserved, it holds content that the ownership record does not own" in error
    assert f": {native.cache.parent.parent / name};" in error
    assert "unrelated" not in error
    assert native.market == native.source
    assert (native.cache.parent.parent / name).is_dir()


def test_undo_says_how_to_see_why_codex_cannot_list_marketplaces(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    native.failure = ["plugin", "marketplace", "list", "--json"]
    assert _setup("--undo") == 1
    error = capsys.readouterr().err
    assert "run codex plugin marketplace list to see why" in error
    assert "fake failure" not in error
    assert native.installed
    assert native.market == native.source


def test_undo_preserves_a_marketplace_moved_to_another_root(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    native.forget_marketplace()
    native.market = native.source.parent
    assert _setup("--undo") == 1
    error = capsys.readouterr().err
    assert "changed marketplace preserved" in error
    assert f"registered at {native.source.parent}, not at the recorded {native.source}" in error
    assert native.market == native.source.parent
    assert native.cache.is_dir()


def test_undo_preserves_a_broken_marketplace_at_another_root(native: FakeCodex) -> None:
    assert _setup() == 0
    native.market = native.source.with_name("gone")
    assert _setup("--undo") == 1
    assert native.market == native.source.with_name("gone")
    assert native.cache.is_dir()
    assert _owned(native) == (True, True, [])


def test_undo_ignores_a_marketplace_the_record_no_longer_owns(native: FakeCodex) -> None:
    assert _setup() == 0
    _role(native).write_text("user change")
    assert _setup("--undo") == 1
    native.market = native.source.parent
    _role(native).unlink()
    assert _setup("--undo") == 0
    assert native.market == native.source.parent
    assert not _record_path(native).exists()


def _lose_role(fake: FakeCodex) -> None:
    _role(fake).unlink()


def _lose_marketplace(fake: FakeCodex) -> None:
    fake.forget_marketplace()


def _lose_plugin(fake: FakeCodex) -> None:
    fake.installed = False
    shutil.rmtree(fake.cache)


@pytest.mark.parametrize(
    ("existing", "lose", "name"),
    [
        ([_existing_role], _lose_role, "role file coven-reviewer.toml"),
        ([_existing_marketplace], _lose_marketplace, "marketplace coven-native"),
        ([_existing_marketplace, _existing_plugin], _lose_plugin, "plugin coven@coven-native"),
    ],
    ids=["role", "marketplace", "plugin"],
)
def test_setup_does_not_recreate_a_preexisting_resource_that_disappeared(
    native: FakeCodex,
    existing: list[Callable[[FakeCodex], object]],
    lose: Callable[[FakeCodex], None],
    name: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for create in existing:
        create(native)
    assert _setup() == 0
    lose(native)
    native.calls.clear()
    assert _setup() == 1
    error = capsys.readouterr().err
    assert "a pre-existing resource disappeared" in error
    assert name in error
    assert "coven codex setup --undo --yes" in error
    assert not [call for call in native.calls if "add" in call]


def test_setup_after_a_partial_undo_says_to_finish_the_undo(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    native.failure = ["plugin", "marketplace", "remove", MARKET, "--json"]
    assert _setup("--undo") == 1
    native.failure = None
    capsys.readouterr()
    assert _setup() == 1
    error = capsys.readouterr().err
    assert "or an unfinished undo removed it" in error
    for name in sorted(setup.ROLE_FILES):
        assert f"role file {name}" in error
    assert f"plugin {PLUGIN}" in error
    assert f"marketplace {MARKET}" not in error
    assert _setup("--undo") == 0
    assert _setup() == 0


@pytest.mark.parametrize("listed", [True, False], ids=["installed", "orphan"])
def test_undo_preserves_a_cache_with_additional_versions(
    native: FakeCodex, listed: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    other = native.cache.parent / "0.0.1"
    other.mkdir()
    if not listed:
        native.forget_marketplace()
    native.calls.clear()
    assert _setup("--undo") == 1
    refusal = f"{native.cache.parent}: plugin cache has additional versions: 0.0.1; preserved"
    assert refusal in capsys.readouterr().err
    assert ["plugin", "remove", PLUGIN, "--json"] not in native.calls
    assert native.cache.is_dir()
    assert other.is_dir()


@pytest.mark.parametrize(
    ("found", "holds"),
    [(["98.0.0"], "98.0.0"), (["98.0.0", "0.0.1"], "0.0.1, 98.0.0"), ([], "nothing")],
    ids=["one", "two", "none"],
)
def test_undo_names_what_a_cache_without_the_expected_version_holds(
    native: FakeCodex, found: list[str], holds: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    shutil.rmtree(native.cache)
    for name in found:
        (native.cache.parent / name).mkdir()
    assert _setup("--undo") == 1
    error = capsys.readouterr().err
    refusal = f"plugin cache holds {holds}, not the expected {native.version}; preserved"
    assert f"{native.cache.parent}: {refusal}" in error
    assert "additional versions" not in error
    assert sorted(path.name for path in native.cache.parent.iterdir()) == sorted(found)


CACHE_FOLDERS = [
    "plugins",
    "plugins/cache",
    "plugins/cache/coven-native",
    "plugins/cache/coven-native/coven",
]


@pytest.mark.parametrize("listed", [True, False], ids=["installed", "orphan"])
@pytest.mark.parametrize("folder", CACHE_FOLDERS)
def test_undo_says_to_replace_a_symlink_above_the_cache(
    native: FakeCodex, tmp_path: Path, folder: str, listed: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    link = native.home / folder
    moved = tmp_path / "moved"
    link.rename(moved)
    link.symlink_to(moved)
    if not listed:
        native.forget_marketplace()
    native.calls.clear()
    assert _setup("--undo") == 1
    error = capsys.readouterr().err
    assert f"{link}: Codex plugin cache contains a symlink" in error
    assert "replace it with a real folder, then undo again" in error
    assert "codex plugin remove" not in error
    assert native.cache.is_dir()
    assert not [call for call in native.calls if "remove" in call]
    link.unlink()
    moved.rename(link)
    assert _setup("--undo") == 0


def test_a_role_that_appears_during_setup_is_not_overwritten(
    native: FakeCodex, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run = native.run

    def add_role_meanwhile(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if argv[1:3] == ["plugin", "add"]:
            _role(native).parent.mkdir()
            _role(native).write_text("written meanwhile")
        return run(argv, **kwargs)

    monkeypatch.setattr(runner, "run_reaped", add_role_meanwhile)
    assert _setup() == 1
    assert "role appeared during setup" in capsys.readouterr().err
    assert _role(native).read_text() == "written meanwhile"


@pytest.mark.parametrize("extra", [[], ["--undo"]], ids=["setup", "undo"])
def test_a_second_run_is_refused_while_one_holds_the_lock(
    native: FakeCodex, extra: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    holder = os.open(native.home, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(holder, fcntl.LOCK_EX)
        assert _setup(*extra) == 1
    finally:
        os.close(holder)
    assert "another Coven Codex setup is running" in capsys.readouterr().err
    assert not native.calls
    assert not list(native.home.iterdir())


def test_setup_refuses_a_symlinked_agents_directory(
    native: FakeCodex, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (native.home / "agents").symlink_to(elsewhere)
    assert _setup() == 1
    assert "expected an agent directory, no symlinks" in capsys.readouterr().err
    assert not list(elsewhere.iterdir())
    assert not native.calls


def test_undo_refuses_a_symlinked_agents_directory(
    native: FakeCodex, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    moved = tmp_path / "moved"
    (native.home / "agents").rename(moved)
    (native.home / "agents").symlink_to(moved)
    assert _setup("--undo") == 1
    assert "expected an agent directory, no symlinks" in capsys.readouterr().err
    assert {path.name for path in moved.iterdir()} == setup.ROLE_FILES
    assert native.installed


@pytest.mark.parametrize("extra", [[], ["--undo"]], ids=["setup", "undo"])
def test_setup_interrupted_between_role_files_is_recoverable(
    native: FakeCodex, monkeypatch: pytest.MonkeyPatch, extra: list[str]
) -> None:
    link = os.link
    published: list[str] = []

    def stop_after_first(source: Path, target: Path) -> None:
        if published:
            raise OSError("stopped")
        published.append(target.name)
        link(source, target)

    monkeypatch.setattr(os, "link", stop_after_first)
    assert _setup() == 1
    assert [path.name for path in (native.home / "agents").iterdir()] == published
    assert _owned(native) == (True, True, sorted(setup.ROLE_FILES))
    monkeypatch.setattr(os, "link", link)
    assert _setup(*extra) == 0
    roles = {path.name for path in (native.home / "agents").iterdir()}
    assert roles == (set() if extra else setup.ROLE_FILES)


def test_setup_dry_run_lists_the_directory_and_intended_resources(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["codex", "setup"]) == 0
    lines = [line.strip() for line in capsys.readouterr().out.splitlines()]
    assert f"Codex config directory: {native.home}" in lines
    assert f"marketplace {MARKET} from {native.source}" in lines
    assert f"plugin {PLUGIN}" in lines
    for name in setup.ROLE_FILES:
        assert f"role file {_role(native, name)}" in lines
    assert f"ownership record {_record_path(native)}" in lines
    assert not native.calls
    assert not list(native.home.iterdir())


def test_undo_dry_run_lists_only_what_the_record_owns(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    existing = _existing_role(native)
    _existing_marketplace(native)
    assert _setup() == 0
    record = _record_path(native).read_bytes()
    native.calls.clear()
    capsys.readouterr()
    assert cli.main(["codex", "setup", "--undo"]) == 0
    output = capsys.readouterr().out
    lines = [line.strip() for line in output.splitlines()]
    assert f"Codex config directory: {native.home}" in lines
    assert f"plugin {PLUGIN}" in lines
    assert f"role file {_role(native, 'coven-explorer.toml')}" in lines
    assert f"role file {existing}" not in lines
    assert f"marketplace {MARKET}" not in output
    assert not native.calls
    assert _record_path(native).read_bytes() == record
    assert native.installed
    assert _role(native, "coven-explorer.toml").is_file()


def test_undo_dry_run_names_the_root_as_recorded(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    _link_root_to_a_deleted_checkout(native)
    capsys.readouterr()
    assert cli.main(["codex", "setup", "--undo"]) == 0
    assert f"  marketplace {MARKET} from {native.source}\n" in capsys.readouterr().out


def test_undo_without_a_codex_home_does_not_create_it(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    native.home.rmdir()
    assert _setup("--undo") == 0
    assert "nothing to undo" in capsys.readouterr().out
    assert not native.home.exists()
    assert not native.calls


def test_a_kill_while_a_role_is_staged_leaves_nothing_in_the_agents_folder(
    native: FakeCodex, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = os.link
    seen: list[set[str]] = []

    def look_then_link(source: Path, target: Path) -> None:
        assert source.is_file()
        seen.append({path.name for path in target.parent.iterdir()})
        link(source, target)

    monkeypatch.setattr(os, "link", look_then_link)
    assert _setup() == 0
    names = sorted(setup.ROLE_FILES)
    assert seen == [set(names[:count]) for count in range(len(names))]
    assert {path.name for path in native.home.iterdir()} == {
        "agents",
        "plugins",
        _record_path(native).name,
    }


def _kill_setup_at(step: str, fake: FakeCodex, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The staging folder as a setup killed when it calls `os.<step>` on a role leaves it."""
    call = getattr(os, step)
    kept = fake.home.with_name("kept")
    killed: list[Path] = []

    def stop(source: Path, target: Path) -> None:
        if Path(target).name not in setup.ROLE_FILES:
            call(source, target)
            return
        killed.append(Path(source).parent)
        shutil.copytree(killed[0], kept)
        raise OSError("killed")

    with monkeypatch.context() as patch:
        patch.setattr(os, step, stop)
        assert _setup() == 1
    [stage] = killed
    assert not stage.exists()
    return kept.rename(stage)


def _leave(_stage: Path) -> None:
    pass


def _empty_the_file(stage: Path) -> None:
    [staged] = stage.iterdir()
    staged.write_bytes(b"")


def _remove_the_file(stage: Path) -> None:
    [staged] = stage.iterdir()
    staged.unlink()


@pytest.mark.parametrize("extra", [[], ["--undo"]], ids=["setup", "undo"])
@pytest.mark.parametrize(
    ("step", "state"),
    [
        ("link", _leave),
        ("link", _remove_the_file),
        ("replace", _leave),
        ("replace", _empty_the_file),
    ],
    ids=["written", "empty-folder", "unnamed", "empty-file"],
)
def test_the_staging_folder_of_a_killed_setup_is_removed(
    native: FakeCodex,
    monkeypatch: pytest.MonkeyPatch,
    step: str,
    state: Callable[[Path], None],
    extra: list[str],
) -> None:
    stage = _kill_setup_at(step, native, monkeypatch)
    state(stage)
    assert _setup(*extra) == 0
    assert not stage.exists()


def _edit_the_file(stage: Path) -> None:
    [staged] = stage.iterdir()
    staged.write_text("user change")


def _add_a_file(stage: Path) -> None:
    (stage / "notes.txt").write_text("user file")


def _add_another_role(stage: Path) -> None:
    content = setup.paths.root() / "codex/content/agents"
    [staged] = stage.iterdir()
    other = next(name for name in sorted(setup.ROLE_FILES) if name != staged.name)
    shutil.copy2(content / other, stage)


def _rename_the_file(stage: Path) -> None:
    [staged] = stage.iterdir()
    staged.rename(stage / "copy.toml")


def _link_the_file(stage: Path) -> None:
    [staged] = stage.iterdir()
    target = staged.rename(stage.parent / "role-elsewhere")
    staged.symlink_to(target)


def _link_the_folder(stage: Path) -> None:
    stage.symlink_to(stage.rename(stage.parent / "stage-elsewhere"))


@pytest.mark.parametrize(
    ("step", "spoil"),
    [
        ("link", _edit_the_file),
        ("replace", _edit_the_file),
        ("link", _add_a_file),
        ("link", _add_another_role),
        ("link", _rename_the_file),
        ("link", _link_the_file),
        ("link", _link_the_folder),
    ],
)
def test_a_folder_that_may_not_be_a_staging_leftover_stays(
    native: FakeCodex,
    monkeypatch: pytest.MonkeyPatch,
    step: str,
    spoil: Callable[[Path], None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    stage = _kill_setup_at(step, native, monkeypatch)
    spoil(stage)
    before = {path: path.read_bytes() for path in stage.iterdir()}
    capsys.readouterr()
    assert _setup() == 0
    assert _setup("--undo") == 0
    assert {path: path.read_bytes() for path in stage.iterdir()} == before
    assert not capsys.readouterr().err


@pytest.mark.parametrize(
    "name", ["coven-abcd1234", "coven-native-stage-copy", "coven-native-stage"]
)
def test_a_folder_with_another_name_is_not_a_staging_leftover(native: FakeCodex, name: str) -> None:
    folder = native.home / name
    folder.mkdir()
    shutil.copy2(native.source / "agents/coven-reviewer.toml", folder)
    assert _setup() == 0
    assert _setup("--undo") == 0
    assert (folder / "coven-reviewer.toml").is_file()


@pytest.mark.parametrize("extra", [[], ["--undo"]], ids=["setup", "undo"])
@pytest.mark.parametrize("state", [_leave, _remove_the_file], ids=["role", "empty-folder"])
def test_a_file_saved_in_a_staging_leftover_after_the_check_stays(
    native: FakeCodex,
    monkeypatch: pytest.MonkeyPatch,
    state: Callable[[Path], None],
    extra: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    stage = _kill_setup_at("link", native, monkeypatch)
    state(stage)
    notes = stage / "notes.txt"
    iterdir = Path.iterdir

    def save_notes_after_listing(folder: Path) -> Iterator[Path]:
        listed = list(iterdir(folder))
        if folder == stage and not notes.exists():
            notes.write_text("user file")
        return iter(listed)

    monkeypatch.setattr(Path, "iterdir", save_notes_after_listing)
    capsys.readouterr()
    assert _setup(*extra) == 0
    assert list(iterdir(stage)) == [notes]
    assert notes.read_text() == "user file"
    assert not capsys.readouterr().err


def test_a_staging_leftover_that_cannot_be_removed_does_not_stop_setup(
    native: FakeCodex, monkeypatch: pytest.MonkeyPatch
) -> None:
    stage = _kill_setup_at("link", native, monkeypatch)
    rmdir = Path.rmdir

    def refuse(path: Path) -> None:
        if path == stage:
            raise PermissionError("refused")
        rmdir(path)

    monkeypatch.setattr(Path, "rmdir", refuse)
    assert _setup() == 0
    assert _setup("--undo") == 0


def test_undo_dry_run_without_a_record_says_there_is_nothing_to_undo(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["codex", "setup", "--undo"]) == 0
    output = capsys.readouterr().out
    assert f"Codex config directory: {native.home}" in output
    assert "nothing to undo" in output
    assert not list(native.home.iterdir())


ACTIVE = "Shared memory: active in sessions started from now on"
INACTIVE = "Shared memory: not active"
ROLES_RECORDED = "Session roles: recorded in sessions started from now on"
ROLES_UNRECORDED = "Session roles: not recorded"
ROLES_BY_MANAGED = (
    "Session roles: recorded by the managed copy in sessions started from now on, not by the "
    "plugin's hook"
)
UNSUPPORTED = "Persistent GM/PM: unsupported"
GUARD_INACTIVE = "Guard hook: not active"
GUARD_ACTIVE = "Guard hook: active in sessions started from now on, but it can be skipped"
NOT_INSTALLED = "Managed guard hook: not installed"
MANAGED_PROBLEMS = "Managed guard hook: has problems"
MANAGED_ACTIVE = "Managed guard hook: active in sessions started from now on"
UNGUARDED = "Guarded production: unsupported"
BEST_EFFORT = "Guarded production: best effort, see docs/known-gaps.md"


def _doctor(capsys: pytest.CaptureFixture[str]) -> tuple[int, list[str]]:
    capsys.readouterr()
    code = cli.main(["codex", "doctor"])
    return code, capsys.readouterr().out.splitlines()


def test_doctor_reports_active_shared_memory(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0

    code, lines = _doctor(capsys)

    assert code == 0
    assert ACTIVE in lines
    assert INACTIVE not in lines
    assert "Store writes: Codex asks or refuses" in lines
    assert lines[-1] == UNSUPPORTED
    assert native.hook_folders == [[str(native.home.resolve()), str(Path.cwd())]]


def test_doctor_reports_that_session_roles_are_recorded(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0

    code, lines = _doctor(capsys)

    assert code == 0
    assert ROLES_RECORDED in lines
    assert ROLES_UNRECORDED not in lines


def test_doctor_reports_a_problem_of_the_role_hook_apart_from_the_memory(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    native.trusts = {"session_start:0:0": "untrusted"}  # the role hook is the first of the two

    code, lines = _doctor(capsys)

    assert code == 1
    assert lines[lines.index(ROLES_UNRECORDED) + 1].startswith("session_start: not reviewed")
    assert ROLES_RECORDED not in lines
    assert ACTIVE in lines
    assert INACTIVE not in lines


def test_a_problem_of_the_memory_hook_leaves_the_roles_recorded(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    native.trusts = {"session_start:0:1": "untrusted"}

    code, lines = _doctor(capsys)

    assert code == 1
    assert lines[lines.index(INACTIVE) + 1].startswith("session_start: not reviewed")
    assert ROLES_RECORDED in lines


def test_doctor_fails_until_the_hooks_are_reviewed(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    native.trust = "untrusted"

    code, lines = _doctor(capsys)

    assert code == 1
    assert INACTIVE in lines
    assert ACTIVE not in lines
    assert (
        "session_start: not reviewed, so Codex skips it; open codex, run /hooks and review "
        "coven's hooks"
    ) in lines
    assert lines[-1] == UNSUPPORTED


def test_doctor_fails_when_codex_does_not_answer(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    native.no_app_server = "codex app-server answered initialize with nothing (exit status 3)"

    code, lines = _doctor(capsys)

    assert code == 1
    assert INACTIVE in lines
    silent = f"Codex did not say which hooks it runs: {native.no_app_server}"
    assert lines[lines.index(ROLES_UNRECORDED) + 1] == silent
    assert silent in lines
    assert lines[-1] == UNSUPPORTED


@pytest.mark.parametrize("pinned_python", ["#!/bin/sh\nexit 1\n", None], ids=["old", "none"])
def test_doctor_fails_without_a_new_enough_python3_in_the_pinned_folders(
    native: FakeCodex, capsys: pytest.CaptureFixture[str], pinned_python: str | None
) -> None:
    """The hook starts with the pinned PATH, so that python3 runs, whatever PATH holds."""
    assert _setup() == 0
    python = Path(store_rules.SEARCHED) / "python3"
    if pinned_python is None:
        python.unlink()
    else:
        python.write_text(pinned_python)

    code, lines = _doctor(capsys)

    assert code == 1
    assert INACTIVE in lines
    assert (
        f"the first python3 in {store_rules.SEARCHED} is not 3.12 or later, or there is none; the "
        "hook skips the memory block until the first one there is 3.12 or later"
    ) in lines
    assert "no role is recorded" in lines[lines.index(ROLES_UNRECORDED) + 1]


@pytest.mark.parametrize("there", [True, False], ids=["git", "no git"])
def test_doctor_notes_that_the_pinned_folders_have_no_git(
    native: FakeCodex, capsys: pytest.CaptureFixture[str], there: bool
) -> None:
    """The hook finds no git on its PATH then, and takes the folder's name for the project."""
    assert _setup() == 0
    if not there:
        (Path(store_rules.SEARCHED) / "git").unlink()

    code, lines = _doctor(capsys)

    assert code == 0
    assert ACTIVE in lines
    note = f"no git in {store_rules.SEARCHED}, so the memory block names the project by its folder"
    assert (note in lines) is not there


def test_doctor_takes_no_notice_of_the_python3_on_path(
    native: FakeCodex,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _setup() == 0
    programs = tmp_path / "programs"
    programs.mkdir()
    (programs / "python3").write_text("#!/bin/sh\necho Python 3.11.2\nexit 1\n")
    (programs / "python3").chmod(0o755)
    monkeypatch.setenv("PATH", f"{programs}:{os.environ['PATH']}")
    monkeypatch.setattr(store_rules, "TEMPORARY", ())  # tmp_path is inside one of them

    code, lines = _doctor(capsys)

    assert code == 0
    assert ACTIVE in lines


def _rules(fake: FakeCodex, text: str = "# mine\n") -> Path:
    path = fake.home / "rules/coven.rules"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text)
    return path


def test_doctor_fails_for_rules_that_let_out_more(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    _rules(native)
    native.decisions = {"coven approve x": "allow"}

    code, lines = _doctor(capsys)

    assert code == 1
    assert ACTIVE in lines
    assert (
        "Store writes: the rules let more than coven's two memory commands out of the sandbox"
    ) in lines
    assert lines[-1] == UNSUPPORTED


def test_no_rule_is_printed_and_doctor_fails_for_a_coven_of_another_version(
    native: FakeCodex, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(pinned, "starts_this_version", lambda _coven: False)

    assert _setup() == 0
    said = capsys.readouterr().out
    code, lines = _doctor(capsys)

    assert "claude plugin update coven@coven" in said
    assert "prefix_rule" not in said
    assert code == 1
    assert any("claude plugin update coven@coven" in line for line in lines)


def test_doctor_says_when_the_rules_could_not_be_checked(
    native: FakeCodex, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    _rules(native)

    def nonsense(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if argv[1] == "execpolicy":
            return subprocess.CompletedProcess(argv, 0, "nonsense", "")
        return native.run(argv, **kwargs)

    monkeypatch.setattr(runner, "run_reaped", nonsense)

    code, lines = _doctor(capsys)

    assert code == 1
    assert "Store writes: unknown; codex execpolicy check gave no answer (exit 0)" in lines
    assert lines[-1] == UNSUPPORTED


def _delete_the_current_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gone = tmp_path / "gone"
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()


def test_doctor_in_a_deleted_folder_fails_without_a_traceback(
    native: FakeCodex,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _setup() == 0
    _delete_the_current_folder(tmp_path, monkeypatch)
    capsys.readouterr()

    assert cli.main(["codex", "doctor"]) == 1

    assert "native Codex doctor failed: " in capsys.readouterr().err


def test_setup_that_installed_does_not_say_it_failed_in_a_deleted_folder(
    native: FakeCodex,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _delete_the_current_folder(tmp_path, monkeypatch)

    assert _setup() == 0

    said = capsys.readouterr()
    assert native.installed
    assert "setup failed" not in said.err
    assert any(line.startswith("Store writes: unknown; ") for line in said.out.splitlines())


def test_doctor_fails_when_a_session_can_change_the_pinned_python(
    native: FakeCodex, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    python = tmp_path / "system/python3"
    python.rename(tmp_path / "work/python3")
    python.symlink_to(tmp_path / "work/python3")

    code, lines = _doctor(capsys)

    assert code == 1
    assert any(f"a session can change {python}, which" in line for line in lines)
    assert not any("prefix_rule" in line for line in lines)


def test_no_rule_is_printed_and_doctor_fails_for_a_store_that_a_session_writes(
    native: FakeCodex, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = Path(os.environ["HOME"]) / ".config/coven/config.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"memory_path": str(tmp_path / "work/store")}))

    assert _setup() == 0
    assert "prefix_rule" not in capsys.readouterr().out

    code, lines = _doctor(capsys)

    assert code == 1
    assert any(f"run there: {tmp_path / 'work/store'};" in line for line in lines)
    assert not any("prefix_rule" in line for line in lines)


def test_doctor_fails_when_the_codex_config_cannot_be_read(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    config = native.home / "config.toml"
    config.write_text("[sandbox_workspace_write\n")
    _rules(native)
    save = (*pinned.command_start(COVEN), "memory", "save", "x")
    native.decisions = {" ".join(save): "allow"}

    code, lines = _doctor(capsys)

    assert code == 1
    said = f"Store writes: unknown; cannot read the writable_roots of {config}: "
    assert any(line.startswith(said) for line in lines)


CHOSEN_BASH = "Outside the sandbox: a session can choose the `bash`"


def _let_a_session_choose_bash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A fish account whose PATH starts with a folder of the project."""
    monkeypatch.setattr(pwd, "getpwuid", lambda _uid: SimpleNamespace(pw_shell="/usr/bin/fish"))
    monkeypatch.setattr(store_rules, "TEMPORARY", ())  # tmp_path is inside one of them
    planted = tmp_path / "work/.venv/bin"
    monkeypatch.setenv("PATH", f"{planted}{os.pathsep}{os.environ['PATH']}")


@pytest.mark.parametrize("allowed", [False, True], ids=["no-rule", "rule"])
def test_doctor_fails_when_a_session_can_choose_the_bash_codex_starts_hooks_with(
    native: FakeCodex,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    allowed: bool,
) -> None:
    assert _setup() == 0
    if allowed:
        _rules(native)
        save = (*pinned.command_start(COVEN), "memory", "save", "x")
        native.decisions = {" ".join(save): "allow"}
    _let_a_session_choose_bash(tmp_path, monkeypatch)

    code, lines = _doctor(capsys)

    assert code == 1
    assert [line.startswith(CHOSEN_BASH) for line in lines].count(True) == 1
    writes = "without asking" if allowed else "Codex asks or refuses"
    assert f"Store writes: {writes}" in lines
    assert lines[-1] == UNSUPPORTED


def test_the_bash_line_stays_when_the_rules_cannot_be_checked(
    native: FakeCodex,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _setup() == 0
    _rules(native)

    def nonsense(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if argv[1] == "execpolicy":
            return subprocess.CompletedProcess(argv, 0, "nonsense", "")
        return native.run(argv, **kwargs)

    monkeypatch.setattr(runner, "run_reaped", nonsense)
    _let_a_session_choose_bash(tmp_path, monkeypatch)

    code, lines = _doctor(capsys)

    assert code == 1
    assert any(line.startswith(CHOSEN_BASH) for line in lines)
    assert "Store writes: unknown; codex execpolicy check gave no answer (exit 0)" in lines


def test_setup_says_when_a_session_can_choose_the_bash(
    native: FakeCodex,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _let_a_session_choose_bash(tmp_path, monkeypatch)

    assert _setup() == 0

    assert CHOSEN_BASH in capsys.readouterr().out


def test_setup_says_the_hooks_need_a_review(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0

    output = capsys.readouterr().out

    assert "open codex, run /hooks and review coven's hooks" in output
    assert "Sessions already open stay as they are" in output
    assert f"{native.home.resolve()}/rules/coven.rules; Codex reads it at its next start" in output
    assert store_rules.rules_text(COVEN) in output


def test_setup_writes_no_trust(native: FakeCodex) -> None:
    config = native.home / "config.toml"
    config.write_text('model = "mine"\n')
    native.no_app_server = "setup must not talk to the app-server"

    assert _setup() == 0

    assert config.read_text() == 'model = "mine"\n'
    assert not (native.home / "hooks.json").exists()
    assert not (native.home / "rules").exists()


def test_setup_and_undo_leave_the_rules_folder_alone(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    rules = _rules(native)
    other = rules.with_name("team.rules")
    other.write_text("# theirs\n")

    assert _setup() == 0
    assert _setup("--undo") == 0

    assert rules.read_text() == "# mine\n"
    assert other.read_text() == "# theirs\n"
    assert sorted(path.name for path in rules.parent.iterdir()) == ["coven.rules", "team.rules"]
    assert f"rm {native.home.resolve()}/rules/coven.rules" in capsys.readouterr().out


def test_undo_names_no_rules_file_that_is_not_there(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    capsys.readouterr()

    assert _setup("--undo") == 0

    assert "coven.rules" not in capsys.readouterr().out


def test_a_codex_home_behind_a_symlink_is_named_by_its_real_folder(
    native: FakeCodex,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    link = tmp_path / "link"
    link.symlink_to(native.home)
    monkeypatch.setenv("CODEX_HOME", str(link))
    monkeypatch.chdir(link)
    _rules(native)

    assert _setup() == 0
    code, lines = _doctor(capsys)

    assert code == 0
    assert ACTIVE in lines
    assert native.hook_folders == [[str(native.home.resolve())]]


# -- the guard hook, the plugin's and the managed one -----------------------------------------------


def _package(fake: FakeCodex) -> Path:
    return fake.source / "plugins/coven"


def _guard_file() -> Path:
    return Path.home() / "coven-memory/systems/guard.json"  # in the store that needs no config


def _set_up_guard() -> None:
    _guard_file().parent.mkdir(parents=True)
    _guard_file().write_text('{"targets": []}')


def _configure(text: str) -> None:
    file = Path.home() / ".config/coven/config.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text)


def _manage(fake: FakeCodex) -> Path:
    """The managed copy as root's command leaves it, Codex reporting it, and a guard in the store;
    the live folder."""
    _set_up_guard()
    folder = managed.ROOT / "coven-managed-copy.abcdefghij"
    folder.mkdir(parents=True)
    for name in managed.NAMES:
        shutil.copyfile(_package(fake) / "hooks" / name, folder / name)
    (managed.ROOT / "coven").symlink_to(folder)
    (managed.ROOT / "requirements.toml").write_text(managed.REQUIREMENTS)
    fake.requirements = {
        "featureRequirements": dict(managed.PINS),
        "hooks": {
            event: [{"matcher": None, "hooks": [dict(handler)]}]
            for event, handler in managed.HANDLERS.items()
        },
    }
    return folder


def _command(fake: FakeCodex, *, write_file: bool = True) -> str:
    return managed.install_command(_package(fake), write_file=write_file)


def test_doctor_tells_the_ways_to_skip_a_fine_guard_hook(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0

    code, lines = _doctor(capsys)

    assert code == 0
    assert GUARD_INACTIVE not in lines
    ways = lines[lines.index(GUARD_ACTIVE) + 1]
    for way in (
        "a flag or a profile",
        "a trusted project's config",
        "the plugin removed",
        "a missing review",
        "text typed into a terminal",
        "a session open since before the review",
    ):
        assert way in ways


@pytest.mark.parametrize("trust", ["untrusted", "modified"])
def test_doctor_fails_for_a_guard_hook_that_codex_skips(
    native: FakeCodex, capsys: pytest.CaptureFixture[str], trust: str
) -> None:
    assert _setup() == 0
    native.trusts = {"pre_tool_use": trust}

    code, lines = _doctor(capsys)

    assert code == 1
    assert lines[lines.index(GUARD_INACTIVE) + 1].startswith("pre_tool_use: ")
    assert GUARD_ACTIVE not in lines
    assert ACTIVE in lines  # each hook has its own review
    assert UNGUARDED in lines


def test_a_memory_hook_with_problems_leaves_the_guard_hook_active(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    native.trusts = {"session_start": "untrusted"}

    code, lines = _doctor(capsys)

    assert code == 1
    assert INACTIVE in lines
    assert GUARD_ACTIVE in lines


def test_a_guard_hook_without_a_new_enough_python3_refuses_every_call(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    (Path(store_rules.SEARCHED) / "python3").unlink()

    code, lines = _doctor(capsys)

    assert code == 1
    assert "the guard hook refuses every call" in lines[lines.index(GUARD_INACTIVE) + 1]


def test_doctor_prints_the_command_when_there_is_no_managed_copy(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    _set_up_guard()

    code, lines = _doctor(capsys)

    assert code == 0
    assert NOT_INSTALLED in lines
    assert _command(native) in "\n".join(lines)
    assert UNGUARDED in lines
    assert BEST_EFFORT not in lines


@pytest.mark.parametrize("installed", [False, True], ids=["no copy", "copy"])
def test_doctor_prints_no_command_that_would_block_every_user(
    native: FakeCodex, capsys: pytest.CaptureFixture[str], installed: bool
) -> None:
    assert _setup() == 0
    if installed:
        _manage(native)
    else:
        _set_up_guard()
    managed.PYTHON.write_text("#!/bin/sh\nexit 1\n")

    code, lines = _doctor(capsys)

    assert code == int(installed)
    assert any(
        line.startswith(f"{managed.PYTHON} is not Python 3.12 or later, or it is missing")
        for line in lines
    )
    assert not any("sudo" in line for line in lines)
    assert UNGUARDED in lines
    assert MANAGED_ACTIVE not in lines


def test_doctor_fails_for_a_managed_copy_with_problems(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    (_manage(native) / "prod_guard.py").write_text("# an older release\n")

    code, lines = _doctor(capsys)

    assert code == 1
    assert lines[lines.index(MANAGED_PROBLEMS) + 1].endswith("changed prod_guard.py")
    assert _command(native) in "\n".join(lines)
    assert UNGUARDED in lines
    assert BEST_EFFORT not in lines


def _ignored(fake: FakeCodex) -> None:
    fake.requirements = None


def _merged_under_another_event(fake: FakeCodex) -> None:
    hooks = fake.requirements["hooks"]
    hooks["PostToolUse"] = hooks.pop("PreToolUse")


@pytest.mark.parametrize(
    ("stop", "said"),
    [
        (_ignored, "Codex reads no "),
        (_merged_under_another_event, "Codex does not report coven's hook from "),
    ],
)
def test_doctor_fails_for_a_copy_that_codex_no_longer_starts(
    native: FakeCodex,
    capsys: pytest.CaptureFixture[str],
    stop: Callable[[FakeCodex], None],
    said: str,
) -> None:
    assert _setup() == 0
    _manage(native)
    stop(native)

    code, lines = _doctor(capsys)

    assert code == 1
    assert lines[lines.index(MANAGED_PROBLEMS) + 1].startswith(said)
    assert NOT_INSTALLED not in lines
    assert UNGUARDED in lines


def test_doctor_fails_until_the_text_is_merged(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    _manage(native)
    file = managed.ROOT / "requirements.toml"
    file.write_text("[models]\n")
    native.requirements = {"featureRequirements": None, "hooks": None}

    code, lines = _doctor(capsys)

    assert code == 1
    assert lines[lines.index(MANAGED_PROBLEMS) + 1].endswith(f"add coven's text to {file}")
    assert managed.REQUIREMENTS in "\n".join(lines)


NOT_AS_ROOT = pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")


@pytest.fixture
def closed() -> Iterator[Callable[[], None]]:
    """Closes the folder of the managed copy to everybody but root."""
    yield lambda: managed.ROOT.chmod(0)
    managed.ROOT.chmod(0o755)


@NOT_AS_ROOT
def test_doctor_cannot_tell_when_the_folder_is_closed(
    native: FakeCodex, capsys: pytest.CaptureFixture[str], closed: Callable[[], None]
) -> None:
    assert _setup() == 0
    _manage(native)
    native.requirements = None
    closed()

    code, lines = _doctor(capsys)

    assert code == 1
    (line,) = [line for line in lines if line.startswith("Managed guard hook: unknown")]
    assert f"{managed.ROOT} cannot be read (Permission denied)" in line
    assert UNGUARDED in lines
    assert not any("sudo" in line for line in lines)


@NOT_AS_ROOT
def test_undo_works_when_the_folder_is_closed(
    native: FakeCodex, capsys: pytest.CaptureFixture[str], closed: Callable[[], None]
) -> None:
    assert _setup() == 0
    _manage(native)
    closed()

    lines = _undone(capsys)

    assert f"{managed.ROOT} cannot be read (Permission denied)" in lines[-1]


def test_doctor_says_best_effort_for_a_right_managed_copy(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    _manage(native)

    code, lines = _doctor(capsys)

    assert code == 0
    assert MANAGED_ACTIVE in lines
    assert BEST_EFFORT in lines
    assert UNGUARDED not in lines
    assert not any("sudo" in line for line in lines)
    assert lines[-1] == UNSUPPORTED


def _role_hook_not_reviewed(fake: FakeCodex) -> None:
    fake.trusts = {"session_start:0:0": "untrusted"}


def _no_python_for_the_plugin(_fake: FakeCodex) -> None:
    (Path(store_rules.SEARCHED) / "python3").unlink()


@pytest.mark.parametrize(
    ("stop", "said"),
    [
        (_role_hook_not_reviewed, "session_start: not reviewed"),
        (_no_python_for_the_plugin, "the first python3 in "),
    ],
)
def test_a_right_managed_copy_records_the_roles_that_the_plugin_does_not(
    native: FakeCodex,
    capsys: pytest.CaptureFixture[str],
    stop: Callable[[FakeCodex], None],
    said: str,
) -> None:
    assert _setup() == 0
    _manage(native)
    stop(native)

    code, lines = _doctor(capsys)

    assert code == 1
    assert MANAGED_ACTIVE in lines
    assert lines[lines.index(ROLES_BY_MANAGED) + 1].startswith(said)
    assert ROLES_UNRECORDED not in lines
    assert ROLES_RECORDED not in lines


def test_a_managed_copy_with_problems_is_not_said_to_record_the_roles(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    (_manage(native) / "codex_session.py").write_text("# an older release\n")
    _role_hook_not_reviewed(native)

    code, lines = _doctor(capsys)

    assert code == 1
    assert MANAGED_PROBLEMS in lines
    assert lines[lines.index(ROLES_UNRECORDED) + 1].startswith("session_start: not reviewed")
    assert ROLES_BY_MANAGED not in lines


@pytest.mark.parametrize("managed_copy", [False, True], ids=["plugin", "managed copy"])
def test_no_role_is_said_to_be_recorded_when_a_session_can_choose_the_shell(
    native: FakeCodex,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    managed_copy: bool,
) -> None:
    """The planted `bash` answers for the role hook too, whoever installed it."""
    assert _setup() == 0
    if managed_copy:
        _manage(native)
    _let_a_session_choose_bash(tmp_path, monkeypatch)

    code, lines = _doctor(capsys)

    assert code == 1
    assert lines[lines.index(ROLES_UNRECORDED) + 1] == setup.OPEN_SHELL
    assert not {ROLES_RECORDED, ROLES_BY_MANAGED} & set(lines)
    # The reason points at the lines above it.
    assert any(line.startswith(CHOSEN_BASH) for line in lines[: lines.index(ROLES_UNRECORDED)])


@pytest.mark.parametrize("managed_copy", [False, True], ids=["plugin", "managed copy"])
def test_no_role_is_said_to_be_recorded_when_its_folder_cannot_be_written(
    native: FakeCodex, capsys: pytest.CaptureFixture[str], managed_copy: bool
) -> None:
    assert _setup() == 0
    if managed_copy:
        _manage(native)
    records = Path.home() / ".config/coven/codex-threads"
    records.parent.mkdir(parents=True, exist_ok=True)
    records.write_text("a file in the place of the folder")

    code, lines = _doctor(capsys)

    assert code == 1
    assert lines[lines.index(ROLES_UNRECORDED) + 1] == (
        f"coven cannot write in {records} (Not a directory), where the hook records the roles"
    )
    assert not {ROLES_RECORDED, ROLES_BY_MANAGED} & set(lines)


@pytest.mark.parametrize("there", [False, True], ids=["no folder yet", "folder"])
def test_doctor_leaves_nothing_where_the_roles_are_recorded(
    native: FakeCodex, capsys: pytest.CaptureFixture[str], there: bool
) -> None:
    assert _setup() == 0
    records = Path.home() / ".config/coven/codex-threads"
    if there:
        records.mkdir(parents=True)

    code, lines = _doctor(capsys)

    assert code == 0
    assert ROLES_RECORDED in lines
    assert records.exists() == there
    assert not there or not list(records.iterdir())


GUARD_OFF = "Production guard: off ("


def _nothing_to_guard() -> None:
    shutil.rmtree(Path.home() / "coven-memory")


def _no_guard_file() -> None:
    _guard_file().unlink()


@pytest.mark.parametrize("remove", [_nothing_to_guard, _no_guard_file], ids=["store", "file"])
def test_a_right_copy_protects_nothing_when_no_guard_is_set_up(
    native: FakeCodex, capsys: pytest.CaptureFixture[str], remove: Callable[[], None]
) -> None:
    assert _setup() == 0
    _manage(native)
    remove()

    code, lines = _doctor(capsys)

    assert code == 0  # a choice, not an error
    assert {GUARD_ACTIVE, MANAGED_ACTIVE} <= set(lines)  # the hooks do run
    line = lines[lines.index(UNGUARDED) - 1]
    assert line.startswith(GUARD_OFF)
    assert str(Path.home() / "coven-memory") in line  # the engine's reason
    assert BEST_EFFORT not in lines


def test_doctor_tells_that_the_guard_is_off_without_a_managed_copy_too(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0

    code, lines = _doctor(capsys)

    assert code == 0
    assert lines[lines.index(UNGUARDED) - 1].startswith(GUARD_OFF)


@pytest.mark.parametrize("text", ["{", '{"guard": "maybe"}'], ids=["no JSON", "wrong value"])
def test_doctor_fails_when_the_guard_cannot_read_its_config(
    native: FakeCodex, capsys: pytest.CaptureFixture[str], text: str
) -> None:
    assert _setup() == 0
    _manage(native)
    _configure(text)

    code, lines = _doctor(capsys)

    assert code == 1
    line = lines[lines.index(UNGUARDED) - 1]
    assert line.startswith("Production guard: unknown; cannot read the config: ")
    assert BEST_EFFORT not in lines


def test_doctor_fails_for_a_committed_guard_that_nothing_switches_on(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    _manage(native)
    store = Path.home() / "coven-memory"
    git(store, "init", "-q")
    commit_all(store)
    _guard_file().unlink()

    code, lines = _doctor(capsys)

    assert code == 1
    line = lines[lines.index(UNGUARDED) - 1]
    assert line.startswith(GUARD_OFF)
    assert line.endswith("guard.json is committed; run coven setup --yes")
    assert BEST_EFFORT not in lines


def test_doctor_fails_when_the_guard_cannot_be_checked(
    native: FakeCodex, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _setup() == 0
    _manage(native)

    def broken() -> object:
        raise CovenError("cannot load the production guard")

    monkeypatch.setattr(setup.guard, "load_guard", broken)

    code, lines = _doctor(capsys)

    assert code == 1
    assert "Production guard: unknown; cannot load the production guard" in lines
    assert UNGUARDED in lines
    assert BEST_EFFORT not in lines


def test_a_guard_that_takes_too_long_is_unknown(
    native: FakeCodex, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _setup() == 0
    _manage(native)

    def too_long(_function: Callable[[], object]) -> object:
        raise CovenError(setup.guard.TIMED_OUT)

    monkeypatch.setattr(setup.guard, "run_with_deadline", too_long)

    code, lines = _doctor(capsys)

    assert code == 1
    assert any(line.startswith("Production guard: unknown; ") for line in lines)


def test_the_latch_alone_is_a_guard_that_is_on(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    _manage(native)
    _guard_file().unlink()
    _configure('{"guard": "required"}')

    code, lines = _doctor(capsys)

    assert code == 0
    assert BEST_EFFORT in lines
    assert not any(line.startswith("Production guard:") for line in lines)


def test_doctor_tells_what_the_copy_refuses_to_everybody_before_the_command(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0

    _code, lines = _doctor(capsys)

    (told,) = [n for n, line in enumerate(lines) if "with or without a guard" in line]
    assert "every user of this machine" in lines[told]
    assert told < lines.index(_command(native).splitlines()[0])


@NOT_AS_ROOT
def test_a_file_that_cannot_be_read_is_not_one_to_merge_into(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    _manage(native)
    native.requirements = None
    file = managed.ROOT / "requirements.toml"
    file.chmod(0)

    code, lines = _doctor(capsys)

    assert code == 1
    said = "\n".join(lines)
    assert f"{file} cannot be read by this user (Permission denied)" in said
    assert "must be readable by all" in said
    assert "add coven's text" not in said
    assert "merge" not in said
    assert _command(native, write_file=False) in said


def test_a_right_copy_beside_the_owner_s_own_requirements_is_accepted(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    _manage(native)
    (managed.ROOT / "requirements.toml").write_text(f"{managed.REQUIREMENTS}[models]\n")

    code, lines = _doctor(capsys)

    assert code == 0
    assert BEST_EFFORT in lines


@pytest.mark.parametrize("installed", [False, True], ids=["no copy", "older copy"])
def test_doctor_gives_the_text_to_merge_into_a_file_of_the_owner(
    native: FakeCodex, capsys: pytest.CaptureFixture[str], installed: bool
) -> None:
    assert _setup() == 0
    if installed:
        (_manage(native) / "prod_guard.py").write_text("# an older release\n")
    managed.ROOT.mkdir(parents=True, exist_ok=True)
    (managed.ROOT / "requirements.toml").write_text("[models]\n")

    _code, lines = _doctor(capsys)

    said = "\n".join(lines)
    assert _command(native, write_file=False) in said
    assert "cat >requirements.toml" not in said
    assert managed.REQUIREMENTS in said
    assert "in the tables the file already has" in said
    assert "a second [features] table does not parse" in said
    assert "does not parse stops Codex for every user" in said


@pytest.mark.parametrize("known", [True, False], ids=["planted", "unknown"])
def test_a_right_copy_is_no_best_effort_when_the_shell_that_starts_it_is_not_known_good(
    native: FakeCodex,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    known: bool,
) -> None:
    """A planted `bash` answers for the managed hook as it does for the plugin's."""
    assert _setup() == 0
    _manage(native)
    if known:
        _let_a_session_choose_bash(tmp_path, monkeypatch)
    else:
        (native.home / "config.toml").write_text("[sandbox_workspace_write\n")

    code, lines = _doctor(capsys)

    assert code == 1
    assert UNGUARDED in lines
    assert MANAGED_ACTIVE not in lines
    assert GUARD_ACTIVE not in lines
    assert BEST_EFFORT not in lines


def test_nothing_is_active_when_codex_does_not_answer(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    _manage(native)
    native.no_app_server = "codex app-server answered initialize with nothing (exit status 3)"

    code, lines = _doctor(capsys)

    assert code == 1
    assert GUARD_INACTIVE in lines
    assert "Managed guard hook: unknown" in lines
    assert UNGUARDED in lines


def test_doctor_names_the_hooks_that_can_change_a_judged_call(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    key = "/scratch/codex/hooks.json:pre_tool_use:0:0\n\x1b[2J"
    native.other_hooks = [
        {"key": key, "enabled": True, "eventName": "preToolUse"}
        | {"trustStatus": "trusted", "command": "/usr/bin/true"}
    ]

    code, lines = _doctor(capsys)

    assert code == 0
    (line,) = [line for line in lines if "can change a call after coven judged it" in line]
    assert line.startswith("/scratch/codex/hooks.json:pre_tool_use:0:0")
    assert line.isprintable()


def test_no_value_of_a_variable_is_printed(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    folder = str(Path.cwd())
    native.variables = {folder: {"PATH": "/planted-value/bin", "API_TOKEN": "hush-value"}}
    capsys.readouterr()

    assert cli.main(["codex", "doctor"]) == 0

    said = capsys.readouterr()
    assert f"commands in {folder} get their own API_TOKEN, PATH" in said.out.splitlines()
    assert "-value" not in said.out + said.err


def test_setup_says_nothing_is_guarded_until_the_review(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0

    assert "not guarded until reviewed" in capsys.readouterr().out


def _undone(capsys: pytest.CaptureFixture[str]) -> list[str]:
    capsys.readouterr()
    assert _setup("--undo") == 0
    return capsys.readouterr().out.splitlines()


def test_undo_tells_how_to_remove_the_managed_copy_the_file_first(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    _manage(native)

    lines = _undone(capsys)

    assert lines[-2:] == managed.removal_commands()
    assert "doctor no longer checks" in lines[-3]
    assert "stays in use until you remove it" in lines[-3]
    assert (managed.ROOT / "coven").exists()  # coven itself removes nothing of root's


def test_undo_never_tells_to_remove_a_file_with_the_owner_s_text(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0
    _manage(native)
    (managed.ROOT / "requirements.toml").write_text(f"{managed.REQUIREMENTS}[models]\n")

    lines = _undone(capsys)

    remove_file, remove_copy = managed.removal_commands()
    assert remove_file not in lines
    assert "take coven's lines out of" in lines[-2]
    assert lines[-1] == remove_copy


def test_undo_without_a_managed_copy_says_nothing_of_it(
    native: FakeCodex, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _setup() == 0

    assert not any("sudo" in line or "no longer checks" in line for line in _undone(capsys))
