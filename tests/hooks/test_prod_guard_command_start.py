"""The production guard and the words that may stand in front of a program: an assignment, the file of
a redirect, the value of a wrapper's option. Whatever they hold, the guard finds the program the shell
runs. Every command is only a text the guard judges, in this process, on a made-up home: none is run."""

import re
import shlex
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import test_prod_guard_shell_words as shell_words_tests
from corpus_harness import pg
from refusal_kinds import ACTION
from support import cpu_clock
from test_prod_guard import NOW, bash, home
from test_prod_guard_shell_words import Refusal

# The same made-up session as there, bound by name: pytest finds a fixture in a module's namespace.
refusal = shell_words_tests.refusal

# Each kind of word that may stand in front of a program, with what would cut it in two for a reader
# that drops the quotes.
IN_FRONT: dict[str, str] = {
    "single-blank": "A='x y'",
    "single-separators": "A='x; y | z & w'",
    "single-newline": "A='x\ny z'",
    "single-brackets": "A='f(x) {y} z'",
    "single-backtick": "A='x `y'",
    "double-backtick": 'A="x \\`y"',
    "double-blank": 'A="x y"',
    "double-separators": 'A="x; y | z & w"',
    "double-newline": 'A="x\ny z"',
    "double-expansion": 'A="$B y"',
    "double-escaped": 'A="x \\" y"',
    "ansi-blank": "A=$'x y'",
    "ansi-separators": "A=$'x; y | z & w'",
    "ansi-newline": "A=$'x\ny z'",
    "ansi-escaped": "A=$'x\\' y'",
    "in-parts": "A=b'x y'c\" z\"",
    "escaped-blank": "A=x\\ y",
    "added": "A+='x y'",
    "added-plain": "A+=x",
    "item": "A[0]='x y'",
    "item-plain": "A[0]=x",
    "item-sum": "A[1 + 2]=x",
    "two": "A='x y' B=\"z w\"",
    "expanded-default": "A=${B:-x y}/z",
    "braces": "A={x,y}z",
    "redirect-out": ">'/tmp/my file'",
    "redirect-in": '< "/tmp/my file"',
    "redirect-number": "2>'/tmp/my; file'",
    "redirect-between": "A='x y' >'/tmp/my file' B='z w'",
    "sudo-prompt": "sudo -p 'x y'",
    "sudo-prompt-separators": "sudo -p 'x; y'",
    # an option that takes no value: the program after it could be one
    "flag-after": "A='x y' sudo -E",
    "flag-before": "sudo -E A='x y'",
    "flag-long": "A='x y' timeout --foreground 5",
    "flag-joined": "A='x y' nice -n5",
    "flag-and-braces": 'A="${B} y" sudo -E',
    "env-folder": "env -C '/tmp/x y'",
    "env-assignment": "env A='x y'",
    # what env and sudo take for an assignment, though no shell does, and what they read on past
    "env-odd-name": "env a.b=1",
    "env-odd-name-blank": "env 'a b=x y'",
    "env-odd-name-path": "env /srv/a=b",
    "env-odd-name-digit": "env 1-a='x y'",
    "env-odd-names": "env A=1 a-b='x y' a:b=1",
    "env-odd-name-wrapped": "nice -n 5 env -u X a.b=1",
    "env-dash-after-options": "env -- -",
    "sudo-odd-name": "sudo a.b='x y'",
    "sudo-options-again": "sudo A='x y' -u me",
    "sudo-flag-again": "sudo A=1 -n",
    "flock-file": "flock '/tmp/x y'",
    "flock-wait": "flock -w '1 0' /tmp/x",
    "substitution": "A=$(date +%s)",
    "substitution-goes-on": "A=$(date +%s)/x",
    "substitution-quoted": 'A="$(date +%s) x"',
    "substitution-separators": 'A="$(ls; date) x; y"',
    "substitutions": 'A="$(date) x $(date) y"',
    "backticks": "A=`date +%s`",
    "backticks-go-on": "A=`date +%s`/x",
    "backticks-quoted": 'A="`date +%s` x"',
    "option-substitution": 'sudo -p "$(date) x"',
    "redirect-substitution": '>"/srv/$(date) x"',
    "continued": "A='x y' \\\n",
    "continued-inside": "A='x y'\\\nz",
}

# One command, or more, for each rule that looks for a program by its text.
GUARDED: dict[str, str] = {
    "claude": "claude -p hi",
    "claude-bare": "env -i claude -p hi",
    "claude-by-path": "/usr/bin/claude -p hi",
    "claude-env-string": "env -S 'claude -p hi'",
    "claude-watched": "watch 'claude -p hi'",
    "claude-fed": "sh <<< 'claude -p hi'",
    "codex": "codex exec hi",
    "codex-bare": "env -i codex exec hi",
    "coven-approve": "coven approve x",
    "coven-setup": "coven setup",
    "coven-memory-init": "coven memory init",
    "coven-module": "python3 -m coven setup",
    "remote-host": "eval ssh $H",
    "remote-host-string": 'eval "ssh $H uptime"',
    "remote-host-shell": 'sh -c "ssh $H uptime"',
    "home": "rm -rf ~",
    "home-by-name": 'rm -rf "${HOME}"',
    "home-by-default": 'rm -rf "${HOME:-/root}/.config"',
    "home-in-braces": "rm -rf ${HOME}/.config",
    "home-in-braces-archive": 'tar -xf /tmp/a.tar -C "${HOME}"',
    "home-in-braces-copy": 'cp -r /tmp/a "${HOME}"',
    "claude-in-braces": 'rm -rf "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"',
    "config": "rm -rf ~/.config",
    "store-archive": "tar -xf /tmp/a.tar -C ~",
    "store-copy": "cp -r /tmp/a ~",
    "store": "rm -rf ~/coven-memory",
    "coven-config": "rm -f ~/.config/coven/config.toml",
    "claude-folder": "rm -rf ~/.claude",
    "claude-settings": "tee ~/.claude/settings.json",
    "claude-unpinned": 'rm -rf "$(dirname ~/x)/.claude/skills"',
    "codex-folder": "rm -rf ~/.codex",
}

# Behind an option that may take a value, the word after it is no sure program: `print` is refused, as
# `sudo -E echo claude` is with no quotes in front.
ENDS_IN_AN_OPTION = {"flag-after", "flag-long", "flag-joined", "flag-and-braces"} | {
    "env-dash-after-options",
    "sudo-flag-again",
}

HARMLESS: dict[str, str] = {
    "tests": "uv run pytest tests/test_a.py -q",
    "tests-piped": "timeout 60 python3 -m pytest -q 2>&1 | tail -4",
    "log": "git log --oneline -3",
    "log-format": "git log --format='%h %s claude'",
    "list": "ls -la /tmp",
    "remove": "rm -rf /tmp/x",
    "remove-quoted": "rm -rf '/tmp/x y'",
    "print": "echo claude -p hi",
    "commit": "git commit -m 'run claude -p'",
    "shell": "sh -c 'ls -la /tmp'",
    "version": "python3 --version",
    "expansions": 'for p in a:b; do echo "${p%%:*}; ${p#*:}"; done < /tmp/a',
}

# A guarded command behind such a word, where no shell runs it.
AS_DATA: dict[str, str] = {
    "message": "git commit -m \"A='x y' claude -p hi\"",
    "message-lines": "git commit -m \"fix\n\nA='x y' coven setup\"",
    "message-heredoc": "git commit -F - <<'E'\nA='x y' claude -p hi\nE",
    "comment": "ls # A='x y' claude -p hi",
    "comment-line": "# A='x y' coven setup\nls",
    "heredoc": "cat > /tmp/notes.md <<'E'\nA='x y' claude -p hi\n>'my file' coven setup\nE",
    "pattern": "grep -rn \"A='x y' claude\" docs",
    "pattern-single": "grep -c 'sudo -p \"x y\" codex' docs/a.md",
    "printed": "echo \"A='x y' rm -rf ~/.config\"",
}

# How a text is handed to a shell, each with the quotes of the text kept in its own way.
HANDED: dict[str, Callable[[str], str]] = {
    "alone": lambda text: text,
    "single": lambda text: f"sh -c {shlex.quote(text)}",
    "double": lambda text: f'bash -lc "{_in_double_quotes(text)}"',
    "wrapped": lambda text: f"timeout 5 bash -c {shlex.quote(text)}",
    "eval": lambda text: f"eval {shlex.quote(text)}",
    "heredoc": lambda text: f"bash <<'E'\n{text}\nE",
    "substitution": lambda text: f'echo "$({text})"',
    "subshell": lambda text: f"(ls && {text})",
    "later": lambda text: f"echo 'a b'; {text}",
}


def _in_double_quotes(text: str) -> str:
    for char in '\\"$`':
        text = text.replace(char, "\\" + char)
    return text


def _rule(message: str | None) -> str | None:
    """What a message says the session may not do, without the reason that names the text. All the
    writes are one rule: which protected place is named first may differ."""
    if message and "write to" in message:
        return "write"
    return message and message.partition(" (")[0].partition(";")[0]


@pytest.mark.parametrize("handed", HANDED.values(), ids=HANDED)
@pytest.mark.parametrize("words", IN_FRONT.values(), ids=IN_FRONT)
def test_a_guarded_command_is_refused_behind_each_word_in_front(
    refusal: Refusal, words: str, handed: Callable[[str], str]
) -> None:
    alone = {name: _rule(refusal(handed(command))) for name, command in GUARDED.items()}
    behind = {
        name: _rule(refusal(handed(f"{words} {command}"))) for name, command in GUARDED.items()
    }
    # what stands in a substitution is not read for the one path the guard cannot pin
    assert {name for name, message in alone.items() if message is None} <= {"claude-unpinned"}
    assert {name: behind[name] for name in alone if alone[name]} == {
        name: message for name, message in alone.items() if message
    }


@pytest.mark.parametrize("front", IN_FRONT)
def test_a_harmless_command_passes_behind_each_word_in_front(refusal: Refusal, front: str) -> None:
    refused = {
        name: message
        for name, command in HARMLESS.items()
        if (message := refusal(f"{IN_FRONT[front]} {command}")) is not None
    }
    assert set(refused) == ({"print"} if front in ENDS_IN_AN_OPTION else set())


@pytest.mark.parametrize("reader", ["env a.b=1 sh", "env a.b=$X cat", "sudo ./a=$X cat"])
def test_what_reads_a_text_may_stand_at_or_behind_an_odd_assignment(
    refusal: Refusal, reader: str
) -> None:
    """Such a word may be the path of the program too, and one the guard cannot read may be a shell."""
    assert _rule(refusal(f"echo 'claude -p hi' | {reader}")) == _rule(refusal("claude -p hi"))


# The words that make a text one the scanner does not follow.
UNREAD_BY_THE_SCANNER = ("$'", "$(", "`date", "'\\\n")


@pytest.mark.parametrize("words", IN_FRONT.values(), ids=IN_FRONT)
def test_a_literal_host_passes_where_the_scanner_follows_the_text(
    refusal: Refusal, words: str
) -> None:
    """Elsewhere any remote CLI that stands where a program does is refused, as with
    `ls $(date); ssh db.example.net` and no word in front."""
    unread = any(each in words for each in UNREAD_BY_THE_SCANNER)
    message = refusal(f"{words} ssh db.example.net 'uptime -p'")
    assert (message is not None) == unread


def test_a_script_for_another_host_is_not_read_as_a_program_that_reads_its_input(
    refusal: Refusal,
) -> None:
    """The braces in its quotes join what stands around them, and cut nothing."""
    script = 'X=""; for p in a:b; do X="$X ${p%%:*}=/srv/${p#*:}"; done; /srv/run - $X'
    assert refusal(f"""P='x y' sshpass -e ssh "$U@example.invalid" '{script}' < /tmp/a""") is None


@pytest.mark.parametrize("command", AS_DATA.values(), ids=AS_DATA)
def test_a_guarded_command_named_as_data_passes(refusal: Refusal, command: str) -> None:
    assert refusal(command) is None


@pytest.mark.parametrize("name", [name for name in AS_DATA if name != "heredoc"])
def test_a_guarded_command_named_as_data_passes_behind_a_word_in_front(
    refusal: Refusal, name: str
) -> None:
    """Not the heredoc: behind any assignment, one without a blank too, its text is read as code."""
    assert refusal(f"A='x y' {AS_DATA[name]}") is None


# Ways to write a folder the guard knows with an operator in the braces of its variable, and commands
# that change what they are given.
KNOWN_FOLDERS: dict[str, str] = {
    "trimmed": "${HOME%/}",
    "trimmed-below": "${HOME%/}/.config",
    "trimmed-in-front": "${HOME##x}/.config",
    "replaced": "${HOME/a/b}",
    "nested": "${HOME:-${X}}",
    "nested-below": "${HOME:-${X}}/.config",
    "nested-config": "${XDG_CONFIG_HOME:-${HOME}/.config}",
    "nested-config-file": "${XDG_CONFIG_HOME:-${HOME}/.config}/coven/config.json",
    "nested-trimmed": "${XDG_CONFIG_HOME:-${HOME%/}/.config}",
    "job-folder": "${CLAUDE_JOB_DIR%/}",
    "nested-deeper": "${HOME:-${X:-${Y}}}",
    "blank": "${HOME:-a b}",
    "blank-replaced": "${HOME/ /b}/.config",
    "separator": "${HOME%;*}",
    "quoted": "${HOME%'/'}",
}
WRITERS: dict[str, str] = {
    "remove": 'rm -rf "{}"',
    "remove-unquoted": "rm -rf {}",
    "copy": 'cp -r /tmp/a "{}"',
    "tee": 'tee "{}"',
}
QUOTED_FRONTS = ("single-blank", "double-expansion", "redirect-out", "sudo-prompt", "ansi-escaped")


@pytest.mark.parametrize("handed", HANDED.values(), ids=HANDED)
@pytest.mark.parametrize("front", QUOTED_FRONTS)
def test_a_known_folder_with_an_operator_is_refused_behind_a_quoted_word(
    refusal: Refusal, front: str, handed: Callable[[str], str]
) -> None:
    commands = {
        f"{writer} {folder}": text.replace("{}", KNOWN_FOLDERS[folder])
        for writer, text in WRITERS.items()
        for folder in KNOWN_FOLDERS
    }
    alone = {name: refusal(handed(command)) for name, command in commands.items()}
    # what stands in a substitution is not read for a path the guard cannot pin, with or without a front
    assert None not in alone.values() or handed is HANDED["substitution"]
    assert {
        name: refusal(handed(f"{IN_FRONT[front]} {command}")) for name, command in commands.items()
    } == alone


@pytest.mark.parametrize("front", ["", *(f"{IN_FRONT[name]} " for name in QUOTED_FRONTS)])
@pytest.mark.parametrize("variable", ["${B%/}", "${HOME%/}", "${!B}", "${B:-${HOME}}"])
def test_an_operand_behind_a_variable_with_an_operator_is_read(
    refusal: Refusal, variable: str, front: str
) -> None:
    """A reader that splits at braces still finds the home folder behind them."""
    for command in (f'rm -rf "{variable}" ~', f'cp -r "{variable}" ~/.config'):
        assert _rule(refusal(front + command)) == "write"


# The same forms where they lead to a free place, and in an ordinary build or test command.
FREE_WITH_AN_OPERATOR: dict[str, str] = {
    "project": 'rm -rf "${B:-${PROJECT}}/build"',
    "project-in-words": 'rm -rf "build/${NAME%.*}/out"',
    "cache": 'cp -r /tmp/a "${XDG_CACHE_HOME:-/srv/cache}/app"',
    "cache-nested": 'rm -rf "${CACHE:-${TMPDIR}/cache}/app"',
    "temporary": 'tee "/tmp/out/${NAME##*/}.log"',
    "temporary-nested": 'rm -rf "/tmp/out/${NAME:-${OTHER}}"',
    "build-trimmed": 'make "${NAME%.*}"',
    "build-trimmed-in-front": 'docker build -t "${NAME##*/}" .',
    "tests-replaced": 'uv run pytest "tests/${NAME/a/b}" -q',
    "tests-nested": 'uv run pytest "tests/${NAME:-${OTHER}}" -q',
}


@pytest.mark.parametrize("command", FREE_WITH_AN_OPERATOR.values(), ids=FREE_WITH_AN_OPERATOR)
def test_a_free_place_with_an_operator_passes_behind_a_quoted_word(
    refusal: Refusal, command: str
) -> None:
    fronts = ("", *(IN_FRONT[front] for front in QUOTED_FRONTS))
    assert [refusal(f"{front} {command}") for front in fronts] == [None] * len(fronts)


# A command of each of CHANGES_FILES that changes a protected place, with `{}` for another operand.
CHANGED_BEHIND: dict[str, str] = {
    "rm": "rm -rf {} ~",
    "rmdir": "rmdir {} ~/.config",
    "unlink": "unlink {} ~/.config",
    "mv": "mv {} ~",
    "ln": "ln -sfn {} ~/.config",
    "chmod": "chmod -R 700 {} ~",
    "chown": "chown -R me {} ~",
    "chgrp": "chgrp -R me {} ~",
    "truncate": "truncate -s 0 {} ~/.config",
    "shred": "shred {} ~/.config",
    "tee": "tee {} ~/.config",
    "cp": "cp -r {} ~",
    "install": "install {} ~/.config",
    "rsync": "rsync -a --delete {} ~/.config",
    "find": "find {} ~ -delete",
    "tar": "tar -xf {} -C ~",
    "unzip": "unzip {} -d ~",
}
CHANGED_IN_PLACES: dict[str, str] = {
    "by-name": 'cp -r {} "$HOME/.config"',
    "by-name-in-braces": 'rm -rf {} "${HOME}"',
    "config-file": "cp {} ~/.config/coven/config.json",
    "settings": "cp {} ~/.claude/settings.json",
    "store": "mv {} ~/coven-memory",
    "above-home": "rm -rf {} /home ~",
    "two": "rm -rf {} {} ~",
    "redirect": "rm -rf {} ~ 2>/dev/null",
    "redirect-first": "rm -rf 2>/dev/null {} ~",
    "redirect-copy": "cp -r {} ~ >/tmp/out 2>&1",
    "after-cd": "cd ~ && rm -rf {} .config",
    "list": "rm -rf {a,b} {} ~",
    "group": "{ rm -rf {} ~; }",
}
# A variable in braces as an operand, each with the same one without.
IN_BRACES: dict[str, tuple[str, str]] = {
    "quoted": ('"${B}"', '"$B"'),
    "plain": ("${B}", "$B"),
    "default": ('"${B:-x}"', '"$B"'),
    "default-plain": ("${B:-x}", "$B"),
    "default-blank": ('"${B:-x y}"', '"$B"'),
    "default-nested": ('"${B:-${C:-${D}}}"', '"$B"'),
    "goes-on": ('"${B}/a"', '"$B/a"'),
}
# The same commands with nothing protected among the operands.
FREE_BEHIND: dict[str, str] = {
    "remove": "rm -rf {} ./dist",
    "remove-list": "rm -rf {} build/{a,b}",
    "remove-in-group": "{ rm -rf {} ./dist; }",
    "remove-after-cd": "cd {} && rm -rf dist",
    "copy": "cp -r {} /tmp/out",
    "copy-from-home": "cp -r ~/a {} /tmp/out",
    "move": 'mv {} "${A}"',
    "archive": "tar -czf {} ~",
    "find": "find {} ~ -name x",
    "print": "echo {} ~ > out.log",
}


def test_each_program_that_changes_files_has_a_command() -> None:
    assert set(CHANGED_BEHIND) == pg.CHANGES_FILES


@pytest.mark.parametrize("role", sorted({"pm", "implementer", "reviewer"}))
@pytest.mark.parametrize(("braced", "plain"), IN_BRACES.values(), ids=IN_BRACES)
def test_the_operands_behind_a_variable_in_braces_are_read(
    store: Path, braced: str, plain: str, role: str
) -> None:
    def verdicts(operand: str) -> dict[str, str | None]:
        return {
            name: pg.explain(
                bash(text.replace("{}", operand), str(home() / "work")),
                store,
                role,
                NOW,
                use_approvals=False,
            ).message
            for name, text in (CHANGED_BEHIND | CHANGED_IN_PLACES).items()
        }

    expected, found = verdicts(plain), verdicts(braced)
    # the rule on remote hosts is asked before the one on places, and refuses rsync for the variable
    assert expected.pop("rsync")
    assert found.pop("rsync")
    assert None not in expected.values()
    assert found == expected


@pytest.mark.parametrize(("braced", "plain"), IN_BRACES.values(), ids=IN_BRACES)
def test_a_command_on_free_places_passes_with_a_variable_in_braces(
    refusal: Refusal, braced: str, plain: str
) -> None:
    for operand in (braced, plain):
        refused = {name: refusal(text.replace("{}", operand)) for name, text in FREE_BEHIND.items()}
        assert refused == dict.fromkeys(FREE_BEHIND)


@pytest.mark.parametrize("command", ["${X}rm -rf ~", "${X} rm -rf ~", "echo ${X:-$(rm -rf ~)}"])
def test_a_command_behind_or_in_a_variable_in_braces_is_read(
    refusal: Refusal, command: str
) -> None:
    """The variable may be empty, and its default may run a command."""
    assert _rule(refusal(command)) == "write"


# A write whose place hangs on which words are operands, with `{}` where a redirect may stand.
PLACED: dict[str, str] = {
    "copy": "cp -r /tmp/a ~ {}",
    "copy-synced": "rsync -a --delete /tmp/a/ ~/ {}",
    "copy-installed": "install /tmp/a ~/.config/coven {}",
    "copy-folder-first": "cp -r -t {} ~ /tmp/a",
    "archive": "tar -x -f /tmp/a.tar -C {} ~",
    "archive-unzipped": "unzip /tmp/a.zip -d {} ~",
}
REDIRECTS = (
    *("2>&1", "2>&1 | tail -3", ">/tmp/o", "> /tmp/o", "2>/dev/null", "2> /dev/null", "&>/tmp/o"),
    *(">>/tmp/o 2>&1", "</dev/null", "<<< x"),
)


@pytest.mark.parametrize("redirect", REDIRECTS)
def test_a_write_is_placed_by_its_operands_not_by_a_redirect(
    refusal: Refusal, redirect: str
) -> None:
    fits = {
        name: command
        for name, command in PLACED.items()
        # a pipe or an `&` ends the command, so that no operand can follow it
        if command.endswith("{}") or not {"|", "&"} & set(redirect)
    }
    rules = {name: _rule(refusal(command.format(redirect))) for name, command in fits.items()}
    assert rules == dict.fromkeys(fits, "write")


@pytest.mark.parametrize("redirect", REDIRECTS)
def test_a_copy_to_a_free_place_passes_with_a_redirect_after_it(
    refusal: Refusal, redirect: str
) -> None:
    for command in ("cp -r ~/a /tmp/b", "rsync -a /tmp/a/ /srv/b/", "tar -xf /tmp/a.tar -C /tmp/b"):
        assert refusal(f"{command} {redirect}") is None


class _Counted:
    """A pattern that counts the words it is asked about."""

    def __init__(self, pattern: re.Pattern[str]) -> None:
        self._pattern = pattern
        self.asked = 0

    def fullmatch(self, word: str) -> re.Match[str] | None:
        self.asked += 1
        return self._pattern.fullmatch(word)


@pytest.mark.parametrize(
    "crowd", ["env -- - ", "nsenter -t 1 ", "sudo A=1 -u me ", "env -u cp ", "env -u tar >o "]
)
def test_a_crowd_of_wrappers_is_looked_through_for_redirects_once(
    monkeypatch: pytest.MonkeyPatch, crowd: str
) -> None:
    """The words are looked through once in all, not once more for each word: that is quadratic, and
    a check that outlasts its deadline refuses a call it would let pass."""
    counted = _Counted(pg.REDIRECT_WORD)
    monkeypatch.setattr(pg, "REDIRECT_WORD", counted)
    text = crowd * 100 + "ls"
    pg._write_targets(text)
    assert counted.asked <= len(text.split())


@pytest.mark.parametrize(
    ("command", "judged"), [("nice -n 5 env A=1 cat", 1), ("env a.b=1 cat", 2)]
)
def test_the_head_of_a_fed_command_is_judged_once_for_each_way_to_read_it(
    monkeypatch: pytest.MonkeyPatch, command: str, judged: int
) -> None:
    heads: list[list[int]] = []
    judge = pg._reads_stdin_at

    def noted(words: list[str], head: Any, fed: bool) -> bool:
        heads.append(head.indices)
        found: bool = judge(words, head, fed)
        return found

    monkeypatch.setattr(pg, "_reads_stdin_at", noted)
    assert not pg._words_run_stdin(command.split(), fed=True)
    assert len(heads) == judged


# A text a shell reads that is written in other ways than HANDED does.
READ_AS_TEXT: dict[str, str] = {
    "expanded-in-it": 'bash -c "A=\\"x y\\" claude -p $(date)"',
    "expanded-before-it": 'bash -c "echo $(date); A=\\"x y\\" claude -p hi"',
    "in-parts": "sh -c 'A=\"x y\" cla''ude -p hi'",
    "switched-user": "su - me -c 'A=\"x y\" claude -p hi'",
    "script": "script -c 'A=\"x y\" claude -p hi' /dev/null",
    "package-runner": "npx -c 'A=\"x y\" claude -p hi'",
    "package-runner-bun": "bunx -c 'A=\"x y\" claude -p hi'",
    "package-runner-pnpm": "pnpx -c 'A=\"x y\" claude -p hi'",
    "package-runner-call": "npx --call 'A=\"x y\" claude -p hi'",
    "switched-user-long-option": "su me --command 'A=\"x y\" claude -p hi'",
    "switched-group": "sg staff 'A=\"x y\" claude -p hi'",
    "switched-group-option": "sg staff -c 'A=\"x y\" claude -p hi'",
    "parallel": "parallel 'A=\"x y\" claude -p {}' ::: hi",
    "package-shell": "nix-shell --run 'A=\"x y\" claude -p hi'",
    "package-shell-command": "nix-shell -p jq --command 'A=\"x y\" claude -p hi'",
    "package-shell-not-followed": "nix-shell --run 'A=\"x y\" claude -p hi' $(ls",
    "package-shell-command-not-followed": "nix-shell --command 'A=\"x y\" claude -p hi' $(ls",
    "split-string": "env -S 'A=\"x y\" claude -p hi'",
    "split-string-glued": "env -iS'A=\"x y\" claude -p hi'",
    "here-string": "bash <<< 'A=\"x y\" claude -p hi'",
    "expanded-heredoc": "bash <<E\nA='x y' claude -p $(date)\nE",
    "trap": "trap 'A=\"x y\" claude -p hi' EXIT",
    "watched": "watch -n 5 'A=\"x y\" claude -p hi'",
    "terminal": "tmux new-session -d 'A=\"x y\" claude -p hi'",
    "process": "cat <(A='x y' claude -p hi)",
    "twice": 'bash -c "sh -c \'A=\\"x y\\" claude -p hi\'"',
}


@pytest.mark.parametrize("command", READ_AS_TEXT.values(), ids=READ_AS_TEXT)
def test_a_text_a_shell_reads_is_read_with_its_own_quotes(refusal: Refusal, command: str) -> None:
    message = refusal(command)
    assert message is not None
    assert "cannot start claude sessions" in message


@pytest.mark.parametrize("depth", [1, pg.MOST_CUTS - 1, pg.MOST_CUTS, pg.MOST_CUTS + 1])
def test_a_text_is_read_however_deep_it_is_handed_on(depth: int) -> None:
    """Deeper than MOST_CUTS its code is taken for unknown, which is read too. The reader is asked
    alone: the host rule refuses any text nested that deep."""
    text = "A='x y' claude -p hi"
    for _ in range(depth):
        text = f"sh -c {shlex.quote(text)}"
    assert pg._starts(pg._shell_cut(text), "claude", text)


# What a shell runs from its input, named only in quotes: read whole, they hide the name.
FED: dict[str, str] = {
    "claude": "claude -p hi",
    "coven": "coven setup",
    "remote-host": "ssh $H uptime",
}


@pytest.mark.parametrize("text", FED.values(), ids=FED)
def test_a_name_in_quotes_counts_as_written_where_a_shell_runs_its_input(
    refusal: Refusal, text: str
) -> None:
    fed = refusal(f"echo '{text}' | A='x; y' sh")
    assert fed is not None
    assert _rule(fed) == _rule(refusal(f"echo '{text}' | sh"))
    assert refusal(f"echo '{text}' | A='x; y' cat") is None


# Where a command starts that no separator stands in front of, `{}` being the command.
STARTS_A_COMMAND: dict[str, str] = {
    "function": "f() { {}; }; f",
    "function-in-parentheses": "f() ( {} ); f",
    "function-in-parentheses-later": "f() ( ls; {} ); f",
    "function-by-word": "function f { {}; }; f",
    "function-by-word-in-parentheses": "function f ( {} ); f",
    "function-by-word-and-pair": "function f() { {}; }; f",
    "case": "case x in x) {};; esac",
    "case-in-parentheses": "case x in (x) {};; esac",
    "case-in-parentheses-later": "case x in (y) ls;; (x) {};; esac",
    "case-of-two": "case x in (y|x) {};; esac",
}


@pytest.mark.parametrize("place", STARTS_A_COMMAND)
def test_a_text_for_a_shell_is_read_wherever_a_command_starts(refusal: Refusal, place: str) -> None:
    passed = [
        command
        for command in ("A='x y' env -S 'claude -p hi'", "A='x y' watch 'claude -p hi'")
        if refusal(STARTS_A_COMMAND[place].replace("{}", command)) is None
    ]
    assert not passed
    harmless = "A='x y' env -S 'git log --oneline -3'"
    assert refusal(STARTS_A_COMMAND[place].replace("{}", harmless)) is None


# A text whose code cannot be followed to its end.
UNFOLLOWED: dict[str, str] = {
    "open-single": "{} 'it",
    "open-double": '{} "it',
    "open-before": "echo it's; {}",
    "open-substitution": "{} $(ls",
    "process-number": "echo $$(ls); {}",
}


@pytest.mark.parametrize("text", UNFOLLOWED.values(), ids=UNFOLLOWED)
@pytest.mark.parametrize("words", IN_FRONT.values(), ids=IN_FRONT)
def test_a_guarded_command_is_refused_in_a_text_that_is_not_followed(
    refusal: Refusal, words: str, text: str
) -> None:
    for command in ("claude -p hi", "coven setup", "rm -rf ~/.config"):
        assert refusal(text.format(f"{words} {command}")) is not None


def _texts() -> list[str]:
    commands = [*GUARDED.values(), *HARMLESS.values()]
    return [
        *AS_DATA.values(),
        *(
            handed(f"{words} {command}")
            for handed in HANDED.values()
            for words in IN_FRONT.values()
            for command in commands
        ),
        *(text.format(words) for text in UNFOLLOWED.values() for words in IN_FRONT.values()),
    ]


def test_shell_cut_keeps_the_length() -> None:
    changed = [text for text in _texts() if len(pg._shell_cut(text)) != len(text)]
    assert not changed


@pytest.mark.parametrize(
    ("text", "cut"),
    [
        ("A='x y' ls 'a;b'", "A='x_y' ls 'a_b'"),
        ("sh -c 'A=\"x y\" ls a'", "sh -c 'A=\"x_y\" ls a'"),
        ('sh -c "A=\\"x y\\" ls a"', 'sh -c "A=\\"x_y\\" ls a"'),
        ("echo 'a b' \"$(A='x y' ls -l) c d\"", "echo 'a_b' \"$(A='x_y' ls -l)_c_d\""),
        ("ls # A='x y' ls", "ls # A='x y' ls"),
        ("cat <<'E'\nA='x y' ls\nE", "cat <<'E'\nA='x y' ls\nE"),
        ("ls -l /tmp; pwd", "ls -l /tmp; pwd"),
        ('A="${B} y" ls "${B}/a b" "${B%x}"', 'A="$_B__y" ls "${B}/a_b" "$_B%x_"'),
    ],
)
def test_shell_cut_writes_only_what_the_shell_does_not_cut_at(text: str, cut: str) -> None:
    assert pg._shell_cut(text) == cut


def test_a_call_refused_without_the_added_view_keeps_its_message(refusal: Refusal) -> None:
    """The added view finds the start of claude first in the text; the write was refused before."""
    write = refusal("rm -rf ~/.config; ls")
    assert write is not None
    assert refusal("A='x y' claude -p hi; rm -rf ~/.config; ls") == write


@pytest.mark.parametrize("words", IN_FRONT.values(), ids=IN_FRONT)
def test_programs_names_the_program_behind_each_word_in_front(words: str) -> None:
    """For codex_tool_gate.py, which asks for the program and its first word."""
    assert ("tool", "arg") in set(pg.programs(f"{words} tool arg"))


@pytest.mark.parametrize("words", IN_FRONT.values(), ids=IN_FRONT)
def test_a_text_made_of_words_in_front_ends_in_an_answer_in_time(store: Path, words: str) -> None:
    command = f"{words} " * (6_000 // len(words)) + "tee notes.txt"
    call = pg._call(bash(command, str(home() / "work" / "app")))
    with cpu_clock() as clock:
        pg._restricted_refusal(call, store, "pm", NOW)
    assert clock.seconds < 20  # the hook's shipped DEADLINE


# --- the second lock: a role session starts neither coven nor claude without its environment ---

# Each way `env` is asked to take the environment away.
TAKEN_AWAY: dict[str, str] = {
    "short": "env -i",
    "dash": "env -",
    "dash-after-an-option": "env -u X -",
    "dash-after-the-options": "env -- -",
    "long": "env --ignore-environment",
    "abbreviated": "env --ignore-env",
    "abbreviated-most": "env --ignore-e",
    "abbreviated-in-older-ones": "env --i",
    "joined": "env -iv",
    "joined-last": "env -v0i",
    "joined-with-a-value": "env -iu X",
    "joined-with-a-folder": "env -iC'/tmp/x y'",
    "after-a-value": "env -u X -i",
    "after-a-folder": "env -C '/tmp/x y' -i",
    "after-a-name": "env -a 'x y' -i",
    "after-a-signal": "env --ignore-signal=INT -i",
    "before-a-long-value": "env -i --chd '/tmp/x y'",
    "ended": "env -i --",
    "by-path": "/usr/bin/env -i",
    "quoted": "'env' \"-i\"",
    "in-parts": "e''nv -\\i",
    "assignments": "env -i A='x y' B=\"z; w\" PATH=/usr/bin",
    "odd-assignment": "env -i a.b='x y'",
    "assigned-output": 'env -i A="$(date "+%s $(ls)") x"',
    "redirected": "env 2>'/tmp/my; file' -i >/dev/null",
    "continued": "env \\\n  -i \\\n",
    "twice": "env -i env A=1",
    "again": "env A=1 env -i",
    "wrapped": "env -i nice -n 5 timeout -k 5 10",
    "wrapping": "sudo -u me env -i",
    "found": "find . -exec env -i",
    # with variables that only the shell can read, before the program
    "read-from-a-file": "env -i $(cat .env)",
    "read-and-filtered": "env -i $(grep -v '^#' .env | xargs)",
    "read-in-backticks": "env -i `cat .env`",
    "kept-in-a-variable": "env -i $VARS",
    "kept-in-an-array": 'env -i "${VARS[@]}"',
    "kept-in-two": "env -i $VARS A=1 $MORE",
    "kept-behind-an-assignment": "env -i PATH=$PATH $VARS",
    "kept-behind-a-wrapper": "env -i nice $VARS",
}

# coven and claude as the program env is given.
STARTED: dict[str, tuple[str, str]] = {
    "coven": ("coven", "coven memory search x"),
    "coven-by-path": ("coven", "/usr/local/bin/coven doctor"),
    "coven-in-parts": ("coven", "co''ven doctor"),
    "coven-module": ("coven", "python3 -m coven doctor"),
    "coven-module-joined": ("coven", "python3 -Imcoven doctor"),
    "coven-module-later": ("coven", "python3 -u -W ignore -m coven doctor"),
    "coven-main": ("coven", "python3 /srv/coven/__main__.py doctor"),
    "coven-runner": ("coven", "uvx coven doctor"),
    "coven-runner-pinned": ("coven", "uvx coven@latest doctor"),
    "coven-runner-module": ("coven", "python3 -m uv tool run coven doctor"),
    "coven-project-runner": ("coven", "uv run coven doctor"),
    "coven-in-a-shell": ("coven", "sh -c 'cd /tmp && coven doctor'"),
    "coven-in-a-shell-behind-a-word": ("coven", "bash -lc 'A=\"x; y\" coven doctor'"),
    "coven-in-a-shell-output": ("coven", "sh -c 'echo \"$(coven doctor)\"'"),
    "coven-looked-up": ("coven", '"$(command -v coven)" doctor'),
    "coven-by-default": ("coven", "${X:-coven} doctor"),
    "coven-spelled": ("coven", "$'\\x63oven' doctor"),
    "coven-in-a-project": ("coven", "uv run --project /srv/x coven doctor"),
    "coven-fed": ("coven", "bash <<< 'coven doctor'"),
    "coven-fed-by-a-heredoc": ("coven", "bash <<'E'\ncoven doctor\nE"),
    "coven-by-path-after-a-variable": ("coven", "$VARS .venv/bin/coven doctor"),
    "coven-by-path-after-an-assignment": ("coven", "A=$B tools/coven doctor"),
    "coven-main-after-a-variable": ("coven", '"$PYTHON" src/coven/__main__.py doctor'),
    "coven-module-after-a-variable": ("coven", "$VARS python3 -m coven doctor"),
    "coven-module-of-a-variable": ("coven", '"$PYTHON" -m coven doctor'),
    "coven-module-of-a-default": ("coven", "${PY:-python3} -m coven doctor"),
    "coven-module-later-of-a-variable": ("coven", '"$PYTHON" -u -W ignore -m coven doctor'),
    "coven-module-after-options": ("coven", "python3 $FLAGS -m coven doctor"),
    "coven-in-a-shell-of-a-variable": ("coven", '"$SHELL" -c "coven doctor"'),
    "coven-in-a-shell-with-options": ("coven", "$SHELL -o pipefail -lc 'cd /tmp && coven doctor'"),
    "coven-in-a-shell-further-on": ("coven", "$CMD -n a sh -c 'coven doctor'"),
    "coven-in-a-shell-behind-a-path": ("coven", "$CMD a/b sh -c 'coven doctor'"),
    "claude-module-of-a-variable": ("claude", '"$PYTHON" -m claude'),
    "claude-module-of-a-default": ("claude", "${PY:-python3} -m claude"),
    "claude-in-a-shell-of-a-variable": ("claude", '"$SHELL" -c "claude -p hi"'),
    "claude": ("claude", "claude -p hi"),
    "claude-bare": ("claude", "claude"),
    "claude-by-path": ("claude", "~/.local/bin/claude -p hi"),
    "claude-runner": ("claude", "npx claude -p hi"),
    "claude-in-a-shell": ("claude", "sh -c 'claude -p hi'"),
    "claude-watched": ("claude", "watch 'claude -p hi'"),
}

# The two put together, and what only fits in one text.
LOST: dict[str, tuple[str, str]] = {
    **{how: ("coven", f"{env} coven doctor") for how, env in TAKEN_AWAY.items()},
    **{f"{how}-claude": ("claude", f"{env} claude -p hi") for how, env in TAKEN_AWAY.items()},
    **{f"given-{name}": (program, f"env -i {text}") for name, (program, text) in STARTED.items()},
    "string": ("coven", "env -S '-i coven doctor'"),
    "string-after": ("coven", "env -i -S 'coven doctor'"),
    "string-joined": ("coven", "env -iS'coven doctor'"),
    "string-joined-apart": ("coven", "env -iS 'A=\"x y\" coven doctor'"),
    "string-long": ("coven", "env -i --split-string='coven doctor'"),
    "string-own-blank": ("coven", "env -S'-i\\_coven\\_doctor'"),
    "string-goes-on": ("coven", "env -S '-i nice' coven doctor"),
    "string-claude": ("claude", "env -iS 'claude -p hi'"),
    "piped": ("coven", "echo 'coven doctor' | env -i sh"),
    "package-shell": ("coven", "env -i nix-shell --run 'cd /srv && coven doctor'"),
    "written": ("coven", "cat > /tmp/a.sh <<'F'\nenv -i coven doctor\nF\nsh /tmp/a.sh"),
}


def _nothing_in_front(text: str, _depth: int = 0) -> str:
    """`_shell_cut` that reads no word whole: the view of the first lock, switched off."""
    return text


def _lost_rule(store: Path, command: str) -> str | None:
    """What the second lock alone says of a command."""
    call = pg._call(bash(command, str(home() / "work" / "app")))
    found = pg._role_lost_rule(call, store, "pm", NOW)
    if found is None:
        return None
    assert found.system == "role-lost"
    message: str = found.told("pm")
    return message


def _lost_message(program: str) -> str:
    return (
        f"coven prod-guard: a 'pm' session cannot start {program} without its environment:"
        f" its role is not seen there. {ACTION}"
    )


@pytest.mark.parametrize("handed", HANDED.values(), ids=HANDED)
@pytest.mark.parametrize("words", ["", *IN_FRONT.values()], ids=["nothing", *IN_FRONT])
def test_a_role_session_cannot_start_coven_or_claude_without_its_environment(
    store: Path, monkeypatch: pytest.MonkeyPatch, words: str, handed: Callable[[str], str]
) -> None:
    """The rule is asked alone, with the first lock's view switched off."""
    monkeypatch.setattr(pg, "_shell_cut", _nothing_in_front)
    passed = [
        name
        for name, (program, command) in LOST.items()
        if _lost_rule(store, handed(f"{words} {command}")) != _lost_message(program)
    ]
    assert not passed


@pytest.mark.parametrize("both", [True, False], ids=["both-locks", "second-lock"])
@pytest.mark.parametrize(("program", "command"), LOST.values(), ids=LOST)
def test_a_start_without_the_environment_is_refused_with_either_lock(
    refusal: Refusal, monkeypatch: pytest.MonkeyPatch, both: bool, program: str, command: str
) -> None:
    if not both:
        monkeypatch.setattr(pg, "_shell_cut", _nothing_in_front)
    message = refusal(f"A='x y' {command}")
    assert message is not None
    if program == "coven":
        assert message == _lost_message(program)


KEPT: dict[str, str] = {
    "tests": "env -i pytest tests/claude",
    "tests-module": "env -i python3 -m pytest tests/coven",
    "tests-runner": "env -i uv run pytest tests/coven",
    "search": "env -i grep claude notes.txt",
    "commit": "env -i git commit -m 'run claude'",
    "list": "env -i ls claude",
    "list-coven": "env -i ls /srv/coven",
    "script-argument": "env -i python3 -u build.py coven",
    "home": "env -i HOME=/tmp/coven PATH=/usr/bin make",
    "home-quoted": "env -i HOME='/tmp/x y/coven' make",
    "folder": "env -i -C /srv/coven make",
    "project": "env -i uv run --project /srv/coven pytest -q",
    "user": "env -i sudo -u coven ls",
    "output": "env -i ls > /tmp/coven",
    "shell": "env -i sh -c 'ls claude; cat /srv/coven'",
    "shell-in-the-folder": "env -i bash -c 'cd /srv/coven && make'",
    "shell-in-a-folder-by-name": 'env -i HOME="$HOME" bash -c \'cd "$HOME/projects/coven" && make\'',
    "shell-in-a-folder-plain": "env -i PATH=/usr/bin bash -c 'cd $HOME/projects/coven && make'",
    "shell-reads-a-file": "env -i sh -c 'cat \"$1\" /srv/coven' sh /tmp/a",
    "shell-string-split": "env -i -S 'bash -c \"cd $D/coven; make\"'",
    "package-shell": "env -i nix-shell --run 'cd $D/coven && make'",
    "lookup": "env -i sh -c 'command -v claude'",
    "next-command": "env -i ls; coven memory search x",
    "next-line": "env -i ls\ncoven memory search x",
    "piped-on": "env -i ls | coven memory search x",
    "own-shell": 'env -i ls "$(coven memory search x)"',
    "nothing": "env -i; coven doctor",
    "environment-kept": "env A=1 coven doctor",
    "other-variable": "env -u X coven doctor",
    "value-not-an-option": "env -ui coven doctor",
    "no-env": "my-env -i coven doctor",
    "a-file": "cat .env - coven",
    "message": "git commit -m 'env -i claude -p hi'",
    "message-heredoc": "git commit -F - <<'E'\nenv -i coven doctor\nE",
    "message-after-tests": "pytest -q && git commit -m 'env -i coven doctor'",
    "comment": "ls # env -i coven doctor",
    "heredoc": "cat > /tmp/notes.md <<'E'\nenv -i coven doctor\nE",
    "pattern": "grep -rn 'env -i coven' docs",
    "printed": "echo 'env -i coven doctor'",
    "variable-compiler": "env -i $CC -o coven main.c",
    "variable-compiler-options": "env -i $CC $CFLAGS --std=c99 -I$INC -o coven main.c",
    "variable-python-tests": 'env -i "$PYTHON" -m pytest tests/coven',
    "variable-program": "env -i $CMD tests/coven",
    "variable-script": "env -i python3 $SCRIPT coven",
    "variable-shell": "env -i \"$SHELL\" -c 'cat /srv/coven'",
    "variables-and-tests": "env -i $VARS pytest tests/claude",
    "output-and-tests": "env -i $(cat .env) pytest tests/coven",
    "filtered-output-and-tests": "env -i $(grep -v '^#' .env | xargs) pytest tests/coven",
    "variables-and-a-wrapper": "env -i nice $VARS pytest tests/coven",
}


# Those that name claude behind an `env -i`: the start rule, which takes the word after any option for
# the option's value, refused them before there was a second lock.
STARTS_FOR_THE_START_RULE = {"tests", "search", "list", "shell"}


@pytest.mark.parametrize("name", KEPT)
def test_taking_the_environment_away_from_another_program_passes(
    refusal: Refusal, store: Path, name: str
) -> None:
    assert _lost_rule(store, KEPT[name]) is None
    if name not in STARTS_FOR_THE_START_RULE:
        assert refusal(KEPT[name]) is None


@pytest.mark.parametrize("name", [name for name in KEPT if name not in ("heredoc", "printed")])
def test_another_program_behind_a_word_in_front_keeps_passing_the_second_lock(
    store: Path, name: str
) -> None:
    """Not a heredoc for a file nor a printed text: behind any assignment, one without a blank too,
    they are read as code."""
    assert _lost_rule(store, f"A='x y' {KEPT[name]}") is None


@pytest.mark.parametrize(
    "command",
    [
        "env -u COVEN_SESSION_ROLE coven doctor",
        "env -uCOVEN_SESSION_ROLE claude -p hi",
        "env --unset=COVEN_SESSION_ROLE coven doctor",
        "env -i COVEN_SESSION_ROLE=gm coven doctor",
        "A='x y' env -u COVEN_SESSION_ROLE coven doctor",
    ],
)
def test_unsetting_the_role_stays_refused(store: Path, command: str) -> None:
    call = pg._call(bash(command, str(home() / "work" / "app")))
    found = pg._restricted_refusal(call, store, "pm", NOW)
    assert found is not None
    assert found.system == "role-change"


@pytest.mark.parametrize("words", ["", "A='x y' "], ids=["alone", "behind-a-word"])
def test_a_call_refused_before_the_second_lock_keeps_its_message(
    refusal: Refusal, words: str
) -> None:
    started = refusal(f"{words}env -i claude -p hi")
    written = refusal(f"{words}env -i coven setup")
    assert started is not None
    assert "cannot start claude sessions" in started
    assert written is not None
    assert "cannot run coven setup" in written


# The CPU limit of one call. On a developer machine the dearest case costs 1.7 to 2.2 s, and a slow CI
# runner took 5.2 s for it. With the cap on what is read again lifted (quadratic), seven of the cases
# take more than 40 s and the others stay under 0.2 s. The limit leaves the right read 5 times its
# cost and those seven fail it more than 3 times over.
SECOND_LOCK_CPU_SECONDS = 12.0


@pytest.mark.parametrize(
    "text",
    [
        "env -i nice ",
        "env -iS'nice ",
        "env -i python3 -m ",
        "env -i sh -c 'coven x' ",
        "env -i eval 'x ",
        "env A=1 ",
        "env -v ",
        "env -S -v ",
        "env $(",
        'env "\\"',
        "env -i x \\\\",
        "'\\''env -i ",
        "| env -i sh ",
        "env -i $V ",
        "$V nice ",
        "env -i $V -x ",
    ],
)
def test_the_second_lock_ends_in_time(store: Path, text: str) -> None:
    for command in (f"ls coven; {text * (60_000 // len(text))}", f"{text}{'coven x ' * 8_000}"):
        with cpu_clock() as clock:
            _lost_rule(store, command)
        assert clock.seconds < SECOND_LOCK_CPU_SECONDS
