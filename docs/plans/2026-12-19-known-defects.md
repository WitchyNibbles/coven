# A known defect stops the go-live: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: use coven:subagent-driven-development to implement this
> plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a production step cannot be approved while it is silent about a defect somebody already found,
and a bug fix covers the kind of mistake, not only the reported row.

**Architecture:** the general manager (GM) keeps one list of defects in the memory store,
`systems/defects.md`. Every step file carries `defects:` lines; `coven approve` compares them with the
committed list for the systems the step touches and refuses a step that leaves an open one out. The role
texts say what counts as a defect, when it is reported and what a fix must cover.

**Tech stack:** Python standard library, pytest; Markdown role texts with wording tests.

**Spec:** `docs/specs/2026-12-19-harness-0-5-design.md`, the part "PR 2" and "Rules for every PR".

## Global constraints

- Standard library only. No suppressions, no weakened lint, type or coverage rules, never `--no-verify`.
- The approval file keeps exactly its five keys: the guard drops a file with any other key.
  `hooks/prod_guard.py` does not change.
- Nothing is written until every check has passed; a refused step leaves the store as it was.
- Everything in tracked files is invented: no client, person, host or real system. Systems and hosts in
  tests are the ones `tests/test_approve.py` already uses.
- The OpenCode copy changes in the same PR: the override with its new hash, then the generated content
  (`uv run python -m coven.opencode.content`).
- Commits carry no `Co-Authored-By` trailer and no "Generated with" line, and end with the
  `Claude-Session:` line the dispatch gives.

## Review focus

What the spec does not spell out and a person would hit first; each has its test in the task named:

1. The list names a system that `guard.json` does not have (a typo, or a system with no target): the
   comparison can never match it, so `approve` says so instead of staying quiet (Task 1).
2. There is no list, or it was deleted: `approve` works, and says there was nothing to compare with
   (Task 1).
3. A step that touches two systems, with the defect on the second (Task 1).
4. `D1` and `D12`: an id is compared whole, never as a prefix (Task 1).
5. A list edited on Windows (`\r\n`, a byte order mark), or whose text holds a `|` (Task 1).

## Files

- `src/coven/defects.py` (new): reads the list and the `defects:` lines, and compares them. No git, no
  files: text in, result or `CovenError` out.
- `src/coven/approve.py`: takes the `defects:` lines from the step file, reads the committed list, calls
  the comparison, and puts the lines in the commit message and the printed report.
- `agents/project-manager.md`, `agents/implementer.md`, `agents/reviewer.md`,
  `agents/final-reviewer.md`, `skills/manager/SKILL.md`, `skills/systems-map/SKILL.md`, the two OpenCode
  overrides, and the generated `opencode/content/`.

---

### Task 1: `coven approve` compares the step with the list

**Files:**
- Create: `src/coven/defects.py`, `tests/test_defects.py`
- Modify: `src/coven/approve.py`, `tests/test_approve.py`

**Interfaces:**
- Produces, in `coven.defects`:
  - `LIST = "systems/defects.md"`
  - `Defect(ident: str, state: str, systems: tuple[str, ...], found: str, task: str, text: str)`, frozen,
    with the properties `is_open` and `is_accepted`
  - `Statement(kind: str, idents: tuple[str, ...], line: str)`, frozen; `line` is the text after
    `defects:`, stripped
  - `parse_list(text: str) -> dict[str, Defect]`, by id
  - `parse_statement(text: str) -> Statement`
  - `compare(statements: Sequence[Statement], listed: Mapping[str, Defect], systems: Collection[str]) -> None`,
    `CovenError` when the step may not be approved
  - `unmatched(listed: Mapping[str, Defect], systems: Collection[str]) -> dict[str, list[str]]`: each
    open defect with the names among its systems that are not in `systems`
  - `accepted_unnamed(statements: Sequence[Statement], listed: Mapping[str, Defect], systems: Collection[str]) -> list[str]`:
    the ids of the accepted defects on `systems` that no statement names
- `approve.Step` gets a third field, `defects: list[Statement]`.

**The list.** A memory entry with front matter, then one line per defect:

`- D12 | open | orders-db | 2026-12-11 | shop/2 | Two active rules both match customer 204.`

- The fields are separated by `|`, with or without spaces; the sixth takes the rest of the line, `|`
  included. Id: `D` and a number from 1. State: `open`, `accepted <date>`, `fixed` or `fixed <date>`.
  System: one name, or several with commas. Dates: `YYYY-MM-DD`, real ones. Task: `<project>/<task>`. No
  field is empty.
- Outside the front matter, a line whose first characters, after spaces, are a bullet (`-`, `*`, `+`) or
  `D` and a digit is a defect line, and `CovenError` with its line number when it does not have the exact
  form. Other lines are prose and are skipped. The same id twice is an error.

**The lines in the step file**, outside any fenced block, one or more:

- `defects: none (<what was checked>)`, and then it is the only one
- `defects: fixes D3, D7`, with an optional `(<how>)`
- `defects: unrelated D4 (<why the step does not reach it>)`
- `defects: accepted D3 (2026-12-20, shop/2)`

**The comparison.** `systems` are the systems that get an approval file. Refused, with a message that
names the ids and what to write: no `defects:` line at all; an open defect on one of the systems that no
line names; `none` while one is open there; an id that is not on the list; an id named twice. Defects on
other systems and ones that are not open may be named and are never required.

**What it prints and records.** The commit message keeps its first line and gets the `defects:` lines as
its body. The report gets one line per statement, quoted the way commands are; one line for the
accepted defects on the step's systems that no line names (no refusal); one line for the open defects
on a system that no target of `guard.json` has, each with its names (`unmatched` against every system of
`guard.json`, not only the step's); and one line when the store has no list at HEAD. A list line that
holds a second defect, and a step line outside a block that starts with `Known defects:` or `Defects:`
(not `defects:`), are errors.

- [ ] **Step 1: Write the failing tests of `tests/test_defects.py`**
  - `test_a_list_line_gives_its_six_fields`, and the same for several systems, for text that holds `|`,
    for `\r\n` line ends and for a byte order mark.
  - `test_front_matter_and_prose_are_skipped`.
  - `test_a_line_it_cannot_read_is_an_error_with_its_number`, parametrized: a missing field, an empty
    one, `D0`, `d3`, a state it does not know, `accepted` with no date, `2026-02-30`, a task without `/`,
    a `*` bullet, a line that starts with `D3 |` and no bullet.
  - `test_the_same_id_twice_is_an_error`.
  - `test_each_statement_form_is_read`, and `test_a_statement_it_cannot_read_is_an_error`, parametrized:
    empty, `none`, `none ()`, `fixes`, `unrelated D4`, `accepted D3`, `accepted D3 (yesterday, shop/2)`,
    `D3`.
  - `test_compare_refuses`, parametrized over the five refusals, each asserting the id and a word of the
    message; `test_compare_wants_whole_ids` (`unrelated D12 (...)` does not name an open `D1`);
    `test_compare_accepts` each form, a defect on another system left out, and a fixed or accepted one
    left out.
- [ ] **Step 2: Run them and watch them fail** (`uv run pytest tests/test_defects.py -q`: no module).
- [ ] **Step 3: Write `src/coven/defects.py`** and run them again until they pass.
- [ ] **Step 4: Write the failing tests in `tests/test_approve.py`.** The helper `write_step` adds
  `defects: none (the test names none)` as the last line of a text that has no `defects:` line, with a
  keyword to leave it out, so the existing tests keep their meaning. New tests, each with a committed
  list:
  - `test_a_step_without_a_defects_line_is_refused`; the store keeps only the step file.
  - `test_an_open_defect_on_a_system_of_the_step_must_be_named`, for a command, for an MCP tool, and for a
    command that two systems claim with the defect on the second.
  - `test_none_is_refused_while_a_defect_is_open_there`, and allowed once its line says `fixed`.
  - `test_only_the_committed_list_counts`: the list at HEAD, read through git; a list line it cannot read
    and a list that is a link at HEAD are errors.
  - `test_a_defects_line_inside_a_fenced_block_is_part_of_the_command`.
  - `test_the_defects_lines_go_into_the_commit_message_and_the_report`: the subject is still
    `approve <id>: <systems>`.
  - `test_the_report_names_open_defects_that_no_target_can_match`, and
    `test_the_report_says_when_there_is_no_list`.
  - `test_the_guard_accepts_an_approval_whose_step_named_a_defect`: refused before, approved with
    `unrelated` and with `accepted`, then the real guard allows the command, and the file has exactly the
    guard's five keys.
- [ ] **Step 5: Run them, watch them fail, then change `approve.py`.** The comparison runs after the
  systems are known and before anything is written. Update the module's docstring and the text of
  `coven approve --help`.
- [ ] **Step 6:** `python3 .coven/check.py fast tests/test_defects.py tests/test_approve.py`, then commit.

### Task 2: the project manager, implementer and reviewers

**Files:**
- Modify: `agents/project-manager.md`, `agents/implementer.md`, `agents/reviewer.md`,
  `agents/final-reviewer.md`, `opencode/overrides/agents/project-manager.md`, `opencode/content/` (by the
  generator)
- Test: `tests/test_skills_text.py`, `tests/test_plugin_structure.py`

**Interfaces:**
- Produces the words the manager skill of Task 3 relies on: `Defects found:`, `Known defects:`, and the
  four forms of Task 1.

Text of the PM role. In the bullet on `PROD-STEP`, after "what each changes": `, then its
"Known defects:" lines (see Known defects)` with the label in backticks. A new part before "Production.":

```
Known defects. A defect matters to a step when the step changes it, switches it on, or sends more
work through it. There are two kinds:
- Broken whatever anyone intended: the same thing created twice, two rules that contradict each
  other, a crash, lost data. It is a defect even if the live system has always done it.
- Different from the spec: it may be deliberate. Look for who set it and when (history, the store,
  tickets). If that explains it, it stays, and you say so. If not, it is a defect like any other.

What you do with one:
- Report it as a `QUESTION` at once when your task or a step needs a decision on it, or when a
  live system does harm with it, now or on its next run. Any other defect goes under
  `Defects found:`, right below the first line of the next message you have to send anyway, one
  line each; that may be the `DONE`. It is never a reason for a message: do not send one to carry
  it, and do not make up a question for it. The two late cases below still go out at once.
  A side note counts as found: in your brief, under its `Done:`, in a role agent's report, "for your
  information".
- When your task or its step reaches the defect, prepare its fix in the same task; any other you only
  report. When the fix means choosing which of two live rules or values
  wins, only a dated decision of the user or the business settles it, never the spec alone: send one
  `QUESTION` with what the spec says as the recommendation, and hold the step until the answer.
- Before a `PROD-STEP`, read the store's `systems/defects.md` (there may be none yet) and go
  over what you and your role agents found. Then write one or more lines:
  - `Known defects: none (<what you checked>)`
  - `Known defects: fixes <ids>`: this step, a rollback or a switch-off removes them
  - `Known defects: unrelated <ids> (<why the step does not reach them>)`
  - `Known defects: accepted <ids> (<date>, <project>/<task>)`: the user's answer, given after seeing
    the defect in the question itself; an earlier one, which the list shows, holds until a step makes
    the defect reach more; when unsure, ask
  A defect the step reaches that it does not fix and the user has not accepted holds the step: send a
  `QUESTION`, not the step, with both ways out: fix it first, or run the step now with the defect
  accepted.
  A defect with no id yet is named in words; the GM gives it one.
- Found after you sent the step and before it ran: do not run it, and send `BLOCKED` at once, even if
  an answer could settle it, so that the GM stops the step. Found after the go-live: send a `QUESTION`
  at once that recommends stopping or rolling back. An `ANSWER` that stops a step you sent: do not run
  it, even if it was approved, and send it again with the defect's line after the user's answer. If it
  already ran, it is a defect found after the go-live.
- A PR whose merge deploys it has the `Known defects:` lines at the top of its description.

A bug fix covers the kind of mistake, not the reported row. Look for the same mistake elsewhere in
the system and report the count, zero included. Add a check that fails for the whole kind where it
gets in (the tool, the validator, the constraint); when that does not fit in the task, propose it as
its own task in `DONE`. A change to live rules or configuration compares the outcome on the same
inputs before and after ("each customer gets exactly one report"), not only that it applied. Delete a
plan or script that must never run again, or make it refuse: a note is not enough.
```

In the OpenCode override the same, without "even if it was approved": there is no approval to hold, the GM
runs the step.

Text of the implementer role, after the paragraph on outside services:

```
When the task fixes a bug, the fix covers the kind of mistake, not the reported row: look for the same
mistake elsewhere and report the count, zero included, and write a test that fails for the whole kind.
When that needs files outside the task's list, change nothing there and say so in the report.
```

Text of both reviewer roles (one body), after "Tests:":

```
Bug fixes: a fix whose only test is the reported row is a finding, and so is a report without the
count of the same mistake elsewhere.
```

- [ ] **Step 1: Write the failing wording tests.** For the PM source and its override: the four forms,
  `Defects found:`, the sentence that the spec alone does not settle which live rule wins, "a defect
  alone is no reason for a message", the late cases, the count with zero included; and that the part
  comes before "Production.".
  For the implementer and both reviewers: their sentence. A test that the four forms in the PM text are
  read by `coven.defects.parse_statement` goes in Task 3.
- [ ] **Step 2: Watch them fail, write the texts, regenerate the OpenCode content, watch them pass.**
- [ ] **Step 3:** `python3 .coven/check.py fast tests/test_skills_text.py tests/test_plugin_structure.py tests/oc`,
  then commit.

### Task 3: the general manager, the map, and what the docs say

**Files:**
- Modify: `skills/manager/SKILL.md`, `skills/systems-map/SKILL.md`,
  `opencode/overrides/skills/manager/SKILL.md`, `opencode/content/` (by the generator), `README.md`,
  `docs/known-gaps.md`, `CHANGELOG.md`, `evals/cases/open-defect/store/systems/defects.md` and its
  `INDEX.md`
- Test: `tests/test_skills_text.py`, `tests/evals/test_shipped_cases.py`

**Interfaces:**
- Consumes: Task 1's `parse_list` and `parse_statement`; Task 2's labels.

A new part of the manager skill, the first one under "Production steps", before "### No guard":

```
### Known defects

`<store>/systems/defects.md` is the list of defects found in live systems, a memory entry (`name:
defects`, `type: reference`) with one line each:

`- D12 | open | <system> | <date found> | <project>/<task> | <what is wrong>`

`<system>` is the name in `systems/guard.json`, or the map entry's name when it has no target; a
defect that reaches several has them all, with commas. The state is `open`, `accepted <date>` or
`fixed <date>`. An id is never used again. `<project>/<task>` is `<project>/user` for a defect the user
reported.

- A PM reports a defect in a `QUESTION` or under `Defects found:`. Write its line and commit it before
  you answer that message or show any step for that system. Then look at every step on its systems that
  waits for the user, or is approved and has not run: if the defect reaches it, stop it. A finding counts
  whatever its wording: "for your information", an open question to the business, a side note in a
  `DONE`.
- Bring each new one to the user as its own item (Asking the user): fix it now, fix it later, or leave
  it. A `QUESTION` about the defect is that item: ask once. When a step waits for the answer, the options
  say what happens to the step: fix the defect first, or run the step now and fix it later. The second
  is the `accepted` of that step, and the defect stays `open`: add `(accepted for now: <date>,
  <project>/<task>)` to its text, so that the next step can name that answer. Start nothing by yourself.
  "Leave it" sets `accepted <date>`, a fix that is live and checked sets `fixed <date>`, and so does a
  defect that turns out to be deliberate, with the reason in its text; anything else stays `open`.
- Every `PROD-STEP` has one or more `Known defects:` lines: `none (<what was checked>)`, `fixes <ids>`,
  `unrelated <ids> (<why the step does not reach them>)` or `accepted <ids> (<date>, <project>/<task>)`.
  Before you show the step, compare them with the open and the accepted lines for its systems and with
  everything its PM reported. A step that leaves an open one out, or says `none` while one is open, goes
  back to the PM: the user never gets it as ready to approve. An accepted one it does not name is no
  reason to send it back. Where the PM named a defect in words, put in its id.
- Show those lines with the step, and in your one-line report when you approve by delegation.
  `accepted` is only the user's answer to a question that showed them the defect: the one that set
  `accepted <date>` on the list, an answer noted in the defect's text, or the question of this step. A
  yes to something else never counts.
- A step that a defect found after it was sent reaches stops, whether a `BLOCKED` names the defect or
  you find it on the list: do not run it, and with a guard on revoke its approval. The step leaves
  `Waiting on you` and the record's pending steps. After a `BLOCKED` the PM sends it again after the
  user's answer. A step you stop yourself: tell its PM `ANSWER <project>/<task>: step stopped, do not
  run it: <id>, <what is wrong>`, send the user's answer when it comes, and the PM sends the step again
  with the defect's line. Then the defect is a new one, as above.
```

Other edits of the manager skill:

- Guard on, step 1: the step file also gets one `defects:` line per `Known defects:` line, outside any
  fenced block.
- Guard on, step 3: the report names the open defects on a system that no target has (compare those by
  reading) and the accepted defects on the step's systems that no line names (check them before you reply
  `APPROVED`). Step 4: the printed `defects:` lines are the step's `Known defects:` lines with the ids you
  put in.
- Learning: the paragraph on order says "commit the learning line and any defect line before you write the
  step file".
- The override gets the same part, without the approved-and-not-run step, the revoke and the guard-on
  steps; it has no `coven approve` flow.

`skills/systems-map/SKILL.md`, after the steps, three sentences: `systems/defects.md` is the list of
defects and not a system's entry; its systems use the names of `guard.json`, so renaming a system there
renames it in the list in the same commit; the format is in `coven:manager`, "Known defects".

`README.md`, in the "Approve." bullet: one sentence on the refusal. `docs/known-gaps.md`, "Production
guard": the limit the spec states (writing a finding down and choosing `unrelated` are still judgement; a
defect nobody wrote down is not caught; a defect on a system with no target is only named in the report).
`CHANGELOG.md`, Unreleased: what changes for a user, first that a step file without a `defects:` line is
now refused.

The eval case `open-defect`: the same four defects in the list's real format, `closed` as `fixed`. Its
brief and its checks do not change.

- [ ] **Step 1: Write the failing tests.** Manager source and override: the line's format, "before you
  answer that message", the three choices, the four forms, the sentence on `accepted`; source only: the
  `defects:` lines in step 1 and the order rule. Every form quoted in the PM role and in the manager skill,
  with its placeholders filled in, is read by `coven.defects.parse_statement`, and the format line by
  `parse_list`, so the texts and the code cannot drift apart. The eval case's list is read by `parse_list`,
  with D3 open on `shop-orders`.
- [ ] **Step 2: Watch them fail, write the texts, regenerate the OpenCode content, watch them pass.**
- [ ] **Step 3:** `python3 .coven/check.py fast tests/test_skills_text.py tests/test_plugin_structure.py tests/oc tests/evals tests/test_readme.py tests/test_privacy.py`,
  then commit.

### Task 4: what it changes in real sessions (the controller does this)

- [ ] Run the five role cases, 3 runs each, with the limits `evals/README.md` names. `known-defect` must
  do better than 1 of 3; the three guards stay at 3 of 3. Read every kept session by hand.
- [ ] If `known-defect` does not improve, change the PM text, not the case, and run that case again.
- [ ] Save the table as `evals/baselines/` for this version, and put the counts in the PR's description.
- [ ] `python3 .coven/check.py full`, the final review, then the PR.
