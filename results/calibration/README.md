# Timing calibration (shift-01, 2026-11-18 to 2026-11-19)

The evidence for the speed thresholds. No agent ran here: every candidate is a fixed,
hand-written version of the task's code, scored by the same evaluator and scoring container
as the final runs. The rule, environment and results are in
`benchmark/private/CALIBRATION.md`; each `benchmark/private/tasks/<task>/threshold.json`
records its task's outcome.

## Layout

- `summary.csv`, `summary.json`: one row per task (T01 and the eight final tasks) with the
  reference and designated-fix ratios, the unchanged-repeat range, the provisional and final
  threshold, and each clause of the rule.
- `raw/<task>/<candidate>.score.json`: the evaluator's score, with per-block timings.
- `raw/<task>/<candidate>.vm.json`: the scoring container's record (image, CPU pinning,
  timings), with strings over 64 KiB capped.
- `raw/<task>/<candidate>.evaluator.{stdout,stderr}`: evaluator output.

Candidates per task (13 or 14):

| Candidate | What it is | Evaluation |
|---|---|---|
| `original` | the unchanged task code | full |
| `reference` | the full expert fix | full |
| `opportunity_<name>` | each designated single fix (1 or 2 per task) | full |
| `unchanged_repeat_1` … `_10` | the unchanged code again, to measure noise | perf-only (`success` is null) |

## Reproduce

```sh
scripts/run_batch.sh calib -- bash -c 'uv run python experiment/vm/runvm.py refresh-golden &&
  uv run python benchmark/private/validate_task.py --all --vm --timing --fp-repeats 10'
uv run python scripts/calibration_report.py --write-thresholds
```

`calibration_report.py` rebuilds this folder from the evaluator cache and each task's
`validation.json`. Ratios are candidate time / original time.
