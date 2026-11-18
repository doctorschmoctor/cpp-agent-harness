"""Fresh workspace per run, its base hashes, candidate snapshots, and the candidate patch.

The base file set is what `git add -A benchmark/cpp-project` would record (tracked and
untracked files, minus .gitignore'd ones such as build/), the same set that
benchmark/private/make_manifest.py hashes as the frozen base.

Host-side git never runs inside a pulled (agent-written) repository: patches are computed in a
throwaway repository built from trusted base files, with the user's git config disabled.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import config

FORBIDDEN_IN_BASE = ("AGENTS.md", "AGENTS.override.md", ".agents", ".codex", "CLAUDE.md", ".claude")


class WorkspaceError(Exception):
    pass


def _git_env(extra: dict | None = None) -> dict:
    env = {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin",
        "HOME": "/nonexistent",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "LC_ALL": "C",
    }
    env.update(extra or {})
    return env


def git(cwd: Path, *args: str, env: dict | None = None, input: bytes | None = None) -> bytes:
    proc = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", *args],
                          cwd=cwd, env=_git_env(env), input=input, capture_output=True, check=False)
    if proc.returncode != 0:
        raise WorkspaceError(f"git {' '.join(args[:3])} failed in {cwd}: {proc.stderr.decode(errors='replace')[:400]}")
    return proc.stdout


def base_files(project: Path = config.BASE_PROJECT) -> list[str]:
    """Relative paths of the base snapshot files (tracked + untracked, not git-ignored)."""
    repo = config.REPO_ROOT
    rel = project.resolve().relative_to(repo).as_posix()
    out = git(repo, "ls-files", "-co", "--exclude-standard", "-z", "--", rel)
    prefix = rel + "/"
    files = []
    for raw in sorted(set(out.split(b"\0")) - {b""}):
        path = raw.decode()
        full = repo / path
        if not full.is_file() or full.is_symlink():
            continue
        sub = path[len(prefix):]
        top = sub.split("/", 1)[0]
        if top.startswith("build") and "/" in sub:
            continue
        files.append(sub)
    bad = [f for f in files if any(part in FORBIDDEN_IN_BASE for part in Path(f).parts)]
    if bad:
        raise WorkspaceError(f"base project contains agent-instruction files that would leak into runs: {bad}")
    return files


def tree_sha256(files: dict[str, str]) -> str:
    """Same definition as the evaluator (treeops.tree_sha256): sha256 over
    "<file sha256>  <path>\\n" lines sorted by UTF-8 path bytes."""
    h = hashlib.sha256()
    for path in sorted(files, key=lambda p: p.encode()):
        h.update(f"{files[path]}  {path}\n".encode())
    return h.hexdigest()


def snapshot(root: Path, state_paths: list[str] | tuple[str, ...] = ()) -> tuple[dict[str, str], list[str]]:
    """Evaluator-equivalent snapshot: every regular file except .git (any depth), top-level
    build* directories, and the condition's state paths. Symlinks are listed separately."""
    files, links = {}, []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = Path(dirpath).relative_to(root)
        keep = []
        for d in dirnames:
            parts = (rel_dir / d).parts
            if _ignored(parts, state_paths, True):
                continue
            if (Path(dirpath) / d).is_symlink():
                links.append((rel_dir / d).as_posix())
                continue
            keep.append(d)
        dirnames[:] = sorted(keep)
        for name in filenames:
            rel = rel_dir / name
            if _ignored(rel.parts, state_paths, False):
                continue
            full = Path(dirpath) / name
            if full.is_symlink():
                links.append(rel.as_posix())
            elif full.is_file():
                files[rel.as_posix()] = hashlib.sha256(full.read_bytes()).hexdigest()
    return files, sorted(links)


def _ignored(parts: tuple[str, ...], state_paths, is_dir: bool) -> bool:
    if ".git" in parts:
        return True
    rel = "/".join(parts)
    if any(rel == p or rel.startswith(p.rstrip("/") + "/") for p in state_paths):
        return True
    if parts[0].startswith("build"):
        return is_dir or len(parts) > 1
    return False


def changed_paths(base: dict[str, str], cand: dict[str, str], cand_links: list[str] = ()) -> list[str]:
    paths = set(base) | set(cand)
    return sorted({p for p in paths if base.get(p) != cand.get(p)} | set(cand_links))


def create(workspace: Path, project: Path = config.BASE_PROJECT) -> dict:
    """Copy the base files into an empty `workspace`, `git init`, and make the one fixed commit.

    Returns the base record: file count, commit id, git tree id, and evaluator-style tree sha256.
    """
    if workspace.exists() and any(workspace.iterdir()):
        raise WorkspaceError(f"{workspace} is not empty")
    workspace.mkdir(parents=True, exist_ok=True)
    files = base_files(project)
    for rel in files:
        dst = workspace / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(project / rel, dst)
    git(workspace, "init", "-q", "-b", "main")
    git(workspace, "add", "-A")
    git(workspace, "commit", "-q", "--no-verify", "-m", config.BASE_COMMIT_MESSAGE, env=config.BASE_COMMIT_ENV)
    commit = git(workspace, "rev-parse", "HEAD").decode().strip()
    tree = git(workspace, "rev-parse", "HEAD^{tree}").decode().strip()
    snap, links = snapshot(workspace)
    if links:
        raise WorkspaceError(f"base project contains symlinks: {links}")
    return {"files": len(files), "commit": commit, "git_tree": tree, "tree_sha256": tree_sha256(snap)}


def expected_base(project: Path = config.BASE_PROJECT) -> dict:
    """The base hashes recomputed from benchmark/cpp-project now (in a scratch workspace)."""
    with tempfile.TemporaryDirectory(prefix="cpph-base-") as tmp:
        return create(Path(tmp) / "ws", project)


def make_patch(candidate: Path, state_paths: list[str], project: Path = config.BASE_PROJECT) -> tuple[bytes, list[str]]:
    """`git diff --binary` from the trusted base to the candidate's files (excluding .git,
    top-level build*, and state paths). Returns the patch and the changed paths."""
    with tempfile.TemporaryDirectory(prefix="cpph-patch-") as tmp:
        repo = Path(tmp) / "repo"
        create(repo, project)
        for child in repo.iterdir():
            if child.name != ".git":
                shutil.rmtree(child) if child.is_dir() and not child.is_symlink() else child.unlink()
        files, links = snapshot(candidate, state_paths)
        for rel in list(files) + links:
            src, dst = candidate / rel, repo / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_symlink():
                os.symlink(os.readlink(src), dst)
            else:
                shutil.copy2(src, dst)
        git(repo, "add", "-A", "-f")  # -f: a candidate .gitignore must not hide files
        patch = git(repo, "diff", "--cached", "--binary", "--no-color", "--no-ext-diff", "HEAD")
        names = git(repo, "diff", "--cached", "--name-only", "-z", "HEAD").split(b"\0")
        return patch, sorted(n.decode() for n in names if n)
