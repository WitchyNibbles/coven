# The guards read a path the way the kernel does: design

## Problem

A guard judges a path by its text and by `os.path.realpath`. Both can differ from where the kernel
opens it:

- `os.path.normpath` drops a `..` before it follows the link in front of it, so `/dev/fd/../x` is
  read as `/dev/x` and is really in `/proc/<pid>/`.
- `os.path.realpath` follows the links of the process that asks. `/proc/self/cwd` is then the hook's
  own folder, not the folder of the shell that will run the command.
- Two slashes at the start survive `normpath`, so a check for a text that starts with `/proc/`
  misses `//proc/`.
- A glob is compared as text, so one that goes through a link, or matches the link's own name, is
  never compared with the folder it leads to.

With a role session whose folder is a protected one, or that moved there with `cd`, some spellings
of the current folder therefore pass where the plain path is refused. The cause is the same in four
hooks: `prod_guard.py` (writes to Claude Code's user folder), `pm_permissions.py` (which repository
a push runs in), `opencode_server_guard.py` and `deny_secrets.py`, with `codex_tool_gate.py`
handing on a path it has already shortened.

A second, separate gap in `prod_guard.py`: the files that `tee` writes are looked up only when the
command's first word is exactly `tee`. Behind a wrapper the guard reads past, or by its full path,
its files are not judged.

## Rules

`hooks/path_walk.py` walks a path one component at a time and follows each link as it meets it. It
opens nothing. It knows the links of `/proc` and `/dev` by name, because their targets depend on the
process that asks. For each place a path may lead to it says whether the walk went by a process's
own link (its folder, its root, an open file with more path after it), and whether it ends in
`/proc`.

Every changed check is "what it said before, or what the walk says". So no call that is refused
today is allowed after this change. In doubt the answer is a refusal.

1. Production guard, a written word (a redirect, the target of `cp`, `tee`, `rm` and the like, the
   file of an edit tool): refused for the user folder when the walk goes by a process's own link or
   ends in `/proc`. `/dev/null`, `/dev/stdout`, `/dev/stderr` and `/dev/tty` with nothing after them
   stay allowed.
2. Production guard, any other word of a command that does more than read: refused for the user
   folder when the walk goes by a process's own link. Whether an unknown program writes there cannot
   be told, and whose folder it is cannot be told either. A word that is only the operand of a
   reader (`readlink`, `ls`, `find` with no action) keeps today's answer, whatever else the command
   does: looking up a process's folder and then stopping it is everyday work.
3. Production guard, every protected place: a word, a glob or a tool's path is judged by each place
   the walk finds, as well as by its text. A bracket set in a glob is read as the shell reads it
   (`[^...]`, a class by name).
4. Production guard, what `tee` writes is judged after the wrappers the guard reads past and by the
   program's own name. The value glued to a short option (`-oFILE`) counts as a word for every
   place, as it already does for the user folder.
5. PM permissions: a `cd`, a `git -C` or a body file whose walk goes by a process's own link or ends
   in `/proc` is not approved. Nor is a `cd` to a relative folder while `CDPATH` is set in the
   hook's environment, unless the folder starts with `./` or `../` or is `.` or `..`: the shell may
   then go elsewhere.
6. OpenCode guard: a word or a working folder whose walk goes by a process's own link is closed, to
   read or to write. A path that ends at a closed place by the walk is closed too.
   `/proc/cpuinfo` and `/proc/self/status` keep today's answer.
7. Secrets hook: a write whose walk goes by a process's own link or ends in `/proc` falls under the
   rule for `/proc` that exists. A read of a login file is also judged by the places the walk finds.
8. Secrets hook, its own commit: a Read, Grep or Glob that reaches a `.env` file or the `.ssh`
   folder by a link is refused. Today only the login files are found that way.
9. Codex tool gate: `written()` also returns the path as given and the places the walk finds, so the
   guard behind it judges the file Codex opens.

A refusal by rule 1, 2, 5 or 6 says what to do: write the folder's own path.

## What does not change

- `/dev/fd/1` and `/proc/self/fd/1` as a written file stay refused.
- Reads of the user folder through such a path in a command that only reads stay allowed.
- `_resolve`, the lexer, the wrapper tables and every approval stay as they are.
- A process of another user (`/proc/1/cwd`) still ends in the hook's "internal error" refusal where
  it does today.

## Packages

A hook loads the module the way it loads `shell_words`: by path, next to itself, on first use, inside
its catch-all. A package that lacks it refuses the calls that need it. It goes into the Codex
package's file list, from which the managed copy takes its own.

## Limits

A pattern that costs too much to follow ends in doubt, which refuses.

A bind mount, a mount namespace and a folder that changes between the check and the run are not
seen. `CDPATH` set as a shell variable that is not exported is not seen either. Both go into
`docs/known-gaps.md`.
