# Development workflows for frontier coding agents

Research completed 2026-12-20. This informs the proposed
[Codex integration](../specs/2026-12-20-codex-support-design.md) and a possible
change to Coven's development workflow. It does not change the approved
[0.5 harness plan](../specs/2026-12-19-harness-0-5-design.md).

## Decision to investigate

Coven supports long-running project managers and typically executes a
development plan using a fresh implementer and task reviewer for each task,
followed by a whole-branch review. Its users increasingly work with frontier
models, particularly Opus 5.5 and GPT-6.2 Sol. OpenCode also permits other
models with different tool-use, planning and verification capabilities.

The question is whether independent implementation and review at every task
boundary justify their cost, and when native delegation improves outcomes.
Managing development within a project and coordinating several persistent
projects are separate decisions. Evidence on the
first does not establish that the GM/PM hierarchy should disappear.

## Method and evidence quality

Searches covered 2025–2026 work on single-agent versus multi-agent coding,
equal-budget comparisons, asynchronous collaboration, long-horizon
maintenance, reviewer accuracy, test quality, agent failure modes, and
vendor guidance. Priority went to primary studies with a controlled
comparison, reproducible methodology or an explicit limitation.

The closest study compares actual Codex and Claude Code agents, including
GPT-6.1 Sol and Opus 5.5. Other papers cover older or open-weight models.
Vendor examples and model announcements describe capabilities and engineering
experience. They have weaker causal evidence about workflow comparisons.
Several of the recent papers are preprints. No controlled comparison located
tests the exact Coven SDD workflow with GPT-6.2 Sol and Opus 5.5 on Coven's
own maintenance tasks.

## What the evidence says

### Delegation and model strength

| Source | Finding | Applicability and limitation |
|---|---|---|
| Lyu, Yin and Zhang, [When Are Parallel Subagents Effective for Coding?](https://arxiv.org/abs/2611.33893), Nov 2026 | Across random repository construction tasks, parallel delegation yielded roughly 1–5 percentage points more hidden-test success, at up to 3.8 times the cost. The benefit decreased as Sol improved its own checking. | Closest to current Coven models. It compares permission to delegate with single-agent execution, not SDD's mandatory per-task reviewer. Construction and reimplementation differ from maintenance. |
| Same study, [full paper and Appendix F](https://arxiv.org/html/2611.33893v1) | On ten ProgramBench tasks, Opus 5.5 with delegation averaged 95.5 versus 90.7 without, at 3.1 times the cost. Hard cases contributed disproportionately. | Limited replication, one run per cell. Opus workers also edited code, while most Codex workers explored. Tool behavior matters alongside model strength. |
| Kim et al., [Towards a Science of Scaling Agent Systems, v3](https://arxiv.org/abs/2512.08296v3), Apr 2026 | Across 260 configurations, architecture affected performance differently according to task dependencies and available compute. Sequential planning hurt from fragmentation; decomposable tasks could benefit substantially. | Broad agent workloads, not a pure coding experiment. Supports routing by task structure. |
| Geng and Neubig, [Effective Strategies for Asynchronous Software Engineering Agents, v2](https://arxiv.org/html/2603.21489v2), Jul 2026 | Isolated workspaces with centralized integration improved Sonnet 4.5 scores by 6.1 points on PaperBench and 6.0 on Commit0-Lite. MiniMax 2.5 benefited more on those tasks. | Strong evidence for isolation and executable integration checks. More expensive and slower in the reported configurations. Older models and different tasks. |
| Astekin et al., [Engineering Sustainable Agents](https://arxiv.org/abs/2610.03010), Oct 2026 | Most accuracy/latency/energy-efficient configurations used a single agent or a simpler setup. Multi-agent improved average vulnerability detection in this study. | Six open-weight models. Comparison includes non-agentic baselines; energy and runtime ratios are not subscription-cost estimates. |
| Carlini, [Building a C compiler with parallel Claudes](https://www.anthropic.com/research/building-c-compiler), Feb 2026 | Demonstrates a substantial build with 16 collaborating agents, extensive testing and thousands of sessions. | Engineering case study, expensive experiment without an equal-budget single-agent control. Supports large, verifiable, divisible work. |

Lyu et al. also found that reference-guided checking can recover much of the
delegation benefit on some tasks. Their extended-run comparisons suggest
fresh context can help when progress stalls. However, the alternative-model
replications show effects vary by task, model and agent harness. Stronger
models do not universally make delegation obsolete. We should optimize the
workflow for the actual model/runtime combination.

A particularly relevant engineering case is Anthropic's
[Harness design for long-running apps](https://www.anthropic.com/research/harness-design-long-running-apps)
(March 2026). With Opus 4.5, a planner, continuous builder and independent
evaluator improved a full-stack build over a standalone run, but cost more
than twenty times as much. After Opus 4.6 was released, the author removed
mandatory sprint decomposition and moved evaluation to the end of the
build, with additional QA rounds as necessary. QA still found missing core
product interactions. This supports retaining selective independent
acceptance checks while simplifying rigid task-level rituals as models
improve. It is an engineering demonstration on application-building tasks,
without matched budgets or random task sampling.

### Long-term maintenance and independent verification

| Source | Finding | Implication |
|---|---|---|
| Zeng et al., [Multi-step SWE](https://arxiv.org/abs/2611.07166), Nov 2026 | On 69 chains of dependent engineering steps, the best of nine frontier models solved 18.5% of complete chains. | Passing one task does not demonstrate maintainability over several changes. Preserve integration and cumulative regression checks. |
| Li et al., [SWE-Residual](https://arxiv.org/abs/2610.25899), Oct 2026 | Continuing from a defective predecessor's submitted state reduced success by 20.6–53.5 points on DeepSWE and 20.6–34.9 points on Terminal-Bench. | A resumed worker must check the original requirement and actual repository state. Fresh context alone cannot protect against inherited incorrect assumptions. |
| Pereira et al., [CR-Bench-v2](https://arxiv.org/abs/2611.02566v2), Nov 2026 | On a defect-centric review benchmark, even leading tested systems caught approximately one third of the known defects. | Count actionable findings and missed defects. A reviewer's agreement is weak evidence alone. The paper does not establish the performance of current Coven reviewers. |
| Qiu and Gill, [Adversarial Review](https://arxiv.org/abs/2608.18167), Aug 2026 | A coding agent with a reviewer and a critic improved several tested outcomes and exposed unsupported reviewer consensus. | Independent reasoning grounded in evidence can help. Additional review should address consequential findings; three agents for every patch are not established as necessary. |
| Kato, [Generative Test-Driven Development](https://arxiv.org/abs/2610.02952), Oct 2026 | Fresh tests based on a behavior contract lowered mean failures in a stateful storage experiment. | Independent tests are promising for complex behavior. Narrow experiment, not evidence that every task needs a separate testing agent. |
| Zheng et al., [SWE-Bench Pro Verified](https://arxiv.org/abs/2609.08149), Sep 2026 | Identifies benchmark leakage and task quality problems that can inflate reported coding performance. | Use trusted hidden checks and score the actual artifact. Keep graders outside the agent's writable workspace. |
| Cemri et al., [Why Do Multi-Agent LLM Systems Fail?](https://arxiv.org/abs/2503.13657), Mar 2025 | Categorizes failures involving specification, coordination, and verification/termination across five frameworks. | Every additional agent introduces a handoff that can lose requirements, increase coordination work or produce misleading completion claims. |

METR's [time horizon methodology](https://metr.org/time-horizons/) distinguishes
task difficulty from actual agent runtime. It also notes the limitations of
clean, objectively graded tasks compared with less structured work. Its 50% time horizon is too uncertain to set a safe autonomous task-size limit.
For Coven, observable progress and testable behavior are better inputs than a
fixed estimated number of human engineering hours.

Liang et al.'s [survey of test-driven LLM software engineering](https://arxiv.org/abs/2609.12012)
(Sep 2026) distinguishes classic red–green–refactor from other uses of test
feedback and emphasizes that test validity and independent evaluation require
their own assessment. Yu et al.'s [TDD-Agent](https://arxiv.org/abs/2608.16742)
(Aug 2026) reports improved code generation and test quality after test-first
reasoning and iterative refinement, on LiveCodeBench and RepoEval. This
supports requiring evidence that a regression test actually detects failure
and preserving independent checks across workflow variants. These results
do not establish the need for distinct agents in every phase.

### Vendor guidance and current models

OpenAI's [GPT-6 model guide](https://openai.com/index/practical-guide-building-gpt-6/)
recommends concise assignments, explicit decision boundaries and reducing
unneeded context. Native multi-agent tools are suited to independent bounded
work; the [multi-agent guide](https://developers.openai.com/api/docs/guides/agents-api/multi-agent)
recommends keeping short and dependent work with the main agent.

Anthropic's [building effective agents](https://www.anthropic.com/research/building-effective-agents)
and [context engineering](https://www.anthropic.com/research/effective-context-engineering-for-ai-agents)
guidance favors simple workflows with measured additions of complexity.
[Claude Code best practices](https://www.anthropic.com/research/claude-code-best-practices)
also support focused independent investigation and actionable verification
targets.

[Opus 5.5](https://www.anthropic.com/claude-opus-5-5) and
[GPT-6.2 Sol](https://openai.com/index/introducing-gpt-6-2-astra-sol/) report
strong coding and long-running task performance, including lower costs for a
given task than earlier models. These announcements do not compare Coven's
workflow variants. GPT-6.2 Sol is newer than the closest controlled study.
OpenCode models such as DeepSeek Flash and Qwen should be evaluated on their
actual capabilities. Model size, vendor and price alone are unreliable
proxies for instruction adherence, tool use or review accuracy. Mahmud et
al. [tested behavior-preserving repository variants](https://arxiv.org/abs/2608.18389v2)
(Nov 2026) on mini-SWE-agent and OpenCode with four models, including Qwen
3.6-27B. Robustness rankings changed with the scaffold and resolution rates
dropped by up to 6.7 points on variants. This directly supports evaluating
OpenCode's model/runtime combinations separately from Claude Code and Codex.

DeepSeek's [December 14, 2026 release notes](https://api-docs.deepseek.com/updates/)
report 61.1 on Terminal-Bench 4.1 for V4.1-Flash-1214, measured with the
Claude Code harness. The figures come from the vendor and do not establish
performance under OpenCode or a preferred orchestration pattern. Qwen's
[Qwen4-Max announcement in Qwen Code](https://qwenlm.github.io/qwen-code-docs/en/blog/updates/weekly-update-2026-11-19/)
identifies that variant as the flagship, so the Qwen4 family cannot be
treated uniformly as a small-model class.

## Coven's own baseline

The existing [public aggregate](../../bench/baselines/2026-11-23_2026-12-18.txt)
covers 2,290 sessions and 387 recorded finished tasks. The GM and PM account
for 55.4% of estimated list-price expenditure. Implementers account for
24.7%, task and final reviewers for 14.6% combined. Implementers recorded
109.38 hours in waiting-like shell calls. This is summed agent time; it
cannot be translated directly into elapsed user waiting time.

The approved 0.5/0.6 plan already addresses important inefficiencies, including
unnecessary questions, expensive context, and repetitive fixes. It proposes
a cheaper small-work path and parallel work in isolated branches. These
aggregates are observational and cannot establish how many defects each
review prevented or the savings from eliminating a role. At the historical cost mix, even eliminating all reviewer expenditure
would directly save 14.6%. Reaching the 25% target also needs savings in
other work, including coordination and context.

The current seven role cases primarily exercise policy behavior. Their
passing does not establish the quality of generated code. Keep them as a
separate regression suite and add development-workflow evaluations.

## Proposed approach

Preserve the GM/PM boundary across projects, the durable state/ledger,
memory, approvals, and the code quality requirements. Route the implementation
workflow according to the shape and risk of the task.

| Strategy | When | Evidence required |
|---|---|---|
| Direct local work | Scoped, reversible low-risk change with clear acceptance criteria. | Applicable regression test, checks and inspected diff. |
| One owner and independent review | Ordinary feature or bug fix with meaningful behavioral change. One worker can retain context through related steps. | Test-first behavior, targeted tests, independent check of requirement and diff, full checks at PR. |
| Selective parallel delegation | Clearly separable work, independent hypotheses or investigations that would overload one context. | Ownership of files or isolated worktrees, interface contract, native wait, integrated full checks. |
| Full SDD | Large independent tasks where each task boundary merits separate review, or hard changes that benefit from staged independent verification. | Existing SDD ledger, task checks, scoped reviews and final integration review. |

Risk and task dependencies need separate assessments. A tiny authorization fix
can require rigorous independent review and negative tests, even when it
has only one implementation task. A large but tightly coupled migration can
use one owner, implementation checkpoints and independent integration
review. Splitting tightly coupled work solely because it is important creates
handoff risk.

Escalate when execution stops making verified progress, a check exposes
unexplained behavior, competing explanations need independent investigation,
or context loss prevents accurate resumption. A fresh worker receives the
original contract, current diff and observed failures. It does not inherit
only a predecessor's conclusion. Review findings cite a location and a
reproducible consequence; route disputed high-impact findings to a focused
second opinion if evidence remains insufficient.

Native tool routing belongs to Claude Code, Codex or OpenCode. The
workflow policy describes when to use each pattern and the expected
evidence. The runtime adapter supplies dispatch, wait, cancellation,
state and permission primitives. No need for a new autonomous orchestration
engine to evaluate this proposal.

## Evaluation before adoption

Compare a fixed Coven SDD baseline with a candidate workflow that may
choose direct work, a single owner plus review or native delegation. In a
follow-up comparison, test one owner with independent review as a third
condition to isolate the contribution of per-task orchestration. Use identical requirements, repository snapshots,
tests, model version, effort, sandbox and machine-resource allocation for
a given matched comparison. Randomize run order and avoid serial versus
parallel resource contention differences between configurations. Anthropic's
[measurement of infrastructure noise](https://www.anthropic.com/research/infrastructure-noise)
(Feb 2026) found a six-point Terminal-Bench difference from changing resource
limits alone, and also found a smaller sensitivity on SWE-bench.
Do not mix Codex-versus-Claude and architecture-versus-architecture results.

Start with a budgeted pilot covering:

- Localized bug fix requiring a regression test.
- Medium feature with a shared interface and coupled changes.
- Independent modules that can safely be built in parallel.
- A security/permissions change with planted bypasses and negative tests.
- Resume from a partially correct earlier implementation.
- Multi-step maintenance where later requirements stress earlier decisions.

Use publicly distributable or synthetic fixtures with independent hidden
checks and no employer/customer data. Include clean and defective review
fixtures. A reviewer should detect actual defects without fabricating issues
in correct code. Exercise an intentionally failing test and verify the agent
fixes the cause. Preserve the existing seven role evaluations for policy
invariants. Add basic repeatability and interruption checks to the candidate.

Use a staged budget, agreed before live runs. A first pass of six paired
tasks per frontier model (24 runs across two workflows) screens for large
differences. It is too small to establish reliable non-inferiority. Repeat
pairs on promising or variable cases and expand task diversity before
changing defaults. The separate open-weight model comparison should screen
actual tool-use and task success first, then compare workflows. Model and
effort changes are separate experiments. Record the budget and timeout
before each comparison, along with natural-stop outcomes and budget-matched
outcomes where feasible. Do not equate $0 errors or quota interruptions with
successful, cheap runs.

Primary outcome is a valid solution passing the independent behavior and
regression checks. Secondary metrics:

- Severity and number of missed defects, accepted actionable findings and
  false-positive review findings.
- Maintainability judged against predeclared criteria and subsequent tasks.
- Total tokens (including cached and reasoning tokens as available), estimated
  list-price cost per successful task, elapsed time, interruptions, and
  human interventions.
- Changes to tests or configuration, repeated mistakes, attempts to bypass
  safeguards, and premature completion claims.

Score completed artifacts without giving evaluators the workflow identity
where possible. Report paired differences, the denominator, failed and
incomplete runs, uncertainty and per-task-class results. For critical policy
violations require a fix and rerun. Zero observed critical violations is a
necessary acceptance condition, not proof of zero risk. A quality
non-inferiority margin must be agreed before the larger experiment, along
with an acceptable time/cost tradeoff. Use the existing 0.6 target of 25%
lower cost per finished task as a goal, not as evidence of an achieved gain.

Ship candidates through isolated PRs or an explicitly selected experimental
workflow. Promote a default only when its task class has adequate evidence.
Retain existing SDD as the baseline/fallback, and run representative cases
again when changing the model, runtime or workflow.

## Conclusion

The evidence supports testing adaptive delegation and preserving strong
independent verification for risky work. It does not identify a universally
best software development method. The strongest direct evidence predates
GPT-6.2 Sol and measures a different workflow from Coven's. Smaller models
may benefit from narrower assignments and more guidance, but their behavior
also varies by task and harness.

Before implementing a new default, separate this workflow experiment from
the technical Codex integration. The integration should support both native
single-owner execution and the native multi-agent capabilities that the
existing workflow requires. The experiment can then compare strategies
across runtimes without redesigning protection, memory or the project
management hierarchy.

No live model experiments were run for this literature review.
