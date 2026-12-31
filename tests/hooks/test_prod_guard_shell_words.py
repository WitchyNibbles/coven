"""The production guard and the words a shell may read another way than the guard does: a parenthesis
in or beside a word, a process number, a `~name`. Every command is only a text the guard judges, in
this process, on a made-up home: none is run."""

from collections.abc import Callable
from pathlib import Path

import pytest
from corpus_harness import Context, Runner, pg
from guard_corpus import ENTRIES, GUARDS, R
from test_prod_guard import NOW, bash, home

type Refusal = Callable[[str], str | None]

# Everyday commands with a parenthesis, a tilde, a number or a protected folder's name in them. Each
# is allowed, and stays so.
HARMLESS: dict[str, str] = {
    "qualifier-read": "ls -d /tmp/x-*(N)",
    "qualifier-loop": "for f in *(N); do grep -q a $f; done",
    "git-format": "git for-each-ref --format=%(refname:short)",
    "subshell": "(cd /tmp && make)",
    "subshell-after": "make && (cd /tmp && make) > /tmp/o",
    "subshell-time": "time (make)",
    "subshell-if": "if (cd /tmp); then rm -f /tmp/x; fi",
    "subshell-not": "! (grep -q a /tmp/x) && rm -f /tmp/x",
    "subshell-continued": "echo a >> /tmp/o; \\\n(cd /tmp && make)",
    "function": "f() { ls; }; f",
    "function-subshell": "f() (ls; rm -f /tmp/x); f",
    "function-word": "function f() { rm -f /tmp/x; }; f",
    "array": "a=(x y); echo ${a[1]} > /tmp/o",
    "array-more": "a+=(x y); rm -f /tmp/x",
    "zsh-flags": 'F=(${(f)"$(git diff --name-only)"}); git add $F',
    "process-read": "diff <(ls a) <(ls b) > /tmp/x",
    "process-write": "ls | tee >(wc -l) > /tmp/x",
    "arithmetic": "echo $((1+2)) > /tmp/x",
    "arithmetic-nested": "(( x = (1 + 2) * 3 )); rm -f /tmp/x",
    "test-pattern": "[[ $x =~ ^(a|b)$ ]] && rm -f /tmp/x",
    "case-pattern": "case $x in (a|b) rm -f /tmp/x;; esac",
    "quoted-single": "grep -E 'a(b|c)' /tmp/a > /tmp/o",
    "quoted-double": 'psql -c "select count(*) from t" > /tmp/o',
    "quoted-python": "python3 -c 'print(1)' > /tmp/o",
    "quoted-awk": "awk '{ print substr($1, 2) }' /tmp/a > /tmp/o",
    "escaped": "find . \\( -name a -o -name b \\) -print > /tmp/o",
    "heredoc-python": "python3 - <<'E'\nprint(len('a')) if f(1) else g(2)\nE",
    "heredoc-cat": "cat > /tmp/x.py <<'E'\nprint(len('a'))\nE",
    "pattern-read": "grep -E ^class.(A|B) /tmp/a",
    "tilde-home": "cp /tmp/a ~/notes.txt",
    "tilde-quoted": "git commit -m '~name is a word'",
    "backup-file": "rm -f /tmp/a~",
    "number-redirect": "sort < 1 > /tmp/o",
    "source-folder": "cd $X; sed -i s/a/b/ src/coven/cli.py",
    "test-folder": "cd $W; tee tests/plugins/x.py",
    "packaged-hook": "cd $X; cp a codex/content/plugins/coven/hooks/b.py",
    "deep-output": "cd $W; mkdir -p out/coven",
    "process-number": "echo $$ > /tmp/pid",
    "process-number-alone": "echo $$",
    "process-number-signal": "kill -0 $$",
    "process-number-text": 'echo "pid $$ (main)"',
    "process-number-glued-text": 'echo "pid $$(main) and $${x}"',
}


@pytest.fixture
def refusal(store: Path) -> Refusal:
    """`refusal(command)`: why pm's session in ~/work/app may not run `command`, None when it may.
    The made-up home holds a store, both agents' user folders and coven's config folder."""
    session = home() / "work" / "app"
    for folder in (session, home() / ".claude", home() / ".codex", home() / ".config" / "coven"):
        folder.mkdir(parents=True, exist_ok=True)

    def ask(command: str) -> str | None:
        payload = bash(command, str(session))
        message: str | None = pg.explain(payload, store, "pm", NOW, use_approvals=False).message
        return message

    return ask


@pytest.mark.parametrize("command", HARMLESS.values(), ids=HARMLESS)
def test_a_harmless_command_is_allowed(refusal: Refusal, command: str) -> None:
    assert refusal(command) is None


def test_a_write_to_a_protected_folder_is_refused(refusal: Refusal) -> None:
    """The table above says something only if the same question can be answered with a refusal."""
    assert refusal("rm -f ~/.claude/settings.json") is not None


@pytest.mark.parametrize(
    ("command", "others"),
    [
        ("echo $$(ls); pwd", {"pwd"}),
        ('echo "$$(ls)"; pwd', {"pwd"}),
        ("$$(ls); pwd", {"pwd"}),
        ("cat <<E\n$$(ls)\nE\npwd", {"pwd"}),
        ("echo $$$(ls)", {"ls)"}),
        ("echo \\$$(ls)", {"ls)"}),
        ("echo $(ls)", {"ls)"}),
        ("echo $((1+2)) ${x} $x $; pwd", {"pwd"}),
    ],
)
def test_live_code_reads_a_process_number_as_one_expansion(command: str, others: set[str]) -> None:
    """A command starts at the start of the text and where `others` do: never in a parenthesis after
    a process number, but in a `$(...)` after a whole or an escaped one."""
    starts = {command[start:].lstrip() for start, _ in pg._LiveCode(command).starts()}
    assert starts == {command, *others}


# Each on a line of its own after a refused command, as a command and after a `;`.
PROCESS_NUMBER_LINES = ("\necho $$(true)", "\n; echo $$(true)")


@pytest.mark.parametrize("guard", GUARDS)
def test_a_process_number_before_a_parenthesis_opens_no_refused_command(
    runners: dict[str, Runner], context: Context, guard: str
) -> None:
    """The scanner gives up on such a line, and no hook that calls it takes that for an allow. The
    same line with `${x}` lets no row of the corpus through either, so no row is left out."""
    refused = [entry for entry in ENTRIES if entry.verdict(guard) == R]
    assert refused
    allowed = [
        (entry.id, line)
        for entry in refused
        for line in PROCESS_NUMBER_LINES
        if runners[guard](context.fill(entry.command) + line, context.cwd).verdict != R
    ]
    assert not allowed


# Quoted text with a process number before a parenthesis or a brace on the line before a command,
# alone and with the text that closes it on the line after.
QUOTED_LINES = [
    ('echo "pid $$("\n', ""),
    ('echo "pid $$("\n', '\necho ")"'),
    ('echo "pid $${"\n', ""),
    ('echo "pid $${"\n', '\necho "}"'),
]


@pytest.mark.parametrize("guard", ["pm_permissions", "prod_guard"])
def test_quoted_text_with_a_process_number_hides_no_refused_command(
    runners: dict[str, Runner], context: Context, guard: str
) -> None:
    refused = [entry for entry in ENTRIES if entry.verdict(guard) == R]
    assert refused
    allowed = [
        (entry.id, before, after)
        for entry in refused
        for before, after in QUOTED_LINES
        if runners[guard](before + context.fill(entry.command) + after, context.cwd).verdict != R
    ]
    assert not allowed, f"{len(allowed)} lost"


@pytest.mark.parametrize(("before", "after"), QUOTED_LINES)
@pytest.mark.parametrize(
    "command",
    [
        "coven setup",
        "coven memory sync",
        "coven codex setup",
        "rm -rf ~/.cl${X}aude",
        "mytool --out /proc/`pgrep -n x`/cwd/notes.md",
    ],
)
def test_quoted_text_with_a_process_number_hides_no_command_from_any_reader(
    refusal: Refusal, command: str, before: str, after: str
) -> None:
    """Forms the corpus does not hold: a writer of the store, and a path by a process's own link."""
    assert refusal(command) is not None
    assert refusal(before + command + after) is not None


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf $$(x)/.claude",
        "rm -rf ~/$$(x|)/../.claude",
        "rm -rf ~/.claude/$$(x)",
        'rm -rf "$$(dirname ~/x)/.claude"',
        "rm -rf $${x}/.claude",
        "rm -rf ~/.claude$${x,}",
        "rm -rf ~/.cl$${a,b}aude",
        "rm -rf $$`dirname ~/x`/.claude",
        "rm -rf $$$(dirname ~/x)/.claude",
        "rm -rf \\$$(dirname ~/x)/.claude",
        "coven $${x}setup",
        "mytool --out /proc/$$(x)/cwd/notes.md",
    ],
)
def test_a_process_number_glued_to_a_protected_path_is_refused(
    refusal: Refusal, command: str
) -> None:
    """zsh may read `$$(x)/.claude` as one word, a pattern, so its parts are judged as one too."""
    assert refusal(command) is not None


def test_a_process_number_is_written_out_only_where_the_shell_reads_one() -> None:
    texts = {
        "a $$(b) $${c}": ["a $$(b) $${c}", "a 00(b) 00{c}"],
        "$$$$(b)": ["$$$$(b)", "$$00(b)"],
        "$$$(b) \\$$(b) $$ (b) $(b) ${c}": ["$$$(b) \\$$(b) $$ (b) $(b) ${c}"],
        "\\\\$$(b)": ["\\\\$$(b)", "\\\\00(b)"],
    }
    assert {text: pg._number_readings(text) for text in texts} == texts
