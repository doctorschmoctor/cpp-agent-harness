# cpp-agent-harness

This project tests whether a C++-specific evidence-and-acceptance workflow helps a coding agent make correct, verified performance improvements, and what that costs in time and tokens. The same agent (Codex CLI with `gpt-6.1-terra`) works on C++ performance tasks in six conditions. One condition has no added controls, one uses this project's harness, and four use published skill packs. An independent evaluator then scores every result on correctness, latency, memory, and edit integrity.

`PROJECT_PLAN.md` holds the research plan and, at the bottom, the dated decision log, including every deviation from the plan. `docs/CONTRACTS.md` defines the interfaces between components.

## Status

| Component | State |
|---|---|
| Harness (`cpph` CLI, MCP server, `cpp-perf` skill) | Done. 37 tests pass on macOS and Linux. |
| Baseline inventory and pinned installs | Done. Pins are in `experiment/baselines/pins.json`. |
| Per-run VM infrastructure and golden image | Done. 54 isolation checks pass. |
| C++ benchmark (`streambench`, 12 tasks, evaluator) | In progress |
| Experiment runner, token accounting, analysis | Not started |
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
- Node.js 24 or later on the host. GSD Core's installer runs there when its condition is materialized.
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
| `baseline-cache-v1.tar.zst` | 175 MB | `d625f692…29dc0619` | `uv run python experiment/baselines/fetch_cache.py --from-upstream` |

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
uv run python experiment/baselines/install.py --condition <none|pstack|superpowers|mattpocock-skills|gsd-core> \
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

### Benchmark and experiment

Instructions for building the benchmark, scoring a candidate, running the experiment matrix, and regenerating the paper will be added here as those components land.

## Experiment design summary

- **Tasks:** 12 independent performance tasks on `streambench`. A seeded random split assigns 4 to development and 8 to final evaluation, frozen before final runs.
- **Conditions:** no controls, `cpph` + `cpp-perf`, pstack (bemoat port of v0.15.9), Superpowers v7.0.2, Matt Pocock's skills v1.3.2, and GSD Core v1.21.0.
- **Runs:** 2 runs per task per condition, so 96 final runs, executed serially. A 6-run smoke test precedes them.
- **Success:** a run succeeds only if it passes all of the following:
  - edit integrity
  - the build
  - public and hidden tests
  - sanitizers and valgrind memcheck
  - the latency gate (one-sided 95% bootstrap upper bound of the candidate/base ratio below the task threshold)
  - the memory guards

## License

No license has been chosen yet. Upstream baselines keep their own MIT licenses, which are included in the baseline cache.
