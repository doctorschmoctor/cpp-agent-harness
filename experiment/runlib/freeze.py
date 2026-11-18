"""Hashes of everything that must not change between the freeze and the final runs.

`run.py freeze` writes experiment/FREEZE.json; `run.py final` recomputes the same record and
refuses to start on any difference.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from . import config, prompts, workspace

EXCLUDE = (".venv", "__pycache__", ".pytest_cache", ".DS_Store", ".cache", "build", "build-*", "cmake-build-*")


def sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def tree(root: Path, include: tuple[str, ...] = ("*",), exclude: tuple[str, ...] = EXCLUDE) -> dict:
    files = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if not p.is_file() or any(fnmatch.fnmatch(part, pat) for part in rel.parts for pat in exclude):
            continue
        if not any(fnmatch.fnmatch(rel.as_posix(), pat) for pat in include):
            continue
        files[rel.as_posix()] = sha_file(p)
    digest = hashlib.sha256("".join(f"{h}  {k}\n" for k, h in sorted(files.items())).encode()).hexdigest()
    return {"root": str(root.relative_to(config.REPO_ROOT)), "sha256": digest, "count": len(files), "files": files}


def files(paths: list[Path]) -> dict:
    return {str(p.relative_to(config.REPO_ROOT)): (sha_file(p) if p.is_file() else None) for p in paths}


def compute(settings: dict) -> dict:
    tasks = list(config.SMOKE_TASKS) + list(config.FINAL_TASKS)
    prompt_hashes = {}
    for t in tasks:
        if (config.TASKS_DIR / t / "task.json").exists():
            prompt_hashes[t] = {c: prompts.build(t, c).sha256 for c in config.CONDITIONS}
        else:
            prompt_hashes[t] = None
    splits = {}
    for t in tasks:
        p = config.TASKS_DIR / t / "task.json"
        splits[t] = json.loads(p.read_text()).get("split") if p.exists() else None
    image = json.loads((config.VM_DIR / "golden.image.json").read_text())
    exp = config.EXPERIMENT
    return {
        "benchmark": tree(config.BENCHMARK),
        "base_project": workspace.expected_base(),
        "harness": tree(config.HARNESS_DIR, include=("cpph/*.py", "bin/*")),
        "skill": tree(config.SKILL_DIR),
        "prompts": prompt_hashes,
        "task_split": {"smoke": list(config.SMOKE_TASKS), "final": list(config.FINAL_TASKS), "task_json_split": splits},
        "pins": files([config.PINS_PATH, exp / "baselines" / "install.py", exp / "baselines" / "HOST.md"]),
        "image": {"golden_image_sha256": image.get("sha256"), "golden_image_file": image.get("file"),
                  **files([config.VM_DIR / "golden.image.json", config.VM_DIR / "golden.lock.json",
                           config.VM_DIR / "golden.manifest.json", config.VM_DIR / "runvm.py"])},
        "python_lock": files([config.REPO_ROOT / "uv.lock", config.REPO_ROOT / "pyproject.toml"]),
        "runner": files(sorted([exp / "run.py", exp / "PROTOCOL.md", config.CPPH_INIT_CONFIG,
                                *(exp / "runlib").glob("*.py"), *(exp / "guest").glob("*")])),
        "settings": settings,
    }


def diff(frozen: dict, current: dict, path: str = "") -> list[str]:
    """Paths (dotted) whose values differ, ignoring the freeze timestamp."""
    out = []
    keys = (set(frozen) | set(current)) - {"frozen_at", "note"}
    for k in sorted(keys):
        p = f"{path}.{k}" if path else k
        a, b = frozen.get(k, "<missing>"), current.get(k, "<missing>")
        if isinstance(a, dict) and isinstance(b, dict):
            out += diff(a, b, p)
        elif a != b:
            out.append(p)
    return out


def write(settings: dict, path: Path = config.FREEZE_PATH) -> dict:
    rec = {"frozen_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **compute(settings)}
    path.write_text(json.dumps(rec, indent=2, sort_keys=True) + "\n")
    return rec


def check(settings: dict, path: Path = config.FREEZE_PATH) -> list[str]:
    if not path.exists():
        return ["experiment/FREEZE.json does not exist; run `run.py freeze` first"]
    return diff(json.loads(path.read_text()), json.loads(json.dumps(compute(settings), sort_keys=True)))
