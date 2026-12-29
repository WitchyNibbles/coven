# Coven for native Codex (development)

This is the native development package for Codex CLI 0.179.0 on Linux.
It uses Codex's own plugin installation, skills and custom agent files.
No Claude Code installation, separate model gateway or login is required
if your Codex CLI already works.

Supported skills: `ceo-review`, `clean-code`, `grill-me`, `office-hours`,
`project-standard`, `shared-memory` and `native-development`. The
project-standard and shared-memory skills require the Coven CLI. The
development skill can use direct work or native subagent orchestration.
The existing Claude Code SDD scripts and GM/PM lifecycle are not yet part of
this package. The production guard is, with the limits
[below](#production-guard).

## Install from a checkout

Run these commands from the Coven repo root with its Python CLI available.

```sh
coven codex setup
coven codex setup --yes
coven codex doctor
```

Setup without `--yes` makes no changes. It lists the Codex configuration
directory and the resources it intends to install; with `--undo` it lists the
resources the ownership record says Coven owns.
Setup uses the native plugin marketplace and install commands. It installs
the separate namespaced role files in `$CODEX_HOME/agents` (default
`~/.codex/agents`). A collision with a different role file or marketplace
source stops setup before installing anything. Existing identical resources
are preserved and excluded from the ownership record.

In Claude Code, when the production guard is on, it refuses `coven codex setup`
to a project manager. `coven codex doctor` is allowed.

Open a new Codex session and select `$coven:native-development` for an
assigned development task. For delegated work, the native roles are
`coven-explorer`, `coven-implementer`, `coven-reviewer` and
`coven-final-reviewer`. The session can select these roles when its
native subagent tools are enabled. The roles leave model and effort
selection to Codex. The explorer and reviewer instructions prohibit edits,
but Codex custom role files inherit parent sandbox and approval settings.
For an independently enforced read-only review, use a separate read-only
session.

Only the user should invoke `$coven:grill-me`. Its Codex skill metadata
disables implicit invocation.

Doctor verifies the local native marketplace registration, enabled plugin
and cached content, role file digests, and ownership record if present.
It also reports on [shared memory](#shared-memory) and on the
[production guard](#production-guard), and it reports persistent GM/PM as
unsupported.

## Shared memory

A Codex session can use the same memory store as your Claude Code sessions.
You need `coven` on `PATH`, Python 3.12 or later as `python3`, and a store;
`coven memory init` makes one. The hook looks for `python3` and `git` only in
`/opt/homebrew/bin`, `/usr/local/bin`, `/usr/bin` and `/bin`, so the first
`python3` in those folders has to be 3.12 or later. Without a `git` there, the
memory block names the project by its folder, and `coven codex doctor` says so.

The package has three hooks. Two run at the start of a session: one gives the
model the indexes of the store, the other writes down the
[role of the session](#sessions-with-a-role). The third is the
[production guard](#production-guard). None of them does anything until you
review it: Codex skips a plugin's hooks until then, so a session is not guarded
until reviewed. After setup:

1. Open `codex`, run `/hooks` and review coven's hooks.
2. Start a new session. Sessions that were already open stay as they were.

An update that changes any file of the plugin asks for the review again. Until
then doctor fails, and Codex skips the hooks or refuses the calls. A hook that a
new release adds is skipped, so nothing it guards is guarded until reviewed.

`coven codex doctor` prints `Shared memory: active in sessions started from
now on` when Codex will run the hook with a new enough `python3`. Otherwise it
prints `Shared memory: not active` with the reasons, and exits 1. It asks
about your Codex home and the folder you run it in, so run it inside a project
to check that project: a trusted project can switch hooks or plugins off in
its own config. Of the store it checks only whether its guard is on; `coven doctor`
checks the rest.

## Production guard

Before each command, patch and MCP call, a hook asks the same guard as in Claude
Code. It refuses a call that reaches a target in the store's
`systems/guard.json` without a live approval, and every call it cannot read.

The guard and most limits of a role need a guard set up in the store
(`systems/guard.json`). Without one the hooks run and let production calls
through. The [main README](../README.md#production-guard) says how to turn it on.

The hook also refuses reads and copies of `.env` files, of `.ssh` folders and of
the two login files (Claude Code's `.credentials.json` and Codex's `auth.json`),
by a command or by the image viewer, with or without a guard set up. It refuses a
patch of a `.env` file or of a file in `.ssh` too. The managed copy does so for
every user of the machine, those who never installed coven included.

The hook comes in two forms:

- The plugin's, which setup installs and you review. A session can get past it:
  with a flag or a profile, through a trusted project's config, or by typing into
  a terminal.
- The managed copy in `/etc/codex`, which belongs to root and needs no review. It
  runs for every user of the machine, whatever the flags and configs say, and
  switches terminals off. It also writes a small file per session in the home of
  every one of them. A person who never installed coven gets a project manager's
  limits when they resume a session that is older than the copy; a new session does
  not have them.

coven never runs `sudo`. `coven codex doctor` prints the command that installs the
managed copy, with the hashes of the files in it. Read it and run it yourself. It
stops at the first failure and leaves the copy that was there alone. It also stops
when `requirements.toml` got another text since doctor looked. After an update of
coven doctor prints a new command: run that one too. It needs Linux and Python 3.12
or later as `/usr/bin/python3`.

When `/etc/codex/requirements.toml` already holds other text, the command leaves
the file alone and doctor prints the text to merge into it. Until you add it doctor
fails, because nothing starts the copy yet. Put the lines in the tables the file
already has: a second `[features]` table does not parse, and a file that does not
parse stops Codex for every user. The file must be readable by all.

| Doctor prints | Meaning |
| --- | --- |
| `Guard hook: not active` | the reasons follow; doctor exits 1 |
| `Guard hook: active in sessions started from now on, but it can be skipped` | the plugin's hook runs; the next line says what skips it |
| `Managed guard hook: not installed` | Codex reports no managed hook of coven's, and `/etc/codex` holds none; the install command follows, unless `/usr/bin/python3` is missing or too old: the hook would then block every user |
| `Managed guard hook: has problems` | Codex does not start the copy that is in `/etc/codex`, or reports another hook than coven's, the files are not this version's, or others than root can write them; doctor exits 1 |
| `Managed guard hook: active in sessions started from now on` | it is right |
| `Managed guard hook: unknown` | Codex did not answer, or you may not read `/etc/codex`; doctor exits 1 |
| `Production guard: off (<reason>), so the hooks let production calls through` | no guard is set up; doctor does not fail for this alone |
| `Production guard: off (<reason>), though guard.json is committed; run coven setup --yes` | the store has a guard and nothing switches it on; doctor exits 1 |
| `Production guard: unknown; <reason>` | coven's config cannot be read, or the guard cannot be checked; doctor exits 1 |
| `Guarded production: unsupported` | there is no managed copy to rely on, or the guard is not on |
| `Guarded production: best effort, see docs/known-gaps.md` | the managed copy is right, the guard is on, and a session cannot choose the shell that starts the hook |
| `<hook> can change a call after coven judged it` | another hook of yours can return a changed call, which the guard does not see |
| `commands in <folder> get their own <names>` | the Codex config sets these variables for commands, not for the guard |

### Sessions with a role

A session started with a role is judged by a project manager's limits as well: no
writes to the store, coven's config or the Codex home, and no push to `main` or by
force. The limits on pushes always hold. The others need, as the guard does, a guard
set up in the store. Start one with:

```sh
COVEN_SESSION_ROLE=pm codex --no-daemon --sandbox workspace-write
```

Your first message starts the session, and under it Codex must show the line
`coven: restricted session (role 'pm')`. Take a session without that line as not
restricted, and stop it. One cause is a missing `--no-daemon`: the TUI can then join a
daemon that was started without the role, and opens a plain session.

Keep the `workspace-write` sandbox, and start the session in the folder of a project.
The guard judges the text of a command, so it does not see what a script writes. The
sandbox stops a script that writes coven's config folder, where the roles are on
record, unless something opens that folder to the session or runs the script outside
the sandbox. The cases we know:

- `danger-full-access`
- a session started in your home folder, in coven's config folder or a folder inside
  it, or in any other folder that holds it
- `writable_roots` or `--add-dir` that covers it
- a command that you approve outside the sandbox, or a rule that allows an interpreter
  (`python3`, `bash`, `sh`, `node`)

There a script could turn a restricted record plain, and the session would have no
limits once you resume it without the variable.

The guard also refuses such a session `codex` itself (`codex --version`
excepted), and writes of `config.toml` and `hooks.json` in any `.codex` folder
and of anything under `/etc/codex`.

A hook writes the role down when the session starts, in a file per session in
`codex-threads`, next to coven's config. So the session keeps its limits when it is
resumed or forked without the variable, and so do its subagents. `/clear` and `/new`
start another, empty session, which has the limits only when `codex` was started with
the variable.

`coven codex doctor` prints `Session roles: recorded in sessions started from now
on` when Codex will run the plugin's hook, no session can choose the shell that
starts it, and the folder of the files can be written. Otherwise it gives the
reasons and exits 1. The first line then says `Session roles: not recorded`, or, when
only the plugin's hook has a problem and the managed copy is active, `Session roles:
recorded by the managed copy in sessions started from now on, not by the plugin's
hook`.

A plain session that you resume with the variable gets the limits, and keeps them
once the role is in its file. The hook writes it there when the session goes on. If
that did not happen, the guard writes it at the first call. When coven cannot write
the file, it warns you at the start and refuses every call made with the variable,
naming the file. Put that right, and then make one more call in that session, or
resume it with the variable. Until coven has written the role down, the file still
says plain, and the session has no limits if you resume it without the variable.

A session with nothing on record gets the limits too, and a refusal that comes
from one of them says so. That is any session from before this release, or from
before you reviewed the hooks, when you resume it. Start a new one to be without
limits. When a record is damaged, coven refuses every call of that session and
names the file.

coven never deletes these files. Each is one short line. Deleting the file of a
session with a role does not free it: without the variable it then has no record, so
it still gets the limits.

These limits are best effort. A write of a project's `.codex/rules` and a Codex
started under another name are let through.
[Known gaps](../docs/known-gaps.md#codex) lists the rest.

### After a refusal

Codex has no general manager, so you approve the exact step yourself. Do it in your
own terminal: Codex's sandbox does not let a session write the store.

1. Write `<store>/approvals/<id>.step`, with a short name of your choice as `<id>`.
   Copy the refused command into it character for character, one command per line and
   one of several lines in its own fenced block. For an MCP tool write `tool: <name>`,
   with the name `guard.json` has. Add one line on the known defects of that system
   (`systems/defects.md`): `defects: none (<what you checked>)`, or one of the other
   forms that `coven approve --help` shows.
2. Run `coven approve <id> --expires-in 2h` (12 hours at most). It refuses when the
   store has any other change. Compare what it prints with the step.
3. Tell the session to run that exact command again.
4. Take the approval back when the step is done: `coven approve --revoke <id>`.

`coven guard explain "<command>"` in your terminal shows which target a command hits
and whether an approval covers it.

### Removing the managed copy

To remove the managed copy, first remove the file, or only coven's lines in it.
Without the folder the file blocks every call. Then remove the folder:

```sh
sudo /bin/rm /etc/codex/requirements.toml
sudo /bin/rm -r /etc/codex/coven /etc/codex/coven-managed-copy.*
```

[Known gaps](../docs/known-gaps.md#codex) lists what the guard on Codex does not
see or stop.

## What runs outside the sandbox

Codex runs every hook you reviewed, coven's included, and every command a rule
allows, such as the one the rule below names, outside its sandbox without asking
you.

coven's hook and that line start their programs with a fixed `PATH`,
`/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin`, so a `sh`, `python3` or `git`
planted on Codex's `PATH` does not run in them. What comes before that is the
shell Codex starts the command with. When your login shell is bash, zsh or sh,
Codex takes it. With any other one, fish for example, it takes the first `bash`
on the `PATH` it was started with. A session that can write to a `PATH` folder in
front of that `bash`, such as a project's `.venv/bin`, can therefore run code
outside the sandbox in the next session. A program planted in such a folder also
runs when you type its name.

A shell also reads its startup files before the command. The rule's line is by
default run by a login shell, which reads your profile files, and zsh reads
`~/.zshenv` for every command. Your other reviewed hooks run with Codex's
`PATH` too. A program that a startup file or such a hook names without a path
is taken from that `PATH`, so a planted one runs outside the sandbox, whatever
your login shell.

Doctor checks the `PATH` folders up to the first one that holds `bash`, for the
terminal you run it in; it does not see a program that `PATH` finds only in a
later folder, or what your startup files themselves run. When a session can
write one of those folders, it prints a line that starts with
`Outside the sandbox:` and exits 1, with or without the rule. Run it in the
terminal you start Codex from, and start Codex from a terminal whose `PATH` has
that folder after the first folder that holds `bash`, or not at all.

For doctor, a session writes the current folder, `/tmp`, `TMPDIR` and the
`writable_roots` of `[sandbox_workspace_write]` in your Codex `config.toml`. It does
not see the folders added by `--add-dir`, by a profile or `-c` given at start, by a
permission profile (`default_permissions`) or by the config of a project or of the
machine (`/etc/codex`).

## Saving without a prompt

Codex's sandbox keeps the commands of a session from writing the store. There
`coven memory save` and `coven memory sync` change nothing, exit 1 and print the
start of the command to run instead:

```text
/usr/bin/env PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin <coven> memory save
```

The skill tells the session to run it with the same arguments. Without a rule
that line stays in the sandbox too, and the session has to ask you to approve it
outside, which it cannot when the approval policy never asks.

To let it run without asking, put the line that setup and doctor print in
`~/.codex/rules/coven.rules` (`$CODEX_HOME/rules/coven.rules`). Codex reads the
file at its next start. coven never writes it.

```python
prefix_rule(pattern = ["/usr/bin/env", "PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", "<coven>", "memory", ["save", "sync"]], decision = "allow")
```

`<coven>` is an absolute path: the shim `coven setup` writes,
`~/.local/bin/coven`, or without one the `coven` on your `PATH`.

The rule names one command line, not `coven`. For a bare `coven` the session's
`PATH` would pick the program, and coven takes `python3`, `git` and `gh` from
`PATH` too, so a session could plant any of them and have it run outside the
sandbox. The line therefore sets `PATH` to system folders. `python3` 3.12 or
later and `git` must be in them. Doctor fails, and prints no rule, when a session
here could change either of the two, or put one in front of it.

What the rule allows:

- `memory save` and `memory sync` run outside the sandbox. `save` commits the
  text of the file given with `--from`, and `sync` pushes the store to its
  remote. So a session can send the text of any file it can read to that remote
  without asking. The store's pre-commit hook refuses the secrets it recognises.
- No other command, and this one only when it is written exactly and plainly.
  Another `coven` command, another `PATH`, `env` without `/usr/bin/`, a word
  in front (`HOME=... /usr/bin/env ...`), `cd ... &&`, a pipe, a redirect or a
  variable does not match, and the command runs in the sandbox.

What the rule still trusts:

- The shell that starts the line, and the startup files it reads (see above).
- The other variables of the environment Codex was started with: `HOME` chooses
  the store and coven's config, and `GIT_...` variables configure git.
- What the line runs. An older coven let python import modules from the folder a
  session writes, so no rule is printed, and doctor exits 1, when the `coven` of the
  line starts another `bin/coven` than the version that checks. Update the plugin
  then (`claude plugin update coven@coven`), and leave the rule out until you have.
- Who can write it. The shim starts the installed plugin; a shim written from a
  clone starts that clone when no plugin is installed. A session that can write
  the shim or what it starts can change what runs outside the sandbox. A session
  started in your home folder can, so start Codex in a project folder. Doctor
  looks at the path of `coven`, at the plugin or clone it starts from, and at the
  clone a shim was written from even when the shim would start the plugin: with
  the rule, a session in that clone, in a folder of it or in a worktree inside it
  makes doctor fail.
- The files that decide what the line runs and where it writes: the memory store
  with its `.git`, coven's config, Claude Code's list of installed plugins (for the
  shim), your global git config, `~/.ssh/config` and the startup files of bash and
  zsh. Doctor exits 1 and prints no rule when a session here could change or create
  one. So keep them out of `writable_roots`, the store too: the rule is what saves
  without a prompt. Doctor does not see the files and programs those configs name
  (git's `include.path`, ssh's `Include`, what a startup file sources, gpg's own
  config), the libraries of `python3` and `git`, or the machine's config in `/etc`.

Doctor reads the rules of your Codex home and of `.codex/rules` in the current
folder and its parents up to the repo's root. It prints what they do:

| Doctor prints | Meaning |
| --- | --- |
| `Store writes: without asking` | the line runs without a prompt |
| `Store writes: Codex asks or refuses` | no rule allows it; the line to add follows |
| `Store writes: the rules let more than coven's two memory commands out of the sandbox` | a rule is too wide, for example one for a bare `coven`; doctor exits 1 |
| `Store writes: a rule lets a program that Codex can change run outside the sandbox: <coven>` | `coven` is in a folder a session here writes, or the plugin or clone it starts is within reach of one, and the line says `the clone ... that <coven> starts` or `the folder ... that <coven> starts from`; doctor exits 1 |
| `Store writes: no rule for <coven>, which Codex could change` | `coven` is missing, or in a folder a session here writes, or the plugin or clone it starts is within reach, and the line names that folder; from your home folder the line ends with what to do: start Codex in a project folder and check there |
| `Store writes: no rule, <coven> starts <program>, not this version of coven, ...` | the line would run an older or another coven, most often the installed plugin; doctor exits 1 until it is updated |
| `Outside the sandbox: a session can change <python3 or git>, which coven's memory hook and its two memory commands run there; ...` | the program the fixed `PATH` finds is, or links to, one that a session here can write; doctor exits 1 and prints no rule |
| `Outside the sandbox: a session can change what decides which code coven's two memory commands run there: <files>; ...` | a session here can write or create a file of the last point above; doctor exits 1 and prints no rule. In your home folder it always says this: check from a project folder |
| `Store writes: the first python3 in ... is not 3.12 or later, or there is none, so the rule would not run coven` | no rule is printed; without `git` there the line says `no git in ...` |
| `Store writes: unknown, Codex cannot read <file>: ...` | a rules file does not parse; doctor exits 1 |
| `Store writes: unknown; <reason>` | the rules could not be checked; doctor exits 1 |
| `a rule lets python3 run outside the sandbox in <folder>; ...` | a script can write the store |

A rule that allows an interpreter (`python3`, `bash`, `sh`, `node`) lets any
script a session writes change the store, in every session the rule applies
to. Rules in `~/.codex/rules` apply to all of them.

## Update, remove or recover

A Coven update changes the version, the content and often the folder Coven
runs from. Setup and doctor then refuse and name the folder that the
installation came from. Undo the old installation, then install again:

```sh
coven codex setup --undo --yes
coven codex setup --yes
coven codex doctor
```

Undo leaves your `coven.rules` file and the managed copy of the guard hook, and
prints the commands that remove them. After an undo doctor no longer checks the
managed copy, so an old one stays in use until you remove it. Undo also leaves
the trust entries Codex wrote in `config.toml` when you reviewed the hooks.

Undo works from any Coven copy. It goes by the ownership record, so the
checkout that ran setup may have been moved or deleted, also when a symlink
to a folder that is gone was left in its place. Codex 0.179.0 cannot
list a marketplace whose folder is gone; undo then checks the folder named in
Codex's error and the content of the plugin cache.

A completed setup creates `coven-native-ownership.json` in the selected
Codex configuration directory. The record lists owned marketplace,
plugin and roles, plus expected content digests. It is written before
installation actions, so a failed setup can be rerun from the same checkout
or undone from any. Setup does not overwrite differing roles, and it refuses
changed source content until undo. Undo removes a role only when it matches
its recorded digest, and the plugin only when its cache matches the record or
was refreshed as described below. Pre-existing resources remain installed.

If `plugin add` was interrupted, or you removed the marketplace by hand,
Codex can keep the plugin cache without listing the plugin. When the record
owns the plugin and the cache matches its digest, rerunning setup installs it
again and undo removes it. A changed or unowned cache is preserved and named.

`codex plugin add coven@coven-native` copies the current content of the
recorded checkout into the plugin cache, also after that checkout changed.
Undo removes such a refreshed cache when Codex lists the plugin from that
checkout and the whole cache matches the package there now. It preserves a
cache that matches neither the record nor that package, for example because
you edited it, or because it was refreshed and the checkout is gone. To
discard that cache and finish:

```sh
codex plugin remove coven@coven-native
coven codex setup --undo --yes
```

When `plugins/`, `plugins/cache/`, `plugins/cache/coven-native/` or
`plugins/cache/coven-native/coven/` in the Codex home is a symlink, undo
preserves the plugin and names the symlink. Replace it with a real folder,
then undo again. Removing the plugin with Codex is not enough for the first
three, because the symlink stays.

If you registered `coven-native` from another folder, undo preserves that
registration and names both folders. Run
`codex plugin marketplace remove coven-native` before you undo again.

When undo encounters a modified role or plugin, it preserves that resource
and the ownership record and reports the remaining conflict. The record drops
each resource as undo removes it, so a later undo leaves alone anything you
install afterwards. Finish the undo before running setup again. Inspect the
specific reported resource and restore the expected content if appropriate,
then retry undo. A corrupt record requires inspection before setup or undo.
Keep the same Codex configuration directory for setup and undo. Do not edit
the ownership record to make an unrelated resource appear owned.

A setup killed while it writes a role can leave a `coven-native-stage-*`
folder in the Codex configuration directory. The next setup or undo removes
it when it holds nothing but that role, unchanged, and otherwise leaves it.

## Generate and verify

```sh
uv run python -m coven.codex.content
python3 .coven/check.py fast tests/codex tests/test_cli.py tests/test_privacy.py
```

Generated files live in `codex/content/`. The tests compare the rendered
package with committed output, validate native TOML, and check references
to shipped skills and roles. The marketplace and skill inventory have
also been checked on the actual installed CLI without inference. The
[runtime probe](probes/README.md) checks hooks, tool denial, custom roles,
child agents, resume and the store rule on the CLI with scripted model
replies. No role
has run with a real model yet, so nothing here says how well one works or
reviews.

See [M0 capability research](../docs/research/2026-12-20-codex-native-capabilities.md)
and [the integration design](../docs/specs/2026-12-20-codex-support-design.md)
for the remaining milestones.
