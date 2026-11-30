# cpph: what is enforced and how to run it

`cpph` is the deterministic part of the controlled condition. The agent-facing workflow is in `skill/cpp-perf/SKILL.md`. That skill is advisory. This file lists which rules the code enforces and which ones only the skill suggests.

## Run

| What | Command |
|---|---|
| CLI from this repo | `uv run python -P -m cpph ...` with `PYTHONPATH=harness`, or `harness/bin/cpph ...` |
| CLI from anywhere (e.g. an agent workspace outside this repo) | `/abs/path/to/cpp-agent-harness/harness/bin/cpph ...`, or put `harness/bin` on `PATH` |
| MCP server (stdio) | `harness/bin/cpph --root /abs/checkout mcp` |
| Tests | `uv run pytest harness/tests` |
| End-to-end demo | `harness/demo/e2e_demo.sh [WORKDIR]` |

`harness/bin/cpph` uses this repo's `.venv` Python and falls back to `uv run --frozen`. It runs Python with `-P`, so files in the agent's working directory cannot shadow modules. The managed checkout is found from `--root`, `$CPPH_ROOT`, or the nearest ancestor directory that contains `.cpph/state.json`. Inside an attempt directory, that ancestor is the checkout.

Register the MCP server. Pass `--root`, because hosts may start servers from another directory.

- Claude Code: `claude mcp add cpph -- /abs/cpp-agent-harness/harness/bin/cpph --root /abs/checkout mcp`
- Codex CLI: `codex mcp add cpph -- /abs/cpp-agent-harness/harness/bin/cpph --root /abs/checkout mcp`, or in `config.toml`:

  ```toml
  [mcp_servers.cpph]
  command = "/abs/cpp-agent-harness/harness/bin/cpph"
  args = ["--root", "/abs/checkout", "mcp"]
  ```

The MCP tools call the same `Harness`/`Context` methods as the CLI. No rule lives in the adapter. The server uses `mcp` 2.3 (`mcp.server.mcpserver.MCPServer`) and runs on Python 3.15.

### Sandboxes

The CLI writes only inside `<checkout>/.cpph/` and uses no network. It runs `git` read-only against the checkout's repository: `rev-parse`, and `show` for diffs. An attempt is a separate `git clone --shared` inside `.cpph/worktrees/<id>`, not a `git worktree`, so creating one never writes to the checkout's `.git`. This matters because Codex's workspace-write sandbox makes the top-level `.git` read-only. The demo passes under `codex sandbox -P :workspace` (codex-cli 0.167.0). The only best-effort write is the `/.cpph/` line that `init` adds to `.git/info/exclude`. When the sandbox refuses it, `init` reports `git_info_exclude: false` and `git status` shows `?? .cpph/`. That does not matter, because the evaluator is told to ignore `.cpph`.

## State

All state lives in `<checkout>/.cpph/`:

- `config.json`: the allowlist, snapshot excludes, and limits. It is frozen at `init`, and its sha256 is checked on every operation.
- `state.json`: the goal, its version, and the attempts with their evidence, reviews, and history.
- `audit.jsonl`: append-only and hash-chained. `cpph audit tail` verifies the chain.
- `runs.jsonl` and `runs/<run_id>.log`: one record and log per subprocess.
- `attempts/<id>/base_manifest.json`
- `worktrees/<id>/`: the attempt checkouts.
- `context-build/`: the harness's own CMake configure output.

## Attempt state machine

```
            verify                 review_approved
  OPEN ───────────────▶ VERIFIED ───────────────────▶ READY ──deliver──▶ DELIVERED
   ▲  ◀──invalidate────────┘  ◀──review_revoked─────────┘
   │  ◀──invalidate───────────────────────────────────────┘
   └─ fail (from OPEN, VERIFIED, READY) ──▶ FAILED
```

`DELIVERED` and `FAILED` are terminal. Any (state, event) pair outside `model.TRANSITIONS` raises `illegal_transition`. Before every operation, `_reconcile` recomputes the attempt's snapshot and readiness and moves the state only through legal edges:

- `verify`: every required check's latest run on the current snapshot (same goal version, same config) passed. Those runs happened in declared order. At least one path changed. No changed path is outside `scope`.
  Once the attempt has run `cpph profile`, `verify` also needs a profile of the tracked command on the current snapshot whose stop rule is reached (`profile.py`). The thresholds and whether this is enforced are set by the optional `profile_stop` config key (`stop_gain_pct`, default 10; `min_target_pct`, default 5; `enforce`, default true). With `enforce: false` the stop state is still reported but does not block. `cpph status` summarizes it in `active_attempt.profile.line`.
- `review_approved`: `verify` holds, and the latest review of the current snapshot approves it.
- `invalidate`: the evidence no longer holds. The audited reason is `snapshot_changed`, `goal_amended`, or `required_check_failed`.
- `review_revoked`: a later rejecting review of the same snapshot.

Reverting to content that was already checked makes that evidence current again. The evidence is keyed by content, not by time.

## Tree hash (snapshot) definition

The snapshot of a directory is every regular file and symlink under it, except paths matched by `snapshot_exclude`. The default excludes are `/.git`, `.git`, `/.cpph`, `/build`, `/build-*`, `/cmake-build-*`, `/.cache`, and `.DS_Store`. A pattern with a leading `/` is anchored at the root. Any other pattern matches a basename at any depth.

- **Tracked, untracked, and git-ignored files are treated identically.** Git's ignore rules are not consulted. A new untracked header, or a git-ignored `*.local` file, changes the hash. Editing `.gitignore` cannot hide a file. Only the harness's exclude list, frozen at init, removes a file from the snapshot.
- Each file contributes `path\0kind\0sha256(content)\n`. Kind `x` is an executable file, `f` is a regular file, and `l` is a symlink, hashed over its target string and never followed. The snapshot hash is the sha256 of these lines, sorted by path bytes.
- Build output is excluded. A check whose run changes the snapshot (for example, by generating files into `src/`) is recorded as failed with `check_mutated_snapshot: true`.

## Enforced in code

| Rule | Where |
|---|---|
| Only allowlisted programs run. There is no shell, and arguments are matched against a deny list (`cmake -E`/`-P`). `valgrind` and `heaptrack` are wrapper entries: the program they run must itself be allowlisted, so in practice it is a binary under `build*/`. Relative program paths must resolve inside the working directory, and absolute paths are refused. This covers checks, `exec`, and the context tools. | `commands.check_allowed` |
| Every run records argv, resolved executable, cwd, start and end time, duration, exit code, timeout, a log file, and build-relevant environment variables. A timeout kills the whole process group. | `commands.run` |
| The goal is validated against a JSON schema plus semantic rules: unique ids, known criteria, every criterion covered by a required check, every step allowlisted, and relative scope globs. | `model.validate_goal` |
| After evidence exists, `goal set` is refused. `goal amend` needs a reason, logs the old and new goals, and invalidates all evidence. `task_id` never changes. | `goal_set`, `goal_amend` |
| An attempt needs a declared goal. Only one attempt is active at a time. The attempt is created from the recorded HEAD commit and is refused when the checkout's content differs from HEAD. | `attempt_open` |
| Evidence is created only by `check run`, from a process the harness ran itself. It is bound to the snapshot hash before the run, the goal version, and the config hash. | `check_run` |
| Readiness requires required checks passing on the current snapshot, in declared order, with no changes outside scope, at least one change, and an approving review of that snapshot. | `_readiness` |
| A review needs state `verified` or `ready`, a snapshot equal to the current one, and a `cpph diff` already produced for that snapshot. The reviewer kind is `human` or `automated`. | `review_record` |
| `deliver` needs state `ready`, a snapshot argument equal to the ready snapshot, an unmoved checkout HEAD, and a checkout whose content still matches its content at attempt open. It writes and deletes files, then verifies that the checkout hash equals the snapshot. It never commits. | `deliver` |
| Cleanup only applies to terminal attempts. | `attempt_cleanup` |
| Every operation holds a file lock. Rejections are written to the audit log. The audit log is hash-chained. A changed `config.json` is refused. | `service.operation`, `store` |

## Only suggested by the skill (not enforced)

- Gathering context before editing, and reading the code that context results point to.
- Choosing good checks, for example including the task's benchmark or using `--clean-first`. The harness enforces that declared checks pass. It cannot judge whether they are adequate.
- Editing only in the attempt directory. Direct edits to the checkout are not prevented. They are detected: `deliver` refuses with `checkout_modified`.
- Review quality. The harness checks that a diff was produced and a record exists, not that anyone read it. The reviewer's identity is self-declared. An `automated` review is not human approval.
- Not claiming success without evidence. The harness's verdict is not the score. The independent evaluator scores the checkout.

## Limits and known gaps

- **Not a security boundary.** An agent with shell access can edit `.cpph/state.json`, run commands outside `cpph`, or rewrite the audit log. The hash chain detects edits to past audit lines, but a rewrite of the whole chain is not detected. The controls make the workflow auditable. They do not stop a malicious agent.
- Symbol lookup: declarations come from `clang++ -fsyntax-only -Xclang -ast-dump=json -Xclang -ast-dump-filter=<name>`, run per translation unit with the flags from the harness's own `compile_commands.json`. Results record each TU's argv and run id. They are `incomplete` when clang fails on a TU, when the TU cap is hit, or when no compile database exists (in that case a labeled regex heuristic is used instead). Headers that no TU includes are not seen. References are always a word-boundary text match and always marked `incomplete`. `clangd` is installed but not used, because a stateless CLI call cannot keep its index warm.
- `context targets` reports flags from the harness's configure (`configure_args`, Release by default), which can differ from a check's build.
- A check runs in the attempt directory with the agent's inherited environment. Build-relevant variables are recorded, not reset.
- Make's one-second timestamp resolution on macOS can leave a stale binary after fast edits. The skill and the demo use `cmake --build ... --clean-first`. This is not enforced.
