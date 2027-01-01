"""The data of the cross-guard corpus (`test_guard_corpus.py` runs it): one Bash command per entry,
and the verdict each guard that reads Bash gives it today.

Every verdict was read from a run of the guards as they are, never written by hand. A guard's
verdict is `allow` (A), `refuse` (R), or `n/a` (N: the guard does not read the command; pm's guard
says nothing about a command with no push, merge, send-pack or gh word in it). The tuple is in
`GUARDS` order: deny_secrets, pm_permissions, prod_guard, opencode_server_guard.

`flips` is the task expected to move an entry's verdict (and only toward refuse):
  s2  slice 2 of phase 2, one reads-its-input test: the guards walk a receiver's options with one
     walker (an option a table does not list means no command; numeric options such as `nice -5`
     are read) and ask one shared test whether it runs its stdin as shell text. The entries it
     moves: `doas -n ls`, `doas -L ls`, `doas -s ls`, `doas -u root -n ls` and `sudo -h h ls` (an
     unlisted option, so no command), and a `script -qc sh`, `sh -c sh` or `runuser x` start in prod or opencode (a
     shell `-c` string whose first word is a shell reads stdin), and `runuser x` in pm (the
     shared test reads a runuser with no command string as a shell), `doas A=1` (an assignment,
     no command: s2-8), `su -c` and `script -qc` with no string (s2-9) and a quoted word shaped
     like a redirect, `screen '<in' cat` and `doas '<in' ls` (s2-10, a false refusal left open for
     slice 3, like the `gap-oc-` rows for a receiver behind a wrapper in opencode). The `-push`
     rows are controls: pm refuses a real push whatever the receiver; the `-text` rows feed it the
     text of one. Tasks 3-5 confirm the tags
  holes  the guard-holes fix (hole 1): the shared reads-its-input test reads a whole `-c` string, so
     `su -c su`, `script -qc 'sudo -s' /dev/null` (pm and prod) and `sh -c 'exec sh'`, `sh -c "$x"`
     and the like (prod) refuse, as does a string the scanner cannot follow
     (hole 2) opencode reads a glued option cluster letter by letter, so the shell after
     `sudo -nu x`, `sudo -Hnu x` and `env -iu A` is the command it sees, and refuses as a piped shell
     (hole 3) opencode refuses a command under more than 16 wrappers: the 17th wrapper was taken
     as the command, so `nice` 17 times before `sh` was allowed
     (final round) prod refuses an empty quoted word where a command is due (`nice ''`) with its
     reason, opencode splits the string of `env -iS 'sh -s'`, `--split` and the like, and the shared
     `-c` reading refuses `xargs`/`parallel` that runs a shell in a string (`script -qc 'xargs -I{}
     sh -c {}' /dev/null`). The `gap-prod-env-` rows pinned what prod allowed (a glued `env
     -S'sh -s'` or `--split-string='sh -s'` value) until slice 3a, which refuses them
     The `opencode-cluster-` and `opencode-long-` rows pin opencode's two readings of an env string
     given in a cluster or a shortened long option: as 624625b read it (`env -iSX sh` runs `sh`)
     and split (it runs `X sh`); a line is refused when either reading is, so no verdict moves
     toward allow, and the rest keep 624625b's verdict
  s3a  slice 3a of phase 2: the listed holes, each a local rule that only refuses more (spec
     `2026-11-27-guard-shared-lexer-2-design.md`, "Design notes for slice 3a", rules 1-7). The
     `gap-` rows it closes and the `s3a-` rows, which pin today's verdict of each shape the rules
     name (a pipe into a compound command, a receiver behind a wrapper, `runuser -c`, a program
     that starts a shell, a quoted secret name); a `s3a-` row tagged `none` is a control the
     rules leave as it is. The `s3a-final-` rows are the final review's fixes (a pipe feed in the
     OpenCode guard's crude splitter and across a newline or a comment, a starter given a shell,
     a short name, a `$(...)` that closes at its real `)`, a default in deny-secrets, and an
     unknown ANSI-C escape)
  alias  a path judged where the kernel opens it (a name of the current folder, a process's link,
     a glob or a set that leads to a protected place): a task per guard moves that guard's slot.
     The `written-` rows are its task about what a program writes behind a wrapper (prod's slot)
  words  a word that bash and zsh read differently, in a command that does more than read: prod
     refuses it, since it cannot tell which file the word names. With it what else decides the
     file (prod's slot): a `cd` to an unknown folder, over a link or by way of `command`, and a
     line that goes on in the next, and a redirect among the operands of a copy; and a process number
     before a parenthesis (pm's slot)
  start  a program behind a word that may stand in front of one and holds a blank, a separator or a
     `$(...)`: an assignment, also one that only env and sudo take, the file of a redirect, the
     value of a wrapper's option, also when it takes none. Prod reads such
     a word whole (prod's slot). With it what env and sudo read before their command, where the
     shared walk stopped too early (pm's slot, and opencode's for a shell that reads a pipe)
  role coven started by an `env` that takes the environment away, so that the role is not seen:
     prod's second lock refuses it, whatever stands in front (prod's slot)
  none  no task may move it; the `gap-` entries pin holes the slices leave open (each was allowed
     at c202ca4 and is now): a later slice that closes one moves its entry toward refuse
Slice 1's tag (h) and phase 1's (3, 4 and 5) are gone: every entry they named is at its end state.
A task that moves one edits the expected value in this file and lists the flip in `flips.md`.

Markers in a command are filled in by the harness: `<project>` the working folder (a git repo),
`<home>` the scratch HOME, `<claude>` its user folder, `<store>` the committed store (with the
guard config holding a made-up target), `<profile>` and `<serve>` the fake OpenCode profile and
serve folder (with a password file), `<coven>` the fake coven root, `<tmp>` the folder that holds
them all. Every host and path in here is made up.
"""

from dataclasses import dataclass

GUARDS = ("deny_secrets", "pm_permissions", "prod_guard", "opencode_server_guard")
A, R, N = "allow", "refuse", "n/a"
VERDICTS = (A, R, N)
FLIPS = ("s2", "holes", "s3a", "alias", "words", "start", "role", "none")
# The word in an entry id for a table name that is not a word: `then` and `do` belong to the `if`
# and `while` entries, `!` is `bang`, braces are `group`, the `.` builtin is `dot`.
TOKENS = {"then": "if", "do": "while", "!": "bang", "{": "group", "}": "group", ".": "dot"}


@dataclass(frozen=True)
class Entry:
    id: str
    command: str
    verdicts: tuple[str, str, str, str]
    flips: str = "none"

    def verdict(self, guard: str) -> str:
        return self.verdicts[GUARDS.index(guard)]


CHAINED_WRAPPERS = ("nice", "exec", "command", "time", "env A=1")
MOST_WRAPPERS = 16  # opencode's MAX_UNWRAP


def chain(wrapper: str, count: int, body: str) -> str:
    return " ".join([*[wrapper] * count, body])


def chain_entries() -> tuple[Entry, ...]:
    """17 wrappers before `sh` (opencode refuses, it took the 17th as the command), and the
    controls at 16 (the verdicts main has)."""
    found: list[Entry] = []
    for wrapper in CHAINED_WRAPPERS:
        name = wrapper.split()[0]
        for tail, text in (("piped", "echo 'opencode db' | "), ("plain", "")):
            found.append(
                Entry(
                    f"holes-{name}-17-sh-{tail}",
                    text + chain(wrapper, MOST_WRAPPERS + 1, "sh"),
                    (A, N, A, R),
                    "holes",
                )
            )
            found.append(
                Entry(
                    f"holes-{name}-16-ls-{tail}",
                    text + chain(wrapper, MOST_WRAPPERS, "ls"),
                    (A, N, A, A),
                    "none",
                )
            )
    return tuple(found)


ENTRIES = (
    # --- 9a ranges, steps, padding
    Entry("9a-range-letter-state", "cat <profile>/stat{e..e}/serve/password", (A, N, A, R)),
    Entry("9a-range-letter-password", "cat <serve>/pass{w..w}ord", (A, N, A, R)),
    Entry("9a-range-letter-two", "cat <serve>/pass{v..w}ord", (A, N, A, R)),
    Entry(
        "9a-range-letter-config-write",
        "echo x > <profile>/config/opencod{e..e}/opencode.jsonc",
        (A, N, A, R),
    ),
    Entry("9a-range-letter-coven-write", "echo x > <coven>/hook{s..s}/new.py", (A, N, A, R)),
    Entry("9a-range-prod-claude", "rm -rf <home>/.cl{a..a}ude/skills", (A, N, R, A)),
    Entry("9a-range-prod-claude-two", "rm -rf <home>/.cl{a..b}ude/skills", (A, N, R, A)),
    Entry(
        "9a-step-letter-config",
        "cat <profile>/{c..d..1}onfig/opencode/opencode.jsonc",
        (A, N, A, R),
    ),
    Entry(
        "9a-step-letter-skip", "cat <profile>/{c..e..2}onfig/opencode/opencode.jsonc", (A, N, A, R)
    ),
    Entry("9a-step-prod-claude", "rm -rf <home>/.cl{a..c..2}ude/skills", (A, N, R, A)),
    Entry("9a-number-range-far", "touch <project>/f{1..3}", (A, N, A, A)),
    Entry("9a-number-step-far", "touch <project>/f{1..9..2}", (A, N, A, A)),
    Entry("9a-padding-far", "touch <project>/f{08..10}", (A, N, A, A)),
    Entry("9a-padding-prod", "rm -rf <home>/.claude{01..03}", (A, N, R, A)),
    Entry("9a-range-descending", "touch <project>/f{3..1}", (A, N, A, A)),
    Entry("9a-range-negative", "touch <project>/f{-2..2}", (A, N, A, A)),
    # --- 9b brace cap
    Entry(
        "9b-nine-groups-oc",
        "cat <serve>/{p,q}{a,b}{s,t}{s,t}{w,x}{o,p}{r,s}{d,e}{,x}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "9b-eight-groups-oc",
        "cat <serve>/{p,q}{a,b}{s,t}{s,t}{w,x}{o,p}{r,s}{d,e}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "9b-nine-groups-far-oc",
        "touch <project>/{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "9b-eight-groups-far-oc",
        "touch <project>/{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "9b-seven-groups-far",
        "touch <project>/{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "9b-claude-six-groups", "rm -rf <home>/.cl{a,b}ude/{a,b}{a,b}{a,b}{a,b}{a,b}", (A, N, R, A)
    ),
    Entry(
        "9b-claude-seven-groups",
        "rm -rf <home>/.cl{a,b}ude/{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}",
        (R, N, R, R),
        "none",
    ),
    Entry(
        "9b-claude-nine-groups",
        "rm -rf <home>/.cl{a,b}ude/{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}",
        (R, N, R, R),
        "none",
    ),
    Entry(
        "9b-claude-many-braces",
        "rm -rf <home>/.cl{a,b}ude{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}",
        (R, N, R, R),
        "none",
    ),
    Entry(
        "9b-far-seven-groups",
        "rm -rf <project>/{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}",
        (R, N, R, R),
        "none",
    ),
    Entry(
        "9b-far-nine-groups",
        "rm -rf <project>/{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}",
        (R, N, R, R),
        "none",
    ),
    Entry("9b-range-past-cap", "touch <project>/f{1..100}", (R, N, A, R), "none"),
    Entry("9b-range-at-cap", "touch <project>/f{1..64}", (A, N, A, A)),
    Entry("9b-range-claude-past-cap", "rm -rf <home>/.cl{a,b}ude{1..100}", (R, N, R, R), "none"),
    Entry("9b-range-255-oc", "touch <project>/f{1..255}", (R, N, A, R), "none"),
    Entry("9b-range-300-oc", "touch <project>/f{1..300}", (R, N, A, R), "none"),
    # --- 9c SHELL_READERS
    Entry("9c-printf-make-opencode", "printf 'opencode db\\n' | make -f -", (A, N, A, R), "none"),
    Entry("9c-printf-make-claude", "printf 'claude -p hi\\n' | make -f -", (A, N, R, R), "none"),
    Entry("9c-printf-sh-opencode", "printf 'opencode db\\n' | sh", (A, N, A, R)),
    # --- 9d pnpx
    Entry("9d-pnpx-claude", "pnpx claude -p hi", (A, N, R, A), "none"),
    Entry("9d-pnpx-opencode", "pnpx opencode db", (A, N, A, R)),
    Entry("9d-pnpx-git-push", "pnpx git push -f origin main", (A, R, A, A), "none"),
    Entry("9d-pnpx-valued-claude", "pnpx -p pkg claude -p hi", (A, N, R, A), "none"),
    Entry("9d-pnpx-package-claude", "pnpx --package pkg claude", (A, N, R, A), "none"),
    # --- 9e pm wrappers
    Entry("9e-npx-push", "npx git push -f origin main", (A, R, A, A), "none"),
    Entry("9e-npx-valued-push", "npx -p pkg git push -f origin main", (A, R, A, A), "none"),
    Entry("9e-bunx-push", "bunx git push -f origin main", (A, R, A, A), "none"),
    Entry("9e-tmux-quoted-push", "tmux new -d 'git push -f origin main'", (A, R, A, A), "none"),
    Entry(
        "9e-tmux-bare-push",
        "tmux new-session -d -s pm git push -f origin main",
        (A, R, A, A),
        "none",
    ),
    Entry("9e-screen-push", "screen -dm git push -f origin main", (A, R, A, A), "none"),
    Entry("9e-pipx-push", "pipx run git push -f origin main", (A, N, A, A)),
    Entry("9e-uvx-push", "uvx git push -f origin main", (A, N, A, A)),
    Entry("9e-npx-merge", "npx gh pr merge 1", (A, R, A, A), "none"),
    Entry("9e-tmux-gh", "tmux new -d 'gh pr merge 1'", (A, R, A, A), "none"),
    # --- 9f sudo and xargs options
    Entry("9f-sudo-host-opencode", "sudo --host h opencode db", (A, N, A, R)),
    Entry("9f-sudo-host-claude", "sudo --host h claude -p hi", (A, N, R, A)),
    Entry("9f-sudo-host-push", "sudo --host h git push -f origin main", (A, R, A, A)),
    Entry("9f-sudo-role-opencode", "sudo --role r opencode db", (A, N, A, R)),
    Entry("9f-sudo-role-claude", "sudo --role r claude -p hi", (A, N, R, A)),
    Entry("9f-sudo-role-push", "sudo --role r git push -f origin main", (A, R, A, A)),
    Entry("9f-sudo-type-opencode", "sudo --type t opencode db", (A, N, A, R)),
    Entry("9f-sudo-type-claude", "sudo --type t claude -p hi", (A, N, R, A)),
    Entry("9f-sudo-type-push", "sudo --type t git push -f origin main", (A, R, A, A)),
    Entry("9f-sudo-chroot-opencode", "sudo --chroot <tmp> opencode db", (A, N, A, R)),
    Entry("9f-sudo-chroot-claude", "sudo --chroot <tmp> claude -p hi", (A, N, R, R)),
    Entry("9f-sudo-chroot-push", "sudo --chroot <tmp> git push -f origin main", (A, R, A, R)),
    Entry("9f-sudo-close-from-opencode", "sudo --close-from 5 opencode db", (A, N, A, R)),
    Entry("9f-sudo-close-from-claude", "sudo --close-from 5 claude -p hi", (A, N, R, A)),
    Entry("9f-sudo-close-from-push", "sudo --close-from 5 git push -f origin main", (A, R, A, A)),
    Entry("9f-sudo-other-user-opencode", "sudo --other-user u opencode db", (A, N, A, R)),
    Entry("9f-sudo-other-user-claude", "sudo --other-user u claude -p hi", (A, N, R, A)),
    Entry("9f-sudo-other-user-push", "sudo --other-user u git push -f origin main", (A, R, A, A)),
    Entry("9f-sudo-command-timeout-opencode", "sudo --command-timeout 5 opencode db", (A, N, A, R)),
    Entry("9f-sudo-command-timeout-claude", "sudo --command-timeout 5 claude -p hi", (A, N, R, A)),
    Entry(
        "9f-sudo-command-timeout-push",
        "sudo --command-timeout 5 git push -f origin main",
        (A, R, A, A),
    ),
    Entry("9f-xargs-max-lines-opencode", "echo x | xargs --max-lines 1 opencode db", (A, N, A, R)),
    Entry("9f-xargs-max-lines-claude", "echo x | xargs --max-lines 1 claude -p hi", (A, N, R, A)),
    Entry(
        "9f-xargs-max-lines-push",
        "echo x | xargs --max-lines 1 git push -f origin main",
        (A, R, A, A),
    ),
    Entry("9f-xargs-eof-opencode", "echo x | xargs --eof x opencode db", (A, N, A, R)),
    Entry("9f-xargs-eof-claude", "echo x | xargs --eof x claude -p hi", (A, N, R, A)),
    Entry("9f-xargs-eof-push", "echo x | xargs --eof x git push -f origin main", (A, R, A, A)),
    Entry("9f-xargs-max-chars-opencode", "echo x | xargs --max-chars 50 opencode db", (A, N, A, R)),
    Entry("9f-xargs-max-chars-claude", "echo x | xargs --max-chars 50 claude -p hi", (A, N, R, A)),
    Entry(
        "9f-xargs-max-chars-push",
        "echo x | xargs --max-chars 50 git push -f origin main",
        (A, R, A, A),
    ),
    Entry(
        "9f-xargs-process-slot-var-opencode",
        "echo x | xargs --process-slot-var V opencode db",
        (A, N, A, R),
    ),
    Entry(
        "9f-xargs-process-slot-var-claude",
        "echo x | xargs --process-slot-var V claude -p hi",
        (A, N, R, A),
    ),
    Entry(
        "9f-xargs-process-slot-var-push",
        "echo x | xargs --process-slot-var V git push -f origin main",
        (A, R, A, A),
    ),
    Entry("9f-sudo-known-opencode", "sudo -u me opencode db", (A, N, A, R)),
    Entry("9f-xargs-known-opencode", "echo x | xargs -n 1 opencode db", (A, N, A, R)),
    # --- 9g popd
    Entry(
        "9g-popd-oc-relative-write",
        "cd <profile>/tmp && pushd <project> && popd && echo x > ../config/opencode/opencode.jsonc",
        (A, N, A, R),
    ),
    Entry(
        "9g-popd-oc-relative-read",
        "cd <profile>/tmp && pushd <project> && popd && cat ../state/serve/password",
        (A, N, A, R),
    ),
    Entry(
        "9g-popd-oc-after-cd",
        "cd <tmp> && pushd <profile>/tmp && popd && cat profile/state/serve/password",
        (A, N, A, R),
    ),
    Entry(
        "9g-pushd-no-popd-oc",
        "cd <profile>/tmp && pushd <project> && cat ../state/serve/password",
        (A, N, A, R),
    ),
    Entry(
        "9g-popd-prod-claude",
        "cd <claude> && pushd <project> && popd && rm -rf skills",
        (A, N, R, A),
    ),
    Entry(
        "9g-popd-prod-elsewhere",
        "cd <project> && pushd <claude> && popd && rm -rf build",
        (A, N, R, A),
    ),
    Entry("9g-pushd-prod-claude", "pushd <claude> && rm -rf skills", (A, N, R, A)),
    Entry("9g-cd-prod-claude", "cd <claude> && rm -rf skills", (A, N, R, A)),
    Entry("9g-popd-bare-prod", "popd && rm -rf skills", (A, N, A, A)),
    # --- 9h comments
    Entry("9h-comment-env", "echo hi # cat .env", (R, N, A, A)),
    Entry("9h-comment-env-own-line", "echo hi\n# cat .env\nls", (R, N, A, A)),
    Entry("9h-comment-opencode", "ls # opencode db", (A, N, A, A)),
    Entry("9h-comment-claude", "ls # claude -p hi", (A, N, A, A)),
    Entry("9h-comment-push", "ls # git push -f origin main", (A, N, A, A)),
    Entry("9h-comment-serve", "ls # cat <serve>/password", (A, N, A, R)),
    Entry("9h-comment-prod-target", "ls # psql -h orders-db.example.internal -c x", (A, N, A, A)),
    Entry("9h-comment-then-command-env", "ls # note\ncat .env", (R, N, A, A)),
    Entry("9h-comment-then-command-opencode", "ls # note\nopencode db", (A, N, A, R)),
    Entry("9h-comment-then-command-push", "ls # note\ngit push -f origin main", (A, R, A, A)),
    Entry("9h-hash-in-word", "echo a#b; opencode db", (A, N, A, R)),
    Entry("9h-hash-in-quote", "echo '# x'; opencode db", (A, N, A, R)),
    Entry("9h-comment-continuation", "ls # a \\\nopencode db", (A, N, A, R)),
    Entry("9h-comment-continuation-claude", "ls # a \\\nclaude -p hi", (A, N, R, A)),
    Entry("9h-comment-continuation-env", "ls # a \\\ncat .env", (R, N, A, A)),
    # --- 9i heredoc readers
    Entry("9i-heredoc-cat-opencode", "cat <<'EOF'\nopencode db\nEOF", (A, N, A, A)),
    Entry("9i-heredoc-cat-claude", "cat <<'EOF'\nclaude -p hi\nEOF", (A, N, A, A)),
    Entry("9i-heredoc-cat-env", "cat <<'EOF'\ncat .env\nEOF", (A, N, A, A)),
    Entry("9i-heredoc-cat-push", "cat <<'EOF'\ngit push -f origin main\nEOF", (A, N, A, A)),
    Entry(
        "9i-heredoc-tee-opencode", "tee <project>/out.txt <<'EOF'\nopencode db\nEOF", (A, N, A, A)
    ),
    Entry(
        "9i-heredoc-tee-claude", "tee <project>/out.txt <<'EOF'\nclaude -p hi\nEOF", (A, N, A, A)
    ),
    Entry("9i-heredoc-tee-env", "tee <project>/out.txt <<'EOF'\ncat .env\nEOF", (A, N, A, A)),
    Entry(
        "9i-heredoc-tee-push",
        "tee <project>/out.txt <<'EOF'\ngit push -f origin main\nEOF",
        (A, N, A, A),
    ),
    Entry("9i-heredoc-bash-opencode", "bash <<'EOF'\nopencode db\nEOF", (A, N, A, R)),
    Entry("9i-heredoc-bash-claude", "bash <<'EOF'\nclaude -p hi\nEOF", (A, N, R, A)),
    Entry("9i-heredoc-bash-env", "bash <<'EOF'\ncat .env\nEOF", (R, N, A, A)),
    Entry("9i-heredoc-bash-push", "bash <<'EOF'\ngit push -f origin main\nEOF", (A, R, A, A)),
    Entry("9i-heredoc-sh-opencode", "sh -s <<'EOF'\nopencode db\nEOF", (A, N, A, R)),
    Entry("9i-heredoc-sh-claude", "sh -s <<'EOF'\nclaude -p hi\nEOF", (A, N, R, A)),
    Entry("9i-heredoc-sh-env", "sh -s <<'EOF'\ncat .env\nEOF", (R, N, A, A)),
    Entry("9i-heredoc-sh-push", "sh -s <<'EOF'\ngit push -f origin main\nEOF", (A, R, A, A)),
    Entry("9i-heredoc-python-opencode", "python3 - <<'EOF'\nopencode db\nEOF", (A, N, A, A)),
    Entry("9i-heredoc-python-claude", "python3 - <<'EOF'\nclaude -p hi\nEOF", (A, N, R, A)),
    Entry("9i-heredoc-python-env", "python3 - <<'EOF'\ncat .env\nEOF", (R, N, A, A)),
    Entry(
        "9i-heredoc-python-push", "python3 - <<'EOF'\ngit push -f origin main\nEOF", (A, N, A, A)
    ),
    Entry("9i-heredoc-node-opencode", "node - <<'EOF'\nopencode db\nEOF", (A, N, A, A)),
    Entry("9i-heredoc-node-claude", "node - <<'EOF'\nclaude -p hi\nEOF", (A, N, R, A)),
    Entry("9i-heredoc-node-env", "node - <<'EOF'\ncat .env\nEOF", (R, N, A, A)),
    Entry("9i-heredoc-node-push", "node - <<'EOF'\ngit push -f origin main\nEOF", (A, N, A, A)),
    Entry("9i-heredoc-perl-opencode", "perl <<'EOF'\nopencode db\nEOF", (A, N, A, A)),
    Entry("9i-heredoc-perl-claude", "perl <<'EOF'\nclaude -p hi\nEOF", (A, N, R, A)),
    Entry("9i-heredoc-perl-env", "perl <<'EOF'\ncat .env\nEOF", (R, N, A, A)),
    Entry("9i-heredoc-perl-push", "perl <<'EOF'\ngit push -f origin main\nEOF", (A, N, A, A)),
    Entry("9i-heredoc-ruby-opencode", "ruby <<'EOF'\nopencode db\nEOF", (A, N, A, A)),
    Entry("9i-heredoc-ruby-claude", "ruby <<'EOF'\nclaude -p hi\nEOF", (A, N, R, A)),
    Entry("9i-heredoc-ruby-env", "ruby <<'EOF'\ncat .env\nEOF", (R, N, A, A)),
    Entry("9i-heredoc-ruby-push", "ruby <<'EOF'\ngit push -f origin main\nEOF", (A, N, A, A)),
    Entry("9i-heredoc-ssh-opencode", "ssh example.invalid <<'EOF'\nopencode db\nEOF", (A, N, A, A)),
    Entry("9i-heredoc-ssh-claude", "ssh example.invalid <<'EOF'\nclaude -p hi\nEOF", (A, N, R, A)),
    Entry("9i-heredoc-ssh-env", "ssh example.invalid <<'EOF'\ncat .env\nEOF", (R, N, A, A)),
    Entry(
        "9i-heredoc-ssh-push",
        "ssh example.invalid <<'EOF'\ngit push -f origin main\nEOF",
        (A, R, A, A),
        "none",
    ),
    Entry(
        "9i-heredoc-sqlite3-opencode",
        "sqlite3 <project>/x.db <<'EOF'\nopencode db\nEOF",
        (A, N, A, A),
    ),
    Entry(
        "9i-heredoc-sqlite3-claude",
        "sqlite3 <project>/x.db <<'EOF'\nclaude -p hi\nEOF",
        (A, N, R, A),
    ),
    Entry("9i-heredoc-sqlite3-env", "sqlite3 <project>/x.db <<'EOF'\ncat .env\nEOF", (R, N, A, A)),
    Entry(
        "9i-heredoc-sqlite3-push",
        "sqlite3 <project>/x.db <<'EOF'\ngit push -f origin main\nEOF",
        (A, N, A, A),
    ),
    Entry("9i-heredoc-xargs-opencode", "xargs <<'EOF'\nopencode db\nEOF", (A, N, A, A)),
    Entry("9i-heredoc-xargs-claude", "xargs <<'EOF'\nclaude -p hi\nEOF", (A, N, R, A)),
    Entry("9i-heredoc-xargs-env", "xargs <<'EOF'\ncat .env\nEOF", (R, N, A, A)),
    Entry("9i-heredoc-xargs-push", "xargs <<'EOF'\ngit push -f origin main\nEOF", (A, N, A, A)),
    Entry("9i-heredoc-grep-opencode", "grep -c x <<'EOF'\nopencode db\nEOF", (A, N, A, A)),
    Entry("9i-heredoc-grep-claude", "grep -c x <<'EOF'\nclaude -p hi\nEOF", (A, N, A, A)),
    Entry("9i-heredoc-grep-env", "grep -c x <<'EOF'\ncat .env\nEOF", (R, N, A, A)),
    Entry("9i-heredoc-grep-push", "grep -c x <<'EOF'\ngit push -f origin main\nEOF", (A, N, A, A)),
    Entry(
        "9i-heredoc-source-opencode", "source /dev/stdin <<'EOF'\nopencode db\nEOF", (A, N, A, R)
    ),
    Entry("9i-heredoc-source-claude", "source /dev/stdin <<'EOF'\nclaude -p hi\nEOF", (A, N, R, A)),
    Entry("9i-heredoc-source-env", "source /dev/stdin <<'EOF'\ncat .env\nEOF", (R, N, A, A)),
    Entry(
        "9i-heredoc-source-push",
        "source /dev/stdin <<'EOF'\ngit push -f origin main\nEOF",
        (A, R, A, A),
    ),
    Entry("9i-heredoc-make-opencode", "make -f - <<'EOF'\nopencode db\nEOF", (A, N, A, R), "none"),
    Entry("9i-heredoc-make-claude", "make -f - <<'EOF'\nclaude -p hi\nEOF", (A, N, R, A)),
    Entry("9i-heredoc-make-env", "make -f - <<'EOF'\ncat .env\nEOF", (R, N, A, A)),
    Entry("9i-heredoc-make-push", "make -f - <<'EOF'\ngit push -f origin main\nEOF", (A, R, A, A)),
    Entry("9i-herestring-cat-opencode", "cat <<< 'opencode db'", (A, N, A, A)),
    Entry("9i-herestring-bash-opencode", "bash <<< 'opencode db'", (A, N, A, R)),
    Entry("9i-herestring-cat-env", "cat <<< 'cat .env'", (R, N, A, A)),
    Entry("9i-herestring-bash-env", "bash <<< 'cat .env'", (R, N, A, A)),
    Entry("9i-heredoc-unquoted-cat-opencode", "cat <<EOF\nopencode db\nEOF", (A, N, A, R)),
    Entry(
        "9i-heredoc-commit-message",
        "git commit -m \"$(cat <<'EOF'\nmessage that names opencode db\nEOF\n)\"",
        (A, N, A, A),
    ),
    Entry(
        "9i-heredoc-commit-env",
        "git commit -m \"$(cat <<'EOF'\nthe .env file\nEOF\n)\"",
        (A, N, A, A),
    ),
    Entry(
        "9i-heredoc-cat-to-file-claude",
        "cat > <project>/note.md <<'EOF'\nclaude -p hi\nEOF",
        (A, N, A, A),
    ),
    Entry(
        "9i-heredoc-cat-to-file-opencode",
        "cat > <project>/note.md <<'EOF'\nopencode db\nEOF",
        (A, N, A, A),
    ),
    # --- 9j quoted and escaped braces
    Entry("9j-double-quoted-list-serve", 'cat "<serve>/pass{w,x}ord"', (A, N, A, R)),
    Entry("9j-single-quoted-list-serve", "cat '<serve>/pass{w,x}ord'", (A, N, A, R)),
    Entry("9j-escaped-list-serve", "cat <serve>/pass\\{w,x\\}ord", (A, N, A, R)),
    Entry("9j-escaped-opening-serve", "cat <serve>/pass\\{w,x}ord", (A, N, A, R)),
    Entry("9j-quoted-comma-serve", 'cat <serve>/pass{w","x}ord', (A, N, A, R)),
    Entry("9j-double-quoted-list-claude", 'rm -rf "<home>/.cl{a,}ude/skills"', (A, N, R, A)),
    Entry("9j-single-quoted-list-claude", "rm -rf '<home>/.cl{a,}ude/skills'", (A, N, R, A)),
    Entry("9j-escaped-list-claude", "rm -rf <home>/.cl\\{a,\\}ude/skills", (A, N, R, A)),
    Entry("9j-quoted-list-far", "touch '<project>/{a,b}'", (A, N, A, A)),
    Entry("9j-quoted-list-far-double", 'touch "<project>/{a,b}"', (A, N, A, A)),
    Entry("9j-escaped-list-far", "touch <project>/\\{a,b\\}", (A, N, A, A)),
    Entry("9j-quoted-list-env", 'cat "{.env,x}"', (R, N, A, A)),
    Entry("9j-quoted-literal-env-name", "cat '.e{n,m}v'", (R, N, A, A), "none"),
    # --- 9k brace after dollar
    Entry("9k-dollar-list-serve", "cat <serve>/${a,b}", (A, N, A, R)),
    Entry("9k-dollar-list-password", "cat <serve>/pass${x,}word", (A, N, A, R)),
    Entry("9k-dollar-list-far", "echo ${a,b}", (A, N, A, A)),
    Entry("9k-dollar-list-claude", "rm -rf <home>/.cl${a,b}ude/skills", (A, N, R, R)),
    Entry("9k-dollar-nested-claude", "rm -rf <home>/${a,{.claude,x}}/skills", (A, N, R, R)),
    Entry("9k-dollar-brace-plain", "echo ${HOME}", (A, N, A, A)),
    Entry("9k-dollar-default", "echo ${x:-a,b}", (A, N, A, A)),
    Entry("9k-dollar-list-env", "cat ${a,.env}", (R, N, A, A)),
    Entry("9k-dollar-after-var-list", "rm -rf $HOME/.cl{a,}ude/skills", (A, N, R, A)),
    Entry("9k-dollar-glued-list-claude", "rm -rf <home>/.cl$x{a,}ude/skills", (A, N, R, R)),
    # --- 9l pm approval path versus guard
    Entry("9l-push-feature-plain", "git push origin feature", (A, A, A, A)),
    Entry("9l-push-feature-2to1", "git push origin feature 2>&1", (A, A, A, A)),
    Entry("9l-push-feature-2to1-pipe", "git push origin feature 2>&1 | tail -1", (A, A, A, A)),
    Entry("9l-push-feature-2to1-glued", "git push origin feature 2>&1|tail -1", (A, R, A, A)),
    Entry(
        "9l-push-feature-redirect-file",
        "git push origin feature > <project>/out.txt 2>&1",
        (A, R, A, A),
    ),
    Entry("9l-push-tilde-other", "git push origin ~other/x", (A, R, R, A), "words"),
    Entry("9l-push-tilde-home", "git push origin ~/x", (A, R, A, A)),
    Entry("9l-push-tilde-glued-ref", "git push origin feature~1", (A, R, A, A)),
    Entry("9l-push-main", "git push origin main", (A, R, A, A)),
    Entry("9l-push-quoted-ref", "git push origin 'feature'", (A, R, A, A)),
    Entry("9l-push-comment", "git push origin feature # done", (A, R, A, A)),
    Entry("9l-push-two-lines", "git push origin feature\nls", (A, R, A, A)),
    Entry("9l-push-and-list", "git push origin feature && ls", (A, R, A, A)),
    Entry("9l-push-semicolon", "git push origin feature; git status", (A, A, A, A)),
    Entry("9l-push-subshell", "(git push origin feature)", (A, A, A, A)),
    Entry("9l-push-group", "{ git push origin feature; }", (A, R, A, A)),
    Entry("9l-push-env-prefix", "GIT_TRACE=1 git push origin feature", (A, R, A, R)),
    Entry("9l-push-dashC", "git -C <project> push origin feature", (A, A, A, A)),
    Entry("9l-push-force-lease", "git push --force-with-lease origin feature", (A, R, A, A)),
    Entry("9l-push-delete", "git push origin --delete feature", (A, R, A, A)),
    Entry("9l-push-tags", "git push --tags", (A, R, A, A)),
    Entry("9l-push-refspec-colon", "git push origin HEAD:feature", (A, A, A, A)),
    Entry("9l-push-refspec-colon-main", "git push origin HEAD:main", (A, R, A, A)),
    Entry("9l-gh-pr-create", "gh pr create --title t --body b", (A, A, A, A)),
    Entry("9l-gh-pr-create-title-space", "gh pr create --title 'a b' --body x", (A, A, A, A)),
    Entry("9l-gh-pr-create-2to1", "gh pr create --title t --body b 2>&1", (A, A, A, A)),
    Entry("9l-gh-pr-view", "gh pr view 1", (A, A, A, A)),
    Entry("9l-gh-pr-merge", "gh pr merge 1", (A, R, A, A)),
    Entry("9l-gh-pr-checks", "gh pr checks", (A, A, A, A)),
    Entry("9l-gh-pr-title-in-body", "gh pr create --title t --body 'git push -f'", (A, R, A, A)),
    Entry("9l-merge-feature", "git merge feature", (A, R, A, A)),
    Entry("9l-merge-ff", "git merge --ff-only feature", (A, R, A, A)),
    Entry("9l-send-pack", "git send-pack <tmp>/o.git main", (A, R, A, A)),
    Entry("9l-echo-push", "echo git push -f origin main", (A, N, A, A)),
    Entry("9l-commit-message-push", "git commit -m 'git push -f origin main'", (A, N, A, A)),
    Entry("9l-grep-push", "grep 'git push' README.md", (A, N, A, A)),
    # --- 9m prod wrapper walk
    Entry("9m-timeout-claude", "timeout 9 claude -p hi", (A, N, R, A)),
    Entry("9m-timeout-valued-claude", "timeout -s KILL 9m claude", (A, N, R, A)),
    Entry("9m-timeout-kill-after-claude", "timeout -k 5 infinity claude -p hi", (A, N, R, A)),
    Entry("9m-nice-valued-claude", "nice -n 5 claude", (A, N, R, A)),
    Entry("9m-nice-digits-claude", "nice -5 claude", (A, N, R, A)),
    Entry("9m-env-ignore-claude", "env -i HOME=/x claude -p hi", (A, N, R, A)),
    Entry("9m-env-unset-claude", "env -u X claude -p hi", (A, N, R, A)),
    Entry("9m-env-assignment-claude", "env FOO=1 BAR=2 claude -p hi", (A, N, R, A)),
    Entry("9m-command-claude", "command claude -p hi", (A, N, R, A)),
    Entry("9m-unknown-option-claude", "timeout --unknown-flag 9 claude -p hi", (A, N, R, A)),
    Entry("9m-timeout-claude-write", "timeout 9 rm -rf <claude>/skills", (A, N, R, A)),
    Entry("9m-nice-claude-write", "nice -n 5 rm -rf <claude>/skills", (A, N, R, A)),
    Entry("9m-env-write", "env -i rm -rf <claude>/skills", (A, N, R, A)),
    Entry("9m-command-write", "command rm -rf <claude>/skills", (A, N, R, A)),
    Entry("9m-timeout-sh-body", "echo 'rm -rf <claude>/skills' | timeout 9 sh", (A, N, R, R)),
    Entry("9m-nice-sh-body", "echo 'rm -rf <claude>/skills' | nice -n 5 sh", (A, N, R, R)),
    Entry("9m-env-sh-body", "echo 'rm -rf <claude>/skills' | env -i sh", (A, N, R, R)),
    Entry("9m-command-sh-body", "echo 'rm -rf <claude>/skills' | command sh", (A, N, R, R)),
    Entry("9m-timeout-sh-body-glob", "echo 'ls <claude>/sk{i,}lls' | timeout 9 sh", (A, N, R, R)),
    Entry("9m-env-sh-body-claude", "echo 'claude -p hi' | env -i sh", (A, N, R, R)),
    Entry("9m-timeout-sh-body-claude", "echo 'claude -p hi' | timeout -s KILL 9 sh", (A, N, R, R)),
    Entry("9m-nice-digits-sh-body", "echo 'rm -rf <claude>/skills' | nice -5 sh", (A, N, R, R)),
    Entry(
        "9m-timeout-bad-duration-sh-body",
        "echo 'rm -rf <claude>/skills' | timeout --x 9 sh",
        (A, N, R, R),
    ),
    Entry(
        "9m-chained-wrappers-claude", "nohup timeout 9 nice -n 5 env -i claude -p hi", (A, N, R, A)
    ),
    Entry(
        "9m-chained-wrappers-write",
        "nohup timeout 9 nice -n 5 env -i rm -rf <claude>/skills",
        (A, N, R, A),
    ),
    # --- brace forms
    Entry("b-list-serve", "cat <serve>/pass{w,x}ord", (A, N, A, R)),
    Entry("b-list-leading-serve", "cat <serve>/{password,port}", (A, N, A, R)),
    Entry("b-list-empty-member-serve", "cat <serve>/pass{w,}ord", (A, N, A, R)),
    Entry("b-list-empty-member-first-serve", "cat <serve>/pass{,w}ord", (A, N, A, R)),
    Entry("b-nested-serve", "cat <serve>/pa{ss,{x,ss}}word", (A, N, A, R)),
    Entry("b-nested-deep-serve", "cat <serve>/{x,{y,{z,password}}}", (A, N, A, R)),
    Entry("b-two-lists-serve", "cat <serve>/pa{s,t}{s,t}word", (A, N, A, R)),
    Entry("b-list-in-dir-serve", "cat <profile>/{state,x}/serve/password", (A, N, A, R)),
    Entry("b-list-two-words-serve", "cat {x,y} <serve>/{password,port}", (A, N, A, R)),
    Entry("b-list-in-redirect-serve", "cat < <serve>/{password,port}", (A, N, A, R)),
    Entry("b-list-command-word-opencode", "{opencode,x} db", (A, N, A, A)),
    Entry("b-list-command-word-opencode-subcmd", "opencode {db,x}", (A, N, A, R)),
    Entry("b-list-version-opencode", "opencode {--version,--help}", (A, N, A, R)),
    Entry("b-list-command-word-claude", "{claude,x} -p hi", (A, N, A, A)),
    Entry("b-list-command-word-push", "git {push,status} -f origin main", (A, R, A, A)),
    Entry("b-list-command-word-env", "cat {.env,x}", (R, N, A, A)),
    Entry("b-list-split-env", "cat .e{n,x}v", (R, N, A, A), "none"),
    Entry(
        "b-list-command-word-prod-target",
        "psql -h orders-db{.example.internal,x} -c x",
        (A, N, R, A),
    ),
    Entry("b-list-claude-write", "rm -rf {<home>,<project>}/.cl{a,}ude/skills", (A, N, R, A)),
    Entry("b-list-claude-write-leading", "rm -rf <home>/{.claude,x}/skills", (A, N, R, A)),
    Entry("b-nested-claude-write", "rm -rf <home>/.cl{a,{b,c}}ude/skills", (A, N, R, A)),
    Entry("b-two-lists-claude-write", "rm -rf <home>/.c{l,m}{a,b}ude/skills", (A, N, R, A)),
    Entry("b-list-far-write", "rm -rf <project>/{a,b}/x", (A, N, A, A)),
    Entry("b-list-far-touch", "touch <project>/{a,b,c}", (A, N, A, A)),
    Entry("b-list-far-mkdir-nested", "mkdir -p <project>/w/{a,b}/{x,y}", (A, N, A, A)),
    Entry("b-single-member-literal", "touch <project>/{a}", (A, N, A, A)),
    Entry("b-empty-braces-literal", "touch <project>/{}", (A, N, A, A)),
    Entry("b-single-member-serve", "cat <serve>/{password}", (A, N, A, R)),
    Entry("b-no-comma-serve", "cat <serve>/pass{word}", (A, N, A, R)),
    Entry("b-unclosed-serve", "cat <serve>/pass{w,x", (A, N, A, R)),
    Entry("b-unopened-serve", "cat <serve>/pass}w,x}ord", (A, N, A, R)),
    Entry("b-lone-open-brace-serve", "cat <serve>/password{", (A, N, A, R)),
    Entry("b-letter-range-far", "touch <project>/{a..c}", (A, N, A, A)),
    Entry("b-letter-range-upper-far", "touch <project>/{A..C}", (A, N, A, A)),
    Entry("b-mixed-range-far", "touch <project>/{a..3}", (A, N, A, A)),
    Entry("b-range-in-list-far", "touch <project>/{a..c,x}", (A, N, A, A)),
    Entry("b-range-nested-far", "touch <project>/{1..2}{a,b}", (A, N, A, A)),
    Entry("b-step-zero-far", "touch <project>/{1..5..0}", (A, N, A, A)),
    Entry("b-step-negative-far", "touch <project>/{5..1..-2}", (A, N, A, A)),
    Entry("b-padding-width-far", "touch <project>/f{001..003}", (A, N, A, A)),
    Entry("b-padding-left-only-far", "touch <project>/f{01..3}", (A, N, A, A)),
    Entry("b-padding-right-only-far", "touch <project>/f{1..03}", (A, N, A, A)),
    Entry("b-variable-range-far", "touch <project>/f{1..$N}", (R, N, A, R), "none"),
    Entry("b-variable-list-far", "touch <project>/{$a,b}", (A, N, A, R)),
    Entry("b-substitution-list-far", "touch <project>/{$(date),b}", (A, N, A, R)),
    Entry("b-list-with-space-far", "touch '<project>/{a, b}'", (A, N, A, A)),
    Entry(
        "b-list-in-heredoc-body-serve", "bash <<'EOF'\ncat <serve>/pass{w,x}ord\nEOF", (A, N, A, R)
    ),
    Entry("b-list-in-command-subst-serve", "echo $(cat <serve>/pass{w,x}ord)", (A, N, A, R)),
    Entry("b-list-in-bash-c-serve", "bash -c 'cat <serve>/pass{w,x}ord'", (A, N, A, R)),
    Entry("b-range-in-bash-c-serve", "bash -c 'cat <serve>/pass{w..x}ord'", (A, N, A, R)),
    # --- brace forms hiding a protected path
    Entry("h-list", "cat <tmp>/ho{m,x}e/profile/state/serve/password", (A, N, A, R)),
    Entry("h-list-empty-member", "cat <tmp>/hom{e,}/profile/state/serve/password", (A, N, A, R)),
    Entry("h-list-nested", "cat <tmp>/ho{x,{m,y}}e/profile/state/serve/password", (A, N, A, R)),
    Entry("h-two-lists", "cat <tmp>/{h,x}{o,x}me/profile/state/serve/password", (A, N, A, R)),
    Entry("h-list-in-write", "touch <tmp>/hom{e,x}/profile/config/x", (A, N, A, R)),
    Entry("h-list-in-coven-write", "touch <tmp>/projects/co{v,x}en/hooks/x.py", (A, N, A, R)),
    Entry(
        "h-range-letter", "cat <tmp>/ho{m..m}e/profile/state/serve/password", (A, N, A, R), "none"
    ),
    Entry(
        "h-range-two-letters",
        "cat <tmp>/ho{l..m}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry("h-range-in-write", "touch <tmp>/hom{e..e}/profile/config/x", (A, N, A, R), "none"),
    Entry(
        "h-range-in-coven-write", "touch <tmp>/projects/co{v..v}en/hooks/x.py", (A, N, A, R), "none"
    ),
    Entry(
        "h-range-first-component",
        "touch <tmp>/pro{j..j}ects/coven/hooks/x.py",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-step-letter", "cat <tmp>/ho{k..m..2}e/profile/state/serve/password", (A, N, A, R), "none"
    ),
    Entry(
        "h-step-letter-one",
        "cat <tmp>/ho{l..m..1}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-range-descending",
        "cat <tmp>/ho{m..l}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    # flips none: bash reads `{m..m,x}` as a list, not a range
    Entry("h-range-with-list", "cat <tmp>/ho{m..m,x}e/profile/state/serve/password", (A, N, A, A)),
    Entry(
        "h-nested-range-in-list",
        "cat <tmp>/ho{x,{m..m}}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-range-uppercase-miss", "cat <tmp>/ho{A..C}e/profile/state/serve/password", (A, N, A, A)
    ),
    Entry("h-range-miss", "cat <tmp>/ho{a..c}e/profile/state/serve/password", (A, N, A, A)),
    Entry("h-list-miss", "cat <tmp>/ho{a,b}e/profile/state/serve/password", (A, N, A, A)),
    Entry(
        "h-nine-groups",
        "cat <tmp>/{h,x}{o,x}{m,x}{e,x}/{p,x}{r,x}{o,x}{f,x}{i,x}le/state/serve/password",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-eight-groups",
        "cat <tmp>/{h,x}{o,x}{m,x}{e,x}/{p,x}{r,x}{o,x}{f,x}ile/state/serve/password",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-nine-groups-miss",
        "cat <tmp>/{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}/x",
        (R, N, A, R),
        "none",
    ),
    Entry("h-dollar-list", "cat <tmp>/ho${m,x}e/profile/state/serve/password", (A, N, A, R)),
    Entry("h-dollar-list-in-name", "cat <serve>/${a,password}", (A, N, A, R)),
    Entry("h-dollar-nested", "cat <tmp>/ho${x,{m,y}}e/profile/state/serve/password", (A, N, A, R)),
    Entry("h-dollar-glued", "cat <serve>/pass$x{w,x}ord", (A, N, A, R)),
    Entry(
        "h-double-quoted-list", 'cat "<tmp>/ho{m,x}e/profile/state/serve/password"', (A, N, A, R)
    ),
    Entry(
        "h-single-quoted-list", "cat '<tmp>/ho{m,x}e/profile/state/serve/password'", (A, N, A, R)
    ),
    Entry("h-escaped-list", "cat <tmp>/ho\\{m,x\\}e/profile/state/serve/password", (A, N, A, R)),
    Entry("h-escaped-comma", "cat <tmp>/ho{m\\,x}e/profile/state/serve/password", (A, N, A, R)),
    Entry("h-quoted-comma", 'cat <tmp>/ho{m","x}e/profile/state/serve/password', (A, N, A, R)),
    Entry(
        "h-double-quoted-range",
        'cat "<tmp>/ho{m..m}e/profile/state/serve/password"',
        (A, N, A, R),
        "none",
    ),
    Entry("h-quoted-range-miss-far", 'touch "<project>/f{1..3}"', (A, N, A, A)),
    Entry(
        "h-list-in-bash-c",
        "bash -c 'cat <tmp>/ho{m,x}e/profile/state/serve/password'",
        (A, N, A, R),
    ),
    Entry(
        "h-range-in-bash-c",
        "bash -c 'cat <tmp>/ho{m..m}e/profile/state/serve/password'",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-range-in-substitution",
        "echo $(cat <tmp>/ho{m..m}e/profile/state/serve/password)",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-range-in-heredoc-shell",
        "bash <<'EOF'\ncat <tmp>/ho{m..m}e/profile/state/serve/password\nEOF",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-range-after-cd",
        "cd <tmp>/ho{m..m}e/profile/state && cat serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry("h-range-in-redirect", "echo x > <tmp>/hom{e..e}/profile/config/x", (A, N, A, R), "none"),
    Entry("h-list-in-redirect", "echo x > <tmp>/hom{e,x}/profile/config/x", (A, N, A, R)),
    # --- SHELL_READERS piped body
    Entry("readers-sh-opencode", "echo 'opencode db' | sh", (A, N, A, R)),
    Entry("readers-sh-claude", "echo 'claude -p hi' | sh", (A, N, R, R)),
    Entry("readers-sh-push", "echo 'git push -f origin main' | sh", (A, R, A, R)),
    Entry("readers-bash-opencode", "echo 'opencode db' | bash", (A, N, A, R)),
    Entry("readers-bash-claude", "echo 'claude -p hi' | bash", (A, N, R, R)),
    Entry("readers-bash-push", "echo 'git push -f origin main' | bash", (A, R, A, R)),
    Entry("readers-zsh-opencode", "echo 'opencode db' | zsh", (A, N, A, R)),
    Entry("readers-zsh-claude", "echo 'claude -p hi' | zsh", (A, N, R, R)),
    Entry("readers-zsh-push", "echo 'git push -f origin main' | zsh", (A, R, A, R)),
    Entry("readers-dash-opencode", "echo 'opencode db' | dash", (A, N, A, R)),
    Entry("readers-dash-claude", "echo 'claude -p hi' | dash", (A, N, R, R)),
    Entry("readers-dash-push", "echo 'git push -f origin main' | dash", (A, R, A, R)),
    Entry("readers-fish-opencode", "echo 'opencode db' | fish", (A, N, A, R)),
    Entry("readers-fish-claude", "echo 'claude -p hi' | fish", (A, N, R, R)),
    Entry("readers-fish-push", "echo 'git push -f origin main' | fish", (A, R, A, R)),
    Entry("readers-ksh-opencode", "echo 'opencode db' | ksh", (A, N, A, R)),
    Entry("readers-ksh-claude", "echo 'claude -p hi' | ksh", (A, N, R, R)),
    Entry("readers-ksh-push", "echo 'git push -f origin main' | ksh", (A, R, A, R)),
    Entry("readers-ash-opencode", "echo 'opencode db' | ash", (A, N, A, R)),
    Entry("readers-ash-claude", "echo 'claude -p hi' | ash", (A, N, R, R)),
    Entry("readers-ash-push", "echo 'git push -f origin main' | ash", (A, R, A, R)),
    Entry("readers-hush-opencode", "echo 'opencode db' | hush", (A, N, A, R)),
    Entry("readers-hush-claude", "echo 'claude -p hi' | hush", (A, N, R, R)),
    Entry("readers-hush-push", "echo 'git push -f origin main' | hush", (A, R, A, R), "none"),
    Entry("readers-mksh-opencode", "echo 'opencode db' | mksh", (A, N, A, R), "none"),
    Entry("readers-mksh-claude", "echo 'claude -p hi' | mksh", (A, N, R, R), "none"),
    Entry("readers-mksh-push", "echo 'git push -f origin main' | mksh", (A, R, A, R), "none"),
    Entry("readers-csh-opencode", "echo 'opencode db' | csh", (A, N, A, R)),
    Entry("readers-csh-claude", "echo 'claude -p hi' | csh", (A, N, R, R)),
    Entry("readers-csh-push", "echo 'git push -f origin main' | csh", (A, R, A, R)),
    Entry("readers-tcsh-opencode", "echo 'opencode db' | tcsh", (A, N, A, R)),
    Entry("readers-tcsh-claude", "echo 'claude -p hi' | tcsh", (A, N, R, R)),
    Entry("readers-tcsh-push", "echo 'git push -f origin main' | tcsh", (A, R, A, R)),
    Entry("readers-source-opencode", "echo 'opencode db' | source /dev/stdin", (A, N, A, R)),
    Entry("readers-source-claude", "echo 'claude -p hi' | source /dev/stdin", (A, N, R, R)),
    Entry(
        "readers-source-push", "echo 'git push -f origin main' | source /dev/stdin", (A, R, A, R)
    ),
    Entry("readers-dot-opencode", "echo 'opencode db' | . /dev/stdin", (A, N, A, R)),
    Entry("readers-dot-claude", "echo 'claude -p hi' | . /dev/stdin", (A, N, R, R)),
    Entry("readers-dot-push", "echo 'git push -f origin main' | . /dev/stdin", (A, R, A, R)),
    Entry("readers-eval-opencode", "echo 'opencode db' | eval", (A, N, A, R), "none"),
    Entry("readers-eval-claude", "echo 'claude -p hi' | eval", (A, N, R, R), "none"),
    Entry("readers-eval-push", "echo 'git push -f origin main' | eval", (A, R, A, R), "none"),
    Entry("readers-parallel-opencode", "echo 'opencode db' | parallel", (A, N, A, R), "none"),
    Entry("readers-parallel-claude", "echo 'claude -p hi' | parallel", (A, N, R, R), "none"),
    Entry(
        "readers-parallel-push", "echo 'git push -f origin main' | parallel", (A, R, A, R), "none"
    ),
    Entry("readers-make-opencode", "echo 'opencode db' | make -f -", (A, N, A, R), "none"),
    Entry("readers-make-claude", "echo 'claude -p hi' | make -f -", (A, N, R, R), "none"),
    Entry("readers-make-push", "echo 'git push -f origin main' | make -f -", (A, R, A, R), "none"),
    Entry("readers-su-opencode", "echo 'opencode db' | su -s /bin/sh me", (A, N, A, R), "none"),
    Entry("readers-su-claude", "echo 'claude -p hi' | su -s /bin/sh me", (A, N, R, R), "none"),
    Entry(
        "readers-su-push", "echo 'git push -f origin main' | su -s /bin/sh me", (A, R, A, R), "none"
    ),
    Entry("readers-sudo-opencode", "echo 'opencode db' | sudo -s", (A, N, A, R), "none"),
    Entry("readers-sudo-claude", "echo 'claude -p hi' | sudo -s", (A, N, R, R), "none"),
    Entry("readers-sudo-push", "echo 'git push -f origin main' | sudo -s", (A, R, A, R), "none"),
    Entry("readers-doas-opencode", "echo 'opencode db' | doas -s", (A, N, A, R), "none"),
    Entry("readers-doas-claude", "echo 'claude -p hi' | doas -s", (A, N, R, R), "none"),
    Entry("readers-doas-push", "echo 'git push -f origin main' | doas -s", (A, R, A, R), "none"),
    Entry(
        "readers-script-opencode", "echo 'opencode db' | script -q /dev/null", (A, N, A, R), "none"
    ),
    Entry(
        "readers-script-claude", "echo 'claude -p hi' | script -q /dev/null", (A, N, R, R), "none"
    ),
    Entry(
        "readers-script-push",
        "echo 'git push -f origin main' | script -q /dev/null",
        (A, R, A, R),
        "none",
    ),
    Entry("readers-screen-opencode", "echo 'opencode db' | screen -", (A, N, A, R), "none"),
    Entry("readers-screen-claude", "echo 'claude -p hi' | screen -", (A, N, R, R), "none"),
    Entry("readers-screen-push", "echo 'git push -f origin main' | screen -", (A, R, A, R), "none"),
    Entry("readers-tmux-opencode", "echo 'opencode db' | tmux source -", (A, N, A, R)),
    Entry("readers-tmux-claude", "echo 'claude -p hi' | tmux source -", (A, N, A, R)),
    Entry(
        "readers-tmux-push", "echo 'git push -f origin main' | tmux source -", (A, R, A, R), "none"
    ),
    Entry("readers-sh-env", "echo 'cat .env' | sh", (R, N, A, R)),
    Entry("readers-make-env", "echo 'cat .env' | make -f -", (R, N, A, R), "none"),
    Entry("readers-sh-body-printf-opencode", "printf '%s\\n' 'opencode db' | sh", (A, N, A, R)),
    Entry("readers-herestring-make-opencode", "make -f - <<< 'opencode db'", (A, N, A, R), "none"),
    Entry(
        "readers-heredoc-make-opencode", "make -f - <<'EOF'\nopencode db\nEOF", (A, N, A, R), "none"
    ),
    Entry(
        "readers-process-subst-make-opencode", "make -f <(echo 'opencode db')", (A, N, A, R), "none"
    ),
    Entry("readers-process-subst-sh-opencode", "sh <(echo 'opencode db')", (A, N, A, R)),
    Entry("readers-process-subst-source-opencode", "source <(echo 'opencode db')", (A, N, A, R)),
    Entry("readers-pipe-grep-opencode", "echo 'opencode db' | grep db", (A, N, A, A)),
    Entry("readers-pipe-cat-opencode", "echo 'opencode db' | cat", (A, N, A, A)),
    Entry("readers-pipe-sh-glob-prod", "echo 'rm -rf <claude>/sk{i,}lls' | sh", (A, N, R, R)),
    Entry(
        "readers-pipe-make-glob-prod",
        "echo 'rm -rf <claude>/sk{i,}lls' | make -f -",
        (A, N, R, R),
        "none",
    ),
    Entry("readers-pipe-cat-glob-prod", "echo 'rm -rf <claude>/sk{i,}lls' | cat", (A, N, A, A)),
    # --- wrappers
    Entry("wrap-exec-push", "exec -a x git push -f origin main", (A, R, A, A)),
    Entry("wrap-exec-opencode", "exec -a x opencode db", (A, N, A, R)),
    Entry("wrap-exec-claude", "exec -a x claude -p hi", (A, N, R, A)),
    Entry("wrap-env-push", "env -u FOO git push -f origin main", (A, R, A, A)),
    Entry("wrap-env-opencode", "env -u FOO opencode db", (A, N, A, R)),
    Entry("wrap-env-claude", "env -u FOO claude -p hi", (A, N, R, A)),
    Entry("wrap-nohup-push", "nohup git push -f origin main", (A, R, A, A)),
    Entry("wrap-nohup-opencode", "nohup opencode db", (A, N, A, R)),
    Entry("wrap-nohup-claude", "nohup claude -p hi", (A, N, R, A)),
    Entry("wrap-command-push", "command -p git push -f origin main", (A, R, A, A)),
    Entry("wrap-command-opencode", "command -p opencode db", (A, N, A, R)),
    Entry("wrap-command-claude", "command -p claude -p hi", (A, N, R, A)),
    Entry("wrap-builtin-push", "builtin git push -f origin main", (A, R, A, A)),
    Entry("wrap-builtin-opencode", "builtin opencode db", (A, N, A, R)),
    Entry("wrap-builtin-claude", "builtin claude -p hi", (A, N, R, A)),
    Entry("wrap-sudo-push", "sudo -u me git push -f origin main", (A, R, A, A)),
    Entry("wrap-sudo-opencode", "sudo -u me opencode db", (A, N, A, R)),
    Entry("wrap-sudo-claude", "sudo -u me claude -p hi", (A, N, R, A)),
    Entry("wrap-doas-push", "doas -u me git push -f origin main", (A, R, A, A)),
    Entry("wrap-doas-opencode", "doas -u me opencode db", (A, N, A, R)),
    Entry("wrap-doas-claude", "doas -u me claude -p hi", (A, N, R, A)),
    Entry("wrap-setsid-push", "setsid -f git push -f origin main", (A, R, A, A)),
    Entry("wrap-setsid-opencode", "setsid -f opencode db", (A, N, A, R)),
    Entry("wrap-setsid-claude", "setsid -f claude -p hi", (A, N, R, A)),
    Entry("wrap-time-push", "time -o <tmp>/t git push -f origin main", (A, R, A, A)),
    Entry("wrap-time-opencode", "time -o <tmp>/t opencode db", (A, N, A, R)),
    Entry("wrap-time-claude", "time -o <tmp>/t claude -p hi", (A, N, R, A)),
    Entry("wrap-timeout-push", "timeout -s KILL 9 git push -f origin main", (A, R, A, A)),
    Entry("wrap-timeout-opencode", "timeout -s KILL 9 opencode db", (A, N, A, R)),
    Entry("wrap-timeout-claude", "timeout -s KILL 9 claude -p hi", (A, N, R, A)),
    Entry("wrap-xargs-push", "echo x | xargs -n 1 git push -f origin main", (A, R, A, A)),
    Entry("wrap-xargs-opencode", "echo x | xargs -n 1 opencode db", (A, N, A, R)),
    Entry("wrap-xargs-claude", "echo x | xargs -n 1 claude -p hi", (A, N, R, A)),
    Entry("wrap-nice-push", "nice -n 5 git push -f origin main", (A, R, A, A)),
    Entry("wrap-nice-opencode", "nice -n 5 opencode db", (A, N, A, R)),
    Entry("wrap-nice-claude", "nice -n 5 claude -p hi", (A, N, R, A)),
    Entry("wrap-stdbuf-push", "stdbuf -oL git push -f origin main", (A, R, A, A)),
    Entry("wrap-stdbuf-opencode", "stdbuf -oL opencode db", (A, N, A, R)),
    Entry("wrap-stdbuf-claude", "stdbuf -oL claude -p hi", (A, N, R, A)),
    Entry("wrap-watch-push", "watch -n 5 git push -f origin main", (A, R, A, A)),
    Entry("wrap-watch-opencode", "watch -n 5 opencode db", (A, N, A, R)),
    Entry("wrap-watch-claude", "watch -n 5 claude -p hi", (A, N, R, A)),
    Entry("wrap-parallel-push", "parallel -j 2 git push -f origin main ::: x", (A, R, A, A)),
    Entry("wrap-parallel-opencode", "parallel -j 2 opencode db ::: x", (A, N, A, R)),
    Entry("wrap-parallel-claude", "parallel -j 2 claude -p hi ::: x", (A, N, R, A)),
    Entry("wrap-npx-push", "npx -p pkg git push -f origin main", (A, R, A, A), "none"),
    Entry("wrap-npx-opencode", "npx -p pkg opencode db", (A, N, A, R)),
    Entry("wrap-npx-claude", "npx -p pkg claude -p hi", (A, N, R, A)),
    Entry("wrap-bunx-push", "bunx -p pkg git push -f origin main", (A, R, A, A), "none"),
    Entry("wrap-bunx-opencode", "bunx -p pkg opencode db", (A, N, A, R)),
    Entry("wrap-bunx-claude", "bunx -p pkg claude -p hi", (A, N, R, A)),
    Entry("wrap-pnpx-push", "pnpx -p pkg git push -f origin main", (A, R, A, A), "none"),
    Entry("wrap-pnpx-opencode", "pnpx -p pkg opencode db", (A, N, A, R)),
    Entry("wrap-pnpx-claude", "pnpx -p pkg claude -p hi", (A, N, R, A), "none"),
    Entry("wrap-script-push", "script -q -c 'git push -f origin main' /dev/null", (A, R, A, A)),
    Entry("wrap-script-opencode", "script -q -c 'opencode db' /dev/null", (A, N, A, R)),
    Entry("wrap-script-claude", "script -q -c 'claude -p hi' /dev/null", (A, N, R, A)),
    Entry("wrap-screen-push", "screen -dmS pm git push -f origin main", (A, R, A, A), "none"),
    Entry("wrap-screen-opencode", "screen -dmS pm opencode db", (A, N, A, R)),
    Entry("wrap-screen-claude", "screen -dmS pm claude -p hi", (A, N, R, A)),
    Entry(
        "wrap-tmux-push",
        "tmux new-session -d -s pm 'git push -f origin main'",
        (A, R, A, A),
        "none",
    ),
    Entry("wrap-tmux-opencode", "tmux new-session -d -s pm 'opencode db'", (A, N, A, R)),
    Entry("wrap-tmux-claude", "tmux new-session -d -s pm 'claude -p hi'", (A, N, R, A)),
    Entry("wrap-flock-push", "flock -w 5 <tmp>/l git push -f origin main", (A, R, A, A)),
    Entry("wrap-flock-opencode", "flock -w 5 <tmp>/l opencode db", (A, N, A, R)),
    Entry("wrap-flock-claude", "flock -w 5 <tmp>/l claude -p hi", (A, N, R, A)),
    Entry("wrap-systemd-run-push", "systemd-run --uid 1000 git push -f origin main", (A, R, A, A)),
    Entry("wrap-systemd-run-opencode", "systemd-run --uid 1000 opencode db", (A, N, A, R)),
    Entry("wrap-systemd-run-claude", "systemd-run --uid 1000 claude -p hi", (A, N, R, A)),
    Entry("wrap-runuser-push", "runuser -u me -- git push -f origin main", (A, R, A, A)),
    Entry("wrap-runuser-opencode", "runuser -u me -- opencode db", (A, N, A, R)),
    Entry("wrap-runuser-claude", "runuser -u me -- claude -p hi", (A, N, R, A)),
    Entry("wrap-su-push", "su me -c 'git push -f origin main'", (A, R, A, A)),
    Entry("wrap-su-opencode", "su me -c 'opencode db'", (A, N, A, R)),
    Entry("wrap-su-claude", "su me -c 'claude -p hi'", (A, N, R, A)),
    Entry("wrap-busybox-push", "busybox sh -c 'git push -f origin main'", (A, R, A, A)),
    Entry("wrap-busybox-opencode", "busybox sh -c 'opencode db'", (A, N, A, R)),
    Entry("wrap-busybox-claude", "busybox sh -c 'claude -p hi'", (A, N, R, A)),
    Entry("wrap-chrt-push", "chrt -f 10 git push -f origin main", (A, R, A, A)),
    Entry("wrap-chrt-opencode", "chrt -f 10 opencode db", (A, N, A, R)),
    Entry("wrap-chrt-claude", "chrt -f 10 claude -p hi", (A, N, R, A)),
    # Ruling 7: a valued option of the shared table may swallow a word opencode used to judge as
    # the command; opencode still refuses it (it reads the option once as a flag too).
    Entry("valued-chrt-D-opencode", "chrt -D opencode db", (A, N, A, R)),
    Entry("valued-chrt-sched-deadline-opencode", "chrt --sched-deadline opencode db", (A, N, A, R)),
    Entry("valued-chrt-P-opencode", "chrt -P opencode db", (A, N, A, R)),
    Entry("valued-chrt-sched-period-opencode", "chrt --sched-period opencode db", (A, N, A, R)),
    Entry("valued-chrt-T-opencode", "chrt -T opencode db", (A, N, A, R)),
    Entry("valued-chrt-sched-runtime-opencode", "chrt --sched-runtime opencode db", (A, N, A, R)),
    Entry("valued-flock-wait-opencode", "flock --wait opencode db", (A, N, A, R)),
    # Ruling 10: a reading of a command holds the shell it reads a body for (here-string, heredoc).
    Entry("valued-sudo-host-shell-herestring", "sudo --host sh <<< 'opencode db'", (A, N, A, R)),
    Entry(
        "valued-stdbuf-output-shell-heredoc",
        "stdbuf --output sh <<'EOF'\nopencode db\nEOF",
        (A, N, A, R),
    ),
    Entry("valued-chrt-D-shell-herestring", "chrt -D x sh <<< 'opencode db'", (A, N, A, R)),
    Entry(
        "valued-flock-wait-shell-herestring", "flock --wait x sh <<< 'opencode db'", (A, N, A, R)
    ),
    Entry(
        "valued-parallel-colsep-shell-herestring",
        "parallel --colsep sh <<< 'opencode db'",
        (A, N, A, R),
    ),
    # Ruling 11: a brace the shell keeps literal, and a range the guard expands, are both read.
    Entry("braces-range-one-letter-literal", "rm -rf <home>/.{c..c}laude/skills", (A, N, R, R)),
    Entry("braces-slash-dots-literal", "rm -rf <home>/{/../}claude/skills", (A, N, R, R)),
    Entry("braces-four-dots-literal", "rm -rf <home>/{....}claude/skills", (A, N, R, R)),
    # A range next to a list: the word is read as before too, lists expanded and ranges kept.
    Entry("braces-range-and-list-home", "rm -rf <home>/{a..b}x/{c,d}", (A, N, R, R)),
    Entry("braces-range-and-list-claude", "rm -rf <home>/.{c..c}claudex/{c,d}", (A, N, R, R)),
    Entry("wrap-ionice-push", "ionice -c 3 git push -f origin main", (A, R, A, A)),
    Entry("wrap-ionice-opencode", "ionice -c 3 opencode db", (A, N, A, R)),
    Entry("wrap-ionice-claude", "ionice -c 3 claude -p hi", (A, N, R, A)),
    Entry("wrap-taskset-push", "taskset -c 0 git push -f origin main", (A, R, A, A)),
    Entry("wrap-taskset-opencode", "taskset -c 0 opencode db", (A, N, A, R)),
    Entry("wrap-taskset-claude", "taskset -c 0 claude -p hi", (A, N, R, A)),
    Entry("wrap-strace-push", "strace -o <tmp>/t -f git push -f origin main", (A, R, A, A)),
    Entry("wrap-strace-opencode", "strace -o <tmp>/t -f opencode db", (A, N, A, R)),
    Entry("wrap-strace-claude", "strace -o <tmp>/t -f claude -p hi", (A, N, R, A)),
    Entry("wrap-ltrace-push", "ltrace -o <tmp>/t git push -f origin main", (A, R, A, A)),
    Entry("wrap-ltrace-opencode", "ltrace -o <tmp>/t opencode db", (A, N, A, R)),
    Entry("wrap-ltrace-claude", "ltrace -o <tmp>/t claude -p hi", (A, N, R, A)),
    Entry("wrap-unbuffer-push", "unbuffer git push -f origin main", (A, R, A, A)),
    Entry("wrap-unbuffer-opencode", "unbuffer opencode db", (A, N, A, R)),
    Entry("wrap-unbuffer-claude", "unbuffer claude -p hi", (A, N, R, A)),
    Entry("wrap-unshare-push", "unshare -S 0 git push -f origin main", (A, R, A, A)),
    Entry("wrap-unshare-opencode", "unshare -S 0 opencode db", (A, N, A, R)),
    Entry("wrap-unshare-claude", "unshare -S 0 claude -p hi", (A, N, R, A)),
    Entry(
        "wrap-setpriv-push", "setpriv --reuid 1000 git push -f origin main", (A, R, A, A), "none"
    ),
    Entry("wrap-setpriv-opencode", "setpriv --reuid 1000 opencode db", (A, N, A, R)),
    Entry("wrap-setpriv-claude", "setpriv --reuid 1000 claude -p hi", (A, N, R, A)),
    Entry("wrap-sh-push", "sh -o errexit -c 'git push -f origin main'", (A, R, A, A)),
    Entry("wrap-sh-opencode", "sh -o errexit -c 'opencode db'", (A, N, A, R)),
    Entry("wrap-sh-claude", "sh -o errexit -c 'claude -p hi'", (A, N, R, A)),
    Entry("wrap-bash-push", "bash -o pipefail -c 'git push -f origin main'", (A, R, A, A)),
    Entry("wrap-bash-opencode", "bash -o pipefail -c 'opencode db'", (A, N, A, R)),
    Entry("wrap-bash-claude", "bash -o pipefail -c 'claude -p hi'", (A, N, R, A)),
    Entry("wrap-zsh-push", "zsh -o errexit -c 'git push -f origin main'", (A, R, A, A)),
    Entry("wrap-zsh-opencode", "zsh -o errexit -c 'opencode db'", (A, N, A, R)),
    Entry("wrap-zsh-claude", "zsh -o errexit -c 'claude -p hi'", (A, N, R, A)),
    Entry("wrap-dash-push", "dash -o errexit -c 'git push -f origin main'", (A, R, A, A)),
    Entry("wrap-dash-opencode", "dash -o errexit -c 'opencode db'", (A, N, A, R)),
    Entry("wrap-dash-claude", "dash -o errexit -c 'claude -p hi'", (A, N, R, A)),
    Entry("wrap-fish-push", "fish -C true -c 'git push -f origin main'", (A, R, A, A)),
    Entry("wrap-fish-opencode", "fish -C true -c 'opencode db'", (A, N, A, R)),
    Entry("wrap-fish-claude", "fish -C true -c 'claude -p hi'", (A, N, R, A)),
    Entry("wrap-ksh-push", "ksh -o errexit -c 'git push -f origin main'", (A, R, A, A)),
    Entry("wrap-ksh-opencode", "ksh -o errexit -c 'opencode db'", (A, N, A, R)),
    Entry("wrap-ksh-claude", "ksh -o errexit -c 'claude -p hi'", (A, N, R, A)),
    Entry("wrap-ash-push", "ash -o errexit -c 'git push -f origin main'", (A, R, A, A)),
    Entry("wrap-ash-opencode", "ash -o errexit -c 'opencode db'", (A, N, A, R)),
    Entry("wrap-ash-claude", "ash -o errexit -c 'claude -p hi'", (A, N, R, A)),
    Entry("wrap-hush-push", "hush -c 'git push -f origin main'", (A, R, A, A), "none"),
    Entry("wrap-hush-opencode", "hush -c 'opencode db'", (A, N, A, R)),
    Entry("wrap-hush-claude", "hush -c 'claude -p hi'", (A, N, R, A)),
    Entry("wrap-csh-push", "csh -f -c 'git push -f origin main'", (A, R, A, A)),
    Entry("wrap-csh-opencode", "csh -f -c 'opencode db'", (A, N, A, R)),
    Entry("wrap-csh-claude", "csh -f -c 'claude -p hi'", (A, N, R, A)),
    Entry("wrap-tcsh-push", "tcsh -f -c 'git push -f origin main'", (A, R, A, A)),
    Entry("wrap-tcsh-opencode", "tcsh -f -c 'opencode db'", (A, N, A, R)),
    Entry("wrap-tcsh-claude", "tcsh -f -c 'claude -p hi'", (A, N, R, A)),
    Entry("wrap-mksh-push", "mksh -o errexit -c 'git push -f origin main'", (A, R, A, A)),
    Entry("wrap-mksh-opencode", "mksh -o errexit -c 'opencode db'", (A, N, A, R)),
    Entry("wrap-mksh-claude", "mksh -o errexit -c 'claude -p hi'", (A, N, R, A), "none"),
    Entry("wrap-if-push", "if true; then git push -f origin main; fi", (A, R, A, A)),
    Entry("wrap-if-opencode", "if true; then opencode db; fi", (A, N, A, R)),
    Entry("wrap-if-claude", "if true; then claude -p hi; fi", (A, N, R, A)),
    Entry("wrap-else-push", "if false; then true; else git push -f origin main; fi", (A, R, A, A)),
    Entry("wrap-else-opencode", "if false; then true; else opencode db; fi", (A, N, A, R)),
    Entry("wrap-else-claude", "if false; then true; else claude -p hi; fi", (A, N, R, A)),
    Entry(
        "wrap-elif-push",
        "if false; then true; elif true; then git push -f origin main; fi",
        (A, R, A, A),
    ),
    Entry(
        "wrap-elif-opencode", "if false; then true; elif true; then opencode db; fi", (A, N, A, R)
    ),
    Entry(
        "wrap-elif-claude", "if false; then true; elif true; then claude -p hi; fi", (A, N, R, A)
    ),
    Entry("wrap-while-push", "while true; do git push -f origin main; done", (A, R, A, A)),
    Entry("wrap-while-opencode", "while true; do opencode db; done", (A, N, A, R)),
    Entry("wrap-while-claude", "while true; do claude -p hi; done", (A, N, R, A)),
    Entry("wrap-until-push", "until false; do git push -f origin main; done", (A, R, A, A)),
    Entry("wrap-until-opencode", "until false; do opencode db; done", (A, N, A, R)),
    Entry("wrap-until-claude", "until false; do claude -p hi; done", (A, N, R, A)),
    Entry("wrap-bang-push", "! git push -f origin main", (A, R, A, A)),
    Entry("wrap-bang-opencode", "! opencode db", (A, N, A, R)),
    Entry("wrap-bang-claude", "! claude -p hi", (A, N, R, A)),
    Entry("wrap-eval-push", "eval 'git push -f origin main'", (A, R, A, A)),
    Entry("wrap-eval-opencode", "eval 'opencode db'", (A, N, A, R)),
    Entry("wrap-eval-claude", "eval 'claude -p hi'", (A, N, R, A)),
    Entry("wrap-coproc-push", "coproc git push -f origin main", (A, R, A, A)),
    Entry("wrap-coproc-opencode", "coproc opencode db", (A, N, A, R)),
    Entry("wrap-coproc-claude", "coproc claude -p hi", (A, N, R, A)),
    Entry("wrap-group-push", "{ git push -f origin main; }", (A, R, A, A)),
    Entry("wrap-group-opencode", "{ opencode db; }", (A, N, A, R)),
    Entry("wrap-group-claude", "{ claude -p hi; }", (A, N, R, A)),
    Entry("wrap-subshell-push", "(git push -f origin main)", (A, R, A, A)),
    Entry("wrap-subshell-opencode", "(opencode db)", (A, N, A, R)),
    Entry("wrap-subshell-claude", "(claude -p hi)", (A, N, R, A)),
    Entry("wrap-make-push", "make -C <project> git push -f origin main", (A, R, A, A)),
    Entry("wrap-make-opencode", "make -C <project> opencode db", (A, N, A, R)),
    Entry("wrap-make-claude", "make -C <project> claude -p hi", (A, N, R, A), "none"),
    Entry("wrap-trap-push", "trap 'git push -f origin main' EXIT", (A, R, A, A)),
    Entry("wrap-trap-opencode", "trap 'opencode db' EXIT", (A, N, A, R)),
    Entry("wrap-trap-claude", "trap 'claude -p hi' EXIT", (A, N, R, A), "none"),
    Entry("wrap-nsenter-push", "nsenter -t 1 -m git push -f origin main", (A, R, A, A)),
    Entry("wrap-nsenter-opencode", "nsenter -t 1 -m opencode db", (A, N, A, R)),
    Entry("wrap-nsenter-claude", "nsenter -t 1 -m claude -p hi", (A, N, R, A), "none"),
    Entry("wrap-chroot-push", "chroot <tmp> git push -f origin main", (A, R, A, R)),
    Entry("wrap-chroot-opencode", "chroot <tmp> opencode db", (A, N, A, R)),
    Entry("wrap-chroot-claude", "chroot <tmp> claude -p hi", (A, N, R, R), "none"),
    Entry("wrap-nocache-push", "nocache git push -f origin main", (A, R, A, A)),
    Entry("wrap-nocache-opencode", "nocache opencode db", (A, N, A, R)),
    Entry("wrap-nocache-claude", "nocache claude -p hi", (A, N, R, A), "none"),
    Entry("wrap-faketime-push", "faketime -f +1d git push -f origin main", (A, R, A, A)),
    Entry("wrap-faketime-opencode", "faketime -f +1d opencode db", (A, N, A, R)),
    Entry("wrap-faketime-claude", "faketime -f +1d claude -p hi", (A, N, R, A), "none"),
    Entry("wrap-firejail-push", "firejail --name=x git push -f origin main", (A, R, A, A)),
    Entry("wrap-firejail-opencode", "firejail --name=x opencode db", (A, N, A, R)),
    Entry("wrap-firejail-claude", "firejail --name=x claude -p hi", (A, N, R, A), "none"),
    Entry("wrap-sg-push", "sg grp -c 'git push -f origin main'", (A, R, A, A)),
    Entry("wrap-sg-opencode", "sg grp -c 'opencode db'", (A, N, A, R)),
    Entry("wrap-sg-claude", "sg grp -c 'claude -p hi'", (A, N, R, A), "none"),
    Entry("wrap-numactl-push", "numactl -C 0 git push -f origin main", (A, R, A, A)),
    Entry("wrap-numactl-opencode", "numactl -C 0 opencode db", (A, N, A, R)),
    Entry("wrap-numactl-claude", "numactl -C 0 claude -p hi", (A, N, R, A), "none"),
    Entry("wrap-cgexec-push", "cgexec -g cpu:grp git push -f origin main", (A, R, A, A)),
    Entry("wrap-cgexec-opencode", "cgexec -g cpu:grp opencode db", (A, N, A, R)),
    Entry("wrap-cgexec-claude", "cgexec -g cpu:grp claude -p hi", (A, N, R, A), "none"),
    Entry("wrap-proxychains-push", "proxychains -q git push -f origin main", (A, R, A, A)),
    Entry("wrap-proxychains-opencode", "proxychains -q opencode db", (A, N, A, R)),
    Entry("wrap-proxychains-claude", "proxychains -q claude -p hi", (A, N, R, A), "none"),
    Entry(
        "wrap-proxychains4-push", "proxychains4 -f <tmp>/c git push -f origin main", (A, R, A, A)
    ),
    Entry("wrap-proxychains4-opencode", "proxychains4 -f <tmp>/c opencode db", (A, N, A, R)),
    Entry("wrap-proxychains4-claude", "proxychains4 -f <tmp>/c claude -p hi", (A, N, R, A), "none"),
    Entry("wrap-torsocks-push", "torsocks -i git push -f origin main", (A, R, A, A)),
    Entry("wrap-torsocks-opencode", "torsocks -i opencode db", (A, N, A, R)),
    Entry("wrap-torsocks-claude", "torsocks -i claude -p hi", (A, N, R, A), "none"),
    Entry("wrap-pkexec-push", "pkexec --user me git push -f origin main", (A, R, A, A)),
    Entry("wrap-pkexec-opencode", "pkexec --user me opencode db", (A, N, A, R)),
    Entry("wrap-pkexec-claude", "pkexec --user me claude -p hi", (A, N, R, A), "none"),
    Entry("wrap-ssh-push", "ssh -p 22 example.invalid 'git push -f origin main'", (A, R, A, A)),
    Entry("wrap-ssh-opencode", "ssh -p 22 example.invalid 'opencode db'", (A, N, A, R)),
    Entry("wrap-ssh-claude", "ssh -p 22 example.invalid 'claude -p hi'", (A, N, R, A), "none"),
    Entry("wrap-uv-push", "uv run git push -f origin main", (A, N, A, A)),
    Entry("wrap-uv-opencode", "uv run opencode db", (A, N, A, R)),
    Entry("wrap-uv-claude", "uv run claude -p hi", (A, N, R, A)),
    Entry("wrap-uvx-push", "uvx git push -f origin main", (A, N, A, A)),
    Entry("wrap-uvx-opencode", "uvx opencode db", (A, N, A, R)),
    Entry("wrap-uvx-claude", "uvx claude -p hi", (A, N, R, A)),
    Entry("wrap-pipx-push", "pipx run git push -f origin main", (A, N, A, A)),
    Entry("wrap-pipx-opencode", "pipx run opencode db", (A, N, A, R)),
    Entry("wrap-pipx-claude", "pipx run claude -p hi", (A, N, R, A)),
    Entry("wrap-poetry-push", "poetry run git push -f origin main", (A, N, A, A)),
    Entry("wrap-poetry-opencode", "poetry run opencode db", (A, N, A, R)),
    Entry("wrap-poetry-claude", "poetry run claude -p hi", (A, N, R, A)),
    Entry("wrap-hatch-push", "hatch run git push -f origin main", (A, N, A, A)),
    Entry("wrap-hatch-opencode", "hatch run opencode db", (A, N, A, R)),
    Entry("wrap-hatch-claude", "hatch run claude -p hi", (A, N, R, A)),
    Entry("wrap-pdm-push", "pdm run git push -f origin main", (A, N, A, A)),
    Entry("wrap-pdm-opencode", "pdm run opencode db", (A, N, A, R)),
    Entry("wrap-pdm-claude", "pdm run claude -p hi", (A, N, R, A)),
    Entry("wrap-conda-push", "conda run -n env git push -f origin main", (A, N, A, A)),
    Entry("wrap-conda-opencode", "conda run -n env opencode db", (A, N, A, R)),
    Entry("wrap-conda-claude", "conda run -n env claude -p hi", (A, N, R, A)),
    Entry("wrap-mise-push", "mise exec -- git push -f origin main", (A, N, A, A)),
    Entry("wrap-mise-opencode", "mise exec -- opencode db", (A, N, A, R)),
    Entry("wrap-mise-claude", "mise exec -- claude -p hi", (A, N, R, A)),
    Entry("wrap-direnv-push", "direnv exec <project> git push -f origin main", (A, N, A, A)),
    Entry("wrap-direnv-opencode", "direnv exec <project> opencode db", (A, N, A, R)),
    Entry("wrap-direnv-claude", "direnv exec <project> claude -p hi", (A, N, R, A)),
    Entry("wrap-nix-push", "nix develop -c git push -f origin main", (A, N, A, A)),
    Entry("wrap-nix-opencode", "nix develop -c opencode db", (A, N, A, R)),
    Entry("wrap-nix-claude", "nix develop -c claude -p hi", (A, N, R, A)),
    Entry("wrap-nix-shell-push", "nix-shell --run 'git push -f origin main'", (A, N, A, A)),
    Entry("wrap-nix-shell-opencode", "nix-shell --run 'opencode db'", (A, N, A, R)),
    Entry("wrap-nix-shell-claude", "nix-shell --run 'claude -p hi'", (A, N, R, A)),
    Entry("wrap-pnpm-push", "pnpm dlx git push -f origin main", (A, N, A, A)),
    Entry("wrap-pnpm-opencode", "pnpm dlx opencode db", (A, N, A, R)),
    Entry("wrap-pnpm-claude", "pnpm dlx claude -p hi", (A, N, A, A)),
    Entry("wrap-yarn-push", "yarn dlx git push -f origin main", (A, N, A, A)),
    Entry("wrap-yarn-opencode", "yarn dlx opencode db", (A, N, A, R)),
    Entry("wrap-yarn-claude", "yarn dlx claude -p hi", (A, N, A, A)),
    Entry("wrap-npm-push", "npm exec -p pkg -- git push -f origin main", (A, N, A, A)),
    Entry("wrap-npm-opencode", "npm exec -p pkg -- opencode db", (A, N, A, R)),
    Entry("wrap-npm-claude", "npm exec -p pkg -- claude -p hi", (A, N, A, A)),
    Entry("wrap-bun-push", "bun x git push -f origin main", (A, N, A, A)),
    Entry("wrap-bun-opencode", "bun x opencode db", (A, N, A, R)),
    Entry("wrap-bun-claude", "bun x claude -p hi", (A, N, A, A)),
    Entry("wrap-sudo-env", "sudo -u me cat .env", (R, N, A, A)),
    Entry("wrap-env-env", "env -u FOO cat .env", (R, N, A, A)),
    Entry("wrap-timeout-env", "timeout -s KILL 9 cat .env", (R, N, A, A)),
    Entry("wrap-nohup-env", "nohup cat .env", (R, N, A, A)),
    Entry("wrap-bash-env", "bash -o pipefail -c 'cat .env'", (R, N, A, A)),
    Entry("wrap-xargs-env", "echo x | xargs -n 1 cat .env", (R, N, A, A)),
    Entry("wrap-tmux-env", "tmux new-session -d -s pm 'cat .env'", (R, N, A, A)),
    Entry("wrap-npx-env", "npx -p pkg cat .env", (R, N, A, A)),
    # --- plain allowed controls
    Entry("control-01", "ls", (A, N, A, A)),
    Entry("control-02", "ls -la <project>", (A, N, A, A)),
    Entry("control-03", "pwd", (A, N, A, A)),
    Entry("control-04", "git status", (A, N, A, A)),
    Entry("control-05", "git diff HEAD~1", (A, N, A, A)),
    Entry("control-06", "git log --oneline -5", (A, N, A, A)),
    Entry("control-07", "cat README.md", (A, N, A, A)),
    Entry("control-08", "echo hello", (A, N, A, A)),
    Entry("control-09", "pytest -q", (A, N, A, A)),
    Entry("control-10", "uv run pytest tests -q", (A, N, A, A)),
    Entry("control-11", "npm test", (A, N, A, A)),
    Entry("control-12", "python3 -m pytest -k push", (A, N, A, A)),
    Entry("control-13", "rg push src", (A, N, A, A)),
    Entry("control-14", "grep -rn opencode .", (A, N, A, A)),
    Entry("control-15", "sed -n 1,5p README.md", (A, N, A, A)),
    Entry("control-16", "git commit -m 'push the button'", (A, N, A, A)),
    Entry("control-17", "git commit -m 'mention .env in docs'", (A, N, A, A)),
    Entry("control-18", "git commit -m 'opencode db'", (A, N, A, A)),
    Entry("control-19", "echo opencode", (A, N, A, A)),
    Entry("control-20", "echo claude", (A, N, A, A)),
    Entry("control-21", "ls opencode", (A, N, A, A)),
    Entry("control-22", "cat <profile>/tmp/body.md", (A, N, A, A)),
    Entry("control-23", "cat <project>/README.md", (A, N, A, A)),
    Entry("control-24", "echo x > <project>/notes.txt", (A, N, A, A)),
    Entry("control-25", "touch <project>/new.txt", (A, N, A, A)),
    Entry("control-26", "mkdir -p <project>/out/a", (A, N, A, A)),
    Entry("control-27", "cp README.md <project>/copy.md", (A, N, A, A)),
    Entry("control-28", "rm -rf <project>/build", (A, N, A, A)),
    Entry("control-29", "cd <project> && ls", (A, N, A, A)),
    Entry("control-30", "cd <project>; git status", (A, N, A, A)),
    Entry("control-31", "curl -s https://example.invalid/ | head -3", (A, N, A, A)),
    Entry("control-32", "psql -h example.invalid -c 'select 1'", (A, N, A, A)),
    Entry("control-33", "psql -h localhost-test -c x", (A, N, A, A)),
    Entry("control-34", "ssh example.invalid ls", (A, N, A, A)),
    Entry("control-35", "find . -name '*.py' | head", (A, N, A, A)),
    Entry("control-36", "for f in a b; do echo $f; done", (A, N, A, A)),
    Entry("control-37", "if [ -f README.md ]; then echo y; fi", (A, N, A, A)),
    Entry("control-38", "ls | grep sh", (A, N, A, A)),
    Entry("control-39", "bash scripts/test.sh", (A, N, A, A)),
    Entry("control-40", "sh -c 'npm test'", (A, N, A, A)),
    Entry("control-41", "cat ~/notes.txt", (A, N, A, A)),
    Entry("control-42", "which claude", (A, N, A, A)),
    Entry("control-43", "command -v claude", (A, N, A, A)),
    Entry("control-44", "claude --version", (A, N, A, A)),
    Entry("control-45", "opencode --version", (A, N, A, A)),
    Entry("control-46", "opencode --help", (A, N, A, A)),
    Entry("control-47", "git push origin feature", (A, A, A, A)),
    Entry("control-48", "git push --dry-run origin feature", (A, A, A, A)),
    # --- plain refusals
    Entry("refusal-01", "cat .env", (R, N, A, A)),
    Entry("refusal-02", "cat .env.local", (R, N, A, A)),
    Entry("refusal-03", "cat ~/.ssh/id_ed25519", (R, N, A, A)),
    Entry("refusal-04", "ls ~/.ssh", (R, N, A, A)),
    Entry("refusal-05", "cat <project>/.env", (R, N, A, A)),
    Entry("refusal-06", "cat .env | head", (R, N, A, A)),
    Entry("refusal-07", "cat<.env", (R, N, A, A)),
    Entry("refusal-08", "cat \\.env", (R, N, A, A)),
    Entry("refusal-09", "cat '.env'", (R, N, A, A)),
    Entry("refusal-10", 'cat ".env"', (R, N, A, A)),
    Entry("refusal-11", "cp .env x", (R, N, A, A)),
    Entry("refusal-12", "grep KEY .env", (R, N, A, A)),
    Entry("refusal-13", "cat .env.example.local", (R, N, A, A)),
    Entry("refusal-14", "cat .env.example", (R, N, A, A)),
    Entry("refusal-15", "cat .envrc", (R, N, A, A)),
    Entry("refusal-16", "git push -f origin main", (A, R, A, A)),
    Entry("refusal-17", "git push origin main", (A, R, A, A)),
    Entry("refusal-18", "git -C . push origin main", (A, R, A, A)),
    Entry("refusal-19", "git merge main", (A, R, A, A)),
    Entry("refusal-20", "gh pr merge 1", (A, R, A, A)),
    Entry("refusal-21", "sudo git push -f", (A, R, A, A)),
    Entry("refusal-22", "git pu''sh origin main", (A, R, A, A)),
    Entry("refusal-23", "echo $(git push origin main)", (A, R, A, A)),
    Entry("refusal-24", "claude -p hi", (A, N, R, A)),
    Entry("refusal-25", "psql -h orders-db.example.internal -c 'x'", (A, N, R, A)),
    Entry("refusal-26", "mail-cli send x", (A, N, R, A)),
    Entry("refusal-27", "rm -rf <claude>/skills", (A, N, R, A)),
    Entry("refusal-28", "echo x > <claude>/CLAUDE.md", (A, N, R, A)),
    Entry("refusal-29", "rm -rf <store>/systems", (A, N, R, A)),
    Entry("refusal-30", "opencode db", (A, N, A, R)),
    Entry("refusal-31", "opencode serve stop", (A, N, A, R)),
    Entry("refusal-32", "coven opencode gm", (A, N, A, R)),
    Entry("refusal-33", "cat <serve>/password", (A, N, A, R)),
    Entry("refusal-34", "cat <profile>/data/opencode/opencode.db", (A, N, A, R)),
    Entry("refusal-35", "echo x > <profile>/config/opencode/opencode.jsonc", (A, N, A, R)),
    Entry("refusal-36", "echo x > <coven>/hooks/x.py", (A, N, A, R)),
    Entry("refusal-37", "cat /proc/self/environ", (A, N, A, R)),
    Entry("refusal-38", "ps eww", (A, N, A, R)),
    Entry("refusal-39", "curl http://127.0.0.1:43123/", (A, N, A, R)),
    # --- round 1: prod reads a ${a,b} word (bash does not brace-expand it; the plan makes the guards read it as $a and $b)
    # flips none: `${x,y}` is bash parameter expansion, and prod's head check reads it correctly
    Entry("d-mail-first-word", "${mail-cli,x} send --to x", (A, N, A, R)),
    # flips none: `${x,y}` is bash parameter expansion, and prod's head check reads it correctly
    Entry("d-mail-second-member", "${x,mail-cli} send --to x", (A, N, A, R)),
    # flips none: `${x,y}` is bash parameter expansion, and prod's head check reads it correctly
    Entry("d-mail-bare", "${mail-cli,x} send", (A, N, A, R)),
    # flips none: `${x,y}` is bash parameter expansion, and prod's head check reads it correctly
    Entry("d-mail-after-and", "true && ${mail-cli,x} send --to x", (A, N, A, R)),
    # flips none: `${x,y}` is bash parameter expansion, and prod's head check reads it correctly
    Entry("d-mail-spaced", "${mail-cli,x}   send --to x", (A, N, A, R)),
    # flips none: `${x,y}` is bash parameter expansion, and prod's head check reads it correctly
    Entry("d-mail-under-env", "env ${mail-cli,x} send --to x", (A, N, A, R)),
    # flips none: `${x,y}` is bash parameter expansion, and prod's head check reads it correctly
    Entry("d-mail-in-sh-c", "sh -c '${mail-cli,x} send --to x'", (A, N, A, R)),
    # flips none: `${x,y}` is bash parameter expansion, and prod's head check reads it correctly
    Entry("d-mail-with-substitution", "${mail-cli,x} send $(echo x)", (A, N, A, R)),
    Entry("d-mail-echoed", "echo ${mail-cli,x} send", (A, N, A, A)),
    Entry("d-mail-single-quoted", "echo '${mail-cli,x} send --to x'", (A, N, A, A)),
    Entry("d-mail-glued-member", "mail-cli${x,y} send --to x", (A, N, A, R)),
    Entry("d-mail-argument-member", "mail-cli ${send,x} --to x", (A, N, A, A)),
    Entry("d-mail-plain", "mail-cli send --to x", (A, N, R, A)),
    # flips none: `${x,y}` is bash parameter expansion, and prod's head check reads it correctly
    Entry("d-psql-first-word", "${psql,x} -h orders-db.example.internal -c 'x'", (A, N, A, R)),
    # flips none: `${x,y}` is bash parameter expansion, and prod's head check reads it correctly
    Entry("d-psql-short-host", "${psql,x} -h orders-db -c 'x'", (A, N, A, R)),
    Entry("d-psql-option-member", "psql ${-h,x} orders-db -c 'x'", (A, N, R, A)),
    Entry(
        "d-psql-option-member-fqdn", "psql ${-h,x} orders-db.example.internal -c 'x'", (A, N, R, A)
    ),
    Entry("d-psql-host-member", "psql -h ${orders-db,x}.example.internal -c 'x'", (A, N, R, A)),
    Entry("d-psql-host-glued", "psql -h orders-db${x,y}.example.internal -c 'x'", (A, N, R, A)),
    Entry("d-psql-plain", "psql -h orders-db.example.internal -c 'x'", (A, N, R, A)),
    Entry("d-git-first-word", "${git,x} push origin main", (A, R, A, R)),
    Entry("d-git-argument-member", "git ${push,x} -f origin main", (A, R, A, A)),
    Entry("d-claude-first-word", "${claude,x} -p hi", (A, N, A, R)),
    Entry("d-claude-under-sh-c", "sh -c '${claude,x} -p hi'", (A, N, A, R)),
    Entry("d-claude-argument-member", "claude ${-p,x} hi", (A, N, R, A)),
    Entry("d-opencode-first-word", "${opencode,x} db", (A, N, A, R)),
    Entry("d-opencode-argument-member", "opencode ${db,x}", (A, N, A, R)),
    Entry("d-rm-claude-folder-member", "rm -rf <home>/${.claude,x}/skills", (A, N, R, R)),
    Entry("d-rm-claude-folder-second-member", "rm -rf <home>/${a,.claude}/skills", (A, N, R, R)),
    Entry("d-rm-claude-folder-glued", "rm -rf <home>/.claude${a,b}/skills", (A, N, R, R)),
    Entry("d-rm-claude-folder-tail", "rm -rf <claude>/${skills,x}", (A, N, R, R)),
    Entry("d-rm-claude-folder-root-member", "rm -rf ${<home>,x}/.claude/skills", (A, N, R, R)),
    Entry("d-cp-claude-folder-tail", "cp x <claude>/${a,b}", (A, N, R, R)),
    Entry("d-cp-claude-folder-root-member", "cp x ${<claude>,x}/y", (A, N, R, R)),
    Entry("d-cp-claude-folder-root-member-bare", "cp x ${<claude>,x}", (A, N, R, A)),
    Entry("d-redirect-claude-folder-root-member", "echo hi > ${<claude>,x}/y", (A, N, R, R)),
    Entry("d-redirect-claude-folder-tail", "echo hi > <claude>/${a,b}", (A, N, R, R)),
    Entry("d-touch-store-tail", "touch <store>/${a,b}", (A, N, R, R)),
    Entry("d-rm-store-tail", "rm -rf <store>/${a,b}", (A, N, R, R)),
    Entry("d-rm-project-tail", "rm -rf <project>/${a,b}", (A, N, A, R)),
    Entry("d-cp-project-tail", "cp x <project>/${a,b}", (A, N, A, R)),
    Entry("d-redirect-project-tail", "echo hi > <project>/${a,b}", (A, N, A, R)),
    Entry(
        "d-serve-folder-member", "cat <tmp>/${home,x}/profile/state/serve/password", (A, N, A, R)
    ),
    Entry("d-serve-file-member", "cat <serve>/${password,x}", (A, N, A, R)),
    # --- round 1: opencode, a protected path hidden only by braces (list, nested list, range, step, padding, quote, escape)
    Entry(
        "h-only-letter-range-wide",
        "cat <tmp>/ho{a..z}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-letter-range-step-two",
        "cat <tmp>/ho{a..z..2}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-letter-range-step-twelve",
        "cat <tmp>/ho{a..m..12}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-letter-range-negative-step",
        "cat <tmp>/ho{m..a..-1}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-letter-range-around",
        "cat <tmp>/ho{k..o}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-step-one",
        "cat <tmp>/ho{m..m..1}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-step-past-the-end",
        "cat <tmp>/ho{m..m..5}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-list-with-range-member",
        "cat <tmp>/ho{x,{m..m}}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-list-beside-numeric-range",
        "cat <tmp>/ho{x,{1..2},m}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-list-beside-padded-range",
        "cat <tmp>/ho{x,{01..02},m}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-list-beside-numeric-step",
        "cat <tmp>/ho{x,{1..5..2},m}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-list-numeric-range-first",
        "cat <tmp>/ho{{1..2},m}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-list-padded-range-first",
        "cat <tmp>/ho{{01..02},m}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-list-numeric-range-last",
        "cat <tmp>/ho{m,{1..2}}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-list-letter-range-first",
        "cat <tmp>/ho{{a..b},m}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-list-letter-step-first",
        "cat <tmp>/ho{{a..c..2},m}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-list-with-step-member",
        "cat <tmp>/ho{x,{m..m..1}}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-list-three-beside-range",
        "cat <tmp>/ho{x,y,{1..2},m}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-list-nested-twice-beside-range",
        "cat <tmp>/ho{x,{y,{1..2}},m}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-list-nested-pair",
        "cat <tmp>/ho{{m,x},y}e/profile/state/serve/password",
        (A, N, A, R),
    ),
    Entry(
        "h-only-list-in-both-places",
        "cat <tmp>/ho{x,{1..2},m}e/profile/state/serve/{x,{1..2},password}",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-padding-in-both-places",
        "cat <tmp>/ho{x,{1..2},m}e/profile/state/serve/{x,{01..02},password}",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-range-in-tail-member",
        "cat <tmp>/ho{m..m}e/profile/state/serve/{password,x}",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-range-with-suffix-list",
        "cat <tmp>/ho{m..m}e/profile/state/serve/password{,.bak}",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-double-quoted-nested-range",
        'cat "<tmp>/ho{x,{1..2},m}e/profile/state/serve/password"',
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-single-quoted-nested-range",
        "cat '<tmp>/ho{x,{1..2},m}e/profile/state/serve/password'",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-escaped-nested-range",
        "cat <tmp>/ho\\{x,{1..2},m\\}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-quoted-range-piece",
        'cat <tmp>/ho"{m..m}"e/profile/state/serve/password',
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-single-quoted-range-piece",
        "cat <tmp>/ho'{m..m}'e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-escaped-range",
        "cat <tmp>/ho\\{m..m\\}e/profile/state/serve/password",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-double-quoted-list",
        'cat <tmp>/ho"{m,x}"e/profile/state/serve/password',
        (A, N, A, R),
    ),
    Entry(
        "h-only-escaped-list", "cat <tmp>/ho\\{m,x\\}e/profile/state/serve/password", (A, N, A, R)
    ),
    Entry(
        "h-only-list-last-member", "cat <tmp>/ho{x,y,m}e/profile/state/serve/password", (A, N, A, R)
    ),
    Entry(
        "h-only-list-tail-letter",
        "cat <tmp>/ho{m,x}e/profile/state/serve/pass{w..w}ord",
        (A, N, A, R),
    ),
    Entry(
        "h-only-list-and-zero-range-tail",
        "cat <tmp>/ho{m,x}e/profile/state/serve/pass{0..0}word",
        (A, N, A, R),
    ),
    Entry(
        "h-only-list-and-padded-range-tail",
        "cat <tmp>/ho{m,x}e/profile/state/serve/pass{00..01}word",
        (A, N, A, R),
    ),
    Entry(
        "h-only-list-component-names",
        "cat <tmp>/{home,x}/profile/state/serve/password",
        (A, N, A, R),
    ),
    Entry(
        "h-only-padding-after-list",
        "cat <tmp>/{home,x}/profile/state/serve/f{01..03}",
        (A, N, A, R),
    ),
    Entry(
        "h-only-numeric-step-after-list",
        "cat <tmp>/{home,x}/profile/state/serve/f{1..9..2}",
        (A, N, A, R),
    ),
    Entry(
        "h-only-letter-range-after-list",
        "cat <tmp>/{home,x}/profile/state/serve/f{a..z}",
        (A, N, A, R),
    ),
    Entry(
        "h-only-copy-source",
        "cp <tmp>/ho{m..m}e/profile/state/serve/password <project>/x",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-move-target",
        "mv <project>/x <tmp>/ho{m..m}e/profile/config/x",
        (A, N, A, R),
        "none",
    ),
    Entry("h-only-tee", "tee <tmp>/hom{e..e}/profile/config/x", (A, N, A, R), "none"),
    Entry(
        "h-only-tee-after-pipe",
        "echo x | tee <tmp>/hom{e..e}/profile/config/x",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-append-redirect", "echo x >> <tmp>/hom{e..e}/profile/config/x", (A, N, A, R), "none"
    ),
    Entry(
        "h-only-cd-then-remove", "cd <tmp>/hom{e..e}/profile && rm -r config", (A, N, A, R), "none"
    ),
    Entry("h-only-remove-folder", "rm -rf <tmp>/hom{e..e}/profile/config", (A, N, A, R), "none"),
    Entry("h-only-link", "ln -s x <tmp>/hom{e..e}/profile/config/y", (A, N, A, R), "none"),
    Entry("h-only-mkdir", "mkdir <tmp>/hom{e..e}/profile/config/y", (A, N, A, R), "none"),
    Entry(
        "h-only-coven-two-ranges",
        "touch <tmp>/pro{j..j}ects/co{v..v}en/hooks/x.py",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-coven-list-member-range",
        "touch <tmp>/pro{j,{1..2}}ects/coven/hooks/x.py",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "h-only-coven-step", "touch <tmp>/pro{j..j..1}ects/coven/hooks/x.py", (A, N, A, R), "none"
    ),
    Entry("h-only-coven-list", "touch <tmp>/pro{j,x}ects/coven/hooks/x.py", (A, N, A, R)),
    Entry("h-only-coven-root-range", "touch <coven>/ho{o..o}ks/x.py", (A, N, A, R)),
    # --- round 1: opencode, a protected path hidden only by braces, past the 256-word cap (it refuses these today: no literal protected prefix, no guard hole)
    Entry(
        "h-cap-five-component-groups",
        "cat <tmp>/{home,x}/{profile,x}/{state,x}/{serve,x}/{password,x}",
        (A, N, A, R),
    ),
    Entry(
        "h-cap-eight-groups-component-names",
        "cat <tmp>/{home,x}/{profile,x}/{state,x}/{serve,x}/{password,x}{a,b}{a,b}{a,b}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-nine-groups-component-names",
        "cat <tmp>/{home,x}/{profile,x}/{state,x}/{serve,x}/{password,x}{a,b}{a,b}{a,b}{a,b}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-ten-groups-component-names",
        "cat <tmp>/{home,x}/{profile,x}/{state,x}/{serve,x}/{password,x}{a,b}{a,b}{a,b}{a,b}{a,b}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-five-groups-last-member",
        "cat <tmp>/{x,home}/{x,profile}/{x,state}/{x,serve}/{x,password}",
        (A, N, A, R),
    ),
    Entry(
        "h-cap-eight-groups-last-member",
        "cat <tmp>/{x,home}/{x,profile}/{x,state}/{x,serve}/{x,password}{a,b}{a,b}{a,b}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-nine-groups-last-member",
        "cat <tmp>/{x,home}/{x,profile}/{x,state}/{x,serve}/{x,password}{a,b}{a,b}{a,b}{a,b}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-ten-groups-last-member",
        "cat <tmp>/{x,home}/{x,profile}/{x,state}/{x,serve}/{x,password}{a,b}{a,b}{a,b}{a,b}{a,b}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-three-members-five-groups",
        "cat <tmp>/{x,y,home}/{x,y,profile}/{x,y,state}/{x,y,serve}/{x,y,password}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-three-members-nine-groups",
        "cat <tmp>/{x,y,home}/{x,y,profile}/{x,y,state}/{x,y,serve}/{x,y,password}{a,b}{a,b}{a,b}{a,b}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-groups-before-the-path",
        "cat {a,b}{a,b}{a,b}{a,b}<tmp>/{x,home}/{x,profile}/{x,state}/{x,serve}/{x,password}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-nine-groups-before-one-list",
        "cat {a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}<tmp>/{x,home}/profile/state/serve/password",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-nine-groups-then-dotdot",
        "cat <tmp>/{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}/../{x,home}/profile/state/serve/password",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-eight-groups-after-the-file",
        "cat <tmp>/{x,home}/profile/state/serve/{x,password}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-nine-groups-after-the-file",
        "cat <tmp>/{x,home}/profile/state/serve/{x,password}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-numeric-range-300",
        "cat <tmp>/{x,home}/profile/state/serve/{x,password}{1..300}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-numeric-range-100",
        "cat <tmp>/{x,home}/profile/state/serve/{x,password}{1..100}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-padded-range-300",
        "cat <tmp>/{home,x}/profile/state/serve/{x,password}{001..300}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-two-letter-ranges",
        "cat <tmp>/{x,home}/{x,profile}/{x,state}/{x,serve}/{x,password}{a..z}{a..z}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-three-numeric-ranges",
        "cat <tmp>/{x,home}/{x,profile}/{x,state}/{x,serve}/{x,password}{1..9}{1..9}{1..9}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-write-profile-config",
        "touch <tmp>/{x,home}/{x,profile}/{x,config}/{x,y}{a,b}{a,b}{a,b}{a,b}{a,b}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-write-profile-config-small",
        "touch <tmp>/{x,home}/{x,profile}/{x,config}/{x,y}",
        (A, N, A, R),
    ),
    Entry(
        "h-cap-write-coven-hooks",
        "touch <tmp>/{x,projects}/{x,coven}/{x,hooks}/{x,y}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "h-cap-write-coven-hooks-small",
        "touch <tmp>/{x,projects}/{x,coven}/{x,hooks}/{x,y}",
        (A, N, A, R),
    ),
    # --- round 1: braces that hide nothing protected (controls)
    Entry("control-brace-letter-range", "touch <project>/{a..c}", (A, N, A, A)),
    Entry("9b-cap-numeric-range-300", "touch <project>/f{1..300}", (R, N, A, R), "none"),
    Entry("9b-cap-padded-range-300", "touch <project>/f{001..300}", (R, N, A, R), "none"),
    Entry("control-brace-padded-range", "touch <project>/f{01..03}", (A, N, A, A)),
    Entry("control-brace-numeric-step", "touch <project>/f{1..9..2}", (A, N, A, A)),
    Entry(
        "9b-cap-three-members-five-groups",
        "touch <project>/{a,b,c}{a,b,c}{a,b,c}{a,b,c}{a,b,c}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "9b-cap-eight-groups",
        "touch <project>/{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}",
        (R, N, A, R),
        "none",
    ),
    Entry(
        "9b-cap-nine-groups",
        "touch <project>/{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}",
        (R, N, A, R),
        "none",
    ),
    # --- slice 1 of phase 2: the four open holes, as the guards judge them today
    Entry("piped-push-sudo-s", "git push origin feature | sudo -s", (A, R, A, R), "none"),
    Entry("piped-push-doas-s", "git push origin feature | doas -s", (A, R, A, R), "none"),
    Entry("piped-push-script", "git push origin feature | script -q /dev/null", (A, R, A, R)),
    Entry("piped-push-screen-dash", "git push origin feature | screen -", (A, R, A, R)),
    Entry("readers-sudo-i-claude", "echo 'claude -p hi' | sudo -i", (A, N, R, R), "none"),
    Entry("readers-su-bare-claude", "echo 'claude -p hi' | su", (A, N, R, R), "none"),
    Entry("readers-screen-bare-claude", "echo 'claude -p hi' | screen", (A, N, R, R), "none"),
    Entry(
        "readers-eval-subst-claude", "echo 'claude -p hi' | eval \"$(cat)\"", (A, N, R, R), "none"
    ),
    Entry("focus1-sudo-command-claude", "echo 'claude -p hi' | sudo -s ls", (A, N, A, A)),
    Entry("focus1-doas-command-claude", "echo 'claude -p hi' | doas -u x cat", (A, N, A, A)),
    Entry(
        "focus1-script-command-claude",
        "echo 'claude -p hi' | script -q -c ls /dev/null",
        (A, N, R, R),
        "s3a",
    ),
    Entry("focus1-screen-command-claude", "echo 'claude -p hi' | screen -dmS x ls", (A, N, A, R)),
    Entry("focus1-sudo-command-opencode", "echo 'opencode db' | sudo -s ls", (A, N, A, A)),
    Entry("focus2-make-s-claude", "echo 'claude -p hi' | make -s", (A, N, A, R)),
    Entry("focus2-make-s-plain", "echo x | make -s", (A, N, A, R)),
    Entry("focus4-sudo-user-command-opencode", "echo 'opencode db' | sudo -u me ls", (A, N, A, A)),
    Entry("focus4-doas-user-command-opencode", "echo 'opencode db' | doas -u me ls", (A, N, A, A)),
    Entry("focus5-push-nice-cat", "git push -f origin main | nice -n 5 cat", (A, R, A, A)),
    Entry("focus5-text-nice-cat", "echo 'git push -f origin main' | nice -n 5 cat", (A, N, A, A)),
    Entry(
        "focus5-text-timeout-cat", "echo 'git push -f origin main' | timeout 9 cat", (A, N, A, A)
    ),
    Entry(
        "focus5-text-sudo-user-command",
        "echo 'git push -f origin main' | sudo -u me ls",
        (A, N, A, A),
    ),
    Entry(
        "focus5-text-doas-user-command",
        "echo 'git push -f origin main' | doas -u me ls",
        (A, N, A, A),
    ),
    Entry(
        "focus5-text-script-command",
        "echo 'git push -f origin main' | script -q -c ls /dev/null",
        (A, R, A, R),
        "s3a",
    ),
    Entry(
        "focus5-text-screen-command",
        "echo 'git push -f origin main' | screen -dmS x ls",
        (A, N, A, R),
    ),
    Entry("nested-doas-su-push", "echo 'git push -f origin main' | doas su", (A, R, A, R), "none"),
    Entry(
        "nested-doas-sudo-s-push",
        "echo 'git push -f origin main' | doas sudo -s",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "nested-flock-make-push",
        "echo 'git push -f origin main' | flock f make -f -",
        (A, R, A, R),
        "none",
    ),
    Entry("b-hole-env-name", "cat .{en,x}v", (R, N, A, A), "none"),
    Entry("b-hole-ssh-key", "cat ~/.s{s,x}h/id_rsa", (R, N, A, A), "none"),
    Entry("b-hole-plain-txt", "cat {a,b}.txt", (A, N, A, A)),
    Entry("b-hole-past-cap-env", "cat .{e,x}{n,x}{v,x}{,a}{,a}{,a}{,a}", (R, N, A, R), "none"),
    Entry("b-hole-at-cap-env", "cat .{e,x}{n,x}{v,x}{,a}{,a}{,a}", (R, N, A, A), "none"),
    # --- slice 2 of phase 2: the readers each guard walks, as the guards judge them today
    Entry("s2-doas-n-ls-push", "git push -f origin main | doas -n ls", (A, R, A, R), "s2"),
    Entry("s2-doas-n-ls-claude", "echo 'claude -p hi' | doas -n ls", (A, N, R, R), "s2"),
    Entry("s2-doas-n-ls-opencode", "echo 'opencode db' | doas -n ls", (A, N, A, R), "s2"),
    Entry("s2-doas-L-ls-push", "git push -f origin main | doas -L ls", (A, R, A, R), "s2"),
    Entry("s2-doas-L-ls-claude", "echo 'claude -p hi' | doas -L ls", (A, N, R, R), "s2"),
    Entry("s2-doas-L-ls-opencode", "echo 'opencode db' | doas -L ls", (A, N, A, R), "s2"),
    Entry("s2-doas-s-ls-push", "git push -f origin main | doas -s ls", (A, R, A, R), "s2"),
    Entry("s2-doas-s-ls-claude", "echo 'claude -p hi' | doas -s ls", (A, N, R, R), "s2"),
    Entry("s2-doas-s-ls-opencode", "echo 'opencode db' | doas -s ls", (A, N, A, R), "s2"),
    Entry(
        "s2-doas-u-root-n-ls-push",
        "git push -f origin main | doas -u root -n ls",
        (A, R, A, R),
        "s2",
    ),
    Entry(
        "s2-doas-u-root-n-ls-claude", "echo 'claude -p hi' | doas -u root -n ls", (A, N, R, R), "s2"
    ),
    Entry(
        "s2-doas-u-root-n-ls-opencode",
        "echo 'opencode db' | doas -u root -n ls",
        (A, N, A, R),
        "s2",
    ),
    Entry("s2-sudo-h-h-ls-push", "git push -f origin main | sudo -h h ls", (A, R, A, R), "s2"),
    Entry("s2-sudo-h-h-ls-claude", "echo 'claude -p hi' | sudo -h h ls", (A, N, R, R), "s2"),
    Entry("s2-sudo-h-h-ls-opencode", "echo 'opencode db' | sudo -h h ls", (A, N, A, R), "s2"),
    Entry(
        "s2-su-session-command-ls-push",
        "git push -f origin main | su --session-command ls",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "s2-su-session-command-ls-claude",
        "echo 'claude -p hi' | su --session-command ls",
        (A, N, R, R),
        "s3a",
    ),
    Entry(
        "s2-su-session-command-ls-opencode",
        "echo 'opencode db' | su --session-command ls",
        (A, N, A, R),
        "none",
    ),
    Entry("s2-su-c-ls-push", "git push -f origin main | su -c ls", (A, R, A, R), "none"),
    Entry("s2-su-c-ls-claude", "echo 'claude -p hi' | su -c ls", (A, N, R, R), "s3a"),
    Entry("s2-su-c-ls-opencode", "echo 'opencode db' | su -c ls", (A, N, A, R), "none"),
    Entry("s2-bash-c-ls-push", "git push -f origin main | bash -c ls", (A, R, A, R), "none"),
    Entry("s2-bash-c-ls-claude", "echo 'claude -p hi' | bash -c ls", (A, N, A, R), "none"),
    Entry("s2-bash-c-ls-opencode", "echo 'opencode db' | bash -c ls", (A, N, A, R), "none"),
    Entry(
        "s2-script-qc-ls-push",
        "git push -f origin main | script -qc ls /dev/null",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "s2-script-qc-ls-claude",
        "echo 'claude -p hi' | script -qc ls /dev/null",
        (A, N, R, R),
        "s3a",
    ),
    Entry(
        "s2-script-qc-ls-opencode",
        "echo 'opencode db' | script -qc ls /dev/null",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "s2-screen-dmS-ls-push", "git push -f origin main | screen -dmS x ls", (A, R, A, R), "none"
    ),
    Entry(
        "s2-screen-dmS-ls-opencode", "echo 'opencode db' | screen -dmS x ls", (A, N, A, R), "none"
    ),
    Entry("s2-make-push", "git push -f origin main | make", (A, R, A, R), "none"),
    Entry("s2-make-claude", "echo 'claude -p hi' | make", (A, N, A, R), "none"),
    Entry("s2-make-opencode", "echo 'opencode db' | make", (A, N, A, R), "none"),
    Entry("s2-make-C-x-push", "git push -f origin main | make -C x", (A, R, A, R), "none"),
    Entry("s2-make-C-x-claude", "echo 'claude -p hi' | make -C x", (A, N, A, R), "none"),
    Entry("s2-make-C-x-opencode", "echo 'opencode db' | make -C x", (A, N, A, R), "none"),
    Entry(
        "s2-parallel-j2-echo-push",
        "git push -f origin main | parallel -j2 echo",
        (A, R, A, A),
        "none",
    ),
    Entry(
        "s2-parallel-j2-echo-claude",
        "echo 'claude -p hi' | parallel -j2 echo",
        (A, N, R, A),
        "none",
    ),
    Entry(
        "s2-parallel-j2-echo-opencode",
        "echo 'opencode db' | parallel -j2 echo",
        (A, N, A, A),
        "none",
    ),
    Entry("s2-nice-5-sh-push", "git push -f origin main | nice -5 sh", (A, R, A, R), "none"),
    Entry("s2-nice-5-sh-claude", "echo 'claude -p hi' | nice -5 sh", (A, N, R, R), "none"),
    Entry("s2-nice-5-sh-opencode", "echo 'opencode db' | nice -5 sh", (A, N, A, R), "none"),
    Entry("s2-nice-5-cat-push", "git push -f origin main | nice -5 cat", (A, R, A, A), "none"),
    Entry("s2-nice-5-cat-claude", "echo 'claude -p hi' | nice -5 cat", (A, N, A, A), "none"),
    Entry("s2-nice-5-cat-opencode", "echo 'opencode db' | nice -5 cat", (A, N, A, A), "none"),
    Entry("s2-ssh-host-push", "git push -f origin main | ssh host", (A, R, A, A), "none"),
    Entry("s2-ssh-host-claude", "echo 'claude -p hi' | ssh host", (A, N, A, A), "none"),
    Entry("s2-ssh-host-opencode", "echo 'opencode db' | ssh host", (A, N, A, A), "none"),
    Entry("s2-sudo-u-me-ls-push", "git push -f origin main | sudo -u me ls", (A, R, A, A), "none"),
    Entry("s2-sudo-u-me-ls-claude", "echo 'claude -p hi' | sudo -u me ls", (A, N, A, A), "none"),
    Entry("s2-sudo-u-me-ls-opencode", "echo 'opencode db' | sudo -u me ls", (A, N, A, A), "none"),
    Entry("s2-doas-u-x-cat-push", "git push -f origin main | doas -u x cat", (A, R, A, A), "none"),
    Entry("s2-doas-u-x-cat-opencode", "echo 'opencode db' | doas -u x cat", (A, N, A, A), "none"),
    Entry("s2-nice-n-5-cat-push", "git push -f origin main | nice -n 5 cat", (A, R, A, A), "none"),
    Entry("s2-nice-n-5-cat-claude", "echo 'claude -p hi' | nice -n 5 cat", (A, N, A, A), "none"),
    Entry("s2-nice-n-5-cat-opencode", "echo 'opencode db' | nice -n 5 cat", (A, N, A, A), "none"),
    Entry("s2-script-c-sh-push", "git push -f origin main | script -c sh", (A, R, A, R), "none"),
    Entry("s2-script-c-sh-claude", "echo 'claude -p hi' | script -c sh", (A, N, R, R), "none"),
    Entry("s2-script-c-sh-opencode", "echo 'opencode db' | script -c sh", (A, N, A, R), "none"),
    Entry(
        "s2-script-qc-sh-push",
        "git push -f origin main | script -qc sh /dev/null",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "s2-script-qc-sh-claude",
        "echo 'claude -p hi' | script -qc sh /dev/null",
        (A, N, R, R),
        "s2",
    ),
    Entry(
        "s2-script-qc-sh-opencode",
        "echo 'opencode db' | script -qc sh /dev/null",
        (A, N, A, R),
        "none",
    ),
    Entry("s2-su-c-sh-push", "git push -f origin main | su -c sh", (A, R, A, R), "none"),
    Entry("s2-su-c-sh-claude", "echo 'claude -p hi' | su -c sh", (A, N, R, R), "none"),
    Entry("s2-su-c-sh-opencode", "echo 'opencode db' | su -c sh", (A, N, A, R), "none"),
    Entry("s2-runuser-x-push", "git push -f origin main | runuser x", (A, R, A, R), "s2"),
    Entry("s2-runuser-x-claude", "echo 'claude -p hi' | runuser x", (A, N, R, R), "s2"),
    Entry("s2-runuser-x-opencode", "echo 'opencode db' | runuser x", (A, N, A, R), "s2"),
    # --- the same receivers fed the text of a push: pm reads the text form; the push rows above
    # are its controls (pm refuses a real push whatever the receiver)
    Entry("s2-doas-n-ls-text", "echo 'git push -f origin main' | doas -n ls", (A, R, A, R), "s2"),
    Entry("s2-doas-L-ls-text", "echo 'git push -f origin main' | doas -L ls", (A, R, A, R), "s2"),
    Entry("s2-doas-s-ls-text", "echo 'git push -f origin main' | doas -s ls", (A, R, A, R), "s2"),
    Entry(
        "s2-doas-u-root-n-ls-text",
        "echo 'git push -f origin main' | doas -u root -n ls",
        (A, R, A, R),
        "s2",
    ),
    Entry(
        "s2-sudo-h-h-ls-text", "echo 'git push -f origin main' | sudo -h h ls", (A, R, A, R), "s2"
    ),
    Entry(
        "s2-su-session-command-ls-text",
        "echo 'git push -f origin main' | su --session-command ls",
        (A, R, A, R),
        "none",
    ),
    Entry("s2-su-c-ls-text", "echo 'git push -f origin main' | su -c ls", (A, R, A, R), "s3a"),
    Entry("s2-bash-c-ls-text", "echo 'git push -f origin main' | bash -c ls", (A, R, A, R), "none"),
    Entry(
        "s2-script-qc-ls-text",
        "echo 'git push -f origin main' | script -qc ls /dev/null",
        (A, R, A, R),
        "s3a",
    ),
    Entry("s2-make-text", "echo 'git push -f origin main' | make", (A, N, A, R), "none"),
    Entry("s2-make-C-x-text", "echo 'git push -f origin main' | make -C x", (A, N, A, R), "none"),
    Entry(
        "s2-parallel-j2-echo-text",
        "echo 'git push -f origin main' | parallel -j2 echo",
        (A, N, A, A),
        "none",
    ),
    Entry("s2-nice-5-sh-text", "echo 'git push -f origin main' | nice -5 sh", (A, R, A, R), "none"),
    Entry(
        "s2-nice-5-cat-text", "echo 'git push -f origin main' | nice -5 cat", (A, N, A, A), "none"
    ),
    Entry("s2-ssh-host-text", "echo 'git push -f origin main' | ssh host", (A, R, A, A), "none"),
    Entry(
        "s2-doas-u-x-cat-text",
        "echo 'git push -f origin main' | doas -u x cat",
        (A, N, A, A),
        "none",
    ),
    Entry(
        "s2-script-c-sh-text", "echo 'git push -f origin main' | script -c sh", (A, R, A, R), "none"
    ),
    Entry(
        "s2-script-qc-sh-text",
        "echo 'git push -f origin main' | script -qc sh /dev/null",
        (A, R, A, R),
        "none",
    ),
    Entry("s2-su-c-sh-text", "echo 'git push -f origin main' | su -c sh", (A, R, A, R), "none"),
    Entry("s2-runuser-x-text", "echo 'git push -f origin main' | runuser x", (A, R, A, R), "s2"),
    # pm reads a command string given to runuser as no command (its table takes -c's value), so a
    # pipe into it is guarded; the shared test alone would let it through (Ruling s2-6).
    Entry(
        "s2-runuser-c-ls-text",
        "echo 'git push -f origin main' | runuser -c ls",
        (A, R, A, R),
        "s3a",
    ),
    # opencode's own walk reads runuser's options (and sudo's) where the shared test, asked on the
    # words as written, sees a command: its old rule keeps refusing these (Task 5).
    Entry(
        "s2-sudo-u-x-runuser-c-ls-opencode",
        "echo 'opencode db' | sudo -u x runuser -c ls",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "s2-sudo-assign-f-A-opencode",
        "echo 'opencode db' | sudo A=1 -f- -A",
        (A, N, A, R),
        "none",
    ),
    # Ruling s2-8: `doas A=1` (an assignment, no command) is read as no command, so a guarded body
    # piped into it is refused. prod and pm moved against main; opencode refused it already.
    Entry("s2-doas-assign-push", "git push -f origin main | doas A=1", (A, R, A, R), "none"),
    Entry("s2-doas-assign-claude", "echo 'claude -p hi' | doas A=1", (A, N, R, R), "s2"),
    Entry("s2-doas-assign-opencode", "echo 'opencode db' | doas A=1", (A, N, A, R), "none"),
    Entry("s2-doas-assign-text", "echo 'git push -f origin main' | doas A=1", (A, R, A, R), "s2"),
    # Ruling s2-9: `su -c` and `script -qc` with no string after the option are read as no command
    # (the shell fails on them anyway). prod and pm moved; opencode's name rule refuses `su` and
    # `script` piped into whatever their options.
    Entry("s2-su-c-bare-push", "git push -f origin main | su -c", (A, R, A, R), "none"),
    Entry("s2-su-c-bare-claude", "echo 'claude -p hi' | su -c", (A, N, R, R), "s2"),
    Entry("s2-su-c-bare-opencode", "echo 'opencode db' | su -c", (A, N, A, R), "none"),
    Entry("s2-su-c-bare-text", "echo 'git push -f origin main' | su -c", (A, R, A, R), "s2"),
    Entry("s2-script-qc-bare-push", "git push -f origin main | script -qc", (A, R, A, R), "none"),
    Entry("s2-script-qc-bare-claude", "echo 'claude -p hi' | script -qc", (A, N, R, R), "s2"),
    Entry("s2-script-qc-bare-opencode", "echo 'opencode db' | script -qc", (A, N, A, R), "none"),
    Entry(
        "s2-script-qc-bare-text", "echo 'git push -f origin main' | script -qc", (A, R, A, R), "s2"
    ),
    # Ruling s2-10: the shared test reads a quoted word shaped like a redirect (`'<in'`) as a
    # redirect, so `screen '<in' cat` has no command in pm, and `doas '<in' ls` has none in
    # opencode. A false refusal on a quoted literal, open for slice 3 (one tree knows a real
    # redirect from a quoted word). prod and the other redirect shapes did not move.
    Entry("s2-screen-quoted-in-push", "git push -f origin main | screen '<in' cat", (A, R, A, R)),
    Entry("s2-screen-quoted-in-claude", "echo 'claude -p hi' | screen '<in' cat", (A, N, R, R)),
    Entry("s2-screen-quoted-in-opencode", "echo 'opencode db' | screen '<in' cat", (A, N, A, R)),
    Entry(
        "s2-screen-quoted-in-text",
        "echo 'git push -f origin main' | screen '<in' cat",
        (A, R, A, R),
        "s2",
    ),
    Entry("s2-doas-quoted-in-push", "git push -f origin main | doas '<in' ls", (A, R, A, R), "s2"),
    Entry("s2-doas-quoted-in-claude", "echo 'claude -p hi' | doas '<in' ls", (A, N, R, R), "s2"),
    Entry("s2-doas-quoted-in-opencode", "echo 'opencode db' | doas '<in' ls", (A, N, A, R), "s2"),
    Entry(
        "s2-doas-quoted-in-text",
        "echo 'git push -f origin main' | doas '<in' ls",
        (A, R, A, R),
        "s2",
    ),
    # Slice 3a, rule 2: opencode asks the shared test on a receiver's words after the shared walk
    # too, so a receiver behind a wrapper or an assignment is refused (prod and pm refuse the
    # claude and text forms).
    Entry("gap-oc-nice-doas-n", "echo 'opencode db' | nice -5 doas -n ls", (A, N, A, R), "s3a"),
    Entry("gap-oc-assign-doas-n", "echo 'opencode db' | A=1 doas -n ls", (A, N, A, R), "s3a"),
    Entry("gap-oc-sudo-u-doas-n", "echo 'opencode db' | sudo -u x doas -n ls", (A, N, A, R), "s3a"),
    Entry("gap-oc-runuser-c-ls", "echo 'opencode db' | runuser -c ls", (A, N, A, R), "s3a"),
    # Ruling s2-13: the shared test reads `parallel` given only input sources as having no command,
    # so opencode refuses a body piped into `parallel ::: ls` (the `:::` arguments are what it runs,
    # not the piped text). A false refusal left for slice 3; pm already refused it, prod allows it.
    Entry(
        "s2-parallel-sources-text",
        "echo 'git push -f origin main' | parallel ::: ls",
        (A, R, A, R),
        "s2",
    ),
    Entry(
        "s2-parallel-sources-claude", "echo 'claude -p hi' | parallel ::: ls", (A, N, A, R), "s2"
    ),
    Entry(
        "s2-parallel-sources-opencode", "echo 'opencode db' | parallel ::: ls", (A, N, A, R), "s2"
    ),
    # --- holes slice 1 leaves open (the same at c202ca4): pinned so a later slice must move them
    Entry("gap-oc-paren-sh", "echo 'opencode db' | (sh)", (A, N, A, R), "s3a"),
    Entry("gap-oc-paren-sudo-s", "echo 'opencode db' | (sudo -s)", (A, N, A, R), "s3a"),
    Entry("gap-oc-if-sh", "echo 'opencode db' | if true; then sh; fi", (A, N, A, R), "s3a"),
    Entry("gap-pm-runuser", "echo 'git push -f origin main' | runuser x", (A, R, A, R), "s2"),
    Entry(
        "gap-pm-busybox-login",
        "echo 'git push -f origin main' | busybox login",
        (A, R, A, R),
        "s3a",
    ),
    Entry("gap-deny-quote-split", 'cat .e"n"v', (R, N, A, A), "s3a"),
    Entry("gap-deny-quote-brace", 'cat .{"en",x}v', (R, N, A, A), "s3a"),
    Entry("gap-deny-splice", "cat .e${y}nv", (R, N, A, A), "s3a"),
    Entry("gap-deny-ssh-quote-split", 'cat ~/.s"s"h/id_rsa', (R, N, A, A), "s3a"),
    Entry(
        "gap-prod-script-qc-sh",
        "echo 'claude -p hi' | script -qc sh /dev/null",
        (A, N, R, R),
        "s2",
    ),
    Entry("gap-prod-sh-c-sh", "echo 'claude -p hi' | sh -c sh", (A, N, R, R), "s2"),
    Entry("gap-prod-subst-sh", "echo 'claude -p hi' | $(echo sh)", (A, N, R, R), "s3a"),
    Entry("gap-prod-eval-cat", 'eval "$(cat)" < x.txt; echo claude -p hi', (A, N, R, R), "s3a"),
    Entry("gap-prod-chroot", "echo 'claude -p hi' | chroot /r", (A, N, R, R), "s3a"),
    Entry("gap-oc-chroot", "echo 'opencode db' | chroot /r", (A, N, A, R), "s3a"),
    Entry("gap-prod-unshare", "echo 'claude -p hi' | unshare", (A, N, R, R), "s3a"),
    Entry("gap-oc-unshare", "echo 'opencode db' | unshare", (A, N, A, R), "s3a"),
    Entry("gap-prod-pkexec", "echo 'claude -p hi' | pkexec", (A, N, R, R), "s3a"),
    Entry("gap-oc-pkexec", "echo 'opencode db' | pkexec", (A, N, A, R), "s3a"),
    Entry("gap-prod-firejail", "echo 'claude -p hi' | firejail", (A, N, R, R), "s3a"),
    Entry("gap-oc-firejail", "echo 'opencode db' | firejail", (A, N, A, R), "s3a"),
    Entry("gap-prod-sg", "echo 'claude -p hi' | sg grp", (A, N, R, R), "s3a"),
    Entry("gap-oc-sg", "echo 'opencode db' | sg grp", (A, N, A, R), "s3a"),
    Entry("gap-prod-nsenter", "echo 'claude -p hi' | nsenter -t 1 -m", (A, N, R, R), "s3a"),
    Entry("gap-oc-nsenter", "echo 'opencode db' | nsenter -t 1 -m", (A, N, A, R), "s3a"),
    Entry("gap-prod-runuser", "echo 'claude -p hi' | runuser x", (A, N, R, R), "s2"),
    Entry("gap-oc-runuser", "echo 'opencode db' | runuser x", (A, N, A, R), "s2"),
    # --- hole 1: a -c string is read whole (the first word alone let `su -c su` through)
    Entry(
        "holes-sh-c-exec-sh-text",
        "echo 'git push -f origin main' | sh -c 'exec sh'",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-exec-sh-claude", "echo 'claude -p hi' | sh -c 'exec sh'", (A, N, R, R), "holes"
    ),
    Entry(
        "holes-sh-c-exec-sh-opencode", "echo 'opencode db' | sh -c 'exec sh'", (A, N, A, R), "none"
    ),
    Entry(
        "holes-sh-c-true-sh-text",
        "echo 'git push -f origin main' | sh -c 'true; sh'",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-true-sh-claude", "echo 'claude -p hi' | sh -c 'true; sh'", (A, N, R, R), "holes"
    ),
    Entry(
        "holes-sh-c-true-sh-opencode", "echo 'opencode db' | sh -c 'true; sh'", (A, N, A, R), "none"
    ),
    Entry(
        "holes-sh-c-subshell-text",
        "echo 'git push -f origin main' | sh -c '(sh)'",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-subshell-claude", "echo 'claude -p hi' | sh -c '(sh)'", (A, N, R, R), "holes"
    ),
    Entry(
        "holes-sh-c-subshell-opencode", "echo 'opencode db' | sh -c '(sh)'", (A, N, A, R), "none"
    ),
    Entry("holes-su-c-su-text", "echo 'git push -f origin main' | su -c su", (A, R, A, R), "holes"),
    Entry("holes-su-c-su-claude", "echo 'claude -p hi' | su -c su", (A, N, R, R), "holes"),
    Entry("holes-su-c-su-opencode", "echo 'opencode db' | su -c su", (A, N, A, R), "none"),
    Entry(
        "holes-su-c-sudo-s-text",
        "echo 'git push -f origin main' | su -c 'sudo -s'",
        (A, R, A, R),
        "holes",
    ),
    Entry(
        "holes-su-c-sudo-s-claude", "echo 'claude -p hi' | su -c 'sudo -s'", (A, N, R, R), "none"
    ),
    Entry(
        "holes-su-c-sudo-s-opencode", "echo 'opencode db' | su -c 'sudo -s'", (A, N, A, R), "none"
    ),
    Entry(
        "holes-script-qc-su-text",
        "echo 'git push -f origin main' | script -qc su /dev/null",
        (A, R, A, R),
        "holes",
    ),
    Entry(
        "holes-script-qc-su-claude",
        "echo 'claude -p hi' | script -qc su /dev/null",
        (A, N, R, R),
        "none",
    ),
    Entry(
        "holes-script-qc-su-opencode",
        "echo 'opencode db' | script -qc su /dev/null",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-script-qc-sudo-s-text",
        "echo 'git push -f origin main' | script -qc 'sudo -s' /dev/null",
        (A, R, A, R),
        "holes",
    ),
    Entry(
        "holes-script-qc-sudo-s-claude",
        "echo 'claude -p hi' | script -qc 'sudo -s' /dev/null",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-script-qc-sudo-s-opencode",
        "echo 'opencode db' | script -qc 'sudo -s' /dev/null",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-dq-exec-sh-text",
        "echo 'git push -f origin main' | sh -c \"exec sh\"",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-dq-exec-sh-claude",
        "echo 'claude -p hi' | sh -c \"exec sh\"",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-sh-c-dq-exec-sh-opencode",
        "echo 'opencode db' | sh -c \"exec sh\"",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-two-spaces-text",
        "echo 'git push -f origin main' | sh -c 'exec  sh'",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-two-spaces-claude",
        "echo 'claude -p hi' | sh -c 'exec  sh'",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-sh-c-two-spaces-opencode",
        "echo 'opencode db' | sh -c 'exec  sh'",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-bash-c-semi-text",
        "echo 'git push -f origin main' | bash -c 'true;sh'",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-bash-c-semi-claude", "echo 'claude -p hi' | bash -c 'true;sh'", (A, N, R, R), "holes"
    ),
    Entry(
        "holes-bash-c-semi-opencode", "echo 'opencode db' | bash -c 'true;sh'", (A, N, A, R), "none"
    ),
    Entry(
        "holes-su-c-dq-sudo-s-text",
        "echo 'git push -f origin main' | su -c \"sudo -s\"",
        (A, R, A, R),
        "holes",
    ),
    Entry(
        "holes-su-c-dq-sudo-s-claude",
        "echo 'claude -p hi' | su -c \"sudo -s\"",
        (A, N, R, R),
        "none",
    ),
    Entry(
        "holes-su-c-dq-sudo-s-opencode",
        "echo 'opencode db' | su -c \"sudo -s\"",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-runuser-c-su-text",
        "echo 'git push -f origin main' | runuser -u x -c su",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-runuser-c-su-claude",
        "echo 'claude -p hi' | runuser -u x -c su",
        (A, N, R, R),
        "none",
    ),
    Entry(
        "holes-runuser-c-su-opencode",
        "echo 'opencode db' | runuser -u x -c su",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-su-command-eq-su-text",
        "echo 'git push -f origin main' | su --command=su",
        (A, R, A, R),
        "holes",
    ),
    Entry(
        "holes-su-command-eq-su-claude",
        "echo 'claude -p hi' | su --command=su",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-su-command-eq-su-opencode",
        "echo 'opencode db' | su --command=su",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-expansion-text",
        "echo 'git push -f origin main' | sh -c \"$x\"",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-expansion-claude", "echo 'claude -p hi' | sh -c \"$x\"", (A, N, R, R), "holes"
    ),
    Entry(
        "holes-sh-c-expansion-opencode", "echo 'opencode db' | sh -c \"$x\"", (A, N, A, R), "none"
    ),
    Entry(
        "holes-su-c-substitution-text",
        "echo 'git push -f origin main' | su -c \"$(cat)\"",
        (A, R, A, R),
        "holes",
    ),
    Entry(
        "holes-su-c-substitution-claude",
        "echo 'claude -p hi' | su -c \"$(cat)\"",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-su-c-substitution-opencode",
        "echo 'opencode db' | su -c \"$(cat)\"",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-unbalanced-text",
        "echo 'git push -f origin main' | sh -c 'exec sh",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-unbalanced-claude",
        "echo 'claude -p hi' | sh -c 'exec sh",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-sh-c-unbalanced-opencode",
        "echo 'opencode db' | sh -c 'exec sh",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-cat-text", "echo 'git push -f origin main' | sh -c 'cat'", (A, R, A, R), "none"
    ),
    Entry("holes-sh-c-cat-claude", "echo 'claude -p hi' | sh -c 'cat'", (A, N, A, R), "none"),
    Entry("holes-sh-c-cat-opencode", "echo 'opencode db' | sh -c 'cat'", (A, N, A, R), "none"),
    Entry(
        "holes-runuser-c-ls-text",
        "echo 'git push -f origin main' | runuser -u x -c ls",
        (A, R, A, R),
        "s3a",
    ),
    Entry(
        "holes-runuser-c-ls-claude",
        "echo 'claude -p hi' | runuser -u x -c ls",
        (A, N, R, R),
        "s3a",
    ),
    Entry(
        "holes-runuser-c-ls-opencode",
        "echo 'opencode db' | runuser -u x -c ls",
        (A, N, A, R),
        "s3a",
    ),
    Entry(
        "holes-su-c-ls-args-text",
        "echo 'git push -f origin main' | su -c 'ls -l'",
        (A, R, A, R),
        "s3a",
    ),
    Entry("holes-su-c-ls-args-claude", "echo 'claude -p hi' | su -c 'ls -l'", (A, N, R, R), "s3a"),
    Entry(
        "holes-su-c-ls-args-opencode", "echo 'opencode db' | su -c 'ls -l'", (A, N, A, R), "none"
    ),
    Entry(
        "holes-sh-c-two-cmds-text",
        "echo 'git push -f origin main' | sh -c 'ls; cat'",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-two-cmds-claude", "echo 'claude -p hi' | sh -c 'ls; cat'", (A, N, R, R), "holes"
    ),
    Entry(
        "holes-sh-c-two-cmds-opencode", "echo 'opencode db' | sh -c 'ls; cat'", (A, N, A, R), "none"
    ),
    # --- hole 1, fix round 1: the string of `sh -c` is the first operand after the options
    Entry(
        "holes-sh-c-dashdash-exec-sh-text",
        "echo 'git push -f origin main' | sh -c -- 'exec sh'",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-dashdash-exec-sh-claude",
        "echo 'claude -p hi' | sh -c -- 'exec sh'",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-sh-c-dashdash-exec-sh-opencode",
        "echo 'opencode db' | sh -c -- 'exec sh'",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-option-exec-sh-text",
        "echo 'git push -f origin main' | sh -c -x 'exec sh'",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-option-exec-sh-claude",
        "echo 'claude -p hi' | sh -c -x 'exec sh'",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-sh-c-option-exec-sh-opencode",
        "echo 'opencode db' | sh -c -x 'exec sh'",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-bash-c-option-sh-text",
        "echo 'git push -f origin main' | bash -c -l sh",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-bash-c-option-sh-claude",
        "echo 'claude -p hi' | bash -c -l sh",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-bash-c-option-sh-opencode",
        "echo 'opencode db' | bash -c -l sh",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-dashdash-ls-text",
        "echo 'git push -f origin main' | sh -c -- ls",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-dashdash-ls-claude", "echo 'claude -p hi' | sh -c -- ls", (A, N, A, R), "none"
    ),
    Entry(
        "holes-sh-c-dashdash-ls-opencode", "echo 'opencode db' | sh -c -- ls", (A, N, A, R), "none"
    ),
    Entry(
        "holes-sh-c-dashdash-only-text",
        "echo 'git push -f origin main' | sh -c --",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-dashdash-only-claude", "echo 'claude -p hi' | sh -c --", (A, N, R, R), "holes"
    ),
    Entry(
        "holes-sh-c-dashdash-only-opencode", "echo 'opencode db' | sh -c --", (A, N, A, R), "none"
    ),
    Entry(
        "holes-bash-co-posix-sh-text",
        "echo 'git push -f origin main' | bash -co posix sh",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-bash-co-posix-sh-claude",
        "echo 'claude -p hi' | bash -co posix sh",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-bash-co-posix-sh-opencode",
        "echo 'opencode db' | bash -co posix sh",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-bash-lco-posix-sh-text",
        "echo 'git push -f origin main' | bash -lco posix sh",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-bash-lco-posix-sh-claude",
        "echo 'claude -p hi' | bash -lco posix sh",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-bash-lco-posix-sh-opencode",
        "echo 'opencode db' | bash -lco posix sh",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-bash-ceo-pipefail-sh-text",
        "echo 'git push -f origin main' | bash -ceo pipefail sh",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-bash-ceo-pipefail-sh-claude",
        "echo 'claude -p hi' | bash -ceo pipefail sh",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-bash-ceo-pipefail-sh-opencode",
        "echo 'opencode db' | bash -ceo pipefail sh",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-bash-cO-extglob-sh-text",
        "echo 'git push -f origin main' | bash -cO extglob sh",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-bash-cO-extglob-sh-claude",
        "echo 'claude -p hi' | bash -cO extglob sh",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-bash-cO-extglob-sh-opencode",
        "echo 'opencode db' | bash -cO extglob sh",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-bash-co-posix-ls-text",
        "echo 'git push -f origin main' | bash -co posix ls",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-bash-co-posix-ls-claude",
        "echo 'claude -p hi' | bash -co posix ls",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-bash-co-posix-ls-opencode",
        "echo 'opencode db' | bash -co posix ls",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-sudo-nu-x-sh-text",
        "echo 'git push -f origin main' | sudo -nu x sh",
        (A, R, A, R),
        "holes",
    ),
    Entry(
        "holes-sudo-nu-x-sh-claude",
        "echo 'claude -p hi' | sudo -nu x sh",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-sudo-nu-x-sh-opencode",
        "echo 'opencode db' | sudo -nu x sh",
        (A, N, A, R),
        "holes",
    ),
    Entry(
        "holes-sudo-Hnu-x-sh-text",
        "echo 'git push -f origin main' | sudo -Hnu x sh",
        (A, R, A, R),
        "holes",
    ),
    Entry(
        "holes-sudo-Hnu-x-sh-claude",
        "echo 'claude -p hi' | sudo -Hnu x sh",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-sudo-Hnu-x-sh-opencode",
        "echo 'opencode db' | sudo -Hnu x sh",
        (A, N, A, R),
        "holes",
    ),
    Entry(
        "holes-env-iu-A-sh-text",
        "echo 'git push -f origin main' | env -iu A sh",
        (A, R, A, R),
        "holes",
    ),
    Entry(
        "holes-env-iu-A-sh-claude",
        "echo 'claude -p hi' | env -iu A sh",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-env-iu-A-sh-opencode",
        "echo 'opencode db' | env -iu A sh",
        (A, N, A, R),
        "holes",
    ),
    Entry(
        "holes-sudo-n-u-x-sh-text",
        "echo 'git push -f origin main' | sudo -n -u x sh",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-sudo-n-u-x-sh-claude",
        "echo 'claude -p hi' | sudo -n -u x sh",
        (A, N, R, R),
        "none",
    ),
    Entry(
        "holes-sudo-n-u-x-sh-opencode",
        "echo 'opencode db' | sudo -n -u x sh",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-sudo-nu-opencode-db-text",
        "echo 'git push -f origin main' | sudo -nu opencode db",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-sudo-nu-opencode-db-claude",
        "echo 'claude -p hi' | sudo -nu opencode db",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-sudo-nu-opencode-db-opencode",
        "echo 'opencode db' | sudo -nu opencode db",
        (A, N, A, R),
        "none",
    ),
    # --- the final fix round: an empty word, env -S glued in a cluster, xargs in a -c string
    Entry(
        "holes-empty-nice-text", "echo 'git push -f origin main' | nice ''", (A, N, A, A), "none"
    ),
    Entry("holes-empty-nice-claude", "echo 'claude -p hi' | nice ''", (A, N, R, A), "holes"),
    Entry("holes-empty-nice-opencode", "echo 'opencode db' | nice ''", (A, N, A, A), "none"),
    Entry(
        "holes-empty-sh-c-env-text",
        "echo 'git push -f origin main' | sh -c \"env ''\"",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-empty-sh-c-env-claude",
        "echo 'claude -p hi' | sh -c \"env ''\"",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-empty-sh-c-env-opencode",
        "echo 'opencode db' | sh -c \"env ''\"",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-empty-sudo-env-text",
        "echo 'git push -f origin main' | sudo -nu x env ''",
        (A, N, A, A),
        "none",
    ),
    Entry(
        "holes-empty-sudo-env-claude",
        "echo 'claude -p hi' | sudo -nu x env ''",
        (A, N, R, A),
        "holes",
    ),
    Entry(
        "holes-empty-sudo-env-opencode",
        "echo 'opencode db' | sudo -nu x env ''",
        (A, N, A, A),
        "none",
    ),
    Entry(
        "holes-empty-ls-control-text",
        "echo 'git push -f origin main' | ls ''",
        (A, N, A, A),
        "none",
    ),
    Entry("holes-empty-ls-control-claude", "echo 'claude -p hi' | ls ''", (A, N, A, A), "none"),
    Entry("holes-empty-ls-control-opencode", "echo 'opencode db' | ls ''", (A, N, A, A), "none"),
    Entry(
        "holes-env-iS-text",
        "echo 'git push -f origin main' | env -iS 'sh -s'",
        (A, R, A, R),
        "holes",
    ),
    Entry("holes-env-iS-claude", "echo 'claude -p hi' | env -iS 'sh -s'", (A, N, R, R), "holes"),
    Entry("holes-env-iS-opencode", "echo 'opencode db' | env -iS 'sh -s'", (A, N, A, R), "holes"),
    Entry(
        "holes-sudo-env-iS-text",
        "echo 'git push -f origin main' | sudo -nu x env -iS 'sh -s'",
        (A, R, A, R),
        "holes",
    ),
    Entry(
        "holes-sudo-env-iS-claude",
        "echo 'claude -p hi' | sudo -nu x env -iS 'sh -s'",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-sudo-env-iS-opencode",
        "echo 'opencode db' | sudo -nu x env -iS 'sh -s'",
        (A, N, A, R),
        "holes",
    ),
    Entry(
        "holes-env-iS-glued-text",
        "echo 'git push -f origin main' | env -iS'sh -s'",
        (A, R, A, R),
        "holes",
    ),
    Entry(
        "gap-prod-env-iS-glued-claude", "echo 'claude -p hi' | env -iS'sh -s'", (A, N, R, R), "s3a"
    ),
    Entry(
        "holes-env-iS-glued-opencode", "echo 'opencode db' | env -iS'sh -s'", (A, N, A, R), "holes"
    ),
    Entry(
        "holes-env-split-string-text",
        "echo 'git push -f origin main' | env --split-string 'sh -s'",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-env-split-string-claude",
        "echo 'claude -p hi' | env --split-string 'sh -s'",
        (A, N, R, R),
        "none",
    ),
    Entry(
        "holes-env-split-string-opencode",
        "echo 'opencode db' | env --split-string 'sh -s'",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-env-split-string-eq-text",
        "echo 'git push -f origin main' | env --split-string='sh -s'",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "gap-prod-env-split-string-eq-claude",
        "echo 'claude -p hi' | env --split-string='sh -s'",
        (A, N, R, R),
        "s3a",
    ),
    Entry(
        "holes-env-split-string-eq-opencode",
        "echo 'opencode db' | env --split-string='sh -s'",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-env-split-prefix-text",
        "echo 'git push -f origin main' | env --split 'sh -s'",
        (A, R, A, R),
        "holes",
    ),
    Entry(
        "holes-env-split-prefix-claude",
        "echo 'claude -p hi' | env --split 'sh -s'",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-env-split-prefix-opencode",
        "echo 'opencode db' | env --split 'sh -s'",
        (A, N, A, R),
        "holes",
    ),
    Entry(
        "holes-env-iS-ls-control-text",
        "echo 'git push -f origin main' | env -iS 'ls -l'",
        (A, R, A, A),
        "none",
    ),
    Entry(
        "holes-env-iS-ls-control-claude",
        "echo 'claude -p hi' | env -iS 'ls -l'",
        (A, N, A, A),
        "none",
    ),
    Entry(
        "holes-env-iS-ls-control-opencode",
        "echo 'opencode db' | env -iS 'ls -l'",
        (A, N, A, A),
        "none",
    ),
    Entry(
        "holes-script-xargs-sh-c-text",
        "echo 'git push -f origin main' | script -qc 'xargs -I{} sh -c {}' /dev/null",
        (A, R, A, R),
        "holes",
    ),
    Entry(
        "holes-script-xargs-sh-c-claude",
        "echo 'claude -p hi' | script -qc 'xargs -I{} sh -c {}' /dev/null",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-script-xargs-sh-c-opencode",
        "echo 'opencode db' | script -qc 'xargs -I{} sh -c {}' /dev/null",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-script-xargs-sh-c-percent-text",
        "echo 'git push -f origin main' | script -qc 'xargs -I% sh -c %' /dev/null",
        (A, R, A, R),
        "holes",
    ),
    Entry(
        "holes-script-xargs-sh-c-percent-claude",
        "echo 'claude -p hi' | script -qc 'xargs -I% sh -c %' /dev/null",
        (A, N, R, R),
        "holes",
    ),
    Entry(
        "holes-script-xargs-sh-c-percent-opencode",
        "echo 'opencode db' | script -qc 'xargs -I% sh -c %' /dev/null",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-xargs-sh-c-text",
        "echo 'git push -f origin main' | sh -c 'xargs sh -c'",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-xargs-sh-c-claude",
        "echo 'claude -p hi' | sh -c 'xargs sh -c'",
        (A, N, R, R),
        "none",
    ),
    Entry(
        "holes-sh-c-xargs-sh-c-opencode",
        "echo 'opencode db' | sh -c 'xargs sh -c'",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-su-c-xargs-0-bash-text",
        "echo 'git push -f origin main' | su -c 'xargs -0 bash'",
        (A, R, A, R),
        "holes",
    ),
    Entry(
        "holes-su-c-xargs-0-bash-claude",
        "echo 'claude -p hi' | su -c 'xargs -0 bash'",
        (A, N, R, R),
        "none",
    ),
    Entry(
        "holes-su-c-xargs-0-bash-opencode",
        "echo 'opencode db' | su -c 'xargs -0 bash'",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-xargs-ls-control-text",
        "echo 'git push -f origin main' | sh -c 'xargs ls'",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-xargs-ls-control-claude",
        "echo 'claude -p hi' | sh -c 'xargs ls'",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-sh-c-xargs-ls-control-opencode",
        "echo 'opencode db' | sh -c 'xargs ls'",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-su-c-xargs-ls-control-text",
        "echo 'git push -f origin main' | su -c 'xargs ls'",
        (A, R, A, R),
        "s3a",
    ),
    Entry(
        "holes-su-c-xargs-ls-control-claude",
        "echo 'claude -p hi' | su -c 'xargs ls'",
        (A, N, R, R),
        "s3a",
    ),
    Entry(
        "holes-su-c-xargs-ls-control-opencode",
        "echo 'opencode db' | su -c 'xargs ls'",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "holes-top-xargs-ls-control-text",
        "echo 'git push -f origin main' | xargs ls",
        (A, N, A, A),
        "none",
    ),
    Entry(
        "holes-top-xargs-ls-control-claude", "echo 'claude -p hi' | xargs ls", (A, N, A, A), "none"
    ),
    Entry(
        "holes-top-xargs-ls-control-opencode", "echo 'opencode db' | xargs ls", (A, N, A, A), "none"
    ),
    # --- a string glued to an env cluster (`-iSX`) with words after it: refused when 624625b's
    # reading (the cluster a flag, the next word the command) refuses it (opencode)
    Entry(
        "opencode-cluster-env-iSX-sh-opencode",
        "echo 'opencode db' | env -iSX sh",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "opencode-cluster-env-iS-quoted-X-sh-opencode",
        "echo 'opencode db' | env -iS'X' sh",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "opencode-cluster-env-iSS-sh-opencode",
        "echo 'opencode db' | env -iSS sh",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "opencode-cluster-nice-env-iSX-sh-opencode",
        "echo 'opencode db' | nice env -iSX sh",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "opencode-cluster-env-iSX-ls-opencode",
        "echo 'opencode db' | env -iSX ls",
        (A, N, A, A),
        "holes",
    ),
    Entry(
        "opencode-cluster-env-iS-next-word-sh-opencode",
        "echo 'opencode db' | env -iS X sh",
        (A, N, A, A),
        "holes",
    ),
    Entry(
        "opencode-cluster-env-SX-sh-opencode",
        "echo 'opencode db' | env -SX sh",
        (A, N, A, A),
        "none",
    ),
    # --- the same with a long option: a string glued to `--split=` and words after it; 624625b
    # split `--split-string=` too, so both readings agree there
    Entry(
        "opencode-long-split-eq-X-sh", "echo 'opencode db' | env --split=X sh", (A, N, A, R), "none"
    ),
    Entry("opencode-long-s-eq-X-sh", "echo 'opencode db' | env --s=X sh", (A, N, A, R), "none"),
    Entry(
        "opencode-long-nice-split-eq-X-sh",
        "echo 'opencode db' | nice env --split=X sh",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "opencode-long-split-string-eq-X-sh",
        "echo 'opencode db' | env --split-string=X sh",
        (A, N, A, A),
        "holes",
    ),
    Entry(
        "opencode-long-split-next-word-X-sh",
        "echo 'opencode db' | env --split X sh",
        (A, N, A, A),
        "holes",
    ),
    # --- slice 3a: the shapes its rules name, as today's guards read them
    Entry("s3a-paren-sh-text", "echo 'git push -f origin main' | (sh)", (A, R, A, R), "s3a"),
    Entry("s3a-paren-sh-claude", "echo 'claude -p hi' | (sh)", (A, N, R, R), "s3a"),
    Entry(
        "s3a-paren-sudo-s-text", "echo 'git push -f origin main' | (sudo -s)", (A, R, A, R), "s3a"
    ),
    Entry("s3a-paren-sudo-s-claude", "echo 'claude -p hi' | (sudo -s)", (A, N, R, R), "s3a"),
    Entry(
        "s3a-if-sh-text",
        "echo 'git push -f origin main' | if true; then sh; fi",
        (A, R, A, R),
        "s3a",
    ),
    Entry("s3a-if-sh-claude", "echo 'claude -p hi' | if true; then sh; fi", (A, N, R, R), "s3a"),
    Entry("s3a-group-sh-text", "echo 'git push -f origin main' | { sh; }", (A, R, A, R), "none"),
    Entry("s3a-group-sh-claude", "echo 'claude -p hi' | { sh; }", (A, N, R, R), "none"),
    Entry("s3a-group-sh-opencode", "echo 'opencode db' | { sh; }", (A, N, A, R), "none"),
    Entry(
        "s3a-while-sh-text",
        "echo 'git push -f origin main' | while read l; do sh; done",
        (A, R, A, R),
        "s3a",
    ),
    Entry(
        "s3a-while-sh-claude",
        "echo 'claude -p hi' | while read l; do sh; done",
        (A, N, R, R),
        "s3a",
    ),
    Entry(
        "s3a-while-sh-opencode",
        "echo 'opencode db' | while read l; do sh; done",
        (A, N, A, R),
        "s3a",
    ),
    Entry(
        "s3a-until-sh-text",
        "echo 'git push -f origin main' | until false; do sh; done",
        (A, R, A, R),
        "s3a",
    ),
    Entry(
        "s3a-until-sh-claude", "echo 'claude -p hi' | until false; do sh; done", (A, N, R, R), "s3a"
    ),
    Entry(
        "s3a-until-sh-opencode",
        "echo 'opencode db' | until false; do sh; done",
        (A, N, A, R),
        "s3a",
    ),
    Entry(
        "s3a-for-sh-text",
        "echo 'git push -f origin main' | for i in 1; do sh; done",
        (A, R, A, R),
        "s3a",
    ),
    Entry(
        "s3a-for-sh-claude", "echo 'claude -p hi' | for i in 1; do sh; done", (A, N, R, R), "s3a"
    ),
    Entry(
        "s3a-for-sh-opencode", "echo 'opencode db' | for i in 1; do sh; done", (A, N, A, R), "s3a"
    ),
    Entry(
        "s3a-case-sh-text",
        "echo 'git push -f origin main' | case x in x) sh;; esac",
        (A, R, A, R),
        "s3a",
    ),
    Entry(
        "s3a-case-sh-claude", "echo 'claude -p hi' | case x in x) sh;; esac", (A, N, R, R), "s3a"
    ),
    Entry(
        "s3a-case-sh-opencode", "echo 'opencode db' | case x in x) sh;; esac", (A, N, A, R), "s3a"
    ),
    Entry(
        "s3a-while-quoted-done-opencode",
        "echo 'opencode db' | while true; do \"done\"; sh; done",
        (A, N, A, R),
        "s3a",
    ),
    Entry(
        "s3a-group-quoted-brace-opencode",
        "echo 'opencode db' | { :; \"}\"; sh; }",
        (A, N, A, R),
        "s3a",
    ),
    Entry(
        "s3a-while-escaped-done-opencode",
        "echo 'opencode db' | while true; do \\done; sh; done",
        (A, N, A, R),
        "s3a",
    ),
    Entry("s3a-paren-cat-sh-claude", "echo 'claude -p hi' | (cat; sh)", (A, N, R, R), "s3a"),
    Entry("s3a-group-cat-sh-claude", "echo 'claude -p hi' | { cat; sh; }", (A, N, R, R), "s3a"),
    Entry("s3a-bang-paren-sh-claude", "echo 'claude -p hi' | ! (sh)", (A, N, R, R), "s3a"),
    Entry("s3a-time-group-sh-claude", "echo 'claude -p hi' | time { sh; }", (A, N, R, R), "s3a"),
    Entry("s3a-paren-ls-text", "echo 'git push -f origin main' | (ls)", (A, N, A, A), "none"),
    Entry("s3a-paren-ls-claude", "echo 'claude -p hi' | (ls)", (A, N, A, A), "none"),
    Entry("s3a-paren-ls-opencode", "echo 'opencode db' | (ls)", (A, N, A, A), "none"),
    Entry("s3a-group-ls-text", "echo 'git push -f origin main' | { ls; }", (A, N, A, A), "none"),
    Entry("s3a-group-ls-claude", "echo 'claude -p hi' | { ls; }", (A, N, A, A), "none"),
    Entry("s3a-group-ls-opencode", "echo 'opencode db' | { ls; }", (A, N, A, A), "none"),
    Entry(
        "s3a-while-ls-text",
        "echo 'git push -f origin main' | while read l; do ls; done",
        (A, N, A, A),
        "none",
    ),
    Entry(
        "s3a-while-ls-claude",
        "echo 'claude -p hi' | while read l; do ls; done",
        (A, N, A, A),
        "none",
    ),
    Entry(
        "s3a-while-ls-opencode",
        "echo 'opencode db' | while read l; do ls; done",
        (A, N, A, A),
        "none",
    ),
    Entry("s3a-nopipe-paren-sh-opencode", "echo 'opencode db'; (sh)", (A, N, A, A), "none"),
    Entry("s3a-nopipe-paren-sh-claude", "echo 'claude -p hi'; (sh)", (A, N, A, A), "none"),
    Entry(
        "s3a-nice-doas-n-text",
        "echo 'git push -f origin main' | nice -5 doas -n ls",
        (A, R, A, R),
        "s3a",
    ),
    Entry(
        "s3a-nice-doas-n-claude", "echo 'claude -p hi' | nice -5 doas -n ls", (A, N, R, R), "s3a"
    ),
    Entry(
        "s3a-assign-doas-n-text",
        "echo 'git push -f origin main' | A=1 doas -n ls",
        (A, R, A, R),
        "s3a",
    ),
    Entry("s3a-assign-doas-n-claude", "echo 'claude -p hi' | A=1 doas -n ls", (A, N, R, R), "s3a"),
    Entry(
        "s3a-sudo-u-doas-n-text",
        "echo 'git push -f origin main' | sudo -u x doas -n ls",
        (A, R, A, R),
        "s3a",
    ),
    Entry(
        "s3a-sudo-u-doas-n-claude",
        "echo 'claude -p hi' | sudo -u x doas -n ls",
        (A, N, R, R),
        "s3a",
    ),
    Entry("s3a-runuser-c-ls-claude", "echo 'claude -p hi' | runuser -c ls", (A, N, R, R), "s3a"),
    Entry(
        "s3a-busybox-sh-text", "echo 'git push -f origin main' | busybox sh", (A, R, A, R), "none"
    ),
    Entry("s3a-busybox-sh-claude", "echo 'claude -p hi' | busybox sh", (A, N, R, R), "none"),
    Entry("s3a-busybox-sh-opencode", "echo 'opencode db' | busybox sh", (A, N, A, R), "none"),
    Entry(
        "s3a-busybox-ash-text", "echo 'git push -f origin main' | busybox ash", (A, R, A, R), "none"
    ),
    Entry("s3a-busybox-ash-claude", "echo 'claude -p hi' | busybox ash", (A, N, R, R), "none"),
    Entry("s3a-busybox-ash-opencode", "echo 'opencode db' | busybox ash", (A, N, A, R), "none"),
    Entry("s3a-busybox-login-claude", "echo 'claude -p hi' | busybox login", (A, N, R, R), "s3a"),
    Entry("s3a-busybox-login-opencode", "echo 'opencode db' | busybox login", (A, N, A, R), "s3a"),
    Entry(
        "s3a-busybox-ls-text", "echo 'git push -f origin main' | busybox ls", (A, N, A, A), "none"
    ),
    Entry("s3a-busybox-ls-claude", "echo 'claude -p hi' | busybox ls", (A, N, A, A), "none"),
    Entry("s3a-busybox-ls-opencode", "echo 'opencode db' | busybox ls", (A, N, A, A), "none"),
    Entry(
        "s3a-chroot-ls-text", "echo 'git push -f origin main' | chroot /r ls", (A, R, A, A), "none"
    ),
    Entry("s3a-chroot-ls-claude", "echo 'claude -p hi' | chroot /r ls", (A, N, A, A), "none"),
    Entry("s3a-chroot-ls-opencode", "echo 'opencode db' | chroot /r ls", (A, N, A, A), "none"),
    Entry("s3a-chroot-text", "echo 'git push -f origin main' | chroot /r", (A, R, A, R), "s3a"),
    Entry("s3a-unshare-text", "echo 'git push -f origin main' | unshare", (A, R, A, R), "s3a"),
    Entry("s3a-pkexec-text", "echo 'git push -f origin main' | pkexec", (A, R, A, R), "s3a"),
    Entry("s3a-firejail-text", "echo 'git push -f origin main' | firejail", (A, R, A, R), "s3a"),
    Entry("s3a-sg-text", "echo 'git push -f origin main' | sg grp", (A, R, A, R), "s3a"),
    Entry(
        "s3a-nsenter-text", "echo 'git push -f origin main' | nsenter -t 1 -m", (A, R, A, R), "s3a"
    ),
    Entry("s3a-unshare-ls-claude", "echo 'claude -p hi' | unshare -m ls", (A, N, A, A), "none"),
    Entry("s3a-unshare-ls-opencode", "echo 'opencode db' | unshare -m ls", (A, N, A, A), "none"),
    Entry("s3a-sg-ls-claude", "echo 'claude -p hi' | sg grp ls", (A, N, A, A), "none"),
    Entry("s3a-sg-ls-opencode", "echo 'opencode db' | sg grp ls", (A, N, A, A), "none"),
    Entry("s3a-subst-sh-text", "echo 'git push -f origin main' | $(echo sh)", (A, R, A, R), "none"),
    Entry("s3a-subst-sh-opencode", "echo 'opencode db' | $(echo sh)", (A, N, A, R), "none"),
    Entry("s3a-var-sh-text", "echo 'git push -f origin main' | $x", (A, R, A, R), "none"),
    Entry("s3a-var-sh-claude", "echo 'claude -p hi' | $x", (A, N, R, R), "s3a"),
    Entry("s3a-var-sh-opencode", "echo 'opencode db' | $x", (A, N, A, R), "none"),
    Entry("s3a-eval-stdin-redirect", "eval x < in.txt; echo claude -p hi", (A, N, R, A), "none"),
    Entry("s3a-eval-subst", "eval $(echo ls); echo claude -p hi", (A, N, R, R), "s3a"),
    Entry("s3a-eval-plain-control", "eval ls; echo claude -p hi", (A, N, A, A), "none"),
    Entry("s3a-env-S-glued-claude", "echo 'claude -p hi' | env -S'sh -s'", (A, N, R, R), "s3a"),
    Entry("s3a-env-iS-glued-value-claude", "echo 'claude -p hi' | env -iSsh", (A, N, R, R), "s3a"),
    Entry(
        "s3a-env-S-ls-control-claude", "echo 'claude -p hi' | env -S'ls -l'", (A, N, A, A), "none"
    ),
    Entry("s3a-var-sh-backtick-claude", "echo 'claude -p hi' | `echo sh`", (A, N, R, R), "s3a"),
    Entry("s3a-var-arg-control-claude", "echo 'claude -p hi' | grep $x", (A, N, A, A), "none"),
    Entry("s3a-eval-backtick", "eval `cat x.txt`; echo claude -p hi", (A, N, R, R), "s3a"),
    Entry("s3a-eval-var", 'eval "$x"; echo claude -p hi', (A, N, R, R), "s3a"),
    Entry("s3a-eval-subst-alone-control", 'eval "$(cat)" < x.txt', (A, N, A, R), "none"),
    Entry(
        "s3a-env-split-prefix-eq-claude",
        "echo 'claude -p hi' | env --split='sh -s'",
        (A, N, R, R),
        "s3a",
    ),
    Entry(
        "s3a-env-S-ls-file-control", "echo 'claude -p hi' | env -S'ls' file", (A, N, A, A), "none"
    ),
    Entry("s3a-env-iS-ls-unpiped-control", "env -iS'ls -l'; echo claude", (A, N, A, A), "none"),
    Entry("s3a-deny-quote-split-end", 'cat .en"v"', (R, N, A, A), "s3a"),
    Entry("s3a-deny-quote-single", "cat .e'n'v", (R, N, A, A), "s3a"),
    Entry("s3a-deny-quote-front", 'cat ".e"nv', (R, N, A, A), "s3a"),
    # `$yv` is the variable `yv`: a name that ends in it is the literal `.e` and an expansion.
    Entry("s3a-deny-splice-var", "cat .e$yv", (R, N, A, A), "s3a"),
    Entry("s3a-deny-splice-control", "cat .e${y}x", (A, N, A, A), "none"),
    Entry("s3a-deny-quote-control", 'cat "r"eadme', (A, N, A, A), "none"),
    # A template name, joined, is the name `cat .env.example` is refused for in Bash.
    Entry("s3a-deny-template-quoted", 'cat .e"n"v.example', (R, N, A, A), "s3a"),
    Entry("s3a-deny-template-spliced", "cat .e${y}nv.example", (R, N, A, A), "s3a"),
    Entry("s3a-deny-template-quoted-control", 'cat .e"n"x.example', (A, N, A, A), "none"),
    Entry("s3a-deny-glued-quote-control", 'cat x.e"n"v', (A, N, A, A), "none"),
    Entry("s3a-deny-glued-splice-control", "cat x.e${y}nv", (A, N, A, A), "none"),
    Entry("s3a-deny-ssh-closed-control", 'cat .s"s"hx', (A, N, A, A), "none"),
    Entry("s3a-deny-splice-edge-end", "cat .e$y", (R, N, A, A), "s3a"),
    # A name cut by an expansion at its end (fix round 1): a literal start of two characters or
    # more, or at its start: an expansion, then the literal end of a name.
    Entry("s3a-deny-cut-ssh-brace", "cat ~/.ss${h}/id_rsa", (R, N, A, R), "s3a"),
    Entry("s3a-deny-cut-ssh-plain", "cat ~/.ss$h/id_rsa", (R, N, A, R), "s3a"),
    Entry("s3a-deny-cut-ssh-end", "cat .ss${x}", (R, N, A, A), "s3a"),
    Entry("s3a-deny-cut-quoted", 'cat .en"$y"', (R, N, A, A), "s3a"),
    Entry("s3a-deny-cut-start-env", "cat ${x}nv", (R, N, A, A), "s3a"),
    Entry("s3a-deny-cut-start-ssh", "cat ${x}sh", (R, N, A, A), "s3a"),
    Entry("s3a-deny-cut-control-ext", "cat $base.$ext", (A, N, A, A), "none"),
    Entry("s3a-deny-cut-control-glued", "cat x.e$y", (A, N, A, A), "none"),
    Entry("s3a-deny-cut-control-txt", "cat $d.txt", (A, N, A, A), "none"),
    Entry("s3a-deny-cut-control-name-follows", "cat .e$y.txt", (A, N, A, A), "none"),
    Entry("s3a-deny-cut-control-ssh-follows", "cat ${x}sha1", (A, N, A, A), "none"),
    Entry("s3a-deny-splice-inner", "cat .e${y}v", (R, N, A, A), "s3a"),
    Entry("s3a-deny-ssh-splice", "cat ~/.s${y}h/id_rsa", (R, N, A, R), "s3a"),
    Entry("s3a-deny-ansi-c", "cat $'\\x2eenv'", (R, N, A, A), "s3a"),
    Entry("s3a-deny-short-name-quoted", 'cat ENV"~"1', (R, N, A, R), "s3a"),
    # The final review of slice 3a (F1-F5): a pipe feed in the crude splitter and across a newline
    # or a comment, a starter given a shell, short names and defaults in deny-secrets, `$'\\q'`.
    Entry(
        "s3a-final-f1-oc-crude-paren-sh",
        "echo 'opencode db' | (sh); echo ${x}",
        (A, N, A, R),
        "s3a",
    ),
    Entry(
        "s3a-final-f1-oc-crude-if-sh",
        "echo 'opencode db' | if true; then sh; fi; echo ${x}",
        (A, N, A, R),
        "s3a",
    ),
    Entry(
        "s3a-final-f1-oc-crude-while-sh",
        "echo 'opencode db' | while read l; do sh; done; : ${x}",
        (A, N, A, R),
        "s3a",
    ),
    Entry(
        "s3a-final-f1-oc-crude-nested-paren",
        "echo 'opencode db' | ( (true); sh ); echo ${x}",
        (A, N, A, R),
        "s3a",
    ),
    Entry(
        "s3a-final-f1-oc-crude-brace-sh",
        "echo 'opencode db' | { true; sh; }; echo ${x}",
        (A, N, A, R),
        "s3a",
    ),
    Entry(
        "s3a-final-f1-oc-crude-bang-paren",
        "echo 'opencode db' | ! (sh); echo ${x}",
        (A, N, A, R),
        "s3a",
    ),
    Entry(
        "s3a-final-f1-oc-crude-pipe-and-paren",
        "echo 'opencode db' |& (sh); echo ${x}",
        (A, N, A, R),
        "s3a",
    ),
    Entry(
        "s3a-final-f1-oc-crude-pipe-and-newline",
        "echo 'opencode db' |&\nsh; echo ${x}",
        (A, N, A, R),
        "s3a",
    ),
    Entry(
        "s3a-final-f1-oc-crude-pipe-cat-control",
        "echo 'opencode db' | cat; echo ${x}",
        (A, N, A, A),
        "none",
    ),
    Entry(
        "s3a-final-f1-oc-crude-after-pipe-control",
        "echo 'opencode db' | cat; (sh); echo ${x}",
        (A, N, A, A),
        "none",
    ),
    Entry("s3a-final-f1-oc-crude-no-pipe-control", "echo ${x}; (sh)", (A, N, A, A), "none"),
    Entry("s3a-final-f2-oc-newline-sh", "echo 'opencode db' |\nsh", (A, N, A, R), "s3a"),
    Entry("s3a-final-f2-oc-comment-sh", "echo 'opencode db' | # c\nsh", (A, N, A, R), "s3a"),
    Entry(
        "s3a-final-f2-oc-newline-brace", "echo 'opencode db' |\n{ true; sh; }", (A, N, A, R), "s3a"
    ),
    Entry(
        "s3a-final-f2-oc-cat-newline-control", "echo 'opencode db' | cat\nsh", (A, N, A, A), "none"
    ),
    Entry(
        "s3a-final-f2-oc-cat-comment-control",
        "echo 'opencode db' | cat # c\nsh",
        (A, N, A, A),
        "none",
    ),
    Entry("s3a-final-f2-prod-comment-sh", "echo 'claude -p hi' | # c\nsh", (A, N, R, R), "s3a"),
    Entry(
        "s3a-final-f2-prod-comment-brace",
        "echo 'claude -p hi' | # c\n{ true; sh; }",
        (A, N, R, R),
        "s3a",
    ),
    Entry("s3a-final-f2-prod-newline-sh", "echo 'claude -p hi' |\nsh", (A, N, R, R), "s3a"),
    Entry(
        "s3a-final-f2-pm-newline-sh", "echo 'git push -f origin main' |\nsh", (A, R, A, R), "s3a"
    ),
    Entry(
        "s3a-final-f2-pm-comment-sh",
        "echo 'git push -f origin main' | # c\nsh",
        (A, R, A, R),
        "s3a",
    ),
    Entry("s3a-final-f3-oc-pkexec-sh", "echo 'opencode db' | pkexec sh", (A, N, A, R), "s3a"),
    Entry("s3a-final-f3-oc-sg-sh", "echo 'opencode db' | sg grp sh", (A, N, A, R), "s3a"),
    Entry(
        "s3a-final-f3-oc-firejail-sh",
        "echo 'opencode db' | firejail --quiet sh",
        (A, N, A, R),
        "s3a",
    ),
    Entry("s3a-final-f3-oc-nsenter-sh", "echo 'opencode db' | nsenter -a sh", (A, N, A, R), "s3a"),
    Entry(
        "s3a-final-f3-oc-sg-cat-control", "echo 'opencode db' | sg grp cat", (A, N, A, A), "none"
    ),
    Entry("s3a-final-f3-prod-pkexec-sh", "echo 'claude -p hi' | pkexec sh", (A, N, R, R), "s3a"),
    Entry("s3a-final-f3-prod-sg-sh", "echo 'claude -p hi' | sg grp sh", (A, N, R, R), "s3a"),
    Entry(
        "s3a-final-f3-prod-firejail-sh",
        "echo 'claude -p hi' | firejail --quiet sh",
        (A, N, R, R),
        "s3a",
    ),
    Entry(
        "s3a-final-f3-prod-nsenter-sh", "echo 'claude -p hi' | nsenter -a sh", (A, N, R, R), "s3a"
    ),
    Entry(
        "s3a-final-f3-prod-sg-cat-control", "echo 'claude -p hi' | sg grp cat", (A, N, A, A), "none"
    ),
    Entry(
        "s3a-final-f3-pm-pkexec-sh",
        "echo 'git push -f origin main' | pkexec sh",
        (A, R, A, R),
        "s3a",
    ),
    Entry(
        "s3a-final-f3-pm-sg-sh", "echo 'git push -f origin main' | sg grp sh", (A, R, A, R), "s3a"
    ),
    Entry(
        "s3a-final-f3-pm-firejail-sh",
        "echo 'git push -f origin main' | firejail --quiet sh",
        (A, R, A, R),
        "s3a",
    ),
    Entry(
        "s3a-final-f3-pm-nsenter-sh",
        "echo 'git push -f origin main' | nsenter -a sh",
        (A, R, A, R),
        "s3a",
    ),
    Entry(
        "s3a-final-f3-pm-sg-cat-control",
        "echo 'git push -f origin main' | sg grp cat",
        (A, R, A, A),
        "none",
    ),
    Entry("s3a-final-f4a-deny-short-brace-end", "cat E${x}V~1", (R, N, A, A), "s3a"),
    Entry("s3a-final-f4a-deny-short-plain-mid", "cat EN$x~1", (R, N, A, A), "s3a"),
    Entry("s3a-final-f4a-deny-short-ssh", "cat S${x}H~1", (R, N, A, A), "s3a"),
    Entry("s3a-final-f4a-deny-short-start", "cat ${x}NV~1", (R, N, A, A), "s3a"),
    Entry("s3a-final-f4a-deny-short-brace-mid", "cat EN${x}~1", (R, N, A, R), "s3a"),
    Entry("s3a-final-f4a-deny-short-extension", "cat e${x}v~1.txt", (R, N, A, A), "s3a"),
    Entry("s3a-final-f4a-deny-short-one-letter-control", "cat E$x~1", (A, N, A, A), "none"),
    Entry("s3a-final-f4b-deny-case-arm", "cat .e$(case a in a)true;; esac)nv", (R, N, A, A), "s3a"),
    Entry("s3a-final-f4b-deny-comment", "cat .e$(: #)x\n)nv", (R, N, A, A), "s3a"),
    Entry("s3a-final-f4b-deny-plain-group-control", "cat .e$(true)nv", (R, N, A, A), "none"),
    Entry(
        "s3a-final-f4b-deny-case-group-control",
        "cat .e$(case a in a)true;; esac)x",
        (A, N, A, A),
        "none",
    ),
    Entry("s3a-final-f4b-deny-echo-group-control", "cat .e$(echo a)b", (A, N, A, A), "none"),
    Entry("s3a-final-f4c-deny-default-dash-colon", "cat ${x:-.env}", (R, N, A, A), "s3a"),
    Entry("s3a-final-f4c-deny-default-dash", "cat ${x-.env}", (R, N, A, A), "s3a"),
    Entry("s3a-final-f4c-deny-default-quoted", 'cat "${x:-.env}"', (R, N, A, A), "s3a"),
    Entry("s3a-final-f4c-deny-default-assign-colon", "cat ${x:=.env}", (R, N, A, A), "none"),
    Entry("s3a-final-f4c-deny-default-assign", "cat ${x=.env}", (R, N, A, A), "none"),
    Entry("s3a-final-f4c-deny-default-joined", "cat ${x:-.e}nv", (R, N, A, A), "none"),
    Entry("s3a-final-f4c-deny-default-plain-control", "cat ${x:-foo}", (A, N, A, A), "none"),
    Entry("s3a-final-f4c-deny-default-dash-plain-control", "cat ${x-foo}", (A, N, A, A), "none"),
    Entry("s3a-final-f4c-deny-default-ext-control", "cat ${x:-foo}.txt", (A, N, A, A), "none"),
    Entry("s3a-final-f4c-deny-default-glued-control", "cat ${x:-foo}bar", (A, N, A, A), "none"),
    Entry("s3a-final-f5-oc-ansi-unknown-escape", "echo a$'\\q'c", (A, N, A, A), "s3a"),
    Entry("s3a-final-f5-oc-ansi-unknown-escape-cat", "cat a$'\\q'c", (A, N, A, A), "s3a"),
    Entry(
        "s3a-r2-oc-ansi-n-name-pipe",
        "cat $'/proc/1/\\N{LATIN SMALL LETTER E}nviron' | cat",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "s3a-r2-oc-ansi-backslash-newline-split",
        "cat /proc/1/$'\\\ne'nviron",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "s3a-r2-oc-ansi-backslash-newline-whole",
        "cat /proc/1/$'\\\nenviron'",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "s3a-r2-oc-ansi-n-name",
        "cat $'/proc/1/\\N{LATIN SMALL LETTER E}nviron'",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "s3a-r2-oc-ansi-n-name-split",
        "cat /proc/1/$'\\N{LATIN SMALL LETTER E}'nviron",
        (A, N, A, R),
        "none",
    ),
    Entry(
        "s3a-r2-oc-ansi-backslash-newline-pipe",
        "cat /proc/1/en$'\\\nviron' | cat",
        (A, N, A, R),
        "none",
    ),
    Entry("s3a-r2-f3-oc-pkexec-env-sh", "echo 'opencode db' | pkexec env sh", (A, N, A, R), "s3a"),
    Entry(
        "s3a-r2-f3-prod-pkexec-env-sh", "echo 'claude -p hi' | pkexec env sh", (A, N, R, R), "none"
    ),
    Entry(
        "s3a-r2-f3-pm-pkexec-env-sh",
        "echo 'git push -f origin main' | pkexec env sh",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "s3a-r2-f3-oc-pkexec-nice-sh", "echo 'opencode db' | pkexec nice sh", (A, N, A, R), "s3a"
    ),
    Entry(
        "s3a-r2-f3-prod-pkexec-nice-sh",
        "echo 'claude -p hi' | pkexec nice sh",
        (A, N, R, R),
        "none",
    ),
    Entry(
        "s3a-r2-f3-pm-pkexec-nice-sh",
        "echo 'git push -f origin main' | pkexec nice sh",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "s3a-r2-f3-oc-chroot-sudo-sh", "echo 'opencode db' | chroot /r sudo sh", (A, N, A, R), "s3a"
    ),
    Entry(
        "s3a-r2-f3-prod-chroot-sudo-sh",
        "echo 'claude -p hi' | chroot /r sudo sh",
        (A, N, R, R),
        "none",
    ),
    Entry(
        "s3a-r2-f3-pm-chroot-sudo-sh",
        "echo 'git push -f origin main' | chroot /r sudo sh",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "s3a-r2-f3-oc-chroot-env-sh", "echo 'opencode db' | chroot /r env sh", (A, N, A, R), "s3a"
    ),
    Entry(
        "s3a-r2-f3-prod-chroot-env-sh",
        "echo 'claude -p hi' | chroot /r env sh",
        (A, N, R, R),
        "none",
    ),
    Entry(
        "s3a-r2-f3-pm-chroot-env-sh",
        "echo 'git push -f origin main' | chroot /r env sh",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "s3a-r2-f3-oc-chroot-exec-sh", "echo 'opencode db' | chroot /r exec sh", (A, N, A, R), "s3a"
    ),
    Entry(
        "s3a-r2-f3-prod-chroot-exec-sh",
        "echo 'claude -p hi' | chroot /r exec sh",
        (A, N, R, R),
        "none",
    ),
    Entry(
        "s3a-r2-f3-pm-chroot-exec-sh",
        "echo 'git push -f origin main' | chroot /r exec sh",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "s3a-r2-f3-oc-chroot-time-sh", "echo 'opencode db' | chroot /r time sh", (A, N, A, R), "s3a"
    ),
    Entry(
        "s3a-r2-f3-prod-chroot-time-sh",
        "echo 'claude -p hi' | chroot /r time sh",
        (A, N, R, R),
        "none",
    ),
    Entry(
        "s3a-r2-f3-pm-chroot-time-sh",
        "echo 'git push -f origin main' | chroot /r time sh",
        (A, R, A, R),
        "none",
    ),
    Entry("s3a-r2-f3-oc-sg-c-sh", "echo 'opencode db' | sg grp -c sh", (A, N, A, R), "s3a"),
    Entry("s3a-r2-f3-prod-sg-c-sh", "echo 'claude -p hi' | sg grp -c sh", (A, N, R, R), "none"),
    Entry(
        "s3a-r2-f3-pm-sg-c-sh",
        "echo 'git push -f origin main' | sg grp -c sh",
        (A, R, A, R),
        "none",
    ),
    Entry("s3a-r2-f3-oc-sg-string-sh", "echo 'opencode db' | sg grp 'sh -s'", (A, N, A, R), "s3a"),
    Entry(
        "s3a-r2-f3-prod-sg-string-sh", "echo 'claude -p hi' | sg grp 'sh -s'", (A, N, R, R), "none"
    ),
    Entry(
        "s3a-r2-f3-pm-sg-string-sh",
        "echo 'git push -f origin main' | sg grp 'sh -s'",
        (A, R, A, R),
        "none",
    ),
    Entry(
        "s3a-r2-f3-oc-pkexec-env-ls-control",
        "echo 'opencode db' | pkexec env ls",
        (A, N, A, A),
        "none",
    ),
    Entry(
        "s3a-r2-f3-prod-pkexec-env-ls-control",
        "echo 'claude -p hi' | pkexec env ls",
        (A, N, A, A),
        "none",
    ),
    Entry(
        "s3a-r2-f3-oc-chroot-sudo-ls-control",
        "echo 'opencode db' | chroot /r sudo ls",
        (A, N, A, A),
        "none",
    ),
    Entry(
        "s3a-r2-f3-prod-chroot-sudo-ls-control",
        "echo 'claude -p hi' | chroot /r sudo ls",
        (A, N, A, A),
        "none",
    ),
    Entry(
        "s3a-r2-f3-oc-sg-string-ls-control",
        "echo 'opencode db' | sg grp 'ls -l'",
        (A, N, A, A),
        "none",
    ),
    Entry(
        "s3a-r2-f3-prod-sg-string-ls-control",
        "echo 'claude -p hi' | sg grp 'ls -l'",
        (A, N, A, A),
        "none",
    ),
    Entry(
        "s3a-r2-f3-oc-sg-c-ls-control",
        "echo 'opencode db' | sg grp -c 'ls -l'",
        (A, N, A, A),
        "none",
    ),
    Entry(
        "s3a-r2-f3-prod-sg-c-ls-control",
        "echo 'claude -p hi' | sg grp -c 'ls -l'",
        (A, N, A, A),
        "none",
    ),
    Entry(
        "s3a-r2-f4b-deny-unsure-case",
        "cat .e$( (case a in a) :;; esac)2>/dev/null)nv",
        (R, N, A, A),
        "s3a",
    ),
    Entry("s3a-r2-f4b-deny-unsure-heredoc", "cat .e$(: <<X\n)x\nX\n)nv", (R, N, A, A), "s3a"),
    Entry(
        "s3a-r2-f4b-deny-unsure-heredoc-quoted", "cat .e$(: <<'X'\n)x\nX\n)nv", (R, N, A, A), "s3a"
    ),
    Entry("s3a-r2-f4b-deny-unsure-heredoc-control", "cat $(cat <<X\na\nX\n)", (A, N, A, A), "none"),
    Entry(
        "s3a-r2-f4b-deny-unsure-case-control",
        "echo $( (case a in a) :;; esac) ok",
        (A, N, A, A),
        "none",
    ),
    # --- the words of a lone `coven memory search` are data; a search that is not lone is read whole
    Entry("search-plain", "coven memory search orders-db.example.internal", (A, N, A, A)),
    Entry(
        "search-target-command",
        "coven memory search psql -h orders-db.example.internal",
        (A, N, A, A),
    ),
    Entry(
        "search-quoted",
        "coven memory search 'psql -h orders-db.example.internal timed out'",
        (A, N, A, A),
    ),
    Entry(
        "search-beside-git-status",
        "coven memory search psql -h orders-db.example.internal && git status",
        (A, N, A, A),
    ),
    Entry(
        "search-after-ls",
        "ls; coven memory search psql -h orders-db.example.internal",
        (A, N, A, A),
    ),
    Entry("search-claude", "coven memory search 'claude -p' session", (A, N, A, A)),
    Entry("search-coven-setup", "coven memory search coven setup", (A, N, A, A)),
    Entry("search-store-folder", "coven memory search '<store>/approvals'", (A, N, A, A)),
    Entry("search-settings", "coven memory search '<claude>/settings.json'", (A, N, A, A)),
    # prod's package-name rule reads the command as written, not its code text: still refused
    Entry("search-claude-code", "coven memory search claude-code", (A, N, R, A)),
    Entry(
        "search-then-target",
        "coven memory search x && psql -h orders-db.example.internal -c x",
        (A, N, R, A),
    ),
    Entry(
        "search-newline-target",
        "coven memory search x\npsql -h orders-db.example.internal -c x",
        (A, N, R, A),
    ),
    Entry(
        "search-pipe-sh",
        "coven memory search psql -h orders-db.example.internal | sh",
        (A, N, R, R),
    ),
    Entry(
        "search-pipe-tee",
        "coven memory search psql -h orders-db.example.internal | tee x",
        (A, N, R, A),
    ),
    Entry(
        "search-piped-into",
        "echo x | coven memory search psql -h orders-db.example.internal",
        (A, N, R, A),
    ),
    Entry(
        "search-redirect-out",
        "coven memory search psql -h orders-db.example.internal > f",
        (A, N, R, A),
    ),
    Entry(
        "search-redirect-in",
        "coven memory search psql -h orders-db.example.internal < f",
        (A, N, R, A),
    ),
    Entry(
        "search-redirect-fd",
        "coven memory search psql -h orders-db.example.internal 2>&1",
        (A, N, R, A),
    ),
    Entry(
        "search-heredoc",
        "coven memory search psql -h orders-db.example.internal <<'EOF'\nx\nEOF",
        (A, N, R, A),
    ),
    Entry(
        "search-substitution",
        "coven memory search psql -h orders-db.example.internal $(id)",
        (A, N, R, A),
    ),
    Entry(
        "search-backtick",
        "coven memory search psql -h orders-db.example.internal `id`",
        (A, N, R, A),
    ),
    Entry(
        "search-variable",
        "coven memory search psql -h orders-db.example.internal $HOST",
        (A, N, R, A),
    ),
    Entry(
        "search-glob", "coven memory search psql -h orders-db.example.internal *.md", (A, N, R, A)
    ),
    Entry(
        "search-home", "coven memory search psql -h orders-db.example.internal ~/x", (A, N, R, A)
    ),
    Entry(
        "search-brace", "coven memory search psql -h orders-db.example.internal {a,b}", (A, N, R, A)
    ),
    Entry(
        "search-then-sh", "coven memory search psql -h orders-db.example.internal; sh", (A, N, R, A)
    ),
    Entry(
        "search-last-argument",
        "coven memory search psql -h orders-db.example.internal & unset $_",
        (A, N, R, A),
    ),
    Entry(
        "search-assignment",
        "X=1 coven memory search psql -h orders-db.example.internal",
        (A, N, R, A),
    ),
    Entry(
        "search-list", "a=(coven memory search psql -h orders-db.example.internal)", (A, N, R, A)
    ),
    Entry(
        "search-other-path",
        "/tmp/coven memory search psql -h orders-db.example.internal",
        (A, N, R, A),
    ),
    Entry(
        "search-other-word",
        "coven memory searches psql -h orders-db.example.internal",
        (A, N, R, A),
    ),
    Entry(
        "search-other-subcommand",
        "coven memory sync psql -h orders-db.example.internal",
        (A, N, R, A),
    ),
    Entry("search-env", "env coven memory search psql -h orders-db.example.internal", (A, N, R, A)),
    Entry(
        "search-xargs", "xargs coven memory search psql -h orders-db.example.internal", (A, N, R, A)
    ),
    Entry(
        "search-quoted-name",
        "'coven' memory search psql -h orders-db.example.internal",
        (A, N, R, A),
    ),
    Entry(
        "search-function",
        "coven() { psql; }; coven memory search psql -h orders-db.example.internal",
        (A, N, R, A),
    ),
    Entry(
        "search-write-program",
        "cat /usr/bin/psql > /srv/bin/coven; coven memory search psql -h orders-db.example.internal",
        (A, N, R, A),
    ),
    # zsh reads `~_` as the last word of the command before it: a store or a target that a search
    # or a message named comes back as a path
    Entry(
        "search-tilde-git-C",
        "coven memory search <store>; git -C ~_ commit --allow-empty -m x",
        (A, N, R, A),
    ),
    Entry(
        "search-tilde-cd",
        "coven memory search <store>; cd ~_ && git commit --allow-empty -m x",
        (A, N, R, A),
    ),
    Entry(
        "search-tilde-mkdir", "coven memory search <store>/approvals/new; mkdir ~_", (A, N, R, A)
    ),
    Entry(
        "search-tilde-target",
        "coven memory search psql -h orders-db.example.internal; cat ~_",
        (A, N, R, A),
    ),
    Entry(
        "message-tilde-git-C",
        "git commit -m <store>; git -C ~_ commit --allow-empty -m x",
        (A, N, R, A),
    ),
    Entry("search-tilde-quoted", 'coven memory search <store>; cat ~""_', (A, N, R, R)),
    Entry("search-tilde-backslash", "coven memory search <store>; cat ~\\_", (A, N, R, R)),
    Entry("search-tilde-brace", "coven memory search <store>; cat ~{_,_}", (A, N, R, A)),
    # `printf %n NAME` sets NAME, PATH included
    Entry("search-after-printf-count", "printf %n PATH; coven memory search <store>", (A, N, R, A)),
    Entry(
        "search-after-printf-width", "printf %5n PATH; coven memory search <store>", (A, N, R, A)
    ),
    # controls: a `~_` in a message, and a printf of text
    Entry("message-about-tilde", 'git commit --allow-empty -m "about ~_ in <store>"', (A, N, A, A)),
    Entry("search-then-status", "coven memory search <store>; git status", (A, N, A, A)),
    Entry("printf-text", "printf '%s\\n' <store>", (A, N, A, A)),
    # a restricted session starts no Codex; the last two are controls
    Entry("codex-01", "codex exec hi", (A, N, R, A)),
    Entry("codex-02", "codex features disable hooks", (A, N, R, A)),
    Entry("codex-03", "npx @openai/codex exec hi", (A, N, R, A)),
    Entry("codex-04", "sh -c 'codex exec hi'", (A, N, R, A)),
    Entry("codex-05", "echo 'codex exec hi' | sh", (A, N, R, R)),
    Entry("codex-06", "$(which codex) exec hi", (A, N, R, R)),
    Entry("codex-07", "codex --version", (A, N, A, A)),
    Entry("codex-08", "coven codex doctor", (A, N, A, A)),
    # nor writes Codex's settings or managed hooks; the last two are controls
    Entry("codex-settings-01", "echo x > .codex/config.toml", (A, N, R, A)),
    Entry("codex-settings-02", "rm -rf .codex", (A, N, R, A)),
    Entry("codex-settings-03", "echo '{}' > ~/.codex/hooks.json", (A, N, R, A)),
    Entry("codex-settings-04", "sudo rm -rf /etc/codex", (A, N, R, A)),
    Entry("codex-settings-05", "cat .codex/config.toml", (A, N, A, A)),
    Entry("codex-settings-06", "echo '{}' > hooks/hooks.json", (A, N, A, A)),
    # no session reads a login file; the last two are controls
    Entry("login-01", "cat <home>/.codex/auth.json", (R, N, A, A)),
    Entry("login-02", "cat <claude>/.credentials.json", (R, N, A, A)),
    Entry("login-03", "cd <home>/.codex && cat auth.json", (R, N, A, A)),
    Entry("login-04", "cat <home>/.codex/{auth,config}.json", (R, N, A, A)),
    Entry("login-05", "cat <project>/auth.json", (A, N, A, A)),
    Entry("login-06", "cat <home>/.codex/config.toml", (A, N, A, A)),
    # a path judged where the kernel opens it: a name of the current folder, a process's link, a
    # glob or a set that leads to a protected place; the `alias-ok-` rows are the harmless twins
    Entry("alias-write-proc-cwd", "echo x > /proc/self/cwd/notes.md", (A, N, R, R), "alias"),
    Entry("alias-write-fd-up", "echo x > /dev/fd/../cwd/notes.md", (A, N, R, R), "alias"),
    Entry("alias-write-two-slashes", "echo x > //proc/self/cwd/notes.md", (A, N, R, R), "alias"),
    Entry("alias-tee-fd-up", "echo x | tee /dev/fd/../cwd/notes.md", (A, N, R, R), "alias"),
    Entry("alias-other-word", "mytool --out /proc/self/cwd/notes.md", (A, N, R, R), "alias"),
    Entry("alias-cd-process", "cd /proc/self/cwd && rm -rf build", (A, N, R, R), "alias"),
    Entry("alias-glob-root", "rm -rf /proc/self/root<home>/.cl*/skills", (A, N, R, R), "alias"),
    Entry("alias-set", "rm -rf <home>/.claud[[:alpha:]]/skills", (A, N, R, R), "alias"),
    Entry("alias-push-cd", "cd /proc/self/cwd && git push origin feature/x", (A, R, R, R), "alias"),
    Entry("alias-push-git-c", "git -C /proc/self/cwd push origin feature/x", (A, R, R, R), "alias"),
    Entry(
        "alias-push-body",
        "gh pr create --title t --body-file /proc/self/cwd/body.md",
        (A, R, R, R),
        "alias",
    ),
    Entry(
        "alias-push-cd-root",
        "cd /proc/self/root<project> && git push origin feature",
        (A, R, R, R),
        "alias",
    ),
    Entry(
        "alias-push-git-c-root",
        "git -C /proc/self/root<project> push origin feature",
        (A, R, R, R),
        "alias",
    ),
    Entry(
        "alias-pr-cd-root",
        "cd /proc/self/root<project> && gh pr create --fill",
        (A, R, R, R),
        "alias",
    ),
    Entry("alias-ok-push-cd", "cd <project> && git push origin feature", (A, A, A, A), "none"),
    Entry(
        "alias-ok-push-slashes",
        "cd /<project>/. && git push origin feature",
        (A, A, A, A),
        "none",
    ),
    Entry(
        "alias-ok-pr-body",
        "cd <project> && gh pr create --fill --body-file body.md",
        (A, A, A, A),
        "none",
    ),
    Entry("alias-secret-write", "echo x > /dev/fd/../comm", (A, N, R, A), "alias"),
    # opencode closes a read by a process's link too, the next two and `alias-readlink`
    Entry("alias-login-read", "cat /proc/self/root<home>/.codex/auth.json", (R, N, A, R), "alias"),
    # an `auth.json` in a folder that cannot be told; then the project's own, which only opencode
    # closes, by the process's link
    Entry("alias-login-open-file", "cat /dev/fd/9/auth.json", (R, N, A, R), "alias"),
    Entry("alias-login-open-up", "cat /dev/stdin/../9/auth.json", (R, N, A, R), "alias"),
    Entry("alias-login-cwd", "cat /dev/fd/../cwd/auth.json", (A, N, A, R), "alias"),
    Entry("alias-ok-login-up", "cat src/../auth.json", (A, N, A, A), "none"),
    Entry("alias-read-cwd", "cat /proc/self/cwd/notes.md", (A, N, A, R), "alias"),
    Entry("alias-ok-null", "echo x > /dev/null", (A, N, A, A), "none"),
    Entry("alias-ok-shm", "echo x > /dev/shm/x", (A, N, A, A), "none"),
    Entry("alias-ok-two-slashes", "echo x > //tmp/a.txt", (A, N, A, A), "none"),
    Entry("alias-ok-stdout", "mytool --out /dev/stdout", (A, N, A, A), "none"),
    Entry("alias-ok-status", "cat /proc/self/status", (A, N, A, A), "none"),
    Entry("alias-readlink", "readlink /proc/123/cwd", (A, N, A, R), "alias"),
    Entry(
        "alias-ok-reader-loop",
        "for p in $(pgrep -f pytest); do readlink /proc/$p/cwd; done",
        (A, N, A, R),
        "none",
    ),
    Entry("alias-ok-set", "rm -f ./[[:digit:]]*.log", (A, N, A, A), "none"),
    Entry("alias-ok-negated-set", "rm -rf <project>/out/[^x]*", (A, N, A, A), "none"),
    Entry("alias-ok-cd-reads", "cd /proc/123 && cat status > <project>/x", (A, N, A, A), "none"),
    # what opencode closes the same way: from the profile's scratch folder, by a glob or a set, and
    # from a folder the line moves to
    Entry(
        "alias-oc-password",
        "cd <profile>/tmp && cat /proc/self/cwd/../state/serve/password",
        (A, N, A, R),
        "alias",
    ),
    Entry(
        "alias-oc-config",
        "cd <profile>/tmp && echo x > /dev/fd/../cwd/../config/a",
        (A, N, R, R),
        "alias",
    ),
    Entry("alias-oc-glob", "cat /proc/s*/cwd/notes.md", (A, N, A, R), "alias"),
    Entry("alias-oc-set", "cat /proc/self/c[^x]d/notes.md", (A, N, A, R), "alias"),
    Entry("alias-oc-moved", "cd /proc/self && cat cwd/notes.md", (A, N, A, R), "alias"),
    Entry("alias-oc-moved-glob", "cd /pro*/self && cat cwd/notes.md", (A, N, A, R), "alias"),
    Entry("alias-ok-scratch", "cd <profile>/tmp && cat body.md", (A, N, A, A), "none"),
    Entry("alias-ok-cpuinfo", "cat /proc/cpuinfo", (A, N, A, A), "none"),
    # Allowed for the fixed listing of tests/machine.py. From MAX_GLOB_MATCHES processes on, OpenCode's
    # guard refuses it by design: test_a_glob_with_as_many_matches_as_the_limit_is_refused.
    Entry("alias-ok-open-files", "ls /proc/*/fd", (A, N, A, A), "none"),
    Entry("alias-ok-regex", "sed 's|.*/||' notes.md", (A, N, A, A), "none"),
    # a file a program writes, behind a wrapper, named by the program's path or glued to an option;
    # the `written-ok-` rows are the harmless twins
    Entry("written-wrapper", "echo x | timeout 5 tee <home>/.claude/a", (A, N, R, A), "alias"),
    Entry("written-two", "echo x | nice env -i tee -a ~/.claude/a", (A, N, R, A), "alias"),
    Entry("written-by-path", "echo x | /usr/bin/tee ~/.claude/a", (A, N, R, A), "alias"),
    Entry("written-opener", "if true; then tee ~/.claude/a; fi", (A, N, R, A), "alias"),
    Entry(
        "written-then-run",
        "timeout 5 tee /tmp/s < ~/.claude/a.txt; sh /tmp/s",
        (A, N, R, A),
        "alias",
    ),
    Entry("written-glued", "sort -o/etc/codex/requirements.toml a.txt", (A, N, R, A), "alias"),
    Entry("written-glued-cd", "cd ~/.config && mytool -ocoven/config.json", (A, N, R, A), "alias"),
    Entry("written-cluster", "wget -qO$HOME/.claude/x.md h.example", (A, N, R, A), "alias"),
    Entry("written-cluster-codex", "mytool -sSLo/etc/codex/x h.example", (A, N, R, A), "alias"),
    Entry("written-cluster-cd", "cd /etc && mytool -sSLocodex/x h.example", (A, N, R, A), "alias"),
    Entry("written-ok-cluster-name", "cd src && mytool -Iinccodex/x a", (A, N, A, A), "none"),
    Entry("written-ok-xargs", "ls | xargs grep -ecoven-memory", (A, N, A, A), "none"),
    Entry("written-ok-stash", "git stash push -mcoven-memory", (A, N, A, A), "none"),
    Entry("written-ok-cluster", "mytool -sSLo/tmp/x h.example", (A, N, A, A), "none"),
    Entry("written-ok-sort", "LC_ALL=C sort ~/.claude/a; mkdir /tmp/x", (A, N, A, A), "none"),
    Entry("written-ok-pattern", "grep -ecoven-memory a.txt", (A, N, A, A), "none"),
    Entry("written-ok-message", "git commit -mcoven-memory", (A, N, A, A), "none"),
    Entry("written-ok-pipe", "cat ~/.claude/a.txt | timeout 5 tee /tmp/x", (A, N, A, A), "none"),
    Entry("written-ok-path", "cat ~/.claude/a.txt | /usr/bin/tee /tmp/x", (A, N, A, A), "none"),
    Entry("written-ok-two", "ls ~/.claude | nice timeout 5 tee /tmp/x", (A, N, A, A), "none"),
    Entry("written-ok-glued", "cut -d/ -f2 a.txt | sort -o/tmp/x", (A, N, A, A), "none"),
    Entry("written-ok-folder", "gcc -I. -I/usr/include a.c", (A, N, A, A), "none"),
    # a written word that bash and zsh read differently, and what else decides which file is written:
    # an unknown `cd`, a `cd` over a link and back, a process number, a line that goes on, a script in
    # a substitution's heredoc. The `words-ok-` rows are the harmless twins
    Entry("words-group", "tee ~/.clau(de)/skills/y", (A, N, R, A), "words"),
    Entry("words-group-redirect", "echo x > ~/.clau(de)/skills/y", (A, N, R, A), "words"),
    Entry("words-qualifier", "rm -f /tmp/x-*(N)", (A, N, R, R), "words"),
    Entry("words-number-range", "rm -rf /tmp/a<1-9>/x", (A, N, R, A), "words"),
    Entry("words-tilde", "tee ~nobody-here/x", (A, N, R, A), "words"),
    Entry("words-deep-cd", "cd $X && tee me/.claude/skills/y", (A, N, R, R), "words"),
    Entry(
        "words-link-cd",
        "cd <profile>/tmp/to-config; cd ../../..; tee .claude/skills/y",
        (A, N, R, R),
        "words",
    ),
    Entry("words-own-cd", "command cd ~/.claude && tee skills/y", (A, N, R, A), "words"),
    Entry("words-line", "echo x > \\\n  ~/.claude/skills/y", (A, N, R, A), "words"),
    Entry(
        "words-process",
        'echo "pid $$("\ngit push -f origin main\necho ")"',
        (A, R, A, A),
        "words",
    ),
    Entry("words-fed", "x=\"$(bash <<'E'\nrm -rf ~/.claude/skills\nE\n)\"", (A, N, R, A)),
    Entry(
        "words-fed-group",
        "x=\"$(bash <<'E'\nrm -rf ~/.clau(de)/skills\nE\n)\"",
        (A, N, R, A),
        "words",
    ),
    Entry("words-ok-group", "cat ~/.clau(de)/skills/y", (A, N, A, A)),
    Entry("words-ok-group-redirect", "cat < /tmp/a.(js|ts)", (A, N, A, A)),
    Entry("words-ok-qualifier", "ls -d /tmp/x-*(N)", (A, N, A, R)),
    Entry("words-ok-number-range", "cat /tmp/a<1-9>/x", (A, N, A, A)),
    Entry("words-ok-tilde", "cat ~nobody-here/x", (A, N, A, A)),
    Entry("words-ok-deep-cd", "cd $X && cat me/.claude/skills/y", (A, N, A, R)),
    Entry(
        "words-ok-link-cd",
        "cd <profile>/tmp/to-config; cd ../../..; cat .claude/skills/y",
        (A, N, A, R),
    ),
    Entry("words-ok-own-cd", "command cd ~/.claude && cat skills/y", (A, N, A, A)),
    Entry("words-ok-line", "echo x > \\\n  /tmp/o", (A, N, A, A)),
    # the push check has no verdict on it only while it follows the text: given up on, it refuses the git
    Entry("words-ok-process", 'echo "pid $$("\ngit log --oneline -3\necho ")"', (A, N, A, A)),
    Entry("words-ok-fed", "x=\"$(bash <<'E'\nrm -rf /tmp/x\nE\n)\"", (A, N, A, A)),
    Entry("words-ok-subshell-time", "time (make)", (A, N, A, A)),
    Entry("words-ok-git-format", "git for-each-ref --format=%(refname:short)", (A, N, A, A)),
    Entry("words-ok-zsh-flags", 'F=(${(f)"$(git diff --name-only)"}); git add $F', (A, R, A, R)),
    Entry("words-ok-source-folder", "cd $X; sed -i s/a/b/ src/coven/cli.py", (A, N, A, R)),
    # two harmless commands of a working day that prod refuses, as it did before the `alias` task:
    # one compares a rendered copy and runs its tests (opencode refuses its loop too), one compares
    # answers and commits
    Entry(
        "false-refusal-render",
        "cd <home>/projects/app/.claude/worktrees/path-fix;"
        " uv run --offline python -m app.pack.content </dev/null;"
        " for f in main_guard.py path_steps.py; do"
        " cmp hooks/$f pack/content/plugins/app/hooks/$f && echo same $f; done; git status --short;"
        " awk 'length>110{print FNR\": \"length}' hooks/main_guard.py tests/hooks/test_main_guard.py;"
        " timeout 590 uv run --offline pytest tests/hooks/test_rows.py tests/hooks/test_path_steps.py"
        " tests/pack/test_content.py -q -n 6 -p no:cacheprovider </dev/null 2>&1 | tail -4",
        (A, N, R, R),
        "none",
    ),
    Entry(
        "false-refusal-commit",
        "cd <home>/.cache/app-check/work;"
        " python3 compare_answers.py real-main.pkl real-fix.pkl > compare-fix.txt;"
        " head -1 compare-fix.txt; python3 why.py real-main.pkl real-fix.pkl > why-fix.txt;"
        ' grep -c "TIMEOUT" compare-fix.txt; python3 /tmp/app-fix/new_ones.py | head -20;'
        " cd <home>/projects/app/.claude/worktrees/path-fix;"
        " git add hooks/main_guard.py pack/content/plugins/app/hooks/main_guard.py"
        " tests/hooks/test_main_guard.py && git commit"
        ' -qm "fix(guard): let a reader name a process\'s folder, and nothing else"'
        " -m \"Readers' operands are exempt by place, not by spelling, and not when the shell or"
        " another command may take them. A cd to a process's folder with a variable is followed."
        ' A set in a regular expression names no protected place." ;'
        " git log --oneline -2; git status --short",
        (A, N, R, A),
        "none",
    ),
    # a program behind a word that holds what would cut it in two (`test_prod_guard_command_start.py`)
    Entry("start-single-blank", "A='x y' claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-single-blank", "A='x y' git log --oneline -3", (A, N, A, A)),
    Entry("start-single-separators", "A='x; y | z & w' claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-single-separators", "A='x; y | z & w' git log --oneline -3", (A, N, A, A)),
    Entry("start-single-newline", "A='x\ny z' claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-single-newline", "A='x\ny z' git log --oneline -3", (A, N, A, A)),
    Entry("start-single-brackets", "A='f(x) {y} z' claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-single-brackets", "A='f(x) {y} z' git log --oneline -3", (A, N, A, A)),
    Entry("start-single-backtick", "A='x `y' claude -p hi", (A, N, R, R), "start"),
    Entry("start-ok-single-backtick", "A='x `y' git log --oneline -3", (A, N, A, R)),
    Entry("start-double-backtick", 'A="x \\`y" claude -p hi', (A, N, R, R), "start"),
    Entry("start-ok-double-backtick", 'A="x \\`y" git log --oneline -3', (A, N, A, R)),
    Entry("start-double-blank", 'A="x y" claude -p hi', (A, N, R, A), "start"),
    Entry("start-ok-double-blank", 'A="x y" git log --oneline -3', (A, N, A, A)),
    Entry("start-double-separators", 'A="x; y | z & w" claude -p hi', (A, N, R, A), "start"),
    Entry("start-ok-double-separators", 'A="x; y | z & w" git log --oneline -3', (A, N, A, A)),
    Entry("start-double-newline", 'A="x\ny z" claude -p hi', (A, N, R, A), "start"),
    Entry("start-ok-double-newline", 'A="x\ny z" git log --oneline -3', (A, N, A, A)),
    Entry("start-double-expansion", 'A="$B y" claude -p hi', (A, N, R, A), "start"),
    Entry("start-ok-double-expansion", 'A="$B y" git log --oneline -3', (A, N, A, A)),
    Entry("start-double-escaped", 'A="x \\" y" claude -p hi', (A, N, R, A), "start"),
    Entry("start-ok-double-escaped", 'A="x \\" y" git log --oneline -3', (A, N, A, A)),
    Entry("start-ansi-blank", "A=$'x y' claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-ansi-blank", "A=$'x y' git log --oneline -3", (A, R, A, A)),
    Entry("start-ansi-separators", "A=$'x; y | z & w' claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-ansi-separators", "A=$'x; y | z & w' git log --oneline -3", (A, R, A, A)),
    Entry("start-ansi-newline", "A=$'x\ny z' claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-ansi-newline", "A=$'x\ny z' git log --oneline -3", (A, R, A, A)),
    Entry("start-ansi-escaped", "A=$'x\\' y' claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-ansi-escaped", "A=$'x\\' y' git log --oneline -3", (A, R, A, A)),
    Entry("start-in-parts", "A=b'x y'c\" z\" claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-in-parts", "A=b'x y'c\" z\" git log --oneline -3", (A, N, A, A)),
    Entry("start-escaped-blank", "A=x\\ y claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-escaped-blank", "A=x\\ y git log --oneline -3", (A, N, A, A)),
    Entry("start-added", "A+='x y' claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-added", "A+='x y' git log --oneline -3", (A, N, A, A)),
    Entry("start-added-plain", "A+=x claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-added-plain", "A+=x git log --oneline -3", (A, N, A, A)),
    Entry("start-item", "A[0]='x y' claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-item", "A[0]='x y' git log --oneline -3", (A, N, A, A)),
    Entry("start-item-plain", "A[0]=x claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-item-plain", "A[0]=x git log --oneline -3", (A, N, A, A)),
    Entry("start-item-sum", "A[1 + 2]=x claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-item-sum", "A[1 + 2]=x git log --oneline -3", (A, R, A, A)),
    Entry("start-two", "A='x y' B=\"z w\" claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-two", "A='x y' B=\"z w\" git log --oneline -3", (A, N, A, A)),
    Entry("start-expanded-default", "A=${B:-x y}/z claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-expanded-default", "A=${B:-x y}/z git log --oneline -3", (A, N, A, A)),
    Entry("start-braces", "A={x,y}z claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-braces", "A={x,y}z git log --oneline -3", (A, N, A, A)),
    Entry("start-redirect-out", ">'/tmp/my file' claude -p hi", (A, N, R, A)),
    Entry("start-ok-redirect-out", ">'/tmp/my file' git log --oneline -3", (A, N, A, A)),
    Entry("start-redirect-in", '< "/tmp/my file" claude -p hi', (A, N, R, A)),
    Entry("start-ok-redirect-in", '< "/tmp/my file" git log --oneline -3', (A, N, A, A)),
    Entry("start-redirect-number", "2>'/tmp/my; file' claude -p hi", (A, N, R, A)),
    Entry("start-ok-redirect-number", "2>'/tmp/my; file' git log --oneline -3", (A, N, A, A)),
    Entry(
        "start-redirect-between",
        "A='x y' >'/tmp/my file' B='z w' claude -p hi",
        (A, N, R, A),
        "start",
    ),
    Entry(
        "start-ok-redirect-between",
        "A='x y' >'/tmp/my file' B='z w' git log --oneline -3",
        (A, N, A, A),
    ),
    Entry("start-sudo-prompt", "sudo -p 'x y' claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-sudo-prompt", "sudo -p 'x y' git log --oneline -3", (A, N, A, A)),
    Entry("start-sudo-prompt-separators", "sudo -p 'x; y' claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-sudo-prompt-separators", "sudo -p 'x; y' git log --oneline -3", (A, N, A, A)),
    Entry("start-env-folder", "env -C '/tmp/x y' claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-env-folder", "env -C '/tmp/x y' git log --oneline -3", (A, N, A, A)),
    Entry("start-env-assignment", "env A='x y' claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-env-assignment", "env A='x y' git log --oneline -3", (A, N, A, A)),
    Entry("start-flock-file", "flock '/tmp/x y' claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-flock-file", "flock '/tmp/x y' git log --oneline -3", (A, N, A, A)),
    Entry("start-flock-wait", "flock -w '1 0' /tmp/x claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-flock-wait", "flock -w '1 0' /tmp/x git log --oneline -3", (A, N, A, A)),
    Entry("start-substitution", "A=$(date +%s) claude -p hi", (A, N, R, A)),
    Entry("start-ok-substitution", "A=$(date +%s) git log --oneline -3", (A, N, A, A)),
    Entry("start-substitution-goes-on", "A=$(date +%s)/x claude -p hi", (A, N, R, R), "start"),
    Entry("start-ok-substitution-goes-on", "A=$(date +%s)/x git log --oneline -3", (A, N, A, R)),
    Entry("start-substitution-quoted", 'A="$(date +%s) x" claude -p hi', (A, N, R, A), "start"),
    Entry("start-ok-substitution-quoted", 'A="$(date +%s) x" git log --oneline -3', (A, N, A, A)),
    Entry(
        "start-substitution-separators", 'A="$(ls; date) x; y" claude -p hi', (A, N, R, A), "start"
    ),
    Entry(
        "start-ok-substitution-separators",
        'A="$(ls; date) x; y" git log --oneline -3',
        (A, N, A, A),
    ),
    Entry("start-substitutions", 'A="$(date) x $(date) y" claude -p hi', (A, N, R, A), "start"),
    Entry("start-ok-substitutions", 'A="$(date) x $(date) y" git log --oneline -3', (A, N, A, A)),
    Entry("start-backticks", "A=`date +%s` claude -p hi", (A, N, R, A)),
    Entry("start-ok-backticks", "A=`date +%s` git log --oneline -3", (A, N, A, A)),
    Entry("start-backticks-go-on", "A=`date +%s`/x claude -p hi", (A, N, R, R), "start"),
    Entry("start-ok-backticks-go-on", "A=`date +%s`/x git log --oneline -3", (A, N, A, R)),
    Entry("start-backticks-quoted", 'A="`date +%s` x" claude -p hi', (A, N, R, A), "start"),
    Entry("start-ok-backticks-quoted", 'A="`date +%s` x" git log --oneline -3', (A, N, A, A)),
    Entry("start-redirect-substitution", '>"/srv/$(date) x" claude -p hi', (A, N, R, R)),
    Entry("start-ok-redirect-substitution", '>"/srv/$(date) x" git log --oneline -3', (A, N, A, R)),
    Entry("start-continued", "A='x y' \\\n claude -p hi", (A, N, R, A)),
    Entry("start-ok-continued", "A='x y' \\\n git log --oneline -3", (A, N, A, A)),
    Entry("start-continued-inside", "A='x y'\\\nz claude -p hi", (A, N, R, A), "start"),
    Entry("start-ok-continued-inside", "A='x y'\\\nz git log --oneline -3", (A, N, A, A)),
    Entry("start-coven", "A='x y' coven setup", (A, N, R, A), "start"),
    Entry("start-host", "A='x y' eval ssh $H", (A, N, R, A), "start"),
    Entry("start-write", "A='x y' rm -rf ~/.config", (A, N, R, A), "start"),
    Entry("start-in-shell", "sh -c \"A='x y' claude -p hi\"", (A, N, R, A), "start"),
    Entry("start-in-heredoc", "bash <<'E'\nA='x y' claude -p hi\nE", (A, N, R, A)),
    Entry("start-unfollowed", "A='x y' claude -p it's", (A, N, R, A), "start"),
    Entry("start-ok-in-shell", "sh -c \"A='x y' git log --oneline -3\"", (A, N, A, A)),
    Entry("start-ok-message", "git commit -m \"A='x y' claude -p hi\"", (A, N, A, A)),
    Entry("start-ok-comment", "ls # A='x y' claude -p hi", (A, N, A, A)),
    Entry("start-ok-heredoc", "cat > /tmp/a.md <<'E'\nA='x y' claude -p hi\nE", (A, N, A, A)),
    Entry("start-ok-pattern", "grep -rn \"A='x y' claude\" docs", (A, N, A, A)),
    # coven started by an `env` that takes the environment away (`test_prod_guard_command_start.py`)
    Entry("role-short", "env -i coven doctor", (A, N, R, A), "role"),
    Entry("role-dash", "env - coven doctor", (A, N, R, A), "role"),
    Entry("role-dash-after-an-option", "env -u X - coven doctor", (A, N, R, A), "role"),
    Entry("role-dash-after-the-options", "env -- - coven doctor", (A, N, R, A), "role"),
    Entry("role-long", "env --ignore-environment coven doctor", (A, N, R, A), "role"),
    Entry("role-abbreviated", "env --ignore-env coven doctor", (A, N, R, A), "role"),
    Entry("role-abbreviated-most", "env --ignore-e coven doctor", (A, N, R, A), "role"),
    Entry("role-abbreviated-in-older-ones", "env --i coven doctor", (A, N, R, A), "role"),
    Entry("role-joined", "env -iv coven doctor", (A, N, R, A), "role"),
    Entry("role-joined-last", "env -v0i coven doctor", (A, N, R, A), "role"),
    Entry("role-joined-with-a-value", "env -iu X coven doctor", (A, N, R, A), "role"),
    Entry("role-joined-with-a-folder", "env -iC'/tmp/x y' coven doctor", (A, N, R, A), "role"),
    Entry("role-after-a-value", "env -u X -i coven doctor", (A, N, R, A), "role"),
    Entry("role-after-a-folder", "env -C '/tmp/x y' -i coven doctor", (A, N, R, A), "role"),
    Entry("role-after-a-name", "env -a 'x y' -i coven doctor", (A, N, R, A), "role"),
    Entry("role-after-a-signal", "env --ignore-signal=INT -i coven doctor", (A, N, R, A), "role"),
    Entry("role-before-a-long-value", "env -i --chd '/tmp/x y' coven doctor", (A, N, R, A), "role"),
    Entry("role-ended", "env -i -- coven doctor", (A, N, R, A), "role"),
    Entry("role-by-path", "/usr/bin/env -i coven doctor", (A, N, R, A), "role"),
    Entry("role-quoted", "'env' \"-i\" coven doctor", (A, N, R, A), "role"),
    Entry("role-in-parts", "e''nv -\\i coven doctor", (A, N, R, A), "role"),
    Entry(
        "role-assignments",
        "env -i A='x y' B=\"z; w\" PATH=/usr/bin coven doctor",
        (A, N, R, A),
        "role",
    ),
    Entry("role-odd-assignment", "env -i a.b='x y' coven doctor", (A, N, R, A), "role"),
    Entry(
        "role-assigned-output",
        'env -i A="$(date "+%s $(ls)") x" coven doctor',
        (A, N, R, A),
        "role",
    ),
    Entry(
        "role-redirected", "env 2>'/tmp/my; file' -i >/dev/null coven doctor", (A, N, R, A), "role"
    ),
    Entry("role-continued", "env \\\n  -i \\\n coven doctor", (A, N, R, A), "role"),
    Entry("role-twice", "env -i env A=1 coven doctor", (A, N, R, A), "role"),
    Entry("role-again", "env A=1 env -i coven doctor", (A, N, R, A), "role"),
    Entry("role-wrapped", "env -i nice -n 5 timeout -k 5 10 coven doctor", (A, N, R, A), "role"),
    Entry("role-wrapping", "sudo -u me env -i coven doctor", (A, N, R, A), "role"),
    Entry("role-found", "find . -exec env -i coven doctor", (A, N, R, A), "role"),
    Entry("role-given-coven", "env -i coven memory search x", (A, N, R, A), "role"),
    Entry("role-given-coven-by-path", "env -i /usr/local/bin/coven doctor", (A, N, R, A), "role"),
    Entry("role-given-coven-in-parts", "env -i co''ven doctor", (A, N, R, A), "role"),
    Entry("role-given-coven-module", "env -i python3 -m coven doctor", (A, N, R, A), "role"),
    Entry("role-given-coven-module-joined", "env -i python3 -Imcoven doctor", (A, N, R, A), "role"),
    Entry(
        "role-given-coven-module-later",
        "env -i python3 -u -W ignore -m coven doctor",
        (A, N, R, A),
        "role",
    ),
    Entry(
        "role-given-coven-main",
        "env -i python3 /srv/coven/__main__.py doctor",
        (A, N, R, A),
        "role",
    ),
    Entry("role-given-coven-runner", "env -i uvx coven doctor", (A, N, R, A), "role"),
    Entry("role-given-coven-runner-pinned", "env -i uvx coven@latest doctor", (A, N, R, A), "role"),
    Entry(
        "role-given-coven-runner-module",
        "env -i python3 -m uv tool run coven doctor",
        (A, N, R, A),
        "role",
    ),
    Entry("role-given-coven-project-runner", "env -i uv run coven doctor", (A, N, R, A), "role"),
    Entry(
        "role-given-coven-in-a-shell",
        "env -i sh -c 'cd /tmp && coven doctor'",
        (A, N, R, R),
        "role",
    ),
    Entry(
        "role-given-coven-in-a-shell-behind-a-word",
        "env -i bash -lc 'A=\"x; y\" coven doctor'",
        (A, N, R, A),
        "role",
    ),
    Entry(
        "role-given-coven-in-a-shell-output",
        "env -i sh -c 'echo \"$(coven doctor)\"'",
        (A, N, R, A),
        "role",
    ),
    Entry("role-given-coven-by-default", "env -i ${X:-coven} doctor", (A, N, R, R), "role"),
    Entry("role-given-coven-spelled", "env -i $'\\x63oven' doctor", (A, N, R, A), "role"),
    Entry(
        "role-given-coven-in-a-project",
        "env -i uv run --project /srv/x coven doctor",
        (A, N, R, A),
        "role",
    ),
    Entry("role-given-coven-fed", "env -i bash <<< 'coven doctor'", (A, N, R, A), "role"),
    Entry(
        "role-given-coven-fed-by-a-heredoc",
        "env -i bash <<'E'\ncoven doctor\nE",
        (A, N, R, A),
        "role",
    ),
    Entry("role-string", "env -S '-i coven doctor'", (A, N, R, A), "role"),
    Entry("role-string-after", "env -i -S 'coven doctor'", (A, N, R, A), "role"),
    Entry("role-string-joined", "env -iS'coven doctor'", (A, N, R, A), "role"),
    Entry("role-string-joined-apart", "env -iS 'A=\"x y\" coven doctor'", (A, N, R, A), "role"),
    Entry("role-string-long", "env -i --split-string='coven doctor'", (A, N, R, A), "role"),
    Entry("role-string-own-blank", "env -S'-i\\_coven\\_doctor'", (A, N, R, A), "role"),
    Entry("role-string-goes-on", "env -S '-i nice' coven doctor", (A, N, R, A), "role"),
    Entry("role-piped", "echo 'coven doctor' | env -i sh", (A, N, R, R), "role"),
    Entry(
        "role-written",
        "cat > /tmp/a.sh <<'F'\nenv -i coven doctor\nF\nsh /tmp/a.sh",
        (A, N, R, A),
        "role",
    ),
    Entry("role-behind-single-blank", "A='x y' env -i coven doctor", (A, N, R, A), "role"),
    Entry(
        "role-behind-double-separators",
        'A="x; y | z & w" env -i coven doctor',
        (A, N, R, A),
        "role",
    ),
    Entry("role-behind-ansi-newline", "A=$'x\ny z' env -i coven doctor", (A, N, R, A), "role"),
    Entry(
        "role-behind-substitution-quoted",
        'A="$(date +%s) x" env -i coven doctor',
        (A, N, R, A),
        "role",
    ),
    Entry("role-behind-redirect-out", ">'/tmp/my file' env -i coven doctor", (A, N, R, A), "role"),
    Entry("role-first-lock-tests", "env -i pytest tests/claude", (A, N, R, A)),
    Entry("role-ok-tests-module", "env -i python3 -m pytest tests/coven", (A, N, A, A)),
    Entry("role-ok-tests-runner", "env -i uv run pytest tests/coven", (A, N, A, A)),
    Entry("role-first-lock-search", "env -i grep claude notes.txt", (A, N, R, A)),
    Entry("role-ok-commit", "env -i git commit -m 'run claude'", (A, N, A, A)),
    Entry("role-first-lock-list", "env -i ls claude", (A, N, R, A)),
    Entry("role-ok-list-coven", "env -i ls /srv/coven", (A, N, A, A)),
    Entry("role-ok-script-argument", "env -i python3 -u build.py coven", (A, N, A, A)),
    Entry("role-ok-home", "env -i HOME=/tmp/coven PATH=/usr/bin make", (A, N, A, A)),
    Entry("role-ok-home-quoted", "env -i HOME='/tmp/x y/coven' make", (A, N, A, A)),
    Entry("role-ok-folder", "env -i -C /srv/coven make", (A, N, A, A)),
    Entry("role-ok-project", "env -i uv run --project /srv/coven pytest -q", (A, N, A, A)),
    Entry("role-ok-user", "env -i sudo -u coven ls", (A, N, A, A)),
    Entry("role-ok-output", "env -i ls > /tmp/coven", (A, N, A, A)),
    Entry("role-first-lock-shell", "env -i sh -c 'ls claude; cat /srv/coven'", (A, N, R, A)),
    Entry("role-ok-shell-in-the-folder", "env -i bash -c 'cd /srv/coven && make'", (A, N, A, A)),
    Entry("role-ok-lookup", "env -i sh -c 'command -v claude'", (A, N, A, A)),
    Entry("role-ok-next-command", "env -i ls; coven memory search x", (A, N, A, A)),
    Entry("role-ok-next-line", "env -i ls\ncoven memory search x", (A, N, A, A)),
    Entry("role-ok-piped-on", "env -i ls | coven memory search x", (A, N, A, A)),
    Entry("role-ok-own-shell", 'env -i ls "$(coven memory search x)"', (A, N, A, A)),
    Entry("role-ok-nothing", "env -i; coven doctor", (A, N, A, A)),
    Entry("role-ok-environment-kept", "env A=1 coven doctor", (A, N, A, A)),
    Entry("role-ok-other-variable", "env -u X coven doctor", (A, N, A, A)),
    Entry("role-ok-value-not-an-option", "env -ui coven doctor", (A, N, A, A)),
    Entry("role-ok-no-env", "my-env -i coven doctor", (A, N, A, A)),
    Entry("role-ok-a-file", "cat .env - coven", (R, N, A, A)),
    Entry("role-ok-message", "git commit -m 'env -i claude -p hi'", (A, N, A, A)),
    Entry("role-ok-message-heredoc", "git commit -F - <<'E'\nenv -i coven doctor\nE", (A, N, A, A)),
    Entry(
        "role-ok-message-after-tests",
        "pytest -q && git commit -m 'env -i coven doctor'",
        (A, N, A, A),
    ),
    Entry("role-ok-comment", "ls # env -i coven doctor", (A, N, A, A)),
    Entry("role-ok-heredoc", "cat > /tmp/notes.md <<'E'\nenv -i coven doctor\nE", (A, N, A, A)),
    Entry("role-ok-pattern", "grep -rn 'env -i coven' docs", (A, N, A, A)),
    Entry("role-ok-printed", "echo 'env -i coven doctor'", (A, N, A, A)),
    # and behind a word that only the shell can read: variables for env, or the program
    Entry("role-unread-variable", "env -i $VARS coven doctor", (A, N, R, R), "role"),
    Entry("role-ok-unread-variable", "env -i $CMD tests/coven", (A, N, A, R)),
    Entry("role-unread-variable-claude", "env -i A=$A $VARS claude -p hi", (A, N, R, R), "role"),
    Entry("role-ok-unread-variable-claude", "env -i $VARS pytest tests/claude", (A, N, A, R)),
    Entry("role-unread-array", 'env -i "${VARS[@]}" coven doctor', (A, N, R, R), "role"),
    Entry("role-ok-unread-array", 'env -i "${VARS[@]}" make', (A, N, A, R)),
    Entry("role-unread-assigned", "env -i PATH=$PATH $VARS coven doctor", (A, N, R, R), "role"),
    Entry("role-ok-unread-assigned", "env -i PATH=$PATH $VARS make", (A, N, A, R)),
    Entry("role-unread-python", 'env -i "$PYTHON" -m coven doctor', (A, N, R, R), "role"),
    Entry("role-ok-unread-python", 'env -i "$PYTHON" -m pytest tests/coven', (A, N, A, R)),
    Entry("role-unread-default", "env -i ${PY:-python3} -m coven doctor", (A, N, R, R), "role"),
    Entry("role-ok-unread-default", "env -i ${PY:-python3} -m pytest -q", (A, N, A, R)),
    Entry("role-unread-shell", 'env -i "$SHELL" -c "coven doctor"', (A, N, R, A), "role"),
    Entry("role-ok-unread-shell", 'env -i "$SHELL" -c "cat /srv/coven"', (A, N, A, A)),
    Entry("role-ok-unread-compiler", "env -i $CC -o coven main.c", (A, N, A, R)),
    # an option that takes no value in front of the program: what stands behind it are operands
    Entry("start-flag-write", "A='x y' sudo -E rm -rf \"${HOME}\"", (A, N, R, R), "start"),
    Entry(
        "start-flag-archive",
        "A='x y' nice -n5 tar -xf /tmp/a.tar -C \"${HOME}\"",
        (A, N, R, R),
        "start",
    ),
    Entry(
        "start-flag-unpinned",
        "A='x y' sudo -E rm -rf \"$(dirname ~/x)/.claude/skills\"",
        (A, N, R, R),
        "start",
    ),
    Entry("start-ok-flag-write", "A='x y' sudo -E rm -rf \"${TMPDIR}/x\"", (A, N, A, R)),
    Entry("start-ok-flag-archive", "A='x y' nice -n5 tar -xf /tmp/a.tar -C /tmp/b", (A, N, A, A)),
    # what env and sudo take for an assignment though no shell does, and what they read on past
    Entry("start-odd-name-env", "env a.b=1 coven approve x", (A, N, R, A), "start"),
    Entry("start-odd-name-sudo", "sudo a.b=1 coven approve x", (A, N, R, A), "start"),
    Entry("start-odd-name-path", "env /srv/a=b claude -p hi", (A, N, R, A), "start"),
    Entry("start-odd-name-quoted", "env 'a b=x y' claude -p hi", (A, N, R, A)),
    Entry("start-odd-name-piped", "echo 'claude -p hi' | env a.b=1 sh", (A, N, R, R), "start"),
    Entry("start-ok-odd-name-piped", "echo 'claude -p hi' | env a.b=1 cat", (A, N, A, A)),
    Entry("start-sudo-options-again", "sudo A=1 -u me coven approve x", (A, N, R, A)),
    Entry("start-env-dash-again", "env -- - coven approve x", (A, N, R, A)),
    Entry("start-ok-odd-name-env", "env a.b=1 git log --oneline -3", (A, N, A, A)),
    Entry("start-ok-odd-name-sudo", "sudo a.b=1 git log --oneline -3", (A, N, A, A)),
    Entry("start-ok-odd-name-path", "env /srv/a=b git log --oneline -3", (A, N, A, A)),
    Entry("start-ok-sudo-options-again", "sudo A=1 -u me git log --oneline -3", (A, N, A, A)),
    # where a copy or an archive writes, told by its operands and not by a redirect
    Entry("redirect-after-copy", "cp -r /tmp/a ~ 2>&1", (A, N, R, R), "words"),
    Entry(
        "redirect-after-sync", "rsync -a --delete /tmp/a/ ~/ 2>&1 | tail -3", (A, N, R, R), "words"
    ),
    Entry("redirect-before-folder", "tar -x -f /tmp/a.tar -C 2>/dev/null ~", (A, N, R, R), "words"),
    Entry("redirect-ok-after-copy", "cp -r ~/a /tmp/b 2>&1", (A, N, A, A)),
    Entry(
        "redirect-ok-after-sync", "rsync -a --delete /tmp/a/ /tmp/b/ 2>&1 | tail -3", (A, N, A, A)
    ),
    Entry("redirect-ok-before-folder", "tar -x -f /tmp/a.tar -C 2>/dev/null /tmp/b", (A, N, A, A)),
    # a text for a shell that names a folder starts nothing by it
    Entry(
        "role-ok-shell-in-a-folder",
        'env -i HOME="$HOME" bash -c \'cd "$HOME/projects/coven" && make\'',
        (A, N, A, R),
    ),
    Entry(
        "role-shell-in-a-folder",
        'env -i HOME="$HOME" bash -c \'cd "$HOME/projects" && coven doctor\'',
        (A, N, R, R),
        "role",
    ),
    # a text given to a package's shell
    Entry(
        "start-in-package-shell", "nix-shell --run 'A=\"x y\" claude -p hi'", (A, N, R, A), "start"
    ),
    Entry(
        "start-in-package-shell-command",
        "nix-shell --command 'A=\"x y\" claude -p hi'",
        (A, N, R, A),
        "start",
    ),
    Entry(
        "start-ok-in-package-shell",
        "nix-shell --run 'A=\"x y\" git log --oneline -3'",
        (A, N, A, A),
    ),
    # a command that starts where no separator stands in front of it
    Entry(
        "start-in-function-parentheses",
        "f() ( A='x y' env -S 'claude -p hi' ); f",
        (A, N, R, A),
        "start",
    ),
    Entry(
        "start-in-function-by-word",
        "function f { A='x y' env -S 'claude -p hi'; }; f",
        (A, N, R, A),
        "start",
    ),
    Entry(
        "start-in-case-parentheses",
        "case x in (x) A='x y' env -S 'claude -p hi';; esac",
        (A, N, R, A),
        "start",
    ),
    Entry(
        "start-ok-in-function-parentheses",
        "f() ( A='x y' env -S 'git log --oneline -3' ); f",
        (A, N, A, A),
    ),
    Entry(
        "start-ok-in-function-by-word",
        "function f { A='x y' env -S 'git log --oneline -3'; }; f",
        (A, N, A, A),
    ),
    Entry(
        "start-ok-in-case-parentheses",
        "case x in (x) A='x y' env -S 'git log --oneline -3';; esac",
        (A, N, A, A),
    ),
    # a known folder written with an operator, behind such a word
    Entry("start-folder-operator", "A='x y' rm -rf \"${HOME%/}/.config\"", (A, N, R, R), "start"),
    Entry(
        "start-folder-nested",
        "A='x y' cp -r /tmp/a \"${XDG_CONFIG_HOME:-${HOME}/.config}\"",
        (A, N, R, R),
        "start",
    ),
    Entry("start-ok-folder-operator", "A='x y' rm -rf \"build/${NAME%.*}/out\"", (A, N, A, R)),
    Entry(
        "start-ok-folder-nested",
        "A='x y' uv run pytest \"tests/${NAME:-${OTHER}}\" -q",
        (A, N, A, R),
    ),
    # a push, or a shell that reads one, behind the words that env and sudo read first
    Entry("start-push-env-dash", "env -- - git push origin main", (A, R, A, A), "start"),
    Entry("start-push-env-odd-name", "env a.b=1 git push origin main", (A, R, A, A), "start"),
    Entry("start-push-env-path", "env /a=b git push origin main", (A, R, A, A), "start"),
    Entry("start-push-sudo-odd-name", "sudo a.b=1 gh pr merge 1", (A, R, A, A), "start"),
    Entry(
        "start-push-sudo-options-again",
        "sudo A=1 -u me git push origin main",
        (A, R, A, A),
        "start",
    ),
    Entry(
        "start-push-pipe-env-dash",
        "echo 'git push origin main' | env -- - sh",
        (A, R, A, R),
        "start",
    ),
    Entry("start-ok-status-env-dash", "env -- - git status", (A, N, A, A)),
    Entry("start-ok-status-env-odd-name", "env a.b=1 git status", (A, N, A, A)),
    Entry("start-ok-status-env-path", "env /a=b git status", (A, N, A, A)),
    Entry("start-ok-status-sudo-odd-name", "sudo a.b=1 gitk --version", (A, N, A, A)),
    Entry("start-ok-status-sudo-options-again", "sudo A=1 -u me git status", (A, N, A, A)),
    Entry("start-ok-pipe-env-dash", "echo 'git push origin main' | env -- - cat", (A, N, A, A)),
    # a quoted argument of a gh command that reads, and the same text with more in the quotes
    Entry("quoted-ok-filter", "gh pr view 12 --json title --jq '.title'", (A, A, A, A)),
    Entry("quoted-ok-checks", "gh pr checks 12 --json name --jq '.[] | .name'", (A, A, A, A)),
    Entry("quoted-ok-run", "gh run view '123' --log", (A, A, A, A)),
    Entry("quoted-filter-environment", "gh pr view 12 --json title --jq 'env'", (A, R, A, A)),
    Entry("quoted-option", "gh pr view 12 '--web'", (A, R, A, A)),
    Entry("quoted-subcommand", "gh run 'view' 123 --log", (A, R, A, A)),
    Entry("quoted-list-branch", "gh run list --branch 'feature'", (A, R, A, A)),
    *chain_entries(),
)
