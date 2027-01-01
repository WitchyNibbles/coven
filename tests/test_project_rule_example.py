"""The sample rule in the project-standard skill works as written, in a made-up project."""

import re
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from support import REPO, load_module

GUIDE = REPO / "skills/project-standard/project-rule.md"
VIEW = "orders/views/create.py"
SERVICE = "integrations/services.py"
ADVICE = "Send HTTP via integrations.services.OrderClient so retries and timeouts are consistent."

Findings = Callable[[Mapping[str, str]], list[str]]


def sample() -> str:
    blocks: list[str] = re.findall(r"^```python\n(.*?)^```$", GUIDE.read_text(), re.M | re.S)
    assert len(blocks) == 1, "the guide holds the rule once"
    return blocks[0]


def write(project: Path, files: Mapping[str, str]) -> None:
    for name, text in files.items():
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


@pytest.fixture
def findings(tmp_path: Path) -> Findings:
    """What the rule says of a project made of the given files."""

    def judge(files: Mapping[str, str]) -> list[str]:
        write(tmp_path, {**files, "tests/test_imports.py": sample()})
        rule = load_module(tmp_path / "tests/test_imports.py", "rule")
        lines: list[str] = rule.findings()
        return lines

    return judge


@pytest.mark.parametrize(
    "line",
    [
        "import requests",
        "import requests as r",
        "import httpx, json",
        "import json, httpx as h",
        "import requests.adapters",
        "from httpx import Client",
        "from requests import get as fetch, post",
        "from requests.adapters import HTTPAdapter",
        "from httpx import *",
    ],
)
def test_a_direct_import_is_found_with_its_place_and_the_way_out(
    findings: Findings, line: str
) -> None:
    assert findings({VIEW: f'"""Orders."""\n\n{line}\n'}) == [f"ORD001 {VIEW}:3: {ADVICE}"]


def test_an_import_inside_a_function_is_found(findings: Findings) -> None:
    assert findings({VIEW: "def create():\n    import requests\n"}) == [
        f"ORD001 {VIEW}:2: {ADVICE}"
    ]


def test_every_bad_import_is_listed(findings: Findings) -> None:
    other = "orders/views/list.py"
    assert findings({VIEW: "import httpx\nimport requests\n", other: "import httpx\n"}) == [
        f"ORD001 {VIEW}:1: {ADVICE}",
        f"ORD001 {VIEW}:2: {ADVICE}",
        f"ORD001 {other}:1: {ADVICE}",
    ]


@pytest.mark.parametrize(
    "text",
    [
        "# import requests\n",
        'NOTE = """\nimport requests\n"""\n',
        "import requests_mock, httpx2\n",
        "from json import loads\n",
        "from . import requests\n",
        "from .requests import get\n",
        "from integrations.services import OrderClient\n",
        "",
    ],
)
def test_anything_else_passes(findings: Findings, text: str) -> None:
    assert findings({VIEW: text}) == []


def test_only_the_views_are_held(findings: Findings) -> None:
    files = {VIEW: "", SERVICE: "import requests\n", "orders/models.py": "import httpx\n"}
    assert findings(files) == []


def test_a_new_module_is_held_without_a_change_to_the_rule(findings: Findings) -> None:
    files = {VIEW: "", "orders/views/refunds/start.py": "import httpx\n"}
    assert findings(files) == [f"ORD001 orders/views/refunds/start.py:1: {ADVICE}"]


def test_the_views_may_be_one_file(findings: Findings) -> None:
    assert findings({"orders/views.py": "import httpx\n"}) == [
        f"ORD001 orders/views.py:1: {ADVICE}"
    ]


def test_a_file_that_does_not_parse_is_named(findings: Findings) -> None:
    with pytest.raises(SyntaxError) as caught:
        findings({VIEW: "import requests\ndef create(:\n"})
    assert caught.value.filename == VIEW
    assert caught.value.lineno == 2


def run_tests(project: Path) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", "."]
    return subprocess.run(
        [*command, "tests"], cwd=project, capture_output=True, text=True, timeout=60, check=False
    )


def test_the_projects_own_test_run_fails_then_passes_with_the_fix(tmp_path: Path) -> None:
    write(tmp_path, {"tests/test_imports.py": sample(), VIEW: "import requests\n"})
    before = run_tests(tmp_path)
    assert before.returncode == 1, before.stdout + before.stderr
    assert f"ORD001 {VIEW}:1: {ADVICE}" in before.stdout

    write(tmp_path, {VIEW: "from integrations.services import OrderClient\n"})
    after = run_tests(tmp_path)
    assert after.returncode == 0, after.stdout + after.stderr


def test_a_moved_folder_fails_instead_of_passing_unseen(tmp_path: Path) -> None:
    write(tmp_path, {"tests/test_imports.py": sample(), "shop/views/create.py": "import httpx\n"})
    result = run_tests(tmp_path)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "ORD001 covers no file" in result.stdout
