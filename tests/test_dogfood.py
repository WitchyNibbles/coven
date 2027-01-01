import re
import tomllib

import pytest
from support import REPO

from coven import claude_version
from coven.project import drift

STANDARD = REPO / "standard"
# The two workflow templates, and each job of theirs that checks code.
ONE_JOB = "coven-check.yml"
IN_PARTS = "coven-check-parts.yml"
TEMPLATES = (ONE_JOB, IN_PARTS)
CHECKING_JOBS = ((ONE_JOB, "check"), (IN_PARTS, "part"), (IN_PARTS, "check"))
# Every step that sets a job up for check.py, in order.
SETUP_STEPS = (
    "uses: astral-sh/setup-uv@",
    "uses: actions/setup-node@",
    "name: Install Claude Code",
    "name: Install locked dependencies",
)
# What a Python repo gets in `.coven/`, with the folder of `standard/` each file comes from.
INSTALLED = {
    "check.py": "",
    "check_mod.py": "",
    "check_parts.py": "",
    "check_python.py": "",
    "check_repo.py": "",
    "check_stages.py": "",
    "check_ts.py": "",
    "eslint.config.mjs": "typescript",
    "ruff.toml": "python",
    "tsconfig.base.json": "typescript",
}


def test_dogfood_coven_dir_matches_standard():
    installed = sorted(p.name for p in (REPO / ".coven").iterdir() if p.is_file())
    assert installed == sorted(INSTALLED)
    for name in installed:
        assert (REPO / ".coven" / name).read_bytes() == (
            STANDARD / INSTALLED[name] / name
        ).read_bytes(), name


def test_dogfood_workflow_is_the_standards_with_the_repos_own_number_of_parts():
    pyproject = tomllib.loads((REPO / "pyproject.toml").read_text())
    parts = pyproject["tool"]["coven"]["check-parts"]
    listed = ", ".join(str(part) for part in range(1, parts + 1))
    rendered = template(IN_PARTS).replace("@PART_LIST@", listed).replace("@PARTS@", str(parts))
    assert (REPO / ".github/workflows/coven-check.yml").read_text() == rendered


def test_dogfood_repo_has_no_drift():
    assert drift(REPO) == []


def test_dogfood_ruff_extends_the_installed_config():
    pyproject = tomllib.loads((REPO / "pyproject.toml").read_text())
    assert pyproject["tool"]["ruff"]["extend"] == ".coven/ruff.toml"


def template(name: str) -> str:
    return (STANDARD / "workflows" / name).read_text()


def workflow_jobs(name: str) -> dict[str, str]:
    """The text of each job of a template, by the job's id."""
    jobs = re.split(r"^  ([\w-]+):\n", template(name).split("\njobs:\n")[1], flags=re.MULTILINE)
    return dict(zip(jobs[1::2], jobs[2::2], strict=True))


def workflow_steps(name: str, job: str) -> list[str]:
    """The job's steps as text blocks, in order."""
    return re.split(r"^      - ", workflow_jobs(name)[job], flags=re.MULTILINE)[1:]


def step_with(name: str, job: str, text: str) -> str:
    """The one step of the job that holds `text`."""
    found = [step for step in workflow_steps(name, job) if text in step]
    assert len(found) == 1, (name, job, text)
    return found[0]


def setup_steps(name: str, job: str) -> list[str]:
    return [step_with(name, job, text) for text in SETUP_STEPS]


@pytest.mark.parametrize("name", TEMPLATES)
def test_workflow_template_runs_the_installed_check(name):
    run = step_with(name, "check", "name: Run the full check")
    assert '        run: python3 .coven/check.py full --base "$BASE"' in run


@pytest.mark.parametrize(("name", "job"), CHECKING_JOBS)
def test_workflow_installs_the_locked_dependencies_with_the_installed_check(name, job):
    install = step_with(name, job, "name: Install locked dependencies")
    assert "        run: python3 .coven/check.py install\n" in install


@pytest.mark.parametrize(("name", "job"), [*CHECKING_JOBS, (IN_PARTS, "tested")])
def test_workflow_checks_out_the_whole_history(name, job):
    # The check looks for the base commit, a repo's tests may read the history, and the look-up of a
    # tested run reads the parents of a merge.
    assert "          fetch-depth: 0\n" in step_with(name, job, "actions/checkout@")


@pytest.mark.parametrize(
    ("name", "job", "step"),
    [
        (ONE_JOB, "check", "name: Run the full check"),
        (IN_PARTS, "part", "name: Run this part of the Python tests"),
        (IN_PARTS, "check", "name: Run the full check"),
    ],
)
def test_workflow_takes_the_stage_limit_from_a_repository_variable(name, job, step):
    # An unset variable reads as an empty string, and check.py keeps its default for that.
    assert (
        "          COVEN_CHECK_STAGE_TIMEOUT: ${{ vars.COVEN_CHECK_STAGE_TIMEOUT }}\n"
        in step_with(name, job, step)
    )


MOD_MANIFEST = "hashFiles('**/.claude-plugin/plugin.json') != ''"


@pytest.mark.parametrize(("name", "job"), CHECKING_JOBS)
def test_workflow_installs_claude_code_at_the_tested_version_when_a_mod_exists(name, job):
    pinned = re.escape(claude_version.dotted(claude_version.LAST_TESTED))
    env = rf'^    env:\n      CLAUDE_CODE_VERSION: "{pinned}"$'
    assert re.search(env, workflow_jobs(name)[job], re.MULTILINE)
    install = step_with(name, job, "name: Install Claude Code")
    assert f"if: {MOD_MANIFEST}" in install
    assert 'npm install -g "@anthropic-ai/claude-code@$CLAUDE_CODE_VERSION"' in install


@pytest.mark.parametrize(("name", "job"), CHECKING_JOBS)
def test_workflow_sets_a_job_up_in_order_and_before_it_checks(name, job):
    steps = workflow_steps(name, job)
    places = [steps.index(step) for step in setup_steps(name, job)]
    checks = next(i for i, step in enumerate(steps) if re.search(r"check\.py (full|part) ", step))
    assert [*places, checks] == sorted([*places, checks])


@pytest.mark.parametrize(("name", "job"), CHECKING_JOBS)
def test_workflow_sets_node_up_for_a_package_or_a_plugin_manifest(name, job):
    assert (
        "hashFiles('**/package.json') != '' || hashFiles('**/.claude-plugin/plugin.json') != ''"
        in step_with(name, job, "actions/setup-node@")
    )


@pytest.mark.parametrize("name", TEMPLATES)
def test_every_action_is_pinned_by_its_full_commit(name):
    used = re.findall(r"^ +(?:- )?uses: (.*)$", template(name), re.MULTILINE)
    assert used
    for action in used:
        assert re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+", action), action


@pytest.mark.parametrize("name", TEMPLATES)
def test_no_script_holds_a_workflow_expression(name):
    steps = [step for job in workflow_jobs(name) for step in workflow_steps(name, job)]
    # A step's text starts after its "- ", so a `run` that is its first key starts the text. What
    # follows `run` is the script: it is the last key of each step.
    parts = [re.split(r"^ *run:", step, maxsplit=1, flags=re.MULTILINE) for step in steps]
    scripts = [found[1] for found in parts if len(found) == 2]
    assert scripts
    for script in scripts:
        assert "${{" not in script


def test_the_parts_and_their_join_hand_over_one_folder_each():
    run = step_with(IN_PARTS, "part", "name: Run this part of the Python tests")
    assert "          PART: ${{ matrix.part }}\n" in run
    assert 'check.py part "$PART/@PARTS@" --out "$RUNNER_TEMP/coven-part"\n' in run
    upload = step_with(IN_PARTS, "part", "actions/upload-artifact@")
    assert "          name: coven-part-${{ matrix.part }}\n" in upload
    assert "          path: ${{ runner.temp }}/coven-part\n" in upload
    assert "          if-no-files-found: error\n" in upload
    assert "          overwrite: true\n" in upload  # a part that is run again replaces its first
    assert "          retention-days: 1\n" in upload
    download = step_with(IN_PARTS, "check", "actions/download-artifact@")
    assert "          pattern: coven-part-*\n" in download
    assert "          path: ${{ runner.temp }}/coven-parts\n" in download
    join = step_with(IN_PARTS, "check", "name: Run the full check")
    assert '--parts @PARTS@ --from "$RUNNER_TEMP/coven-parts"\n' in join
