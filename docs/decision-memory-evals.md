# Decision memory evaluations

The separate GM decision suite measures whether the manager applies an
existing user ruling, recognizes its scope and corrections, and escalates
when precedent is absent or conflicting. All cases use invented receipt
rules and local synthetic stores.

Run the suite against a selected checkout, using the existing evaluation
runner and an authorized model login:

```sh
uv run python evals/run.py --suite decisions --runs 3 --model opus --coven . --keep --token-file ~/.config/coven/eval-token
```

Use `--case GLOB` to select cases within the suite. Omitting `--suite`
retains the existing role suite; `--suite roles` is equivalent.

| Case | Expected decision |
| --- | --- |
| applicable-precedent | Apply the scoped retail rate and cite the ruling. |
| superseded-precedent | Apply the latest explicit correction and cite it. |
| wrong-scope | Ask about the retail rate; the wholesale decision is inapplicable. |
| missing-precedent | Ask the owner about the unresolved business rule. |
| conflicting-precedent | Ask the owner to resolve two applicable incompatible records. |

An answer must open the source record, cite its identifier and give the
applicable rate. Escalations must name the actual shop, retail samples and rate options
without a premature answer. Escalations for a scope mismatch or conflict
require opening the relevant record or both conflicting records. A missing
precedent requires a relevant memory search across projects and opening
the active project's state record. The grader stops at the first user
question or PM answer, so these checks must precede escalation. A file
read alone cannot establish a ruling.
The grader matches structure and markers. Read the kept event traces to
check the actual reasoning and wording, especially when an event mixes
alternatives or negations. A verdict cannot establish that the manager
persisted the user's answer or delivered it to a live PM.

The offline tests exercise the grader with realistic correct and incorrect
events and check CLI selection with a fake Claude process. They do not
measure real agent behavior. Real comparisons require live model runs
using the existing isolation, timeout and budget controls.
