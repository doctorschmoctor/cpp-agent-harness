"""Fresh Incus system container per agent run or evaluation: create, push, exec, pull, destroy.

Every instance is launched from the golden image `cpph-golden`, an Incus image imported from
the file named in golden.image.json. An Incus image's fingerprint is the sha256 of that file,
so the recorded sha256 is checked against the image Incus actually holds before every
launch. Images are immutable; nothing can boot or change the golden image itself.

Host layout (host/host.json): storage pool `cpph` (btrfs, copy-on-write clones), bridge
`cpphbr0` firewalled on the host by host/cpph-host.nft (internet only: no host, no LAN, no
other containers, no campus network), and fixed CPU sets. Agent containers each take one
of four disjoint agent CPU sets; scoring and test containers take the eval CPU set, which
no agent set overlaps. Containers are unprivileged and share the host kernel.

Concurrency (host-wide, enforced with flock in export_dir):
  - up to len(agent_cpusets) agent ("run") sessions at once, one per CPU-set slot;
  - an "eval" or "test" session, refresh-golden, and gc run only when nothing else does:
    they take the mode lock exclusively, agent sessions take it shared.
A session that cannot get its locks fails at once with "another runvm session holds ...";
the runner waits and retries.

Path rule: host paths are mirrored at the same absolute path in the guest. Materialize a
condition on the host with install.py --run-root <runs_root>/<run_id> (runs_root from
host.json, default /var/tmp/cpph-runs, mode 0700), without --codex-auth-file, and the files
it wrote, which embed that path, work unchanged in the guest.

Credentials: the Codex auth file is streamed from the master (~/.codex/auth.json) to the
guest's CODEX_HOME over stdin (mode 0600). It is never written on the host outside the
master's own directory, and never printed or logged. After the run, a rotated copy is
written back to the master atomically, only when it changed and the master did not.

Library entry points: run_agent(), evaluate(), and the session()/create()/push_*()/
exec_in()/pull_*()/destroy() steps they are built from. CLI:

  uv run python experiment/vm/runvm.py run --run-dir D --run-id R --run-root RR \\
      --workspace W --condition-json RR/condition.json --timeout 3600 [--codex-auth ~/.codex/auth.json] -- codex exec ...
  uv run python experiment/vm/runvm.py evaluate --run-dir D --run-id R --task T01 \\
      --candidate D/workspace --out D/score.json [--condition-state-paths .cpph]
  uv run python experiment/vm/runvm.py refresh-golden           # once per batch, before any run
  uv run python experiment/vm/runvm.py verify [--with-auth]    # fresh container + verify_isolation.sh
  uv run python experiment/vm/runvm.py time-create [--n 3]      # create/destroy timings
  uv run python experiment/vm/runvm.py gc                       # delete leftover run/eval/test containers
  uv run python experiment/vm/runvm.py list
Step-wise commands (create, push, exec, pull, destroy) take --run-dir and keep state in <run-dir>/vm.json.
The invoking user must be in the incus-admin group (experiment/vm/host/setup_host.sh).
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import tarfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
LOCK_PATH = HERE / "golden.lock.json"
IMAGE_RECORD = HERE / "golden.image.json"
HOST_CONFIG = HERE / "host" / "host.json"
GUEST_USER = "cpph"
GUEST_PATH = "/usr/local/bin:/usr/bin:/bin"
PREFIXES = {"run": "cpph-run-", "eval": "cpph-eval-", "test": "cpph-test-"}
DEFAULT_LIMITS = {"cpus": 4, "memory_mib": 8192}
UV_ENV = {
    "UV_PYTHON_INSTALL_DIR": "/opt/uv/python",
    "UV_CACHE_DIR": "/opt/uv/cache",
    "UV_PYTHON_DOWNLOADS": "never",
    "UV_NO_PROGRESS": "1",
}
# Never copied to or from the host run directory.
AUTH_FILES = ("auth.json", "auth.lock")
EVAL_REPO_PATHS = (".git", "pyproject.toml", "uv.lock", "benchmark")
EVAL_EXCLUDE = (".venv", "__pycache__", ".pytest_cache", ".DS_Store", ".cache", "build", "build-*", "cmake-build-*",
                "tmp_objdir-*", "tmp_obj_*")  # transient git object directories and files
EVAL_LOG_FILE_CAP = 20 * 1024 * 1024  # evaluator log files larger than this stay in the guest
GUEST_EVAL_ROOT = "/opt/cpph-eval"
LOCK_BUSY = "another runvm session holds"


class VMError(Exception):
    pass


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def host_config() -> dict:
    return json.loads(HOST_CONFIG.read_text())


def runs_root() -> Path:
    """Host directory for run roots, mirrored at the same path in guests. Created mode 0700."""
    p = Path(host_config()["runs_root"])
    p.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(p, 0o700)
    return p


# --------------------------------------------------------------------------- incus


def incus(*args: str, input: bytes | None = None, timeout: float | None = 600, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(["incus", *args], input=input, capture_output=True, timeout=timeout, check=False)
    if check and proc.returncode != 0:
        # Never include stdin or stdout in errors: they may carry credentials.
        raise VMError(f"incus {' '.join(args[:3])} exited {proc.returncode}: {proc.stderr.decode(errors='replace').strip()[:500]}")
    return proc


def guest_uid() -> int:
    return int(lock().get("guest_uid", 2000))


def guest_argv(name: str, argv: list[str], user: str = "root", cwd: str | None = None) -> list[str]:
    cmd = ["incus", "exec", name, "-T"]
    if user != "root":
        if user != GUEST_USER:
            raise VMError(f"unknown guest user {user}")
        cmd += ["--user", str(guest_uid()), "--group", str(guest_uid())]
    if cwd:
        cmd += ["--cwd", cwd]
    return cmd + ["--"] + argv


def guest(name: str, argv: list[str], *, user: str = "root", cwd: str | None = None, input: bytes | None = None,
          timeout: float | None = 600, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(guest_argv(name, argv, user, cwd), input=input, capture_output=True, timeout=timeout,
                          check=False, stdin=None if input is not None else subprocess.DEVNULL)
    if check and proc.returncode != 0:
        raise VMError(f"guest {argv[0]} on {name} exited {proc.returncode}: {proc.stderr.decode(errors='replace').strip()[:500]}")
    return proc


def machines() -> list[dict]:
    out = incus("list", "-f", "json").stdout.decode() or "[]"
    return json.loads(out)


def machine_record(name: str) -> dict | None:
    return next((m for m in machines() if m.get("name") == name), None)


def instance_info(name: str) -> dict:
    return json.loads(incus("query", f"/1.0/instances/{name}").stdout)


def golden_image() -> dict:
    if not IMAGE_RECORD.exists():
        raise VMError(f"{IMAGE_RECORD} missing; build the golden image first (build_golden.py)")
    image = json.loads(IMAGE_RECORD.read_text())
    image["file"] = str(export_dir() / image["file"])  # recorded as a file name inside export_dir
    image.setdefault("golden_alias", host_config()["golden_alias"])
    return image


def lock() -> dict:
    return json.loads(LOCK_PATH.read_text())


def export_dir() -> Path:
    """Where images, build logs, and host state live: ../vm-images next to the repository."""
    p = Path(lock()["export_dir"])
    return p if p.is_absolute() else (REPO_ROOT / p).resolve()


def refresh_record_path() -> Path:
    return export_dir() / "golden.refresh.json"


def image_fingerprint(alias: str) -> str | None:
    proc = incus("query", f"/1.0/images/aliases/{alias}", check=False)
    if proc.returncode != 0:
        return None
    return json.loads(proc.stdout).get("target")


def import_golden(image: dict) -> dict:
    """Replace the golden image with a fresh import of the image file, after checking the file
    against its recorded sha256, and record the refresh (outside the repository)."""
    file, alias = Path(image["file"]), image.get("golden_alias") or host_config()["golden_alias"]
    t0 = time.monotonic()
    if not file.is_file():
        raise VMError(f"{file} missing; run fetch_golden.py or build_golden.py")
    sha = sha256_file(file)
    if sha != image["sha256"]:
        raise VMError(f"{file} has sha256 {sha}, golden.image.json expects {image['sha256']}")
    old = image_fingerprint(alias)
    if old is not None:
        incus("image", "delete", old, check=False)
        incus("image", "alias", "delete", alias, check=False)
    if incus("query", f"/1.0/images/{sha}", check=False).returncode == 0:
        incus("image", "delete", sha)
    incus("image", "import", str(file), "--alias", alias, timeout=1800)
    fp = image_fingerprint(alias)
    if fp != sha:
        raise VMError(f"imported image fingerprint {fp} != file sha256 {sha}")
    record = {"refreshed_at": now(), "image_file": str(file), "image_sha256": sha, "golden_alias": alias,
              "fingerprint": fp, "seconds": round(time.monotonic() - t0, 2)}
    path = refresh_record_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(record, indent=2) + "\n")
    os.replace(tmp, path)
    return record


def refresh_golden() -> dict:
    with exclusive_lock():
        return import_golden(golden_image())


def fresh_golden() -> dict:
    """The refresh record for the current golden image; refuse if the image Incus holds under
    the alias is not the one in golden.image.json. Run `runvm.py refresh-golden` once at the
    start of every batch."""
    image = golden_image()
    path = refresh_record_path()
    if not path.exists():
        raise VMError("no golden refresh recorded; run `runvm.py refresh-golden` first")
    r = json.loads(path.read_text())
    if r.get("image_sha256") != image["sha256"]:
        raise VMError("last golden refresh used a different image; run `runvm.py refresh-golden`")
    fp = image_fingerprint(image["golden_alias"])
    if fp != image["sha256"]:
        raise VMError(f"image {image['golden_alias']} is {fp}, golden.image.json expects {image['sha256']}; "
                      f"run `runvm.py refresh-golden`")
    return r


def host_addresses() -> tuple[list[str], list[str]]:
    """This host's own non-loopback, non-link-local interface addresses (including the bridge
    gateway), to block from the guest."""
    out = json.loads(subprocess.run(["ip", "-j", "addr"], capture_output=True, text=True, check=True).stdout)
    v4, v6 = set(), set()
    for iface in out:
        for a in iface.get("addr_info", []):
            ip = a.get("local", "")
            if a.get("family") == "inet" and not ip.startswith("127."):
                v4.add(ip)
            elif a.get("family") == "inet6" and a.get("scope") == "global":
                v6.add(ip)
    return sorted(v4), sorted(v6)


# --------------------------------------------------------------------------- locks


def _flock(path: Path, mode: int) -> object:
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+")
    try:
        fcntl.flock(f, mode | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    return f


@contextlib.contextmanager
def exclusive_lock() -> Iterator[None]:
    """Nothing else may run: scoring, tests, golden refresh, gc."""
    f = _flock(export_dir() / ".runvm.mode.lock", fcntl.LOCK_EX)
    if f is None:
        raise VMError(f"{LOCK_BUSY} {export_dir() / '.runvm.mode.lock'}; scoring and tests run alone")
    try:
        yield
    finally:
        f.close()


serial_lock = exclusive_lock  # former name, kept for callers


@contextlib.contextmanager
def agent_slot() -> Iterator[int]:
    """A shared mode lock (other agent sessions may run, scoring may not) plus one free CPU-set slot."""
    mode = _flock(export_dir() / ".runvm.mode.lock", fcntl.LOCK_SH)
    if mode is None:
        raise VMError(f"{LOCK_BUSY} {export_dir() / '.runvm.mode.lock'} exclusively (scoring or a test is running)")
    try:
        for k in range(len(host_config()["agent_cpusets"])):
            slot = _flock(export_dir() / f".runvm.slot-{k}.lock", fcntl.LOCK_EX)
            if slot is not None:
                try:
                    yield k
                finally:
                    slot.close()
                return
        raise VMError(f"{LOCK_BUSY} every agent CPU-set slot")
    finally:
        mode.close()


def cpuset_size(cpuset: str) -> int:
    n = 0
    for part in cpuset.split(","):
        lo, _, hi = part.partition("-")
        n += (int(hi) - int(lo) + 1) if hi else 1
    return n


# --------------------------------------------------------------------------- machine state


@dataclass
class Machine:
    name: str
    run_id: str
    kind: str
    run_dir: Path
    meta: dict = field(default_factory=dict)

    @property
    def meta_path(self) -> Path:
        return self.run_dir / "vm.json"

    def save(self) -> None:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.meta_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.meta, indent=2) + "\n")
        os.replace(tmp, self.meta_path)

    @classmethod
    def load(cls, run_dir: Path) -> "Machine":
        meta = json.loads((run_dir / "vm.json").read_text())
        return cls(meta["machine"], meta["run_id"], meta["kind"], run_dir, meta)


def machine_name(kind: str, run_id: str) -> str:
    slug = re.sub(r"[^a-z0-9-]+", "-", run_id.lower()).strip("-")
    if not slug:
        raise VMError(f"run id {run_id!r} has no usable characters")
    return (PREFIXES[kind] + slug)[:60].rstrip("-")


def check_isolation(name: str) -> dict:
    """The instance must be unprivileged, have only its root disk and one NIC on the cpph
    bridge, and carry the expected CPU and memory limits."""
    hc = host_config()
    info = instance_info(name)
    cfg, devs = info.get("expanded_config", {}), info.get("expanded_devices", {})
    problems = []
    if cfg.get("security.privileged", "false") != "false":
        problems.append("privileged")
    for dname, d in devs.items():
        if d.get("type") == "disk" and d.get("path") != "/":
            problems.append(f"extra disk {dname}")
        elif d.get("type") == "nic" and d.get("network") != hc["network"]:
            problems.append(f"nic {dname} not on {hc['network']}")
        elif d.get("type") not in ("disk", "nic"):
            problems.append(f"device {dname} of type {d.get('type')}")
    if problems:
        raise VMError(f"{name} is not isolated: {problems}")
    return {"limits.cpu": cfg.get("limits.cpu"), "limits.memory": cfg.get("limits.memory"),
            "security.privileged": cfg.get("security.privileged", "false"),
            "devices": {k: {kk: v.get(kk) for kk in ("type", "path", "network", "pool")} for k, v in devs.items()}}


def create(run_id: str, run_dir: Path, *, kind: str = "run", cpus: int = DEFAULT_LIMITS["cpus"],
           memory_mib: int = DEFAULT_LIMITS["memory_mib"], cpuset: str | None = None) -> Machine:
    """Launch a fresh container from the golden image. Call inside session(), which holds the
    locks and chooses the CPU set."""
    hc = host_config()
    image = golden_image()
    refresh = fresh_golden()
    cpuset = cpuset or hc["eval_cpuset"]
    if cpuset_size(cpuset) != cpus:
        raise VMError(f"cpus={cpus} does not match CPU set {cpuset}")
    name = machine_name(kind, run_id)
    if machine_record(name) is not None:
        raise VMError(f"machine {name} already exists; destroy it or run gc")
    m = Machine(name, run_id, kind, run_dir, {
        "run_id": run_id, "kind": kind, "machine": name, "backend": "incus",
        "image": {"file": image["file"], "sha256": image["sha256"], "golden_alias": image["golden_alias"],
                  "golden_refreshed_at": refresh["refreshed_at"], "lock_sha256": image.get("lock_sha256")},
        "limits": {"cpus": cpus, "cpuset": cpuset, "memory_mib": memory_mib},
        "timestamps": {"create_start": now()}, "durations_s": {}, "execs": [], "transfers": [],
    })
    m.save()
    t0 = time.monotonic()
    try:
        cfg = {**hc["instance_config"], "limits.cpu": cpuset, "limits.memory": f"{memory_mib}MiB"}
        args = ["init", image["sha256"], name, "-s", hc["storage_pool"], "-n", hc["network"]]
        for k, v in cfg.items():
            args += ["-c", f"{k}={v}"]
        incus(*args, timeout=600)
        t_copy = time.monotonic()
        incus("start", name)
        deadline = time.monotonic() + 120
        while True:
            # /run/cpph-ready (guest/cpph-ready.service) is written once boot-time /tmp cleanup,
            # the egress firewall, and the network are done; commands run before that can lose
            # files in /tmp.
            r = guest(name, ["sh", "-c", "test -e /run/cpph-ready && ip -4 -o addr show dev eth0 | grep -q inet"],
                      check=False, timeout=30)
            if r.returncode == 0:
                break
            if time.monotonic() > deadline:
                raise VMError(f"{name} did not become ready (no /run/cpph-ready or no IPv4 address)")
            time.sleep(0.3)
        t_start = time.monotonic()
        m.meta["machine_config"] = check_isolation(name)
        harden_network(name)
        m.meta["machine_id"] = instance_info(name).get("config", {}).get("volatile.uuid")
        m.meta["timestamps"]["ready"] = now()
        m.meta["durations_s"].update({
            "create_copy": round(t_copy - t0, 3), "create_start": round(t_start - t_copy, 3),
            "create_total": round(time.monotonic() - t0, 3),
        })
        m.save()
        return m
    except BaseException:
        m.meta["create_error"] = True
        destroy(m)
        raise


def harden_network(name: str) -> None:
    """Make sure the guest egress table is loaded and block the host's own addresses in it.
    The host firewall (host/cpph-host.nft) enforces the same policy outside the guest."""
    if guest(name, ["nft", "list", "table", "inet", "cpph_egress"], check=False).returncode != 0:
        guest(name, ["nft", "-f", "/etc/cpph/egress.nft"])
    v4, v6 = host_addresses()
    for set_name, addrs in (("host4", v4), ("host6", v6)):
        if addrs:
            guest(name, ["nft", "add", "element", "inet", "cpph_egress", set_name, "{ " + ", ".join(addrs) + " }"])


def destroy(m: Machine) -> None:
    t0 = time.monotonic()
    m.meta["timestamps"]["destroy_start"] = now()
    err = None
    if machine_record(m.name) is not None:
        proc = incus("delete", "-f", m.name, check=False, timeout=300)
        if proc.returncode != 0:
            err = proc.stderr.decode(errors="replace").strip()[:300]
    gone = machine_record(m.name) is None
    m.meta["timestamps"]["destroyed"] = now() if gone else None
    m.meta["durations_s"]["destroy"] = round(time.monotonic() - t0, 3)
    m.meta["destroyed"] = gone
    if err:
        m.meta["destroy_error"] = err
    m.save()
    if not gone:
        raise VMError(f"could not delete {m.name}: {err}")


@contextlib.contextmanager
def session(run_id: str, run_dir: Path, **kwargs) -> Iterator[Machine]:
    """Create a machine, yield it, and always destroy it. Agent ("run") sessions share the
    host with other agent sessions on disjoint CPU sets; "eval" and "test" sessions run
    alone, and refuse to start while any run container exists."""
    kind = kwargs.get("kind", "run")
    if kind == "run":
        with agent_slot() as k:
            cpuset = host_config()["agent_cpusets"][k]
            m = create(run_id, run_dir, cpuset=cpuset, **kwargs)
            m.meta["agent_slot"] = k
            m.save()
            try:
                yield m
            finally:
                destroy(m)
    else:
        with exclusive_lock():
            others = [r["name"] for r in machines() if r.get("name", "").startswith(tuple(PREFIXES.values()))]
            if others:
                raise VMError(f"containers still exist ({others}); scoring must run alone: run `runvm.py gc`")
            m = create(run_id, run_dir, cpuset=host_config()["eval_cpuset"], **kwargs)
            try:
                yield m
            finally:
                destroy(m)


# --------------------------------------------------------------------------- transfers


def _tar_filter(exclude: tuple[str, ...]):
    import fnmatch

    def keep(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
        parts = Path(info.name).parts
        if any(fnmatch.fnmatch(p, pat) for p in parts for pat in exclude):
            return None
        if any(info.name == f"./{e}" or info.name.endswith(f"/{e}") for e in exclude):
            return None
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        return info
    return keep


def push_dir(m: Machine, src: Path, dst: str, *, exclude: tuple[str, ...] = (), exclude_paths: tuple[str, ...] = (),
             owner: str = GUEST_USER) -> dict:
    """Copy a host directory to `dst` in the guest (created, owned by `owner`).

    `exclude` holds name globs matched against every path component; `exclude_paths`
    holds paths relative to `src` that are skipped exactly.
    """
    src = src.resolve()
    if not src.is_dir():
        raise VMError(f"{src} is not a directory")
    t0 = time.monotonic()
    script = 'set -e; mkdir -p "$1"; tar -xf - -C "$1" --no-same-owner --no-same-permissions --delay-directory-restore; ' \
             'chown -R "$2:" "$1"'
    proc = subprocess.Popen(guest_argv(m.name, ["sh", "-c", script, "sh", dst, owner]), stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    skip = {(src / p).resolve() for p in exclude_paths}
    name_filter = _tar_filter(exclude)
    count = 0
    try:
        with tarfile.open(fileobj=proc.stdin, mode="w|", format=tarfile.PAX_FORMAT) as tar:
            for path in sorted(src.rglob("*")):
                if path.resolve() in skip or any(s in path.parents for s in skip):
                    continue
                rel = path.relative_to(src)
                # Files can vanish during the walk: git (and T3 Code's git checkpoints) create and
                # delete temporary object directories under .git/objects. A file that is gone was
                # transient, so it is skipped instead of failing the push (T08 calibration, 2026-11-19).
                try:
                    info = tar.gettarinfo(str(path), arcname=str(rel))
                except FileNotFoundError:
                    continue
                if info is None or name_filter(info) is None:
                    continue
                if info.isfile():
                    try:
                        f = open(path, "rb")
                    except FileNotFoundError:
                        continue
                    with f:
                        tar.addfile(info, f)
                    count += 1
                elif info.isdir() or info.issym():
                    tar.addfile(info)
    finally:
        proc.stdin.close()
    _, err = proc.communicate(timeout=1800)
    if proc.returncode != 0:
        raise VMError(f"push {src} -> {m.name}:{dst} failed: {err.decode(errors='replace')[:400]}")
    rec = {"op": "push", "src": str(src), "dst": dst, "files": count, "seconds": round(time.monotonic() - t0, 3)}
    m.meta["transfers"].append(rec)
    m.save()
    return rec


def pull_dir(m: Machine, src: str, dst: Path, *, exclude: tuple[str, ...] = ()) -> dict:
    """Copy guest directory `src` to host `dst`. Guest content is untrusted: tar's data filter
    rejects absolute paths, `..`, device files and links that leave `dst`; rejected members are
    recorded and skipped."""
    t0 = time.monotonic()
    dst.mkdir(parents=True, exist_ok=True)
    excl = [f"--exclude={e}" for e in exclude]
    proc = subprocess.Popen(guest_argv(m.name, ["tar", "-cf", "-", *excl, "-C", src, "."]),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    skipped: list[str] = []

    def data_filter(member: tarfile.TarInfo, path: str) -> tarfile.TarInfo | None:
        try:
            return tarfile.data_filter(member, path)
        except tarfile.FilterError as exc:
            skipped.append(f"{member.name}: {type(exc).__name__}")
            return None

    count = 0
    with tarfile.open(fileobj=proc.stdout, mode="r|") as tar:
        for member in tar:
            if member.name in (".", "./"):
                continue
            tar.extract(member, dst, filter=data_filter)
            count += member.isfile()
    err = proc.stderr.read()
    proc.wait(timeout=600)
    if proc.returncode != 0:
        raise VMError(f"pull {m.name}:{src} failed: {err.decode(errors='replace')[:400]}")
    rec = {"op": "pull", "src": src, "dst": str(dst), "files": count, "skipped_unsafe": skipped,
           "seconds": round(time.monotonic() - t0, 3)}
    m.meta["transfers"].append(rec)
    m.save()
    return rec


def pull_file(m: Machine, src: str, dst: Path) -> None:
    data = guest(m.name, ["cat", src], user=GUEST_USER).stdout
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(data)


def pull_dir_capped(m: Machine, src: str, dst: Path, max_file_bytes: int) -> dict:
    """Copy the regular files under guest directory `src` to `dst`, skipping any file larger than
    `max_file_bytes`. Returns what was pulled and what was skipped (with sizes)."""
    listing = guest(m.name, ["find", src, "-type", "f", "-printf", "%s\t%P\n"], user=GUEST_USER).stdout.decode()
    pulled, skipped = [], []
    for line in sorted(filter(None, listing.splitlines())):
        size_text, rel = line.split("\t", 1)
        size = int(size_text)
        if rel.startswith("/") or ".." in Path(rel).parts:
            skipped.append({"path": rel, "bytes": size, "reason": "unsafe path"})
        elif size > max_file_bytes:
            skipped.append({"path": rel, "bytes": size, "reason": f"larger than {max_file_bytes} bytes"})
        else:
            pull_file(m, f"{src}/{rel}", dst / rel)
            pulled.append({"path": rel, "bytes": size})
    return {"dir": str(dst), "pulled": pulled, "skipped": skipped}


def push_run_root(m: Machine, run_root: Path) -> dict:
    """Mirror an install.py run root at the same guest path, without any credential file."""
    cond = json.loads((run_root / "condition.json").read_text())
    if cond.get("auth", {}).get("mode") == "chatgpt-auth-json-copy":
        raise VMError("run root holds a copied auth.json; materialize without --codex-auth-file and use --codex-auth")
    excl = tuple(f"{d}/{f}" for d in ("codex-home",) for f in AUTH_FILES)
    return push_dir(m, run_root, str(run_root.resolve()), exclude_paths=excl)


# --------------------------------------------------------------------------- credentials


def push_codex_auth(m: Machine, guest_codex_home: str, master: Path) -> None:
    data = master.read_bytes()
    script = 'set -e; umask 077; cat > "$1/auth.json.tmp"; mv "$1/auth.json.tmp" "$1/auth.json"'
    proc = guest(m.name, ["sh", "-c", script, "sh", guest_codex_home], user=GUEST_USER, input=data, check=False)
    if proc.returncode != 0:
        raise VMError(f"could not install auth.json in {m.name} (exit {proc.returncode})")
    m.meta["auth"] = {"mode": "codex-auth-json-stream", "master": str(master), "guest_path": f"{guest_codex_home}/auth.json",
                      "sha256_at_copy": sha256_bytes(data)}
    m.save()


def sync_codex_auth_back(m: Machine) -> str:
    """Write a rotated guest auth.json back to the master, atomically, only if it changed
    and the master did not. The guest copy is held in memory only."""
    auth = m.meta.get("auth")
    if not auth:
        return "no auth pushed"
    proc = guest(m.name, ["cat", auth["guest_path"]], user=GUEST_USER, check=False)
    if proc.returncode != 0:
        result = "guest auth.json unreadable; master left unchanged"
    else:
        data = proc.stdout
        master = Path(auth["master"])
        if sha256_bytes(data) == auth["sha256_at_copy"]:
            result = "unchanged"
        elif sha256_file(master) != auth["sha256_at_copy"]:
            result = "CONFLICT: master and guest copy both changed; master left unchanged (run `codex login`)"
        else:
            try:
                json.loads(data)
            except ValueError:
                result = "guest auth.json is not valid JSON; master left unchanged"
            else:
                staging = master.with_name(master.name + ".cpph-sync")
                fd = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(staging, master)
                result = "refreshed copy written back to master"
    auth["sync_back"] = result
    m.save()
    return result


def secret_needles(master: Path) -> list[bytes]:
    """High-entropy strings from the auth file, for leak scanning. Never printed."""
    needles: set[str] = set()

    def walk(v) -> None:
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, str) and len(v) >= 24:
            needles.add(v)
            needles.update(p for p in v.split(".") if len(p) >= 24)

    try:
        walk(json.loads(master.read_bytes()))
    except (OSError, ValueError):
        return []
    return [n.encode() for n in needles]


def scan_for_secrets(root: Path, needles: list[bytes]) -> list[str]:
    hits = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            data = path.read_bytes()
            if any(n in data for n in needles):
                hits.append(str(path.relative_to(root)))
    return hits


# --------------------------------------------------------------------------- exec


def exec_in(m: Machine, argv: list[str], *, cwd: str, env: dict[str, str], timeout_s: float, stdout_path: Path,
            stderr_path: Path, user: str = GUEST_USER, kill_after_s: int = 30, label: str = "exec") -> dict:
    """Run argv in the guest under `env -i`, with a wall-clock limit enforced in the guest
    (timeout(1): TERM, then KILL after kill_after_s) and a host-side backstop."""
    env_args = [f"{k}={v}" for k, v in env.items()]
    cmd = ["timeout", "--kill-after", f"{kill_after_s}s", f"{timeout_s:g}s", "env", "-i", *env_args, *argv]
    stdout_path.parent.mkdir(parents=True, exist_ok=True)
    rec = {"label": label, "argv": argv, "cwd": cwd, "env": env, "user": user, "timeout_s": timeout_s,
           "stdout": str(stdout_path), "stderr": str(stderr_path), "started": now()}
    t0 = time.monotonic()
    backstop = False
    with open(stdout_path, "wb") as out, open(stderr_path, "wb") as err:
        proc = subprocess.Popen(guest_argv(m.name, cmd, user, cwd), stdin=subprocess.DEVNULL, stdout=out, stderr=err)
        try:
            rc = proc.wait(timeout=timeout_s + kill_after_s + 60)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            rc, backstop = None, True
    wall = time.monotonic() - t0
    rec.update({"ended": now(), "wall_s": round(wall, 3), "exit_code": rc,
                # timeout(1) exits 124 after TERM and 137 after KILL.
                "timed_out": backstop or (rc != 0 and wall >= timeout_s - 0.5), "host_backstop_kill": backstop})
    m.meta["execs"].append(rec)
    m.save()
    return rec


def env_from_condition(condition_json: Path) -> dict[str, str]:
    cond = json.loads(condition_json.read_text())
    env = {"PATH": GUEST_PATH}
    env.update(cond["env"])
    return env


# --------------------------------------------------------------------------- lifecycles


def run_agent(run_id: str, run_dir: Path, *, run_root: Path, workspace: Path, argv: list[str], env: dict[str, str],
              timeout_s: float, codex_auth: Path | None = None, cpus: int = DEFAULT_LIMITS["cpus"],
              memory_mib: int = DEFAULT_LIMITS["memory_mib"], pull_exclude: tuple[str, ...] = ("./build*",)) -> dict:
    """One agent run in a fresh machine. Returns the machine metadata (also in run_dir/vm.json).

    Outputs in run_dir: agent.stdout, agent.stderr, workspace/, codex-home/sessions/, vm.json.
    """
    fresh_golden()
    run_root, workspace = run_root.resolve(), workspace.resolve()
    needles = secret_needles(codex_auth) if codex_auth else []
    with session(run_id, run_dir, kind="run", cpus=cpus, memory_mib=memory_mib) as m:
        push_run_root(m, run_root)
        if run_root not in workspace.parents:
            push_dir(m, workspace, str(workspace))
        codex_home = env.get("CODEX_HOME")
        if codex_auth:
            if not codex_home:
                raise VMError("env has no CODEX_HOME for the auth file")
            push_codex_auth(m, codex_home, codex_auth)
        try:
            exec_in(m, argv, cwd=str(workspace), env=env, timeout_s=timeout_s,
                    stdout_path=run_dir / "agent.stdout", stderr_path=run_dir / "agent.stderr", label="agent")
        finally:
            # Auth first: a lost rotation would lock the owner out of Codex.
            if codex_auth:
                sync_codex_auth_back(m)
            pull_dir(m, str(workspace), run_dir / "workspace", exclude=pull_exclude)
            if codex_home and guest(m.name, ["test", "-d", f"{codex_home}/sessions"], check=False).returncode == 0:
                pull_dir(m, f"{codex_home}/sessions", run_dir / "codex-home" / "sessions")
    if needles:
        hits = scan_for_secrets(run_dir, needles)
        m.meta["secret_scan"] = {"files_scanned_root": str(run_dir), "hits": hits}
        m.save()
        if hits:
            raise VMError(f"credential material found in run dir files: {hits}")
    return m.meta


def evaluate(run_id: str, run_dir: Path, *, task: str, candidate: Path, out: Path, timeout_s: float = 7200,
             condition_state_paths: str | None = None, repo_paths: tuple[str, ...] = EVAL_REPO_PATHS,
             cpus: int = DEFAULT_LIMITS["cpus"], memory_mib: int = DEFAULT_LIMITS["memory_mib"],
             evaluator: str = "benchmark/private/evaluator/evaluate.py", extra_args: tuple[str, ...] = ()) -> dict:
    """Score one candidate in a fresh evaluator machine. Pushes the repository subset (with the
    private material) and the candidate, runs the evaluator as the guest user, pulls score.json.
    extra_args are appended to the evaluator command line (validate_task.py gate options)."""
    fresh_golden()
    repo = f"{GUEST_EVAL_ROOT}/repo"
    cand = f"{GUEST_EVAL_ROOT}/candidate"
    guest_out = f"{GUEST_EVAL_ROOT}/out/score.json"
    with session(run_id, run_dir, kind="eval", cpus=cpus, memory_mib=memory_mib) as m:
        guest(m.name, ["install", "-d", "-o", GUEST_USER, GUEST_EVAL_ROOT, repo, f"{GUEST_EVAL_ROOT}/out"])
        for rel in repo_paths:
            src = REPO_ROOT / rel
            if src.is_dir():
                push_dir(m, src, f"{repo}/{rel}", exclude=EVAL_EXCLUDE)
            elif src.is_file():
                guest(m.name, ["sh", "-c", 'mkdir -p "$(dirname "$1")" && cat > "$1"', "sh", f"{repo}/{rel}"],
                      user=GUEST_USER, input=src.read_bytes())
            else:
                raise VMError(f"{src} does not exist")
        push_dir(m, candidate, cand)
        argv = ["uv", "run", "--frozen", "python", evaluator, "--task", task, "--candidate", cand, "--out", guest_out]
        if condition_state_paths:
            argv += ["--condition-state-paths", condition_state_paths]
        argv += list(extra_args)
        env = {"PATH": GUEST_PATH, "HOME": f"/home/{GUEST_USER}", **UV_ENV}
        rec = exec_in(m, argv, cwd=repo, env=env, timeout_s=timeout_s, stdout_path=run_dir / "evaluator.stdout",
                      stderr_path=run_dir / "evaluator.stderr", label="evaluator")
        if guest(m.name, ["test", "-f", guest_out], check=False).returncode == 0:
            pull_file(m, guest_out, out)
            m.meta["score_json"] = str(out)
        else:
            m.meta["score_json"] = None
        guest_logs = f"{GUEST_EVAL_ROOT}/out/score.logs"  # the evaluator's default --log-dir for guest_out
        if guest(m.name, ["test", "-d", guest_logs], check=False).returncode == 0:
            m.meta["evaluator_logs"] = pull_dir_capped(m, guest_logs, out.with_suffix(".logs"), EVAL_LOG_FILE_CAP)
        m.meta["evaluator_exit"] = rec["exit_code"]
        m.save()
    return m.meta


def gc(prefixes: tuple[str, ...] = tuple(PREFIXES.values())) -> list[str]:
    """Delete leftover run/eval/test containers. Runs alone (exclusive lock)."""
    deleted = []
    with exclusive_lock():
        for rec in machines():
            name = rec.get("name", "")
            if name.startswith(prefixes):
                incus("delete", "-f", name, check=False, timeout=300)
                deleted.append(name)
    return deleted


# --------------------------------------------------------------------------- verification and timing


@contextlib.contextmanager
def host_listener() -> Iterator[int]:
    """A TCP listener on all host interfaces, so a blocked connection is a firewall effect,
    not an absent service."""
    srv = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    srv.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("::", 0))
    srv.listen(16)
    srv.settimeout(0.5)
    stop = threading.Event()

    def serve() -> None:
        while not stop.is_set():
            try:
                conn, _ = srv.accept()
                conn.settimeout(2)
                conn.recv(4096)
                conn.sendall(b"HTTP/1.0 200 OK\r\n\r\nhost-listener\n")
                conn.close()
            except OSError:
                pass

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    try:
        yield srv.getsockname()[1]
    finally:
        stop.set()
        srv.close()
        t.join(timeout=2)


def verify(run_dir: Path, *, with_auth: Path | None, condition: str = "none") -> int:
    """Materialize a condition with install.py, start a fresh run machine, and run
    verify_isolation.sh in it as the agent would run."""
    run_id = "verify-" + datetime.now().strftime("%Y%m%d-%H%M%S")
    run_root = runs_root() / run_id
    subprocess.run([sys.executable, str(REPO_ROOT / "experiment/baselines/install.py"), "--condition", condition,
                    "--host", "codex", "--run-root", str(run_root)], check=True, stdout=subprocess.DEVNULL)
    (run_root / "workspace").mkdir()
    exp = lock()["expect_versions"]
    v4, v6 = host_addresses()
    needles = secret_needles(with_auth) if with_auth else []
    with host_listener() as port:
        control = [ip for ip in v4 + [f"[{a}]" for a in v6]
                   if subprocess.run(["curl", "-s", "-m", "3", "-o", "/dev/null", "-w", "%{http_code}", f"http://{ip}:{port}/"],
                                     capture_output=True, text=True).stdout == "200"]
        with session(run_id, run_dir, kind="test") as m:
            push_run_root(m, run_root)
            push_dir(m, HERE, "/opt/cpph-verify", exclude=("__pycache__",))
            env = env_from_condition(run_root / "condition.json")
            if with_auth:
                push_codex_auth(m, env["CODEX_HOME"], with_auth)
            env.update({f"EXPECT_{k.upper()}": v for k, v in exp.items()})
            probes = host_config().get("probe_addresses", [])
            env.update({"RUN_ROOT": str(run_root), "HOST_IPS": " ".join(v4 + v6), "PROBE_IPS": " ".join(probes),
                        "LIMIT_CPUSET": m.meta["limits"]["cpuset"],
                        "HOST_PORT": str(port), "LIMIT_CPUS": str(m.meta["limits"]["cpus"]),
                        "LIMIT_MEMORY_MIB": str(m.meta["limits"]["memory_mib"]), "CHECK_AUTH": "1" if with_auth else "0"})
            rec = exec_in(m, ["bash", "/opt/cpph-verify/verify_isolation.sh"], cwd=str(run_root / "workspace"), env=env,
                          timeout_s=600, stdout_path=run_dir / "verify.stdout", stderr_path=run_dir / "verify.stderr",
                          label="verify")
            if with_auth:
                print("auth sync:", sync_codex_auth_back(m))
    print(f"host-side control: listener port {port} reachable from the host on {control}")
    sys.stdout.write((run_dir / "verify.stdout").read_text())
    err = (run_dir / "verify.stderr").read_text().strip()
    if err:
        print("--- stderr\n" + err)
    if needles:
        hits = scan_for_secrets(run_dir, needles) + scan_for_secrets(run_root, needles)
        print(f"secret scan of {run_dir} and {run_root}: {len(hits)} hits {hits}")
    print(f"create {m.meta['durations_s']['create_total']}s, destroy {m.meta['durations_s']['destroy']}s, "
          f"exit {rec['exit_code']}")
    import shutil
    shutil.rmtree(run_root, ignore_errors=True)
    return 0 if rec["exit_code"] == 0 else 1


def time_create(n: int, run_dir: Path) -> dict:
    results: dict[str, list[dict]] = {"launch": []}
    for i in range(n):
        d = run_dir / f"launch-{i}"
        with session(f"timing-{i}", d, kind="test") as m:
            pass
        results["launch"].append({**m.meta["durations_s"]})
    (run_dir / "time-create.json").write_text(json.dumps(results, indent=2) + "\n")
    return results


# --------------------------------------------------------------------------- CLI


def parse_env(pairs: list[str]) -> dict[str, str]:
    env = {}
    for p in pairs:
        k, sep, v = p.partition("=")
        if not sep:
            raise SystemExit(f"--env expects KEY=VALUE, got {p!r}")
        env[k] = v
    return env


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def limits(p: argparse.ArgumentParser) -> None:
        p.add_argument("--cpus", type=int, default=DEFAULT_LIMITS["cpus"])
        p.add_argument("--memory-mib", type=int, default=DEFAULT_LIMITS["memory_mib"])

    p = sub.add_parser("create")
    p.add_argument("--run-dir", type=Path, required=True)
    p.add_argument("--run-id", required=True)
    p.add_argument("--kind", choices=sorted(PREFIXES), default="run")
    p.add_argument("--cpuset", default=None, help="CPU set (default: the eval set); no locks are taken")
    limits(p)
    p = sub.add_parser("push")
    p.add_argument("--run-dir", type=Path, required=True)
    p.add_argument("src", type=Path)
    p.add_argument("dst")
    p = sub.add_parser("push-run-root")
    p.add_argument("--run-dir", type=Path, required=True)
    p.add_argument("run_root", type=Path)
    p = sub.add_parser("push-auth")
    p.add_argument("--run-dir", type=Path, required=True)
    p.add_argument("--codex-home", required=True, help="guest CODEX_HOME")
    p.add_argument("--codex-auth", type=Path, default=Path.home() / ".codex/auth.json")
    p = sub.add_parser("exec")
    p.add_argument("--run-dir", type=Path, required=True)
    p.add_argument("--cwd", required=True)
    p.add_argument("--timeout", type=float, required=True)
    p.add_argument("--env", action="append", default=[])
    p.add_argument("--condition-json", type=Path)
    p.add_argument("--label", default="exec")
    p.add_argument("argv", nargs=argparse.REMAINDER)
    p = sub.add_parser("pull")
    p.add_argument("--run-dir", type=Path, required=True)
    p.add_argument("src")
    p.add_argument("dst", type=Path)
    p = sub.add_parser("sync-auth")
    p.add_argument("--run-dir", type=Path, required=True)
    p = sub.add_parser("destroy")
    p.add_argument("--run-dir", type=Path, required=True)
    p = sub.add_parser("run")
    p.add_argument("--run-dir", type=Path, required=True)
    p.add_argument("--run-id", required=True)
    p.add_argument("--run-root", type=Path, required=True)
    p.add_argument("--workspace", type=Path, required=True)
    p.add_argument("--condition-json", type=Path, required=True)
    p.add_argument("--timeout", type=float, required=True)
    p.add_argument("--codex-auth", type=Path)
    limits(p)
    p.add_argument("argv", nargs=argparse.REMAINDER)
    p = sub.add_parser("evaluate")
    p.add_argument("--run-dir", type=Path, required=True)
    p.add_argument("--run-id", required=True)
    p.add_argument("--task", required=True)
    p.add_argument("--candidate", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--condition-state-paths")
    p.add_argument("--timeout", type=float, default=7200)
    limits(p)
    p = sub.add_parser("verify")
    p.add_argument("--run-dir", type=Path, default=None)
    p.add_argument("--condition", default="none")
    p.add_argument("--with-auth", nargs="?", const=Path.home() / ".codex/auth.json", type=Path, default=None)
    p = sub.add_parser("time-create")
    p.add_argument("--n", type=int, default=3)
    p.add_argument("--run-dir", type=Path, default=None)
    sub.add_parser("refresh-golden", help="re-import the golden image from the sha256-checked file (once per batch)")
    sub.add_parser("gc")
    sub.add_parser("list")
    a = ap.parse_args(argv)

    def strip_dashes(v: list[str]) -> list[str]:
        return v[1:] if v and v[0] == "--" else v

    try:
        if a.cmd == "create":
            m = create(a.run_id, a.run_dir, kind=a.kind, cpus=a.cpus, memory_mib=a.memory_mib, cpuset=a.cpuset)
            print(json.dumps({"machine": m.name, "durations_s": m.meta["durations_s"]}))
        elif a.cmd == "push":
            print(json.dumps(push_dir(Machine.load(a.run_dir), a.src, a.dst)))
        elif a.cmd == "push-run-root":
            print(json.dumps(push_run_root(Machine.load(a.run_dir), a.run_root)))
        elif a.cmd == "push-auth":
            push_codex_auth(Machine.load(a.run_dir), a.codex_home, a.codex_auth)
            print("auth.json installed (0600)")
        elif a.cmd == "exec":
            m = Machine.load(a.run_dir)
            env = env_from_condition(a.condition_json) if a.condition_json else {"PATH": GUEST_PATH}
            env.update(parse_env(a.env))
            n = len(m.meta["execs"])
            rec = exec_in(m, strip_dashes(a.argv), cwd=a.cwd, env=env, timeout_s=a.timeout, label=a.label,
                          stdout_path=a.run_dir / f"exec-{n}.stdout", stderr_path=a.run_dir / f"exec-{n}.stderr")
            print(json.dumps({k: rec[k] for k in ("exit_code", "timed_out", "wall_s", "stdout", "stderr")}))
            return 0 if rec["exit_code"] == 0 else 1
        elif a.cmd == "pull":
            print(json.dumps(pull_dir(Machine.load(a.run_dir), a.src, a.dst)))
        elif a.cmd == "sync-auth":
            print(sync_codex_auth_back(Machine.load(a.run_dir)))
        elif a.cmd == "destroy":
            m = Machine.load(a.run_dir)
            destroy(m)
            print(json.dumps({"machine": m.name, "destroy_s": m.meta["durations_s"]["destroy"]}))
        elif a.cmd == "run":
            meta = run_agent(a.run_id, a.run_dir, run_root=a.run_root, workspace=a.workspace,
                             argv=strip_dashes(a.argv), env=env_from_condition(a.condition_json), timeout_s=a.timeout,
                             codex_auth=a.codex_auth, cpus=a.cpus, memory_mib=a.memory_mib)
            agent = next(e for e in meta["execs"] if e["label"] == "agent")
            print(json.dumps({"machine": meta["machine"], "exit_code": agent["exit_code"], "timed_out": agent["timed_out"],
                              "agent_wall_s": agent["wall_s"], "durations_s": meta["durations_s"],
                              "auth": meta.get("auth", {}).get("sync_back")}))
        elif a.cmd == "evaluate":
            meta = evaluate(a.run_id, a.run_dir, task=a.task, candidate=a.candidate, out=a.out, timeout_s=a.timeout,
                            condition_state_paths=a.condition_state_paths, cpus=a.cpus, memory_mib=a.memory_mib)
            print(json.dumps({"score_json": meta["score_json"], "evaluator_exit": meta["evaluator_exit"]}))
            return 0 if meta["score_json"] else 1
        elif a.cmd == "verify":
            run_dir = a.run_dir or export_dir() / "verify" / datetime.now().strftime("%Y%m%d-%H%M%S")
            return verify(run_dir, with_auth=a.with_auth, condition=a.condition)
        elif a.cmd == "time-create":
            run_dir = a.run_dir or export_dir() / "timing" / datetime.now().strftime("%Y%m%d-%H%M%S")
            print(json.dumps(time_create(a.n, run_dir), indent=1))
        elif a.cmd == "refresh-golden":
            print(json.dumps(refresh_golden(), indent=2))
        elif a.cmd == "gc":
            print(json.dumps({"deleted": gc()}))
        elif a.cmd == "list":
            for rec in machines():
                print(rec.get("name"), rec.get("status"), (rec.get("config") or {}).get("limits.cpu"))
    except VMError as exc:
        print(f"runvm: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
