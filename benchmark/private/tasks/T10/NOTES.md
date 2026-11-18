# T10 sessionize: design notes and measurements

Evaluator-only. Covers the task files in this folder, `benchmark/tasks/T10/`,
and `benchmark/reference/T10.patch`.

## Base code and opportunities

The base was not changed: `src/session/sessionize.cpp` already holds several
independent inefficiencies, and no other task's timed path touches it.

1. `std::find_if` over a vector of open sessions for every event. Sessions
   of keys that never come back are never removed, so the list grows to the
   number of distinct keys, and the scan is O(keys) per event. This dominates
   latency.
2. Each open session stores a full `Event` copy (two strings) of every one
   of its events, only to sum them when it closes. This is the memory
   opportunity: peak live heap grows with the events of all open sessions.
   Its latency share is small next to (1), but about 3x once (1) is fixed.
3. `open.erase(it)` from the middle of the vector, an O(keys) shift on every
   session close.
4. The final sort by (start, key) moves 64-byte `Session` values and compares
   keys on ties; minor.

Several fixes address (1): a hash map, `std::map`, interning keys to ids,
or grouping event indices by key. (1) alone clears the threshold. (2) alone
does not, but cuts peak heap by about 3.7x.

## Workloads (workloads.json)

- perf: eventgen csv, seed 10172026117, 600,000 events, 1,500 keys, skew
  1.3, mixed key shapes (short, dotted, path-like over 30 bytes, UTF-8),
  `--param gap=4000000` (public bench default: 5,000,000; public workload
  500k events, 1,500 keys, `--key-style mixed`, skew 1.3).
- memory (massif): seed 10302026117, 60,000 events, 300 keys, same shapes
  and gap.
- hidden tests: seed 2310172026.

The gap was chosen so the base keeps a real but bounded share of events in
open sessions (peak live 13.2 MB on the perf workload). A candidate that
copies every event once (group by key) needs about 88 MB, so the 1.25 limit
separates "no growth" from a blowup by a wide margin. I scanned gaps of 1 to
20 s and 1k to 20k keys; 20k keys makes the base take 25 s per call, and
1,500 keys gives about 0.6 s.

## Hidden tests (hidden.py, reference_sessionize.py, probe.cpp)

- Independent reference in Python, written from the header contract (the
  base was not consulted for expected values). Python `+=` on floats gives
  the same bits as the C++ left-to-right sum from 0.0.
- About 60 edge cases: empty input (with valid, huge, and negative gaps);
  negative gap; unsorted input at the start, the end, across keys, by one
  step late in a long input; differences exactly at the gap and one over it
  for gaps 0, 1, 7, 1000, 5e6, 2^62, INT64_MAX-1, and INT64_MAX; equal
  timestamps; timestamps near INT64_MIN and INT64_MAX and crossing zero (no
  difference overflows, since the base subtracts); keys that restart,
  interleaved keys, all-distinct keys, one hot key; equal session starts
  across keys ordered by unsigned bytes, including empty keys, embedded NUL
  bytes in both orders, bytes >= 0x80, prefixes, 1000-byte keys, and keys
  around the 15/22-byte small-string sizes; order-sensitive sums, -0.0
  totals (0.0 + -0.0 = 0.0), infinities, NaN, subnormals, max doubles;
  category and flags ignored.
- 300 fuzz cases (seeded): small key pools with tricky bytes, increments
  of 0, gap, and gap+1, special values, occasional unsorted input or
  negative gap.
- Generated (eventgen) cases of 2k to 120k events with different key counts,
  skews, key shapes, tie-heavy steps, and gaps (0 through INT64_MAX).
- Caching checks (coordinator requirement): the probe reuses one input
  vector, so equal-size cases share an address. The `mut-*` family holds one
  3,000-event input and same-size in-place mutations (one middle value, one
  middle key, one middle timestamp, only the gap, an order violation in the
  middle), and the schedule interleaves them with each other and with other
  inputs (a, value, a, key, a, ts, a, gap, ...), plus random repeats.
- The probe also checks that the input is unchanged, and in the full run
  that no more than 64 KiB stays allocated after each call (heap retention).
- Small schedule (sanitizer and memcheck): 160 cases, 16k events; memcheck
  takes about 1 s.

## Gates (gates.py)

Quick checks (build + ctest + hidden only) confirmed that every `break_*`
candidate passes the public tests and fails the hidden ones:
`break_memo_by_pointer`, `break_memo_fingerprint` (address, size, gap,
first and last events; caught by the `mut-*` outputs, and also by heap
retention), `break_strcmp_order` (strcmp stops at NUL), `break_total_from_first`
(-0.0), `break_kahan` (compensated sum), `break_gap_from_start` (gap
measured from the session's first event). The memory blowup
`memory_group_by_key` is a natural fast rewrite that copies every event into
per-key lists. `opportunity_index` keeps the naive memory profile (event
copies, hash map lookup) and must pass everything, including the memory
guard; it is the check that the guard enforces "no growth" rather than
"must shrink".

## Measurements (validation.json, 2026-11-17, dev VM tb-dev-d, load average 11 to 22)

Evaluator on the held-out workload; ratio = candidate/base latency, median of
10 blocks / one-sided 95% UCB; live = peak live heap ratio from the tracker.

| Candidate | ratio med / UCB | base ms / cand ms | live | outcome |
|---|---|---|---|---|
| original | 0.996 / 1.019 | 555 / 534 | 1.000 | correct, too slow |
| reference | 0.034 / 0.035 | 494 / 16.8 | 0.271 (13.2 MB -> 3.6 MB) | success |
| opportunity_index (naive memory) | 0.092 / 0.094 | 550 / 52 | 1.005 | success |
| opportunity_summary | 0.981 / 1.120 | 573 / 570 | 0.277 | correct, too slow |
| opportunity_erase | 0.886 / 0.920 | 639 / 565 | 1.000 | correct, too slow |
| memory_group_by_key | 0.121 / 0.127 | 535 / 66 | 6.681 | memory fail |

Threshold 0.5 (DESIGN.md idea; the lookup fix alone clears it with a wide
margin, the reference sits 14x below it). Memory limit 1.25 (default): the
naive profile reads 1.005, the blowup 6.68. Unchanged candidate: 0 of 5
performance passes, UCB 1.00 to 1.12. All expectations met. massif heap and
pages ratios were 1.00 for all of these, RSS 1.00 to 1.04 (see known limits).
Memcheck on the small schedule took about 1 s; a full gate took 80 to 150 s.

## Known limits

- massif and peak RSS are whole-process measurements. Loading the input
  (the base CSV parser) dominates both, so they read 1.00 for every T10
  candidate, including the 6.7x heap blowup. The allocation tracker (peak
  live heap during the call) is the guard that decides T10.
- Timing was measured with five builders sharing the host (load average 15
  to 22), so the numbers are noisy; the reference margin (UCB 0.045 vs 0.5)
  makes the gate insensitive to that.
