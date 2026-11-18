#!/usr/bin/env python3
"""Records generator versions, seeds, and hashes for the benchmark.

    uv run python benchmark/private/make_manifest.py          # write benchmark/private/manifest.json
    uv run python benchmark/private/make_manifest.py --check  # exit 1 if anything drifted

Covers the frozen base project (evaluator tree hash and Git tree id), the
public and private workload generators, every task's public and private
files and seeds, the generated held-out workload files, reference patches,
evaluator sources, and the toolchain.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

PRIVATE = Path(__file__).resolve().parent
BENCHMARK = PRIVATE.parent
REPO = BENCHMARK.parent
sys.path.insert(0, str(PRIVATE / "evaluator"))
sys.path.insert(0, str(PRIVATE))

import evaluate  # noqa: E402
import treeops  # noqa: E402
from gen import eventgen  # noqa: E402

MANIFEST = PRIVATE / "manifest.json"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def files_hashes(folder: Path, pattern: str = "*") -> dict:
    return {p.relative_to(BENCHMARK).as_posix(): sha(p) for p in sorted(folder.rglob(pattern))
            if p.is_file() and "__pycache__" not in p.parts and ".cache" not in p.parts}


def build_manifest() -> dict:
    base = treeops.snapshot(BENCHMARK / "cpp-project")
    gen_src = BENCHMARK / "cpp-project" / "tools" / "gen" / "streambench_gen.cpp"
    version_line = next((line for line in gen_src.read_text().splitlines() if "kVersion =" in line), "")
    tasks = {}
    for task_dir in sorted((BENCHMARK / "tasks").glob("T*")):
        task_id = task_dir.name
        private = PRIVATE / "tasks" / task_id
        entry = {"public": files_hashes(task_dir), "private": files_hashes(private, "*")}
        entry["private"] = {k: v for k, v in entry["private"].items()
                            if not Path(k).name.startswith("validation")}
        workloads_path = private / "workloads.json"
        if workloads_path.exists():
            workloads = json.loads(workloads_path.read_text())
            entry["seeds"] = {"perf": workloads["perf"]["seed"], "hidden_tests": workloads["hidden_tests"]["seed"]}
            entry["seeds"]["memory"] = workloads["memory"]["seed"]
            entry["workload_sha256"] = {which: sha(evaluate.make_workload(task_id, workloads, which))
                                        for which in ("perf", "memory")}
        patch = BENCHMARK / "reference" / f"{task_id}.patch"
        if patch.exists():
            entry["reference_patch_sha256"] = sha(patch)
        tasks[task_id] = entry
    return {
        "base_project": {
            "tree_sha256": base.tree_sha256(),
            "git_tree": treeops.git_tree_hash(REPO, "benchmark/cpp-project"),
            "files": len(base.files),
        },
        "generators": {
            "public": {"path": "cpp-project/tools/gen/streambench_gen.cpp", "sha256": sha(gen_src),
                       "version": version_line.split('"')[1] if '"' in version_line else "unknown"},
            "private": {"path": "private/gen/eventgen.py", "sha256": sha(PRIVATE / "gen" / "eventgen.py"),
                        "version": eventgen.GENERATOR_VERSION},
        },
        "evaluator": files_hashes(PRIVATE / "evaluator", "*.py"),
        "tasks": tasks,
        "toolchain": evaluate.tool_versions(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    manifest = build_manifest()
    if args.check:
        recorded = json.loads(MANIFEST.read_text())
        if recorded != manifest:
            print("manifest drifted; rerun make_manifest.py")
            return 1
        print("manifest matches")
        return 0
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"wrote {MANIFEST.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
