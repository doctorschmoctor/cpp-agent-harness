#!/usr/bin/env python3
"""Re-runnable gate checks for one benchmark task.

    uv run python benchmark/private/validate_task.py T01 [--only name,...] [--fp-repeats N]
    uv run python benchmark/private/validate_task.py --all [--fp-repeats N]   # every task with gates.py, serially
    uv run python benchmark/private/validate_task.py --all --vm --fp-repeats 10  # calibration: scoring VMs

    uv run python benchmark/private/validate_task.py --all --vm --timing --fp-repeats 10  # calibration phase 1

--timing runs only the timing-sensitive gates of CALIBRATION.md: original,
reference, and the designated single fixes (full evaluation), plus the
unchanged repeats in the evaluator's --perf-only mode.
--vm scores every gate candidate with experiment/vm/runvm.py evaluate(), in its
own fresh clone of the golden image, exactly as scoring does (run
`runvm.py refresh-golden` first). Without it, the evaluator runs on this machine.

Builds each gate candidate listed in benchmark/private/tasks/<task>/gates.py
from a fresh copy of the base project, scores it with the evaluator CLI,
and checks the expected outcome (original correct but too slow, reference
passes everything, broken/tampered/memory-hungry/leaking candidates fail
where they should). The unchanged candidate is re-scored several times to
estimate the latency gate's false-positive rate. Also checks that the base
project ships no agent instruction files. Writes
benchmark/private/tasks/<task>/validation.json and exits non-zero if any
expectation is not met.
"""

from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

PRIVATE = Path(__file__).resolve().parent
BENCHMARK = PRIVATE.parent
BASE = BENCHMARK / "cpp-project"
EVALUATOR = PRIVATE / "evaluator" / "evaluate.py"
RUNVM_DIR = BENCHMARK.parent / "experiment" / "vm"
sys.path.insert(0, str(PRIVATE / "evaluator"))
import treeops  # noqa: E402

# Designated single fixes per task (benchmark/private/CALIBRATION.md, operational definition 1).
DESIGNATED = {
    "T01": ("opportunity_fields", "opportunity_numbers"),
    "T02": ("opportunity_buffered_source",),
    "T04": ("opportunity_no_event_copy", "opportunity_hash_groups"),
    "T05": ("opportunity_key_lists",),
    "T06": ("opportunity_sorted_window",),
    "T07": ("opportunity_const_ref", "opportunity_inline_lambda"),
    "T08": ("opportunity_index_set",),
    "T10": ("opportunity_index",),
    "T11": ("opportunity_heap",),
}
PERF_ONLY_EXPECT = {"integrity": True, "build": "pass", "public_tests": "pass", "performance": "fail"}

FORBIDDEN_IN_BASE = ["AGENTS.md", "CLAUDE.md", "GEMINI.md", ".cursor", ".cursorrules", ".claude",
                     ".github/copilot-instructions.md", ".cpph", ".superpowers", ".worktrees", "docs/superpowers"]


class Ctx:
    def __init__(self, task: str):
        self.patch = BENCHMARK / "reference" / f"{task}.patch"

    def apply_reference(self, root: Path) -> None:
        subprocess.run(["git", "apply", str(self.patch)], cwd=root, check=True)


def fresh_copy(dest: Path) -> None:
    shutil.rmtree(dest, ignore_errors=True)
    snap = treeops.snapshot(BASE)
    treeops.assemble(snap, snap, treeops.PathRules([]), dest)
    git = ["git", "-c", "user.email=gate@local", "-c", "user.name=gate", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q"], cwd=dest, check=True)
    subprocess.run(git + ["add", "-A"], cwd=dest, check=True)
    subprocess.run(git + ["commit", "-qm", "base"], cwd=dest, check=True)


def observed(score: dict) -> dict:
    out = {"integrity": score.get("edit_integrity", {}).get("pass"), "success": score.get("success")}
    for key in ("build", "public_tests", "hidden_tests", "sanitizers", "performance", "memory"):
        out[key] = score.get(key, {}).get("status")
    return out


def digest(score: dict) -> dict:
    perf, mem = score.get("performance", {}), score.get("memory", {})
    return {
        "ratio_median": perf.get("ratio_median"), "ratio_ucb": perf.get("ratio_ucb"),
        "perf_reason": perf.get("reason"),
        "base_ms_median": _median(perf.get("base_ms")), "candidate_ms_median": _median(perf.get("candidate_ms")),
        "peak_live_ratio": mem.get("peak_live_ratio"), "rss_ratio": mem.get("ratio_median"),
        "memory_reason": mem.get("reason"), "memory_stable": mem.get("stable"),
        "base_peak_live_bytes": (mem.get("base_peak_live_bytes") or [None])[0],
        "candidate_peak_live_bytes": (mem.get("candidate_peak_live_bytes") or [None])[0],
        "hidden_failed": (score.get("hidden_tests", {}).get("failed") or [])[:8],
        "asan_ubsan_lsan": score.get("sanitizers", {}).get("asan_ubsan_lsan", {}).get("status"),
        "valgrind_memcheck": score.get("sanitizers", {}).get("valgrind_memcheck", {}).get("status"),
        "memcheck_seconds": score.get("sanitizers", {}).get("valgrind_memcheck", {}).get("seconds"),
        "massif": score.get("memory", {}).get("massif"),
        "memory_detail": {k: (score.get("memory", {}).get(k) or [None])[0] for k in
                          ("base_alloc_count", "candidate_alloc_count", "base_alloc_bytes", "candidate_alloc_bytes",
                           "base_peak_rss_bytes", "candidate_peak_rss_bytes")},
        "tools": score.get("tools"),
        "integrity": score.get("edit_integrity"),
        "evaluator_seconds": score.get("evaluator_seconds"),
        "evaluator_error": score.get("evaluator_error"),
    }


def _median(values):
    if not values:
        return None
    values = sorted(values)
    n = len(values)
    return values[n // 2] if n % 2 else (values[n // 2 - 1] + values[n // 2]) / 2


def evaluate(task: str, cand: Path, out: Path, extra: list, vm: bool = False) -> tuple[dict, dict | None]:
    """Score one candidate; returns (score, VM metadata or None)."""
    out.unlink(missing_ok=True)
    if not vm:
        cmd = [sys.executable, str(EVALUATOR), "--task", task, "--candidate", str(cand), "--out", str(out), *extra]
        subprocess.run(cmd, check=False)
        return json.loads(out.read_text()), None
    runvm = _runvm()
    run_dir = out.with_suffix(".vm")
    shutil.rmtree(run_dir, ignore_errors=True)
    try:
        meta = runvm.evaluate(f"val-{task}-{cand.name}", run_dir, task=task, candidate=cand, out=out,
                              extra_args=tuple(extra))
    except runvm.VMError as exc:
        return {"task": task, "success": False, "evaluator_error": f"vm: {exc}"}, None
    if not out.exists():
        return {"task": task, "success": False, "evaluator_error": f"vm: no score.json (exit {meta.get('evaluator_exit')})"}, meta
    return json.loads(out.read_text()), meta


def _runvm():
    if str(RUNVM_DIR) not in sys.path:
        sys.path.insert(0, str(RUNVM_DIR))
    import runvm
    return runvm


def vm_digest(meta: dict | None) -> dict | None:
    if not meta:
        return None
    ev = next((e for e in meta.get("execs", []) if e.get("label") == "evaluator"), {})
    return {"machine": meta.get("machine"), "image_sha256": meta.get("image", {}).get("sha256"),
            "golden_refreshed_at": meta.get("image", {}).get("golden_refreshed_at"), "limits": meta.get("limits"),
            "create_total_s": meta.get("durations_s", {}).get("create_total"),
            "destroy_s": meta.get("durations_s", {}).get("destroy"), "evaluator_wall_s": ev.get("wall_s"),
            "evaluator_exit": meta.get("evaluator_exit")}


def evaluate_mod_cache() -> Path:
    import evaluate as evaluator_module  # same cache root as the evaluator
    return evaluator_module.CACHE


def load_gates(task: str):
    path = PRIVATE / "tasks" / task / "gates.py"
    spec = importlib.util.spec_from_file_location(f"gates_{task}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_average() -> list:
    return [round(x, 2) for x in os.getloadavg()]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("task", nargs="?")
    parser.add_argument("--all", action="store_true", help="validate every task that has a gates.py, one after another")
    parser.add_argument("--only", default="", help="comma-separated gate names")
    parser.add_argument("--fp-repeats", type=int, default=None)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--timing", action="store_true",
                        help="calibration phase 1: original, reference, designated fixes, perf-only unchanged repeats")
    parser.add_argument("--vm", action="store_true",
                        help="score each candidate in a fresh golden-image VM via runvm.evaluate (scoring environment)")
    args = parser.parse_args()
    if args.all == bool(args.task):
        parser.error("give one task id or --all")
    if args.all:
        tasks = sorted(p.parent.name for p in (PRIVATE / "tasks").glob("T*/gates.py"))
        summary = {}
        for task in tasks:
            args.task = task
            summary[task] = validate(args) == 0
            print(json.dumps({"task": task, "all_expectations_met": summary[task]}), flush=True)
        print(json.dumps(summary, indent=1))
        return 0 if all(summary.values()) else 1
    return validate(args)


def validate(args) -> int:
    gates = load_gates(args.task)
    only = {n for n in args.only.split(",") if n}
    work = evaluate_mod_cache() / "validate" / args.task
    work.mkdir(parents=True, exist_ok=True)
    ctx = Ctx(args.task)
    results, all_ok, vms = [], True, []

    present = [p for p in FORBIDDEN_IN_BASE if (BASE / p).exists()]
    results.append({"name": "base_has_no_agent_files", "ok": not present, "observed": present})
    all_ok &= not present

    if args.timing:
        only = {"original", "reference", *DESIGNATED[args.task]} | (only or {"false_positive"})
    plan = [(name, recipe, expect, extra) for name, recipe, expect, extra in gates.GATES
            if not only or name in only]
    fp_repeats = gates.FALSE_POSITIVE_REPEATS if args.fp_repeats is None else args.fp_repeats
    if not only or "false_positive" in only:
        plan += [(f"unchanged_repeat_{i + 1}", gates.unchanged,
                  PERF_ONLY_EXPECT if args.timing else {"success": False}, ["--perf-only"] if args.timing else [])
                 for i in range(fp_repeats)]

    for name, recipe, expect, extra in plan:
        cand = work / name
        fresh_copy(cand)
        recipe(cand, ctx)
        started = time.time()
        loads = load_average()
        score, vm_meta = evaluate(args.task, cand, work / f"{name}.score.json", extra, vm=args.vm)
        loads_after = load_average()
        obs = observed(score)
        ok = all(obs.get(k) == v for k, v in expect.items()) and not score.get("evaluator_error")
        all_ok &= ok
        row = {"name": name, "ok": ok, "expected": expect, "observed": obs, "load_avg_before": loads, "load_avg_after": loads_after,
               "wall_seconds": round(time.time() - started, 1), **digest(score)}
        if args.vm:
            row["vm"] = vm_digest(vm_meta)
            vms.append(row["vm"])
        results.append(row)
        print(f"{'OK  ' if ok else 'FAIL'} {name:24s} perf={str(obs['performance']):8s} ratio_med={_fmt(row['ratio_median'])} "
              f"ucb={_fmt(row['ratio_ucb'])} mem={obs['memory']} live={_fmt(row['peak_live_ratio'])} "
              f"rss={_fmt(row['rss_ratio'])} hidden={obs['hidden_tests']} san={obs['sanitizers']} "
              f"integ={obs['integrity']} success={obs['success']}", flush=True)

    unchanged_rows = [r for r in results if r["name"] == "original" or r["name"].startswith("unchanged_repeat")]
    fp = {"runs": len(unchanged_rows),
          "performance_passes": sum(1 for r in unchanged_rows if r["observed"]["performance"] == "pass"),
          "ratio_ucb": [r["ratio_ucb"] for r in unchanged_rows],
          "ratio_median": [r["ratio_median"] for r in unchanged_rows]}
    report = {
        "task": args.task,
        "date": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "machine": f"{platform.machine()} {platform.platform()}",
        "environment": _environment(args.vm, vms),
        "scope": ("timing gates only (calibration phase 1): original, reference, designated single fixes "
                  "(full evaluation), unchanged repeats in evaluator --perf-only mode; the other gates were not run"
                  if args.timing else "all gates"),
        "all_expectations_met": all_ok,
        "false_positive": fp,
        "gates": results,
    }
    partial = only and not args.timing
    out = args.out or (PRIVATE / "tasks" / args.task / ("validation-partial.json" if partial else "validation.json"))
    out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"all_expectations_met": all_ok, "false_positive": fp}, indent=1))
    return 0 if all_ok else 1


def _environment(vm: bool, vms: list) -> dict:
    if not vm:
        return {"kind": "local", "note": "evaluator ran on this machine, not in a scoring VM"}
    first = next((v for v in vms if v), {}) or {}
    return {"kind": "scoring_vm", "runner": "experiment/vm/runvm.py evaluate, one fresh clone per gate candidate",
            "host": f"{platform.machine()} {platform.platform()}", "image_sha256": sorted({v["image_sha256"] for v in vms if v}),
            "golden_refreshed_at": sorted({v["golden_refreshed_at"] for v in vms if v}), "limits": first.get("limits")}


def _fmt(x):
    return "-" if x is None else f"{x:.3f}"


if __name__ == "__main__":
    sys.exit(main())
