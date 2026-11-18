# Common host for the baseline conditions

Status: phase 1 inventory, recorded 2026-11-17. No model calls were made. Every fact below comes from `--help` output, upstream source at the pinned tags, official docs, or local file inspection. Items marked **pilot-verify** need one cheap pilot run before the freeze.

## Decision

**Primary host: OpenAI Codex CLI `codex-cli 0.167.0`** (`/opt/homebrew/bin/codex`; source `openai/codex` tag `rust-v0.167.0` = `086ccc833bc9cf01024ad2dd6af7dbd421b6bf9a`), run as `codex exec --json`. This follows the user's preference for OpenAI.

**Fallback host: Claude Code `2.1.311`** (`/opt/homebrew/bin/claude`), run as `claude -p --output-format stream-json`.

**Subject model (Codex):** `gpt-6.1-terra`, reasoning effort `high`. Both are pinned on every command line and never inherited from user config.

| Baseline | Codex 0.167.0 | Claude Code 2.1.311 |
|---|---|---|
| No controls | yes | yes |
| pstack | **port only** (bemoat 0.9.67 of upstream v0.15.9; official pstack has no Codex path) | **official** generated Claude Code tree (v0.15.43) |
| Superpowers | official Codex plugin's `skills/`, installed skills-only (no hooks lost) | official plugin, including its SessionStart hook |
| Matt Pocock (3 skills) | official (`agents/openai.yaml` metadata) | official |
| GSD Core | official installer `--codex` (fewer hooks: only an update check) | official installer `--claude` (19 guard and monitor hooks) |

Recommendation: **use Codex.** It runs every named baseline under one host and one model with an officially documented path, with one exception: pstack has to be the labeled port. Claude Code is the only host where official pstack runs. If the comparison against current official pstack matters more than using an OpenAI model, use Claude Code, or add a separately labeled pstack-on-Claude-Code arm. The plan allows "a clearly labeled separate comparison" but forbids silent substitution. The no-controls versus our-controls comparison is unaffected either way.

## Versions recorded

| Tool | Version |
|---|---|
| Codex CLI | 0.167.0 |
| Claude Code | 2.1.311 (build 2026-10-26, git `e7d3b836…`) |
| Node.js / npm | v26.13.1 / 11.20.0 (Homebrew; installed during this inventory, needed by GSD only) |
| bash | 3.2.57 (`/bin/bash`, used by the Superpowers Claude Code hook) |
| git | `/usr/bin/git` (Apple) |

## Clean-room recipe, Codex (primary)

Each run gets fresh directories from `install.py` (outside the repository, e.g. `/private/tmp/cpph-runs/<run_id>/`). The runner launches with a scrubbed environment:

```
env -i PATH=/opt/homebrew/bin:/usr/bin:/bin HOME=<run>/home CODEX_HOME=<run>/codex-home TMPDIR=<run>/tmp \
  codex exec --json -m gpt-6.1-terra -c model_reasoning_effort="high" \
    -c agents.default_subagent_model="gpt-6.1-terra" -c agents.default_subagent_reasoning_effort="high" \
    --sandbox workspace-write -c sandbox_workspace_write.network_access=false -c web_search="disabled" \
    -c skills.bundled.enabled=false --disable memories --disable apps --disable plugins \
    --disable remote_plugin --disable plugin_discovery_prefetch --ignore-rules --color never \
    -C <workspace> "<prefix><identical task prompt>"
```

The exact argv is in `pins.json` (`hosts.codex.argv`), and `install.py` writes it into `<run>/condition.json`.

Codex 0.167 reads the following, according to the source:

| Source | Keyed on | How this recipe controls it |
|---|---|---|
| `/etc/codex/{config,requirements,managed_config}.toml`, `/etc/codex/skills`, `/etc/codex/rules` | system | `/etc/codex` does not exist on this machine (checked). The `com.openai.codex` managed-preferences domain exists but holds only a UI key (`DockIconCacheRefreshToken`). |
| `$CODEX_HOME/config.toml`, `AGENTS.md`/`AGENTS.override.md`, `skills/`, `rules/`, `hooks.json`, `memories/`, `sessions/`, `history.jsonl`, `plugins/` | CODEX_HOME | A fresh per-run CODEX_HOME. Only GSD's installer writes a `config.toml`/`hooks.json` there. |
| **`$HOME/.agents/skills`** and `$HOME/.agents/plugins/marketplace.json` | **HOME, not CODEX_HOME** | A per-run HOME. **This is required.** The user's real `~/.agents/skills` and `~/.codex/skills` contain pstack (`poteto-mode`, `principle-*`, and more), and GSD's Codex installer writes into `$HOME/.agents/skills` and `$HOME/.gsd`. |
| `AGENTS.md` (or override or fallback names) from the project root down to cwd; `.agents/skills` in the same range; `.codex/` project layers | workspace and ancestors up to the nearest `.git` | The workspace is a fresh one-commit Git repo, so the walk stops there. The benchmark snapshot must contain no `AGENTS.md`, `.agents/`, or `.codex/`. Project `.codex/skills` load even in untrusted projects. |
| Bundled system skills (`imagegen`, `openai-docs`, `review-agent`, `skill-creator`, `skill-installer`) | written into `CODEX_HOME/skills/.system` | `-c skills.bundled.enabled=false` for every condition. |
| Plugins and connectors (`openai-bundled` marketplace, curated sync of `github.com/openai/plugins`, ChatGPT apps) | CODEX_HOME and network | Disabled for every condition. Every baseline is installed as plain skills. |
| Memories | CODEX_HOME | Off by default and forced off. |
| Execpolicy `.rules` | user and project | `--ignore-rules`. |
| Hooks | per config layer, trust-gated | Only hooks whose hash is trusted in config run. A fresh CODEX_HOME has none, so GSD's Codex hook (an `npm view` update check) does not run. `--dangerously-bypass-hook-trust` is not used. |

Git identity: the per-run HOME hides `~/.gitconfig`, so `install.py` writes `<run>/home/.gitconfig` with `cpph-agent <cpph-agent@localhost>` for every condition. GSD and Superpowers commit.

What remains in context in every condition: Codex's built-in system prompt and tools for the pinned model, the shared task prompt, and the condition's own skills catalog. The catalog is capped at about 2% of the context window (`skills_config.rs:49`). pstack (57 skills) and GSD (72) may be truncated there. **pilot-verify** from the rollout which catalog entries were included. The explicit `$skill` entry is injected in full regardless.

## Clean-room recipe, Claude Code (fallback)

Same per-run HOME and TMPDIR, plus `CLAUDE_CONFIG_DIR=<run>/claude-config`. That relocates every `~/.claude` path, including `.claude.json`, settings, skills, plugins, rules, memory, and transcripts. Environment: `DISABLE_AUTOUPDATER=1 DISABLE_TELEMETRY=1 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 CLAUDE_CODE_DISABLE_BUNDLED_SKILLS=1 CLAUDE_CODE_SUBAGENT_MODEL=<model> CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1`. Arguments: `-p --output-format stream-json --verbose --include-hook-events --model <model> --effort <effort> --permission-mode bypassPermissions --strict-mcp-config --disallowedTools "AskUserQuestion WebSearch WebFetch" --max-turns <n>`, plus `--plugin-dir` for pstack and Superpowers. `/Library/Application Support/ClaudeCode/` (managed settings) does not exist on this machine. `--bare` cannot be used, because it skips plugin and settings hooks, which Superpowers and GSD need. The `FORCE` variable (v2.1.257+) overrides explicit `model` parameters and subagent frontmatter, so pstack, Superpowers, and GSD subagents all run the session model. The Claude model and effort for the fallback are **undecided** (`pins.json`).

## Authentication (user decision: subscription logins)

### Codex: ChatGPT login copied per run

- `install.py --codex-auth-file ~/.codex/auth.json` copies the file to `<run>/codex-home/auth.json` (mode 0600). It records only the SHA-256 and never reads or prints the contents. It refuses a run root inside the repository or under `results/`.
- **Refresh writes back.** Codex refreshes when the access token is within 5 minutes of expiry, when `last_refresh` is more than 8 days old, or on a 401. It writes the new tokens to `auth.json` under an in-process mutex and an OS lock on `CODEX_HOME/auth.lock` (`login/src/auth/manager.rs:221-222, 1734-1768`; `storage.rs:195-207`). The lock is per CODEX_HOME, so it does not coordinate across copies.
- **Refresh tokens rotate.** Codex stores the new `refresh_token` and recognizes a `refresh_token_reused` error. Two copies that refresh independently will likely invalidate each other. That includes the user's own `~/.codex` (inferred from source, not observed). Consequences:
  1. Run Codex conditions **serially**. Performance measurement needs serial runs anyway.
  2. After each run, `install.py --run-root <run> --sync-codex-auth-back` copies a refreshed run copy back to the master file atomically, only if the master is unchanged since the copy. If both changed it refuses, and the user must run `codex login`. Tested with dummy files.
  3. Never run the user's interactive Codex at the same time as an experiment batch.
- Billing: ChatGPT sign-in uses the plan's subscription allowance. API-key usage (`CODEX_API_KEY`, which `codex exec` honors and which takes precedence over every other method; `OPENAI_API_KEY` is only used by `codex login --with-api-key`) is billed per token at API rates. The runner must use `env -i` so no stray `CODEX_API_KEY` switches billing mode silently.

### Claude Code fallback: `CLAUDE_CODE_OAUTH_TOKEN`

`claude setup-token` (browser flow, Pro/Max/Team/Enterprise plan) prints a one-year OAuth token without saving it. The runner passes it as `CLAUDE_CODE_OAUTH_TOKEN` in the launch environment, and `install.py` never writes it. A fresh `CLAUDE_CONFIG_DIR` has its own keychain entry and so no login. `ANTHROPIC_API_KEY`, when present, takes precedence and switches to per-token billing, so `env -i` must exclude it. `system/init.apiKeySource` records which credential was used.

### Never persist credentials into the repository or `results/`

`install.py` enforces the run-root location. The runner must exclude `codex-home/auth.json`, `codex-home/auth.lock`, and any environment dump when archiving a run. It may archive `codex-home/sessions/` (rollouts) after redaction review.

## Token usage, model identity, and cost

### Codex

- `codex exec --json` events: `thread.started{thread_id}`, `turn.started`, `turn.completed{usage}`, `turn.failed{error}`, `item.started|updated|completed{item}`, `error{message}`. Item types: `agent_message`, `reasoning`, `command_execution{command, aggregated_output, exit_code, status}`, `file_change{changes[{path,kind}], status}`, `mcp_tool_call`, `collab_tool_call{tool: spawn_agent|send_input|wait|close_agent, receiver_thread_ids, prompt, agents_states}`, `web_search`, `todo_list`, `error`.
- `turn.completed.usage = {input_tokens, cached_input_tokens, cache_write_input_tokens, output_tokens, reasoning_output_tokens}`. It is **cumulative for the primary thread** (`token_usage.total`). It **excludes subagents**: exec drops notifications from other thread ids (`exec/src/lib.rs:1685-1745`).
- **Authoritative per-run totals therefore come from the rollouts.** Every thread, main and each spawned subagent, writes its own rollout JSONL under `<run>/codex-home/sessions/…`. Each has `token_count` events (`info.total_token_usage`, `last_token_usage`, `model_context_window`, plus a `rate_limits` snapshot) and per-response `TokenUsageRecord`s. Because CODEX_HOME is per run, every rollout in it belongs to that run. The run total is the sum over rollout files of each file's final `total_token_usage`. Reconcile: the main-thread rollout's final total must equal the last `turn.completed.usage`.
- **Model actually served:** the `--json` stream carries no model name. The only mention is an `error` item if the model is rerouted. Each rollout's `turn_context` records `model`, `effort`, and `summary`. Check that every thread's `turn_context.model == "gpt-6.1-terra"` and `effort == "high"`. A subagent spawned with an explicit `model`/`reasoning_effort` override (possible in `spawn_agent` v1) shows up there and must be reported per condition. Codex has no "force" switch like Claude Code's. The `agents.default_subagent_*` settings cover only spawns that don't pick a model.
- Reasoning tokens: reported separately as `reasoning_output_tokens`. **pilot-verify** that `output_tokens` already includes them (the Responses API convention) before costing. `input_tokens` is assumed to include `cached_input_tokens`; check that too.
- **Cost is an estimate.** Neither the stream nor the rollout reports dollars, and the runs are billed to a ChatGPT subscription. The estimate applies OpenAI's list prices for `gpt-6.1-terra`: source https://developers.openai.com/api/docs/pricing, Standard table, fetched 2026-11-17. Short context (≤272K input tokens per request): input $1.00, cached input $0.05, cache write $1.25 (30 min) or $2.50 (12 h), output $5.00 per 1M tokens. Long context: $2.00 / $0.10 / $2.50 / $5.00 / $7.50. Apply the tier per request using the per-response records. Assume the 30-minute cache-write tier unless the pilot shows otherwise, and state that assumption.

### Claude Code (fallback)

- `system/init` lists `model`, `tools`, `skills`, `slash_commands`, `agents`, `plugins`, `plugin_errors`, `mcp_servers`, `memory_paths`, `apiKeySource`, and `claude_code_version`. This is the loaded-surface check Codex lacks.
- `result`: `duration_ms`, `duration_api_ms`, `num_turns`, `usage` (`input_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`, `output_tokens`), `modelUsage` (per model; **includes Task subagents and compaction**), `subagent_stats`, `total_cost_usd`, `permission_denials`, `terminal_reason`, and `errors`. Every `assistant` message carries `message.model` and `message.usage`. Thinking tokens are not reported separately; they are inside `output_tokens`. Record them as unavailable.
- `total_cost_usd` is Claude Code's client-side estimate. Under a subscription it is notional. Recompute it from tokens and Anthropic's list prices, recording the source and date.

## Rate limits and infrastructure-failure classification

| Signal | Codex | Claude Code |
|---|---|---|
| Plan usage limit | 429 `usage_limit_reached` → `error` event "You've hit your usage limit…", then `turn.failed`, exit code 1. **Not retried.** | `rate_limit_event{rate_limit_info.status: "rejected", rateLimitType: five_hour\|seven_day\|…, resetsAt}`; `result.is_error`, `terminal_reason: "api_error"`, error kind `rate_limit` |
| Transient 429 or stream drop | Retried only with a server retry-after. Stream errors emit `error` "Reconnecting... n/5" (`will_retry: true`), up to `stream_max_retries` = 5, then `turn.failed`. | Retried internally; an error `result` with `terminal_reason: "api_error"` if retries run out (**pilot-verify** the retry event shape) |
| Early warning | Rollout `token_count.rate_limits.{primary,secondary}.used_percent`, `resets_at`, `rate_limit_reached_type` | `rate_limit_event` with `allowed_warning` and `utilization` |

Runner rule: classify a run as an **infrastructure failure** (eligible for the predeclared rerun policy, original kept) when the stream contains a usage-limit or rate-limit error, or a retry-exhausted stream error, before the agent's final message. Every other non-zero exit, timeout, or missing deliverable is a **model failure**. Pause the batch until `resets_at` instead of burning runs.

## Sandbox and private evaluator material

- Codex `workspace-write` on macOS (Seatbelt) allows **reading the whole disk**: `:root` is readable in both `read-only` and `workspace-write`. Writes are limited to the workspace, `/tmp`, and `$TMPDIR`. Network is off by default and stays off here; `.git`, `.agents`, and `.codex` inside the workspace are read-only. **So `workspace-write` does not hide `benchmark/private/`, `benchmark/reference/`, `results/`, the baseline cache, or the user's real `~/.codex`/`~/.claude`/`~/.agents`.**
- Codex 0.167 supports deny-read rules through permissions profiles: `[permissions.<id>] filesystem` entries with `read`/`write`/`deny` and globs, selected with `default_permissions`, compiled to Seatbelt `(deny file-read* …)` (`config/src/permissions_toml.rs`, `sandboxing/src/seatbelt.rs:624-661`). Recommendation for the runner workstream: define one profile that extends workspace-write and denies reads of `/Users/radoncic/Desktop/class/cs541/project/`, `~/.codex`, `~/.claude`, `~/.agents`, and `~/.claude.json`. Run workspaces under `/private/tmp/cpph-runs/`. Then **verify with `codex sandbox`** (no model call): try to `cat` a private file and a file in the real `~/.codex`. Until that is verified, separation is by convention only, which the plan says to disclose.
- Claude Code under `bypassPermissions` has no OS sandbox at all. Its own sandbox settings were not evaluated. That is another reason to prefer Codex.

## Verifying activation from the trace

Codex `--json` has **no skill, hook, or "loaded surface" events**. Activation evidence comes from three places:

1. **Rollout** (`codex-home/sessions/**.jsonl`): the injected `<skill><name>…</name><path>…</path>` user fragment for an explicit `$skill` mention, the skills-catalog block (which skills were visible), and `turn_context` (model, effort).
2. **`--json` items:** `command_execution` items that read `…/.agents/skills/<name>/SKILL.md` or playbook and reference files (model-driven activation), and `collab_tool_call` with `tool: "spawn_agent"` (subagent use, whose threads each have a rollout).
3. **Workspace artifacts:** `.planning/` (GSD), `docs/superpowers/` and `.superpowers/` (Superpowers), commit messages.

Per-baseline signals are in each baseline file. Installation alone is never counted as activation. Claude Code adds `system/init.skills|plugins`, `Skill` tool_use blocks, and `hook_started`/`hook_response` events.

## Interactive prompts (all conditions)

- `codex exec` forces `approval_policy = never`: failures go straight back to the model. It rejects `request_user_input` and dynamic tool calls ("request_user_input is not supported in exec mode") and auto-cancels MCP elicitations. A skill that "asks the user" therefore produces plain text, and the turn ends.
- **Proposed shared unattended clause** for the identical task prompt (the runner owns the prompt; this needs coordinator approval): "This is an unattended run. No human will read or answer anything until the run ends. Where a workflow asks for a choice, approval, or confirmation, choose the option you would recommend, state it, and continue. Your final change must be present in the working tree of this checkout when you finish."
- **Optional predeclared resume policy, same for every condition:** if a run ends with a question and no change, resume it once (`codex exec resume <thread_id> "No human is available. Proceed with your recommended option and finish the task."`). The extra turn counts toward cost and time.

## Limits and limitations

- `codex exec` has **no max-turns or timeout flag**. The runner enforces the wall-clock limit by killing the process, and the token limit by watching the rollouts. Claude Code has `--max-turns` (main loop only) and `--max-budget-usd` (counts subagents).
- Subagent model and effort: Claude Code can force them. Codex can only set defaults, so deviations are measured, not prevented.
- Skills-catalog truncation (Codex, about 2% of context) may hide some pstack and GSD leaf skills from the catalog.
- Hooks are invisible in Codex `--json`. GSD's only Codex hook is deliberately left untrusted.
- Cost figures are estimates at list prices. Subscription billing makes them notional.
- pstack on Codex is a port. See `pstack.md`.
