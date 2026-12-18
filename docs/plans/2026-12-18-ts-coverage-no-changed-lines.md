# TypeScript coverage with no changed lines. Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use coven:subagent-driven-development to implement
> this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `check.py full` reports `coverage=n/a` (passed) for a TypeScript project whose changes
hold no source file, instead of failing in diff-cover on an empty lcov.

**Architecture:** one early return in `_ts_coverage_stage` (`standard/check_ts.py`) after the gap
check, when the rewritten report measures no file.

**Tech Stack:** Python 3.12 stdlib, pytest, Node (Vitest, c8) for the `node`-marked tests.

**Spec:** `docs/specs/2026-12-18-ts-coverage-no-changed-lines-design.md`

## Global Constraints

- Checks: `python3 .coven/check.py fast <tests>` while working; no suppressions, no weakened
  rules, never `--no-verify`.
- Commits carry no `Co-Authored-By` trailer and no "Generated with" line.
- No personal identifiers, user names, hosts or work paths in tracked files.
- CHANGELOG: add `## Unreleased` above the newest release section, one short bullet in the file's
  style.
- The stage's note is exactly `coverage: no changed source file to measure`.

## Review Focus

- A changed source file that the report lacks must still fail (`coverage_gap` runs first).
- c8 projects: an empty report with no changed source behaves the same; a non-empty report keeps
  running diff-cover.
- The receipt aggregates `coverage=n/a` with other projects' values the way it does for Python.

---

### Task 1: no changed source file gives coverage n/a

**Files:**
- Modify: `standard/check_ts.py` (`_ts_coverage_stage`)
- Test: `tests/standard/test_check_ts.py`
- Modify: `CHANGELOG.md`

**Interfaces:** none new.

- [ ] **Step 1: Write the failing tests**:
  - `test_vitest_full_with_no_changed_ts_file_gives_coverage_na` and
    `test_vitest_full_with_only_a_changed_test_file_gives_coverage_na` (`@pytest.mark.node`, the
    `vitest_repo` fixture, a `feature` branch, `run_check(repo, "full", "--base", "main")`):
    exit 0, ` coverage=n/a ` in the receipt, and a line `coverage: no changed source file to
    measure` in the output.
  - A unit test of `_ts_coverage_stage` (or the smallest seam around it) with an empty lcov: no
    changed source file gives `("n/a", True)` and diff-cover is not run; a changed source file
    gives the `not measured` failure.
- [ ] **Step 2: Run them; the n/a cases fail with `coverage=fail`.**
- [ ] **Step 3: Implement** the early return after `coverage_gap`, when `measured` is empty.
- [ ] **Step 4: Run** `python3 .coven/check.py fast tests/standard/test_check_ts.py`: pass.
- [ ] **Step 5: CHANGELOG bullet; commit** `fix(standard): TypeScript coverage is n/a when no
  source file changed`.
