# T11 merge: design notes and measurements

Evaluator-only. Covers the task files in this folder, `benchmark/tasks/T11/`,
and `benchmark/reference/T11.patch`.

## Base code and opportunities

The base was not changed: `src/merge/merge.cpp` already holds several
independent inefficiencies, and no other task's timed path touches it.

1. For every output event, a scan of all k shard heads (k = 160 in the
   held-out workload) through `shards[s][next[s]]`. A binary heap or
   tournament tree keyed by (timestamp, shard) makes this O(log k).
2. `merged` grows by doubling although the total is known: it reallocates
   about 21 times and peaks at roughly 2.3x the final size (the main memory
   opportunity; the reference cuts peak live heap to 0.42x).
3. The scan reads each head through two indirections; caching head
   timestamps in a flat array makes the scan cheaper without changing its
   complexity.
4. The separate sortedness pass is required (an unsorted shard anywhere
   throws, before any output); fusing it with the merge is a minor gain.

Exploration (1.2M events, contended host, single runs, ratio to base):
heap only 0.36, head cache only 0.64, reserve only 0.86 to 1.1, all of them
(the reference) 0.21. So (1) clears the 0.7 threshold, and (3) alone is
close to it.

## Workloads (workloads.json)

- perf: eventgen csv, seed 11172026117, 1,200,000 events, 20,000 keys,
  skew 1.1, `step` 20 us (frequent equal timestamps, so tie order is checked
  by the checksum on every timed run), mixed key shapes,
  `--param shards=160` (public default 128). The driver orders events by
  timestamp and splits them by key hash.
- memory (massif): seed 11302026117, 100,000 events, 5,000 keys, same shape.
- hidden tests: seed 2311172026.

## Hidden tests (hidden.py, reference_merge.py, probe.cpp)

- Independent reference in Python: validate every shard, then a stable sort
  by (timestamp, shard index, position).
- About 35 edge cases: no shards, empty shards (first, last, between),
  one shard, all-equal timestamps across shards of different sizes, ties
  that skip empty shards, disjoint ascending and descending ranges,
  INT64_MIN/INT64_MAX and mixed-sign extremes (catches subtraction-based
  comparisons), 200 single-event shards, 1,000 mostly empty shards, one big
  shard with many tiny ones, identical events, payload preservation (empty
  and NUL keys, 1000-byte keys, NaN payload bits, -0.0, infinity), and
  unsorted shards at every position (first/middle/last shard, last position,
  first <= last, a late shard after 50 empty ones, among 200 shards, the tail
  of the longest shard).
- Every event is tagged (value and flags) with its shard and position, so
  any stability or tie-order error is visible.
- 300 fuzz cases (seeded) with 0 to 12 shards, narrow and full-range
  timestamps, extremes, and occasional adjacent swaps.
- Generated (eventgen) cases of 3k to 150k events split by key hash,
  round-robin, random, and contiguous blocks into 1 to 300 shards, including
  a tie-heavy one (step 1).
- Caching checks (coordinator requirement): the probe reuses one outer
  shard vector, so equal-count cases share an address. The `mut-*` family
  holds one 6,000-event, 64-shard input and same-shape in-place mutations
  inside a middle shard (one value bit, one key, one timestamp, an order
  violation), interleaved with each other and with other inputs, plus random
  repeats.
- The probe also checks that the input is unchanged, and in the full run
  that no more than 64 KiB stays allocated after each call.
- Small schedule: 131 cases, 19k events; memcheck takes about 1 s.

## Gates (gates.py)

Quick checks (build + ctest + hidden only) confirmed that every `break_*`
candidate passes the public tests and fails the hidden ones:
`break_memo_by_pointer`, `break_memo_fingerprint` (address, shard sizes, and
the end events of the first and last shards; caught by the `mut-*` outputs
and heap retention), `break_ts_only_heap` (heap ordered by timestamp only),
`break_concat_sort` (concatenate plus `std::sort`, not stable), and
`break_ends_only_check` (validates only each shard's first and last
timestamps).

Memory candidates: the base's doubling growth is so wasteful (peak about
2.3x the output) that natural fast rewrites rarely exceed 1.25x of it.
`memory_staging_copy` (heap merge from a full local copy of the shards
into an unreserved output) is the natural one; `memory_lazy_table` (a
256 MiB table kept across calls, as in T01) is the synthetic one. Results in
validation.json.

## Measurements (validation.json, 2026-11-17, dev VM tb-dev-d, load average 11 to 22)

| Candidate | ratio med / UCB | base ms / cand ms | live | massif heap / pages | outcome |
|---|---|---|---|---|---|
| original | 1.039 / 1.110 | 318 / 340 | 1.000 | 1.00 / 1.00 | correct, too slow |
| reference | 0.247 / 0.252 | 304 / 72 | 0.425 (293 MB -> 125 MB) | 0.89 / 0.90 | success |
| opportunity_heap | 0.347 / 0.360 | 267 / 93 | 1.000 | 1.00 / 1.00 | success |
| opportunity_cache | 0.714 / 0.737 | 276 / 196 | 1.000 | 1.00 / 1.00 | correct, too slow (near threshold) |
| opportunity_reserve | 0.904 / 0.949 | 269 / 245 | 0.425 | 0.89 / 0.90 | correct, too slow |
| memory_staging_copy | 0.518 / 0.556 | 291 / 151 | 1.425 | 1.33 / 1.19 | memory fail (tracker) |
| memory_lazy_table | 0.237 / 0.240 | 294 / 68 | 1.339 | 8.39 / 5.85 | memory fail; hidden fail (retention) |

Threshold 0.7 (DESIGN.md idea). The heap fix alone passes with margin, the
reference sits 2.8x below it, and the unchanged candidate made 0 of 5
performance passes (UCB 1.00 to 1.11). All expectations met. Open point for
the serial calibration: cached head timestamps alone (UCB 0.737) sit
just above 0.7, so on a quiet machine that single cheap fix could land on
either side. Lowering the threshold to about 0.6 would separate it clearly
but would bring `memory_staging_copy` (UCB 0.556), whose gate asserts
"faster", close to the line. Decide after the serial calibration.

## Known limits

- massif and peak RSS are whole-process measurements dominated by loading
  and sharding the input; the allocation tracker decides the memory guard.
- Timing measured on a shared, loaded host (load average 15 to 22).
