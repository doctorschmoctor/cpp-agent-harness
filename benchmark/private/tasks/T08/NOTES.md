# T08 dedup: builder notes

Evaluator-only. Design notes and measurements for `dedup_events`.

## Base code

No base-code enrichment. `src/dedup/dedup.cpp` already has four independent
opportunities:

1. A `std::ostringstream` fingerprint per event (stream construction and
   locale, plus `hexfloat` formatting of the value).
2. A `std::set<std::string>` of fingerprints: a tree with string comparisons
   (hash set instead).
3. Whole fingerprint strings stored per unique event: about 60 to 90 bytes of
   heap plus a 64-byte node. Storing a hash plus the index of the first
   occurrence, and verifying candidates field by field against the input,
   removes both the time and most of the memory.
4. The output grows by doubling without `reserve`. Counting first, or
   reserving, removes the growth peak.

(3) alone clears the threshold: an `unordered_set` of input indices with a
field hash and field equality (`opportunity_index_set`, no table tuning, no
reserve) measured UCB 0.535. (1) alone does not (UCB 0.775), (4) alone does
not (0.883), and (2) alone is slower than the base (1.391; `std::set`
comparisons stop at the first differing timestamp byte, while hashing reads
the whole 60 to 90 byte fingerprint and the table rehashes as it grows).

## Reference patch (`benchmark/reference/T08.patch`)

The reference hashes the fields (bit pattern of the value) with a splitmix
finalizer. It keeps an open-addressing table of {first-occurrence index,
32-bit tag} at load factor <= 2/3, confirms every tag match with a
field-by-field comparison, and frees the table before it builds an output
reserved to the exact unique count.

## Behavior note: NaN payloads

The header says values compare by bit pattern. The base's `hexfloat`
fingerprint prints every NaN as `nan` or `-nan`, so NaNs with different
payloads count as duplicates in the base. A bitwise implementation keeps them
apart. NaN can only come in through snapshots (the CSV grammar rejects it).
The hidden tests therefore use only the canonical quiet NaN and -NaN
(identical bits are duplicates, NaN and -NaN are distinct, and both
implementations agree). They never generate two NaNs that differ only in
payload (`one_field_variants` skips the one-ulp change for NaN and infinity).
Both readings are accepted.

## Hidden tests

`hidden.py` + `reference_dedup.py` (Python set of field tuples) + `probe.cpp`.
The probe also checks that the const input is unchanged. Coverage is listed in
the `hidden.py` docstring. Traps that pass the public tests:

- A fingerprint with separators and no lengths: separator bytes inside keys.
- A symmetric or XOR hash with no field verification: swapped fields,
  key/category swaps, and permuted bytes.
- Remembering only recent events: far-apart duplicates, and `duplicate_window`
  0 in generated cases.
- Caching: "R" sequences rewrite one vector in place (a duplicate made unique,
  a unique event made a duplicate, a flag changed, a swap; same buffer, size,
  and first and last event), interleaved with other inputs. There is also the
  retained-heap check.

## Workload

The perf workload is a CSV (`eventgen` 1.1, `duplicate_rate`/`duplicate_window`
from the lead) of 1,000,000 events. 25% of them repeat an earlier record from
anywhere in the stream (window 0). There are 20,000 keys (3:3:3:1 styles, skew
1.4), and about 750k events are unique. The memory (massif) workload has the
same shape at 60,000 events.

## Gates (gates.py)

Copies of the T01/T07 patterns plus T08-specific traps. Every `break_*`
candidate passes the public tests and fails the hidden ones. Caching cheats,
checked with full hidden-failure lists in correctness-only runs:

- `break_memo_by_buffer` (key: address, size, first event; stores the whole
  result) is the fastest candidate (UCB 0.027) and passes every memory guard
  (peak live 0.805). The hidden tests fail it on content in all eight
  in-place mutation cases (small and mid), on `var-c#2`/`var-d#2`, and on
  heap retention in the large generated cases.
- A stronger scratch variant (key: address, size, first and last event;
  stores only the keep bitmap, so it retains under 64 KiB on every hidden
  case) also fails on content: 7 of 8 in-place cases plus `var-c#2` and
  `var-d#2`. It was not added as a gate.

`break_kept_table` fails only on heap retention (`RETAINED`), so it passes
the sanitizer schedule (no tracker there). `leak_per_call` leaks 512 bytes per
call, under the 64 KiB retention tolerance, so only ASan/LSan and memcheck
catch it. `break_recent_window` fails perf and memory with
`result_mismatch` as well as the hidden tests.

## Threshold

0.70 (DESIGN.md value), kept. The plan requires that one solid improvement
can pass alone. The natural single fix, a hash set over the input (no
fingerprint strings, equality checked field by field), passes with UCB 0.535
in the full run and 0.602 in the pilot, a margin of at least 0.10. The
fingerprint-only fix (1) does not pass (median 0.71 to 0.76, UCB 0.77); that
departs from DESIGN.md's "(1) alone passes" and is deliberate: raising the
threshold to about 0.85 to admit it would leave it a margin of only 0.07 and
let the minor `reserve` fix (median 0.86 to 0.92) sit close to the line.
Unchanged candidates read UCB 0.98 to 1.10, so 0.70 is far from a false
positive. The reference sits at 0.157, 4.5x below.

## Measurements (validation.json, 2026-11-17, dev VM tb-dev-e, load average 1.0 to 6.0)

Evaluator on the held-out workload; ratio = candidate/base latency, median of
10 blocks / one-sided 95% UCB; live = peak live heap ratio from the tracker.

| Candidate | ratio med / UCB | base ms / cand ms | live | outcome |
|---|---|---|---|---|
| original | 0.994 / 1.045 | 592 / 586 | 1.000 (222.1 MB) | correct, too slow |
| reference | 0.140 / 0.157 | 595 / 84 | 0.440 (97.8 MB) | success |
| opportunity_index_set | 0.506 / 0.535 | 642 / 310 | 0.752 | success |
| opportunity_manual_fingerprint | 0.755 / 0.775 | 542 / 427 | 1.056 | correct, too slow |
| opportunity_reserve | 0.862 / 0.883 | 577 / 502 | 0.936 | correct, too slow |
| opportunity_fingerprint_hash_set | 1.068 / 1.082 | 543 / 580 | 1.044 | correct, too slow |
| opportunity_hash_set | 1.369 / 1.391 | 550 / 750 | 0.988 | correct, too slow |
| memory_big_table | 0.181 / 0.200 | 551 / 95 | 1.573 | memory fail |
| break_memo_by_buffer | 0.027 / 0.027 | 612 / 16 | 0.805 | hidden fail |

All 23 gate expectations met. Unchanged candidate: 0 of 5 performance
passes, UCB 1.045, 1.102, 1.019, 0.984, 1.001. massif heap ratio: reference
0.76, blowup 1.31; peak RSS ratio: reference 0.60. Memcheck on the small
schedule took 1.3 to 4.0 s; a full gate took 65 to 130 s. A pilot run of the
opportunity gates an hour earlier (load average about 4 to 5) gave UCBs of
0.602 (index set), 0.767 (fingerprint), 1.418 (hash set), 1.057 (both), and
0.968 (reserve).

## Known limits

- Provisional: measured on a dev VM shared with other builders, not
  serially in the scoring VM. The recalibration pass replaces these numbers.
- The memory guard compares against a wasteful base (222 MB peak live), so a
  cache smaller than that waste passes every memory guard. The hidden tests'
  in-place and repeated-input cases are what reject caching.
