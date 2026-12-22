import json
from pathlib import Path

import pytest

from coven import paths
from coven.config import Config, load_config, save_config
from coven.errors import CovenError


def config_file() -> Path:
    return paths.config_dir() / "config.json"


def test_defaults_when_the_file_is_missing(tmp_path: Path):
    assert load_config() == Config(
        memory_path=tmp_path / "home" / "coven-memory", memory_remote=None, pm_cap=2
    )


def test_save_then_load_round_trips(tmp_path: Path):
    config = Config(
        memory_path=tmp_path / "mem", memory_remote="git@example.com:me/mem.git", pm_cap=4
    )
    save_config(config)
    assert load_config() == config


def test_guard_round_trips(tmp_path: Path):
    config = Config(memory_path=tmp_path / "mem", guard="required")
    save_config(config)
    assert json.loads(config_file().read_text())["guard"] == "required"
    assert load_config() == config


def test_guard_defaults_to_none_and_none_round_trips(tmp_path: Path):
    assert load_config().guard is None
    save_config(Config(memory_path=tmp_path / "mem"))
    assert json.loads(config_file().read_text())["guard"] is None
    assert load_config().guard is None


@pytest.mark.parametrize("value", ['"on"', '""', "true", "1", '"Required"', "[]"])
def test_guard_other_than_none_or_required_is_refused(value: str):
    config_file().parent.mkdir(parents=True)
    config_file().write_text('{"guard": ' + value + "}")
    with pytest.raises(CovenError, match="guard") as error:
        load_config()
    assert str(config_file()) in str(error.value)


def test_save_writes_json_and_leaves_no_temp_file(tmp_path: Path):
    save_config(Config(memory_path=tmp_path / "mem"))
    assert json.loads(config_file().read_text()) == {
        "memory_path": str(tmp_path / "mem"),
        "memory_remote": None,
        "pm_cap": 2,
        "guard": None,
        "pm_base_merge": [],
    }
    assert [p.name for p in config_file().parent.iterdir()] == ["config.json"]


def test_partial_file_keeps_the_other_defaults(tmp_path: Path):
    config_file().parent.mkdir(parents=True)
    config_file().write_text('{"pm_cap": 3}')
    assert load_config() == Config(memory_path=tmp_path / "home" / "coven-memory", pm_cap=3)


def test_memory_path_expands_a_tilde(tmp_path: Path):
    config_file().parent.mkdir(parents=True)
    config_file().write_text('{"memory_path": "~/notes"}')
    assert load_config().memory_path == tmp_path / "home" / "notes"


def test_config_bad_json_names_file():
    config_file().parent.mkdir(parents=True)
    config_file().write_text("{not json")
    with pytest.raises(CovenError, match="config.json") as error:
        load_config()
    assert str(config_file()) in str(error.value)


def test_config_unknown_key_rejected():
    config_file().parent.mkdir(parents=True)
    config_file().write_text('{"pm_cap": 2, "colour": "red"}')
    with pytest.raises(CovenError, match="colour") as error:
        load_config()
    assert str(config_file()) in str(error.value)


@pytest.mark.parametrize(
    "text",
    [
        "[]",
        '{"pm_cap": "2"}',
        '{"pm_cap": true}',
        '{"pm_cap": 0}',
        '{"memory_path": 3}',
        '{"memory_remote": 3}',
    ],
)
def test_config_wrong_types_name_the_file(text: str):
    config_file().parent.mkdir(parents=True)
    config_file().write_text(text)
    with pytest.raises(CovenError) as error:
        load_config()
    assert str(config_file()) in str(error.value)


def test_a_relative_memory_path_is_refused_with_the_file_named():
    config_file().parent.mkdir(parents=True)
    config_file().write_text('{"memory_path": "notes"}')
    with pytest.raises(CovenError, match=r"config\.json: memory_path must be an absolute path"):
        load_config()


def write_base_merges(value: object) -> None:
    config_file().parent.mkdir(parents=True)
    config_file().write_text(json.dumps({"pm_base_merge": value}))


def test_no_repo_is_listed_for_base_merges_by_default():
    assert load_config().pm_base_merge == ()


def test_base_merges_round_trip_as_a_json_list(tmp_path: Path):
    entries = ("acme/shop:main", "acme-labs/shop.web_2:release/2.x")
    config = Config(memory_path=tmp_path / "mem", pm_base_merge=entries)
    save_config(config)
    assert json.loads(config_file().read_text())["pm_base_merge"] == list(entries)
    assert load_config() == config


BAD_BASE_MERGES = [
    "",
    "acme/shop",
    "acme/shop:",
    "shop:main",
    "/shop:main",
    "acme/:main",
    "acme/web/shop:main",
    "acme/shop:main:pre",
    "acme/..:main",
    "acme/shop.git:main",
    "github.com:acme/shop",
    "https://github.com/acme/shop:main",
    "acme/*:main",
    "acme/shop:*",
    "acme/shop: main",
    "acme/shop:main ",
    "acme/shop:main\n",
    "acme/shop:-main",
    "acme/shop:HEAD",
    "acme/shop:refs/heads/main",
    "acme/shop:heads/main",
    "acme/shop:origin/../main",
    "acme/shop:a//b",
    "acme/shop:a/.b",
    "acme/shop:main/",
    "acme/shop:main.",
    "acme/shop:main.lock",
    "acme/shop:main~1",
    "acme/shop:main@{1}",
]


@pytest.mark.parametrize("entry", BAD_BASE_MERGES, ids=repr)
def test_a_base_merge_that_is_not_one_repo_and_one_branch_is_refused(entry: str):
    write_base_merges(["acme/shop:main", entry])
    with pytest.raises(CovenError, match="pm_base_merge") as error:
        load_config()
    assert str(config_file()) in str(error.value)
    assert repr(entry) in str(error.value)


@pytest.mark.parametrize("value", ["acme/shop:main", {"acme/shop": "main"}, None, 1, [1], [None]])
def test_base_merges_that_are_not_a_list_of_texts_are_refused(value: object):
    write_base_merges(value)
    with pytest.raises(CovenError, match="pm_base_merge"):
        load_config()
