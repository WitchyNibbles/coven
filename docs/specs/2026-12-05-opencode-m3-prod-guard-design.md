# coven on OpenCode, M3: the production guard

Status: approved by the user on 2026-12-05. M3-1 yes. M3-3 yes: MCP servers are supported if the
live check shows the hook fires; otherwise the doctor refuses a profile with MCP servers.
Task coven-0-3/3. Plan phase 3 of [the OpenCode research](../research/2026-11-22-coven-on-opencode.md)
("gate adapter for every tool, OpenCode zones, MCP names, `coven guard explain`").

## Why

On Claude Code the production guard refuses any tool call that reaches a target in the store's
`systems/guard.json` unless the user approved that exact step, and the GM then runs the guard-on
flow: a PM sends a `PROD-STEP`, the user says yes, the GM runs `coven approve`, the PM runs the
exact commands. On OpenCode, M2 shipped only a deny-only guard for PM trees (M2 spec D5, D7): every
production step is refused there, the GM runs it in its own session after the user's yes, and the
GM's own session and any plain session have no production guard at all. M3 closes both: the same
guard and the same approvals on every OpenCode session of the profile, so "an approved command
runs, everything else is refused" (phase 3's done-when) holds on OpenCode too.

## What exists today (main 4f7961e)

- The plugin's one `ctx.tool.hook("execute.before")` (`opencode/src/pm/setup.ts:116-123`) runs
  `deny_secrets.py` and `opencode_server_guard.py` for every session, and `pm_permissions.py
  --pre-tool-use` plus `prod_guard.py --no-approvals` for PM-tree sessions only
  (`opencode/src/guard.ts:249-289`). Exit 0 allows, exit 2 refuses, anything else refuses.
- The tool map (`opencode/src/deny-secrets.ts:30-60,128-152`) covers `shell`/`bash`, `read`,
  `write`, `edit`, `grep`, `glob`, `webfetch` and `patch` (one `Write` per file). Every other tool
  is "unchecked" and passes without a guard: MCP tools, `task`, `todowrite`, `skill`, `question`.
- The guard engine (`hooks/prod_guard.py`) matches Bash by regex on code text and MCP tools by
  exact name (`_triggers`, ~5790), grants by approval files at the store's HEAD (`_grants`, ~5801),
  and refuses restricted sessions' writes to five Claude Code zones (store, coven config, Claude
  settings, plugins, `~/.claude`; `_zones`, ~2715).
- `coven approve` (`src/coven/approve.py`) and `coven guard explain` (`src/coven/guard.py`) are
  Python CLIs that use the guard's own `explain`; neither knows OpenCode's tool names.
- The OpenCode overrides tell a PM that `APPROVED ... <id>:` is a `BLOCKED` ("approvals are not
  part of this setup yet", `opencode/overrides/agents/project-manager.md:103-106`; the manager
  override says the same, ~263-273).

## Decisions

PM calls, made from the code and the research; the user can overturn any. The two marked
**user** change what the user's own sessions do, and are asked with this spec.

| # | Decision | Kind |
|---|---|---|
| M3-1 | Every session of the coven profile runs the production guard with approvals (no `--no-approvals`): the GM, plain sessions and PM trees, as on Claude Code. PM trees keep the restricted rules on top. | **user** |
| M3-2 | One tool map, and an unknown tool id is refused (fail closed). coven's own tools are named in it, each with what the guard reads from it. | PM call |
| M3-3 | MCP tools: `<server>_<tool>` is matched against a target's `tools` as `mcp__<server>__<tool>`, so one `guard.json` serves both runtimes. Supported only if the live check shows `execute.before` fires and a throw blocks an MCP call; otherwise `coven opencode doctor` refuses a profile with an MCP server. | **user** |
| M3-4 | OpenCode zones are added beside the Claude Code ones: the profile's config files (`opencode.json`, `opencode.jsonc`, a legacy `config.json`, `tui.json`), its plugin folders, and `~/.config/opencode`. The Claude Code zones stay (harmless where nothing lives). | PM call |
| M3-5 | `coven guard explain --tool <name>` accepts OpenCode tool ids through the same map, so the GM's explain step reads the same on both runtimes. | PM call |
| M3-6 | Approvals keep Claude Code's scope (system + exact command or exact tool, expiry cap 12 h); they are not bound to a session. Same files, same `coven approve`. | PM call |
| M3-7 | The `opencode` start rules stay where M2 put them (the server guard, for every session); M3 adds no twin in `prod_guard.py`, and says so in the docs. | PM call |
| M3-8 | A live check (Task 0, fake model, scratch profile) runs before any build and stops the plan if `execute.before` does not fire for a built-in tool or does not block. | PM call |

## Goals

1. On OpenCode, a tool call that reaches a production or gated target is refused with the same
   message as on Claude Code, unless a live approval names that exact command or tool, in every
   session of the profile.
2. The guard-on flow works end to end on OpenCode: PM `PROD-STEP` -> GM `coven guard explain` ->
   user yes -> GM `coven approve` -> `APPROVED <project>/<task> <id>:` -> the PM runs the exact
   commands and they pass; any other command is still refused; `DONE` -> revoke.
3. No tool id passes unchecked: every id in the map is read (or named as reaching nothing), and any
   other id is refused.
4. The manager and project-manager overrides, the OpenCode README and `docs/known-gaps.md` describe
   the guard-on flow on OpenCode; M2's D5 note goes.

## Non-goals

- A Claude Code GM approving OpenCode steps (M2 D1 stands: one runtime per GM).
- Binding approvals to a session or a cwd (M3-6).
- New target kinds or a new approval file format.
- The local OpenCode profile limits (the GM does those locally).
- aquelarre on OpenCode (its own spec).

## Anti-goals

- A tool call that passes because the guard could not tell what it was (an unmapped id, a parse
  failure, a timeout): each is a refusal.
- An approval that lets through anything but the exact command or tool it names.
- A model that can write an approval, the store, coven's config or the profile config through any
  tool the map covers.
- Company LiteLLM configuration, gateway URLs, keys or model names in the repo.

## Approaches

1. **The same Python guard behind the existing adapter, widened** (picked). `guard.ts` already
   spawns the Python hooks with a Claude Code shaped payload; M3 maps every tool id, runs
   `prod_guard.py` with approvals for every session, and passes the session's role. One engine,
   one `guard.json`, one approval format; the Claude Code tests keep covering the engine.
2. **OpenCode's own permission rules** (`permissions` with `deny` per command pattern), generated
   from `guard.json`. Holds even if the plugin fails, but a glob cannot express the guard's
   reading of shell text, and approvals would mean rewriting session rules while a PM runs.
   Kept only as the existing backstop.
3. **A guard in TypeScript.** Faster per call, but a second engine to keep in step with the Python
   one, against the "one guard" direction of the shared-lexer work.

## Design

### Tool map (M3-2)

One table in `opencode/src/` (the one `deny-secrets.ts` has today, moved to its own module and
used by both guards):

| OpenCode id | Claude Code shape | The guard reads |
|---|---|---|
| `shell`, `bash` | `Bash` (`command`, `workdir` as cwd) | the command text |
| `read`, `write`, `edit`, `grep`, `glob`, `webfetch` | same names | paths, patterns, URL |
| `patch` | one `Write` per file header | each path |
| `task` (subagent) | named as reaching nothing | nothing, as on Claude Code (`_tool_refusal` reads only edit tools and MCP inputs); the subagent's own tool calls are guarded, and its session inherits the role |
| `todowrite`, `question`, `skill` | named as reaching nothing | nothing; allowed |
| `coven_ping`, `await_agents`, `coven_gm_claim`, `coven_pm_list` | named as reaching nothing | nothing; allowed |
| `coven_pm_launch`, `coven_send`, `coven_pm_resume`, `coven_pm_stop` | named; text tools | the brief or message text is not a command; allowed, as `SendMessage` is on Claude Code |
| `<server>_<tool>` of a configured MCP server (M3-3) | `mcp__<server>__<tool>` | the name, and the input scanned for zone paths as on Claude Code |
| anything else | none | refused: "coven's guard does not know the tool <id>" |

A test pins that every tool id OpenCode 2.3.2 registers (from Task 0's list) is in the table.

MCP names are split on the configured server names, not on the first `_`: with a server `my_srv`,
`my_srv_tool` maps to `mcp__my_srv__tool`. An MCP-shaped name that matches no configured server is
an unknown tool, and refused.

### Which sessions (M3-1)

`guard.ts` runs `prod_guard.py` (no `--no-approvals`) for every session. A PM-tree session gets
`COVEN_SESSION_ROLE=pm` in the child env as today, so the restricted rules apply; any other session
runs without the role, so only the target rule applies, as for a Claude Code GM. The GM's
per-call cost: one extra Python process per tool call (the gate exits at once when the guard is
off).

### Zones (M3-4)

The adapter passes the profile directory to the guard (`COVEN_OPENCODE_PROFILE` in the child env;
the plugin knows it). `prod_guard._zones` adds the OpenCode zones when it is set. The server guard
already refuses shell writes to the profile; the new zones cover the edit tools and MCP inputs.

### Approvals and the flow (goal 2)

No engine change: `_grants` matches the exact command (Bash) or exact tool name (after the MCP
rename). The overrides change: the PM's `APPROVED ... <id>:` handling and the manager's "Guard on"
section become the Claude Code text, with OpenCode's tool names in the examples. `coven opencode
setup` regenerates `opencode/content` and the override hashes as today.

### `coven guard explain` (M3-5)

`--tool <id>` maps an OpenCode id through a Python copy of the map; a test checks the Python copy
equals the TypeScript table (the way override hashes are pinned).

### Live check (Task 0, M3-8)

In a scratch profile with the fake model, offline: list the tool ids 2.3.2 registers (settles
`patch` vs `apply_patch`); see `execute.before` fire and a throw block for each built-in and for one
MCP tool (a local stdio test server); see the GM session's hook fire. A built-in that does not fire
stops the plan; MCP that does not fire selects the doctor refusal of M3-3.

## Error handling

Unchanged from M2: exit 2 refuses with the guard's text, any other exit, spawn error or the 30 s
timeout refuses. A guard that cannot read its config fails the way `prod_guard_gate.py` does on
Claude Code (off when the user's guard is off; refusing when it is on and broken).

## Tests

- Unit (node --test): the tool map (every Task 0 id present, unknown refused), the env each session
  kind gets, the zone env.
- Python: zones with `COVEN_OPENCODE_PROFILE`, explain with OpenCode ids, the map parity test.
- Offline e2e on the fake model in a served scratch profile: a PM's production command refused; the
  same command allowed after an approval for it; a different command still refused; the same
  command refused again once the approval is revoked; the GM session refused without an approval;
  an unknown tool refused; an MCP call refused or allowed per M3-3.

## Estimate

About 23-37 agent hours: live check 4-6, adapter and map 5-8, zones 2-4, MCP 3-5 (only if
supported), explain 1-2, overrides, README, known-gaps and the e2e 8-12.

## Questions for the user

1. M3-1: should the GM and plain OpenCode sessions get the production guard (refused unless
   approved), as on Claude Code? Recommendation: yes; it is the point of M3 and the same rule the
   user has on Claude Code. Cost: one Python process per tool call in the GM.
2. M3-3: should M3 support MCP servers in the coven profile (renamed and guarded), or keep the
   profile MCP-free and refuse any MCP tool? Recommendation: support it if the live check shows the
   hook fires (3-5 h more); otherwise the doctor refuses MCP servers.

## Left to the builder

The module name of the moved map, the e2e's fake MCP server, the exact wording of the unknown-tool
refusal, and how the plugin learns the profile directory (it already resolves it for the server
guard).

## CEO review (HOLD SCOPE)

Mode: HOLD SCOPE. M3 is the phase-3 row of an approved plan with a fixed done-when; the review
makes it hold, and names one smaller variant for the user's first question.

**Premise.** Without M3, every OpenCode production step goes through the GM by hand (M2 D5), and
the GM's own OpenCode session reaches production with no guard. The second is the real risk: the
user's standing rule on Claude Code is that nothing reaches production unapproved, and on OpenCode
it holds only for PM trees.

**Alternatives.**

| Approach | Effort | Risk | Note |
|---|---|---|---|
| Minimal: approvals for PM trees only (drop `--no-approvals`, rewrite the overrides, refuse unknown tools in PM trees); the GM stays unguarded | S, 8-12 h | Med | gives the guard-on flow, keeps the GM gap |
| The spec as written (parity with Claude Code) | M, 23-37 h | Low | picked |
| A TypeScript guard engine | XL | High | a second engine; against the shared-lexer direction |

Recommendation: the spec as written. The minimal variant is what a "no" to question 1 gives.

**Findings, by section.**

1. Architecture. The data path is one: tool call -> `execute.before` -> map -> Python guard with a
   Claude Code payload -> exit code. Shadow paths: an empty input (a tool with no args) maps to a
   payload with no command and passes the target rule as on Claude Code; a lookup of the session's
   role that throws counts as a PM (fail closed, as today); a store the guard cannot read refuses.
   No new state.
2. Error map. Spawn error, timeout (30 s), exit other than 0/2, unknown tool id, unreadable map
   entry: each refuses with a named message. New with M3-1: a broken `python3` refuses every tool
   in the GM too. That is fail closed and wanted; `coven opencode doctor` checks `python3` already,
   and the user's terminal is the way out. The docs say so.
3. Security. Attack surface shrinks (unchecked ids go). The approval scope (exact command, any
   session) is Claude Code's; binding to a session is a non-goal (M3-6). A model in the GM can't
   write an approval: the store is a zone for restricted sessions only, as on Claude Code, and the
   GM writes approvals by design. Plugin not loaded: `coven opencode gm` refuses when coven's
   plugin is not active (`src/coven/opencode/cli.py:113-138`), so a GM never runs unguarded.
4. Data flow edge cases. An MCP tool name with `_` in the server name is ambiguous
   (`my_srv_tool`): the map splits on the configured server names, not on the first `_`, and an
   unmatched MCP-shaped name is an unknown tool (refused). Added to the design as a builder rule.
5. Code quality. One map module shared by both guards (today it lives in `deny-secrets.ts`);
   Python keeps a parity copy pinned by a test. No other duplication.
6. Tests. Covered: map completeness, unknown refused, each session kind's env, zones, explain,
   approval allow/refuse e2e. Gap closed here: an e2e that a revoked approval (after `DONE`) refuses
   again.
7. Observability. The Python hooks log each decision to `<XDG_CACHE_HOME>/coven/logs/`; on OpenCode
   that is the profile's cache folder (`src/coven/opencode/runtime.py:86`), not `~/.cache`. The
   README names that path; `coven guard explain` works the same on both runtimes.
8. State. None new: approval files and `guard.json` at the store's HEAD.
9. API. The tool map is the contract with OpenCode; the pin (2.3.2) fixes it, and a pin bump
   re-runs Task 0's list test.
10. Performance. One Python process per GM tool call (the gate returns at once when the guard is
    off). Task 0 measures the added time per call on the scratch profile and reports it; no target
    is set, since refusing nothing is not an option.
11. UX. No UI. The refusal text is the Claude Code one.

**Summary.** Mode HOLD SCOPE. Strongest challenges: the GM's per-call cost (measured in Task 0),
MCP naming (spelled out above, M3-3), and a broken `python3` locking the GM (documented, fail
closed). Accepted scope: the spec. Deferred: binding approvals to sessions. Not in scope: a Claude
Code GM approving OpenCode steps, the local profile limits, aquelarre.
