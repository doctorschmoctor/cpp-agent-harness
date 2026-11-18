# Threshold calibration in the scoring VM

This folder holds the timing calibration that set the frozen latency thresholds. Each measurement ran in a fresh golden-image VM, as scoring does. The rule was predeclared in `benchmark/private/CALIBRATION.md` before any of these numbers existed: clause (a) keeps a threshold, (b) moves it to a midpoint, and (c) covers memory.

## Files

| File | Contents |
|---|---|
| `summary.csv`, `summary.json` | One row per task (T01 and the 8 final tasks). Each row has base and reference ms, the reference's median ratio and UCB, each designated single fix's median and UCB, false positives over the unchanged runs, the UCB range, the provisional and final threshold, the decision and rule clause, the three rule conditions, the memory limit, the reference's peak-live/RSS/massif ratios, the image sha256, the date, the host 1-minute load range, and wall seconds. `summary.json` holds the same data with nested designated fixes. |
| `raw/<task>/<gate>.score.json` | The evaluator's full score: per-block base and candidate timings, the block ratios, and the memory and correctness results. Strings over 64 KiB are capped. |
| `raw/<task>/<gate>.vm.json` | The scoring VM's record: image sha256, golden refresh, limits, create and destroy times, and the evaluator command and wall time. |
| `raw/<task>/<gate>.evaluator.{stdout,stderr}` | The evaluator's console output, capped at 64 KiB. Massif and heaptrack output files are omitted. |

These are the gates for each task:

- `original`: the unchanged base, with the full evaluation.
- `reference`: the reference patch, with the full evaluation.
- The designated single fixes (`benchmark/private/CALIBRATION.md`, definition 1), with the full evaluation.
- `unchanged_repeat_1`..`10`: the unchanged base again, in evaluator `--perf-only` mode. This mode runs integrity, the trusted build, the public tests, and the full interleaved timing. It sets `success` to `null`.

A false positive is an unchanged run (`original` or a repeat) whose performance gate passes. The rate is that count over 11.

The correctness, integrity, leak, caching-cheat, and memory gates were not re-run here, by owner decision. Their dev-VM results are in each `benchmark/private/tasks/<task>/validation.json` under `dev_vm_validation`.

## Commands

```sh
uv run python experiment/vm/runvm.py refresh-golden
uv run python benchmark/private/validate_task.py --all --vm --timing --fp-repeats 10
uv run python scripts/calibration_report.py --write-thresholds
```

`validate_task.py` writes each task's `validation.json`. Each gate's score and VM record go to the evaluator cache, `~/.cache/streambench-eval/validate/<task>/`. `calibration_report.py` then:

1. Applies the rule.
2. Copies the raw files here.
3. Writes the summaries.
4. Embeds the dev-VM gate results from Git HEAD into each `validation.json`.
5. With `--write-thresholds`, records the calibration in each `threshold.json` that clause (a) keeps.
