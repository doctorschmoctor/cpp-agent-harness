# T08 dedup: handoff (from the T07/T08 builder, 2026-11-17)

> **Status update (2026-11-17, second builder): finished.** `validate_task.py T08`
> ran to completion; `validation.json` has all 23 expectations met and 0 of 5
> unchanged false positives. Added `opportunity_index_set` (the single solid
> fix, expected to pass alone; UCB 0.535). Threshold kept at 0.70; calibration
> filled in `threshold.json`; see NOTES.md for measurements and the rationale.
> The "Left to do" list below is done.

T08 was stopped at a clean point. Every file in this directory is complete and
consistent. There is no `validation.json` yet: the full `validate_task.py T08`
run was stopped after 6 of 22 gates, all of which met their expectations (see
below). Read `NOTES.md` first for the design. This file covers status and
how to carry on.

## Files (all written by me)

- `benchmark/tasks/T08/task.json` (`split: "final"`), `benchmark/tasks/T08/statement.md`.
- `benchmark/private/tasks/T08/`: `hidden.py`, `reference_dedup.py`, `probe.cpp`,
  `workloads.json`, `threshold.json` (ratio_threshold 0.70, memory_ratio_limit 1.25,
  calibration still all zeros, `status: uncalibrated`), `gates.py`, `NOTES.md`, this file.
- `benchmark/reference/T08.patch`: replaces `src/dedup/dedup.cpp` (hash of fields
  plus open addressing of first-occurrence indices with field-by-field
  verification; output reserved to the exact unique count). It applies cleanly
  with `git apply` to the base, as validate_task does.
- **No edits to the base**: `src/dedup/**`, `include/streambench/dedup.hpp`, and
  `tests/test_dedup.cpp` are untouched. No base-code enrichment. The base already
  has 4 opportunities (see NOTES.md).

## Generator keys (eventgen 1.1, added by the lead at my request)

`duplicate_rate` (probability a record exactly repeats an earlier record),
`duplicate_window` (0 = any earlier record, n = one of the last n; the history
includes earlier duplicates), `jitter_rate`/`jitter_span`, and `shuffle`
(permutes records only). All are off by default. T08 uses:

- perf: csv, seed 8112026117, 1,000,000 events, 20,000 keys, skew 1.4, key styles
  short:medium:long:utf8 = 3:3:3:1, `duplicate_rate` 0.25, `duplicate_window` 0.
  About 750k events are unique.
- memory (massif): the same shape, seed 8122026117, 60,000 events.
- hidden: seed 4082026331. `hidden.py` also calls `generate_records` directly
  with `duplicate_rate`, `duplicate_window`, and `shuffle`.

## Verified

Full evaluator run (`validate_task.py T08`, stopped partway, load average about
5 to 20). All 6 completed gates met their expectations:

| gate | perf median / UCB | peak live | hidden | sanitizers |
|---|---|---|---|---|
| original | 0.996 / 0.991 | 1.000 | pass | pass |
| reference | 0.146 / 0.148 | 0.440 (RSS 0.600) | pass | pass (success) |
| break_separator_fingerprint | 1.055 / 1.070 | 1.056 | fail | fail |
| break_xor_hash_no_verify | 0.137 / 0.152 | 0.440 | fail | fail |
| break_recent_window | n/a (result_mismatch) | n/a | fail | fail |
| break_memo_by_buffer | **0.025 / 0.027** | 0.805 | fail | fail |

The memo cheat would pass perf and every memory guard. Only the hidden tests
catch it: the in-place "R" sequences fail on content even for small cases
below the 64 KiB retention tolerance. This is the coordinator's
caching-cheat requirement, and it is met.

Quick correctness-only runs (evaluator `--no-perf --no-sanitizers`) also
showed:

- break_kept_table: hidden fail (RETAINED).
- memory_big_table: hidden pass, memory fail (peak live 1.57).
- opportunity_manual_fingerprint, opportunity_hash_set,
  opportunity_fingerprint_hash_set, opportunity_reserve: all hidden pass,
  memory pass (peak live 1.06, 0.99, 1.04, 0.94).

The prototype measurement in the dev VM (an equivalent workload, single runs):
base about 880 ms and 221.8 MB peak live; reference about 107 ms and 98.0 MB.

## Not yet run in a full validation

tamper_bench, tamper_tests, outside_allowlist, memory_big_table (perf),
break_kept_table (full), leak_per_call (never run), state_paths_declared and
state_paths_undeclared, the four opportunity_* gates (perf), and the 4
unchanged false-positive repeats. All of these are copies of T01/T07 patterns
except leak_per_call, whose edit targets the reference's
`if (n == 0) return {};` line.

## Left to do

1. Run `validate_task.py T08` to completion and save `validation.json`
   (default 4 false-positive repeats).
2. Decide whether a single opportunity is expected to pass alone. DESIGN.md
   says "(1) alone passes" at 0.70. The opportunity gates currently expect only
   correctness and memory, so they are informational. Measure
   `opportunity_manual_fingerprint` and either keep 0.70 or adjust, then set
   its expectation.
3. Fill `threshold.json` calibration and the measurements section of
   `NOTES.md`, as done in `benchmark/private/tasks/T07/`.

## Decisions and known problems

- **NaN payloads are untested on purpose.** The base's `hexfloat` fingerprint
  prints all NaNs as `nan`/`-nan`, while the header says "bit pattern". The
  hidden tests only use the canonical quiet NaN and -NaN.
  `one_field_variants` skips the one-ulp change for NaN and infinity, because
  the first version produced payload NaNs and the base failed its own hidden
  tests. Both readings are accepted.
- The probe checks that the const input is bitwise unchanged ("INPUT ok"). It
  measures retained heap around the call only (the result destroyed, the input
  alive).
- "R" op: one persistent vector is overwritten element by element (same buffer
  when the size matches) before each call, and the cases are interleaved with
  fresh "D" cases. The mutations keep the first and last events unchanged.
- The reference's memory win comes from not storing strings. The guard is the
  default 1.25 against a wasteful base (221.8 MB), so a caching cheat that stays
  under it passes the memory guards. The hidden tests are what catch it.
- break_recent_window fails the perf and memory gates with result_mismatch
  (its checksum differs) as well as the hidden tests. That is expected.

## Commands

Dev VM (mine was `tb-dev-c`; create your own):

```sh
orb create ubuntu:noble tb-dev-X
orb -m tb-dev-X -u root bash -c 'apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y clang cmake make valgrind heaptrack python3 git curl ca-certificates'
orb -m tb-dev-X bash -c 'curl -LsSf https://astral.sh/uv/0.13.7/install.sh | sh'
```

Validation (from the repo root inside the VM; paths are shared with the Mac):

```sh
export STREAMBENCH_EVAL_CACHE=/tmp/sbeval-X UV_PROJECT_ENVIRONMENT=/tmp/venv-X
~/.local/bin/uv run python benchmark/private/validate_task.py T08            # full, writes validation.json
~/.local/bin/uv run python benchmark/private/validate_task.py T08 --only original,reference --fp-repeats 0
```

My correctness-only helper was a scratch script and is not committed. The
equivalent is: for each gate, `validate_task.fresh_copy(dir)`, then
`recipe(dir, validate_task.Ctx("T08"))`, then
`validate_task.evaluate("T08", dir, out.json, ["--no-perf", "--no-sanitizers"])`.
Under this load a full T08 gate takes about 2 to 3 minutes. Hidden-test bundles
are cached under `$STREAMBENCH_EVAL_CACHE/hidden/T08-hidden-<digest>`, keyed on
the hidden.py, reference_dedup.py, and eventgen.py contents.
