# T07 sort: builder notes

Evaluator-only. Design notes and measurements for `sort_events`.

## Base code

No base-code enrichment. The base already has four independent
opportunities, and the slow part sits in `core/`, not `order/`:

- `src/order/sort.cpp`: `std::stable_sort(events, event_before)`.
- `src/core/event.cpp`, `include/streambench/event.hpp`:
  `bool event_before(Event lhs, Event rhs)` takes both events **by value**.
  Every comparison copies two keys and two categories, and keys longer than
  15 bytes (libstdc++ SSO) heap-allocate.

Opportunities:

1. Comparator by const reference, in `core/` or as an inline lambda in
   `order/`. This removes about 2 heap allocations per comparison for long
   keys. Measured alone: see "Single opportunities" below.
2. The comparator is an out-of-line function passed as a function pointer,
   so it cannot be inlined (a small extra gain once 1 is done).
3. `stable_sort` moves 88-byte `Event`s (sizeof on libstdc++) and allocates
   a buffer of n/2 events (44 bytes per event, the base's whole peak live
   heap). Sorting a compact index or record array and permuting once avoids
   both.
4. Precomputed sort keys: timestamp plus key rank (distinct keys ranked once),
   so the sort never touches strings. With the input index as a final tie
   breaker, an unstable `std::sort` on the records is stable for the events.

Cross-file: the agent must notice that the signature in `event.hpp` causes the
copies. Fixing only `order/` with a lambda also works. Both routes pass alone.

## Reference patch (`benchmark/reference/T07.patch`)

`event_before` by const reference; `sort_events` builds 16-byte records
(timestamp, key rank, index), uses `std::sort` with an inline comparator, and
applies the permutation in place by following cycles. Peak live heap is the
records plus the rank vectors, about 0.49 of base. Falls back to
`stable_sort` above 2^32 events.

## Hidden tests

`hidden.py` + `reference_order.py` (Python `sorted`, stable, byte-wise keys) +
`probe.cpp`. Full schedule: 513 cases, about 0.73M events. Small schedule
(sanitizers and memcheck) is about 0.16M events. Coverage is listed in the
`hidden.py` docstring. Traps that pass the public tests:

- Unstable sort: a tie group over 16 elements (the insertion-sort cutoff) is
  scrambled by `std::sort`.
- A subtraction comparator overflows on extreme timestamps. A radix sort
  without a sign flip fails on negative timestamps.
- Key comparison: embedded NUL (`strcmp`, `c_str`), proper prefix,
  bytes >= 0x80, and packed 8-byte prefixes ("a" vs "a\0", 8-byte common
  prefixes).
- Caching: "R" sequences rewrite one vector in place (same buffer, size, and
  first and last event) and sort it again, interleaved with other inputs.
  There is also the retained-heap check (> 64 KiB left after a case fails).

`event_before` is checked directly ("C" cases) on crafted pairs, so changing
its meaning in `event.hpp` fails, even though the edit is allowed.

## Workload

The perf workload is a CSV (`eventgen` 1.1, `jitter_rate`/`jitter_span` from
the lead) of 1,000,000 events. Steps of 0 to 8 us give frequent equal
timestamps. Half of the events are displaced uniformly by up to +-1 s. There
are 20,000 keys (styles short:medium:long:utf8 = 3:3:3:1, skew 1.4). The
memory (massif) workload uses the same shape at 60,000 events. Loading happens
in untimed setup (`parse_events`), and the bench copies the vector before
starting the clock.

A shuffled workload (prototype) gave similar ratios: base about 850 ms, inline
lambda 0.33, reference 0.20.

## Measurements (validate_task.py, 2026-11-17)

Dev VM `tb-dev-c` (OrbStack Ubuntu 24.04 arm64, clang 18.1.3, libstdc++ 13;
not the golden image). The host was shared with four other agents building and
benchmarking, with 1-minute load averages of 4.7 to 23.4. Every expectation
was met. Full record: `validation.json`.

| Candidate | ratio median / UCB | peak live heap | notes |
|---|---|---|---|
| original | 0.997 / 1.043 | 1.000 (44.0 MB = n/2 x 88 B) | base about 760 to 950 ms per call |
| reference | 0.237 / 0.241 | 0.492 (21.7 MB) | about 196 ms |
| const-ref `event_before` only (core/ + event.hpp) | 0.318 / 0.321 | 1.000 | passes alone |
| inline const-ref lambda in order/ only | 0.308 / 0.318 | 1.000 | passes alone |
| index sort, by-value comparator kept | 1.499 / 1.593 | 0.136 | slower: still copies, plus indirection |
| memory_copy_out | 0.155 / 0.162 | **2.364** | massif 1.20 / 1.16, RSS 1.18: only the tracker catches it |
| break_memo_by_buffer | 0.129 / 0.132 | 0.727 | perf and memory pass; the hidden tests catch it (in-place R cases, a reused-address fresh case, retention) |
| break_unstable_sort | n/a | n/a | the hidden tests fail it, and the perf checksum also differs (result_mismatch) |
| break_overflow_compare, break_strcmp_keys | 0.30 / 0.30 | 1.0 | the hidden tests (and their sanitizer schedule) fail them |

False positives: unchanged versus base, 0 passes in 5 runs. UCBs were 1.043,
1.101, 1.033, 1.063, and 1.021.

Threshold 0.75 (DESIGN.md's idea, kept). Either comparator fix alone clears it
by a wide margin (UCB about 0.32), and the reference reaches 0.24. Opportunities
2 to 4 only pay off after 1, so the threshold is in effect "fix the
comparator copies". It could be lowered to about 0.5 without failing a
single-fix solution. I kept 0.75 for headroom under the final serial
calibration. memory_ratio_limit 1.25 (default): the reference uses 0.49 and an
extra event array uses 2.36.

Evaluator time per gate is about 130 to 200 s under this load. memcheck on the
small schedule takes 4 to 9 s.
