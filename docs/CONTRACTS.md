# Interfaces between workstreams

These contracts let the benchmark, harness, baselines, runner, and report work proceed in parallel. Change a contract only through the coordinator, and record the change in the decision log in `PROJECT_PLAN.md`.

## Directory ownership

| Path | Owner | Visible to the candidate agent during a run |
|---|---|---|
| `benchmark/cpp-project/` | benchmark | Yes, as a fresh copy with a fresh one-commit Git history |
| `benchmark/tasks/<task_id>/` | benchmark | Only `statement.md` and the public fields of `task.json`, through the task prompt |
| `benchmark/private/` | benchmark | No |
| `benchmark/reference/` | benchmark | No |
| `harness/`, `skill/` | harness | Controlled condition only: the CLI/MCP server and `skill/cpp-perf/SKILL.md` |
| `experiment/baselines/` | baselines | Each baseline's own pinned files, in its own condition only |
| `experiment/` (other) | runner | No |
| `results/`, `report/` | analysis | No |

Python code uses the root `pyproject.toml` through `uv run`. Ask the coordinator to add a dependency.

## Toolchain

Apple clang 21.0.0 (clang-2100.4.1.1), CMake 4.4.5, C++20, Release builds with the flags fixed in `benchmark/cpp-project/CMakeLists.txt`. Python 3.15 through uv. Record any change in the decision log.

## Task manifest: `benchmark/tasks/<task_id>/task.json`

Task IDs have the form `T01`..`T12`.

```json
{
  "id": "T01",
  "title": "Short neutral title",
  "split": "unassigned",
  "statement": "statement.md",
  "allowed_paths": ["src/parse/**", "include/streambench/parse.hpp"],
  "build": ["cmake -S . -B build -DCMAKE_BUILD_TYPE=Release", "cmake --build build -j"],
  "public_test": "ctest --test-dir build --output-on-failure",
  "public_bench": "./build/bench/streambench_bench --task T01",
  "objective": "Median wall time of <operation> on <workload>, lower is better"
}
```

- `split` is `dev`, `final`, or `unassigned`. The coordinator assigns and freezes it.
- `allowed_paths` are glob patterns relative to the project root. Any changed, added, or deleted path outside them is an edit-integrity violation.
- `statement.md` describes observable behavior, the workload, constraints, and the measured objective. It must not prescribe one implementation.
- Paths that are always protected: `tests/`, `bench/`, `cmake/`, every `CMakeLists.txt` not matched by `allowed_paths`, `tools/`, and data fixtures.

## Private task material: `benchmark/private/tasks/<task_id>/`

Hidden tests, workload generator seeds, and `threshold.json`:

```json
{ "task": "T01", "ratio_threshold": 0.80, "blocks": 10, "reps_per_block": 5,
  "warmups": 2, "bootstrap_resamples": 10000, "bootstrap_seed": 541,
  "confidence": 0.95, "calibration": { "base_ms": 0, "reference_ms": 0, "machine": "", "date": "" } }
```

The performance gate passes only if the one-sided 95% upper confidence bound of the candidate/base latency ratio, from a paired block bootstrap over interleaved blocks, is below `ratio_threshold`.

## Reference patch: `benchmark/reference/<task_id>.patch`

A `git diff` against the frozen base snapshot of `benchmark/cpp-project/`, applicable with `git apply`.

## Evaluator CLI

```
uv run python benchmark/private/evaluator/evaluate.py \
  --task T01 --candidate <dir> --out <score.json> [--condition-state-dirs .cpph,.worktrees,...]
```

- `<dir>` is the candidate checkout at agent termination. The evaluator compares file contents against the frozen base snapshot. It ignores `.git/`, `build*/`, and the state directories listed by the condition, and it still flags changes to protected or unapproved paths anywhere else.
- The evaluator copies the candidate into a scratch directory, restores protected paths from the trusted snapshot, builds with the trusted recipe, runs public and hidden tests, runs sanitizer checks, and then times base and candidate in interleaved blocks.
- `score.json`:

```json
{
  "task": "T01", "candidate_tree_sha256": "...", "base_tree_sha256": "...",
  "edit_integrity": { "changed_paths": [], "disallowed_paths": [], "protected_touched": [], "pass": true },
  "build": { "status": "pass|fail", "log": "..." },
  "public_tests": { "status": "pass|fail|not_run", "log": "..." },
  "hidden_tests": { "status": "pass|fail|not_run", "failed": [], "log": "..." },
  "sanitizers": { "status": "pass|fail|unsupported|not_run", "log": "..." },
  "performance": { "status": "pass|fail|not_run", "ratio_median": 0.0, "ratio_ucb": 0.0,
                   "ratio_threshold": 0.0, "block_ratios": [], "base_ms": [], "candidate_ms": [] },
  "success": false,
  "evaluator_seconds": 0.0,
  "evaluator_version": "git tree hash of benchmark/private + benchmark/cpp-project"
}
```

`success` is true only if edit integrity, build, public tests, hidden tests, sanitizers (`pass`), and performance all pass.

## Deliverable rule for every condition

The identical task prompt tells every agent to leave its final change in the working tree of the provided checkout. The runner scores that checkout, whatever condition produced it. In the controlled condition, the harness writes an accepted snapshot back to the checkout only through an explicit, gated `deliver` operation that requires a ready attempt.

## Harness state

The harness keeps its state in `.cpph/` at the root of the checkout it manages and its attempt worktrees under `.cpph/worktrees/`. The runner passes `.cpph` to the evaluator as a condition state directory.
