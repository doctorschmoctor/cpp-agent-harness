# Baseline: Superpowers

| Field | Value |
|---|---|
| Repository | https://github.com/obra/superpowers |
| Pinned ref | tag `v7.0.2` (latest release; equals `main` at inventory time) |
| Pinned SHA | `22f0b463e7a5e579904dd6211a520321035526f7` (2026-11-03) |
| License | MIT, Copyright (c) 2025 Jesse Vincent |
| Dependencies | `bash` for the Claude Code SessionStart hook. On macOS, `/bin/bash` is 3.2.57; the hook avoids bash-4 features, but this is unverified until the pilot. Optional: `node` for the brainstorming "visual companion" server (`skills/brainstorming/scripts/server.cjs`), which this experiment does not use. |
| Intended hosts | Officially listed: Claude Code (Anthropic's official marketplace `superpowers@claude-plugins-official`, or `obra/superpowers-marketplace`), Codex App and Codex CLI (official Codex marketplace `openai/plugins`), Cursor, Gemini CLI, Copilot CLI, OpenCode, Pi, and others. The repo ships `.claude-plugin/`, `.codex-plugin/`, `.cursor-plugin/`, and more. |
| Verdict, Codex (preferred host) | **compatible-with-adaptation** |
| Verdict, Claude Code (fallback) | **compatible-with-adaptation** |

## What it is and the default workflow

There are 15 skills: `using-superpowers` (bootstrap), `brainstorming`, `writing-plans`, `executing-plans`, `subagent-driven-development` (SDD), `dispatching-parallel-agents`, `test-driven-development`, `systematic-debugging`, `verification-before-completion`, `requesting-code-review`, `receiving-code-review`, `using-git-worktrees`, `finishing-a-development-branch`, `writing-skills`, and `diagnosing-superpowers`. `using-superpowers` requires the agent to invoke any skill that might apply "before any response or action". The default flow is brainstorming (with design approval) → using-git-worktrees → writing-plans → SDD or executing-plans → TDD → code review → finishing-a-development-branch.

How the pack activates differs by host:

- **Claude Code:** the plugin's `hooks/hooks.json` registers a `SessionStart` hook (`hooks/session-start`, bash). The hook reads `skills/using-superpowers/SKILL.md` and injects it as `additionalContext` inside `<EXTREMELY_IMPORTANT>You have superpowers...`. Other skills are loaded through the `Skill` tool.
- **Codex:** `.codex-plugin/plugin.json` declares `"skills": "./skills/"` and `"hooks": {}`, so no bootstrap hook runs. `using-superpowers` is reached through its description ("Use when starting any conversation"), and `references/codex-tools.md` maps tools. SDD needs `features.multi_agent = true`, which is the default in Codex 0.167 (`codex features list`: `multi_agent stable true`).

## Install procedure for the experiment

| Host | Files at `22f0b46` (tree ids) | Destination | Entry |
|---|---|---|---|
| Claude Code | `.claude-plugin/` (2 files, `93640a6…`), `hooks/` (4 files, `fb5e0d9…`), `skills/` (80 files, `fcfa2f8…`), `LICENSE` | `$CLAUDE_CONFIG_DIR/plugins-local/superpowers/` with the same layout, loaded with `--plugin-dir` | The identical task prompt with no prefix. This is the documented activation, through the SessionStart hook. |
| Codex | `skills/` (80 files) | `$HOME/.agents/skills/<skill>/` (Codex user skill root; HOME is per run) | The identical task prompt with no prefix. |

**Codex adaptation: skills-only instead of the plugin.** The official Codex install goes through the `openai/plugins` marketplace, which pins its own copy rather than our SHA, and needs network. The repo's own `.agents/plugins/marketplace.json` could be added as a local marketplace, but `codex plugin add` was not exercised (no Codex runs are authorized yet). The Codex plugin bundles only `skills/` (plus UI metadata) and `"hooks": {}`, so installing `skills/` directly gives the model the same instructions. One known difference: plugin-installed skills may be namespaced (`superpowers:brainstorming`), while skills-only names are bare (`brainstorming`). The skill texts cite the namespaced form. Watch for failed lookups in the pilot.

**Predeclared fallback (Codex only).** If dev-task pilot runs show `using-superpowers` is never loaded, the prefix `$using-superpowers ` is added to the Codex prompt before the freeze. That emulates the bootstrap the Claude Code hook provides. The choice is recorded either way. It is made on activation evidence, not on task outcomes.

## Configuration

- Environment: `SUPERPOWERS_DISABLE_TELEMETRY=1`. This stops the visual companion's logo fetch from primeradiant.com; the README documents the variable. Claude Code also honors `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, which HOST.md sets.
- No other configuration. SDD's model selection ("use the least powerful model that can handle each role") is overridden by the host-wide model pin in HOST.md. That is a recorded adaptation.

## Interactive prompts and their resolution

Superpowers is the most interactive pack. Each blocking point below is resolved by the shared unattended clause in the task prompt (HOST.md), which says no human will answer and that the agent should choose its recommended option and continue. The skills themselves allow for this.

| Skill step | What it asks | Resolution under the unattended clause |
|---|---|---|
| `brainstorming` | Pick an approach, approve the design doc, and answer "why" questions | The skill exempts "doing what they asked once they've opted out of the questions". The clause is that opt-out. |
| `using-git-worktrees` Step 0 | "Would you like me to set up an isolated worktree?" | The agent decides. If it creates one, the default location is `.worktrees/<branch>`, and it first adds `.worktrees` to `.gitignore` and commits that change if the path is not already ignored. |
| `finishing-a-development-branch` | Merge locally / push and open a PR / keep as is, then "Wait for their answer" | The clause plus the deliverable rule ("leave your final change in the working tree of this checkout") point the agent to Option 1, merge locally. If it keeps a worktree branch instead, the checkout is unchanged and the run fails on scoring. Record which option was taken. |
| `diagnosing-superpowers` | Offers to file a GitHub issue | Only on request; not triggered. |

**Optional runner policy (applies to every condition, predeclared):** if a run ends with an unanswered question and no change, the runner may resume the same session up to N times with the fixed text "No human is available. Proceed with your recommended option and finish the task." The extra turns count toward the condition's cost. The coordinator decides N; I recommend N = 1.

## Activation evidence to look for

- **Claude Code:** `system/init.plugins` contains `superpowers` with no `plugin_errors`. With `--include-hook-events`, a `system/hook_response` for `SessionStart` from `hooks/run-hook.cmd session-start` with `exit_code: 0` and output containing "You have superpowers". Then `Skill` tool_use blocks naming Superpowers skills (`brainstorming`, `systematic-debugging`, `test-driven-development`, `writing-plans`, `subagent-driven-development`, `verification-before-completion`). Look also for "Using [skill] to [purpose]" announcements.
- **Codex:** the `using-superpowers` and later skill loads, either as `command_execution` reads of `.agents/skills/<name>/SKILL.md` or as skill injections in the rollout file (HOST.md). Plus `collab_tool_call` items with `spawn_agent` for SDD.
- **File artifacts:** `docs/superpowers/specs/*` (design), `docs/superpowers/plans/*` (plan), `.superpowers/sdd/<plan>/` (SDD ledger with its own `.gitignore`), and `.worktrees/`.

## Network and subprocess behavior

- SessionStart hook (Claude Code only): local bash that reads one file. No network.
- `subagent-driven-development/scripts/{sdd-workspace,sdd-repo,task-brief,review-package}` and `executing-plans/scripts/{task-start,task-done}`: local bash plus git.
- `using-git-worktrees` Step 2 runs project setup (`npm install`, `pip install`, `cargo build`, and so on) only when those manifests exist. The C++ benchmark has none of them.
- Brainstorming visual companion: a local HTTP server, and the logo URL is fetched from primeradiant.com unless telemetry is disabled. It is optional, it is offered interactively, and the experiment disables it.
- Subagents: SDD dispatches an implementer and reviewers for each task, plus a final whole-branch review. They count toward the condition's tokens.

## Edit-integrity implications (coordinator decision needed)

Superpowers' normal artifacts land inside the checkout: `docs/superpowers/**`, `.superpowers/**`, `.worktrees/**`, and possibly a `.gitignore` edit. With the contract's strict allowed-path rule, these would be flagged as unapproved edits even though they are workflow artifacts, not product code. Recommendation: (a) the benchmark base snapshot's `.gitignore` already ignores `.worktrees/` and `worktrees/`, so Superpowers never needs to edit it; (b) the runner passes `.superpowers,.worktrees,docs/superpowers` as condition state directories for this condition. The plan already lets condition state directories differ per condition.
