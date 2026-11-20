"""Final-batch analysis for results/final-1 (read-only).

Usage: python3 results/final-1/analysis.py [--log BATCH_LOG] [--out data.json]
Prints the primary table; --out also writes every derived number as JSON. --log (the batch
service log, kept locally) adds the usage-guard pause lines.

Primary (plan section "Analysis and reporting"): aggregate per task first (success rate over the
2 repeats), then compare each condition with `none` by paired task-level differences, with a
task-level paired bootstrap 95% CI (10,000 resamples, seed 20261120). A sign-flip permutation
p-value is added as a supplementary, not predeclared, statistic.
"""
import argparse, json, random, statistics as st
from collections import Counter
from pathlib import Path

BATCH = Path(__file__).resolve().parent
REPO = BATCH.parents[1]
ap = argparse.ArgumentParser()
ap.add_argument("--log", type=Path)
ap.add_argument("--out", type=Path)
args = ap.parse_args()
LOG, OUT = args.log, args.out
CONDS = ["none", "cpph", "pstack", "superpowers"]
TASKS = ["T02", "T04", "T05", "T06", "T07", "T08", "T10", "T11"]
WASTE = ["T02", "T04", "T08", "T10"]
B, SEED = 10_000, 20261120

recs = [json.loads(l) for l in open(BATCH / "runs.jsonl")]
infra = [r for r in recs if r.get("category") == "infrastructure"]
final = {}
for r in sorted(recs, key=lambda r: r["attempt"]):
    if r.get("category") != "infrastructure":
        final[(r["task"], r["condition"], r["repeat"])] = r
runs = list(final.values())
assert len(runs) == 64, len(runs)
unscored = [r["attempt_id"] for r in runs if r["primary_success"] is None]


def med(xs):
    xs = [x for x in xs if x is not None]
    return st.median(xs) if xs else None


def boot_ci(vals):
    rng = random.Random(SEED)
    n = len(vals)
    means = sorted(sum(rng.choice(vals) for _ in range(n)) / n for _ in range(B))
    return means[int(0.025 * B)], means[int(0.975 * B) - 1]


def signflip_p(d):
    nz = [x for x in d if x != 0]
    obs = abs(sum(nz))
    k = len(nz)
    if k == 0:
        return 1.0
    hits = 0
    for m in range(2 ** k):
        s = sum(x if (m >> i) & 1 else -x for i, x in enumerate(nz))
        hits += abs(s) >= obs - 1e-12
    return hits / 2 ** k


# per task x condition success rate
rate = {c: {t: st.mean(bool(final[(t, c, rp)]["primary_success"]) for rp in (1, 2)) for t in TASKS} for c in CONDS}
primary = {}
for c in CONDS:
    v = [rate[c][t] for t in TASKS]
    lo, hi = boot_ci(v)
    row = {"rate": st.mean(v), "ci": [lo, hi],
           "runs_passed": sum(bool(final[(t, c, rp)]["primary_success"]) for t in TASKS for rp in (1, 2)),
           "tasks_all_passed": sum(rate[c][t] == 1 for t in TASKS)}
    if c != "none":
        d = [rate[c][t] - rate["none"][t] for t in TASKS]
        dlo, dhi = boot_ci(d)
        row.update(diff=st.mean(d), diff_ci=[dlo, dhi], better=sum(x > 0 for x in d), worse=sum(x < 0 for x in d),
                   tied=sum(x == 0 for x in d), signflip_p=signflip_p(d), per_task_diff=dict(zip(TASKS, d)))
    primary[c] = row

grid = {t: {c: [{"repeat": rp, "outcome": final[(t, c, rp)]["outcome"],
                 "ucb": (final[(t, c, rp)].get("score") or {}).get("ratio_ucb"),
                 "median": (final[(t, c, rp)].get("score") or {}).get("ratio_median"),
                 "peak_live": ((final[(t, c, rp)].get("score") or {}).get("memory_ratios") or {}).get("peak_live"),
                 "agent_s": final[(t, c, rp)]["agent_wall_s"]} for rp in (1, 2)] for c in CONDS} for t in TASKS}
threshold = {t: next((final[(t, c, rp)].get("score") or {}).get("ratio_threshold") for c in CONDS for rp in (1, 2)
                     if final[(t, c, rp)].get("score")) for t in TASKS}

per = {}
for c in CONDS:
    rc = [r for r in runs if r["condition"] == c]
    sc = [r for r in rc if r.get("score")]
    ok = [r for r in rc if r["primary_success"]]
    pl = lambda rr: [r["score"]["memory_ratios"].get("peak_live") for r in rr if r.get("score") and r["score"].get("memory_ratios")]
    comp = Counter()
    for r in sc:
        s = r["score"]
        for k in ("build", "public_tests", "hidden_tests", "sanitizers", "performance", "memory"):
            if s.get(k) not in ("pass", None):
                comp[k] += 1
        if s.get("edit_integrity") is False:
            comp["edit_integrity"] += 1
    def tucb(t, cc):
        v = [(final[(t, cc, rp)].get("score") or {}).get("ratio_ucb") for rp in (1, 2)]
        v = [x for x in v if x is not None]
        return st.mean(v) if v else None
    t_task_ucb = {t: tucb(t, c) for t in TASKS}
    act = [r.get("activated") for r in rc]
    per[c] = {
        "outcomes": dict(Counter(r["outcome"] for r in rc)),
        "fail_components": dict(comp),
        "ucb_median_success": med([r["score"]["ratio_ucb"] for r in ok]),
        "ucb_median_all": med([r["score"]["ratio_ucb"] for r in sc]),
        "ratio_median_success": med([r["score"]["ratio_median"] for r in ok]),
        "task_mean_ucb": t_task_ucb,
        "mem_median_all": med(pl(sc)), "mem_le80_all": sum(x <= 0.80 for x in pl(sc) if x is not None), "mem_n_all": len([x for x in pl(sc) if x is not None]),
        "mem_median_ok": med(pl(ok)), "mem_le80_ok": sum(x <= 0.80 for x in pl(ok) if x is not None), "mem_n_ok": len([x for x in pl(ok) if x is not None]),
        "mem_waste_median": med(pl([r for r in sc if r["task"] in WASTE])),
        "mem_waste_le80": sum(x <= 0.80 for x in pl([r for r in sc if r["task"] in WASTE]) if x is not None),
        "time_median": med([r["agent_wall_s"] for r in rc]), "time_max": max(r["agent_wall_s"] for r in rc),
        "time_max_run": max(rc, key=lambda r: r["agent_wall_s"])["attempt_id"],
        "time_total": sum(r["agent_wall_s"] for r in rc),
        "timeouts": sum(r["outcome"] == "timeout" for r in rc),
        "tokens_total": sum(r["usage"]["total"]["total_tokens"] for r in rc),
        "tokens_median": med([r["usage"]["total"]["total_tokens"] for r in rc]),
        "cost_total": sum(r["usage"]["cost_estimate_usd"] for r in rc),
        "cost_median": med([r["usage"]["cost_estimate_usd"] for r in rc]),
        "cost_per_success": (sum(r["usage"]["cost_estimate_usd"] for r in rc) / len(ok)) if ok else None,
        "subagent_threads": sum(r["usage"]["subagent_threads"] for r in rc),
        "runs_with_subagents": sum(r["usage"]["subagent_threads"] > 0 for r in rc),
        "tool_calls_median": med([r["usage"]["tool_calls"] for r in rc]),
        "activated": sum(a is True for a in act), "activation_null": sum(a is None for a in act),
        "model_deviations": [(r["attempt_id"], r["usage"]["model_deviations"]) for r in rc if r["usage"]["model_deviations"]],
        "eval_s_total": sum(r.get("evaluator_wall_s") or 0 for r in rc),
        "points": [{"id": r["attempt_id"], "task": r["task"], "ok": bool(r["primary_success"]), "agent_s": r["agent_wall_s"],
                    "peak_live": (r.get("score") or {}).get("memory_ratios", {}).get("peak_live"),
                    "cost": r["usage"]["cost_estimate_usd"], "tokens": r["usage"]["total"]["total_tokens"]} for r in rc],
    }
    if c != "none":
        dd = [t_task_ucb[t] - tucb(t, "none") for t in TASKS if t_task_ucb[t] is not None and tucb(t, "none") is not None]
        per[c]["ucb_diff_vs_none"] = st.mean(dd)
        per[c]["ucb_diff_ci"] = list(boot_ci(dd))

# cpph-specific behaviour
cpph_beh = Counter()
for r in runs:
    if r["condition"] != "cpph":
        continue
    a = json.load(open(REPO / r["run_dir"] / "activation.json"))
    inv = a.get("cpph_cli_invocations") or {}
    cpph_beh["profiled"] += inv.get("profile", 0) > 0
    cpph_beh["delivered"] += "delivered" in ((a.get("workspace") or {}).get("cpph") or {}).get("attempt_states", [])
    cpph_beh["profile_calls"] += inv.get("profile", 0)

ts = sorted(r["timestamps"]["attempt_start"] for r in recs)
te = sorted((r["timestamps"].get("eval_end") or r["timestamps"]["post_end"]) for r in recs)
pauses = []
if LOG and LOG.exists():
    pauses = [l.strip() for l in LOG.read_text().splitlines() if "paused until" in l or "] resumed" in l]

out = dict(conds=CONDS, tasks=TASKS, threshold=threshold, primary=primary, rate=rate, grid=grid, per=per,
           cpph_behaviour=dict(cpph_beh), attempts=len(recs), infra_attempts=len(infra),
           reruns=sum(bool(r.get("rerun", {}).get("rerun")) for r in recs), resumed=sum(bool(r.get("resumed")) for r in recs),
           unscored=unscored, start=ts[0], end=te[-1], pauses=pauses,
           reconciliation=dict(Counter(r["usage"]["reconciliation"] for r in runs)),
           total_complete=sum(r["usage"]["total_complete"] for r in runs))
if OUT:
    OUT.write_text(json.dumps(out, indent=1))
print(json.dumps({c: {k: primary[c][k] for k in primary[c] if k != "per_task_diff"} for c in CONDS}, indent=1))
print("unscored:", unscored, "infra:", len(infra), "reruns:", out["reruns"])
