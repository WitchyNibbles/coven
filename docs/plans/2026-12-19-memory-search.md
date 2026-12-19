# Memory that works: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: use coven:subagent-driven-development to implement this
> plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a role finds an old lesson with one command, and the agent that writes the code gets it before
it starts.

**Architecture:** `coven memory search <words>` reads the memory store and prints the entries that hold
the words, with line numbers. The production guard treats its words as data, so a search may name a live
system. The role texts use it in place of tools the roles do not have, and put what it finds into the
implementer's and the reviewer's prompt as `## Known traps`.

**Tech stack:** Python standard library, pytest; Markdown role texts with wording tests.

**Spec:** `docs/specs/2026-12-19-harness-0-5-design.md`, the part "PR 3" and "Rules for every PR".

## Global constraints

- Standard library only. No suppressions, no weakened lint, type or coverage rules, never `--no-verify`.
- The search writes nothing: no index, no cache, no log, no lock, no bytecode next to the hook files.
- Handoffs and approvals are never searched, and no symlink is followed.
- No match is exit 0 with a message. A store that is missing or cannot be read is an error with a
  non-zero exit, never "no match".
- Everything in tracked files is invented: no client, person, host or real system. Nobody reads the
  user's own store while working on this plan.
- The OpenCode copy changes in the same PR: the override with its new hash, then the generated content
  (`uv run python -m coven.opencode.content`).
- Commits carry no `Co-Authored-By` trailer and no "Generated with" line, and end with the
  `Claude-Session:` line the dispatch gives.

## Review focus

What the spec does not spell out and a person would hit first; each has its test in the task named:

1. The words come as one quoted argument (`coven memory search "shopctl run function"`): they are split
   at blanks, never looked for as one phrase (Task 1).
2. The lesson is in another project: the output always says which folders were searched and that `--all`
   adds the others (Task 1).
3. A large reference entry holds every word somewhere, and a short lesson holds them on one line: the
   lesson comes first (Task 1).
4. A search for a word that looks like a command or a path (`claude`, `coven setup`, `approvals`): the
   guard reads it as data (Task 2).
5. An entry with a name, a description or a line that holds control characters: it is printed clean, on
   one line (Task 1).

## Files

- `src/coven/memory/search.py` (new): reads the entries and ranks them. Text out, nothing written.
- `src/coven/memory/keys.py` (new): the loader of `hooks/project_key.py`, moved from `adopt.py` on its
  second use.
- `src/coven/memory/__init__.py`: the `search` subcommand.
- `src/coven/doctor.py`: the warning about large entries.
- `hooks/shell_words.py`, `hooks/prod_guard.py`: the words of a lone search are data.
- `agents/project-manager.md`, `instructions/routing.md`, `skills/manager/SKILL.md`,
  `skills/shared-memory/SKILL.md`, `skills/subagent-driven-development/` (the skill and the two prompt
  templates), the OpenCode overrides of those that have one, and the generated `opencode/content/`.

Tasks 1 and 2 share no file and may be built at the same time, each in its own worktree. Task 3 needs
Task 1's output format; Task 4 needs all three.

---

### Task 1: `coven memory search`, and a warning about entries too large to read

**Files:**
- Create: `src/coven/memory/search.py`, `src/coven/memory/keys.py`, `tests/memory/test_search.py`
- Modify: `src/coven/memory/__init__.py`, `src/coven/memory/adopt.py`, `src/coven/doctor.py`,
  `tests/test_doctor.py`

**Interfaces:**
- Produces, in `coven.memory.search`:
  - `Found(path: Path, description: str | None, held: int, lines: tuple[tuple[int, str], ...])`, frozen;
    `held` is how many of the words the entry holds
  - `split_words(arguments: Sequence[str]) -> tuple[str, ...]`: split at blanks, folded, each once, in
    order; `CovenError` when nothing is left
  - `search(store: Path, words: Sequence[str], key: str, *, everywhere: bool) -> list[Found]`, best first
  - `report(found: Sequence[Found], words: Sequence[str], scope: str) -> list[str]`
- Produces, in `coven.memory.keys`: `project_key(cwd: Path) -> str` and `normalise(name: str) -> str`,
  both from `hooks/project_key.py`, loaded the way `adopt._key_form` does it today (no bytecode written
  next to the hook files). `adopt.py` uses it.
- The command: `coven memory search WORD... [--all]`.

**What it reads.** Every `.md` file but `INDEX.md` and `README.md` (`entries.NOT_ENTRIES`), directly in
`user/`, `systems/` and `projects/<key>/`; with `--all`, in every `projects/*/`. `<key>` is the project
key of the working folder, as the memory hook finds it. A key with no folder in the store is not an
error. Symlinked folders and files are left out. Bytes that are not UTF-8 are replaced.

**What matches.** A word matches anywhere inside another one. Both sides are folded: NFKD, combining
marks dropped, `casefold()`. Folding is done line by line, so line numbers are those of the file.

**The order.** Most words held; then most words on one line; then the path. At most `10` entries.

**The output**, for `coven memory search shopctl function parcel` in a project named `work`:

```
/store/projects/work/without-labels-night.md
  The night in November when no parcel got a label
  8: Cause: `shopctl run` reads a script line by line, so a function defined in it is gone
/store/systems/shop-tools.md (partial: 2 of 3 words)
  How to use shopctl
  41: ...
3 more entries left out; add a word to narrow it down
searched user/, systems/ and projects/work/; --all adds the other projects
```

- Paths are absolute, so the Read tool can open them.
- Up to 3 lines per entry, the ones that hold the most words, printed in file order. The front matter is
  never among them: its description has its own line. Descriptions and lines are cut to 200 characters
  and go through the same cleaning as doctor's `one_line` (reuse it; move it to a module both may
  import).
- With no match: `no entry holds any of: <words as typed>`, then the `searched` line, exit 0.
- With `--all` the last line says `searched user/, systems/ and all projects`.

**Errors.** No store folder, a folder that is not a store (`store.is_store`), or an entry or folder the
system refuses to read: `CovenError` with the path, exit non-zero, nothing that reads like a result.

**Doctor.** A check next to the store's: entries over `60_000` bytes in `user/`, `systems/` and every
`projects/*/` are a `warn`, with the count and the three largest (path inside the store and size),
largest first: an agent cannot read one in one go. None over: `ok`. No store: the same outcome as its
neighbours.

- [ ] **Step 1: write the failing tests** in `tests/memory/test_search.py`, with a store built by the
  helpers in `tests/memory/memory_support.py`. Through the command (exit code and output) unless the name
  says otherwise:
  - `test_an_entry_that_holds_every_word_comes_first`
  - `test_a_lesson_on_one_line_comes_before_a_reference_that_holds_the_words_apart`
  - `test_the_closest_entries_are_marked_partial`: `(partial: 2 of 3 words)`
  - `test_case_and_accents_do_not_matter`: `MEDIACION` finds `mediación`, and the other way round
  - `test_quoted_words_are_split`
  - `test_a_word_given_twice_counts_once`
  - `test_only_this_project_is_searched_unless_all_is_given`
  - `test_a_worktree_searches_the_project_of_its_main_checkout`
  - `test_handoffs_and_approvals_are_never_searched`: with and without `--all`
  - `test_indexes_and_readmes_are_not_results`
  - `test_a_linked_folder_or_entry_is_not_followed`
  - `test_lines_carry_the_number_of_the_file_and_stop_at_three`
  - `test_a_long_line_is_cut_to_200_characters`
  - `test_control_characters_are_not_printed`
  - `test_ten_entries_are_shown_and_the_rest_counted`
  - `test_no_match_says_so_and_exits_0`
  - `test_a_missing_store_is_an_error`, `test_a_folder_that_is_not_a_store_is_an_error`,
    `test_an_entry_that_cannot_be_read_is_an_error`
  - `test_a_search_writes_nothing`: the store's tree (names, sizes, times) and `git status` are equal
    before and after, and no `__pycache__` appears in `hooks/`
- [ ] **Step 2: run them**: `uv run pytest tests/memory/test_search.py -q`. Expected: all fail, the
  command does not exist.
- [ ] **Step 3: move the key loader** to `keys.py`, run `tests/memory/test_adopt.py`, commit
  (`refactor(memory): the project key has one loader`).
- [ ] **Step 4: implement the search**, run the tests of Step 1, commit
  (`feat(memory): coven memory search`).
- [ ] **Step 5: the doctor check**, tests first: `test_large_entries_are_a_warning_with_the_three_largest`,
  `test_an_entry_of_60000_bytes_is_fine`, `test_no_store_gives_the_same_outcome_as_the_store_check`.
  Commit (`feat(doctor): warn about memory entries too large to read in one go`).
- [ ] **Step 6: the check**:
  `python3 .coven/check.py fast tests/memory tests/test_doctor.py tests/test_cli.py tests/test_privacy.py`.

---

### Task 2: the guard reads the words of a search as data

**Files:**
- Modify: `hooks/shell_words.py`, `hooks/prod_guard.py`, `tests/hooks/test_shell_words.py`,
  `tests/hooks/test_prod_guard.py`, `tests/hooks/guard_corpus.py`

**Interfaces:**
- `shell_words.code_text(command, lone=(), lone_data=())`: `lone_data` is the fixed first words of a
  command whose other words are data. The guard passes `("coven", "memory", "search")`.
- A simple command is such a search when: its first words are exactly those, written plainly; it has at
  least one more word; the value of every word is known (no `$`, glob, `~`, brace or substitution); it
  has no redirection (a heredoc included), no pipe on either side and no assignment before it; and the
  text has no `(`. It then counts as inert, and is blanked whole, under the rules `lone` already has:
  every other command on the line must be inert, and nothing is blanked when what is left as code holds
  a `$` or a backtick.

Nothing else in the guard changes: the rules that read the command as written, not its code text, keep
reading it. If one of them refuses an honest search, report it with the rule's name before touching it.

- [ ] **Step 1: write the failing tests.**
  In `test_shell_words.py`: a search alone is blanked; next to `git status`, `ls` and `printenv ROLE_X` it
  is blanked; and it stays code, unchanged, in each of these:
  `coven memory search orders-db | sh`, `... | tee x`, `echo x | coven memory search orders-db`,
  `... > f`, `... < f`, `... 2>&1`, `... <<'EOF'`, `... $(id)`, a backtick, `$HOST`, `*.md`, `~/x`,
  `{a,b}`, `... && psql`, `...; sh`, `... & unset $_`, `X=1 coven memory search orders-db`,
  `a=(coven memory search orders-db)`, `/tmp/coven memory search orders-db`,
  `coven memory searches orders-db`, `coven memory search` with no word, `coven memory sync orders-db`,
  `env coven memory search orders-db`, `xargs coven memory search orders-db`.
  In `test_prod_guard.py`, for a project manager session and a guard with a target: searches that name
  the target's host and its system, `claude`, `coven setup`, `approvals` and the store's folder names
  pass; `coven memory search x && <a command on the target>` is refused, and so is every line of the
  list above that holds a target.
  In `guard_corpus.py`: entries for the same kinds, with the columns the file uses, for every session
  kind it has.
- [ ] **Step 2: run them** and see them fail for the right reason: the searches that should pass are
  refused today; the refusals already hold.
- [ ] **Step 3: implement**, and say it in the two module docstrings, where the inert table and the list
  of what the guard refuses are.
- [ ] **Step 4: the check**:
  `python3 .coven/check.py fast tests/hooks/test_shell_words.py tests/hooks/test_prod_guard.py tests/hooks/test_prod_guard_adversarial.py tests/hooks/test_guard_corpus.py tests/test_hook_cost.py`.
  Commit (`feat(guard): the words of a lone memory search are data`).

---

### Task 3: the roles use it

**Files:**
- Modify: `src/coven/defects.py`, `tests/test_defects.py` (Step 0 only);
  `agents/project-manager.md`, `instructions/routing.md`, `skills/manager/SKILL.md`,
  `skills/shared-memory/SKILL.md`, `skills/subagent-driven-development/SKILL.md`,
  `implementer-prompt.md` and `task-reviewer-prompt.md` in that folder, the five overrides under
  `opencode/overrides/` that copy one of them, the generated `opencode/content/`
- Test: `tests/test_skills_text.py`, `tests/test_routing_text.py`

The wording is the implementer's, short, in the style around each edit. What it must say:

1. **Looking something up.** Every place that names Grep, Glob or `rg` for the store names
   `coven memory search <words>` instead: the project manager's ladder (step 1, precedent) and its
   "Memory" paragraph, the routing's "Shared memory", the manager's "Answering a QUESTION" step 1, and
   three bullets of the shared-memory skill. Opening an entry stays the Read tool, by the path and line
   numbers the search prints. With a guard on, a Bash call that names the store's path is still refused:
   the search does not name it. Use the two or three words that name the tool, the system or the
   mistake, and search again with other words before saying that there is nothing.
2. **Known traps, the project manager.** Before the first dispatch of a task, it searches for the tools,
   commands and systems the task uses, and opens an entry whose lines look like a trap for this work.
   What applies goes into the implementer's prompt and the reviewer's under `## Known traps`: at most 5
   lines, each the trap and how to avoid it. With none, the part is left out. This holds for a small
   task dispatched without a plan too.
3. **Known traps, the skill and its templates.** subagent-driven-development says the same at "Dispatch
   the implementer" and "Review the task". The implementer's template has the optional part after
   `## Context`; the reviewer's has it next to the global constraints, with one sentence: check the diff
   against each trap, and a diff that walks into one is a finding.
4. **A script for production.** Before a script goes into a `PROD-STEP`, it runs once locally the way
   production will run it: the same entry point and the same way of passing it (a file, stdin, a
   wrapper). That run uses a local or fake target, never production settings. When that is not possible
   it is not run, and the step says so. In the project manager's "Production".
5. **The second time.** Search before saving a lesson. When the store already holds it, the note has
   failed once, so a second note is not the answer: a check is (a test, a lint rule, a wrapper). It goes
   into the current task when it fits there; otherwise the general manager offers it to the user as a
   task, and starts nothing by itself. In the shared-memory skill; the project manager says in `DONE`
   which lesson came back; the manager's text on saving the facts a project manager sends says the offer. The routing's line "A
   mistake made twice becomes a lint rule, a type or a test." becomes the same rule in one sentence that
   starts with the search.

- [ ] **Step 0: three leftovers of PR 2**, their own commit, tests first
  (`fix: an honest defect line is never read as two, and a stopped step waits for the answer`):
  - `SECOND_DEFECT` in `src/coven/defects.py` needs the whole start of a second line: id, bar, state
    (with its date when it has one) and another bar. These are one defect each:
    `- D1 | open | a | 2026-01-01 | p/fix-d1 | open handles leak`, and descriptions with
    `run with -D1 | open the file` and `foo -d1 | accepted values`. The refusals of today stay.
  - A test that a list line with the note `(accepted for now: 2026-01-02, a/one)` parses, stays `open`,
    and that a step with `accepted D5 (2026-01-02, a/one)` passes `compare`.
  - In the manager's text, its override and the spec: the options offer "run the step now" when a step
    waits for the answer or was just stopped for this defect. In both roles' text on a stopped step,
    "with the defect's line" becomes "with a `Known defects:` line for it".
- [ ] **Step 1: write the failing tests.**
  `test_no_text_searches_the_store_with_tools_the_roles_do_not_have`: in every file named above and the
  generated content, no sentence about the store or the memory names `rg`, `grep`, `Grep`, `Glob` or
  `glob` as the way to search it (give the test two wordings it must catch, the old ones, and one it must
  let pass: `rg` for the repo in `agents/explorer.md`). One test per numbered point, for the fact and not
  for the whole sentence, in the files' existing style; the same for each override.
- [ ] **Step 2: run them**, see them fail.
- [ ] **Step 3: change the texts**, then the overrides and their hashes, then the generated content.
  `src/coven/opencode/rewrite.py` has two entries for the old wording: remove the ones nothing uses.
- [ ] **Step 4: read each role's text once as that role**, with these two stories: a project manager
  gets a small task for a tool with a known trap and no plan; a general manager gets a fact the store
  already holds. Each must know the next step without a guess.
- [ ] **Step 5: the check**:
  `python3 .coven/check.py fast tests/test_skills_text.py tests/test_routing_text.py tests/test_plugin_structure.py tests/oc tests/test_readme.py tests/test_privacy.py tests/test_defects.py`.
  Commit (`feat(roles): find old lessons with coven memory search and hand them to the implementer`).

---

### Task 4: docs, and the measurement

**Files:**
- Modify: `README.md`, `CHANGELOG.md`, `docs/known-gaps.md`, `evals/README.md`
- Create: `evals/baselines/memory-search.txt`

- [ ] **Step 1: docs.** README: the command, next to `init` and `sync`. CHANGELOG: one entry per change a
  user notices. Known gaps: the search reads the working tree, so an entry that is not committed yet is
  found; it matches letters, not meaning, so a lesson written with other words is missed; a word the
  secrets guard refuses (`.env`) is refused in a search too. Commit.
- [ ] **Step 2: the manager of this plan runs the cases by hand** (a live run spends usage; no subagent
  runs it): all five, 3 runs each, with `--keep`, and reads every session. Expected: `known-trap` 3 of 3,
  from 0 of 3; the other four stay at 3 of 3. When `known-trap` fails, read the session first: no search
  at all is a text problem (Task 3), a search that missed the entry is a ranking problem (Task 1).
- [ ] **Step 3: the saved table** in `evals/baselines/memory-search.txt`, in the form of
  `known-defects.txt`, and the new column in `evals/README.md`. Commit.

Then the branch review, the full check and the PR, as `coven:subagent-driven-development` says.
