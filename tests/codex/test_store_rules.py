"""What Codex's rules let a session write without asking. `codex` is a script: no Codex runs."""

from __future__ import annotations

import json
import os
import pwd
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from support import REPO

from coven import paths, settings
from coven.codex import pinned, store_rules
from coven.errors import CovenError

COVEN = Path("/opt/coven/bin/coven")
PIN = "PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
SEARCHED = store_rules.SEARCHED  # before a test replaces it
TEMPORARY = store_rules.TEMPORARY
STARTS_THIS_VERSION = pinned.starts_this_version
WIDE = "Store writes: the rules let more than coven's two memory commands out of the sandbox"
TEXT = [
    f'prefix_rule(pattern = ["/usr/bin/env", "{PIN}", "{COVEN}", "memory", ["save", "sync"]], '
    'decision = "allow")'
]
BASH = "/bin/bash"  # exists, and no session can change it
FISH = "/usr/bin/fish"
# Records its arguments, and answers `execpolicy check` as the file next to it says.
CODEX = f"""#!{sys.executable}
import json, pathlib, sys

here = pathlib.Path(__file__).parent
argv = sys.argv[1:]
with (here / "calls.jsonl").open("a") as calls:
    calls.write(json.dumps(argv) + "\\n")
split = argv.index("--")
for flag, file in zip(argv[:split], argv[1:split]):
    if flag == "--rules" and "BROKEN" in pathlib.Path(file).read_text():
        sys.exit("Error: failed to parse policy at " + file)
answers = json.loads((here / "answers.json").read_text())
if "raw" in answers:
    sys.exit(print(answers["raw"]))
decision = answers.get(" ".join(argv[split + 1 :]))
print(json.dumps({{"matchedRules": []}} | ({{"decision": decision}} if decision else {{}})))
"""


def _log_in_with(monkeypatch: pytest.MonkeyPatch, shell: str | None) -> None:
    """Make `shell` the account's login shell; None leaves the account out of the database."""

    def entry(uid: int) -> SimpleNamespace:
        if shell is None:
            raise KeyError(uid)
        return SimpleNamespace(pw_shell=shell)

    monkeypatch.setattr(pwd, "getpwuid", entry)


def _program(path: Path, body: str = "exit 0") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return path


class Codex:
    """The stand-in `codex`, the only program on PATH, and a Codex home and project for it."""

    def __init__(self, root: Path) -> None:
        self.programs = root / "programs"
        self.home = root / "codex-home"
        self.user_home = root / "user-home"
        self.project = root / "project"
        self.system = root / "system"  # stands for the folders of the rule's PATH
        for folder in (self.programs, self.home / "rules", self.project / ".codex/rules"):
            folder.mkdir(parents=True)
        _program(self.system / "python3")
        _program(self.system / "git")
        (self.programs / "codex").write_text(CODEX)
        (self.programs / "codex").chmod(0o755)
        self.answers({})

    def answers(self, decisions: dict[str, str]) -> None:
        (self.programs / "answers.json").write_text(json.dumps(decisions))

    def rules(self, name: str = "coven.rules", text: str = "# rules", *, of: str = "home") -> Path:
        folder = self.home / "rules" if of == "home" else self.project / ".codex/rules"
        (folder / name).write_text(text)
        return folder / name

    def calls(self) -> list[list[str]]:
        log = self.programs / "calls.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def report(self, coven: Path | None = COVEN) -> tuple[list[str], bool]:
        return store_rules.report(self.home, self.project, coven)


@pytest.fixture
def codex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Codex:
    fake = Codex(tmp_path)
    monkeypatch.setenv("PATH", str(fake.programs))
    monkeypatch.setenv("HOME", str(fake.user_home))
    monkeypatch.setattr(store_rules, "SEARCHED", str(fake.system))
    monkeypatch.delenv("TMPDIR", raising=False)
    # tmp_path is inside the real one, and the stand-in programs must be out of a session's reach.
    monkeypatch.setattr(store_rules, "TEMPORARY", (str(tmp_path / "tmp"),))
    # COVEN is only a name; the tests of what a coven starts put the real check back.
    monkeypatch.setattr(pinned, "starts_this_version", lambda _coven: True)
    fake.rules()
    return fake


def _pinned(*command: str, coven: Path = COVEN) -> str:
    """The one command line the rule is for, with `command` as coven's arguments."""
    return " ".join(("/usr/bin/env", PIN, str(coven), *command))


SAVE = _pinned("memory", "save", "x")


def _files(call: list[str]) -> list[str]:
    """The rules files of one `codex execpolicy check`."""
    return [file for flag, file in zip(call, call[1:], strict=False) if flag == "--rules"]


def _text(home: Path) -> list[str]:
    where = f"{home / 'rules/coven.rules'}; Codex reads it at its next start:"
    return [
        f"To let `coven memory save` and `coven memory sync` run without asking, put in {where}",
        *TEXT,
    ]


def test_the_rule_names_one_command_line_with_its_path() -> None:
    assert store_rules.rules_text(COVEN) == "\n".join(TEXT) + "\n"


def test_a_path_with_a_quote_stays_one_string() -> None:
    assert ', "/opt/a\\"b/coven", "memory", ' in store_rules.rules_text(Path('/opt/a"b/coven'))


def test_an_allowed_save_needs_no_asking(codex: Codex) -> None:
    codex.answers({SAVE: "allow"})

    assert codex.report() == (["Store writes: without asking"], False)


@pytest.mark.parametrize("decision", [None, "prompt", "forbidden"])
def test_a_save_that_is_not_allowed_comes_with_the_text(codex: Codex, decision: str | None) -> None:
    codex.answers({SAVE: decision} if decision else {})

    lines, failed = codex.report()

    assert lines == ["Store writes: Codex asks or refuses", *_text(codex.home)]
    assert not failed


@pytest.mark.parametrize(
    "command",
    [
        "coven memory save x",  # the two lines coven printed before the line was pinned
        "/nonexistent/coven memory save x",
        "coven approve x",
        _pinned("approve", "x"),
    ],
)
def test_rules_wider_than_the_two_commands_fail(codex: Codex, command: str) -> None:
    codex.answers({SAVE: "allow", command: "allow"})

    lines, failed = codex.report()

    assert lines == [WIDE, *_text(codex.home)]
    assert failed


@pytest.mark.parametrize("name", ["python3", "bash", "sh", "node"])
def test_an_allowed_interpreter_is_named(codex: Codex, name: str) -> None:
    codex.answers({SAVE: "allow", f"{name} x": "allow"})

    lines, failed = codex.report()

    assert lines == [
        "Store writes: without asking",
        f"a rule lets {name} run outside the sandbox in {codex.project}; "
        "the guard cannot see what a script does",
    ]
    assert not failed


def test_allowed_interpreters_are_named_together(codex: Codex) -> None:
    codex.answers({"python3 x": "allow", "node x": "allow"})

    assert codex.report()[0][-1].startswith("a rule lets python3, node run outside the sandbox")


@pytest.mark.parametrize(
    "coven",
    [None, "tmp/elsewhere/coven", "/scratch-tmp/coven"],
)
def test_a_coven_that_codex_could_change_gets_no_rule(
    codex: Codex, monkeypatch: pytest.MonkeyPatch, coven: str | None
) -> None:
    monkeypatch.setenv("TMPDIR", "/scratch-tmp")
    found = None if coven is None else codex.project.parent / coven
    codex.answers({SAVE: "allow"})

    lines, failed = codex.report(found)

    assert lines == [f"Store writes: no rule for {found or 'coven'}, which Codex could change"]
    assert not failed


def test_a_rule_that_lets_a_changeable_coven_out_fails(codex: Codex) -> None:
    coven = codex.project / "coven"
    codex.answers({_pinned("memory", "save", "x", coven=coven): "allow"})

    lines, failed = codex.report(coven)

    assert lines == [
        "Store writes: a rule lets a program that Codex can change run outside the sandbox: "
        f"{coven}"
    ]
    assert failed


def test_wide_rules_fail_when_coven_could_be_changed_too(codex: Codex) -> None:
    codex.answers({"coven approve x": "allow"})

    lines, failed = codex.report(codex.project / "coven")

    assert lines == [
        WIDE,
        f"Store writes: no rule for {codex.project}/coven, which Codex could change",
    ]
    assert failed


def test_a_coven_in_the_project_is_one_codex_could_change(
    codex: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_rules, "TEMPORARY", ())  # tmp_path is inside one of them
    coven = _program(codex.project / "bin/coven")

    assert codex.report(coven)[0] == [
        f"Store writes: no rule for {coven}, which Codex could change"
    ]


def test_a_link_in_the_project_is_one_codex_could_change(
    codex: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_rules, "TEMPORARY", ())
    link = codex.project / "coven"
    link.symlink_to(_program(codex.programs / "coven"))  # a session can point it elsewhere

    assert codex.report(link)[0] == [f"Store writes: no rule for {link}, which Codex could change"]


def test_a_link_into_the_project_is_a_coven_codex_could_change(
    codex: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The link itself must be outside every temporary folder, and tmp_path is inside one.
    monkeypatch.setattr(store_rules, "TEMPORARY", ())
    real = codex.project / "coven"
    real.write_text("")
    link = codex.programs / "coven"
    link.symlink_to(real)

    assert codex.report(link)[0] == [f"Store writes: no rule for {link}, which Codex could change"]


def test_the_home_folder_is_told_to_ask_from_a_project(
    codex: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_rules, "TEMPORARY", ())
    shim = _program(codex.user_home / ".local/bin/coven")

    lines, failed = store_rules.report(codex.home, codex.user_home, shim)

    assert lines[-1] == (
        f"Store writes: no rule for {shim}, which Codex could change; "
        "start Codex in a project folder, and run this check there"
    )
    assert failed  # it can also change coven's config, git's and the store


OLD_PYTHON = "the first python3 in {0} is not 3.12 or later, or there is none"


@pytest.mark.parametrize(
    ("python", "git", "why"),
    [
        (None, True, OLD_PYTHON),
        ("exit 1", True, OLD_PYTHON),  # too old
        ("exit 0", False, "no git in {0}"),
        (None, False, OLD_PYTHON + ", and there is no git there"),
    ],
)
def test_no_rule_is_printed_when_its_path_lacks_a_program(
    codex: Codex, python: str | None, git: bool, why: str
) -> None:
    (codex.system / "python3").unlink()
    if python is not None:
        _program(codex.system / "python3", python)
    if not git:
        (codex.system / "git").unlink()
    codex.answers({SAVE: "allow"})

    assert codex.report() == (
        [f"Store writes: {why.format(codex.system)}, so the rule would not run coven"],
        False,
    )


def test_a_real_python_passes_the_version_check(codex: Codex) -> None:
    (codex.system / "python3").unlink()
    (codex.system / "python3").symlink_to(sys.executable)
    codex.answers({SAVE: "allow"})

    assert codex.report() == (["Store writes: without asking"], False)


def test_the_programs_are_looked_for_where_the_rules_path_points() -> None:
    assert PIN == f"PATH={SEARCHED}"


def test_the_temporary_folder_of_the_sandbox_is_counted() -> None:
    assert TEMPORARY == ("/tmp",)


# The hook and the rule's line take `python3` and `git` from fixed folders, outside the sandbox.


def _open_program(program: Path) -> str:
    return (
        f"Outside the sandbox: a session can change {program}, which coven's memory hook and its "
        "two memory commands run there; move it to where no session writes, or start Codex in a "
        "folder that does not hold it"
    )


@pytest.mark.parametrize("ruled", [True, False], ids=["rule", "no rule"])
@pytest.mark.parametrize("name", ["python3", "git"])
def test_a_pinned_program_that_a_session_can_change_fails(
    codex: Codex, monkeypatch: pytest.MonkeyPatch, name: str, ruled: bool
) -> None:
    changeable = _program(codex.project / "bin" / name)
    (codex.system / name).unlink()
    monkeypatch.setattr(store_rules, "SEARCHED", f"{codex.system}:{changeable.parent}")
    codex.answers({SAVE: "allow"} if ruled else {})

    assert codex.report() == ([_open_program(changeable)], True)


def test_a_pinned_program_that_is_a_link_into_the_project_fails(codex: Codex) -> None:
    link = codex.system / "python3"
    link.unlink()
    link.symlink_to(_program(codex.project / "python3"))

    assert codex.report() == ([_open_program(link)], True)


@pytest.mark.parametrize("linked", ["file", "folder"])
def test_a_pinned_program_behind_a_link_in_the_project_fails(codex: Codex, linked: str) -> None:
    """A session can point the link in the middle elsewhere, though the chain ends out of reach."""
    outside = _program(codex.user_home / "real/python3")
    program = codex.system / "python3"
    program.unlink()
    if linked == "file":
        (codex.project / "py").symlink_to(outside)
        program.symlink_to(codex.project / "py")
    else:
        (codex.project / "m").symlink_to(outside.parent)
        program.symlink_to(codex.project / "m/python3")

    assert codex.report() == ([_open_program(program)], True)


def test_a_relative_link_is_followed_from_its_own_folder(codex: Codex) -> None:
    program = codex.system / "python3"
    program.unlink()
    (codex.project / "py").symlink_to(_program(codex.user_home / "real/python3"))
    program.symlink_to("../project/py")

    assert codex.report() == ([_open_program(program)], True)


def test_links_that_go_round_end(codex: Codex) -> None:
    (codex.system / "git").unlink()
    (codex.system / "git").symlink_to(codex.system / "other")
    (codex.system / "other").symlink_to(codex.system / "git")

    assert codex.report() == (
        [f"Store writes: no git in {codex.system}, so the rule would not run coven"],
        False,
    )


def test_a_pinned_program_that_a_session_can_plant_in_front_fails(
    codex: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    early = codex.project / "bin"
    monkeypatch.setattr(store_rules, "SEARCHED", f"{early}:{codex.system}")

    assert codex.report() == ([_open_program(early / "python3")], True)


def test_a_folder_behind_the_pinned_programs_does_no_harm(
    codex: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_rules, "SEARCHED", f"{codex.system}:{codex.project}/bin")
    codex.answers({SAVE: "allow"})

    assert codex.report() == (["Store writes: without asking"], False)


# Codex lets a session write the folders its config adds, too.


def _config(codex: Codex, text: str) -> Path:
    config = codex.home / "config.toml"
    config.write_text(text)
    return config


def _writable(codex: Codex, root: str | Path) -> None:
    _config(codex, f"[sandbox_workspace_write]\nwritable_roots = [{json.dumps(str(root))}]\n")


@pytest.mark.parametrize("root", ["{home}/tools", "~/tools", "../user-home/tools"])
def test_a_coven_in_an_extra_writable_folder_gets_no_rule(codex: Codex, root: str) -> None:
    coven = _program(codex.user_home / "tools/bin/coven")
    _writable(codex, root.format(home=codex.user_home))
    codex.answers({_pinned("memory", "save", "x", coven=coven): "allow"})

    assert codex.report(coven) == (
        [
            "Store writes: a rule lets a program that Codex can change run outside the sandbox: "
            f"{coven}"
        ],
        True,
    )


def test_a_clone_with_an_extra_writable_folder_in_it_gets_no_rule(
    codex: Codex, tmp_path: Path
) -> None:
    clone = tmp_path / "clone"
    shim = _shim_of(codex, clone)
    _writable(codex, clone / "src")

    what = f"the clone {clone} that {shim} starts"
    assert codex.report(shim)[0] == [f"Store writes: no rule for {what}, which Codex could change"]


def test_a_pinned_program_in_an_extra_writable_folder_fails(codex: Codex) -> None:
    _writable(codex, codex.system)

    assert codex.report() == ([_open_program(codex.system / "python3")], True)


def test_a_path_folder_that_the_config_makes_writable_is_a_problem(
    fish: Codex, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    tools = tmp_path / "tools"
    _search(monkeypatch, fish, tools)
    assert _problem(fish) is None

    _writable(fish, tools)

    assert _problem(fish) == _chosen(tools)


@pytest.mark.parametrize(
    "text", ["", "[sandbox_workspace_write]\nnetwork_access = true\n", 'model = "x"\n']
)
def test_a_config_without_extra_folders_changes_nothing(codex: Codex, text: str) -> None:
    _config(codex, text)
    codex.answers({SAVE: "allow"})

    assert codex.report() == (["Store writes: without asking"], False)


@pytest.mark.parametrize(
    "text",
    [
        "[sandbox_workspace_write\n",
        "sandbox_workspace_write = 1\n",
        '[sandbox_workspace_write]\nwritable_roots = "/opt"\n',
        "[sandbox_workspace_write]\nwritable_roots = [1]\n",
    ],
)
def test_a_config_that_cannot_be_read_is_said(codex: Codex, text: str) -> None:
    config = _config(codex, text)
    codex.answers({SAVE: "allow"})

    with pytest.raises(CovenError, match=f"writable_roots of {re.escape(str(config))}"):
        codex.report()


def test_a_config_that_is_a_folder_is_said(codex: Codex) -> None:
    (codex.home / "config.toml").mkdir()

    with pytest.raises(CovenError, match="Is a directory"):
        codex.report()


# More than programs decides what the line runs: configs, the plugin list and the store itself.


@pytest.fixture
def at_home(codex: Codex, monkeypatch: pytest.MonkeyPatch) -> Codex:
    """Every config in its default place under the user's home."""
    for name in ("XDG_CONFIG_HOME", "CLAUDE_CONFIG_DIR", "GIT_CONFIG_GLOBAL", "ZDOTDIR"):
        monkeypatch.delenv(name, raising=False)
    return codex


def _deciding(*places: Path) -> str:
    return (
        "Outside the sandbox: a session can change what decides which code coven's two memory "
        f"commands run there: {', '.join(map(str, places))}; keep it out of `writable_roots`, and "
        "start Codex in a folder that does not hold it"
    )


@pytest.mark.parametrize("ruled", [True, False], ids=["rule", "no rule"])
@pytest.mark.parametrize(
    ("root", "places"),
    [
        ("~/.config", [".config/coven/config.json", ".config/git/config"]),
        ("~/.config/coven", [".config/coven/config.json"]),
        ("~/.gitconfig", [".gitconfig"]),
        ("~/.claude", [".claude/plugins/installed_plugins.json"]),
        ("~/coven-memory", ["coven-memory"]),
        ("~/coven-memory/.git", ["coven-memory"]),
        ("~/.bash_profile", [".bash_profile"]),
        ("~/.zshenv", [".zshenv"]),
        ("~/.ssh", [".ssh/config"]),
    ],
)
def test_what_decides_what_the_line_runs_must_be_out_of_reach(
    at_home: Codex, tmp_path: Path, root: str, places: list[str], ruled: bool
) -> None:
    """None of these files exists: a session could create it."""
    shim = _shim_of(at_home, tmp_path / "clone")
    _writable(at_home, root)
    at_home.answers({_pinned("memory", "save", "x", coven=shim): "allow"} if ruled else {})

    line = _deciding(*(at_home.user_home / place for place in places))
    assert at_home.report(shim) == ([line], True)


@pytest.mark.parametrize(
    ("name", "value", "place"),
    [
        ("XDG_CONFIG_HOME", "{tools}", "{tools}/git/config"),
        ("GIT_CONFIG_GLOBAL", "{tools}/gitconfig", "{tools}/gitconfig"),
        ("CLAUDE_CONFIG_DIR", "{tools}", "{tools}/plugins/installed_plugins.json"),
        ("CLAUDE_CODE_PLUGIN_CACHE_DIR", "{tools}", "{tools}/installed_plugins.json"),
        ("ZDOTDIR", "{tools}", "{tools}/.zshenv, {tools}/.zprofile, {tools}/.zlogin"),
    ],
)
def test_a_variable_moves_the_files_that_decide(
    at_home: Codex, monkeypatch: pytest.MonkeyPatch, name: str, value: str, place: str
) -> None:
    tools = at_home.project / "tools"
    shim = _shim_of(at_home, Path("/opt/clone"))
    monkeypatch.setenv(name, value.format(tools=tools))

    assert at_home.report(shim) == ([_deciding(Path(place.format(tools=tools)))], True)


def test_git_reads_one_global_config_when_a_variable_names_it(
    at_home: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    _writable(at_home, "~/.gitconfig")
    at_home.answers({SAVE: "allow"})

    assert at_home.report() == (["Store writes: without asking"], False)


def test_the_store_that_covens_config_names_must_be_out_of_reach(at_home: Codex) -> None:
    config = at_home.user_home / ".config/coven/config.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"memory_path": str(at_home.project / "store")}))

    assert at_home.report() == ([_deciding(at_home.project / "store")], True)


def test_a_git_config_that_is_a_link_into_the_project_decides(at_home: Codex) -> None:
    link = at_home.user_home / ".gitconfig"
    link.parent.mkdir(parents=True)
    link.symlink_to(at_home.project / "gitconfig")

    assert at_home.report() == ([_deciding(link)], True)


@pytest.mark.parametrize("root", ["~/.claude", "~/.local/lib"])
def test_a_folder_that_decides_nothing_keeps_the_rule(at_home: Codex, root: str) -> None:
    """COVEN is no shim, so it reads no plugin list; no python of the line has a user site."""
    _writable(at_home, root)
    at_home.answers({SAVE: "allow"})

    assert at_home.report() == (["Store writes: without asking"], False)


def test_a_session_in_the_home_folder_gets_a_short_list(at_home: Codex) -> None:
    lines, failed = store_rules.report(at_home.home, at_home.user_home, COVEN)

    home = at_home.user_home
    first = f"{home}/.config/coven/config.json, {home}/coven-memory, {home}/.config/git/config"
    assert f" run there: {first} and " in lines[0]
    assert lines[0].endswith(" more; start Codex in a project folder, and run this check there")
    assert "writable_roots" not in lines[0]  # there may be none
    assert len(lines) == 1
    assert failed


def test_a_changeable_program_is_said_without_a_coven_too(codex: Codex) -> None:
    (codex.system / "git").unlink()
    (codex.system / "git").symlink_to(codex.project / "git")

    assert codex.report(None) == (
        [
            _open_program(codex.system / "git"),
            "Store writes: no rule for coven, which Codex could change",
        ],
        True,
    )


def test_every_rules_file_is_asked_about_in_codexs_order(codex: Codex) -> None:
    later = codex.rules("z.rules")
    project = codex.rules("a.rules", of="project")
    codex.rules("notes.txt")

    codex.report()

    every = [str(file) for file in (codex.home / "rules/coven.rules", later, project)]
    questions = [call for call in codex.calls() if call.count("--rules") > 1]
    assert questions
    for call in questions:
        assert call[:3] == ["execpolicy", "check", "--resolve-host-executables"]
        assert _files(call) == every


@pytest.mark.parametrize("repo", [True, False])
def test_project_rules_are_read_up_to_the_repos_root(
    codex: Codex, monkeypatch: pytest.MonkeyPatch, repo: bool
) -> None:
    if repo:
        (codex.project / ".git").mkdir()
    else:
        # A `.git` above the temporary folder is not the test's to remove.
        monkeypatch.setattr(store_rules, "ROOT_MARKER", ".test-repo")
    at_root = codex.rules("root.rules", of="project")
    inner = codex.project / "src/.codex/rules"
    inner.mkdir(parents=True)
    (inner / "inner.rules").write_text("# rules")

    store_rules.report(codex.home, codex.project / "src", COVEN)

    above = [str(at_root)] if repo else []  # outside a repo a parent is no part of the project
    home_rules = str(codex.home / "rules/coven.rules")
    fullest = max(codex.calls(), key=lambda call: call.count("--rules"))
    assert _files(fullest) == [home_rules, *above, str(inner / "inner.rules")]


def test_a_folder_that_is_the_codex_home_gives_each_file_once(codex: Codex) -> None:
    home = codex.project / ".codex"
    file = codex.rules(of="project")

    store_rules.report(home, codex.project, COVEN)

    assert {call.count(str(file)) for call in codex.calls()} == {1}


def test_without_rules_files_codex_is_not_asked(codex: Codex) -> None:
    (codex.home / "rules/coven.rules").unlink()

    lines, failed = codex.report()

    assert lines[0] == "Store writes: Codex asks or refuses"
    assert not failed
    assert not codex.calls()


def test_a_file_that_does_not_parse_is_named_and_fails(codex: Codex) -> None:
    broken = codex.rules("team.rules", "BROKEN", of="project")
    codex.answers({SAVE: "allow"})

    lines, failed = codex.report()

    assert lines == [
        f"Store writes: unknown, Codex cannot read {broken}: "
        f"Error: failed to parse policy at {broken}"
    ]
    assert failed


def test_an_answer_that_is_not_json_is_an_error(codex: Codex) -> None:
    (codex.programs / "answers.json").write_text('{"raw": "no rules here"}')

    with pytest.raises(CovenError, match="execpolicy check"):
        codex.report()


def test_a_codex_that_is_gone_is_an_error(codex: Codex) -> None:
    (codex.programs / "codex").unlink()

    with pytest.raises(CovenError, match="codex"):
        codex.report()


def test_coven_is_the_one_on_path_without_a_shim(codex: Codex) -> None:
    assert pinned.pinned_coven() is None

    on_path = _program(codex.programs / "coven")

    assert pinned.pinned_coven() == on_path


def test_the_shim_comes_before_the_coven_on_path(codex: Codex) -> None:
    _program(codex.programs / "coven")

    shim = _program(codex.user_home / ".local/bin/coven")

    assert pinned.pinned_coven() == shim


# Codex starts its hooks, and what a rule lets out, with the account's login shell when that is
# bash, zsh or sh, and else with the first `bash` on the PATH it was started with. Both run outside
# the sandbox, so a session that can choose that `bash` runs what it likes there, rule or no rule.
# A shell's startup files, and another reviewed hook, run programs there by name, so a session that
# can write a folder of PATH in front of `bash` gets out with any of those login shells too.


# A folder moved from first to second place is still before `bash`, so "not in front" is not enough.
ADVICE = (
    "start Codex from a terminal whose PATH has that folder after the first folder that holds "
    "`bash`, or not at all, and run this check in that same terminal"
)


def _chosen(where: str | Path) -> str:
    return (
        "Outside the sandbox: a session can choose the `bash` that starts Codex's hooks and allowed "
        f"commands, through {where} on PATH; " + ADVICE
    )


def _planted(where: str | Path) -> str:
    return (
        f"Outside the sandbox: a session can plant a program through {where} on PATH, and your "
        "shell's startup files, or another reviewed hook, run it there when they name it; " + ADVICE
    )


@pytest.fixture
def fish(codex: Codex, monkeypatch: pytest.MonkeyPatch) -> Codex:
    """A login shell that is not bash, and a project that alone can be written."""
    _log_in_with(monkeypatch, FISH)
    monkeypatch.setattr(store_rules, "TEMPORARY", ())  # tmp_path is inside one of them
    return codex


def _search(monkeypatch: pytest.MonkeyPatch, codex: Codex, *entries: str | Path) -> None:
    """PATH as `entries`, then the folder of the stand-in `codex`, which holds no bash."""
    monkeypatch.setenv("PATH", os.pathsep.join([*map(str, entries), str(codex.programs)]))


def _problem(codex: Codex) -> str | None:
    return store_rules.shell_problem(codex.home, codex.project)


@pytest.mark.parametrize(
    ("entry", "where"),
    [
        ("{project}/.venv/bin", "{project}/.venv/bin"),
        ("{project}/not-made-yet", "{project}/not-made-yet"),  # a session can make it
        ("", "the current folder (an empty PATH entry)"),
        ("tools", "the relative PATH entry tools"),
    ],
)
def test_a_path_folder_a_session_can_change_before_the_first_bash_is_a_problem(
    fish: Codex, monkeypatch: pytest.MonkeyPatch, entry: str, where: str
) -> None:
    (fish.project / ".venv/bin").mkdir(parents=True)
    _program(fish.system / "bash")
    _search(monkeypatch, fish, entry.format(project=fish.project), fish.system)

    assert _problem(fish) == _chosen(where.format(project=fish.project))


def test_a_temporary_folder_before_bash_is_a_problem(
    fish: Codex, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(store_rules, "TEMPORARY", (str(tmp_path / "scratch"),))
    _program(fish.system / "bash")
    _search(monkeypatch, fish, tmp_path / "scratch/bin", fish.system)

    assert _problem(fish) == _chosen(tmp_path / "scratch/bin")


def test_the_folder_that_holds_the_first_bash_counts(
    fish: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    _program(fish.project / "bin/bash")
    _search(monkeypatch, fish, fish.project / "bin")

    assert _problem(fish) == _chosen(fish.project / "bin")


def test_a_bash_linked_into_the_project_is_a_problem(
    fish: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    (fish.system / "bash").symlink_to(_program(fish.project / "bash"))
    _search(monkeypatch, fish, fish.system)

    assert _problem(fish) == _chosen(fish.system)


def test_a_folder_behind_the_first_bash_is_never_reached(
    fish: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    _program(fish.system / "bash")
    _search(monkeypatch, fish, fish.system, fish.project / "bin", "")

    assert _problem(fish) is None


def test_a_file_that_cannot_run_is_not_the_first_bash(
    fish: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    (fish.system / "bash").write_text("")
    _search(monkeypatch, fish, fish.system, fish.project / "bin")

    assert _problem(fish) == _chosen(fish.project / "bin")


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every folder")
def test_a_path_folder_that_cannot_be_read_is_passed_over(
    fish: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed = fish.system.parent / "closed"
    closed.mkdir()
    _program(fish.system / "bash")
    _search(monkeypatch, fish, closed, fish.system)
    closed.chmod(0)
    try:
        assert _problem(fish) is None
    finally:
        closed.chmod(0o755)


def test_without_a_bash_and_without_a_changeable_folder_there_is_no_problem(
    fish: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    _search(monkeypatch, fish, fish.system)

    assert _problem(fish) is None


def _log_in_as_taken(codex: Codex, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """A login shell that Codex uses as it is, in the folder of the system's `bash`."""
    _program(codex.system / "bash")
    _log_in_with(monkeypatch, str(_program(codex.system / name)))


@pytest.mark.parametrize("name", ["bash", "zsh", "sh"])
def test_a_session_folder_before_bash_is_a_problem_for_a_shell_taken_as_it_is(
    fish: Codex, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    _log_in_as_taken(fish, monkeypatch, name)
    _search(monkeypatch, fish, fish.project / "bin", fish.system)

    assert _problem(fish) == _planted(fish.project / "bin")


def test_an_empty_path_entry_is_a_problem_for_a_shell_taken_as_it_is(
    fish: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    _log_in_as_taken(fish, monkeypatch, "zsh")
    _search(monkeypatch, fish, "", fish.system)

    assert _problem(fish) == _planted("the current folder (an empty PATH entry)")


@pytest.mark.parametrize("name", ["bash", "zsh", "sh"])
def test_a_session_folder_behind_bash_is_no_problem_for_a_shell_taken_as_it_is(
    fish: Codex, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    _log_in_as_taken(fish, monkeypatch, name)
    _search(monkeypatch, fish, fish.system, fish.project / "bin")

    assert _problem(fish) is None


@pytest.mark.parametrize("name", ["bash", "zsh", "sh"])
def test_a_clean_path_is_no_problem_for_a_shell_taken_as_it_is(
    fish: Codex, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    _log_in_as_taken(fish, monkeypatch, name)
    _search(monkeypatch, fish, fish.system)

    assert _problem(fish) is None


@pytest.mark.parametrize("shell", ["/usr/bin/fish", "/usr/bin/nu", "/nonexistent/bin/bash", None])
def test_any_other_login_shell_leaves_the_bash_to_path(
    fish: Codex, monkeypatch: pytest.MonkeyPatch, shell: str | None
) -> None:
    _log_in_with(monkeypatch, shell)
    _search(monkeypatch, fish, fish.project / "bin")

    assert _problem(fish) == _chosen(fish.project / "bin")


@pytest.mark.parametrize("name", ["bash", "zsh", "sh"])
def test_a_login_shell_that_a_session_can_change_is_a_problem(
    fish: Codex, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    shell = _program(fish.project / name)
    _log_in_with(monkeypatch, str(shell))
    _search(monkeypatch, fish, fish.project / "bin")  # the shell's line comes first

    assert _problem(fish) == (
        f"Outside the sandbox: a session can change {shell}, the login shell that starts Codex's "
        "hooks and allowed commands; use a bash, zsh or sh login shell that no session can change"
    )


@pytest.mark.parametrize("taken", [True, False], ids=["login shell as is", "bash from PATH"])
def test_a_folder_of_the_home_folder_is_left_to_a_project_folder(
    fish: Codex, monkeypatch: pytest.MonkeyPatch, taken: bool
) -> None:
    """Codex started in the home folder can write all of it; started in a project folder it
    cannot."""
    _program(fish.system / "bash")
    if taken:
        _log_in_as_taken(fish, monkeypatch, "zsh")
    entry = fish.user_home / ".local/bin"
    _search(monkeypatch, fish, entry, fish.system)

    line = _planted(entry) if taken else _chosen(entry)

    assert (
        store_rules.shell_problem(fish.home, fish.user_home)
        == f"{line}; start Codex in a project folder, and run this check there"
    )


@pytest.mark.parametrize(
    ("entry", "where"),
    [("", "the current folder (an empty PATH entry)"), ("{scratch}/bin", "{scratch}/bin")],
)
def test_a_project_folder_is_not_offered_where_it_would_not_help(
    fish: Codex, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, entry: str, where: str
) -> None:
    scratch = tmp_path / "scratch"
    monkeypatch.setattr(store_rules, "TEMPORARY", (str(scratch),))
    _program(fish.system / "bash")
    _search(monkeypatch, fish, entry.format(scratch=scratch), fish.system)

    assert store_rules.shell_problem(fish.home, fish.user_home) == _chosen(
        where.format(scratch=scratch)
    )


# A shim written by `coven setup` in a clone starts that clone when no plugin is installed.


def _shim_of(codex: Codex, clone: Path) -> Path:
    """The shim `coven setup` run in `clone` writes, in the user's home."""
    shim = codex.user_home / ".local/bin/coven"
    shim.parent.mkdir(parents=True, exist_ok=True)
    shim.write_text(settings.shim_text(clone))
    return shim


@pytest.mark.parametrize(
    ("clone", "folder"),
    [
        ("project", "project"),  # the session is in the clone
        ("project", "project/src"),  # or in a folder of it
        ("project/vendor/coven", "project"),  # or the clone is in the session's folder
    ],
)
def test_a_clone_that_a_session_can_change_gets_no_rule(
    codex: Codex, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, clone: str, folder: str
) -> None:
    monkeypatch.setattr(store_rules, "TEMPORARY", ())  # tmp_path is inside one of them
    shim = _shim_of(codex, tmp_path / clone)
    (tmp_path / folder).mkdir(parents=True, exist_ok=True)

    lines, failed = store_rules.report(codex.home, tmp_path / folder, shim)

    what = f"the clone {tmp_path / clone} that {shim} starts"
    assert lines == [f"Store writes: no rule for {what}, which Codex could change"]
    assert not failed


def test_a_rule_that_lets_a_changeable_clone_run_fails(
    codex: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_rules, "TEMPORARY", ())
    shim = _shim_of(codex, codex.project)
    codex.answers({_pinned("memory", "save", "x", coven=shim): "allow"})

    assert codex.report(shim) == (
        [
            "Store writes: a rule lets a program that Codex can change run outside the sandbox: "
            f"the clone {codex.project} that {shim} starts"
        ],
        True,
    )


def test_a_clone_out_of_reach_keeps_the_rule(
    codex: Codex, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(store_rules, "TEMPORARY", ())
    shim = _shim_of(codex, tmp_path / "elsewhere/coven")
    codex.answers({_pinned("memory", "save", "x", coven=shim): "allow"})

    assert codex.report(shim) == (["Store writes: without asking"], False)


def test_a_coven_that_is_no_text_names_no_clone(
    codex: Codex, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_rules, "TEMPORARY", ())
    coven = codex.programs / "coven"
    coven.write_bytes(b"\x7fELF\x80")
    codex.answers({_pinned("memory", "save", "x", coven=coven): "allow"})

    assert codex.report(coven) == (["Store writes: without asking"], False)


# The line's `coven` need not be this version's: a shim starts the installed plugin, also when
# doctor runs from a clone. An older `bin/coven` may run what a session left in the project.


@pytest.fixture
def installed(codex: Codex, monkeypatch: pytest.MonkeyPatch) -> Codex:
    """The real check of what a coven starts, and a project that alone can be written."""
    monkeypatch.setattr(pinned, "starts_this_version", STARTS_THIS_VERSION)
    monkeypatch.setattr(store_rules, "TEMPORARY", ())
    return codex


def _coven_tree(root: Path, launcher: str | None = None) -> Path:
    """A plugin or clone at `root` with this version's `bin/coven`, or with `launcher` as it."""
    file = root / "bin/coven"
    file.parent.mkdir(parents=True)
    file.write_text((REPO / "bin/coven").read_text() if launcher is None else launcher)
    file.chmod(0o755)
    return file


def _install_plugin(root: Path) -> None:
    file = paths.installed_plugins_file()
    file.parent.mkdir(parents=True)
    file.write_text(json.dumps({"plugins": {"coven@coven": [{"installPath": str(root)}]}}))


def _other_version(codex: Codex, coven: Path, started: str) -> str:
    return (
        f"Store writes: no rule, {coven} starts {started}, not this version of coven, and that may "
        "run a project's files outside the sandbox; update it, for the plugin with `claude plugin "
        f"update coven@coven`, and until then keep a rule for it out of {codex.home}/rules/coven.rules"
    )


@pytest.mark.parametrize("ruled", [True, False], ids=["rule", "no rule"])
def test_a_shim_that_starts_an_older_plugin_gets_no_rule_and_fails(
    installed: Codex, tmp_path: Path, ruled: bool
) -> None:
    shim = _shim_of(installed, tmp_path / "clone")
    _coven_tree(tmp_path / "clone")
    older = _coven_tree(tmp_path / "plugin", "#!/bin/sh\n# older\n")
    _install_plugin(tmp_path / "plugin")
    if ruled:
        installed.answers({_pinned("memory", "save", "x", coven=shim): "allow"})

    assert installed.report(shim) == ([_other_version(installed, shim, str(older))], True)


@pytest.mark.parametrize("plugin", [True, False], ids=["plugin", "clone"])
def test_a_shim_that_starts_this_version_keeps_the_rule(
    installed: Codex, tmp_path: Path, plugin: bool
) -> None:
    shim = _shim_of(installed, tmp_path / "clone")
    _coven_tree(tmp_path / "clone", "#!/bin/sh\n# older\n" if plugin else None)
    if plugin:
        _coven_tree(tmp_path / "plugin")
        _install_plugin(tmp_path / "plugin")
    installed.answers({_pinned("memory", "save", "x", coven=shim): "allow"})

    assert installed.report(shim) == (["Store writes: without asking"], False)


def test_a_link_to_this_versions_coven_keeps_the_rule(installed: Codex, tmp_path: Path) -> None:
    link = tmp_path / "links/coven"
    link.parent.mkdir()
    link.symlink_to(_coven_tree(tmp_path / "clone"))
    installed.answers({_pinned("memory", "save", "x", coven=link): "allow"})

    assert installed.report(link) == (["Store writes: without asking"], False)


def test_a_coven_that_is_another_program_gets_no_rule_and_fails(
    installed: Codex, tmp_path: Path
) -> None:
    """Such as the one a wheel installs, whose python takes modules from PYTHONPATH."""
    coven = _program(tmp_path / "venv/bin/coven")

    assert installed.report(coven) == ([_other_version(installed, coven, str(coven))], True)


def test_a_coven_run_from_its_clone_gets_no_rule_for_a_session_in_a_folder_of_it(
    installed: Codex, tmp_path: Path
) -> None:
    coven = _coven_tree(tmp_path / "clone")
    source = tmp_path / "clone/src"
    source.mkdir()

    lines, failed = store_rules.report(installed.home, source, coven)

    what = f"the folder {tmp_path / 'clone'} that {coven} starts from"
    assert lines == [f"Store writes: no rule for {what}, which Codex could change"]
    assert not failed


def test_a_link_to_a_clone_gets_no_rule_for_a_session_in_a_folder_of_the_clone(
    installed: Codex, tmp_path: Path
) -> None:
    link = tmp_path / "links/coven"
    link.parent.mkdir()
    link.symlink_to(_coven_tree(tmp_path / "clone"))
    source = tmp_path / "clone/src"
    source.mkdir()

    lines, _ = store_rules.report(installed.home, source, link)

    what = f"the folder {tmp_path / 'clone'} that {link} starts from"
    assert lines == [f"Store writes: no rule for {what}, which Codex could change"]


def test_a_plugin_that_a_session_can_change_gets_no_rule(installed: Codex, tmp_path: Path) -> None:
    shim = _shim_of(installed, tmp_path / "clone")
    _coven_tree(installed.project / "plugin")
    _install_plugin(installed.project / "plugin")

    lines, _ = installed.report(shim)

    what = f"the folder {installed.project / 'plugin'} that {shim} starts from"
    assert lines == [f"Store writes: no rule for {what}, which Codex could change"]


def test_a_shim_that_starts_nothing_gets_no_rule_and_fails(installed: Codex) -> None:
    shim = installed.user_home / ".local/bin/coven"
    shim.parent.mkdir(parents=True)
    shim.write_text(settings.shim_text(None))

    assert installed.report(shim) == ([_other_version(installed, shim, "nothing")], True)


def test_an_older_coven_that_a_session_can_change_fails_too(installed: Codex) -> None:
    coven = _program(installed.project / "bin/coven")

    assert installed.report(coven) == (
        [
            f"Store writes: no rule for {coven}, which Codex could change",
            _other_version(installed, coven, str(coven)),
        ],
        True,
    )
