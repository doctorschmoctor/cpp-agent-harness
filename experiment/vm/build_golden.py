"""Build the x86-64 golden image from golden.lock.json with Incus, export it, and import it.

One command rebuilds everything:

    uv run python experiment/vm/build_golden.py [--force]

Steps: launch a build container from the lock's `distro` (images:ubuntu/noble/amd64, an
unpinned linuxcontainers.org build whose fingerprint is recorded) on the cpph pool and
firewalled bridge; push guest/ (with egress.nft filled in from host/host.json),
provision.env (from the lock), and uvwarm/ (pyproject.toml, uv.lock); run
guest/provision.sh as root (pinned apt snapshot, checksummed downloads, Codex from npm with
registry integrity checked); write the installed versions to golden.manifest.json; stop
and publish the container as a zstd image; export it to
<export_dir>/cpph-golden-amd64-<date>-<lock8>.tar.zst (the file's sha256 is the Incus image
fingerprint); delete the build container and the published image; import the exported file
under the golden alias (this counts as the first refresh, see runvm.py refresh-golden);
record file and sha256 in golden.image.json.
The build log goes to <export_dir>/build-<stamp>.log, outside the repository.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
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
        "GUEST_UID": str(lk["guest_uid"]),
        "CODEX_VERSION": codex["version"], "CODEX_INTEGRITY": codex["integrity"],
        "CODEX_PLATFORM_PACKAGE": codex["platform_package"], "CODEX_PLATFORM_INTEGRITY": codex["platform_integrity"],
        "UV_PYTHON": lk["uv_python"],
    }
    for name, d in lk["downloads"].items():
        env.update({f"{name.upper()}_URL": d["url"], f"{name.upper()}_SHA256": d["sha256"], f"{name.upper()}_VERSION": d["version"]})
    return "".join(f"{k}={shlex.quote(v)}\n" for k, v in env.items())


def egress_nft(hc: dict) -> str:
    text = (HERE / "guest" / "egress.nft").read_text()
    text = text.replace("@GATEWAY@", hc["gateway"]).replace("@EXTRA_BLOCKED_V4@", ", ".join(hc["extra_blocked_v4"]))
    if "@" in re.sub(r"@host[46]", "", text):
        raise SystemExit("egress.nft has an unfilled placeholder")
    return text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="replace an existing build container")
    a = ap.parse_args(argv)
    lk, hc = runvm.lock(), runvm.host_config()
    build = lk["build_machine"]
    export_dir = runvm.export_dir()
    export_dir.mkdir(parents=True, exist_ok=True)
    if runvm.machine_record(build) is not None:
        if not a.force:
            print(f"{build} exists; pass --force to rebuild", file=sys.stderr)
            return 1
        runvm.incus("delete", "-f", build)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lock_sha = runvm.sha256_file(runvm.LOCK_PATH)
    log_path = export_dir / f"build-{stamp}.log"
    work = export_dir / f"build-{stamp}"
    m = runvm.Machine(build, "golden-build", "build", work, {"transfers": [], "execs": [], "timestamps": {}, "durations_s": {}})
    t0 = time.monotonic()
    print(f"launching {build} from {lk['distro']}")
    runvm.incus("launch", lk["distro"], build, "-s", hc["storage_pool"], "-n", hc["network"], timeout=1800)
    published = None
    try:
        base_image = runvm.instance_info(build).get("config", {}).get("volatile.base_image")
        deadline = time.monotonic() + 120
        while runvm.guest(build, ["sh", "-c", "ip -4 -o addr show dev eth0 | grep -q inet"], check=False).returncode:
            if time.monotonic() > deadline:
                raise runvm.VMError(f"{build} got no IPv4 address")
            time.sleep(0.5)
        staging = work / "cpph-build"
        staging.mkdir(parents=True)
        for f in (HERE / "guest").iterdir():
            (staging / f.name).write_bytes(f.read_bytes())
        (staging / "egress.nft").write_text(egress_nft(hc))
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
        manifest["base_image"] = {"source": lk["distro"], "fingerprint": base_image}
        (HERE / "golden.manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        t_prov = time.monotonic()

        runvm.incus("stop", build, timeout=300)
        out = runvm.incus("publish", build, "--compression", "zstd", timeout=3600).stdout.decode()
        fp = re.search(r"fingerprint: ([0-9a-f]{64})", out)
        if not fp:
            raise runvm.VMError(f"no fingerprint in publish output: {out[-300:]}")
        published = fp.group(1)
        image = export_dir / f"cpph-golden-{lk['arch']}-{stamp[:8]}-{lock_sha[:8]}.tar.zst"
        image.unlink(missing_ok=True)
        print(f"exporting to {image}")
        with tempfile.TemporaryDirectory(dir=export_dir) as tmp:
            runvm.incus("image", "export", published, tmp + "/", timeout=1800)
            files = list(Path(tmp).iterdir())
            if len(files) != 1:
                raise runvm.VMError(f"expected one unified image file, got {[f.name for f in files]}")
            shutil.move(str(files[0]), image)
        t_export = time.monotonic()
        image_sha = runvm.sha256_file(image)
        if image_sha != published:
            raise runvm.VMError(f"exported file sha256 {image_sha} != published fingerprint {published}")
    finally:
        runvm.incus("delete", "-f", build, check=False)
        if published:
            runvm.incus("image", "delete", published, check=False)

    record = {
        "file": str(image), "sha256": image_sha, "bytes": image.stat().st_size, "built_at": stamp, "arch": lk["arch"],
        "backend": "incus", "base_image": {"source": lk["distro"], "fingerprint": base_image},
        "lock_sha256": lock_sha, "golden_alias": hc["golden_alias"], "build_log": str(log_path),
        "durations_s": {"launch_and_provision": round(t_prov - t0, 1), "publish_and_export": round(t_export - t_prov, 1)},
    }
    print(f"importing as {hc['golden_alias']}")
    with runvm.exclusive_lock():
        refresh = runvm.import_golden(record)  # also records the first refresh
    record["file"] = image.name  # golden_image() resolves it inside export_dir
    record["build_log"] = log_path.name
    record["release"] = None  # set after uploading; see fetch_golden.py
    record["durations_s"]["import"] = refresh["seconds"]
    runvm.IMAGE_RECORD.write_text(json.dumps(record, indent=2) + "\n")
    print(json.dumps(record, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
