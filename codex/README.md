# Coven for native Codex (development)

This is the M1a development package for Codex CLI 0.179.0 on Linux.
It uses Codex's own plugin installation, skills and custom agent files.
No Claude Code installation, separate model gateway or login is required
if your Codex CLI already works.

Supported skills: `ceo-review`, `clean-code`, `grill-me`, `office-hours`,
`project-standard` and `native-development`. The project-standard skill
requires the Coven CLI. The development skill can use direct work or
native subagent orchestration. The existing Claude Code SDD scripts,
GM/PM lifecycle, shared-memory routing context, production protection
and automated setup/doctor are not yet part of this package.

## Install from a checkout

Run these commands from the Coven repo root.

```sh
codex plugin marketplace add "$(pwd)/codex/content"
codex plugin add coven@coven-native
```

Codex copies the plugin to its plugin cache. Install the separate native custom
agent files with the following shell snippet. It rejects a collision before
copying any agent file. It leaves identical existing files and all unrelated
files in place.

```sh
(
  set -eu
  role_dir="${CODEX_HOME:-$HOME/.codex}/agents"
  mkdir -p "$role_dir"
  for source in codex/content/agents/*.toml; do
    target="$role_dir/${source##*/}"
    if [ -e "$target" ] || [ -L "$target" ]; then
      if [ -L "$target" ] || ! cmp -s "$source" "$target"; then
        printf 'Role collision: %s\n' "$target" >&2
        exit 1
      fi
    fi
  done
  for source in codex/content/agents/*.toml; do
    target="$role_dir/${source##*/}"
    if [ ! -e "$target" ]; then
      (set -C; cat "$source" > "$target")
    fi
  done
)
```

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

## Update or remove

Before updating, retain the previous checkout or the previously installed role
files for the comparison below. Remove and reinstall the plugin to refresh
local cached content.

```sh
codex plugin remove coven@coven-native
codex plugin add coven@coven-native
```

This first milestone does not maintain an ownership ledger. To uninstall the
roles, compare the installed files to the exact generated role files used for
installation. If they match and you installed those files yourself, remove
them. For an update, copy the new roles only after making that same comparison.
Leave independently edited or pre-existing files in place. The automated,
ownership-aware setup and undo are later work.

To remove the development plugin and marketplace registration when you no
longer need them:

```sh
codex plugin remove coven@coven-native
codex plugin marketplace remove coven-native
```

## Generate and verify

```sh
uv run python -m coven.codex.content
python3 .coven/check.py fast tests/codex tests/test_content_frontmatter.py tests/oc/test_oc_content.py tests/test_privacy.py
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
