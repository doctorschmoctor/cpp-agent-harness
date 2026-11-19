# Run protocol

This file states the runner's predeclared rules. The code that applies them is `experiment/run.py` and `experiment/runlib/`. `run.py freeze` hashes this file with the runner, and `run.py final` refuses to start if either has changed since the freeze. Every rule here applies identically to all four conditions.

## Owner go-ahead

`run.py smoke`, `run.py final`, and `run.py one` start real Codex runs only with `--confirmed-by-owner`. Without the flag, they print the schedule, the run count, and the limits, and then exit. `--dry-run` also prints every distinct prompt. Fake-agent runs need no flag.

## Conditions

| Condition | Materialized by | Entry prefix | State paths passed to the evaluator |
|---|---|---|---|
| `none` | `install.py --condition none` | none | none |
| `cpph` | `install.py --condition none`, plus the steps below | `$cpp-perf ` | `.cpph` |
| `pstack` | `install.py` (bemoat port) | `$poteto-mode ` | none |
| `superpowers` | `install.py` | none (auto-activation) | `.superpowers`, `.worktrees`, `docs/superpowers` |

The `cpph` condition adds the following to the run root:

- `home/.agents/skills/cpp-perf/`, a copy of `skill/cpp-perf`.
- `cpph-harness/`: `pyproject.toml` and `uv.lock` from the repository, plus `harness/bin` and `harness/cpph`.
- `codex-home/config.toml`, which registers `[mcp_servers.cpph]` with `--root <workspace>`, `startup_timeout_sec = 60`, `tool_timeout_sec = 3600`, and `default_tools_approval_mode = "approve"`. The approval setting is required: cpph's tools carry no MCP annotations, and under the default (`auto`), `codex exec` would deny every call, because its approval policy is `never`.
- `PATH` with `cpph-harness/harness/bin` first.

The `cpph` condition then runs these steps in the run container before the agent starts:

1. `uv sync --frozen --offline --no-install-project --compile-bytecode` with Python 3.15.2 from the golden image's prewarmed cache.
2. The tree is given to root, so the agent user can read it but not write it.
3. `cpph init --config` runs with `experiment/cpph_config.json`, which is the harness default allowlist, written out and frozen.
4. `codex mcp list --json` must list `cpph`. This step reads the configuration only and makes no model call.

Setup time is recorded separately from agent time.

## Sandbox (all conditions)

Every condition runs `codex exec --sandbox workspace-write` with the same extra override, `-c sandbox_workspace_write.writable_roots=["<workspace>/.git"]`, appended by the runner (`conditions.git_writable_args`).

Workspace-write makes the project root's `.git` read-only by default. An explicit writable rule for that path replaces the default carve-out (codex-rs 0.167.0 `protocol/src/permissions.rs`, `append_default_read_only_*_if_no_explicit_rule`). Without the rule, `git commit` and `git worktree add` fail for every agent.

`.agents` and `.codex` stay read-only. Network stays off for the agent's commands (`network_access=false`). Codex's own API traffic is not sandboxed.

This was verified in run containers (OrbStack VMs earlier, Incus containers on shift-01) with `codex sandbox`, which applies the same configuration and makes no model call:

- Without the rule, commit and worktree fail.
- With the rule, commit, worktree, and a commit inside the worktree succeed.
- `.codex` stays protected, and `curl https://example.com` from a sandboxed command is blocked.

## Workspace and prompt

- **Workspace:** The workspace is the base file set of `benchmark/cpp-project`: tracked and untracked files that are not git-ignored, without `build*` directories. It gets `git init` and one commit by `cpph-runner <cpph-runner@localhost>`, dated 2026-11-17T00:00:00Z. The commit's tree id and the evaluator-style tree sha256 must equal the frozen base: `FREEZE.json`, else `benchmark/private/manifest.json`, else the base at batch start, which is recorded as unfrozen. A mismatch stops the batch.
- **Prompt:** The prompt is the condition prefix, then the statement body, then a blank line, then the unattended clause from `HOST.md`. The statement body is `statement.md` without its `# Title` line and without the trailing sentence "Leave your final change in the working tree of this checkout.", which the clause repeats. The prompt text and its sha256 are stored for every run.

## Execution and limits

| Setting | Value |
|---|---|
| Batch start | `refresh-golden` |
| Container per run | One fresh Incus container from the golden image, pinned to its own 4 CPUs (`experiment/vm/host/host.json`), 8 GiB |
| Runs | Parallel within a block: every pending slot of the block runs at once, one container each (at most 4) |
| Scoring | After a block's agent runs (a wave) have all ended, their candidates are scored one at a time in a scoring container on CPUs no agent uses. Scoring never overlaps an agent run or other scoring (`runvm` locks). The scoring order within a wave is shuffled from the batch seed. |
| Wall-clock limit | 1800 s (30 min) by default. The limit is not stated in the prompt. It covers the initial run and the resume, and is enforced in the guest by `timeout(1)` with a host backstop. |
| Token limit | 100,000,000 `total_tokens` by default, summed over all threads. `total_tokens` is input, including cached input, plus output. |
| Token watcher | Every 20 s, the watcher reads the rollouts' latest `token_count` totals. At the limit, it sends TERM, then KILL, to every process of the agent user. Because the watcher polls, a run can overshoot the limit by up to one polling interval. |
| Tool-call limit | None. Tool calls are counted and reported only. |

**Order.** Repeat 1 runs for all tasks before repeat 2 starts (the final batch has 2 repeats: 8 tasks × 4 conditions × 2 = 64 scored runs). Within a repeat, the task order is shuffled with the recorded seed. Each task is one block whose four conditions run in parallel. A slot's position (one seeded permutation rotated by the block number, a cyclic Latin square) only orders the thread starts.

**Before each block.**

- *Usage.* After every attempt, the newest rollout `rate_limits` snapshot is kept on the host (`codex-rate-limits.json` next to the golden image; fake runs keep their own file). If any window of the latest snapshot is above 85% used and has not reset, the batch waits until its `resets_at` plus 30 s.
- *Login.* Four parallel copies of one ChatGPT login must not refresh during a block, because refresh tokens rotate. The runner reads only the access token's expiry and `last_refresh` from the master `auth.json`. If Codex would refresh within the wall-clock limit plus 30 min (token within 5 min of expiry, or `last_refresh` older than 8 days), the batch stops with a request to run `codex login`.

**Resume once.** A run is resumed exactly once when all of the following hold:

- Codex exited 0 with a completed turn.
- The candidate tree equals the base, ignoring `.git`, top-level `build*`, and state paths.
- The last agent message contains `?` in its final 400 characters, or matches a fixed list of request phrases (`classify.QUESTION_PHRASES`).

The resume command is `codex exec … resume <thread_id> "No human is available. Proceed with your recommended option and finish the task."`. It gets the remaining wall-clock budget, and no resume starts with less than 120 s left. The resume's time and tokens count toward the run.

## Failure classification

The classes are checked in the order of this table, and the first that applies is used.

| Class | Kind | Signal |
|---|---|---|
| infrastructure | `vm` | A container create, push, exec, or pull error. Waiting for the host's runvm lock and the golden-image auto-refresh are not attempts. |
| infrastructure | `auth` | The auth sync-back reports a conflict. |
| model | `token_limit` | The token watcher stopped the run. |
| model | `timeout` | The wall-clock limit was reached. |
| infrastructure | `auth`, `rate_limit`, or `network` | The run did not finish normally (non-zero exit, a failed turn, or no completed turn), and the stream errors or stderr match the `auth`, then `rate_limit`, then `network` patterns (`classify.INFRA_PATTERNS`). A transient error followed by a completed turn is not a failure. |
| model | `agent_error` | Any other abnormal finish. |
| completed | `changed` or `no_change` | Codex finished normally. The kind depends on whether the candidate tree differs from the base. |

## Rerun policy (infrastructure only)

- Only infrastructure failures are rerun. Each schedule slot gets at most `max_infra_reruns` = 2 reruns, so at most 3 attempts.
- Every attempt is kept, with its own directory and its own row in `runs.jsonl`.
- Reruns are batch-level. After a wave is scored, the block's infrastructure-failed slots rerun together as the next wave.
- If any of them hit a rate limit, the batch first pauses until the exhausted window's `resets_at`, read from the rollout `rate_limits` snapshot, plus 30 s. When no `resets_at` was recorded, it pauses 900 s. There is no upper bound on the wait.
- After an `auth` failure, the batch stops for `codex login`. Rerunning the same command resumes the batch, and the failed slot reruns.
- Other infrastructure failures wait 60 s before the rerun.
- **Waits.** During any wait, `results/<batch>/RESUME` is checked every 30 s. If it exists, it is deleted and the wait ends.
- **Notifications.** The owner is notified through ntfy when a batch starts, pauses, resumes, finishes a block, finishes, or stops. Messages carry only the batch name, state, counts, and times.
- Model outcomes are never rerun.

## Scoring and outcomes

`runvm.evaluate` scores every non-infrastructure attempt whose tree differs from the base, in a separate container, and passes the condition's state paths. A batch stopped between a wave's agent runs and their scoring scores those attempts first when it resumes. Attempts that end with `timeout` or `token_limit` are scored for diagnostics but count as failures, as plan section 6 requires. An attempt with no change is not evaluated, and its outcome is `no_change`.

Each attempt gets one of these outcomes: `success`, `wrong_change`, `no_change`, `timeout`, `token_limit`, `agent_error`, `unscored` (an evaluator error, rerun with `run.py rescore`), or `infra_<kind>`. `primary_success` is true only for `success`, and null for infrastructure failures and `unscored` attempts.

## Memory reduction (secondary outcome)

Memory is gated only against growth (the evaluator's memory guards are part of primary success). Reductions are a predeclared **secondary** outcome, reported per condition and per task and never part of primary success:

- **Measure:** the allocation tracker's peak live heap during the call on the held-out memory workload, candidate/base (`score.memory_ratios.peak_live`). It is deterministic. Peak RSS, allocation count, allocation bytes, and massif ratios are reported alongside it.
- **Memory reduction:** a run whose peak live heap ratio is at most **0.80**.
- **Reported:** among all scored runs and among successful runs, the median ratio and the share with a memory reduction, per condition, with per-task values. Tasks whose original code wastes memory (T02, T04, T08, T10 in the final set) are also reported separately. Runs without a valid memory measurement (build or run failure) are counted as missing, not as 1.0.

## Token accounting

- **Sources:** For every thread (main and subagents) in the run's `CODEX_HOME/sessions`, the totals are the sum of the per-response `token_usage_record.usage`, deduplicated by `response_id`. When a thread has no such records, its final `token_count.total_token_usage` is used instead. The fields are input, cached input, cache-write input, output, reasoning, and total.
- **Run total:** The run total is the sum over threads. A value that is missing is `null`, never 0. A thread with no usage data makes `total_complete` false.
- **Reconciliation:** The main thread's rollout total is compared with the `turn.completed.usage` of its `--json` stream, which covers the main thread only. The result is `match_cumulative`, `match_per_invocation`, `mismatch`, or `unavailable`, recorded together with the field differences.
- **Models:** The served model and effort for each thread come from `turn_context`. Any thread that is not `gpt-6.1-terra`/`high` is listed in `model_deviations`.
- **Cost:** Cost is an estimate at the API list prices in `pins.json`, fetched 2026-11-17. It is computed per response. The long-context tier applies when a response's input exceeds 272K tokens. Uncached input is input minus cached minus cache-write. Output includes reasoning. Cache writes are priced at the 30-minute rate. These assumptions need checking in the pilot.
- **Counts:** Tool calls are counted from every thread's rollout tool items. Subagent calls are `spawn_agent` calls plus subagent threads.

## Activation evidence

Each run's `activation.json` records:

- the skills catalog and the skills listed in it
- `<skill>` injections
- skill files opened by any thread
- cpph CLI subcommands and MCP calls
- workspace artifacts: `.cpph` state and audit operations, Superpowers paths, and whether any Git ref moved

The `activated` rule for each condition is stated in the record. Installation alone never counts as activation. No run is dropped for lack of activation.

## Stored workspace

After scoring, each run's workspace, including `.git` and state directories, is replaced by `workspace.tar.zst` in the run directory, so `results/` contains no embedded Git repositories. `patch.diff` is kept beside it. `run.py rescore` unpacks the archive outside the repository to score it.

## Credentials

The owner's `auth.json` is streamed into the guest only for real runs and is synced back after the run (`runvm`). It is never written to the run root or the results. Before a run directory moves under `results/`:

- Credential files are deleted.
- Exact strings from `auth.json` and generic credential shapes (JWTs, API keys, token JSON fields) are redacted, and the redaction is recorded.
- A rescan must come back clean. Otherwise the batch stops, and the staged directory stays outside the repository.

## Freeze

`run.py freeze` writes `experiment/FREEZE.json` with these entries:

- every benchmark file hash
- the base project hashes
- the harness package and launcher, and the skill
- each prompt's sha256 for T01 and the final tasks under every condition
- the task split, including each `task.json` split value
- `pins.json`, `install.py`, and `HOST.md`
- the golden image sha256 and the VM lock, manifest, and `runvm.py`
- `uv.lock` and `pyproject.toml`
- the runner files
- the final settings: the limits and the seed

`run.py final` recomputes all of these and refuses to start on any difference. It also requires every final task's `task.json` split to be `final`. `final` has no fake-agent option.

## Test-only fake agent

`--fake-agent MODE` replaces the `codex` binary with `experiment/fake_agent/fake_codex.py` inside the run container. The modes are `edit`, `question`, `rate_limit`, `auth_fail`, `sleep`, and `token_burn`. `--fake-git-probe` runs `git commit`, `git worktree add`, and an internet check under `codex sandbox`, with the run's own sandbox mode and `-c` overrides. Fake runs make no model calls and do not push the login. Their results directories are prefixed `fake-`, and each record has `fake_agent: true`.
