<!-- opencode override of skills/manager/state-record.md sha256:4d28dd708a527967499253affae4e8230a3cf5f3c4f0ce32b6ad8abdc7f76b4c -->
# The layout of a project's state record

What the record must hold is in [SKILL.md](SKILL.md), "Your state". This file says how it is written.

## The file

`<store>/projects/<key>/<key>-state.md`, in the memory entry format (`name: <key>-state`,
`type: project`).

- `<key>` is the folder name of the repo's main checkout.
- The PM code `<code>` is the key with every character other than A-Z, a-z, 0-9 and `-` turned into
  `-`, then lower-cased. `coven_pm_launch` refuses a code that is not lower-case letters, digits and
  dashes, starting with a letter or digit, or that is longer than 200 characters.

## The PM paragraph

It holds the main repo's path, the PM session name `pm-<code>`, its session id (the launch result
names it) and the project status. Write the status first, as one exact line, and edit it in place
when it changes:

```
Project status: <running|idle|waiting for a slot|done>
```

## Tasks

Each task has one status: `open`, `waiting on user` or `done`.

## The repo's origin

Once, when you first record a project, run `git -C <repo> remote get-url origin`. A repo with no
origin gets no line. Otherwise write `origin: <url>`, with any `user:token@` part of the URL left
out, on its own line in `<store>/projects/<key>/INDEX.md`:

- If the file exists, put the line right under its first (comment) line, above the first `- ` entry
  line. If it does not, create it holding only that line: the store's pre-commit hook adds the header
  and the entry lines.
- Stage it with the state record in the same commit.

The hook keeps the line, and the memory block warns a later session when another repo with the same
folder name shows a different origin.
