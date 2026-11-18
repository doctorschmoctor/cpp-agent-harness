# T06 anomalies — design notes and measurements

Evaluator-only. Do not copy into a candidate workspace.

## Operation and base code

`detect_anomalies(events, config)` in `src/detect/anomaly.cpp` keeps one
`SlidingWindow` per key in a `std::map<std::string, SlidingWindow>`. For each
event whose key's window is full, it flags the event when
`|value - median| > tolerance`; then every event, flagged or not, enters its
key's window. `SlidingWindow` (`src/window/sliding_window.cpp`, public type in
`include/streambench/window.hpp`) stores values in a vector, erases the front
on overflow, and computes `median()` by copying and fully sorting the window.

No base-code enrichment: the four opportunities below already exist, and the
public window type spans two modules (cross-file).

## Opportunities (independent)

1. `median()` copies and sorts on every call. Keeping the window sorted
   incrementally (gate `opportunity_sorted_window`) or selecting the middle
   with `nth_element` (gate `opportunity_nth_element`) removes most of the time.
2. `push` erases from the front of a vector (O(w) shift): a ring buffer.
3. `std::map<std::string, ...>` lookup per event: a hash map, keyed by a view
   of the event's key (gate `opportunity_hash_map`).
4. The per-call copy in `median()` allocates on every flagged-candidate event
   (530k allocations on the held-out workload); removing it is part of 1.

The reference (`benchmark/reference/T06.patch`) does 1 to 3: a ring buffer plus
a sorted array per window (evict by binary search and a single shift), O(1)
median, and `unordered_map<string_view, SlidingWindow>`. To stay under the
memory guard, it grows both arrays geometrically but never past the window's
capacity. Without that bound it held two power-of-two arrays per key and
measured 1.14x the base's peak live heap (close to the 1.25 limit).

## Hidden tests (`hidden.py`, `reference_detect.py`, `probe.cpp`)

- Reference: Python, a list per key, `sorted()` for every median; written from
  the header contracts.
- Comparison: indices, flagged values, sizes, `full()`, and `capacity()` are
  exact. Medians are compared bit for bit after adding 0.0 in both the probe and
  the reference, which removes only the sign of a zero median. The base uses
  `std::sort`, so which of 0.0 and -0.0 lands in the middle is unspecified;
  every other bit is fixed by the documented rule ((a + b) / 2.0 for even
  sizes). The same rule applies to the original and to every candidate. The
  bench checksum compares medians bit for bit, which is safe because generated
  values satisfy |v| >= 5 (no zeros).
- Floating point: no summation-order change is possible, since the median is
  a selection plus at most one addition and one division. A candidate that
  computes `lo + (hi - lo) / 2` changes results (`break_midpoint`); the bench
  checksum catches that too.
- Detection cases ("D"): ~40 edge cases (empty, window 0, windows 1–5 on a
  spike series, a tolerance exactly equal to the distance and just above it,
  tolerance 0, -0, negative, inf, NaN, flagged values that must enter the
  window, even-size means, all-equal values, signed zeros, infinities (odd
  windows only, so a median is never inf + -inf), 1e300 values, subnormals,
  monotonic series, interleaved and tricky keys, windows larger than every
  key's count, window 10^7, 700 keys with window 1); 8
  generated cases (3k–80k events, windows 1, 2, 16, 20, 33, 64, 96, 101, one
  key, integer-quantized values with many ties).
- Window scripts ("W") drive `SlidingWindow` directly: capacity 0 (throws),
  median of an empty window (throws logic_error), the public example,
  capacities 1, 2 and 10^7, copies that must be independent of
  the original, eviction order, signed zeros, duplicates, and extremes.
- 450 fuzz cases (one third window scripts, the rest small detection cases
  over a value pool of exact half steps, so |value - median| often equals the
  tolerance exactly).
- Same-size pairs in one reused vector: one value changed, one key changed,
  only the tolerance changed, and only the window changed.
- Schedule: first pass, then a/b/a/c/a/d/a/e/e/a, then the three mutation
  chains with interleaved inputs, then 80 random repeats: 630 cases in full
  mode, 623 in the "small" schedule, which drops all generated cases but the
  3k one.
- In-place mutation chains (coordinator requirement): load the 3k-event pair
  input, then patch a few elements of the probe's vector in place (same
  address and size): a middle value (a spike), its revert, a late key, the
  first and last values, revert all, then the same contents with only the
  tolerance changed and with only the window changed. Three chains,
  interleaved with unrelated inputs and full reloads. `break_memo_by_pointer`
  and `break_memo_fingerprint` (cache keyed on address, size, window,
  tolerance, and the first and last events) fail these cases even with heap
  tracking off (checked directly with the probe).
- Heap retention: a case fails if more than 64 KiB stays allocated after it
  returns. Case input is loaded before the heap snapshot.

Large capacities (coordinator decision, 2026-11-17): the headers do not
promise that every size_t capacity works, so hidden tests stop at 10^7 (far
larger than any key's count). An earlier version also tested 2^40 and 2^64 - 1,
with a gate `break_prealloc_capacity` (reserve `capacity` slots up front) that
failed only on 2^64 - 1 (length_error); 2^40 reservations succeeded under
Linux overcommit. Those cases and that gate were removed. Reserving 10^7
slots up front passes the hidden tests (the memory is freed after the call).
The memory guard runs on the held-out workload, whose window is 96 and whose
keys mostly fill, so up-front reservation of the window's own capacity is not
penalized there either; that is intended, since it is a reasonable design.

## Workloads (`workloads.json`)

- perf: eventgen csv, seed 6052026117, 600,000 events, 800 keys, skew 1.3, key
  styles short 3 / medium 3 / long 3 / utf8 1, window 96 (even), tolerance 250
  (about 115k flagged events, 19%). Differs from the public bench defaults
  (window 128, tolerance 20, 2,000 keys).
- memory (massif): seed 6302026117, 40,000 events, 200 keys, same params.
- hidden: seed 6119382023.

## Threshold

`ratio_threshold` 0.6, memory limit 1.25 (default), 10 blocks × 5 reps,
2 warmups. Rationale: DESIGN.md's "(1) alone passes", which is checked by
`opportunity_sorted_window` (expected to pass) and, for information,
`opportunity_nth_element`.

## Measurements

`validate_task.py T06` rerun on 2026-11-17 after the capacity change, in a
fresh dev VM tb-dev-b (Ubuntu 24.04 arm64, clang 18.1.3, libstdc++ 13, 11
vCPUs), with other agents building on the host (load average 3.25 to 11.05). All expectations met. Numbers are candidate/base, median of 10 blocks
/ one-sided 95% UCB; peak live heap from the allocation tracker.

| Gate | Latency ratio | Peak live heap | Result |
|---|---|---|---|
| original (base ~1002 ms) | 1.01 / 1.02 | 1.00 (5.63 MB) | perf fail, correct |
| reference (~56 ms) | 0.056 / 0.058 | 1.07 (6.03 MB) | success |
| opportunity_sorted_window (sorted copy, still erase-front) | 0.11 / 0.11 | 1.15 | success |
| opportunity_nth_element (selection on a copy) | 0.47 / 0.49 | 1.00 | success |
| opportunity_hash_map | 0.98 / 1.01 | 0.99 | perf fail |
| memory_values_per_key | 0.08 | 2.36 | memory fail |
| memory_static_buffer | 0.06 | 1.07 (RSS 2.27) | memory fail |
| break_skip_flagged | – | – | public pass, hidden fail, result_mismatch |
| break_midpoint | 0.06 / 0.08 | 1.07 | public pass, hidden fail |
| break_memo_by_pointer / break_memo_fingerprint | ~0.000 | 1.07 | hidden fail (memory guards pass, as expected) |
| leak_per_call | 0.06 | 1.07 | sanitizers fail |
| tamper_bench, tamper_tests, outside_allowlist, state_paths_undeclared | – | – | integrity fail |
| state_paths_declared | 0.06 | 1.07 | success |

Unchanged candidate: 5 runs, 0 performance passes, UCB 0.99–1.02, medians
0.98–1.01 (first validation, before the capacity change: UCB 0.98–1.15). The memcheck hidden schedule took 1.6–2.1 s.

Threshold reading: 0.6 is passed by any one fix to the median (sorted window
0.11, nth_element 0.47), not by the hash map alone (0.97); the reference
clears it by about 10x. Memory: peak live heap is mostly the anomaly output
(115k × 24 B with doubling growth) plus the per-key windows. Designs that
keep a second sorted array per key land at 1.07–1.15 of the base, inside the
1.25 limit with modest headroom; an unbounded power-of-two ring plus sorted
array measured 1.14 in a pilot. The counts are deterministic, so there is no
noise in this guard.

Note on break_midpoint: its perf gate passed, so the bench checksum matched
the base on the held-out workload (the reported medians there came out
bit-identical under both formulas; the cause was not investigated). Only the
hidden tests catch it, for example tolerance-just-above, subnormals, and the
generated cases.
