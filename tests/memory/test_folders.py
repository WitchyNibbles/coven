"""The folders of a store a read may look at: absent or a link is left out, unreadable is an error."""

from pathlib import Path

import pytest

from coven.errors import CovenError
from coven.memory import folders


def test_a_folder_is_real(tmp_path: Path) -> None:
    (tmp_path / "here").mkdir()
    assert folders.real_folder(tmp_path / "here")


def test_a_missing_folder_is_absent(tmp_path: Path) -> None:
    assert not folders.real_folder(tmp_path / "gone")


def test_a_folder_below_a_file_is_absent(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("x")
    assert not folders.real_folder(tmp_path / "file" / "below")


def test_a_file_or_a_link_is_left_out(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("x")
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
    assert not folders.real_folder(tmp_path / "file")
    assert not folders.real_folder(tmp_path / "link")


def test_a_folder_inside_an_unreadable_one_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "locked" / "inner").mkdir(parents=True)
    (tmp_path / "locked").chmod(0)
    try:
        with pytest.raises(CovenError, match="cannot read .*inner"):
            folders.real_folder(tmp_path / "locked" / "inner")
    finally:
        (tmp_path / "locked").chmod(0o755)
