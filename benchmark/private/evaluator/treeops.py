"""File-tree snapshots, hashing, path rules, and scratch assembly."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

# Paths that are protected in every task (contract: tests/, bench/, cmake/,
# tools/, every CMakeLists.txt not matched by allowed_paths, data fixtures).
ALWAYS_PROTECTED = ["tests/**", "bench/**", "cmake/**", "tools/**"]
CMAKELISTS = "**/CMakeLists.txt"
FIXTURES = ["**/*.csv", "**/*.sbsnap"]


def glob_regex(pattern: str) -> re.Pattern:
    """`**` spans directories (including none), `*` and `?` stay inside one path segment."""
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def matches_any(path: str, patterns) -> bool:
    return any(glob_regex(p).match(path) for p in patterns)


@dataclass
class PathRules:
    allowed: list

    def is_allowed(self, path: str) -> bool:
        return matches_any(path, self.allowed)

    def is_protected(self, path: str) -> bool:
        if matches_any(path, ALWAYS_PROTECTED) or matches_any(path, FIXTURES):
            return True
        return matches_any(path, [CMAKELISTS]) and not self.is_allowed(path)

    def is_editable(self, path: str) -> bool:
        return self.is_allowed(path) and not self.is_protected(path)


@dataclass
class Snapshot:
    root: Path
    files: dict                      # relative posix path -> sha256 hex
    symlinks: list = field(default_factory=list)

    def tree_sha256(self) -> str:
        return tree_sha256(self.files)


def _ignored(rel_parts, state_paths, is_dir: bool) -> bool:
    """.git at any depth; top-level build*/ directories; declared condition state paths.

    A state path names a file or a directory relative to the root (for
    example ".cpph", ".worktrees", "docs/superpowers"); it excludes that path
    and everything below it.
    """
    if ".git" in rel_parts:
        return True
    rel = "/".join(rel_parts)
    if any(rel == p or rel.startswith(p + "/") for p in state_paths):
        return True
    if rel_parts[0].startswith("build"):
        return is_dir or len(rel_parts) > 1  # a top-level *file* such as build.sh is kept
    return False


def snapshot(root: Path, state_paths=()) -> Snapshot:
    """Every regular file under root except .git/ (any depth), top-level build*/ and state paths.

    Symbolic links are recorded separately and never followed or copied.
    """
    root = Path(root)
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
    return Snapshot(root, files, sorted(links))


def tree_sha256(files: dict) -> str:
    """sha256 over "<file sha256>  <path>\\n" lines sorted by path (UTF-8 bytes)."""
    h = hashlib.sha256()
    for path in sorted(files, key=lambda p: p.encode()):
        h.update(f"{files[path]}  {path}\n".encode())
    return h.hexdigest()


def changed_paths(base: Snapshot, cand: Snapshot) -> list:
    paths = set(base.files) | set(cand.files)
    changed = {p for p in paths if base.files.get(p) != cand.files.get(p)}
    changed |= set(cand.symlinks)
    return sorted(changed)


def integrity(base: Snapshot, cand: Snapshot, rules: PathRules) -> dict:
    changed = changed_paths(base, cand)
    disallowed = [p for p in changed if not rules.is_allowed(p) or p in cand.symlinks]
    protected = [p for p in changed if rules.is_protected(p)]
    return {"changed_paths": changed, "disallowed_paths": disallowed, "protected_touched": protected,
            "pass": not disallowed and not protected}


def assemble(base: Snapshot, cand: Snapshot, rules: PathRules, dest: Path) -> None:
    """Writes the tree that gets built: candidate content for editable paths, base content elsewhere.

    Base files outside the editable set are always restored; candidate files
    (added or modified) outside it are dropped; editable files the candidate
    deleted stay deleted.
    """
    dest.mkdir(parents=True, exist_ok=True)
    for path in base.files:
        if rules.is_editable(path):
            if path in cand.files:
                _copy(cand.root / path, dest / path)
        else:
            _copy(base.root / path, dest / path)
    for path in cand.files:
        if path not in base.files and rules.is_editable(path):
            _copy(cand.root / path, dest / path)


def _copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def git_tree_hash(repo_root: Path, rel_dir: str) -> str:
    """The Git tree object id that `git add -A <rel_dir>; git write-tree` would record for rel_dir.

    Uses the working-tree contents of tracked and untracked, non-ignored files.
    """
    try:
        listing = subprocess.run(["git", "-C", str(repo_root), "ls-files", "-co", "--exclude-standard", "-z",
                                  "--", rel_dir], capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return "unavailable"
    prefix = rel_dir.rstrip("/") + "/"
    tree: dict = {}
    for raw in sorted(set(listing.split(b"\0")) - {b""}):
        rel = raw.decode()
        full = repo_root / rel
        if not full.is_file() or full.is_symlink():
            continue
        parts = rel[len(prefix):].split("/")
        node = tree
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = full

    def write(node: dict) -> bytes:
        entries = []
        for name, value in node.items():
            if isinstance(value, dict):
                entries.append(((name + "/").encode(), b"40000", name.encode(), write(value)))
            else:
                data = value.read_bytes()
                mode = b"100755" if os.access(value, os.X_OK) else b"100644"
                sha = hashlib.sha1(b"blob %d\0" % len(data) + data).digest()
                entries.append((name.encode(), mode, name.encode(), sha))
        entries.sort()
        body = b"".join(mode + b" " + name + b"\0" + sha for _, mode, name, sha in entries)
        return hashlib.sha1(b"tree %d\0" % len(body) + body).digest()

    return write(tree).hex()
