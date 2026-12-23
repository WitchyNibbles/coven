# Coven for native Codex (development)

This is the native development package for Codex CLI 0.179.0 on Linux.
It uses Codex's own plugin installation, skills and custom agent files.
No Claude Code installation, separate model gateway or login is required
if your Codex CLI already works.

Supported skills: `ceo-review`, `clean-code`, `grill-me`, `office-hours`,
`project-standard`, `shared-memory` and `native-development`. The
project-standard and shared-memory skills require the Coven CLI. The
development skill can use direct work or native subagent orchestration.
The existing Claude Code SDD scripts, GM/PM lifecycle and production
protection are not yet part of this package.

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
session. The package does not provide production guard enforcement.

Only the user should invoke `$coven:grill-me`. Its Codex skill metadata
disables implicit invocation.

Doctor verifies the local native marketplace registration, enabled plugin
and cached content, role file digests, and ownership record if present.
It also reports on [shared memory](#shared-memory), and it reports guarded
production and persistent GM/PM as unsupported.

## Shared memory

A Codex session can use the same memory store as your Claude Code sessions.
You need `coven` on `PATH`, Python 3.12 or later as `python3`, and a store;
`coven memory init` makes one. The hook looks for `python3` and `git` only in
`/opt/homebrew/bin`, `/usr/local/bin`, `/usr/bin` and `/bin`, so the first
`python3` in those folders has to be 3.12 or later. Without a `git` there, the
memory block names the project by its folder, and `coven codex doctor` says so.

The package has one hook. At the start of a session it gives the model the
indexes of the store. The hook does nothing until you review it: Codex skips
a plugin's hooks until then. After setup:

1. Open `codex`, run `/hooks` and review coven's hook.
2. Start a new session. Sessions that were already open stay as they were.

An update that changes any file of the plugin asks for the review again.

`coven codex doctor` prints `Shared memory: active in sessions started from
now on` when Codex will run the hook with a new enough `python3`. Otherwise it
prints `Shared memory: not active` with the reasons, and exits 1. It asks
about your Codex home and the folder you run it in, so run it inside a project
to check that project: a trusted project can switch hooks or plugins off in
its own config. It does not look at the store itself; `coven doctor` does.

### What runs outside the sandbox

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

### Saving without a prompt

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

Undo leaves your `coven.rules` file, and prints the command that removes it.
It also leaves the trust entries Codex wrote in `config.toml` when you
reviewed the hook.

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
