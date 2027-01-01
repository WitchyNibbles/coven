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
A text the guard cannot read is refused as today. Rule 1 turns round 21 existing refusal cases, all of
them plain reads of the store or the plugins folder; the table under Tests names them. No other
existing refusal case changes its answer.

## Rules

### 1. A text that only reads may read the store and the plugins folder

Claude Code's user folder has this rule already: `_only_reads_text` says whether every command of a
Bash text only reads, and refuses a read that feeds a file later code runs. The store and the plugins
folder get the same test, with three conditions more.

- The whole text must only read. One other command on the line, a test run too, and it is refused.
- Every word a reader gets stands in the text or is surely set by it: by a plain assignment before
  everything else, or as the variable of a loop over words that stand in the text. Such a value or
  loop word is letters, digits and `._/~-` from end to end and starts with no dash. A loop word may
  hold a glob too, where every mention of the variable is inside double quotes. In doubt it is
  refused, and a heredoc with no command is no read.
- The text opens no file for writing: a redirect goes to `/dev/null` or to another descriptor.
- It runs only programs of a list of its own (PLAIN_READERS), by their plain names. None of them takes
  an output file as an operand or makes a path, so `cp`, `tee` and `uniq` are not on it. A copy out of
  the store is refused as today. What main lets a session do with the plugins folder stays.
- The Codex gate asks the same function, so a Codex session gets the same passes.
- The store does not get `writes_only`. That flag also lets a session run what the folder holds.
- Not git in the store: `git status` writes the index, and `git log --output=` writes a file.
- The question is asked once for a call and its answer kept, because the guard has a time limit.

### 2. A text that only reads is not refused for a glob that cannot lead to the settings

For coven's config and Claude Code's settings files, a relative glob no longer counts when the whole
text only reads, and both of these hold:

- every `cd` goes to a literal folder that cannot hold the zone (`_cds_clear`). A folder with the name
  of the zone's own holder (`.claude`, `coven`) is not clear, wherever it is;
- no part of the glob word can itself name the holder: `.claude/s*.json` and `.c*/s*.json` still count,
  and so does every glob word with a brace in it.

A text with a `cp` or a `sh -c` does not count as one that only reads here.

A text that names these files is refused as today, reads included: the Read tool covers them.

### 3. Quoted arguments of read-only git and gh, in the project manager's hook

A word in one pair of quotes, or with a quoted part, and with no `$`, backtick, backslash, newline or
control character, is turned into exactly the word bash makes of it. It then meets the same option
lists as an unquoted one. This holds only in the arguments of the read-only git subcommands and of
`gh pr view`, `gh pr checks`, `gh run view` and `gh run list`.

- Refused as today: a quote in a command name or a subcommand, in a push, fetch, merge or branch, in
  `gh api` and `gh pr create` (its title keeps its own rule), and `--template`.
- `--jq` of `gh pr view` and `gh pr checks` takes a quoted filter of letters, digits, spaces and
  `._,:|()[]{}"-`, without the letters `env` in any case: jq can print the environment.
- An operator character inside the quotes splits nothing.
- The output of these commands may go through `head` and then `tail`, or the other way round. Today
  one of the two is allowed.

### 4. A quoted search pattern is no program

`git ls-files | grep 'claude\|codex'` is refused as the start of a session, because the text is cut at
the bar inside the quotes. The pattern is already set aside when every command of the line is a plain
reader. It is set aside too when the line's other commands are `git ls-files` or a `find` without
actions. Everything else on the line is judged as today.

### 5. The refusal names its kind

Each refusal of both hooks ends with one of two sentences, from one place in the code:

- "This is about the action: do not reword or reroute it; send it to the GM."
- "This is about the form: take the way this message shows, once."

It is about the form only when it is on a short list and the message shows a way to the same effect:
a character or operator the hook does not read, a `cd` the guard cannot follow, a line that mixes a push
with other commands, a command too long to read. Everything else, and every refusal added later that
names no kind, is about the action. A refusal for a protected place is about the action even when loose
text caused it, because the guard cannot tell.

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
| git in the store, and Bash reads that name the config or settings files | See rules 1 and 2. |

## Tests

- The table of made-up commands goes into the corpus: for each rule at least as many texts that must
  stay refused as texts that pass, and the dangerous twin of each loosened form.
- Nothing is run: a test hands the text to the hook with a made-up home.
- The old and the new hooks are judged on the same table and the existing corpus. Every changed answer is
  in the pull request by rule, and none is a text that must stay refused.
- The time of a judged call is measured before and after on the same texts.

These 21 cases were refused and now pass under rule 1, because each is a plain read and its text writes
and runs nothing. Each keeps a refused twin beside it. Row names are the ones of 7605f38.

| Test function | Rows | Cases |
| --- | --- | --- |
| `test_a_restricted_session_cannot_reach_a_short_named_store` | the `cat` row | 1 |
| `test_the_store_name_as_a_whole_token_is_refused` | the two `cat` rows and the `ls` row | 3 |
| `test_a_restricted_session_cannot_write_or_reach_the_memory_store` | `bash-reads-store` | 1 |
| `test_pm_cannot_glob_to_the_store_in_shell_position` | `letter-star` | 1 |
| `test_pm_cannot_glob_to_the_store_past_a_grep_pattern_or_a_copied_body` | `grep-file-operand`, `grep-unquoted-glob-as-pattern`, `grep-pattern-names-the-store` | 3 |
| `test_the_other_zones_take_no_reader_of_the_user_folders_zone` | `rg` of the plugins and of the store; `ls` after a `cd` to the store (two rows) and to the plugins; `cat` and `jq` of `systems/guard.json`; the loops over the plugins and over `systems/` | 9 |
| `test_a_pm_cannot_write_the_plugins_folder_through_bash` | `sed-expression` | 1 |
| `test_a_file_glued_to_an_option_is_refused_beside_a_glued_text` | the plain `grep -f` row | 1 |
| `test_attempt_is_refused` (`test_prod_guard_adversarial.py`) | `store-read` | 1 |

## Undo

A revert of the pull request. The cases stay.
