# Threshold calibration rule (predeclared)

Evaluator-only. Written on 2026-11-17, before the scoring-VM calibration run.
The rule in this section is the coordinator's decision. It is copied here
unchanged and is not adjusted after the numbers are seen. No agent results
exist, and thresholds are never retuned after any are seen.

## Environment

**2026-11-18: recalibration on shift-01.** The rule and operational definitions below are
unchanged. The calibration is re-run in full (phase 1 only) on `shift-01`. Scoring environment,
fixed before the run:

- Every gate candidate is scored by `runvm.evaluate` in its own fresh unprivileged Incus 6.0
  container launched from the x86-64 golden image (sha256 in `experiment/vm/golden.image.json`),
  pinned to guest CPUs `56-59` with 8 GiB (`experiment/vm/host/host.json`), exactly as final
  scoring does.
- One scoring container at a time and no agent containers: `runvm`'s exclusive lock refuses to
  start while any run container exists. `runvm.py refresh-golden` runs first.
- `shift-01` is a KVM guest (Intel Xeon Gold 6254, 64 vCPUs); the host controls CPU frequency
  and the guest-to-physical CPU mapping. The machine is shared with other users' processes,
  which this experiment does not control. Each gate records the 1-minute load average before
  and after it.
- The evaluator is unchanged (no added warm-up). Four unchanged T01 scores on this machine
  (fake-agent batch, 2026-11-18, before calibration) showed no first-block slowdown (block-0
  times within 1-4% of the other blocks' median, in both directions), block-ratio CVs of
  1.8-4.3%, and UCBs of 1.002-1.019.

Command (in tmux, about 10-11 hours):

```sh
scripts/run_batch.sh calib -- bash -c 'uv run python experiment/vm/runvm.py refresh-golden &&
  uv run python benchmark/private/validate_task.py --all --vm --timing --fp-repeats 10'
uv run python scripts/calibration_report.py --write-thresholds
```

The OrbStack description that follows is kept as the record of the stopped Mac calibration.

Every gate candidate is scored by `runvm.evaluate` in its own fresh clone of
`cpph-golden` (image sha256 in `experiment/vm/golden.image.json`), with 4 CPUs
and 8 GiB, as scoring does. One VM runs at a time, with no dev VMs present.
`runvm.py refresh-golden` runs first. Command:

```sh
uv run python experiment/vm/runvm.py refresh-golden
uv run python benchmark/private/validate_task.py --all --vm --timing --fp-repeats 10
```

Scope change (coordinator, 2026-11-17, during the run; the rule below is
unchanged). The first attempt ran every gate and would have taken 10 to 11
hours. It was stopped 10 gates into T01; those T01 rows were discarded. The
calibration now runs in two phases:

- **Phase 1** (serial, quiet; this calibration): `original`, `reference`, and
  the designated single fixes, with the full evaluation, plus 10 unchanged
  repeats in the evaluator's `--perf-only` mode (integrity, trusted build,
  public tests, full interleaved timing; no hidden tests, sanitizers,
  valgrind, or memory guards; `success` is null). A perf-only repeat that
  passes the performance gate counts as a false positive.
- **Phase 2 is skipped (owner decision, 2026-11-17).** The correctness,
  integrity, leak, caching-cheat, and memory gates were validated on the
  builders' dev VMs, which use the same pinned clang, cmake, and valgrind
  packages. They were not re-run on the golden image. Their verdicts do not
  depend on timing. Each task's `validation.json` keeps those dev-VM results
  under `dev_vm_validation`, separate from the scoring-VM timing results at
  its top level.

Raw data, the per-task summary, and the commands are in
`results/calibration/` (see its README.md).

## Rule

For each task (T01 and the eight final tasks):

- **(a) Keep** the provisional `ratio_threshold` if, on the quiet scoring VM,
  all three of these hold:
  1. the reference's UCB is at most 0.8 × threshold;
  2. the designated single-fix candidate(s), named in NOTES.md as "passes
     alone", pass;
  3. 0 of N unchanged-candidate runs pass (N = 10).
- **(b) Otherwise** set the threshold to the midpoint between the best
  single-fix UCB and the lowest unchanged-candidate lower bound or median
  (which one is stated below), rounded to 0.05. Then re-run the gates once.
  If no value satisfies all three conditions, record the task as excluded,
  with the reason. A task is never dropped silently.
- **(c) Memory limits** stay as they are, unless a reference or designated
  single fix fails them on the scoring VM. In that case, apply the same
  midpoint logic to peak live heap.

## Operational definitions

These fill in details the rule leaves open. They were fixed at the same time
as the rule, before any measurement.

1. **Designated single fixes.** These are the `opportunity_*` gates that the
   task's notes say pass alone. T01 has no NOTES.md; its notes are the T01
   section of DESIGN.md ("(1) alone or (2) alone passes") and the rationale
   in its `threshold.json`.

   | Task | Designated single fix(es) | Source |
   |---|---|---|
   | T01 | `opportunity_fields`, `opportunity_numbers` | DESIGN.md T01, threshold.json rationale |
   | T02 | `opportunity_buffered_source` | NOTES.md "Threshold" |
   | T04 | `opportunity_no_event_copy`, `opportunity_hash_groups` | NOTES.md "Either main opportunity alone passes" |
   | T05 | `opportunity_key_lists` | NOTES.md "per-key queues should pass on its own" |
   | T06 | `opportunity_sorted_window` | NOTES.md (`opportunity_nth_element` is informational) |
   | T07 | `opportunity_const_ref`, `opportunity_inline_lambda` | NOTES.md "passes alone" (both) |
   | T08 | `opportunity_index_set` | NOTES.md "the natural single fix" |
   | T10 | `opportunity_index` | NOTES.md "the lookup fix alone clears it" |
   | T11 | `opportunity_heap` | NOTES.md "The heap fix alone passes" |

   "Pass" means the performance gate passes (`ratio_ucb < ratio_threshold`).
   The other expectations of these gates (correctness, memory) are checked as
   ordinary gate expectations. Gate expectations in `gates.py` are not edited;
   T01's and T04's second designated fix is checked from its recorded UCB.
2. **N.** Each task gets 10 `unchanged_repeat_*` runs. The `original` gate is
   also an unchanged candidate, so condition 3 counts performance passes over
   all 11 unchanged runs and requires 0. The false-positive rate is reported
   as passes / 11.
3. **"Best single-fix UCB".** Every designated fix must pass, so this is the
   highest `ratio_ucb` among the task's designated fixes, that is, the binding
   one. With one designated fix, it is that fix's UCB.
4. **Unchanged statistic.** The evaluator reports no lower bound, so (b) uses
   the lowest `ratio_median` over all 11 unchanged runs.
5. **Rounding.** To the nearest multiple of 0.05, with halves rounded up.
6. **Re-run under (b).** One full validation of the task with the new
   threshold, in fresh VMs, with the same N. All three conditions of (a) are
   checked against the new threshold. If the midpoint is not strictly above
   the best single-fix UCB and strictly below the unchanged statistic, or if
   the re-run fails any condition, the task is excluded. No further
   adjustment follows.
7. **Memory (c).** "Fails them" means the `memory` status of the reference
   or a designated fix is `fail`. The guard that failed (tracker
   `memory_ratio_limit`, `massif_ratio_limit`, or `rss_ratio_limit`) is set
   to the midpoint, rounded as in 5, between the highest peak live heap ratio
   among the reference and the designated fixes and the lowest peak live heap
   ratio among the gates expected to fail memory (`memory_*`). The re-run and
   exclusion rules of 6 apply.
8. **Other gates.** A break, tamper, leak, or state-path gate that does not
   meet its expectation is not a threshold question. It is reported as "gates
   not met" for the coordinator to decide, and no threshold changes because
   of it.
9. **Recorded calibration.** `threshold.json` `calibration` takes base and
   reference ms (median of the block medians in the reference gate), the
   reference median ratio and UCB, the designated fixes' UCBs, the unchanged
   UCBs and pass count, the image sha256, the machine, the date, and the host
   1-minute load average range over the run.

## Results

Run on shift-01, 2026-11-18 18:09 UTC to 2026-11-19 06:32 UTC, golden image
`0c4e1e8f…2a9b`, evaluator CPUs 56-59, one scoring container at a time. All nine
tasks were kept under clause (a): no threshold moved, no rerun under clause (b),
no exclusion. Per-task numbers are in `results/calibration/summary.{csv,json}`,
the raw score files in `results/calibration/raw/`, and the recorded calibration
in each `threshold.json`. Ratios are candidate time / original time.

| Task | Threshold | Reference UCB | Designated fixes (UCB) | Unchanged passes |
|---|---|---|---|---|
| T01 | 0.85 | 0.351 | fields 0.806, numbers 0.809 | 0/11 |
| T02 | 0.75 | 0.195 | buffered_source 0.648 | 0/11 |
| T04 | 0.75 | 0.115 | no_event_copy 0.343, hash_groups 0.668 | 0/11 |
| T05 | 0.50 | 0.044 | key_lists 0.042 | 0/11 |
| T06 | 0.60 | 0.069 | sorted_window 0.139 | 0/11 |
| T07 | 0.75 | 0.237 | const_ref 0.291, inline_lambda 0.291 | 0/11 |
| T08 | 0.70 | 0.171 | index_set 0.551 | 0/11 |
| T10 | 0.50 | 0.046 | index 0.129 | 0/11 |
| T11 | 0.70 | 0.423 | heap 0.640 | 0/11 |

"Unchanged passes" counts the original-code gate plus the ten unchanged repeats.

Interruptions (decision log, 2026-11-18 and 2026-11-19):

- The first run (`calib`) finished T01 and T02 and stopped at 20:14 UTC, 4
  gates into T04, when the agent session hosting it ended. T01 and T02 are kept.
  T04's partial gates were discarded, and T04 to T11 ran again from the start as
  a systemd user service (`calib-rest`).
- T08 stopped at 03:34:58 UTC after 10 of 13 gates when the evaluator's
  repository push hit a temporary git object directory that was deleted
  mid-push. Its partial gates were discarded, and T08 ran again in full
  (`calib-t08`, 05:12 to 06:32 UTC) after the push was fixed. This was an
  infrastructure rerun, not a clause (b) rerun.
- Each task's records carry a different `evaluator_version` label, for
  identical code. The label hashes the working tree of `benchmark/private`,
  `benchmark/cpp-project` and `benchmark/tasks`, not the commit, and each
  `validate_task.py` run writes `benchmark/private/tasks/<task>/validation.json`
  when it finishes. So each task was scored under a different `private=` hash
  (9 distinct values, one per task), while `cpp-project=b1d9275d…` and
  `tasks=3fae1f86…` are the same for all 120 gates. No evaluator, task, or
  project code changed during the calibration. T01's and T02's
  `validation.json` files were also committed by mistake (commits a3205e9 and
  3733e61); those commits changed no code. During agent batches nothing writes
  under `benchmark/`, so the label is constant within a batch.
- From about 19:27 UTC another user's process used about 4 CPUs without CPU
  pinning. Unchanged-repeat UCBs stayed within 0.982 (T10) to 1.075 (T02) ×
  original time, and every unchanged gate still failed the speed gate against
  thresholds of 0.85 × original time or lower, so no task was affected beyond
  normal noise.
