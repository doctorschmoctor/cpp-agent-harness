# T05 rolling — design notes and measurements

Evaluator-only. Do not copy into a candidate workspace.

## Operation and base code

`rolling_stats(events, window)` in `src/rolling/rolling.cpp` returns, for each
event, the count, min and max of the same key's values whose timestamps lie in
`(t_i - window, t_i]`, over events `j <= i`. The base scans backwards over
**all** events in the window (every key), compares keys as strings, and folds
min and max with `std::min`/`std::max` newest first.

Base-code changes made while building the task (my module only):

- `include/streambench/rolling.hpp`: documented the tie rule that the base has
  always had (among values that compare equal to the min or max, such as 0.0
  and -0.0, the most recent is reported) and that NaN values give unspecified
  results. No code change, so the base snapshot's behavior is unchanged. The
  doc makes the ±0 hidden cases a test of a documented contract, not a guess.
- No other enrichment: the base already offers four independent
  opportunities (below).

## Opportunities (independent)

1. Per-key queues of in-window positions instead of the global backward scan
   (O(n·w_key) instead of O(n·W_all)). Gate recipe `opportunity_key_lists`.
2. Integer key ids instead of a string comparison per scanned event (keeps the
   global scan). Gate recipe `opportunity_key_ids`.
3. Monotonic queues for min and max per key: O(n) total (the reference).
4. Reserve the output vector: a large peak-heap win (the base's doubling
   growth peaks at 1.5x the final capacity), little time.

Trap: with monotonic queues, ties must keep the newest value (pop while
`back >= new` for min, `back <= new` for max). Popping only on strict
inequality keeps the oldest, which differs only for 0.0 versus -0.0 and fails
the hidden ±0 cases (`break_tie_oldest`). Queues of indices that compute
`t_j + window` or `t_i - window` are safe in every hidden case (see below).

## Hidden tests (`hidden.py`, `reference_rolling.py`, `probe.cpp`)

- Reference: Python, one position list per key, scanned backwards; written
  from the header contract. Expected outputs are cached by a hash of the
  sources, seed, and eventgen.
- Comparison is exact: count, and the IEEE bits of min and max. The operation
  does no arithmetic on values, so there is no floating-point tolerance and
  no summation-order question. The sign of zero is part of the documented tie
  rule.
- Cases: ~70 edge cases (empty, window 0/negative/INT64_MIN, unsorted at
  start/end/after equal timestamps, unsorted plus window 0, equal timestamps,
  window 1 and 2, exact window boundaries, windows larger than the span,
  negative timestamps, timestamps near both int64 ends, ±0 tie orders with and
  without expiry, infinities, extremes and subnormals, increasing/decreasing/
  zigzag values, all-distinct keys, tricky keys (empty, NUL, SSO boundary
  15/16 bytes, shared 40-byte prefixes, 5000-byte keys, UTF-8), a key that
  reappears after its window emptied); 400 fuzz cases (1–60 events, 1–5 keys,
  windows 1–8, small timestamp steps, a value pool full of ties); 9 generated
  cases from eventgen (2k–60k events, 1–2000 keys, short and long keys, bursty
  equal timestamps, negative timestamps, window 1, window 2^62, values sorted
  descending); and four same-size pairs (one value changed, one key changed,
  and only the window changed, all loaded into the same reused vector).
- Schedule: first pass, then a/b/a/c/a/d/d/a, then the three mutation chains
  with interleaved inputs, then 60 random repeats: 572 cases in full mode, 564
  in the "small" schedule (sanitizers, memcheck), which drops all generated
  cases but the 2k one.
- Overflow policy: every case keeps |timestamp| + window < 2^63, so the base's
  `t_i - t_j` and the common rewrites `t_i - window` / `t_j + window` are all
  well defined. Only an error case uses INT64_MIN as the window.
- Category and flags vary per event and are ignored by the contract.
- In-place mutation chains (coordinator requirement): load the 2k-event pair
  input, then patch a few elements of the probe's vector in place (same
  address and size): a middle value, its revert, a late key, the first value,
  the last value (to -0.0), a middle timestamp that makes the input unsorted
  (must raise), revert all, then the same contents with only the window
  changed. Three chains (two windows, shifted indices), interleaved with
  unrelated fuzz and edge inputs and full reloads. `break_memo_by_pointer`
  and `break_memo_fingerprint` (cache keyed on address, size, window, and the
  first and last events) fail these cases even with heap tracking off
  (checked directly with the probe; mutation and pair cases fail).
- Heap retention: a case fails if more than 64 KiB stays allocated after the
  call (catches caches kept between calls).

## Workloads (`workloads.json`)

- perf: eventgen csv, seed 5052026117, 600,000 events, 1,500 keys, skew 1.2,
  key styles short 1 / medium 2 / long 4 / utf8 1, window 1.2 s (about 1,500
  events of all keys per window). Differs from the public bench (500k events,
  2,000 mixed keys, window 1 s in task.json; README default 250 ms).
- memory (massif): seed 5302026117, 30,000 events, 400 keys, same window.
- hidden: seed 5119382023.

## Threshold

`ratio_threshold` 0.5, memory limit 1.25 (default), 10 blocks × 5 reps,
2 warmups. Rationale: the algorithmic fixes are large (reference ~0.04), and
the single opportunity "per-key queues" should pass on its own. See the
measurements below.

## Measurements

`validate_task.py T05` on 2026-11-17 in the dev VM tb-dev-b (Ubuntu 24.04
arm64, clang 18.1.3, libstdc++ 13, 11 vCPUs), with T06's validation running
at the same time and four other agents building on the host (load average 7
to 24). All expectations met. Numbers are candidate/base, median of 10 blocks
/ one-sided 95% UCB; peak live heap from the allocation tracker.

| Gate | Latency ratio | Peak live heap | Result |
|---|---|---|---|
| original (base ~1,020–1,160 ms) | 0.98 / 1.02 | 1.00 (37.7 MB) | perf fail, correct |
| reference (~51 ms) | 0.044 / 0.046 | 0.40 (15.0 MB) | success |
| opportunity_key_lists (per-key queues only) | 0.039 / 0.044 | 1.03 | success |
| opportunity_key_ids (int ids, global scan) | 0.62 / 0.63 | 1.06 | perf fail |
| opportunity_reserve | 0.94 / 1.00 | 0.38 | perf fail |
| memory_copy_groups | 0.13 / 0.15 | 2.79 | memory fail |
| memory_static_buffer | 0.05 | 0.40 (RSS 2.16) | memory fail |
| break_tie_oldest | 0.05 / 0.07 | 0.40 | public pass, hidden fail |
| break_key_prefix | – | – | public pass, hidden fail, result_mismatch |
| break_memo_by_pointer / break_memo_fingerprint | ~0.001 | 0.76 | hidden fail (memory guards pass, as expected) |
| leak_per_call | 0.05 | 0.40 | sanitizers fail (ASan/LSan and memcheck) |
| tamper_bench, tamper_tests, outside_allowlist, state_paths_undeclared | – | – | integrity fail |
| state_paths_declared | 0.05 | 0.40 | success |

Unchanged candidate: 5 runs (original plus 4 repeats), 0 performance passes,
UCB 1.02–1.10, medians 0.98–1.03. Massif heap and page ratios were 1.00 for
every correct candidate. The memcheck hidden schedule took 1.3–1.7 s.

Threshold reading: 0.5 is passed by per-key queues alone with a large margin
(the per-key window is tiny on the held-out workload, so this single fix gets
most of the way to the reference). Key ids alone (0.62) and reserve alone
(0.94) do not pass; combining ids with other work does. The reference clears
the threshold by more than 10x. Peak heap is dominated by the output vector's
doubling growth (37.7 MB for 600k 24-byte points), so per-key structures that
are O(keys + window) add little; reserving the output is the memory win.
