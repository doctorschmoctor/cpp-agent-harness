"""Snapshot manifests and tree hashes.

Definition (also in harness/ENFORCEMENT.md):

A snapshot of a directory D is the set of every regular file and symlink under
D whose relative path is not matched by the configured ``snapshot_exclude``
patterns. Git's ignore rules play no part: tracked, untracked, and git-ignored
files are all included unless an exclude pattern matches, so an agent cannot
hide a build-relevant file by editing ``.gitignore`` or ``.git/info/exclude``.

Exclude patterns: a pattern starting with ``/`` is anchored at D and matched
against the relative path of a directory or file; any other pattern is matched
against every path component (basename) anywhere. An excluded directory is not
descended into.

Entry for each file: ``<posix path>\\0<kind>\\0<sha256 of content>\\n`` where
kind is ``x`` (executable regular file), ``f`` (other regular file), or ``l``
(symlink, hashed over the link target string; never followed). The tree hash
is the sha256 of the entries concatenated in byte order of the path.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
from functools import lru_cache
from pathlib import Path

Manifest = dict[str, tuple[str, str]]  # path -> (kind, sha256)


@lru_cache(maxsize=512)
def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate a path glob: ``**`` spans directories, ``*`` and ``?`` do not."""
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


def path_matches(path: str, patterns: list[str]) -> bool:
    return any(glob_to_regex(p).match(path) for p in patterns)


def _excluded(rel: str, name: str, excludes: list[str]) -> bool:
    for pat in excludes:
        if pat.startswith("/"):
            if glob_to_regex(pat[1:]).match(rel):
                return True
        elif glob_to_regex(pat).match(name):
            return True
    return False


def _file_digest(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def iter_files(root: Path, excludes: list[str]):
    """Yield (relative posix path, absolute Path) for every snapshot file."""
    root = Path(root)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = Path(dirpath).relative_to(root).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir + "/"
        keep = []
        for d in sorted(dirnames):
            full = Path(dirpath, d)
            if _excluded(rel_dir + d, d, excludes):
                continue
            if full.is_symlink():  # symlinked dir: treat as a file entry
                filenames.append(d)
                continue
            keep.append(d)
        dirnames[:] = keep
        for name in sorted(filenames):
            if not _excluded(rel_dir + name, name, excludes):
                yield rel_dir + name, Path(dirpath, name)


def manifest(root: Path, excludes: list[str]) -> Manifest:
    entries: Manifest = {}
    for rel, full in iter_files(root, excludes):
        st = os.lstat(full)
        if stat.S_ISLNK(st.st_mode):
            entries[rel] = ("l", hashlib.sha256(os.readlink(full).encode()).hexdigest())
        elif stat.S_ISREG(st.st_mode):
            kind = "x" if st.st_mode & 0o111 else "f"
            entries[rel] = (kind, _file_digest(full))
        # sockets, fifos, devices are not snapshot content
    return entries


def manifest_hash(m: Manifest) -> str:
    h = hashlib.sha256()
    for path in sorted(m, key=lambda p: p.encode()):
        kind, digest = m[path]
        h.update(f"{path}\0{kind}\0{digest}\n".encode())
    return h.hexdigest()


def tree_hash(root: Path, excludes: list[str]) -> str:
    return manifest_hash(manifest(root, excludes))


def changed_paths(base: Manifest, current: Manifest) -> dict[str, list[str]]:
    added = sorted(p for p in current if p not in base)
    deleted = sorted(p for p in base if p not in current)
    modified = sorted(p for p in current if p in base and current[p] != base[p])
    return {"added": added, "modified": modified, "deleted": deleted}
