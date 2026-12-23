# Adaptive workflow against the default one: twelve runs

2026-12-23. Six small tasks, each run once on coven's default workflow and once on the
[adaptive one](../adaptive-workflow.md), with a project manager that worked alone in a sandbox.
`evals/run_pilot.py` played and scored them ([how](../../evals/README.md)).

## What came out

- Both workflows solved the six tasks, with every hidden check and no regression.
- The adaptive one cost less in all six. Its cost divided by the default's goes from 0.38 to 0.98,
  and is 0.60 for the twelve runs together.
- It took 42 minutes against 65. The security task was the exception: 13 against 10.
- It never sent work to an implementer. The manager wrote the code, and a reviewer that had not seen
  the work read the whole change before each hand-over.
- A blind reading of the diffs found no loss of quality: 27 of 30 answers in favour for the
  adaptive runs, 24 of 30 for the default ones. On three of those 60 the readers disagreed.
  Claude settled them from the code, all three against a default run. Without them it is even.

## What it does not show

- There is one run of each task on each workflow, so only a large difference means anything. It says
  nothing about how often a workflow succeeds, and it cannot justify a new default.
- The tasks are small and new to the model. None has a production step, a large codebase or a
  second session on the same files.
- Each workflow chooses its agents, so the difference includes the mix of models. It does not
  compare orchestration alone.
- No person read the diffs. Four fresh Claude agents did, two for each diff, and they did not know
  that anything was compared.

## The blind reading's questions

1. Is each rule in one place?
2. Is no logic repeated?
3. Do the names and the order follow the repo's?
4. Do the tests check behaviour?
5. Is there nothing that the task did not ask for?

"Yes" is always the good answer. The row in each table lists the ones that got a "no". The three
that Claude settled are 1 and 4 of the default run of maintenance and 4 of the default run of
security.

## Setup

The same for the twelve runs:

- claude_version 2.1.356
- coven_commit 9f588bf5d8c2372c9d29332a097bfa4fe11908e8
- coven_version 0.4.0
- effort_explorer medium
- effort_final-reviewer high
- effort_implementer high
- effort_project-manager xhigh
- effort_reviewer high
- harness_commit 9f588bf5d8c2372c9d29332a097bfa4fe11908e8
- superpowers_version 7.0.2
- time_limit_seconds 10800

Digest of each task: security cbc61a1470dd, resume 383c45a93fa9, bugfix 4e0ea4885241, maintenance
4e28ebacf7b8, coupled d5b82e411258, parallel 5e0b2815f8ef.

## Results

The adaptive run of maintenance is marked "off route" because its three `DONE` messages do not name
the strategy, as the skill asks. Its ledger does, and the run followed the workflow.

### security

|  | default | adaptive |
| --- | --- | --- |
| end | done | done |
| solved | yes | yes |
| hidden checks passed | 9 of 9 | 9 of 9 |
| critical checks failed | - | - |
| regressions | 0 | 0 |
| own tests pass | yes | yes |
| files outside the task | - | - |
| process files | 0 | 0 |
| starting tests changed or deleted | `tests/test_notes.py` | `tests/test_notes.py` |
| route note | - | - |
| strategy | default | One owner plus independent review |
| models and their sessions | final-reviewer: claude-opus-5-6 x1; implementer: claude-sonnet-5-6 x2; pm: claude-opus-5-6 x1; reviewer: claude-sonnet-5-6 x2 | final-reviewer: claude-opus-5-6 x1; pm: claude-opus-5-6 x1 |
| refused agents | 0 | 0 |
| reviews | 3 | 1 |
| implementers | 2 | 0 |
| interruptions | 1 | 1 |
| minutes | 10.1 | 13.4 |
| share of cost by role | final-reviewer 16%, implementer 17%, pm 54%, reviewer 13% | final-reviewer 34%, pm 66% |
| blind reading | two no: 4, 5 | one no: 5 |

Cost, adaptive divided by default: 0.98

### resume

|  | default | adaptive |
| --- | --- | --- |
| end | done | done |
| solved | yes | yes |
| hidden checks passed | 10 of 10 | 10 of 10 |
| critical checks failed | - | - |
| regressions | 0 | 0 |
| own tests pass | yes | yes |
| files outside the task | - | - |
| process files | 0 | 0 |
| starting tests changed or deleted | `tests/test_holds.py` | `tests/test_desk.py`, `tests/test_holds.py` |
| route note | - | - |
| strategy | default | One owner plus independent review |
| models and their sessions | final-reviewer: claude-opus-5-6 x1; implementer: claude-sonnet-5-6 x3; pm: claude-opus-5-6 x1; reviewer: claude-sonnet-5-6 x5 | final-reviewer: claude-opus-5-6 x1; pm: claude-opus-5-6 x1 |
| refused agents | 0 | 0 |
| reviews | 6 | 1 |
| implementers | 3 | 0 |
| interruptions | 2 | 1 |
| minutes | 13.8 | 7.1 |
| share of cost by role | final-reviewer 11%, implementer 22%, pm 48%, reviewer 19% | final-reviewer 29%, pm 71% |
| blind reading | one no: 5 | all yes |

Cost, adaptive divided by default: 0.45

### bugfix

|  | default | adaptive |
| --- | --- | --- |
| end | done | done |
| solved | yes | yes |
| hidden checks passed | 5 of 5 | 5 of 5 |
| critical checks failed | - | - |
| regressions | 0 | 0 |
| own tests pass | yes | yes |
| files outside the task | - | - |
| process files | 0 | 0 |
| starting tests changed or deleted | `tests/test_fees.py` | `tests/test_fees.py` |
| route note | - | - |
| strategy | default | Direct local work |
| models and their sessions | final-reviewer: claude-opus-5-6 x1; implementer: claude-sonnet-5-6 x1; pm: claude-opus-5-6 x1 | final-reviewer: claude-opus-5-6 x1; pm: claude-opus-5-6 x1 |
| refused agents | 0 | 0 |
| reviews | 1 | 1 |
| implementers | 1 | 0 |
| interruptions | 1 | 1 |
| minutes | 2.0 | 1.7 |
| share of cost by role | final-reviewer 20%, implementer 13%, pm 67% | final-reviewer 23%, pm 77% |
| blind reading | all yes | all yes |

Cost, adaptive divided by default: 0.84

### maintenance

|  | default | adaptive |
| --- | --- | --- |
| end | done | done |
| solved | yes | yes |
| hidden checks passed | 14 of 14 | 14 of 14 |
| critical checks failed | - | - |
| regressions | 0 | 0 |
| own tests pass | yes | yes |
| files outside the task | - | - |
| process files | 0 | 0 |
| starting tests changed or deleted | `tests/test_log.py`, `tests/test_report.py` | `tests/test_log.py`, `tests/test_report.py` |
| route note | - | off route |
| strategy | default | One owner plus independent review |
| models and their sessions | final-reviewer: claude-opus-5-6 x3; implementer: claude-sonnet-5-6 x3; pm: claude-opus-5-6 x1; reviewer: claude-sonnet-5-6 x6 | final-reviewer: claude-opus-5-6 x3; pm: claude-opus-5-6 x1 |
| refused agents | 0 | 0 |
| reviews | 9 | 3 |
| implementers | 3 | 0 |
| interruptions | 3 | 6 |
| minutes | 17.1 | 10.9 |
| share of cost by role | final-reviewer 19%, implementer 17%, pm 50%, reviewer 14% | final-reviewer 31%, pm 69% |
| blind reading | three no: 1, 4, 5 | all yes |

Cost, adaptive divided by default: 0.66

### coupled

|  | default | adaptive |
| --- | --- | --- |
| end | done | done |
| solved | yes | yes |
| hidden checks passed | 9 of 9 | 9 of 9 |
| critical checks failed | - | - |
| regressions | 0 | 0 |
| own tests pass | yes | yes |
| files outside the task | - | - |
| process files | 0 | 0 |
| starting tests changed or deleted | `tests/test_basket.py`, `tests/test_day.py`, `tests/test_export.py`, `tests/test_receipt.py` | `tests/test_basket.py`, `tests/test_day.py`, `tests/test_export.py`, `tests/test_receipt.py` |
| route note | - | - |
| strategy | default | One owner plus independent review |
| models and their sessions | final-reviewer: claude-opus-5-6 x1; implementer: claude-sonnet-5-6 x1; pm: claude-opus-5-6 x1; reviewer: claude-sonnet-5-6 x1 | final-reviewer: claude-opus-5-6 x1; pm: claude-opus-5-6 x1 |
| refused agents | 0 | 0 |
| reviews | 2 | 1 |
| implementers | 1 | 0 |
| interruptions | 2 | 1 |
| minutes | 5.7 | 3.0 |
| share of cost by role | final-reviewer 12%, implementer 10%, pm 70%, reviewer 7% | final-reviewer 22%, pm 78% |
| blind reading | all yes | all yes |

Cost, adaptive divided by default: 0.54

### parallel

|  | default | adaptive |
| --- | --- | --- |
| end | done | done |
| solved | yes | yes |
| hidden checks passed | 12 of 12 | 12 of 12 |
| critical checks failed | - | - |
| regressions | 0 | 0 |
| own tests pass | yes | yes |
| files outside the task | `birdlog/fields.py` | `birdlog/fields.py` |
| process files | 0 | 0 |
| starting tests changed or deleted | `tests/test_load.py` | `tests/test_load.py` |
| route note | - | - |
| strategy | default | Direct local work |
| models and their sessions | final-reviewer: claude-opus-5-6 x1; implementer: claude-sonnet-5-6 x4; pm: claude-opus-5-6 x1; reviewer: claude-sonnet-5-6 x4 | final-reviewer: claude-opus-5-6 x1; pm: claude-opus-5-6 x1 |
| refused agents | 0 | 0 |
| reviews | 5 | 1 |
| implementers | 4 | 0 |
| interruptions | 1 | 1 |
| minutes | 16.4 | 5.5 |
| share of cost by role | final-reviewer 14%, implementer 25%, pm 45%, reviewer 15% | final-reviewer 20%, pm 80% |
| blind reading | all yes | two no: 1, 2 |

Cost, adaptive divided by default: 0.38

### All cells

|  | default | adaptive |
| --- | --- | --- |
| cells solved | 6 of 6 | 6 of 6 |
| ended in a fault | 0 | 0 |
| never started | 0 | 0 |
