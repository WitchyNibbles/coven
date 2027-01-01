# The layout of a project's state record

What the record must hold is in [SKILL.md](SKILL.md), "Your state". This file says how it is written.

## The file

`<store>/projects/<key>/<key>-state.md`, in the memory entry format (`name: <key>-state`,
`type: project`).

- `<key>` is the folder name of the repo's main checkout.
- The PM code `<code>` is the key with every character other than A-Z, a-z, 0-9 and `-` turned into
  `-`, then lower-cased, so a non-ASCII letter always becomes `-`.
- `coven pm health` finds the record by `<key>` and derives `<code>` this same way.

## The PM paragraph

It holds the main repo's path, the PM session name `pm-<code>`, its `id` and `sessionId`, and the
project status. Write these two exact lines first:

```
Project status: <running|idle|waiting for a slot|done>
sessionId <uuid>
```

- The `sessionId` is the current session's: update it at every resume.
- When either changes, edit the lines in place or add the pair again below: `coven pm health` reads
  the last `Project status:` line with one of the four values and the last `sessionId` line.
- Quote no PM message that holds either line shape.

## Tasks

Each task has one status: `open`, `waiting on user`, `waiting on approval` or `done`.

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
