# Resuming a PM, or launching one in its place

The rules on approvals, on what the PM may be started with and on asking the user stand in
[SKILL.md](SKILL.md), "Session start". This file holds the steps.

## Resume

1. Read its log first (SKILL.md, "Read a PM's log"), so that a message it could not deliver is
   handled.
2. If the PM still runs, `claude stop <id>` before you resume it (`coven pm status <code>` shows the
   id).
3. If the record holds replies that never reached the PM, write them to the PM's brief file
   (`${XDG_CACHE_HOME:-~/.cache}/coven/briefs/pm-<code>.md`) as SKILL.md says; it is the `--add` file.
4. Ask the CLI for the command:

   ```sh
   coven pm resume <code> --gm <your name> [--add <file>]...
   ```

   It writes the prompt file (a note that you resumed it with your session name, then each `--add`
   file) and prints one command; it starts nothing. It refuses, with its reason, when the PM still
   runs, the session name is not `pm-<code>`, or its working directory or agent file is gone.
5. Run exactly the printed command in your Bash tool.
6. Claude Code starts a copy of the conversation: record the copy's new `id` and `sessionId` (from
   `coven pm status <code>`), then subscribe (SKILL.md, "Launch").

## When the resume fails

If the transcript is gone, launch a new PM (SKILL.md, "Launch") with a resume brief built from the
record. For any other refusal, fix the reason it names and resume again. Do not launch: `coven pm
launch` does not check whether the PM still runs. If the reason cannot be fixed and the PM does
not run, launch a new one in its place.

Beside the fields of every brief, a resume brief has:

- `Done:` the tasks done, with their result.
- `Answers given:` each `<project>/<task>`: answer. A reply `ANSWER` or `DENIED` that the PM has not
  got yet goes here.
- `Open questions:` the ones sent and not yet answered.
- `Approved steps:` the commands and their result, and whether a `DONE` reported them run. An
  `APPROVED` that the PM has not got yet goes here.

A `TASK` that the PM has not got yet goes among the tasks.

## When a `coven pm` command fails

- `coven pm health`: fall back to `claude agents --json --all`, which lists PM sessions, stopped ones
  included. Each row's `id` is what `claude logs` and `claude stop` take, its `sessionId` what a
  resume takes. For each `running` record:
  - Its PM is listed and not stopped: subscribe to it again (SKILL.md, "Launch"). If it is idle, read
    its log.
  - Its PM stopped, retired or is gone: read its last output first, then resume it.
- `coven pm status --full <code>`: read the last `assistant` text entry of the transcript
  (`ls ${CLAUDE_CONFIG_DIR:-~/.claude}/projects/*/<sessionId>.jsonl`).
