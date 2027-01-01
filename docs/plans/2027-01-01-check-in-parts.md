# The full check in parts

**Goal:** a repo can split the Python tests of its full check over several CI jobs, so that `check`
ends sooner with the same tests, the same coverage limit and one receipt. Off by default; coven's
own repo sets 4.

**Approach:** each CI job runs the tests whose id hashes to its part and leaves a record with its
coverage data. The job `check` runs everything else of the full check, then joins the records in
place of running the tests. `coven project` writes the workflow with parts only where the repo's
`pyproject.toml` asks for it.

## Constraints

- Without the setting, the rendered workflow is today's file, byte for byte, and
  `check.py fast|full|install` behave and print as today.
- The split is a fixed hash of the test's id. No stored times, no Python `hash()`.
- Every collected test is in exactly one part. The parts' counts add up to the collected total.
- `check` is red when a part failed, was cancelled, timed out, is missing, is there twice, ran no
  test, or ran on another commit, another number of parts or another collection.
- `check` runs also when a part failed: GitHub counts a skipped required check as passed.
- The coverage is joined before its limit is judged.
- After a merge whose files a pull request run has tested, the parts are skipped and `check` ends
  green and names that run.
- Standard library only under `standard/`. `.coven/` is written by `coven project`, never by hand.
- No new dependency. `coverage` is there already: `pytest-cov` needs it.

## The pieces

### `standard/check_parts.py` (new, installed as `.coven/check_parts.py`)

One file that imports no sibling, because pytest loads it in the project's environment. It has the
split and the record, and it is the pytest plugin:

- `part_of(nodeid: str, parts: int) -> int`, from 1 to `parts`: the first 8 bytes of the sha256 of
  the id in UTF-8 (`surrogatepass`), big-endian, modulo `parts`, plus 1.
- Plugin options `--coven-part K/N` and `--coven-part-out DIR`. In `pytest_collection_modifyitems`
  it notes the number of collected tests, a sha256 over the sorted ids and the number it keeps, in
  one file per process in DIR, then keeps its part (the others go through `pytest_deselected`).
  Two tests with the same id are an error: they could not be counted.
- The record of one part, a JSON file `part-K.json`: the standard's version, commit, dirty, runner,
  K, N, and per Python project (its path in the repo) the total, the digest, the kept and the passed
  number, and the name of its coverage data file or none.
- `join_problems(records, sha, parts) -> list[str]`: every reason why the records do not stand for
  one whole run, in words that name the part.

The plugin is loaded with `-p` from a temporary folder that holds only a copy of this file, so
`.coven/` is never on a project's import path and no bytecode lands in it.

### `check.py`

- `check.py part K/N --out DIR`: for each Python project the tests of part K, with the same pytest
  and coverage options as `full`. Nothing else runs. The coverage data goes to DIR under a name
  without a leading dot. The record is written only when every project's run passed. Its receipt
  cannot be taken for a full one:
  `CHECK part exit=0 sha=… dirty=no part=2/4 tests=<passed> of=<collected> runner=uv`.
  A project that keeps no test in this part passes when it collected some. A part that ran no test
  over all its projects fails. Bad values (`0/4`, `5/4`, `2`, `1/1`, an `--out` that holds a record
  already) are setup errors with exit 2. `1/1` is refused because that is `full`.
- `check.py full --base B --parts N --from DIR`: a full check in which each Python project's tests
  stage takes the joined parts: it prints each `join_problems` line and fails, or combines the
  project's coverage data (`coverage combine --keep`, then `coverage xml`, both with the config of
  `write_coverage_rc`) and returns the sum of the passed tests. The coverage stage then runs as
  today. `--parts` and `--from` go together. The receipt ends in ` parts=N`, and only there.
  `dirty=yes` or `runner=override` in any part shows in it.
- "Full mode needs at least one passing test" holds for each project's sum.
- `STANDARD_VERSION` goes to 8 in every module. `shard` stays a removed mode.

### The workflow

`standard/workflows/coven-check.yml` stays as it is. A second template,
`standard/workflows/coven-check-parts.yml`, has the markers `@PART_LIST@` and `@PARTS@`:

- `tested`: the checkout and the look for a tested run, the same script as today; its output is
  `run`. The step still cannot fail the job.
- `part`: needs `tested`, runs when it named no run; matrix `part: [@PART_LIST@]`, `fail-fast:
  false`; the same setup steps as today, then `check.py part "$PART/@PARTS@" --out …` and an upload
  named after the part (one day, `if-no-files-found: error`, `overwrite: true`).
- `check`: needs both, `if: always()`. The first step ends green only when `tested` succeeded, named
  a run and the parts were skipped, and writes the run to the summary. It ends red at once unless
  `tested` and `part` both succeeded. Then checkout, setup, download of the parts and
  `check.py full --base "$BASE" --parts @PARTS@ --from …`.
- Values reach the scripts through `env`, never as an expression inside `run`.
- Pinned: `actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2` and
  `actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333 # v8.0.2`.

### `coven project`

The repo's top `pyproject.toml` may say

```toml
[tool.coven]
check-parts = 4
```

A whole number from 2 to 16; anything else is a `ProjectError` that names the key. With it the
workflow is the second template with the markers filled, else the first. Install, conflict diff and
`--check` all compare with the same rendered text. `check_parts.py` goes to every repo.

## Task 1: `check.py part` and the join

Files: `standard/check_parts.py`, `standard/check.py`, `standard/check_python.py`,
`standard/check_stages.py` (`coverage` in `RUNNER_MODULES`, the version), the version in the other
modules, `src/coven/project.py` (only the new file's name), the copies in `.coven/` through
`coven project`, `tests/standard/test_check_parts.py` (new), the lists of the standard's files in
the tests.

Tests, each written first:

- [ ] `part_of` gives written-out values for a few ids (ASCII, a parameter with an accent), and the
  same in a second process with another `PYTHONHASHSEED`.
- [ ] On a fixture project with two parts: the kept ids of the parts do not overlap and their union
  is what one pytest run collects. The sum of `tests=` equals that of `full`.
- [ ] `full --parts 2 --from DIR` gives the receipt of a plain `full`, plus `parts=2`: the same
  tests and coverage numbers. A changed line that only part 2's tests reach counts as covered; one
  that no part reaches makes the coverage stage fail.
- [ ] Red, one test each, with the reason named: a part missing, a part twice under two file names,
  another commit, another number of parts, another digest, another total, kept numbers that do not
  add up, a part that kept no test, a coverage file missing, a record that is not JSON or lacks a
  key, another standard's version, a project missing from one part.
- [ ] A part with a failing test exits 1, writes no record and names the test.
- [ ] The setup errors above exit 2 with a receipt.
- [ ] A lint, type or settings problem still fails the joined check.
- [ ] A repo with two Python projects, one with fewer tests than parts, passes.
- [ ] After a part run and a joined run the tree is clean and `.coven/` holds no `__pycache__`.
- [ ] Without the new options the receipt line of `full` is as today.

## Task 2: the workflow, the setting, coven's own repo

Files: `standard/workflows/coven-check-parts.yml`, `src/coven/project.py`, `pyproject.toml`,
`.github/workflows/coven-check.yml` through `coven project --force`, `tests/test_project.py`,
`tests/test_dogfood.py`, `tests/test_skip_repeat.py`, `skills/project-standard/SKILL.md` and its
generated copies, `README.md` where it describes the check, `CHANGELOG.md`.

Tests, each written first:

- [ ] Without the setting the installed workflow equals `coven-check.yml`, and that file has not
  changed on this branch: its sha256 is written in the test.
- [ ] With `check-parts = 3` the parts are 1, 2, 3 and no marker is left. `coven project --check`
  reports a workflow of another number. 1, 17, `"4"`, `true` and 4.0 are refused by name.
- [ ] coven's own workflow equals the rendering of its own setting.
- [ ] The look-up script and the setup steps of the two templates are the same text, so the
  existing tests of the skip cover both.
- [ ] The first step of `check`, run as a script on every combination of the two job results
  (`success`, `failure`, `cancelled`, `skipped`) and a named or empty run: green and done only for
  (`success`, `skipped`, named run), on to the join only for (`success`, `success`, no run), red for
  every other one.
- [ ] `check` has `if: always()` and needs both jobs. The matrix has `fail-fast: false`.
- [ ] No `run` block holds an expression. Every `uses` is pinned by a full commit.

## Shared state between tests

The suite already runs with `pytest -n auto`, which spreads the tests of one file over processes in
no fixed order, and it has no test group that must stay together. Two parts run on two machines, so
they share no port and no file. A search of the tests for hooks on the whole collection found none.

## What can still go wrong

- A test id that differs from machine to machine (a path, a time) makes the digests differ: red, and
  the message says that the parts collected different tests.
- The repo needs the same checkout path in each job, because coverage data holds full paths. GitHub's
  runners give that. Another path makes the changed files unmeasured, which the check already refuses.
- A re-run of one failed part keeps the records of the others: the same run has the same commit.
