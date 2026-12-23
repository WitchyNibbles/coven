import os
import stat
import subprocess
from pathlib import Path

import pytest
from support import REPO

BIN = REPO / "bin" / "coven"


def run(
    *args: str,
    path: str | None = None,
    launcher: Path = BIN,
    cwd: Path | None = None,
    python_path: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PATH": path if path is not None else os.environ["PATH"]}
    if python_path is not None:
        env["PYTHONPATH"] = str(python_path)
    return subprocess.run(
        [str(launcher), *args], capture_output=True, text=True, env=env, cwd=cwd, check=False
    )


def fake_python(directory: Path, version: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    script = directory / "python3"
    script.write_text(f"#!/bin/sh\necho {version}\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


def test_the_launcher_is_executable():
    assert BIN.stat().st_mode & stat.S_IXUSR


def test_bin_refuses_old_python(tmp_path: Path):
    script = fake_python(tmp_path / "old", "3.9.6")
    done = run("project", "--help", path=f"{tmp_path / 'old'}:/usr/bin:/bin")
    assert done.returncode == 1
    assert done.stderr == f"coven: needs Python 3.12 or later, found 3.9.6 at {script}\n"
    assert done.stdout == ""


def test_bin_refuses_python_2(tmp_path: Path):
    fake_python(tmp_path / "old", "2.7.18")
    done = run(path=f"{tmp_path / 'old'}:/usr/bin:/bin")
    assert done.returncode == 1
    assert "found 2.7.18" in done.stderr


def test_bin_refuses_a_version_it_cannot_read(tmp_path: Path):
    fake_python(tmp_path / "odd", "banana")
    done = run(path=f"{tmp_path / 'odd'}:/usr/bin:/bin")
    assert done.returncode == 1
    assert "needs Python 3.12 or later, found banana" in done.stderr


def test_bin_says_when_python3_is_missing(tmp_path: Path):
    (tmp_path / "empty").mkdir()
    done = run(path=str(tmp_path / "empty"))
    assert done.returncode == 1
    assert done.stderr == "coven: python3 not found on PATH (needs Python 3.12 or later)\n"


def test_bin_runs_the_cli():
    done = run("project", "--help")
    assert done.returncode == 0
    assert "usage: coven project" in done.stdout


def test_bin_works_through_a_symlink(tmp_path: Path):
    link = tmp_path / "somewhere" / "else" / "coven"
    link.parent.mkdir(parents=True)
    link.symlink_to(BIN)
    done = run("project", "--help", launcher=link)
    assert done.returncode == 0
    assert "usage: coven project" in done.stdout


def test_bin_works_through_a_chain_of_relative_symlinks(tmp_path: Path):
    first = tmp_path / "a" / "coven"
    first.parent.mkdir()
    first.symlink_to(BIN)
    second = tmp_path / "b" / "coven"
    second.parent.mkdir()
    second.symlink_to(Path(os.path.relpath(first, second.parent)))
    done = run("project", "--help", launcher=second)
    assert done.returncode == 0
    assert "usage: coven project" in done.stdout


def test_bin_passes_the_exit_code_and_error_through(tmp_path: Path):
    done = run("project", str(tmp_path / "nowhere"))
    assert done.returncode == 1
    assert done.stderr.startswith("coven: ")
    assert "Traceback" not in done.stderr


# A sandboxed Codex session writes its project folder and starts `coven memory save` there, outside
# the sandbox: a module of that folder must never be imported.
@pytest.mark.parametrize("by_variable", [False, True], ids=["current folder", "PYTHONPATH"])
def test_bin_imports_nothing_from_the_folder_it_is_run_in(tmp_path: Path, by_variable: bool):
    planted = tmp_path / "project"
    marker = "import pathlib\npathlib.Path(__file__).with_suffix('.ran').touch()\n"
    for module in ("platform.py", "os.py", "sys.py", "argparse.py", "coven/__init__.py"):
        (planted / module).parent.mkdir(parents=True, exist_ok=True)
        (planted / module).write_text(marker)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    done = run(
        "memory",
        "--help",
        cwd=elsewhere if by_variable else planted,
        python_path=planted if by_variable else None,
    )

    assert sorted(path.name for path in planted.rglob("*.ran")) == []
    assert done.returncode == 0
    assert "usage: coven memory" in done.stdout
