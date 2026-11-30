# Guard holes before slice 3: `-c` strings, clustered options, unwrap depth

The user asked (2026-11-30) to close three holes the slice 2 final review found, before slice 3.
Each was there at 1e124b6 and is listed in `docs/known-gaps.md`. In each, a guarded body (a push, a
claude start, `opencode db`) piped into the program gets through.

## Goals

1. **`-c` strings.** The shared `wrapper_commands.runs_stdin_as_commands` reads only the first word
   of a `-c` string (`_starts_a_shell`, used by `_shell_reads_stdin` and
   `_command_string_reads_stdin`). The goal is for the shared test to read the whole string as shell
   commands, so that `sh -c 'exec sh'`, `sh -c 'true; sh'`, `sh -c '(sh)'`, `su -c su`,
   `su -c 'sudo -s'` and `script -qc su /dev/null` run stdin in pm and prod. opencode already
   refuses them by name.
2. **Clustered options in opencode.** opencode's `_skip_options` reads a glued cluster
   (`sudo -nu x sh`, `sudo -Hnu x sh`, `env -iu A sh`) as one flag, so the value becomes the
   command. The goal is for opencode to read clusters letter by letter.
3. **Unwrap depth in opencode.** `_walk` stops after `MAX_UNWRAP = 16` wrappers and returns the
   17th wrapper as the command. The goal is for a chain still unwrapping past the limit to refuse.

## Non-goals

- The missing deadline on long `su -c su` chains in opencode (item 4 in known-gaps) stays
  documented and open.
- One shell tree for all guards (slice 3).
- pm's approval path.

## Constraints

- No verdict moves toward allow in any guard, and pm's approval path does not change. This is
  checked by a differential against main 624625b.
- Fail closed: a `-c` string the scanner cannot follow, an expansion, or depth past the bound reads
  as "runs stdin".
- Corpus pins come first, and each one fails on main.

## Design

**Hole 1, shared.** `_starts_a_shell` stays as the fast path. When it says no, the value is parsed
with `shell_words.simple_commands`. Each simple command's words are asked with
`runs_stdin_as_commands`, through the same wrapper walk, with a depth bound of 8 (opencode's
`MAX_NESTING`). Any yes is a yes. The parser returning None, a word that is an expansion, or depth
past the bound is also a yes. `wrapper_commands` loads `shell_words` the way the guards do
(`hook_support.sibling`). The glued `-qc` form and `--command` read their value the same way.

**Hole 1, prod.** prod splits a segment on whitespace before asking the shared test
(`_runs_stdin`), so a quoted `-c` string reaches it as several words. prod also asks the shared test
on the segment parsed by `shell_words`, keeps the old reading, and ORs the two answers. The change
is additive, so nothing moves toward allow.

**Hole 1, pm.** pm passes quoted values as one word, and its `_exec_wrapper_has_no_command` already
asks the shared test first. pm's own `--session-command` rule (Ruling s2-6) already refuses, so it
is unaffected.

**Hole 2.** `_skip_options` reads a cluster letter by letter against the same `WRAPPER_SYNTAX`
entry. opencode's rule that an unlisted option is a flag stays (s2-2). A valued letter consumes the
glued rest or the next word. Because reading a word as a value can hide a command
(`sudo -nu opencode db`), the cluster's valued position goes into opencode's existing loose
readings. Both readings are checked, and any refusal wins.

**Hole 3.** After the walk's loop, if the first word it did not consume is still a wrapper,
`_walk` raises `RefusedError("a command under more than 16 wrappers cannot be checked")`. A chain
of exactly 16 wrappers that ends in a plain command is still checked normally.
