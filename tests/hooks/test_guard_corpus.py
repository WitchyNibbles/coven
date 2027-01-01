"""The cross-guard corpus: one list of Bash commands, each run through every guard that reads Bash,
with each guard's verdict pinned (`guard_corpus.ENTRIES`).

Each guard runs in-process, through the function its hook calls, the way that guard's own tests run
it: deny_secrets and opencode_server_guard through `main()` (a hook payload on stdin), pm_permissions
in guard mode through `main(["--pre-tool-use"], ...)` as a PM session, and prod_guard through the
gate's `main()` with a scratch config and a committed store that holds a made-up target. The
fixtures are the guards' own: the opencode test's `world` (a fake profile, serve folder with a
password file, and coven root), pm's `repo` (the working folder), prod's `store`.

A verdict is `allow` (exit 0), `refuse` (exit 2) or `n/a`: pm's guard says nothing about a command
with no push, merge, send-pack or gh word in it (`_is_guarded`), so it has no verdict on it.
Anything else (another exit code, or a refusal that is a crash or a payload it could not read) fails
the run.

A verdict that moved fails with the command, the guard, and the expected and actual values. The
`flips` field of an entry is `s2` when a task of slice 2 of phase 2 (one reads-its-input test) is
expected to move it, `s3a` when a task of slice 3a (the listed holes) is, `alias` when a task that
judges a path where the kernel opens it is, `words` when the task on words that bash and zsh read
differently is, `start` when the task on a program behind other words in front of it is, `role` when
the task on a start without the environment that holds the role is, and `none` when no task may. An
entry changes its expected value only for a listed flip, and never from refuse to allow.

The runners, the context and the guards' fixtures are `conftest.py`'s, built from `corpus_harness.py`.
"""

import pytest
from corpus_harness import TABLES, Context, Runner, verdicts_of
from guard_corpus import ENTRIES, FLIPS, GUARDS, TOKENS, VERDICTS, A, Entry, R

WRAPPER_TABLES = (
    ("wrapper_commands", "WRAPPERS"),
    ("wrapper_commands", "LAUNCHERS"),
    ("pm_permissions", "WRAPPERS"),
    ("pm_permissions", "EXEC_WRAPPERS"),
    ("pm_permissions", "SHELLS"),
    ("opencode_server_guard", "OPTION_SYNTAX"),
    ("opencode_server_guard", "RUNNER_NAMES"),
    ("prod_guard", "WRAPPERS"),
    ("prod_guard", "LAUNCHERS"),
)
READER_TABLES = (("prod_guard", "SHELL_READERS"), ("opencode_server_guard", "SHELL_READERS"))


@pytest.mark.usefixtures("patient_hook", "patient_guard")
@pytest.mark.parametrize("guard", GUARDS)
def test_every_entry_keeps_its_verdict(
    guard: str, runners: dict[str, Runner], context: Context
) -> None:
    problems = [
        problem for entry in ENTRIES for problem in verdicts_of(entry, runners, context, (guard,))
    ]
    assert not problems, f"{len(problems)} verdict(s) moved:\n" + "\n".join(problems)


def test_the_corpus_is_well_formed() -> None:
    ids = [entry.id for entry in ENTRIES]
    assert len(ids) == len(set(ids)), "an entry id is used twice"
    assert len(ENTRIES) >= 120
    for entry in ENTRIES:
        assert len(entry.verdicts) == len(GUARDS), entry.id
        assert all(verdict in VERDICTS for verdict in entry.verdicts), entry.id
        assert entry.flips in FLIPS, entry.id


# Pairs that shared a command before slice 3a (two sections of the corpus pinned the same line).
# A command shared by any other entries fails `test_no_two_entries_share_a_command`.
KNOWN_SAME_COMMAND = frozenset(
    {
        frozenset({"9a-number-step-far", "control-brace-numeric-step"}),
        frozenset({"9b-cap-eight-groups", "9b-eight-groups-far-oc"}),
        frozenset({"9b-cap-nine-groups", "9b-nine-groups-far-oc"}),
        frozenset({"9b-cap-numeric-range-300", "9b-range-300-oc"}),
        frozenset({"9d-pnpx-valued-claude", "wrap-pnpx-claude"}),
        frozenset({"9e-npx-valued-push", "wrap-npx-push"}),
        frozenset({"9e-pipx-push", "wrap-pipx-push"}),
        frozenset({"9e-uvx-push", "wrap-uvx-push"}),
        frozenset({"9f-sudo-known-opencode", "wrap-sudo-opencode"}),
        frozenset({"9f-xargs-known-opencode", "wrap-xargs-opencode"}),
        frozenset({"9i-heredoc-make-opencode", "readers-heredoc-make-opencode"}),
        frozenset({"9l-gh-pr-merge", "refusal-20"}),
        frozenset({"9l-push-feature-plain", "control-47"}),
        frozenset({"9l-push-main", "refusal-17"}),
        frozenset({"b-letter-range-far", "control-brace-letter-range"}),
        frozenset({"d-psql-plain", "refusal-25"}),
        frozenset({"focus4-sudo-user-command-opencode", "s2-sudo-u-me-ls-opencode"}),
        frozenset({"focus5-push-nice-cat", "s2-nice-n-5-cat-push"}),
        frozenset({"gap-oc-runuser", "s2-runuser-x-opencode"}),
        frozenset({"gap-pm-runuser", "s2-runuser-x-text"}),
        frozenset({"gap-prod-runuser", "s2-runuser-x-claude"}),
        frozenset({"gap-prod-script-qc-sh", "s2-script-qc-sh-claude"}),
        frozenset({"h-escaped-list", "h-only-escaped-list"}),
        frozenset({"h-nested-range-in-list", "h-only-list-with-range-member"}),
    }
)


def test_no_two_entries_share_a_command() -> None:
    """One row per command: a second row with the same text pins the same verdicts under another
    tag. The pairs in `KNOWN_SAME_COMMAND` were there before slice 3a; any other repeat fails."""
    ids_of: dict[str, set[str]] = {}
    for entry in ENTRIES:
        ids_of.setdefault(entry.command, set()).add(entry.id)
    repeats = [
        sorted(ids)
        for ids in ids_of.values()
        if len(ids) > 1 and frozenset(ids) not in KNOWN_SAME_COMMAND
    ]
    assert not repeats, f"entries with the same command: {repeats}"


def test_every_behaviour_difference_of_the_map_has_entries() -> None:
    """Section 9 a to m of the guard lexer map, the brace forms and the plain controls."""
    ids = {entry.id for entry in ENTRIES}
    for letter in "abcdefghijklm":
        assert any(entry_id.startswith(f"9{letter}-") for entry_id in ids), letter
    for form in ("b-", "h-range", "h-step", "h-nine-groups", "h-dollar", "h-quoted"):
        assert any(entry_id.startswith(form) for entry_id in ids), form
    controls = [entry for entry in ENTRIES if entry.id.startswith("control-")]
    assert len(controls) >= 20
    assert all(R not in entry.verdicts for entry in controls)


BRACE_ONLY_FORMS = (
    "h-only-letter-range-wide",
    "h-only-step-one",
    "h-only-list-beside-numeric-range",
    "h-only-list-beside-padded-range",
    "h-only-list-beside-numeric-step",
    "h-only-list-nested-pair",
    "h-only-double-quoted-nested-range",
    "h-only-escaped-nested-range",
    "h-only-escaped-list",
    "h-only-copy-source",
    "h-only-coven-two-ranges",
    "h-cap-nine-groups-component-names",
    "h-cap-nine-groups-last-member",
    "h-cap-write-coven-hooks",
    "d-mail-first-word",
    "d-psql-first-word",
    "d-rm-claude-folder-tail",
)


@pytest.mark.parametrize("entry_id", BRACE_ONLY_FORMS)
def test_a_brace_form_that_alone_hides_a_protected_word_has_an_entry(entry_id: str) -> None:
    """Each form hides the protected path (or word) only behind braces: a regression of the
    expander moves one of them."""
    (entry,) = [entry for entry in ENTRIES if entry.id == entry_id]
    assert "{" in entry.command


def names_in(tables: tuple[tuple[str, str], ...]) -> set[str]:
    return {name for module, table in tables for name in getattr(TABLES[module], table, ())}


@pytest.mark.parametrize("name", sorted(names_in(WRAPPER_TABLES)))
def test_every_wrapper_name_has_entries_with_a_guarded_word_after_it(name: str) -> None:
    """A table that gains a name later must get entries here first (push for pm, an opencode
    command for the OpenCode guard, a claude start for prod)."""
    ids = {entry.id for entry in ENTRIES}
    token = TOKENS.get(name, name)
    for word in ("push", "opencode", "claude"):
        assert f"wrap-{token}-{word}" in ids, f"{name}: no entry wrap-{token}-{word}"


@pytest.mark.parametrize("name", sorted(names_in(READER_TABLES)))
def test_every_shell_reader_name_has_entries_with_a_piped_body(name: str) -> None:
    ids = {entry.id for entry in ENTRIES}
    token = TOKENS.get(name, name)
    for word in ("push", "opencode", "claude"):
        assert f"readers-{token}-{word}" in ids, f"{name}: no entry readers-{token}-{word}"


def test_a_moved_verdict_prints_the_command_the_guard_and_both_values(
    runners: dict[str, Runner], context: Context
) -> None:
    wrong = Entry("probe", "ls", (R, A, A, A))
    (problem,) = verdicts_of(wrong, runners, context, ("deny_secrets",))
    assert "probe: 'ls'" in problem
    assert "guard deny_secrets: expected refuse, got allow" in problem


SHELL_READERS = frozenset(
    {
        *("sh", "bash", "zsh", "dash", "fish", "ksh", "mksh", "ash", "hush", "csh", "tcsh"),
        *("source", ".", "eval", "parallel", "make", "su", "sudo", "doas", "script"),
        *("screen", "tmux"),
    }
)


def test_the_shared_table_holds_the_shell_readers_of_prod_and_mksh() -> None:
    assert TABLES["wrapper_commands"].SHELL_READERS == SHELL_READERS
    assert len(SHELL_READERS) == 22


@pytest.mark.parametrize("guard", ["prod_guard", "opencode_server_guard"])
def test_both_guards_use_the_shared_shell_readers_not_a_copy(guard: str) -> None:
    """The very object of wrapper_commands (the guard's own load of it), so a name added there
    reaches both guards."""
    module = TABLES[guard]
    shared = getattr(module, "_WRAPPER_COMMANDS", None) or module.wrapper_commands
    assert module.SHELL_READERS is shared.SHELL_READERS
