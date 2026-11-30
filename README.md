# cpp-agent-harness

This project tests whether a C++-specific evidence-and-acceptance workflow helps a coding agent make correct, verified performance improvements, and what that costs in time and tokens. The same agent (Codex CLI with `gpt-6.1-terra`) works on C++ performance tasks in four conditions. One condition has no added controls, one uses this project's harness, and two use published skill packs. An independent evaluator then scores every result on correctness, latency, memory, and edit integrity.

`docs/CONTRACTS.md` defines the interfaces between components. `experiment/PROTOCOL.md` states the runner's predeclared rules.

## Status

| Component | State |
|---|---|
| Harness (`cpph` CLI, MCP server, `cpp-perf` skill) | Done. 37 tests pass (in the golden image). |
| Baseline inventory and pinned installs | Done. Pins are in `experiment/baselines/pins.json`. |
| Run and scoring containers, golden image | Done, on Incus (shift-01). 52 isolation checks pass. |
| C++ benchmark (`streambench`, evaluator) | Done. 9 tasks built: T01 (development, smoke test) and 8 final tasks. |
| Latency thresholds | Done. Calibrated on shift-01 (`benchmark/private/CALIBRATION.md`, `results/calibration/`). |
| Experiment runner and token accounting (`experiment/run.py`) | Done. Parallel blocks with serial scoring, tested end to end with fake agents only. |
| Freeze (`experiment/FREEZE.json`) | Done, 2026-11-19. |
| Agent runs (smoke test, final batch) | Done. Final batch `final-1`: 64 scored runs (`results/final-1/`; readable summary in `REPORT.md`). |
| Analysis and paper | Done. |

## Repository layout

```text
docs/CONTRACTS.md        Interfaces between components
docs/proposal/           Copies of the original proposal documents
harness/                 cpph: goal/attempt/evidence/review state machine, CLI, MCP adapter, tests
skill/cpp-perf/SKILL.md  Agent-facing workflow for the controlled condition
benchmark/cpp-project/   streambench, the C++20 project that agents optimize
benchmark/tasks/         Public task statements and manifests
benchmark/private/       Evaluator, hidden tests, workload generators, thresholds (never shown to agents)
benchmark/reference/     Reference patches that prove each task is feasible
experiment/run.py        Experiment runner (experiment/runlib/), protocol in experiment/PROTOCOL.md
experiment/baselines/    Baseline pins, documentation, cache fetcher, and per-condition installer
experiment/vm/           Golden image recipe, per-run container lifecycle (runvm.py), isolation checks
experiment/vm/host/      One-time host setup: Incus, host firewall, host layout (host.json)
results/                 Calibration and final-batch records; results/final-1/analysis.py recomputes every reported number
scripts/                 bootstrap.sh, run_batch.sh (systemd user service), calibration_report.py, report.py, harness_tests_in_golden.sh
```

## Requirements

- An **Ubuntu 24.04 x86-64** host with sudo for the one-time setup. The experiment ran on `shift-01`, a KVM guest with 64 vCPUs and 122 GiB of RAM. Each run container takes 4 CPUs and 8 GiB; a parallel block uses 4 run containers, and scoring uses one more CPU set (`experiment/vm/host/host.json`).
- About 35 GB of free disk: a 30 GiB sparse btrfs pool for containers, plus the images and caches next to the clone.
- [uv](https://docs.astral.sh/uv/) 0.13.7 (the Python 3.15 environment is pinned in `uv.lock`), git, and the GitHub CLI (`gh auth login`) to download the published assets.
- For agent runs only: a ChatGPT login for Codex in `~/.codex/auth.json` (`codex login`). Nothing else needs credentials. Run `codex login` on the experiment host itself, so its session is not shared with another machine.
- Optional: an [ntfy](https://ntfy.sh) topic in `~/.config/cpph/ntfy.json` (`{"server": "https://ntfy.sh", "topic": "<private topic>"}`, mode 600) for batch notifications.

## Setup

```sh
git clone git@github.com:doctorschmoctor/cpp-agent-harness.git
cd cpp-agent-harness
sudo bash experiment/vm/host/setup_host.sh   # once per host; then log in again for the incus-admin group
scripts/bootstrap.sh
```

`setup_host.sh` installs Incus 6.0 from the Ubuntu archive, loads the host firewall for the container bridge (`experiment/vm/host/cpph-host.nft`), opens DHCP, DNS, and routing for that bridge in ufw when ufw is active, adds you to `incus-admin` (root-equivalent, like sudo), and creates the storage pool `cpph` and the bridge `cpphbr0`. Containers reach the public internet only: not the host, not other containers, not the LAN or campus network, not private address ranges.

`bootstrap.sh`:

1. Installs the locked Python environment.
2. Downloads two release assets into sibling directories of the clone and verifies their sha256:
   - The pinned baseline cache, to `../baseline-cache/`.
   - The golden image, to `../vm-images/`, and imports it into Incus.
3. Runs the experiment and evaluator tests.
4. Refreshes the golden image and runs the isolation checks in a fresh container.

`scripts/harness_tests_in_golden.sh` runs the harness tests inside a container from the golden image, which has the clang that the harness's symbol lookup needs.

Without the Incus host, the three test suites also run on GitHub Actions (`.github/workflows/tests.yml`, Ubuntu 24.04 with clang, cmake, and valgrind, baseline cache cloned with `fetch_cache.py --from-upstream`), or locally with `uv run pytest -q <suite>` for each of `harness/tests`, `experiment/tests`, and `benchmark/private/evaluator/tests` (separately: each suite has its own `conftest`).

The large files live on the GitHub release [`assets-v1`](https://github.com/doctorschmoctor/cpp-agent-harness/releases/tag/assets-v1) because they exceed Git's file size limits:

| Asset | Size | sha256 | Rebuild from source |
|---|---|---|---|
| `cpph-golden-amd64-20261118-a35fdbb4.tar.zst` | 718 MB | `0c4e1e8f…6c2a9b` | `uv run python experiment/vm/build_golden.py` |
| `baseline-cache-v2.tar.zst` | 47 MB | `4978b342…953d68` | `uv run python experiment/baselines/fetch_cache.py --from-upstream` |

`scripts/bootstrap.sh --rebuild` builds both from source instead.

- **Golden image:** a rebuilt image has the same pinned package versions (Ubuntu apt snapshot `20261117T000000Z`; every version is in `experiment/vm/golden.manifest.json`) but is not byte-identical, so it gets a new sha256. `build_golden.py` writes it to `golden.image.json`; commit that file if the rebuilt image becomes the reference.
- **Baseline cache:** a rebuilt cache is identical at the pinned commit SHAs, as long as the upstream repositories still exist.

## Pinned environment

Every agent run and every evaluation runs in a fresh, unprivileged Incus system container launched from the golden image and deleted afterwards. Containers share the host kernel; isolation is container-level. Details: `experiment/vm/README.md`.

| Component | Version |
|---|---|
| Guest OS | Ubuntu 24.04.5 x86-64 (host kernel 6.8) |
| Compiler | clang 18.1.3 with libstdc++ 13, C++20 |
| Build | CMake 3.28.3, make 4.3 |
| Memory tools | valgrind 3.22.0 (memcheck, massif), heaptrack 1.5.0 |
| Agent | Codex CLI 0.167.0, Node v26.13.1; sandbox through setuid bubblewrap 0.9.0 |
| Python | 3.15.2 through uv 0.13.7 |
| Model | `gpt-6.1-terra`, reasoning effort `high`, pinned on every command line |

## Components

### Harness (`cpph`)

```sh
scripts/harness_tests_in_golden.sh          # unit and integration tests, in the golden image
bash harness/demo/e2e_demo.sh               # end-to-end demo on a small CMake fixture (needs clang)
harness/bin/cpph --root <checkout> --help   # CLI
harness/bin/cpph --root <checkout> mcp      # stdio MCP server exposing the same operations
```

`harness/ENFORCEMENT.md` lists what the harness enforces in code and what the skill only suggests.

### Baselines

```sh
uv run python experiment/baselines/install.py --condition <none|pstack|superpowers> \
    --host codex --run-root /var/tmp/cpph-runs/<run_id>
```

This materializes one condition's files at the pinned SHAs into a run root. The `cpph` condition is built on top of `none` by the runner (`experiment/runlib/conditions.py`). `experiment/baselines/HOST.md` documents the host, the clean-room isolation, token accounting, and prompt handling. Each baseline has its own file in the same directory.

### Containers

```sh
uv run python experiment/vm/runvm.py refresh-golden   # once at the start of every batch
uv run python experiment/vm/runvm.py verify           # isolation checks in a fresh container
uv run python experiment/vm/runvm.py run ...          # one agent run in a fresh container
uv run python experiment/vm/runvm.py evaluate ...     # one evaluation in a fresh container
uv run python experiment/vm/runvm.py gc               # delete leftover containers
```

### Benchmark

Every score comes from the independent evaluator in a fresh scoring container.

```sh
# Score one candidate checkout; writes D/score.json
uv run python experiment/vm/runvm.py evaluate --run-dir D --run-id R --task T02 \
    --candidate <checkout> --out D/score.json [--condition-state-paths .cpph]

# Re-check a task's gates: original fails, reference passes, broken/tampered/memory-hungry candidates are rejected
uv run python benchmark/private/validate_task.py T02 --vm [--fp-repeats 10]

# Timing calibration (about 9 hours, serial): see benchmark/private/CALIBRATION.md
scripts/run_batch.sh calib -- bash -c 'uv run python experiment/vm/runvm.py refresh-golden &&
  uv run python benchmark/private/validate_task.py --all --vm --timing --fp-repeats 10'
uv run python scripts/calibration_report.py --write-thresholds

# Generator versions, seeds, workload and file hashes
scripts/manifest_in_golden.sh [--check]     # runs make_manifest.py in a golden-image container (scoring toolchain)
```

Without `--vm`, `validate_task.py` and `benchmark/private/evaluator/evaluate.py` run on the local machine. Use this for development only; it is not the scoring environment.

### Experiment

Real agent runs use the owners' Codex login and start only with `--confirmed-by-owner`. Without the flag, the runner prints the schedule and exits. Run batches with `scripts/run_batch.sh`, which starts them as systemd user services (they survive disconnects, logouts with lingering enabled, and the end of the session that started them), keeps a log in `../batch-logs/`, and sends an ntfy message when the command exits. Check one with `systemctl --user status cpph-<name>`; stop it with `systemctl --user stop cpph-<name>`.

```sh
uv run python experiment/run.py freeze            # record hashes and final settings in experiment/FREEZE.json
uv run python experiment/run.py check-freeze      # compare the current tree with FREEZE.json

uv run python experiment/run.py smoke --dry-run   # T01 x 4 conditions x 1: schedule and prompts
scripts/run_batch.sh smoke smoke --confirmed-by-owner
uv run python experiment/run.py final --dry-run   # 8 final tasks x 4 conditions x 2
scripts/run_batch.sh final final --confirmed-by-owner   # refuses to start if FREEZE.json does not match

uv run python experiment/run.py rescore --batch <name>  # score attempts that lack a score
uv run python scripts/report.py --batch <name> --chart --out results/<name>/REPORT.md  # readable summary
touch results/<batch>/RESUME                            # end a usage or rate-limit wait now

# Ablation (after final-1, not frozen): cpph vs cpph-nostop, whose profile stop rule is advice only
uv run python experiment/run.py ablation --dry-run      # 8 final tasks x 2 conditions x 2
scripts/run_batch.sh ablation ablation --confirmed-by-owner
uv run python experiment/run.py profile-rounds --batch <name>  # profile_rounds.json from workspace archives
```

`FREEZE.json` records the tree `final-1` ran on (commit `901c3f8`). Later changes (the ablation condition, the `profile_stop` setting, `profile_rounds.json`) make `check-freeze` list differences, so `final` refuses to start; `ablation` does not check the freeze. Results go to `results/<batch>/`. Each cpph run also gets `profile_rounds.json`: every profile's instruction count, each round's target, and the stop state. Test-only `--fake-agent MODE` runs make no model calls and go to `results/fake-*` (not committed).

## Experiment design summary

- **Tasks:** 9 built performance tasks on `streambench`, with a fixed split: T01 for the smoke test, and 8 final tasks (T02, T04, T05, T06, T07, T08, T10, T11). The design catalog has 12; T03, T09, and T12 were not built.
- **Conditions:** no controls, `cpph` + `cpp-perf`, pstack (bemoat port of v0.15.9), and Superpowers v7.0.2.
- **Runs:** 2 runs per task per condition, so 64 final runs, each with a 30-minute agent wall-clock limit that the prompt does not state. A 4-run smoke test (T01, 1 per condition) precedes them and is not analyzed.
- **Execution:** each task is one block. Its 4 conditions run in parallel, each in its own container on its own 4 CPUs; their candidates are then scored one at a time with nothing else running. Before each block, the runner waits if subscription usage is above 85% and stops if the Codex login would refresh during the block. Rate limits pause the whole batch until the reset.
- **Success:** a run succeeds only if it passes all of the following:
  - edit integrity
  - the build
  - public and hidden tests
  - sanitizers and valgrind memcheck
  - the latency gate (one-sided 95% bootstrap upper bound of the candidate/base ratio below the task threshold)
  - the memory guards (no growth beyond the task's limits)
- **Secondary outcomes:** time, tokens, estimated cost, tool and subagent use, activation, edit integrity, and memory reduction (peak live heap ratio; see `experiment/PROTOCOL.md`).

## License

No license has been chosen yet. Upstream baselines keep their own MIT licenses, which are included in the baseline cache.
