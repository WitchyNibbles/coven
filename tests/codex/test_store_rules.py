"""What Codex's rules let a session write without asking. `codex` is a script: no Codex runs."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from coven.codex import store_rules
from coven.errors import CovenError

COVEN = Path("/opt/coven/bin/coven")
SAVE = "coven memory save x"
WIDE = "Store writes: the rules let more than coven's two memory commands out of the sandbox"
TEXT = [
    'host_executable(name = "coven", paths = ["/opt/coven/bin/coven"])',
    'prefix_rule(pattern = ["coven", "memory", ["save", "sync"]], decision = "allow")',
]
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


class Codex:
    """The stand-in `codex`, the only program on PATH, and a Codex home and project for it."""

    def __init__(self, root: Path) -> None:
        self.programs = root / "programs"
        self.home = root / "codex-home"
        self.project = root / "project"
        for folder in (self.programs, self.home / "rules", self.project / ".codex/rules"):
            folder.mkdir(parents=True)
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
    monkeypatch.delenv("TMPDIR", raising=False)
    fake.rules()
    return fake


def _text(home: Path) -> list[str]:
    where = f"{home / 'rules/coven.rules'}; Codex reads it at its next start:"
    return [
        f"To let `coven memory save` and `coven memory sync` run without asking, put in {where}",
        *TEXT,
    ]


def test_the_rules_text_pins_coven_to_its_path() -> None:
    assert store_rules.rules_text(COVEN) == "\n".join(TEXT) + "\n"


def test_a_path_with_a_quote_stays_one_string() -> None:
    assert '["/opt/a\\"b/coven"]' in store_rules.rules_text(Path('/opt/a"b/coven'))


def test_an_allowed_save_needs_no_asking(codex: Codex) -> None:
    codex.answers({SAVE: "allow"})

    assert codex.report() == (["Store writes: without asking"], False)


@pytest.mark.parametrize("decision", [None, "prompt", "forbidden"])
def test_a_save_that_is_not_allowed_comes_with_the_text(codex: Codex, decision: str | None) -> None:
    codex.answers({SAVE: decision} if decision else {})

    lines, failed = codex.report()

    assert lines == ["Store writes: Codex asks or refuses", *_text(codex.home)]
    assert not failed


@pytest.mark.parametrize("command", [f"/nonexistent/{SAVE}", "coven approve x"])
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
    [None, "project/bin/coven", "/tmp/elsewhere/coven", "/scratch-tmp/coven"],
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


def test_wide_rules_fail_when_coven_could_be_changed_too(codex: Codex) -> None:
    codex.answers({"coven approve x": "allow"})

    lines, failed = codex.report(codex.project / "coven")

    assert lines == [
        WIDE,
        f"Store writes: no rule for {codex.project}/coven, which Codex could change",
    ]
    assert failed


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


def test_every_rules_file_is_asked_about_in_codexs_order(codex: Codex) -> None:
    later = codex.rules("z.rules")
    project = codex.rules("a.rules", of="project")
    codex.rules("notes.txt")

    codex.report()

    every = [codex.home / "rules/coven.rules", later, project]
    assert codex.calls()[-1] == [
        "execpolicy",
        "check",
        "--resolve-host-executables",
        *(part for file in every for part in ("--rules", str(file))),
        "--",
        "node",
        "x",
    ]


def test_a_folder_that_is_the_codex_home_gives_each_file_once(codex: Codex) -> None:
    home = codex.project / ".codex"
    file = codex.rules(of="project")

    store_rules.report(home, codex.project, COVEN)

    assert codex.calls()[-1].count(str(file)) == 1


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


def test_coven_is_the_one_on_path(codex: Codex) -> None:
    assert store_rules.installed_coven() is None

    (codex.programs / "coven").write_text("#!/bin/sh\n")
    (codex.programs / "coven").chmod(0o755)

    assert store_rules.installed_coven() == codex.programs / "coven"
