<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/logo-light.svg">
    <img src="docs/assets/logo-light.svg" alt="coven" width="220">
  </picture>
</h1>

<p align="center"><em>Plan, build test-first, review: one working method for your Claude Code agents.</em></p>

<div align="center">

[![coven-check](https://img.shields.io/github/actions/workflow/status/WitchyNibbles/coven/coven-check.yml?branch=main&label=coven-check&labelColor=171025)](https://github.com/WitchyNibbles/coven/actions/workflows/coven-check.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-7042B2?labelColor=171025)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-77D9FF?labelColor=171025)](#requirements)
[![Claude Code plugin](https://img.shields.io/badge/Claude%20Code-plugin-FFD477?labelColor=171025)](#install)

</div>

<div align="center">

[Install](#install) ⋆ [Setup](#setup) ⋆ [Walkthrough](#walkthrough-the-toy-project) ⋆
[Hierarchy](#the-hierarchy-and-what-it-costs) ⋆ [Code standard](#the-code-standard) ⋆
[Production guard](#production-guard) ⋆ [On OpenCode](#on-opencode) ⋆ [Known gaps](#known-gaps)

</div>

A Claude Code plugin for building software with agents. It packs one working method:

- a build pipeline: brainstorm, check the scope, plan, build test-first, review;
- a code standard that a Python or TypeScript repo installs and runs locally and in GitHub Actions;
- an agent hierarchy: a general manager (GM) session that runs one background project manager (PM)
  session per project;
- a small shared memory store (a git repo of short notes) that every session reads when it starts.

It is built for Claude Code, and part of it also runs on OpenCode 2.3.2 (see
[On OpenCode](#on-opencode)). This is version 0.1.0; its rough edges are listed in
[docs/known-gaps.md](docs/known-gaps.md).

## Requirements

- ✧ Claude Code 2.1.224 or later. The hierarchy uses `claude --bg` (background sessions) and
  cross-session messaging; Claude Code calls background sessions a research preview, so they can
  change under coven.
- Python 3.12 or later as `python3` on your `PATH`. coven's hooks and CLI use only the standard
  library, so there is nothing to `pip install`. (macOS ships an older `python3`; install a newer
  one first.)
- `git`, with your name and email set (`git config --global user.name` and
  `git config --global user.email`): setup makes the first commit in the memory store, and the
  walkthrough below commits too.
- `gh`, logged in: PMs open pull requests with it, and setup uses it to check that the memory
  remote is private.
- `uv`: only to run the code standard's checks in a Python repo. A TypeScript repo needs `node` and
  its package manager instead.
- For OpenCode: `node` and `npm`, and `git` for the superpowers fetch (see
  [opencode/README.md](opencode/README.md#install)).
- Linux, macOS or WSL 2. Native Windows is untested.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/section-dark.svg"><source media="(prefers-color-scheme: light)" srcset="docs/assets/section-light.svg"><img src="docs/assets/section-light.svg" alt="" width="120"></picture></p>

## Install

```sh
claude plugin marketplace add WitchyNibbles/coven
claude plugin install superpowers@claude-plugins-official
claude plugin install coven@coven
```

✦ Then, inside Claude Code:

```
/coven:setup
```

If Claude Code says the `claude-plugins-official` marketplace is unknown, run
`claude plugin marketplace add anthropics/claude-plugins-official` first, then the second command.

The plugin uses the skills of the [superpowers](https://github.com/obra/superpowers) plugin
(brainstorming, writing plans, test-driven development and others). coven declares it as a
dependency, so installing coven installs and enables it too; the explicit line above is harmless
and covers an older Claude Code. `coven doctor` fails when it is missing.

If superpowers is installed but disabled, Claude Code refuses to load coven. Enable it with
`claude plugin enable superpowers@claude-plugins-official`.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/section-dark.svg"><source media="(prefers-color-scheme: light)" srcset="docs/assets/section-light.svg"><img src="docs/assets/section-light.svg" alt="" width="120"></picture></p>

## What changes when you install

⋆ Installing coven changes every Claude Code session you start, in every repo, before you run
`/coven:setup`:

- A short routing text is added to each session. It suggests `project-standard` where a repo has no
  `.coven/` folder, and it tells the agent never to add an agent co-author trailer to a commit.
- The deny-secrets hook blocks reads and copies of `.env` files, of the login files of Claude Code
  and Codex (`.credentials.json`, and `auth.json` of the Codex home) and of `.ssh` folders,
  everywhere.
- The project manager hooks do something only in PM sessions; in your own sessions they stay quiet.
- aquelarre, the mod that installs with coven, draws a band above the prompt that sums up the live
  project managers. To fill it, each session that is not a PM runs `coven pm status` every 5 seconds
  while the aquelarre pane is open and about every 10 seconds otherwise. When `coven` is missing or
  fails, the band shows a read error in every session.

To switch it off, run `claude plugin disable coven@coven` and
`claude plugin disable aquelarre@coven` (`claude plugin enable` on each brings them back), and
`coven setup --undo` to restore the settings that setup changed. Disabling only coven leaves
aquelarre running. To keep aquelarre but hide the band, switch `band` off in `/config`; the polling
goes on, for the pane and the toasts.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/section-dark.svg"><source media="(prefers-color-scheme: light)" srcset="docs/assets/section-light.svg"><img src="docs/assets/section-light.svg" alt="" width="120"></picture></p>

## Setup

✦ `/coven:setup` is a guided first run. It runs `coven doctor`, explains each optional change, and
applies only the ones you pick. The changes:

- read-deny rules for `./.env*`, `~/.ssh/**`, `~/.aws/**` and `~/.gnupg/**` in
  `~/.claude/settings.json`;
- `crossSessionInbound: accept` in the same file, needed only for the GM and PMs to message each
  other;
- a `coven` shim in `~/.local/bin`, so the command works in your own terminal (inside Claude Code
  you can always run `!coven ...`). It runs the installed plugin's CLI, or the clone it was written
  from when the plugin is not installed;
- the PM cap (below) and the memory store's path and remote, written to
  `~/.config/coven/config.json`;
- the memory store itself (below).

Nothing is touched before you see it. Every settings change is shown as a diff first, merged key by
key, and written with a timestamped backup next to the file. The file is rewritten as JSON with
2-space indent, so a different layout of your own is not kept; the backup holds the original. Setup never edits `~/.claude/CLAUDE.md`, and it does not change
your main model or permission mode.

You can run the same steps by hand: `coven setup --dry-run --deny-secrets --shim` shows the plan,
and the same line with `--yes` in place of `--dry-run` applies it.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/section-dark.svg"><source media="(prefers-color-scheme: light)" srcset="docs/assets/section-light.svg"><img src="docs/assets/section-light.svg" alt="" width="120"></picture></p>

## Walkthrough: the toy project

✧ [examples/toy](examples/toy) is a tiny Python project (one function, one test) that passes the
standard. Clone the coven repo, copy the toy out of it and put the standard on it. The commands
assume the `coven` shim from setup; without it, run the `coven` lines inside Claude Code as
`!coven ...`.

```sh
git clone https://github.com/WitchyNibbles/coven
cp -r coven/examples/toy ~/toy-demo && cd ~/toy-demo
git init && git add -A && git commit -m "toy"
coven project .
```

`coven project` writes `.coven/` and the GitHub Actions workflow, then tells you the one wiring it
cannot do for you: in `pyproject.toml`, `[tool.ruff] extend` must read `".coven/ruff.toml"`. (Inside
the coven repo the toy's line points two folders up, at coven's own copy; that is why it needs the
edit once it is on its own.) Open `pyproject.toml`, change `extend = "../../.coven/ruff.toml"` to
`extend = ".coven/ruff.toml"`, then:

```sh
coven project . --check
uv sync
git add -A && git commit -m "install the standard"
python3 .coven/check.py full --base "$(git rev-list --max-parents=0 HEAD)"
```

The last command prints one receipt line that starts `CHECK full exit=0` when everything passes.

Now try the pipeline in Claude Code, from `~/toy-demo`: ask it to add a feature, for example
"add a `wrap` function that wraps a value around a range", and watch the routing: a spec, a plan,
test-first work, and a full check before it says it is done. Throw the folder away afterwards.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/section-dark.svg"><source media="(prefers-color-scheme: light)" srcset="docs/assets/section-light.svg"><img src="docs/assets/section-light.svg" alt="" width="120"></picture></p>

## The hierarchy and what it costs

✦ You talk to the GM. Hand it a project ("manage my projects") and it starts one background PM
session for that project, answers the PM's questions from evidence, and brings you only real
questions, production steps and results. A PM writes the code with its own helpers (an explorer, an
implementer, a reviewer, a final reviewer) and opens a pull request. You merge it. Once a day,
the GM includes a short digest of decisions in its first message, with behaviour changes first.

The GM drives three commands, and you can run them too. Each one prints a line to run and starts
nothing itself:

- `coven pm launch <code> --repo <repo> --brief <file>` prints the `claude --bg` line that starts
  `pm-<code>` in the repo with the brief as its prompt.
- `coven pm resume <code> --gm <name> [--add <file>]...` writes a resume prompt and prints the line
  that resumes an interrupted PM. It refuses while the PM still runs.
- `coven pm health --gm <name>` prints `ok` (exit 0), or one line per PM that needs the GM (exit 1).
  `coven pm status` shows each PM session's state, its last messages and what waits on the GM.

- A PM is held back from pushing to `main`, `master` or another protected branch (including the
  remote's default branch), from force-pushing and from merging a PR or into a shared branch.
  With the guard on, you can let a PM bring the base into its own feature branch with
  `coven setup --pm-base-merge <owner>/<repo>:<base>`. These checks are best effort. Turn on
  branch protection for the default branch in GitHub (see [known gaps](docs/known-gaps.md)).
- With the [production guard](#production-guard) on, a PM cannot start another `claude` or `codex`
  session, nor run the `claude-code` or `@openai/codex` package: a new session would leave the one
  the guard judges. The version queries (`claude --version`, `claude -v`, `codex --version`) and
  `claude plugin validate|test` are let through.
- A production step (a live change, a first push to a public repo, a release) goes to the GM.
  With no guard, it asks you every time and runs the step in your session, where you see each
  permission prompt. With a [production guard](#production-guard) the PM runs approved commands.
- Each PM runs with its own permission mode, so your own sessions keep whatever mode you use. The
  pm-permissions hook decides each `git push` and `gh` command the PM tries, and denies the rest.
- Each repo needs one interactive trust prompt the first time a PM starts there: run `claude` in
  that repo once and accept it.
- Experimental: the GM can mark a task for the [adaptive workflow](docs/adaptive-workflow.md), and a
  PM may choose it for a small, low-risk task. There the PM picks how to run it by risk and
  dependencies. Every other task runs as usual.

🕯️ **Cost.** Each PM is a separate background session on the opus model, and its implementers
and reviewers use opus too. The more PMs run at once, the faster you spend. The cap is a setting,
`pm_cap`, with default 2; setup asks for it and the manager skill reads it. The hierarchy was
designed for at most 4. coven does not show what a PM has cost yet.

**What slows the work down.** coven can count the refusals, checks, scripts and questions in your
local Claude Code transcripts. From a clone of this repo, run:

```sh
python3 bench/usage_events.py | coven improve import --dataset claude -
```

`coven improve import` stores each event once, with its names hashed, in a private file in coven's
cache folder. `coven improve summary` shows the counts and `coven improve clear` deletes the file.
Nothing runs these but you. Events are kept for 90 days, a call without a result is not counted, and
an event's kind and cause are guessed from words in the text, so some are wrong.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/section-dark.svg"><source media="(prefers-color-scheme: light)" srcset="docs/assets/section-light.svg"><img src="docs/assets/section-light.svg" alt="" width="120"></picture></p>

## The code standard

✧ `coven project PATH` installs the standard in a repo: `.coven/check.py` and its parts, a ruff
config, and one GitHub Actions workflow (plus `tsconfig.base.json` and an ESLint config for
TypeScript). It refuses to overwrite a workflow or config that differs from coven's, shows the diff,
and overwrites only with `--force`. It prints the wiring it cannot do itself: dev dependencies to
add and `pyproject.toml` keys to set. `coven project PATH --check` reports drift and exits 1.

The check runs formatting, lint, strict types, tests with coverage and a few repo rules (no
suppressions, no agent co-author trailers). `python3 .coven/check.py fast <tests>` is for use while
you work; `python3 .coven/check.py full --base <ref>` is for the pull request, in CI too.

In CI the full check is one job. If a large Python test suite makes it too slow, spread the tests
over 2 to 16 jobs: add this to the repo's top `pyproject.toml` and run `coven project PATH --force`.
A repo whose Python projects are all in subfolders, with no `pyproject.toml` at the top, cannot use
it.

```toml
[tool.coven]
check-parts = 4
```

Each `part` job then runs its share of the tests. A test's name decides its part, and every part
must have a test that passes: with few tests a part can stay empty, and the check fails until you
lower the number or remove the setting. The job `check` joins the results, runs the rest of the
check and fails if a part is missing or failed, so it is the only job to require in branch
protection. The workflow also uses `actions/upload-artifact` and `actions/download-artifact`, pinned
by commit like the others. GitHub keeps the parts' results for one day; to run a failed part again
after that, run all the jobs again.

Each tool the check runs gets its own process group, reads `/dev/null`, and is killed with
everything it started when its stage ends. A stage's tool is stopped after 3600 seconds; set
`COVEN_CHECK_STAGE_TIMEOUT` (seconds) for a suite that needs longer. A value that is not a positive
number is refused with a setup error, and an empty one keeps the 3600. In CI, set it as a repository
variable of the same name (`gh variable set COVEN_CHECK_STAGE_TIMEOUT --body 7200`). The check's own
`git` calls are stopped after 120 seconds the same way (the check then ends with a setup error); set
`COVEN_CHECK_GIT_TIMEOUT` (seconds) for a repo big enough to need longer. It is refused with a
setup error when it is not a positive number too, and an empty one keeps the 120.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/section-dark.svg"><source media="(prefers-color-scheme: light)" srcset="docs/assets/section-light.svg"><img src="docs/assets/section-light.svg" alt="" width="120"></picture></p>

## Memory store

☾ A git repo of short Markdown notes (default `~/coven-memory`): facts about you, standing rules,
facts per project, and handoff notes. Every session reads a short block from it at start. Only the
GM, or a plain session, writes to it; PMs read it and send facts up. A pre-commit hook in the store
refuses text that looks like a token and rebuilds its index files. `coven memory init` creates it
and `coven memory sync` fetches, rebases and pushes.

**The remote must be private.** The store holds personal notes. Setup asks `gh repo view` whether the
remote is private when it can, and warns when it cannot check. A remote is optional.

Already have a store in coven's format, at another path or from another machine?
`coven memory adopt <path>` makes it coven's store in place: a backup first, every entry kept and
counted, and the way back printed. Without `--yes` it prints the plan and changes nothing.

`coven memory save <entry> --from <file> -m <message>` writes one entry and commits it with its
index; `--delete` in place of `--from` removes it. An entry is `user/<name>.md` or
`projects/<key>/<name>.md`. The general manager writes what decides production approvals, so
`save` refuses `systems/`, `user/prod-*.md`, `user/coven-autonomy*.md` and
`projects/<key>/*-state.md`. The file is at most 64 KiB and has a `name` and a `description` in
its frontmatter. A session with a role is refused, and so is a save that would lose an uncommitted
change. When the command or the store's hook refuses, the store stays as it was.

`coven memory search WORD...` finds the entries that hold the words. It reads `user/`, `systems/`
and the folder of the project you are in; `--all` adds every other project. A word matches anywhere
inside another one, without case or accents. It prints the best 10 entries first: each one's
absolute path, its description and up to three matching lines with their numbers, then the folders
it searched.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/section-dark.svg"><source media="(prefers-color-scheme: light)" srcset="docs/assets/section-light.svg"><img src="docs/assets/section-light.svg" alt="" width="120"></picture></p>

## Production guard

✧ Optional. Name your live systems once, and no Claude Code session can reach them without an
approval for the exact command. With no guard set up, nothing changes for you.

- **Turn it on.** Ask the GM to map a system (`coven:systems-map`). It writes
  `systems/<system>.md` and `systems/guard.json` in the memory store, checks the targets with
  `coven guard check <file>`, commits them, then runs `coven setup --yes` to switch the guard on.
  A store with a guard never pushes: `coven memory sync` keeps it on your machine.
- **Decide.** Your [private autonomy policy](docs/autonomy-policy.md) takes precedence over
  what the GM learns from your answers. It asks you about any step it cannot decide.
- **Approve.** On a yes from you or by delegation,
  `coven approve <id> --expires-in 2h` commits an approval for those exact commands (at most 12
  hours). The PM runs them, the guard refuses anything else, and the GM takes the approval back
  with `coven approve --revoke <id>` when the task is done. `coven approve` refuses a step that
  says nothing about a defect already open on its systems (the GM's list, `systems/defects.md`).
- **What a PM may not write.** The memory store, coven's config, all of Claude Code's user folder
  (`~/.claude` or `CLAUDE_CONFIG_DIR`, plus `~/.claude.json`), `/etc/codex`, and Codex's
  `config.toml` and `hooks.json` (also in a `.codex/`). It may read Claude's folder and Codex's
  files, and write in its repo's `.claude/worktrees/`, job and session folders, not `subagents/`.
- **Explain.** `coven guard explain "<command>"` in your own terminal shows which targets a
  command hits, which approval covers it, and whether a PM or every session would be refused. It
  writes nothing. Inside a Claude Code session, write the command to a file and use
  `coven guard explain --file <path>`: an inline command that names a target is refused there.
- **Doctor.** `coven doctor` shows whether the guard is on and the last five refusals.

The guard is best effort against a PM that follows its role, and it never covers your own terminal
outside Claude Code. See [known gaps](docs/known-gaps.md).

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/section-dark.svg"><source media="(prefers-color-scheme: light)" srcset="docs/assets/section-light.svg"><img src="docs/assets/section-light.svg" alt="" width="120"></picture></p>

## Aquelarre

☾ A second plugin in the same marketplace that installs with coven (coven lists it as a
dependency): a mod that shows your live project managers. It needs Claude Code 2.1.325 or newer;
`coven doctor` warns on an older one.

- **Pane.** `/aquelarre` opens a pane beside the chat with one card per live PM: its state, how
  long it has been in it, its plan, what it waits on and its last messages. It also answers with the
  list as text, for surfaces that do not show the pane.
- **Band.** One row above the prompt that counts the PMs working or waiting.
- **Toasts.** One when a PM asks a question, needs a production step, finishes or dies.
- **Settings.** Three rows in `/config`: `language` (`en` or `es`, default `en`), `band` and
  `toasts` (both on by default). A change takes effect when the mod reloads, for example in the
  next session.

It reads `coven pm status` and writes only `~/.cache/aquelarre/`. See
[plugins/aquelarre](plugins/aquelarre/README.md).

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/section-dark.svg"><source media="(prefers-color-scheme: light)" srcset="docs/assets/section-light.svg"><img src="docs/assets/section-light.svg" alt="" width="120"></picture></p>

## Uninstall

1. ⋆ `coven setup --undo` shows what it would restore; add `--yes` to do it. It restores only the keys
   setup wrote and skips, by name, any key that has changed since. `--undo --yes` also removes the
   shim and the `config.json` setup created; an empty `~/.config/coven` folder may remain. The
   timestamped backups beside `~/.claude/settings.json` are for you to read; coven never restores
   one over later changes.
2. Remove the plugin and its marketplace:
   `claude plugin uninstall coven@coven` and `claude plugin marketplace remove coven`. The uninstall
   leaves aquelarre, which Claude Code installed as its dependency, on and showing its band;
   `claude plugin prune` removes it, or switch the band off in `/config` (`band`).
3. Delete what is left of `~/.config/coven` and, if you want, the memory store (`~/coven-memory` or
   the path you chose). The store is your notes: copy out what you keep first. Logs live in
   `${XDG_CACHE_HOME:-~/.cache}/coven`.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/section-dark.svg"><source media="(prefers-color-scheme: light)" srcset="docs/assets/section-light.svg"><img src="docs/assets/section-light.svg" alt="" width="120"></picture></p>

## On OpenCode

⋆ `coven opencode` sets up its own pinned OpenCode 2.3.2 in a separate profile under
`~/.local/share/coven/opencode`. It never touches your own OpenCode config. The profile ships
coven's skills, the four role agents, the routing, the deny-secrets guard and the `await_agents`
tool (a lead agent waits in it for its subagents' reports).

Not on OpenCode yet: the GM/PM hierarchy (planned), the production guard and aquelarre.

You do not need Claude Code for this. The superpowers skills come from a v7.0.2 clone that
`coven opencode install` fetches with git, or else from Claude Code's superpowers plugin. The
install steps, and what happens with neither, are in [opencode/README.md](opencode/README.md#install).

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/section-dark.svg"><source media="(prefers-color-scheme: light)" srcset="docs/assets/section-light.svg"><img src="docs/assets/section-light.svg" alt="" width="120"></picture></p>

## Known gaps

✧ [docs/known-gaps.md](docs/known-gaps.md) lists what coven assumes about Claude Code, what it has
not verified and what it does not protect against. Read it before you let a PM loose on a repo.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/section-dark.svg"><source media="(prefers-color-scheme: light)" srcset="docs/assets/section-light.svg"><img src="docs/assets/section-light.svg" alt="" width="120"></picture></p>

## Credits

⋆ Some skills are adapted from MIT-licensed projects: [obra/superpowers](https://github.com/obra/superpowers),
[garrytan/gstack](https://github.com/garrytan/gstack) and
[mattpocock/skills](https://github.com/mattpocock/skills). Their notices are in [NOTICE](NOTICE)
and in each skill's `LICENSE`. See [CHANGELOG.md](CHANGELOG.md) for what changed between versions.

<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/section-dark.svg"><source media="(prefers-color-scheme: light)" srcset="docs/assets/section-light.svg"><img src="docs/assets/section-light.svg" alt="" width="120"></picture></p>

## License

✦ MIT, see [LICENSE](LICENSE).

<br>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/divider-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/divider-light.svg">
    <img src="docs/assets/divider-light.svg" alt="" width="320">
  </picture>
</p>

<p align="center"><sub>☾ brewed by <a href="https://github.com/WitchyNibbles">WitchyNibbles</a></sub></p>
