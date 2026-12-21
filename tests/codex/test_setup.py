"""Codex setup uses the native CLI and owns only resources it creates."""

import json
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from support import REPO

from coven import cli
from coven.codex import setup

MARKET = "coven-native"
PLUGIN = "coven@coven-native"
VERSION = "0.4.0"


class FakeCodex:
    def __init__(self, home: Path, source: Path) -> None:
        self.home = home
        self.source = source
        self.market: Path | None = None
        self.installed = False
        self.enabled = True
        self.other_plugin = False
        self.keeps_cache = False
        self.version = VERSION
        self.calls: list[list[str]] = []
        self.failure: list[str] | None = None
        self.malformed: list[str] | None = None
        self.cli_version = "codex-cli 0.179.0"

    @property
    def cache(self) -> Path:
        return self.home / "plugins/cache/coven-native/coven" / self.version

    def write_cache(self) -> None:
        shutil.copytree(self.source / "plugins/coven", self.cache, dirs_exist_ok=True)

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
                        "source": {"source": "local", "path": str(self.source / "plugins/coven")},
                        "marketplaceSource": {"sourceType": "local", "source": str(self.source)},
                    }
                ]
                if self.installed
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
                shutil.rmtree(self.cache)
            return {"pluginId": PLUGIN}
        if args == ["plugin", "marketplace", "remove", MARKET, "--json"]:
            self.market = None
            return {"marketplaceName": MARKET, "installedRoot": None}
        pytest.fail(f"unexpected Codex invocation: {args}")

    def run(self, argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        assert argv[0] == "codex"
        args = argv[1:]
        self.calls.append(args)
        if args == self.failure:
            return subprocess.CompletedProcess(argv, 1, "", "fake failure")
        if args == self.malformed:
            return subprocess.CompletedProcess(argv, 0, "malformed", "")
        result = self.cli_version if args == ["--version"] else json.dumps(self.response(args))
        return subprocess.CompletedProcess(argv, 0, result, "")


@pytest.fixture
def native(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeCodex:
    source = tmp_path / "source/codex/content"
    shutil.copytree(REPO / "codex/content", source)
    home = tmp_path / "config"
    home.mkdir()
    fake = FakeCodex(home, source)
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setattr(setup.paths, "root", lambda: source.parent.parent)
    monkeypatch.setattr(setup, "run_reaped", fake.run)
    return fake


def _setup(*extra: str) -> int:
    return cli.main(["codex", "setup", "--yes", *extra])


def _role(fake: FakeCodex, name: str = "coven-reviewer.toml") -> Path:
    return fake.home / "agents" / name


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


@pytest.mark.parametrize("kind", ["different", "symlink", "marketplace"])
def test_conflicts_before_native_mutation(native: FakeCodex, kind: str) -> None:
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


def test_older_cli_refused(native: FakeCodex) -> None:
    native.cli_version = "codex-cli 0.178.0"
    assert _setup() == 1
    assert not native.installed


def test_source_changed_requires_undo_then_setup(native: FakeCodex) -> None:
    assert _setup() == 0
    (native.source / "plugins/coven/skills/native-development/SKILL.md").write_text("changed")
    assert _setup() == 1
    assert _setup("--undo") == 0
    assert not native.installed


def test_corrupt_record_fails_without_mutation(native: FakeCodex) -> None:
    record = native.home / "coven-native-ownership.json"
    record.write_text('{"bad": true}')
    assert _setup() == 1
    assert _setup("--undo") == 1
    assert record.read_text() == '{"bad": true}'
    assert not native.installed


def test_undo_preserves_marketplace_with_unrelated_plugin(native: FakeCodex) -> None:
    assert _setup() == 0
    native.other_plugin = True
    assert _setup("--undo") == 1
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

    monkeypatch.setattr(setup, "run_reaped", timeout)
    assert _setup() == 1
    assert native.market == native.source
    monkeypatch.setattr(setup, "run_reaped", original)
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
