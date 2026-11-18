# Per-run containers (Incus)

Every agent run and every evaluation runs in a fresh, unprivileged Incus system container. Each container is launched from the golden image (alias `cpph-golden`) and deleted afterwards. The golden image is always imported from one file, and that file's sha256 is recorded in `golden.image.json`. An Incus image's fingerprint is the sha256 of its file, so `runvm.py` checks the image Incus holds against the recorded sha256 before every launch. Images are immutable, so nothing can boot or change the golden image itself.

On 2026-11-18 this replaced the OrbStack machines on the owners' Mac (decision log). The OrbStack version, with its arm64 image, is on branch `archive/orbstack-calibration`; its records are kept here as `golden.*.arm64-orbstack.json`.

| File | Purpose |
|---|---|
| `host/setup_host.sh` | One-time host setup (sudo): Incus 6.0 from the Ubuntu archive, the host firewall, ufw rules, the `incus-admin` group, the storage pool and bridge. |
| `host/cpph-host.nft`, `host/cpph-host-firewall.service` | Host firewall for the bridge `cpphbr0`: containers reach the public internet only. |
| `host/incus-preseed.yaml` | Storage pool `cpph` (btrfs, 30 GiB sparse loop file) and bridge `cpphbr0` (`10.77.41.1/24`, IPv4 NAT, no IPv6). |
| `host/host.json` | Host layout: pool, bridge, gateway, blocked ranges, run-root path, CPU sets, memory, instance settings. |
| `golden.lock.json` | Pinned inputs: base image, apt snapshot, exact apt versions, checksummed Node and uv tarballs, Codex npm integrity, uv Python version, guest uid. `export_dir` (`../vm-images`) holds images, build logs, and host state. |
| `golden.image.json` | Image file name, sha256, base-image fingerprint, build details, and the GitHub Release asset that holds the image. |
| `golden.manifest.json` | Exact installed versions in the image. |
| `fetch_golden.py` | Downloads, verifies, and imports the published image. |
| `build_golden.py` | Rebuilds the image from source. |
| `guest/` | Files for the guest: the provisioner, the manifest script, the egress firewall and its unit, and the boot-ready marker unit. |
| `runvm.py` | Library and CLI for the per-run lifecycle. |
| `verify_isolation.sh` | The isolation checks. Run them with `runvm.py verify`. |
| `noise/` | A timing-noise sanity check that compares the host with a scoring container. |

Requirements: Ubuntu 24.04 x86-64, `setup_host.sh` run once, membership in `incus-admin`, `uv`, and, for the download, `gh` logged in to GitHub, or `GH_TOKEN`.

## Full flow

### 1. Get the golden image (once per host)

```sh
uv run python experiment/vm/fetch_golden.py      # download, verify sha256, import (recommended)
uv run python experiment/vm/build_golden.py      # or rebuild from source, about 4 minutes
```

The rebuild launches `images:ubuntu/noble/amd64` (an unpinned linuxcontainers.org build whose fingerprint is recorded), runs `guest/provision.sh` (pinned apt snapshot, checksummed downloads, Codex from npm with registry integrity checked), publishes and exports the container as a zstd image, and imports it. It installs the same pinned versions, but the image is **not byte-identical** to the published one, so it gets a new sha256. `build_golden.py` rewrites `golden.image.json` and sets `release` to null. Commit that file if the rebuilt image becomes the reference, and record the change in the decision log.

### 2. Refresh, once at the start of every batch

```sh
uv run python experiment/vm/runvm.py refresh-golden
```

It checks the image file against its sha256, deletes the imported image, re-imports it, confirms the fingerprint, and records the refresh in `../vm-images/golden.refresh.json`.

### 3. Verify (recommended per batch)

```sh
uv run python experiment/vm/runvm.py verify [--with-auth]
```

This runs `verify_isolation.sh` in a fresh container, as the agent would run. It checks:

- **User:** uid 2000, no root, no sudo, no Incus guest API, no `/dev/kvm`.
- **Host files:** no host paths or home directories, no shared mounts (only `lxcfs`), only the root disk.
- **Contamination:** no owner skills and no private benchmark material.
- **Network:** the internet is reachable; every host address, the bridge gateway, and campus probe addresses are blocked, against a live listener on the host.
- **Resources:** the CPU set, CPU count, and memory limit.
- **Toolchain:** every pinned version.
- **Memory tools:** ASan, UBSan, and LSan with a deliberate leak; memcheck, massif, and heaptrack.
- **Codex:** setuid `bwrap` that refuses `--cap-add`, and the Codex sandbox (workspace writable, `/etc` read-only, network off); with `--with-auth`, also the auth file mode and `codex login status`.

### 4. Run and evaluate

```sh
uv run python experiment/vm/runvm.py run --run-dir D --run-id R --run-root /var/tmp/cpph-runs/R \
    --workspace /var/tmp/cpph-runs/R/workspace --condition-json /var/tmp/cpph-runs/R/condition.json \
    --timeout 3600 --codex-auth ~/.codex/auth.json -- codex exec ...
uv run python experiment/vm/runvm.py evaluate --run-dir D --run-id R --task T01 --candidate D/workspace \
    --out D/score.json [--condition-state-paths .cpph]
uv run python experiment/vm/runvm.py gc   # delete leftover cpph-run-/cpph-eval-/cpph-test- containers
```

The Python entry points are `runvm.run_agent()` and `runvm.evaluate()`. Each run writes `D/vm.json` with the image sha256, refresh time, limits and CPU set, timestamps, create and destroy durations, and per-exec wall time. Agent time is reported separately from container setup.

## Concurrency and CPU sets

- **Agent sessions** take a shared host lock and one of four CPU-set slots (`8-11`, `12-15`, `16-19`, `20-23`), so up to four run in parallel.
- **Scoring, tests, refresh, and gc** take the lock exclusively. They refuse to start while any run container exists, and they run on `56-59`, which no agent set uses.
- The locks are files in `../vm-images/`. A session that cannot get its locks fails at once, and the runner waits and retries.

## Rules the runner relies on

- **Paths are mirrored.** Materialize a condition with `install.py --run-root /var/tmp/cpph-runs/<run_id>` and without `--codex-auth-file`. The run root then appears at the same absolute path in the guest, so absolute paths written at install time stay valid. `/var/tmp/cpph-runs` is mode 0700 on the shared host.
- **Credentials.** `--codex-auth` streams the master file into the guest's `CODEX_HOME`, mode 0600, and never writes it to the run directory. After the run, a rotated copy is written back atomically, but only when the guest copy changed and the master did not. Run directories are scanned for token strings.
- **Agent user.** Agent commands run as the unprivileged user `cpph` (uid 2000, no sudo), under `env -i` with the condition's environment. The wall-clock limit is enforced in the guest by `timeout(1)`, with a host-side backstop. Each container is limited to its 4-CPU set and 8 GiB.
- **Readiness.** `runvm` waits for `/run/cpph-ready` (written after boot-time `/tmp` cleanup, the egress firewall, and the network) before any command.
- **Isolation level.** Containers are unprivileged and share the host kernel; isolation is container-level, not a full VM. They run with `security.nesting=true`, which the Codex sandbox needs (setuid `bwrap` mounts); container root is not host root, and the agent never runs as root.
