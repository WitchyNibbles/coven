# Known gaps

What coven assumes about Claude Code, what is not verified, and what it does not protect against.
The [README](../README.md) is the place to start.

## Background sessions (`claude --bg`)

The hierarchy starts each PM with `claude --bg`, which Claude Code documents as a research preview.
A spike on Claude Code 2.1.323 (2026-11-13) checked what carries into a background session:

- Verified: `env` inside `--settings` reaches the session (`COVEN_SESSION_ROLE` reads `pm`).
- Verified: `--permission-mode` is honoured. A session launched in `default` mode stopped at its
  first prompt; one launched with `bypassPermissions` ran edits and commands without prompts.
- Verified: `deny` rules hold under `bypassPermissions`; the call is refused at once.
- Verified: `ask` rules still prompt under `bypassPermissions`, and a prompt that no hook answers
  makes the background session wait for a person who is not there. In the spike it sat blocked
  for hours. This is why pm-permissions prints a decision for every request in a PM session, and
  why a PM that goes quiet is most likely stuck on a prompt: look at it with `claude agents`.
- Seen on Claude Code 2.1.325 with `--plugin-dir`: every `claude --bg ... --agent
  coven:project-manager` prints `warning: no agent named 'coven:project-manager' - spawning with
  default template`, yet the coven PM role did load and ran its start checks. Not checked for an
  installed plugin. Ignore the warning unless the PM fails its start check.
- Verified in the acceptance run (Claude Code 2.1.325, plugin loaded with `--plugin-dir`): the
  plugin's `bin/` and hooks load in a background session. The PM found `coven` on its PATH, and
  pm-permissions refused a force push and a push to `main` without leaving a prompt open.
  `claude --bg --resume <id>` together with `--name`, `--agent` and `--settings` resumed the
  session with its role. Not checked for an installed plugin.
- Not verified: what `crossSessionInbound: accept` changes. If the hooks ever fail to load, every
  `ask` rule blocks the PM as above.

## Claude Code internals

- `coven pm status` reads the output of `claude agents --json --all` and the session transcripts
  under `${CLAUDE_CONFIG_DIR:-~/.claude}/projects/`. Neither is a documented format. The parser
  keeps to one module, ignores fields and records it does not know, and shows `unknown` for what it
  cannot read. It was tested against Claude Code 2.1.325 (`LAST_TESTED` in
  `src/coven/claude_version.py`); the mid-turn `queued_command` attachment shape it also reads was
  seen from 2.1.331. `coven doctor` warns when your version is newer.
- `coven doctor` checks that superpowers is installed, not which version. The spec has it warn when
  superpowers is newer than the version coven was tested with; that is not built in v1, so a
  superpowers update that renames a skill coven names shows up only as that skill failing to load.
- superpowers is a hard dependency in `plugin.json`. If it is installed but disabled, Claude Code
  refuses to load coven: `Dependency "superpowers@claude-plugins-official" is disabled. Enable
  "superpowers@claude-plugins-official" or disable "coven"`. Fix it with
  `claude plugin enable superpowers@claude-plugins-official`. With `--plugin-dir`, pass
  `--settings '{"enabledPlugins":{"superpowers@claude-plugins-official":true}}'` instead.
- Plugin agents ignore `permissionMode` and `hooks` in their frontmatter. A PM's permissions
  therefore come from the line the GM launches it with, not from the agent file.
- The `coven:<agent>` names resolved in the acceptance run (an interactive session dispatched
  `coven:explorer`). The `${CLAUDE_SKILL_DIR}` paths in the skills follow the current Claude Code
  documentation but were not exercised in a live session.

## What the guards are, and are not

- The pm-permissions hook matches command text. It allows a short list of commands and denies the
  rest, but matching text is not a sandbox: a command that looks harmless can still do more than it
  says, and the hook cannot see what a script or an alias does. It guards against a PM's mistakes,
  not against a determined one. A PM runs with your user's rights, so only hand it projects and
  credentials you are happy for an automated session to use.
- `pm_base_merge` controls which base a project manager may merge into a feature branch.
  The hook refuses `git pull`, but the list does not cover `git rebase` or `git reset --hard`.
  Both can change the branch without a merge. Use branch protection for shared branches.
- The `ask` and `deny` rules on `git push`, `git merge`, `git fetch` and `gh` match a command by
  its start, so `git -C . push --force` or `command git push` matches none of them. A PreToolUse guard in
  the same hook script catches those forms: it reads the command as bash splits it (a quoted `;`
  is a word, not a separator) and runs the same check on a `gh` command or a git `push`, `merge`, `pull` or
  `send-pack`, also inside `$(...)`, backticks and `<(...)`, behind wrappers such as `env`, `nice`,
  `timeout` or `sudo`, inside a `bash -c` or `make` that names one, and in a heredoc fed to a
  shell; and on any text it cannot read that mentions `git`, `gh` or a push. Words in a commit
  message, a quoted string, a file name or a heredoc fed to `cat` do not trigger it, and
  `make push-docs` does, on purpose. Some harmless forms are guarded because the guard fails
  closed: `echo $(( $(git rev-list --count HEAD) + 1 ))` (it does not read a substitution inside
  arithmetic, so it guards one that mentions git), and a pipe from git into any shell, even one
  whose `-c` script ignores stdin (`git log --oneline | sh -c 'head -2'`). Write the count as
  `n=$(git rev-list --count HEAD); echo $((n + 1))` and drop the `sh -c`. A pipe from git into
  parallel with a git, shell or wrapper command (`git ls-files | parallel git log -1`) or into
  `make -f -` is guarded too, as parallel adds what it reads to that command's words; use
  a `for` loop over `$(git ls-files)` instead. What still gets through:
  - a `git fetch` behind a git option or a wrapper (`git -C . fetch --all`, `command git fetch`,
    `env git fetch -p`, `bash -c 'git fetch --all'`): the `Bash(git fetch:*)` ask rule matches
    only a command that starts with `git fetch`, and the guard watches `push`, `merge`, `pull` and
    `send-pack`, not `fetch`, so these run with no prompt and no check;
  - git aliases (`git config alias.p push`, or `-c alias.p=push`, then `git p`), and any shell
    function or script that pushes;
  - a script file written now and run later, even in the same command: `tee f <<'EOF'`, a push in
    the body, `EOF`, then `bash f`. The body is data to tee, and the guard does not read files;
  - a push built at run time from a variable (`c="git push"; $c`) that the guard cannot see, and
    commands it does not know run others (an interpreter's `os.system`, `docker exec`, or any
    wrapper not in its list);
  - zsh-only syntax, such as `=git push` (zsh expands `=git` to git's path). The guard reads the
    command as bash does;
  - on Python older than 3.12 the git-push guard fails open: the shell fallback in `fail-closed.sh`
    cannot see the session role, so only deny-secrets still runs for that guard. The production
    guard has a degraded mode there: the fallback refuses Bash and MCP tool calls while the guard
    is on, ignoring role and config validity. Install Python 3.12 or later;
  - a read-only git command whose output format, in some spellings, makes git start a program that its
    own config names;
  - a read of a pull request in another repository, when it is named in full. It only reads.

  Some harmless commands are still refused to a PM:
  - some forms of a repo script that gets the output of a git command, and of a loop that runs a script
    on the files git lists: run the git command first, and give the script plain words;
  - a quote in `git branch` or `gh run list`, and in any command that changes something, but for the
    title of `gh pr create`. A quoted `--format` and any `--jq` may hold only what the hook has on its
    list;
  - a pipe from git or gh into anything but `head` and `tail`: read the output and search there;
  - a command that runs tests and only has the word push in the name of one, when it also has a
    redirect or a quote. Give the test file without a name filter.

  The guards are best effort against an agent that follows its role.
  GitHub branch protection on the default branch (and any release branch) is the real wall: turn
  it on, with no force pushes and pull requests required.
- The protected branches are `main`, `master`, `pre`, `staging`, `develop`, `trunk`, `production`
  and the remote's default branch as git last recorded it (`refs/remotes/<remote>/HEAD`, read with
  no network). A repo whose default branch was renamed on the server after the clone keeps the
  old record until `git remote set-head <remote> --auto` runs, and other long-lived branch names
  are not known to the hook.
- The deny-secrets hook blocks reads and writes of `.env*` files and of `~/.ssh`, including Bash
  commands that name them, and reads of the two login files, Claude Code's `.credentials.json` and
  Codex's `auth.json`. It cannot see a secret the command builds up at run time.
- These reads of a login file get through: a search or a copy of a whole folder
  (`rg token ~/.codex`, a Grep of `~/.claude`, `tar c ~/.codex`), a program that builds the path,
  and the system keyring, where a login can be kept and which no hook sees. So do a glob
  (`cat ~/.codex/auth.*`), a link to a login file that a Bash command names otherwise, a name
  spelled across an expansion (`au${x}.json`), a Codex home of another name reached by `cd` steps
  that only a shell can follow (`cd ~ && cd codex-work && cat auth.json` from another folder),
  another case or a DOS short name on a filesystem that takes it (WSL's `/mnt/c`, macOS), a copy of
  a login file under another name (`auth.json.bak`, `.credentials.json.bak`), and OpenCode's own
  login file (`~/.local/share/opencode/auth.json`). The write tools, Write and Edit among them,
  are not checked for the two login files, and neither is a Codex patch. A Bash command that names
  one of the two is refused, also when it writes to it.
- It also refuses some harmless lines: a command that names `.codex`, `CODEX_HOME` or the Codex
  home for another reason and reads a project's `auth.json` too, any `auth.json` named by a command
  that runs inside the Codex home (a git worktree kept there included), and a command that only
  lists, removes or mentions a login file (`find ~/.codex -name auth.json`, `ls` or `rm` of it,
  `echo .credentials.json >> .gitignore`).
- deny-secrets and OpenCode's server guard miss some reads and writes behind some forms of quoting or
  a process number.
- For `.env` files and `.ssh`, a link is followed for the file tools only. These get through: a Bash
  command that reaches a secret file by a link, a relative read when the call's folder is already
  inside `.ssh`, and a search of a folder that has such a link further down.
- The guards follow the links and `..` of a path they judge, but none sees all that decides where
  it leads: a bind mount, a second name the system gives the root folder (WSL, macOS), a link or a
  folder that changes between the check and the command, by the command's own earlier steps too, or
  a variable that stands for `..` or for `/proc`. Only the push check for project managers reads
  `CDPATH`, and only an exported one: it then approves no push after a `cd` to a plain relative name
  (write `cd ./name`). The production guard and OpenCode's guard judge a `cd` without it.
- The memory store's pre-commit hook refuses a short list of token patterns. It does not find every
  secret, and it does not stop a PM that commits with the hook removed. A PM is told to send facts
  to the GM instead of writing them.

## Production guard

The production guard (`hooks/prod_guard.py`, entered through `hooks/prod_guard_gate.py`) is
best effort against a PM that follows its role. Its rules are public. Its boundary is the committed
store and the approvals in it.

A guard that reads text cannot hold every spelling of a shell. It is there for a project manager's
mistakes: a path written the usual way, or in a way that could come up in normal work. Another way to
spell a path is a known gap as a class, and gets a fix only when an agent could write it by chance or as
normal work, or when it reaches a push to a protected branch or an approval. What holds against a session
that means to get through is branch protection, the committed approvals and the rights of the account it
runs with.

- The hook is registered with a PreToolUse `*` matcher that covers every tool, MCP tools and a
  subagent's calls included. That was checked from the docs, not live: no session refused a call
  through it in the build. Check one refused call and one approved call after you turn the guard
  on (`coven doctor` shows the refusals).
- Known limits. The guard reads a command's text; it does not run it, so it cannot see:
  - a path built by a loop, a variable assignment, a pipe into `xargs`, a `$(...)` or backticks,
    or interpreter code (`python3 -c`, `perl -e`) with a literal path to a folder that holds a
    guarded zone (`~`, `~/.config`, `~/.claude`, the store's parents); for Claude Code's user
    folder, a written word with such an expansion fails closed when it may lead there (see below);
  - other ways to start a program without the session's environment: a login shell, another user, a
    service manager, or a shell builtin's own option;
  - a program that is held in a variable, or started by a launcher or runner that the guard does not
    know, or, in some forms, by an interpreter's own option;
  - a command behind words that only zsh lets stand in front of one;
  - a script written in one call and run in a later one;
  - plugins loaded with `--plugin-dir`;
  - `git clean` or `git mv` in `~`, when `~` is a git repo;
  - glob forms such as `.cla*` inside a project;
  - any variable that is not CODEX_HOME or one of
    HOME, CLAUDE_CONFIG_DIR, CLAUDE_PLUGIN_ROOT and XDG_CONFIG_HOME;
  - what a script in `~/.claude/plugins/` does once a PM runs it: running one is allowed, like
    reading one, and only the command line is read;
  - a list of `~/.claude/plugins/` written to a file (`find ... > /tmp/l`) and acted on later
    (`xargs rm < /tmp/l`), in the same line or the next call: the same gap as a script written in
    one call and run in a later one;
  - the same gaps for the rest of Claude Code's user folder (`~/.claude`, CLAUDE_CONFIG_DIR and
    `~/.claude.json`), which a PM may read but not write in Bash: a script written in one call and
    run in a later one, a path built in code (`python3 -c "os.remove(h + '/.claude.json')"`), an
    `rg` whose `--pre` program comes from a config file (`RIPGREP_CONFIG_PATH`) or a variable, and
    what a script inside the folder does once a PM runs it;
  - for the user folder, a write to a word with a plain variable at its start and nothing after
    it that names or climbs toward the folder: `D=$(echo ~/.cla)ude; rm -rf $D/skills` deletes the
    skills folder and is allowed. The guard cannot tell where `$D` points (set by `$(...)`, `read`
    or an earlier call), and such a word is common;
  - on a case-insensitive file system (macOS by default), a path that spells a zone in other
    letters (`rm -rf ~/.CLAUDE/skills`, `~/.Claude/settings.json`, `~/.CLAUDE.JSON`, the Write
    tool too): every zone compares names as written, as it did before;
  - a job folder set by a builtin the guard does not read as an assignment: zsh's
    `zstyle -s :x y CLAUDE_JOB_DIR` and `zformat -f CLAUDE_JOB_DIR ...`, bash's
    `compgen -V CLAUDE_JOB_DIR`. The guard still writes out the hook's CLAUDE_JOB_DIR there;
  - a name a read may not set that only the user's shell startup files export, not the hook's
    environment: a lone `X=...` before a read of the user folder is then handed to its programs;
  - a file that names the user folder, written in one call and run by a later one (a git hook,
    a crontab, an npm script): the same gap as a script written in one call and run in a later
    one;
  - a file run with no mention of the user folder in the text (`sh /tmp/s`, zsh's
    `READNULLCMD=sh; < /tmp/s`), when an earlier call wrote that file: the same gap as a script
    written in one call and run in a later one; a zle widget (`zle -N x`) runs only in an
    interactive shell;
  - the same gaps for Codex's settings files (`config.toml`, `hooks.json`) and `/etc/codex`, which
    a PM may read in Bash: a list written to a file and acted on later
    (`ls .codex/config.toml > /tmp/l; xargs rm < /tmp/l`), a path built in code
    (`os.environ['CODEX_HOME'] + '/config.toml'`), and, as under `.claude`, a write that never
    names the file (`cd .codex && rm *`, `find . -name config.toml | xargs rm`);
  - `/etc/codex` reached by several `cd`s of which none writes `/etc` from `/`
    (`cd / && cd etc && cd codex && rm requirements.toml`), through a variable's default
    (`cd ${X:-/etc} && rm codex/*` or `rm -rf codex`), or by an MCP call that names `/etc` only in
    a field of its own (`cwd`);
  - a brace expansion with more than 64 words, or a range the guard cannot work out, that makes
    a path of the memory store, coven's config, the settings or plugins: those zones read the word
    as it is written there;
  - a value glued to its short option when the value holds a glob;
  - a relative path, when the guard has the wrong folder for it: after a `cd` that may not run, may
    fail or leads elsewhere than its text says, after a subshell that had a `cd` of its own, or in a
    program whose folder option the guard does not know or does not follow (`systemd-run`, `unshare`,
    `nsenter` and `aria2c` are some); this also holds for a folder above a protected one;
  - a word that bash and zsh read differently, where the guard does not see it as a written operand:
    when it arrives through a variable, a list, or a script handed on in another way;
  - some paths that hold an expansion, more so when the guard does not know the program or cannot
    follow the text around them;
  - a path by a process's own link that a reader prints into a program that takes file names from
    its input (`tar`, `cpio`, `rsync`): the guard knows only `xargs` and `parallel` as such;
  - another command on the same line that puts a program where `claude` is found on `PATH`
    (`cp /tmp/x ~/bin/claude; claude plugin validate plugins/a`, `ln -s`): the plugin check is read
    by its words, and only a function, an alias or `PATH=` on the line takes its exemption away;
  - a git write through a link that leads to Claude Code's plugins folder under a name that is not
    `plugins` (`git -C /home/user/proj/.claude/worktrees/x diff --output=lk/a`, `lk` a link in the
    worktree): the link check resolves only the words that can name the plugins folder;
  - a copy whose last operand is a variable that may expand to nothing, so that the operand
    before it becomes the target, when that operand starts with another variable
    (`C=~; cp /tmp/x $C/.claude/skills/y $Z`): the last operand is taken as the target;
  - some writes into Claude Code's user folder by a program that mostly reads, or by way of a folder
    that the same text copied;
  - some writes in a folder that the text does not tell;
  - an assistant's program that a shell is handed as text, in some spellings of its path, and some
    operands on a line whose brackets do not match.
- A guard hook that runs past its time limit or cannot start (its files are gone, say) blocks the call
  from Claude Code 2.1.295 on. So when the plugin's folder goes away during a session, every tool
  call is refused until it is back. A session started without the plugin has no guard: install it
  again first. An older version ignores that setting: there a hook that runs out of time lets the call
  through, and so does a missing `fail-closed.sh` where `sh` is bash (it exits 127; dash exits 2,
  which blocks).
- A very long command text can take the production guard until its time limit, and is then refused.
- False positives, which fail closed (the call is refused, and the PM asks the GM):
  `cd ~/.config/git && ls co*`, a Bash `cat` of a repo's `.claude/settings.json` (use the Read
  tool), a symlink in `~/projects` that points at `~`, a read of `~/.claude/plugins/` by a command
  outside the read list (`less`, `awk`, `xargs cat`, `jq`), inside a loop or group, or on a line
  with a `$(...)`, a program by an unquoted `$HOME/...` path (write `"$HOME/..."` or `~/...`), a sed
  operand by a variable that is not a plain folder assigned once at the start of the line (`CM=~/x;
  sed -n 1p $CM/a`) or on a line with a builtin that sets a variable by name (`read`, `printf`,
  `mapfile`...), a heredoc body read by python or node at a path outside `/usr/bin` and `/bin`
  (`~/.pyenv/.../python`: a session may write a shell there under that name), a sed script that some
  sed may read apart (a delimiter inside `[...]`, which GNU sed reads as part of the regex:
  `s/[/]/x/`), and a quoted glob on a line with any command other than plain data commands (`ls`,
  `grep`, `cat`, a sed whose script runs nothing, `find` without actions...) or with an unquoted `$`
  (`ls '.*' $d`, `ls '.*'; git status`), and a `git -C` line in a project's worktree with more than
  2000 pairs of a word that may name `plugins` and a folder it is read from (`MOST_LINK_CHECKS`):
  it is judged as before, so a long run of `git -C <worktree> add plugins/aN` lines is refused.
  For `/etc/codex`: a copy or an unpacking into `/etc` (`cp hosts /etc/`), a read of it by `less`
  or under `sudo`, after a `cd` a write of `codex/coven`, `codex/requirements.toml` or
  `codex/*.toml` in any folder (and any of the three in an MCP text), a write that names `codex`
  on a line or in an MCP text with both a `..` path and a path below `/etc`
  (`cp /etc/hosts ../codex/`), and after a `cd` the guard cannot follow a removal of any folder
  named `etc`. For Codex's settings files:
  `git add */*.toml` or `**/*.toml`, an MCP search pattern `**/*.toml`,
  `git add .codex hooks/hooks.json` or `.codex/rules hooks/hooks.json`, and a read through
  `${CODEX_HOME:-...}` (`cat "${CODEX_HOME:-$HOME/.codex}/config.toml"`, also `ls` and `grep`), as
  through `${CLAUDE_CONFIG_DIR:-...}`; so is a write of any other file there
  (`${CODEX_HOME:-$HOME/.codex}/notes.md`).
- Harmless lines that may be refused: a command that takes its environment away and only names coven
  or claude as data (a search pattern, a printed note, a package option). Run it with the
  environment it has.
- Harmless lines refused because bash and zsh read a word differently: a name with a pattern in
  parentheses, a number range or an unknown `~name` where a file is written, also when it could match
  only harmless files: write the path out. So is a line whose quotes the guard cannot follow that
  holds such a word, or a `(` glued to a word: write the path out, or write the script with the Write
  tool and run it in its own Bash call.
- Harmless lines refused because of where a path may lead:
  - the most common one: inline Python that names a process's folder, or a script or a test with such
    a name that a heredoc writes and the same call runs. Write the script with the Write tool and run
    it in its own Bash call;
  - a word that goes by a process's own link, given to a program the guard does not know as a reader
    (`mytool --stat /proc/123/root/etc/os-release > /tmp/x`, also with no redirect). Write the
    file's own path (`/etc/os-release`), or read it with `cat`;
  - an include option whose folder ends like a protected path (`-Iinc/etc/codex/x`). Write a space
    after the option (`-I inc/etc/codex/x`) or start the folder with `./`.
- Harmless lines refused because the guard cannot tell them from a dangerous twin:
  - any Bash command that names the memory store, a plain read included: use `coven memory search` and
    the Read tool;
  - a glob in a command that only reads, where the folder may hold the settings or the text has a
    variable, a loop or a program off the guard's short list (`rg` and `uniq` among them);
  - a script or a table in a heredoc that the same call runs, when its text names a session start, a
    coven command that changes the store, a protected folder or a glob (a comment mark counts as one):
    write the file with the Write tool and run it in its own Bash call;
  - the name of a transfer program as text in a heredoc whose delimiter is not quoted: quote it;
  - some test runs started through a variable when a test path names `codex` or `claude`: write the
    program out;
  - a copy into `.` after a `cd` to a variable: write the folder out.
- More false positives for the user folder, kept on purpose since they fail closed:
  - an MCP tool's repo-relative path that names `.claude` (github's `path=".claude/CLAUDE.md"`,
    serena's `relative_path=".claude/agents"`): the guard cannot tell the server's root, which
    may be home. Use the Read, Grep or Edit tools with the repo's absolute path, or `gh api`.
    Prose and web URLs (`https://...`) in an MCP string are not read this way;
  - a quoted `"$CLAUDE_JOB_DIR/x"` in a text that sets or changes IFS (`IFS=,; read ...`): the
    text gets no job folder at all, though a quoted word does not split;
  - a write of a brace word past 64 words, or with a range the guard cannot work out, that may
    name the folder, even when none of its words does (`rm -rf ~/.cl{a,b}x{1..100}`);
  - a count through a bare `xargs` (`n=$(ls ~/.claude | wc -l | xargs)`): a bare `xargs` after a
    read of the folder is refused on its own;
  - a write after a `cd` the guard cannot follow (`W=/x; cd $W && uv run tool d/*.json`): a
    relative glob such as `*.json` may match `~/.claude.json`. The refusal says so; use
    `cd /literal/path` or an absolute glob.
- The user folder (`~/.claude`, CLAUDE_CONFIG_DIR, `~/.claude.json`) is a zone with no `.claude`
  token, so a PM may write in a repo's own `.claude/worktrees/`, where Claude Code keeps its
  worktrees. A PM may read it in Bash with the readers (`cat`, `ls`, `grep`, `rg`, `find` without
  actions, `jq`, `sed -n`, `sort`, `uniq`, `cut`, `tr`, `column`, `wc`, `head`, `tail`, `[`...),
  behind `env LC_ALL=C`, `timeout`, `nice` and `command`, in pipes between them, with output to
  `/dev/null`, `/dev/stdout`, `/dev/stderr`, `/dev/tty` or to a file outside the folder, with input
  from a file, in `$(...)` that only reads, in a loop or an `if` that only reads, with `cp` out of
  it, and piped into an `xargs` that runs a plain reader (`cat`, `grep`, `wc`, `head`,
  `basename`...) with options it knows. It refuses, and a PM asks the GM: any write into it
  (`~/.claude.json`'s backups too), a program in it run under `env VAR=`, `git -C ~/.claude log`, an
  unknown program after a `cd` into it (`cd ~/.claude && othertool store cat x`), any other `xargs`
  (`-I`, `-i`, a shell, `env`, `sed`, `sort`, `find`), a read written to a file that the same text
  runs (`echo 'rm -rf ~/.claude/x' > /tmp/s; sh /tmp/s`, and with it a python script written by `cat
  > x.py <<EOF` that names the folder and run in the same call), a loop or `read` name that a shell
  ties to its search path (`PATH`, zsh's `path`, `fpath`...), a sed script held in a variable (`sed
  -E "$S"`), `rg` with an operand that is a variable (`rg x $f` in a loop), a path built from a loop
  variable (`f=~/.claude/skills/$s/SKILL.md`), `${...}`, `$((...))`, `<(...)` and `$'...'` in the
  text (the scanner gives up), a copy with an option that links or names a folder (`cp -l`, `cp -t`,
  `tar --remove-files`), a `cp` into it, and any MCP call that names a path in it, a read included.
  It also refuses a write the guard cannot pin to a path when the word names `.claude`
  (`$D/.claude/x`, `.cl${X}aude`, `"$(dirname ~/x)/.claude"`), puts an expansion right under home or
  `/` (`~/$N/x`, `/$X`), reads the current, last or a stacked folder it cannot pin (`$OLDPWD`, `~-`,
  `~1`) or a zone variable with an operator (`${HOME%/}`, `${CLAUDE_CONFIG_DIR:-x}`), or climbs from
  a folder an expansion names (`$X/..`, `{.,}./x`); a `cd` to such a word before a write counts the
  same. A word with a brace expansion is read as each word the shell makes of it (`{a,b}`, `{1..3}`,
  `{a..c}`, nested), for every zone, up to 64 words; past that, or for a range the guard cannot work
  out (`{a..$X}`), a write is refused for the user folder only, and the other zones read the word as
  it is written. A read stops being one when a command may read a value as a variable name or a
  number and the guard cannot tell the value is a number (`test -v "$D"`, `[ "$n" -eq 1 ]`, `${!D}`,
  `$((D))`, a printf `%d`, zsh's `exit "$n"`): a subscript in it runs its `$(...)`. A count (`$(grep
  -c x f)`, `$(... | wc -l)`, `$(grep -c x f || echo 0)`), an integer and a variable the text sets
  only to one of these are numbers. A `cd` or `pushd` with two operands (zsh's `cd old new`) is not
  followed: a relative write after it is refused. A redirect is no operand of it (`cd x 2>/dev/null`
  has one) unless the command holds a quote or a backslash, where `'>x'` may be a name, and a write
  to `/dev/null` or another stream after a `cd` the guard cannot follow is no write. A leading
  `$PWD` or `~+` is read as the folder the session is in. Any write under `/proc` or `/dev/fd`, or
  to `/dev/stdin`, is refused (`/proc/self/cwd` is the shell's folder, `/dev/fd/1` may be a file in
  the folder), and so is one that a link or a `..` leads there; the rest of `/dev` is read as any
  folder (`/dev/shm` is a tmpfs, `/dev/tcp/HOST/PORT` a bash socket), but for a stream with more
  path after it (`/dev/stdout/...`).
  A `$(` or a backtick quoted as text in a word (``grep -o 'a[^`]*b'``, ``rg
  "x\`y"``) runs nothing when the command reads every word as a pattern, a name or text (`grep`,
  `rg`, `cat`, `echo`, `jq`, `sed`, `find`...) or is a shell whose `-c` text only reads; given to
  `eval`, `watch`, `test`, `printf`, a shell's text that writes, `xargs` or `find -exec` it is
  refused. The variable of a `for` loop over literal words (`for f in a/b.py c/d.py`: no `~`, `..`,
  glob, quote or expansion) is read as each word in turn when the text sets it no other way (`f=`,
  `read`, `printf -v`, a second loop over it...), holds no heredoc and no `IFS`, and uses it only as
  a plain `$f` inside the loop; up to 64 ways, past that it is read as before. A read stops being
  one when the text exports a name (`export TAR_OPTIONS=--remove-files`), sets one the hook's
  environment holds or any after `set -a`, sets one by `printf -v`, or puts one in front of the
  reader (`RIPGREP_CONFIG_PATH=x rg`), sets one zsh runs (`NULLCMD`, `READNULLCMD`, a prompt,
  `precmd_functions` and the other hook arrays, `ZDOTDIR`), but the locale, time zone, terminal,
  width and colour names (`LC_ALL`, `LANG`, `TZ`, `TERM`, `COLUMNS`, `NO_COLOR`...). A text that
  writes a file with text keeps its reads only when every other command only reads: beside `git`,
  `crontab`, `at`, `npm`, `make`, `uv run`, `chmod` or any other command the file the text wrote may
  run, so the call is refused when that text names the folder (`echo see ~/.claude/a > /tmp/n; git
  status` too). A `rg` operand that is a glob stays a read only when it starts with `/` or `~`.
- The user folder's code rule: python, `node`, `perl`, `ruby`, `awk`, `sqlite3` and the like are
  not readers of it. Their code is refused when it names the folder or looks up the home folder
  (`expanduser`, `HOME`), when it comes from a heredoc, and when a read of the folder is piped
  into it; `awk` with a file of the folder as operand is refused too, since `awk '{print >
  FILENAME}'` writes it without naming it. Running a script that sits in the folder stays a read
  of that file.
- Not a read of the folder, but refused all the same, since the guard cannot tell: a quoted word
  like `.*` or `s/.*//` in a text with a `cd` whose folder the guard cannot read from the text
  (`cd "$W"`, `cd $D`), or that may lead near the folder: `cd ~/proj` one level below home, and
  `cd /c` or `cd /tmp` with a `.*` the scanner cannot follow, since bash before 5.2 matches `..`
  with `.*` and `/` holds the folder. A `.*` that a write is given (`chmod -R 000 .*`) is read
  that way too, so it is refused one folder below home or in `/tmp`.
- A session's own scratch folders: a PM may write in its own job folder (the hook's CLAUDE_JOB_DIR,
  when it sits right under the folder's `jobs/`) and its own session folder (the payload's
  transcript path without `.jsonl`, under `projects/`), but not their `subagents/`, the folders
  themselves (`rm -rf "$CLAUDE_JOB_DIR"`, `mv`, `chmod`), a copy, sync or unpacking into the session
  folder itself (`cp -r x <folder>`, `tar -C <folder> -xf`, `unzip -d`, `cp x .` in it: a named file
  like `cp a <folder>/a.txt` is fine), a link made in one, other jobs and sessions, the transcripts
  or auto memory. The guard trusts that the shell sees the hook's CLAUDE_JOB_DIR, and writes out
  only a `$CLAUDE_JOB_DIR` or `${CLAUDE_JOB_DIR}` that starts a word and that the shell expands (not
  in single quotes, after a backslash, glued to a word or with a zsh modifier like `:h`); any other
  mention of the name in what a text writes is refused (`${CLAUDE_JOB_DIR%/*}`), and a text that may
  set the name (an assignment, `export`, `read`, `eval`, a loop) or change how its value splits
  into words (`IFS=/`, `unset IFS`, zsh's `setopt shwordsplit`, `emulate sh`) gets no job folder:
  `cd ~; IFS=/; rm -rf $CLAUDE_JOB_DIR/x` would remove `.claude` in bash. A link that
  already exists is followed, so one out of a scratch folder is refused; a link the same call makes
  some other way than `ln` (`cp -a` of a link, `tar x`) is not seen. MCP tools get no scratch
  folder.
- After a `cd` the guard cannot follow (`cd "$X"`, `cd -`), a write to a relative path that may
  name the folder is refused, a repo's own `.claude/worktrees/` included (`cd "$X" && git
  worktree remove .claude/worktrees/x`): use the absolute path. So is an ordinary command that only
  names a `.claude` folder further in: git, gh, a test run, a formatter, a commit message. Use a `cd`
  to a written-out path, or none. After `command cd` the same holds for any folder: use a plain `cd`.
  The forms of git and gh that only read are to be let through by a later change.
- A write through a glob that starts with `*` (`rm ~/*.bak`) counts as one that may match
  `~/.claude.json`'s backups, though bash skips dot files there.
- Also a false positive, kept on purpose: glob-like text in a heredoc body (markdown `**x**`, a
  regex `[a-z]+x`) on a line that also names `.claude` or `.config`, even when python or `cat`
  reads the body. Python can hand such a word to a shell (`os.system`), and a copied script can
  run on the same line (`./x.sh`). Write the script with the Write tool and run it in its own
  Bash call; the refusal says so.
- `coven guard explain` exits 1 on an unreadable store even when the call would be allowed. The
  verdict line still prints.
- An inline `coven guard explain <command>` that names a target is refused inside a session, for
  the GM and a PM alike, because the guard reads the Bash line itself. Write the command to a
  file with the Write tool and use `--file`.
- `prod_guard.decide` takes about 1.65 s on a piped line of 20,000 braces (measured in the fix
  pass of the previous PR, the OpenCode guard's linear-time fix). The time is linear in the length
  of the line, with a large constant. Listed as a known gap, not fixed.
- The role-change rule reads the text of the command: a restricted session may read the session
  role variable (`printenv NAME`, `$NAME`, `${NAME:-x}`, `${#NAME}`), and setting or unsetting it is
  refused. It catches a direct or accidental change of the role, not a change through a name built
  at run time. It cannot see a name built from pieces of text (`X=COVEN_SESSION; unset
  ${X}_ROLE`, a replacement made from the value, `${NAME/#*/N}AME`, a brace expansion of a partial
  name, or the names a prefix expands to, `${!COVEN_SESSION_R@}`, also inside an offset's
  arithmetic) or a script written in one call and run in a later one. None was caught before
  either, and none is chased. The rule
  errs on the side of refusing:
  - A read must expand to the value of the variable or text made from it, never to its name. Allowed:
    `$NAME`, `${NAME}`, `${#NAME}`, and `${NAME` followed by a default (`:-` `-` `:+` `+` `:?` `?`),
    a trim (`#` `##` `%` `%%`), a replacement (`/` `//` `/#` `/%`), a case change (`^` `^^` `,` `,,`),
    an offset (`:1`, `:1:2`) or `@Q` `@E` `@U` `@L` `@u`. Refused: `${!NAME` in every form, `@A` `@K`
    `@k` `@a` `@P` (`${NAME@A}` expands to `declare -x NAME='pm'`, so `$_` holds the name), any zsh
    `${(flags)NAME}`, `${=NAME}` and `${~NAME}`.
  - `printenv NAME` leaves the name in `$_`, and only the shell itself can change its own
    variables, so the self-check stays allowed only on a line where every other command starts with
    a literal word that is not a bash or zsh builtin or reserved word (`SHELL_OWN_WORDS`), with no
    assignment word, function, parenthesis, backtick or `$` outside single quotes. So
    `printenv NAME; let x=1` and `printenv NAME; ls $HOME` are refused, while
    `printenv NAME; grep x f | wc -l` and `printenv NAME; awk '{print $1}' f` pass. A zsh
    module's builtins (`zstat`, `zpty`) are not in the list: they exist only after `zmodload`,
    which is.
  - A subscripted name (`${NAME[0]}`) and a mention in single quotes (`echo '$NAME'`) are refused.
- On Python older than 3.12 the production guard runs in a degraded mode (see the git-push limits
  above): it refuses every Bash and MCP tool call while the guard is on, reads no targets or
  approvals, and so only ever refuses more than the real guard.
- The hooks cache their bytecode: the first call writes `__pycache__` into the plugin's `hooks/`
  folder (`launch.py` runs a hook through the import system), so a call no longer recompiles
  3000 lines. This leans on the PM zone rules that already refuse a PM's writes under
  `~/.claude/plugins/`, and it gives nobody a new power: whoever can write the cache can write the
  hooks. Python checks a cached file against its source's mtime and size, so an edited hook is
  recompiled. An unchecked-hash `.pyc` skips that check, but writing one needs the same write
  access as editing the source. A `--plugin-dir` checkout is outside the PM zone (see the
  `--plugin-dir` limit above). A plugin folder that cannot be written (a read-only install) still
  works, at the old cost per call.
- A `python3` older than 3.4 rejects `-I` and exits 2: the call is blocked, and the old-Python
  fallback does not run (it needs the launcher's exit 86). Python 3.4 to 3.11 reach the fallback.
- The user's own terminal, outside Claude Code, is never guarded.
- `coven approve` compares a step with the list of known defects (`systems/defects.md`), and that is
  as far as it goes. Writing a finding on the list and choosing `unrelated` are still judgement: the
  command makes both visible and stops a step that is silent about a listed defect. A defect nobody
  wrote down is not caught. A defect on a system with no target in `guard.json` is only named in
  the report, never matched to a step. A defect line committed while `coven approve` runs is not
  seen. A list line with no `|` that does not start with a bullet or `D<n>` (`1. D1 open orders-db`),
  and any line inside the front matter, is read as prose and skipped.

## Guards: the shared lexing layer

pm-permissions, the production guard and the OpenCode server guard share one lexer cache, one brace
expander, one `SHELL_READERS` list and one wrapper table (`hooks/wrapper_commands.py`). That is
phase 1. The rest of the unification is phase 2 (task opencode-m2/6b), in three slices. Slice 1
closed four holes, slice 2 gave the three guards one test of whether a receiver runs its stdin
as shell commands (`wrapper_commands.runs_stdin_as_commands`), and slice 3a made the four guards
agree on how they read words and when stdin is run as commands, which closed the holes the two
earlier slices listed (the CHANGELOG lists what each closed). Slice 3b (one shell tree) is next:
the lines below marked "Slice 3b" are its work, and the rest are false refusals and gaps that
stay.

- Slice 2 left two things open, both false refusals and both pinned in the cross-guard corpus:
  - A quoted word shaped like a redirect, after a receiver, is read as a redirect, so it is
    refused when it is a plain argument: `echo 'git push -f origin main' | screen '<in' cat`
    (pm-permissions), `echo 'opencode db' | doas '<in' ls` (the OpenCode server guard). A false
    refusal, never an allow; one shell tree that tells a real redirect from a quoted word closes it.
  - The OpenCode server guard refuses a body piped into `parallel` given only input sources
    (`echo 'opencode db' | parallel ::: ls`), where the `:::` arguments, not the piped text, are
    the commands parallel runs. A false refusal, never an allow.
- Slice 3b: the production guard and the OpenCode server guard read only a pipe as the feed of a
  compound command, and neither reads what a shell inside an output process substitution is fed.
  Slice 3a took on the pipe alone (rule 1); the other feeds need the one shell tree. The push check
  for project managers reads more: a shell or `source` that is handed a process substitution, itself
  or through the group or loop around it, is refused when what stands in that substitution names git,
  gh or a push. The text of a here-string is judged as commands of its own. It does not follow every way a shell is
  fed: a file that reaches it through what stands around it, the input of a function the command
  defines, a shell inside another command's substitution, and a shell or a start-up file behind a
  word the check does not know still pass. It also refuses some harmless lines: a loop that runs a
  script on the files a git command lists, or a script that is given a git command's output as a
  file. Run the git command in its own call, and name the files in the next.
- Slice 3b: each guard still builds its own shell tree and its own Moves analysis (what a command
  writes, where it runs). The guards can still disagree on a command that none of the shared
  pieces covers.
- Slice 3b: pm-permissions keeps its own `_Scanner` in guard mode, and the production guard keeps
  its regex splitters beside the lexer.
- Slice 3b: the OpenCode server guard keeps its `Argv` reader and the `_crude` fallback it uses when
  `Argv` cannot read a text.
- Slice 3b: deny-secrets keeps its own word reader (it must never give up on a word, and
  `shell_words` gives up on `${` and `$'..'`). It moves to a sibling module of `shell_words` when a
  second guard needs the literal parts around an expansion.
- The production guard reads the words that start a compound command (`_compound_start`) from a
  prefix table that accepts more than the shell does (`| -p (sh)`, and `then`, `do`, `else` or
  `elif` after `!`). The table is stricter only: bash rejects those lines anyway. 3b replaces it.
- Timing, for 3b: the production guard is quadratic in the length of a wrapper chain. 8000 `chroot
  /r` words before a claude start take about 19 s, close to the 20 s deadline, and 5000
  `ionice -c 1` words take about 20 s; the same chains were that slow at ac27e24, before rule 4
  was wired into the guard. A call that passes the deadline is refused, the safe side, and no one
  types such a chain. The same holds for the other long lines: the production guard on `echo
  'opencode db' | env -S ...` repeated 8,000 times takes 21 to 22 s (over its 20 s deadline, so
  it is refused), pm-permissions on `| $x` repeated 8,000 times takes 16 to 17 s, and the OpenCode
  server guard on 8,000 nested `$(` takes about 9.3 s. All three took as long at 4f7961e. The
  OpenCode server guard is also quadratic in a chain of shell starters: `chroot /r ` repeated
  20,000 times takes 30 to 51 s, `sg g ` 20,000 times 14 to 17 s and `pkexec ` 40,000 times 33 to
  42 s (two machines), and it took as long at fad9fc1 (32, 14 and 36 s here); the call that passes
  the plugin's timeout is refused.
- Not planned: each guard keeps its own capability tables per program (what a program may read,
  write or run), its own hook entry, and, on pm-permissions' approval path, a plain `shlex` split.
  The approval path is a whitelist and stays as it is.

What slice 3a closed is no longer listed here (a pipe into a compound command, also across a
newline or a comment after the pipe, `doas` and the shell starters behind a wrapper, with no
command or with a shell given, also past a wrapper (`pkexec sh`, `pkexec env sh`, `chroot /r sudo
sh`, `sg grp -c sh`), `runuser -c`, `busybox login`, `chroot /r` and its family, the
production guard's `$(echo sh)` receiver, `eval` and glued `env -S`, and deny-secrets on quoted and
spliced names, short names, defaults and Grep and Glob braces). What is still open, and what 3a made refuse too much:

- Slice 3a refuses some harmless lines, only where a guarded body (a push, a claude start,
  `opencode db`) is on the line. A false refusal, never an allow (Ruling s3-2):
  - The production guard refuses `eval` with any `$` or backtick in its words, not only a
    substitution: `eval "$(ssh-agent -s)"` beside `claude -p hi` on one line. It cannot see the
    text eval runs.
  - The production guard refuses a piped receiver whose first word holds an expansion
    (`echo x | $HOME/bin/tool`), since it cannot name the program: it may be a shell.
- deny-secrets refuses some harmless lines, on any line, since it reads what the shell would make
  of a word:
  - `git commit -m` or `gh pr create --body` text that holds a spliced secret-like name
    (`git commit -m "see .e${y}nv"`): the message is data, but the name in it is refused all the
    same. An unquoted heredoc body is read as shell text, so a name in it is refused too.
  - A word cut at an expansion: a start or an end of a secret name (two or more characters) next to
    an expansion, though the word means no secret: `${x}nvm`, `${dir}env`, `${x}sh`, `.s$n`, `.e$x`.
- deny-secrets lets some spellings of a secret name through. An expansion at the edge of a name
  could be anything, and refusing every such word would refuse `$base.$ext`:
  - a name with a name character after the expansion (`.e$y.txt`, `.e${y}x`);
  - a variable glued to the name (`$d.env`, where `d` ends in `/`), which the word rule passes
    when the raw text test misses it too;
  - an expansion beside one literal character (`.$y`), and a literal that does not start the name
    (`x${y}nv`).
  The module's docstring lists the same.
- deny-secrets does not expand a glob that matches a secret name, so `cat .en?`, `cat .e?v`,
  `cat .en[v]` and `cat .e*` pass; only the braces of Grep's `glob` and Glob's `pattern` are
  expanded. The shell would match the secret name for each of them.
- deny-secrets reads a default (`${x:-.env}`, `${x-.env}`, `${x:=.env}`, `${x=.env}`) as the text
  the shell gives when `x` has no value, so a non-secret default (`${x:-foo}`) stays allowed; the
  value `x` may hold is any text, so a name it spells is read only by the rules above. A short
  name (`ENV~1`) is read when its `~` and at least two letters of the name are written out
  (`E${x}V~1`, `EN$x~1`); one with fewer letters (`E$x~1`) is not. An indirect default
  (`${!x:-.env}`, `${!x-.env}`) is not read as a default, so its word is not read as text and the
  name passes.
- deny-secrets cannot always tell where a `$(...)` group closes: a `case` inside a bracket of it
  (`$( (case a in a) :;; esac)2>&1)`) or a `<<` in it. It then reads the rest of the word as any
  text, which refuses a literal start of a name before it (`.e$( (case a in a) :;; esac)2>&1)nv`)
  and may refuse a harmless word that starts the same way (`.e$(: <<X` ... `)x`).
- pm-permissions, guard mode: a wrapper the guard does not walk but has an option table for (the
  `WRAPPER_SYNTAX` entries `doas`, `setsid`, `flock`, `ionice` and the like) is read through that
  table. An option the table does not know stops the reading and is refused. A wrapper with no table
  at all is refused whatever follows it. A table whose operand count is off, or that lists an
  option as valued when it is not, makes the guard judge the wrong word as the receiver; no such
  case is known since 3a (`| busybox login` was one).
- The OpenCode server guard has no deadline of its own. A long chain of `screen -X` words makes
  its reading slow, and the time grows about with the fourth power of the length: `screen -X`
  repeated 50 times before `ls` takes about 1 s, 100 times about 14 s and 200 times about 210 s,
  at 624625b and now alike. A chain of `su -c su` words is also slow,
  and reading each command twice (Ruling h-12) makes it slower: a body piped into 500 `su -c`
  words before `su` takes about 5.3 s (4.9 s before), 999 words about 21.4 s, and the worst case
  found, 999 `env -iS su -c ` before `su`, about 24.1 s (17.0 s at 624625b); the time depends on
  the machine. All of them reach the plugin's 5 s timeout (`opencode/src/guard.ts`), the only
  bound, and a call that reaches it is refused.
  A chain of 5,000 `sudo -nu x` words is refused in about 0.05 s: the walk stops at the 16th
  wrapper (`MAX_UNWRAP`), so the chain is no longer read to its end.
- The shared `-c` test fails closed, so it refuses some harmless lines, only where a guarded body
  (a push, a claude start, `opencode db`) is piped into the shell. A false refusal, never an
  allow:
  - an expansion anywhere in the string (`su -c 'ls $x'`, `sh -c "$(cat)"`), a string nested more
    than 8 deep, and a bare `bash -c` with no string;
  - the production guard's cut at a quoted `;` (`sh -c 'ls; ls'` reads as a string it cannot
    follow) and its read of an empty string (`sh -c ''`);
  - a `-c` cluster with a character that is no letter (`bash -c5`);
  - an empty quoted word where a command is due (`nice ''`, `sh -c "env ''"`);
  - `xargs` or `parallel` in the string that runs a wrapper, `ssh` or a shell
    (`su -c 'xargs ssh host'`, `sh -c 'xargs sh -c "echo hi"'`), or has an option the table does
    not list (`xargs -e`).
- The OpenCode server guard refuses a command under more than 16 wrappers, plain or piped: 17
  `nice` words before `ls` with nothing fed to it are refused too, though harmless.
- The OpenCode server guard reads every command twice: as the programs read it (a cluster letter
  by letter, every `env` split string split) and as it did before (a cluster as one flag, and only
  `-S`, `-SX` and `--split-string` split). It refuses when either reading does, so a refusal of the
  old reading does not turn into an allow, and its false refusals stay:
  - a shell after an `env` string given in a cluster that holds `S` or a shortened long option,
    with something piped in (`echo x | env -iSX sh`, `echo x | env --split=X sh`): env runs
    `X` and gives it `sh`, the old reading ran `sh`; and a variable there
    (`env --split 'A=1 sh' $x`);
  - a program the old reading took as one word or after a cluster, in a folder that holds coven's
    files or the profile (`env -C dir -iS 'ls -l'`, `cd dir && env --split 'ls -l'`,
    `cd dir && sudo -nu x ls`): `ls -l` and `x` are no program that only reads.
- The wrapper table's entries for `strace`, `ltrace`, `parallel`, `doas`, `busybox`, `unbuffer`,
  `bunx` and `pnpx` come from upstream pages or help text, because these programs' man pages were
  not on the machine that wrote them. The other entries cite a man page or upstream source.

## coven memory adopt

- A hand-written `INDEX.md` is rebuilt; the store's history and the backup keep the old one.
- A kill mid-commit leaves a dirty tree, and a re-run refuses until you reset it
  (`git -C <store> status` shows what).
- Adopt was not tested on case-insensitive filesystems.

## coven memory search

- The search reads the entries as they are on disk, not as they are committed, so an entry that is
  not committed yet is found.
- It matches letters, not meaning. A lesson written in other words than the ones searched is
  missed; search again with other words before you say there is nothing.
- The secrets guard sees the search as a command: a word it refuses (`.env`) is refused in a search
  too, and the search does not run.
- `coven memory search claude-code` is refused for a project manager: the production guard reads
  the command as written, and the package's name falls under the rule on installing Claude Code.
- The production guard reads the words of a lone search as data, so a live system's name in it is
  not refused. A search next to a pipe, a redirection, a `$`, a `~_` (zsh's last word), an unquoted
  bracket (`shop[db]`; quoted, it passes) or a command that writes a file is read whole, and a live
  system's name in it is refused. A character range like `{A..z}` can produce the underscore in
  `~_`, so the guard also reads lines with character ranges or names like `~user_name` whole.
  Search by itself, with plain words.
- Under OpenCode, a session whose working folder is coven's own checkout has its search refused by
  the server guard: `coven` is not a program that only reads, and that checkout is read-only to any
  other line. Search from a project folder or from a worktree under `.claude/worktrees/`.

## aquelarre

- The mod API is early access. aquelarre follows it as Claude Code ships it, and a release can
  change it.
- The mod's types are checked through `claude plugin validate --strict`. CI does not run `tsc`:
  the engine lays the types only for a live session.
- Its tests run with `claude plugin test`. aquelarre was tested from Claude Code 2.1.325 (the CI
  pin stays there). On 2.1.224, coven's minimum, the dependency installs but the mod cannot load:
  `validate` rejects its hooks file and `plugin test` does not exist. `coven doctor` warns below
  2.1.325.
- format, lint and coverage are `n/a` for a mod: it has no Node toolchain, and `claude plugin
  test` reports no coverage. The check prints `n/a` for them on the mod, never for a Python or
  TypeScript project.
- Disabling or uninstalling coven leaves aquelarre on. `claude plugin prune` removes it.
- Whether `coven` is on the mod's `PATH` rests on the plugin's `bin/` joining it; a live session
  confirms it, and a lookup through the installed plugins file is the follow-up if it does not.

## Checks and platforms

- The install smoke job (`.github/workflows/install-smoke.yml`, run by `ci/install-smoke/run.sh`)
  builds a clean Debian container with Claude Code at the pinned version, runs
  `claude plugin validate . --strict`, adds the checkout as a marketplace, installs superpowers and
  coven, and runs the installed `coven doctor` and the toy walkthrough. It makes no model call and
  has no API key. Its first CI run (2026-11-14, Claude Code 2.1.325) installed the plugin.
  - It is not hermetic: superpowers comes from the official marketplace over the network, and
    `uv sync` downloads the toy's tools, so an outside release or an outage can fail it.
  - It does not prove that hooks, skills and agents load in a session; that needs a model session
    and stays in the manual acceptance run.
  - Plugin install could ask for a login a container does not have; the first run showed it does
    not. If install ever fails and the switch below is unset, the script
    logs `FALLBACK`, raises a warning annotation on the run, and proves only what
    `claude plugin validate` and the checkout's own `bin/` prove (loading the plugin with
    `claude --plugin-dir` needs a session, so it is not part of the job). A fallback run is green
    but says nothing about the install itself. Adding the checkout as a marketplace never falls
    back: that failing is a coven bug.
  - The switch `COVEN_SMOKE_REQUIRE_INSTALL=1` makes a failed install fatal. The workflow sets it:
    the first CI run (2026-11-14) installed the plugin in the container. Unset it to allow the
    fallback again.
  - The plugin structure test also checks the manifests, the hooks file and the agent frontmatter,
    and runs `claude plugin validate` only on a machine that has `claude`.
- The sweep for processes that leave their group is Linux only (a child subreaper), and it runs on
  the test side only. The CLI, the hooks and the checks kill the group and do not sweep. Elsewhere
  the group kill is all there is, and the `no_orphans` fixture cannot see an adopted process.
- A process that calls `setsid` leaves its group, so the group kill misses it. A test run's sweep
  still takes it. Coven's own runtime, hooks and checks have no sweep, so a tool that detaches on
  purpose outlives its call.
- A parent killed by SIGKILL (the OOM killer, `kill -9`) leaves the groups of its reaped children
  running: no handler runs, and each child leads its own session, so nothing else reaches it.
  While a runner waits it handles TERM and HUP (the group is killed, then the parent dies by the
  signal as before), so `timeout`, a closed terminal and a CI cancel are covered. The runners
  are the CLI's `proc`, the hooks' `hook_support` and the check's `check_stages`; the memory
  pre-commit hook and the OpenCode plugin's `reaped.ts` and `guard.ts` do not install handlers
  (git calls of a few milliseconds each, and a plugin that runs inside OpenCode's own handlers).
  `coven opencode serve` is guarded only while it starts; once it is up, `serve stop` ends it.
- Windows is untested. Linux, macOS and WSL 2 are the target platforms.
- Setup rewrites a settings file as JSON with 2-space indent, so a hand-made layout is not kept; the
  backup beside the file holds the original.
- Claude Code is the main target. OpenCode 2.3.2 is partly supported through `coven opencode` (see
  the OpenCode section below and [opencode/README.md](../opencode/README.md)). On Codex CLI 0.179.0
  coven has skills, roles, the shared memory and a production guard, and no managers (see the Codex
  section below).

## Codex

`coven codex setup` installs seven skills, four roles and three hooks in a Codex home: one gives a
session the shared memory, one writes down its role, and one is the production guard. A person can
also install a copy of the last two that belongs to root. The steps are in
[codex/README.md](../codex/README.md). There are no general or project managers on Codex.

### The guard hook of the plugin

It holds in a session that means no harm. Codex runs without it, and says nothing, after any of
these:

- A flag or a profile: `--disable hooks`, `--ignore-user-config`, `-p`.
- The config of a trusted project, which can switch hooks or plugins off. `coven codex doctor` names
  that only when you run it in the project's folder.
- The plugin removed or switched off.
- A missing review. Nothing is guarded until you review the hooks with `/hooks`: after the first
  install, and after each release that adds a hook.
- A session that was open before the review. It stays as it was.

After an update of coven that changes a file of the plugin, Codex skips the hook or refuses the call
until you review it again, and doctor fails until then.

Text typed into a running terminal reaches no hook. A command that starts a shell is judged, and what
the session then types into it is not.

### The managed guard hook

The copy in `/etc/codex` runs in every session of every user of the machine, whatever the session's
flags and config say, and it switches terminals off, so nothing can be typed into a running command.
With it doctor says `best effort`, because this stays open:

- Sessions, app-servers and daemons that were running before the copy was installed.
- A session that can become root: passwordless `sudo`, or a `docker` group.
- Another Codex version, or another build of it, that treats `/etc/codex/requirements.toml` in
  another way. The checks are from Codex CLI 0.179.0.
- A private mount namespace (`bwrap`, `unshare`), in which a session starts a Codex that sees another
  `/etc`.
- coven's config and the memory store with its `guard.json` and approvals. They are your files, and a
  session outside the sandbox can write them.
- A Codex started with another `HOME`, as in `HOME=/tmp/x codex exec hi`. Its hook reads coven's
  config from that folder, so the guard can be off in it. A session with a role is refused `codex`,
  but not a program that starts Codex under another name.
- The checkout that prints the install command. The command holds the hashes of that checkout's
  files, so it proves that nothing changed after doctor read them, not that they were good. Run
  doctor from a coven you trust.
- The libraries of `/usr/bin/python3`. Doctor checks the interpreter and the folders above it, not
  the folders it imports from. Where a group may write one of those (`/usr/local/lib` belongs to
  `staff` on Debian), a member can add code that runs in the hook.
- The shell that starts the hook: see "What runs outside the sandbox" below.

The copy also writes a small file per session in the home of every user of the machine. A person who
never installed coven gets a project manager's limits when they resume a session that is older than
the copy; a new session does not have them.

An older copy keeps its older rules, so doctor reports `Guarded production: unsupported` and fails
until the copy has the files of the coven that runs. Without the folder `/etc/codex/coven`, the
requirements file makes Codex refuse every call of every user: remove the file first.

### What neither hook sees or stops

- Another hook that runs before a call can return a changed one. That one runs, and the guard judged
  the first. Doctor names those hooks and does not fail for them.
- `shell_environment_policy.set` gives commands other variables than the guard's own, `PATH` and
  `HOME` included. Doctor names the variables, never their values.
- An MCP tool counts as production only by the name in `guard.json`. A server that is registered in
  Codex under another name than there is not recognised. That includes a name Claude Code gives a
  plugin's server, `mcp__plugin_<plugin>_<server>__<tool>`: add the name that Codex uses.
- Hosted web search, MCP Apps calls and MCP resources raise no hook. That was read, not tried.
- A patch is read when it is the call, or when nothing but a `cd` stands before it in the command
  line. These pass as plain commands, and their files are not checked: a call that shows one good
  patch and also runs `apply_patch < other.patch`, `find -exec apply_patch`, `$(which apply_patch)`,
  and a patch started from python's `subprocess`.
- A command line of about 128 KiB can be refused though it is harmless: the guard stops after 20
  seconds.
- With `danger-full-access` nothing keeps a session from writing the store, coven's config, the
  Codex home or the hook of the plugin. The guard still judges the calls it sees.
- In a session with a role, the guard refuses `codex` by that name, and the npm package
  `@openai/codex`. A program that starts Codex under another name gets through: a copy of the binary
  or a link to it, or an IDE that holds its own. So do the forms that get through for `claude`: a
  package runner's own command (`pnpm exec codex`, `npm exec codex`, `pnpm dlx codex`), a name set
  earlier in the line (`c=codex; $c exec hi`, an alias) and `find -exec`.
- The other way round, it refuses a session with a role some lines that only name the folder or
  coven's subcommand, as it does for `claude`: `sh -c 'coven codex doctor'`.
  `uv run pytest tests/codex` and `coven codex doctor` pass. A line that sets a variable to the path
  of such a folder is refused too, even to list it. A line that runs the tests in such a folder with
  a variable or another program around them may still be refused.
- A session with a role keeps it when it is resumed or forked without `COVEN_SESSION_ROLE`. `/clear`
  and `/new` in that resumed session start another, empty one without a role, as a new `codex` would.
- A plain session that is resumed with the variable keeps the role once coven has written it down, at
  the start or else at the first call. It is plain again without the variable when neither happened:
  no hook of coven ran and no call was judged, or coven could not write the file. In the second case
  it warned at the start, and refused every call made with the variable.
- Nothing stops a session that should have a role and has none, such as one that joined a daemon
  started without the variable. The line `coven: restricted session` after the first message is the
  only sign, so its absence is yours to notice.
- The roles on record are files of yours, in `codex-threads` next to coven's config. The guard refuses
  a session with a role a command that names them. It does not see what a script writes, and the
  sandbox stops that script only while it runs inside the sandbox and the folder is closed to the
  session. The folder is open with `danger-full-access`. It is open with `workspace-write` too when
  the session starts in your home folder, in coven's config folder or a folder inside it, or in
  another folder that holds it, and when `writable_roots` or `--add-dir` covers it. A command that
  you approve outside the sandbox, or one that a rule allows, such as an interpreter, runs outside
  it. In each of these cases a script could turn a restricted record plain, and the session would
  have no limits once it is resumed without the variable.
- coven never deletes a role on record. A session without one, such as any from before coven kept
  them, gets a project manager's limits when you resume it, though you never gave it a role.
- In a home on a filesystem without hard links coven cannot record a plain session, so each session
  there warns at the start and has a project manager's limits.
- The guard runs the first `git` of its `PATH` to read `guard.json` and the approvals: in Claude Code
  that is the session's `PATH`, on Codex the fixed one of both hooks (`/opt/homebrew/bin`,
  `/usr/local/bin`, `/usr/bin`, `/bin`). Nobody checks who owns that `git` or its folder, and a
  replaced one could give the guard a false `guard.json`.

### What runs outside the sandbox

- Codex runs outside its sandbox, without asking, the hooks you reviewed, coven's included, and the
  commands a rule allows. coven's hook and the line of its rule take their programs from fixed
  system folders. What starts them does not: with a login shell other than bash, zsh or sh (fish,
  say) Codex takes the first `bash` on the `PATH` it was started with, so a session that can write a
  `PATH` folder in front of that `bash` can run code outside the sandbox in the next session. A
  program planted in such a folder also runs when you type its name. `coven codex doctor` fails in
  that state, for the `PATH` of the terminal you run it in.
- A shell reads its startup files before the command: the rule's line is by default run by a login
  shell, which reads your profile files, and zsh reads `~/.zshenv` for every command. A program one
  of those files names without a path is taken from Codex's `PATH`, so a planted one runs outside
  the sandbox. Your other reviewed hooks take the programs they name without a path from there too.
  Doctor checks the `PATH` folders up to the first one that holds `bash`, for the terminal you run
  it in; it does not see a program that `PATH` finds only in a later folder, or what your startup
  files themselves run.
- A planted `bash` also skips the guard hook or answers for it, the managed one too. The
  [probe](../codex/probes/README.md) has both cases. So doctor calls neither hook active while its
  check of that `bash` fails or cannot be made.
- Doctor counts as writable the current folder, `/tmp`, `TMPDIR` and the `writable_roots` of
  `[sandbox_workspace_write]` in your Codex `config.toml`. It does not see folders added by
  `--add-dir`, by a profile or `-c` given at start, by a permission profile (`default_permissions`)
  or by the config of a project or of the machine.
- The rule for `coven memory save` and `sync` lets a session commit and push the text of any file it
  can read, without asking.
- A `systems/guard.json` committed in the store while `coven memory sync` is already pushing can still
  be pushed: `sync` looks for a guard before and after its fetch, not during the push.
- That rule names one command line, with a fixed `PATH` and coven by its absolute path, so a
  `coven`, `python3` or `git` planted on the session's `PATH` stays in the sandbox (a planted `bash`
  and the startup files are the cases above). It still trusts the other variables of the environment Codex was started with (`HOME`, `GIT_*`).
- A session that can write what the line runs can change what runs outside the sandbox: one started
  in your home folder can rewrite the shim in `~/.local/bin`. Doctor looks at the path of the shim
  or `coven` it names, at the plugin or clone that starts from there, and at the clone a shim was
  written from. It also looks at the memory store, coven's config, the list of installed plugins,
  your global git config, `~/.ssh/config` and the startup files of bash and zsh. It does not see a
  change made before you run it, except to `bin/coven` itself, or the files and programs those
  configs name (git's `include.path`, ssh's `Include`, what a startup file sources, gpg's own
  config), the libraries of `python3` and `git`, or the machine's config in `/etc`.
- A rule that allows an interpreter (`python3`, `bash`, `sh`, `node`) lets a script write the store
  in any session the rule applies to.
- `coven codex doctor` asks Codex about a few commands, not about every one. A rules file can let
  more out in a way it does not ask about, for example a rule for another program's full path or for
  an interpreter by its full path.
- Doctor also reads the `.codex/rules` of the folder and its parents up to the repo's root when Codex
  does not trust the project and so ignores them: `Store writes: without asking` can then be wrong.

### Setup and roles

- `coven codex setup --undo` leaves the rules file, the managed copy, and Codex's trust entries in
  `config.toml`. It prints how to remove the first two.
- In Claude Code the production guard keeps a project manager from `coven codex setup` and from
  writes of `config.toml` and `hooks.json`, in the Codex home (`CODEX_HOME`, by default `~/.codex`)
  and in any `.codex` folder. It does not protect the rest of that home, such as the plugin cache
  and the rules files. It does not protect a project's `.codex/rules` either, on Claude Code or on
  Codex.
- Role files inherit the parent's sandbox and approval settings. The explorer and the reviewer are
  told not to edit; nothing enforces it.
- While any other marketplace in the Codex configuration is broken, `codex plugin marketplace list`
  fails, and so do setup, doctor and undo. Undo then points to that command.
- No test runs the roles with a model. One manual run on 2026-12-22 (Codex CLI 0.179.0) made a direct
  change and one delegated to the implementer and the reviewer. The explorer, the final reviewer and
  a review that finds something were not tried.

## OpenCode

What `coven opencode` does not do, or does not know. The install steps are in
[opencode/README.md](../opencode/README.md#install).

- Context limits: OpenCode 2.3.2 assumes 200000 tokens of context and 32000 of output for a gateway
  model with no limit set, so a model with a smaller window can overflow before OpenCode compacts.
  Give each gateway model its real window with `coven opencode setup --limit ID=CONTEXT[:OUTPUT]`
  (see opencode/README.md); setup and doctor warn about a litellm model with no `--limit`.
- Every `shell` and `webfetch` call asks. A headless `opencode run` rejects the ask, so it cannot
  use shell.
- Only part of the production guard runs on OpenCode, and aquelarre does not. Every session runs
  deny-secrets and the server guard; a PM and its role agents also run pm-permissions and a
  deny-only production guard, which refuses every call that reaches a target in the store's
  `systems/guard.json`. The GM session has no production guard. With no `guard.json` in the store
  the guard is off, and with one that has no targets it has no targets, so either way a PM's own
  text is the only barrier to a production step. A PM tree still meets the guard's restricted
  rules (no writes to the store or coven's config, no `coven setup`, `coven codex setup` or
  `coven approve`, no remote command whose host is not written out), and a `guard.json` that is not
  committed makes the guard refuse every Bash and MCP call of a PM.
- The server guard reads the words of a shell command, and some spellings of a closed path get
  through: one glued to a short option; one with a space in it, quoted or escaped; one read after a
  `cd` over a link and then up; one read after a `cd` into a folder with brackets or parentheses in
  its name, or that goes through a folder with parentheses; a glob that climbs by matching `..`; and
  a last name made of a bracket set and `*`, when it matches a link to a closed place. It also
  misses some redirects in a command of several lines.
- The server guard can miss a program that is looked up at run time, when a line it cannot read
  follows in the same command.
- The server guard refuses any path that goes by a process's own link, a harmless read included
  (`ls -l /proc/123/cwd`, `readlink`, the Read tool). Write the folder's own path.
- Approvals and the guard-on flow are not on OpenCode; they are planned for M3. Until then the
  manager follows the No guard flow: every `PROD-STEP` goes to the user, and the GM runs it after
  the user's yes.
- OpenCode 2.3.2 has no plugin-side archive. `coven_pm_stop` with `archive: true` hides a PM from
  `coven_pm_list` by a `coven.archived` metadata flag and does not archive the session in
  OpenCode. `coven_pm_list` with `archived: true` shows hidden PMs and PMs archived in OpenCode,
  and a resume clears the flag. A PM archived in OpenCode itself is not resumed: unarchive it there
  before a resume.
- OS isolation of PM shells (their own user, PID and mount namespaces) is built. Its limits:
  - There is no network namespace: a PM's shell reaches the network, which is how it pushes.
  - Non-shell tools (file tools, MCP) run in the server process, outside the namespaces.
  - The role queue has a mixed race: a GM shell started in the same instant as a PM's shell, with
    the same command and folder, can run isolated once. Two such PM shells can file a tree under
    the other PM.
  - OpenCode 2.3.2 moves a timed-out shell to the background and does not kill it. Its tree lives
    until `coven_pm_stop` of that PM.
  - Trees started before the plugin wrote pid records have no record and are not reached by a stop.
  - A record that cannot be compared is reported as a stale record: when the server cannot read the
    `exe` or `cmdline` of its process, the record is skipped and nothing is killed.
  - The pid records of a PM that is never stopped stay in their folder until the next stop of that
    PM.
  - The unsafe direction of the role queue: OpenCode 2.3.2's shell event carries only the command,
    the folder, the env, the shell and a timeout, with no session or call id. A `!` shell of yours
    with the same command and folder as a PM's waiting call can take that call's queue entry, and
    the PM's shell then starts with no role and runs unwrapped (not isolated) once.
  - Linux only: on macOS a PM's shell refuses, and the doctor says so.
  - A stop checks a pid and then kills it in two steps (Node has no pidfd), so the check-then-kill
    is not atomic.
- The copied superpowers skills keep Claude Code's tool names in their text.
- Superpowers skills come from the v7.0.2 clone that `coven opencode install` fetches with `git`,
  or from Claude Code's superpowers plugin. With neither, a step that loads one is skipped. Only
  v7.0.2 is supported; a newer superpowers needs a coven release that moves the pin. Setup uses
  any `superpowers/v7.0.2/skills` folder in the profile: the pin checks the download, not later
  edits to the profile, and setup does not re-verify it (running git there would run the clone's
  own `.git/config`).
- Coven runs from a full copy of the repo (a git clone), not an installed wheel: `opencode/` and
  `hooks/` must sit beside `src/`, and `coven opencode` refuses to start without them. Moving the
  clone breaks `covenRoot` and the deny-secrets guard until `coven opencode setup` runs again, and
  breaks the shim's fallback until `coven setup --shim` runs again.
- Tested on Linux and WSL 2 with Node 24 only. No CI job installs the real OpenCode: the
  end-to-end run needs `unshare` and a 2.3.2 binary.
