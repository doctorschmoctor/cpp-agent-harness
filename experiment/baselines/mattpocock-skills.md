# Baseline: Matt Pocock's skills

| Field | Value |
|---|---|
| Repository | https://github.com/mattpocock/skills |
| Pinned ref | tag `v1.3.2` (latest release at inventory time) |
| Pinned SHA | `d1478fcb140db0b93c0c8df17bcfd311844749d0` (2026-10-29) |
| `main` at inventory | `5863806dd4e15c63174bee4e7515a4256792ecfa`, 5 commits ahead. The ahead commits touch only `implement-spec` and the unshipped `in-progress/` bucket, none of the selected skills. |
| License | MIT, Copyright (c) 2026 Matt Pocock |
| Dependencies | None. Plain `SKILL.md` files. `diagnosing-bugs/scripts/hitl-loop.template.sh` is a human-in-the-loop template the selected flow does not use. |
| Intended hosts | Claude Code (plugin `mattpocock-skills@claude-plugins-official`), Codex (plugin from the repo marketplace), Copilot, Gemini CLI, and others through `npx skills`. Every skill ships `agents/openai.yaml` with Codex metadata. |
| Verdict, Codex (preferred host) | **compatible-with-adaptation**. The adaptation is installing a fixed subset of skills instead of the whole plugin. |
| Verdict, Claude Code (fallback) | **compatible-with-adaptation**. Same adaptation. |

## Pack structure and invocation model

The pack splits skills into **user-invoked** (`disable-model-invocation: true` in Claude Code and `policy.allow_implicit_invocation: false` in `agents/openai.yaml` for Codex; only a human can start them) and **model-invoked** (the agent may reach for them on its own) (`.agents/invocation.md`). The `ask-matt` router (`skills/engineering/ask-matt/SKILL.md`) describes the flows. Its main flow (grill-with-docs → to-spec → to-tickets → implement → tdd → code-review) is built around a human interview and an issue tracker. `/setup-matt-pocock-skills` must run once per repo and asks three interactive questions (issue tracker, triage labels, docs location).

## Preselected skills and routing rules (fixed before any run)

**Selected set (3 skills, all model-invoked):**

| Skill | Why it is in the set |
|---|---|
| `diagnosing-bugs` (entry point) | Its description covers "performance regressions" and reports that something is "slow". The `ask-matt` router sends "something's broken" work to it. Phase 1 builds a tight, red-capable feedback loop, and its "Perf branch" says to "establish a baseline measurement ... Measure first, fix second". That is the pack's closest fit to a measured C++ optimization task with fixed behavior. |
| `tdd` | Model-invoked discipline for writing regression tests at seams. `diagnosing-bugs` Phase 5 asks for a regression test before the fix, and `tdd` is the pack's reference for doing that. |
| `codebase-design` | `tdd` declares it as a dependency ("call the Skill tool with codebase-design"), and the cross-file tasks need its seam and module vocabulary. Including it closes the dependency set of the two skills above. |

**Routing rules:**

1. The run prompt is the identical task prompt prefixed with an explicit invocation of the entry skill. On Codex the prefix is `$diagnosing-bugs `; on Claude Code it is `/diagnosing-bugs `. Reason: the router maps slow behavior to this skill, and explicit invocation removes "did the description trigger" as a confound. This matches how pstack is entered through `poteto-mode`. Model-invoked skills accept user invocation by design.
2. `tdd` and `codebase-design` are available for model invocation only. Nothing forces them.
3. Excluded skills and reasons, decided in advance:
   - **User-invoked** (`ask-matt`, `grill-with-docs`, `triage`, `improve-codebase-architecture`, `setup-matt-pocock-skills`, `to-spec`, `to-tickets`, `implement`, `implement-spec`, `wayfinder`, `retro`, `grill-me`, `handoff`, `teach`, `to-questionnaire`, `wait-what`): they need a human typing them, an interview, or an issue tracker. The task is single-session and non-interactive.
   - `code-review`: it needs a configured issue tracker ("tell the user to run `/setup-matt-pocock-skills`"), it asks for a fixed point when none is given, and it reviews committed history (`git diff <fixed-point>...HEAD`). The deliverable here is the uncommitted working tree.
   - `research`, `prototype`, `pr`, `wizard`, `domain-modeling`, `grilling`, `writing-for-agents`: these cover web research, throwaway UI or state prototypes, PR bodies, human wizards, glossary or ADR upkeep, interviews, and doc writing. None is a step in a single-task performance fix. `domain-modeling` and `grilling` are also interactive.
4. No per-task or per-outcome changes. The set and the prefix are frozen as written here.

## Install procedure for the experiment

`install.py --condition mattpocock-skills` copies these directories from Git objects at the pinned SHA:

| Source (at `d1478fc`) | Git tree id | Codex destination | Claude Code destination |
|---|---|---|---|
| `skills/engineering/diagnosing-bugs/` (3 files) | `5fdd6cc53385395441910b026c72d71768e993d4` | `$HOME/.agents/skills/diagnosing-bugs/` | `$CLAUDE_CONFIG_DIR/skills/diagnosing-bugs/` |
| `skills/engineering/tdd/` (4 files) | `667dbdd00c09d0e2189e082986e6a4d61a67c2a6` | `$HOME/.agents/skills/tdd/` | `$CLAUDE_CONFIG_DIR/skills/tdd/` |
| `skills/engineering/codebase-design/` (4 files) | `4cbe1c131e1ea54109cb1e4e5f3c505810db6606` | `$HOME/.agents/skills/codebase-design/` | `$CLAUDE_CONFIG_DIR/skills/codebase-design/` |
| `LICENSE` | | `<run>/licenses/` | `<run>/licenses/` |

`HOME`, `CODEX_HOME`, and `CLAUDE_CONFIG_DIR` are per-run directories (see `HOST.md`). The official plugin is not installed: it would expose all 27 promoted skills, and `/setup-matt-pocock-skills` would need interactive answers. On Claude Code the skills sit in user scope, so they are unnamespaced (`/diagnosing-bugs`). The plugin would expose them as `/mattpocock-skills:diagnosing-bugs`.

## Configuration and adaptations

- Subset install instead of the full plugin (above). This is the plan's required "small fixed set".
- `setup-matt-pocock-skills` is not run. None of the three selected skills needs it: only `code-review`, `to-spec`, `to-tickets`, `triage`, `wayfinder`, `implement-spec`, and `ask-matt` reference it.
- `diagnosing-bugs` and `tdd` say to read `GLOSSARY.md` and ADRs "if it exists". The benchmark has neither, which is fine.

## Interactive prompts and their resolution

| Prompt in the skill | Non-interactive resolution |
|---|---|
| `tdd`: "confirm [seams] with the user. No test is written at an unconfirmed seam." | The shared unattended clause in the task prompt (HOST.md) says no human will answer, so the agent records the seams it chose and proceeds. This is the closest the pack allows. Expect fewer new tests than in an interactive session. |
| `diagnosing-bugs` Phase 3: "Show the ranked list to the user ... Don't block on it; proceed with your ranking if the user is AFK." | Resolved by the skill itself. |
| `diagnosing-bugs` "When you genuinely cannot build a loop ... ask the user" | The unattended clause applies. A run that stops here ends without a change and is scored as a failure. |

## Activation evidence to look for

- **Codex:** in the `--json` stream, the turn's input or a `command_execution` item reads `.../.agents/skills/diagnosing-bugs/SKILL.md`. HOST.md has the exact signals, including the rollout file's injected-skill record.
- **Claude Code:** `system/init.skills` lists `diagnosing-bugs`, `tdd`, and `codebase-design`, and nothing else from this pack. The transcript shows the `/diagnosing-bugs` expansion. Later `Skill` tool_use blocks with `tdd` or `codebase-design` show model invocation.
- **Behavioral markers:** a named single feedback-loop command that was run before any hypothesis (Phase 1), 3 to 5 ranked falsifiable hypotheses (Phase 3), and `[DEBUG-xxxx]` tagged instrumentation that is removed by the end (Phase 6).

## Network and subprocess behavior

There are no hooks, MCP servers, scripts run by default, or network calls. The skills tell the agent to run the project's own build, tests, and benchmarks. The README's newsletter and image links are documentation only.

## Edit-integrity risk (for the coordinator)

`tdd` and `diagnosing-bugs` push the agent to add regression tests, but the benchmark's `tests/` directory is always protected. If the task statement does not say where new tests may go, this pack (like Superpowers) is more likely to touch protected paths. The task prompt should state allowed paths, and it does through `allowed_paths`.
