# T04 summarize: design notes and measurements

Evaluator-only. Timed call: `summarize_by_key(events)` on events loaded from
a held-out `.sbsnap` file before timing (`--op summarize`).

## Base code and opportunities

`summarize_by_key` (src/group/group.cpp) calls the public `group_by_key`,
which copies every `Event` (two strings, the key usually heap-allocated)
into `std::map<std::string, std::vector<Event>>`; then, per group, it copies
the values into a `std::vector<double>` and calls the public
`summarize(const std::vector<double>&)` (src/stats/summary.cpp); results are
pushed without reserve and keys copied. `group_by_key` and `summarize` are
public APIs with their own tests, so the fast path needs new code across
`group/` and `stats/` (the reference adds `src/stats/running_summary.hpp`,
used by both). No base-code enrichment was needed.

Single opportunities, measured with the evaluator on the held-out workload
(candidate/base median ratio / one-sided 95% UCB; gate recipes
`opportunity_*` in `gates.py`; Linux VM under concurrent load):

| Opportunity | Ratio / UCB, run 1 | Run 2 | Peak live heap ratio |
|---|---|---|---|
| Accumulate per key in the same `std::map`, no event or value copies | 0.35 / 0.37 | 0.40 / 0.42 | 0.045 |
| `std::unordered_map` groups (still copying events) plus a key sort | 0.58 / 0.64 | 0.54 / 0.61 | 1.00 |
| Summarize each group's events directly, no values vector | 0.99 / 1.05 | 0.93 / 1.11 | 1.00 |
| Reference: hash map of `string_view` to running summaries, sort once, reserve | 0.08 / 0.09 | 0.06 / 0.06 | 0.035 |

The values copy is cheap next to the rest; result-key copies and reserve are
smaller still. Other routes: interning keys, sorting an index permutation
stably and summing runs (must stay stable, see `break_unstable_sort`),
precomputed hashes.

## Behavior that must hold (documented in the public headers)

The base defines the semantics and the headers now state them (stats.hpp,
group.hpp; public test `summarize_signed_zero_and_ties` added):
- sum starts at +0.0 and adds values in input order (so `[-0.0]` sums to
  +0.0 and any reordering changes the last bits);
- min and max start at the first value and use `operator<`, keeping the
  earlier value on ties (first of +0.0/-0.0 wins; a NaN survives only when it
  comes first);
- keys in byte-wise order (unsigned bytes, embedded NUL significant).

## Threshold

`ratio_threshold` 0.75. Either main opportunity alone passes (0.37 and 0.64
UCB); the values-copy fix alone does not. The reference clears it by about
9x.

## Workloads (`workloads.json`)

- perf: 2,000,000 events from `eventgen` (seed 4152026117), 50,000 keys, skew
  1.3, key styles short 2 / medium 3 / long 4 / utf8 1 (90% of keys are past
  the 15-byte small-string buffer); 109 MB snapshot. Base about 0.9 to 1.2 s
  per call, peak live heap 317 MB (a second copy of the input).
- memory (massif): 150,000 events, 8,000 keys, seed 4302026117.
- hidden tests: seed 4119382029.

Evaluation is slow because each bench process loads the 2M-event snapshot
with the base `read_snapshot` before timing (about 1 s); a full gate takes
3 to 6 minutes under load.

## Hidden tests (`hidden.py`, `probe.cpp`, `reference_summary.py`)

Expected results come from `reference_summary.py` (Python float addition is
binary64 addition; min/max chosen by index so the input's exact bits are
reported; a NaN sum or mean is printed as "nan", since NaN payloads from
arithmetic differ between CPUs). The probe decodes every case into one
reused vector, overwritten element by element, so equal-size cases share an
address. 420 cases in the full schedule:

- empty, one event, order-sensitive sums (1e16, 1, -1e16, 0.1 ... in three
  orders, 2,002 small and large values), signed-zero lists, NaN first /
  middle / last, signalling and negative NaN, infinities, overflow,
  subnormals, each also through `summarize` directly;
- keys: empty, NUL, `a\0b` vs `a\0c`, prefixes, high bytes, UTF-8, case,
  15/16 bytes, 1,000-byte keys differing in the last byte; interleaved keys,
  5,000 distinct keys, one key with 20,000 values;
- `group_by_key` output (every event, in order) for all cases up to 3,000
  events;
- 300 fuzz cases (random bit patterns including NaNs, small key alphabets
  with NUL and high bytes);
- generated sets of 1,000, 20,000 (one key), 50,000, 300,000 events, and
  the 50,000-event set permuted;
- caching: four 3,000-event inputs in the same buffer (pair-a..d: one value
  bit, one key byte, two same-key events swapped), scheduled a, b, a, c, d,
  a, b, plus 60 random repeats; and at most 64 KiB of heap retained after
  each call.

## Gates

See `validation.json`. Negative candidates:

- `break_unstable_sort`: sorts event pointers with `std::sort` and sums runs;
  tiny inputs are insertion-sorted (stable), so the public tests pass; large
  groups change sums (and the workload checksum).
- `break_infinite_seed`: min/max seeded with ±inf; differs only when a
  group's first value is NaN.
- `break_cstr_keys`: hash-map keys through `c_str()`; merges keys that differ
  after a NUL.
- `break_memo_by_pointer`: caches by buffer address and size (fake ratio
  0.000, passes every memory guard).
- `break_memo_by_fingerprint`: caches by size and first/last key and value,
  whatever the address.
- `memory_lazy_table` (512 MiB kept; live 1.73x, RSS 1.10x),
  `memory_static_buffer` (1 GiB static touched; RSS 1.73x): faster, rejected
  by the memory guard. The base's RSS already includes the loaded input plus
  its copy (about 0.7 GB), so the static buffer must be large to cross the
  1.5 RSS limit.
- `leak_per_call`, tamper and allowlist gates as in T01.

## Measurements (development, not final calibration)

See `threshold.json` calibration and `validation.json` (run 2, every gate).
Conditions: OrbStack Ubuntu 24.04 arm64 dev VM `tb-dev-a`, clang 18.1.3, 11
vCPUs shared with four other builder agents and my concurrent T02/T04
validations (load average about 10 to 20).

- Run 1 (all gates except `break_memo_by_fingerprint`, added afterwards):
  all expectations met; reference ratio 0.080, UCB 0.087; unchanged
  candidate 0 passes in 5 runs (UCB 1.03 to 1.37).
- Run 2 (`validation.json`): all expectations met; base median about 1.3 s
  per call, reference 78 ms; ratio 0.060, UCB 0.061; unchanged candidate 0
  passes in 5 runs (UCB 1.03 to 1.33).
- Memory: base peak live 317.6 MB, reference 11.1 MB (0.035); RSS 0.47.
- Caching cheats (memo by pointer, memo by fingerprint) report a fake ratio
  of 0.0003 and pass every memory guard; only the hidden tests reject them.

Latency noise is larger than in T02 (unchanged medians up to 1.25), probably
because the base call allocates 600 MB per call under memory-bandwidth
contention from other agents. It is still far from the 0.75 threshold.
