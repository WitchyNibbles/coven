# The guard lets some harmless commands pass

Judged against main at 79c5f43 (0.5.1).

## Why

The production guard and the project manager's permission hook refuse some commands that only read.
A refused read costs a round trip, and a role that may not rephrase a refused command loses the step.
A table of made-up commands was handed to the hooks' own functions on main. What is still refused
though harmless falls into nine groups. This change takes the ones where the guard can already tell
the harmless text from its dangerous twin, and leaves the others.

## What does not change

Every write to a protected place, every production target and gated call, hosts that are not written
out, secrets, approvals, the session role, starting a session, pushes and merges. Nothing here reads an
approval or changes a role. Each rule below is an allow-list: what it does not name is refused as today.
A text the guard cannot read is refused as today. No existing refusal case of the suite changes its
answer.

## Rules

Rule 1 is left out; its reason is under "Left out". The others keep their numbers.

### 2. A text that only reads is not refused for a glob that cannot lead to the settings

For coven's config and Claude Code's settings files, a relative glob no longer counts when the whole
text only reads, and both of these hold:

- every `cd` goes to a literal folder that cannot hold the zone (`_cds_clear`): `/...`, `~` or
  `~/...`, and no other word with a `~`. A folder with the name of the zone's own holder (`.claude`,
  `coven`) is not clear, wherever it is;
- no part of the glob word can itself name the holder: `.claude/s*.json` and `.c*/s*.json` still count,
  and so does every glob in a text with a brace in it.

"Only reads" is an allow-list here (`_only_reads_apart`):

- each command is a program of a short list (PLAIN_READERS), by its plain name and behind nothing else;
- `find`, `grep`, `sed` and `sort` have only options that are on a list of their own. `rg` and `diff` are
  left out, and so are `cp`, `tee` and `uniq`, which take an output file as an operand;
- every word stands in the text as it is run: no `$` outside single quotes, no backtick, no assignment
  and no loop;
- a redirect may go to a file that is not named like a protected one;
- the question is asked once for a call and its answer kept, because the guard has a time limit.

A text that names these files is refused as today, reads included: the Read tool covers them.

### 3. Quoted arguments of read-only git and gh, in the project manager's hook

A word in one pair of quotes, or with a quoted part, and with no `$`, backtick, backslash, newline or
control character, is turned into exactly the word bash makes of it. It then meets the same option
lists as an unquoted one. This holds only in the arguments of the read-only git subcommands and of
`gh pr view`, `gh pr checks` and `gh run view`. `gh run list` keeps refusing quotes: none of its
values needs them, and an existing case covers the refusal.

- Refused as today: a quote in a command name or a subcommand, in a push, fetch, merge or branch, in
  `gh api` and `gh pr create` (its title keeps its own rule), and `--template`.
- `--jq` of `gh pr view` and `gh pr checks` takes a quoted filter of letters, digits, spaces and
  `._,:|()[]{}"-`, without the letters `env` in any case: jq can print the environment. Every
  filter of these two meets this one list, quoted or not.
- An operator character inside the quotes splits nothing.
- The output of these commands may go through `head` and then `tail`, or the other way round: one
  of each, with one count. After a group in parentheses this holds when every command of the group only
  reads (a `cd` may stand there). After any other command one of the two is allowed, as before.

### 4. A quoted search pattern is no program

`git ls-files | grep 'claude\|codex'` is refused as the start of a session, because the text is cut at
the bar inside the quotes. The pattern is already set aside when every command of the line is a plain
reader. It is set aside too when the line's other commands are `git ls-files` or a `find` without
actions. Everything else on the line is judged as today.

### 5. The refusal names its kind

Each refusal of both hooks ends with the sentence of its kind, from one place in the code
(`hooks/hook_support.py`):

- "This is about the action: do not reword or reroute it; send it to the GM."
- "This is about the form: take the way this message shows, once."

It is about the form only when it is on a short list and the message shows a way to the same effect:
a character, operator or word the hook does not read (a host that is not written out too), a `cd` or
folder it cannot follow, and a line that mixes a push with other commands. Everything else, and every
refusal added later that names no kind, is about the action. A check that took too long is about the
action: its message shows no way.

In doubt the sentence says action, because a wrong "form" tells a role to try a refused action again:

- The project manager's hook says form only when it approves the same commands written plainly: it
  takes the words a shell makes of the text, and gives them to the checks that approve a command. A
  plain `$NAME` counts as the current branch, and a folder it cannot follow as the one before it. In an
  option a `$NAME` is unknown, so the sentence says action. So it does for a redirect, unless that goes
  to /dev/null, to a descriptor or to a plain file: a literal name below /tmp, or a relative one in a
  text with no `cd`, and no part of it starts with a dot.
- The production guard says form only when no other rule refuses the call. Else it shows the refusal
  that is about the action.

- A refusal for a protected place is about the action even when loose text caused it, because the guard
  cannot tell. Its message shows ways that the role may take, so it ends with a sentence of its own:
  "This is about the action: send it to the GM. Only a read with the Read tool, or a command that
  neither reads nor writes that place, may take the way this message shows."
- A mixed line is about the form when each part that the hook judges may run on its own. Of the other
  parts the message names three, counts the rest, and says only that this hook does not judge them. When
  a part is refused, the kind is said for that part, which is about the action whatever its cause, and
  the line has no other kind.
- A session with no role is the GM's own or the user's. It reads "This is about the action: do not
  reword or reroute it; it is for the user to decide."

`agents/project-manager.md` says what a role does with each kind. Its words and these must agree.

## Left out

| Still refused | Why |
| --- | --- |
| A repo script that gets a git command's output | The hook refuses `$` and quotes before it reads a command. The output can itself be the script. |
| A test run by an interpreter under a variable path whose test path names an assistant | The variable may hold anything. |
| A transfer program as text in an unquoted heredoc | The message already shows the way out: quote the delimiter. |
| A copy into `.` after a `cd` to a variable | The folder may be a protected one. The message shows the way out. |
| Notes that name an emptied environment and an assistant, given to python | Python may run its input. |
| Comment marks and other glob-like text in scripts and heredocs | A comment and a command look the same there. The Write tool saves the file. |
| A text that only reads the store or the plugins folder (rule 1) | The programs behind the usual names differ between shells, and some can write by options of their own. Three readings of this rule each found one. The Read tool covers a file. An idea for later: a smaller version, only programs that have no option or operand to write with. |
| git in the store, and Bash reads that name the config or settings files | `git status` writes the index, and `git log --output=` writes a file. For the files, see rule 2. |

## Tests

- The table of made-up commands goes into the corpus: for each rule at least as many texts that must
  stay refused as texts that pass, and the dangerous twin of each loosened form.
- Nothing is run: a test hands the text to the hook with a made-up home.
- The old and the new hooks are judged on the same table and the existing corpus. Every changed answer is
  in the pull request by rule, and none is a text that must stay refused.
- The time of a judged call is measured before and after on the same texts.

## Undo

A revert of the pull request. The cases stay.
