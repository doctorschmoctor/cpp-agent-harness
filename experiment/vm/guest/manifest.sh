#!/bin/bash
# Print the golden image manifest (exact installed versions) as JSON. Runs as root in the guest.
# Usage: manifest.sh <provision.env>
set -euo pipefail
export PROVISION_ENV="${1:-}"
exec python3 - <<'PY'
import hashlib, json, os, platform, re, subprocess

def out(*argv):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=60)
        return (p.stdout + p.stderr).strip()
    except Exception as exc:  # noqa: BLE001 - manifest records failures verbatim
        return f"ERROR: {exc}"

def first(*argv):
    return out(*argv).splitlines()[0] if out(*argv) else ""

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

env = {}
if os.environ.get("PROVISION_ENV") and os.path.exists(os.environ["PROVISION_ENV"]):
    for line in open(os.environ["PROVISION_ENV"]):
        k, _, v = line.strip().partition("=")
        if k:
            env[k] = v.strip("'")

os_release = dict(
    (k, v.strip('"')) for k, _, v in (l.strip().partition("=") for l in open("/etc/os-release")) if k
)
dpkg = {}
for line in out("dpkg-query", "-W", "-f=${Package}\t${Version}\t${Architecture}\n").splitlines():
    name, ver, arch = line.split("\t")
    dpkg[name] = f"{ver} {arch}"

codex_js = os.path.realpath("/usr/local/bin/codex")
codex_native = out("bash", "-c", "find /usr/local/lib/node_modules/@openai -type f -name codex -perm -u+x | head -1")
uv_env = dict(os.environ, UV_PYTHON_INSTALL_DIR="/opt/uv/python", UV_CACHE_DIR="/opt/uv/cache")
uv_py = subprocess.run(["uv", "python", "find", env.get("UV_PYTHON", "3.15")], capture_output=True, text=True, env=uv_env).stdout.strip()

manifest = {
    "schema": 1,
    "os_release": {k: os_release.get(k) for k in ("PRETTY_NAME", "VERSION_ID", "VERSION_CODENAME")},
    "kernel_at_build": platform.release(),
    "apt_snapshot": env.get("APT_SNAPSHOT"),
    "tools": {
        "clang": first("clang", "--version"),
        "clang_target": out("bash", "-c", "clang -v 2>&1 | grep -E '^(Target|Selected GCC)'"),
        "cc": os.path.realpath("/usr/bin/cc"),
        "c++": os.path.realpath("/usr/bin/c++"),
        "libstdc++": dpkg.get("libstdc++-13-dev"),
        "cmake": first("cmake", "--version"),
        "make": first("make", "--version"),
        "git": first("git", "--version"),
        "python3": first("python3", "--version"),
        "python_uv": out(uv_py, "--version") if uv_py else "missing",
        "python_uv_path": uv_py,
        "uv": first("uv", "--version"),
        "node": first("node", "--version"),
        "npm": first("npm", "--version"),
        "codex": first("codex", "--version"),
        "valgrind": first("valgrind", "--version"),
        "heaptrack": first("heaptrack", "--version"),
        "nft": first("nft", "--version"),
    },
    "codex": {
        "launcher": codex_js,
        "native_binary": codex_native,
        "native_sha256": sha256(codex_native) if codex_native and os.path.isfile(codex_native) else None,
        "npm_ls": json.loads(out("npm", "ls", "-g", "--prefix", "/usr/local", "--json", "--depth", "1") or "{}"),
    },
    "downloads": {k: env.get(k) for k in sorted(env) if re.match(r"(CMAKE|NODE|UV)_(URL|SHA256|VERSION)$", k)},
    "uv_lock_sha256": sha256("/root/cpph-build/uvwarm/uv.lock") if os.path.exists("/root/cpph-build/uvwarm/uv.lock") else None,
    "setuid_files": sorted(out("bash", "-c", "find / -xdev -perm -4000 -type f 2>/dev/null").splitlines()),
    "users_with_shell": sorted(
        l.split(":")[0] for l in open("/etc/passwd") if not l.rstrip().endswith(("nologin", "false", "sync"))
    ),
    "dpkg": dpkg,
}
print(json.dumps(manifest, indent=2, sort_keys=False))
PY
