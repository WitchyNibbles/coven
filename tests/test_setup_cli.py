import json
import os
import subprocess
from pathlib import Path

import pytest

from coven import cli, config, paths, settings


@pytest.fixture
def store(tmp_path: Path) -> Path:
    return tmp_path / "memory-store"


def settings_file() -> Path:
    return paths.claude_dir() / "settings.json"


def shim_file() -> Path:
    return Path.home() / ".local" / "bin" / "coven"


def run_setup(*args: str) -> int:
    return cli.main(["setup", *args])


def fake_gh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reply: str, exit_code: int = 0
) -> Path:
    """A `gh` on a test-only PATH that prints `reply`; it logs its arguments."""
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "gh.log"
    script = bin_dir / "gh"
    script.write_text(f"#!/bin/sh\necho \"$@\" >> '{log}'\necho '{reply}'\nexit {exit_code}\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return log


def test_dry_run_writes_nothing(store: Path, capsys: pytest.CaptureFixture[str]):
    code = run_setup(
        "--dry-run",
        "--cross-session-accept",
        "--shim",
        "--pm-cap",
        "3",
        "--memory-path",
        str(store),
    )

    out = capsys.readouterr().out
    assert code == 0
    assert f'{settings_file()}: crossSessionInbound: (missing) -> "accept"' in out
    assert f"{config.config_file()}: pm_cap: (missing) -> 3" in out
    assert str(shim_file()) in out
    assert not settings_file().exists()
    assert not config.config_file().exists()
    assert not shim_file().exists()
    assert not store.exists()


def test_without_yes_nothing_is_applied(store: Path, capsys: pytest.CaptureFixture[str]):
    code = run_setup("--cross-session-accept", "--memory-path", str(store))

    assert code == 0
    assert "rerun with --yes" in capsys.readouterr().out
    assert not settings_file().exists()
    assert not store.exists()


def test_yes_applies_settings_config_and_creates_the_store(
    store: Path, capsys: pytest.CaptureFixture[str]
):
    code = run_setup(
        "--yes", "--cross-session-accept", "--pm-cap", "3", "--memory-path", str(store)
    )

    assert code == 0
    assert json.loads(settings_file().read_text())["crossSessionInbound"] == "accept"
    loaded = config.load_config()
    assert (loaded.pm_cap, loaded.memory_path) == (3, store)
    assert (store / ".git").is_dir()
    assert (store / "user").is_dir()
    assert str(store) in capsys.readouterr().out


def test_pm_cap_defaults_to_two(store: Path):
    assert run_setup("--yes", "--memory-path", str(store)) == 0

    assert config.load_config().pm_cap == 2


def test_pm_cap_below_one_is_refused(store: Path, capsys: pytest.CaptureFixture[str]):
    code = run_setup("--yes", "--pm-cap", "0", "--memory-path", str(store))

    assert code == 1
    assert "pm_cap" in capsys.readouterr().err
    assert not config.config_file().exists()
    assert not store.exists()


def test_comment_in_settings_stops_setup_naming_file_and_line(
    store: Path, capsys: pytest.CaptureFixture[str]
):
    settings_file().parent.mkdir(parents=True)
    text = '{\n  // note\n  "theme": "dark"\n}\n'
    settings_file().write_text(text)

    code = run_setup("--yes", "--cross-session-accept", "--memory-path", str(store))

    assert code == 1
    assert "settings.json" in capsys.readouterr().err
    assert settings_file().read_text() == text
    assert not config.config_file().exists()


def test_existing_store_is_left_alone(store: Path):
    assert run_setup("--yes", "--memory-path", str(store)) == 0
    head = subprocess.run(
        ["git", "-C", str(store), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout

    assert run_setup("--yes", "--memory-path", str(store), "--pm-cap", "4") == 0

    again = subprocess.run(
        ["git", "-C", str(store), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout
    assert again == head


def test_undo_restores_keys_and_keeps_the_store(store: Path, capsys: pytest.CaptureFixture[str]):
    settings_file().parent.mkdir(parents=True)
    settings_file().write_text(json.dumps({"theme": "dark"}))
    assert (
        run_setup(
            "--yes",
            "--cross-session-accept",
            "--deny-secrets",
            "--shim",
            "--memory-path",
            str(store),
        )
        == 0
    )

    code = run_setup("--undo", "--yes")

    assert code == 0
    assert json.loads(settings_file().read_text()) == {"theme": "dark"}
    assert not config.config_file().exists()
    assert not shim_file().exists()
    assert (store / ".git").is_dir()
    assert "left as is" not in capsys.readouterr().out


def test_undo_names_skipped_keys(store: Path, capsys: pytest.CaptureFixture[str]):
    assert run_setup("--yes", "--cross-session-accept", "--memory-path", str(store)) == 0
    settings_file().write_text(json.dumps({"crossSessionInbound": "ask"}))
    capsys.readouterr()

    code = run_setup("--undo", "--yes")

    assert code == 0
    assert "crossSessionInbound" in capsys.readouterr().out


def test_undo_cannot_be_combined_with_choices(capsys: pytest.CaptureFixture[str]):
    assert run_setup("--undo", "--shim") == 1
    assert "--undo" in capsys.readouterr().err


def test_remote_visibility_private_gives_no_warning(
    tmp_path: Path, store: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    log = fake_gh(tmp_path, monkeypatch, '{"visibility":"PRIVATE"}')

    code = run_setup("--yes", "--memory-path", str(store), "--memory-remote", "owner/repo")

    assert code == 0
    assert "repo view owner/repo --json visibility" in log.read_text()
    assert "warning" not in capsys.readouterr().err
    assert config.load_config().memory_remote == "owner/repo"


def test_remote_visibility_public_warns(
    tmp_path: Path, store: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    fake_gh(tmp_path, monkeypatch, '{"visibility":"PUBLIC"}')

    code = run_setup("--yes", "--memory-path", str(store), "--memory-remote", "owner/repo")

    assert code == 0
    assert "warning" in capsys.readouterr().err


def test_remote_check_failure_warns_it_could_not_check(
    tmp_path: Path, store: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    fake_gh(tmp_path, monkeypatch, "no such repo", exit_code=1)

    code = run_setup("--yes", "--memory-path", str(store), "--memory-remote", "owner/repo")

    assert code == 0
    assert "could not check" in capsys.readouterr().err


def test_remote_without_gh_warns_it_could_not_check(
    store: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    empty = Path(os.environ["HOME"]) / "no-tools"
    empty.mkdir()
    git = subprocess.run(
        ["which", "git"], capture_output=True, text=True, check=True
    ).stdout.strip()
    (empty / "git").symlink_to(git)
    monkeypatch.setenv("PATH", str(empty))

    code = run_setup("--yes", "--memory-path", str(store), "--memory-remote", "owner/repo")

    assert code == 0
    assert "could not check" in capsys.readouterr().err


def test_remote_starting_with_a_dash_is_refused(store: Path, capsys: pytest.CaptureFixture[str]):
    code = run_setup("--yes", "--memory-path", str(store), "--memory-remote=--json")

    assert code == 1
    assert "memory_remote" in capsys.readouterr().err


def test_path_hint_when_local_bin_is_not_on_path(
    store: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    monkeypatch.setenv("PATH", os.environ["PATH"])
    capsys.readouterr()

    assert run_setup("--yes", "--shim", "--memory-path", str(store)) == 0

    out = capsys.readouterr().out
    assert sum("is not on your PATH" in line for line in out.splitlines()) == 1


def test_no_path_hint_when_local_bin_is_on_path(
    store: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    local_bin = Path.home() / ".local" / "bin"
    monkeypatch.setenv("PATH", f"{local_bin}{os.pathsep}{os.environ['PATH']}")

    assert run_setup("--yes", "--shim", "--memory-path", str(store)) == 0

    assert "is not on your PATH" not in capsys.readouterr().out


def write_installed_plugins(data: object) -> None:
    file = paths.installed_plugins_file()
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(data))


def install_fake_plugin(root: Path, label: str = "plugin coven") -> None:
    (root / "bin").mkdir(parents=True)
    script = root / "bin" / "coven"
    script.write_text(f'#!/bin/sh\necho "{label} got: $@"\n')
    script.chmod(0o755)


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The coven checkout that writes the shim: a test-only folder with no `bin/coven` yet.

    Its name holds a space and a quote, which the shim must carry through.
    """
    root = tmp_path / "the clone's dir"
    root.mkdir()
    monkeypatch.setattr(paths, "root", lambda: root)
    return root


def run_shim(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["sh", str(shim_file()), *args], capture_output=True, text=True, check=False
    )


def test_shim_execs_install_path(tmp_path: Path, store: Path):
    assert run_setup("--yes", "--shim", "--memory-path", str(store)) == 0
    root = tmp_path / "plugin root"
    install_fake_plugin(root)
    write_installed_plugins({"version": 2, "plugins": {"coven@coven": {"installPath": str(root)}}})

    done = run_shim("memory", "sync", "two words")

    assert done.returncode == 0
    assert done.stdout == "plugin coven got: memory sync two words\n"


def test_shim_reads_the_list_form_of_installed_plugins(tmp_path: Path, store: Path):
    assert run_setup("--yes", "--shim", "--memory-path", str(store)) == 0
    root = tmp_path / "plugin"
    install_fake_plugin(root)
    write_installed_plugins(
        {
            "version": 2,
            "plugins": {
                "other@market": [{"installPath": str(tmp_path / "other")}],
                "coven@coven": [{"scope": "user", "installPath": str(root)}],
            },
        }
    )

    done = run_shim("doctor")

    assert done.stdout == "plugin coven got: doctor\n"


def test_shim_not_installed_message(store: Path, checkout: Path):
    assert run_setup("--yes", "--shim", "--memory-path", str(store)) == 0
    write_installed_plugins({"version": 2, "plugins": {"other@market": {"installPath": "/x"}}})

    done = run_shim("doctor")

    assert done.returncode == 1
    assert "coven: plugin coven@coven is not installed" in done.stderr


def test_shim_with_no_plugins_file_says_not_installed(store: Path, checkout: Path):
    assert run_setup("--yes", "--shim", "--memory-path", str(store)) == 0

    done = run_shim("doctor")

    assert done.returncode == 1
    assert "coven: plugin coven@coven is not installed" in done.stderr


def test_shim_names_both_when_neither_the_plugin_nor_the_checkout_is_there(
    store: Path, checkout: Path
):
    install_fake_plugin(checkout, "clone")
    assert run_setup("--yes", "--shim", "--memory-path", str(store)) == 0
    (checkout / "bin" / "coven").unlink()

    done = run_shim("doctor")

    assert done.returncode == 1
    assert done.stderr == (
        f"coven: plugin coven@coven is not installed and {checkout}/bin/coven is missing\n"
    )


def test_shim_falls_back_to_the_checkout_that_wrote_it(store: Path, checkout: Path):
    install_fake_plugin(checkout, "clone")
    assert run_setup("--yes", "--shim", "--memory-path", str(store)) == 0

    done = run_shim("memory", "sync", "two words")

    assert done.returncode == 0
    assert done.stdout == "clone got: memory sync two words\n"


def test_shim_runs_the_plugin_before_the_checkout(tmp_path: Path, store: Path, checkout: Path):
    install_fake_plugin(checkout, "clone")
    assert run_setup("--yes", "--shim", "--memory-path", str(store)) == 0
    plugin = tmp_path / "plugin"
    install_fake_plugin(plugin)
    write_installed_plugins({"plugins": {"coven@coven": {"installPath": str(plugin)}}})

    assert run_shim("doctor").stdout == "plugin coven got: doctor\n"


def test_a_shim_whose_clone_moved_is_rewritten_by_running_setup_again(
    tmp_path: Path, store: Path, checkout: Path, monkeypatch: pytest.MonkeyPatch
):
    install_fake_plugin(checkout, "clone")
    assert run_setup("--yes", "--shim", "--memory-path", str(store)) == 0
    moved = tmp_path / "moved clone"
    checkout.rename(moved)
    assert "is missing" in run_shim("doctor").stderr

    monkeypatch.setattr(paths, "root", lambda: moved)
    assert run_setup("--yes", "--shim", "--memory-path", str(store)) == 0

    assert run_shim("doctor").stdout == "clone got: doctor\n"


def test_memory_path_that_is_a_file_is_refused_before_any_write(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    target = tmp_path / "a-file"
    target.write_text("x")

    code = run_setup("--yes", "--cross-session-accept", "--memory-path", str(target))

    assert code == 1
    assert str(target) in capsys.readouterr().err
    assert not settings_file().exists()
    assert not config.config_file().exists()


def test_memory_path_with_foreign_files_is_refused_before_any_write(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    target = tmp_path / "documents"
    target.mkdir()
    (target / "notes.txt").write_text("mine")

    code = run_setup("--yes", "--cross-session-accept", "--memory-path", str(target))

    assert code == 1
    assert "not a coven memory store" in capsys.readouterr().err
    assert not settings_file().exists()
    assert not config.config_file().exists()
    assert sorted(entry.name for entry in target.iterdir()) == ["notes.txt"]


def test_an_existing_store_gets_its_remote_and_hook_checked(
    tmp_path: Path, store: Path, monkeypatch: pytest.MonkeyPatch
):
    fake_gh(tmp_path, monkeypatch, '{"visibility":"PRIVATE"}')
    assert run_setup("--yes", "--memory-path", str(store)) == 0
    (store / ".git" / "hooks" / "pre-commit").unlink()

    code = run_setup("--yes", "--memory-path", str(store), "--memory-remote", "owner/repo")

    assert code == 0
    assert (store / ".git" / "hooks" / "pre-commit").exists()
    origin = subprocess.run(
        ["git", "-C", str(store), "remote", "get-url", "origin"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert origin == "owner/repo"


def test_undo_without_yes_previews_and_changes_nothing(
    store: Path, capsys: pytest.CaptureFixture[str]
):
    assert run_setup("--yes", "--cross-session-accept", "--memory-path", str(store)) == 0
    capsys.readouterr()

    code = run_setup("--undo")

    out = capsys.readouterr().out
    assert code == 0
    assert f'{settings_file()}: crossSessionInbound: "accept" -> (missing)' in out
    assert "rerun with --yes" in out
    assert json.loads(settings_file().read_text()) == {"crossSessionInbound": "accept"}


def test_undo_dry_run_previews_and_changes_nothing(store: Path, capsys: pytest.CaptureFixture[str]):
    assert run_setup("--yes", "--cross-session-accept", "--memory-path", str(store)) == 0
    capsys.readouterr()

    code = run_setup("--undo", "--dry-run", "--yes")

    out = capsys.readouterr().out
    assert code == 0
    assert "dry run" in out
    assert "crossSessionInbound" in out
    assert json.loads(settings_file().read_text()) == {"crossSessionInbound": "accept"}


def test_undo_with_nothing_recorded_says_so(capsys: pytest.CaptureFixture[str]):
    assert run_setup("--undo", "--yes") == 0

    out = capsys.readouterr().out
    assert "nothing to undo" in out
    assert "undone" not in out


def test_undo_removes_the_files_setup_created(store: Path):
    assert run_setup("--yes", "--cross-session-accept", "--memory-path", str(store)) == 0

    assert run_setup("--undo", "--yes") == 0

    assert not settings_file().exists()
    assert not config.config_file().exists()
    assert not (paths.config_dir() / "owned.json").exists()


def test_shim_prefers_the_user_scope_install(tmp_path: Path, store: Path):
    assert run_setup("--yes", "--shim", "--memory-path", str(store)) == 0
    project_root = tmp_path / "project-install"
    user_root = tmp_path / "user-install"
    install_fake_plugin(project_root)
    install_fake_plugin(user_root)
    (project_root / "bin" / "coven").write_text("#!/bin/sh\necho project\n")
    (user_root / "bin" / "coven").write_text("#!/bin/sh\necho user\n")
    write_installed_plugins(
        {
            "plugins": {
                "coven@coven": [
                    {"scope": "project", "installPath": str(project_root)},
                    {"scope": "user", "installPath": str(user_root)},
                ]
            }
        }
    )

    assert run_shim().stdout == "user\n"


@pytest.mark.parametrize(
    "entry",
    [
        {"installPath": "{root}/one"},
        [{"scope": "project", "installPath": "{root}/one"}],
        [
            {"scope": "project", "installPath": "{root}/one"},
            {"scope": "user", "installPath": "{root}/two"},
        ],
        [{"scope": "user"}, "odd", {"installPath": "{root}/two"}],
        [],
        {"installPath": ""},
        "odd",
        None,
    ],
    ids=[
        "one object",
        "list",
        "user scope",
        "first with a path",
        "empty",
        "no path",
        "text",
        "none",
    ],
)
def test_the_coven_a_shim_starts_is_told_without_running_it(
    tmp_path: Path, store: Path, checkout: Path, entry: object
):
    for name in ("one", "two"):
        install_fake_plugin(tmp_path / name, str(tmp_path / name / "bin/coven"))
    install_fake_plugin(checkout, str(checkout / "bin/coven"))
    assert run_setup("--yes", "--shim", "--memory-path", str(store)) == 0
    written = json.loads(json.dumps(entry).replace("{root}", str(tmp_path)))
    write_installed_plugins({"plugins": {"coven@coven": written} if entry is not None else {}})

    told = settings.started_by_shim(shim_file().read_text())

    assert run_shim().stdout == f"{told} got: \n"


def test_a_plugin_only_shim_without_the_plugin_starts_no_coven():
    assert settings.started_by_shim(settings.shim_text(None)) is None


def test_shim_says_when_python3_is_missing(tmp_path: Path, store: Path):
    assert run_setup("--yes", "--shim", "--memory-path", str(store)) == 0
    empty = tmp_path / "empty-path"
    empty.mkdir()

    done = subprocess.run(
        ["/bin/sh", str(shim_file())],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": str(empty), "HOME": os.environ["HOME"]},
    )

    assert done.returncode == 1
    assert "coven: python3 not found" in done.stderr


def git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_a_no_checkout_clone_is_refused_before_any_write(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    source = tmp_path / "source"
    source.mkdir()
    git("init", "-q", cwd=source)
    git("commit", "-q", "--allow-empty", "-m", "history", cwd=source)
    clone = tmp_path / "clone"
    git("clone", "-q", "--no-checkout", str(source), str(clone), cwd=tmp_path)
    assert [entry.name for entry in clone.iterdir()] == [".git"]

    code = run_setup("--yes", "--cross-session-accept", "--memory-path", str(clone))

    assert code == 1
    assert "not empty" in capsys.readouterr().err
    assert not settings_file().exists()
    assert not config.config_file().exists()
    assert not (paths.config_dir() / "owned.json").exists()


def guarded_store(path: Path, *, committed: bool = True) -> Path:
    """A coven-shaped store whose first commit holds `systems/guard.json` (made with plain git, so
    no store hook runs), or whose guard file is only in the work tree."""
    path.mkdir()
    git("init", "-q", "-b", "main", cwd=path)
    git("config", "user.name", "Test", cwd=path)
    git("config", "user.email", "test@example.com", cwd=path)
    (path / ".gitattributes").write_text("INDEX.md merge=union\n")
    (path / "systems").mkdir()
    (path / "systems" / ".gitkeep").touch()
    git("add", "-A", cwd=path)
    git("commit", "-q", "-m", "init", cwd=path)
    (path / "systems" / "guard.json").write_text('{"systems": {}}\n')
    if committed:
        git("add", "-A", cwd=path)
        git("commit", "-q", "-m", "guard", cwd=path)
    return path


def read_config() -> dict[str, object]:
    loaded = json.loads(config.config_file().read_text())
    assert isinstance(loaded, dict)
    return loaded


def test_a_committed_guard_file_is_shown_and_applied_as_an_owned_guard_change(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    root = guarded_store(tmp_path / "guarded")

    assert run_setup("--dry-run", "--memory-path", str(root)) == 0
    assert 'guard: (missing) -> "required"' in capsys.readouterr().out
    assert not config.config_file().exists()

    assert run_setup("--yes", "--memory-path", str(root)) == 0
    assert config.load_config().guard == "required"
    assert run_setup("--dry-run", "--memory-path", str(root)) == 0
    assert "nothing to change" in capsys.readouterr().out


def test_undo_restores_the_guard_value_from_before_setup(tmp_path: Path):
    config.config_file().parent.mkdir(parents=True)
    config.config_file().write_text('{"guard": null}')
    root = guarded_store(tmp_path / "guarded")
    assert run_setup("--yes", "--memory-path", str(root)) == 0
    assert read_config()["guard"] == "required"

    assert run_setup("--undo", "--yes") == 0

    assert read_config() == {"guard": None}


def test_undo_drops_a_guard_key_setup_added(tmp_path: Path):
    config.config_file().parent.mkdir(parents=True)
    config.config_file().write_text('{"pm_cap": 2}')
    root = guarded_store(tmp_path / "guarded")
    assert run_setup("--yes", "--memory-path", str(root)) == 0

    assert run_setup("--undo", "--yes") == 0

    assert read_config() == {"pm_cap": 2}


def test_a_guard_file_that_is_not_committed_sets_no_latch(tmp_path: Path):
    root = guarded_store(tmp_path / "unstaged", committed=False)

    assert run_setup("--yes", "--memory-path", str(root)) == 0

    assert "guard" not in read_config()


def test_a_store_without_a_guard_file_sets_no_latch(store: Path):
    assert run_setup("--yes", "--memory-path", str(store)) == 0

    assert "guard" not in read_config()


def test_an_empty_existing_folder_takes_the_fresh_init_path_without_a_latch(tmp_path: Path):
    empty = tmp_path / "empty"
    empty.mkdir()

    assert run_setup("--yes", "--memory-path", str(empty)) == 0

    assert (empty / ".git").is_dir()
    assert "guard" not in read_config()


def test_a_git_repo_without_commits_takes_the_fresh_init_path_without_a_latch(tmp_path: Path):
    unborn = tmp_path / "unborn"
    unborn.mkdir()
    git("init", "-q", cwd=unborn)

    assert run_setup("--yes", "--memory-path", str(unborn)) == 0

    assert (unborn / "user").is_dir()
    assert "guard" not in read_config()


def test_a_folder_git_cannot_read_is_a_clean_error_before_any_write(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    broken = tmp_path / "broken"
    (broken / ".git").mkdir(parents=True)

    code = run_setup("--yes", "--cross-session-accept", "--memory-path", str(broken))

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err.startswith("coven: ")
    assert "Traceback" not in captured.err
    assert not settings_file().exists()
    assert not config.config_file().exists()
    assert not (paths.config_dir() / "owned.json").exists()


GUARDED_REMOTE_WARNING = "sync never pushes a guarded store"


def test_a_guarded_store_with_a_remote_given_warns_and_setup_still_applies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    fake_gh(tmp_path, monkeypatch, '{"visibility": "PRIVATE"}')
    root = guarded_store(tmp_path / "guarded")

    code = run_setup("--yes", "--memory-path", str(root), "--memory-remote", "owner/repo")

    err = capsys.readouterr().err
    assert code == 0
    assert GUARDED_REMOTE_WARNING in err
    assert "remove the remote" in err
    assert config.load_config().memory_remote == "owner/repo"
    assert config.load_config().guard == "required"


def test_a_guarded_store_with_a_remote_already_in_the_config_warns(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    root = guarded_store(tmp_path / "guarded")
    config.config_file().parent.mkdir(parents=True)
    config.config_file().write_text('{"memory_remote": "owner/repo"}')

    code = run_setup("--dry-run", "--memory-path", str(root))

    assert code == 0
    assert GUARDED_REMOTE_WARNING in capsys.readouterr().err


def test_a_guarded_store_without_a_remote_gets_no_remote_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    root = guarded_store(tmp_path / "guarded")

    assert run_setup("--yes", "--memory-path", str(root)) == 0

    assert GUARDED_REMOTE_WARNING not in capsys.readouterr().err


def test_a_store_without_a_guard_and_a_remote_gets_no_guard_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store: Path, capsys: pytest.CaptureFixture[str]
):
    fake_gh(tmp_path, monkeypatch, '{"visibility": "PRIVATE"}')

    code = run_setup("--yes", "--memory-path", str(store), "--memory-remote", "owner/repo")

    assert code == 0
    assert GUARDED_REMOTE_WARNING not in capsys.readouterr().err


def test_base_merges_given_twice_are_both_listed_and_added_to_the_next_run(
    store: Path, capsys: pytest.CaptureFixture[str]
):
    base = ("--yes", "--memory-path", str(store), "--pm-base-merge")
    assert run_setup(*base, "acme/shop:main", "--pm-base-merge", "acme/site:trunk") == 0
    assert 'pm_base_merge: (missing) -> ["acme/shop:main", "acme/site:trunk"]' in (
        capsys.readouterr().out
    )

    assert run_setup(*base, "acme/shop:main", "--pm-base-merge", "acme/docs:main") == 0

    listed = config.load_config().pm_base_merge
    assert listed == ("acme/shop:main", "acme/site:trunk", "acme/docs:main")


def test_a_bad_base_merge_is_refused_and_says_the_form(
    store: Path, capsys: pytest.CaptureFixture[str]
):
    assert run_setup("--yes", "--memory-path", str(store), "--pm-base-merge", "acme/shop") == 1

    assert "<owner>/<repo>:<base>" in capsys.readouterr().err
    assert not config.config_file().exists()


def test_undo_is_not_combined_with_a_base_merge(capsys: pytest.CaptureFixture[str]):
    assert run_setup("--undo", "--pm-base-merge", "acme/shop:main") == 1
    assert "--pm-base-merge" in capsys.readouterr().err


def test_undo_of_a_base_merge_keeps_one_added_by_hand(store: Path):
    assert run_setup("--yes", "--memory-path", str(store), "--pm-base-merge", "acme/shop:main") == 0
    by_hand = {**read_config(), "pm_base_merge": ["acme/shop:main", "acme/site:main"]}
    config.config_file().write_text(json.dumps(by_hand))

    assert run_setup("--undo", "--yes") == 0

    assert read_config() == {"pm_base_merge": ["acme/site:main"]}
