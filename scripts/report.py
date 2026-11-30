#!/usr/bin/env python3
"""Readable report for a batch: who passed what, how close the failures came, what it cost.

    uv run python scripts/report.py --batch final-1 [--chart] [--out results/final-1/REPORT.md]

Reads results/<batch>/runs.jsonl (and runs/*/profile_rounds.json when present). Descriptive only:
the predeclared statistics for final-1 are in results/final-1/analysis.py. Without --out the
Markdown goes to stdout; --chart also writes ratios.png next to the report and embeds it.
"""

from __future__ import annotations

import argparse
import json
import statistics as st
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ORDER = ["none", "cpph", "cpph-nostop", "pstack", "superpowers"]
# Fixed per condition (validated categorical slots 1-5, light surface), so a condition keeps its
# color in every batch's chart whichever conditions that batch ran.
COLORS = {"none": "#257de0", "cpph": "#f47230", "cpph-nostop": "#ee7fac", "pstack": "#00b894",
          "superpowers": "#f2a600"}
GATES = ["edit_integrity", "build", "public_tests", "hidden_tests", "sanitizers", "performance", "memory"]
NEAR_MISS = 1.10  # a failure within 10% of its threshold


def load(batch_dir: Path) -> list[dict]:
    """The final attempt of each (task, condition, repeat) slot; infrastructure attempts are reruns."""
    final: dict = {}
    for line in (batch_dir / "runs.jsonl").read_text().splitlines():
        r = json.loads(line)
        if r.get("category") == "infrastructure":
            continue
        key = (r["task"], r["condition"], r["repeat"])
        if key not in final or r["attempt"] > final[key]["attempt"]:
            final[key] = r
    for r in final.values():
        p = REPO / (r.get("run_dir") or "") / "profile_rounds.json"
        if r.get("profile_rounds") is None and r.get("run_dir") and p.is_file():
            r["profile_rounds"] = json.loads(p.read_text())["summary"]
    return list(final.values())


def ratio(r: dict) -> float | None:
    return (r.get("score") or {}).get("ratio_ucb")


def threshold(r: dict) -> float | None:
    return (r.get("score") or {}).get("ratio_threshold")


def failed_gates(r: dict) -> list[str]:
    s = r.get("score")
    if not s:
        return [r.get("outcome") or "unscored"]
    return [g for g in GATES if s.get(g) not in ("pass", True)]


def fmt(x, spec: str, none: str = "–") -> str:
    return none if x is None else format(x, spec)


def med(xs):
    xs = [x for x in xs if x is not None]
    return st.median(xs) if xs else None


def table(header: list[str], rows: list[list[str]], align: str | None = None) -> str:
    align = align or "l" + "r" * (len(header) - 1)
    sep = ["---:" if a == "r" else ":---:" if a == "c" else "---" for a in align]
    return "\n".join("| " + " | ".join(r) + " |" for r in [header, sep, *rows])


def report(batch: str, runs: list[dict], chart: str | None) -> str:
    conds = [c for c in ORDER if any(r["condition"] == c for r in runs)]
    conds += sorted({r["condition"] for r in runs} - set(conds))
    tasks = sorted({r["task"] for r in runs})
    repeats = sorted({r["repeat"] for r in runs})
    by = {(r["task"], r["condition"], r["repeat"]): r for r in runs}
    out = [f"# Batch `{batch}`: results at a glance", "",
           f"{len(runs)} scored runs: {len(tasks)} tasks × {len(conds)} conditions × {len(repeats)} repeats. "
           "A run passes only if every gate passes (integrity, build, public and hidden tests, sanitizers, "
           "speed, memory). Ratio = the evaluator's upper bound on candidate time ÷ original time; lower is "
           "faster, and it must be below the task's threshold. This page is descriptive; it is not the "
           "predeclared analysis.", ""]

    # --- per condition
    rows = []
    for c in conds:
        rc = [r for r in runs if r["condition"] == c]
        ok = [r for r in rc if r.get("primary_success")]
        cost = sum((r.get("usage") or {}).get("cost_estimate_usd") or 0 for r in rc)
        minutes = sum(r.get("agent_wall_s") or 0 for r in rc) / 60
        both = sum(1 for t in tasks if all((by.get((t, c, k)) or {}).get("primary_success") for k in repeats))
        rows.append([f"**{c}**", f"{len(ok)}/{len(rc)}", f"{both}/{len(tasks)}",
                     fmt(med(ratio(r) for r in rc), ".2f"),
                     fmt(med((r.get("agent_wall_s") or 0) / 60 for r in rc), ".1f"),
                     fmt(med(((r.get("usage") or {}).get("total") or {}).get("total_tokens", 0) / 1e6 for r in rc), ".2f"),
                     f"${cost:.2f}", f"${cost / len(ok):.2f}" if ok else "–",
                     f"{minutes / len(ok):.1f}" if ok else "–"])
    out += ["## By condition", "",
            table(["Condition", "Runs passed", "Tasks passed both times", "Median ratio", "Median minutes",
                   "Median tokens (M)", "Total cost", "Cost per pass", "Minutes per pass"], rows), ""]

    # --- per task
    rows = []
    for t in tasks:
        thr = next((threshold(r) for r in runs if r["task"] == t and threshold(r) is not None), None)
        cells = []
        for c in conds:
            parts = []
            for k in repeats:
                r = by.get((t, c, k))
                if r is None:
                    parts.append("·")
                else:
                    parts.append(("✅" if r.get("primary_success") else "❌") + fmt(ratio(r), ".2f", "?"))
            cells.append(" / ".join(parts))
        rows.append([f"{t} (<{fmt(thr, 'g', '?')})", *cells])
    out += ["## By task", "", "Each cell lists the repeats in order: ✅ passed, ❌ failed, then the ratio.", "",
            table(["Task (threshold)", *conds], rows, "l" + "c" * len(conds)), ""]
    if chart:
        out += [f"![Ratio per run against each task's threshold]({chart})", "",
                "Filled dots passed, hollow dots failed; the gray bar is the task's threshold. "
                "The table above has every value.", ""]

    # --- failures
    fails = sorted((r for r in runs if r.get("primary_success") is False),
                   key=lambda r: (r["task"], ORDER.index(r["condition"]) if r["condition"] in ORDER else 99, r["repeat"]))
    if fails:
        rows = []
        for r in fails:
            q, thr = ratio(r), threshold(r)
            margin = q / thr if q is not None and thr else None
            near = "yes" if margin is not None and margin <= NEAR_MISS and failed_gates(r) == ["performance"] else ""
            rows.append([r["task"], r["condition"], str(r["repeat"]), ", ".join(failed_gates(r)),
                         fmt(q, ".3f"), fmt(thr, "g"), fmt(margin and (margin - 1) * 100, "+.1f") + "%", near])
        only_perf = sum(1 for r in fails if failed_gates(r) == ["performance"])
        near_n = sum(1 for row in rows if row[-1])
        out += ["## Failures", "",
                f"{len(fails)} failed runs; {only_perf} failed only the speed gate, and {near_n} of those were "
                f"within {round((NEAR_MISS - 1) * 100)}% of the threshold.", "",
                table(["Task", "Condition", "Repeat", "Failed gates", "Ratio", "Threshold", "Over by", "Near miss"],
                      rows, "lllllrrc"), ""]

    # --- profile rounds
    pr = [r for r in runs if r.get("profile_rounds")]
    if pr:
        rows = []
        for r in sorted(pr, key=lambda r: (r["task"], r["condition"], r["repeat"])):
            s = r["profile_rounds"]
            rows.append([r["task"], r["condition"], str(r["repeat"]), "✅" if r.get("primary_success") else "❌",
                         str(s.get("profiles", 0)), str(s.get("rounds", 0)), str(s.get("counted_rounds", 0)),
                         fmt(s.get("total_ir_change_pct"), "+.1f") + ("%" if s.get("total_ir_change_pct") is not None else ""),
                         {True: "yes", False: "no"}.get(s.get("stop_reached"), "–"),
                         ", ".join(t or "–" for t in s.get("targets", [])) or "–"])
        out += ["## Profiling rounds (cpph conditions)", "",
                "From each run's `profile_rounds.json`: profiles taken, rounds between them, rounds that counted, "
                "change in the tracked command's instruction count from first to last profile, and whether the "
                "stop rule was reached.", "",
                table(["Task", "Condition", "Repeat", "Passed", "Profiles", "Rounds", "Counted", "Instr. change",
                       "Stop reached", "Round targets"], rows, "lllcrrrrcl"), ""]
    elif any(r["condition"].startswith("cpph") for r in runs):
        out += ["## Profiling rounds", "",
                f"No `profile_rounds.json` in this batch's runs. For a batch run before they existed, write them on "
                f"the run host from the workspace archives: `uv run python experiment/run.py profile-rounds "
                f"--batch {batch}`.", ""]
    return "\n".join(out)


def draw_chart(runs: list[dict], path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    ink, ink2, grid = "#0b0b0b", "#666666", "#e7e7e7"
    conds = [c for c in ORDER if any(r["condition"] == c for r in runs)]
    tasks = sorted({r["task"] for r in runs})
    repeats = sorted({r["repeat"] for r in runs})
    group = 0.76
    slot = group / len(conds)
    fig, ax = plt.subplots(figsize=(max(7.5, 1.15 * len(tasks) + 2), 4.6), dpi=150)
    for i, t in enumerate(tasks):
        thr = next((threshold(r) for r in runs if r["task"] == t and threshold(r) is not None), None)
        if thr is not None:
            ax.plot([i - group / 2 - 0.04, i + group / 2 + 0.04], [thr, thr], color=ink2, lw=2,
                    solid_capstyle="round", zorder=2)
        for j, c in enumerate(conds):
            for k, rep in enumerate(repeats):
                r = next((x for x in runs if (x["task"], x["condition"], x["repeat"]) == (t, c, rep)), None)
                if r is None or ratio(r) is None:
                    continue
                x = i - group / 2 + slot * (j + 0.5) + (k - (len(repeats) - 1) / 2) * slot * 0.38
                ok = bool(r.get("primary_success"))
                ax.plot(x, ratio(r), "o", ms=8, mew=2, mec=COLORS.get(c, ink2),
                        mfc=COLORS.get(c, ink2) if ok else "white", zorder=3)
    ax.set_xticks(range(len(tasks)), tasks, color=ink)
    ax.set_xlim(-0.6, len(tasks) - 0.4)
    ax.set_ylim(0, max(1.05, max(ratio(r) or 0 for r in runs) * 1.08))
    ax.set_ylabel("time ratio vs original (lower = faster)", color=ink2)
    ax.yaxis.grid(True, color=grid, lw=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(grid)
    ax.tick_params(colors=ink2, length=0)
    handles = [Line2D([], [], ls="", marker="o", ms=8, mew=2, mec=COLORS.get(c, ink2), mfc=COLORS.get(c, ink2),
                      label=c) for c in conds]
    handles += [Line2D([], [], ls="", marker="o", ms=8, mew=2, mec=ink2, mfc="white", label="failed (hollow)"),
                Line2D([], [], color=ink2, lw=2, label="threshold")]
    ax.legend(handles=handles, loc="lower left", bbox_to_anchor=(0, 1.02), ncol=len(handles), frameon=False,
              fontsize=8.5, labelcolor=ink, handletextpad=0.3, columnspacing=1.2)
    ax.set_title("Speed ratio of every run, by task", loc="left", color=ink, fontsize=11, pad=30)
    fig.tight_layout()
    fig.savefig(path, facecolor="white")
    plt.close(fig)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--batch", required=True, help="batch name under results/")
    ap.add_argument("--out", type=Path, help="write the Markdown here instead of stdout")
    ap.add_argument("--chart", action="store_true", help="also write ratios.png next to --out and embed it")
    a = ap.parse_args(argv)
    batch_dir = REPO / "results" / a.batch
    if not (batch_dir / "runs.jsonl").is_file():
        print(f"report: no results/{a.batch}/runs.jsonl", file=sys.stderr)
        return 2
    runs = load(batch_dir)
    chart = None
    if a.chart:
        if not a.out:
            print("report: --chart needs --out (the PNG goes next to the report)", file=sys.stderr)
            return 2
        png = a.out.parent / "ratios.png"
        draw_chart(runs, png)
        chart = png.name
    text = report(a.batch, runs, chart)
    if a.out:
        a.out.write_text(text + "\n")
        print(f"wrote {a.out}" + (f" and {a.out.parent / chart}" if chart else ""))
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
