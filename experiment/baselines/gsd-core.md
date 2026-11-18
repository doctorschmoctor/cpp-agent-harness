# Baseline: GSD Core

| Field | Value |
|---|---|
| Repository | https://github.com/open-gsd/gsd-core (default branch `next`) |
| Pinned ref | tag `v1.21.0` (latest release at inventory time; `next` was 39 commits ahead) |
| Pinned SHA | `357508df233ccca0dcf4332b385d6bee9b113da9` (2026-11-13) |
| Install artifact | npm `@opengsd/gsd-core@1.21.0`, `gitHead` = `357508df…` (from registry metadata), `dist.integrity` = `sha512-qccKXCfMny+UMYO7rDZWz83oy6JWd1D3QR/2WUbcjd7N0WZBhr9/+hsXQ5nVaf423W/GSspMjSqT+ZsQNeCLUQ==`, tarball sha256 `e1bfe32b2da10861cc8829bcce62b323ca87248707fb5547fd396b19ff49893a`, cached at `../baseline-cache/npm/gsd-core-1.21.0.tgz` |
| License | MIT |
| Dependencies | **Node.js ≥ 24** (`engines.node`). The installer, the `gsd-tools` runtime CLI that every workflow calls, and every hook are Node scripts. Installed here: node **v26.13.1** and npm **11.20.0** (Homebrew), added by the coordinator during this inventory. The npm `dependencies` (`ws`, `@anthropic-ai/claude-agent-sdk`) are not needed: a static scan of the installed tree found only Node built-in `require`s, and the SDK belongs to an optional orchestration backend. |
| Intended hosts | Claude Code, Codex, OpenCode, Kilo, Kimi, Copilot, Cursor, Windsurf, Antigravity, and more, all through one installer (`npx @opengsd/gsd-core --<runtime> --global/--local`). There is also a native Claude Code plugin manifest. |
| Verdict, Codex (preferred host) | **compatible-with-adaptation** |
| Verdict, Claude Code (fallback) | **compatible-with-adaptation** |

## What it is

GSD is a spec-driven, phase-based project framework. It has 72 skills (`gsd-*`) and 35 subagent roles. Codex gets 64 generated role `.toml` files. It also has the `gsd-tools` CLI and guard hooks. The lifecycle runs onboard or new-project → discuss → plan → execute (in parallel worktrees) → verify → ship. State lives in `.planning/` in the project. GSD commits atomically to Git. For small ad-hoc work there is `gsd-quick`, but it errors with "Quick mode requires an active project with ROADMAP.md" unless a project exists (`workflows/quick.md:185`).

## Chosen entry point (frozen before runs)

`gsd-new-project --auto <identical task prompt>`. On Codex the prompt prefix is `$gsd-new-project --auto `; on Claude Code it is `/gsd-new-project --auto `.

Why: `--auto` is GSD's documented non-interactive mode. COMMANDS.md says "Auto-extract from document, skip interactive questions", and pasted text counts as the idea document. It auto-approves requirements and roadmap and then auto-advances `discuss-phase 1 --auto` → `plan-phase --auto` → `execute-phase` → `transition` → the next phase, until the milestone ends (`workflows/new-project.md:1145-1151`, `plan-phase/steps/auto-advance-check.md`, `transition.md:492-504`). That is the only documented path that takes a bare repository to executed code in a single headless invocation.

Rejected alternatives:

- `gsd-quick`: needs an existing ROADMAP.md, which would mean seeding hand-made `.planning/` state.
- `gsd-onboard`: the documented brownfield route, but interactive and multi-step.
- `gsd-autonomous`: needs an existing project.
- `gsd-fast`: for trivial edits only, with no planning or verification, so it is not GSD's workflow.

Known mismatch, recorded and not adapted away: `--auto` "assume[s] greenfield" and skips the brownfield codebase-mapping offer. The planner and executor still read the code. The research step is "Always yes", and the default granularity is "Coarse (Recommended): 3-5 phases". For a single performance task, expect large token use and long wall-clock time. The common wall-clock, turn, and token limits apply unchanged. A run that times out is scored as a failure.

## Install procedure for the experiment

`install.py --condition gsd-core` verifies the tarball's sha512 and its `gitHead`, unpacks it into `<run>/upstream/gsd-core/`, and runs the official installer with a sandboxed HOME, stdin closed, and nothing from the user's environment except `PATH`:

| Host | Command (env: `HOME=<run>/home`, `TMPDIR=<run>/tmp`, plus the config dir variable) |
|---|---|
| Codex | `node <run>/upstream/gsd-core/package/bin/install.js --codex --global --config-dir <run>/codex-home --no-legacy-cleanup` with `CODEX_HOME=<run>/codex-home` |
| Claude Code | `node <run>/upstream/gsd-core/package/bin/install.js --claude --global --config-dir <run>/claude-config --no-legacy-cleanup` with `CLAUDE_CONFIG_DIR=<run>/claude-config` |

**Installer audit (static read before running).** `bin/install.js` (756 KB) imports only `fs`, `os`, `path`, `crypto`, and `readline`. It has no `http`/`https`/`child_process` and fetches nothing. With stdin not a TTY and runtime and scope flags given, it asks nothing: `promptLocation` defaults to global, `handleStatusline` and `handleUpdateBanner` skip in non-interactive mode. It reads but never writes shell rc files. It cleans up legacy `~/.agents/AGENTS.md`, and its legacy `get-shit-done-cc` scan is scoped to HOME, which is why HOME is sandboxed and `--no-legacy-cleanup` is passed.

**Trial installs run during this inventory (no model calls), in scratch directories:**

- **Claude Code:** exit 0. It wrote 997 files (19 MB) into the config dir: `skills/` (72 `gsd-*` skills), `agents/` (35 `gsd-*.md`), `gsd-core/` (workflows, references, templates, `bin/gsd-tools.cjs` with 271 prebuilt `bin/lib/*.cjs` modules), `hooks/`, and `settings.json` registering 19 hooks (SessionStart 3, PreToolUse 8, PostToolUse 4, SubagentStop, Stop, PreCompact, FileChanged), a statusline, and `permissions.allow` for `.planning/*` and `STATE.md`. Nothing was written to HOME. The installer **bakes absolute config-dir paths** into skills and settings, so it must run per run root. A tree cannot be copied between run roots.
- **Codex:** exit 0. It wrote 947 files into CODEX_HOME: `config.toml` (`[features] hooks = true`, `[agents] max_depth = 1`), `agents/` (64 role `.toml` files plus `.md` bodies), `gsd-core/`, `hooks/`, and `hooks.json` (SessionStart → `gsd-check-update.js` only). **It also wrote outside CODEX_HOME, under HOME**: `$HOME/.agents/skills/gsd-*/SKILL.md` (72 skills, the Codex user skill root) and `$HOME/.gsd/defaults.json` plus `defaults-provenance.json` (`runtime: "codex"`, `resolve_model_ids: "omit"`). A per-run HOME is therefore required. Without one, GSD would install into the user's real `~/.agents/skills`, which other conditions would also see.

Installer time and output are recorded as setup (`<run>/gsd-install.log`), separately from agent time.

## Configuration

- No pre-seeded `.planning/config.json`. The `--auto` path writes it, with YOLO mode implicit.
- `--auto` still asks config questions (granularity, parallel execution, committing planning docs, research, plan check, verifier, drift guard, model profile) through `AskUserQuestion` (`new-project/steps/auto-mode-config.md`). Codex has no `AskUserQuestion`, and `codex exec` rejects `request_user_input`. GSD's documented fallback for non-Claude runtimes is `TEXT_MODE`, which turns these into numbered plain-text lists. **pilot-verify** whether the Codex install enables `workflow.text_mode` by default. Either way, under the unattended clause the agent picks the option marked "(Recommended)".
- GSD's model profiles pick per-role models (`quality`/`balanced`/`budget`/`adaptive`/`inherit`). HOST.md's host-wide model pin makes every agent run `gpt-6.1-terra` (Codex) or the pinned Claude model regardless. This is a recorded adaptation. On Codex the installer set `resolve_model_ids: "omit"`. None of the 64 generated role `.toml` files sets `model` or `model_reasoning_effort` (checked in the trial install), so the roles inherit the session model. 13 roles set `model_verbosity = "low"`, which is GSD's normal configuration.
- Hook trust on Codex: GSD's only Codex hook is the SessionStart update check, which runs `npm view` over the network. It is left **untrusted**, so the runner does not pass `--dangerously-bypass-hook-trust` and the hook does not run. It is advisory only; GSD's guard hooks are not installed on Codex at all.
- Claude Code: all 19 hooks run (they are part of GSD's normal tooling). The SessionStart update check spawns a detached `npm view @opengsd/gsd-core` worker, which is network. Under the experiment's network policy it either fails silently or makes one registry query. It does not affect the agent.

## Interactive prompts and their resolution

| Point | Resolution |
|---|---|
| Installer prompts | None in non-interactive mode with explicit flags (verified in the trial installs). |
| `--auto` config questions (AskUserQuestion or text lists) | The unattended clause: choose "(Recommended)". On Claude Code, HOST.md removes `AskUserQuestion` from the tool list for every condition, so GSD falls back to text questions, which the agent answers itself. |
| Discuss phase "grey-area" questions | `discuss-phase --auto` auto-selects recommended defaults. |
| Verify-work UAT ("walk through what was built") | Under the auto chain the verifier agent runs automated checks. Any manual UAT item is left pending and recorded. |
| Ship (PR creation) | There is no remote, so it fails or is skipped. The change stays in the working tree. |

## Activation evidence to look for

- **Codex:** the `$gsd-new-project` skill injection. `command_execution` items running `node .../gsd-core/bin/gsd-tools.cjs query init.new-project --auto` and other `gsd_run` calls. `collab_tool_call` `spawn_agent` items for the gsd-planner, gsd-executor, and other roles. Creation of `.planning/{PROJECT,REQUIREMENTS,ROADMAP,STATE}.md` and `.planning/config.json`. GSD commit messages in `git log`.
- **Claude Code:** `system/init.skills` lists `gsd-*` and `system/init.agents` lists `gsd-*`. `hook_response` events for GSD hooks. `Skill` tool calls chaining `gsd-discuss-phase`, `gsd-plan-phase`, and `gsd-execute-phase`. `Agent` calls with `subagent_type: "gsd-planner"`, `"gsd-executor"`, and so on. The same `.planning/` artifacts.

## Network and subprocess behavior

- `gsd-tools.cjs` runs as `node` subprocesses throughout. Two modules `require("node:https")`; one is `check-latest-version` for update checks.
- The SessionStart update check is network (`npm view`). It runs on Claude Code; on Codex it is untrusted and does not run.
- The research step can use web search or fetch tools if the host exposes them. HOST.md turns web search off for every condition.
- GSD creates Git commits and branches and, during parallel execution, worktrees. On Claude Code these use the harness `isolation: "worktree"` under `.claude/worktrees/`. On Codex, GSD creates and merges its own worktrees ("orchestrator-worktree" isolation). Their location could not be determined statically, so the pilot records it.

## Edit-integrity implications (coordinator decision needed)

GSD's normal artifacts are `.planning/**`, which is committed. A project instruction file is generated too: `AGENTS.md` on Codex, `.claude/CLAUDE.md` on Claude Code. Commits and worktrees appear as well. Recommendation: the runner passes `.planning,.claude` plus the root `AGENTS.md` file as condition state paths for this condition. The evaluator contract currently names directories only, so it must accept one file path, or the scorer must exclude `AGENTS.md` for GSD runs. The coordinator decides.
