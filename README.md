# cpp-agent-harness

This project tests whether a C++-specific evidence-and-acceptance workflow helps a coding agent make correct, verified performance improvements, and what that costs in time and tokens. The same agent (Codex CLI with `gpt-6.1-terra`) works on C++ performance tasks in five conditions. One condition has no added controls, one uses this project's harness, and three use published skill packs. An independent evaluator then scores every result on correctness, latency, memory, and edit integrity.

`PROJECT_PLAN.md` holds the research plan and, at the bottom, the dated decision log, including every deviation from the plan. `docs/CONTRACTS.md` defines the interfaces between components.

## Status

| Component | State |
|---|---|
| Harness (`cpph` CLI, MCP server, `cpp-perf` skill) | Done. 37 tests pass on macOS and Linux. |
| Baseline inventory and pinned installs | Done. Pins are in `experiment/baselines/pins.json`. |
| Per-run VM infrastructure and golden image | Done. 54 isolation checks pass. |
| C++ benchmark (`streambench`, evaluator) | Done. 9 tasks built: T01 (development, smoke test) and 8 final tasks. Latency thresholds calibrated in scoring VMs (`results/calibration/`); hashes in `benchmark/private/manifest.json`. |
| Experiment runner and token accounting (`experiment/run.py`) | Done. Tested end to end with the fake agent only. Settings and hashes frozen in `experiment/FREEZE.json`. |
| Agent runs (smoke test, final batch) | Not started. Waiting for the owners' go-ahead. |
| Analysis | Not started |
| Paper (`report/`) | Not started |

## Repository layout

```text
PROJECT_PLAN.md          Research plan and decision log
docs/CONTRACTS.md        Interfaces between components
docs/proposal/           Copies of the original proposal documents
harness/                 cpph: goal/attempt/evidence/review state machine, CLI, MCP adapter, tests
skill/cpp-perf/SKILL.md  Agent-facing workflow for the controlled condition
benchmark/cpp-project/   streambench, the C++20 project that agents optimize
benchmark/tasks/         Public task statements and manifests
benchmark/private/       Evaluator, hidden tests, workload generators, thresholds (never shown to agents)
benchmark/reference/     Reference patches that prove each task is feasible
experiment/baselines/    Baseline pins, documentation, cache fetcher, and per-condition installer
experiment/vm/           Golden VM image recipe, per-run VM lifecycle, isolation checks
scripts/bootstrap.sh     One-command setup for a fresh clone
```

## Requirements

- An Apple Silicon Mac. The VMs are arm64 Linux. The benchmark and evaluator target Linux only.
- [OrbStack](https://orbstack.dev) 2.2.5 or later: `brew install --cask orbstack`, then open it once.
- [uv](https://docs.astral.sh/uv/) (the Python 3.15 environment is pinned in `uv.lock`), git, and the GitHub CLI (`gh auth login`) to download the published assets.
- For agent runs only: a ChatGPT login for Codex in `~/.codex/auth.json` (`codex login`). Nothing else needs credentials.

## Setup

```sh
git clone git@github.com:doctorschmoctor/cpp-agent-harness.git
cd cpp-agent-harness
scripts/bootstrap.sh
```

The bootstrap script:

1. Installs the locked Python environment.
2. Downloads two release assets into sibling directories of the clone and verifies their sha256:
   - The pinned baseline cache, to `../baseline-cache/`.
   - The golden VM image, to `../vm-images/`.
3. Imports the golden image into OrbStack.
4. Runs the harness tests.
5. Refreshes the golden machine and runs the isolation checks.

The large files live on the GitHub release [`assets-v1`](https://github.com/doctorschmoctor/cpp-agent-harness/releases/tag/assets-v1) because they exceed Git's file size limits:

| Asset | Size | sha256 | Rebuild from source |
|---|---|---|---|
| `cpph-golden-20261118-700e4a89.tar.zst` | 670 MB | `930ce482…81115c73` | `uv run python experiment/vm/build_golden.py` |
| `baseline-cache-v2.tar.zst` | 47 MB | `4978b342…44953d68` | `uv run python experiment/baselines/fetch_cache.py --from-upstream` |

`scripts/bootstrap.sh --rebuild` builds both from source instead.

- **VM image:** a rebuilt image has the same pinned package versions (Ubuntu apt snapshot `20261117T000000Z`; every version is in `experiment/vm/golden.manifest.json`) but is not byte-identical, so it gets a new sha256.
- **Baseline cache:** a rebuilt cache is identical at the pinned commit SHAs, as long as the upstream repositories still exist.

## Pinned environment

Every agent run and every evaluation runs in a fresh, isolated OrbStack Linux machine cloned from the golden image and deleted afterwards. Details: `experiment/vm/README.md`.

| Component | Version |
|---|---|
| Guest OS | Ubuntu 24.04.5 arm64 |
| Compiler | clang 18.1.3 with libstdc++ 13, C++20 |
| Build | CMake 3.28.3, make 4.3 |
| Memory tools | valgrind 3.22.0 (memcheck, massif), heaptrack 1.5.0 |
| Agent | Codex CLI 0.167.0, Node v26.13.1 |
| Python | 3.15.2 through uv 0.13.7 |
| Model | `gpt-6.1-terra`, reasoning effort `high`, pinned on every command line |

## Components

### Harness (`cpph`)

```sh
uv run pytest harness/tests                 # unit and integration tests
bash harness/demo/e2e_demo.sh               # end-to-end demo on a small CMake fixture
harness/bin/cpph --root <checkout> --help   # CLI
harness/bin/cpph --root <checkout> mcp      # stdio MCP server exposing the same operations
```

`harness/ENFORCEMENT.md` lists what the harness enforces in code and what the skill only suggests.

### Baselines

```sh
uv run python experiment/baselines/install.py --condition <none|pstack|superpowers|mattpocock-skills> \
    --host codex --run-root /private/tmp/cpph-runs/<run_id>
```

This materializes one condition's files at the pinned SHAs into a run root. `experiment/baselines/HOST.md` documents the host, the clean-room isolation, token accounting, and prompt handling. Each baseline has its own file in the same directory.

### VMs

```sh
uv run python experiment/vm/runvm.py refresh-golden   # once at the start of every batch
uv run python experiment/vm/runvm.py verify           # isolation checks in a fresh run VM
uv run python experiment/vm/runvm.py run ...          # one agent run in a fresh VM
uv run python experiment/vm/runvm.py evaluate ...     # one evaluation in a fresh VM
```

### Benchmark

Every score comes from the independent evaluator in a fresh golden-image VM. Run `refresh-golden` once at the start of every batch.

```sh
# Score one candidate checkout in a fresh scoring VM; writes D/score.json
uv run python experiment/vm/runvm.py evaluate --run-dir D --run-id R --task T02 \
    --candidate <checkout> --out D/score.json [--condition-state-paths .cpph]

# Re-check a task's gates: original fails, reference passes, broken/tampered/memory-hungry candidates are rejected
uv run python benchmark/private/validate_task.py T02 --vm [--fp-repeats 10]
# Timing calibration as frozen: timing gates only, every task, serial scoring VMs
uv run python benchmark/private/validate_task.py --all --vm --timing --fp-repeats 10
uv run python scripts/calibration_report.py --write-thresholds

# Generator versions, seeds, workload and file hashes
uv run python benchmark/private/make_manifest.py [--check]
```

Without `--vm`, `validate_task.py` and `benchmark/private/evaluator/evaluate.py` run on the local Linux machine. Use this for development only; it is not the scoring environment. The calibration rule is in `benchmark/private/CALIBRATION.md`, and its data is in `results/calibration/`.

### Experiment

`experiment/PROTOCOL.md` states the runner's predeclared rules. Real agent runs use the owners' Codex login and start only with `--confirmed-by-owner`. Without the flag, the runner prints the schedule and exits.

```sh
uv run python experiment/run.py freeze            # record hashes and final settings in experiment/FREEZE.json
uv run python experiment/run.py check-freeze      # compare the current tree with FREEZE.json

uv run python experiment/run.py smoke --dry-run                 # T01 x 5 conditions x 1: schedule and prompts
uv run python experiment/run.py smoke --confirmed-by-owner      # real runs
uv run python experiment/run.py final --dry-run                 # 8 final tasks x 5 conditions x 2
uv run python experiment/run.py final --confirmed-by-owner      # refuses to start if FREEZE.json does not match

uv run python experiment/run.py rescore --batch <name>          # score attempts that lack a score
```

Results go to `results/<batch>/`. Test-only `--fake-agent MODE` runs make no model calls and go to `results/fake-*`.

## Experiment design summary

- **Tasks:** 9 built performance tasks on `streambench`, with a fixed split: T01 for the smoke test, and 8 final tasks (T02, T04, T05, T06, T07, T08, T10, T11). The design catalog has 12; T03, T09, and T12 were not built (decision log).
- **Conditions:** no controls, `cpph` + `cpp-perf`, pstack (bemoat port of v0.15.9), Superpowers v7.0.2, and Matt Pocock's skills v1.3.2.
- **Runs:** 2 runs per task per condition, so 80 final runs, executed serially. A 5-run smoke test (T01, 1 per condition) precedes them.
- **Success:** a run succeeds only if it passes all of the following:
  - edit integrity
  - the build
  - public and hidden tests
  - sanitizers and valgrind memcheck
  - the latency gate (one-sided 95% bootstrap upper bound of the candidate/base ratio below the task threshold)
  - the memory guards

## License

No license has been chosen yet. Upstream baselines keep their own MIT licenses, which are included in the baseline cache.
