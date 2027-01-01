<!-- opencode override of skills/manager/resume.md sha256:94b6db4efe72186c73686cd9088a3db5b1d8b112fc5c092966afa77cb341609c -->
# Resuming a PM, or launching one in its place

The rules on approvals and on asking the user stand in [SKILL.md](SKILL.md), "Session start". This
file holds the steps.

## Resume

Call `coven_pm_resume {code, text}`. It shows a hidden PM in the list again and sends it a turn that
starts with `RESUMED by gm`, then your text. The text is not checked or framed: write the prefixes
yourself.

- A PM archived in OpenCode must be unarchived there first; the resume refuses it and sends nothing.
- If it says there is no PM with that code, the session is gone: launch a new PM in its place.

## A launch in its place

Launch a new PM (SKILL.md, "Launch") with a resume brief built from the record. Beside the fields of
every brief it has:

- `Done:` the tasks done, with their result.
- `Answers given:` each `<project>/<task>`: answer. A reply `ANSWER` or `DENIED` that the PM has not
  got yet goes here.
- `Open questions:` the ones sent and not yet answered.
- `Approved steps:` the commands and their result, and whether a `DONE` reported them run. An
  `APPROVED` that the PM has not got yet goes here.

A `TASK` that the PM has not got yet goes among the tasks.
