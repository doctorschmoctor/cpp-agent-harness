"""Materialize one experimental condition's baseline files into an isolated run root.

The script copies pinned upstream files out of the local baseline cache. It reads
them from Git objects at the SHA in pins.json, so the cache's working tree state
does not matter. The one exception is GSD Core: its official installer runs from
an integrity-checked npm tarball whose gitHead is the pinned tag. The script never
fetches anything from the network.

Layout created under --run-root (which must lie outside this repository):

    home/          per-run HOME (Codex reads ~/.agents/skills; GSD writes ~/.gsd)
    codex-home/    per-run CODEX_HOME            (host = codex)
    claude-config/ per-run CLAUDE_CONFIG_DIR     (host = claude-code)
    tmp/           per-run TMPDIR
    licenses/      upstream license files of the materialized baseline
    condition.json what the runner needs: env, argv, prompt prefix, state paths, file manifest

Credentials: with --codex-auth-file, the file is copied to codex-home/auth.json
(mode 0600), and its contents are never read or printed. Claude Code
credentials are never written to disk. The runner passes
CLAUDE_CODE_OAUTH_TOKEN in the environment at launch.

Usage:
    uv run python experiment/baselines/install.py --condition superpowers \
        --host codex --run-root /private/tmp/cpph-runs/<run_id> [--codex-auth-file ~/.codex/auth.json]
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
DEFAULT_CACHE = REPO_ROOT.parent / "baseline-cache"
PINS_PATH = HERE / "pins.json"
CONDITIONS = ("none", "pstack", "superpowers", "mattpocock-skills", "gsd-core")
HOSTS = ("codex", "claude-code")


class InstallError(Exception):
    pass


def load_pins() -> dict:
    return json.loads(PINS_PATH.read_text())


def git(cache_repo: Path, *args: str) -> bytes:
    proc = subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-C", str(cache_repo), *args],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise InstallError(f"git {' '.join(args)} failed in {cache_repo}: {proc.stderr.decode().strip()}")
    return proc.stdout


def copy_from_git(cache_repo: Path, sha: str, src: str, dst: Path, expected_tree: str | None) -> list[Path]:
    """Copy `src` (file or directory) at `sha` to `dst`; return the written files."""
    object_id = git(cache_repo, "rev-parse", f"{sha}:{src}").decode().strip()
    if expected_tree is not None and object_id != expected_tree:
        raise InstallError(f"{cache_repo.name}:{src} at {sha} is {object_id}, pins.json expects {expected_tree}")
    archive = git(cache_repo, "archive", "--format=tar", sha, "--", src)
    written: list[Path] = []
    prefix = src.rstrip("/")
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for member in tar.getmembers():
            if not (member.isfile() or member.issym()):
                continue
            if member.name == prefix:
                rel = Path(Path(prefix).name)
                target = dst
            else:
                rel = Path(member.name).relative_to(prefix)
                target = dst / rel
            if ".." in rel.parts or rel.is_absolute():
                raise InstallError(f"unsafe path in archive: {member.name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            if member.issym():
                raise InstallError(f"symlink in pinned tree is not supported: {member.name}")
            data = tar.extractfile(member).read()
            target.write_bytes(data)
            if member.mode & 0o111:
                target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            written.append(target)
    if not written:
        raise InstallError(f"nothing copied for {cache_repo.name}:{src}")
    return written


def verify_tarball(path: Path, integrity: str) -> None:
    algo, _, expected = integrity.partition("-")
    if algo != "sha512":
        raise InstallError(f"unsupported integrity algorithm {algo}")
    actual = base64.b64encode(hashlib.sha512(path.read_bytes()).digest()).decode()
    if actual != expected:
        raise InstallError(f"{path} integrity mismatch")


def node_major() -> int:
    node = shutil.which("node")
    if node is None:
        raise InstallError("GSD Core needs Node.js on PATH; none found")
    out = subprocess.run([node, "--version"], capture_output=True, text=True, check=True).stdout.strip()
    match = re.match(r"v(\d+)", out)
    if not match:
        raise InstallError(f"cannot parse node version {out!r}")
    return int(match.group(1))


def run_gsd_installer(op: dict, cache: Path, dirs: dict[str, Path], host: str) -> str:
    tarball = cache / op["tarball"]
    verify_tarball(tarball, op["integrity"])
    if node_major() < op["node_min_major"]:
        raise InstallError(f"GSD Core {op['version']} requires node >= {op['node_min_major']}")
    unpack = dirs["run_root"] / "upstream" / "gsd-core"
    if unpack.exists():
        shutil.rmtree(unpack)
    unpack.mkdir(parents=True)
    with tarfile.open(tarball) as tar:
        tar.extractall(unpack, filter="data")
    package = unpack / "package"
    gitHead = json.loads((package / "package.json").read_text()).get("gitHead")
    if gitHead is not None and gitHead != op["git_head"]:
        raise InstallError(f"tarball gitHead {gitHead} != pinned {op['git_head']}")
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(dirs["home"]),
        "TMPDIR": str(dirs["tmp"]),
    }
    if host == "codex":
        env["CODEX_HOME"] = str(dirs["codex_home"])
        argv = ["--codex", "--global", "--config-dir", str(dirs["codex_home"])]
    else:
        env["CLAUDE_CONFIG_DIR"] = str(dirs["claude_config"])
        argv = ["--claude", "--global", "--config-dir", str(dirs["claude_config"])]
    cmd = ["node", str(package / "bin" / "install.js"), *argv, "--no-legacy-cleanup"]
    proc = subprocess.run(
        cmd, env=env, cwd=dirs["tmp"], stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False
    )
    log = dirs["run_root"] / "gsd-install.log"
    log.write_text(proc.stdout + proc.stderr)
    if proc.returncode != 0:
        raise InstallError(f"GSD installer exited {proc.returncode}; see {log}")
    return " ".join(cmd)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_run_root(run_root: Path) -> None:
    resolved = run_root.resolve()
    if resolved == REPO_ROOT or REPO_ROOT in resolved.parents:
        raise InstallError("--run-root must be outside the repository (credentials and upstream code live there)")
    if "results" in resolved.parts:
        raise InstallError("--run-root must not be under a results/ directory")


class _KeepUnknown(dict):
    """Leave runner-owned placeholders such as {workspace} for the runner to fill."""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def expand(template: str, dirs: dict[str, Path]) -> str:
    return template.format_map(_KeepUnknown({k: str(v) for k, v in dirs.items()}))


def materialize(condition: str, host: str, run_root: Path, cache: Path, codex_auth: Path | None, force: bool) -> dict:
    pins = load_pins()
    host_pin = pins["hosts"][host]
    check_run_root(run_root)
    if codex_auth is not None and host != "codex":
        raise InstallError("--codex-auth-file only applies to --host codex")
    if codex_auth is not None and not codex_auth.is_file():
        raise InstallError(f"--codex-auth-file {codex_auth} is not a file")
    if run_root.exists() and any(run_root.iterdir()):
        if not force:
            raise InstallError(f"{run_root} is not empty; pass --force to recreate it")
        shutil.rmtree(run_root)
    dirs = {
        "run_root": run_root,
        "home": run_root / "home",
        "tmp": run_root / "tmp",
        "codex_home": run_root / "codex-home",
        "claude_config": run_root / "claude-config",
        "licenses": run_root / "licenses",
    }
    for key in ("home", "tmp", "licenses"):
        dirs[key].mkdir(parents=True, exist_ok=True)
    dirs["codex_home" if host == "codex" else "claude_config"].mkdir(parents=True, exist_ok=True)
    # Same neutral Git identity for every condition; the per-run HOME hides the user's ~/.gitconfig.
    (dirs["home"] / ".gitconfig").write_text(
        "[user]\n\tname = cpph-agent\n\temail = cpph-agent@localhost\n[init]\n\tdefaultBranch = main\n"
    )

    record: dict = {
        "condition": condition,
        "host": host,
        "host_pin": host_pin,
        "run_root": str(run_root),
        "env": {k: expand(v, dirs) for k, v in host_pin["env"].items()},
        "env_from_runner": host_pin.get("env_from_runner", []),
        "argv": [expand(a, dirs) for a in host_pin["argv"]],
        "prompt_prefix": "",
        "state_paths": list(host_pin.get("state_paths", [])),
        "baseline": None,
        "files": [],
        "installer": None,
    }

    if condition != "none":
        baseline = next(b for b in pins["baselines"] if b["condition"] == condition)
        variant = baseline["hosts"][host]
        if variant["verdict"].startswith("unavailable"):
            raise InstallError(f"{condition} is unavailable on {host}: {variant['verdict']}")
        source = baseline["sources"][variant["source"]]
        cache_repo = cache / source["cache_dir"]
        written: list[Path] = []
        for op in variant["install"]:
            if op["kind"] == "git":
                written += copy_from_git(cache_repo, source["sha"], op["src"], Path(expand(op["dst"], dirs)), op.get("tree"))
            elif op["kind"] == "gsd-installer":
                record["installer"] = run_gsd_installer(op, cache, dirs, host)
            else:
                raise InstallError(f"unknown install op {op['kind']}")
        if source.get("license_path"):
            written += copy_from_git(
                cache_repo, source["sha"], source["license_path"], dirs["licenses"] / f"{condition}.LICENSE", None
            )
        record["baseline"] = {
            "name": baseline["name"],
            "source": variant["source"],
            "url": source["url"],
            "sha": source["sha"],
            "ref": source.get("ref"),
            "verdict": variant["verdict"],
        }
        record["env"].update({k: expand(v, dirs) for k, v in variant.get("env", {}).items()})
        record["argv"] += [expand(a, dirs) for a in variant.get("extra_argv", [])]
        record["prompt_prefix"] = variant.get("prompt_prefix", "")
        record["state_paths"] += variant.get("state_paths", [])

    roots = [dirs["home"], dirs["codex_home"], dirs["claude_config"], dirs["licenses"]]
    everything = sorted(p for r in roots if r.exists() for p in r.rglob("*") if p.is_file())
    record["files"] = [{"path": str(p.relative_to(run_root)), "sha256": sha256(p)} for p in everything]

    if codex_auth is not None:
        target = dirs["codex_home"] / "auth.json"
        shutil.copyfile(codex_auth, target)
        target.chmod(0o600)
        # Only hashes are recorded, never contents; sync_codex_auth_back compares them after the run.
        record["auth"] = {
            "mode": "chatgpt-auth-json-copy",
            "path": str(target),
            "master": str(codex_auth.resolve()),
            "sha256_at_copy": sha256(target),
        }
    elif host == "claude-code":
        record["auth"] = {"mode": "env", "variable": "CLAUDE_CODE_OAUTH_TOKEN"}
    else:
        record["auth"] = {"mode": "none-installed"}

    (run_root / "condition.json").write_text(json.dumps(record, indent=2) + "\n")
    return record


def sync_codex_auth_back(run_root: Path) -> str:
    """After a run, carry a refreshed ChatGPT login back to the master auth.json.

    ChatGPT refresh tokens rotate, so a run copy that refreshed makes the master's
    refresh token stale. Compare hashes only. Copy back when the run copy changed
    and the master did not; refuse when both changed.
    """
    auth = json.loads((run_root / "condition.json").read_text()).get("auth", {})
    if auth.get("mode") != "chatgpt-auth-json-copy":
        return "no auth copy in this run root"
    run_copy, master, at_copy = Path(auth["path"]), Path(auth["master"]), auth["sha256_at_copy"]
    if sha256(run_copy) == at_copy:
        return "unchanged"
    if sha256(master) != at_copy:
        raise InstallError("both the run copy and the master auth.json changed; resolve by hand (run `codex login`)")
    staging = master.with_name(master.name + ".cpph-sync")
    shutil.copyfile(run_copy, staging)
    staging.chmod(0o600)
    os.replace(staging, master)
    return "refreshed copy written back to master"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--condition", choices=CONDITIONS)
    parser.add_argument("--host", choices=HOSTS)
    parser.add_argument("--run-root", required=True, type=Path)
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--codex-auth-file", type=Path, default=None)
    parser.add_argument("--force", action="store_true", help="delete and recreate a non-empty run root")
    parser.add_argument(
        "--sync-codex-auth-back", action="store_true", help="after a run: write a refreshed auth.json back to its master"
    )
    args = parser.parse_args(argv)
    if args.sync_codex_auth_back:
        try:
            print(sync_codex_auth_back(args.run_root))
        except InstallError as exc:
            print(f"install.py: {exc}", file=sys.stderr)
            return 1
        return 0
    if args.condition is None or args.host is None:
        parser.error("--condition and --host are required unless --sync-codex-auth-back is given")
    try:
        record = materialize(args.condition, args.host, args.run_root, args.cache, args.codex_auth_file, args.force)
    except InstallError as exc:
        print(f"install.py: {exc}", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "condition": record["condition"],
                "host": record["host"],
                "files": len(record["files"]),
                "prompt_prefix": record["prompt_prefix"],
                "condition_json": str(args.run_root / "condition.json"),
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
