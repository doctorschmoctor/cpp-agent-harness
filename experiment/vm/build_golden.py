"""Build the golden OrbStack machine from golden.lock.json, export it, and re-import it.

One command rebuilds everything:

    uv run python experiment/vm/build_golden.py [--force]

Steps: create an isolated, network-isolated ubuntu:24.04 arm64 build machine; run
guest/provision.sh as root (pinned apt snapshot, checksummed downloads, Codex from npm
with registry integrity checked); write the installed versions to golden.manifest.json;
stop and export the machine to <export_dir>/cpph-golden-<date>-<lock8>.tar.zst; delete
the build machine; import the exported file as `cpph-golden` (so the machine runs clone
from is exactly the file); record file, sha256, and machine id in golden.image.json.
The build log goes to <export_dir>/build-<stamp>.log, outside the repository.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import runvm  # noqa: E402

HERE = runvm.HERE


def provision_env(lk: dict) -> str:
    pkgs = " ".join(f"{p}={v}" if v != "*" else p for p, v in lk["apt_packages"].items())
    codex = lk["npm_global"]["@openai/codex"]
    env = {
        "APT_SNAPSHOT": lk["apt_snapshot"], "APT_PKGS": pkgs, "GUEST_USER": lk["guest_user"],
        "CODEX_VERSION": codex["version"], "CODEX_INTEGRITY": codex["integrity"],
        "CODEX_PLATFORM_PACKAGE": codex["platform_package"], "CODEX_PLATFORM_INTEGRITY": codex["platform_integrity"],
        "UV_PYTHON": lk["uv_python"],
    }
    for name, d in lk["downloads"].items():
        env.update({f"{name.upper()}_URL": d["url"], f"{name.upper()}_SHA256": d["sha256"], f"{name.upper()}_VERSION": d["version"]})
    return "".join(f"{k}={shlex.quote(v)}\n" for k, v in env.items())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="replace an existing golden machine")
    a = ap.parse_args(argv)
    lk = runvm.lock()
    version = subprocess.run(["orbctl", "version"], capture_output=True, text=True).stdout
    if f"Version: {lk['orbstack_version']} " not in version:
        print(f"warning: OrbStack is not {lk['orbstack_version']}:\n{version}", file=sys.stderr)
    build, golden = lk["build_machine"], lk["golden_machine"]
    export_dir = Path(lk["export_dir"])
    export_dir.mkdir(parents=True, exist_ok=True)
    for name in (build, golden):
        if runvm.machine_record(name) is not None:
            if not a.force:
                print(f"{name} exists; pass --force to rebuild", file=sys.stderr)
                return 1
            runvm.orbctl("delete", "-f", name)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lock_sha = runvm.sha256_file(runvm.LOCK_PATH)
    log_path = export_dir / f"build-{stamp}.log"
    work = export_dir / f"build-{stamp}"
    m = runvm.Machine(build, "golden-build", "build", work, {"transfers": [], "execs": [], "timestamps": {}, "durations_s": {}})
    t0 = time.monotonic()
    print(f"creating {build} ({lk['distro']}, isolated)")
    runvm.orbctl("create", "--isolated", "--isolate-network", "-a", lk["arch"], "-u", lk["guest_user"], lk["distro"], build,
                 timeout=900)
    try:
        staging = work / "cpph-build"
        staging.mkdir(parents=True)
        for f in (HERE / "guest").iterdir():
            (staging / f.name).write_bytes(f.read_bytes())
        (staging / "provision.env").write_text(provision_env(lk))
        (staging / "uvwarm").mkdir()
        for rel in lk["uv_prewarm"]:
            (staging / "uvwarm" / rel).write_bytes((runvm.REPO_ROOT / rel).read_bytes())
        runvm.push_dir(m, staging, "/root/cpph-build", owner="root")
        print(f"provisioning (log: {log_path})")
        with open(log_path, "wb") as log:
            rc = subprocess.run(runvm.guest_argv(build, ["bash", "/root/cpph-build/provision.sh"]), stdout=log,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL).returncode
        if rc != 0:
            print(f"provision.sh failed ({rc}); tail of {log_path}:", file=sys.stderr)
            print("\n".join(log_path.read_text(errors="replace").splitlines()[-25:]), file=sys.stderr)
            return 1
        manifest = json.loads(runvm.guest(build, ["cat", "/etc/cpph/image-manifest.json"]).stdout)
        manifest["lock_sha256"] = lock_sha
        (HERE / "golden.manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        t_prov = time.monotonic()

        runvm.orbctl("stop", build)
        image = export_dir / f"cpph-golden-{stamp[:8]}-{lock_sha[:8]}.tar.zst"
        image.unlink(missing_ok=True)
        print(f"exporting to {image}")
        runvm.orbctl("export", build, str(image), timeout=1800)
        t_export = time.monotonic()
        image_sha = runvm.sha256_file(image)
    finally:
        runvm.orbctl("delete", "-f", build, check=False)

    print(f"importing as {golden}")
    t_imp0 = time.monotonic()
    runvm.orbctl("import", "-n", golden, str(image), timeout=1800)
    t_imp = time.monotonic() - t_imp0
    rec = runvm.machine_record(golden) or {}
    if rec.get("state") != "stopped":
        runvm.orbctl("stop", golden)
        rec = runvm.machine_record(golden) or {}
    cfg = rec.get("config", {})
    if not (cfg.get("isolated") and cfg.get("isolate_network")):
        print(f"imported {golden} is not isolated: {cfg}", file=sys.stderr)
        return 1
    record = {
        "file": str(image), "sha256": image_sha, "bytes": image.stat().st_size, "built_at": stamp,
        "lock_sha256": lock_sha, "golden_machine": golden, "golden_machine_id": rec.get("id"),
        "golden_machine_config": cfg, "build_log": str(log_path),
        "durations_s": {"create_and_provision": round(t_prov - t0, 1), "export": round(t_export - t_prov, 1),
                        "import": round(t_imp, 1)},
    }
    runvm.IMAGE_RECORD.write_text(json.dumps(record, indent=2) + "\n")
    print(json.dumps(record, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
