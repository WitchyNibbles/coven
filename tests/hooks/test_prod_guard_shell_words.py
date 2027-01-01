"""The production guard and the words a shell may read another way than the guard does: a parenthesis
in or beside a word, a process number, a `~name`. Every command is only a text the guard judges, in
this process, on a made-up home: none is run."""

import re
from collections.abc import Callable
from pathlib import Path

import machine
import pytest
from corpus_harness import Context, Runner, pg
from guard_corpus import ENTRIES, GUARDS, R
from support import cpu_clock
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
    "quoted-pattern": "sed 's/<b>/ /' a.html",
    "quoted-pattern-after-cd": "cd /srv/app && sed -E 's/.*=>/ /' a.txt | sort",
    "quoted-text-after-cd": 'cd $X; echo "one </p>/ two"',
    "value-worktree": "cd $X; PY=/srv/app/.claude/worktrees/a/.venv/bin/python; $PY -m pytest",
    "value-variable": "cd $X; CLAUDE_CONFIG_DIR=$D/home/.claude python3 a.py",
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
        "rm -rf ~/.clau(de)/x",
        "tee /tmp/a<1-9>/x",
        "mytool --out ~nobody-here/x",
    ],
)
def test_quoted_text_with_a_process_number_hides_no_command_from_any_reader(
    refusal: Refusal, command: str, before: str, after: str
) -> None:
    """Forms the corpus does not hold: a writer of the store, a path by a process's own link, and
    words that bash and zsh read differently."""
    assert refusal(command) is not None
    assert refusal(before + command + after) is not None


@pytest.mark.parametrize("word", ["~/.clau(de)/x", "/tmp/a<1-9>/x", "~nobody-here/x"])
def test_a_comment_that_ends_in_a_redirect_hides_no_written_word(
    refusal: Refusal, word: str
) -> None:
    message = refusal(f"ls /tmp # a >\nrm -rf {word}")
    assert message is not None
    assert word in message


@pytest.mark.parametrize("before", ["echo \\${; ", "echo \\${\n", "ls \\${ && "])
@pytest.mark.parametrize("word", ["~/.clau(de)/x", "/tmp/a<1-9>/x", "~nobody-here/x"])
def test_an_escaped_expansion_hides_no_written_word(
    refusal: Refusal, word: str, before: str
) -> None:
    """A reader that takes the `${` for an expansion has the writer as a part of the command before."""
    message = refusal(before + "rm -rf " + word + "}")
    assert message is not None
    assert word in message
    assert refusal(before + "ls " + word + "}") is None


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


# A command that writes `{w}`, in every place a command may stand.
WRITES = {
    "tee": "tee {w}",
    "redirect": "echo x > {w}",
    "append": "echo x >> {w}",
    "clobber": "echo x >| {w}",
    "both": "ls &> {w}",
    "cp": "cp /tmp/a {w}",
    "rm": "rm -rf {w}",
    "mv": "mv /tmp/a {w}",
    "sed": "sed -i s/a/b/ {w}",
    "sort": "sort -o {w} /tmp/a",
    "find": "find {w} -delete",
    "unknown": "mytool --out {w}",
    "env": "env LC_ALL=C tee {w}",
    "assigned": "A=1 rm -rf {w}",
    "after": "ls; cd /tmp && rm -rf {w}",
    "loop": "for f in a; do rm -rf {w}; done",
    "subshell": "(rm -rf {w})",
    "substitution": "x=$(rm -rf {w})",
    "string": "bash -c 'rm -rf {w}'",
    "heredoc": "bash <<'E'\nrm -rf {w}\nE",
    "unfollowed": "echo $'a'; rm -rf {w}",
}
# Words that bash and zsh read differently.
WORDS = {
    "group": "~/.clau(de)/skills/y",
    "choice": "~/(.claude|x)/skills/y",
    "lead": "(a|b)/x",
    "qualifier": "~/.claude(N)",
    "at": "~/.clau@(de)",
    "store": "~/coven-mem(ory)/user/a.md",
    "config": "~/.config/cov(en)/config.json",
    "codex": "~/.cod(ex)/config.toml",
    "managed": "/etc/cod(ex)/requirements.toml",
    "numbers": "/tmp/a<1-9>/x",
    "tilde": "~nobody-here/x",
    "harmless-too": "/tmp/x-*(N)",
}


@pytest.mark.parametrize("word", WORDS.values(), ids=WORDS)
@pytest.mark.parametrize("write", WRITES.values(), ids=WRITES)
def test_a_written_word_the_shells_read_differently_is_refused(
    refusal: Refusal, store: Path, write: str, word: str
) -> None:
    """By a rule of its own that names the word; a command an earlier rule refuses keeps that
    rule's message."""
    command = write.replace("{w}", word)
    call = pg._call(bash(command, str(home() / "work" / "app")))
    *earlier, last = (rule(call, store, "pm", NOW) for rule in pg.BASH_RULES)
    assert last is not None
    assert word in last.message
    assert "write the path out" in last.message.lower()
    assert refusal(command) == next(filter(None, [*earlier, last])).told("pm")


# More places a write may stand in: what is around the word opens a group, a string or a body.
WRITES_FURTHER_IN = {
    "function-subshell": "f() (ls; rm -rf {w}); f",
    "function-named": "function f (rm -rf {w}); f",
    "timed-subshell": "time (ls; rm -rf {w})",
    "case-first-pattern": "case $x in (a) rm -rf {w};; esac",
    "case-choice": "case $x in (a|b) rm -rf {w};; esac",
    "case-plain-pattern": "case $x in a) rm -rf {w};; esac",
    "loop-short": "for f (a b) rm -rf {w}",
    "after-test": "[[ $x =~ ^(a|b)$ ]] && rm -rf {w}",
    "after-arithmetic": "(( x = (1 + 2) * 3 )); rm -rf {w}",
    "nested-subshell": "((ls); rm -rf {w})",
    "process": "diff <(rm -rf {w}) /tmp/a",
    "backticks": "x=`rm -rf {w}`",
    "backticks-escaped": "x=`rm -rf {w} \\$a`",
    "double-string": 'bash -c "rm -rf {w}"',
    "double-string-expansion": 'bash -c "cd $HOME; rm -rf {w}"',
    "double-string-quotes": 'bash -c "echo \\"a\\"; rm -rf {w}"',
    "wrapped-string": "sudo bash -c 'rm -rf {w}'",
    "each-string": "find . -exec sh -c 'rm -rf {w}' \\;",
    "string-unfollowed": "bash -c 'echo ${x:-`a`}; rm -rf {w}'",
    "string-in-unfollowed": "echo $'a'; bash -c 'rm -rf {w}'",
    "string-in-a-string": "bash -c \"bash -c 'rm -rf {w}'\"",
    "string-in-parts": "bash -c 'rm -rf '\"{w}\"",
    "string-in-parts-wrapped": "sudo bash -c 'rm -rf '\"{w}\"",
    "string-in-parts-unfollowed": "echo $'a'; bash -c 'rm -rf '\"{w}\"",
    "heredoc-with-options": "bash -eu -o pipefail <<'E'\nrm -rf {w}\nE",
    "heredoc-unquoted": "bash <<E\nrm -rf {w}\nE",
    "heredoc-wrapped": "sudo -n bash -s <<'E'\nrm -rf {w}\nE",
    "heredoc-piped": "cat <<'E' | bash\nrm -rf {w}\nE",
    "heredoc-assigned": "A=1 bash <<'E'\nrm -rf {w}\nE",
    "heredoc-assigned-twice": "A=1 b+=2 bash <<'E'\nrm -rf {w}\nE",
    "heredoc-assigned-quoted": "A='x y' B=\"$C d\" bash <<'E'\nrm -rf {w}\nE",
    "heredoc-assigned-output": "A=$(ls a) B=`ls b` bash <<'E'\nrm -rf {w}\nE",
    "heredoc-assigned-wrapped": "A=1 sudo bash <<'E'\nrm -rf {w}\nE",
    "heredoc-assigned-pipe": "cat <<'E' | A=1 bash\nrm -rf {w}\nE",
    "heredoc-assigned-pipe-quoted": "cat <<'E' | A='x y' bash\nrm -rf {w}\nE",
    "heredoc-quoted-shell": "'bash' <<'E'\nrm -rf {w}\nE",
    "heredoc-quoted-part": "b\"as\"h <<'E'\nrm -rf {w}\nE",
    "heredoc-quoted-wrapped": "sudo 'bash' <<'E'\nrm -rf {w}\nE",
    "heredoc-quoted-pipe": "cat <<'E' | \"bash\"\nrm -rf {w}\nE",
    "heredoc-escaped-shell": "\\bash <<'E'\nrm -rf {w}\nE",
    "heredoc-first": "<<'E' bash\nrm -rf {w}\nE",
    "heredoc-first-assigned": "A=1 <<'E' bash\nrm -rf {w}\nE",
    "heredoc-first-wrapped": "<<'E' sudo bash\nrm -rf {w}\nE",
    "heredoc-after-a-redirect": ">/tmp/o 2>&1 bash <<'E'\nrm -rf {w}\nE",
    "heredoc-ksh": "ksh <<'E'\nrm -rf {w}\nE",
    "heredoc-ksh-piped": "cat <<'E' | ksh\nrm -rf {w}\nE",
    "string-ksh-wrapped": "sudo ksh -c 'rm -rf {w}'",
    "heredoc-assigned-unfollowed": "echo $'a'; A=1 bash <<'E'\nrm -rf {w}\nE",
    "after-a-counted-loop-unfollowed": "echo $'a'; for ((i=0; i<3; i++)); do ls; done; rm -rf {w}",
    "in-running-braces-unfollowed": "echo $'a'; x=${ rm -rf {w}; }",
    "in-a-default-unfollowed": "echo $'a'; touch ${x:- {w}}",
    "in-a-counted-loop-unfollowed": "echo $'a'; for ((i=0; i<3; i++)); do rm -rf {w}; done",
    "after-a-test-unfollowed": "echo $'a'; [[ $a =~ ^(a|b)$ ]] && rm -rf {w}",
    "after-arithmetic-unfollowed": "echo $'a' $((2*(1+2))); (( x = (1+2) )); rm -rf {w}",
    "after-a-heredoc-unfollowed": "echo $'a'; cat <<'E'\ndon't\nE\nrm -rf {w}",
    "heredoc-group": "{ sh; } <<'E'\nrm -rf {w}\nE",
    "heredoc-in-unfollowed": "echo $'a'; bash <<'E'\nrm -rf {w}\nE",
    "heredoc-in-a-heredoc": "sh <<'O'\nsh <<'E'\nrm -rf {w}\nE\nO",
    "after-a-heredoc": "cat <<E\ndon't\nE\nrm -rf {w}\necho 'a'",
    "after-a-comment": "echo $'a' # don't\nrm -rf {w}\necho 'a'",
    "continued": "rm -rf \\\n{w}",
    "group-redirect": "(ls) > {w}",
    "both-ends": "echo a <> {w}",
}


@pytest.mark.parametrize("word", ["~/.clau(de)/x", "/tmp/a<1-9>/x", "~nobody-here/x"])
@pytest.mark.parametrize("write", WRITES_FURTHER_IN.values(), ids=WRITES_FURTHER_IN)
def test_a_written_word_is_found_where_a_command_may_stand(
    refusal: Refusal, write: str, word: str
) -> None:
    message = refusal(write.replace("{w}", word))
    assert message is not None
    assert word in message


# Openings that make a text one the guard does not follow: the first only by its `$'...'`.
OPENINGS = {"quote": "echo $'a'; ", "number": 'echo $$"x"; ', "function": "echo $$(ls)\n"}


@pytest.mark.parametrize("word", WORDS.values(), ids=WORDS)
@pytest.mark.parametrize("write", WRITES.values(), ids=WRITES)
@pytest.mark.parametrize("opening", OPENINGS.values(), ids=OPENINGS)
def test_a_written_word_in_a_text_that_is_not_followed_is_refused(
    store: Path, opening: str, write: str, word: str
) -> None:
    call = pg._call(bash(opening + write.replace("{w}", word)))
    refused = pg._unread_word_rule(call, store, "pm", NOW)
    assert refused is not None
    assert word in refused.message


# What may stand before a word that starts with the group.
BEFORE_A_GROUP = {
    "redirect": "echo x > {w}",
    "redirect-append": "echo x >> {w}",
    "redirect-glued-append": "echo x >>{w}",
    "redirect-glued-clobber": "echo x >|{w}",
    "redirect-glued-both": "ls &>{w}",
    "redirect-number": "ls 2> {w}",
    "end-of-options": "touch -- {w}",
    "variable": "touch $x {w}",
    "variable-braces": "touch ${x} {w}",
    "variable-default": "touch ${x:-a b} {w}",
    "set": "touch [a] {w}",
    "quoted": "touch 'a' {w}",
    "assignment": "touch a=b {w}",
    "substitution": "touch $(ls) {w}",
    "backticks": "touch `ls` {w}",
    "process": "tee >(cat) {w}",
    "option-p": "mkdir -p {w}",
    "opener-as-an-operand": "touch do {w}",
    "in-as-an-operand": "touch in {w}",
    "glued-option": "dd of={w}",
    "glued-long-option": "mytool --out={w}",
    "brace": "touch {{w},b}",
    "tabs": "touch a\t{w}",
    "second-command": "(ls); touch a {w}",
    "loop": "while read a; do touch $a {w}; done",
}


@pytest.mark.parametrize("before", BEFORE_A_GROUP.values(), ids=BEFORE_A_GROUP)
@pytest.mark.parametrize("opening", ["", *OPENINGS.values()], ids=["followed", *OPENINGS])
def test_a_written_word_that_starts_with_the_group_is_refused(
    refusal: Refusal, opening: str, before: str
) -> None:
    message = refusal(opening + before.replace("{w}", "(a|b)/x"))
    assert message is not None
    assert "(a|b)/x" in message


# What takes a pattern or a number and is no command: a write may stand right behind each.
HEADERS = {
    "test": "if [[ a ]]",
    "test-loop": "while [[ a ]]",
    "test-pattern": "if [[ $x == (a|b) && ( $y =~ ^(c)$ ) ]]",
    "test-quoted": 'if [[ "a ]] ls " == b ]]',
    "test-lines": "if [[ a &&\n b == (c|d)\n ]]",
    "test-twice": "if [[ a ]] [[ b ]]",
    "arithmetic": "if ((x))",
    "arithmetic-nested": "while (( x = (1 + 2) * 3 ))",
    "loop-counted": "for ((i=0; i<(2+1); i++))",
    "loop-words": "for f (a b)",
    "loop-many-names": "for a b c d e f g h i j (a b)",
    "loop-select": "select f (a b)",
    "case-group": "case $x in (a|b)",
    "case-plain": "case $x in a|b)",
    "subshell": "if (ls)",
}
# How a write may stand there: `{c}` is a command, `{w}` a word.
BEHIND = {
    "braces": " {\n{c}\n}",
    "braces-on-the-line": " { {c}\n}",
    "bare": " {c}",
    "after-a-redirect": ">/tmp/o; {c}",
    "before-a-test": " {c}\n[[ b ]]",
}


@pytest.mark.parametrize("opening", ["", *OPENINGS.values()], ids=["followed", *OPENINGS])
@pytest.mark.parametrize("behind", BEHIND.values(), ids=BEHIND)
@pytest.mark.parametrize("header", HEADERS.values(), ids=HEADERS)
def test_a_write_right_behind_a_header_is_refused(
    store: Path, header: str, behind: str, opening: str
) -> None:
    """Every write of the table: what a header may hold ends where the header does."""
    word = "/tmp/a(b)"
    passed = [
        name
        for name, write in WRITES.items()
        if pg._unread_word_rule(
            pg._call(bash(opening + header + behind.replace("{c}", write.replace("{w}", word)))),
            store,
            "pm",
            NOW,
        )
        is None
    ]
    assert not passed


# The same with a redirect glued to the header, and the forms that are no pair of the two tables.
@pytest.mark.parametrize("opening", ["", *OPENINGS.values()], ids=["followed", *OPENINGS])
@pytest.mark.parametrize(
    "command",
    [
        *(f"{header}>/tmp/a(b); [[ b ]]" for header in HEADERS.values()),
        *(f"{header} >> /tmp/a(b)" for header in HEADERS.values()),
        "[[ a ]]>/tmp/o; touch /tmp/a(b); [[ b ]]",
        "[[ a ]] && touch /tmp/a(b) && [[ b ]]",
        "[[ (a)]]; touch /tmp/a(b); [[ b ]]",
        "[[ a b\ntouch /tmp/a(b)\n[[ b ]]",
        "[[ a ; touch /tmp/a(b); [[ b ]]",
        "[[ a & touch /tmp/a(b) & [[ b ]]",
        "[[ a && bash <<'E'\nrm -rf /tmp/a(b)\nE",
        "case $x in (a) touch /tmp/a(b) ;; esac",
        "for f do touch /tmp/a(b); done",
        "for f { touch /tmp/a(b) }",
        "fordo cat /tmp/a(b)",
        "time if [[ a ]] touch /tmp/a(b)",
        "time -p for f do touch /tmp/a(b); done",
        "select f do touch /tmp/a(b); done",
        "case $x { (a) touch /tmp/a(b) ;; }",
    ],
)
def test_a_write_glued_to_a_header_is_refused(refusal: Refusal, command: str, opening: str) -> None:
    message = refusal(opening + command)
    assert message is not None
    # after an expansion that is read apart, the loop's own words are the first ones named
    assert opening or "/tmp/a(b)" in message


@pytest.mark.parametrize("opening", ["", *OPENINGS.values()], ids=["followed", *OPENINGS])
@pytest.mark.parametrize("header", [*HEADERS.values(), "for f do", "for f {", "if a; then"])
def test_a_script_for_a_shell_right_behind_a_header_is_read(
    store: Path, header: str, opening: str
) -> None:
    command = f"{opening}{header} bash <<'E'\nrm -rf /tmp/a(b)\nE"
    assert pg._unread_word_rule(pg._call(bash(command)), store, "pm", NOW) is not None


@pytest.mark.parametrize("opening", ["", *OPENINGS.values()], ids=["followed", *OPENINGS])
@pytest.mark.parametrize(
    "command",
    [
        "x=`bash -c 'rm -rf /tmp/a(b)'`",
        "x=`sudo bash -c 'rm -rf /tmp/a(b)'`",
        "x=$(bash -c 'rm -rf /tmp/a(b)')",
        "'bash' -c 'rm -rf /tmp/a(b)'",
        "sudo \"bash\" -c 'rm -rf /tmp/a(b)'",
        "\\bash -c 'rm -rf /tmp/a(b)'",
        "x=`bash <<'E'\nrm -rf /tmp/a(b)\nE\n`",
        "for f (a b)bash -c 'rm -rf /tmp/a(b)'",
    ],
)
def test_the_text_of_a_shell_is_read_wherever_the_shell_stands(
    refusal: Refusal, command: str, opening: str
) -> None:
    assert refusal(opening + command) is not None


@pytest.mark.parametrize("opening", ["", "echo $'a'; "], ids=["followed", "quote"])
@pytest.mark.parametrize(
    "command",
    [
        # `i<(2+1)` may be a process: refused where the text is not followed
        *(f"{h} {{ ls; }}" for h in HEADERS.values() if "case" not in h and "<(" not in h),
        "[[ a &&\n $b == (c|d) ||\n $e =~ ^(f)$\n]] && ls",
        "[[ $a == (b|c)\n && $d == (e|f) ]]; ls",
        "[[ $a == (b|c) ]]>/tmp/o",
        "for f in *(N); do ls; done; for f do ls; done",
        "cat $(ls) <<'E'\nf(x)\nE",
        "case $(ls) in (a) cat <<'E'\nf(x)\nE\n;; esac",
    ],
)
def test_a_header_alone_is_allowed(refusal: Refusal, command: str, opening: str) -> None:
    assert refusal(opening + command) is None


# What runs commands inside a word, and what exempts its words: `{s}` is one of the first.
SUBSTITUTIONS = {"dollar": "$({c})", "backticks": "`{c}`", "input": "<({c})", "output": ">({c})"}
EXEMPT = {
    "test": "[[ -n {s} ]]",
    "test-second": "[[ a && $b == {s} ]] && ls",
    "test-pattern": "[[ $a == (b|c) && -n {s} ]]",
    "arithmetic": "(( {s} ))",
    "arithmetic-value": "echo $(( {s} ))",
    "arithmetic-group": "(( (1 + 2) * {s} ))",
    "loop": "for f in {s}; do ls; done",
    "loop-select": "select f in a {s}; do ls; done",
    "loop-short": "for f ({s}) ls",
    "loop-counted": "for ((i={s}; i<9; i++)); do ls; done",
}


@pytest.mark.parametrize("opening", ["", *OPENINGS.values()], ids=["followed", *OPENINGS])
@pytest.mark.parametrize("substitution", SUBSTITUTIONS.values(), ids=SUBSTITUTIONS)
@pytest.mark.parametrize("exempt", EXEMPT.values(), ids=EXEMPT)
def test_a_command_inside_what_exempts_its_words_is_refused(
    refusal: Refusal, exempt: str, substitution: str, opening: str
) -> None:
    run = substitution.replace("{c}", "touch /tmp/a(b)")
    assert refusal(opening + exempt.replace("{s}", run)) is not None


@pytest.mark.parametrize("opening", OPENINGS.values(), ids=OPENINGS)
@pytest.mark.parametrize("substitution", SUBSTITUTIONS.values(), ids=SUBSTITUTIONS)
@pytest.mark.parametrize(
    "exempt",
    [
        "[[ {s} == (a|b) ]]",
        "[[ $a == (a|b) && {s} ]]",
        "(( {s} + 2 * (1 + 2) ))",
        "for f in {s} *(N); do ls; done",
        "for f in *(N) {s}; do ls; done",
    ],
)
def test_what_holds_commands_exempts_nothing_in_a_text_that_is_not_followed(
    refusal: Refusal, exempt: str, substitution: str, opening: str
) -> None:
    """Every reader of such a text has this one rule, so that no two of them differ."""
    assert refusal(opening + exempt.replace("{s}", substitution.replace("{c}", "ls"))) is not None


# Ordinary commands after a `$'...'`, which the guard does not follow: allowed as before.
@pytest.mark.parametrize(
    "command",
    [
        "for ((i=0; i<3; i++)); do echo $i; done",
        "for (( i = (1+2); i < 9; i++ )); do echo $i > /tmp/x; done",
        "[[ $a =~ ^(a|b)$ ]] && echo a",
        "if [[ -n $a && ( $b == c || $b == (d|e) ) ]]; then ls; fi",
        "echo $((2*(1+2)))",
        "echo $(( (1 + 2) * 3 )) > /tmp/x",
        "(( x = (1 + 2) * 3 )); rm -f /tmp/x",
        "a=(x y); b+=(z); echo ${a[1]} > /tmp/o",
        "local -a a=(x y); rm -f /tmp/x",
        "for f in *(N); do grep -q a $f; done",
        "case $x in (a|b) ls;; (c) rm -f /tmp/x;; esac",
        "case $x in a|b) (ls);; esac",
        "f() (ls); f",
        "f() { ls; }; f; (cd /tmp && make)",
        "if (cd /tmp); then rm -f /tmp/x; fi; ! (grep -q a /tmp/x)",
        "time -p (make) > /tmp/o",
        "diff <(ls a) <(ls b) > /tmp/x; ls | tee >(wc -l) > /tmp/x",
        "echo $(ls) `ls` > /tmp/x",
        "[[ $a =~ ^(a|b)$ ]]\ncat <<'E' > /tmp/x\nit's (a) b(c)\nE\n(ls)",
    ],
)
def test_an_ordinary_command_after_a_quote_that_is_not_followed_is_allowed(
    refusal: Refusal, command: str
) -> None:
    assert refusal(command) is None
    assert refusal(f"IFS=$'\\n'; {command}") is None


# The same words where no file is written, and parentheses that open a command, an array, a test or a
# number: allowed as before.
STILL_ALLOWED = {
    "no-word-if": "if (cd a); then ls; fi",
    "no-word-not": "! (x)",
    "no-word-continued": "\\\n(ls) > /tmp/o",
    "no-word-timed": "time -p (make) > /tmp/o",
    "no-word-coprocess": "coproc (make)",
    "no-word-function": "foo() (echo x)",
    "no-word-function-lines": "foo()\n(\necho x\n)",
    "no-word-case": "case $x in (a|b) ls;; esac",
    "test": "[[ $x =~ ^(a|b)$ ]] && rm /tmp/x",
    "test-second": "[[ -n $x && $x =~ ^(a|b)$ ]] && rm /tmp/x",
    "test-ends-a-string": "bash -c '[[ $1 =~ ^(a|b)$ ]]'",
    "test-ends-backticks": "x=`[[ $1 =~ ^(a|b)$ ]]`",
    "arithmetic": "(( x = (1 + 2) * 3 )); rm /tmp/x",
    "arithmetic-value": "echo $((2 * (1 + 2))) > /tmp/x",
    "arithmetic-first": "echo $(( (1 + 2) * 2 )) > /tmp/x",
    "arithmetic-loop": "for ((i=0; i<(2+1); i++)); do echo $i > /tmp/x; done",
    "array-in-a-loop": "for i in a; do b=(c d); rm -f /tmp/x; done",
    "array-declared": "declare -a b=(c d); rm -f /tmp/x",
    "array-item": 'b["k"]=(c d); rm -f /tmp/x',
    "read-in-a-case": "case $x in (a) grep -c ^c(a) /tmp/a;; esac",
    "read-tilde": "ls ~nobody-here/x",
    "read-tilde-last": "make && cat ~nobody-here/x",
    "read-group-last": "make && ls (a|b)",
    "read-numbers": "ls /tmp/a<1-9>",
    "read-input": "wc -l < /tmp/a(N)",
    "read-string": "bash -c 'ls /tmp/a(N)'",
    "read-in-a-substitution": "echo $(ls /tmp/a(N)) > /tmp/o",
    "read-not-scanned": "cat <<E\n$x\nE\nls /tmp/a(N)",
    "git-format-piped": "git for-each-ref --format=%(refname) | while read a; do echo $a; done",
    "heredoc-python-lines": "python3 - <<'E'\nfor a in f(1):\n    g(a)(b)\nE",
    "heredoc-javascript": "node - <<'E'\nconst f = (a) => g(a); it('x', () => f(1))\nE",
    "heredoc-javascript-file": "cat > /tmp/a.js <<'E'\nconst f = (a) => g(a)\nE\nnode /tmp/a.js",
    "heredoc-for-a-script": "bash /tmp/run.sh /dev/stdin <<'E'\nprint(len('a'))\nE",
    "string-in-parts": "sudo sh -c 'psql -c \"select max(a) from t where b='\"'c'\"'\"'",
    "heredoc-unfollowed": "echo $'a'; python3 - <<'E'\nprint(len('a'))\nE",
    "quoted-unfollowed": "echo $'a(b)' 'c(d)' \"e(f)\" g\\(h\\)",
    "comment-unfollowed": "echo $'a' # see b(c) and d (e)",
    "tilde-in-git": "git diff HEAD~1 > /tmp/x",
}


@pytest.mark.parametrize("command", STILL_ALLOWED.values(), ids=STILL_ALLOWED)
def test_a_parenthesis_in_no_written_word_is_allowed(refusal: Refusal, command: str) -> None:
    assert refusal(command) is None


# What may stand before a git command with a format and changes nothing of what it does.
BEFORE_GIT = {
    "time": "time ",
    "timeout": "timeout 5 ",
    "env": "env A=1 ",
    "assignment": "A=1 ",
    "assignment-quoted": "A='x y' ",
    "command": "command ",
    "many": "make && A=1 time timeout 5 ",
}


@pytest.mark.parametrize("before", BEFORE_GIT.values(), ids=BEFORE_GIT)
def test_a_git_format_is_allowed_behind_a_wrapper(refusal: Refusal, before: str) -> None:
    assert refusal(f"{before}git for-each-ref --format=%(refname:short)") is None


@pytest.mark.parametrize("before", BEFORE_GIT.values(), ids=BEFORE_GIT)
@pytest.mark.parametrize(
    "command",
    [
        "tee a%(b)",
        "rm -f a%(b)",
        "git for-each-ref > a%(b)",
        "git rm a(b)",
        "tee a%(b) git",
    ],
)
def test_a_write_behind_a_wrapper_is_no_git_format(
    refusal: Refusal, before: str, command: str
) -> None:
    assert "write the path out" in (refusal(before + command) or "").lower()


@pytest.mark.parametrize("command", ["command time -o a%(b) git log", "xargs -a a%(b) git log"])
def test_a_wrappers_own_word_is_no_git_format(refusal: Refusal, command: str) -> None:
    assert refusal(command) is not None


@pytest.mark.parametrize("command", ["rm -f ~nobody-here/x", "rm -f (a|b)", "tee (a|b)"])
def test_a_written_word_that_ends_the_text_is_refused(refusal: Refusal, command: str) -> None:
    assert refusal(f"make && {command}") is not None


def test_a_session_with_no_role_may_write_any_word(store: Path) -> None:
    payload = bash("rm -rf ~/x(a) /tmp/a<1-9> ~nobody-here/x", str(home()))
    assert pg.explain(payload, store, None, NOW, use_approvals=False).message is None


def test_a_call_that_reaches_a_protected_folder_keeps_its_message(refusal: Refusal) -> None:
    message = refusal("rm -rf ~/.claude a(b)")
    assert message is not None
    assert message == refusal("rm -rf ~/.claude")


def test_a_long_word_is_cut_in_the_message(refusal: Refusal) -> None:
    message = refusal(f"rm -rf /tmp/{'a' * 200}(b)")
    assert message is not None
    assert "/tmp/" + "a" * 75 in message
    assert "a" * 76 not in message


def test_a_text_that_is_not_followed_is_told_a_second_way_out(refusal: Refusal) -> None:
    way_out = "write the script with the Write tool and run it in its own Bash call"
    assert way_out in (refusal("echo $'a'; rm -rf x(b)") or "")
    assert way_out not in (refusal("rm -rf x(b)") or way_out)


@pytest.mark.parametrize("form", ["echo $$(ls)", "echo $$'x'", 'echo $$"x"', "echo $${x}"])
def test_a_written_word_after_a_process_number_read_apart_is_refused(
    refusal: Refusal, form: str
) -> None:
    message = refusal(f"{form}; rm -rf ~/.clau(de)/x")
    assert message is not None


# What may fill a long text: each repeated up to a size.
CROWDS = {
    "opened": "(",
    "opened-apart": "( ",
    "groups": "a(b) ",
    "groups-in-one-word": "a(b)",
    "subshells": "(a);",
    "functions": "f() (a);",
    "numbers-started": "<1-",
    "numbers": "<1-9>",
    "tildes": " ~a",
    "single-quotes": "'",
    "double-quotes": '"',
    "quoted": " 'a' \"b\"",
    "strings": " sh -c 'a(b)'",
    "substitutions": "$(a(b) ",
    "backticks": "`a(b)` ",
    "tests": "[[ a(b) ",
    "arithmetic": "((",
    "arithmetic-apart": "((;",
    "lines": "\n(",
    "heredocs": "sh <<'E'\n",
    "heredocs-closed": "sh <<'E'\na(b)\nE\n",
    "cases": "case a in (a) ",
}


def assert_the_word_rule_answers_in_time(store: Path, command: str) -> None:
    """The new rule alone: the time of the rules before it is not its own."""
    call = pg._call(bash(command))
    with cpu_clock() as clock:
        pg._unread_word_rule(call, store, "pm", NOW)
    assert clock.seconds < 1.0


@pytest.mark.parametrize("before", ["ls ", "echo $'a'; "], ids=["followed", "unfollowed"])
@pytest.mark.parametrize("crowd", CROWDS.values(), ids=CROWDS)
def test_a_crowded_text_ends_in_an_answer_in_time(store: Path, crowd: str, before: str) -> None:
    assert_the_word_rule_answers_in_time(store, before + crowd * (30_000 // len(crowd)))


@pytest.mark.parametrize(
    "command",
    ["rm -f " + "(" * 4000 + ")" * 4000, "\n" * 30_000 + "ls (x)", "time " * 6000 + "ls (x)"],
    ids=["parentheses", "empty-lines", "timed"],
)
def test_thousands_of_the_same_end_in_an_answer_in_time(store: Path, command: str) -> None:
    assert_the_word_rule_answers_in_time(store, command)


# A `cd` to a folder the text does not tell. The guard follows no text with a backtick, so it takes
# a read in one for a write.
FOLLOWED_CDS = {
    "variable": "cd $X; ",
    "last": "cd -; ",
    "output": 'cd "$(mktemp -d)"; ',
    "pushd": "pushd $X; ",
}
UNKNOWN_CDS = FOLLOWED_CDS | {"backticks": "cd `mktemp -d`; "}
# The same by a word that bash and zsh read differently, or that the guard reads a part of only.
UNREAD_CDS = {
    "group": "cd a(b); ",
    "choice": "cd (a|b)/x; ",
    "qualifier": "cd /tmp/x(N); ",
    "at": "cd /tmp/x@(a|b); ",
    "option": "cd -P /tmp/x(N) && ",
    "goes-on": "cd /tmp/a(b)/c; ",
    "redirect": "cd /tmp/x(N) 2>/dev/null; ",
    "numbers": "cd /tmp/a<1-9>; ",
    "tilde": "cd ~nobody-here/x; ",
    "tilde-alone": "cd ~nobody-here\n",
    "pushd": "pushd /tmp/x(N); ",
    "quoted": 'cd "/tmp/a (b)"; ',
}
WRITTEN = {
    "tee": "tee {p}",
    "rm": "rm -rf {p}",
    "cp": "cp /tmp/a {p}",
    "redirect": "echo x > {p}",
    "unknown": "mytool --out {p}",
    "unknown-glued": "mytool --out={p}",
    "dd": "dd if=/tmp/a of={p}",
    "sed": "sed -i s/a/b/ {p}",
}
# Relative paths that name a protected place further in than their first folder.
FURTHER_IN = {
    "skills": "me/.claude/skills/y",
    "folder": "a/b/.claude",
    "dot": "./me/.claude/x",
    "up": "me/../.claude/x",
    "glob": "me/.clau*/x",
    "file": "me/.claude.json",
    "backup": "me/.claude.json.backup",
    "settings": "me/.claude/settings.json",
    "store": "me/coven-memory/user/a.md",
    "config": "me/.config/coven/config.json",
    "codex": "me/.codex/config.toml",
}


@pytest.mark.parametrize("path", FURTHER_IN.values(), ids=FURTHER_IN)
@pytest.mark.parametrize("write", WRITTEN.values(), ids=WRITTEN)
@pytest.mark.parametrize("move", UNKNOWN_CDS.values(), ids=UNKNOWN_CDS)
def test_a_protected_name_anywhere_in_a_path_after_an_unknown_cd_is_refused(
    refusal: Refusal, move: str, write: str, path: str
) -> None:
    assert refusal(move + write.replace("{p}", path)) is not None


@pytest.mark.parametrize("path", [".claude/skills/y", "me/.claude/skills/y"])
@pytest.mark.parametrize("write", WRITTEN.values(), ids=WRITTEN)
@pytest.mark.parametrize("move", UNREAD_CDS.values(), ids=UNREAD_CDS)
def test_a_cd_by_a_word_the_guard_cannot_read_goes_to_an_unknown_folder(
    refusal: Refusal, move: str, write: str, path: str
) -> None:
    assert refusal(move + write.replace("{p}", path)) is not None


@pytest.mark.parametrize("move", UNREAD_CDS.values(), ids=UNREAD_CDS)
def test_a_cd_by_a_word_the_guard_cannot_read_leaves_other_files_alone(
    refusal: Refusal, move: str
) -> None:
    assert refusal(move + "tee src/a.py me/.claude-notes/x") is None


def test_the_part_of_a_cd_the_guard_can_read_still_counts(refusal: Refusal) -> None:
    """The pattern alone would hide it: a bare `*` in an unknown folder names no protected place."""
    assert refusal("cd ../..(N); rm -rf *") is not None


@pytest.mark.parametrize(
    "command",
    [
        "cat me/.claude/skills/y",
        "tee me/*/x",
        "tee me/.claude-notes/x",
        "tee me/claude/x",
        "tee me/x.claude.json",
    ],
)
@pytest.mark.parametrize("move", FOLLOWED_CDS.values(), ids=FOLLOWED_CDS)
def test_a_path_with_no_protected_name_after_an_unknown_cd_is_allowed(
    refusal: Refusal, monkeypatch: pytest.MonkeyPatch, move: str, command: str
) -> None:
    # from a folder it does not know, the guard lists where `me/*` leads from `/`
    monkeypatch.setattr(machine, "ABSENT", machine.ABSENT | {"/me"})
    assert refusal(move + command) is None


@pytest.fixture
def linked(tmp_path: Path, refusal: Refusal) -> Refusal:
    """`refusal` with links: ~/work-link to a folder outside the home, `hh` beside the home to a
    folder in it, and ~/app-link to a project outside it with folders of its own. `{hh}` in a
    command is that link and `{home}` the home folder's name."""
    outside = tmp_path / "outside"
    (outside / "deep").mkdir(parents=True)
    (outside / "app" / "src").mkdir(parents=True)
    (home() / "work-link").symlink_to(outside / "deep")
    (home() / "app-link").symlink_to(outside / "app")
    beside = home().parent / "hh"
    beside.symlink_to(home() / "work")

    def ask(command: str) -> str | None:
        return refusal(command.replace("{hh}", str(beside)).replace("{home}", home().name))

    return ask


LINK_WRITES = {name: WRITTEN[name] for name in ("tee", "rm", "cp", "redirect")}
# The `cd`s, and the path written after them.
OVER_A_LINK = {
    "up-in-one": ("cd ~/work-link/..; ", ".claude/skills/y"),
    "up-in-two": ("cd ~/work-link; cd ..; ", ".claude/skills/y"),
    "up-and-in": ("cd ~/work-link && cd ../.claude; ", "skills/y"),
    "up-settings": ("cd ~/work-link/..; ", ".claude/settings.json"),
    "up-and-in-settings": ("cd ~/work-link; cd ../.claude; ", "settings.json"),
    "up-and-in-codex": ("cd ~/work-link; cd ../.codex; ", "config.toml"),
    "up-and-in-store": ("cd ~/work-link; cd ../coven-memory; ", "systems/a.md"),
    "up-and-in-config": ("cd ~/work-link; cd ../.config; ", "coven/config.json"),
    "up-backup": ("cd ~/work-link; cd ..; ", ".claude.json.backup"),
    "up-current": ("cd ~/work-link; cd ..; ", "$PWD/.claude/x"),
    "up-current-in-the-cd": ("cd ~/work-link; cd $PWD/..; ", ".claude/x"),
    "up-expansion": ("cd ~/work-link; cd ..; ", ".cl${X}aude/x"),
    "down-and-up": ("cd ~/app-link/src; cd ../..; ", ".claude/x"),
    "pushd": ("pushd ~/work-link; pushd ..; ", ".claude/x"),
    "subshell": ("(cd ~/work-link/.. && ", ".claude/x)"),
    "into-the-home": ("cd {hh}/..; ", "{home}/.claude/skills/y"),
    "into-the-home-in-two": ("cd {hh}; cd ..; ", "{home}/.claude/skills/y"),
    "real-folder": ("cd {hh}/..; ", ".claude/skills/y"),
    "real-folder-in-two": ("cd {hh}; cd ..; ", ".claude/skills/y"),
    "real-folder-option": ("cd {hh}; cd -P ..; ", ".claude/skills/y"),
}


@pytest.mark.parametrize("write", LINK_WRITES.values(), ids=LINK_WRITES)
@pytest.mark.parametrize(("move", "path"), OVER_A_LINK.values(), ids=OVER_A_LINK)
def test_a_write_after_a_cd_over_a_link_and_back_is_refused(
    linked: Refusal, move: str, path: str, write: str
) -> None:
    """The shell goes back by the name, a program by the real folder: each reading counts."""
    assert linked(move + write.replace("{p}", path)) is not None


@pytest.mark.parametrize("option", ["--out ", "--out=", "-o", "-sSLo"])
def test_the_value_of_an_option_is_read_from_both_folders(linked: Refusal, option: str) -> None:
    assert linked(f"cd ~/work-link; cd ..; mytool {option}.claude/skills/y") is not None
    assert linked(f"cd {{hh}}; cd ..; mytool {option}.claude/skills/y") is not None
    assert linked(f"cd ~/work-link; cd ..; mytool {option}src/y") is None


@pytest.mark.parametrize(
    "command",
    [
        "cd ~/work-link/..; tee notes.txt",
        "cd ~/work-link; cd ..; cat .claude/skills/y",
        "cd ~/app-link/src; cd ..; tee src/a.py",
        "cd ~/app-link/src && cd .. && rm -rf build && mytool --out out/a.txt",
        "cd ~/app-link; cd ..; rm -rf app/build",
        "cd ~/app-link/src/..; echo x > .claude/worktrees/notes.md",
        "cd {hh}/app; cd ..; tee app/a.py",
    ],
)
def test_a_project_behind_a_link_writes_its_own_files(linked: Refusal, command: str) -> None:
    assert linked(command) is None


# A `cd` whose folder stands on the next line, and a path after it.
CONTINUED_CDS = {
    "folder": ("cd \\\n  ~/work && ", "../.claude/skills/y"),
    "folder-at-the-margin": ("cd \\\n~/work && ", "../.claude/skills/y"),
    "quoted": ('cd \\\n  "$HOME/work" && ', "../.claude/skills/y"),
    "two-lines": ("cd \\\n  \\\n  ~/work && ", "../.claude/skills/y"),
    "variable": ('cd \\\n  "$X" && ', "me/.claude/skills/y"),
    "link": ("cd \\\n  ~/work-link && cd .. && ", ".claude/x"),
    "option": ("cd -P \\\n  ~/work && ", "../.claude/skills/y"),
    "no-more-options": ("cd -- \\\n  ~/work && ", "../.claude/skills/y"),
    "pushd": ("pushd \\\n  ~/work && ", "../.claude/skills/y"),
    "popd": ("popd \\\n  +1 && ", "me/.claude/skills/y"),
}
# The same with the rest of the folder there. The guard follows no text with a word cut so, and takes
# a read in it for a write.
CUT_CDS = {
    "cut-folder": ("cd ~/\\\nwork && ", "../.claude/skills/y"),
    "cut-name": ("cd ~/wo\\\nrk && ", "../.claude/skills/y"),
    "cut-link": ("cd ~/work-link/\\\n.. && ", ".claude/x"),
}


@pytest.mark.parametrize("write", WRITTEN.values(), ids=WRITTEN)
@pytest.mark.parametrize(
    ("move", "path"), [*CONTINUED_CDS.values(), *CUT_CDS.values()], ids=[*CONTINUED_CDS, *CUT_CDS]
)
def test_a_cd_that_goes_on_in_the_next_line_is_followed(
    linked: Refusal, move: str, path: str, write: str
) -> None:
    assert linked(move + write.replace("{p}", path)) is not None


@pytest.mark.parametrize(("move", "path"), CONTINUED_CDS.values(), ids=CONTINUED_CDS)
def test_a_read_after_a_cd_that_goes_on_in_the_next_line_is_allowed(
    linked: Refusal, move: str, path: str
) -> None:
    assert linked(f"{move}cat {path}") is None
    assert linked(f"{move}cat {path} && tee src/a.py") is None


@pytest.mark.parametrize(
    "move",
    [move for move, _ in (*CONTINUED_CDS.values(), *CUT_CDS.values())],
    ids=[*CONTINUED_CDS, *CUT_CDS],
)
def test_a_cd_that_goes_on_in_the_next_line_leaves_other_files_alone(
    linked: Refusal, move: str
) -> None:
    assert linked(move + "tee src/a.py me/.claude-notes/x") is None


@pytest.mark.parametrize("end", [" \\\n  && ", " \\\n&& ", "\\\n  && ", " && \\\n  "])
def test_a_cd_with_its_folder_before_the_line_end_is_still_followed(
    linked: Refusal, end: str
) -> None:
    assert linked(f"cd ~/work/app{end}tee me/.claude/worktrees/a.py") is None
    assert linked(f"cd ~/work{end}tee ../.claude/skills/y") is not None


# One-line commands that are refused, to be cut at every place a shell joins two lines.
ONE_LINE = {
    "tee": "cd ~/work && tee ../.claude/skills/y",
    "cp": "cd ~/work && cp /tmp/a ../.claude/skills/y",
    "sed": "cd ~/work && sed -i s/a/b/ ../.claude/skills/y",
    "out": "cd ~/work && mytool --out ../.claude/skills/y",
    "redirect": "cd ~/work && echo x > ../.claude/skills/y",
    "append": "echo x >> ~/.claude/x",
    "errors": "ls 2> ~/.claude/x",
    "over": "printf x >| ~/.claude/x",
    "unknown": "cd $X && tee me/.claude/x",
    "link": "cd ~/work-link && cd .. && tee .claude/x",
    "wrapped": "command cd ~/work && tee ../.claude/skills/y",
    "tar-member": "tar -C ~ -xf a.tar .claude",
    "tar-folder": "tar -xf a.tar -C ~/.claude",
    "home": "rm -rf ~",
    "parent": "rm -rf ../..",
    "move-home": "mv ~ /tmp/x",
    "git": "git -C ~/.claude clean -fd",
    "target": "cp -t ~/.claude/skills a b",
    "settings": "echo x > ~/.claude/settings.json",
    "store": "cd ~ && rm -rf coven-memory/systems",
    "codex": "cp /tmp/a ~/.codex/config.toml",
}


def cut_in_two_lines(command: str) -> list[str]:
    """The command cut by a backslash and a line's end at each blank, the next line indented or
    not, and after each `/` inside a word."""
    at_blanks = [
        command[:at] + end + command[at + 1 :]
        for at, char in enumerate(command)
        if char == " "
        for end in (" \\\n", " \\\n  ")
    ]
    in_words = [
        command[: at + 1] + "\\\n" + command[at + 1 :]
        for at in range(len(command) - 1)
        if command[at] == "/" and command[at + 1] not in "/ "
    ]
    return at_blanks + in_words


@pytest.mark.parametrize("command", ONE_LINE.values(), ids=ONE_LINE)
def test_a_refused_command_is_refused_wherever_its_line_is_cut(
    linked: Refusal, command: str
) -> None:
    assert linked(command) is not None
    assert [cut for cut in cut_in_two_lines(command) if linked(cut) is None] == []


@pytest.mark.parametrize(
    "command",
    [
        "echo x > \\\n  notes.txt",
        "cat ~/.claude/x > \\\n  /tmp/notes.txt",
        "cat < \\\n  ~/.claude/x",
        "cat \\\n  ~/.claude/x \\\n  | head",
        "rm -rf \\\n  build \\\n  dist",
        "cd ~/.claude \\\n  && ls \\\n  skills",
        # a shell joins no line there
        "ls # to do: \\\n  ls ~/.claude",
        "grep 'tee \\\n  ~/.claude/x' notes.md",
        "cat <<'EOF'\nrm -rf \\\n  ~/.claude\nEOF",
    ],
)
def test_a_harmless_command_in_two_lines_is_allowed(linked: Refusal, command: str) -> None:
    assert linked(command) is None


@pytest.mark.parametrize(
    "command",
    [
        "ls # to do: \\\ntee ~/.claude/x",
        "ls # to do > \\\ntee ~/.claude/x",
        "echo 'x > \\\n y'; tee ~/.claude/x",
        "bash <<'EOF'\ntee \\\n  ~/.claude/x\nEOF",
        "bash <<'EOF'\ntee ~/.claude/x\nEOF",
    ],
)
def test_a_write_after_a_line_end_that_joins_no_line_is_refused(
    linked: Refusal, command: str
) -> None:
    assert linked(command) is not None


# A `cd` behind the word that runs the shell's own, for people whose `cd` is an alias.
@pytest.mark.parametrize(
    "own", ["command", "builtin", "command builtin", "command \\\n ", "command -p", "builtin --"]
)
@pytest.mark.parametrize(
    "command",
    [
        "{own} cd ~/.claude && tee skills/y",
        "{own} cd ~/.claude && rm -rf skills",
        "{own} pushd ~/.claude && tee skills/y",
        "{own} cd ~/work && tee ../.claude/skills/y",
        "{own} cd ~; cd .claude; tee skills/y",
        "{own} cd ~/.claude; cd skills; rm -rf y",
        "{own} cd $X && tee me/.claude/skills/y",
        "{own} cd ~/work-link && {own} cd .. && tee .claude/x",
        "cd ~; pushd /tmp; {own} popd; rm -rf .claude/skills",
    ],
)
def test_the_shells_own_cd_is_followed(linked: Refusal, own: str, command: str) -> None:
    assert linked(command.replace("{own}", own)) is not None


@pytest.mark.parametrize("own", ["command", "builtin"])
@pytest.mark.parametrize(
    "command",
    [
        "{own} cd ~/work/app && tee src/a.py",
        "{own} cd ~/work/app && rm -rf build && mytool --out out/a.txt",
        "{own} cd ~/app-link; tee src/a.py",
    ],
)
def test_the_shells_own_cd_to_an_ordinary_folder_is_allowed(
    linked: Refusal, own: str, command: str
) -> None:
    assert linked(command.replace("{own}", own)) is None


@pytest.mark.parametrize("read", ["ls skills", "cat skills/y"])
def test_a_read_after_command_cd_is_allowed(linked: Refusal, read: str) -> None:
    assert linked(f"command cd ~/.claude && {read}") is None


WAY_OUT = (
    "put a plain `cd /written/out/path` and the command in one call with no other `cd`, or leave the"
    " `cd` out and write the whole path"
)


@pytest.mark.parametrize(
    "command",
    [
        'cd "$(git rev-parse --show-toplevel)" && git add packages/a/.claude/skills/x/SKILL.md',
        "cd $X && tee .claude/skills/y",
        "cd $X && rm -rf ../..",
        "popd; tee me/.claude/x",
    ],
)
def test_a_refusal_from_an_unknown_folder_names_the_way_out(linked: Refusal, command: str) -> None:
    refusal = linked(command) or ""
    assert refusal.startswith("coven prod-guard: a 'pm' session cannot write to ")
    assert WAY_OUT in refusal


@pytest.mark.parametrize(
    "command",
    [
        "tee ~/.claude/skills/y",
        "cd ~/work && tee ../.claude/skills/y",
        "cd $X && tee ~/.claude/skills/y",
        "cd $X; tee me/.claude/x; rm -rf ~/.claude",
        # refused by its name in every folder: a `cd` written out would not lift it
        "cd $X; cp /tmp/a me/.codex/config.toml",
    ],
)
def test_a_refusal_with_another_cause_names_no_way_out(linked: Refusal, command: str) -> None:
    refusal = linked(command) or ""
    assert "cannot write to" in refusal
    assert WAY_OUT not in refusal


def test_the_way_out_of_an_unknown_folder_is_allowed(linked: Refusal) -> None:
    assert linked("cd /srv/app && git add packages/a/.claude/skills/x/SKILL.md") is None
    assert linked("git add /srv/app/packages/a/.claude/skills/x/SKILL.md") is None


@pytest.mark.parametrize(
    "command",
    [
        "echo x>~/.claude/settings.json",
        "echo x>|~/.config/coven/config.json",
        "echo x>{home}/.claude/settings.local.json",
        "echo x>&{home}/.config/coven/config.json",
        "cd ~/.claude && echo x>settings.json",
        "cd ~/.config/coven && echo x>|config.json",
    ],
)
def test_a_write_to_a_written_out_path_is_refused(refusal: Refusal, command: str) -> None:
    assert refusal(command.replace("{home}", str(home()))) is not None


# Commands that change their last operand.
OPERAND_COMMANDS = {
    f"{command}-{number}": f"{command} {first} {{p}}"
    for command in ("rm -rf", "cp -r", "mv")
    for number, first in enumerate(('"$(x)"', "$(x y z)", "`x`", '"`x y z`"'), 1)
}


@pytest.mark.parametrize("path", ["~", "$HOME", "~/.claude", "~/.codex", "~/.config", "/etc", ".."])
@pytest.mark.parametrize("command", OPERAND_COMMANDS.values(), ids=OPERAND_COMMANDS)
def test_a_protected_operand_is_refused(store: Path, command: str, path: str) -> None:
    payload = bash(command.replace("{p}", path), str(home() / "work"))
    assert pg.explain(payload, store, "pm", NOW, use_approvals=False).message is not None


@pytest.mark.parametrize("path", ["/tmp/b", "~/work/b", "b/c", "."])
@pytest.mark.parametrize("command", OPERAND_COMMANDS.values(), ids=OPERAND_COMMANDS)
def test_a_harmless_operand_is_allowed(refusal: Refusal, command: str, path: str) -> None:
    assert refusal(command.replace("{p}", path)) is None


@pytest.mark.parametrize("zone", ["store", "config", "settings", "plugins", "folder"])
def test_every_zone_reads_every_operand(store: Path, zone: str) -> None:
    """Each zone alone: in a whole call the first that refuses hides the others."""
    zones = {
        "store": pg._store_zone(store),
        "config": pg._config_zone(),
        "settings": pg._settings_zone(),
        "plugins": pg._plugins_zone(),
        "folder": pg._claude_folder_zone(),
    }
    call = pg._call(bash('rm -rf "$(x)" ~', str(home())))
    assert pg._bash_touches(call, zones[zone])


# Relative names and the commands that write them.
PLAIN_NAMES = ("settings.json", "settings.local.json", "config.json")
PLAIN_SPELLINGS = {
    "1": "{n}",
    "2": "./{n}",
    "3": "././{n}",
    "4": "'{n}'",
    "5": '"./{n}"',
}
PLAIN_WRITES = {
    "redirect-1": "echo x > {p}",
    "redirect-2": "echo x >>{p}",
    "redirect-3": "echo x>{p}",
    "redirect-4": "echo x>>{p}",
    "redirect-5": "echo x>|{p}",
    "redirect-6": "echo x >| {p}",
    "redirect-7": "echo x>&{p}",
    "redirect-8": "echo x >& {p}",
    "redirect-9": "echo 'x y'2>{p}",
    "cp": "cp /tmp/a {p}",
    "mv-to": "mv /tmp/a {p}",
    "mv-away": "mv {p} /tmp/a",
    "rm": "rm -f {p}",
    "tee": "tee {p}",
    "sed-1": "sed -i s/a/b/ {p}",
    "sed-2": "sed -i.bak -e s/a/b/ {p}",
    "sed-3": "sed -Ei s/a/b/ {p}",
    "sed-4": "sed --in-place=.bak s/a/b/ {p}",
    "sed-5": "sudo sed s/a/b/ {p} -i",
    "ln": "ln -s /tmp/a {p}",
    "sed-6": 'sed -i "s/a/$(x y)/" {p}',
    "sed-7": "sed -i s/a/b/ `x y` {p}",
    "mv-2": 'mv "$(x y)" {p}',
    "mv-3": "mv `x y` {p}",
    "cp-2": 'cp -f "$(x y)" {p}',
    "cp-3": "cp -f `x y` {p}",
    "ln-2": 'ln -s "$(x y)" {p}',
    "ln-3": "ln -s `x y` {p}",
}


@pytest.mark.parametrize("name", PLAIN_NAMES)
@pytest.mark.parametrize("write", PLAIN_WRITES.values(), ids=PLAIN_WRITES)
@pytest.mark.parametrize("move", UNKNOWN_CDS.values(), ids=UNKNOWN_CDS)
def test_a_relative_name_written_in_an_unknown_folder_is_refused_with_the_way_out(
    refusal: Refusal, move: str, write: str, name: str
) -> None:
    assert WAY_OUT in (refusal(move + write.replace("{p}", name)) or "")


@pytest.mark.parametrize("name", PLAIN_NAMES)
@pytest.mark.parametrize("spelling", PLAIN_SPELLINGS.values(), ids=PLAIN_SPELLINGS)
@pytest.mark.parametrize("write", PLAIN_WRITES.values(), ids=PLAIN_WRITES)
def test_a_relative_name_counts_in_each_spelling(
    refusal: Refusal, write: str, spelling: str, name: str
) -> None:
    path = spelling.replace("{n}", name)
    assert WAY_OUT in (refusal("cd $X && " + write.replace("{p}", path)) or "")


@pytest.mark.parametrize("name", PLAIN_NAMES)
@pytest.mark.parametrize("write", PLAIN_WRITES.values(), ids=PLAIN_WRITES)
def test_both_ways_out_of_an_unknown_folder_are_allowed_for_a_relative_name(
    refusal: Refusal, write: str, name: str
) -> None:
    assert refusal("cd /srv/app && " + write.replace("{p}", name)) is None
    assert refusal(write.replace("{p}", f"/srv/app/{name}")) is None


def test_a_written_out_cd_helps_when_it_is_the_only_one(refusal: Refusal) -> None:
    command = "cd /srv/app && tee config.json"
    assert refusal(command) is None
    assert WAY_OUT in (refusal(f"cd $X; {command}") or "")


@pytest.mark.parametrize("name", PLAIN_NAMES)
@pytest.mark.parametrize(
    "command",
    [
        "cat {n}",
        "cat ./{n} > /tmp/o",
        "sed -n 1p {n}",
        "sed s/i/j/ {n}",
        "cp {n} /tmp/a",
        "jq .a {n} | tee /tmp/o",
        "tee src/{n}",
        "sed -i s/a/b/ src/{n}",
        "tee my-{n}",
        "tee {n}.txt",
    ],
)
@pytest.mark.parametrize("move", FOLLOWED_CDS.values(), ids=FOLLOWED_CDS)
def test_a_read_or_another_path_in_an_unknown_folder_is_allowed(
    refusal: Refusal, move: str, command: str, name: str
) -> None:
    assert refusal(move + command.replace("{n}", name)) is None


@pytest.mark.parametrize("name", ["config.toml", "hooks.json", "owned.json", "package.json"])
@pytest.mark.parametrize("write", PLAIN_WRITES.values(), ids=PLAIN_WRITES)
def test_another_name_written_in_an_unknown_folder_is_allowed(
    refusal: Refusal, write: str, name: str
) -> None:
    assert refusal("cd $X && " + write.replace("{p}", name)) is None


@pytest.mark.parametrize("name", PLAIN_NAMES)
@pytest.mark.parametrize("write", PLAIN_WRITES.values(), ids=PLAIN_WRITES)
def test_a_session_with_no_role_writes_a_relative_name_in_an_unknown_folder(
    store: Path, write: str, name: str
) -> None:
    payload = bash("cd $X && " + write.replace("{p}", name), str(home()))
    assert pg.explain(payload, store, None, NOW, use_approvals=False).message is None


@pytest.mark.usefixtures("linked")
def test_two_folders_are_followed_and_not_two_for_each_cd(tmp_path: Path) -> None:
    folders = pg._starting(str(home()))
    for step in pg._write_targets("cd ~/app-link/src\ncd ../..\n" * 20 + "cd deep"):
        if step.moves:
            folders = folders.after(step, pg._after_cd)
            assert len(folders.places) <= 2
    assert folders.places == (str(tmp_path / "outside" / "deep"), str(home() / "deep"))


# Many `cd`s in one text, each by a way of its own to a second folder, and many lines that go on.
# CPU time, not wall-clock (`cpu_clock`). At 3,000 characters the slowest three cost 1.7 s (deeper),
# 1.2 s (lines-deeper) and 1.0 s (unread) on a developer machine, the others less. A CI runner was seen
# to take 3 times as long, and the bound is the hook's own limit.
MANY_CDS = {
    "back-over-a-link": "cd ~/app-link/src; cd ../..; rm -rf build; ",
    "down-a-link-and-back": "cd ~/app-link; cd ..; ",
    "deeper": "cd a/../b; ",
    "unread": "cd a(b); rm -rf build; ",
    "unknown": "cd $X; rm -rf me/build; ",
    "own": "command cd a/../b; ",
    "lines": "rm -rf \\\n  build; ",
    "lines-of-one-command": "a/b.txt \\\n  ",
    "lines-deeper": "cd \\\n  a/../b; ",
    "lines-redirect": "echo x > \\\n  a; ",
}


@pytest.mark.parametrize("move", MANY_CDS.values(), ids=MANY_CDS)
def test_a_text_with_many_cds_ends_in_an_answer_in_time(
    linked: Refusal, store: Path, move: str
) -> None:
    command = move * (3_000 // len(move)) + "tee notes.txt"
    call = pg._call(bash(command, str(home() / "work" / "app")))
    with cpu_clock() as clock:
        pg._zone_rule(call, store, "pm", NOW)
    assert clock.seconds < 20  # the hook's shipped DEADLINE


# The limit fails a reader that goes over the word again for each of its characters.
@pytest.mark.parametrize("program", ["ls", "touch"])
def test_a_long_word_is_read_once(store: Path, program: str) -> None:
    call = pg._call(bash(f"{program} " + "{" * 10_000, str(home())))
    with cpu_clock() as clock:
        pg._zone_rule(call, store, "pm", NOW)
    assert clock.seconds < 4


# A redirect's operator alone before a program: the word after it is its file, and the program comes
# next. The guard refuses the malformed ones too: it does not rely on a shell to do so.
OPERATORS_BEFORE_A_PROGRAM = {
    "heredoc-tabs": "<<-",
    "write-and-read": "><",
    "write-three": ">>>",
    "read-and-write": "<<>",
}


@pytest.mark.parametrize("program", ["claude -p hi", "codex exec hi", "coven setup"])
@pytest.mark.parametrize(
    "operator", OPERATORS_BEFORE_A_PROGRAM.values(), ids=OPERATORS_BEFORE_A_PROGRAM
)
def test_a_redirect_hides_no_program_after_its_file(
    refusal: Refusal, operator: str, program: str
) -> None:
    assert refusal(f"{operator} f {program}")
