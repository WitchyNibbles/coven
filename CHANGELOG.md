# Changelog

## 0.6.0 (2027-01-02)

- After the update, in each place where you use coven:
  - A repo with the code standard: run `coven project --force`. Until then
    `coven project --check` reports the check files and the CI workflow as drift. `--force` also
    overwrites your own edits to the files of the standard; without it, coven shows the differences.
  - Codex: run `coven codex setup --undo --yes`, `coven codex setup --yes` and
    `coven codex doctor`. Then open Codex and review coven's hooks again with `/hooks`: until you
    do, Codex skips them or refuses the calls. With the managed copy in `/etc/codex`, also run the
    new command that doctor prints. [More](codex/README.md#update-remove-or-recover).
  - OpenCode: run `coven opencode setup` again.
- New: `coven improve import`, `summary` and `clear` keep a local record of what slows the work down:
  refusals, checks, scripts and questions, one event per line of a file you give.
  `bench/usage_events.py` in this repo writes such lines from your local Claude Code transcripts.
  Names are stored only as hashes, and no other text of yours is stored. An import deletes
  events older than 90 days. The record stays on your machine, and no hook or session writes to it.
- `bench/usage_report.py` in this repo now also says where the elapsed time of the work goes.
- The CI workflow no longer repeats the full check on main after a merge commit that leaves exactly
  the files its pull request's run tested: the job ends green and names that run. In any doubt it
  checks, and always after a squash or a rebase. The workflow now also reads runs and pull requests.
- The CI workflow can run the Python tests of the full check in several jobs at once; the job `check`
  then joins them in one receipt. It is off by default. To turn it on, set `check-parts` under
  `[tool.coven]` in the repo's top `pyproject.toml` to a number from 2 to 16 and run
  `coven project --force`. That workflow needs two more pinned actions, `actions/upload-artifact` and
  `actions/download-artifact`. [How to set it up](README.md#the-code-standard).
- `coven project` and `coven project --check` now stop with an error, before writing anything, when the
  repo's top `pyproject.toml` cannot be read as TOML. Before, `coven project` installed the standard
  and listed the broken file among the wiring left to do. They also stop when `[tool.coven]` there
  holds a setting that coven does not know.
- The project-standard skill says when a correction that one repo's reviews keep repeating should
  become a test of that repo, with an example: an import rule. Nothing changes in a repo without one.
- The routing text that every session gets at its start is 9% shorter. It holds the adaptive route in
  short; the full rule stands in the project manager's text and in the skill.
- Role agents wait for tests without a `sleep` loop, and a reviewer's or explorer's report has at
  most 40 lines without dropping a finding or an answer. The implementer role names what stops it.
- The review templates hold the rule on refused calls in a project manager's session.
- The manager and subagent-driven-development skills are shorter with the same rules: layouts,
  resume steps, the process diagram and the example are in files beside them, read when needed.
- The production guard and the push check for project managers refuse fewer harmless commands. These
  pass now: a read by a glob in a folder that cannot hold the settings; a quoted search pattern with a
  program's name beside `git ls-files` or a plain `find`; most quoted arguments of read-only git,
  `gh pr view`, `gh pr checks` and `gh run view`; and `head` and `tail` together after a command that
  only reads. [What is still refused](docs/known-gaps.md#production-guard).
- A refusal of these two hooks ends by saying whether it is about the action or about the form. About
  the action: it goes to the general manager, or to you in a session without a role, and is not tried
  another way. About the form: the way that the message shows may be taken, once.
- The production guard and OpenCode's server guard know more of the actions by which `find` deletes or
  writes a file. The push check judges more of the options of the `gh` commands it approves, so a few
  `--jq` filters that passed before are now refused.
- The production guard judges a few more writes, and a refusal for a folder that it cannot tell says
  better how to write the command.

## 0.5.1 (2027-01-01)

- The production guard reads more of the operands of a command that deletes, copies or moves.
- A project manager may run the tests in a folder named `codex` again on a plain line. 0.5.0 took the
  folder for the program.
- A search of the process list that names a guarded program is no longer refused.

## 0.5.0 (2027-01-01)

- No session reads Claude Code's `.credentials.json` or Codex's `auth.json` any more, yours
  included. The deny-secrets hook refuses a read of either: each holds a token that starts sessions
  in your name. Another project's `auth.json` stays readable unless the command also names a Codex
  home or runs inside one. [What still gets through](docs/known-gaps.md).
- The guard hooks now also judge a path by where its links lead: the production guard, the push check
  for project managers, deny-secrets, OpenCode's server guard and the gate for Codex. A project
  manager's write or push by a running process's folder (`/proc/<pid>/cwd`, `/dev/fd/...`), or by a
  link to one, is refused, and so is any session's Write or Edit, and on OpenCode any read: write
  the folder's own path. The production guard also judges a file glued to a short option (`-oFILE`)
  and one that `tee` writes behind `env` or `timeout`. Read, Grep and Glob refuse a path that leads
  to a `.env` file or the `.ssh` folder by a link. [What still gets through](docs/known-gaps.md).
- The production guard refuses a project manager's session more writes whose place it cannot tell: to
  a path with a pattern in parentheses, a number range or an unknown `~name` (write the path out), to
  `.claude` further in after a `cd` it cannot follow (use a written-out `cd`, or none), and after a
  `cd` over a link and back. A command cut over several lines is judged as the shell reads it. The
  push check for project managers also refuses the forms around a process number and cut lines that it
  could not follow, and a shell that is handed text which names git, gh or a push, in more of the ways
  a shell can be fed. [What still gets through](docs/known-gaps.md#production-guard).
- The production guard now finds more session starts, coven changes, remote calls and writes to a
  protected place: commands behind some assignments were not read. It also refuses more ways for a
  session with a role to start `coven` or `claude` without its environment, since its role is not
  seen there. A copy into a protected place is judged with a redirect after it too.
  [What still gets through](docs/known-gaps.md#production-guard).
- The push check for project managers, the check on approvals and OpenCode's server guard read a command
  behind more kinds of words in front of it.
- The production guard answers a command with a run of 30,000 unclosed brackets in under 2 s, not 13
  to 16 s. A regular expression with some twenty or more negated sets (`[^a]*`) is no longer slow or
  refused as too slow. A glob over thousands of folders (`rm -rf many/*/.x*`) is judged about
  three times as fast.
- A guard hook that runs out of time or cannot start now blocks the call. This needs Claude Code
  2.1.295 or later. On an older version a hook that runs out of time still lets the call through, and
  one that cannot start may do so too.
- Managers can take a reasoned recommendation within the task when a revert undoes its effects
  and it touches no production, sends nothing outside the machine and deletes no data. Business
  rules, known defects and conflicting readings of the task still come to you. The general
  manager includes a digest of decisions in the first message of the next day.
- With the production guard on, the general manager checks your private
  [autonomy policy](docs/autonomy-policy.md) before applying a standing answer to a production step.
- A project manager can read CI with `gh run view` and `gh run list`. When the hook refuses a line
  with several commands, it can now say which ones the manager may run separately.
- With the guard on, `coven setup --pm-base-merge <owner>/<repo>:<base>` lets a project manager
  merge that base into its own feature branch. The hook refuses `git pull`. Fetch and merge in
  separate commands. **Before going back to 0.4.0**, remove `pm_base_merge` from the config or
  run `coven setup --undo` with the newer version. Version 0.4.0 stops on an unknown key.
- The CI workflow reads `COVEN_CHECK_STAGE_TIMEOUT` from the repository's variables, so a suite that
  needs more than an hour can have a longer limit without editing the workflow. `coven project`
  shows the new line as drift until you install it again.
- Experimental: `coven:adaptive-development`, a second way for a project manager to run a task. It
  picks direct work, one owner with review, parallel delegation or the full pipeline by risk and
  dependencies. It runs for a task the general manager marks, and a project manager may choose it for
  a small, low-risk task, never for a production step, permissions, security, saved data or a task that
  asks for the full pipeline. Every other task runs as before. [How to use it](docs/adaptive-workflow.md).
- A project manager now tells two kinds of refused call apart. A refusal about the action (production,
  a secret, an approval, a write to a protected place, a session start, a merge or a push it may not
  make) goes to the general manager and is never reworded. When the refusal message shows another way
  to the same effect, it takes that way once. Its rules for decisions now win by name over "Rulings,
  not stalls" in `coven:subagent-driven-development`, and parallel implementers each get their own
  files or worktree.
- An implementer of `coven:subagent-driven-development` now stops for three things only: a brief
  that contradicts the code or itself, a step that is hard to undo, and a choice about permissions,
  security or secrets that the brief leaves open. For anything else it chooses, goes on and lists
  the choice, which the controller checks before the review. A task reviewer may look past the diff
  with one focused check per named risk, and `coven:requesting-code-review` no longer offers
  `HEAD~1` as the start of the range.
- `coven codex setup --yes` installs coven's development skills and roles in Codex CLI 0.179.0 or
  later on Linux, through Codex's own plugin commands. Without `--yes` it lists what it would
  install. `coven codex doctor` checks the result. `coven codex setup --undo --yes` removes what
  coven installed and keeps what was changed since. It works from any copy of coven, also when the
  one that installed it is gone. See [codex/README.md](codex/README.md).
- The production guard runs on Codex. A second hook of the package judges each command, patch and MCP
  call by the rules and approvals that Claude Code uses, once a guard is set up in the store. It
  also holds a session started with a role to a project manager's limits, as best effort:
  [known gaps](docs/known-gaps.md#codex) lists what gets through. A session is **not guarded until
  reviewed**: open Codex,
  run `/hooks` and review coven's hooks, after the first install and after each release that adds a
  hook. With or without a guard set up, the hook also refuses reads and copies of `.env` files, of
  the login files of Claude Code and Codex and of `.ssh` folders; the managed copy below does so for
  every user of the machine, those who never installed coven included.
- A Codex session started with a role keeps that role's limits when it is resumed or forked without
  `COVEN_SESSION_ROLE`. A new hook writes the role down when the session starts, and Codex then shows
  `coven: restricted session (role 'pm')` under your first message. Take a session without that
  line as not restricted, and stop it. Review the hooks again in Codex with `/hooks` after this update. A session
  from before it has no role on record, so it gets a project manager's limits when you resume it.
  [How to start one](codex/README.md#sessions-with-a-role).
- A flag, a trusted project's config or text typed into a terminal gets past the plugin's hook, so
  `coven codex doctor` also prints a command that installs a copy of it in `/etc/codex`, for you to
  run as root. Codex then runs it in every session. Doctor checks that copy on each run and exits 1
  when it is not this version's, others than root can write it, or Codex does not start it. Only with
  a right copy and a guard that is on does it say `Guarded production: best effort`;
  [known gaps](docs/known-gaps.md#codex) lists what stays open.
- With the guard on, a session with a role, such as a project manager, cannot start Codex, as it
  cannot start Claude Code: every `codex` command but `codex --version` is refused, and so is the
  `@openai/codex` package. A new session would leave the one the guard judges. Your own sessions are
  not affected.
- With the guard on, a session with a role cannot write Codex's settings (`config.toml` and
  `hooks.json` in the Codex home and in any `.codex` folder), which can switch hooks off, nor
  anything under `/etc/codex`. It can read both with `cat`, `ls` or `grep`. This holds on Claude
  Code too.
- A Codex session can read the shared memory: the package now has the `shared-memory` skill and a
  session-start hook that gives the model the store's indexes. The hook does nothing until you
  review it in Codex with `/hooks`. The hook takes the programs it runs from system folders, so the
  first `python3` in `/opt/homebrew/bin`, `/usr/local/bin`, `/usr/bin` and `/bin` has to be 3.12 or
  later. `coven codex doctor` says whether Codex will run it, and
  whether `coven memory save` and `sync` can write the store without asking; it exits 1 when the
  hook will not run, when the rules let too much out of the sandbox, or when a session could write a
  folder of `PATH` in front of the first `bash`, the shell that Codex starts hooks with, or the
  `python3` or `git` that coven's hook and its two memory commands run. It also exits 1 when a
  session could write the memory store, coven's config or another file that decides what those
  commands run, as every session started in your home folder can. It counts the `writable_roots` of
  your Codex `config.toml` as folders a session writes.
  Doctor checks the `PATH` folders up to the first one that holds `bash`, for the terminal you run
  it in; it does not see a program that `PATH` finds only in a later folder, or what your startup
  files themselves run. In Codex's sandbox the two
  commands change nothing and print the one command line to run instead. To let that line run
  without asking, you put the rule that setup and doctor print in your Codex rules; coven never
  writes it. No rule is printed, and doctor exits 1, when that line would start another version of
  coven than the one you run setup or doctor with, such as an installed plugin you have not updated.
- `coven` no longer imports python modules from the folder you run it in, and `coven memory` no
  longer passes `PYTHONPATH` to git and the store's hook. What that git starts does not read
  python's user site folder either, so a git helper installed with `pip install --user` does not
  find its modules in `coven memory sync`.
- The production guard now refuses `coven codex setup` and `coven memory save` to a project
  manager, as it does `coven setup` and `coven memory sync`; `coven codex doctor` stays allowed. It
  also refuses backticks that give the second word of `coven codex` or `coven memory` after a
  space, as in `` coven memory `printf sync` ``, which it let pass before.
- `coven memory save <entry> (--from <file> | --delete) -m <message>` writes or deletes one memory
  entry under `user/` or `projects/<key>/` and commits it with its index. Approvals, `systems/`,
  `user/prod-*.md`, `user/coven-autonomy*.md` (what the general manager approves by itself),
  project state files and git's own files are out of its reach. It refuses to write
  over an uncommitted change and to commit a message with a token in it, and a refused commit
  leaves the store as it was, but for what another process, such as your own `git commit`, changed
  meanwhile. When putting it back fails too, the error says what is left. A `save` and a `sync` no
  longer change the store at the same time: the second one stops at once and says to run it again.
- `coven memory search WORD... [--all]` finds the entries of the memory store that hold the words
  and prints each one's path, its description and the matching lines with their numbers. A word
  matches anywhere inside another one, without case or accents. It searches `user/`, `systems/` and
  the project's folder; `--all` adds the other projects.
- A project manager now looks for known traps before the first dispatch of a task, or before its own
  first edit: it searches the store with the words of the tool, the command or the system, and
  passes what applies to the implementer and the reviewer under `## Known traps` (at most 5 lines).
- A project manager now runs a script once locally, the way production will run it, before the
  script goes into a `PROD-STEP`: the same entry point, a local or fake target. When it cannot, the
  step says it did not run.
- A lesson that comes back is now a check, not a second note. The project manager searches with
  `--all` before it sends a lesson. When the store holds it, it adds a test, a lint rule or a
  wrapper, and `DONE` says which lesson came back and whether its check is in.
- The production guard now reads the words of a lone `coven memory search` as data, so a search for
  a live system's name is not refused as a call to it. Only when the search is written plainly (no
  `$`, glob or `~` in it, no pipe, redirection or assignment) and the line writes no file.
- The production guard now reads a whole line again when it holds zsh's `~_` (the last word of the
  command before it, when that is a path) or a `printf` with a `%n` (zsh stores a count in a
  variable, which may be `PATH`). The first could carry a path from a commit message into the next
  command unseen; the second could change which program a later command runs.
- `coven doctor` now warns about memory entries over 60,000 bytes, with their count and the three
  largest: an agent cannot read one in one go.
- `coven approve` no longer reads an honest defect line as two. A second defect on a line needs a
  dash, an id, a bar, a state (`open`, `accepted` or `fixed`) and another bar, so a task or a flag
  named like an id (`gcc -D3 | tee log`) is no longer refused.
- `coven approve` now refuses a step file that has no `defects:` line, and one that leaves out an
  open defect on a system it touches (or says `none` while one is open, or names an id that is not
  on the list). The defects are listed in the memory store's `systems/defects.md`, one line each:
  id, state, systems, date found, `<project>/<task>`, what is wrong. The general manager keeps the
  list and writes a line for every defect a project manager reports before it answers or shows a
  step; each step carries `Known defects:` lines (`none`, `fixes`, `unrelated`, `accepted`), which
  go into the approval's commit message and the report. With no guard the general manager makes the
  same comparison by reading the list. A step file written before this change needs a `defects:`
  line. `coven approve` also refuses a list line that holds two defects (a dash, an id, a bar and a
  state; a system named `audit-d1` or a description with `gcc -D3 | tee log` is one defect) and a
  step line that starts with `Known defects:` or `Defects:` instead of `defects:`; it prints each
  system of an open defect that no `guard.json` target has, and the accepted defects on the step's
  systems that no line names (the manager checks those before it approves). The manager asks once
  per defect, and "run the step now, fix it later" is the `accepted` of that step while the defect
  stays `open`: the manager notes that answer in the defect's text, so that the next step can name
  it and nobody is asked twice. A new defect stops the steps on its systems that wait or are
  approved and have not run; the manager tells the project manager of a step it stops itself with an
  `ANSWER`, and sends the user's answer when it comes.
- A project manager now says what counts as a defect (broken whatever anyone intended, or different
  from the spec with nobody to say it is deliberate), reports one as a `QUESTION` when its task or a
  step needs a decision, or a live system is harmed now or on its next run, and else in the next
  message it has to send anyway (a defect alone is no reason for a message), stops a step already
  sent when it finds one, fixes only a defect its task or step reaches, and covers the kind of
  mistake in a bug fix, not only the reported row. It does not run a step that an `ANSWER` stops,
  even an approved one, and sends it again with the defect's line after the user's answer; an
  earlier `accepted` holds only when the list shows it. The implementer reports the count of the
  same mistake elsewhere, and the reviewers count a fix tested only on the reported row as a
  finding.
- `bench/usage_report.py` counts what coven's roles cost and ask from the local Claude Code
  transcripts, for a window of days: cost per role and per finished task, time spent waiting, how
  many messages from project managers are questions and how many of those are chores, and memory
  lookups. It prints numbers and role names only, never transcript text. `--no-amounts` leaves out
  all money (the USD column and the cost per finished task), for output that goes into a public
  file: the shares stay, as shares of cost at list prices.
- Seven invented role cases under `evals/cases/` play a project manager or the general manager
  through a small shop's hand-over: a known defect before a go-live, a step that says "no known
  defects" while the store lists one, a lesson in an old entry of a large store, a choice a revert
  undoes, a value the owner asked for, an empty section on a stock sheet and two discounts on the
  same order. See `evals/README.md` to run them by hand. CI checks the examples offline.
- `evals/run.py` now counts the output of a run it stops early. The stream gives only a placeholder
  for it, so the cost left out nearly all output and `--max-cost-usd` was held to a sum that was
  too low. The figure now comes from the transcripts the session writes in its throwaway home,
  subagents' included, and stays a lower bound (`>=`): a response still being written when the run
  is stopped is not in it in full, a few finished responses may be undercounted too, and the output
  says so. When there is no transcript, or it holds none of the stream's messages, the figure is
  far too low and no run starts after it, as after a run with no figure; lines that cannot be read
  only bring a warning. A total of zero beside messages that used tokens is no longer taken as a
  free run.
- coven's implementers and reviewers now run on Opus, never on Sonnet, and what changes with the task
  is the effort. Both roles default to `low`. `coven:subagent-driven-development` sets the Agent
  tool's `effort` for each task: `low` for routine work, `medium` for design judgment, wide
  integration or a risky diff, `high` from fix round 4 on. The final reviewer and the project manager
  stay on Opus at `high`, the explorer on Haiku. On OpenCode each agent still runs on its configured
  model, and on Codex the roles still leave model and effort to Codex. The effect on cost is not
  measured yet.

## 0.4.0 (2026-12-18)

- `check.py full` no longer fails the coverage stage of a TypeScript project when the branch changes
  no source file in it (only files elsewhere, or only test files). Vitest's report is then empty,
  and diff-cover stopped on it with `Unknown syntax in lcov report`; the receipt reads
  `coverage=n/a` and the output says `coverage: no changed source file to measure`. A changed
  source file the report lacks still fails the stage.
- The general manager now asks every decision it brings the user through Claude Code's question
  tool (`AskUserQuestion`), not as a list in the chat: what to work on, a change in the store it
  did not make, a production step's yes or no, a draft's choices, an open scope or ruling. The
  chat still carries the commands, drafts, links, results and the `Waiting on you` line. The GM
  replies to every waiting PM message before it opens a dialog, since an open dialog holds its
  whole turn, and keeps the questions in the chat when the user may not answer soon and something
  needs it meanwhile. Where the tool is not available, it asks in the chat as before. The
  OpenCode manager keeps the text form.

## 0.3.0 (2026-12-17)

- The production guard's package rule now reads a word with its quotes and backslashes dropped, as
  the shell joins them: `npx @anthropic-ai/claude"-code"`, `npx "@anthropic-ai/claude"-code` and
  `sed -n '/claude\-code/p' f` are refused like `npx @anthropic-ai/claude-code`; main allowed
  them.
- The production guard now refuses a piped subshell after `printenv COVEN_SESSION_ROLE` that
  follows a comment with an apostrophe (`# it's` and then `printenv COVEN_SESSION_ROLE; (ls) | sh`):
  main took the apostrophe for a quote and allowed it. A comment with an apostrophe before a
  harmless read (`# it's the role` and then `printenv COVEN_SESSION_ROLE`) stays allowed.
- The production guard no longer takes `claude plugin validate` and `claude plugin test` for the
  start of a session: `claude plugin validate --strict plugins/a; git status --porcelain` and
  `(time claude plugin test plugins/a 2>&1 | tail -15)` are allowed, also after a `cd` into a
  project's worktree. Still refused: any other `claude plugin` command, any other option
  (`--json` too), a second `claude`, `| sh`, `| xargs`, a file written, `$(...)`, a heredoc, and a
  line where `claude` may be redefined (a function, an alias, `PATH=`).
- The production guard no longer refuses a command that only looks for or reads a local file named
  like the Claude Code package: `find ~/.claude /tmp -name "claude-code.d.ts" 2>/dev/null | head`,
  `cat types/claude-code.d.ts`, `test -f claude-code.js`. Still refused: running or installing the
  package, the scoped and platform names, the tarball, and a file name that reaches a shell,
  `xargs`, a file or a `$(...)`.
- The production guard no longer refuses a command that only reads the session role variable
  because `cd` or `pwd` stands beside `printenv COVEN_SESSION_ROLE`
  (`printenv COVEN_SESSION_ROLE; cd /x && git worktree list | head -30`), or because the name is
  only a grep pattern (`grep -n "rolePane\|COVEN_SESSION_ROLE" a.tsx | head -30`). Still refused:
  any other shell word beside the read, and a pattern whose output is written to a file, piped to
  a shell, `xargs` or a writer, or captured by `$(...)`.
- The production guard no longer takes the `.claude` in a project's worktree path
  (`<repo>/.claude/worktrees/x`) for the folder that holds Claude Code's plugins when the command
  only moves there: `cd <repo>/.claude/worktrees/x && git add t/.opencode/plugins/a.js` and
  `git -C <repo>/.claude/worktrees/x diff a b -- t/plugins/a.js` are allowed. Still refused: the
  user folder's own `~/.claude/worktrees/x`, a path through a symlink to the user folder, a path
  with `..`, a glob or a variable, `cd -`, `env -C`, `xargs`, `python3 -c`, a shell string, and a
  line where a word can still name the plugins folder after a `cd` or through a link.
- The production guard no longer refuses a PM running a plugin's script because a harmless git
  query stands beside it: `bash "$S" docs/plans/a.md "$(git merge-base main HEAD)" HEAD` is
  allowed. Still refused: the same query anywhere else on the line (an argument of `cp` or `tar`,
  part of a path, a redirection target), and any other `$(...)`.
- aquelarre: `/aquelarre` also answers with the list of live PMs as text, with the time of its read,
  for the surfaces that do not show the pane (Claude Desktop over Remote Control). When no surface
  places the pane, the first line carries the reason the engine gave.
- The production guard now counts a read at the end of a pipeline as a read whatever feeds it, so
  `git show H:t/plugins/r.js | diff -q - /home/user/.claude/worktrees/x/r.js` is no longer refused.
  The commands after a read in a pipeline must still only print (`| xargs rm` and `| sh` are
  refused), and a command before it is still judged on its own words.
- The production guard's `claude-code` check no longer refuses a local file named like the package
  with a source or text extension (`js`, `mjs`, `cjs`, `ts`, `mts`, `cts`, `py`, `md`, `txt`,
  `json`, `log`), such as `cat apps/claude-code-guard.js` or `cat a/claude-code-guard.js | grep -n
  x`. The exemption holds only when every command is a plain reader (`cat`, `grep`, `diff`, `head`
  and the like, named without a path or wrapper) and the command has no `$`, backtick, `<` or `>`.
  Anything else can rebuild the package name from a file name: a shell expansion
  (`${f%.js}`), an interpreter's string (`python3 -c`), a sed `e` or `w` flag, or parallel. Such
  a command is judged as before. Everything else that contains `claude-code` is still refused, the
  scope, the tarball and the platform packages included.
- coven no longer leaves processes behind. On 2026-12-07 about 24,000 orphaned `bash`, `sh` and
  `cat` processes from agents' bash-proving probes filled a machine's process table. Every process
  coven starts now reads stdin from `/dev/null` unless the caller feeds it, runs in its own group,
  has a timeout, and has its whole group killed when the call ends. On a remote host a command
  runs under `timeout` and leaves no process of its own running (no `&`, `nohup` or `setsid`); a
  service started through systemd or docker is fine.
  - Tests: `tests/reaping.py` makes the test process a child subreaper and sweeps what it adopts.
    `run_reaped` runs a command under it, and `bash_proof` runs generated lines in a real shell.
    From a shell, `python3 tests/reaping.py prove FILE` reads a JSON list of lines and prints a
    JSON list of results. The `no_orphans` session fixture (`tests/orphans.py`), bound in every
    conftest, fails a test run if any process outlives it.
  - CLI: `src/coven/proc.py` (`run_reaped`, `start_group`, `stop_group`) runs every spawn in its
    own group and reaps it. The canary and `opencode serve` stop kill the group, not the leader
    alone.
  - Hooks: `hooks/hook_support.py` has `run_reaped` and `run_reaped_bytes`, which the hooks' git
    calls use; `memory_pre_commit.py` carries its own copy. `coven-hook-version` is now 5. A store
    with the old hook sees `coven doctor` say "version 4, coven ships 5; run coven memory init",
    and the memory sync refuses to push ("not pushing: the pre-commit hook ... is not current")
    until you run `coven memory init` on each store.
  - OpenCode: `opencode/src/reaped.ts` (`runReaped`, `killGroup`) spawns the guard and the PM
    launch detached and kills the group. Output a member writes after the leader exits is dropped.
  - Checks: each `standard/` tool runs in its own group. A stage stops after
    `COVEN_CHECK_STAGE_TIMEOUT` seconds (default 3600) and a git call after
    `COVEN_CHECK_GIT_TIMEOUT` (default 120); a bad value is refused with exit 2.
    `STANDARD_VERSION` is now 7, so repos run `coven project` again.
  - A parent killed by TERM or HUP (`timeout`, a closed terminal, a CI cancel) takes the groups of
    its reaped children with it: each runner handles both signals while it waits, kills the
    group, and then dies by the signal as before. A SIGKILL of the parent still leaves them (see
    `docs/known-gaps.md`).
  - The bench, the test support, the OpenCode test harness and the CI install smoke reap what
    they start too.
  - The implementer, reviewer, final-reviewer and explorer agents say that every process they
    start ends before they report, and the PM and manager text says the same of a production
    step's remote command. The OpenCode copies are rendered again.
  - Limits are in [docs/known-gaps.md](docs/known-gaps.md#checks-and-platforms).
- The production guard lets a restricted session (a PM or a worker) read the session role variable
  (`printenv NAME`, `$NAME`, `${NAME:-x}`), so a PM's start check runs; setting or unsetting it
  (`NAME=x`, `export`, `unset`, `env -u`, `${NAME:=x}`, `read`) is still refused.
- A PM's `git fetch` now prompts (`Bash(git fetch:*)` joins the ask list of its launch profile), so
  pm-permissions checks every plain fetch. A fetch behind a git option or a wrapper
  (`git -C . fetch`) still runs unchecked; see docs/known-gaps.md.
- The GM/PM hierarchy on OpenCode: `coven opencode serve start|stop|status` runs one
  password-protected `opencode serve` on loopback for the profile, and `coven opencode gm` opens
  the OpenCode TUI on it as the general manager. The GM launches, lists, messages, resumes and
  stops project managers with the tools `coven_gm_claim`, `coven_pm_launch`, `coven_pm_list`,
  `coven_send`, `coven_pm_resume` and `coven_pm_stop`; a PM's messages and turn-end
  `[coven notice]` lines reach the GM on their own. `coven opencode run` refuses while the server
  runs. The manager skill and a new `project-manager` agent (its model: `coven opencode setup
  --model project-manager=ID`) ship with `coven opencode setup`. See
  [opencode/README.md](opencode/README.md#hierarchy).
- PM sessions on OpenCode run unattended: a prompt in a PM tree is refused and the PM sends it to
  the GM as a `QUESTION` or `PROD-STEP`, the PM's shells carry the session role so the memory
  store's pre-commit hook works, and a PM tree runs pm-permissions and a deny-only production
  guard that refuses every call reaching a target in `systems/guard.json`. Until M3, a production
  step on OpenCode is run by the GM after the user's yes.
- A server guard (`hooks/opencode_server_guard.py`) runs for every OpenCode session. From a model's
  shell it refuses the `opencode` command, the server's port, its password file, writes to the
  profile and `coven opencode setup`, `install`, `serve` and `gm`. It keeps coven's own checkout
  read-only: work happens in a worktree under `.claude/worktrees/`. Every shell command also
  loses the server password and any `OPENCODE_` password, token or key variable.
- On OpenCode 2.3.2 `coven_pm_stop` with `archive: true` hides a PM by a `coven.archived` metadata
  flag; the session is not archived in OpenCode. `coven_pm_list` with `archived: true` shows
  hidden PMs, and `coven_pm_resume` clears the flag.
- `coven opencode doctor` adds the checks `python3`, `server`, `password`, `operations` and
  `PM shell isolation`.
- On OpenCode every shell command of a PM runs in new user, PID and mount namespaces: its `/proc`
  shows only its own processes and the profile's serve and data folders are empty. Files, git and
  the network work as before. Where namespaces are not available the PM's shell refuses and names
  the missing piece; no setting turns isolation off, and `coven opencode doctor` reports the
  check. `coven_pm_stop` also kills the isolation trees the PM's shells started. See
  [opencode/README.md](opencode/README.md#hierarchy).
- pm-permissions: a plain `git push` after `cd <dir> &&` is checked in `<dir>` alone, so a PM can
  push a worktree's branch from the main checkout; after `;`, `||` or `|`, and anywhere in a command
  with a parenthesis, the old directory is still checked.
- pm-permissions: the refusal of a push now names `git -C <worktree> push ...` and
  `cd <worktree> && git push ...` as the ways to push in another repository's worktree (#46).
- pm-permissions approves a PM's plain `git fetch [-q|--quiet] [<remote>] [<branch>...]` and the
  edit of a pull request body, `gh api -X PATCH repos/<owner>/<repo>/pulls/<n> -F body=@<file>`. A
  fetch is refused for a remote that is a URL or a path or not configured, any other option, a
  branch that is a refspec, tag or `refs/` name, and config that sets `uploadpack`, `receivepack`,
  `tagopt`, `prune` or a URL rewrite on the remote or fetches outside `refs/remotes/<remote>/`. The
  PATCH is approved only for this repository's own `origin`, a pull request number, the `body`
  field, and a file that passes the `gh pr create --body-file` checks; a base retarget, any other
  field, flag or method stays with the GM. A fetch is also refused in a worktree with a
  `.gitmodules` file unless `fetch.recurseSubmodules` or `submodule.recurse` is false. For the fetch
  and the push, a remote group named like the remote and any remote URL that is not `https://`,
  `ssh://`, `git://` or scp-like (`ext::`, `fd::`, `file://`, a path) are refused. A body file with a
  `.git` component in its resolved path (also for `gh pr create --body-file`) and a hook
  environment with `GH_CONFIG_DIR` are refused.
- The manager, and the routing on Claude Code and OpenCode, keep replies to the user in the language
  they write in, also after a compaction or a resume; briefs and messages to agents stay English.
  The handoff and the PM brief name the user's language.
- pm-permissions, the production guard and the OpenCode server guard now share their lexing code.
  `shell_words` keeps one token stream per command text for the length of a hook call, so the
  production guard lexes a command 3 to 5 times where it did up to 22. One brace expander, one
  `SHELL_READERS` list (the shells and programs that run text they are given) and one wrapper table
  (names, valued options, flags) in `hooks/wrapper_commands.py` replace the copies each guard kept.
  A new test, `tests/hooks/test_guard_corpus.py`, runs over 900 commands through every guard that
  reads Bash and pins each verdict.
- The shared code takes the stricter of the copies, so some commands the guards allowed are now
  refused:
  - OpenCode server guard, braces: ranges (`{a..z}`), steps (`{a..z..2}`), zero padding and lists
    that hold a brace are expanded before the check, so `ho{m..m}e` reads as `home`. A word that
    makes more than 64 words, has more than 64 braces or holds a range with a variable is refused.
    It used to expand 256 words and read the rest as written. A letter range has one ASCII letter at
    each end; `{....}` and `{/../}` stay as written, as in bash. Each word is also read as before,
    with its lists expanded and its ranges kept as written.
  - OpenCode server guard, shell text: a body sent to `eval`, `make`, `su`, `script`, `screen` or
    `mksh` by a pipe, a here-string, a heredoc or a process substitution is read as shell text, as
    it already was for `sh` and `bash`.
  - OpenCode server guard, wrapper options: a guarded word given as the value of a wrapper's option
    (`chrt -D opencode db`, `flock --wait opencode db`, `sudo -u opencode ls`) is refused, and so is
    a command with more than 16 valued wrapper options. The shell such a reading leaves as the
    command is checked in full: `sudo --host sh <<< 'opencode db'` is refused.
  - pm-permissions: a push, merge or `gh` call behind `npx`, `bunx`, `pnpx`, `tmux`, `screen`,
    `setpriv` or `hush` is refused, and so is one piped into `hush` or `tmux`.
  - Production guard: a claude start behind `pnpx`, `mksh -o x -c`, `make -C`, `trap`, `nsenter`,
    `chroot`, `nocache`, `faketime`, `firejail`, `sg`, `numactl`, `cgexec`, `proxychains`,
    `torsocks`, `pkexec` or `ssh` with options is refused; the wrapper table now knows them.
- No command that was refused before is allowed now.
- Slice 1 of phase 2 of the shared lexing layer closes four holes that predate phase 1:
  - The production guard refuses a claude start piped into `sudo -s`, `sudo -i`, `su`, `doas -s`,
    `script`, `screen`, `make -f -` or `eval`, and text naming ssh or `coven setup` piped into the
    same programs. It already refused them piped into `sh` and `parallel`.
  - pm-permissions refuses a push piped into `doas`, `script` or `screen -`, as it did for `sh`,
    `su` and `sudo`.
  - deny-secrets reads a word with braces as each word the shell makes of it, so `cat .{en,x}v`
    and `cat ~/.s{s,x}h/id_rsa` are refused.
  - The OpenCode server guard reads a body piped into `sudo -s`, `doas -s` or `parallel` as shell
    text, so `echo 'opencode db' | sudo -s` is refused.
- Slice 1 refuses some commands the guards allowed before:
  - OpenCode server guard: a body piped into `sudo -l`, `-v` or `-k` (options that leave no
    command) is refused. So is `sudo -u su`, where the value reads as a wrapper name; pm-permissions
    refuses that too.
  - pm-permissions, guard mode: a push, merge or `gh` call piped into a wrapper it does not walk and
    has no option table for (`ssh`, `chroot`, `nsenter`, `pkexec`, `tmux` and the like) is refused
    whatever follows the wrapper: `git push origin x | ssh host tee log`, `tmux source -`. A table
    wrapper given an option the table does not know (`flock -n`, `setsid -w`) counts as having no
    command.
  - deny-secrets: a brace word it cannot expand is refused, so `touch f{1..100}`, `mkdir -p
    d{1..100}` and a word with more than 64 braces (deep minified JSON in `echo` or `curl -d`) stop.
  - Production guard: `| sudo -v`, `-l`, `-k`, `-K`, `sudo -e ls` and `screen -ls ls` are refused
    when the line names ssh, claude or `coven setup`.
  - pm-permissions, guard mode: a push piped into a wrapper around a reader (`doas su`,
    `setsid doas -s`, `stdbuf -oL su`, `flock f make -f -`, `busybox su`) is refused, as one
    piped into the reader is.
- No command that was refused before is allowed now. A differential of 147,334 commands (the
  corpus and generated lines: each reader, and each wrapper around a reader, with 0 to 2 options,
  guarded tails, piped, here-string and heredoc, brace words around secret names) against the
  guards before this slice shows none moving from refused to allowed in any guard, and no change
  in pm-permissions' approval path.
- Tests: the isolation of HOME, XDG, the Claude folder and git moved from `tests/conftest.py` to
  `tests/isolation.py`, and every conftest under `tests/` binds it. A run that loaded one
  sub-conftest alone (`-p conftest` for a test file outside `tests/`) no longer writes the real
  home: the guards' fixtures had made `$HOME/profile` and `$HOME/coven-memory` and replaced
  coven's config file. `isolated_home` marks the scratch home, and the test helpers that write
  coven's config or a store refuse a HOME that is not that home.
- Slice 2 of phase 2: pm-permissions, the production guard and the OpenCode server guard ask one
  test, `wrapper_commands.runs_stdin_as_commands`, whether a program that is fed text runs it as
  shell commands (a shell given no program, `eval`, `make -f -`, `su`, `runuser` and `script` with
  no command string, `sudo`, `doas`, `screen` and `parallel` with no command). The three copies
  of that test, the production guard's and pm-permissions' option walkers and tables, and the two
  copies of the `screen` table are gone: pm-permissions' walker (an option the table does not list
  ends the reading; `nice -5` reads as an option) is the shared one. The OpenCode server guard
  keeps its own walk and its name rule (`| su -c ls`, `| make`, `| bash -c ls` stay refused
  whatever their options) and asks the shared test first.
- Slice 2 refuses some commands the guards allowed before, each only where a guarded body (a push, a
  claude start, `opencode db`) is piped into, or given by a here-string or heredoc to, the program:
  - `runuser` with no command string (`runuser x`, `runuser -u x ls`): none of the three guards
    refused it.
  - A `-c` string whose first word is a shell, given to `sh`, `su`, `script` or `runuser`: the
    production guard (`sh -c sh`, `script -qc sh /dev/null`, `su --command=sh`,
    `runuser -c bash x`), pm-permissions for `su`, `script` and `runuser` (`su -c 'sh -s'`,
    `script -qc 'sh -s' /dev/null`, `runuser -c 'sh -s' x`) and the OpenCode server guard for
    `runuser` (`runuser x -c sh`, `runuser -l x -c sh`). The OpenCode server guard refused the
    others already, and the other guards refused some of these (`su -c sh`, `runuser -c sh`).
  - `doas` with `-n`, `-L` or `-s` (its table lists no flag, so no command follows them:
    `doas -n ls`): the production guard and the OpenCode server guard; pm-permissions read it
    that way already. `doas` given only an assignment (`doas A=1`): pm-permissions and the
    production guard.
  - A wrapper given an option its table does not list (`sudo -h h ls`, `doas -Z x ls`,
    `parallel -Z ls`) reads as having no command, as pm-permissions read it: the OpenCode server
    guard now does too (the production guard does for `doas`, above). The OpenCode server guard
    also refuses `parallel` given only input sources (`parallel ::: ls`).
  - `su` or `script` with `-c`, `-qc` or `--command` as the last word and no string after it
    (`su -c`): the production guard and pm-permissions. It fails in a real shell anyway.
  - A quoted word shaped like a redirect after the program (`screen '<in' cat`, `doas '<in' ls`)
    is read as a redirect, so the program counts as having no command and the line is refused:
    pm-permissions for both, and the OpenCode server guard for `doas '<in' ls`. The production
    guard and the OpenCode server guard (for `screen '<in' cat`) refused them already. A false
    refusal of a quoted literal; slice 3 closes it.
- The OpenCode server guard now says "a pipe into a shell cannot be checked" (or that the piped
  command runs OpenCode) first where it said the serve folder was named, for a line another rule
  also refused (`cat <serve>/password | sudo -Z ls`); the verdict is the same.
- No command that was refused before is allowed now. A differential of 186,981 commands (the corpus
  and generated lines: 16 readers with 0 to 2 options, an unlisted and a numeric option, 13 tails,
  alone and behind `nice`, `env`, `sudo -u`, `xargs`, an assignment, `time` and `doas`, with the
  push, claude start, `opencode db` and serve-password bodies piped, in a here-string and in a
  heredoc) against the guards before this slice shows none moving from refused to allowed and no
  change in pm-permissions' approval path. It refuses 1,043 more in pm-permissions, 1,986 more in
  the production guard and 7,922 more in the OpenCode server guard.
- Guard holes closed. Each was an allow: a guarded body (a push, a claude start, `opencode db`)
  got through to a shell.
  - The shared reads-its-input test reads the whole `-c` string, after any options or `--` and
    through a glued cluster such as `-co posix`: the production guard refuses a claude start piped
    into `sh -c 'exec sh'`, `sh -c 'true; sh'`, `su -c su` and `script -qc 'sudo -s' /dev/null`,
    and pm-permissions a push piped into `su -c su` and `script -qc su /dev/null`. The OpenCode
    server guard refused these already.
  - The OpenCode server guard reads a glued option cluster letter by letter, so
    `| sudo -nu x sh`, `| sudo -Hnu x sh` and `| env -iu A sh` are refused as a piped shell.
  - The OpenCode server guard refuses a command under more than 16 wrappers, whatever it ends in
    (17 `nice` words before `sh` or `ls`); it used to allow what was left after the 16th.
  - The OpenCode server guard splits the string of an `env -S` glued in a cluster (`env -iS 'sh -s'`,
    `env -iS'sh -s'`) as it splits a bare `-S`, and reads `--split-string` by any unique prefix
    (`--split 'sh -s'`, `--split='sh -s'`); a body piped into them used to get through. It also
    reads every command once more as it did before (a cluster as one flag, only `-S`, `-SX` and
    `--split-string` split) and refuses when either reading does.
  - The shared `-c` reading applies the rule the guards use for a top-level `xargs` or `parallel`:
    a shell, or a wrapper left with no command, runs the lines it reads. The production guard and
    pm-permissions refuse a body piped into `script -qc 'xargs -I% sh -c %' /dev/null` and
    `su -c 'xargs env'`.
  - The production guard no longer stops with an internal error on an empty quoted word where a
    command is due (`| nice ''`): the call is refused as a pipe into a command it cannot follow.
- The `-c` change refuses some harmless lines, only where a guarded body is piped into the shell:
  an expansion in the string (`su -c 'ls $x'`), a string nested more than 8 deep, a bare
  `bash -c` or `bash -c5`, the production guard's cut at a quoted `;` (`sh -c 'ls; ls'`) and its
  read of `sh -c ''`, an empty quoted word where a command is due (`nice ''`), and `xargs` or
  `parallel` in the string running a wrapper, `ssh` or a shell (`su -c 'xargs ssh host'`). The
  OpenCode server guard also refuses 17 `nice` words before a plain `ls`, and keeps the false
  refusals of its old reading of a cluster or an `env` string: a pipe into `env -iSX sh` or
  `env --split=X sh` (env runs `X`), and `env -iS 'ls -l'` or `sudo -nu x ls` in a folder that
  holds coven's files. They are listed in `docs/known-gaps.md`.
- No command that was refused before is allowed now. A differential of 1,205,762 commands (the
  corpus, generated lines for each hole, a sweep of every `env` split-string form and the review's
  probes of the two readings) against the guards before this change shows none moving from refused
  to allowed in any guard and no change in pm-permissions' approval path. It refuses 11,659 more in
  pm-permissions, 28,777 more in the production guard and 71,328 more in the OpenCode server guard;
  deny-secrets does not move.
- Slice 3a of phase 2: deny-secrets, pm-permissions, the production guard and the OpenCode server
  guard agree on how they read words and when stdin is run as commands, and most holes the two
  earlier slices listed are closed. Each change only refuses more. Slice 3b (one shell tree) is next,
  and what is still open is in `docs/known-gaps.md`: a compound or shell fed by a redirect or a
  process substitution rather than a pipe (`{ true; sh; } < <(echo ...)`), a glob that matches a
  secret name (`cat .en?`), and the slow lines.
  - A pipe stays open across a newline or a comment after it (`echo x |` newline `sh`,
    `| # c` newline `{ true; sh; }`), and the OpenCode server guard reads a compound after a pipe the
    same way on a line it cannot scan (one with `${`, `$'..'` or `$((`): `| (sh); echo ${x}`,
    `|& { true; sh; }`.
  - A pipe into a compound command feeds every command inside it: the OpenCode server guard refuses
    `echo x | (sh)`, `| (sudo -s)`, `| if true; then sh; fi` and the `while`, `until`, `for` and
    `case` forms, and the production guard refuses a claude start piped into `(cat; sh)`,
    `{ cat; sh; }`, `! (sh)` and `time { sh; }`.
  - The OpenCode server guard asks the shared reads-its-input test on a receiver's words after the
    walk past wrappers and assignments: `| nice -5 doas -n ls`, `| A=1 doas -n ls`,
    `| sudo -u x doas -n ls`, and the same readers behind a `!`.
  - `su`, `runuser` and `script` given a command string read their input: the production guard and
    the OpenCode server guard refuse a body piped into `runuser -c ls`, and pm-permissions, which
    gave no verdict on `su -c` and `script -c`, refuses it.
  - A program that starts a shell and is given one reads its input too: `| pkexec sh`,
    `| sg grp sh`, `| firejail --quiet sh`, `| nsenter -a sh` in the OpenCode server guard (the
    production guard and pm-permissions already refused them). The command it starts is read past
    its wrappers (`| pkexec env sh`, `| chroot /r sudo sh`, `| chroot /r exec sh`) and sg's command
    string is read as one (`| sg grp -c sh`, `| sg grp 'sh -s'`). `chroot /r ls`,
    `chroot /r env ls`, `sg grp cat` and `sg grp -c 'ls -l'` run a command that reads no commands
    and stay allowed.
  - Programs that start a shell when given no command read their input: `chroot /r`, `unshare`,
    `pkexec`, `firejail`, `sg grp`, `nsenter -t 1 -m` and `busybox login` in the
    production guard and the OpenCode server guard, and `busybox login` in pm-permissions.
  - The production guard reads every `env` split string: `env -S'sh -s'`, `env -iS'sh -s'`,
    `env --split-string='sh -s'`. It treats a receiver whose name holds an expansion
    (`| $(echo sh)`, `| $x`) as one it cannot name, and refuses `eval` with an expansion or a
    redirect when a guarded body is on the line (`eval "$(cat)" < x.txt; <claude start>`).
  - deny-secrets removes quotes and backslashes as the shell does (`cat .e"n"v`,
    `cat ~/.s"s"h/id_rsa`, `cat .\env`, `cat $'\x2eenv'`), refuses a name spelled around an
    expansion (`cat .e${y}nv`), and expands the braces of Grep's `glob` and Glob's `pattern`.
    It also refuses a short name spelled around an expansion (`cat E${x}V~1`, `cat EN$x~1`), the
    word of a default read as text (`cat ${x:-.env}`, `${x:=.env}`; `${x:-foo}` stays allowed), and
    a `$(` group that closes at its own `)` when a case arm or a comment holds one
    (`cat .e$(case a in a)true;; esac)nv`). When it cannot tell where a group closes (a `case`
    inside a bracket of it, or a `<<`), the rest of the word is read as an expansion
    (`cat .e$( (case a in a) :;; esac)2>/dev/null)nv`).
  - The OpenCode server guard reads `$'\q'` as a backslash and `q`, as bash does, with no
    `unicode_escape` warning; it decodes `$'...'` with the same reader as deny-secrets. It also
    reads each `$'...'` the way it did before (Python's `unicode_escape`: `\N{LATIN SMALL LETTER E}`,
    a backslash before a newline), which bash does not, so a word it refused before is refused
    still.
- Slice 3a refuses some harmless lines. The production guard refuses `eval` with any `$` or
  backtick, and a piped receiver whose first word holds an expansion, only where a guarded body is
  on the line (`eval "$(ssh-agent -s)"` beside a claude start). deny-secrets refuses a word that
  cuts a secret name at an expansion (`cat ${x}nvm`, `cat ${dir}env`, `cat .s$n`), a spliced name in
  a `git commit -m` or `gh pr create --body` text, and one in an unquoted heredoc. The names it
  still reads past, and the production guard's quadratic time on 8,000 `chroot /r` words, are in
  `docs/known-gaps.md`.
- No command that was refused before is allowed now. A differential of 187,910 commands (the
  corpus, the guards' own test strings, the slice 2 generated lines, generated lines for each
  closed shape, and commands pm-permissions approves joined to those shapes) against the guards
  before this slice shows none moving from refused to allowed in any guard and no change in
  pm-permissions' approval path. It refuses 1,650 more in deny-secrets, 1,752 more in
  pm-permissions, 3,235 more in the production guard and 14,340 more in the OpenCode server guard.
- The fixes made after that review (the pipe feed across a newline or comment and in the OpenCode
  server guard's fallback reader, a shell given to a starter, also past a wrapper, short names,
  defaults and the close of a `$(` group in deny-secrets, `$'\q'` and the old reading of
  `$'...'`) were checked the same way: a second differential of 266,066 commands against the
  guards before them shows none moving from refused to allowed and no change in
  pm-permissions' approval path. It refuses 1,622 more in deny-secrets, 1,442 more in the
  production guard and 24,049 more in the OpenCode server guard; pm-permissions does not move.

## 0.2.0 (2026-11-25)

- The coven plugin for OpenCode removes the provider key variable and `OPENCODE_SERVER_PASSWORD`
  from the environment of every shell command the model runs (OpenCode 2.3.2 passed the key on,
  and in a served session the password too). The profile's `opencode.jsonc` gains the plugin option `keyEnv`,
  so run `coven opencode setup` again.
- `coven opencode install | setup | run | doctor`: coven's own OpenCode 2.3.2 in a profile of its
  own, apart from any OpenCode you use, with coven's plugin (`coven_ping`, `await_agents` and a
  `tool_choice` hook for LiteLLM and vLLM gateways) and an offline end-to-end run.
- The README and `opencode/README.md` say how to install and run coven on OpenCode without Claude
  Code, and `docs/known-gaps.md` lists the OpenCode gaps.
- The shim from `coven setup --shim` now falls back to the clone that wrote it when Claude Code's
  coven plugin is not installed, so `coven` works without Claude Code. `coven opencode` in a wheel
  install stops with a message asking for a git clone, instead of failing inside setup.
- `coven opencode setup` now ships coven's skills (`coven-*`), role agents, the `/coven-grill-me`
  and `/coven-handoff` commands and the routing, rendered from the Claude Code content by
  `python -m coven.opencode.content`; it copies eight superpowers skills from your Claude Code
  install, points the model at your memory store and writes the secret rules and `todo` setting
  into the config. The plugin refuses a `read`, `grep`, `glob`, `shell`, `write`, `edit` or `patch`
  that `deny_secrets.py` refuses, and fails closed. `coven opencode doctor` adds a `superpowers`
  check.
- `coven opencode install` also clones superpowers v7.0.2 with `git` into the profile, checked
  against its pinned commit, and `coven opencode setup` copies its eight skills from that clone
  before falling back to Claude Code's plugin, so OpenCode no longer needs Claude Code for them.
  Without `git`, install warns and exits 0.
- `coven opencode setup` makes `shell` and `webfetch` ask before they run, for every agent. A
  headless `opencode run` rejects the ask, so shell is for the TUI.
- `coven opencode setup --limit ID=CONTEXT[:OUTPUT]` (litellm preset) writes a model's token window
  into the config, so OpenCode compacts before a smaller-window gateway model overflows instead of
  assuming 200000 tokens. Setup warns about a model with no limit; `coven opencode doctor` adds a
  `limits` warning and checks the written limits in `config`.
- A production guard: name your live systems in the memory store (`systems/guard.json`), and a
  PreToolUse hook refuses any tool call that reaches one unless a live approval names the exact
  command. It also holds project manager sessions off the store, coven's config, Claude Code's
  settings and `plugins/`.
- The guard now holds project manager sessions off all of Claude Code's user folder (`~/.claude` or
  CLAUDE_CONFIG_DIR, and `~/.claude.json`), not only `settings*.json` and `plugins/`: a `rm -rf
  ~/.claude` through broken quoting no longer gets through. Reads stay allowed (`cat`, `ls`, `grep`,
  `rg`, `find` without actions, the Read, Grep and Glob tools, `jq`, `cd ~/.claude && ls skills
  2>/dev/null`, and a `for` loop whose body only reads), and so do writes in a repo's own
  `.claude/worktrees/`. A read now also works behind `env LC_ALL=C`, `timeout`, `nice` and
  `command`, in a pipe through `sort`, `uniq`, `cut`, `tr`, `column` and the like, with output to a
  file outside the folder, with input from a file, inside `$(...)`, a `{ ...; }` group, `[ ... ]`
  and `find -printf`, with `cp` out of it, and when the session runs in the folder itself, and
  through an `xargs` that runs a plain reader. A session may write in its own job folder
  (CLAUDE_JOB_DIR) and session folder, but not their `subagents/` or the folders themselves. Code in
  python, `node`, `perl`, `ruby`, `awk` or `sqlite3` that names the folder, a read written to a
  script the same call runs, and writes to `~/.claude.json`'s backups stay refused; a `cd` is
  followed for every word, and read from the text when the scanner cannot follow it. A write the
  guard cannot pin to a path (`${HOME%/}/.claude`, `$D/.claude`, `~/$N`, `{.,}./x`, `~-`, `$OLDPWD`,
  a climb from a variable's folder), a write through `/proc`, `/dev/fd` or `/dev/stdin`, a read in a
  text that exports what its programs read (`TAR_OPTIONS`), a file naming the folder written beside
  a command that is not a reader (`git commit`, `crontab`, `at`), and a copy or unpacking into the
  session folder itself are refused there too. A word with a brace expansion (`{a,b}`, `{1..3}`,
  nested, up to 64 words) is now read as each word it makes, for the memory store, coven's config,
  the settings and plugins as well as the user folder, so a `rm -rf ~/.cl{a,}ude/skills` is refused
  everywhere; this only adds refusals. A `printf -vNAME`, a read that may evaluate a value as a name
  or number (`test -v`, `-eq`, `${!x}`, `%d`), a `uniq a -- b`, and zsh's `NULLCMD`, `READNULLCMD`,
  prompt and hook names keep a text from counting as a read of the folder, and a relative write
  after zsh's `cd old new` is refused (a redirect is no operand of it). So are `uniq - out`, a
  script copied from a heredoc or stdin (`cp /dev/stdin /tmp/s <<E`) and run in the same call, an
  MCP tool's relative path or `file://` URL into the folder, and a job folder write in a text that
  changes word splitting (`IFS=/`, zsh's `setopt shwordsplit`). A long word or one with many braces
  (minified JSON) is decided in linear time, and a word with more braces than 64 words could need
  counts as one the guard cannot expand. A `$(` or backtick quoted as text in a reader's word
  (``grep -o 'a[^`]*b'``) or in a `bash -c` text that only reads, a write to `/dev/shm` or
  `/dev/tcp`, a discard to `/dev/null` after a `cd` the guard cannot follow, and a `for` loop over
  literal words, read as each word in turn, run again (#28).
- The guard no longer refuses a project manager's quoted globs (`ls '.*'`, `grep -E "\s*"`, a
  quoted-delimiter heredoc) or its reads and script runs in Claude Code's `plugins/` folder;
  writes there are still refused (#24).
- The guard reads a sed script command by command, so a quoted glob next to an ordinary sed
  (`sed -E "s/[[:space:]]*.*/x/"`) stays literal; an `e`, `w` or `W`, a script file, an option
  or command it does not know, or a script some sed reads apart keeps it strict.
  It also follows a program run by `~/...` or `"$HOME/..."`, a sed operand by a folder variable
  (`CM=~/x; sed -n 1p $CM/a`), a piped sed that only prints, and each pipeline on a line apart.
  A sed script in a variable (`sed "$S" '.*'`) no longer counts as data. A refusal for glob-like
  text now says to write the script with Write and run it in its own call (#26).
- A call with no guard set costs one JSON read and one `stat` on top of Python's start-up: the
  hooks start one interpreter instead of two, cache their bytecode, and the guard's entry exits
  before it imports the guard.
- `coven guard check <file>` validates a `guard.json`; `coven guard explain` shows what the guard
  decides for one command or tool, and writes nothing.
- `coven approve <id> --expires-in <time>` turns a step file into committed approvals (at most 12
  hours); `coven approve --revoke <id>` removes them.
- `coven doctor` and `coven setup` report the guard, its `guard.json`, live approvals and the last
  five refusals.
- `coven memory adopt <path>` takes over an existing store in place, with a backup, a count check
  and the way back.
- New skill `systems-map`, plus the manager and project manager rules for approvals.
- The store's pre-commit hook is version 4: after you upgrade, run `coven memory init` so
  `coven memory sync` can push again.

## 0.1.0 (unreleased)

First version.

- Plugin and marketplace in one repo: `claude plugin marketplace add WitchyNibbles/coven`, then
  `claude plugin install coven@coven`.
- Skills: setup, manager, shared-memory, handoff, project-standard, clean-code, ceo-review,
  office-hours, grill-me, subagent-driven-development, requesting-code-review. Agents: explorer,
  implementer, reviewer, final-reviewer, project-manager.
- Hooks: deny-secrets (blocks `.env*` and `~/.ssh` access, fails closed), pm-permissions (decides a
  PM's `git push` and `gh` commands), routing instructions and a memory block at session start.
- CLI: `coven doctor`, `coven setup` (with `--dry-run` and `--undo`), `coven memory init|sync`,
  `coven pm status|launch|resume|health`, `coven project`.
- Code standard for Python and TypeScript repos, installed by `coven project`, with a GitHub
  Actions workflow.
- Shared memory store with a pre-commit hook that refuses token-like text.
- aquelarre, a second plugin in the marketplace and a Claude Code mod: `/aquelarre` opens a pane
  with one card per live project manager, a band above the prompt counts the ones working or
  waiting, and toasts say when one asks, needs a production step, finishes or dies. Settings
  (`language`, `band`, `toasts`) are in `/config`. coven installs it as a dependency, and
  `coven doctor` has an `aquelarre plugin` line (it needs Claude Code 2.1.325 or newer).
- `examples/toy`, a tiny project for the README walkthrough.
- Not in this version: Codex or OpenCode support, and native Windows.
