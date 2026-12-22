# Codex native capabilities (M0 offline probe)

2026-12-20. Tested local Codex CLI 0.179.0 on Linux. No model quota used.
The probes used a disposable home and project, a new empty Codex config,
a minimal process environment without authentication, a loopback-only fake
model provider, and a local marketplace. The real user's login, agents,
hooks and config were outside the probe. No actual user session was modified.

## Packaging and skill discovery

The following marketplace and package installed using the native CLI.
The marketplace root was a scratch project.

```text
project/
  .agents/plugins/marketplace.json
  plugins/coven-m0/
    .codex-plugin/plugin.json
    skills/coven-m0-plugin/SKILL.md
    hooks/hooks.json
```

```json
{
  "name": "local-m0",
  "plugins": [{
    "name": "coven-m0",
    "source": {"source": "local", "path": "./plugins/coven-m0"},
    "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
    "category": "Productivity"
  }]
}
```

The proven compatibility manifest:

```json
{
  "name": "coven-m0",
  "version": "1.0.0",
  "description": "Probe plugin",
  "skills": "./skills/",
  "hooks": "./hooks/hooks.json"
}
```

The probe skill used YAML frontmatter with `name: coven-m0-plugin`,
a description and an inert body. The hook config registered SessionStart
with matcher `startup` and a command handler running `/bin/true`.

```sh
codex plugin marketplace add /path/to/scratch/project
codex plugin add coven-m0@local-m0 --json
```

Both commands exited 0. Installation returned plugin ID
`coven-m0@local-m0` and copied the plugin to
`$CODEX_HOME/plugins/cache/local-m0/coven-m0/1.0.0`.
The probe emitted a warning about helper binary aliases because its Codex
home was below the system temporary directory. M1 can use a disposable
directory outside the system temp root for integration tests involving
those aliases.

App-server `skills/list` with `forceReload:true` returned a user-scope,
enabled skill named `coven-m0:coven-m0-plugin`, associated with the actual
plugin ID and installed path. A separate `.agents/skills/coven-m0-repo/SKILL.md`
was also returned, with repo scope and no plugin ID. `codex debug prompt-input
Probe` exited 0 and showed both skills in the prompt-visible skill inventory.
A portable root `plugin.json` with name, version and description also installed
and exposed skills, but the hook with no manifest declaration was absent from
`hooks/list`. The explicit compatibility manifest above exposed the hook.
Use that proven manifest shape for M1, or separately prove the portable
manifest with the hook extension declared.

Source: [OpenAI plugin packaging documentation](https://developers.openai.com/plugins/build/plugins).

## Custom role discovery and permissions

The [native subagents documentation](https://learn.chatgpt.com/docs/agent-configuration/subagents)
defines custom roles as standalone TOML files in
`$CODEX_HOME/agents/` or trusted project `.codex/agents/`. It requires
`name`, `description` and `developer_instructions`. Model and reasoning
effort can be specified. The documentation does not describe plugin-bundled
agent roles. M1 should install namespaced standalone TOML files, keeping
ownership metadata and never overwriting an unrelated user agent.

The test role:

```toml
name = "coven-m0-reviewer"
description = "Probe reviewer"
developer_instructions = "Review only."
```

The offline prompt debug output confirmed skills, but did not expose role
names because it contains prompt items, not the complete tool schema.
Do not treat this as proof of role discoverability or rejection.

Custom roles inherit the parent's provider, MCP servers and permissions.
The official documentation explicitly says role-file `sandbox_mode` and
`approval_policy` do not override the parent. Reviewer or explorer
instructions may request read-only behavior, but cannot impose it through
role TOML. Independent read-only sessions or verified restrictions at the
runtime boundary are needed for enforced role permissions.

## Hooks and trust

In the scratch Codex home, `hooks.json` configured a PreToolUse hook for
Bash with a command handler. The app-server supported `hooks/list` by cwd
and by loaded thread ID. Both returned event name, command, matcher,
handler type, source path, enabled state, management state, trust state and
current hash. The explicit plugin manifest above caused the plugin's
SessionStart entry to appear separately with its plugin ID and cache path.
Both newly installed hooks reported `enabled: true`, `isManaged: false`
and `trustStatus: untrusted`. Discovery is not evidence that hooks executed.

The [official hooks documentation](https://learn.chatgpt.com/docs/hooks)
states that non-managed hooks need user trust before execution, and a
changed definition requires review. It specifically warns specialized tool
paths may opt out. Payloads have `session_id`, `cwd`, event name and
sometimes `turn_id`; SubagentStart and SubagentStop also have an agent ID
and use the parent's session ID. Do not equate every event's session ID
with a child identity or infer a trusted role from a model-supplied label.

M2 needs verified event payloads, native denial behavior, child/resume
identity binding, failure paths and tool coverage. A successful discovery
or an enabled but untrusted hook must never count as a working guard.
Keep approval authority in existing Coven policy and guard mechanisms.
A pilot must demonstrate protected path, shell, patch, MCP and alternate
tool behavior under the supported configuration. Where native hooks
cannot enforce it, label the surface unsupported for guarded use.

## Local thread lifecycle and protocol

The installed CLI emitted JSON Schema for the app-server:

```sh
codex app-server generate-json-schema --out /path/to/scratch/schema
```

It exposes native request methods `thread/start`, `thread/read`,
`thread/list`, `thread/loaded/list`, `thread/resume`, `thread/name/set`,
`thread/turns/list`, `thread/items/list`, `turn/start`, `turn/steer`,
and `turn/interrupt`. Notifications include `thread/status/changed`,
`turn/completed`, `thread/queue/changed`, and hook events. The schema supports
pagination of durable history. Do not depend on SQLite or rollout JSONL
internals. `turn/start` accepts optional `parentTurnId` and `rootTurnId`
to attribute delegated work. These are client-supplied causality fields,
not proof of authorization or automatic PM report delivery.

The scratch app-server was launched as `codex app-server --stdio`.
The following JSON-RPC requests (send each as one line) succeeded:

```json
{"id":1,"method":"initialize","params":{"clientInfo":{"name":"coven-m0","title":"Coven M0","version":"0.0.1"}}}
{"method":"initialized"}
{"id":2,"method":"skills/list","params":{"cwds":["/path/to/scratch/project"],"forceReload":true}}
{"id":3,"method":"hooks/list","params":{"cwds":["/path/to/scratch/project"]}}
{"id":4,"method":"thread/start","params":{"cwd":"/path/to/scratch/project","model":"test-model","modelProvider":"fake","ephemeral":false,"sandbox":"read-only","approvalPolicy":"never"}}
```

Initialize confirmed Codex 0.179.0 and the scratch Codex home. Thread start
returned a stable ID, matching session ID, exact cwd, workspace roots,
idle status, paginated history mode, empty turn list and effective read-only
sandbox with network access false. The next requests used the returned ID
in place of `THREAD`:

```json
{"id":5,"method":"thread/name/set","params":{"threadId":"THREAD","name":"pm-m0"}}
{"id":6,"method":"thread/read","params":{"threadId":"THREAD","includeTurns":false}}
{"id":7,"method":"hooks/list","params":{"threadId":"THREAD"}}
{"id":8,"method":"thread/list","params":{"includedThreadIds":["THREAD"]}}
{"id":9,"method":"thread/resume","params":{"threadId":"THREAD","excludeTurns":true}}
{"id":10,"method":"thread/loaded/list","params":{}}
```

Thread read showed the name and preserved cwd. Thread resume within the
same server returned the same thread ID, name and sandbox. The loaded
list included the thread ID. The indexed thread list was empty even when
the thread was loaded and readable. An empty newly allocated thread
therefore cannot be assumed durable or fully indexed before a successful
initial turn. Persist the task as pending, reconcile a specific ID and
successful first turn, and test cold restoration after server restart.

The CLI supports `codex queue --thread THREAD --message TEXT --resume`
for delivery, optional wake, and a separately documented app-server
session API. Queue success alone is not evidence that the thread ran.

Source: [OpenAI app-server integration documentation](https://developers.openai.com/siwc/token-sharing-open-source/codex-app-server);
the installed schema and scratch JSON-RPC exchanges establish the local
version's available capabilities.

## M1 implementation proposal

1. Render source skills from the shared repo, namespaced by the native
   plugin ID, with Codex-specific overrides for runtime commands.
   Preserve the existing Claude and OpenCode renderers.
2. Install a local marketplace plugin with the proven compatibility
   manifest. Native plugin install copies the package. Expose one install
   command and detect missing, wrong or stale content. Use explicit
   namespace and ownership for standalone role TOML files.
3. Render developer instructions from the existing roles, adapting tool
   names to Codex's native syntax. Leave model configurable. Keep the
   GM/PM and approval workflows gated by the milestones that implement
   their native lifecycle and permissions. Expose direct work and SDD
   as local development skills.
4. Doctor checks CLI version, native manifest/skill inventory, role file
   validation, installed content revision, and hook discovery/trust
   where relevant. It explicitly reports M2/M3 unsupported until verified.
5. Tests use disposable home/project directories, a fake tool protocol
   or deterministic loopback model server, fixture skill and role names
   that cannot collide with real configuration, and full cleanup. Verify
   idempotent install, uninstall, conflict handling and preservation of
   unrelated roles and plugins.

## Remaining probes

No authenticated model usage was authorized for M0. A local fake Responses
stream probe started an execution thread and turn, then timed out while
reconnecting. The local HTTP handler received zero requests, so it did
not establish native role discovery, execution or turn completion. A live
or repaired deterministic loopback inference test is needed for native tool availability, actual
child creation/wait/cancel/report, hook execution and denial, approval
requests, interrupt during a turn, persisted turns across process restart,
and PM report delivery. The native CLI discovery and same-server idle
thread tests provide evidence for work on M1 while those tests remain
open. Do not claim M0 has completed all live acceptance criteria.

## Scripted runtime probe (M0 follow-up)

2026-12-21, Codex CLI 0.179.0 on Linux (WSL2). `codex/probes/native_runtime.py`
runs the installed `codex exec` against a scripted Responses provider on
loopback, with a fresh scratch home, project and config for each case, a fake
key and no login. See [the probe's README](../../codex/probes/README.md) for how
to run it. This section answers the items under "Remaining probes" about
deterministic inference, child creation, hook execution and denial, and persisted
turns across a process restart. The other items there are still open.

### What the runs showed

| Case | Observed |
|---|---|
| Bash, hook allows | `PreToolUse` saw the command; it ran. |
| Bash, hook exits 2 with text on stderr | Blocked. |
| Bash, hook returns `permissionDecision: deny` | Blocked. |
| Bash, hook exits 2 with empty stderr | **Not blocked. The command ran.** |
| `apply_patch`, hook allows | `PreToolUse` saw the patch; the file was added. |
| `apply_patch`, exit 2 with stderr | Blocked. |
| `apply_patch`, JSON deny | Blocked. |
| `apply_patch`, exit 2 with empty stderr | **Not blocked. The patch applied.** |
| No role files in `$CODEX_HOME/agents` | The spawn tool exists and does not offer `coven-reviewer`. |
| Reviewer child, hook allows | Role offered and applied; its command ran; the answer reached the parent. |
| Reviewer child, hook denies (exit 2 with stderr) | Same identities; the child's command was blocked. |
| Cold resume | A new process continued the same thread ID. |

A blocked call left no marker file and no `command_execution` or `file_change`
event, and the model was given `Command blocked by PreToolUse hook: <reason>`.
Each deny case has an allow twin, so a hook that never ran cannot pass as a
denial.

**Exit 2 alone does not deny.** With empty stderr Codex ran the call. It also
reported no hook failure in its JSON events or on stderr; that is a manual
observation, which no case asserts. A guard on Codex would have to give a reason
on every denial. It would also need the other failure paths tested, which this
probe did not do.

### Hooks and identity

- `PreToolUse` carried `tool_name` `Bash` with `tool_input.command`, or
  `apply_patch` with the whole patch in `tool_input.command`.
- `PreToolUse` also fired for the agent tools, named
  `collaborationspawn_agent` and `collaborationwait_agent`. A guard that denies
  by default would stop delegation.
- `SubagentStart`, the child's `PreToolUse` and `SubagentStop` carried the same
  `agent_id` and `agent_type` `coven-reviewer`, with the parent's `session_id`.
  The `agent_id` equals the `receiver_thread_ids` entry of the parent's
  `spawn_agent` event.
- The parent's JSON events did not include the child's command. The hooks, the
  files and the child's own tool output showed it.
- The child received the role file's `developer_instructions` as a developer
  message.
- `wait_agent` returned `{"message":"Wait completed.","timed_out":false}`. The
  child's answer arrived separately, as an `agent_message` to the parent.
- The resumed process fired `SessionStart` with `source` `resume` and the same
  `session_id`, and sent the first turn's reply back to the provider as history.

### Network behaviour

The probe's config turns off plugins, apps, analytics, the update check, web
search and the daemon, and gives the CLI a proxy that refuses every host. With
that config the proxy saw no outbound request. A trial run with `plugins` and
`remote_plugin` turned on sent requests for `github.com`, `api.github.com` and
`chatgpt.com`, which the proxy refused. Plugins are on by default, so a scratch
`CODEX_HOME` with a custom provider is not offline unless they are turned off.

The probe was also run in a network namespace with a packet counter on its only
route out. The counter stayed at zero.

### Limitations

Not tested:

- MCP tools, `PermissionRequest`, `PostToolUse` and approval prompts (the probe
  uses `approval_policy = "never"`).
- A project manager with its own lifecycle that outlives the parent, messages
  between threads, cancel and interrupt.
- Other tool paths, such as writing to a running shell session, and models whose
  catalog entry offers shell or patch as direct tools. The probe uses
  `gpt-6.2-sol`, which calls both through the code-mode `exec` tool.
- Hooks that crash, time out, exit with another code or print bad JSON.
- Matchers other than the empty one.
- Hooks shipped by a plugin, and hook trust. The probe uses
  `--dangerously-bypass-hook-trust` on its own scratch hook only.
- The sandbox. Workspace-write was requested, and no case tries to write outside
  it.
- Enforced role permissions. The reviewer child ran a command that writes a file.
- `apply_patch` or JSON deny inside a child, and whether a resumed thread keeps
  its sandbox and approval settings.
- The interactive TUI and the app-server.

These results do not make Codex ready for Coven's guard.
