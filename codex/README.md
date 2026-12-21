# Coven for native Codex (development)

This is the native development package for Codex CLI 0.179.0 on Linux.
It uses Codex's own plugin installation, skills and custom agent files.
No Claude Code installation, separate model gateway or login is required
if your Codex CLI already works.

Supported skills: `ceo-review`, `clean-code`, `grill-me`, `office-hours`,
`project-standard` and `native-development`. The project-standard skill
requires the Coven CLI. The development skill can use direct work or
native subagent orchestration. The existing Claude Code SDD scripts,
GM/PM lifecycle, shared-memory routing context, production protection
are not yet part of this package.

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
It reports guarded production and persistent GM/PM as unsupported.

## Update, remove or recover

To update content or a version, undo the old installation from the same
Coven checkout, then install again.

```sh
coven codex setup --undo --yes
coven codex setup --yes
coven codex doctor
```

A completed setup creates `coven-native-ownership.json` in the selected
Codex configuration directory. The record lists owned marketplace,
plugin and roles, plus expected content digests. It is written before
installation actions, so a failed setup can be rerun or undone from the
same checkout. Setup does not overwrite differing roles, and it refuses
changed source content until undo. The plugin and role contents must match
the recorded digests before undo removes them. Pre-existing resources
remain installed.

If `plugin add` was interrupted, or you removed the marketplace by hand,
Codex can keep the plugin cache without listing the plugin. When the record
owns the plugin and the cache matches its digest, rerunning setup installs it
again and undo removes it. A changed or unowned cache is preserved and named.

When undo encounters a modified role or plugin, it preserves that resource
and the ownership record and reports the remaining conflict. The record drops
each resource as undo removes it, so a later undo leaves alone anything you
install afterwards. Finish the undo before running setup again. Inspect the
specific reported resource and restore the expected content if appropriate,
then retry undo. A corrupt record requires inspection before setup or undo.
Keep the same Codex configuration directory for setup and undo. Do not edit
the ownership record to make an unrelated resource appear owned.

## Generate and verify

```sh
uv run python -m coven.codex.content
python3 .coven/check.py fast tests/codex tests/test_cli.py tests/test_privacy.py
```

Generated files live in `codex/content/`. The tests compare the rendered
package with committed output, validate native TOML, and check references
to shipped skills and roles. The marketplace and skill inventory have
also been checked on the actual installed CLI without inference. Actual
role dispatch and review behavior need native execution probes before
making reliability claims.

See [M0 capability research](../docs/research/2026-12-20-codex-native-capabilities.md)
and [the integration design](../docs/specs/2026-12-20-codex-support-design.md)
for the remaining milestones.
