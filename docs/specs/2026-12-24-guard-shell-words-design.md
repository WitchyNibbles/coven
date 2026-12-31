# A word the guard cannot read is refused where a file is written

## Why

The production guard reads a command the way bash splits it. Claude Code's Bash tool may run zsh, and
the two shells do not read every word alike. Four gaps, all found by judging texts:

- A pattern in parentheses inside a word: zsh (and bash with `extglob`) reads it as part of the word,
  the guard as a shorter word and a subshell. A protected place named through such a word is not seen.
  This concerns every protected place.
- A relative path after a change of folder whose target the text does not tell: the rule for Claude
  Code's user folder judges it by its first folder only. The other protected places judge every folder
  in it.
- A change of folder over a link and then back up: the shell goes back by name, the guard by the real
  folder. Only the user folder's rule misses a write that way.
- A process number right before a bracket or a quote: the shared scanner takes its second `$` for the
  start of an expansion, so it reads the rest of the text wrongly.

## What changes

Rules 1 to 4 hold in a role session only. Every rule only adds refusals,
with the one exception under "How it is checked".

1. **A word that bash and zsh read differently, where a file is written, is refused.** Such a word:
   - has an unquoted parenthesis that opens no command, no array and no function, or a zsh number
     range;
   - or starts with a `~` and a name the machine does not know.

   The rows are in `WORDS` and `WRITES` of tests/hooks/test_prod_guard_shell_words.py.
   "Where a file is written" means the target of a redirect, and an operand of a command that does more
   than read. The message names the word and says to write the path out. It comes after the rules of
   today, so a call that is refused now keeps its message.
2. **These are not such words** and keep today's answer: a subshell (`time ( … )` too), a function,
   `$( … )`, `<( … )`, `>( … )`, `$(( … ))`, an array `a=( … )`, anything quoted, a git format
   (`--format=%(refname)`), the header of a `for` or a `case`, `[[ … ]]`, and any word of a command that
   only reads.
3. **After a `cd` the text does not tell, a relative path is judged by every folder in it.** For the user
   folder: `.claude`, or a glob that can stand for it, as any component of a written word.
4. **`cd` over a link is read both ways**, by name and by the real folder, and a write is refused when
   either reading reaches a protected place.
5. **The scanner reads no expansion that starts in a process number.** It gives up on such a text, as
   it does on `${ … }` and any other form it cannot read, and its callers already refuse or judge the raw
   text then. The guard's own readers and the push check for project managers have readers of their own
   with the same mistake, and get the same rule.
   The push check also gives up on an operator that is cut over two lines and on the old forms of
   arithmetic, and finds a guarded word that is cut over lines, both in a text it gave up on and in what it
   searches without reading it as commands. The price, in both: a `g` at a line's end and an `h` on the
   next line count as `gh`. The rows are in tests/hooks/test_shell_words.py and
   tests/hooks/test_pm_permissions.py.

The guard does not learn zsh's grammar. A group that could match a harmless name only is refused too: the
way out is to write the path. When the guard cannot follow the quotes of a text at all, a glued `(` outside
the quotes and heredoc bodies it can see is refused as well: in doubt it refuses.

Two small things go along: a comment in the Codex gate's `written()` that newer code made wrong, and the
text below in the known gaps.

## What stays as it is

From real sessions (213,830 distinct commands, counted, none quoted here), a draft of rule 1 newly refuses
fewer than 20. One is a real write (a removal by a zsh qualifier); the rest are texts whose quotes the
guard cannot follow. No real command uses `~name`. The harmless forms are in the test table, each with
today's answer:

| Shape | Example |
| --- | --- |
| a qualifier in a read or a loop | `ls -d /tmp/x-*(N)`, `for f in *(N); do grep -q a $f; done` |
| a format with parentheses | `git for-each-ref --format=%(refname:short)` |
| a subshell, a function, an array | `(cd /tmp && make)`, `time (make)`, `f() { ls; }; f`, `a=(x y); echo ${a[1]} > /tmp/o` |
| zsh's flags in a parameter | `F=(${(f)"$(git diff --name-only)"}); git add $F` |
| a substitution, arithmetic | `diff <(ls a) <(ls b) > /tmp/x`, `echo $((1+2)) > /tmp/x` |
| quoted text | `grep -E 'a(b\|c)' /tmp/a > /tmp/o`, `python3 -c 'print(1)' > /tmp/o` |
| a pattern a reader takes | `grep -E ^class.(A\|B) /tmp/a` |
| a project folder that shares a name | `cd $X; sed -i s/a/b/ src/coven/cli.py`, `cd $W; tee tests/plugins/x.py` |

A write to a word with a pattern in parentheses is refused from now on, on purpose, also where every
name it can match is harmless: a removal by a zsh qualifier or by a choice of names, a copy of such a choice.

## Where the hunt ends

After this change a new spelling gets a fix when an agent could write it by chance or as normal work, or
when it reaches a push to a protected branch or an approval. The others go into `docs/known-gaps.md` as a
class, with no recipe. That file says it at the top of "Production guard": a guard that reads text cannot
hold every spelling of a shell; it is there for a project manager's mistakes, and the committed approvals
and branch protection are the boundary.

OpenCode's guard and the Codex gate keep their listed gaps: they are not part of this change.

## How it is checked

- Tests first: the harmless table, then each refused shape × write form × protected place, on made-up homes.
- The verdict corpus gets one row per class and its harmless twins. No verdict moves towards allow, for
  rule 5 in the four hooks that use the scanner. One exception, in the push check: a text in double
  quotes that only prints a process number and a parenthesis is no longer refused, as nothing in it
  runs.
- A comparison on 9,828 real commands, before and after, counts only. More than a handful of harmless ones
  newly refused by rule 3: the list goes to the GM before the work goes on.
- The same rows on the released 0.4.0, for the report.
- Task reviews, then `coven:final-reviewer` on the whole branch.
