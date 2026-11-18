# Per-run OrbStack machines

Every agent run and every evaluation runs in a fresh, isolated OrbStack machine. Each machine is cloned from the golden machine `cpph-golden` and deleted afterwards. `cpph-golden` is always imported from one image file, and that file's sha256 is recorded in `golden.image.json`.

| File | Purpose |
|---|---|
| `golden.lock.json` | Pinned inputs: Ubuntu 24.04 arm64, apt snapshot, exact apt versions, checksummed Node and uv tarballs, Codex npm integrity, uv Python version. `export_dir` (`../vm-images`, next to the repository) holds images, build logs, and host state. |
| `golden.image.json` | Image file name, sha256, build details, and the GitHub Release asset that holds the image. |
| `golden.manifest.json` | Exact installed versions in the image. |
| `fetch_golden.py` | Downloads, verifies, and imports the published image. |
| `build_golden.py` | Rebuilds the image from source. |
| `guest/` | Files for the guest: the provisioner, the manifest script, and the egress firewall with its systemd unit. |
| `runvm.py` | Library and CLI for the per-run lifecycle. |
| `verify_isolation.sh` | The isolation check. Run it with `runvm.py verify`. |
| `noise/` | A timing-noise sanity check that compares the host with a VM. |

Requirements: OrbStack 2.2.5 on an arm64 Mac, `uv`, and, for the download, `gh` logged in to GitHub, or `GH_TOKEN`.

## Full flow

### 1. Get the golden image (once per host)

Download the published image (recommended):

```sh
uv run python experiment/vm/fetch_golden.py
```

The script runs `gh release download assets-v1 --repo doctorschmoctor/cpp-agent-harness --pattern <asset>` into `../vm-images/`. If that fails, it falls back to the asset URL. It then checks the file's sha256 against `golden.image.json` and imports the file as `cpph-golden`. The import is the same as `refresh-golden` and records a refresh.

Or rebuild from source, which takes about 3 minutes:

```sh
uv run python experiment/vm/build_golden.py [--force]
```

The rebuild installs the same pinned package versions from the same apt snapshot and checksummed downloads. The exported image is **not byte-identical** to the published one, because of file timestamps and generated state, so it gets a new sha256. `build_golden.py` rewrites `golden.image.json` with the new sha256 and sets `release` to null. Commit that file if the rebuilt image becomes the reference, and record the change in the decision log.

### 2. Refresh, once at the start of every batch

```sh
uv run python experiment/vm/runvm.py refresh-golden
```

1. Checks the image file against its sha256.
2. Deletes `cpph-golden`.
3. Re-imports it from the file. The import keeps `isolated` and `isolate_network`; the command fails otherwise.
4. Records the refresh in `../vm-images/golden.refresh.json`: timestamp, sha256, machine id, and boot-log length.

### 3. Verify (optional, recommended per batch)

```sh
uv run python experiment/vm/runvm.py verify [--with-auth]
```

This runs `verify_isolation.sh` in a fresh run VM, as the agent would run. It checks:

- **User:** no root and no sudo.
- **Host files:** no host mounts or paths.
- **Contamination:** no owner skills and no private benchmark material.
- **Network:** the internet is reachable, and every address of the Mac is blocked.
- **Resources:** the cgroup limits.
- **Toolchain:** every pinned version, including `valgrind --version` and `heaptrack --version`.
- **Memory tools:** ASan, UBSan, and LSan with a deliberate leak; memcheck, massif, and heaptrack.
- **Codex:** the Codex sandbox; with `--with-auth`, also the auth file mode and `codex login status`.

### 4. Run and evaluate

```sh
uv run python experiment/vm/runvm.py run --run-dir D --run-id R --run-root /private/tmp/cpph-runs/R \
    --workspace /private/tmp/cpph-runs/R/workspace --condition-json /private/tmp/cpph-runs/R/condition.json \
    --timeout 3600 --codex-auth ~/.codex/auth.json -- codex exec ...
uv run python experiment/vm/runvm.py evaluate --run-dir D --run-id R --task T01 --candidate D/workspace \
    --out D/score.json [--condition-state-paths .cpph]
uv run python experiment/vm/runvm.py gc   # delete leftover cpph-run-/cpph-eval-/cpph-test- machines
```

The Python entry points are `runvm.run_agent()` and `runvm.evaluate()`. Each run writes `D/vm.json` with the image sha256, golden machine id, refresh time, limits, timestamps, create and destroy durations, and per-exec wall time. Agent time is reported separately from VM setup.

## Golden integrity

Cloning refuses to start unless the recorded refresh matches the current state, and so do `run_agent()` and `evaluate()`. All of the following must hold:

- The refresh used the current image sha256.
- `cpph-golden` has the machine id from the refresh. A re-import or replacement changes the id.
- `cpph-golden` is stopped.
- `cpph-golden` has not booted since the refresh. A fresh import has an empty console log (`orbctl logs`); clones add nothing, and any boot adds systemd output.

OrbStack's default machine may be `cpph-golden`, so a bare `orb` command boots it. The checks above catch that, and the next `refresh-golden` repairs it. The OrbStack default is deliberately left unchanged.

Limitation: if OrbStack itself restarts, the console log may be cleared, so a boot of `cpph-golden` before that restart would go unnoticed. Refreshing at the start of every batch bounds this.

## Rules the runner relies on

- **Paths are mirrored.** Materialize a condition with `install.py --run-root /private/tmp/cpph-runs/<run_id>` and without `--codex-auth-file`. The run root then appears at the same absolute path in the guest, so any absolute paths written at install time stay valid.
- **Credentials.** `--codex-auth` streams the master file into the guest's `CODEX_HOME`, mode 0600, and never writes it to the run directory. After the run, a rotated copy is written back atomically, but only when the guest copy changed and the master did not. Run directories are scanned for token strings.
- **Serial sessions.** One VM session at a time per host, enforced by a lock file in `../vm-images/`.
- **Agent user.** Agent commands run as the unprivileged user `cpph` (no sudo), under `env -i` with the condition's environment. The wall-clock limit is enforced in the guest by `timeout(1)`, with a host-side backstop. Per-VM limits default to 4 CPUs and 8 GiB.
- **Isolation level.** OrbStack machines share one Linux kernel and are containers, not separate VMs. Root in the guest holds every capability, so the agent never runs as root.
