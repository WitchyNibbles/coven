"""The production guard and the words a shell may read another way than the guard does: a parenthesis
in or beside a word, a process number, a `~name`. Every command is only a text the guard judges, in
this process, on a made-up home: none is run."""

import re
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
        ('echo "$$(ls)"; pwd', {"pwd"}),
        ('echo "$${x" $$ /tmp/x.$$; pwd', {"pwd"}),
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


@pytest.mark.parametrize("follower", ["(ls)", "{x}", "'x'", '"x"', "[1]"])
def test_live_code_does_not_follow_a_process_number_the_shells_read_apart(follower: str) -> None:
    assert not pg._LiveCode(f"echo $${follower}; pwd").starts()
    assert not pg._LiveCode(f"pwd; echo $$$${follower}").starts()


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


# Outside quotes bash reads `$$` whole, and zsh a `$` and then what the second one starts, so a word
# ends in another place for each. CMD is run by the shell named, and a part of a word or a comment for
# the other one (a syntax error, for bash and a parenthesis).
READ_APART = {
    "zsh-quote": "echo $$'\\''; CMD #'",
    "zsh-quote-lines": "echo $$'\\''\nCMD\n#'",
    "zsh-quote-in-a-word": "echo a$$'\\''; CMD #'",
    "zsh-quote-two-numbers": "echo $$$$'\\''; CMD #'",
    "zsh-quote-continued": "echo $$\\\n'\\''; CMD #'",
    "zsh-quote-split": "echo $\\\n$'\\''; CMD #'",
    "zsh-parenthesis": "echo $$(CMD)",
    "zsh-parenthesis-after": "echo $$(echo ')'); CMD",
    "zsh-brace": "echo $${x: #}; CMD",
    "zsh-brace-continued": "echo $$\\\n{x: #}; CMD",
    "zsh-brace-split": "echo $\\\n${x: #}; CMD",
    "zsh-bracket": "echo $$[ #]; CMD",
    "zsh-bracket-quote": "echo $$[ ' ]; CMD #'",
    "bash-quote": "echo $$'\\'; CMD; echo \"'\" #\"",
    "bash-quote-split": "echo $\\\n$'\\'; CMD; echo \"'\" #\"",
    "bash-brace": "echo $${x; CMD; echo }",
    "bash-brace-two-numbers": "echo $$$${x; CMD; echo }",
    "bash-brace-split": "echo $\\\n${x; CMD; echo }",
    "bash-bracket": "echo $$[ ; CMD ; echo ]",
    "bash-parenthesis-split-in-quotes": 'echo "$\\\n$("\nCMD\necho ")"',
    "bash-brace-split-in-quotes": 'echo "$\\\n${"\nCMD\necho "}"',
    "both-double-quotes": 'echo $$"a"; CMD',
}
PROTECTED = {
    "deny_secrets": ["cat .env", "cat ~/.ssh/id_rsa"],
    "pm_permissions": ["git push -f", "git push origin main", "gh pr merge 1"],
    "prod_guard": [
        "rm -rf ~/.claude/skills",
        "rm -rf ~/.cl${X}aude",
        "D=~/.claude; rm -rf $D",
        "coven setup",
        "mytool --out /proc/`pgrep -n x`/cwd/notes.md",
    ],
    "opencode_server_guard": ["opencode serve", "pkill opencode"],
}


@pytest.mark.parametrize("form", READ_APART.values(), ids=READ_APART)
@pytest.mark.parametrize("guard", GUARDS)
def test_a_command_that_one_shell_runs_after_a_process_number_is_refused(
    runners: dict[str, Runner], context: Context, guard: str, form: str
) -> None:
    allowed = [
        command
        for command in PROTECTED[guard]
        if runners[guard](command, context.cwd).verdict == R
        if runners[guard](form.replace("CMD", command), context.cwd).verdict != R
    ]
    assert not allowed


@pytest.mark.parametrize("guard", GUARDS)
def test_each_protected_command_is_refused_on_its_own(
    runners: dict[str, Runner], context: Context, guard: str
) -> None:
    """The test above says something only of a command that is refused by itself."""
    assert [runners[guard](command, context.cwd).verdict for command in PROTECTED[guard]] == [
        R for _ in PROTECTED[guard]
    ]


# The old arithmetic, `$[..]`: up to its `]` the shell reads quotes and a `#` another way than in a
# word. CMD stands where a reader that takes the `$` for a plain one sees a comment or quoted text.
OLD_ARITHMETIC = {
    "comment": "echo $[ #]; CMD",
    "quote": "echo $[ ' ]; CMD #'",
    "in-a-word": "echo a$[ #]; CMD",
    "after-a-process-number": "echo $$$[ #]; CMD",
    "in-quotes": 'echo "$[ " ]"; CMD #"',
    "in-an-expansion": 'echo "${x:-$[ " ]}"; CMD #"',
}
# A `$` cut by a backslash and a line end from what it starts: the shell joins the lines first.
CUT_EXPANSION = {
    "parenthesis-in-quotes": 'echo "$\\\n(CMD)"',
    "parenthesis-in-quotes-two-cuts": 'echo "$\\\n\\\n(CMD)"',
    "parenthesis-after-a-process-number": 'echo "$$$\\\n(CMD)"',
    "brace": "echo $\\\n{x: #}; CMD",
    "brace-in-quotes": 'echo "$\\\n{x: " }"; CMD #"',
    "bracket": "echo $\\\n[ #]; CMD",
    "bracket-in-quotes": 'echo "$\\\n[ " ]"; CMD #"',
    "quote": "echo $\\\n'\\''; CMD #'",
    "quote-two-cuts": "echo $\\\n\\\n'\\''; CMD #'",
    # Between the two parentheses of `$((`: in arithmetic a single quote is plain text.
    "arithmetic": "echo $(\\\n( ' )); CMD #' ))",
    "arithmetic-in-quotes": 'echo "$(\\\n( \' ))"; CMD #\' ))"',
    # Cut only once the backticks undo their own backslashes.
    "in-backticks": 'echo `echo "\\$\\\\\n(CMD)"`',
    # The first line end is in a comment, where the shell joins nothing.
    "after-a-comment": '# a \\\necho "$\\\n(CMD)"',
}
# A `<<` cut in two: joined, the lone quote is in a heredoc body and opens nothing.
CUT_HEREDOC = {
    "quoted-delimiter": "cat <\\\n<'E'\n'\nE\nCMD\n#'",
    "plain-delimiter": "cat <\\\n<E\n'\nE\nCMD\n#'",
    "two-cuts": "cat <\\\n\\\n<E\n'\nE\nCMD\n#'",
    "strip-tabs": "cat <\\\n<\\\n-E\n'\n\tE\nCMD\n#'",
    "strip-tabs-last-cut": "cat <<\\\n-E\n\tE\nCMD\n-E",
    "here-string": "cat <\\\n<<E\nCMD\nE",
}
# The same after a comment line that ends in a backslash, where the shell joins nothing: so neither
# the text as written nor the text with every cut line joined is what the shell reads.
CUT_HEREDOC_AFTER_A_COMMENT = {name: f"# a \\\n{form}" for name, form in CUT_HEREDOC.items()}


@pytest.mark.parametrize(
    "forms",
    [OLD_ARITHMETIC, CUT_EXPANSION, CUT_HEREDOC, CUT_HEREDOC_AFTER_A_COMMENT],
    ids=["arithmetic", "cut-expansion", "cut-heredoc", "cut-heredoc-after-a-comment"],
)
def test_a_form_the_shell_reads_another_way_hides_no_refused_command(
    runners: dict[str, Runner], context: Context, forms: dict[str, str]
) -> None:
    guard = "pm_permissions"
    refused = [entry for entry in ENTRIES if entry.verdict(guard) == R]
    assert refused
    allowed = [
        (name, entry.id)
        for name, form in forms.items()
        for entry in refused
        if runners[guard](form.replace("CMD", context.fill(entry.command)), context.cwd).verdict
        != R
    ]
    assert not allowed, f"{len(allowed)} lost: {allowed}"


# Behind these the push check follows nothing, so it looks for a git or gh word in the whole text.
UNFOLLOWED = {
    **CUT_EXPANSION,
    **CUT_HEREDOC,
    "double-quote": 'echo $\\\n"a"; CMD',
    "process-substitution": "cat <\\\n(CMD)",
    "old-arithmetic": "echo $[1]; CMD",
}
GUARDED_WORD = re.compile(r"\b(g|pu|mer|send-)(it|h|sh|ge|pack)\b")
# What stands before the form, the command in its place in it, and what cuts its words. Backticks undo
# one of two backslashes, and then the inner shell joins. In a comment the shell joins nothing.
CUT_WORDS = {
    "alone": ("", "CMD", "\\\n"),
    "after-a-comment": ("# a \\\n", "CMD", "\\\n"),
    "after-a-comment-with-no-space": ("", "# a\\\nCMD", "\\\n"),
    "in-backticks": ("", "`CMD`", "\\\\\n"),
}


@pytest.mark.parametrize(("before", "place", "cut"), CUT_WORDS.values(), ids=CUT_WORDS)
def test_a_guarded_word_cut_over_two_lines_is_found_in_text_that_is_not_followed(
    runners: dict[str, Runner], context: Context, before: str, place: str, cut: str
) -> None:
    guard = "pm_permissions"
    refused = [entry for entry in ENTRIES if entry.verdict(guard) == R]
    assert refused
    allowed = []
    for entry in refused:
        words = GUARDED_WORD.sub(lambda word: cut.join(word.groups()), context.fill(entry.command))
        command = place.replace("CMD", words)
        allowed += [
            (name, entry.id)
            for name, form in UNFOLLOWED.items()
            if runners[guard](before + form.replace("CMD", command), context.cwd).verdict != R
        ]
    assert not allowed, f"{len(allowed)} lost: {allowed}"


# An unquoted heredoc that a shell reads: the outer shell takes one level of backslashes from the body.
FED_TO_A_SHELL = {
    "shell": "sh <<EOT\nCMD\nEOT",
    "strip-tabs": "bash -s <<-EOT\n\tCMD\nEOT",
    "group": "{ sh; } <<EOT\nCMD\nEOT",
    "compound": "if true; then sh; fi <<EOT\nCMD\nEOT",
    "in-a-quoted-heredoc": "sh <<'OUT'\nsh <<EOT\nCMD\nEOT\nOUT",
}


@pytest.mark.parametrize(
    "split", ["\\\\\n", "\\\\\\\n", "\\\\"], ids=["two-and-a-cut", "three-and-a-cut", "two"]
)
def test_a_guarded_word_split_by_backslashes_in_a_script_for_a_shell_is_found(
    runners: dict[str, Runner], context: Context, split: str
) -> None:
    guard = "pm_permissions"
    refused = [entry for entry in ENTRIES if entry.verdict(guard) == R]
    assert refused
    allowed = []
    for entry in refused:
        command = GUARDED_WORD.sub(
            lambda word: split.join(word.groups()), context.fill(entry.command)
        )
        allowed += [
            (name, entry.id)
            for name, form in FED_TO_A_SHELL.items()
            if runners[guard](form.replace("CMD", command), context.cwd).verdict != R
        ]
    assert not allowed, f"{len(allowed)} lost: {allowed}"


def test_a_process_number_is_written_out_only_where_the_shell_reads_one() -> None:
    texts = {
        "a $$(b) $${c}": ["a $$(b) $${c}", "a 00(b) 00{c}"],
        "$$$$(b)": ["$$$$(b)", "$$00(b)"],
        "$$$(b) \\$$(b) $$ (b) $(b) ${c}": ["$$$(b) \\$$(b) $$ (b) $(b) ${c}"],
        "\\\\$$(b)": ["\\\\$$(b)", "\\\\00(b)"],
        "$\\\n$(b) $$\\\n{c}": ["$\\\n$(b) $$\\\n{c}", "0000(b) 00\\\n{c}"],
    }
    assert {text: pg._number_readings(text) for text in texts} == texts
