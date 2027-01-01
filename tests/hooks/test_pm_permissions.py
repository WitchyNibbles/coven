import contextlib
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from isolation import require_scratch_home
from path_spellings import spellings
from refusal_kinds import ACTION, FORM, assert_a_kind_is_printed, assert_one_kind
from support import cpu_clock, load_module

SCRIPT = Path(__file__).resolve().parents[2] / "hooks" / "pm_permissions.py"
ROLE = "COVEN_SESSION_ROLE"
PREFIX = "coven pm-permissions:"
DENIED = "a PM may not run this. Send it to the GM as a QUESTION or a PROD-STEP and carry on."
BRANCHES = ("main", "pre", "staging", "feature")
ORIGIN_URL = "https://example.test/acme/app.git"
# Patient limits for the in-process tests: the shipped ones (3 s per git call, 10 s in all) would
# deny a push on a loaded machine. A test of a limit sets its own.
PATIENT_SECONDS = 30.0


def load():
    """Import the script by path, as the hooks load each other (they are not a package)."""
    return load_module(SCRIPT, "coven_pm_permissions")


pm = load()


@pytest.fixture(autouse=True)
def patient_hook(monkeypatch):
    monkeypatch.setattr(pm, "GIT_TIMEOUT", PATIENT_SECONDS)
    monkeypatch.setattr(pm, "DEADLINE", PATIENT_SECONDS)


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items() if k != ROLE and not k.startswith("GIT_")}
    return {**env, **extra}


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        capture_output=True,
        text=True,
        check=True,
        env=clean_env(),
    )


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch):
    """No GIT_* variables (a pre-commit run sets some); the conftest already moved HOME and the
    XDG folders, so the only user git config is the tests' own `~/.gitconfig` in the scratch home,
    which keeps git's background maintenance off."""
    for name in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(name)


def make_repo(base):
    """A clone on branch feature (tracking origin/feature); origin has main, pre, staging."""
    origin = base / "origin.git"
    subprocess.run(
        ["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True, env=clean_env()
    )
    work = base / "work"
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True, env=clean_env())
    git(work, "commit", "-q", "--allow-empty", "-m", "first")
    git(work, "remote", "add", "origin", str(origin))
    for branch in BRANCHES[1:]:
        git(work, "branch", branch)
    for branch in BRANCHES:
        git(work, "push", "-q", "-u", "origin", branch)
    git(work, "checkout", "-q", "feature")
    # The hook only reads the URL (it refuses a path or a program), and nothing is sent: the refs
    # the pushes above recorded stay, and the URL is one it accepts.
    git(work, "remote", "set-url", "origin", ORIGIN_URL)
    return work


def add_remote(repo, name):
    """A remote `name` with a URL the hook accepts (nothing is sent to it)."""
    git(repo, "remote", "add", name, f"https://example.test/acme/{name}.git")


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path)


def request(command, cwd, tool="Bash"):
    tool_input = {"command": command} if tool == "Bash" else {}
    return {"tool_name": tool, "tool_input": tool_input, "cwd": str(cwd)}


def ask(payload, role="pm", argv=()):
    """(exit code, stdout) of main() on a payload (a dict, or a raw string for bad input)."""
    stdin = io.StringIO(payload if isinstance(payload, str) else json.dumps(payload))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = pm.main(list(argv), stdin, {ROLE: role})
    if '"deny"' in out.getvalue():
        answer = json.loads(out.getvalue().splitlines()[0])["hookSpecificOutput"]["decision"]
        assert_one_kind(answer["message"])
    return code, out.getvalue()


def verdict(command, cwd, tool="Bash"):
    """The decision object a PM session gets for a Bash command (or another tool)."""
    code, out = ask(request(command, cwd, tool))
    assert code == 0
    decision = json.loads(out)["hookSpecificOutput"]["decision"]
    assert decision["behavior"] in ("allow", "deny")
    return decision


def denied(command, cwd, tool="Bash"):
    decision = verdict(command, cwd, tool)
    assert decision["behavior"] == "deny", command
    assert decision["message"].startswith(PREFIX)
    return decision["message"]


def test_script_is_installed_as_pm_permissions():
    assert SCRIPT.is_file()


@pytest.mark.parametrize("role", [None, "", "gm", "PM", "pm "], ids=repr)
@pytest.mark.parametrize("what", ["push-main", "edit"])
def test_other_sessions_get_the_normal_prompt(repo, role, what):
    payload = (
        request("git push origin main", repo) if what == "push-main" else request("", repo, "Edit")
    )
    stdin = io.StringIO(json.dumps(payload))
    out = io.StringIO()
    environ = {} if role is None else {ROLE: role}
    with contextlib.redirect_stdout(out):
        assert pm.main([], stdin, environ) == 0
    assert out.getvalue() == ""


def test_a_damaged_hook_support_denies_a_pm_permission_request(repo, monkeypatch):
    monkeypatch.setattr(pm, "SUPPORT_ERROR", "ModuleNotFoundError")
    code, out = ask(request("git status", repo))
    decision = json.loads(out)["hookSpecificOutput"]["decision"]
    assert code == 0
    assert decision["behavior"] == "deny"
    assert decision["message"].startswith(PREFIX)
    assert "hook files are damaged: ModuleNotFoundError" in decision["message"]
    assert "Reinstall" in decision["message"]


def test_a_damaged_hook_support_blocks_a_pm_guard_call_on_stderr(repo, monkeypatch, capsys):
    monkeypatch.setattr(pm, "SUPPORT_ERROR", "ModuleNotFoundError")
    code, out = ask(request("git status", repo), argv=[pm.GUARD_ARG])
    captured = capsys.readouterr()
    assert (code, out, captured.out) == (2, "", "")
    assert captured.err.startswith(PREFIX)
    assert "hook files are damaged" in captured.err


def test_a_damaged_hook_support_leaves_other_sessions_alone(repo, monkeypatch):
    monkeypatch.setattr(pm, "SUPPORT_ERROR", "ModuleNotFoundError")
    code, out = ask(request("git status", repo), role="gm")
    assert (code, out) == (0, "")


APPROVED = [
    "git push -u origin feature",
    "git push -q -u origin feature",
    "git push -uq origin feature",
    "git push --set-upstream --quiet --progress --verbose origin feature",
    "git push --dry-run --porcelain origin feature",
    "git push -n origin feature",
    "git push -- origin feature",
    "git --no-pager push origin feature",
    "git push origin feature:feature",
    "git push origin HEAD",
    "git push origin @",
    "git push origin HEAD:feature",
    "git push",
    "git push origin",
    "git push origin refs/heads/feature:refs/heads/feature",
    "git push origin refs/heads/feature",
    "cd {repo} && git push -u origin feature",
    "(cd {repo} && git push origin feature)",
    "(git push origin feature)",
    "cd {repo}; git push origin feature",
    "git push origin feature && git push origin feature",
]


@pytest.mark.parametrize("command", APPROVED)
def test_a_plain_feature_push_is_approved(repo, command):
    assert verdict(fill(command, repo), repo) == {"behavior": "allow"}


def test_git_dash_c_directory_is_resolved_against_the_cwd(repo):
    elsewhere = repo.parent
    assert verdict(f"git -C {repo} push origin feature", elsewhere) == {"behavior": "allow"}
    assert verdict(f"git -C {repo.name} push origin feature", elsewhere) == {"behavior": "allow"}
    assert verdict(f"git -C {elsewhere} -C {repo.name} push origin feature", Path("/")) == {
        "behavior": "allow"
    }


def test_a_push_in_a_directory_that_is_not_a_repo_is_refused(repo, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    denied("git push origin feature", plain)
    denied(f"git -C {plain} push origin feature", repo)
    denied(f"git -C {tmp_path / 'missing'} push origin feature", repo)


def test_a_cd_that_may_fail_leaves_the_old_directory_a_candidate(repo):
    # `cd` fails and `;` carries on: the push then runs in the cwd, which is not a repo.
    denied(f"cd {repo}; git push origin feature", repo.parent)


@pytest.mark.parametrize("branch", ["main", "pre", "staging", "master", "MAIN", "Staging"])
def test_a_push_to_a_protected_branch_is_refused(repo, branch):
    message = denied(f"git push origin {branch}", repo)
    assert f"pushing to {branch} (protected: main, master, pre, staging, " in message


@pytest.mark.parametrize(
    "command",
    [
        "git push origin feature:main",
        "git push origin HEAD:refs/heads/pre",
        "git push origin HEAD:main",
        "git push origin feature:refs/heads/Staging",
        "git push -u origin feature main",
    ],
)
def test_a_refspec_with_a_protected_destination_is_refused(repo, command):
    assert "protected" in denied(command, repo)


def test_a_bare_push_on_a_protected_branch_is_refused(repo):
    git(repo, "checkout", "-q", "main")
    assert "pushing to main" in denied("git push", repo)
    assert "pushing to main" in denied("git push origin", repo)


def test_head_resolves_to_the_current_branch(repo):
    git(repo, "checkout", "-q", "staging")
    assert "pushing to staging" in denied("git push origin HEAD", repo)
    assert "pushing to staging" in denied("git push origin @", repo)


def test_a_branch_whose_upstream_is_main_is_refused(repo):
    git(repo, "checkout", "-q", "-b", "topic", "--track", "origin/main")
    assert "pushing to main" in denied("git push", repo)
    assert "pushing to main" in denied("git push origin", repo)


def test_an_upstream_outside_refs_heads_is_refused(repo):
    git(repo, "config", "branch.feature.merge", "refs/tags/v1")
    denied("git push", repo)


FORCES = [
    "--force",
    "-f",
    "-uf",
    "-fu",
    "--force-with-lease",
    "--force-with-lease=feature",
    "--force-if-includes",
]


@pytest.mark.parametrize("option", FORCES)
def test_a_force_option_is_refused(repo, option):
    assert "a force push" in denied(f"git push {option} origin feature", repo)


@pytest.mark.parametrize("refspec", ["+feature", "+feature:feature", "+HEAD"])
def test_a_plus_refspec_is_a_force_push(repo, refspec):
    assert "a force push" in denied(f"git push origin {refspec}", repo)


@pytest.mark.parametrize(
    ("command", "named"),
    [
        ("git push --delete origin feature", "--delete"),
        ("git push --mirror origin", "--mirror"),
        ("git push --all origin", "--all"),
        ("git push --tags origin", "--tags"),
        ("git push --no-verify origin feature", "--no-verify"),
        ("git push -o x origin feature", "-o"),
        ("git push --receive-pack=x origin feature", "--receive-pack=x"),
        ("git push --repo=x feature", "--repo=x"),
        ("git push --follow-tags origin feature", "--follow-tags"),
        ("git push --prune origin feature", "--prune"),
        ("git push --set-upstream-to origin feature", "--set-upstream-to"),
    ],
)
def test_other_push_options_are_refused_by_name(repo, command, named):
    assert f"git push option {named} is not approved automatically" in denied(command, repo)


@pytest.mark.parametrize(
    "command",
    [
        "git push origin :feature",
        "git -c push.default=matching push",
        "git --git-dir=x push origin feature",
        "git -Cx push origin feature",
        "git push origin feature:",
        "git push origin a:b:c",
        "git push origin feature:HEAD",
        "git push origin feature:@",
        "git push origin feature:refs/tags/v1",
        "git push origin feature:tags/v1",
        "git push origin feature:heads/main",
        "git push origin feature:remotes/origin/x",
        "git push origin refs/tags/v1",
        "git push origin v1",
        "git push origin nobranch",
        "git push https://example.com/x.git feature",
        "git push ../origin.git feature",
        "git push . feature",
        "git push upstream feature",
        "git",
        "git -C",
    ],
)
def test_pushes_that_cannot_be_checked_are_refused(repo, command):
    git(repo, "tag", "v1")
    denied(command, repo)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("remote.origin.push", "refs/heads/feature:refs/heads/feature"),
        ("remote.origin.mirror", "true"),
        ("push.default", "matching"),
        ("push.default", "nothing"),
    ],
)
def test_configuration_that_pushes_more_than_the_command_says_is_refused(repo, key, value):
    git(repo, "config", key, value)
    denied("git push origin feature" if key.startswith("remote") else "git push", repo)


WIDENING_CONFIGURATION = [
    ("push.followTags", "true"),
    ("push.followtags", "yes"),
    ("push.recurseSubmodules", "on-demand"),
    ("push.recurseSubmodules", "check"),
    ("submodule.recurse", "true"),
    ("push.pushOption", "ci.skip"),
    ("remote.origin.receivepack", "/bin/x"),
    ("remote.origin.pushurl", "/tmp/elsewhere.git"),
    ("remote.origin.PUSHURL", "/tmp/elsewhere.git"),
    ("remote.origin.vcs", "hg"),
    ("url.https://example.com/.pushInsteadOf", "/"),
    ("url.https://example.com/.insteadOf", "/"),
]


@pytest.mark.parametrize(("key", "value"), WIDENING_CONFIGURATION)
@pytest.mark.parametrize("command", ["git push origin feature", "git push"])
def test_configuration_that_redirects_or_widens_a_push_is_refused(repo, key, value, command):
    git(repo, "config", key, value)
    denied(command, repo)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("push.followTags", "false"),
        ("push.followTags", "no"),
        ("push.recurseSubmodules", "no"),
        ("push.recurseSubmodules", "false"),
        ("submodule.recurse", "false"),
        ("submodule.recurse", "no"),
    ],
)
def test_configuration_that_switches_a_widening_feature_off_is_accepted(repo, key, value):
    git(repo, "config", key, value)
    assert verdict("git push origin feature", repo) == {"behavior": "allow"}


def test_a_bare_push_goes_to_the_branch_push_remote(repo, tmp_path):
    add_remote(repo, "backup")
    git(repo, "config", "branch.feature.pushRemote", "backup")
    assert verdict("git push", repo) == {"behavior": "allow"}
    git(repo, "config", "branch.feature.pushRemote", str(tmp_path / "elsewhere.git"))
    assert "is not a configured remote" in denied("git push", repo)


def test_a_bare_push_goes_to_the_push_default_remote(repo, tmp_path):
    add_remote(repo, "backup")
    git(repo, "config", "remote.pushDefault", "backup")
    assert verdict("git push", repo) == {"behavior": "allow"}
    git(repo, "config", "remote.pushDefault", str(tmp_path / "elsewhere.git"))
    assert "is not a configured remote" in denied("git push", repo)


def test_a_branch_push_remote_wins_over_the_push_default(repo, tmp_path):
    git(repo, "config", "remote.pushDefault", str(tmp_path / "elsewhere.git"))
    git(repo, "config", "branch.feature.pushRemote", "origin")
    assert verdict("git push", repo) == {"behavior": "allow"}


def test_a_bare_push_goes_to_the_branch_remote(repo, tmp_path):
    git(repo, "config", "branch.feature.remote", str(tmp_path / "elsewhere.git"))
    denied("git push", repo)
    denied("git push -u", repo)


def test_a_bare_push_with_no_configured_remote_name_is_refused(repo):
    git(repo, "remote", "remove", "origin")
    denied("git push", repo)


@pytest.mark.parametrize("value", ["simple", "current", "upstream", "tracking"])
def test_a_safe_push_default_is_accepted(repo, value):
    git(repo, "config", "push.default", value)
    assert verdict("git push", repo) == {"behavior": "allow"}


def test_a_detached_head_is_refused(repo):
    git(repo, "checkout", "-q", "--detach")
    denied("git push", repo)
    denied("git push origin HEAD", repo)


def test_a_tag_name_as_refspec_is_refused(repo):
    git(repo, "tag", "release")
    denied("git push origin release", repo)


@pytest.mark.parametrize(
    "command",
    [
        "git push origin feature && git push origin main",
        "git push origin feature; git push origin pre",
        "git push origin feature || git push origin staging",
        "cd /tmp && git push origin main",
        "git push origin main && git push origin feature",
    ],
)
def test_every_push_of_a_compound_command_is_checked(repo, command):
    assert "protected" in denied(command, repo)


@pytest.mark.parametrize(
    "command",
    [
        "git add . && git push origin feature",
        "git add . && git commit -m x && git push",
        "git push origin feature | cat",
        "git push origin feature |& cat",
        "git push origin feature &",
        "git push origin feature & git push origin main",
        "git push origin feature\ngit push origin main",
        "git push origin feature\rgit push origin pre",
        "git push origin $(echo main)",
        "git push origin `echo main`",
        "git push origin $BRANCH",
        "git push origin 'main'",
        'git push origin "main"',
        "git push origin ma\\in",
        "git push origin feature # main",
        "git push origin feature > out",
        "git push origin feature < in",
        "git push origin {main,feature}",
        "git push origin mai*",
        "git push origin mai?",
        "git push origin [m]ain",
        "GIT_DIR=x git push origin feature",
        "env git push origin feature",
        "timeout 9 git push origin feature",
        "! git push origin feature",
        "/usr/bin/git push origin feature",
        "sudo git push origin feature",
        "echo hi; git push origin feature",
        "&& git push origin feature",
        "git push origin feature &&",
        "git push origin feature ;;",
        "git push origin feature;",
        "git push origin feature ;& git push origin pre",
        "( && git push origin feature)",
        "cd",
        "cd -",
        "cd -P /tmp && git push origin feature",
        "cd a b && git push origin feature",
        "pushd /tmp && git push origin feature",
        "popd && git push origin feature",
        "if true; then git push origin feature; fi",
        "bash -c git push origin feature",
        "git push origin feature\x00",
    ],
)
def test_a_command_that_is_more_than_plain_pushes_is_refused(repo, command):
    denied(command, repo)


# Control characters other than tab, and the Unicode spaces: not word breaks for the shell or
# shlex, but \S-style regexes would take them for one.
ODD_SPACES = ["\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x1f", "\x7f", "\x85", "\xa0"]
ODD_SPACES += ["\u1680", "\u2003", "\u2028", "\u2029", "\u202f", "\u205f", "\u3000"]
FORBIDDEN_CHARACTERS = list("$`\\\"'#{}*?[]<>") + ["\n", "\r", "\x00", *ODD_SPACES]
# Approved when {c} is empty: the only reason to refuse the others is the character itself.
FORBIDDEN_TEMPLATE = "git push origin feature:fe{c}ature2"


@pytest.mark.parametrize("char", FORBIDDEN_CHARACTERS, ids=repr)
def test_each_forbidden_character_alone_refuses_an_otherwise_approved_push(repo, char):
    assert verdict(FORBIDDEN_TEMPLATE.format(c=""), repo) == {"behavior": "allow"}
    message = denied(FORBIDDEN_TEMPLATE.format(c=char), repo)
    assert f"{char!r} is not allowed in an automatically approved command" in message


@pytest.mark.parametrize("space", ODD_SPACES, ids=repr)
@pytest.mark.parametrize(
    "template",
    [
        "git log a{s}2>&1{s}b",
        "git log a{s}2>&1{s}out",
        "git status --porcelain=v2{s}2>&1{s}out",
        "cd .{s}2>&1{s}out && git log",
        "git log{s}2>&1",
        "git push origin feature{s}2>&1",
        "git log 2>&1{s}| tail",
    ],
)
def test_2_to_1_between_odd_spaces_is_not_a_redirect_to_merge(repo, template, space):
    # The shell reads `a<VT>2>&1<VT>out` as one word or a redirect to a file, never as `2>&1`.
    denied(template.format(s=space), repo)


@pytest.mark.parametrize(
    "command",
    [
        "git log a\t2>&1\tb",
        "git log\t2>&1\t--oneline",
        "git log\t2>&1 x",
    ],
)
def test_2_to_1_must_still_be_the_last_word_when_split_by_tabs(repo, command):
    denied(command, repo)


def test_2_to_1_between_tabs_is_the_same_standalone_word_as_between_spaces(repo):
    assert verdict("git log\t2>&1", repo) == {"behavior": "allow"}
    assert verdict("git push origin feature\t2>&1\t|\ttail -n 3", repo) == {"behavior": "allow"}


@pytest.mark.parametrize(
    "command",
    [
        "git -C ~- push origin feature",
        "cd ~+ && git push origin feature",
        "git -C ~1 push origin feature",
        "git -C ~root push origin feature",
        "git -C ./~ push origin feature",
        "git -C a~b push origin feature",
        "git push origin feature:fe~ature2",
    ],
)
def test_a_tilde_other_than_home_is_refused(repo, command):
    # bash expands ~-, ~+, ~N and ~user to directories the hook cannot know; the decoy directories
    # make the unexpanded text look like a valid repository.
    for name in ("~-", "~+", "~1", "~root", "~", "a~b"):
        (repo / name).mkdir(exist_ok=True)
    message = denied(command, repo)
    assert "~" in message


def test_a_plain_tilde_is_the_home_directory(repo, monkeypatch):
    monkeypatch.setenv("HOME", str(repo))
    assert verdict("git -C ~ push origin feature", repo.parent) == {"behavior": "allow"}
    assert verdict("git -C ~/ push origin feature", repo.parent) == {"behavior": "allow"}
    (repo / "sub").mkdir()
    assert verdict("cd ~/sub && git push origin feature", repo) == {"behavior": "allow"}


def test_protected_names_are_compared_with_casefold(repo):
    assert "protected" in denied("git push origin feature:\u017ftaging", repo)


def test_cd_and_git_dash_c_directories_may_not_hide_a_second_directory(repo, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    denied(f"cd {other} && git push origin feature", repo)
    denied(f"(cd {repo} && git push origin feature); git push origin pre", repo)
    denied(f"git -C {repo} -C {other} push origin feature", repo)


def test_cd_without_an_argument_goes_home(repo):
    # HOME is set to a plain directory (the isolated_git fixture): the push is not in a repo.
    denied("cd && git push origin feature", repo)


def feature_worktree(repo, tmp_path, name="wt-feature"):
    """A worktree on a new branch `name` that tracks origin/<name>: set in config only, so a push
    from it is checked by the hook and never sent anywhere."""
    path = tmp_path / name
    git(repo, "worktree", "add", "-q", "-b", name, str(path))
    git(path, "config", f"branch.{name}.remote", "origin")
    git(path, "config", f"branch.{name}.merge", f"refs/heads/{name}")
    return path


@pytest.fixture
def on_main(repo):
    """The `repo` checkout, switched to main."""
    git(repo, "checkout", "-q", "main")
    return repo


@pytest.fixture
def worktree(on_main, tmp_path):
    """A feature-branch worktree of `on_main`, with an upstream of the same name."""
    return feature_worktree(on_main, tmp_path)


def test_a_plain_push_from_a_feature_worktree_is_allowed(worktree):
    assert verdict("git push", worktree)["behavior"] == "allow"


def test_a_plain_push_from_a_worktree_on_main_is_refused(repo, tmp_path):
    main_worktree = tmp_path / "wt-main"
    git(repo, "worktree", "add", "-q", str(main_worktree), "main")
    assert "pushing to main" in denied("git push", main_worktree)


def test_git_dash_c_a_feature_worktree_from_main_is_allowed(on_main, worktree):
    assert verdict(f"git -C {worktree} push", on_main)["behavior"] == "allow"


@pytest.mark.parametrize("command", ["cd {wt} && git push", "cd {wt} && git push 2>&1 | tail -n 2"])
def test_cd_and_push_from_main_to_a_feature_worktree_is_allowed(on_main, worktree, command):
    assert verdict(command.format(wt=worktree), on_main)["behavior"] == "allow"


def test_cd_and_push_into_a_worktree_on_main_is_refused(repo, tmp_path):
    main_worktree = tmp_path / "wt-main"
    git(repo, "worktree", "add", "-q", str(main_worktree), "main")
    assert "pushing to main" in denied(f"cd {main_worktree} && git push", repo)


@pytest.fixture
def other_repo_worktree(tmp_path):
    """A feature worktree of a second clone (with its own bare origin), under its .claude/worktrees."""
    second = make_repo(tmp_path / "second")
    return feature_worktree(second, second / ".claude" / "worktrees", "wt-other")


@pytest.fixture(params=["no remote", "own origin"])
def session_repo(repo, request):
    """The session's repo, a different repository from the pushed worktree: with no remote at all,
    or with its own origin that does not have the pushed branch."""
    if request.param == "no remote":
        git(repo, "remote", "remove", "origin")
    return repo


@pytest.mark.parametrize(
    "command",
    [
        "git -C {wt} push -u origin wt-other",
        "cd {wt} && git push -u origin wt-other",
        "cd {wt} && git push -u origin wt-other 2>&1 | tail -n 5",
    ],
)
def test_a_push_from_another_repositorys_worktree_is_allowed(
    session_repo, other_repo_worktree, command
):
    # A pin: this already holds. A push after `cd <dir> &&` or `git -C <dir>` is checked in <dir>
    # alone, whatever repository the session is in.
    decision = verdict(command.format(wt=other_repo_worktree), session_repo)
    assert decision["behavior"] == "allow"


def test_a_cd_after_a_semicolon_into_another_repositorys_worktree_is_refused(
    session_repo, other_repo_worktree
):
    # The cd may fail and the push would then run in the session's own directory.
    denied(f"cd {other_repo_worktree}; git push -u origin wt-other", session_repo)


def test_the_split_message_names_both_ways_to_push_in_another_directory(repo, other_repo_worktree):
    git(repo, "remote", "remove", "origin")
    message = denied(f"cd {other_repo_worktree}; git push -u origin wt-other", repo)
    assert "git -C <worktree> push -u origin <branch>" in message
    assert "cd <worktree> && git push -u origin <branch>" in message
    assert (
        "(a push after `cd <worktree>;`, `||` or a pipe, or in a command with parentheses, is also"
        " checked in the current directory)"
    ) in message


@pytest.mark.parametrize(
    "command",
    [
        "cd {wt}; git push",
        "git status || cd {wt} && git push",
        "(cd {wt}) && git push",
        "cd {wt} && git status; git push",
        "(cd {wt} && git status) && git push",
    ],
)
def test_a_cd_that_may_not_run_keeps_the_old_directory(on_main, worktree, command):
    assert "pushing to main" in denied(command.format(wt=worktree), on_main)


@pytest.mark.parametrize(
    "command",
    [
        "(git status; cd {wt}) && git push",
        "(cd {other}; cd {wt}) && git push",
        "cd {other} && (git status; cd {wt}) && git push",
        "(git status; cd {wt}) ; git push",
        "git status && (cd {other}; cd {wt}) && git push",
    ],
)
def test_a_subshells_cd_never_narrows_the_directory_of_a_push(on_main, worktree, tmp_path, command):
    # The subshell's cd ends at its `)`: the push runs where the command started.
    other = tmp_path / "other"
    other.mkdir()
    message = denied(command.format(wt=worktree, other=other), on_main)
    assert "pushing to main" in message


def test_segment_after_is_the_last_separator_before_the_segment():
    # An empty part between two separators (`) &&`) is skipped: the later one is kept.
    segments = pm._segments(["(", "cd", "x", ")", "&&", "git", "push", "|", "(", "tail", ")"])
    assert [(segment.words[0], segment.after) for segment in segments] == [
        ("cd", "("),
        ("git", "&&"),
        ("tail", "("),
    ]


def test_a_newline_after_a_cd_is_refused_not_read_as_a_separator(on_main, worktree):
    # The tokenizer refuses every control character but tab, a newline included, so the text
    # never reaches `_segments` as a `cd` joined by nothing to the push.
    assert "not allowed" in denied(f"cd {worktree}\ngit push", on_main)


def test_cd_into_a_missing_directory_and_push_is_refused(on_main, tmp_path):
    denied(f"cd {tmp_path / 'missing'} && git push", on_main)


def test_chained_cds_leave_only_the_last_directory(on_main, worktree, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    assert verdict(f"cd {other} && cd {worktree} && git push", on_main)["behavior"] == "allow"


def test_a_relative_cd_resolves_against_the_payload_cwd(on_main, worktree):
    relative = os.path.relpath(worktree, on_main)
    assert verdict(f"cd {relative} && git push", on_main)["behavior"] == "allow"


def test_a_cd_and_a_git_dash_c_move_on_together(on_main, worktree):
    assert (
        verdict(f"cd {worktree.parent} && git -C {worktree.name} push", on_main)["behavior"]
        == "allow"
    )


def test_gh_after_a_cd_is_still_checked_in_the_old_directory_too(repo, tmp_path):
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(repo), str(other)], check=True, env=clean_env())
    git(repo, "remote", "set-url", "origin", "https://github.com/acme/one.git")
    git(other, "remote", "set-url", "origin", "https://github.com/acme/two.git")
    # Only the `&&` chain's directory is narrowed for a push; a gh segment keeps every directory
    # it may have followed, so one origin matching `other` alone is not enough.
    for command in ("cd {o} && gh pr view --repo acme/two", "cd {o}; gh pr view --repo acme/two"):
        assert "another repository" in denied(command.format(o=other), repo)
    assert verdict(f"cd {repo} && gh pr view --repo acme/one", repo)["behavior"] == "allow"


@pytest.mark.parametrize(
    "command",
    ["git merge feature", "python manage.py migrate", "git commit --amend", "git add ."],
)
def test_a_bash_command_without_a_push_is_escalated(repo, command):
    message = denied(command, repo)
    assert "an ask rule" not in message
    assert message.startswith(f"{PREFIX} {DENIED}")


@pytest.mark.parametrize("tool", ["Edit", "Write", "mcp__x__y", "AskUserQuestion", "WebFetch"])
def test_any_other_tool_is_escalated(repo, tool):
    message = denied("", repo, tool)
    assert f"{tool} asks for permission" in message
    assert message.startswith(f"{PREFIX} {DENIED}")


def test_a_refused_push_gets_the_message_that_sends_it_to_the_gm(repo):
    for command in ("git push origin main", "git push --force origin feature", "git push --all"):
        message = denied(command, repo)
        assert message.startswith(f"{PREFIX} {DENIED}")
        assert "Why:" in message


def test_a_command_with_a_push_among_other_things_gets_the_split_message(repo):
    for command in ("git add . && git push origin feature", "git push origin 'feature'"):
        message = denied(command, repo)
        if command.startswith("git add"):
            assert message.startswith(f"{PREFIX} Nothing on this line ran.")
            assert "You may run `git push origin feature` on its own" in message
        else:
            assert message.startswith(f"{PREFIX} {DENIED}")
        assert "Only plain pushes of feature branches and read-only git" in message
        assert "run the push as its own command, for example git push -u origin <branch>" in message


def test_a_branch_that_cannot_be_resolved_gets_the_split_message(repo):
    git(repo, "checkout", "-q", "--detach")
    assert "Only plain pushes of feature branches" in denied("git push", repo)


def test_a_non_push_command_that_mentions_git_gets_the_escalate_message(repo):
    message = denied("git commit --amend", repo)
    assert "Only plain pushes" not in message
    assert message.startswith(f"{PREFIX} {DENIED}")


def test_the_decision_has_the_permission_request_shape(repo):
    _, allow_out = ask(request("git push origin feature", repo))
    _, deny_out = ask(request("git push origin main", repo))
    for out, behavior in ((allow_out, "allow"), (deny_out, "deny")):
        document = json.loads(out)
        assert list(document) == ["hookSpecificOutput"]
        output = document["hookSpecificOutput"]
        assert output["hookEventName"] == "PermissionRequest"
        assert output["decision"]["behavior"] == behavior
        assert ("message" in output["decision"]) == (behavior == "deny")
    assert allow_out.count("\n") == 1
    assert deny_out.count("\n") == 1


@pytest.mark.parametrize(
    ("payload", "why"),
    [
        ("not json", "bad input"),
        ("", "bad input"),
        ('{"tool_name": "Read", "tool_input": {"x": ' + "[" * 600 + "]" * 600 + "}}", "deeper"),
        ("[]", "payload is not an object"),
        ('"x"', "payload is not an object"),
        ({"cwd": "/tmp"}, "tool_name"),
        ({"tool_name": 3, "tool_input": {}}, "tool_name"),
        ({"tool_name": "Bash", "tool_input": "git push", "cwd": "/tmp"}, "tool_input"),
        ({"tool_name": "Edit", "tool_input": ["x"]}, "tool_input"),
        ({"tool_name": "Bash", "tool_input": {}, "cwd": "/tmp"}, "without a command"),
        ({"tool_name": "Bash", "tool_input": {"command": 5}, "cwd": "/tmp"}, "without a command"),
        (
            {"tool_name": "Bash", "tool_input": {"command": "  "}, "cwd": "/tmp"},
            "without a command",
        ),
        ({"tool_name": "Bash", "tool_input": {"command": "git push"}}, "cwd"),
        ({"tool_name": "Bash", "tool_input": {"command": "git push"}, "cwd": 4}, "cwd"),
    ],
)
def test_a_bad_payload_in_a_pm_session_is_refused(payload, why):
    code, out = ask(payload)
    assert code == 0
    decision = json.loads(out)["hookSpecificOutput"]["decision"]
    assert decision["behavior"] == "deny"
    assert decision["message"].startswith(f"{PREFIX} could not check this request (")
    assert why in decision["message"]
    assert decision["message"].endswith(f"; refused. Send the step as a QUESTION. {ACTION}")


def test_an_internal_error_in_a_pm_session_is_refused(repo, monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(pm.hook_support, "run_reaped", boom)
    code, out = ask(request("git push origin feature", repo))
    assert code == 0
    decision = json.loads(out)["hookSpecificOutput"]["decision"]
    assert decision["behavior"] == "deny"
    assert "could not check this request" in decision["message"]
    assert "boom" in decision["message"]


def test_a_missing_git_is_refused(repo, monkeypatch):
    def no_git(*_args, **_kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(pm.hook_support, "run_reaped", no_git)
    denied("git push origin feature", repo)


def test_a_git_call_past_its_timeout_is_refused(repo, monkeypatch):
    def slow(args, **_kwargs):
        raise subprocess.TimeoutExpired(args, 3)

    monkeypatch.setattr(pm.hook_support, "run_reaped", slow)
    denied("git push origin feature", repo)


@pytest.mark.parametrize(
    "name",
    [
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_NAMESPACE",
        "GIT_CONFIG_COUNT",
        "GIT_CONFIG_KEY_0",
        "GIT_CONFIG_VALUE_0",
        "GIT_CONFIG_PARAMETERS",
        "GIT_CONFIG_GLOBAL",
        "GIT_SSH_COMMAND",
        "GIT_EXEC_PATH",
    ],
)
def test_a_git_variable_in_the_hook_environment_refuses_a_push(repo, monkeypatch, name):
    # The push runs in the shell's environment, which may carry config the hook's git cannot see
    # (GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=remote.origin.push ...): any GIT_* variable that can
    # change where a push goes refuses it.
    monkeypatch.setenv(name, "x")
    message = denied("git push origin feature", repo)
    assert name in message
    assert message.startswith(f"{PREFIX} {DENIED}")


@pytest.mark.parametrize(
    "name", ["GIT_TERMINAL_PROMPT", "GIT_EDITOR", "GIT_PAGER", "GIT_SEQUENCE_EDITOR"]
)
def test_a_git_variable_that_cannot_change_where_a_push_goes_is_allowed(repo, monkeypatch, name):
    monkeypatch.setenv(name, "0")
    assert verdict("git push origin feature", repo) == {"behavior": "allow"}


def test_the_hooks_git_calls_see_the_environment_the_push_would(repo, monkeypatch):
    seen = []
    real = pm.hook_support.run_reaped

    def spy(args, **kwargs):
        seen.append(kwargs.get("env"))
        return real(args, **kwargs)

    monkeypatch.setenv("GIT_EDITOR", "true")
    monkeypatch.setattr(pm.hook_support, "run_reaped", spy)
    assert verdict("git push origin feature", repo) == {"behavior": "allow"}
    assert seen
    assert all(env is None or env.get("GIT_EDITOR") == "true" for env in seen)


def test_a_check_running_past_the_deadline_is_refused(repo, monkeypatch):
    def hang(*_args, **_kwargs):
        start = time.monotonic()
        while time.monotonic() - start < 10:  # a broken deadline fails the test, not the run
            pass
        raise AssertionError("the deadline did not interrupt the check")

    monkeypatch.setattr(pm, "DEADLINE", 0.2)
    monkeypatch.setattr(pm.hook_support, "run_reaped", hang)
    before = signal.getsignal(signal.SIGALRM)
    code, out = ask(request("git push origin feature", repo))
    assert code == 0
    decision = json.loads(out)["hookSpecificOutput"]["decision"]
    assert decision["behavior"] == "deny"
    assert "took too long" in decision["message"]
    assert signal.getsignal(signal.SIGALRM) == before
    assert signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0)


def test_a_late_alarm_cannot_print_a_second_decision(repo, monkeypatch):
    # The alarm lands right after the check finished, at the moment the timer is disarmed.
    real = signal.setitimer

    def late(which, seconds, *rest):
        real(which, seconds, *rest)
        if seconds == 0:
            raise pm.DeadlineError

    monkeypatch.setattr(signal, "setitimer", late)
    code, out = ask(request("git push origin feature", repo))
    assert code == 0
    assert out.count("\n") == 1
    assert json.loads(out)["hookSpecificOutput"]["decision"]["behavior"] == "deny"


def test_unexpected_arguments_are_refused_in_a_pm_session(repo):
    code, out = ask(request("git push origin feature", repo), argv=["x"])
    assert code == 0
    assert json.loads(out)["hookSpecificOutput"]["decision"]["behavior"] == "deny"


# --- read-only git, `2>&1` and a final tail/head pipe -------------------------------------------

# Commands that change no ref, no work tree and no remote; each one is also run for real below.
READ_ONLY_APPROVED = [
    "git merge-base --is-ancestor main feature",
    "git merge-base main feature",
    "git merge-base --all main feature",
    "git -C {repo} merge-tree --write-tree main feature",
    "git merge-tree --write-tree --name-only --messages main feature",
    "git merge-tree main main feature",
    "git log --oneline -5 origin/main..HEAD",
    "git log --oneline --graph --decorate --all -n 3",
    "git log --format=%h --author=t --since=2.weeks --max-count=3",
    "git log --stat --no-ext-diff --no-textconv -p HEAD",
    "git log --diff-filter=ACM --name-status -Sfoo -- README",
    "git diff --stat origin/main...HEAD",
    "git diff --cached --name-only",
    "git diff --no-ext-diff --no-textconv HEAD",
    "git diff -U5 -M --find-renames=50% HEAD",
    "git show --stat HEAD",
    "git show --no-patch --format=%H HEAD",
    "git status",
    "git status --short",
    "git status -sb",
    "git status --porcelain=v2 --branch -uno",
    "git rev-parse --abbrev-ref HEAD",
    "git rev-parse --show-toplevel",
    "git rev-parse --verify --quiet main",
    "git rev-list --count origin/main..HEAD",
    "git rev-list --max-count=3 --first-parent HEAD",
    "git ls-files",
    "git ls-files --others --exclude-standard",
    "git cat-file -t HEAD",
    "git cat-file -p HEAD",
    "git cat-file -e HEAD",
    "git branch",
    "git branch --list",
    "git branch -a",
    "git branch -r",
    "git branch -v",
    "git branch -vv",
    "git branch -a -vv",
    "git branch --show-current",
    "git branch --contains HEAD",
    "git branch --merged main",
    "git branch -r --contains origin/main",
    "cd {repo} && git status --short",
    "cd {repo}; git merge-base --is-ancestor main feature",
    "git --no-pager log --oneline -3",
    "git -C {repo} status",
    "git diff --stat origin/main...HEAD && git log --oneline -3",
    "git push origin feature && git status",
    "git status && git push origin feature",
]
# Pushes and read-only commands with `2>&1` and/or a final pipe into tail or head.
PLUMBING_APPROVED = [
    "git push -u origin feature 2>&1 | tail -n 20",
    "git push -u origin feature 2>&1 | tail -20",
    "git push origin feature 2>&1 | head -n 5",
    "git push origin feature 2>&1",
    "git push origin feature | tail -n 20",
    "git push 2>&1 | tail",
    "git log --oneline | head -50",
    "git log --oneline | head -n 50",
    "git log | tail",
    "git log 2>&1 | tail -n 5",
    "git status 2>&1",
    "git diff --stat 2>&1 | head -20",
    "cd {repo} && git push origin feature 2>&1 | tail -n 20",
    "cd {repo} && git log --oneline -3 | head -n 2",
    "(cd {repo} && git log --oneline | tail -n 2)",
    "git push origin feature 2>&1 && git log --oneline -1 2>&1",
    "git log | tail -n 0",
    # one of each after a command that only reads
    "git log | head -n 5 | tail -n 3",
    "git log | tail -n 5 | head -n 3",
    "git log --oneline 2>&1 | head -50 | tail",
    "git branch -a | tail -20 | head -5",
    "cd {repo} && git --no-pager log --oneline -3 | head -n 2 | tail -n 1",
    "git push origin feature && git log --oneline | head -n 5 | tail -n 3",
    "(git log; git status) | head -n 5 | tail -n 3",
    "( (git log) ; git status) | tail | head",
    "(cd {repo} && git log) | head -n 5 | tail -n 3",
    "git push origin feature; (git log; git status) | head -n 5 | tail -n 3",
    "(git push origin feature; git log) | tail -n 3",
]
# Both after a read, with more than one of each or more than the one count.
TRIMMED_TWICE_REFUSED = [
    "git log | head -n 5 | head -n 3",
    "git log | tail -n 5 | tail -n 3",
    "git log | head -n 5 | tail -n 3 | head -n 1",
    "git log | tail -n 5 | head -n 3 | tail -n 1",
    "git log | head -n 5 | tail -n 3 file",
    "git log | head -n 5 file | tail -n 3",
    "git log | head -n 5 | tail -f",
    "git log | tail -f | head -n 5",
    "git log | head -n 5 | tail -n 3 | sh",
    "git log | tail -n 5 | head -n 3 | sh",
    "git log | head -n 5 | tail -n 3 | tee f",
    "git log | tail -n 5 | head -n 3 | tee f",
    "git log | head -n 5 | sh | tail -n 3",
    "git log | head -n '5' | tail -n 3",
    "git log | head -n 5 | tail -n '3'",
    "git log | head -n 5 | tail -n 3 > f",
    "git log | head -n 5 2>&1 | tail -n 3",
    "git log | head -n 5 && tail -n 3",
    "git log | head -n 5; tail -n 3",
    "git log | head -n 5 | (tail -n 3)",
    "git log | head -n 5 | tail -n 3 && git push origin feature",
    "echo hi | head -n 5 | tail -n 3",
    "head -n 5 | tail -n 3",
    # only after a command that reads
    "git push origin feature | head -n 5 | tail -n 3",
    "git fetch origin | head -n 5 | tail -n 3",
    "git merge --no-edit origin/main | head -n 5 | tail -n 3",
    "gh pr create --fill | head -n 5 | tail -n 3",
    # every command of a group
    "(git push origin feature; git log) | head | tail",
    "(git push origin feature && git log) | tail -n 5 | head -n 3",
    "(git log; git push origin feature; git status) | head | tail",
    "( (git push origin feature) ; git log) | head | tail",
    "( (git push origin feature; git log) ) | head | tail",
    "(git fetch origin; (git log)) | head | tail",
    "(git push origin feature; git log | head) | tail",
    "(git push origin feature; git log) ) | head | tail",
]


def fill(command, repo):
    """The command with {repo} replaced (str.format would trip over a literal brace)."""
    return command.replace("{repo}", str(repo))


@pytest.mark.parametrize("command", READ_ONLY_APPROVED)
def test_a_read_only_git_command_is_approved(repo, command):
    assert verdict(fill(command, repo), repo) == {"behavior": "allow"}


@pytest.mark.parametrize("command", PLUMBING_APPROVED)
def test_2_to_1_and_a_final_tail_or_head_pipe_are_approved(repo, command):
    assert verdict(fill(command, repo), repo) == {"behavior": "allow"}


@pytest.mark.parametrize("command", TRIMMED_TWICE_REFUSED)
def test_head_and_tail_together_are_one_of_each_and_only_after_a_read(repo, command):
    assert_refused(fill(command, repo), repo)


@pytest.mark.parametrize(
    "command", ["gh pr view 12", "gh pr checks 12", "gh run view 123 --log", "gh run list"]
)
def test_a_gh_command_that_reads_goes_through_head_and_tail(github_repo, command):
    for trims in ("head -n 50 | tail -n 5", "tail -50 | head"):
        assert_allowed(f"{command} 2>&1 | {trims}", github_repo)
        assert_refused(f"{command} | {trims} | sh", github_repo)


def snapshot(repo):
    refs = git(repo, "for-each-ref").stdout  # heads, tags and remote-tracking refs
    files = sorted(
        str(path.relative_to(repo)) for path in repo.rglob("*") if ".git" not in path.parts
    )
    return refs, files, (repo / ".git" / "HEAD").read_text()


@pytest.mark.parametrize("command", READ_ONLY_APPROVED)
def test_every_approved_read_only_command_really_moves_no_ref_and_writes_no_file(repo, command):
    # The allow-lists are a claim about git: run each approved command for real.
    before = snapshot(repo)
    # A push in the command goes to a bare repository on disk: the hook refuses a path, this test
    # runs the command for real.
    git(repo, "remote", "set-url", "origin", str(repo.parent / "origin.git"))
    done = subprocess.run(
        ["/bin/sh", "-c", fill(command, repo)],
        cwd=repo,
        capture_output=True,
        text=True,
        env=clean_env(),
        check=False,
    )
    assert done.returncode in (0, 1), done.stderr
    assert snapshot(repo) == before


READ_ONLY_REFUSED = [
    # not read-only: a merge, a ref move, a work-tree change
    "git merge feature",
    "git merge --no-ff feature",
    "git commit --amend",
    "git checkout main",
    "git switch main",
    "git reset --hard",
    "git tag x",
    "git remote add x y",
    "git config core.pager x",
    "git update-ref -d refs/heads/feature",
    "git symbolic-ref HEAD refs/heads/main",
    "git worktree add x",
    "git stash",
    "git clean -fd",
    "git rebase main",
    "git pull",
    "git gc",
    "git format-patch -o x HEAD",
    "git archive -o x HEAD",
    "git bundle create x HEAD",
    "git apply p",
    "git grep foo",
    "git show-ref",
    "git for-each-ref",
    "git mergetool",
    "git difftool",
    "git me",
    # an option that writes a file
    "git diff --output=f",
    "git diff --output f",
    "git diff --out=f",
    "git log --output=f",
    "git log --output f",
    "git show --output=f HEAD",
    "git status --output=f",
    "git log -o f",
    "git diff -o f",
    "git merge-tree --output=f main feature",
    # an option that runs a program or a filter
    "git diff --ext-diff",
    "git log -p --ext-diff",
    "git diff --textconv",
    "git show --textconv HEAD",
    "git cat-file --textconv HEAD",
    "git cat-file --filters HEAD",
    "git log --show-signature",
    "git log --exec=x",
    # config, repository or work tree taken from the command line
    "git -c core.pager=x log",
    "git -c alias.x=y log",
    "git -ccore.pager=x log",
    "git --config-env=core.pager=X log",
    "git --git-dir=x log",
    "git --git-dir x log",
    "git --work-tree=x status",
    "git --work-tree x status",
    "git --namespace=x log",
    "git --exec-path=x log",
    "git --super-prefix=x log",
    "git -C {repo} -c a=b status",
    "git rev-parse --git-dir",
    "git rev-parse --git-path x",
    "git rev-parse --parseopt",
    "git diff --no-index a b",
    # reads commands from stdin
    "git log --stdin",
    "git rev-list --stdin",
    "git merge-tree --stdin",
    "git cat-file --batch",
    "git cat-file --batch-check",
    "git ls-files --exclude-from=x",
    "git ls-files -x x",
    "git ls-files --recurse-submodules",
    # git abbreviates long options; an abbreviation is never on the list
    "git log --onel",
    "git diff --stat-wid=5",
    "git status --short --ignore",
    # a branch that is not a listing
    "git branch -D x",
    "git branch -d x",
    "git branch --delete x",
    "git branch new",
    "git branch new main",
    "git branch -m a b",
    "git branch -M a b",
    "git branch -c a b",
    "git branch -f x main",
    "git branch -u origin/main",
    "git branch --set-upstream-to=origin/main",
    "git branch --unset-upstream",
    "git branch --edit-description",
    "git branch --list feature",
    "git branch --contains HEAD x",
    "git branch --merged",
    "git branch -a x",
    "git branch -vv new",
    "git branch -av -D",
    "git branch --contains=HEAD",
    "git branch --track x",
    "git branch -l",
    # a fetch beyond the plain one (see FETCH_APPROVED) goes to the GM
    "git fetch --prune origin",
    "git fetch --tags origin",
    "git fetch origin tag v1",
    "git fetch origin +a:b",
    "git fetch --prune --tags origin",
    "git fetch --quiet --no-tags origin main feature",
    # `2>&1` and pipes other than the one allowed
    "git push -u origin feature 2>/tmp/x",
    "git push -u origin feature 2> /tmp/x",
    "git push origin feature 2>&1 >/tmp/x",
    "git push origin feature 2>&1 > /tmp/x",
    "git push origin feature 2>&2",
    "git push origin feature 2>>x",
    "git log >&2",
    "git log 1>&2",
    "git log &> f",
    "git log &>> f",
    "git log 2 >& 1",
    "git log 2>&1x",
    "git log x2>&1",
    "git log 2>&10",
    "git log 2>&1|tail",
    "git log 2>&1 &",
    "git log | tail -n 5 2>&1",
    "git log 2>&1 | tail -n 5 2>&1",
    "git log 2>&1 2>&1",
    "git 2>&1 log",
    "git log 2>&1 --oneline",
    "git push 2>&1 origin feature",
    "cd {repo} 2>&1 && git log",
    "cd 2>&1 && git push origin feature",
    "cd {repo} && git push origin feature 2>&1 && cd 2>&1",
    "git diff > f",
    "git diff >f",
    "git log > f",
    "git log | sh",
    "git log | bash",
    "git log | cat",
    "git log | tee f",
    "git log | xargs rm",
    "git log | git status",
    "git log | tail -n 5 | sh",
    "git log | tail -n 5 | tail -n 3",
    "git log | tail -n 5 && git push origin feature",
    "git log | tail -n 5; git push origin feature",
    "git log | tail -f",
    "git log | tail -F",
    "git log | tail -n 5 file",
    "git log | tail /etc/passwd",
    "git log | head -c 5",
    "git log | head --bytes=5",
    "git log | tail -n5",
    "git log | tail -n +5",
    "git log | tail --lines=5",
    "git log | tail -n -5",
    "git log | tail -n",
    "git log | tail -n x",
    "git log | tail -x5",
    "git log | tail -n 5 6",
    "git log | tail -5 -n 5",
    "git log | tail -5q",
    "git log | head -n 1_0",
    "git log |& tail",
    "git log | (tail -n 5)",
    "git log | { tail; }",
    "cd {repo} | tail -n 5",
    "echo hi | tail -n 5",
    "tail -n 5",
    "head -50",
    "git log && tail -n 5",
    "git log; tail -n 5",
    "git log || head -n 5",
    "git log |",
    "| tail -n 5",
    "git log\x01",
    "git log 2>&1\x01",
    "git log \x01 | tail",
    # the same dangers next to an approved command
    "git status && git merge feature",
    "git merge feature && git status",
    "git log | tail -n 5 && git merge feature",
    "git diff --stat && git diff --output=f",
    "git push origin feature && git branch new",
    "cd {repo} && git branch -D feature",
]


@pytest.mark.parametrize("command", READ_ONLY_REFUSED)
def test_anything_else_stays_refused(repo, command):
    denied(fill(command, repo), repo)


@pytest.mark.parametrize(
    ("command", "named"),
    [
        ("git diff --output=f", "git diff option --output=f"),
        ("git log -o f", "git log option -o"),
        ("git branch -D x", "git branch option -D"),
        ("git branch new", "git branch argument new"),
    ],
)
def test_a_refused_read_only_command_names_the_reason(repo, command, named):
    message = denied(command, repo)
    assert named in message
    assert message.startswith(f"{PREFIX} {DENIED}")


@pytest.mark.parametrize(
    "command",
    [
        "git log --format=%GS",
        "git log --format=%h%x20%GS",
        "git log --pretty=format:%GG",
        "git log --pretty=%GK",
        "git show --format=%GG HEAD",
        "git show --pretty=format:%h%GF HEAD",
        "git rev-list --format=%GP HEAD",
        "git log --oneline --format=%GT",
    ],
)
def test_a_format_with_a_signature_placeholder_is_refused_because_it_runs_gpg(repo, command):
    assert "%G" in denied(command, repo)


@pytest.mark.parametrize(
    "command",
    [
        "git log --format=%h",
        "git log --format=%H%x20%s",
        "git log --pretty=format:%h%x20%an",
        "git show --format=%g HEAD",
        "git log --pretty=oneline",
    ],
)
def test_a_format_without_a_signature_placeholder_is_approved(repo, command):
    assert verdict(command, repo) == {"behavior": "allow"}


@pytest.mark.parametrize(
    "command",
    [
        "git push origin main 2>&1 | tail -n 20",
        "git push origin feature:main 2>&1",
        "git push origin main 2>&1 | head -5",
        "git push --force origin feature 2>&1 | tail -n 20",
        "git push -f origin feature 2>&1",
        "git push origin +feature 2>&1 | tail",
        "git log && git push origin main",
        "git push origin main && git log",
        "git push origin feature 2>&1 | tail -n 5; git push origin main",
        "git status && git push origin pre 2>&1 | tail",
        "git push --all 2>&1 | tail",
    ],
)
def test_the_push_checks_are_unchanged_with_plumbing_and_read_only_neighbours(repo, command):
    denied(command, repo)


def test_a_push_among_read_only_commands_is_checked_in_every_directory(repo, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    denied(f"cd {other} && git status && git push origin feature 2>&1 | tail", repo)


def test_the_2_to_1_text_alone_is_not_a_command_part(repo):
    # `2>&1` only trails a git segment; as a segment of its own it is no command at all.
    denied("2>&1", repo)
    denied(f"cd {repo} && 2>&1", repo)


@pytest.mark.parametrize("command", ["git status", "git log -1", "git merge-base main feature"])
def test_a_git_variable_that_changes_git_s_config_refuses_read_only_commands_too(
    repo, monkeypatch, command
):
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    assert "GIT_CONFIG_COUNT" in denied(command, repo)


# --- gh pr create, view and checks ----------------------------------------------------------------

GH_APPROVED = [
    "gh pr create --fill",
    "gh pr create --base develop --head feature --title Add_login --body-file body.md",
    "gh pr create --draft --fill --label bug,docs",
    "gh pr view",
    "gh pr view 12",
    "gh pr view 12 --json state,statusCheckRollup",
    "gh pr view feature --comments",
    "gh pr checks",
    "gh pr checks 12 --watch",
    "gh pr checks --required",
    "gh pr create --fill 2>&1",
    "gh pr view 12 2>&1 | tail -n 20",
    "gh pr checks | head -5",
    "gh pr create --fill 2>&1 | tail",
    "cd {repo} && gh pr create --fill 2>&1 | tail -n 5",
    "git push -u origin feature && gh pr create --fill",
    "gh pr view 12 && gh pr checks 12",
]


@pytest.mark.parametrize("command", GH_APPROVED)
def test_gh_pr_create_allowed(repo, command):
    assert verdict(fill(command, repo), repo) == {"behavior": "allow"}


@pytest.mark.parametrize(
    "command",
    [
        "gh pr merge 12",
        "gh pr merge --auto 12",
        "gh pr close 12",
        "gh pr reopen 12",
        "gh pr edit 12 --title x",
        "gh pr comment 12 --body-file b.md",
        "gh pr review 12 --approve",
        "gh pr ready 12",
        "gh pr checkout 12",
        "gh pr diff 12",
        "gh pr list",
        "gh pr",
        "gh",
        "gh issue create --fill",
        "gh repo delete x",
        "gh release create v1",
        "gh api repos/x/y -X DELETE",
        "gh auth token",
        "gh alias set x 'pr merge'",
        "gh -R x/y pr merge 12",
        "gh --repo x/y pr view 12",
        "gh pr view 12 && gh pr merge 12",
        "gh pr merge 12 && gh pr view 12",
        "git push origin feature && gh pr merge 12",
        "gh pr create --fill; gh pr merge",
    ],
)
def test_gh_pr_merge_denied(repo, command):
    message = denied(command, repo)
    assert message.startswith(f"{PREFIX} {DENIED}")


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create --title $(id)",
        "gh pr create --title `id`",
        "gh pr create --title $TITLE",
        "gh pr create --fill > out",
        "gh pr create --fill >> out",
        "gh pr create --fill < in",
        "gh pr create --fill 2> err",
        "gh pr create --fill 2>/dev/null",
        "gh pr create --fill &> out",
        "gh pr create --fill 2>&1 > out",
        "gh pr create --fill; rm -rf x",
        "gh pr create --fill && rm -rf x",
        "gh pr create --fill || rm -rf x",
        "gh pr create --fill & rm -rf x",
        "gh pr create --fill | sh",
        "gh pr create --fill | tee out",
        "gh pr create --fill |& tail",
        "gh pr create --fill\nrm -rf x",
        "gh pr create --fill # comment",
        "gh pr create --title a\\ b",
        "gh pr create --title {a,b}",
        "gh pr create --title *",
        "gh pr create --title a?",
        "gh pr create --title [a]",
        "gh pr create --fill $(echo)",
        "gh pr view 12 2>&1 | tail -f",
        "gh pr view 12 2>&1 x",
        "gh pr view 2>&1 12",
        "gh pr view 12 | cat",
        "gh pr view 12 | tail -n 5 | sh",
        "echo hi | gh pr view 12",
        "gh pr view ~root",
        "gh pr view ~-",
        "FOO=1 gh pr view 12",
        "env gh pr view 12",
        "/usr/bin/gh pr view 12",
    ],
)
def test_gh_pr_refuses_shell_metacharacters_and_chaining(repo, command):
    denied(command, repo)


@pytest.mark.parametrize(
    "command",
    [
        'gh pr create --title "Add login" --body "Adds the form"',
        "gh pr create --fill --body 'x'",
    ],
)
def test_gh_pr_create_with_quotes_is_denied_and_points_to_body_file(repo, command):
    message = denied(command, repo)
    assert message.startswith(f"{PREFIX} {DENIED}")
    assert "--body-file" in message


def test_a_denied_git_command_does_not_get_the_body_file_hint(repo):
    assert "--body-file" not in denied("git merge feature", repo)


def test_a_denied_gh_merge_does_not_get_the_body_file_hint(repo):
    assert "--body-file" not in denied("gh pr merge 12", repo)


def test_a_cd_alone_is_allowed(repo, tmp_path):
    assert verdict(f"cd {tmp_path}", repo) == {"behavior": "allow"}
    assert verdict("cd ..", repo) == {"behavior": "allow"}


@pytest.mark.parametrize(
    "command", ["cd", "cd -", "cd a b", "cd ~root", "cd /tmp && rm -rf x", "cd /tmp | tail"]
)
def test_a_cd_with_anything_else_is_denied(repo, command):
    denied(command, repo)


# --- the named cases of the task ------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "git push origin main",
        "git push -u origin master",
        "git push origin pre",
        "git push origin staging",
        "git push origin HEAD:main",
        "git push origin HEAD:master",
        "git push origin HEAD:refs/heads/main",
        "git push origin feature:refs/heads/main",
        "git push origin feature:refs/heads/staging",
        "git push origin refs/heads/main",
        "git push origin feature:pre",
    ],
)
def test_push_to_main_denied(repo, command):
    message = denied(command, repo)
    assert "protected: main, master, pre, staging, develop, trunk, production" in message


@pytest.mark.parametrize(
    "command",
    [
        "git push --force origin feature",
        "git push -f origin feature",
        "git push --force-with-lease origin feature",
        "git push origin +feature",
        "git push origin +HEAD:feature",
    ],
)
def test_force_push_denied(repo, command):
    assert "a force push" in denied(command, repo)


@pytest.mark.parametrize("role", [None, "", "gm", "PM"], ids=repr)
def test_inactive_without_role(repo, run_hook, role):
    env = {} if role is None else {ROLE: role}
    for command in ("git push origin main", "gh pr merge 12"):
        done = run_hook(SCRIPT, request(command, repo), {**{ROLE: ""}, **env})
        assert (done.returncode, done.stdout) == (0, "")


@pytest.mark.parametrize(
    "payload", ["{{{", "", "[]", '"x"', {"cwd": "/tmp"}, {"tool_name": "Bash"}]
)
def test_malformed_payload_denies(run_hook, payload):
    done = run_hook(SCRIPT, payload, {ROLE: "pm"})
    assert done.returncode == 0
    decision = json.loads(done.stdout)["hookSpecificOutput"]["decision"]
    assert decision["behavior"] == "deny"
    assert decision["message"].startswith(f"{PREFIX} could not check this request")


def test_decision_line_is_one_json_document(repo, run_hook):
    done = run_hook(SCRIPT, request("git push -u origin feature", repo), {ROLE: "pm"})
    assert done.returncode == 0
    assert done.stdout.count("\n") == 1
    assert json.loads(done.stdout) == {
        "hookSpecificOutput": {
            "hookEventName": "PermissionRequest",
            "decision": {"behavior": "allow"},
        }
    }


def read_log():
    path = Path(os.environ["XDG_CACHE_HOME"]) / "coven" / "logs" / "pm-permissions.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_decision_logged(repo, run_hook):
    env = {ROLE: "pm"}
    run_hook(SCRIPT, request("git push -u origin feature", repo), env)
    run_hook(SCRIPT, request("git push origin main", repo), env)
    run_hook(SCRIPT, request("", repo, "Edit"), env)
    run_hook(SCRIPT, "{{{", env)
    allowed, protected, other_tool, malformed = read_log()
    assert allowed["decision"] == "allow"
    assert allowed["tool"] == "Bash"
    assert allowed["command"] == "git push -u origin feature"
    assert protected["decision"] == "deny"
    assert protected["command"] == "git push origin main"
    assert "pushing to main" in protected["message"]
    assert (other_tool["decision"], other_tool["tool"]) == ("deny", "Edit")
    assert malformed["decision"] == "deny"
    assert all("ts" in entry for entry in (allowed, protected, other_tool, malformed))


def test_nothing_is_logged_outside_a_pm_session(repo, run_hook):
    run_hook(SCRIPT, request("git push origin main", repo), {ROLE: "gm"})
    log = Path(os.environ["XDG_CACHE_HOME"]) / "coven" / "logs" / "pm-permissions.jsonl"
    assert not log.exists()


def test_a_long_command_is_cut_in_the_log(repo, run_hook):
    run_hook(SCRIPT, request("git log " + "a" * 5000, repo), {ROLE: "pm"})
    (entry,) = read_log()
    assert len(entry["command"]) <= 300


def test_a_missing_hook_log_module_does_not_change_the_decision(repo, run_hook, tmp_path):
    lone = tmp_path / "lone"
    lone.mkdir()
    (lone / SCRIPT.name).write_text(SCRIPT.read_text())
    for support in ("hook_support.py", "wrapper_commands.py"):  # the files pm reads at load
        (lone / support).write_text((SCRIPT.parent / support).read_text())
    allowed = run_hook(
        lone / SCRIPT.name, request("git push -u origin feature", repo), {ROLE: "pm"}
    )
    refused = run_hook(lone / SCRIPT.name, request("git push origin main", repo), {ROLE: "pm"})
    assert json.loads(allowed.stdout)["hookSpecificOutput"]["decision"] == {"behavior": "allow"}
    assert json.loads(refused.stdout)["hookSpecificOutput"]["decision"]["behavior"] == "deny"
    assert allowed.returncode == refused.returncode == 0


def test_the_damaged_hooks_stub_defines_every_name_pm_reads_from_the_shared_table(monkeypatch):
    """With hook_support unloadable pm still loads on a stub of the shared table, and answers
    every request with a refusal: a name the guard reads but the stub lacks would crash it."""
    monkeypatch.setitem(sys.modules, "hook_support", None)  # an import of it now fails
    stubbed = load_module(SCRIPT, "coven_pm_permissions_stubbed")
    assert stubbed.SUPPORT_ERROR is not None
    read = set(re.findall(r"\bwrapper_commands\.(\w+)", SCRIPT.read_text()))
    read.discard("py")  # the name of the file in a comment
    assert read - set(vars(stubbed.wrapper_commands)) == set()


def test_a_wrapper_commands_without_the_shared_assignment_test_makes_the_hook_refuse(
    repo, run_hook, tmp_path
):
    """An older wrapper_commands.py (no public ASSIGNMENT) next to this hook must not crash it on
    load, nor leave the env-assignment rule without its test: every request is refused."""
    lone = tmp_path / "lone"
    lone.mkdir()
    shared = (SCRIPT.parent / "wrapper_commands.py").read_text()
    older = re.sub(r"\bASSIGNMENT\b", "OLD_ASSIGNMENT", shared)
    assert older != shared
    (lone / "wrapper_commands.py").write_text(older)
    for name in (SCRIPT.name, "hook_support.py"):
        (lone / name).write_text((SCRIPT.parent / name).read_text())
    for command in ("git status", "GIT_DIR=x git fetch"):
        done = run_hook(lone / SCRIPT.name, request(command, repo), {ROLE: "pm"}, cwd=repo)
        decision = json.loads(done.stdout)["hookSpecificOutput"]["decision"]
        assert decision["behavior"] == "deny"
        assert "hook files are damaged: AttributeError" in decision["message"]


def test_a_missing_shell_words_makes_the_shared_walker_read_a_command_string_as_a_reader(tmp_path):
    """pm refuses a shell receiver whatever its string, so no pm verdict rests on shell_words: the
    one place the scanner is read is `wrapper_commands.runs_stdin_as_commands`, which pm asks
    about the wrappers it does not walk. With shell_words missing from a copy of the hooks that
    answer flips from "no" (`sh -c ls` runs `ls`) to "yes" (a string it cannot scan may run
    stdin), the fail-closed side, which pm then refuses. Both copies are asked in a process of
    their own, as the hook is run."""
    ask = (
        "import sys\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, str(Path(__file__).resolve().parent))\n"
        "import hook_support\n"
        "walker = hook_support.sibling('wrapper_commands')\n"
        "print(walker.runs_stdin_as_commands(['sh', '-c', 'ls']))\n"
        "print(walker.runs_stdin_as_commands(['sh', '-c', 'sh']))\n"
    )

    def answers(folder):
        (folder / "ask.py").write_text(ask)
        done = subprocess.run(
            [sys.executable, "-I", str(folder / "ask.py")],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        assert done.returncode == 0, done.stderr
        return done.stdout.split()

    lone = tmp_path / "lone"
    lone.mkdir()
    for name in (SCRIPT.name, "hook_support.py", "wrapper_commands.py"):
        (lone / name).write_text((SCRIPT.parent / name).read_text())
    intact = tmp_path / "intact"
    intact.mkdir()
    for name in (SCRIPT.name, "hook_support.py", "wrapper_commands.py", "shell_words.py"):
        (intact / name).write_text((SCRIPT.parent / name).read_text())
    assert answers(intact) == ["False", "True"]
    assert answers(lone) == ["True", "True"]


@pytest.mark.parametrize("command", ["git push origin feature 2>&1 | tail -n 20", "git status"])
def test_installed_form_approves_plumbing_and_read_only_git(repo, run_hook, command):
    done = run_hook(SCRIPT, request(command, repo), {ROLE: "pm"}, cwd=repo)
    assert done.returncode == 0
    assert json.loads(done.stdout)["hookSpecificOutput"]["decision"] == {"behavior": "allow"}


def test_installed_form_refuses_a_push_to_main(repo, run_hook):
    done = run_hook(SCRIPT, request("git push origin main", repo), {ROLE: "pm"}, cwd=repo)
    assert done.returncode == 0
    decision = json.loads(done.stdout)["hookSpecificOutput"]["decision"]
    assert decision["behavior"] == "deny"
    assert "pushing to main" in decision["message"]


# --- fix round 1 ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("git log --author=a|b", "a pipe into b"),
        ("git log | tail -n 5 && git status", "last part of a pipe"),
        ("python manage.py migrate", "runs python"),
        ("git merge feature", "git merge is not approved"),
        ("git commit --amend", "git commit is not approved"),
        ("git log $(id)", "'$' is not allowed"),
        ("git log > out", "'>' is not allowed"),
    ],
)
def test_a_denied_command_names_the_actual_cause(repo, command, reason):
    message = denied(command, repo)
    assert f"Why: {reason}" in message or reason in message
    assert "ask rule" not in message


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create --fill --body-file .superpowers/pr-body.md",
        "gh pr create --fill -F body.md",
        "gh pr create --fill --body-file=docs/body.md",
        "gh pr create --fill --body-file ./body.md",
        "gh pr create --fill -Fbody.md",
        "gh pr create --fill --body-file .env.example",
        "cd {repo}/sub && gh pr create --fill --body-file b.md",
    ],
)
def test_gh_body_file_inside_the_worktree_is_allowed(repo, command):
    assert verdict(fill(command, repo), repo) == {"behavior": "allow"}


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create --fill --body-file ~/.ssh/id_rsa",
        "gh pr create --fill --body-file /etc/passwd",
        "gh pr create --fill --body-file=/etc/passwd",
        "gh pr create --fill -F /etc/passwd",
        "gh pr create --fill -F/etc/passwd",
        "gh pr create --fill -dF /etc/passwd",
        "gh pr create --fill --body-file ~",
        "gh pr create --fill --body-file ../x",
        "gh pr create --fill --body-file a/../../x",
        "gh pr create --fill --body-file ..",
        "gh pr create --fill --body-file .env",
        "gh pr create --fill --body-file sub/.env.local",
        "gh pr create --fill --body-file .ssh/id_rsa",
        "gh pr create --fill --body-file=.env",
        "gh pr create --fill --body-file link/passwd",
        "gh pr create --fill --body-file",
        "gh pr create --fill --body-file=",
        "gh pr create --fill --body-file -",
        "cd .. && gh pr create --fill --body-file x",
    ],
)
def test_gh_body_file_outside_the_worktree_or_secret_is_denied(repo, command):
    (repo / "link").symlink_to("/etc")
    message = denied(fill(command, repo), repo)
    assert message.startswith(f"{PREFIX} {DENIED}")
    assert "inside the worktree" in message


@pytest.mark.parametrize("sub", ["create --fill", "view 12", "checks 12"])
@pytest.mark.parametrize(
    "option", ["-R other/repo", "--repo other/repo", "--repo=other/repo", "-Rother/repo", "-dR x/y"]
)
def test_gh_pr_refuses_another_repository(repo, sub, option):
    message = denied(f"gh pr {sub} {option}", repo)
    assert "another repository" in message


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create --fill --web",
        "gh pr create --fill -w",
        "gh pr create --fill -fw",
        "gh pr create --editor",
        "gh pr create -e",
        "gh pr create --fill -de",
        "gh pr view 12 --web",
        "gh pr view 12 -w",
        "gh pr checks 12 --web",
    ],
)
def test_gh_pr_refuses_what_opens_a_browser_or_an_editor(repo, command):
    assert "browser or an editor" in denied(command, repo)


def test_gh_pr_checks_watch_is_still_allowed(repo):
    assert verdict("gh pr checks 12 --watch", repo) == {"behavior": "allow"}


def test_a_push_of_a_tag_is_refused(repo):
    git(repo, "branch", "tag")
    git(repo, "branch", "v1")
    assert "tag" in denied("git push origin tag v1", repo)
    assert verdict("git push origin v1", repo) == {"behavior": "allow"}


# --- fix round 2 ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create --fill -F=/etc/passwd",
        "gh pr create --fill -F=../x",
        "gh pr create --fill -dF=/etc/passwd",
        "gh pr create --fill -F ok.md -F=/etc/passwd",
        "gh pr create --fill -F=",
        "gh pr create --fill -T /etc/passwd",
        "gh pr create --fill -T=/etc/passwd",
        "gh pr create --fill -T/etc/passwd",
        "gh pr create --fill -dT ../x",
        "gh pr create --fill --template /etc/passwd",
        "gh pr create --fill --template=../x",
        "gh pr create --fill --template=/etc/passwd",
        "gh pr create --fill --template .env",
        "gh pr create --fill --recover /etc/passwd",
        "gh pr create --fill --recover=/etc/passwd",
        "gh pr create --fill --recover=../x",
    ],
)
def test_gh_file_options_are_checked_in_every_spelling(repo, command):
    message = denied(command, repo)
    assert "inside the worktree" in message


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create --fill --template .github/pr.md",
        "gh pr create --fill --template=.github/pr.md",
        "gh pr create --fill -T .github/pr.md",
        "gh pr create --fill -T=.github/pr.md",
        "gh pr create --fill -F=ok.md",
        "gh pr create --fill -dF=ok.md",
        "gh pr create --fill -F ok.md -F=also/ok.md",
        "gh pr create --fill --recover=abc123",
    ],
)
def test_gh_file_options_inside_the_worktree_are_allowed(repo, command):
    assert verdict(command, repo) == {"behavior": "allow"}


# --- more protected branches: a fixed list, and the remote's default branch -----------------------


def branch_on_origin(repo, name):
    """Check out a new branch `name` that tracks origin/<name>."""
    git(repo, "checkout", "-q", "-b", name)
    # What a push -u records, without a push: the hook never reaches the remote.
    git(repo, "update-ref", f"refs/remotes/origin/{name}", "HEAD")
    git(repo, "config", f"branch.{name}.remote", "origin")
    git(repo, "config", f"branch.{name}.merge", f"refs/heads/{name}")


@pytest.mark.parametrize("branch", ["develop", "trunk", "production", "Trunk"])
def test_the_fixed_list_protects_develop_trunk_and_production(repo, branch):
    message = denied(f"git push origin {branch}", repo)
    assert f"pushing to {branch} (protected: " in message
    assert "develop, trunk, production" in message


def test_head_on_trunk_is_refused(repo):
    branch_on_origin(repo, "trunk")
    assert "pushing to trunk" in denied("git push -u origin HEAD", repo)
    assert "pushing to trunk" in denied("git push", repo)


def test_a_refspec_to_develop_is_refused(repo):
    assert "pushing to develop" in denied("git push origin HEAD:develop", repo)


def release_line_is_the_default(repo):
    branch_on_origin(repo, "release-line")
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/release-line")


@pytest.mark.parametrize(
    "command",
    [
        "git push origin release-line",
        "git push -u origin HEAD",
        "git push",
        "git push origin HEAD:release-line",
        "git push origin feature:refs/heads/Release-Line",
    ],
)
def test_the_remotes_default_branch_is_protected(repo, command):
    release_line_is_the_default(repo)
    message = denied(command, repo)
    assert "pushing to" in message
    assert "the remote's default branch" in message


def test_an_unusual_branch_is_not_protected_when_it_is_not_the_default(repo):
    branch_on_origin(repo, "release-line")
    assert verdict("git push -u origin HEAD", repo)["behavior"] == "allow"


def test_the_default_branch_of_another_remote_does_not_protect_a_branch(repo, tmp_path):
    release_line_is_the_default(repo)
    add_remote(repo, "fork")
    assert verdict("git push fork release-line", repo)["behavior"] == "allow"


# --- the PreToolUse guard: the forms the ask and deny rules miss ----------------------------------

GUARD_ARGV = ["--pre-tool-use"]


def guard(payload, role="pm"):
    """(exit code, stdout, stderr) of `pm_permissions.py --pre-tool-use` on a payload."""
    stdin = io.StringIO(payload if isinstance(payload, str) else json.dumps(payload))
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = pm.main(GUARD_ARGV, stdin, {ROLE: role})
    if code == 2:
        assert_a_kind_is_printed(err.getvalue())
    return code, out.getvalue(), err.getvalue()


# Each runs with no prompt in bypassPermissions: none matches `Bash(git push:*)` or `Bash(gh:*)`.
GUARD_DENIED = [
    "git -C . push --force",
    "git --no-pager push origin main",
    "git -c k=v push origin main",
    "command git push -f",
    'bash -c "git push --force"',
    "cd x && git -C y merge z",
    "/usr/bin/gh pr merge 1",
    # Words split by quoting, a newline or an escape: the shell joins them, a text search does not.
    "git pu''sh -f",
    'git pu"s"h -f',
    'git "pu"sh',
    'echo hi\ngit pu"s"h origin main',
    "git pu\\\nsh -f",
    "git $'pu\\x73h' -f",
    "git send-pack ../o.git main",
    "make push-docs",
    # A command that hides behind a prefix, a wrapper or a shell construct.
    "FOO=1 git push -f",
    "env GIT_TRACE=1 git push -f",
    "sudo git push -f",
    "{ git push -f; }",
    "sleep 1 & git push -f",
    "echo $(git push -f)",
    "git $sub -f",
    "bash -c \"git pu''sh -f\"",
    "\\git push -f",
    "git commit -m 'unbalanced",
]


@pytest.mark.parametrize("command", GUARD_DENIED)
def test_the_guard_denies_the_forms_the_rules_miss(repo, command):
    code, out, err = guard(request(command, repo))
    assert (code, out) == (2, "")
    assert err.startswith(PREFIX)
    assert err.strip() == pm.decide(pm.Call("Bash", command, str(repo)))


# A word in a message, a pattern, a file name or a comment is not a command.
GUARD_QUIET = [
    "pytest -q",
    "git status",
    "git push origin feature",
    'git commit -m "push the button"',
    "rg push",
    "pytest tests -k push",
    "cat docs/push-notes.md",
    "ls # merge notes",
    "git log --grep merge",
    "echo 'unbalanced",
    "git -c core.pager=cat log --grep push",
]


@pytest.mark.parametrize("command", GUARD_QUIET)
def test_the_guard_says_nothing_about_what_the_rules_handle(repo, command):
    # A plain push of a feature branch still reaches the ask rule and the PermissionRequest hook.
    assert guard(request(command, repo)) == (0, "", "")


@pytest.mark.parametrize("command", [*GUARD_DENIED, "git push origin main"])
@pytest.mark.parametrize("role", [None, "", "gm", "PM"], ids=repr)
def test_the_guard_does_nothing_outside_a_pm_session(repo, role, command):
    stdin = io.StringIO(json.dumps(request(command, repo)))
    environ = {} if role is None else {ROLE: role}
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        assert pm.main(GUARD_ARGV, stdin, environ) == 0
    assert (out.getvalue(), err.getvalue()) == ("", "")


def test_decide_denies_send_pack(repo):
    # send-pack pushes like `git push` and is on no approved list.
    message = pm.decide(pm.Call("Bash", "git send-pack ../o.git main", str(repo)))
    assert message is not None
    assert message.startswith(PREFIX)


@pytest.mark.parametrize(
    "payload",
    ["not json", "[]", json.dumps({"tool_name": "Bash", "tool_input": {}, "cwd": "/"})],
    ids=["not-json", "not-an-object", "no-command"],
)
def test_the_guard_denies_a_bad_payload_in_a_pm_session(payload):
    code, out, err = guard(payload)
    assert (code, out) == (2, "")
    assert err.startswith(PREFIX)


def test_the_guard_denies_on_an_internal_error(repo, monkeypatch):
    def broken(_call):
        raise RuntimeError("boom")

    monkeypatch.setattr(pm, "decide", broken)
    code, out, err = guard(request("git push -f", repo))
    assert (code, out) == (2, "")
    assert "internal error" in err


def test_the_guard_denies_a_check_past_the_deadline(repo, monkeypatch):
    def slow(_call):
        raise pm.DeadlineError

    monkeypatch.setattr(pm, "decide", slow)
    code, out, err = guard(request("git push -f", repo))
    assert (code, out) == (2, "")
    assert "took too long" in err


def test_the_guard_ignores_a_tool_that_is_not_bash(repo):
    assert guard(request("", repo, "Edit")) == (0, "", "")


def test_the_guard_runs_as_a_script(repo):
    payload = json.dumps(request("git -C . push --force", repo))
    env = clean_env(**{ROLE: "pm"})
    proc = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), *GUARD_ARGV],
        input=payload,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert (proc.returncode, proc.stdout) == (2, "")
    assert "force push" in proc.stderr


# --- an empty word is a word, never an operator ---------------------------------------------------

# Each pair is a command with empty quotes and the same command without them: the guard must give
# the same answer for both (and not crash on the first).
EMPTY_WORD_PAIRS = [
    ("echo ''", "echo"),
    ('echo ""', "echo"),
    ("cat <<'EOF'\nfoo '' bar\nEOF", "cat <<'EOF'\nfoo bar\nEOF"),
    ("echo $(printf '%s' '')", "echo $(printf '%s')"),
    ("echo $(echo a | tr '\\n' '')", "echo $(echo a | tr '\\n')"),
    ("echo $(echo a | tr '\\n' ' ')", "echo $(echo a | tr '\\n' ' ')"),
    ("git push -f ''", "git push -f"),
    ("echo '' && git push --force", "echo && git push --force"),
    ("gh pr merge ''", "gh pr merge"),
]


def test_an_empty_git_subcommand_does_not_crash_the_guard(repo):
    # `git '' push -f` is not the same command as `git push -f` (git rejects the empty name and
    # pushes nothing), so only the absence of a crash is pinned.
    assert isinstance(pm._is_guarded("git '' push -f"), bool)
    assert "internal error" not in guard(request("git '' push -f", repo))[2]


@pytest.mark.parametrize(("quoted", "bare"), EMPTY_WORD_PAIRS)
def test_empty_quotes_do_not_change_whether_the_guard_looks_at_a_command(quoted, bare):
    assert pm._is_guarded(quoted) == pm._is_guarded(bare)


@pytest.mark.parametrize(
    "command",
    [
        "echo ''",
        'echo ""',
        "cat <<'EOF'\nfoo '' bar\nEOF",
        "echo $(printf '%s' '')",
        "echo $(echo a | tr '\\n' '')",
        "echo $(echo a | tr '\\n' ' ')",
    ],
)
def test_the_guard_says_nothing_about_a_harmless_command_with_empty_quotes(repo, command):
    assert guard(request(command, repo)) == (0, "", "")


@pytest.mark.parametrize(
    "command",
    ["git push -f ''", "echo '' && git push --force", "gh pr merge ''", 'bash -c ""; git push -f'],
)
def test_the_guard_still_denies_a_guarded_command_with_empty_quotes(repo, command):
    code, out, err = guard(request(command, repo))
    assert (code, out) == (2, "")
    assert err.startswith(PREFIX)
    assert "internal error" not in err


def test_the_permission_request_for_a_harmless_command_with_empty_quotes_is_still_denied(repo):
    # The PermissionRequest hook approves only what it understands: quotes are refused, as before.
    assert "not allowed" in denied("echo ''", repo)


def test_an_empty_token_is_a_word_in_a_segment():
    segments = pm._segments(["echo", "", "a"])
    assert [segment.words for segment in segments] == [["echo", "", "a"]]


def test_a_lone_empty_token_is_a_segment_of_its_own():
    assert [segment.words for segment in pm._segments([""])] == [[""]]


@pytest.mark.parametrize(("text", "words"), [("echo '' a", ["echo", "", "a"]), ("''", [""])])
def test_an_empty_word_is_a_word_to_the_guard(text, words):
    assert [command.words for command in guard_commands(text)] == [words]


# A quoted word that merely starts with an operator character is a word, not an operator: the
# guard used to drop it, so a wrapper's `-c` text was never looked at.
@pytest.mark.parametrize(
    "command",
    [
        'bash -c "(git push -f)"',
        'bash -c ";git push --force"',
        'sh -c "&& git push -f"',
        'bash -c "|git push -f"',
        "sh -c '>x git push -f'",
        "eval '(git push -f)'",
        "env sh -c '<x git push -f'",
    ],
)
def test_the_guard_reads_a_wrapper_text_that_starts_with_an_operator_character(repo, command):
    code, out, err = guard(request(command, repo))
    assert (code, out) == (2, "")
    assert err.startswith(PREFIX)


def guard_commands(text):
    """The simple commands the guard reads in a command."""
    return pm._simple_commands(pm._scan(text).tokens)


def test_a_real_operator_still_splits_for_the_guard():
    assert [command.words for command in guard_commands("echo a && git push -f ; ls | tail")] == [
        ["echo", "a"],
        ["git", "push", "-f"],
        ["ls"],
        ["tail"],
    ]


# --- opening a pull request with the normal command -----------------------------------------------

PUNCTUATION = "-_.,:;()/#?!*&|<>[]{}+=@%^~"


def assert_allowed(command, repo):
    assert verdict(fill(command, repo), repo) == {"behavior": "allow"}, command


MIXED_LINES = {
    'gh pr create --title "a" ; echo "b"',
    'gh pr create --fill | tail -n "5"',
    "gh run view 123 --json status;conclusion",
    "gh run view 123 --log | grep error",
    "gh run view 123; rm -rf x",
    "git status && gh run list",
    "gh run view 123 | grep x",
    "git merge --abort; git status",
    "git status; git merge --no-edit origin/main",
    "git merge --no-edit origin/main | tail -n 5",
    "git log | head -n 5 | tail -n 3 && git push origin feature",
    "git push origin feature | head -n 5 | tail -n 3",
    "git fetch origin | head -n 5 | tail -n 3",
    "git merge --no-edit origin/main | head -n 5 | tail -n 3",
    "gh pr create --fill | head -n 5 | tail -n 3",
}


def assert_refused(command, repo):
    message = denied(fill(command, repo), repo)
    if command in MIXED_LINES:
        assert message.startswith(f"{PREFIX} Nothing on this line ran."), command
        assert "This hook does not judge `" in message
    else:
        assert message.startswith(f"{PREFIX} {DENIED}"), command
    return message


# a) a quoted --title -----------------------------------------------------------------------------

TITLE_APPROVED = [
    'gh pr create --title "Add the login form" --body-file body.md',
    "gh pr create --title 'Add the login form' --body-file body.md",
    'gh pr create -t "Add the login form" --fill',
    "gh pr create -t 'Add the login form' --fill",
    'gh pr create --title="Add the login form" --fill',
    "gh pr create --title='Add the login form' --fill",
    'gh pr create --fill --title "Last option"',
    'gh pr create --title "a" --title "b" --fill',
    'gh pr create --title "a | b" --fill',
    'gh pr create --title "x; rm -rf /" --fill',
    'gh pr create --title "a && b || c" --fill',
    'gh pr create --title "a > b < c >> d" --fill',
    'gh pr create --title "(fix) [core] {x}: a, b. c? d! e* f#1 @g %h ^i ~j +k =l -m _n /o &p" --fill',
    "gh pr create --title '(fix) [core] {x}: a, b. c? d! e* f#1 @g %h ^i ~j +k =l' --fill",
    'gh pr create --title "~root and ~-" --fill',
    'gh pr create --title "-x" --fill',
    'gh pr create --title "Don\'t break" --fill',
    "gh pr create --title 'Say \"hi\"' --fill",
    'gh pr create --title="Don\'t break" --fill',
    "gh pr create -t \"it's a 'quoted' word\" --fill",
    'cd {repo} && gh pr create --title "Don\'t | break" --fill 2>&1 | tail -n 5',
    'gh pr create --title "Add login" --fill 2>&1',
    'gh pr create --title "Add login" --fill 2>&1 | tail -n 5',
    'cd {repo} && gh pr create --base main --head feature --title "a | b" --body-file b.md',
    'cd {repo} && gh pr create --title "a; b" --fill 2>&1 | tail -n 5',
    'git push -u origin feature && gh pr create --title "Add login" --fill',
]


@pytest.mark.parametrize("command", TITLE_APPROVED)
def test_a_quoted_title_of_gh_pr_create_is_approved(repo, command):
    assert_allowed(command, repo)


@pytest.mark.parametrize(
    "command",
    [
        'gh pr create --title "a | b; c && d" --fill',
        "gh pr create --title='a > b' --fill",
        "gh pr create -t 'x; rm -rf /' --fill",
    ],
)
def test_the_hook_reads_a_quoted_title_as_one_word_with_no_operator(command):
    words = pm._tokens(command)
    assert any(pm.TITLE_WORD in word for word in words)
    assert not any(pm._is_operator(word) for word in words)
    assert [segment.words for segment in pm._segments(words)] == [words]


def test_every_punctuation_mark_of_the_rule_is_accepted_alone_in_a_title(repo):
    for mark in PUNCTUATION:
        assert_allowed(f'gh pr create --title "a {mark} b" --fill', repo)
        assert_allowed(f"gh pr create --title 'a {mark} b' --fill", repo)


TITLE_REFUSED = [
    'gh pr create --title "a $x" --fill',
    'gh pr create --title "a ${x}" --fill',
    'gh pr create --title "a $(id)" --fill',
    'gh pr create --title "a `id`" --fill',
    "gh pr create --title 'a $x' --fill",
    "gh pr create --title 'a $(id)' --fill",
    "gh pr create --title 'a `id`' --fill",
    'gh pr create --title "a \\b" --fill',
    "gh pr create --title 'a \\b' --fill",
    'gh pr create --title "a\tb" --fill',
    'gh pr create --title "a\nb" --fill',
    'gh pr create --title "a\rb" --fill',
    'gh pr create --title "a\x07b" --fill',
    'gh pr create --title "a\x1bb" --fill',
    'gh pr create --title "a\x7fb" --fill',
    'gh pr create --title "a\x00b" --fill',
    'gh pr create --title "a b" --fill',
    'gh pr create --title "a b" --fill',
    'gh pr create --title "café" --fill',
    'gh pr create --title "" --fill',
    "gh pr create --title '' --fill",
    'gh pr create --title "a" b" --fill',
    'gh pr create --title "a"b --fill',
    'gh pr create --title "a""b" --fill',
    'gh pr create --title "a" "b" --fill',
    "gh pr create --title \"a\" 'b' --fill",
    'gh pr create --title x"a b" --fill',
    'gh pr create --title "a --fill',
    'gh pr create --title "a b"; gh pr merge 12',
    'gh pr create --title "a" ; echo "b"',
    'gh pr create --title "a b" | sh',
    'gh pr create --title "a b" > out',
    'gh pr create --title "a\x02b" --fill',
    "gh pr create --title a\x02 --fill",
    'gh pr create --title "a" --fill\x02',
    "echo \"gh pr create --title 'x'\"",
]


@pytest.mark.parametrize("command", TITLE_REFUSED)
def test_a_title_that_breaks_the_rule_is_refused(repo, command):
    assert_refused(command, repo)


# Quotes anywhere but around the whole value of the title option of gh pr create stay refused.
QUOTES_ELSEWHERE = [
    'gh pr create --body "x" --fill',
    "gh pr create --body 'x' --fill",
    'gh pr create -b "x" --fill',
    'gh pr create --body="x" --fill',
    'gh pr create --title "ok" --body "x"',
    'gh pr create --base "main" --fill',
    'gh pr create --head "feature" --fill',
    'gh pr create --label "bug" --fill',
    'gh pr create --assignee "me" --fill',
    'gh pr create --body-file "b.md"',
    'gh pr create --template "t.md"',
    'gh pr create --repo "Owner/Name" --fill',
    'gh pr create -R "Owner/Name" --fill',
    'gh pr create --fill "x"',
    'gh pr create -dt "x"',
    'gh pr create -t"x"',
    'gh pr create -t="x"',
    'gh pr create --titles "x"',
    'gh pr create --title-x "x"',
    'gh pr create --title -- "x"',
    'gh pr create --title "x" --head "feature"',
    'gh pr create --body-file --title "x"',
    'gh pr create -b -t "x"',
    'gh pr create -F -t "x"',
    'gh pr create --base --title "x"',
    'gh pr create -- --title "x"',
    'gh pr view 12 --title "x"',
    'gh pr view -t "x"',
    'gh pr checks 12 --title "x"',
    'gh pr merge 12 --title "x"',
    'gh pr edit 12 --title "x"',
    'gh issue create --title "x"',
    'git log --title "x"',
    'git log --grep "x"',
    'git push origin feature --title "x"',
    'git push -t "x"',
    'git status --title "x"',
    'echo --title "x"',
    'cd --title "x"',
    'tail --title "x"',
    'gh pr create --fill | tail -n "5"',
    'cd "{repo}" && gh pr create --fill',
]


@pytest.mark.parametrize("command", QUOTES_ELSEWHERE)
def test_a_quote_anywhere_but_around_a_title_is_still_refused(repo, command):
    assert_refused(command, repo)


def test_a_quoted_body_is_sent_to_a_body_file_and_a_quoted_title_is_explained(repo):
    message = assert_refused('gh pr create --title "ok" --body "x"', repo)
    assert "--body-file" in message
    assert "--title" in message


@pytest.mark.parametrize(
    "command",
    [
        'gh pr merge 12 --subject "x"',
        "gh pr merge 12",
        "gh pr merge --auto --squash 12",
        'gh pr comment 12 --body "x"',
        "gh pr close 12",
        "gh pr ready 12",
        "gh issue list",
        "gh api repos/Owner/Name/pulls",
        'gh pr create --title "x" --web',
        'gh pr create --title "x" -w',
        'gh pr create --title "x" --editor',
        'gh pr create --title "x" -e',
        'gh pr create --title "x" --fill --web',
        "gh pr create --fill --web",
        "gh pr create --title $(id)",
        "gh pr create --title `id`",
        "gh pr create --title $TITLE",
        'gh pr create --title "$(id)" --fill',
        'gh pr create --title "`id`" --fill',
        "git push --force origin feature",
        "git push -f origin feature",
        "git push origin +feature",
        "git push --force-with-lease origin feature",
        'git push -f && gh pr create --title "x" --fill',
        'gh pr create --title "x" --fill && git push --force',
        "git push origin main",
    ],
)
def test_what_a_pm_may_never_do_stays_refused_next_to_a_quoted_title(repo, command):
    assert_refused(command, repo)


@pytest.mark.parametrize(
    "command",
    ['git log -- -t "x"', 'git diff -- --title "x"', 'git status -- -t "a b"'],
)
def test_a_quoted_title_after_a_git_double_dash_is_refused(repo, command):
    # Words after `--` are paths to git, so no option check would see the swapped title.
    assert "--title" in assert_refused(command, repo)


# b) a --body-file under the temp dir ---------------------------------------------------------------


@pytest.fixture
def temp_dir(tmp_path, monkeypatch):
    """A private temp dir for body files. The real /tmp is out of play: the hook reads `$TMPDIR` and
    the fixed fallback at decision time, so setting one and moving the other is enough."""
    directory = tmp_path / "tmp"
    directory.mkdir(mode=0o700)
    monkeypatch.setenv("TMPDIR", str(directory))
    monkeypatch.setattr(pm, "STANDARD_TEMP", str(tmp_path / "no-standard-temp"))
    return directory


def body_file(directory, name="body.md", mode=0o600):
    path = directory / name
    path.write_text("body\n")
    path.chmod(mode)
    return path


def outside_file(tmp_path, name="body.md", mode=0o600):
    directory = tmp_path / "outside"
    directory.mkdir(exist_ok=True)
    return body_file(directory, name, mode)


BODY_SPELLINGS = [
    "--body-file {body}",
    "--body-file={body}",
    "-F {body}",
    "-F={body}",
    "-F{body}",
    "-dF {body}",
]


@pytest.mark.parametrize("spelling", BODY_SPELLINGS)
def test_a_body_file_under_the_temp_dir_is_approved_in_every_spelling(repo, temp_dir, spelling):
    body = body_file(temp_dir)
    assert_allowed("gh pr create --fill " + spelling.replace("{body}", str(body)), repo)


def test_the_normal_pr_command_with_a_body_file_in_the_temp_dir_is_approved(repo, temp_dir):
    body = body_file(temp_dir)
    command = (
        'gh pr create --base main --head feature --title "Add the login form" --body-file '
        + str(body)
    )
    assert_allowed(command, repo)
    assert_allowed("cd {repo} && " + command, repo)
    assert_allowed("cd {repo} && " + command + " 2>&1", repo)
    assert_allowed("cd {repo} && " + command + " 2>&1 | tail -n 5", repo)
    assert_allowed(command + " | tail -n 5", repo)


def test_a_body_file_in_the_worktree_is_still_approved_with_a_title(repo):
    assert_allowed('gh pr create --title "Add the login form" --body-file docs/body.md', repo)


@pytest.mark.parametrize("mode", [0o600, 0o400, 0o640, 0o644, 0o700])
def test_a_body_file_nobody_else_can_write_is_approved(repo, temp_dir, mode):
    body = body_file(temp_dir, mode=mode)
    assert_allowed(f"gh pr create --fill --body-file {body}", repo)


@pytest.mark.parametrize("mode", [0o660, 0o620, 0o666, 0o602, 0o662, 0o777])
def test_a_body_file_that_the_group_or_the_world_can_write_is_refused(repo, temp_dir, mode):
    body = body_file(temp_dir, mode=mode)
    assert "inside the worktree" in assert_refused(f"gh pr create --fill --body-file {body}", repo)


def test_a_body_file_outside_the_temp_dir_is_refused(repo, temp_dir, tmp_path):
    body = outside_file(tmp_path)
    assert "inside the worktree" in assert_refused(f"gh pr create --fill --body-file {body}", repo)


def test_the_fixed_tmp_fallback_is_a_temp_dir_too(repo, temp_dir, tmp_path, monkeypatch):
    fixed = tmp_path / "fixed"
    fixed.mkdir(mode=0o700)
    monkeypatch.setattr(pm, "STANDARD_TEMP", str(fixed))
    assert_allowed(f"gh pr create --fill --body-file {body_file(fixed)}", repo)


def test_tmpdir_in_the_hook_environment_is_a_temp_dir_too(repo, temp_dir, tmp_path, monkeypatch):
    other = tmp_path / "other-temp"
    other.mkdir(mode=0o700)
    body = body_file(other)
    assert_refused(f"gh pr create --fill --body-file {body}", repo)
    monkeypatch.setenv("TMPDIR", str(other))
    assert_allowed(f"gh pr create --fill --body-file {body}", repo)


def test_tempfile_is_never_asked_for_the_temp_dir(repo, temp_dir, monkeypatch):
    # tempfile.gettempdir() writes a probe file and reads TEMP and TMP as well as TMPDIR.
    def refuse():
        raise AssertionError("tempfile.gettempdir was called")

    monkeypatch.setattr(tempfile, "gettempdir", refuse)
    monkeypatch.setattr(tempfile, "tempdir", None)
    assert_allowed(f"gh pr create --fill --body-file {body_file(temp_dir)}", repo)


def test_temp_and_tmp_are_not_temp_dirs(repo, temp_dir, tmp_path, monkeypatch):
    other = tmp_path / "from-temp"
    other.mkdir(mode=0o700)
    monkeypatch.setenv("TEMP", str(other))
    monkeypatch.setenv("TMP", str(other))
    assert_refused(f"gh pr create --fill --body-file {body_file(other)}", repo)


def test_a_tmpdir_below_the_home_directory_is_a_temp_dir(repo, temp_dir, monkeypatch):
    scratch = Path(os.environ["HOME"]) / "scratch"
    scratch.mkdir(mode=0o700)
    monkeypatch.setenv("TMPDIR", str(scratch))
    assert_allowed(f"gh pr create --fill --body-file {body_file(scratch)}", repo)


@pytest.mark.parametrize("level", ["home", "parent", "grandparent", "root"])
def test_a_tmpdir_that_is_the_home_directory_or_above_it_is_ignored(
    repo, temp_dir, tmp_path, monkeypatch, level
):
    home = Path(os.environ["HOME"])
    above = {"home": home, "parent": home.parent, "grandparent": home.parent.parent}
    monkeypatch.setenv("TMPDIR", str(above.get(level, Path("/"))))
    inside_home = body_file(home)
    beside_home = outside_file(tmp_path)
    assert_refused(f"gh pr create --fill --body-file {inside_home}", repo)
    assert_refused(f"gh pr create --fill --body-file {beside_home}", repo)


def test_a_tmpdir_that_is_a_symlink_to_the_home_directory_is_ignored(
    repo, temp_dir, tmp_path, monkeypatch
):
    link = tmp_path / "home-link"
    link.symlink_to(os.environ["HOME"])
    monkeypatch.setenv("TMPDIR", str(link))
    assert_refused(f"gh pr create --fill --body-file {body_file(Path(os.environ['HOME']))}", repo)


@pytest.mark.parametrize("value", ["", "/", "relative/dir"])
def test_a_tmpdir_that_is_not_a_usable_temp_dir_is_ignored(
    repo, temp_dir, tmp_path, monkeypatch, value
):
    monkeypatch.setenv("TMPDIR", value)
    body = outside_file(tmp_path)
    assert_refused(f"gh pr create --fill --body-file {body}", repo)


def test_a_temp_dir_that_is_a_symlink_is_followed_once_for_the_root(
    repo, temp_dir, tmp_path, monkeypatch
):
    link = tmp_path / "temp-link"
    link.symlink_to(temp_dir)
    monkeypatch.setenv("TMPDIR", str(link))
    body_file(temp_dir)
    assert_allowed(f"gh pr create --fill --body-file {link}/body.md", repo)


def test_the_temp_dir_itself_is_not_a_body_file(repo, temp_dir):
    assert_refused(f"gh pr create --fill --body-file {temp_dir}", repo)


@pytest.mark.parametrize(
    "path",
    [
        "{temp}/missing.md",
        "{temp}/",
        "{temp}/subdir",
        "{temp}/fifo",
        "{temp}/..",
        "{temp}/../outside/body.md",
        "{temp}/sub/../body.md",
        "{temp}/./../outside/body.md",
        "/tmp/../etc/passwd",
        "/etc/passwd",
        "/tmp/../../etc/passwd",
        "~/body.md",
    ],
)
def test_a_body_path_that_is_not_a_plain_file_in_the_temp_dir_is_refused(
    repo, temp_dir, tmp_path, path
):
    body_file(temp_dir)
    (temp_dir / "subdir").mkdir()
    (temp_dir / "sub").mkdir()
    os.mkfifo(temp_dir / "fifo")
    outside_file(tmp_path)
    command = "gh pr create --fill --body-file " + path.replace("{temp}", str(temp_dir))
    assert "inside the worktree" in assert_refused(command, repo)


def test_a_symlink_in_the_temp_dir_is_refused_even_when_it_points_inside(repo, temp_dir):
    target = body_file(temp_dir, "real.md")
    (temp_dir / "link.md").symlink_to(target)
    assert_allowed(f"gh pr create --fill --body-file {target}", repo)
    assert_refused(f"gh pr create --fill --body-file {temp_dir}/link.md", repo)


def test_a_hardlink_in_the_temp_dir_to_a_file_outside_it_is_refused(repo, temp_dir, tmp_path):
    target = outside_file(tmp_path, "profile")
    os.link(target, temp_dir / "hl.md")
    assert os.stat(target).st_nlink == 2
    message = assert_refused(f"gh pr create --fill --body-file {temp_dir}/hl.md", repo)
    assert "hard link" in message


def test_a_hardlink_to_a_file_in_the_home_directory_is_refused(repo, temp_dir):
    home = Path(os.environ["HOME"])
    secret = body_file(home, ".profile")
    os.link(secret, temp_dir / "hl.md")
    assert_refused(f"gh pr create --fill --body-file {temp_dir}/hl.md", repo)


def test_a_file_with_one_link_is_approved(repo, temp_dir):
    body = body_file(temp_dir)
    assert os.stat(body).st_nlink == 1
    assert_allowed(f"gh pr create --fill --body-file {body}", repo)


def test_a_symlink_to_a_ssh_key_is_refused(repo, temp_dir):
    ssh = Path(os.environ["HOME"]) / ".ssh"
    ssh.mkdir(parents=True)
    key = ssh / "id_rsa"
    key.write_text("secret\n")
    key.chmod(0o600)
    (temp_dir / "innocent.md").symlink_to(key)
    assert_refused(f"gh pr create --fill --body-file {temp_dir}/innocent.md", repo)
    assert_refused(f"gh pr create --fill --body-file {key}", repo)
    assert_refused("gh pr create --fill --body-file ~/.ssh/id_rsa", repo)


def test_a_symlink_to_a_file_outside_the_temp_dir_is_refused(repo, temp_dir, tmp_path):
    target = outside_file(tmp_path)
    (temp_dir / "link.md").symlink_to(target)
    assert_refused(f"gh pr create --fill --body-file {temp_dir}/link.md", repo)


def test_a_file_reached_through_a_symlinked_folder_that_leaves_the_temp_dir_is_refused(
    repo, temp_dir, tmp_path
):
    outside_file(tmp_path)
    (temp_dir / "folder").symlink_to(tmp_path / "outside")
    assert_refused(f"gh pr create --fill --body-file {temp_dir}/folder/body.md", repo)


def test_a_body_file_that_another_user_owns_is_refused(repo, temp_dir, monkeypatch):
    body = body_file(temp_dir)
    assert_allowed(f"gh pr create --fill --body-file {body}", repo)
    other_user = os.getuid() + 1
    monkeypatch.setattr(pm.os, "getuid", lambda: other_user)
    assert_refused(f"gh pr create --fill --body-file {body}", repo)


@pytest.mark.parametrize("name", [".env", ".env.local", ".ssh/id_rsa"])
def test_a_body_file_that_deny_secrets_would_block_is_refused_in_the_temp_dir(repo, temp_dir, name):
    (temp_dir / name).parent.mkdir(exist_ok=True)
    body = body_file(temp_dir, name)
    assert_refused(f"gh pr create --fill --body-file {body}", repo)


@pytest.mark.parametrize("option", ["--template", "-T", "--recover", "--template=", "--recover="])
def test_template_and_recover_still_take_relative_paths_only(repo, temp_dir, option):
    body = body_file(temp_dir)
    separator = "" if option.endswith("=") else " "
    assert "inside the worktree" in assert_refused(
        f"gh pr create --fill {option}{separator}{body}", repo
    )


@pytest.mark.parametrize(
    "command", ["gh pr view 12 --body-file {body}", "gh pr checks 12 -F {body}"]
)
def test_a_temp_body_file_is_checked_on_every_gh_pr_command_the_same_way(repo, temp_dir, command):
    body = body_file(temp_dir, mode=0o666)
    assert_refused(command.replace("{body}", str(body)), repo)


def test_a_missing_body_file_name_is_still_refused(repo, temp_dir):
    for command in (
        "gh pr create --fill --body-file",
        "gh pr create --fill -F",
        "gh pr create --fill --body-file -",
    ):
        assert_refused(command, repo)


# c) --repo / -R ---------------------------------------------------------------------------------


# The privacy scan reads a user, an at sign and a dotted host as an email address; these are git
# remote URLs, not addresses, so they are joined from parts.
def scp_url(user: str, host: str, path: str) -> str:
    return f"{user}@{host}:{path}"


# Same reason as scp_url: a git remote URL, not an email address.
def ssh_url(user: str, host: str, path: str) -> str:
    return f"ssh://{user}@{host}{path}"


# Same reason as scp_url: a git remote URL with a login in it, not an email address.
def https_login_url(login: str, host: str, path: str) -> str:
    return f"https://{login}@{host}{path}"


def set_origin(repo, url):
    git(repo, "config", "remote.origin.url", url)


@pytest.mark.parametrize(
    ("url", "slug"),
    [
        ("https://github.com/Owner/Name.git", "owner/name"),
        ("https://github.com/Owner/Name", "owner/name"),
        (scp_url("git", "github.com", "Owner/Name.git"), "owner/name"),
        (scp_url("git", "github.com", "Owner/Name"), "owner/name"),
        (ssh_url("git", "github.com", "/Owner/Name.git"), "owner/name"),
        (ssh_url("git", "github.com", "/Owner/Name"), "owner/name"),
        ("https://GitHub.com/OWNER/name.git", "owner/name"),
        ("https://github.com/o-w_n/a.b-c_d.git", None),
        ("https://github.com/o-w/a.b-c_d.git", "o-w/a.b-c_d"),
        ("https://github.com/Owner/Name.git.git", "owner/name.git"),
        ("https://github.com/Owner/.git", None),
        ("https://github.com/Owner/..", None),
        ("https://github.com/Owner/Name/", None),
        ("https://github.com/Owner/Name/extra", None),
        ("https://github.com/Owner", None),
        ("https://github.com//Name", None),
        (https_login_url("user:token", "github.com", "/Owner/Name.git"), None),
        ("https://github.com:443/Owner/Name.git", None),
        ("http://github.com/Owner/Name.git", None),
        ("git://github.com/Owner/Name.git", None),
        (scp_url("git", "github.com", "Owner/Name/extra"), None),
        (scp_url("git", "github.com", "/Owner/Name"), None),
        (scp_url("other", "github.com", "Owner/Name"), None),
        (ssh_url("git", "github.com:22", "/Owner/Name.git"), None),
        (ssh_url("other", "github.com", "/Owner/Name.git"), None),
        ("https://gitlab.com/Owner/Name.git", None),
        ("https://github.com.evil.example/Owner/Name.git", None),
        ("https://evil.example/github.com/Owner/Name.git", None),
        ("https://github.example.com/Owner/Name.git", None),
        (scp_url("git", "github.com.evil.test", "Owner/Name.git"), None),
        (scp_url("git", "gitlab.test", "Owner/Name.git"), None),
        ("/home/user/origin.git", None),
        ("file:///home/user/Owner/Name.git", None),
        ("", None),
        ("Owner/Name", None),
        ("github.com/Owner/Name", None),
        ("https://github.com/Owner/Na me", None),
        ("https://github.com/Owner/Name\\n", None),
    ],
)
def test_the_github_forms_of_a_remote_are_parsed_and_nothing_else(url, slug):
    assert pm._github_slug(url) == slug


ORIGINS = [
    "https://github.com/Owner/Name.git",
    "https://github.com/Owner/Name",
    scp_url("git", "github.com", "Owner/Name.git"),
    scp_url("git", "github.com", "Owner/Name"),
    ssh_url("git", "github.com", "/Owner/Name.git"),
    ssh_url("git", "github.com", "/Owner/Name"),
    "https://github.com/owner/NAME.git",
]
REPO_OPTIONS = [
    "--repo Owner/Name",
    "-R Owner/Name",
    "--repo=Owner/Name",
    "--repo owner/name",
    "-R OWNER/NAME",
]


@pytest.mark.parametrize("origin", ORIGINS)
@pytest.mark.parametrize("option", REPO_OPTIONS)
def test_repo_naming_the_origin_is_approved(repo, origin, option):
    set_origin(repo, origin)
    assert_allowed(f"gh pr create --fill {option}", repo)


@pytest.mark.parametrize("sub", ["create --fill", "view 12", "checks 12 --watch"])
def test_repo_naming_the_origin_is_approved_for_create_view_and_checks(repo, sub):
    set_origin(repo, "https://github.com/Owner/Name.git")
    assert_allowed(f"gh pr {sub} --repo Owner/Name", repo)


def test_the_normal_pr_command_with_repo_and_title_and_temp_body_is_approved(repo, temp_dir):
    set_origin(repo, scp_url("git", "github.com", "Owner/Name.git"))
    body = body_file(temp_dir)
    command = (
        "gh pr create --repo Owner/Name --base main --head feature "
        f'--title "Add the login form" --body-file {body}'
    )
    assert_allowed("cd {repo} && " + command + " 2>&1 | tail -n 5", repo)


@pytest.mark.parametrize(
    "option",
    [
        "--repo Other/Name",
        "--repo Owner/Other",
        "-R Other/Name",
        "--repo=Owner/Other",
        "--repo OwnerName",
        "--repo Owner/Name/x",
        "--repo Owner/Name.git",
        "--repo github.com/Owner/Name",
        "--repo https://github.com/Owner/Name",
        f"--repo {scp_url('git', 'github.com', 'Owner/Name')}",
        "--repo example.com/Owner/Name",
        "--repo ~/Name",
        "--repo=",
        "--repo",
        "-R",
        "-ROwner/Name",
        "-R=Owner/Name",
        "-dR Owner/Name",
        "-dROwner/Name",
        "--repo -x/y",
    ],
)
def test_repo_that_is_not_exactly_the_origin_is_refused(repo, option):
    set_origin(repo, "https://github.com/Owner/Name.git")
    assert "another repository" in assert_refused(f"gh pr create --fill {option}", repo)


@pytest.mark.parametrize(
    "origin",
    [
        "https://gitlab.com/Owner/Name.git",
        "https://github.com.evil.example/Owner/Name.git",
        "https://github.example.com/Owner/Name.git",
        scp_url("git", "gitlab.test", "Owner/Name.git"),
        https_login_url("user:token", "github.com", "/Owner/Name.git"),
        "https://github.com/Owner/Name/",
        "https://github.com/Other/Name.git",
        "/home/user/Owner/Name.git",
    ],
)
def test_repo_is_refused_when_the_origin_is_not_a_github_remote_of_that_repo(repo, origin):
    set_origin(repo, origin)
    assert "another repository" in assert_refused("gh pr create --fill --repo Owner/Name", repo)


def test_repo_is_refused_when_there_is_no_origin(repo):
    git(repo, "remote", "remove", "origin")
    assert "another repository" in assert_refused("gh pr create --fill --repo Owner/Name", repo)


def test_repo_is_refused_when_origin_is_rewritten_to_another_repository(repo):
    set_origin(repo, "https://github.com/Owner/Name.git")
    git(repo, "config", "url.https://github.com/Other/.insteadOf", "https://github.com/Owner/")
    assert "another repository" in assert_refused("gh pr create --fill --repo Owner/Name", repo)
    assert "another repository" in assert_refused("gh pr create --fill --repo Other/Name", repo)


def test_repo_is_refused_in_a_directory_that_is_not_a_repository(repo, tmp_path):
    set_origin(repo, "https://github.com/Owner/Name.git")
    plain = tmp_path / "plain"
    plain.mkdir()
    assert_refused(f"cd {plain} && gh pr create --fill --repo Owner/Name", repo)
    assert_refused("gh pr create --fill --repo Owner/Name", plain)


def test_repo_is_checked_in_every_directory_a_cd_may_lead_to(repo, tmp_path):
    set_origin(repo, "https://github.com/Owner/Name.git")
    other = tmp_path / "other"
    subprocess.run(["git", "init", "-q", str(other)], check=True, env=clean_env())
    git(other, "remote", "add", "origin", "https://github.com/Else/Where.git")
    assert_allowed("cd {repo} && gh pr create --fill --repo Owner/Name", repo)
    assert "another repository" in assert_refused(
        f"cd {other} && gh pr create --fill --repo Owner/Name", repo
    )
    assert "another repository" in assert_refused(
        f"cd {other} && gh pr create --fill --repo Else/Where", repo
    )


def test_repo_is_refused_when_a_git_variable_could_change_what_git_reads(repo, monkeypatch):
    set_origin(repo, "https://github.com/Owner/Name.git")
    monkeypatch.setenv("GIT_DIR", str(repo / ".git"))
    assert "GIT_DIR" in assert_refused("gh pr create --fill --repo Owner/Name", repo)


def test_repo_asks_git_with_its_timeout_and_a_hang_refuses(repo, monkeypatch):
    set_origin(repo, "https://github.com/Owner/Name.git")

    def hang(*_args, **kwargs):
        assert kwargs["timeout"] == pm.GIT_TIMEOUT
        raise subprocess.TimeoutExpired("git", kwargs["timeout"])

    monkeypatch.setattr(pm.hook_support, "run_reaped", hang)
    assert_refused("gh pr create --fill --repo Owner/Name", repo)


def test_repo_never_runs_gh_or_the_network(repo, monkeypatch):
    set_origin(repo, "https://github.com/Owner/Name.git")
    real_run = pm.hook_support.run_reaped
    seen = []

    def watch(args, *rest, **kwargs):
        seen.append(list(args))
        return real_run(args, *rest, **kwargs)

    monkeypatch.setattr(pm.hook_support, "run_reaped", watch)
    assert_allowed("gh pr create --fill --repo Owner/Name", repo)
    assert seen
    assert {call[0] for call in seen} == {"git"}
    assert not any(word in call for call in seen for word in ("fetch", "ls-remote", "push", "pull"))


def test_a_command_without_repo_does_not_ask_git_about_origin(repo, monkeypatch):
    def fail(*_args, **_kwargs):
        raise AssertionError("git was run")

    monkeypatch.setattr(pm.hook_support, "run_reaped", fail)
    assert_allowed('gh pr create --title "Add login" --fill', repo)


# the hints and the role text -----------------------------------------------------------------------

ROLE_TEXT = (SCRIPT.parents[1] / "agents" / "project-manager.md").read_text()


def test_the_gh_hint_says_what_is_approved_now(repo):
    message = assert_refused("gh pr create --fill --body 'x'", repo)
    assert "--title" in message
    assert "--body-file" in message
    assert "/tmp or $TMPDIR" in message
    assert "--repo" in message


def test_a_refused_body_file_says_the_worktree_and_the_temp_dir_are_the_choices(repo):
    message = assert_refused("gh pr create --fill --body-file /etc/passwd", repo)
    assert "inside the worktree" in message
    assert "/tmp or $TMPDIR" in message


TITLE_RULE = (
    "a double- or single-quoted --title of ASCII letters, digits, spaces and plain punctuation,"
    " with no `$`, backtick, backslash or the quote it is wrapped in"
)


def test_the_role_text_says_what_the_hook_approves():
    assert "`--title`" in ROLE_TEXT
    assert "`--body-file`" in ROLE_TEXT
    assert "`/tmp`" in ROLE_TEXT
    assert "`$TMPDIR`" in ROLE_TEXT


def test_the_role_text_and_the_gh_hint_state_the_title_rule_exactly():
    assert TITLE_RULE in " ".join(ROLE_TEXT.replace("`--title`", "--title").split())
    assert TITLE_RULE in pm.GH_HINT.replace("`--title`", "--title")


def test_the_manager_skill_names_the_pr_commands_the_hook_approves():
    skill = (SCRIPT.parents[1] / "skills" / "manager" / "SKILL.md").read_text()
    text = " ".join(skill.split())
    assert "`gh pr create`, `gh pr view` and `gh pr checks`" in text
    assert "refuses everything else" in text


def test_the_role_text_no_longer_sends_the_body_to_a_file_in_the_repo():
    assert "Write a PR body to a file in the repo" not in ROLE_TEXT


def test_the_role_text_keeps_its_other_rules():
    assert "not retried or rephrased" in ROLE_TEXT


# The PM role text on Claude Code and its two OpenCode copies (the override and the rendered
# content) say what the hook approves; the hook now approves a plain fetch and a PR body PATCH.
ROLE_TEXT_COPIES = [
    SCRIPT.parents[1] / "agents" / "project-manager.md",
    SCRIPT.parents[1] / "opencode" / "overrides" / "agents" / "project-manager.md",
    SCRIPT.parents[1] / "opencode" / "content" / "agents" / "project-manager.md",
]
ROLE_TEXT_FETCH = "a plain `git fetch [-q] [<remote>] [<branch>...]` of a configured remote"
ROLE_TEXT_PATCH = (
    "`gh api -X PATCH repos/<this repo's origin>/pulls/<n> -F body=@<file>` for a PR body only"
)
ROLE_TEXT_BASE = "a base change stays with the GM"


@pytest.mark.parametrize(
    "path", ROLE_TEXT_COPIES, ids=["claude", "opencode-override", "opencode-content"]
)
def test_every_copy_of_the_role_text_names_the_approved_fetch_and_pr_body_patch(path):
    text = " ".join(path.read_text().split())
    assert "(not `git fetch`)" not in text
    assert ROLE_TEXT_FETCH in text
    assert ROLE_TEXT_PATCH in text
    assert ROLE_TEXT_BASE in text
    assert "same body-file rules as `--body-file`" in text


@pytest.mark.parametrize(
    "path", ROLE_TEXT_COPIES, ids=["claude", "opencode-override", "opencode-content"]
)
def test_every_copy_of_the_role_text_lists_git_fetch_among_the_commands_that_ask(path):
    text = " ".join(path.read_text().split())
    assert "`git push`, `git merge`, `git fetch` and `gh`" in text


# --- a redirect is not the start of another command -----------------------------------------------

# Each hides a push or a merge behind a redirect: the word after the redirect used to be read as
# the command (or, in the middle, the push landed in another part), and in bypassPermissions the
# guard is the only check that runs.
GUARD_REDIRECT_DENIED = [
    "2>&1 gh pr merge 1",
    ">out gh pr merge 1",
    "</dev/null git push -f",
    "FOO=1 2>/dev/null gh pr merge",
    "git 2>/dev/null push -f",
    # A redirect at the end and one in the middle, for both commands.
    "git push -f 2>&1",
    "gh pr merge 1 2>&1",
    "git push 2>/dev/null -f",
    "gh pr merge 2>/dev/null 1",
    "git push -f >out",
    "gh pr merge 1 >>log 2>&1",
    # The other redirect operators, and a redirect with its fd or a `{fd}` word.
    ">>out git push -f",
    "<<<text git push -f",
    "&>out gh pr merge 1",
    "&>>out gh pr merge 1",
    ">|out gh pr merge 1",
    "<>out gh pr merge 1",
    ">&2 gh pr merge 1",
    "<&0 gh pr merge 1",
    "{fd}>out gh pr merge 1",
    "2>out 1>&2 git push -f",
    # Assignments, redirects and wrappers in any order.
    "FOO=1 2>&1 BAR=2 gh pr merge 1",
    "2>&1 FOO=1 gh pr merge 1",
    "FOO=1 BAR=2 2>&1 git push -f",
    "2>&1 env gh pr merge 1",
    "nice -n 5 2>/dev/null git push -f",
    "2>&1 sudo git push -f",
    "env 2>&1 gh pr merge 1",
    'bash -c "2>&1 gh pr merge 1"',
    "sh -c '>x git push -f'",
    # After a separator or a background `&`, and inside a group.
    "echo hi; 2>&1 gh pr merge 1",
    "echo hi && >out git push -f",
    "sleep 1 & 2>&1 gh pr merge 1",
    "{ 2>&1 gh pr merge 1; }",
    "(2>&1 git push -f)",
    "echo hi |& 2>&1 gh pr merge 1",
]


@pytest.mark.parametrize("command", GUARD_REDIRECT_DENIED)
def test_a_redirect_does_not_hide_a_guarded_command(command):
    assert pm._is_guarded(command)


@pytest.mark.parametrize("command", GUARD_REDIRECT_DENIED)
def test_the_guard_denies_a_guarded_command_behind_a_redirect(repo, command):
    code, out, err = guard(request(command, repo))
    assert (code, out) == (2, "")
    assert err.startswith(PREFIX)
    assert err.strip() == pm.decide(pm.Call("Bash", command, str(repo)))


# A redirect on a command that is not a push, a merge or gh stays quiet, as it always did.
@pytest.mark.parametrize(
    "command",
    [
        "echo hi 2>&1",
        "grep gh file 2>/dev/null",
        "ls >out",
        "cat <in",
        "2>&1 echo hi",
        ">out echo hi",
        "FOO=1 2>/dev/null ls",
        "ls >out 2>&1; cat <in",
        "echo hi >&2",
        "ls &>out",
        "cat <<<text",
    ],
)
def test_a_redirect_on_a_harmless_command_stays_unguarded(repo, command):
    assert not pm._is_guarded(command)
    assert guard(request(command, repo)) == (0, "", "")


# What the strict reading (the one that approves commands) does with the same operators: it
# refuses them, so a redirect never gets a command approved.
STRICT_REDIRECT_TOKENS = [
    ["git", "push", "-f", ">", "out"],
    ["2", ">", "out", "gh", "pr", "merge", "1"],
    ["gh", "pr", "view", "<", "in"],
    ["echo", "hi", ">>", "out"],
    ["echo", "hi", "&>", "out"],
    ["echo", "hi", "&"],
]


@pytest.mark.parametrize("tokens", STRICT_REDIRECT_TOKENS)
def test_the_strict_reading_still_refuses_a_redirect_operator(tokens):
    with pytest.raises(pm.Unsupported):
        pm._segments(tokens)


@pytest.mark.parametrize(
    "command", ["gh pr view 1 >out", "gh pr view 1 <in", "gh pr checks 1 &>out"]
)
def test_a_redirect_still_gets_no_command_approved(command, repo):
    assert "not allowed" in denied(command, repo)


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("2>&1 gh pr merge 1", [["gh", "pr", "merge", "1"]]),
        (">out gh pr", [["gh", "pr"]]),
        ("< /dev/null git push -f", [["git", "push", "-f"]]),
        ("git 2>/dev/null push -f", [["git", "push", "-f"]]),
        ("{fd}>out git push", [["git", "push"]]),
        ("git push 2>&1 -f", [["git", "push", "-f"]]),
        ("echo 2x>out", [["echo", "2x"]]),
        # Only digits written right before the operator are a descriptor.
        ("echo 3 2>a > b", [["echo", "3"]]),
        ("echo x > a 3>b", [["echo", "x"]]),
        # No target: drop the operator and nothing else.
        ("ls >", [["ls"]]),
        # A lone `&`, a pipe and a group still split.
        ("sleep 1 & git push", [["sleep", "1"], ["git", "push"]]),
        ("a |& git push", [["a"], ["git", "push"]]),
        ("a | >out git push", [["a"], ["git", "push"]]),
    ],
)
def test_a_redirect_does_not_split_a_command_for_the_guard(text, words):
    assert [command.words for command in guard_commands(text)] == words


@pytest.mark.parametrize("command", ["ls >", "2>", "git push -f >", "git push -f 2>&1 >"])
def test_a_redirect_with_no_target_does_not_crash_the_guard(repo, command):
    assert isinstance(pm._is_guarded(command), bool)
    assert "internal error" not in guard(request(command, repo))[2]


@pytest.mark.parametrize("command", ["git push -f >", "> ; git push -f"])
def test_a_redirect_with_no_target_still_leaves_a_push_guarded(command):
    assert pm._is_guarded(command)


# --- a digit before a redirect is a descriptor or an argument, by its spacing ---------------------

# `2>f` makes `2` a descriptor, `2 >f` makes it an argument (the value of `-C` here).
GUARD_DESCRIPTOR_OR_ARGUMENT = [
    "git -C 2 >f push -f",
    "git -c 2 >f push -f",
    "git --git-dir 2 >f push -f",
    "git -C 2 2>f push -f",
    "git -C {fd} >f push -f",
    "2>&1 gh pr merge 1",
]


@pytest.mark.parametrize("command", GUARD_DESCRIPTOR_OR_ARGUMENT)
def test_a_digit_before_a_redirect_does_not_hide_a_guarded_command(repo, command):
    assert pm._is_guarded(command)
    code, out, err = guard(request(command, repo))
    assert (code, out) == (2, "")
    assert err.strip() == pm.decide(pm.Call("Bash", command, str(repo)))


@pytest.mark.parametrize(
    "command",
    [
        "echo 2 >f",
        "ls 2>/dev/null",
        "echo 2 3 >f 2>&1",
        "git -C 2 >f log",
        # With a space, the digit is a word: bash runs a command named `2`, or git's subcommand `2`.
        "2 >&1 gh pr merge 1",
        "FOO=1 2 >/dev/null git push -f",
        "git -C 2 >f 2 >g push -f",
    ],
)
def test_a_digit_before_a_redirect_on_a_harmless_command_stays_unguarded(repo, command):
    assert not pm._is_guarded(command)
    assert guard(request(command, repo)) == (0, "", "")


@pytest.mark.parametrize(
    ("text", "words"), [("git 2>f push", ["git", "push"]), ("git 2 >f push", ["git", "2", "push"])]
)
def test_a_digit_is_a_descriptor_only_when_written_against_the_redirect(text, words):
    assert [command.words for command in guard_commands(text)] == [words]


# --- the word after a redirect operator is its target, and a quoted operator is a word ------------

# A quoted operator after a redirect (`>"|"`) is its target, a file name.
GUARD_QUOTED_OPERATOR_TARGET = [
    'git >"|" push -f',
    'git >";" push -f',
    'git >"&" push -f',
    'git >"(" push -f',
    'git >")" push -f',
    'git >"&&" push -f',
    'git >">" push -f',
    'git >">(" push -f',
    'gh >"|" pr merge 1',
    'git 2>"||" push -f',
]

# A quoted `">"` is a word, not a redirect: the separator after it is a real one.
GUARD_QUOTED_REDIRECT_BEFORE_SEPARATOR = [
    'echo git ">" ; gh pr merge 1',
    'echo ">" && git push -f',
    'echo ">" |& env gh pr merge 1',
    'echo ">" | git push -f',
    'echo "<" ; git push -f',
    'echo 2 ">" ; gh pr merge 1',
]

# `<<- EOF` is `<<-` with the delimiter EOF, and `<< - EOF` is `<<` with the delimiter `-` (and an
# argument EOF). With no delimiter line, the heredoc has no end: the git word guards.
GUARD_HEREDOC_DASH = [
    "git <<- EOF push -f",
    "git << - push -f",
    "git <<- EOF push -f\nEOF",
    "gh <<- X pr merge 1",
]

# Each digit or `{fd}` word before a redirect is a descriptor or an argument, on its own.
GUARD_MIXED_DESCRIPTORS = [
    "git --namespace 2 >f 2>g push -f",
    "git -C 2 >f 2>&1 push -f",
    "git -C 2 2>f -c 3 >g push -f",
    "git -C 2 >a 2>b 2>c 2>d 2>e 2>f push -f",  # six candidates, the most that are enumerated
]

# Process substitution after a redirect is a command; a quoted `>(` is a file name.
GUARD_PROCESS_SUBSTITUTION = [
    "cat < <(git push -f)",
    "echo > >(gh pr merge 1)",
    "tee >(git push -f)",
]

# Many redirects (the old readings stopped at seven): each is read where it is written.
GUARD_PAST_THE_CAP = [
    "git -C 2 >a 2>b 2>c 2>d 2>e 2>f 2>g push -f",
    "env gh 1>a 2>b 3>c 4>d 5>e 6>f 7>g",
]


@pytest.mark.parametrize(
    "command",
    [
        *GUARD_QUOTED_OPERATOR_TARGET,
        *GUARD_QUOTED_REDIRECT_BEFORE_SEPARATOR,
        *GUARD_HEREDOC_DASH,
        *GUARD_MIXED_DESCRIPTORS,
        *GUARD_PROCESS_SUBSTITUTION,
        *GUARD_PAST_THE_CAP,
    ],
)
def test_the_guard_denies_a_push_behind_an_ambiguous_redirect(repo, command):
    assert pm._is_guarded(command)
    code, out, err = guard(request(command, repo))
    assert (code, out) == (2, "")
    assert err.strip() == pm.decide(pm.Call("Bash", command, str(repo)))


@pytest.mark.parametrize(
    "command",
    [
        "echo hi 2>&1",
        "grep gh f 2>/dev/null",
        "ls >out",
        "cat <in",
        "echo 2 >f",
        "cat <<- EOF",
        "cat << - x",
        'ls >"|" x',
        'echo >">(" x',
        "cat < <(ls)",
        "echo 2 >a 2>b 2>c 2>d 2>e 2>f 2>g 2>h",
    ],
)
def test_an_ambiguous_redirect_on_a_harmless_command_stays_unguarded(repo, command):
    assert not pm._is_guarded(command)
    assert guard(request(command, repo)) == (0, "", "")


@pytest.mark.parametrize(
    ("text", "words"),
    [
        # A quoted operator after a redirect is its target; an unquoted one is an operator (bash
        # calls it a syntax error), so the guard reads on past it.
        ('ls >";" git push', [["ls", "git", "push"]]),
        ("ls > ; git push", [["ls"], ["git", "push"]]),
        ('git >"|" push -f', [["git", "push", "-f"]]),
        ("cat < <(git)", [["cat"]]),
        # `<<-` is one operator only when written as one; `<< -` has the delimiter `-`.
        ("cat <<- EOF x\nEOF", [["cat", "x"]]),
        ("cat << - EOF x\n-", [["cat", "EOF", "x"]]),
        ("cat <<-EOF x\n\tEOF", [["cat", "x"]]),
    ],
)
def test_the_word_after_a_redirect_is_its_target(text, words):
    assert [command.words for command in guard_commands(text)] == words


def test_many_redirects_on_a_harmless_git_command_stay_unguarded(repo):
    # The old readings stopped at six ambiguous words and fell back to the git word here.
    assert_unguarded("git status 2>a 2>b 2>c 2>d 2>e 2>f 2>g", repo)


# --- a quoted redirect operator is a word -------------------------------------------------------

# A quoted operator after a valued option (`-C ">"`) is the option's folder: a push runs when a
# folder with that name exists.
GUARD_QUOTED_OPERATOR_VALUE = [
    'git -C ">" push -f',
    'git -c ">" push -f',
    'git --namespace ">" push -f',
    'git --git-dir ">" merge x',
    'FOO=1 git -C ">" push -f',
    '2>&1 git -C ">" push -f',
    'env git -C ">" push -f',
    'echo hi; git -C "<" send-pack x',
]


@pytest.mark.parametrize("command", GUARD_QUOTED_OPERATOR_VALUE)
def test_a_git_segment_with_a_redirect_and_a_push_word_is_guarded(repo, command):
    assert pm._is_guarded(command)
    code, out, err = guard(request(command, repo))
    assert (code, out) == (2, "")
    assert err.strip() == pm.decide(pm.Call("Bash", command, str(repo)))


@pytest.mark.parametrize(
    "command",
    [
        "git log 2>&1",
        'git -C ">" log',
        "git status >out",
        "git push-notes >out",
        "echo push 2>&1",
        "ls >out; git log",
        # `push` is the pattern of --grep.
        "git log --grep push 2>&1",
    ],
)
def test_a_git_segment_with_a_redirect_and_no_push_word_stays_unguarded(repo, command):
    assert not pm._is_guarded(command)
    assert guard(request(command, repo)) == (0, "", "")


# --- the guard reads quoting, substitutions, heredocs and wrappers as bash does -------------------


def assert_guarded(command, repo):
    """The guard runs decide() on the command and blocks it with decide()'s refusal."""
    assert pm._is_guarded(command), command
    code, out, err = guard(request(command, repo))
    assert (code, out) == (2, ""), command
    assert err.strip() == pm.decide(pm.Call("Bash", command, str(repo)))


def assert_unguarded(command, repo):
    """The guard leaves the command alone: no output, so the normal rules apply."""
    assert not pm._is_guarded(command), command
    assert guard(request(command, repo)) == (0, "", ""), command


# A quoted operator is a word: as the value of a git option it is a folder name, and bash pushes.
GUARD_QUOTED_SEPARATOR = [
    *(f'git {option} "{operator}" push -f' for option in ("-C", "-c") for operator in ";|&()"),
    *(f"git -C '{operator}' push -f" for operator in (";", "|", "&", "(", ")", "&&", "||")),
    'git -C "&&" push -f',
    'git -C "||" push -f',
    'git --namespace ";" push -f',
    'git --git-dir "|" merge x',
    'git --work-tree "&&" push -f',
    'git --super-prefix "(" push -f',
    'env git -C ";" push -f',
    'FOO=1 git -C ";" send-pack x',
    'echo hi; git -C ";" push -f',
    "git -C \\; push -f",
]


@pytest.mark.parametrize("command", GUARD_QUOTED_SEPARATOR)
def test_a_quoted_separator_does_not_split_a_guarded_command(repo, command):
    assert_guarded(command, repo)


GUARD_SUBSTITUTION = [
    'echo "$(git push -f)"',
    "echo `git push -f`",
    'echo "`git push -f`"',
    "x=$(gh pr merge 1)",
    "cat <(git push -f)",
    "echo hi > >(git push -f)",
    "echo hi >(gh pr merge 1)",
    "cat < <(git push -f)",
    # Nested.
    "echo $(echo $(git push -f))",
    'echo "$(echo "$(gh pr merge 1)")"',
    "echo `echo \\`git push -f\\``",
    "echo $(echo `gh pr merge 1`)",
    # Arithmetic, and a substitution inside a parameter expansion.
    "echo $(( $(git push -f) + 1 ))",
    "echo $((git push -f) )",
    "echo ${x:-$(git push -f)}",
    'echo "${x:-$(gh pr merge 1)}"',
    # A `#` inside `${...}` is not a comment.
    "echo ${x:- #}; git push -f",
    # A redirect target and an assignment value are read too.
    'echo >"$(git push -f)"',
    "echo >$(git push -f)",
    "FOO=$(git push -f) ls",
    # A command word that a substitution or a variable makes.
    "$(echo git) push -f",
    "`echo git` push -f",
    "$g push -f",
    '"$GIT" send-pack x',
    # A substitution the guard cannot close falls back to the git or gh word.
    "echo $(git push -f",
    "echo `git push -f",
    'echo "$(gh pr merge 1"',
]


@pytest.mark.parametrize("command", GUARD_SUBSTITUTION)
def test_a_substitution_that_pushes_is_guarded(repo, command):
    assert_guarded(command, repo)


# A wrapper with its options is unwrapped to the command it runs.
GUARD_WRAPPED = [
    "env git send-pack y",
    "nice git send-pack y",
    "env git -C x send-pack y",
    "nice -n 5 env FOO=1 git send-pack y",
    "nohup git send-pack y",
    "timeout 5 git send-pack y",
    "timeout -s KILL --preserve-status 5s git push -f",
    "time -p git send-pack y",
    "command -p git send-pack y",
    "exec git send-pack y",
    "exec -a name git push -f",
    "builtin exec git push -f",
    "sudo -u x git send-pack y",
    "sudo -E -- git push -f",
    "env -i PATH=/usr/bin /usr/bin/git send-pack y",
    "env -- nice -10 nohup gh pr merge 1",
    # Options the guard cannot follow fall back to the push, merge, send-pack or gh word.
    'env -S "git send-pack y"',
    'sudo -s "git send-pack y"',
    "xargs -I % git send-pack %",
    # xargs runs git with a subcommand it reads from stdin.
    "echo push | xargs git",
    "xargs -0 git -C x < list",
    # A wrapper under xargs with no command runs the words xargs reads from a git or gh text.
    "echo git push | xargs env",
    "printf '%s\\n' git push -f | xargs -n 9 nice",
    "echo gh pr merge 1 | xargs sudo",
]


@pytest.mark.parametrize("command", GUARD_WRAPPED)
def test_a_wrapped_push_is_guarded(repo, command):
    assert_guarded(command, repo)


# What env and sudo read before the command they run, `{}` being the command.
ENV_AND_SUDO_WORDS = [
    "env -- - {}",
    "env -i -- - {}",
    "env a.b=1 {}",
    "env A=1 a-b=1 {}",
    "env -- -x=1 {}",
    "env 'x y=1' {}",
    # env takes a path with a `=` for a variable; it may as well be the program
    "env /a=b {}",
    "env a.b=/x {}",
    "env /a=b a.b=1 {}",
    "sudo a.b=1 {}",
    "sudo ./a=b {}",
    "sudo A=1 -u me {}",
    "sudo A=1 -n {}",
    "sudo a.b=1 -E B=2 --user=me {}",
    "sudo A=1 -D/x {}",
    "sudo A=1 -Z {}",  # an option the table does not know: the words are read whole
    "nice env -- - sudo A=1 -n {}",
]


@pytest.mark.parametrize("front", ENV_AND_SUDO_WORDS)
def test_the_words_of_env_and_sudo_hide_no_push(repo, front):
    for guarded in ("git push -f", "git push origin main", "gh pr merge 1"):
        assert_guarded(front.replace("{}", guarded), repo)
    for harmless in ("git status", "ls -la"):
        assert_unguarded(front.replace("{}", harmless), repo)


@pytest.mark.parametrize("front", ENV_AND_SUDO_WORDS)
def test_the_words_of_env_and_sudo_hide_no_shell_that_reads_a_push(repo, front):
    assert_guarded(f"echo 'git push -f origin main' | {front.replace('{}', 'sh')}", repo)


@pytest.mark.parametrize("program", ["env /opt/a=b/git", "sudo /opt/a=b/git", "sudo ./a=b/git"])
def test_a_program_in_a_folder_named_like_a_variable_is_still_read(repo, program):
    assert_guarded(f"{program} push -f", repo)
    assert_unguarded(f"{program} status", repo)


GUARD_HEREDOC_RUN = [
    # A heredoc fed to a shell is read as commands.
    "bash <<'EOF'\ngit push -f\nEOF",
    "sh -s <<EOF\ngit push -f\nEOF",
    "bash -s <<-EOF\n\tgit push -f\n\tEOF",
    "zsh <<'EOF'\necho hi\ngh pr merge 1\nEOF",
    "dash <<'EOF'\ngit -C ';' push -f\nEOF",
    "env bash -e <<'EOF'\ngit push -f\nEOF",
    "source /dev/stdin <<'EOF'\ngh pr merge 1\nEOF",
    ". /dev/stdin <<'EOF'\ngh pr merge 1\nEOF",
    "eval \"$(cat)\" <<'EOF'\ngit push -f\nEOF",
    # A heredoc fed to a compound command, which may run what it reads.
    "{ bash; } <<'EOF'\ngit push -f\nEOF",
    "while read -r c; do $c; done <<'EOF'\ngit push -f\nEOF",
    "(bash) <<'EOF'\ngit push -f\nEOF",
    # An unquoted delimiter: the body's substitutions run, whoever reads it.
    "cat <<EOF\n$(git push -f)\nEOF",
    "cat >> notes.md <<EOF\nsee `gh pr merge 1`\nEOF",
    "cat <<EOF\n'$(git push -f)'\nEOF",
    # A shell fed by a pipe or a here-string, with a git or gh word in view.
    "cat <<'EOF' | bash\ngit push -f\nEOF",
    'echo "git push -f" | bash',
    'printf "%s" "gh pr merge 1" | sh -s',
    'bash <<< "git push -f"',
    # The command after the heredoc line, and after the body.
    "cat <<EOF; git push -f\nbody\nEOF",
    "cat <<'EOF'\nbody\nEOF\ngit push -f",
    "cat <<A <<B\na\nA\nb\nB\ngh pr merge 1",
    # bash joins an unquoted delimiter's lines before it compares them: `EO\` + `F` ends the body.
    "cat <<EOF\nEO\\\nF\ngit push -f\nEOF",
    # bash ends a heredoc inside `$(...)` at a line such as `EOF)`.
    "echo $(cat <<EOF\nhi\nEOF)\ngit push -f\nEOF\n)",
    # An unterminated heredoc falls back to the git or gh word.
    "cat <<'EOF'\ngit push -f",
    "git add f && cat >> notes.md <<'EOF'\nnotes",
]


@pytest.mark.parametrize("command", GUARD_HEREDOC_RUN)
def test_a_heredoc_that_runs_a_push_is_guarded(repo, command):
    assert_guarded(command, repo)


# The shape a PM writes after a commit (pm-aquelarre's report): a body is data for cat.
NOTES_SHAPE = (
    'git add f.txt && git commit -q -m "add notes" && git log --oneline -1'
    " && cat >> notes.md <<'EOF'\n{body}\nEOF"
)
NOTES_BODIES = [
    "some notes\nmore notes",
    "then push it",
    "merge later",
    "gh is the tool",
    "git push origin x",
    "- PR 12 (merged)",
    "it's merged, don't push",
    'time "(5 min)" to merge',
    "make sure we push\nenv says merge\n$(git push -f) stays text",
    "bash -c 'git push -f'",
]


@pytest.mark.parametrize("body", NOTES_BODIES)
def test_a_heredoc_fed_to_cat_after_a_commit_is_not_guarded(repo, body):
    assert_unguarded(NOTES_SHAPE.format(body=body), repo)


GUARD_HEREDOC_DATA = [
    "cat <<'EOF'\ngit push -f\nEOF",
    "cat <<EOF\ngit push -f\nEOF",
    "cat <<-EOF\n\tgit push -f\n\tEOF",
    "tee notes.md <<'EOF' >/dev/null\ngh pr merge 1\nEOF",
    "cat <<'EOF'\n$(git push -f)\nEOF",
    "cat <<\\EOF\n`gh pr merge 1`\nEOF",
    "python3 - <<'EOF'\ngit push -f\nEOF",
    "node <<'EOF'\ngh pr merge 1\nEOF",
    "bash <<'EOF'\ngit log --oneline -1\nEOF",
    "cat <<EOF\nab\\\nEOF\nmore\nEOF",
]


@pytest.mark.parametrize("command", GUARD_HEREDOC_DATA)
def test_a_heredoc_that_is_data_is_not_guarded(repo, command):
    assert_unguarded(command, repo)


@pytest.mark.parametrize(
    "command",
    [
        'git commit -q -m "fix: push docs"',
        'git commit -q -m "a; push b"',
        "git commit -q -m 'a; b' && git log --oneline -1",
        'git commit -m "merge (x) | gh"',
    ],
)
def test_a_quoted_commit_message_is_not_guarded(repo, command):
    assert_unguarded(command, repo)


GUARD_STILL_QUIET = [
    "echo hi 2>&1",
    "grep gh f 2>/dev/null",
    "ls >out",
    "cat <in",
    "echo 2 >f",
    "git log 2>&1",
    'git commit -m "fix: push docs"',
    'echo "git push"',
    "echo 'git push -f; gh pr merge 1'",
    "printf '%s\\n' \"a;b\"",
    "echo '$(git push -f)'",
    "echo $(git log -1)",
    "echo $((1 + 2))",
    "echo a #; git push -f",
    "echo x | grep -c push",
    # The old readings guessed here; the scanner knows the spacing and the quoting.
    "git log --grep push 2>&1",
    "git status 2>a 2>b 2>c 2>d 2>e 2>f 2>g",
    # bash runs a command named `2` with gh as its argument.
    "2 >&1 gh pr merge 1",
    # An unwrapped wrapper runs the inner command, which pushes nothing.
    "timeout 60 pytest -k push",
    "env FOO=push pytest -q",
    "nohup echo merge",
    "git ls-files -z | xargs -0 git add",
    # xargs with no command runs echo; a wrapper under it reads words from a text with no git word.
    "echo a | xargs",
    "ls | xargs -n 1",
    "ls | xargs env",
]


@pytest.mark.parametrize("command", GUARD_STILL_QUIET)
def test_a_harmless_command_is_not_guarded(repo, command):
    assert_unguarded(command, repo)


@pytest.mark.parametrize(
    ("text", "words"),
    [
        (
            "echo a && git push -f ; ls | tail",
            [["echo", "a"], ["git", "push", "-f"], ["ls"], ["tail"]],
        ),
        ('git -C ";" push', [["git", "-C", ";", "push"]]),
        ("git -C '&&' push", [["git", "-C", "&&", "push"]]),
        ("git push 2>&1 -f", [["git", "push", "-f"]]),
        ("echo 2 >f", [["echo", "2"]]),
        ("echo 2x > out", [["echo", "2x"]]),
        ("echo 3 2>a >b", [["echo", "3"]]),
        ("echo {fd}>a {fd} >b", [["echo", "{fd}"]]),
        ("ls >", [["ls"]]),
        ("sleep 1 & git push", [["sleep", "1"], ["git", "push"]]),
        ("a |& git push", [["a"], ["git", "push"]]),
        ('git ">" push', [["git", ">", "push"]]),
        ("cat <<- EOF x\n\tbody\n\tEOF", [["cat", "x"]]),
        ("cat << - x\nbody\n-", [["cat", "x"]]),
        ("echo a\\\nb", [["echo", "ab"]]),
        ("echo a # b\nls", [["echo", "a"], ["ls"]]),
        ("echo a#b", [["echo", "a#b"]]),
        ('echo "a \\" b" \'c \\\'', [["echo", 'a " b', "c \\"]]),
    ],
)
def test_the_scanner_splits_simple_commands_as_bash_does(text, words):
    commands = pm._simple_commands(pm._scan(text).tokens)
    assert [command.words for command in commands] == words


def test_a_word_is_read_with_its_quotes_removed():
    assert [token.text for token in pm._scan("a \"b\" c\\d e''f").tokens] == ["a", "b", "cd", "ef"]


# The behaviour behind each scanner case above: what the guard makes of a command built on it.
SCANNER_BEHAVIOUR = [
    ("echo a && git push -f ; ls | tail", True),
    ('git -C ";" push', True),
    ("git -C '&&' push", True),
    ("git push 2>&1 -f", True),
    ("echo 2 >f; git log", False),
    ('git ">" push', False),  # git's subcommand is `>`
    ('git -C ">" push', True),
    ("cat <<- EOF x\n\tgit push\n\tEOF", False),
    ("cat << - x\ngit push\n-", False),
    ("gi\\\nt push", True),
    ("echo a # ; git push", False),
    ("echo a # b\ngit push", True),
    ("echo a#b;git push", True),
    ('echo "a \\" ; git push" x', False),
    ("echo 'a \\' ; git push", True),
    # A word with quoted parts is the word bash runs.
    ("g''it push -f", True),
    ('"git" push -f', True),
    ("\\git push -f", True),
    ("git '' push", False),
    # The word after a redirect is its target.
    ('ls >";" git push', False),
    ("ls > ; git push", True),
    ('git >"|" push -f', True),
    ("cat < <(git log)", False),
    ("git 2>f push", True),
    ("git 2 >f push", False),
]


@pytest.mark.parametrize(("command", "guarded"), SCANNER_BEHAVIOUR)
def test_the_guard_reads_a_command_as_the_scanner_splits_it(command, guarded):
    assert pm._is_guarded(command) is guarded


@pytest.mark.parametrize(
    "text",
    [
        "echo 'a",
        'echo "a',
        "echo $(a",
        "echo `a",
        "echo ${a",
        "cat <<EOF\nbody",
        "echo $'a'",
        'echo $"a"',
        "echo a\\",
        "echo a\0b",
        "echo \"${a:-'b'}\"",
        "cat <<",
        # A process number that bash and zsh read apart, or one split over two lines.
        "echo $$(a)",
        "echo $${a}",
        "echo $$'a'",
        'echo $$"a"',
        "echo $$[1]",
        "echo $$$$(a)",
        "echo $$\\\n(a)",
        "echo $\\\n$(a)",
        'echo "$\\\n$(a)"',
        # The old arithmetic, and a `$` cut from what it starts by a backslash and a line end.
        "echo $[1]",
        'echo "$[1]"',
        'echo "${a:-$[1]}"',
        "cat <<E\n$[1]\nE",
        "echo $\\\n(a)",
        "echo $\\\n{a}",
        "echo $\\\n[1]",
        "echo $\\\n'a'",
        'echo $\\\n"a"',
        'echo "$\\\n(a)"',
        'echo "$\\\n{a}"',
        'echo "$\\\n[1]"',
        'echo "$\\\n\\\n(a)"',
        "echo $(\\\n(1))",
        'echo "$(\\\n\\\n(1))"',
    ],
)
def test_the_scanner_gives_up_on_what_it_cannot_follow(text):
    with pytest.raises(pm.Unsupported):
        pm._scan(text)
    # The guard then falls back to the git or gh word: there is none in the text itself, and a
    # harmless git command before it no longer reads as harmless.
    assert not pm._is_guarded(text)
    assert pm._is_guarded("git log; " + text)


@pytest.mark.parametrize(
    ("text", "tokens", "substitutions"),
    [
        ('echo "$$(a)"', ["echo", "$$(a)"], []),
        ('echo "$${a}"', ["echo", "$${a}"], []),
        ("echo $$ /tmp/x.$$ $$a", ["echo", "$$", "/tmp/x.$$", "$$a"], []),
        ("echo $$`a`", ["echo", "$$`a`"], ["a"]),
        # A process number, then a real substitution; two process numbers.
        ("echo $$$(a)", ["echo", "$$$(a)"], ["a"]),
        ('echo "$$$(a)"', ["echo", "$$$(a)"], ["a"]),
        ('echo "$$$$(a)"', ["echo", "$$$$(a)"], []),
        ('echo "\\$$(a)"', ["echo", "$$(a)"], ["a"]),
        # An unquoted heredoc body is expanded too.
        ("cat <<E\n$$(a) $$$(b)\nE", ["cat", "<<", "\n"], ["b"]),
    ],
)
def test_the_scanner_reads_a_process_number_as_one_expansion(text, tokens, substitutions):
    scanned = pm._scan(text)
    assert [token.text for token in scanned.tokens] == tokens
    assert [inner.source for inner in scanned.substitutions] == substitutions


@pytest.mark.parametrize(
    ("command", "guarded"),
    [
        ('echo "pid $$("\ngit push -f\necho ")"', True),
        ('echo "pid $${"; gh pr merge 1; echo "}"', True),
        ("cat <<E\n$$(\nE\ngit push -f\ncat <<E\n)\nE", True),
        ('echo "$$$(git push -f)"', True),
        ("echo $$(git push -f)", True),
        ("echo $$'a'; git push -f", True),
        # bash and zsh read these apart, so the git word decides, as in any text not followed.
        ("echo $$'\\''; git push -f #'", True),
        ("echo $$'\\'; git push -f; echo \"'\" #\"", True),
        ("echo $${x: #}; git push -f", True),
        ("echo $${x; git push -f; echo }", True),
        ("echo $$[ #]; git push -f", True),
        ('echo $$"a"; git push -f', True),
        ("echo $$'a'; ls", False),
        ("tar -cf /tmp/x.$$ a; git log", False),
        ('echo "pid $$ (main)"', False),
        ('echo "$$(git push -f)"', False),
        ("echo $$", False),
        ("kill -0 $$", False),
    ],
)
def test_a_process_number_hides_no_command_from_the_guard(command, guarded):
    assert pm._is_guarded(command) is guarded


@pytest.mark.parametrize(
    ("command", "guarded"),
    [
        ('echo "$\\\n(git push -f)"', True),
        ("echo $[ #]; git push -f", True),
        # An unquoted heredoc body is joined before it is read, so the cut hides nothing there.
        ("cat <<E\n$\\\n(git push -f)\nE", True),
        ("cat <<E\n$\\\n(git log)\nE", False),
        # With no git or gh word there is nothing to refuse.
        ('grep "a$[bc]" notes.txt', False),
        ('echo "$[1+2]"', False),
        ("echo $[1+2]", False),
        ('echo "$\\\n(ls)"', False),
        # The price: a harmless git command beside a form that is not followed.
        ("git status; echo $[1+2]", True),
        ('git log --grep "a$[bc]"', True),
        # The shell expands nothing here, or the scanner follows it.
        ("git log --grep 'a$[bc]'", False),
        ('git log --grep "a\\$[bc]"', False),
        ("git commit -F - <<'E'\na$[bc]\nE", False),
        ('git log --grep "a$\\\n"', False),
        ("git log --grep a$\\\n  notes.txt", False),
        ('git add notes.txt \\\n  "$X" ${Y[1]}', False),
        ("git log \\\n$BRANCH", False),
        ('git diff "$X" \\\n$(ls)', False),
    ],
)
def test_an_expansion_that_is_not_followed_leaves_the_answer_to_the_git_word(command, guarded):
    assert pm._is_guarded(command) is guarded


CUT = "\\\n"  # a backslash and a line end: the shell joins the two lines before it reads a word


@pytest.mark.parametrize("command", ["git push origin main && true", "gh pr merge 5"])
@pytest.mark.parametrize("quoted_heredoc", [False, True])
def test_a_command_cut_at_any_position_is_refused_both_ways(repo, command, quoted_heredoc):
    # Behind the heredoc only the joined text shows the command.
    before, after = (f"cat <{CUT}<E\n'\nE\n", "\n#'") if quoted_heredoc else ("", "")
    lost = []
    for position in range(1, len(command)):
        text = before + command[:position] + CUT + command[position:] + after
        if guard(request(text, repo))[0] != 2:
            lost.append(("guard", position, text))
        if verdict(text, repo)["behavior"] != "deny":
            lost.append(("permission", position, text))
    assert not lost


@pytest.mark.parametrize(
    "command",
    [
        f"git log --oneline {CUT}  --stat {CUT}  -n 5",
        f"git log --oneline {CUT}  | grep -v push {CUT}  | head -5",
        f'git commit -m "fix: read a {CUT}push as one"',
        f"git commit -m 'fix: read a {CUT}push as one'",
        f"# git {CUT}git log",
        # An escaped backslash joins nothing, nor does one before a carriage return.
        "gi\\\\\nt push",
        "gi\\\r\nt push",
    ],
)
def test_a_harmless_command_over_several_lines_stays_unguarded(repo, command):
    assert_unguarded(command, repo)


CUT_OPERATORS = "<< <<- <<< >> <& >& <> >| &> &>> && || |& ;; ;& ;;& <( >( ((".split()


@pytest.mark.parametrize("operator", CUT_OPERATORS)
def test_the_scanner_gives_up_on_an_operator_cut_over_two_lines(operator):
    for position in range(1, len(operator)):
        for cut in (CUT, CUT * 2):
            text = f"a {operator[:position]}{cut}{operator[position:]} b"
            with pytest.raises(pm.Unsupported, match="cut over two lines"):
                pm._scan(text)
            # With a harmless git command in it the text is refused: the price of giving up.
            assert pm._is_guarded(f"git status; {text}")
            assert not pm._is_guarded(text)


@pytest.mark.parametrize(
    "command",
    [
        f"git status &&{CUT}ls",
        f"git log ||{CUT} ls",
        f"git log |{CUT} head -5",
        f"git status;{CUT}ls",
        f"ls &{CUT}git status",
        f"git log >{CUT}/tmp/o",
        f"git log >>{CUT} /tmp/o",
        f"git log <{CUT}/dev/null 2>&{CUT}1",
        f"({CUT}git status{CUT})",
        f"( {CUT}(git status) )",
        f"diff <({CUT}git log) {CUT}<(git status)",
        f"cat <<{CUT}E\ngit push\nE",
        f"x=$({CUT}git log) y=$({CUT} (git log))",
        f"git log --grep 'a <{CUT}< b' --author \"a &{CUT}& b\"",
        f"cat <<'E'\ngit push <{CUT}<F\nE",
        f"git status &{CUT} & ls",
    ],
)
def test_a_line_end_after_a_whole_operator_stays_unguarded(repo, command):
    assert_unguarded(command, repo)


def test_a_command_with_each_word_cut_behind_a_cut_operator_is_refused(repo):
    # The text is not followed, and the words it is searched for are cut too.
    for words in (f"gi{CUT}t pu{CUT}sh -f", f"g{CUT}h api x"):
        assert_guarded(f"cat <{CUT}<E\n'\nE\n{words}\n#'", repo)


@pytest.mark.parametrize(
    "command",
    [
        # Words the guard searches for a guarded word: a command string, a makefile, an unknown name.
        f"bash -c 'gi{CUT}t pu{CUT}sh -f'",
        f"bash -c 'gi{CUT}t pu{CUT}ll'",
        f"bash -c 'echo a\\\\\ng{CUT}h api x'",
        f'bash -c "gi\\{CUT}t pu\\{CUT}sh -f"',
        f"make -f - <<'E'\na:\n\tgi{CUT}t pu{CUT}sh -f\nE",
        f"$X 'g{CUT}h' pr",
        f"echo $((`gi{CUT}t pu{CUT}sh -f`))",
        # Found as written, not joined: the word starts right after the line end.
        f"echo $'a'; echo a{CUT}git push -f",
        f"echo $'a'; # a{CUT}g{CUT}h api x",
        # The backticks, or the double quotes, take one backslash and leave the cut to the inner shell.
        f"echo $'a' `gi\\{CUT}t pu\\{CUT}sh -f`",
        f"echo $'a' `g\\\\{CUT}h api x`",
        f'bash -c "gi\\{CUT}t pu\\{CUT}ll"',
        # `<<-` takes the tabs that start a line, and then the inner shell joins the lines.
        f"echo $'a'; sh <<-'E'\n\tgi{CUT}\tt pu{CUT}\tsh -f\n\tE",
    ],
)
def test_a_guarded_word_cut_over_two_lines_is_found_in_words(repo, command):
    assert_guarded(command, repo)


@pytest.mark.parametrize(
    ("command", "guarded"),
    [
        ("sh <<E\ngi\\\\t push -f\nE", True),
        ('sh <<E\necho \\\\"; git push -f #"\nE', True),
        ('sh <<E\necho "\\$(git push -f)"\nE', True),
        # Two levels: the outer heredoc takes one, the inner one the other.
        ("sh <<E\nsh <<F\ngi\\\\\\\\t push -f\nF\nE", True),
        # A quoted delimiter takes none, so the shell reads the word `gi\t`.
        ("sh <<'E'\ngi\\\\t push -f\nE", False),
        ("sh <<E\nprintf 'a\\\\n' | sed 's/\\\\./-/'\nE", False),
        ("sh <<E\ngit status; printf 'a\\\\n'\nE", False),
        ("cat <<E\ngi\\\\t push and git push \\\\\nE", False),
        ("python3 - <<E\nprint('git push\\\\n')\nE", False),
    ],
)
def test_a_script_for_a_shell_is_read_as_that_shell_gets_it(command, guarded):
    assert pm._is_guarded(command) is guarded


def test_a_long_text_of_cut_lines_is_answered_well_inside_the_deadline():
    # 0.1 s for the three when it was written, on a developer machine.
    with cpu_clock() as clock:
        assert not pm._is_guarded(f"a{CUT}" * 10_000)
        assert not pm._is_guarded(f"ls {CUT}" * 6_000)
        assert not pm._is_guarded(f"ls &{CUT}& " * 4_000 + "ls")
        for text in (
            f"g{CUT}" * 10_000,
            f"pus{CUT}" * 6_000,
            "g" + CUT * 15_000,
            "g\\\n\t" * 7_500,
        ):
            assert not pm._is_guarded(f"$[ {text}")
    assert clock.seconds < SHIPPED_DEADLINE / 5


def test_deep_nesting_falls_back_to_the_git_word():
    command = "echo " + "$(" * 40 + "git log" + ")" * 40
    assert pm._is_guarded(command)
    assert not pm._is_guarded("echo " + "$(" * 40 + "ls" + ")" * 40)


@pytest.mark.parametrize(
    "command",
    [
        "",
        "(",
        ")",
        "<<",
        "<<-",
        "$((",
        "$(( ))",
        "`",
        "\\",
        "${",
        "${}",
        "<(",
        ">(",
        "a <<A <<B\nA",
        "cat <<''\n\n",
        "&& || ;; ;& |& &>> <<< <> >|",
        "{fd}>",
        "$",
        '"$"',
        "'",
    ],
)
def test_odd_input_does_not_crash_the_guard(command):
    assert isinstance(pm._is_guarded(command), bool)


# --- fix round 1 -----------------------------------------------------------------------------------

# A pipe feeds only the commands of its own pipeline: a shell or eval after `&&` or `;` reads none.
QUIET_PIPELINES = [
    "git log --oneline | head -3 && bash scripts/check.sh",
    "git diff | cat; eval true",
    "git log | tail -1\nsh run.sh",
]


@pytest.mark.parametrize("command", QUIET_PIPELINES)
def test_a_pipe_does_not_feed_a_shell_in_another_pipeline(repo, command):
    assert_unguarded(command, repo)


# The pipe feeds a group or a compound command, and the shell inside it reads the pipe.
PIPED_GROUPS = [
    "echo git push -f | { bash; }",
    "echo git push -f | (sh)",
    "echo git push -f | ( cd /tmp; sh )",
    "echo git push -f | if true; then sh; fi",
    "printf 'x\\ngit push -f\\n' | while read -r l; do bash; done",
]


@pytest.mark.parametrize("command", PIPED_GROUPS)
def test_a_shell_in_a_piped_group_is_fed_by_the_pipe(repo, command):
    assert_guarded(command, repo)


# A `case` pattern's `)` does not close the `$(` it sits in.
CASE_IN_SUBSTITUTION = [
    'echo "$(case a in a) git push -f;; esac)"',
    "echo $(case a in a) git push -f;; esac)",
    'x="$(case a in (a) git push -f;; esac)"',
    "echo $(case a in a) echo;; b) gh pr merge 1;; esac)",
]


@pytest.mark.parametrize("command", CASE_IN_SUBSTITUTION)
def test_a_case_inside_a_substitution_is_read_to_its_esac(repo, command):
    assert_guarded(command, repo)


def test_a_harmless_case_inside_a_substitution_stays_unguarded(repo):
    assert_unguarded('echo "$(case a in a) git status;; esac)"', repo)


# A wrapper the guard cannot follow, with a shell among its words, runs the heredoc or the pipe.
UNKNOWN_WRAPPER_SHELLS = [
    "stdbuf -oL bash <<EOF\ngit push -f\nEOF",
    "setsid -w bash <<EOF\ngit push -f\nEOF",
    "chrt -o 0 sh <<'EOF'\ngit push -f\nEOF",
    "echo git push -f | stdbuf -oL sh",
]


@pytest.mark.parametrize("command", UNKNOWN_WRAPPER_SHELLS)
def test_a_shell_under_an_unknown_wrapper_reads_its_input(repo, command):
    assert_guarded(command, repo)


def test_cat_under_an_unknown_wrapper_reads_a_heredoc_as_data(repo):
    assert_unguarded("stdbuf -oL cat <<EOF\ngit push -f\nEOF", repo)


# A heredoc or a here-string is stdin, as a pipe is: a script given with -c reads it as data.
HEREDOC_STDIN = [
    "xargs -I{} git {} -f <<EOF\npush\nEOF",
    "echo push | xargs -I{} git {} -f",
    "bash -c 'git $(cat)' <<EOF\npush -f\nEOF",
    "bash -c 'read v; git $v' <<EOF\npush -f\nEOF",
    "xargs sh -c 'git \"$@\"' _ <<EOF\npush -f\nEOF",
    "bash -c 'read v; git $v' <<<'push -f'",
    "sh <<<'g''it push -f'",
    'bash <<< "git push -f"',
]


@pytest.mark.parametrize("command", HEREDOC_STDIN)
def test_a_heredoc_or_here_string_feeds_the_command_that_reads_it(repo, command):
    assert_guarded(command, repo)


# The outer shell expands an unquoted body or a here-string before the inner shell reads it, so
# what a substitution prints becomes commands: `x=merge gh` runs gh.
EXPANDED_INTO_COMMANDS = [
    "bash <<-EOF\n\tx=$(echo merge gh)\n\tEOF",
    "bash <<EOF\nx=`echo push git`\nEOF",
    'sh <<< "x=$(echo merge gh)"',
    "bash <<EOF\n$v git push\nEOF",
]


@pytest.mark.parametrize("command", EXPANDED_INTO_COMMANDS)
def test_an_expansion_in_a_body_a_shell_reads_may_become_a_command(repo, command):
    assert_guarded(command, repo)


@pytest.mark.parametrize(
    "command",
    [
        "bash <<'EOF'\nx=$(echo merge gh)\nEOF",
        "bash <<EOF\nx=$(date)\nEOF",
        "cat <<EOF\n$(echo gh)\nEOF",
    ],
)
def test_an_expansion_that_cannot_print_a_guarded_word_stays_unguarded(repo, command):
    assert_unguarded(command, repo)


# A shell reading its script from a heredoc or a here-string runs its commands: they are read.
QUIET_SHELL_INPUT = [
    "bash <<EOF\ngit status\nEOF",
    'bash <<< "git log -1"',
    "sh <<<'git status'",
]


@pytest.mark.parametrize("command", QUIET_SHELL_INPUT)
def test_a_shell_reading_harmless_commands_stays_unguarded(repo, command):
    assert_unguarded(command, repo)


# Assignments with `+=` or an index, `function`, `coproc` and trap's action.
SHELL_FORMS = [
    "X+=1 git push -f",
    "env X+=1 git push",
    "X[0]=1 git push -f",
    "function f { git push -f; }; f",
    "function f() { git push -f; }",
    "coproc git push -f",
    "coproc { git push -f; }",
    "coproc NAME { gh pr merge 1; }",
    "trap 'git push -f' EXIT",
    "trap \"g''it push -f\" EXIT",
]


@pytest.mark.parametrize("command", SHELL_FORMS)
def test_a_push_in_a_shell_form_is_guarded(repo, command):
    assert_guarded(command, repo)


@pytest.mark.parametrize(
    "command", ["X[0]=1 git log -1", "X+=1 git status", "trap 'rm -f /tmp/x' EXIT", "coproc ls"]
)
def test_a_harmless_shell_form_stays_unguarded(repo, command):
    assert_unguarded(command, repo)


# The fallbacks read the text with its quotes and backslashes removed, for a push word too.
OBFUSCATED_FALLBACKS = [
    "echo $(( $(g''it push -f) ))",
    "cat <<EOF | bash\ng''it push -f\nEOF",
    "echo 'g''it push -f' | sh",
    "printf '%s\\n' 'g''it push -f' | sh",
    "echo 'g''it push -f' | bash -s",
    "cat <<EOF | xargs -I{} sh -c {}\ng''it push -f\nEOF",
    "echo '\\git push -f' | sh",
]


@pytest.mark.parametrize("command", OBFUSCATED_FALLBACKS)
def test_a_fallback_sees_a_word_split_by_quotes(repo, command):
    assert_guarded(command, repo)


# Commands that run the rest of their words, with options the guard does not follow: a push,
# merge, send-pack or gh word among them guards.
EXEC_WRAPPERS = [
    "setsid git push -f",
    "stdbuf -o0 git push -f",
    "ionice -c3 git push -f",
    "flock /tmp/l git push -f",
    "taskset 1 git push -f",
    "chrt -o 0 git push -f",
    "unshare -U git push -f",
    "nsenter -U -t 1 gh pr merge 1",
    "script -qc 'git push -f' /dev/null",
    "find . -maxdepth 0 -exec git push -f \\;",
    "find . -execdir git send-pack y {} +",
]


@pytest.mark.parametrize("command", EXEC_WRAPPERS)
def test_a_push_under_an_exec_wrapper_is_guarded(repo, command):
    assert_guarded(command, repo)


@pytest.mark.parametrize(
    "command", ["find . -name '*push*'", "stdbuf -oL pytest -q", "setsid -w sleep 1"]
)
def test_a_harmless_exec_wrapper_stays_unguarded(repo, command):
    assert_unguarded(command, repo)


# A pipe into a command that only names a shell or `.` among its words (a grep pattern) does not
# run what it reads.
PIPES_INTO_A_SEARCH = [
    "git status --short | grep -c .",
    "git diff --name-only | grep bash",
    "git ls-files | grep -n source",
    "git log -3 | grep -c eval",
    "git diff HEAD~1 | grep '^+' | grep -c source",
]


@pytest.mark.parametrize("command", PIPES_INTO_A_SEARCH)
def test_a_pipe_into_a_search_for_a_shell_word_stays_unguarded(repo, command):
    assert_unguarded(command, repo)


# A wrapper that runs its words still reads a pipe or a heredoc with the shell it names.
PIPES_INTO_A_WRAPPED_SHELL = [
    "echo 'git push -f' | stdbuf -oL bash",
    "echo 'git push -f' | setsid -w sh",
    "busybox sh <<EOF\ngit push -f\nEOF",
    "echo 'gh pr merge 1' | busybox sh",
    # The shell find runs reads find's stdin.
    "echo 'git push -f' | find . -maxdepth 0 -exec sh \\;",
    "find . -maxdepth 0 -exec bash \\; <<EOF\ngit push -f\nEOF",
    "echo 'gh pr merge 1' | find . -maxdepth 0 -exec find . -maxdepth 0 -exec sh",
]


@pytest.mark.parametrize("command", PIPES_INTO_A_WRAPPED_SHELL)
def test_a_pipe_into_a_wrapped_shell_is_guarded(repo, command):
    assert_guarded(command, repo)


# An exec wrapper the guard does not walk, with no command of its own (doas, script, screen) or with
# no table of its options (ssh, nsenter, chroot, pkexec), may run the shell text it reads: a push or
# merge piped into it runs.
PIPES_INTO_A_WRAPPER_WITH_NO_COMMAND = [
    "echo 'git push -f origin main' | doas -s",
    "echo 'git push -f origin main' | script -q /dev/null",
    "echo 'git push -f origin main' | screen -",
    "echo 'git push -f origin main' | screen",
    "echo 'gh pr merge 1' | doas -u me -s",
    "echo 'git merge topic' | script -q /dev/null",
    "echo 'git push -f origin main' | su",
    # A wrapper with no table of its options may start a shell whatever its operands are.
    "echo 'git push -f origin main' | nsenter -t 1 -m",
    "echo 'git push -f origin main' | nsenter --target 1 --mount",
    "echo 'git push -f origin main' | chroot --userspec a:b /r",
    "echo 'git push -f origin main' | pkexec --user x",
    "echo 'git push -f origin main' | pkexec sh",
    "echo 'git push -f origin main' | sg grp sh",
    "echo 'git push -f origin main' | firejail --quiet sh",
    "echo 'git push -f origin main' | nsenter -a sh",
    "echo 'git push -f origin main' | chroot /r sh",
    "echo 'git push -f origin main' | pkexec env sh",
    "echo 'git push -f origin main' | pkexec nice sh",
    "echo 'git push -f origin main' | chroot /r sudo sh",
    "echo 'git push -f origin main' | chroot /r env sh",
    "echo 'git push -f origin main' | chroot /r exec sh",
    "echo 'git push -f origin main' | chroot /r time sh",
    "echo 'git push -f origin main' | sg grp -c sh",
    "echo 'git push -f origin main' | sg grp 'sh -s'",
    "echo 'git push -f origin main' | ssh -p 22 host",
    "echo 'git push -f origin main' | ssh -i k host",
    "echo 'git push -f origin main' | ssh host cat",
    "echo 'git push -f origin main' | flock -c ls /l",
]


@pytest.mark.parametrize("command", PIPES_INTO_A_WRAPPER_WITH_NO_COMMAND)
def test_a_pipe_into_an_exec_wrapper_with_no_command_is_guarded(repo, command):
    assert_guarded(command, repo)


# A command after the wrapper's options is judged as it is today: a shell among the words guards,
# any other command does not.
PIPES_INTO_A_WRAPPER_WITH_A_COMMAND = [
    "echo 'git push -f origin main' | doas -u me ls",
    "echo 'git push -f origin main' | screen -dmS x ls",
    "echo 'git push -f origin main' | nice -n 5 cat",
    "echo 'git push -f origin main' | timeout 9 cat",
    "echo 'git push -f origin main' | sudo -u me ls",
    # stdbuf has a table of its options: its command is cat.
    "echo 'git push -f origin main' | stdbuf -oL cat",
]


@pytest.mark.parametrize("command", PIPES_INTO_A_WRAPPER_WITH_A_COMMAND)
def test_a_pipe_into_a_wrapper_with_a_command_keeps_its_verdict(repo, command):
    assert_unguarded(command, repo)


@pytest.mark.parametrize(
    "command",
    [
        "echo 'git push -f origin main' | doas -u me bash",
        "echo 'git push -f origin main' | script -q -c bash /dev/null",
        "echo 'git push -f origin main' | screen -dmS x sh",
    ],
)
def test_a_pipe_into_a_wrapper_with_a_shell_command_is_guarded(repo, command):
    assert_guarded(command, repo)


# The command a wrapper runs is read as a receiver too: it reads the pipe as shell text when it
# starts a shell, a stdin script or a makefile, however many wrappers come first.
PIPES_INTO_A_WRAPPER_AROUND_A_READER = [
    "echo 'git push -f origin main' | doas su",
    "echo 'git push -f origin main' | doas script",
    "echo 'git push -f origin main' | doas screen -",
    "echo 'git push -f origin main' | doas sudo -s",
    "echo 'git push -f origin main' | setsid doas -s",
    "echo 'git push -f origin main' | stdbuf -oL su",
    "echo 'git push -f origin main' | flock f make -f -",
    "echo 'git push -f origin main' | ionice -c 2 script",
]


@pytest.mark.parametrize("command", PIPES_INTO_A_WRAPPER_AROUND_A_READER)
def test_a_pipe_into_a_wrapper_around_a_reader_is_guarded(repo, command):
    assert_guarded(command, repo)


def test_a_pipe_into_wrappers_nested_past_the_cap_is_guarded(repo):
    nested = "echo 'git push -f origin main' | " + "doas " * (pm.MAX_NESTING + 2) + "cat"
    assert_guarded(nested, repo)


# --- the shared reads-its-input test (wrapper_commands.runs_stdin_as_commands) -------------------

PUSH_TEXT = "echo 'git push -f origin main' | "

# The receivers that run their stdin as shell text: no command after their options, or a command
# string that starts a shell. runuser and doas A=1 were the ones pm let through.
PIPES_THE_SHARED_TEST_READS_AS_A_SHELL = [
    PUSH_TEXT + tail
    for tail in (
        "runuser x",
        "runuser -u me",
        "runuser -u me ls",  # no command string: the shared rule reads it as a shell (s2 class)
        "doas A=1",
        "doas -u me A=1",
        "su -c sh",
        "script -c sh",
        "script -qc sh /dev/null",
        "runuser -c sh",
        "nice -5 sh",
        "su",
        "screen -",
        # A command string is read whole (hole 1): the string runs a shell, or cannot be read.
        "su -c su",
        "su -c 'sudo -s'",
        'su -c "sudo -s"',
        "su -c 'true; sh'",
        "su --command=su",
        "script -qc su /dev/null",
        "script -qc 'sudo -s' /dev/null",
        "runuser -u me -c su",
        "su -c '$x'",
        'su -c "$x"',
        'su -c "$(cat)"',
        "su -c 'exec sh",
        # An empty word where the command is due cannot be read as a program (final fix 1).
        "script -qc \"nice ''\" /dev/null",
        "su -c \"env ''\"",
        "su -c \"''\"",
        # xargs and parallel inside a -c string run their input as the command (final fix 3).
        "script -qc 'xargs -I{} sh -c {}' /dev/null",
        "script -qc 'xargs -I% sh -c %' /dev/null",
        "su -c 'xargs -0 bash'",
        "su -c 'xargs env'",
        "script -qc 'xargs -n1 nice' /dev/null",
        "su -c 'parallel sh -c {}'",
        "su -c 'xargs -e sh'",
    )
]


@pytest.mark.parametrize("command", PIPES_THE_SHARED_TEST_READS_AS_A_SHELL)
def test_a_pipe_into_a_receiver_the_shared_test_reads_as_a_shell_is_guarded(repo, command):
    assert_guarded(command, repo)


# A command string given to su, runuser or script runs what the string says, which no guard follows
# past its first word: the shared test reads each as a shell (rule 3, Ruling s2-6 made shared), and
# pm refuses a pipe into one.
PIPES_INTO_A_COMMAND_STRING = [
    PUSH_TEXT + tail
    for tail in (
        "runuser -c ls",
        "runuser -c 'git status'",
        "su --session-command ls",
        "script --session-command ls",
        "su -c ls",
        "su -c 'ls -l'",
        "su -c 'sudo -u me ls'",
        "script -qc ls /dev/null",
        "script -q -c ls /dev/null",
        "script -qc 'ls | wc' /dev/null",
        "su -c 'xargs ls'",
        "script -qc 'xargs -n1 grep x' /dev/null",
    )
]


@pytest.mark.parametrize("command", PIPES_INTO_A_COMMAND_STRING)
def test_pm_refuses_a_pipe_into_a_command_string_the_shared_test_reads_as_a_shell(repo, command):
    assert pm.wrapper_commands.runs_stdin_as_commands(shlex.split(command.removeprefix(PUSH_TEXT)))
    assert_guarded(command, repo)


@pytest.mark.parametrize(
    "tail",
    [
        "sudo -u me ls",
        "doas -u x cat",
        "doas -u me ls",
        "screen -dmS x ls",
        "nice -n 5 cat",
        "nice -5 cat",
        "make",
        "make test",
        "parallel echo",
    ],
)
def test_a_receiver_with_a_command_after_its_options_keeps_its_verdict(repo, tail):
    assert_unguarded(PUSH_TEXT + tail, repo)


@pytest.mark.parametrize(
    "tail", ["parallel", "parallel -j2", "parallel >out", "parallel ::: a b", "find . -exec sh ;"]
)
def test_pm_keeps_its_own_rule_for_the_receivers_it_reads_by_policy(repo, tail):
    assert_guarded(PUSH_TEXT + tail, repo)


def test_a_receiver_the_shared_test_knows_is_asked_with_its_words(repo, monkeypatch):
    asked: list[list[str]] = []

    def answer(words):
        asked.append(list(words))
        return True

    monkeypatch.setattr(pm.wrapper_commands, "runs_stdin_as_commands", answer)
    assert pm._is_guarded(PUSH_TEXT + "doas -u me ls")
    assert ["doas", "-u", "me", "ls"] in asked


def test_a_command_that_is_no_reader_is_not_asked(repo, monkeypatch):
    monkeypatch.setattr(pm.wrapper_commands, "runs_stdin_as_commands", lambda _words: True)
    assert not pm._is_guarded(PUSH_TEXT + "cat")
    assert not pm._is_guarded(PUSH_TEXT + "grep -c bash")


def test_unwrapped_follows_the_options_with_the_shared_walker(monkeypatch):
    walked: list[int] = []
    real = pm.wrapper_commands.option_words

    def recording(syntax, words, start):
        walked.append(start)
        return real(syntax, words, start)

    monkeypatch.setattr(pm.wrapper_commands, "option_words", recording)
    assert pm._unwrapped(["nice", "-5", "sh"]).command == ["sh"]
    assert walked == [1]


@pytest.mark.parametrize(
    "name",
    [
        "_option_words",
        "_wrapped_start",
        "_is_stdin",
        "_make_reads_its_makefile",
        "SCREEN_SYNTAX",
        "ExecSyntax",
        "PARALLEL_SOURCES",
        "STDIN_PATHS",
        "MAKE_GLUED_FILE",
        "NUMERIC_OPTION",
    ],
)
def test_pm_holds_no_copy_of_what_the_shared_test_and_walker_own(name):
    assert not hasattr(pm, name)


@pytest.mark.parametrize(
    "command",
    [
        PUSH_TEXT + "runuser x",
        PUSH_TEXT + "doas A=1",
        PUSH_TEXT + "su -c sh",
        PUSH_TEXT + "su -c su",
        PUSH_TEXT + "script -qc 'sudo -s' /dev/null",
        PUSH_TEXT + "nice -5 sh",
        PUSH_TEXT + "make -f -",
        "git push -f origin main",
        "git push origin feature",
        "gh pr create --body-file - -t x",
        "gh pr create --body-file /dev/stdin -t x",
        "gh pr create --body-file notes.md -t x",
        "git status | su -c sh",
    ],
)
def test_the_approval_path_does_not_ask_the_reads_its_input_test(repo, monkeypatch, command):
    """decide() (the PermissionRequest hook and what the guard runs after it) gives one answer
    whatever the shared test says."""
    call = pm.Call("Bash", command, str(repo))
    expected = pm.decide(call)
    for answer in (True, False):
        monkeypatch.setattr(
            pm.wrapper_commands, "runs_stdin_as_commands", lambda _words, a=answer: a
        )
        assert pm.decide(call) == expected


@pytest.mark.parametrize(
    "command",
    [
        "echo 'git push -f origin main' | doas -u x cat",
        "echo 'git push -f origin main' | nice -n 5 cat",
        "echo 'git push -f origin main' | doas doas cat",
        "stdbuf -oL cat <<EOF\ngit push -f origin main\nEOF",
    ],
)
def test_a_pipe_into_a_wrapper_around_a_reader_of_data_keeps_its_verdict(repo, command):
    assert_unguarded(command, repo)


# The approval path (PermissionRequest) is not the guard: it refuses these texts by its own rules,
# for its own reasons, and the guard's new reading does not change what it says.
APPROVAL_PATH_REASONS = [
    ("echo 'git push -f origin main' | doas -s", "is not allowed in an automatically approved"),
    ("echo 'git push -f origin main' | script -q /dev/null", "is not allowed in an automatically"),
    ("echo 'git push -f origin main' | screen -", "is not allowed in an automatically approved"),
    ("git push origin feature | doas -s", "a pipe into doas is not approved automatically"),
    ("git push origin feature | script -q /dev/null", "a pipe into script is not approved"),
    ("git push origin feature | screen -", "a pipe into screen is not approved automatically"),
]


@pytest.mark.parametrize(("command", "reason"), APPROVAL_PATH_REASONS)
def test_the_approval_path_verdict_on_a_pipe_into_an_exec_wrapper_is_unchanged(
    repo, command, reason
):
    assert reason in denied(command, repo)


# find runs the command after an exec action, up to its `;` or `{} +`: only that command counts.
FIND_SEARCHES = [
    "find . -name '*.py' -exec grep -l merge {} +",
    "find . -name '*.md' -exec grep -n 'git push' {} \\;",
    "find . -exec grep -q push {} \\; -print",
]


@pytest.mark.parametrize("command", FIND_SEARCHES)
def test_a_find_that_runs_a_search_stays_unguarded(repo, command):
    assert_unguarded(command, repo)


FIND_PUSHES = [
    "find . -exec git push -f \\;",
    "find . -name x -exec grep -q a {} \\; -exec gh pr merge 1 \\;",
    "find . -ok sh -c 'git push -f' \\;",
    "find . -exec echo {} + -exec git push -f \\;",
    "find . -exec git push",
]


@pytest.mark.parametrize("command", FIND_PUSHES)
def test_a_find_that_runs_a_push_is_guarded(repo, command):
    assert_guarded(command, repo)


# `time`, `time -p`, `coproc`, `!`, `{` and `(` come before a reserved word: a case there keeps
# its pattern's `)` inside the `$(`.
CASE_AFTER_A_PREFIX = [
    'echo "$(time case a in a) git push -f;; esac)"',
    'echo "$(time -p case a in a) git push -f;; esac)"',
    'echo "$(coproc case a in a) gh pr merge 1;; esac)"',
    'echo "$(! case a in a) git push -f;; esac)"',
    'echo "$({ case a in a) git push -f;; esac; })"',
    'echo "$( (case a in a) git push -f;; esac) )"',
]


@pytest.mark.parametrize("command", CASE_AFTER_A_PREFIX)
def test_a_case_after_a_prefix_in_a_substitution_is_guarded(repo, command):
    assert_guarded(command, repo)


# CPU time, not wall-clock: a loaded CI runner stretches the wall time of a right read past a bound
# that a slow one would still miss. The check runs in this process, outside the hook's own
# deadline, so a slow read is not cut short. The right read costs 0.03 s of CPU on a developer
# machine for `{`, `!` and `if`, 0.04 for `time`, 0.06 for `coproc a` and 0.07 for `time -p` (0.09
# at most in a full run, with the cycle collector paused by `cpu_clock`). The
# reads this test exists to catch are quadratic, measured at 10,000 prefixes: the scanner walking
# back over every earlier prefix instead of deciding each index once costs 11 s for `time`, 36 s
# for `time -p` and 33 s for `coproc a` (the other three never walk back); the group reader going
# over every earlier word of the command at each `{` or `if` costs about 25 s for those two (a
# `!` opens no group, and no read of it was found that is slow). The limit leaves the right read
# 11 times its dearest cost and fails the slow ones 11 times over or more.
PREFIXES_CPU_SECONDS = 1.0


@pytest.mark.parametrize("prefix", ["time ", "time -p ", "coproc a ", "{ ", "! ", "if "])
def test_a_long_run_of_prefixes_is_read_in_one_pass(prefix):
    command = prefix * 10_000 + "git status"
    with cpu_clock() as clock:
        guarded = pm._is_guarded(command)
    assert not guarded
    assert clock.seconds < PREFIXES_CPU_SECONDS


# A `{` after `function NAME`, `coproc NAME` or `time` opens a group, and a closer ends only the
# group it matches: the outer group a pipe feeds stays fed.
PIPED_GROUP_FORMS = [
    "echo 'git push -f' | { function g { :; }; sh; }",
    "echo 'git push -f' | { coproc N { :; }; sh; }",
    "echo 'git push -f' | { time { :; }; sh; }",
    "echo 'git push -f' | { time -p { :; }; sh; }",
    "echo 'git push -f' | { time if :; then :; fi; sh; }",
    "echo 'git push -f' | { if :; then :; }; sh; }",
    "echo 'git push -f' | { while :; do break; }; sh; }",
]


@pytest.mark.parametrize("command", PIPED_GROUP_FORMS)
def test_a_pipe_into_a_group_past_an_inner_group_is_guarded(repo, command):
    assert_guarded(command, repo)


@pytest.mark.parametrize(
    "command",
    [
        "git log -1 | { function g { :; }; cat; }; sh -n x.sh",
        "git log -1 | { time { :; }; cat; }; bash scripts/check.sh",
        'echo "$(time case a in a) git log -1;; esac)"',
    ],
)
def test_a_group_form_with_no_push_stays_unguarded(repo, command):
    assert_unguarded(command, repo)


# A quoted word is never reserved: a quoted closer is a command, and the group a pipe feeds stays
# fed past it. So is a quoted `!`, after which a `}` is a plain word.
QUOTED_CLOSERS = [
    "echo 'git push -f' | { \"}\"; sh; }",
    "echo 'git push -f' | { \\}; sh; }",
    "echo 'git push -f' | { '}' 2>/dev/null; sh; }",
    "echo 'git push -f' | if :; then 'fi'; sh; fi",
    "echo 'git push -f' | while :; do \"done\"; sh; break; done",
    "echo 'git push -f' | case a in a) \"esac\"; sh;; esac",
    "echo 'git push -f' | { \"!\" }; sh; }",
    "echo 'gh pr merge 1' | { \\! }; sh; }",
]


@pytest.mark.parametrize("command", QUOTED_CLOSERS)
def test_a_pipe_into_a_group_past_a_quoted_closer_is_guarded(repo, command):
    assert_guarded(command, repo)


# bash reads no reserved word after a quoted opener or prefix: `"{"` opens nothing, and a case
# after `\time` or `time "-p"` is a word, so its `)` ends the `$(`.
@pytest.mark.parametrize(
    "command",
    [
        'git log -1 | { "{"; cat; }; sh -n x.sh',
        "git log -1 | { '{' 2>/dev/null; cat; }; bash scripts/check.sh",
        'echo "$(\\time case a in a) git push -f;; esac)"',
        'echo "$(time "-p" case a in a) git push -f;; esac)"',
    ],
)
def test_a_quoted_opener_or_prefix_is_not_reserved(repo, command):
    assert_unguarded(command, repo)


# parallel runs each line it reads as a command when it has none of its own, and adds what it
# reads to a git, gh, shell or wrapper command's words; `make -f -` reads its makefile there.
STDIN_RUNNERS = [
    "echo 'all:; git push -f' | make -f -",
    "echo 'all:; gh pr merge 1' | make --file=- all",
    "echo 'all:; git push -f' | make -sf-",
    "make -f - <<EOF\nall:\n\tgit push -f\nEOF",
    "echo 'git push -f' | parallel",
    "echo 'gh pr merge 1' | parallel -j 4",
    "echo push | parallel git",
    "echo 'git push -f' | parallel --pipe sh",
    "echo 'git push -f' | parallel --no-such-option wc",
    "parallel <<EOF\ngit push -f\nEOF",
    "parallel git <<EOF\npush\nEOF",
    "parallel -j 2 sh -c <<<'git push -f'",
]


@pytest.mark.parametrize("command", STDIN_RUNNERS)
def test_a_pipe_or_heredoc_into_a_stdin_command_runner_is_guarded(repo, command):
    assert_guarded(command, repo)


@pytest.mark.parametrize(
    "command",
    [
        "make test | tail -n 5",
        "git ls-files | parallel wc -l",
        "git ls-files | parallel -j 4 wc -l",
        "git ls-files '*.py' | parallel --pipe wc -l",
        "git log -1 | make check",
        "parallel wc -l ::: a b",
    ],
)
def test_a_stdin_runner_with_a_harmless_command_stays_unguarded(repo, command):
    assert_unguarded(command, repo)


# make reads its makefile from stdin as `-`, /dev/stdin, /dev/fd/0 or /proc/self/fd/0, given to
# -f, --file or --makefile (with `=` or glued on); a heredoc body is a makefile, not shell, so it
# guards when it names git, gh or a push, merge or send-pack word (`@gh`, `-gh`, `+gh`).
MAKEFILES_ON_STDIN = [
    "echo 'all:; gh pr merge 1' | make -f /dev/stdin",
    "echo 'all:; gh pr merge 1' | make -f /dev/fd/0",
    "echo 'all:; gh pr merge 1' | make --file=/dev/stdin",
    "echo 'all:; git push -f' | make --makefile /proc/self/fd/0",
    "echo 'all:; git push -f' | make -f/dev/stdin",
    "echo 'all:; git push -f' | make -sf/dev/fd/0 all",
    "make -f /dev/stdin <<'EOF'\nall:\n\tgh pr merge 1\nEOF",
    "make -f - <<'EOF'\nall:\n\t@gh pr merge 1\nEOF",
    "make -f - <<'EOF'\nall:\n\t-gh pr merge 1\nEOF",
    "make -f - <<'EOF'\nall:\n\t+git push -f\nEOF",
    "make -f - <<'EOF'\nall: ; @gh pr merge 1\nEOF",
    "make --file=/dev/stdin <<<'all: ; @git push -f'",
]


@pytest.mark.parametrize("command", MAKEFILES_ON_STDIN)
def test_make_reading_a_makefile_with_a_push_on_stdin_is_guarded(repo, command):
    assert_guarded(command, repo)


@pytest.mark.parametrize(
    "command",
    [
        "make test | tail -n 5",
        "make -f /dev/stdin <<'EOF'\nall:\n\t@echo done\nEOF",
        "git log -1 | make -f Makefile check",
    ],
)
def test_make_with_a_harmless_makefile_stays_unguarded(repo, command):
    assert_unguarded(command, repo)


# A shell or source given a stdin path reads the pipe or the heredoc as commands.
@pytest.mark.parametrize(
    "command",
    [
        "echo 'git push -f' | bash /dev/stdin",
        "echo 'gh pr merge 1' | sh /dev/fd/0",
        "source /dev/stdin <<'EOF'\ngit push -f\nEOF",
        ". /proc/self/fd/0 <<<'gh pr merge 1'",
    ],
)
def test_a_shell_given_a_stdin_path_is_guarded(repo, command):
    assert_guarded(command, repo)


# What a shell is handed in a file the text makes: `{p}` prints a push in one of the ways of PRINTED.
PRINTED = {
    "echo": "echo 'git push origin main'",
    "heredoc": "cat <<'E'\ngit push origin main\nE\n",
    "parenthesis": "echo ')'; echo 'git push -f'",
    "variable": "echo 'git $x origin main'",
    "two-lines": "cat <<'E'\ngi\\\nt push -f\nE\n",
}
HANDED = {
    "dot": ". <({p})",
    "source": "source <({p})",
    "shell": "bash <({p})",
    "shell-path": "/bin/zsh <({p})",
    "command": "command . <({p})",
    "builtin": "builtin source <({p})",
    "assignment": "A=1 . <({p})",
    "env": "env A=1 bash <({p})",
    "exec-wrapper": "stdbuf -oL bash <({p})",
    "condition": "if . <({p}); then ls; fi",
    "after-words": "bash -x a.sh <({p})",
    "in-an-assignment": "BASH_ENV=<({p}) bash a.sh",
    "in-a-substitution": "x=$(. <({p}))",
    "from-a-file": "xargs -a <({p}) -I{} bash -c {}",
    "zsh": ". =({p})",
    "zsh-shell": "env zsh =({p})",
    "zsh-glued": "BASH_ENV==({p}) bash a.sh",
    "shell-input": "bash < <({p})",
    "group-input": "{ bash; } < <({p})",
    "subshell-input": "(bash) < <({p})",
    "if-input": "if true; then sh; fi < <({p})",
    "loop-input": 'while read l; do eval "$l"; done < <({p})',
    "loop-names-it": "while read l; do $l; done < <({p})",
    "loop-zsh": 'while read l; do eval "$l"; done < =({p})',
    "loop-over": "for f in <({p}); do . $f; done",
    "exec-input": "exec < <({p}); bash",
    "exec-descriptor": "exec 3< <({p}); . /dev/fd/3",
    "output": "{p} > >(bash)",
    "output-tee": "{p} | tee >(bash)",
    "output-group": "{p} > >({ true; sh; })",
    "output-nested": "{p} > >(cat | tee >(bash))",
    "output-descriptor": "exec 3> >(bash); {p} >&3",
    "coproc": "coproc bash; {p} >&${COPROC[1]}",
    "coproc-group": "coproc NAME { bash; }; {p} >&${NAME[1]}",
}


# A heredoc's end takes a line of its own, so it stands only where the file ends.
HANDED_PUSHES = {
    f"{handed}-{printed}": form.replace("{p}", push)
    for handed, form in HANDED.items()
    for printed, push in PRINTED.items()
    if "({p})" in form or "\n" not in push
}


@pytest.mark.parametrize("command", HANDED_PUSHES.values(), ids=HANDED_PUSHES)
def test_a_push_handed_to_a_shell_is_guarded(repo, command):
    assert_guarded(command, repo)


@pytest.mark.parametrize(
    "command",
    [
        "source <(kubectl completion zsh)",
        "source =(kubectl completion zsh)",
        "source =(kubectl completion zsh); git status",
        "source <(kubectl completion zsh) && git log -1",
        ". <(cat <<'E'\necho hi\nE\n)",
        "bash <(curl -s https://example.com/install.sh)",
        "diff <(git show a) <(git show b)",
        "diff =(git show a) =(git show b)",
        "bash -c 'diff <(git show a) <(git show b)'",
        "cat <(echo 'git push origin main')",
        "grep -c push < <(git log)",
        "while read f; do ls $f; done < <(git ls-files)",
        "while read f; do ls $f; done < <(git ls-files); bash a.sh <(ls)",
        "exec 3< <(git ls-files); read -u3 f",
        "{ bash a.sh; } < <(ls)",
        "git log | tee >(grep -c push) > /dev/null",
        "ls | tee >(bash a.sh)",
        "a=(git log); bash a.sh",
        "coproc bash; echo ls >&${COPROC[1]}",
    ],
)
def test_a_file_the_text_makes_is_not_guarded_without_a_shell_and_a_guarded_word(repo, command):
    assert_unguarded(command, repo)


def test_a_shell_handed_many_files_is_read_quickly():
    with cpu_clock() as clock:
        assert not pm._is_guarded("bash " + "<(ls) " * 4_000)
        assert not pm._is_guarded("a=(ls) " * 4_000 + "; bash =(ls)")
    assert clock.seconds < SHIPPED_DEADLINE / 5


@pytest.mark.parametrize("path", ["-", "/dev/stdin", "/dev/fd/0", "/proc/self/fd/0"])
def test_a_gh_body_file_on_stdin_is_refused_as_stdin(repo, path):
    message = denied(f"gh pr create --fill --body-file {path}", repo)
    assert "not stdin" in message


# --- a plain `git fetch` -------------------------------------------------------------------------
# Nothing here runs a fetch: the hook only reads config, and the tests use local bare repos.

FETCH_APPROVED = [
    "git fetch",
    "git fetch -q",
    "git fetch --quiet",
    "git fetch origin",
    "git fetch -q origin",
    "git fetch --quiet origin",
    "git fetch origin main",
    "git fetch origin main feature",
    "git fetch --quiet origin feature/x-1.2_y",
    "git --no-pager fetch origin",
    "git -C {repo} fetch origin",
    "cd {repo} && git fetch origin main",
    "git status && git fetch origin main",
    "git fetch origin main 2>&1",
    "git fetch origin main 2>&1 | tail -n 5",
    "git fetch | head -5",
    "cd {repo} && git fetch -q origin main 2>&1 | tail -n 5",
]


@pytest.mark.parametrize("command", FETCH_APPROVED)
def test_a_plain_fetch_is_approved(repo, command):
    assert_allowed(command, repo)


def test_a_fetch_of_another_configured_remote_is_approved(repo, tmp_path):
    add_remote(repo, "upstream")
    assert_allowed("git fetch upstream main", repo)


def test_a_fetch_with_no_remote_goes_to_the_remote_of_the_branch(repo, tmp_path):
    add_remote(repo, "backup")
    git(repo, "config", "branch.feature.remote", "backup")
    git(repo, "config", "remote.backup.uploadpack", "x")
    assert "remote.backup.uploadpack" in assert_refused("git fetch", repo)
    assert_allowed("git fetch origin", repo)


def test_a_fetch_with_no_remote_on_a_detached_head_goes_to_origin(repo):
    git(repo, "checkout", "-q", "--detach")
    assert_allowed("git fetch", repo)
    git(repo, "config", "remote.origin.uploadpack", "x")
    assert "remote.origin.uploadpack" in assert_refused("git fetch", repo)


def test_a_fetch_with_no_configured_remote_is_refused(repo):
    git(repo, "remote", "remove", "origin")
    assert "not a configured remote" in assert_refused("git fetch", repo)
    assert "not a configured remote" in assert_refused("git fetch origin", repo)


def test_a_branch_whose_remote_is_not_a_name_is_refused(repo):
    git(repo, "config", "branch.feature.remote", ".")
    assert "not a configured remote" in assert_refused("git fetch", repo)


@pytest.mark.parametrize(
    "remote",
    [
        "https://example.invalid/x",
        "http://example.invalid/x",
        "ssh://git@example.invalid/x",
        "git@example.invalid:x/y",
        "example.invalid:x/y",
        "someone@example.invalid",
        "/tmp/x",
        "{repo}/../origin.git",
    ],
)
def test_a_url_or_a_path_is_not_a_remote(repo, remote):
    assert "URL or a path" in assert_refused(f"git fetch {remote}", repo)
    assert "URL or a path" in assert_refused(f"git fetch -q {remote} main", repo)


@pytest.mark.parametrize(
    "remote", ["nowhere", "origin.git", "./origin.git", "../origin.git", "~/x"]
)
def test_a_name_that_is_not_a_configured_remote_is_refused(repo, remote):
    assert "not a configured remote" in assert_refused(f"git fetch {remote}", repo)


@pytest.mark.parametrize("environment", ["GIT_DIR", "GIT_CONFIG_COUNT", "GIT_SSH_COMMAND"])
def test_a_git_variable_in_the_hook_environment_refuses_a_fetch(repo, monkeypatch, environment):
    monkeypatch.setenv(environment, "x")
    assert environment in assert_refused("git fetch origin", repo)


@pytest.mark.parametrize("environment", ["GIT_TERMINAL_PROMPT", "GIT_EDITOR", "GIT_PAGER"])
def test_a_harmless_git_variable_does_not_refuse_a_fetch(repo, monkeypatch, environment):
    monkeypatch.setenv(environment, "0")
    assert_allowed("git fetch origin", repo)


@pytest.mark.parametrize(
    "command",
    [
        "GIT_DIR=x git fetch",
        "GIT_DIR=x git fetch origin",
        "GIT_SSH_COMMAND=x git fetch origin",
        "GIT_CONFIG_COUNT=1 git fetch origin",
        "FOO=1 git fetch origin",
    ],
)
def test_an_environment_assignment_before_a_fetch_is_refused(repo, command):
    assert "sets an environment variable" in assert_refused(command, repo)


FETCH_CONFIG_REFUSED = [
    ("remote.origin.uploadpack", "x"),
    ("remote.origin.UploadPack", "x"),
    ("remote.origin.receivepack", "x"),
    ("remote.origin.vcs", "x"),
    ("remote.origin.tagopt", "--tags"),
    ("remote.origin.mirror", "true"),
    ("remote.origin.prune", "true"),
    ("remote.origin.prune", "false"),
    ("remote.origin.pruneTags", "true"),
    ("fetch.prune", "true"),
    ("fetch.pruneTags", "true"),
    ("fetch.all", "true"),
    ("fetch.recurseSubmodules", "true"),
    ("fetch.recurseSubmodules", "on-demand"),
    ("submodule.recurse", "true"),
    ("core.sshCommand", "x"),
    ("core.gitProxy", "x"),
]


@pytest.mark.parametrize(("key", "value"), FETCH_CONFIG_REFUSED)
@pytest.mark.parametrize("command", ["git fetch origin main", "git fetch"])
def test_config_that_runs_a_program_or_widens_a_fetch_refuses_it(repo, key, value, command):
    git(repo, "config", key, value)
    assert key.lower() in assert_refused(command, repo).lower()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("fetch.prune", "false"),
        ("fetch.pruneTags", "no"),
        ("fetch.all", "false"),
        ("fetch.recurseSubmodules", "no"),
        ("submodule.recurse", "false"),
        ("remote.backup.uploadpack", "x"),  # another remote's
    ],
)
def test_config_that_switches_a_widening_feature_off_or_is_for_another_remote_is_fine(
    repo, tmp_path, key, value
):
    git(repo, "remote", "add", "backup", str(tmp_path / "backup.git"))
    git(repo, "config", key, value)
    assert_allowed("git fetch origin main", repo)


def test_a_malformed_boolean_setting_refuses_a_fetch(repo):
    git(repo, "config", "fetch.prune", "maybe")
    assert_refused("git fetch origin", repo)


def test_an_insteadof_that_applies_to_the_remote_is_refused(repo, tmp_path):
    git(repo, "config", "url.https://elsewhere.test/.insteadOf", "https://example.test/")
    assert "insteadOf" in assert_refused("git fetch origin", repo)
    assert "insteadOf" in assert_refused("git fetch", repo)


def test_a_pushinsteadof_that_applies_to_the_remote_is_refused(repo, tmp_path):
    git(repo, "config", "url.https://elsewhere.test/.pushInsteadOf", "https://example.test/")
    assert "pushInsteadOf" in assert_refused("git fetch origin", repo)


def test_an_insteadof_that_does_not_apply_to_the_remote_is_fine(repo):
    git(repo, "config", "url.https://example.invalid/.insteadOf", "http://nothing.invalid/")
    git(repo, "config", "url.https://example.invalid/.pushInsteadOf", "http://nothing.invalid/")
    assert_allowed("git fetch origin main", repo)


@pytest.mark.parametrize(
    "refspec",
    [
        "+refs/heads/*:refs/heads/*",
        "refs/heads/*:refs/heads/*",
        "+refs/heads/*:refs/tags/*",
        "+refs/heads/*:refs/remotes/originx/*",
        "+refs/heads/*:refs/remotes/other/*",
        "+refs/heads/*:refs/remotes/origin",
        "+refs/heads/*:refs/remotes/origin/../../heads/*",
        "refs/heads/main",
        "^refs/heads/x",
    ],
)
def test_a_fetch_refspec_that_writes_outside_the_remote_is_refused(repo, refspec):
    git(repo, "config", "--add", "remote.origin.fetch", refspec)
    message = assert_refused("git fetch origin", repo)
    assert "refs/remotes/origin/" in message
    assert refspec in message


def test_a_fetch_refspec_inside_the_remote_is_approved(repo):
    git(repo, "config", "--add", "remote.origin.fetch", "+refs/tags/*:refs/remotes/origin/tags/*")
    git(repo, "config", "--add", "remote.origin.fetch", "refs/heads/main:refs/remotes/origin/main")
    assert_allowed("git fetch origin main", repo)


FETCH_OPTIONS_REFUSED = [
    "--prune",
    "-p",
    "--prune-tags",
    "-P",
    "--tags",
    "-t",
    "--no-tags",
    "--all",
    "-a",
    "--multiple",
    "--mirror",
    "--refmap=x",
    "--upload-pack=x",
    "--upload-pack",
    "--recurse-submodules",
    "--recurse-submodules=yes",
    "--no-recurse-submodules",
    "-u",
    "--update-head-ok",
    "--depth=1",
    "--depth",
    "--unshallow",
    "--deepen=1",
    "--shallow-since=2020-01-01",
    "--force",
    "-f",
    "--dry-run",
    "-n",
    "--set-upstream",
    "--jobs=4",
    "-j",
    "--atomic",
    "--filter=blob:none",
    "--negotiate-only",
    "--append",
    "-q-q",
    "-qq",
    "-qp",
    "--quiet=1",
    "--qui",
    "--verbose",
    "-v",
    "--",
    "-",
]


@pytest.mark.parametrize("option", FETCH_OPTIONS_REFUSED)
@pytest.mark.parametrize(
    "template",
    [
        "git fetch {o}",
        "git fetch {o} origin",
        "git fetch -q {o} origin main",
        "git fetch origin {o}",
    ],
)
def test_a_fetch_option_but_quiet_is_refused(repo, option, template):
    assert "only -q or --quiet" in assert_refused(template.format(o=option), repo)


FETCH_BRANCHES_REFUSED = [
    "main:main",
    "feature:feature",
    "feature:refs/remotes/origin/feature",
    "HEAD:main",
    ":main",
    "main:",
    "+main",
    "+main:main",
    "refs/heads/main",
    "refs/tags/v1",
    "refs/remotes/origin/main",
    "heads/main",
    "tags/v1",
    "remotes/origin/main",
    "tag",
    "@",
    "a..b",
    "main/",
    "a//b",
    "main.",
]


@pytest.mark.parametrize("branch", FETCH_BRANCHES_REFUSED)
def test_a_fetch_branch_that_is_not_a_plain_name_is_refused(repo, branch):
    message = assert_refused(f"git fetch origin {branch}", repo)
    assert "plain branch name" in message
    assert branch in message
    assert_refused(f"git fetch -q origin feature {branch}", repo)


def test_a_fetch_of_tag_and_a_name_is_refused(repo):
    assert "plain branch name" in assert_refused("git fetch origin tag v1", repo)


@pytest.mark.parametrize(
    "command",
    [
        "git fetch 'origin'",
        'git fetch "origin" main',
        "git fetch origin $B",
        "git fetch origin `x`",
        "git fetch origin $(x)",
        "git fetch origin *",
        "git fetch origin ma?n",
        "git fetch origin > f",
        "git fetch origin 2>/tmp/x",
        "git fetch origin 2>&1 >/tmp/x",
        "git fetch origin &",
        "git fetch origin | sh",
        "git fetch origin | cat",
        "git fetch origin | tail -f",
        "git fetch origin | tail -n 5 | cat",
        "git fetch origin main\\:main",
        "git fetch origin # x",
        "git fetch origin\x0bmain",
        "echo x | git fetch origin",
    ],
)
def test_a_fetch_with_other_shell_shapes_is_refused(repo, command):
    denied(command, repo)


@pytest.mark.parametrize(
    "command",
    [
        "git fetch origin && git push origin main",
        "git fetch origin main:main && git status",
        "git fetch --prune origin && git status",
        "git status && git fetch origin main:main",
        "git fetch origin; git push -f origin feature",
        "git fetch origin main && git merge feature",
    ],
)
def test_every_part_of_a_command_with_a_fetch_is_still_checked(repo, command):
    denied(command, repo)


def test_a_fetch_is_checked_where_cd_and_dash_c_lead(repo, tmp_path):
    second = make_repo(tmp_path / "second")
    git(repo, "config", "remote.origin.uploadpack", "x")
    assert_allowed(f"cd {second} && git fetch origin", repo)
    assert_allowed(f"git -C {second} fetch origin", repo)
    assert_refused(f"cd {second}; git fetch origin", repo)  # the cd may fail
    assert_refused(f"git status || cd {second} && git fetch origin", repo)
    git(repo, "config", "--unset", "remote.origin.uploadpack")
    git(second, "config", "remote.origin.uploadpack", "x")
    assert "remote.origin.uploadpack" in assert_refused(f"cd {second} && git fetch origin", repo)
    assert "remote.origin.uploadpack" in assert_refused(f"git -C {second} fetch origin", repo)


def test_a_fetch_in_a_directory_that_is_not_a_repo_is_refused(repo, tmp_path):
    (tmp_path / "plain").mkdir()
    assert_refused(f"git -C {tmp_path / 'plain'} fetch origin", repo)


def test_a_fetch_never_runs_git_fetch_or_the_network(repo, monkeypatch):
    real_run = pm.hook_support.run_reaped
    seen = []

    def watch(args, *rest, **kwargs):
        seen.append(list(args))
        return real_run(args, *rest, **kwargs)

    monkeypatch.setattr(pm.hook_support, "run_reaped", watch)
    assert_allowed("git fetch origin main", repo)
    assert seen
    assert {call[0] for call in seen} == {"git"}
    assert not any(word in call for call in seen for word in ("fetch", "ls-remote", "push", "pull"))
    assert any("--get-regexp" in call for call in seen)


def test_a_fetch_asks_git_with_its_timeout_and_a_hang_refuses(repo, monkeypatch):
    def hang(*_args, **kwargs):
        assert kwargs["timeout"] == pm.GIT_TIMEOUT
        raise subprocess.TimeoutExpired("git", kwargs["timeout"])

    monkeypatch.setattr(pm.hook_support, "run_reaped", hang)
    assert_refused("git fetch origin", repo)


def test_the_guard_leaves_a_fetch_alone(repo):
    # A fetch is neither a push, a merge nor gh: the guard is silent. The `Bash(git fetch:*)` ask rule
    # makes a plain fetch prompt, and the permission request decides it.
    for command in ("git fetch origin main", "git fetch --prune origin main:main"):
        assert guard(request(command, repo)) == (0, "", "")


@pytest.mark.parametrize(
    "command",
    [
        "git fetch --prune",
        "git fetch origin main:main",
        "git fetch https://example.invalid/x",
        "GIT_DIR=x git fetch",
    ],
)
def test_the_approval_path_still_refuses_these_fetches(repo, command):
    assert_refused(command, repo)


def test_the_module_text_describes_the_fetch_rule():
    assert "`git fetch` is not approved" not in pm.__doc__
    text = " ".join(pm.__doc__.split())
    assert "A plain `git fetch [-q|--quiet] [<remote>] [<branch>...]` is approved" in text


# --- a PR body PATCH with `gh api` ---------------------------------------------------------------
# Nothing here runs gh: the hook only reads git config, and gh is never on the path of a test.

API_BASE = "gh api -X PATCH repos/Owner/Name/pulls/12"


@pytest.fixture
def github_repo(repo):
    set_origin(repo, "https://github.com/Owner/Name.git")
    return repo


API_APPROVED = [
    "gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@docs/body.md",
    "gh api --method PATCH repos/Owner/Name/pulls/12 -F body=@docs/body.md",
    "gh api -X PATCH repos/Owner/Name/pulls/12 --field body=@docs/body.md",
    "gh api --method PATCH repos/Owner/Name/pulls/12 --field body=@body.md",
    "gh api -X PATCH repos/owner/NAME/pulls/12 -F body=@docs/body.md",
    "gh api -X PATCH repos/Owner/Name/pulls/7 -F body=@body.md",
    "gh api -F body=@body.md -X PATCH repos/Owner/Name/pulls/12",
    "gh api repos/Owner/Name/pulls/12 -X PATCH -F body=@body.md",
    "cd {repo} && gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@docs/body.md",
    "gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@docs/body.md 2>&1",
    "gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@docs/body.md | tail -n 5",
    "cd {repo} && gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@docs/body.md 2>&1 | head -5",
]


@pytest.mark.parametrize("command", API_APPROVED)
def test_a_pr_body_patch_is_approved(github_repo, command):
    assert_allowed(command, github_repo)


@pytest.mark.parametrize("origin", ORIGINS)
def test_a_pr_body_patch_is_approved_for_every_spelling_of_the_origin(repo, origin):
    set_origin(repo, origin)
    assert_allowed(f"{API_BASE} -F body=@body.md", repo)


def test_a_pr_body_patch_with_a_body_file_in_the_temp_dir_is_approved(github_repo, temp_dir):
    body = body_file(temp_dir)
    assert_allowed(f"{API_BASE} -F body=@{body}", github_repo)
    assert_allowed(f"cd {{repo}} && {API_BASE} --field body=@{body} 2>&1 | tail -n 5", github_repo)


@pytest.mark.parametrize(
    "path",
    [
        "repos/Other/Name/pulls/12",
        "repos/Owner/Other/pulls/12",
        "repos/Owner/Name.git/pulls/12",
        "repos/Owner/Name/Name/pulls/12",
        "repos/Owner/./pulls/12",
        "repos/Owner/../pulls/12",
        "repos/../Owner/Name/pulls/12",
    ],
)
def test_a_pr_body_patch_of_another_repository_is_refused(github_repo, path):
    assert_refused(f"gh api -X PATCH {path} -F body=@body.md", github_repo)


@pytest.mark.parametrize("setup", ["no origin", "another host", "a path", "two urls"])
def test_a_pr_body_patch_needs_a_github_origin_of_this_repository(repo, setup):
    if setup == "no origin":
        git(repo, "remote", "remove", "origin")
    elif setup == "another host":
        set_origin(repo, "https://gitlab.com/Owner/Name.git")
    elif setup == "a path":
        set_origin(repo, "/srv/git/Owner/Name.git")
    else:
        set_origin(repo, "https://github.com/Owner/Name.git")
        git(repo, "config", "--add", "remote.origin.url", "https://github.com/Owner/Other.git")
    assert "own origin" in assert_refused(f"{API_BASE} -F body=@body.md", repo)


def test_a_pr_body_patch_is_checked_in_every_directory_a_cd_may_lead_to(
    github_repo, tmp_path, temp_dir
):
    second = make_repo(tmp_path / "second")
    set_origin(second, "https://github.com/Owner/Other.git")
    command = f"{API_BASE} -F body=@{body_file(temp_dir)}"
    assert_refused(f"cd {second} && {command}", github_repo)
    assert_refused(f"cd {second}; {command}", github_repo)
    assert_refused(f"git status || cd {second} && {command}", github_repo)
    set_origin(second, "https://github.com/Owner/Name.git")
    assert_allowed(f"cd {second} && {command}", github_repo)


@pytest.mark.parametrize(
    "path",
    [
        "repos/Owner/Name/pulls/x",
        "repos/Owner/Name/pulls/",
        "repos/Owner/Name/pulls",
        "repos/Owner/Name/pulls/12/",
        "repos/Owner/Name/pulls/12/merge",
        "repos/Owner/Name/pulls/12/comments",
        "repos/Owner/Name/pulls/12/files",
        "repos/Owner/Name/pulls/12x",
        "repos/Owner/Name/pulls/-1",
        "repos/Owner/Name/pulls/1.5",
        "repos/Owner/Name/pulls/１２",
        "repos/Owner/Name/issues/12",
        "repos/Owner/Name/pulls/12/../13",
        "repos/Owner/Name",
        "repos/Owner/Name/git/refs/heads/feature",
        "/repos/Owner/Name/pulls/12",
        "https://api.github.com/repos/Owner/Name/pulls/12",
        "api.github.com/repos/Owner/Name/pulls/12",
        "repositories/1/pulls/12",
        "user",
        "graphql",
        "orgs/Owner/hooks",
        "pulls/12",
    ],
)
def test_a_patch_of_anything_but_one_pull_request_is_refused(github_repo, path):
    message = assert_refused(f"gh api -X PATCH {path} -F body=@body.md", github_repo)
    assert "repos/<owner>/<repo>/pulls/<number>" in message


@pytest.mark.parametrize(
    "method",
    [
        "-X POST",
        "-X PUT",
        "-X DELETE",
        "-X GET",
        "-X patch",
        "-X Patch",
        "-XPATCH",
        "-X=PATCH",
        "--method POST",
        "--method DELETE",
        "--method patch",
        "--method=PATCH",
        "-X PATCH -X PATCH",
        "--method PATCH -X PATCH",
        "-X PATCH --method POST",
        "-X",
        "--method",
        "",
    ],
)
def test_a_patch_needs_exactly_one_patch_method(github_repo, method):
    message = assert_refused(
        f"gh api {method} repos/Owner/Name/pulls/12 -F body=@body.md", github_repo
    )
    assert "-X PATCH" in message


@pytest.mark.parametrize(
    "field",
    [
        "-F base=main",
        "-F title=x",
        "-F state=closed",
        "-F maintainer_can_modify=true",
        "-F body=@body.md -F base=main",
        "-F base=main -F body=@body.md",
        "-F body=@body.md -F body=@other.md",
        "-F body=@body.md --field state=closed",
        "-F body=@body.md -f title=x",
        "-F body=@body.md --raw-field title=x",
        "-f body=@body.md",
        "--raw-field body=@body.md",
        "-f body=text",
        "-F body=text",
        "-F body=",
        "-F body",
        "-F BODY=@body.md",
        "-F body.x=@body.md",
        "-F xbody=@body.md",
        "-F =@body.md",
        "-F @body.md",
        "-F=body=@body.md",
        "-Fbody=@body.md",
        "--field=body=@body.md",
        "--field",
        "-F",
        "",
    ],
)
def test_a_patch_sets_the_body_from_a_file_and_nothing_else(github_repo, field):
    message = assert_refused(f"{API_BASE} {field}".rstrip(), github_repo)
    assert "body=@<file>" in message


@pytest.mark.parametrize(
    "value", ["base=main", "title=x", "state=closed", "maintainer_can_modify=true"]
)
def test_a_patch_of_the_base_or_another_field_is_refused_by_name(github_repo, value):
    message = assert_refused(f"{API_BASE} -F {value}", github_repo)
    assert value.partition("=")[0] in message


@pytest.mark.parametrize(
    "flag",
    [
        "--hostname example.com",
        "--hostname=example.com",
        "-H X:y",
        "--header X:y",
        "--input body.json",
        "--input -",
        "--paginate",
        "--slurp",
        "-i",
        "--include",
        "--jq .x",
        "-q .x",
        "--silent",
        "--cache 1h",
        "-p x",
        "--preview x",
        "--template x",
        "-t x",
        "--verbose",
        "--allow-escape-sequences",
        "--help",
        "-h",
        "--",
        "-",
        "extra",
        "repos/Owner/Name/pulls/13",
    ],
)
@pytest.mark.parametrize("where", ["before", "after"])
def test_any_other_flag_or_word_on_a_patch_is_refused(github_repo, flag, where):
    command = f"{API_BASE} -F body=@body.md"
    command = f"gh api {flag} {command[7:]}" if where == "before" else f"{command} {flag}"
    assert_refused(command, github_repo)


@pytest.mark.parametrize(
    "command",
    [
        "gh api",
        "gh api repos/Owner/Name/pulls/12",
        "gh api repos/Owner/Name/pulls/12 -F body=@body.md",
        "gh api repos/Owner/Name/pulls",
        "gh api repos/x/y -X DELETE",
        "gh api -X PATCH repos/Owner/Name/pulls/12",
        "gh api -X PATCH -F body=@body.md",
        "gh api graphql -F query=@q.graphql",
        "gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@body.md -X PATCH",
        "gh api user",
    ],
)
def test_any_other_gh_api_call_is_refused(github_repo, command):
    assert_refused(command, github_repo)


@pytest.mark.parametrize(
    "command",
    [
        "GH_HOST=example.com gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@body.md",
        "GH_REPO=a/b gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@body.md",
        "FOO=1 gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@body.md",
    ],
)
def test_an_environment_assignment_before_a_patch_is_refused(github_repo, command):
    assert "sets an environment variable" in assert_refused(command, github_repo)


@pytest.mark.parametrize(
    "command",
    [
        "gh api -X PATCH repos/Owner/Name/pulls/12 -F 'body=@body.md'",
        'gh api -X PATCH repos/Owner/Name/pulls/12 -F "body=@body.md"',
        'gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@body.md -t "x"',
        'gh api -X PATCH repos/Owner/Name/pulls/12 --title "x" -F body=@body.md',
        "gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@$B",
        "gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@`x`",
        "gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@*.md",
        "gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@~/notes.md",
        "gh api -X PATCH repos/Owner/Name/pulls/12 -F body[]=@body.md",
        "gh api -X PATCH repos/{owner}/{repo}/pulls/12 -F body=@body.md",
        "gh api -X PATCH repos/Owner/Name/pulls/12?x=1 -F body=@body.md",
        "gh api -X PATCH repos/Owner/Name/pulls/12#x -F body=@body.md",
        "gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@body.md > out",
        "gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@body.md 2>/tmp/x",
        "gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@body.md | sh",
        "gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@body.md | cat",
        "gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@body.md &",
        "gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@body.md && gh pr merge 12",
        "gh api -X PATCH repos/Owner/Name/pulls/12 -F body=@body.md; git push origin main",
    ],
)
def test_a_patch_with_other_shell_shapes_is_refused(github_repo, command):
    denied(command, github_repo)


@pytest.mark.parametrize(
    "path",
    [
        "/etc/passwd",
        "/etc/hostname",
        "../body.md",
        "docs/../../body.md",
        "-",
        "",
        ".env",
        ".ssh/id_rsa",
        "docs/../body.md",
    ],
)
def test_a_patch_body_file_must_pass_the_body_file_checks(github_repo, path):
    message = assert_refused(f"{API_BASE} -F body=@{path}", github_repo)
    assert "inside the worktree" in message
    assert "/tmp or $TMPDIR" in message


@pytest.mark.parametrize("mode", [0o660, 0o666, 0o777])
def test_a_patch_body_file_that_others_can_write_is_refused(github_repo, temp_dir, mode):
    body = body_file(temp_dir, mode=mode)
    assert "inside the worktree" in assert_refused(f"{API_BASE} -F body=@{body}", github_repo)


def test_a_patch_body_file_that_is_a_symlink_or_has_two_links_is_refused(
    github_repo, temp_dir, tmp_path
):
    target = outside_file(tmp_path)
    (temp_dir / "link.md").symlink_to(target)
    os.link(target, temp_dir / "hard.md")
    assert_refused(f"{API_BASE} -F body=@{temp_dir / 'link.md'}", github_repo)
    assert_refused(f"{API_BASE} -F body=@{temp_dir / 'hard.md'}", github_repo)


def test_a_patch_body_file_outside_the_temp_dir_or_missing_is_refused(
    github_repo, temp_dir, tmp_path
):
    assert_refused(f"{API_BASE} -F body=@{outside_file(tmp_path)}", github_repo)
    assert_refused(f"{API_BASE} -F body=@{temp_dir / 'missing.md'}", github_repo)


def test_a_patch_body_file_is_read_by_the_function_a_pr_body_file_uses(
    github_repo, temp_dir, monkeypatch
):
    seen = []
    real = pm._body_file_problem

    def watch(value, cwd, directories, temp_allowed=False):
        seen.append((value, temp_allowed))
        return real(value, cwd, directories, temp_allowed)

    monkeypatch.setattr(pm, "_body_file_problem", watch)
    body = body_file(temp_dir)
    assert_allowed(f"{API_BASE} -F body=@{body}", github_repo)
    assert seen == [(str(body), True)]


@pytest.mark.parametrize("environment", ["GIT_DIR", "GIT_CONFIG_COUNT", "GH_HOST", "GH_CONFIG_DIR"])
def test_a_variable_in_the_hook_environment_that_moves_git_or_gh_refuses_a_patch(
    github_repo, monkeypatch, environment
):
    monkeypatch.setenv(environment, "x")
    assert environment in assert_refused(f"{API_BASE} -F body=@body.md", github_repo)


def test_a_patch_never_runs_gh_or_the_network(github_repo, monkeypatch):
    real_run = pm.hook_support.run_reaped
    seen = []

    def watch(args, *rest, **kwargs):
        seen.append(list(args))
        return real_run(args, *rest, **kwargs)

    monkeypatch.setattr(pm.hook_support, "run_reaped", watch)
    assert_allowed(f"{API_BASE} -F body=@body.md", github_repo)
    assert seen
    assert {call[0] for call in seen} == {"git"}
    assert not any(word in call for call in seen for word in ("fetch", "ls-remote", "push", "pull"))


def test_a_patch_asks_git_with_its_timeout_and_a_hang_refuses(github_repo, monkeypatch):
    def hang(*_args, **kwargs):
        assert kwargs["timeout"] == pm.GIT_TIMEOUT
        raise subprocess.TimeoutExpired("git", kwargs["timeout"])

    monkeypatch.setattr(pm.hook_support, "run_reaped", hang)
    assert_refused(f"{API_BASE} -F body=@body.md", github_repo)


def test_the_guard_lets_an_approved_patch_through_and_blocks_the_others(github_repo):
    approved = f"{API_BASE} -F body=@body.md"
    assert guard(request(approved, github_repo)) == (0, "", "")
    code, out, err = guard(request(f"{API_BASE} -F base=main", github_repo))
    assert (code, out) == (2, "")
    assert err.startswith(PREFIX)


def test_the_approval_path_still_refuses_a_base_retarget(github_repo):
    message = assert_refused(f"{API_BASE} -F base=main", github_repo)
    assert "base" in message


def test_the_module_text_describes_the_patch_rule():
    text = " ".join(pm.__doc__.split())
    assert "gh api -X PATCH repos/<owner>/<repo>/pulls/<number> -F body=@<file>" in text


# --- review fixes: a remote group, submodules, URL schemes, a .git body file ----------------------


@pytest.mark.parametrize("key", ["remotes.origin", "remotes.Origin"])
@pytest.mark.parametrize("command", ["git fetch origin", "git fetch -q origin main", "git fetch"])
def test_a_remote_group_named_like_the_remote_refuses_a_fetch(repo, tmp_path, key, command):
    # git resolves a group before a remote of the same name: `git fetch origin` would fetch evil too.
    git(repo, "remote", "add", "evil", "https://example.invalid/evil.git")
    git(repo, "config", "remote.evil.uploadpack", "x")
    git(repo, "config", key, "origin evil")
    assert "remotes.origin" in assert_refused(command, repo)


def test_a_remote_group_named_like_the_branchs_remote_refuses_a_fetch_with_no_remote(repo):
    git(repo, "remote", "add", "backup", "https://example.invalid/backup.git")
    git(repo, "config", "branch.feature.remote", "backup")
    git(repo, "config", "remotes.backup", "backup origin")
    assert "remotes.backup" in assert_refused("git fetch", repo)
    assert_allowed("git fetch origin", repo)


def test_a_remote_group_of_another_name_does_not_refuse_a_fetch(repo):
    git(repo, "config", "remotes.everyone", "origin")
    assert_allowed("git fetch origin", repo)


def test_a_remote_group_named_like_the_remote_refuses_a_push_too(repo):
    git(repo, "config", "remotes.origin", "origin evil")
    assert "remotes.origin" in assert_refused("git push -u origin feature", repo)


def with_gitmodules(repo):
    (repo / ".gitmodules").write_text(
        '[submodule "x"]\n\tpath = x\n\turl = https://example.invalid/x\n'
    )


@pytest.mark.parametrize("command", ["git fetch origin", "git fetch", "git fetch -q origin main"])
def test_a_fetch_in_a_worktree_with_submodules_is_refused_by_default(repo, command):
    # git fetches submodules on demand unless told otherwise, from URLs nothing here has read.
    with_gitmodules(repo)
    assert ".gitmodules" in assert_refused(command, repo)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("fetch.recurseSubmodules", "false"),
        ("fetch.recurseSubmodules", "no"),
        ("submodule.recurse", "false"),
        ("submodule.recurse", "no"),
    ],
)
def test_a_fetch_in_a_worktree_with_submodules_is_approved_when_recursion_is_off(repo, key, value):
    with_gitmodules(repo)
    git(repo, "config", key, value)
    assert_allowed("git fetch origin main", repo)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("fetch.recurseSubmodules", "on-demand"),
        ("fetch.recurseSubmodules", "true"),
        ("submodule.recurse", "true"),
    ],
)
def test_a_fetch_with_submodules_and_recursion_on_is_refused(repo, key, value):
    with_gitmodules(repo)
    git(repo, "config", key, value)
    assert_refused("git fetch origin main", repo)


def test_a_fetch_with_recursion_off_in_fetch_config_alone_is_approved(repo):
    with_gitmodules(repo)
    git(repo, "config", "fetch.recurseSubmodules", "false")
    assert_allowed("git fetch", repo)


def test_a_fetch_without_a_gitmodules_file_needs_no_setting(repo):
    assert_allowed("git fetch origin main", repo)


def test_a_gitmodules_file_is_looked_for_at_the_top_of_the_worktree(repo):
    with_gitmodules(repo)
    (repo / "sub").mkdir()
    assert ".gitmodules" in assert_refused(f"git -C {repo / 'sub'} fetch origin", repo)


def test_a_gitmodules_file_in_another_directory_the_fetch_may_run_in_refuses_it(repo, tmp_path):
    second = make_repo(tmp_path / "second")
    with_gitmodules(second)
    assert ".gitmodules" in assert_refused(f"cd {second} && git fetch origin", repo)
    assert_refused(f"cd {second}; git fetch origin", repo)
    assert_allowed("git fetch origin", repo)


REMOTE_URLS_ALLOWED = [
    "https://github.com/Owner/Name.git",
    "https://user:token@example.test/x/y.git",
    "https://example.test:8443/x/y.git",
    "ssh://git@example.test/x/y.git",
    "ssh://git@example.test:2222/x/y.git",
    "git://example.test/x/y.git",
    "git@example.test:x/y.git",
    "deploy_1@host-2.example.test:~/y.git",
    "github-work:org/repo.git",
    "example.test:x/y.git",
    "host_1:/srv/git/y.git",
]

REMOTE_URLS_REFUSED = [
    "ext::sh -c 'touch /tmp/pwned'",
    "ext::sh",
    "fd::3",
    "foo::bar",
    "file:///tmp/x.git",
    "/tmp/x.git",
    "../x.git",
    "./x.git",
    "x.git",
    "~/x.git",
    "-oProxyCommand=x:y",
    "a::b",
    "host:",
    "host::x",
    "user@host:",
    "user@host::x",
    "a/b:c",
    "github-work://org/repo.git",
    "-github:org/repo.git",
    "http://example.test/x/y.git",
    "ftp://example.test/x/y.git",
    "git+ssh://git@example.test/x/y.git",
    "HTTPS://example.test/x/y.git",
    "ssh://-oProxyCommand=touch/x",
    "ssh://git@-example.test/x",
    "-oProxyCommand@host:y",
    "https://",
    "https:///x.git",
    "https://example.test/x y.git",
    "git@example.test:x y.git",
]


@pytest.mark.parametrize("url", REMOTE_URLS_ALLOWED)
@pytest.mark.parametrize("command", ["git fetch origin", "git push -u origin feature"])
def test_a_remote_url_of_an_allowed_form_is_approved(repo, url, command):
    set_origin(repo, url)
    assert_allowed(command, repo)


@pytest.mark.parametrize("url", REMOTE_URLS_REFUSED)
@pytest.mark.parametrize(
    "command", ["git fetch origin", "git fetch", "git push -u origin feature", "git push"]
)
def test_a_remote_url_of_another_form_is_refused(repo, url, command):
    # ext:: and fd:: run a program, file:// and a path read the disk: only https, ssh, git and
    # scp-like URLs name a host.
    set_origin(repo, url)
    assert "origin" in assert_refused(command, repo)


@pytest.mark.parametrize("command", ["git fetch origin", "git push -u origin feature"])
def test_one_url_of_another_form_among_several_refuses_the_command(repo, command):
    git(repo, "config", "--add", "remote.origin.url", "ext::sh -c id")
    assert_refused(command, repo)


@pytest.mark.parametrize("command", ["git fetch backup", "git push backup feature"])
def test_a_remote_that_is_a_local_path_is_refused(repo, tmp_path, command):
    git(repo, "remote", "add", "backup", str(tmp_path / "backup.git"))
    assert "backup" in assert_refused(command, repo)


def test_the_module_text_describes_the_remote_group_submodule_and_url_rules():
    text = " ".join(pm.__doc__.split())
    assert "A remote group (`remotes.<name>`) named like the remote refuses it" in text
    assert "`.gitmodules` file needs `fetch.recurseSubmodules` or `submodule.recurse`" in text
    assert "`ext::` and `fd::` (any `<transport>::`) run a program" in text


GIT_DIRECTORY_FILES = [".git/config", ".git/HEAD", "sub/.git/config", ".GIT/config", ".git/"]


@pytest.mark.parametrize("path", GIT_DIRECTORY_FILES)
def test_a_patch_body_file_under_a_git_directory_is_refused(github_repo, path):
    # The body would be the repository's config, and gh sends a body to GitHub as it reads it.
    message = assert_refused(f"{API_BASE} -F body=@{path}", github_repo)
    assert "is inside a .git directory" in message


@pytest.mark.parametrize("path", GIT_DIRECTORY_FILES)
def test_a_pr_create_body_file_under_a_git_directory_is_refused(repo, path):
    assert "is inside a .git directory" in assert_refused(
        f"gh pr create --fill --body-file {path}", repo
    )


def test_a_body_file_that_is_a_link_into_a_git_directory_is_refused(github_repo):
    (github_repo / "link.md").symlink_to(github_repo / ".git" / "config")
    assert "is inside a .git directory" in assert_refused(
        f"{API_BASE} -F body=@link.md", github_repo
    )
    assert "is inside a .git directory" in assert_refused(
        "gh pr create --fill --body-file link.md", github_repo
    )


def test_a_temp_body_file_under_a_git_directory_is_refused(github_repo, temp_dir):
    hidden = temp_dir / ".git"
    hidden.mkdir()
    body = body_file(hidden)
    assert "is inside a .git directory" in assert_refused(
        f"{API_BASE} -F body=@{body}", github_repo
    )
    assert "is inside a .git directory" in assert_refused(
        f"gh pr create --fill --body-file {body}", github_repo
    )


def test_a_body_file_named_like_git_but_not_a_git_directory_is_fine(github_repo):
    (github_repo / "docs").mkdir()
    (github_repo / "docs" / ".github.md").write_text("body")
    (github_repo / "docs" / "git.md").write_text("body")
    assert_allowed(f"{API_BASE} -F body=@docs/.github.md", github_repo)
    assert_allowed("gh pr create --fill --body-file docs/git.md", github_repo)


def test_the_module_text_names_the_git_directory_refusal_of_a_body_file():
    text = " ".join(pm.__doc__.split())
    assert "`.git` component in its resolved path" in text


def test_the_module_text_says_xdg_config_home_is_not_covered():
    text = " ".join(pm.__doc__.split())
    assert "GH_CONFIG_DIR" in text
    assert "XDG_CONFIG_HOME is not checked" in text


# --- reading CI runs -------------------------------------------------------------------------------

RUN_APPROVED = [
    "gh run view 123",
    "gh run view 123 --log",
    "gh run view 123 --log-failed",
    "gh run view --log-failed 123",
    "gh run view 123 --json status,conclusion,headBranch",
    "gh run view 123 --job 456",
    "gh run view 123 --job 456 --log",
    "gh run view 123 --log-failed | tail -n 200",
    "gh run view 123 --log-failed 2>&1 | tail -n 200",
    "gh run view 123 --log 2>&1",
    "gh run view 123 | head",
    "gh run view 123 --repo Owner/Name",
    "gh run view 123 --repo=owner/name",
    "gh run view 123 -R Owner/Name --log-failed",
    "gh run list",
    "gh run list --branch feature",
    "gh run list --branch feat/login-form --limit 5",
    "gh run list --limit 5 --json databaseId,status",
    "gh run list --repo Owner/Name --limit 5 | head -5",
    "cd {repo} && gh run list",
    "cd {repo} && gh run view 123 --log-failed | tail -n 50",
]


@pytest.mark.parametrize("command", RUN_APPROVED)
def test_reading_a_ci_run_is_approved(github_repo, command):
    assert_allowed(command, github_repo)
    assert guard(request(fill(command, github_repo), github_repo)) == (0, "", "")


RUN_REFUSED = [
    "gh run",
    "gh run view",
    "gh run view --log",
    "gh run view feature",
    "gh run view 12a",
    "gh run view 123 456",
    "gh run view 123 --",
    "gh run view 123 -- --log",
    "gh run view 123 --web",
    "gh run view 123 -w",
    "gh run view 123 --jq .status",
    "gh run view 123 -q .status",
    "gh run view 123 --template x",
    "gh run view 123 -t x",
    "gh run view 123 --exit-status",
    "gh run view 123 --attempt 2",
    "gh run view 123 --verbose",
    "gh run view 123 -v",
    "gh run view 123 -j 456",
    "gh run view 123 --job",
    "gh run view 123 --job build",
    "gh run view 123 --job=456",
    "gh run view 123 --json",
    "gh run view 123 --json status;conclusion",
    "gh run view 123 --json status.name",
    "gh run view 123 --json --web",
    "gh run view 123 --json=status",
    "gh run view 123 --branch feature",
    "gh run view 123 --log=true",
    "gh run view 123 --lo",
    "gh run list feature",
    "gh run list --branch",
    "gh run list --branch --web",
    "gh run list --branch a:b",
    "gh run list --limit all",
    "gh run list --limit -1",
    "gh run list -L 5",
    "gh run list -b feature",
    "gh run list --workflow ci.yml",
    "gh run list --user someone",
    "gh run list --log",
    "gh run list --all",
    "gh run list --web",
    "gh run rerun 123",
    "gh run rerun 123 --failed",
    "gh run cancel 123",
    "gh run delete 123",
    "gh run download 123",
    "gh run download 123 --dir /tmp/x",
    "gh run watch 123",
    "gh run watch 123 --exit-status",
    "gh -R Owner/Name run view 123",
    "gh --repo Owner/Name run view 123",
    "gh workflow run ci.yml",
    # more than one command, another program, or a file
    "gh run view 123 | sh",
    "gh run view 123 --log | grep error",
    "gh run view 123 --log | tail -n 5 | sh",
    "gh run view 123 --log > log.txt",
    "gh run view 123 2> err",
    "gh run view 123 && gh run list",
    "gh run list; gh run view 123",
    "gh run view 123; rm -rf x",
    "gh run view 123 && gh run rerun 123",
    "gh run view 123 || gh pr view 12",
    "git status && gh run list",
    "gh run view 123\ngh run rerun 123",
    "gh run view 123 & gh run list",
    "gh run view $(cat id)",
    "gh run view 123 --title 'x'",
    "gh run list --branch 'x'",
    "FOO=1 gh run view 123",
    "env gh run view 123",
    'bash -c "gh run view 123"',
    "/usr/bin/gh run view 123",
]


@pytest.mark.parametrize("command", RUN_REFUSED)
def test_any_other_gh_run_is_refused_and_by_the_guard_too(github_repo, command):
    assert_refused(command, github_repo)
    assert_guarded(command, github_repo)


@pytest.mark.parametrize("value", ["Other/Name", "github.com/Owner/Name", "", "Owner"])
@pytest.mark.parametrize("option", ["--repo ", "--repo=", "-R "])
def test_a_run_of_another_repository_is_refused(github_repo, option, value):
    for read in ("view 123", "list"):
        assert "another repository" in assert_refused(f"gh run {read} {option}{value}", github_repo)


@pytest.mark.parametrize("name", ["GH_REPO", "GH_HOST", "GH_CONFIG_DIR"])
def test_a_gh_override_refuses_reading_runs_but_leaves_gh_pr_alone(github_repo, monkeypatch, name):
    monkeypatch.setenv(name, "elsewhere")
    for command in ("gh run view 123", "gh run list --repo Owner/Name"):
        assert f"{name} is set" in assert_refused(command, github_repo)
        assert_guarded(command, github_repo)
    assert_allowed("gh pr view 12", github_repo)


def test_a_run_repo_is_checked_in_every_directory_the_command_may_run_in(github_repo, tmp_path):
    other = tmp_path / "other"
    subprocess.run(["git", "init", "-q", str(other)], check=True, env=clean_env())
    git(other, "remote", "add", "origin", "https://github.com/acme/two.git")
    command = f"cd {other}; gh run view 123 --repo acme/two"
    assert "another repository" in assert_refused(command, github_repo)


def test_the_refusal_of_a_rerun_says_the_gm_reruns_a_failed_check_once(github_repo):
    message = assert_refused("gh run rerun 123 --failed", github_repo)
    assert "the GM re-runs a failed check once" in message


@pytest.mark.parametrize(
    "command", ["gh run watch 123", "gh run view 123 --web", "gh run view 123 | grep x", "gh run"]
)
def test_a_refused_gh_run_names_the_approved_forms(github_repo, command):
    message = assert_refused(command, github_repo)
    assert "gh run view <id>" in message
    assert "gh run list" in message
    assert "--body-file" not in message


def test_the_module_text_describes_the_gh_run_forms():
    text = " ".join(pm.__doc__.split())
    assert "gh run view <id>" in text
    assert "gh run list" in text


# --- merging the base into the project manager's own branch ----------------------------------------
# Nothing here merges: the hook only reads the repository and coven's config.

SHOP_URL = "https://github.com/Acme/shop.git"
MERGE = "git merge --no-edit origin/main"
ABORT = "git merge --abort"


def write_coven_config(**fields):
    file = require_scratch_home() / ".config" / "coven" / "config.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(fields))
    return file


@pytest.fixture
def shop(repo):
    """A clone on branch feature whose origin is a repository the user listed, with a guard."""
    set_origin(repo, SHOP_URL)
    write_coven_config(guard="required", pm_base_merge=["acme/shop:main"])
    return repo


def assert_merge_approved(command, repo):
    """Both modes let it through: the permission answer allows, and the guard keeps silent."""
    assert_allowed(command, repo)
    assert guard(request(fill(command, repo), repo)) == (0, "", ""), command


def assert_merge_refused(command, repo):
    """Both modes refuse it, and the message names the two forms and who can list a repo."""
    message = assert_refused(command, repo)
    assert_guarded(fill(command, repo), repo)
    assert "git merge --no-edit <remote>/<base>" in message
    assert "git merge --abort" in message
    assert "coven setup --pm-base-merge" in message
    assert "only the user" in message
    return message


@pytest.mark.parametrize(
    "command",
    [
        MERGE,
        ABORT,
        f"{MERGE} 2>&1",
        "git --no-pager merge --no-edit origin/main",
        "git -C {repo} merge --no-edit origin/main",
        "git -C {repo} merge --abort",
        "cd {repo} && git merge --no-edit origin/main",
        "cd {repo}; git merge --no-edit origin/main",
    ],
)
def test_the_base_merge_and_its_abort_are_approved_in_a_listed_repo(shop, command):
    assert_merge_approved(command, shop)


def test_the_installed_hook_approves_a_base_merge(shop, run_hook):
    done = run_hook(SCRIPT, request(MERGE, shop), {ROLE: "pm"})
    assert json.loads(done.stdout)["hookSpecificOutput"]["decision"] == {"behavior": "allow"}


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/acme/SHOP",
        scp_url("git", "github.com", "acme/shop.git"),
        ssh_url("git", "github.com", "/acme/shop.git"),
    ],
)
def test_the_listed_repo_is_read_from_each_github_url_form(shop, url):
    set_origin(shop, url)
    assert_merge_approved(MERGE, shop)
    assert_merge_approved(ABORT, shop)


@pytest.mark.parametrize("command", ["git -C {wt} {merge}", "cd {wt} && git {merge}"])
@pytest.mark.parametrize("merge", ["merge --no-edit origin/main", "merge --abort"])
def test_a_merge_in_the_pms_worktree_is_approved_from_the_main_checkout(
    shop, tmp_path, command, merge
):
    git(shop, "checkout", "-q", "main")
    worktree = feature_worktree(shop, tmp_path)
    assert_merge_approved(command.format(wt=worktree, merge=merge), shop)


@pytest.mark.parametrize("merge", [MERGE, ABORT])
def test_a_merge_after_a_cd_and_a_semicolon_is_checked_in_the_current_folder_too(
    shop, tmp_path, merge
):
    git(shop, "checkout", "-q", "main")
    worktree = feature_worktree(shop, tmp_path)
    assert "merging into main" in assert_merge_refused(f"cd {worktree}; {merge}", shop)
    assert "merging into main" in assert_merge_refused(f"(cd {worktree} && {merge})", shop)


OTHER_MERGES = [
    "git merge",
    "git merge feature",
    "git merge main",
    "git merge origin/main",
    "git merge origin/main --no-edit",
    "git merge --no-edit",
    "git merge --no-edit main",
    "git merge --no-edit origin",
    "git merge --no-edit origin/",
    "git merge --no-edit /main",
    "git merge --no-edit origin/pre",
    "git merge --no-edit origin/Main",
    "git merge --no-edit origin/feature",
    "git merge --no-edit origin/main origin/pre",
    "git merge --no-edit origin/main main",
    "git merge --no-edit origin/main^2",
    "git merge --no-edit origin/main~1",
    "git merge --no-edit origin/main@{1}",
    "git merge --no-edit origin/main:f",
    "git merge --no-edit -- origin/main",
    "git merge --no-edit -origin/main",
    "git merge --no-edit refs/remotes/origin/main",
    "git merge --no-edit remotes/origin/main",
    "git merge --no-edit 1234567890123456789012345678901234567890",
    "git merge --no-edit FETCH_HEAD",
    "git merge --no-edit --no-ff origin/main",
    "git merge --no-ff origin/main",
    "git merge --squash origin/main",
    "git merge --no-edit --squash origin/main",
    "git merge --no-edit -X theirs origin/main",
    "git merge -X theirs origin/main",
    "git merge --no-edit -s ours origin/main",
    "git merge --no-edit --no-verify origin/main",
    "git merge --no-edit --autostash origin/main",
    "git merge --no-edit --allow-unrelated-histories origin/main",
    "git merge --edit origin/main",
    "git merge --no-edi origin/main",
    "git merge -m x origin/main",
    'git merge -m "Merge the base" origin/main',
    "git merge --continue",
    "git merge --quit",
    "git merge --abort origin/main",
    "git merge --abort --no-edit",
    "git merge --abor",
    "git -c merge.ff=no merge --no-edit origin/main",
    "git --git-dir=x merge --no-edit origin/main",
    # not its own command, or hidden behind something
    "git fetch origin main && git merge --no-edit origin/main",
    "git merge --no-edit origin/main && git push origin feature",
    "git merge --no-edit origin/main || git merge --abort",
    "git merge --abort; git status",
    "git status; git merge --no-edit origin/main",
    "git merge --no-edit origin/main | tail -n 5",
    "git merge --no-edit origin/main | sh",
    "git merge --no-edit origin/main > log",
    "git merge --no-edit $BASE",
    "git merge --no-edit origin/main\ngit merge feature",
    'bash -c "git merge --no-edit origin/main"',
    "env git merge --no-edit origin/main",
    "command git merge --no-edit origin/main",
    "timeout 9 git merge --no-edit origin/main",
    "sudo git merge --abort",
    "nice git merge --abort",
    "GIT_DIR=x git merge --no-edit origin/main",
    "/usr/bin/git merge --no-edit origin/main",
]


@pytest.mark.parametrize("command", OTHER_MERGES)
def test_every_other_merge_is_refused_and_names_the_two_forms(shop, command):
    assert_merge_refused(command, shop)


def test_a_gh_pr_merge_is_not_told_about_the_base_merge(shop):
    assert "--pm-base-merge" not in assert_refused("gh pr merge 12", shop)
    assert "--pm-base-merge" not in assert_refused("git push --force origin fix/merge", shop)


BAD_COVEN_CONFIGS = {
    "missing": None,
    "not json": "{not json",
    "not an object": "[]",
    "no guard": '{"pm_base_merge": ["acme/shop:main"]}',
    "null guard": '{"guard": null, "pm_base_merge": ["acme/shop:main"]}',
    "bad guard": '{"guard": "on", "pm_base_merge": ["acme/shop:main"]}',
    "no list": '{"guard": "required"}',
    "empty list": '{"guard": "required", "pm_base_merge": []}',
    "a bad entry": '{"guard": "required", "pm_base_merge": ["acme/shop:main", "acme/shop"]}',
    "a text": '{"guard": "required", "pm_base_merge": "acme/shop:main"}',
    "another repo": '{"guard": "required", "pm_base_merge": ["acme/site:main"]}',
    "another owner": '{"guard": "required", "pm_base_merge": ["other/shop:main"]}',
    "a bad store": '{"guard": "required", "memory_path": 1, "pm_base_merge": ["acme/shop:main"]}',
}


@pytest.mark.parametrize("text", BAD_COVEN_CONFIGS.values(), ids=BAD_COVEN_CONFIGS.keys())
@pytest.mark.parametrize("command", [MERGE, ABORT])
def test_a_merge_without_a_usable_listing_is_refused(shop, text, command):
    file = write_coven_config()
    if text is None:
        file.unlink()
    else:
        file.write_text(text)
    assert_merge_refused(command, shop)


def test_a_guard_file_without_the_latch_does_not_allow_a_merge(shop):
    guard_file = require_scratch_home() / "coven-memory" / "systems" / "guard.json"
    guard_file.parent.mkdir(parents=True)
    guard_file.write_text('{"systems": {}}')
    write_coven_config(pm_base_merge=["acme/shop:main"])
    assert '"guard": "required"' in assert_merge_refused(MERGE, shop)


def test_another_base_is_refused_and_the_refusal_names_the_entry_it_looked_for(shop):
    write_coven_config(guard="required", pm_base_merge=["acme/shop:pre"])
    assert "acme/shop:main is not listed" in assert_merge_refused(MERGE, shop)
    assert_merge_approved("git merge --no-edit origin/pre", shop)


@pytest.mark.parametrize("branch", ["main", "pre", "staging", "Trunk"])
def test_a_merge_into_a_protected_branch_is_refused(shop, branch):
    git(shop, "checkout", "-q", "-B", branch)
    for command in (MERGE, ABORT):
        assert f"merging into {branch} (protected" in assert_merge_refused(command, shop)


def test_a_merge_into_the_remotes_default_branch_is_refused(shop):
    release_line_is_the_default(shop)
    for command in (MERGE, ABORT):
        assert "merging into release-line (protected" in assert_merge_refused(command, shop)


def test_a_merge_into_another_listed_base_of_the_same_repo_is_refused(shop):
    write_coven_config(guard="required", pm_base_merge=["acme/shop:main", "Acme/Shop:release"])
    branch_on_origin(shop, "release")
    assert "release is the base" in assert_merge_refused(MERGE, shop)


@pytest.mark.parametrize("command", [MERGE, ABORT])
def test_a_merge_into_another_remotes_default_branch_is_refused(shop, command):
    add_remote(shop, "upstream")
    git(shop, "checkout", "-q", "-b", "dev/topic")
    git(shop, "update-ref", "refs/remotes/upstream/dev/topic", "HEAD")
    git(shop, "symbolic-ref", "refs/remotes/upstream/HEAD", "refs/remotes/upstream/dev/topic")
    assert "merging into dev/topic (protected" in assert_merge_refused(command, shop)


@pytest.mark.parametrize("command", [MERGE, ABORT])
def test_a_merge_into_a_remote_default_is_refused_even_if_its_target_is_missing(shop, command):
    add_remote(shop, "upstream")
    git(shop, "symbolic-ref", "refs/remotes/upstream/HEAD", "refs/remotes/upstream/feature")
    assert "merging into feature (protected" in assert_merge_refused(command, shop)


def test_a_merge_into_the_listed_base_itself_is_refused(shop):
    write_coven_config(guard="required", pm_base_merge=["acme/shop:release-2"])
    branch_on_origin(shop, "release-2")
    merge = "git merge --no-edit origin/release-2"
    for command in (merge, ABORT):
        assert "release-2 is the base" in assert_merge_refused(command, shop)
    git(shop, "checkout", "-q", "feature")
    assert_merge_approved(merge, shop)


def test_a_merge_on_a_detached_head_is_refused(shop):
    git(shop, "checkout", "-q", "--detach")
    for command in (MERGE, ABORT):
        assert "HEAD is detached" in assert_merge_refused(command, shop)


def test_a_merge_on_a_branch_with_no_commit_is_refused(shop):
    git(shop, "checkout", "-q", "--orphan", "fresh")
    for command in (MERGE, ABORT):
        assert "fresh is not a local branch" in assert_merge_refused(command, shop)


def test_a_merge_of_a_base_that_was_never_fetched_is_refused_and_says_to_fetch(shop):
    git(shop, "update-ref", "-d", "refs/remotes/origin/main")
    assert "git fetch origin main" in assert_merge_refused(MERGE, shop)


SHADOWS = {
    "a tag": ("update-ref", "refs/tags/origin/main", "HEAD"),
    "a local branch": ("update-ref", "refs/heads/origin/main", "HEAD"),
    "a ref right under refs": ("update-ref", "refs/origin/main", "HEAD"),
    "a tag that is a symbolic ref": ("symbolic-ref", "refs/tags/origin/main", "refs/heads/pre"),
    "the remote branch made a symbolic ref": (
        "symbolic-ref",
        "refs/remotes/origin/main",
        "refs/heads/pre",
    ),
}


@pytest.mark.parametrize("shadow", SHADOWS.values(), ids=SHADOWS.keys())
@pytest.mark.parametrize("warns", ["true", "false"])
def test_a_merge_of_a_name_git_would_read_as_another_ref_is_refused(shop, shadow, warns):
    git(shop, "config", "core.warnAmbiguousRefs", warns)
    git(shop, *shadow)
    assert "another ref" in assert_merge_refused(MERGE, shop)


def test_a_merge_of_a_name_that_is_a_file_in_the_git_folder_is_refused(shop):
    (shop / ".git" / "origin").mkdir()
    (shop / ".git" / "origin" / "main").write_text(git(shop, "rev-parse", "HEAD").stdout)
    assert "another ref" in assert_merge_refused(MERGE, shop)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("branch.feature.mergeOptions", "--squash"),
        ("branch.feature.mergeOptions", "-X theirs"),
        ("merge.mine.driver", "mydriver %A %B"),
        ("merge.default", "union"),
        ("pull.twohead", "ours"),
        ("core.worktree", "../.."),  # the folder above the checkout
    ],
)
def test_config_that_changes_what_a_merge_does_is_refused(shop, key, value):
    git(shop, "config", key, value)
    assert f"{key.lower()} is set" in assert_merge_refused(MERGE, shop)
    assert_merge_approved(ABORT, shop)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("branch.other.mergeOptions", "--squash"),
        ("merge.ff", "false"),
        ("merge.conflictStyle", "diff3"),
        ("merge.mine.name", "a driver with no program"),
        ("commit.gpgSign", "true"),
        ("submodule.recurse", "true"),
        ("fetch.prune", "true"),
    ],
)
def test_config_that_leaves_the_merge_what_it_says_is_accepted(shop, key, value):
    git(shop, "config", key, value)
    assert_merge_approved(MERGE, shop)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("remote.origin.uploadpack", "x"),
        ("remote.origin.vcs", "hg"),
        ("remote.origin.fetch", "+refs/heads/*:refs/heads/*"),
        ("remotes.origin", "origin backup"),
        ("url.https://github.com/acme/site.insteadOf", SHOP_URL),
        ("remote.origin.url", "https://example.com/acme/shop.git"),
        ("remote.origin.url", "https://github.com/acme/site.git"),
        ("remote.origin.url", "ext::sh -c x"),
        ("remote.origin.url", "../origin.git"),
    ],
)
def test_a_merge_from_a_remote_that_does_not_pass_the_checks_is_refused(shop, key, value):
    git(shop, "config", key, value)
    assert_merge_refused(MERGE, shop)


def test_a_merge_from_a_remote_with_a_second_url_is_refused(shop):
    git(shop, "config", "--add", "remote.origin.url", "https://github.com/acme/site.git")
    assert_merge_refused(MERGE, shop)


def test_a_merge_from_a_name_that_is_no_remote_is_refused(shop):
    git(shop, "update-ref", "refs/remotes/ghost/main", "HEAD")
    assert "ghost is not a configured remote" in assert_merge_refused(
        "git merge --no-edit ghost/main", shop
    )


def test_the_base_of_a_listed_upstream_merges_into_a_branch_of_a_fork(shop):
    set_origin(shop, "https://github.com/someone/shop.git")
    git(shop, "remote", "add", "upstream", SHOP_URL)
    git(shop, "update-ref", "refs/remotes/upstream/main", "HEAD")
    assert "someone/shop:main is not listed" in assert_merge_refused(MERGE, shop)
    assert_merge_approved("git merge --no-edit upstream/main", shop)
    assert_merge_approved(ABORT, shop)


@pytest.mark.parametrize("name", ["GIT_DIR", "GIT_CONFIG_COUNT", "GIT_MERGE_AUTOEDIT"])
@pytest.mark.parametrize("command", [MERGE, ABORT])
def test_a_git_variable_in_the_environment_refuses_a_merge(shop, monkeypatch, name, command):
    monkeypatch.setenv(name, "1")
    assert f"{name} is set in the environment" in assert_merge_refused(command, shop)


def test_a_merge_in_progress_refuses_a_second_one_and_allows_the_abort(shop, tmp_path):
    for folder in (shop, feature_worktree(shop, tmp_path)):
        marker = Path(git(folder, "rev-parse", "--git-path", "MERGE_HEAD").stdout.strip())
        (folder / marker).write_text(git(folder, "rev-parse", "HEAD").stdout)
        message = assert_merge_refused(MERGE, folder)
        assert "a merge is already in progress" in message
        assert "git commit" in message
        assert_merge_approved(ABORT, folder)


def test_a_merge_outside_a_worktree_is_refused(shop, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    for command in (MERGE, ABORT):
        assert_merge_refused(command, plain)
        assert_merge_refused(f"git -C {tmp_path / 'missing'} {command[4:]}", shop)
        assert "is not a worktree" in assert_merge_refused(command, shop / ".git")


def test_the_module_text_describes_the_base_merge():
    text = " ".join(pm.__doc__.split())
    assert "git merge --no-edit <remote>/<base>" in text
    assert "git merge --abort" in text
    assert "pm_base_merge" in text


@pytest.mark.parametrize(
    "command",
    [
        "git pull",
        "git pull --rebase origin main",
        "git -C . pull",
        "env git --no-pager pull",
        'bash -c "git pull"',
        "bash -c 'git -C . pull'",
        "command git pu''ll",
        "git 2>/dev/null pull",
        "bash -c 'echo $(git pull)'",
        "bash -c 'git -C \"some folder\" pull'",
    ],
)
def test_a_pm_cannot_pull_and_is_told_how_to_bring_in_the_base(repo, command):
    assert_guarded(command, repo)
    message = denied(command, repo)
    assert "a PM does not run git pull" in message
    assert "git fetch <remote> <base>" in message
    assert "git merge --no-edit <remote>/<base>" in message
    assert "each as its own command" in message
    assert "pm_base_merge" in message


@pytest.mark.parametrize(
    "command",
    [
        "docker pull x",
        "npm run pull",
        "git log pull",
        "git -C . show -- pull",
        "git diff -- pull",
        "git push origin pull",
        'bash -c "docker pull x"',
        'bash -c "git log pull"',
    ],
)
def test_a_pull_word_that_is_not_the_git_subcommand_is_not_blocked(repo, command):
    git(repo, "branch", "pull")
    assert guard(request(command, repo)) == (0, "", "")


def test_a_mixed_line_sends_only_the_refused_command_to_the_gm(repo):
    line = "git worktree add -b x ../wt main && which python3; gh auth status 2>&1 | head -3"
    message = denied(line, repo)
    assert guard(request(line, repo)) == (2, "", message + "\n")
    assert message.startswith(f"{PREFIX} Nothing on this line ran.")
    assert "This hook does not judge `" in message
    assert "git worktree add -b x ../wt main" in message
    assert "which python3" in message
    assert "head -3" in message
    assert "You may run" not in message
    assert "Refused `gh auth status 2>&1`" in message
    assert "gh auth status is not approved automatically" in message
    assert message.endswith(f"It is a QUESTION or a PROD-STEP. {ACTION}")
    assert DENIED not in message
    assert FORM not in message


def test_a_mixed_line_says_the_kind_of_each_part_it_refuses(repo):
    message = denied("gh auth status; which x; git push origin main; git push origin feature", repo)
    first, second = message.split(" Refused ")[1:]
    assert "gh auth status" in first
    assert first.endswith(ACTION)
    assert "pushing to main" in second
    assert second.count(ACTION) == 1
    assert "You may run `git push origin feature` on its own" in message


def test_a_mixed_line_rechecks_the_push_in_the_right_directory(repo, tmp_path):
    other = tmp_path / "other"
    git(repo, "worktree", "add", "-q", str(other), "main")
    message = denied(f"cd {other} && which python3 && git push", repo)
    assert "Nothing on this line ran" in message
    assert "which python3" in message
    assert "cd " in message
    assert "pushing to main" in message
    assert "You may run `git push` on its own" not in message


def test_a_mixed_line_keeps_a_relative_cd_with_the_commands_after_it(repo):
    (repo / "sub").mkdir()
    message = denied("cd sub && git add a && git push origin feature", repo)
    assert "`cd sub && git add a`" in message
    assert "You may run `cd sub && git push origin feature` on its own" in message
    assert message.endswith(FORM)


def test_a_mixed_line_keeps_quotes_and_redirects_when_checking_a_push(repo):
    for line in ("ls && git push origin 'feature'", "ls && git push origin feature > out"):
        message = denied(line, repo)
        assert "Nothing on this line ran" in message
        assert "Refused `git push" in message
        assert "git push -u origin <branch>" in message


@pytest.mark.parametrize(
    "line",
    [
        "git status || cd sub && git add a && git push",
        "cd sub && git add a; git push",
        "ls | cd sub && gh auth status",
        "ls\ngh auth status",
    ],
)
def test_a_mixed_line_never_suggests_splitting_an_uncertain_directory_or_newline(repo, line):
    assert denied(line, repo).startswith(f"{PREFIX} {DENIED}")


def test_an_unapproved_fetch_is_not_listed_as_needing_no_approval(repo):
    message = denied("ls && git fetch --all && gh auth status", repo)
    assert "Refused `git fetch --all`" in message
    assert "Refused `gh auth status`" in message


def test_a_mixed_line_limits_the_command_names(repo):
    long = "x" * 100
    message = denied(f"echo {long}; whoami; pwd; fourth; gh one; gh two; gh three; gh four", repo)
    assert "Nothing on this line ran" in message
    assert "echo xxx" in message
    assert "x" * 61 not in message
    assert "fourth" not in message
    assert "gh four" not in message


@pytest.mark.parametrize(
    "line",
    [
        "git push origin main; gh auth status",
        "echo $(pwd); gh auth status",
        "echo $HOME; gh auth status",
        "echo *.txt; gh auth status",
        "echo $((1+2)); gh auth status",
        "echo 'unfinished; gh auth status",
        "env echo ok; gh auth status",
        "ls; bash -c 'gh auth status'",
        "ls; gh auth status | sh",
        "cat <<EOF\na\nEOF\ngh auth status",
    ],
)
def test_a_guarded_or_uncertain_line_keeps_the_whole_line_refusal(repo, line):
    assert denied(line, repo).startswith(f"{PREFIX} {DENIED}")


# --- a folder the hook may read as another one than the shell --------------------------------------

OWN_PATH = "write the folder's own path"
SHIPPED_DEADLINE = pm.DEADLINE  # read before `patient_hook` raises it


def checkout(path, branch="feature"):
    """A repository with no commit, on `branch`, with an origin the hook accepts: all that the check
    of a bare `git push` or `git fetch` reads."""
    subprocess.run(["git", "init", "-q", "-b", branch, str(path)], check=True, env=clean_env())
    git(path, "remote", "add", "origin", ORIGIN_URL)
    return path


@pytest.fixture
def two_starts(tmp_path, monkeypatch):
    """The folder of the call and the hook's own, both on a feature branch. Each holds a second
    repository `nested`: on main in the call's folder, on a feature branch in the hook's."""
    start = checkout(tmp_path / "shell" / "start")
    checkout(start / "nested", "main")
    own = checkout(tmp_path / "hook" / "start")
    checkout(own / "nested")
    monkeypatch.chdir(own)
    return start


def current_folder_names(tmp_path):
    """Every spelling and link that names the current folder of whoever opens it."""
    base = tmp_path / "links"
    base.mkdir()
    return spellings(base)


# {w} is a folder on main that the hook, which looks from its own folder, finds on a feature branch.
FOLLOWED_BY_PROCESS = [
    "cd {w} && git push",
    "cd {w}/ && git push -u origin HEAD 2>&1 | tail -n 2",
    "cd {w} && cd . && git push",
    "cd {w} && git -C . push",
    "(cd {w} && git push)",
    "cd {w}; git push",
    "git status || cd {w} && git push",
    "git -C {w} push",
    "git -C / -C {w} push",
    "git -C {w} -C . push",
    "git --no-pager -C {w} push",
    "(git -C {w} push)",
    "cd {w} && git fetch",
    "git -C {w} fetch origin",
    "cd {w} && git log",
    "git -C {w} log --oneline",
    "git -C {w} status",
    "cd {w} && gh pr create --fill",
    "cd {w} && gh pr view 12",
    "cd {w} && gh run list",
    "cd {w}; gh pr create --fill",
]


@pytest.mark.parametrize("command", FOLLOWED_BY_PROCESS)
def test_a_folder_that_depends_on_the_process_is_not_approved(two_starts, tmp_path, command):
    approved = []
    for name, folder in current_folder_names(tmp_path).items():
        word = f"{folder}/nested"
        decision = verdict(command.replace("{w}", word), two_starts)
        if decision["behavior"] == "allow":
            approved.append(name)
            continue
        assert word in decision["message"], name
        assert OWN_PATH in decision["message"], name
    assert approved == []


@pytest.mark.parametrize(
    "command",
    ["cd {w} && git push", "git -C {w} push", "cd {w} && git -C {w} push", "cd {w} && git log"],
)
def test_the_current_folder_itself_by_a_process_link_is_not_approved(
    two_starts, tmp_path, monkeypatch, command
):
    monkeypatch.chdir(tmp_path / "hook" / "start" / "nested")
    approved = [
        name
        for name, folder in current_folder_names(tmp_path).items()
        if verdict(command.replace("{w}", folder), two_starts / "nested")["behavior"] == "allow"
    ]
    assert approved == []


@pytest.mark.parametrize(
    "command",
    [
        "cd /proc/self/root{repo} && git push",
        "git -C /proc/self/root{repo} push",
        "git -C /dev/fd/7 push",
        "cd /proc/self && git log",
        "git -C /proc log",
        "cd /proc/self/cwd && cd {repo} && git push",
        "git -C /proc/self/cwd -C {repo} push",
        "cd up/../proc/self/cwd && git log",
    ],
)
def test_a_root_an_open_folder_and_a_folder_of_proc_are_not_approved(repo, monkeypatch, command):
    monkeypatch.chdir(repo)
    # `cd` reads up/../proc by its text, as the link `proc` in this folder. For the kernel it is
    # beside `far/deep`, where there is none: only a walk of both readings finds the link.
    (repo.parent / "far" / "deep").mkdir(parents=True)
    (repo / "up").symlink_to(repo.parent / "far" / "deep")
    (repo / "proc").symlink_to("/proc")
    assert OWN_PATH in denied(fill(command, repo), repo)


def test_a_call_whose_own_folder_depends_on_the_process_is_not_approved(two_starts):
    for cwd in ("/proc/self/cwd", "/proc/self/cwd/nested", "//proc/self/cwd", ".", "nested"):
        for command in ("git push", "git log", "cd . && git push"):
            assert OWN_PATH in denied(command, cwd), (cwd, command)


BODY_COMMANDS = [
    "gh pr create --fill --body-file {file}",
    "gh pr create --fill --body-file={file}",
    "gh pr create --fill -F {file}",
    "gh pr create --fill -F{file}",
    f"{API_BASE} -F body=@{{file}}",
]


@pytest.mark.parametrize("command", BODY_COMMANDS)
def test_an_absolute_body_file_through_a_process_link_is_not_approved(
    github_repo, temp_dir, tmp_path, monkeypatch, command
):
    # The hook's own folder is in the temp dir, so what it finds there would pass.
    monkeypatch.chdir(temp_dir)
    body_file(temp_dir)
    approved = []
    for name, folder in current_folder_names(tmp_path).items():
        file = f"{folder}/body.md"
        decision = verdict(command.replace("{file}", file), github_repo)
        if decision["behavior"] == "allow":
            approved.append(name)
            continue
        assert file in decision["message"], name
    assert approved == []


@pytest.mark.parametrize(
    "command",
    [
        *BODY_COMMANDS,
        "gh pr create --fill --template {file}",
        "gh pr create --fill -T {file}",
        "gh pr create --recover {file}",
    ],
)
def test_a_relative_body_file_through_a_process_link_is_not_approved(
    github_repo, tmp_path, monkeypatch, command
):
    monkeypatch.chdir(github_repo)
    current_folder_names(tmp_path)  # makes the links
    (github_repo / "notes").symlink_to(tmp_path / "links" / "to-cwd")
    (github_repo / "body.md").write_text("body\n")
    (github_repo / "last.md").symlink_to("/proc/self/cwd/body.md")
    for file in ("notes/body.md", "./notes/body.md", "last.md"):
        message = denied(command.replace("{file}", file), github_repo)
        assert file in message
        assert "own path" in message


def test_a_tmpdir_that_depends_on_the_process_is_ignored(repo, temp_dir, tmp_path, monkeypatch):
    body = outside_file(tmp_path)
    monkeypatch.chdir(body.parent)
    monkeypatch.setenv("TMPDIR", "/proc/self/cwd")
    assert_refused(f"gh pr create --fill --body-file {body}", repo)


# CDPATH: `cd sub` may lead to another folder of that name.


@pytest.fixture
def cdpath(repo, tmp_path, monkeypatch):
    checkout(repo / "sub")
    checkout(repo / ".hidden")
    checkout(tmp_path / "other" / "sub", "main")
    monkeypatch.setenv("CDPATH", str(tmp_path / "other"))
    return repo


@pytest.mark.parametrize(
    "command",
    [
        "cd sub && git push",
        "cd sub/ && git push",
        "cd sub/.. && git push",
        "cd .hidden && git push",
        "cd . && cd sub && git push",
        "cd {repo} && cd sub && git push",
        "(cd sub && git push)",
        "cd sub && git log",
        "cd sub && gh pr create --fill",
    ],
)
def test_a_cd_that_cdpath_may_send_elsewhere_is_not_approved(cdpath, command):
    message = denied(fill(command, cdpath), cdpath)
    assert "CDPATH" in message
    assert OWN_PATH in message


@pytest.mark.parametrize(
    "command",
    [
        "cd ./sub && git push",
        "cd ./.hidden && git push",
        "cd {repo}/sub && git push",
        "cd . && git push",
        "cd ./ && git push",
        "cd ./sub && cd .. && git push",
        "cd ../work/sub && git push",
        "git -C sub push",
        "git push",
    ],
)
def test_cdpath_changes_nothing_for_the_folders_the_shell_does_not_look_up(cdpath, command):
    # Pins.
    assert_allowed(command, cdpath)


def test_an_empty_cdpath_changes_nothing(cdpath, monkeypatch):
    monkeypatch.setenv("CDPATH", "")
    assert_allowed("cd sub && git push", cdpath)


@pytest.mark.parametrize("folder", ["+1", "+0", "wt^1"])
def test_a_cd_word_that_zsh_reads_as_more_than_a_name_is_not_approved(repo, folder):
    # zsh takes `+1` from its stack of folders, and with EXTENDED_GLOB `^` starts a pattern.
    checkout(repo / folder)
    assert OWN_PATH in denied(f"cd {folder} && git push", repo)


def test_a_git_folder_with_a_caret_is_not_approved(repo):
    checkout(repo / "wt^1")
    assert OWN_PATH in denied("git -C wt^1 push", repo)


def test_a_plus_that_is_only_part_of_a_name_is_as_before(repo):
    # A pin.
    for folder in ("+more", "c++", "2024+1"):
        checkout(repo / folder)
        assert_allowed(f"cd {folder} && git push", repo)
    assert_allowed("git -C +more push", repo)


# `cd` reads `link/..` by the text of the path and `git -C` by where the link leads.


@pytest.fixture
def linked(tmp_path):
    """A repository on a feature branch, with a link to a folder of a second one, also on a feature
    branch: `{repo}/link/..` is the first one by its text and the second by the kernel."""
    first = checkout(tmp_path / "first")
    second = checkout(tmp_path / "second")
    for base in (first, second):
        (base / "sub").mkdir()
        checkout(base / "inner")
    (first / "link").symlink_to(second / "sub")
    return first


@pytest.mark.parametrize(
    "command",
    [
        "cd link/.. && git push",
        "cd {repo}/link/.. && git push",
        "cd link && cd .. && git push",
        "cd link/.. && cd inner && git push",
        "cd link/.. && git -C inner push",
        "(cd link/.. && git push)",
        "cd link/..; git push",
        "cd link/.. && git fetch",
        "cd link/.. && git log",
        "cd link/.. && gh pr create --fill",
    ],
)
def test_a_folder_that_is_two_repositories_by_its_two_readings_is_not_approved(linked, command):
    message = denied(fill(command, linked), linked)
    assert OWN_PATH in message
    assert str(linked) in message


def test_a_folder_with_a_reading_outside_any_repository_is_not_approved(linked, tmp_path):
    (tmp_path / "plain" / "deep").mkdir(parents=True)
    (linked / "out").symlink_to(tmp_path / "plain" / "deep")
    assert OWN_PATH in denied("cd out/.. && git log", linked)


def test_two_readings_in_one_repository_are_as_before(linked):
    # A pin: the docs of a repository may link to each other.
    (linked / "a" / "b").mkdir(parents=True)
    (linked / "short").symlink_to("a/b")
    for command in ("cd short/.. && git push", "cd short/.. && git log", "cd short && git push"):
        assert_allowed(command, linked)


def test_git_dash_c_through_a_link_has_one_reading(linked, tmp_path):
    # A pin: git opens the path as the kernel does, so the branch of the second repository counts.
    assert_allowed("git -C link/.. push", linked)
    git(tmp_path / "second", "symbolic-ref", "HEAD", "refs/heads/main")
    assert "pushing to main" in denied("git -C link/.. push", linked)
    denied("cd link/.. && git push", linked)


@pytest.fixture
def started_by_a_link(tmp_path, monkeypatch):
    """A session started in a folder by a link to it: its shell keeps the link's path as $PWD, and
    reads `..` from there. `real/peer` and `links/peer` are two repositories."""
    real = checkout(tmp_path / "real" / "app")
    checkout(tmp_path / "real" / "peer")
    checkout(tmp_path / "real" / "alone")
    checkout(tmp_path / "links" / "peer", "main")
    (tmp_path / "links" / "app").symlink_to(real)
    monkeypatch.setenv("PWD", str(tmp_path / "links" / "app"))
    return real


@pytest.mark.parametrize(
    "command",
    [
        "cd ../peer && git push",
        "cd .. && cd peer && git push",
        "cd .. && git -C peer push",
        "cd . && cd ../peer && git log",
        "(cd ../peer && git push)",
        "cd ../peer && gh pr create --fill",
        "cd .. && cd app && gh pr create --fill",
    ],
)
def test_a_cd_up_from_a_folder_the_shell_knows_by_a_link_is_not_approved(
    started_by_a_link, command
):
    assert OWN_PATH in denied(command, started_by_a_link)


def test_what_does_not_go_up_from_the_shells_own_path_is_as_before(started_by_a_link):
    # Pins. `alone` is not beside the link: the shell then falls back to the folder the kernel finds.
    for command in (
        "git push",
        "cd . && git push",
        "cd ../alone && git push",
        "git -C ../peer push",
        f"cd {started_by_a_link.parent}/peer && git push",
        f"cd {started_by_a_link} && cd ../peer && git push",
    ):
        assert_allowed(command, started_by_a_link)


def test_a_pwd_of_another_folder_says_nothing(started_by_a_link, monkeypatch):
    # A pin: a shell started in another folder than $PWD names drops it.
    for stale in ("/", "links/app", "/nowhere", ""):
        monkeypatch.setenv("PWD", stale)
        assert_allowed("cd ../peer && git push", started_by_a_link)


# Pins: what these lines answered before, for a second repository on main.


@pytest.fixture
def beside_main(tmp_path):
    """A repository on a feature branch, beside a second one on main, and a link to that one."""
    feature = checkout(tmp_path / "feature-app")
    other = checkout(tmp_path / "main-app", "main")
    (feature / "link").symlink_to(other)
    return feature


@pytest.mark.parametrize(
    "command",
    [
        "cd ../main-app && git push",
        "cd link && git push",
        "git -C link push",
        "git -C ../main-app push",
        "cd - && git push",
        "cd $OLDPWD && git push",
        "cd ~- && git push",
        "git -C ~- push",
        "GIT_DIR=../main-app/.git git push",
        "GIT_WORK_TREE=../main-app git push",
        "export GIT_DIR=../main-app/.git && git push",
        "git --git-dir=../main-app/.git push",
        "git --git-dir ../main-app/.git push",
        "git --work-tree=../main-app push",
        "git -c remote.origin.pushurl=https://example.test/x/y.git push",
        "git -c push.default=matching push",
        "git -c core.worktree=../main-app push",
        "git --config-env=core.worktree=HOME push",
        "CDPATH=.. cd main-app && git push",
        "export CDPATH=.. && cd main-app && git push",
        "env -C ../main-app git push",
        "pushd ../main-app && git push",
        "cd feature main && git push",
        "cd -P link && git push",
        "cd -L link && git push",
        "cd -- link && git push",
        "cd && git push",
        "cd ../main-app\ngit push",
        "git push ../main-app HEAD",
        "git push /proc/self/cwd HEAD",
    ],
)
def test_other_ways_to_another_repository_stay_refused(beside_main, command):
    denied(command, beside_main)


@pytest.mark.parametrize("separator", [" && ", "; ", "\n"])
def test_a_push_from_a_feature_worktree_keeps_its_answers(on_main, worktree, separator):
    # Pins. The harness strips a leading `cd <session folder> && ` before the hook sees the line.
    allowed = separator == " && "
    for prefix in ("", f"cd {on_main} && "):
        for push in ("git push", "git push -u origin wt-feature"):
            line = f"{prefix}cd {worktree}{separator}{push}"
            # After `;` the push may run in the start folder, on main: only a bare one is refused.
            expected = allowed or (separator == "; " and push != "git push")
            assert (verdict(line, on_main)["behavior"] == "allow") is expected, line
    for prefix in ("", f"cd {worktree} && ", f"cd {worktree}; "):
        assert_allowed(f"{prefix}git push", worktree)


def test_a_worktree_by_an_ordinary_link_keeps_its_approval(on_main, worktree, tmp_path):
    # Pins. The `.git` of a worktree is a file.
    assert (worktree / ".git").is_file()
    link = tmp_path / "elsewhere" / "wt"
    link.parent.mkdir()
    link.symlink_to(worktree)
    to_link = tmp_path / "again"
    to_link.symlink_to("elsewhere/wt")
    for folder in (worktree, link, to_link, f"//{str(link)[1:]}"):
        assert_allowed(f"cd {folder} && git push", on_main)
        assert_allowed(f"git -C {folder} push", on_main)
        assert_allowed(f"cd {folder} && git push", link)
        assert_allowed("git push", folder)


def test_a_folder_with_glob_characters_is_a_name(tmp_path):
    # A pin: only the call's own folder can hold them, and a page of a web app often does.
    app = checkout(tmp_path / "[id]" / "app")
    (app / "sub").mkdir()
    (tmp_path / "i").symlink_to("/proc/self/cwd")
    assert_allowed("cd sub && git push", app)


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("cd {repo} && git push", "deny"),
        ("git -C {repo} push", "deny"),
        ("gh pr create --fill --body-file body.md", "deny"),
        ("git push", "allow"),
        ("git log", "allow"),
    ],
)
def test_without_the_path_walk_no_line_with_a_folder_is_approved(
    repo, run_hook, tmp_path, command, expected
):
    lone = tmp_path / "lone"
    shutil.copytree(SCRIPT.parent, lone, ignore=shutil.ignore_patterns("__pycache__"))
    (lone / "path_walk.py").unlink()
    done = run_hook(lone / SCRIPT.name, request(fill(command, repo), repo), {ROLE: "pm"}, cwd=repo)
    assert done.returncode == 0
    decision = json.loads(done.stdout)["hookSpecificOutput"]["decision"]
    assert decision["behavior"] == expected
    if expected == "deny":
        assert "could not check this request" in decision["message"]


def test_the_guard_blocks_a_push_from_a_folder_that_depends_on_the_process(two_starts):
    code, out, err = guard(request("cd /proc/self/cwd/nested && git push", two_starts))
    assert (code, out) == (2, "")
    assert OWN_PATH in err


def test_nested_scripts_are_answered_well_inside_the_deadline():
    # 20 s before each reading's answer was kept, 0.7 s since: one level more took twice the time.
    script = "echo " + "\\" * 512 + "a\n" + "a;b c\n" * 4900
    for level in range(pm.MAX_NESTING):
        script = f"sh <<E{level}\n{script}E{level}\n"
    with cpu_clock() as clock:
        assert not pm._is_guarded(script)
    assert clock.seconds < SHIPPED_DEADLINE / 2


def test_each_reading_of_a_nested_script_counts():
    """A backslash less at each level: the push is a command only at the last one."""
    script = "echo \\\\\\$(git push origin main)\n"
    for level in range(3):
        assert pm._is_guarded(f"sh <<E\n{script}E\n"), level
        script = f"sh <<E{level}\n{script}E{level}\n"


@pytest.mark.parametrize("separator", [" && ", "; "])
def test_a_line_of_many_folders_is_answered_well_inside_the_deadline(linked, separator):
    # 0.2 s at most when it was written; each `cd` adds a path to walk to the folder of the next.
    line = f"cd sub/..{separator}" * 60 + "git log"
    with cpu_clock() as clock:
        assert_allowed(line, linked)
    assert clock.seconds < SHIPPED_DEADLINE / 2


# --- quoted arguments of read-only git, gh pr view, gh pr checks and gh run view -------------------
# Nothing here runs git or gh on a row: each is a text for the hook, and the repository is a local one.

QUOTED_GIT = [
    "git log --format='%h %s' -3",
    'git log --format="%h %an %ar %ad %s%n%b" -3',
    "git log --pretty='format:%H (%an, %ar) %s'",
    "git log --pretty=tformat:'%h %d'",
    "git log --pretty='fuller'",
    'git log --grep="a b" main',
    "git log --grep='a; b && c | d > e (f) # g'",
    'git log --grep="it\'s"',
    "git log --grep='say \"a b\"'",
    "git log --since='2 weeks ago' --author=\"A B\"",
    "git log --gr'ep=a b'",
    "git log --grep=a' 'b",
    "git log -S'a b' -- 'docs/a b.md'",
    "git log -G'a.*[bc]{2}'",
    "git log --grep='2>&1' 2>&1",
    "git diff HEAD -- '*.py' ':(exclude)docs'",
    "git show 'HEAD~1:docs/a b.md'",
    "git show 'HEAD^{commit}' --stat",
    "git rev-parse '@{upstream}'",
    "git ls-files -- 'src/**/*.py'",
    "git cat-file -p 'HEAD:a b'",
    "cd {repo} && git -C {repo} --no-pager log --grep='a b' 2>&1 | head -5",
    "git status --short && git log --grep='a b' && git push origin feature",
]

QUOTED_GH = [
    "gh pr view 12 --json title --jq '.title'",
    "gh pr view 12 --json title --jq=.title'|length'",
    'gh pr view 12 --json title -q ".title"',
    "gh pr view 12 --json files --jq='.files[].path'",
    "gh pr view 12 --json 'title,state' --repo 'Owner/Name'",
    "gh pr view 'feature' --comments",
    'gh pr view 12 --json state --jq \'{"state": .state, "n": (.files | length)}\'',
    "gh pr checks 12 --json name,state --jq '.[] | [.name, .state] | join(\" - \")'",
    "gh pr checks 12 --json name --jq '.[0:3] | map(.name)' 2>&1 | tail -n 5",
    "gh run view '123' --json 'status,conclusion'",
    'gh run view 123 --job "456" --log | tail -n 5',
]


@pytest.mark.parametrize("command", [*QUOTED_GIT, *QUOTED_GH])
def test_a_quoted_argument_of_a_reading_command_is_approved(github_repo, command):
    assert_allowed(command, github_repo)
    assert guard(request(fill(command, github_repo), github_repo)) == (0, "", "")


def segment_words(command):
    """The words the hook judges, for each segment."""
    return [pm._with_quotes(segment).words for segment in pm._segments(pm._tokens(command))]


@pytest.mark.parametrize(
    "command", [row for row in [*QUOTED_GIT, *QUOTED_GH] if "&&" not in row and "2>&1" not in row]
)
def test_the_hook_judges_the_very_words_a_shell_makes_of_the_quotes(command):
    """A reading of the same text by another splitter: quotes gone, nothing split inside them."""
    line = command.rpartition(" | tail")[0] or command
    assert segment_words(line) == [shlex.split(line)]


def valued_options():
    """(subcommand, option) for every `--name=value` of the read-only lists."""
    for subcommand, allowed in pm.READ_ONLY_OPTIONS.items():
        for name in re.findall(r"([\\a-z-]+)=\.\*", allowed.pattern):
            yield subcommand, name.replace("\\", "")


VALUED_OPTIONS = sorted(valued_options())


def test_the_valued_options_are_all_found():
    names = {name for _, name in VALUED_OPTIONS}
    assert {"--grep", "--format", "--with-tree", "--porcelain", "--merge-base", "--short"} <= names
    assert len(VALUED_OPTIONS) > 100


@pytest.mark.parametrize(("subcommand", "option"), VALUED_OPTIONS)
def test_a_quoted_value_with_a_blank_stays_the_value_of_its_option(repo, subcommand, option):
    value = "%h --output=x /y" if option in ("--format", "--pretty") else "a --output=x /y"
    for word in (f"{option}='{value}'", f'{option}="{value}"', f"'{option}={value}'"):
        command = f"git {subcommand} {word} HEAD"
        assert segment_words(command) == [["git", subcommand, f"{option}={value}", "HEAD"]]
        assert_allowed(command, repo)
        twin = f"git {subcommand} {word} '--output=x y'"
        assert "option --output=x y is not approved" in assert_refused(twin, repo)


NO_QUOTE_HERE = "a quote is not allowed in an automatically approved command"
IN_A_QUOTE = "is not allowed in a quoted word"
PLACEHOLDER = "placeholder"
FILTER = "--jq filter"
GH_WORD = "gh pr takes a quote only"

QUOTED_REFUSED = [
    # an option stays an option when its quotes are gone
    ("git log '--output=x'", "option --output=x"),
    ("git log --out'put'=x", "option --output=x"),
    ('git diff "--out=x y"', "option --out=x y"),
    ('git log --grep="a b" "--output=x"', "option --output=x"),
    ("git log -'-output=x'", "option --output=x"),
    ("git log \"-\"-output='x'", "option --output=x"),
    ("git diff '-O./run'", "option -O./run"),
    ("git diff '--ext-diff'", "option --ext-diff"),
    ("git show --ext'-diff' HEAD", "option --ext-diff"),
    ("git show '--textconv' HEAD", "option --textconv"),
    ("git cat-file '--textconv' HEAD", "option --textconv"),
    ("git log '--show-signature'", "option --show-signature"),
    ("git log --grep 'a b'", "option --grep "),
    ("git diff '--no-index' a b", "option --no-index"),
    ("git log '-' '--stdin'", "option --stdin"),
    ("git rev-parse '--git-path' x", "option --git-path"),
    ("git status '--frob=a b'", "option --frob=a b"),
    # a format that runs or reads something, or that the hook does not know
    ("git log --format='%G?'", PLACEHOLDER),
    ("git log --format='%h %GS'", PLACEHOLDER),
    ("git log --form'at=%h %G'K", PLACEHOLDER),
    ("git log --format='%h %(describe)'", PLACEHOLDER),
    ("git log --format='%(trailers:key=a)'", PLACEHOLDER),
    ("git log --pretty='format:%h %+GS'", PLACEHOLDER),
    ("git log --pretty='format:%h %x1b'", PLACEHOLDER),
    ("git log --pretty='format:%h %N'", PLACEHOLDER),
    ("git log --pretty='format:%<(9)%h'", PLACEHOLDER),
    ("git log --pretty='format:%h %'", PLACEHOLDER),
    ("git log --pretty='format:%aZ'", PLACEHOLDER),
    ("git show --pretty='mine' HEAD", PLACEHOLDER),
    # a quote in a name, before the subcommand or in a command that is not on the list
    ("'git' log", NO_QUOTE_HERE),
    ("gi't' log", NO_QUOTE_HERE),
    ("git 'log'", NO_QUOTE_HERE),
    ("git lo'g' -3", NO_QUOTE_HERE),
    ("git -C '{repo}' log", NO_QUOTE_HERE),
    ("git '-c' a.b=c log", NO_QUOTE_HERE),
    ("git -C log 'log'", NO_QUOTE_HERE),
    ("git -C log -C '{repo}' log", NO_QUOTE_HERE),
    ("git '--no-pager' log --grep='a b'", NO_QUOTE_HERE),
    ("cd '{repo}' && git log", NO_QUOTE_HERE),
    ("git push origin 'feature'", NO_QUOTE_HERE),
    ("git push 'origin' feature", NO_QUOTE_HERE),
    ("git fetch origin 'main'", NO_QUOTE_HERE),
    ("git merge --no-edit 'origin/main'", NO_QUOTE_HERE),
    ("git branch --contains 'HEAD'", NO_QUOTE_HERE),
    ("git branch '-a'", NO_QUOTE_HERE),
    ("git commit -m 'a b'", NO_QUOTE_HERE),
    ("git log --grep='a b' && git push origin 'feature'", NO_QUOTE_HERE),
    ("git log | tail -n '5'", NO_QUOTE_HERE),
    ("git log | head '-5'", NO_QUOTE_HERE),
    ("A='b c' git log", NO_QUOTE_HERE),
    ("echo 'a b'", NO_QUOTE_HERE),
    # what the quotes may not hold
    ('git log --grep="a $x"', f"'$' {IN_A_QUOTE}"),
    ("git log --grep='a $x'", f"'$' {IN_A_QUOTE}"),
    ('git log --grep="$(id)"', f"'$' {IN_A_QUOTE}"),
    ('git log --grep="a `id`"', f"'`' {IN_A_QUOTE}"),
    ('git log --grep="a\\"b"', f"'\\\\' {IN_A_QUOTE}"),
    ("git log --grep='a\\'", f"'\\\\' {IN_A_QUOTE}"),
    ("git log --grep='a\nb'", f"'\\n' {IN_A_QUOTE}"),
    ("git log --grep='a\tb'", f"'\\t' {IN_A_QUOTE}"),
    ("git log --grep='a\x1bb'", f"'\\x1b' {IN_A_QUOTE}"),
    ('git log --grep="a!b"', f"'!' {IN_A_QUOTE}"),
    ("git log --grep='caf\u00e9'", IN_A_QUOTE),
    ("git log --grep=''", "empty"),
    ("git log --grep=x ''", "empty"),
    # quotes that do not close, or that one shell joins another way
    ("git log --grep='a b", '"\'" is not allowed'),
    ('git log --grep="a b', "'\"' is not allowed"),
    ('git log --grep=\'a "b" c', '"\'" is not allowed'),
    ("git log --grep='a''b'", "is not allowed"),
    # what stands outside the quotes is read as before
    ("git log --grep='a b'*", "'*' is not allowed"),
    ("git log --grep='a b'{c,d}", "'{' is not allowed"),
    ("git log --grep='a b'?", "'?' is not allowed"),
    ("git log --grep='a b'[c]", "'[' is not allowed"),
    ("git log --grep='a b'$x", "'$' is not allowed"),
    ("git log --grep='a b'\\ c", "'\\\\' is not allowed"),
    ("git log --grep='a b' # c", "'#' is not allowed"),
    ("git log --grep=$'a b'", "'$' is not allowed"),
    ("git log ~/'a b'", "outside the quotes"),
    ("git log ='ls'", "outside the quotes"),
    ("git log a^'b'", "outside the quotes"),
    ("git log --grep='a b'>out", "'>' is not allowed"),
    ("git log --grep='a b' > out", "'>' is not allowed"),
    ("git log --grep='a b' < in", "'<' is not allowed"),
    ("git log --grep='a b'2>&1", "'>' is not allowed"),
    ("git log --grep='a b'; rm x", "the command runs rm"),
    ("git log --grep='a b';rm x", "the command runs rm"),
    ("git log --grep='a b' && rm x", "the command runs rm"),
    ("git log --grep='a b' & rm x", "operator &"),
    ("git log --grep='a b'\nrm x", "'\\n' is not allowed"),
    ("git log --grep='a b' | sh", "a pipe into sh"),
    ("git log --grep='a b'|tee x", "a pipe into tee"),
    # the hook's own marks
    ("git log --grep='a\x02b'", "'\\x02' is not allowed"),
    ("git log \ue061", "is not allowed"),
    ("git log --grep='\ue061'", "is not allowed"),
    # a title option inside another quoted word
    ("git log --grep=\"a -t 'b' c\"", "is not allowed"),
    ('git log --grep="gh pr create -t " ;rm x;" "', "is not allowed"),
    # gh pr view and checks
    ("gh pr view 12 '--web'", GH_WORD),
    ("gh pr checks 12 --we'b'", GH_WORD),
    ("gh pr view 12 '-w'", GH_WORD),
    ("gh pr view 12 '--repo' other/repo", GH_WORD),
    ("gh pr view 12 '--repo=other/repo'", GH_WORD),
    ("gh pr view 12 --repo 'other/repo'", "another repository"),
    ("gh pr view 12 --json title --template '{{.title}}'", GH_WORD),
    ("gh pr view 12 --json title --template='{{.title}}'", GH_WORD),
    ("gh pr view 12 --json title --template 'a'", GH_WORD),
    ("gh pr view 12 --json title -T 'a'", GH_WORD),
    ("gh pr view 12 '--jq=.title'x --web", "opens a browser"),
    ("gh pr view 12 --json title '--jq' .title", GH_WORD),
    ("gh pr view 12 --json title -q'.title'", GH_WORD),
    ("gh pr view 12 --json title -cq 'env'", GH_WORD),
    ("gh pr view 'a b'", GH_WORD),
    ("gh pr view -- 'a'", GH_WORD),
    ("gh pr view 12 --title 'x'", "--title"),
    ("gh pr 'view' 12", NO_QUOTE_HERE),
    ("gh 'pr' view 12", NO_QUOTE_HERE),
    ("'gh' pr view 12", NO_QUOTE_HERE),
    ("gh pr merge 12 --subject 'a b'", NO_QUOTE_HERE),
    ("gh pr create --fill --base 'main'", NO_QUOTE_HERE),
    ("gh pr list --jq '.[]'", NO_QUOTE_HERE),
    ("gh api 'repos/Owner/Name/pulls/12'", NO_QUOTE_HERE),
    ("gh api -X PATCH repos/Owner/Name/pulls/12 -F 'body=@body.md'", NO_QUOTE_HERE),
    # a filter that prints or reads more than the pull request
    ("gh pr view 12 --json title --jq 'env'", FILTER),
    ("gh pr view 12 --json title --jq '.title, env.HOME'", FILTER),
    ("gh pr view 12 --json title --jq='ENV'", FILTER),
    ("gh pr view 12 --json title --jq 'e'nv", FILTER),
    ("gh pr view 12 --json title -q '.eNvironment'", FILTER),
    ("gh pr checks 12 --json name --jq '$ENV'", IN_A_QUOTE),
    ("gh pr view 12 --json title --jq 'input_filename'", FILTER),
    ("gh pr view 12 --json title --jq '.[input_filename:3]'", FILTER),
    ("gh pr view 12 --json title --jq '{input: .title}'", FILTER),
    ("gh pr view 12 --json title --jq '\"a\" | input'", FILTER),
    ("gh pr view 12 --json title --jq 'debug'", FILTER),
    ("gh pr view 12 --json title --jq 'halt'", FILTER),
    ("gh pr view 12 --json title --jq 'import \"a\" as b'", FILTER),
    ("gh pr view 12 --json title --jq 'selectx(.a)'", FILTER),
    ("gh pr view 12 --json title --jq '.title = 1'", FILTER),
    ("gh pr view 12 --json title --jq '.a | @sh'", FILTER),
    ("gh pr view 12 --json title --jq '\"a'", FILTER),
    ("gh pr view 12 --json title --jq '-1'", FILTER),
    # gh run
    ("gh run view 123 '--web'", "option --web"),
    ("gh run view 123 --jq '.status'", "option --jq"),
    ("gh run view '123 456'", "one run id"),
    ("gh run view 123 --json 'a b'", "not a plain value"),
    ("gh run view 123 --repo 'other/repo'", "another repository"),
    ("gh run 'view' 123", NO_QUOTE_HERE),
    ("gh run 'rerun' 123", NO_QUOTE_HERE),
    ("gh run rerun '123'", NO_QUOTE_HERE),
]


@pytest.mark.parametrize(("command", "reason"), QUOTED_REFUSED)
def test_a_quoted_word_that_does_more_is_refused(github_repo, command, reason):
    assert reason in denied(fill(command, github_repo), github_repo)


# Each way to give gh a filter.
FILTER_SPELLINGS = [
    *("--jq {f}", "--jq={f}", "-q {f}", "-q{f}", "-q={f}", "-cq {f}", "-cq{f}", "-cq={f}"),
    *("--jq .title --jq {f}", "--jq {f} --jq .title", "-q .title --jq={f}", "--jq .title -q{f}"),
]
# The filters refused in quotes that can also stand without them.
PLAIN_TEXT = re.compile(r"[\w.,:@=/-]+")
REFUSED_FILTERS = sorted(
    {
        shlex.split(command)[-1].removeprefix("--jq=")
        for command, reason in QUOTED_REFUSED
        if reason == FILTER
    }
)
PLAIN_REFUSED_FILTERS = [text for text in REFUSED_FILTERS if PLAIN_TEXT.fullmatch(text)]


def test_there_are_refused_filters_to_write_without_quotes():
    assert len(PLAIN_REFUSED_FILTERS) >= 7


@pytest.mark.parametrize("command", ["view", "checks"])
@pytest.mark.parametrize("spelling", FILTER_SPELLINGS)
def test_a_filter_meets_the_same_list_with_quotes_and_without(repo, command, spelling):
    line = f"gh pr {command} 12 --json title {spelling}"
    for text in PLAIN_REFUSED_FILTERS:
        message = assert_refused(line.replace("{f}", text), repo)
        assert f"{FILTER} {text!r}" in message
    for text in (".title", ".files", ".title,.state", ".author.login", "length"):
        assert_allowed(line.replace("{f}", text), repo)


JQ_FUNCTIONS = (
    *("add", "all", "and", "any", "contains", "empty", "endswith", "first", "join", "keys"),
    *("last", "length", "map", "not", "or", "reverse", "select", "sort", "sort_by"),
    *("startswith", "tostring", "type", "unique"),
)
# Two kinds of piece that start or end alike: read in more than one way, 40 of them never end.
REPEATED_IN_A_FILTER = [
    *(f".{name}" for name in JQ_FUNCTIONS),
    *("..", "..add", ". add", ".5", ".a5", "5.", "12", "  ", ". ", "sort_by ", '"a"', "-1", ".[0]"),
]
REPEATED_IN_A_FORMAT = ["%h", "%an", "%cn", "a", " ", "format:", "%h format:", "full"]


@pytest.mark.parametrize("piece", REPEATED_IN_A_FILTER)
def test_a_long_filter_with_a_wrong_end_is_refused_for_its_end(repo, piece):
    """The reason is the filter's, not the deadline: each piece can be read in one way only."""
    message = denied(f"gh pr view 12 --json title --jq '(.a){piece * 40}@'", repo)
    assert FILTER in message
    assert pm.TOO_SLOW not in message


@pytest.mark.parametrize("piece", REPEATED_IN_A_FORMAT)
def test_a_long_format_with_a_wrong_end_is_refused_for_its_end(repo, piece):
    message = denied(f"git log --format='{piece * 40}%G'", repo)
    assert PLACEHOLDER in message
    assert pm.TOO_SLOW not in message


@pytest.mark.parametrize("name", JQ_FUNCTIONS)
def test_a_field_named_like_a_function_and_the_function_are_approved(repo, name):
    assert_allowed(f"gh pr view 12 --json title --jq '.{name}.{name} | {name}'", repo)


def test_there_are_more_refused_quotes_than_approved_ones():
    assert len(QUOTED_REFUSED) > 2 * len([*QUOTED_GIT, *QUOTED_GH])


@pytest.mark.parametrize(
    "option", ["--output=x", "--ext-diff", "--textconv", "--show-signature", "--exec=x"]
)
def test_an_option_cut_by_quotes_anywhere_is_refused(repo, option):
    """A pair of quotes around each part of the word: the word is the same one."""
    for start in range(len(option)):
        for end in range(start + 1, len(option) + 1):
            word = f"{option[:start]}'{option[start:end]}'{option[end:]}"
            message = assert_refused(f"git log {word}", repo)
            assert f"option {option} is not approved automatically" in message


def test_the_module_text_describes_the_quoted_arguments():
    text = " ".join(pm.__doc__.split())
    assert "a quoted argument of a read-only git command" in text
    assert "`gh run list` takes no quote" in text


# Harmless, and refused all the same by the guard: the command, and a part of its reason.
HARMLESS_BUT_GUARDED = {
    "shell-script-on-each-listed-file": (
        "git ls-files '*.sh' | while read f; do sh tools/lint.sh \"$f\"; done",
        "'$' is not allowed",
    ),
    "shell-script-on-the-output-of-git": (
        "sh tools/count.sh <(git log --oneline)",
        "'<' is not allowed",
    ),
    "job-log-into-a-quoted-grep": (
        "gh run view 123 --log --job 456 | grep 'error'",
        "This hook does not judge `grep 'error'`",
    ),
}


@pytest.mark.parametrize(
    "command",
    [
        'for f in $(git ls-files "*.sh"); do sh tools/lint.sh "$f"; done',
        "python3 tools/count.py <(git log --oneline)",
    ],
)
def test_a_script_on_what_git_prints_passes_the_guard(github_repo, command):
    assert guard(request(command, github_repo)) == (0, "", "")


@pytest.mark.parametrize("name", HARMLESS_BUT_GUARDED)
def test_a_harmless_text_is_still_refused_by_the_guard(github_repo, name):
    """A row that passes one day is good news, not a hole."""
    command, reason = HARMLESS_BUT_GUARDED[name]
    code, _, refusal = guard(request(command, github_repo))
    assert code == 2
    assert reason in refusal
