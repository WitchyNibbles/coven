# TypeScript changed-line coverage with nothing to measure

## What happens

`check.py full` fails the coverage stage of a TypeScript project when the branch changes no source
file in it. Vitest's `--coverage.changed=<base>` (full mode) then writes an empty lcov report.
`rewrite_lcov` (`standard/check_ts.py`) turns it into a file holding one newline, and diff-cover
stops with `ValueError: Unknown syntax in lcov report:`. The receipt reads `coverage=fail` for a
project the branch did not touch. Seen in a downstream repo: `CHECK full exit=1 ... coverage=fail`
with the only red stage a TypeScript project with no change under it.

The same happens when only test files changed: the coverage report leaves test files out, so it is
empty too.

## Fix

In `_ts_coverage_stage`, after the gap check (`coverage_gap`), a report that measures no file is
not handed to diff-cover. Such a report can only reach that point when no changed source file
needed measuring: `coverage_gap` already fails the stage for a changed source file the report
does not hold. The stage then prints one line, `coverage: no changed source file to measure`, and
returns `n/a`, passed, as the Python side does when diff-cover finds no covered lines.

A project with changed source files keeps today's behaviour: diff-cover runs and applies the floor,
and a changed file the report lacks still fails the stage.

## Tests (first)

In `tests/standard/test_check_ts.py`, with the Vitest fixture in full mode against `main`:

- a branch that changes only a file outside the TypeScript project: exit 0, ` coverage=n/a `, and
  the `coverage: no changed source file to measure` line;
- a branch that changes only a Vitest test file: the same;
- the existing tests stay green: a branch adding a tested source file reports `coverage=100`, an
  untested changed file reports `coverage=0` and fails, a changed file absent from the report is
  named and fails.

A unit test of the stage (no Node needed): an empty lcov with no changed source file gives
`("n/a", True)` without running diff-cover; an empty lcov with a changed source file gives the
`not measured` failure.

## Rulings

- Ruling: skip diff-cover when the report measures no file, reporting `coverage=n/a` with a stated
  reason, rather than writing no lcov or teaching `rewrite_lcov` a special case — the check already
  proved nothing changed needs measuring, and `n/a` is the receipt the Python side gives for
  nothing to measure — cost if wrong: one branch in the stage.
