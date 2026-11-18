# streambench benchmark design (evaluator-only)

This file is private. It must never be copied into a candidate workspace.

## Principles

- One frozen base snapshot: `benchmark/cpp-project/`. Every task starts from it, and no task depends on another task's patch.
- Each task measures one library call through `bench/bench_main.cpp` (`--op <name>`). The hot path of each call sits in its own module, so the allowed paths of one task do not reach any other task's measured call. Inputs for tasks other than T01 and T02 are parsed or loaded during setup, which is untimed, so a T01 or T02 fix cannot change another task's timing.
- Each hot path has several independent inefficiencies of the kinds a hurried developer writes: copies and allocations, a poor data structure or algorithm, repeated formatting or parsing, missing reserve or move, needless `std::function` or virtual indirection, and recomputation. The code carries no comments that hint at any of this. An agent can reach the threshold by more than one route and go well past it by combining routes.
- Memory waste is part of the opportunity space in T01, T02, T04, T08, and T10. The memory guard compares peak live heap during the call (deterministic, from `bench/alloc_tracker.cpp`), with peak RSS as a backstop. A candidate must not trade speed for a large memory increase.
- The CMake glob `src/*.cpp` (recursive) means a fix may add source files inside its allowed module directory without touching any CMake file.

## Task catalog

Speedup estimates per opportunity are rough. "Measured" means a pilot (the T01 per-opportunity numbers come from the early macOS pilot, under concurrent load; the T01 reference and gates were re-measured in the Linux VM). "Est." means an estimate from base timings and experience, not yet checked with a patch. Base times are medians on the public workload (500k events, `streambench_gen --seed 7 --keys 2000 --duplicates 0.05 --disorder 0.05 --decimals -1`, short keys) under load averages of 10 to 36, so treat them as rough.

### T01 parse — `parse_events` (fully built: task, hidden tests, reference, gates)

- Location: `src/parse/csv_parser.cpp`, `src/parse/fields.{hpp,cpp}`.
- Allowed: `src/parse/**`, `include/streambench/parse.hpp`.
- Opportunities, measured with the evaluator on the held-out workload in the Linux VM (clang 18, libstdc++ 13), as candidate/base latency (median of 10 blocks / one-sided 95% UCB). Each is a committed gate recipe (`opportunity_*` in `tasks/T01/gates.py`):
  1. Per-line `std::vector<std::string>` field split, plus copying key and category out of it instead of moving: **0.75 / 0.83** with only this fixed (a reused vector plus moves; string_view fields go further).
  2. `std::from_chars` instead of `stoll`/`stoull`/`strtod` (which needs `c_str`) and the separate `isdigit` validation pass: **0.80 / 0.81**. It needs a fallback for `result_out_of_range` on underflow to zero, which the public and hidden tests check.
  3. Iterate lines over the view instead of copying the whole text into an `istringstream` and calling `getline`: **0.96 / 0.98**, with peak live heap 0.76 and RSS 0.79 (it removes a full copy of the input).
  4. `reserve` the output vector: **0.99 / 0.99**, with peak live heap 0.68 (no doubling-growth peak).
  5. All of the above plus string_view fields (reference patch): **0.37 / 0.40**.
  On the earlier macOS/libc++ pilot the same single fixes gave 0.56, 0.93, 0.89, and 0.85: the relative value of each opportunity depends on the standard library.
- Threshold 0.85: (1) alone or (2) alone passes; (1)+(2) or anything with the full rewrite passes with margin; (3) or (4) alone does not, though (3) and (4) are the memory wins. Unchanged base: 0 passes in 10 runs (max UCB 1.115).
- Memory: base peak live heap 197.4 MB, reference 86.6 MB (ratio 0.44) on Linux/libstdc++ (166.4 MB and 65.0 MB on the earlier macOS/libc++ pilot). The base wastes a full text copy and grows the event vector by doubling.
- Cross-file: the parser is split between `csv_parser.cpp` and `fields.{hpp,cpp}`, whose `const std::string&` interfaces force the field copies; fixing (1) or (4) well means changing both files.
- Behavioral traps (all documented in `docs/FORMAT.md` and partly in public tests): correct rounding, subnormals, underflow to signed zero, overflow error, no reads past the view, one trailing `\r` only, header only on the first non-skipped line, and the first bad line's number.

### T02 load_snapshot — `read_snapshot`

- Location: `src/io/snapshot.cpp`, `src/io/byte_stream.{hpp,cpp}`. Allowed: `src/io/**`, `include/streambench/snapshot.hpp`.
- Opportunities: (1) one `istream::get()` per byte through a virtual `ByteSource::next()` (est. 0.3 to 0.5 when reading the file in bulk or buffering); (2) strings built with `push_back` per byte (est. 0.8); (3) no `reserve` despite a known record count (est. 0.85, and lower peak memory). It must stay robust to a corrupt count, so reserve has to be capped or validated against the file size. (4) Decode from one contiguous buffer with memcpy (est. 0.2 to 0.3 combined).
- Threshold idea: about 0.75; (1) alone should clear it.
- Cross-file: reader, `ByteReader`, and `ByteSource` interface live in three files; the interface forces per-byte virtual calls.
- Memory: vector growth doubling. Reading the whole file costs file-size bytes, so the memory limit must allow about +file size. Calibrate.
- Hidden test ideas: truncated at every field boundary, trailing bytes, huge count with a short file, empty strings, 65535-byte keys, NaN and negative zero bit patterns.

### T03 filter — `filter_events`

- Location: `src/filter/filter.cpp`. Allowed: `src/filter/**`, `include/streambench/filter.hpp`.
- Opportunities: (1) linear `std::find` over the key allow-list per event, about 250 keys in the public workload (est. 0.4 with a hash set); (2) `to_lower` allocates two strings per category comparison per event (est. 0.6); (3) predicates built as `std::vector<std::function>` with the expensive key and category checks before the cheap numeric and time checks (est. 0.85 from reordering or devirtualizing); (4) output without reserve (small).
- Threshold idea: 0.75; (1) or (2) alone should clear it.
- Cross-file: `FilterSpec` is a plain struct of vectors, owned by the caller; a precompiled matcher must be built inside `filter_events` (or a new type added to the header) without changing callers.
- Hidden test ideas: duplicate keys in the spec, mixed-case categories, non-ASCII bytes (ASCII-only case folding), NaN bounds absent, `required_flags`, empty spec, inclusive and exclusive edges.

### T04 summarize — `summarize_by_key`

- Location: `src/group/group.cpp`, `src/stats/summary.cpp`. Allowed: `src/group/**`, `src/stats/**`, `include/streambench/group.hpp`, `include/streambench/stats.hpp`.
- Opportunities: (1) `group_by_key` copies every `Event` (two strings) into `std::map<std::string, std::vector<Event>>` (est. 0.5 by aggregating in place); (2) per group, values are copied into a `std::vector<double>` before `summarize` (est. 0.85); (3) `std::map` instead of a hash map plus a final sort of keys (est. 0.8 with many keys); (4) result without reserve and key copies (small).
- Memory: (1) holds a second copy of the whole input; fixing it cuts peak heap sharply.
- Threshold idea: 0.75 to 0.8. Base is only about 35 ms on the public workload, so the held-out workload needs more events (2M) and longer keys. Calibrate.
- Cross-file: `EventGroups` and `summarize(const std::vector<double>&)` are public APIs that must keep working; the fast path needs new internal code across `group/` and `stats/`. The summation order must stay input order (bit-identical sums).

### T05 rolling — `rolling_stats`

- Location: `src/rolling/rolling.cpp`. Allowed: `src/rolling/**`, `include/streambench/rolling.hpp`.
- Opportunities: (1) a backward scan over all keys' events in the window, O(n·W) (est. 0.1 or better with per-key index lists); (2) a string key comparison for every scanned event (est. 0.7 from interning keys to ids first); (3) monotonic deques for min and max per key, O(n) total (est. 0.02 to 0.05 combined); (4) output without reserve (small).
- Threshold idea: 0.5 or lower is reasonable since the algorithmic fix is large; keep "one solid improvement passes": (1) alone passes.
- Workload: the bench default window is 250 ms. Set the held-out window so base takes about 1 s (base took 3.7 s with a 2 s window at 500k events).
- Hidden test ideas: equal timestamps, a window of 1, a window larger than the span, a single key, all distinct keys, NaN-free extremes, ±0.0 min/max tie behavior (`std::min` keeps the first argument).

### T06 anomalies — `detect_anomalies` with `SlidingWindow`

- Location: `src/window/sliding_window.cpp`, `src/detect/anomaly.cpp`. Allowed: `src/window/**`, `src/detect/**`, `include/streambench/window.hpp`, `include/streambench/detect.hpp`.
- Opportunities: (1) `median()` copies and fully sorts the window on every event (est. 0.4 with `nth_element`, 0.1 with an incrementally sorted window); (2) `push` erases from the front of a vector, an O(w) shift (est. 0.9; a ring buffer); (3) `std::map<std::string, SlidingWindow>` lookup per event (est. 0.9 with a hash map); (4) median via two `nth_element` calls versus maintained order (variants of 1).
- Threshold idea: 0.6; (1) alone passes.
- Cross-file: the window class is a public type in `window.hpp` with its own tests; making it fast without breaking `SlidingWindow`'s semantics (oldest-first eviction, even-size median) spans both modules.
- Hidden test ideas: window 1 and 2, even sizes, duplicate values, interleaved keys, tolerance edge equality (strict `>`).

### T07 sort — `sort_events`

- Location: `src/order/sort.cpp`, `src/core/event.cpp`, `include/streambench/event.hpp`. Allowed: `src/order/**`, `src/core/**`, `include/streambench/order.hpp`, `include/streambench/event.hpp`.
- Opportunities: (1) `event_before(Event, Event)` takes both events by value: two string copies per comparison, which heap-allocate for keys longer than 22 bytes (est. 0.4 with long keys); (2) the comparator is an out-of-line function passed as a function pointer, so it cannot be inlined (est. 0.85); (3) `stable_sort` moves 72-byte events; sorting an index or key permutation and then permuting once (est. 0.7); (4) precomputed sort keys, timestamp plus key id (est. 0.6).
- Threshold idea: 0.75. The held-out workload must use long keys (`key_style long` or mixed) or (1) is cheap because of the small-string buffer; the base took only 54 ms with short keys.
- Cross-file: the slow part is in `core/` (`event.hpp` signature and `event.cpp`), not in `order/`. The agent must notice that the comparator's signature is the problem.

### T08 dedup — `dedup_events`

- Location: `src/dedup/dedup.cpp`. Allowed: `src/dedup/**`, `include/streambench/dedup.hpp`.
- Opportunities: (1) an `ostringstream` fingerprint per event, with locale-aware formatting and hexfloat (est. 0.4 with manual formatting or no string at all); (2) a `std::set<std::string>` tree of fingerprints (est. 0.7 with a hash set); (3) storing whole fingerprint strings instead of a hash plus a verification against the stored event index (est. 0.8, plus a large memory saving); (4) output without reserve.
- Memory: the set holds one string per unique event (about 60 bytes plus a node). That is a memory opportunity, and the guard must allow hash-table overhead. Calibrate.
- Threshold idea: 0.7; (1) alone passes.
- Hidden test ideas: ±0.0, keys that collide when fields are concatenated (lengths are part of the fingerprint), adversarial hash collisions (must compare full fields), duplicates far apart.

### T09 format_csv — `format_events_csv`

- Location: `src/format/csv_writer.cpp`. Allowed: `src/format/**`, `include/streambench/format.hpp`.
- Opportunities: (1) an `ostringstream` constructed per line, with locale and `iomanip` state (est. 0.5 with a reused stream, 0.2 with `to_chars`); (2) `line.str()` copies before appending (est. 0.9); (3) no reserve of the output string (est. 0.9); (4) `std::to_chars(fixed, 6)` for values and integers (part of 1).
- Threshold idea: 0.7.
- Correctness traps: `%.6f` semantics for huge values (1e300), negative zero prints `-0.000000`, rounding ties (to_chars matches printf exactly; hand-rolled formatting does not).

### T10 sessionize — `sessionize`

- Location: `src/session/sessionize.cpp`. Allowed: `src/session/**`, `include/streambench/session.hpp`.
- Opportunities: (1) a linear `find_if` over open sessions per event (est. 0.1 with a hash map from key to open session); (2) each open session stores full `Event` copies only to sum them at close (est. 0.6, and large memory savings); (3) `open.erase(it)` from the middle of a vector (est. 0.9); (4) the final sort could be cheaper if sessions are emitted in order, which is a minor gain.
- Memory: (2) holds a copy of every event, so peak heap falls substantially when only running summaries are kept.
- Threshold idea: 0.5; (1) alone passes.
- Hidden test ideas: gap 0, equal timestamps, sessions that start at the same time across keys (ordering by key), a key that reappears after a gap.

### T11 merge — `merge_shards`

- Location: `src/merge/merge.cpp`. Allowed: `src/merge/**`, `include/streambench/merge.hpp`.
- Opportunities: (1) an O(k) scan of all shard heads per output event with k = 128 (est. 0.3 with a heap or tournament tree keyed by (timestamp, shard)); (2) `merged` without reserve despite a known total (est. 0.85); (3) repeated `shards[s][next[s]]` double indexing; caching head timestamps in a flat array (est. 0.8); (4) the separate sortedness pass is necessary; fusing it with the merge is minor.
- Threshold idea: 0.7.
- Hidden test ideas: tie-breaking by shard index and stability, empty shards, one shard, all equal timestamps, an unsorted shard detected anywhere.

### T12 validate — `validate_events`

- Location: `src/validate/validate.cpp`. Allowed: `src/validate/**`, `include/streambench/validate.hpp`.
- Opportunities: (1) `std::regex` constructed for every event (est. 0.15 from compiling once); (2) memoizing match results per distinct key, valid because the match depends only on the key (est. 0.05 combined); (3) the up-front validation regex is compiled and then discarded (minor); (4) `std::map` for last-seen timestamps (est. 0.9 with a hash map); (5) a linear category search (small).
- Threshold idea: 0.5; (1) alone passes.
- Hidden test ideas: patterns with anchors and alternation, keys that only partially match (`regex_match` is a whole-string match), invalid patterns that throw even for empty input, issue ordering.

## Independence check

| Measured op | Code on its timed path | Shared with another task's timed path |
|---|---|---|
| parse | `src/parse/*` | none (other tasks use parse only in untimed setup) |
| load_snapshot | `src/io/*` | none |
| filter | `src/filter/*` | none |
| summarize | `src/group/*`, `src/stats/*` | none |
| rolling | `src/rolling/*` | none |
| anomalies | `src/window/*`, `src/detect/*` | none |
| sort | `src/order/*`, `src/core/event.cpp` | none (`event_before` is not used by any other library function) |
| dedup | `src/dedup/*` | none |
| format_csv | `src/format/csv_writer.cpp` | uses only the `kCsvHeader` constant from `parse.hpp` |
| sessionize | `src/session/*` | none |
| merge | `src/merge/*` | none |
| validate | `src/validate/*` | none |

## Evaluation layers (all tasks; Linux x86-64 Incus container, Ubuntu 24.04)

1. Correctness: public ctest; hidden tests against an independent reference (Python for T01) with repeated and permuted calls, and a heap-retention check (a case fails if more than 64 KiB stays allocated after the call and its result are gone, which catches caches kept across calls); one ASan+UBSan+LSan build (ctest plus a small hidden schedule); valgrind memcheck (`--leak-check=full`, definite and indirect leaks are errors) on the small hidden schedule.
2. Latency: interleaved base/candidate blocks with a paired block bootstrap UCB (see the evaluator docstring).
3. Memory: (a) deterministic peak live heap from the trusted `streambench_memprobe` (limit `memory_ratio_limit`, primary); (b) valgrind massif on a reduced held-out workload, with `--pages-as-heap=no` (heap plus allocator overhead) and `=yes` (all mapped pages, so it catches mmap and raw malloc that bypass operator new), limit `massif_ratio_limit`; (c) peak RSS of the memprobe process (`rss_ratio_limit`, a coarse backstop that catches static buffers). heaptrack runs on the candidate for diagnosis only (a summary in the log directory).

Known gap: a cache that stays at or below the base's memory (for example, memoizing the last result) passes all three memory guards because the base itself is wasteful. The hidden tests catch it instead (repeated same-buffer calls and the heap-retention check). See `break_memo_by_pointer` in the T01 gates.

## T01 calibration notes

See `tasks/T01/threshold.json` (calibration) and `tasks/T01/validation.json` (gate runs in the Linux VM). `tasks/T01/validation-macos-pilot.json` keeps the earlier macOS pilot, which is superseded. The VM shares the host with other agents' builds, so the thresholds are provisional. Recalibrate on a quiet host in the golden image before freezing.
