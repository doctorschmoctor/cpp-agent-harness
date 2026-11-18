# Baseline: pstack

pstack has two candidate sources. Both are pinned. Which one is used depends on the host.

| Field | Official (cursor/plugins) | Port (bemoat/pstack) |
|---|---|---|
| Repository | https://github.com/cursor/plugins, subpath `pstack/` (Cursor) and `harness/pstack/claude-code/` (generated Claude Code tree) | https://github.com/bemoat/pstack (README and manifests name it `michael-denyer/pstack-claude`) |
| Pinned SHA | `93b916d4a1e806507e22f4716b352fa91f2b227e` (`main`, 2026-11-17). The last commit touching pstack is `2f87c854fe3e2fcda44ca86b46ede35aad3c46b7` (2026-11-16). The repo has no tags. | `dc8e617f179cf0bdc68b61e672f33e9eb64c20cf` (`main`, 2026-10-04). The repo has no tags. |
| Version | plugin `0.15.43` | port `0.9.67`, synced to upstream `e43c7ee` = pstack **v0.15.9**, plus declared "policy forks" (`tools/forks.json`) |
| License | MIT, Copyright (c) 2026 Lauren Tan | MIT for the port, plus upstream MIT notices (`LICENSE-cursor-team-kit`, `NOTICE*.md`) |
| Hosts | Cursor (native); **Claude Code** through `/plugin marketplace add cursor/plugins` + `/plugin install pstack@cursor-plugins`. That marketplace entry points at the generated tree `harness/pstack/claude-code`, which ships an adapter doc for `claude -p`. **No Codex path.** | Claude Code, **Codex** (native plugin with a SessionStart routing hook, or a skills-only install), Pi, and others (skills only) |
| Verdict, Codex (preferred host) | **unavailable**. The pinned official repo has no Codex tree, manifest, or instructions. | **compatible-with-adaptation, as a port comparison.** The result must be labeled "pstack (bemoat port 0.9.67 of upstream v0.15.9)", not "pstack". |
| Verdict, Claude Code (fallback) | **compatible-with-adaptation** (officially supported; adaptations below) | not needed |

The plan says to compare against the original where possible and against a pinned, labeled port otherwise. On Claude Code the official tree is used. On Codex only the port exists, so a Codex experiment compares against the port. The port is 34 upstream patch versions behind (v0.15.9 against v0.15.43). It also carries 45 declared fork files (`tools/forks.json`). Several sit on the perf path: `poteto-mode/SKILL.md`, `opening-a-pr.md`, `principle-prove-it-works`, `principle-attack-the-premise`, `principle-test-behavior-not-implementation`, and `tdd`. The Perf issue playbook itself is not forked. The comparison is therefore not against current upstream pstack.

## What pstack is

pstack is a skill pack (58 skills in the official tree: `poteto-mode`, 24 `principle-*` skills, and situational skills such as `architect`, `arena`, `swarm`, `interrogate`, `benchmark-checklist`, `how`, and `why`) plus two subagent definitions (`poteto-agent`, `comment-sicko`). Its entry point is `poteto-mode`. It matches the task to one of 22 playbooks, copies the playbook steps into a todo list, and routes to other skills as steps fire. For this benchmark the relevant playbook is **Perf issue** (`playbooks/perf-issue.md`): capture a baseline, vet each number with `benchmark-checklist`, try the "performance mantras" in order, delegate the implementation to a subagent, review the diff, capture a post-fix trace, and then run **Opening a PR**. **Hillclimb** is the alternative for sustained metric work.

## Entry point and configuration

| Host | Source files | Destination | Entry |
|---|---|---|---|
| Claude Code | `harness/pstack/claude-code/` at `93b916d` (537 files, tree `9f63e68efd0e0de310d8164d7d43b00c549a839f`) | `$CLAUDE_CONFIG_DIR/plugins-local/pstack/`, loaded with `--plugin-dir` | Prompt prefix `/pstack:poteto-mode `. In the official tree every pstack skill except `setup-pstack` has `disable-model-invocation: true`, so a slash command typed by the user is the only documented way in. Claude Code docs say `-p` expands a leading `/skill` and that `disable-model-invocation` blocks only model invocation. |
| Codex (port) | `plugins/pstack/skills/` at `dc8e617` (57 skills, 157 files, tree `2a887371e535cbbb04397005ec7d5bb5cd4ad41e`) | `$HOME/.agents/skills/<skill>/` (the port's documented "skills-only Codex installation") | Prompt prefix `$poteto-mode `. The port's `docs/reference.md` says skills-only installs lack the routing hook and that you should "request `poteto-mode` explicitly". |

Model configuration: `setup-pstack` (interactive) writes `~/.claude/rules/pstack-models.md` in the official tree. The experiment does not run it, so pstack uses its built-in defaults. Those defaults ask for Opus 5.5 xhigh subagents, Fable 5.2 or Gemini review panels, and `-fast` slugs. HOST.md pins one model for every agent on the host, which overrides these per-role models. This is a recorded adaptation. Without it the "same model" rule breaks.

## Adaptations (all recorded, none edit upstream files)

1. **Explicit entry.** The prompt starts with `/pstack:poteto-mode` (Claude Code) or `$poteto-mode` (Codex port). The poteto-mode docs present this as the normal usage ("use `/poteto-mode` at the start of a task").
2. **Subagent model pinned to the session model** (see HOST.md). pstack's multi-vendor panels (Fable, Gemini) collapse to the one subject model. The adapter already maps non-Claude seats to the session model on Claude Code, and the experiment extends that to every seat.
3. **Cursor-only and network steps.** Opening a PR (`gh pr create`), `/deslop` and `control-cli` from `cursor-team-kit` (not installed), Bugbot, and cloud agents. The official Claude Code adapter (`docs/harness/claude-code.md`) says: write `Skipped in Claude Code: <step>. <reason>.` and continue. The run workspace has no Git remote, so a PR step fails or is skipped. In both cases the change stays in the working tree, which is what gets scored.
4. **No `~/.claude/rules/pstack-models.md`.** Defaults apply, and the model pin overrides them.

## Interactive prompts and their resolution

- `poteto-mode` Autonomy section: "Just do it ... Always pause for irreversible writes". Nothing in the task is irreversible.
- `worker.md` (subagents): "Never call a tool that shows a person a question. Make any choice you can undo, then say what you chose and why."
- Claude Code adapter: "`AskQuestion` → `AskUserQuestion`. In `-p` mode it is absent, so ask in plain text." The shared unattended clause (HOST.md) tells the agent nobody will answer. pstack is the least interactive of the three packs.

## Activation evidence to look for

- **Claude Code:** `system/init.plugins` contains `pstack` with no `plugin_errors`. `system/init.slash_commands` contains `pstack:poteto-mode`. The transcript shows the expanded `poteto-mode` skill body for the first user turn. Then `Read` calls on `.../skills/poteto-mode/playbooks/perf-issue.md`, the adapter `docs/harness/claude-code.md`, and `principle-*`/`benchmark-checklist` leaf skills. `Agent` tool calls with `subagent_type: "pstack:poteto-agent"` whose prompt starts with `Read <path>/worker.md before anything else.` And a reply that names the principles it applied.
- **Codex (port):** the injected `poteto-mode` skill for the `$poteto-mode` mention (rollout file). `command_execution` items that read `playbooks/perf-issue.md`, `references/codex-tools.md`, and leaf skills. `collab_tool_call` items with `tool: "spawn_agent"` for delegated work.
- **Not proof:** the skill being installed, or the word "poteto" appearing in output.

## Network and subprocess behavior

- **Official tree:** no hooks, no MCP servers, no scripts run by the Perf issue path. `poteto-mode/scripts/` (`watch-pr`, which runs `bun install` through `bootstrap.ts`) belongs to the Babysit playbook only. The Opening a PR step would call `gh`, which needs network and a remote. Subagents spawn through the host's `Agent` tool, and their usage counts toward the condition.
- **Port on Codex:** the plugin form adds a `SessionStart` hook (`hooks/session-start.sh codex`) that injects a routing instruction. The skills-only install used here omits it, as the port documents. There are no MCP servers.

## Not used

`pstack/automations/benny` (Cursor Automations only) and `cursor-team-kit` (a separate plugin).
