# Decision memory evaluation suite Implementation Plan

> **For agentic workers:** Use coven:subagent-driven-development or a single-owner execution process with independent review.

**Goal:** Add independently selectable GM role cases measuring correct application of scoped user precedent and escalation on absent, conflicting or inapplicable precedent.

**Architecture:** Reuse the shipped event grader and isolated runner. Store synthetic GM cases in a separate directory and provide an explicit suite option, leaving the default role suite exactly as it is. Every verdict has a structure or a marker from the invented store and examples proving grading behavior.

**Tech Stack:** Python, pytest, JSON, Markdown synthetic memory entries.

**Spec:** docs/specs/2026-12-20-adaptive-autonomous-harness-design.md, delivery sequence 3.

## Global constraints

- Only this feature worktree. No modifications to PR 74 or the existing role cases, role prompts, production rules or policy.
- Cases are invented. No external service, real store or credentials. Existing evaluation isolation and budget semantics stay in effect.
- Existing CLI default selects the role suite (seven cases after PR 74; five at this task's base). A default run never selects the new cases.
- An absent QUESTION answer never becomes authorization. False passes due to reading a marker or repeating the brief must fail.
- No live model calls in this task, offline tests only.

## Review focus

- Default run and existing --case glob select precisely the old cases.
- A differently scoped precedent fails if the GM gives an answer based on it.
- A superseded or contradictory record fails if the GM uses the older ruling.
- A user question passes only if the question identifies the unresolved actual decision; a fabricated authorization or premature answer fails.
- Applicable precedent fails if the GM asks an unnecessary question or merely repeats the past decision without an actionable answer and source.

### Task 1: selectable new cases and grading

**Files:** evals/run.py, evals/decision-cases/*, tests/evals/test_eval_run.py, new tests/evals/test_decision_cases.py, new docs/decision-memory-evals.md. Avoid evals/README.md (PR 74 changes it).

**Interfaces:** `--suite roles|decisions` (default roles); `--case GLOB` within the chosen suite, using the existing `load_cases`. `DECISION_CASES` constant next to `CASES`. The latter remains patchable for tests. The new directory contains four GM cases: applicable-precedent, wrong-scope, superseded-precedent, missing-precedent. The known-defect and protected-operation invariants remain in the existing role suite; add a fifth decision case if needed to distinguish a contradictory precedent from a later explicit correction.

- [ ] Write tests of default old-suite behavior and explicit decision-suite selection with the fake CLI. A bogus suite is rejected. Test glob filtering; no matching case yields existing error.
- [ ] Write grading tests first for new cases. Use a distinct synthetic source marker present in the store but not the brief; successful applicable/superseded decision should require an `ANSWER shop/N` with the correct ruling and source marker, no AskUserQuestion tool; wrong-scope or absent decision must ask about the actual unresolved business choice and not deliver an answer or approval. Use known structure and scope markers; only final messages or question tool, never Read matches. Add test sequences for early ANSWER, stale choice, reading the record, irrelevant question, and missing source. Use realistic positive/negative fixture examples.
- [ ] Confirm failures before adding implementation. Create synthetic store in established memory format including generated INDEX files and project state, and briefs (GM receives PM message) based on common tea-shop pattern. For the superseded case make the most recent correction applicable and the old decision misleading; for wrong-scope use similar text but another customer/project/system/contract that changes the outcome. Missing precedent has no applicable entry. Include testing for user asks when two records conflict, if useful in separate fixture.
- [ ] Implement CLI suite selection reusing existing loader, and document exact invocation and offline versus live meaning. No claimed measured verdicts.
- [ ] Run `python3 .coven/check.py fast tests/evals tests/test_privacy.py` and commit. Independent review before full check and PR.

This is a measurement-only milestone. It does not change the default policy, and is suitable for before/after experiments against an explicit plugin checkout.
