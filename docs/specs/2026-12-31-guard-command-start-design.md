# The guard finds the program where the shell does

Status: approved by the owner on 31 December 2026 (the fix, and the second lock in rule 4).

## Problem

The production guard sometimes takes the wrong word for the program of a command, so that commands behind
some assignments are not read. The rules that name a program then lose it: starting an assistant, changing
coven's setup, a remote host that is not written out, and some writes to protected places.

## What changes

All of it holds in a role session only, and only adds refusals.

1. **One more reading.** Beside the readings it has, the guard reads the text once more with the words cut
   where the shell cuts them. This holds for every word that may stand in front of a program: an assignment
   of any kind, the file of a redirect, the value of a wrapper's option.
2. **Only in live code.** That reading looks at text the shell runs: the command, its substitutions, the
   text handed to a shell. A commit message, a comment and a quoted heredoc are data and stay so.
3. **A text the reader cannot follow** gets the added reading everywhere. In doubt it refuses.
4. **A second lock on the role.** A role session may not start coven or claude with its environment taken
   away, because the role cannot be seen there. The message says why. The lock reads the words that `env`
   is given itself and does not depend on the program that the other rules find, so that it holds when
   rule 1 fails.

The readings of today stay. The new one can only refuse more.

## What must be refused

Each alone, behind each kind of word in front, and inside a text handed to a shell:

- starting claude or codex, also with the environment taken away;
- `coven approve`, `coven setup`, `coven memory init`;
- a remote command whose host is not written out;
- deleting the home folder or `.config`; a write into a folder above the memory store;
- a write to each protected place.

## What must keep passing

- The same words in front of harmless commands: test runs, `git log`, `ls`.
- A protected command named as data: in a commit message, a comment, a quoted heredoc, a search pattern.
- An environment taken away in front of any other program.

## How it is checked

- Tests first, from the two lists above, for each kind of word in front.
- The verdict corpus gets one row per kind and its harmless twin. No verdict moves towards allow.
- Real commands, judged and never run, before and after: counts only. More than 10 harmless ones newly
  refused by a rule: the list goes to the general manager before the work goes on.
- Time: the deadline tests stay green, and the longest texts of the timing tests take at most twice as long.
- A review of each task, then a final review that looks for forms the tables do not have.

## Not in this change

- Other ways to lose the environment, such as another user's session or a service manager. They go to the
  known gaps as a class.
- The guards for OpenCode and Codex keep their own readers. The Codex copy of this guard is rendered again.
