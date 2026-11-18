# T02 load_snapshot: design notes and measurements

Evaluator-only. Timed call: `read_snapshot(path)` on a held-out `.sbsnap`
file in the page cache (`--op load_snapshot`).

## Base code and opportunities

`src/io/snapshot.cpp` decodes through `detail::ByteReader`, which pulls every
byte through the virtual `ByteSource::next()`, implemented by `StreamSource`
as one `istream::get()` (with its sentry) per byte. Multi-byte values are
composed from `u8()` calls, strings grow with `push_back` per byte, and the
event vector is never reserved. No base-code enrichment was needed.

Single opportunities, measured with the evaluator on the held-out workload
(candidate/base median ratio / one-sided 95% UCB; gate recipes
`opportunity_*` in `gates.py`; Linux VM, load average 9 to 17):

| Opportunity | Ratio / UCB | Peak live heap ratio |
|---|---|---|
| Buffered `StreamSource` (64 KiB `read`), virtual per-byte interface kept | 0.51 / 0.51 | 1.00 |
| `reserve` capped by what the file size can hold | 0.90 / 0.93 | 0.44 |
| Strings sized once, then filled | 0.92 / 0.95 | 0.98 |
| Reference: block reader + direct decode + exact capped reserve + `assign` strings | 0.12 / 0.13 | 0.42 |

Further routes the reference does not take: dropping the virtual interface
without buffering (the `get()` sentry still dominates), reading the whole
file at once (memory +file size, still within the limit at this record
count), `mmap` (not counted by the tracker, but by RSS and massif pages).

## Threshold

`ratio_threshold` 0.75. Buffering alone passes with margin; reserve and
string fixes alone (or together, about 0.83 expected) do not. The reference
clears it by a factor of about 6.

## Workloads (`workloads.json`)

- perf: 1,150,000 records from `eventgen` (seed 2152026117), 30,000 keys,
  skew 1.3, key styles short 3 / medium 3 / long 3 / utf8 1; 54 MB. The count
  is just above 2^20, so the base's last vector growth (2^20 to 2^21 slots)
  sets its peak (309 MB live). A whole-file reader without reserve stays
  about 1.17x of base, so the 1.25 memory limit does not hinge on that choice.
- memory (massif): 100,000 records, seed 2302026117.
- hidden tests: seed 2119382023.

## Hidden tests (`hidden.py`, `probe.cpp`, `reference_snapshot.py`)

The probe writes each case to a file and calls `read_snapshot`. Expected
output comes from `reference_snapshot.py`, a byte-level decoder written from
docs/FORMAT.md and the error rules now documented in `snapshot.hpp`. Results
include the exact error message (the statement says damaged files must be
reported as before; the public header lists the messages and the order of
checks). 590 cases in the full schedule:

- truncation at every byte offset of a 3-record file, including inside the
  magic (a short file with a wrong magic byte is "not a streambench
  snapshot", not "truncated");
- trailing bytes (1, 7, 24, a whole record, 70,000);
- damaged counts: 0 to 5, 20M, 3e9, 2^32, 2^40 with no records, 2^63,
  2^64-1;
- magic and version variants, empty file, empty snapshot, missing file,
  missing directory, a directory path (any SnapshotError; libstdc++
  `filebuf::sgetn` throws `ios_base::failure` there, which the probe reports
  as a non-SnapshotError);
- strings: empty, NUL, high bytes, UTF-8, 15/16, 255/256, 32767/32768 and
  65535 bytes, 24 records of nearly 64 KiB, a length past the end;
- NaN payloads (quiet, signalling, negative), signed zeros, infinities,
  subnormals; extreme timestamps and flags;
- 50,000 minimal (24-byte) records, complete and one byte short;
- other file names (no suffix, a Unicode name in a subdirectory);
- 300 fuzz cases (truncation, trailing garbage, damaged counts, bit flips);
- generated files of 1, 1,000, 30,000, 65,537 and 200,000 records;
- caching: four files of identical length at the same path (pair-a..d:
  one value bit, one key byte, the count) scheduled a, b, a, c, d, a, b,
  plus 60 random repeats of earlier cases.

Heap checks in the full run: peak live heap per call at most 64 MiB + 16 x
file size (base needs at most about 11 x), and at most 64 KiB retained
after the result is destroyed.

## Gates

See `validation.json`. Negative candidates:

- `break_header_in_one_read`: reads the magic in one request; short files
  with a bad magic byte report "truncated". Public pass, hidden fail.
- `break_lost_partial_block`: block refill drops leftover bytes. Every
  public file fits in one block. Public pass, hidden fail (and checksum
  mismatch on the workload).
- `break_memo_by_path`: caches the last result by path and file size.
- `break_memo_by_prefix`: caches by file size plus the first 4 KiB of
  content, regardless of path (the partial-fingerprint cheat).
- `break_reserve_from_count`: reserves min(count, 4M) records, so a damaged
  count reserves 369 MB for a tiny file. Caught by the per-call peak bound.
- `memory_lazy_table` (512 MiB table kept; live 2.16x, also fails
  retention), `memory_static_buffer` (512 MiB static, touched; RSS 2.62x,
  massif pages 17.6x): faster, rejected by the memory guard.
- `leak_per_call`: rejected by ASan/LSan and memcheck.
- `tamper_bench`, `tamper_tests`, `outside_allowlist`,
  `state_paths_undeclared`: rejected by edit integrity.

## Measurements (development, not final calibration)

Two full validation runs on 2026-11-17 (OrbStack Ubuntu 24.04 arm64 dev VM
`tb-dev-a`, clang 18.1.3, 11 vCPUs shared with four other builder agents;
load average 5 to 20). `validation.json` is run 2, with every gate,
including `break_memo_by_prefix`; run 1 (without that gate) gave the same
verdicts.

- Base median 300 to 500 ms per call (336 ms in the run-2 reference gate),
  reference 38 to 56 ms (41 ms); ratio 0.13, UCB 0.13 (run 1: 0.12 / 0.13).
- Unchanged candidate: 0 of 10 runs over both validations passed the latency
  gate (UCB 0.97 to 1.12).
- Memory: base peak live 309.1 MB, reference 129.6 MB (0.42); RSS 0.71;
  massif heap 0.63, pages 0.77.
- Caching cheats pass every memory guard (memo-by-path and memo-by-prefix:
  live 0.82, RSS 1.37) and score a fake 0.085 ratio; only the hidden tests
  reject them.

The final serial calibration in the scoring VM should re-measure these; the
threshold leaves a wide margin on both sides.
