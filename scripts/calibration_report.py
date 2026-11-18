#!/usr/bin/env python3
"""Collect the scoring-VM timing calibration into results/calibration/ and apply the predeclared rule.

    uv run python scripts/calibration_report.py [--write-thresholds]

Reads each task's benchmark/private/tasks/<task>/validation.json (written by
`validate_task.py --all --vm --timing --fp-repeats 10`) and the score.json and
vm.json files the run left in the evaluator cache. It writes:

- results/calibration/summary.{csv,json}: one row per task, with the rule of
  benchmark/private/CALIBRATION.md applied;
- results/calibration/raw/<task>/: every calibration score.json (per-block
  timings included) and vm.json, with strings over 64 KiB capped;
- into each validation.json: the builders' dev-VM gate results from git commit DEV_REF (the calibration's start)
  under "dev_vm_validation", clearly separated (idempotent).

With --write-thresholds it also records the calibration in each threshold.json
(only for tasks where clause (a) keeps the threshold; others need a re-run).
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PRIVATE = REPO / "benchmark" / "private"
OUT = REPO / "results" / "calibration"
sys.path.insert(0, str(PRIVATE))
import validate_task  # noqa: E402

DESIGNATED = validate_task.DESIGNATED
CACHE = validate_task.evaluate_mod_cache() / "validate"
STRING_CAP = 64 * 1024
DEV_NOTE = ("Correctness, integrity, leak, caching-cheat, and memory gates as validated on the builders' dev VMs "
            "(OrbStack Ubuntu 24.04 arm64, same pinned clang/cmake/valgrind packages as the golden image), under "
            "concurrent load. Not re-run on the golden image, by owner decision (PROJECT_PLAN.md decision log, "
            "2026-11-17). The timing results at the top level of this file supersede the timing numbers here.")
MACHINE = ("shift-01: unprivileged Incus 6.0 container from the x86-64 golden image (Ubuntu 24.04.5, clang 18.1.3, "
           "libstdc++ 13, cmake 3.28.3), guest CPUs 56-59 / 8 GiB, fresh container per gate, one scoring container "
           "at a time; host KVM guest on Intel Xeon Gold 6254 (64 vCPUs, 122 GiB), Ubuntu 24.04.5, kernel 6.8, "
           "shared with other users")


def round05(x: float) -> float:
    return round(math.floor(x / 0.05 + 0.5) * 0.05, 2)


def timing_gates(task: str) -> list[str]:
    return ["original", "reference", *DESIGNATED[task]] + [f"unchanged_repeat_{i}" for i in range(1, 11)]


def cap(v):
    if isinstance(v, str) and len(v) > STRING_CAP:
        return v[:STRING_CAP] + f"\n[capped: {len(v)} chars]"
    if isinstance(v, dict):
        return {k: cap(x) for k, x in v.items()}
    if isinstance(v, list):
        return [cap(x) for x in v]
    return v


def analyze(task: str, v: dict, th: dict) -> dict:
    g = {r["name"]: r for r in v["gates"]}
    thr = th["ratio_threshold"]
    ref = g["reference"]
    unchanged = [r for r in v["gates"] if r["name"] == "original" or r["name"].startswith("unchanged_repeat")]
    fp = sum(1 for r in unchanged if r["observed"]["performance"] == "pass")
    c1 = ref["ratio_ucb"] is not None and ref["ratio_ucb"] <= 0.8 * thr
    c2 = all(g[n]["observed"]["performance"] == "pass" for n in DESIGNATED[task])
    c3 = fp == 0
    best_fix = max(g[n]["ratio_ucb"] for n in DESIGNATED[task])
    low_median = min(r["ratio_median"] for r in unchanged)
    mem_fail = [n for n in ("reference", *DESIGNATED[task]) if g[n]["observed"]["memory"] != "pass"]
    loads = [x for r in unchanged + [ref] + [g[n] for n in DESIGNATED[task]]
             for x in (r.get("load_avg_before", [None])[0], r.get("load_avg_after", [None])[0]) if x is not None]
    massif = ref.get("massif") or {}
    row = {
        "task": task, "split": "dev" if task == "T01" else "final",
        "base_ms": ref["base_ms_median"], "reference_ms": ref["candidate_ms_median"],
        "reference_ratio_median": ref["ratio_median"], "reference_ratio_ucb": ref["ratio_ucb"],
        "designated": {n: {"ratio_median": g[n]["ratio_median"], "ratio_ucb": g[n]["ratio_ucb"],
                           "performance": g[n]["observed"]["performance"], "memory": g[n]["observed"]["memory"],
                           "success": g[n]["observed"]["success"], "peak_live_ratio": g[n]["peak_live_ratio"]}
                       for n in DESIGNATED[task]},
        "false_positive_passes": fp, "unchanged_runs": len(unchanged),
        "unchanged_ratio_ucb_min": min(r["ratio_ucb"] for r in unchanged),
        "unchanged_ratio_ucb_max": max(r["ratio_ucb"] for r in unchanged),
        "unchanged_ratio_median_min": low_median,
        "provisional_threshold": thr,
        "cond_reference_ucb_le_0_8x": c1, "cond_designated_pass": c2, "cond_zero_false_positives": c3,
        "memory_ratio_limit": th["memory_ratio_limit"], "rss_ratio_limit": th.get("rss_ratio_limit"),
        "massif_ratio_limit": th.get("massif_ratio_limit"),
        "memory_clause_c_triggered": bool(mem_fail), "memory_failures": mem_fail,
        "reference_peak_live_ratio": ref["peak_live_ratio"], "reference_rss_ratio": ref["rss_ratio"],
        "reference_massif_heap_ratio": massif.get("heap_ratio"), "reference_massif_pages_ratio": massif.get("pages_ratio"),
        "reference_and_designated_correct": all(g[n]["observed"][k] == "pass" for n in ("reference", *DESIGNATED[task])
                                                for k in ("build", "public_tests", "hidden_tests", "sanitizers")),
        "timing_gate_expectations_met": v["all_expectations_met"],
        "image_sha256": ",".join(v["environment"]["image_sha256"]), "date": v["date"],
        "host_load_avg_1m_min": min(loads), "host_load_avg_1m_max": max(loads),
        "wall_seconds": round(sum(r.get("wall_seconds") or 0 for r in v["gates"]), 1),
    }
    if c1 and c2 and c3:
        row.update(final_threshold=thr, decision="kept", rule_clause="a")
    else:
        mid = (best_fix + low_median) / 2
        new = round05(mid)
        row.update(rule_b_best_single_fix_ucb=best_fix, rule_b_midpoint=round(mid, 4), rule_b_threshold=new,
                   rule_b_feasible=best_fix < new < low_median, final_threshold=None,
                   decision="needs_rerun_b" if best_fix < new < low_median else "excluded", rule_clause="b")
    return row


# The commit the shift-01 calibration started from; its validation.json files are the builders'
# dev-VM results. (Two of them were later committed mid-run, so HEAD is not a reliable source.)
DEV_REF = "14ed564"


def merge_dev(task: str, v: dict) -> dict:
    if "dev_vm_validation" in v:
        return v
    rel = f"benchmark/private/tasks/{task}/validation.json"
    old = json.loads(subprocess.run(["git", "-C", str(REPO), "show", f"{DEV_REF}:{rel}"], capture_output=True,
                                    check=True).stdout)
    if old.get("environment", {}).get("kind") == "scoring_vm":
        raise SystemExit(f"{task}: {DEV_REF}:{rel} is already a scoring-VM run; dev results not found")
    return {**v, "dev_vm_validation": {"note": DEV_NOTE, "source": f"git {DEV_REF}:{rel}", **old}}


def copy_raw(task: str) -> None:
    dest = OUT / "raw" / task
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    for name in timing_gates(task):
        score = CACHE / task / f"{name}.score.json"
        (dest / f"{name}.score.json").write_text(json.dumps(cap(json.loads(score.read_text())), indent=1) + "\n")
        vm_dir = CACHE / task / f"{name}.score.vm"
        (dest / f"{name}.vm.json").write_text(json.dumps(cap(json.loads((vm_dir / "vm.json").read_text())), indent=1) + "\n")
        for stream in ("evaluator.stdout", "evaluator.stderr"):
            data = (vm_dir / stream).read_bytes()
            (dest / f"{name}.{stream}").write_bytes(data[:STRING_CAP])


def threshold_calibration(row: dict, th: dict) -> dict:
    prev = th["calibration"]
    prev = prev.get("dev_vm_calibration", prev) if prev.get("status") == "final" else prev
    return {
        "status": "final", "rule": "benchmark/private/CALIBRATION.md", "decision": row["decision"],
        "rule_clause": row["rule_clause"], "date": row["date"], "machine": MACHINE, "image_sha256": row["image_sha256"],
        "source": f"results/calibration/ and benchmark/private/tasks/{row['task']}/validation.json "
                  "(validate_task.py --all --vm --timing --fp-repeats 10)",
        "host_load_avg_1m": [row["host_load_avg_1m_min"], row["host_load_avg_1m_max"]],
        "base_ms": row["base_ms"], "reference_ms": row["reference_ms"],
        "reference_ratio_median": row["reference_ratio_median"], "reference_ratio_ucb": row["reference_ratio_ucb"],
        "designated_single_fix_ucb": {n: d["ratio_ucb"] for n, d in row["designated"].items()},
        "unchanged_performance_passes": f"{row['false_positive_passes']}/{row['unchanged_runs']}",
        "unchanged_ratio_ucb_range": [row["unchanged_ratio_ucb_min"], row["unchanged_ratio_ucb_max"]],
        "reference_peak_live_ratio": row["reference_peak_live_ratio"], "reference_rss_ratio": row["reference_rss_ratio"],
        "reference_massif_heap_ratio": row["reference_massif_heap_ratio"],
        "reference_massif_pages_ratio": row["reference_massif_pages_ratio"],
        "dev_vm_calibration": prev,
    }


CSV_FIELDS = ["task", "split", "base_ms", "reference_ms", "reference_ratio_median", "reference_ratio_ucb",
              "designated_1", "designated_1_ratio_median", "designated_1_ratio_ucb",
              "designated_2", "designated_2_ratio_median", "designated_2_ratio_ucb",
              "false_positive_passes", "unchanged_runs", "unchanged_ratio_ucb_min", "unchanged_ratio_ucb_max",
              "unchanged_ratio_median_min", "provisional_threshold", "final_threshold", "decision", "rule_clause",
              "cond_reference_ucb_le_0_8x", "cond_designated_pass", "cond_zero_false_positives",
              "memory_ratio_limit", "memory_clause_c_triggered", "reference_peak_live_ratio", "reference_rss_ratio",
              "reference_massif_heap_ratio", "reference_massif_pages_ratio", "reference_and_designated_correct",
              "timing_gate_expectations_met", "image_sha256", "date", "host_load_avg_1m_min", "host_load_avg_1m_max",
              "wall_seconds"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--write-thresholds", action="store_true")
    a = ap.parse_args()
    rows = []
    for task in DESIGNATED:
        vpath = PRIVATE / "tasks" / task / "validation.json"
        tpath = PRIVATE / "tasks" / task / "threshold.json"
        v = json.loads(vpath.read_text())
        if v.get("environment", {}).get("kind") != "scoring_vm":
            raise SystemExit(f"{task}: validation.json is not a scoring-VM timing run")
        th = json.loads(tpath.read_text())
        if th["calibration"].get("status") == "final":
            th_for_rule = {**th, "ratio_threshold": th["calibration"].get("provisional_threshold", th["ratio_threshold"])}
        else:
            th_for_rule = th
        row = analyze(task, v, th_for_rule)
        rows.append(row)
        vpath.write_text(json.dumps(merge_dev(task, v), indent=2) + "\n")
        copy_raw(task)
        if a.write_thresholds and row["decision"] == "kept":
            th["calibration"] = {**threshold_calibration(row, th), "provisional_threshold": row["provisional_threshold"]}
            tpath.write_text(json.dumps(th, indent=2) + "\n")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(rows, indent=2) + "\n")
    with open(OUT / "summary.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            flat = dict(r)
            for i, (n, d) in enumerate(r["designated"].items(), 1):
                flat.update({f"designated_{i}": n, f"designated_{i}_ratio_median": d["ratio_median"],
                             f"designated_{i}_ratio_ucb": d["ratio_ucb"]})
            w.writerow(flat)
    for r in rows:
        print(f"{r['task']} {r['decision']:14s} thr {r['provisional_threshold']} -> {r['final_threshold']} "
              f"ref ucb {r['reference_ratio_ucb']:.3f} fixes "
              + ", ".join(f"{n}={d['ratio_ucb']:.3f}" for n, d in r["designated"].items())
              + f" fp {r['false_positive_passes']}/{r['unchanged_runs']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
