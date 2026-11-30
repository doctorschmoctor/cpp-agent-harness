# Batch `final-1`: results at a glance

64 scored runs: 8 tasks × 4 conditions × 2 repeats. A run passes only if every gate passes (integrity, build, public and hidden tests, sanitizers, speed, memory). Ratio = the evaluator's upper bound on candidate time ÷ original time; lower is faster, and it must be below the task's threshold. This page is descriptive; it is not the predeclared analysis.

## By condition

| Condition | Runs passed | Tasks passed both times | Median ratio | Median minutes | Median tokens (M) | Total cost | Cost per pass | Minutes per pass |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **none** | 12/16 | 5/8 | 0.53 | 1.4 | 0.20 | $0.73 | $0.06 | 2.1 |
| **cpph** | 15/16 | 7/8 | 0.38 | 5.0 | 1.67 | $3.33 | $0.22 | 6.2 |
| **pstack** | 14/16 | 6/8 | 0.48 | 2.6 | 1.41 | $2.56 | $0.18 | 3.1 |
| **superpowers** | 13/16 | 6/8 | 0.41 | 1.8 | 0.38 | $1.03 | $0.08 | 2.2 |

## By task

Each cell lists the repeats in order: ✅ passed, ❌ failed, then the ratio.

| Task (threshold) | none | cpph | pstack | superpowers |
| --- | :---: | :---: | :---: | :---: |
| T02 (<0.75) | ✅0.64 / ✅0.71 | ✅0.58 / ✅0.54 | ✅0.65 / ✅0.55 | ✅0.62 / ✅0.69 |
| T04 (<0.75) | ✅0.48 / ✅0.35 | ✅0.37 / ✅0.36 | ✅0.48 / ✅0.43 | ✅0.35 / ✅0.35 |
| T05 (<0.5) | ❌0.56 / ❌0.65 | ✅0.25 / ✅0.26 | ❌1.31 / ✅0.35 | ❌0.73 / ✅0.29 |
| T06 (<0.6) | ✅0.51 / ✅0.51 | ✅0.53 / ✅0.48 | ✅0.51 / ✅0.47 | ✅0.51 / ✅0.50 |
| T07 (<0.75) | ✅0.29 / ✅0.30 | ✅0.22 / ✅0.22 | ✅0.30 / ✅0.30 | ✅0.30 / ✅0.30 |
| T08 (<0.7) | ❌0.90 / ✅0.55 | ✅0.52 / ✅0.39 | ✅0.39 / ✅0.54 | ✅0.40 / ✅0.42 |
| T10 (<0.5) | ✅0.11 / ✅0.04 | ✅0.09 / ✅0.04 | ✅0.09 / ✅0.11 | ✅0.12 / ✅0.10 |
| T11 (<0.7) | ✅0.63 / ❌0.72 | ✅0.45 / ❌0.71 | ❌0.72 / ✅0.63 | ❌0.72 / ❌0.70 |

![Ratio per run against each task's threshold](ratios.png)

Filled dots passed, hollow dots failed; the gray bar is the task's threshold. The table above has every value.

## Failures

10 failed runs; 10 failed only the speed gate, and 5 of those were within 10% of the threshold.

| Task | Condition | Repeat | Failed gates | Ratio | Threshold | Over by | Near miss |
| --- | --- | --- | --- | --- | ---: | ---: | :---: |
| T05 | none | 1 | performance | 0.561 | 0.5 | +12.3% |  |
| T05 | none | 2 | performance | 0.650 | 0.5 | +29.9% |  |
| T05 | pstack | 1 | performance | 1.309 | 0.5 | +161.9% |  |
| T05 | superpowers | 1 | performance | 0.734 | 0.5 | +46.7% |  |
| T08 | none | 1 | performance | 0.902 | 0.7 | +28.8% |  |
| T11 | none | 2 | performance | 0.725 | 0.7 | +3.5% | yes |
| T11 | cpph | 2 | performance | 0.711 | 0.7 | +1.6% | yes |
| T11 | pstack | 1 | performance | 0.717 | 0.7 | +2.4% | yes |
| T11 | superpowers | 1 | performance | 0.724 | 0.7 | +3.4% | yes |
| T11 | superpowers | 2 | performance | 0.704 | 0.7 | +0.5% | yes |

## Profiling rounds

No `profile_rounds.json` in this batch's runs. For a batch run before they existed, write them on the run host from the workspace archives: `uv run python experiment/run.py profile-rounds --batch final-1`.

