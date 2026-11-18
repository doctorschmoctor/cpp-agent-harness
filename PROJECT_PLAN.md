# Project plan: evaluating a C++ agent harness

## Instructions for the implementation agent

Build the artifacts and run the experiment described below autonomously. Agents must generate all synthetic input data, prepare the benchmark, execute tests and experiments, collect token usage, analyze the results, and write the paper; do not ask the project owners to create data, manually run tests, or score results. Work in this folder, preserve the original proposal files, and keep a record of deviations and decisions. Do not invent experimental results. If an external tool, model credentials, an actual spending limit, or a measurement environment is unavailable, document the limitation, ask only for access or a decision that is truly necessary, and complete everything that does not depend on it. The first deliverable is a runnable, reproducible experiment; improve scope only after the minimum design works.

## 1. Research question and scope

**Question:** For C++ performance optimization tasks with fixed behavioral requirements, does a C++-specific evidence and acceptance workflow improve the rate of correct, verified performance improvements over the same coding agent without those controls, and at what time and token cost?

The existing proposal calls for a local MCP server that exposes repository context and tracks goals, isolated attempts, checks, diff review, and acceptance of an unchanged snapshot. Implement a small skill plus a local control service or CLI, with MCP as an adapter if the selected host supports it. A skill is advisory; enforceable acceptance rules must live in deterministic code. This is a deliberate narrowing of the proposal: the primary experiment uses one candidate per run. Competing multiple approaches and subagent orchestration are optional extensions because they introduce extra agent calls and would confound the initial comparison.

**Primary hypothesis:** the controlled condition has a higher per-task success rate than the same agent without the controls. A success must satisfy all correctness, performance, and edit-integrity checks. This is a hypothesis, not an assumed outcome. Secondary outcomes are inappropriate edits, verification failures, time, tokens, and cost.

## 2. Deliverables and repository layout

Initialize a local Git repository, preserving the existing proposal documents. Choose an appropriate license for new material with the project owners; do not silently apply a license to third-party content. Use a structure similar to:

```text
README.md                         Setup, quick start, and experiment reproduction
PROJECT_PLAN.md                   This plan and decision log
harness/                          Control service, state machine, and tests
skill/cpp-perf/SKILL.md           Agent-facing workflow instructions
benchmark/cpp-project/            Standalone C++ project and public tests
benchmark/tasks/                  Public task statements and manifests
benchmark/private/                Evaluator-only tests, workloads, and thresholds
benchmark/reference/              Reference solutions or feasibility patches
experiment/                       Adapters, runner, configs, scoring, analysis
experiment/baselines/             Integration instructions and pinned revisions
results/                          Pilot and final raw records, subject to data policy
report/                           LaTeX research paper, bibliography, figures, and generated tables
```

The C++ benchmark is a separate Git repository or a self-contained snapshot within this repository; document its exact commit/tree hash. It must be copied into isolated run workspaces, never evaluated in place. Keep private evaluator material outside the agent's mounted workspace and out of the agent's accessible Git history, including reference patches and generated reports. A public release may disclose held-out tests **after** the experiment; secrecy is an experimental separation, not a claim of security against an adversarial model.

## 3. Baseline inventory and compatibility

Evaluate these user-specified open-source baselines, alongside a no-controls condition:

- pstack: [original Cursor plugin](https://github.com/cursor/plugins/tree/main/pstack); examine a compatible port such as [bemoat/pstack](https://github.com/bemoat/pstack) if needed.
- [Superpowers](https://github.com/obra/superpowers).
- [Matt Pocock's composable skills](https://github.com/mattpocock/skills).
- [GSD Core](https://github.com/open-gsd/gsd-core).

Before implementation, inspect each upstream README, installation instructions, relevant skills, license, dependencies, intended host, automated execution support, and any prompts, subprocesses, or network behavior. Record the repository URL, commit SHA, installation procedure, chosen entry point, configuration, compatible host, and any adaptation in `experiment/baselines/`. Do not assume all packs support the same host or automation. Prefer an officially supported shared host and compatible versions. If pstack needs a port, identify and pin its exact source and explain that the comparison is against the port. For Matt Pocock's pack, preselect and justify a small fixed set of relevant skills and routing rules before the final runs; do not hand-pick skills per outcome. If any baseline cannot run under the common host without materially changing it, report it as unavailable or conduct a clearly labeled separate comparison. Never silently substitute another tool.

Use the same agent executable/version, model identifier, model settings, task prompt, starting repository, exposed public tests, network policy, and resource limits for every compatible condition. Each baseline receives only its own normal instructions/tooling, plus the identical task. Disable globally installed skills and inherited repository/user instructions that would contaminate conditions; record what remains. Any framework-specific setup files, parallelism, or agent calls count toward that condition's observed time and cost. Capture the actual activation and trace: installation alone does not prove a skill was used. Follow documented workflows as closely as a noninteractive run permits, and record assumptions made to resolve interactive prompts consistently.

## 4. Construct the C++ benchmark

Create a realistic, multi-file C++20 project named `streambench` with CMake, a library, CLI, tests, and a deterministic workload generator. It processes timestamped events and computes rolling or grouped statistics. Make the initial implementation readable and correct but deliberately inefficient in multiple independent modules. Include plausible interfaces, ownership boundaries, and call sites rather than isolated toy functions. Start with standard-library dependencies where possible. Include a pinned compiler/toolchain and exact build flags.

Agents must programmatically generate all synthetic events and workloads using recorded seeds; no human-provided datasets, hand-entered test data, or manual test execution are required. Scripts must generate both public and evaluator-only datasets, and the evaluator-only generator, seeds, and outputs must remain inaccessible to the candidate agent during a run. Generate fresh held-out inputs from predeclared seeds for scoring. Record generator versions and hashes so results can be reproduced.

Create **12 independent performance tasks** in the same family, targeting different bottlenecks such as parsing, filtering, grouping, rolling-window maintenance, aggregation, formatting, and data loading. Each task begins from the same frozen, correct base snapshot; tasks must not depend on patches produced by other tasks. A task specifies observable behavior, a target workload, public constraints, explicitly allowed edit paths, build/test commands, and the measured objective. The bottlenecks should require meaningful cross-file reasoning in at least some tasks. Avoid encoding a single implementation in the task prompt.

Reserve four tasks for development/piloting and eight for final evaluation; freeze the split and all evaluation criteria before final runs. Make each task sufficiently distinct that one solution cannot simply be copied to every task. The number is a feasible starting target, not a statistical power claim. If fewer can be built, report the actual sample size and the weaker inference.

For every task:

1. Implement public examples and regression tests for documented behavior, including empty input, boundary values, error cases, and ordering where relevant.
2. Build evaluator-only tests with different inputs and edge cases. Where possible, compare output against a simple independent reference implementation, not against the optimized implementation itself. Test multiple data sizes and distributions; include repeated calls or varied inputs to catch caching and hard-coded answers.
3. Establish a reproducible public benchmark and a separate held-out workload. Use a fixed generator and recorded seeds, warmups, multiple measured repetitions, and median elapsed time. Choose sample sizes using a pilot and a prespecified precision or power analysis; record the method and assumptions before final runs. Specify exactly what is timed and confirm benchmark results are consumed. Build in release mode and exclude setup, compilation, and data generation from the timed region unless specified otherwise.
4. Set a concrete task-specific minimum improvement and a statistical decision rule after measuring a known-correct reference patch during development. Store the threshold before final runs. Compare against the frozen original on the same machine with the same binary settings, measuring candidate and base in interleaved order. A suggested minimum is 15–25% only if pilot noise and feasible solutions support it; replace it with a measured, predeclared threshold per task. Use independently repeated, interleaved base/candidate benchmark blocks; calculate a one-sided 95% confidence interval for the candidate/base latency ratio using a prespecified paired block bootstrap. The candidate passes the performance gate only when the upper confidence bound is below the task's fixed ratio threshold. Prespecify the number of independent blocks, bootstrap seed and resamples, and treatment of invalid measurements; do not repeatedly retest until a candidate passes. Pilot the false-positive rate with an unchanged candidate versus the base and confirm that a feasible reference patch passes. If noise is too large, redesign the workload, extend measurement, or exclude and disclose the task before final evaluation. This confidence interval quantifies measurement uncertainty under its assumptions; it does not prove correctness or generalization.
5. Supply a reference patch that passes all tests and meets the threshold. Validate that the original passes correctness but fails the task's speed target, and that intentionally broken behavior or benchmark tampering is rejected. Record baseline and reference measurements and environment. Reference patches prove feasibility; they are not the only accepted solutions.

Keep evaluator-owned tests, scoring scripts, thresholds, and measurement executables outside the candidate workspace, and restore them from a trusted snapshot for each score. The evaluator should compile the candidate source using a trusted build recipe and run with bounded resources. Reject edits to protected or unapproved paths; detect changes to build flags, tests, fixtures, or benchmark machinery unless a task explicitly permits them. Run sanitizers separately where supported, and record unsupported or unstable checks rather than silently treating them as passed.

## 5. Implement the proposed controls

Build the smallest usable end-to-end system first. The host-facing skill instructs the agent to gather repository evidence, declare the goal and verification plan, use an isolated attempt, implement, run checks, and request review. The deterministic service records and enforces the workflow. Keep all controls local and auditable; do not automatically commit, merge, or push.

Required capabilities:

- **Repository context:** identify CMake targets, compile options, and tests; provide bounded file/text search and symbol/reference lookup using available tooling. Return provenance and indicate when a lookup is incomplete. Run only explicitly selected commands from a configured allowlist, recording command, working directory, exit code, timestamps, and output location.
- **Goal:** persist task ID, scope, constraints, acceptance criteria, and required checks. Validate the schema and prevent silently changing criteria after evidence is collected.
- **Attempt:** create an isolated Git worktree or equivalent disposable checkout from a recorded base commit. Track attempt ID, agent/assignee, prompt, timestamps, branch/workspace, and status. Ensure attempts cannot overwrite the original checkout.
- **Evidence:** bind each check to an actual process result and exact candidate tree hash; include command, exit code, logs, and criterion mapping. Agent-written claims are not proof that a command passed. If tracked or untracked relevant content changes, invalidate prior evidence. Explicitly define how the tree hash covers untracked files and ignored files relevant to the build.
- **Review and acceptance:** require all mandatory checks to pass against the same current snapshot, no unresolved failed required checks, and an explicit diff-review record before marking a candidate ready for human review. Review records identify reviewer and snapshot. A later edit invalidates readiness. The experiment may use a documented automated review for its workflow gate, but must label it automated; it is not equivalent to human approval. Final benchmark scores come from the independent evaluator, not the harness's own verdict.
- **Audit:** append structured events for state transitions, checks, and failures. Reject illegal transitions and missing/stale evidence. Report what is enforced versus merely suggested by the skill.

Unit and integration tests must exercise passing and failing checks, stale evidence after edits, untracked relevant files, missing review, candidate snapshot mismatch, disallowed commands, worktree cleanup, and failed attempts. Include an end-to-end demonstration on a pilot task. If MCP implementation is feasible, expose these operations through a local MCP adapter with the same underlying enforcement; otherwise deliver a CLI and document the limitation.

## 6. Evaluation protocol

### Conditions and runs

The primary paired comparison is **same agent, no added controls** versus **same agent plus our controls**. Secondary exploratory comparisons add pstack, Superpowers, Matt Pocock's selected skills, and GSD Core where compatible. Use the identical eight held-out tasks in each condition. Target three independent runs per task per condition, each in a fresh environment and fresh agent session, for 8 × 6 × 3 = 144 runs if all six conditions are available. If cost is prohibitive, prioritize the primary two conditions at three runs per task, then complete all other conditions with a predeclared smaller equal replication count; do not remove failed runs. Estimate cost from pilot token usage before starting, and record the actual budget and any reduction.

Randomize/interleave condition and task order with a recorded seed, balance ordering where practical, and run performance measurements under controlled machine load. Set the same wall-clock, tool-call, and token limits for every condition, accounting for any subordinate agents. Time out and score incomplete runs as failures while retaining their logs. Cache dependencies before trials; prohibit access to solutions or evaluator-only files. Use a fresh workspace and clear relevant state between runs. Record exact versions, machine/OS/CPU/RAM, compiler, command, model and provider, configuration, timestamps, and pricing assumptions. Automatically capture input, output, cached, and reasoning tokens when the provider exposes them, including all subordinate-agent calls, retries, and setup or planning calls attributable to a run. Preserve raw usage records and reconcile their totals with the run-level summary. Use provider-reported usage as the authoritative source; record missing fields as unavailable rather than zero or estimated. Pilot the telemetry for every condition before final runs. If a baseline or provider does not expose comparable usage, disclose that limitation and do not fabricate a comparison. Distinguish agent execution time from independent evaluator time.

### Prespecified metrics

- **Primary success:** fraction of runs that pass the independent functional tests and required sanitizer checks, meet the held-out performance threshold, and satisfy edit-integrity rules. No partial credit in the primary metric; report each component separately.
- **Correctness:** fraction passing all independent behavior tests; report build, public test, hidden test, sanitizer and timeout failures separately. A successful build alone is not correctness.
- **Performance:** median candidate/base latency ratio and pass/fail against each task's fixed target, including repeated measurement distributions. Report correctness alongside performance so broken shortcuts do not count as improvements.
- **Unintended edits:** deterministically flag changed paths outside each task's predeclared allowlist or changes to evaluator/protected assets. Also conduct a blinded manual review of diffs for unnecessary changes within allowed paths, with written criteria, reviewer identity, and disagreement resolution; report this separately from the objective path rule. Do not infer intent solely from line count.
- **Verification failures:** record whether required checks were actually executed, their exit codes and snapshot identity, and whether a completion claim is unsupported or contradicts evidence. Distinguish an honest report of a failed test from a false completion claim. Agent trace availability and baseline-specific workflow differences limit this metric.
- **Resources:** wall-clock time to agent termination, total input/output tokens and estimated API cost where available, tool calls, and subordinate-agent calls. Include failures and timeouts. State whether cost covers cached tokens and retries.

Produce a run-level CSV or JSONL, raw logs, candidate patch, hashes, and machine-readable score for every attempt, including missing and failed runs. Avoid publishing credentials or private traces; document redaction and any artifacts withheld.

### Analysis and reporting

Before final runs, use pilot data to document a minimum effect of interest, a task-level power or confidence-interval precision analysis, and a feasible sample size. Increase the number of independent held-out tasks where necessary and affordable; if the target cannot be met, declare the experiment exploratory and report its expected precision and limitations without implying statistical power. Freeze the task count, run count, analysis method, and stopping rule before final runs. Automate all analysis. Aggregate per-task results first, then compare conditions using paired task-level differences; report denominators, raw counts, and per-task results so repeated runs are not mistaken for independent tasks. Show uncertainty using a task-level paired bootstrap or another clearly documented method, and characterize the small task set as exploratory. Report the primary no-controls comparison first and other baselines as secondary without making definitive superiority claims from a small sample or multiple comparisons. Include failure cases, speed/cost tradeoffs, and task-level variability. State that a custom synthetic project, single model, and task family limit generalization. Discuss any overlap between benchmark author and harness author, hidden-test exposure, model nondeterminism, platform incompatibilities, and performance noise.

## 7. Phased execution and acceptance gates

1. **Inventory and decisions:** initialize Git, inspect the proposal and baseline documentation, identify a common host/model, record versions and budget. Gate: reproducible baseline activation or a documented incompatibility for each named alternative.
2. **Benchmark prototype:** build the C++ project, one development task, public and independent evaluator, reference patch, and stable timing setup. Gate: original is correct but too slow, reference is correct and meets target, broken/tampered candidates fail.
3. **Harness prototype:** implement the skill, goal/attempt/evidence/review state machine, context tools, and tests. Gate: end-to-end pilot plus negative tests for stale/missing evidence and isolation pass.
4. **Expand and freeze:** complete all task variants, reference patches, held-out tests, thresholds, and split. Pilot on development tasks only. Freeze benchmark and harness commits, prompts, baseline revisions, metrics, analysis, and execution limits before final runs. Record hashes and dated configuration in the repository.
5. **Experiment:** run the randomized matrix, score every candidate externally, and retain raw records. Stop and document infrastructure failures; rerun only according to a predeclared policy that distinguishes infrastructure failure from model failure, preserves the original attempt, and applies equally to every condition.
6. **Analysis and report:** generate tables and publication-quality charts from raw records with a single reproducible command, then compile the LaTeX paper to PDF. Validate that report counts match raw scores, inspect the compiled PDF for formatting and readability, and fix any layout defects. Complete the report even if results are negative or incomplete.

## 8. Final research paper and charts

Write the final report as a properly formatted academic research paper in LaTeX, with complete source, a BibTeX or BibLaTeX bibliography, and a compiled PDF in `report/`. Use a consistent, conventional conference or course-paper format; follow any instructor-provided template and length requirements if available. Include a title, authors, abstract, numbered sections, readable figure captions, labeled tables and figures, cross-references, citations, and a references section. Use a clear academic style, define terms and metrics, and distinguish hypotheses, methods, observed results, and limitations. Do not fabricate citations or results.

Organize the paper with at least these sections:

1. **Abstract:** question, approach, main observed results, and limitations.
2. **Introduction:** motivation, specific C++ failure mode, research question, contributions, and relation to the instructor feedback.
3. **Background and related work:** the original proposal and each evaluated baseline, with accurate citations and a focused comparison to the proposed controls.
4. **System design:** architecture, skill versus enforced controls, and an example attempt and acceptance state transitions.
5. **Experimental methodology:** benchmark project and task split, independent tests and reference feasibility, timing methodology, baseline versions and adaptations, fairness controls, prompts, replication, and metrics.
6. **Results:** primary paired comparison, secondary baselines, correctness and performance breakdown, unintended edits, verification behavior, runtime, and cost, with uncertainty and denominators.
7. **Discussion and threats to validity:** qualitative successes and failures supported by run IDs, interpretation, generalizability, limitations, and future work including multi-attempt orchestration and existing C++ repositories.
8. **Conclusion:** the findings supported by the evidence and their practical implications.
9. **References and reproducibility appendix:** citations, artifact availability, setup, and instructions for reproducing the experiment and paper.

Include charts that make the comparisons and uncertainty easy to assess. At minimum, generate a primary success-rate comparison with denominators and uncertainty, a per-task paired view of success or performance, and a runtime or cost comparison; add charts for correctness, unintended edits, and verification failures where data supports them. Show individual task or run data where practical, label axes and units, identify missing data, use a colorblind-friendly palette, and avoid misleading scales. A chart may be replaced by a clearly explained table if the actual data makes a chart misleading or uninformative. Do not manufacture values for unavailable metrics.

Keep plotting and table-generation scripts with the raw or appropriately redacted data and produce figures automatically, preferably as vector PDFs. Provide one documented command to regenerate analysis artifacts and compile the paper. Check every plotted value and reported count against the source records, ensure captions explain conditions and sample sizes, and inspect every page of the compiled PDF for clipped content, unreadable charts, broken references, and overfull text. Cite the sources of baseline tools and any research claims in the bibliography.

## 9. Definition of done

A new person can clone the repository, install pinned dependencies, build and test the C++ project and harness, run at least a small pilot without private credentials beyond their own model access, reproduce independent scoring, and regenerate all reported tables and charts from available records and compile the LaTeX paper to PDF. All named baselines are either evaluated with pinned, documented configurations or explicitly reported as unavailable with a reason. Synthetic data generation, task execution, scoring, token accounting, statistical analysis, chart generation, and report production are automated end to end; the project owners do not need to perform test work. The final report distinguishes observed evidence from hypotheses and records every deviation from this plan, including whether the planned statistical precision was achieved.

---

## Decision log

Dated entries record decisions and deviations from the plan above. The plan text above this line is unchanged from the owners' version.

| Date | Decision | Reason |
|---|---|---|
| 2026-11-17 | The repository lives in `cpp-agent-harness/` inside the course project folder. The original `PROJECT_PLAN.md`, `541 Project Proposal.pptx`, and `Proposal Writeup.docx` stay untouched in the parent folder; copies are in `docs/proposal/`. | The owners asked for a new project folder with its own Git repository. |
| 2026-11-17 | No license is applied yet. | The plan requires choosing the license with the project owners. Pending owner decision. |
| 2026-11-17 | Toolchain: Apple clang 21.0.0, CMake 4.4.5, C++20; Python 3.15 through uv with a locked `uv.lock`; LaTeX through tectonic. Machine: Apple M6, 32 GB RAM, macOS 27.0 (26A8425). | These are the tools installed on the owners' machine. |
| 2026-11-17 | Workstream interfaces are fixed in `docs/CONTRACTS.md`. | Lets the benchmark, harness, and baselines work proceed in parallel. |
| 2026-11-17 | Every condition is scored on the working tree of the provided checkout at agent termination. The controlled condition writes its accepted snapshot to the checkout only through a gated `deliver` operation. | One deliverable rule for all conditions keeps scoring identical. Narrows "attempts cannot overwrite the original checkout" to: only an accepted snapshot, by explicit request. |
| 2026-11-17 | Coordinator agents commit; subagents do not commit. | Several subagents share one repository and must not race on the Git index. |
| 2026-11-17 | Node.js v26.13.1 / npm 11.20.0 installed with Homebrew. | GSD Core's installer, tools, and hooks need Node. |
| 2026-11-17 | The owners prefer OpenAI and Codex CLI 0.167.0 as the common host. Claude Code 2.1.311 is the fallback. The final choice waits for the baseline compatibility inventory. | Owner request. |
| 2026-11-17 | Runs authenticate with subscription logins: a ChatGPT login copied into each run's isolated `CODEX_HOME`, or `claude setup-token` for Claude Code. No pay-per-token API keys. Dollar cost is therefore estimated from provider-reported tokens at published API list prices, labeled as an estimate, with the price table and date recorded. Subscription rate-limit errors count as infrastructure failures under the predeclared rerun policy. | Owner decision. Subscriptions don't report per-run charges. |
| 2026-11-17 | Subject model: `gpt-6.1-terra` with `model_reasoning_effort = "high"`, both pinned explicitly on every run's command line rather than inherited from user config. | The owners chose GPT-6.1 Terra. High effort matches the owners' existing Codex default. |
| 2026-11-17 | Harness attempts are `git clone --shared` copies under `.cpph/worktrees/<id>`, not `git worktree`s. | Codex's workspace-write sandbox makes the checkout's top-level `.git` read-only, and `git worktree add` fails there. Isolation from the original checkout is kept. |
| 2026-11-17 | The harness snapshot hash covers every file except a fixed exclude list (`.git`, `.cpph`, `build*`, `cmake-build-*`, `.cache`, `.DS_Store`). Git ignore rules are not used. | Tracked, untracked, and ignored files count the same, so editing `.gitignore` cannot hide changes. |
| 2026-11-17 | The runner, not the agent, runs `cpph init` with a fixed allowlist (`cmake` without `-E`/`-P`, `ctest`, `clang++`, executables under `build*/`) before the controlled-condition agent starts. | Keeps harness configuration identical across runs and out of the agent's control. |
| 2026-11-17 | A required check that fails and then passes on identical content counts as passed. The earlier failure is reported as a flaky result and does not block. | Avoids blocking on timing-sensitive test noise. Flaky results are disclosed in the audit log. |
| 2026-11-17 | The harness is a workflow control, not a security boundary: an agent with shell access can edit `.cpph/` directly. The hash-chained audit log only detects edits to past entries. Final scores come from the independent evaluator. | Stated limitation, to be reported in the paper. |
| 2026-11-17 | Common host: Codex CLI 0.167.0 (`codex exec --json`), with `gpt-6.1-terra` and high effort pinned on the command line. Claude Code is not used for the main experiment. | All four baselines run on Codex: three with documented adaptations, and pstack through a port. Owner preference for OpenAI. See `experiment/baselines/HOST.md`. |
| 2026-11-17 | pstack is evaluated through the port `bemoat/pstack@dc8e617`, which tracks upstream v0.15.9 with 45 changed files. Results are labeled "pstack (bemoat port of v0.15.9)". The official `cursor/plugins@93b916d` (v0.15.43) has no Codex path. | The plan allows a pinned port, provided the comparison is labeled as being against the port. |
| 2026-11-17 | Clean-room isolation: each run gets its own `HOME`, `CODEX_HOME`, and `TMPDIR` under `env -i`, and a workspace with its own `.git`. Bundled skills, plugins, apps, memories, web search, and `.rules` are disabled for every condition. | Codex reads `~/.agents/skills` from `HOME`, and the owners' real skill directories contain pstack. |
| 2026-11-17 | Codex runs execute serially, and the rotated ChatGPT login is synced back after each run. | ChatGPT refresh tokens rotate, so parallel copies would invalidate each other. Serial runs also reduce timing noise. |
| 2026-11-17 | Every condition's task prompt gets the same "unattended run" clause (see `HOST.md`). A run that ends with a question and no change is resumed exactly once with a fixed message, in every condition, and the resume counts toward time and tokens. | Resolves interactive workflow prompts the same way for all conditions. |
| 2026-11-17 | Token totals are summed from per-thread session files in each run's `CODEX_HOME/sessions`, because `codex exec --json` usage covers only the main thread. The served model is read from the same files. Subagent models can only be defaulted on Codex, not forced, so deviations are measured, not prevented. | Complete token accounting, including subagents. |
| 2026-11-17 | The runner enforces the wall-clock limit by killing the process, and the token limit by watching session files. It adds a Codex deny-read rule for evaluator-private paths and verifies the rule with `codex sandbox` before final runs. | `codex exec` has no turn or timeout limits, and the workspace-write sandbox can read the whole disk. |
| 2026-11-17 | Estimated cost uses OpenAI Standard list prices for `gpt-6.1-terra`, fetched 2026-11-17: $1.00 per million input tokens, $0.05 per million cached input tokens, $5.00 per million output tokens. | Subscription billing reports no per-run charge. |
| 2026-11-17 | Matt Pocock skills: `diagnosing-bugs` is the explicit entry point, with `tdd` and `codebase-design` available for the agent to invoke. Interactive and issue-tracker skills are excluded. The selection was fixed before any run. | Plan requires preselection. Rationale in `experiment/baselines/mattpocock-skills.md`. |
| 2026-11-17 | Scoring adds a memory guard: the candidate's median peak RSS on the held-out workload must stay within a per-task `memory_ratio_limit` of the base's, default 1.25, set from pilot data and frozen before final runs. Primary success now also requires this guard. Some tasks include memory waste among their optimization opportunities. | Owner request: the benchmark must test latency and memory, not just unit-test correctness. Deviation from the plan's success definition. |
| 2026-11-17 | Evaluator `--condition-state-dirs` became `--condition-state-paths` and also accepts single files. | GSD Core writes a root `AGENTS.md`. |
| 2026-11-17 | Every agent run, and every evaluation, executes in a fresh isolated OrbStack 2.2.5 Linux arm64 VM (`--isolated`: no host file sharing), cloned from a pinned golden image and deleted afterwards. The owners' Codex login is copied into each VM and the rotated token is synced back, so runs stay serial. | Owner decision. Gives stronger isolation from owner skills and evaluator-private files than a host sandbox, and a reproducible pinned Linux toolchain. The evaluated toolchain moves from Apple clang on macOS to the golden image's Linux toolchain; the benchmark code stays portable to both. |
| 2026-11-17 | Linux only; macOS support is dropped. The memory layer uses an in-process allocation tracker in the protected probe binary (primary, deterministic guard), valgrind massif (cross-check guard, including `--pages-as-heap=yes`), peak RSS (backstop), and heaptrack (diagnostic only, not a gate). Correctness adds valgrind memcheck on a small held-out workload, plus ASan, UBSan, and LeakSanitizer. Every run VM ships valgrind and heaptrack, and the harness allowlist permits them as wrappers around allowlisted binaries. | Owner decision. These tools are available on Linux and not on macOS arm64. Making the same profilers available in every condition keeps the comparison fair. |
