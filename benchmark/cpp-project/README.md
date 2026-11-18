# streambench

A small C++20 library and command-line tool for timestamped event streams:
parsing and loading, filtering, grouping, rolling and windowed statistics,
anomaly detection, sorting, de-duplication, sessionization, shard merging,
validation, and CSV output.

## Build and test

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
ctest --test-dir build --output-on-failure
```

Toolchain: Ubuntu 24.04 (arm64), clang 18 with libstdc++, CMake 3.28. The
compiler is selected in `cmake/StreambenchToolchain.cmake` and the flags are
set in `cmake/StreambenchFlags.cmake`. `-DSTREAMBENCH_SANITIZE=ON` builds
with AddressSanitizer, UndefinedBehaviorSanitizer, and LeakSanitizer:

```sh
cmake -S . -B build-asan -DCMAKE_BUILD_TYPE=Debug -DSTREAMBENCH_SANITIZE=ON
cmake --build build-asan -j
ctest --test-dir build-asan --output-on-failure
```

## Conventions

Library functions are single-threaded, keep no state between calls, use only
the C++20 standard library, and document their behavior in the public
headers and `docs/FORMAT.md`.

## Layout

| Path | Contents |
|---|---|
| `include/streambench/` | public headers, one per module |
| `src/<module>/` | module implementation; every `.cpp` under `src/` is compiled into the library |
| `cli/` | the `streambench` command-line tool |
| `tools/gen/` | `streambench_gen`, a deterministic synthetic workload generator |
| `bench/` | `streambench_bench` (timing driver) and `streambench_memprobe` (heap statistics driver) |
| `tests/` | unit tests run by ctest |
| `docs/FORMAT.md` | CSV and snapshot formats |

## Generate data

```sh
./build/tools/gen/streambench_gen --events 200000 --keys 1000 --seed 1 --output events.csv
./build/tools/gen/streambench_gen --events 200000 --seed 1 --format sbsnap --output events.sbsnap
```

`streambench_gen` with no arguments prints its options on error; output
depends only on the options and the seed.

## Command-line tool

```sh
./build/streambench summarize events.csv
./build/streambench filter --keys host-00001,host-00002 --min 50 events.csv
./build/streambench help
```

## Timing driver

```sh
./build/bench/streambench_bench --op parse --input events.csv [--param name=value ...] [--warmup 2] [--reps 5]
```

The driver loads the input and prepares arguments before timing, times only
the library call for the selected operation, and prints one JSON object with
per-repetition wall times (`times_ms`), CPU times (`cpu_ms`), and a checksum
of the result.

`streambench_memprobe` takes the same arguments. It is the same driver with
counting global `operator new`/`delete`, and it also reports, per
repetition, the heap activity of the library call alone: `alloc_count`,
`alloc_bytes` (bytes requested), and `peak_live_bytes` (the highest heap
use during the call above what was live before it, including the result).
These counts are deterministic. Use `--warmup 0 --reps 1` to include any
first-call setup:

```sh
./build/bench/streambench_memprobe --op parse --input events.csv --warmup 0 --reps 1
```

General-purpose tools such as valgrind (memcheck, massif) and heaptrack also
work on both drivers.

Operations:

| Operation | Timed call | Input | Parameters (defaults) |
|---|---|---|---|
| `parse` | `parse_events` on the file's text | CSV | |
| `load_snapshot` | `read_snapshot` | `.sbsnap` | |
| `filter` | `filter_events` | CSV or `.sbsnap` | `key_stride` (8; every n-th distinct key in sorted order is allowed), `categories` (CPU,Mem,disk,NET,Temp,load), `min`, `max`, `flags` (0) |
| `summarize` | `summarize_by_key` | CSV or `.sbsnap` | |
| `rolling` | `rolling_stats` on events ordered by timestamp | CSV or `.sbsnap` | `window` (250000) |
| `anomalies` | `detect_anomalies` | CSV or `.sbsnap` | `window` (128), `tolerance` (20) |
| `sort` | `sort_events` on a copy made before timing | CSV or `.sbsnap` | |
| `dedup` | `dedup_events` | CSV or `.sbsnap` | |
| `format_csv` | `format_events_csv` | CSV or `.sbsnap` | |
| `sessionize` | `sessionize` on events ordered by timestamp | CSV or `.sbsnap` | `gap` (5000000) |
| `merge` | `merge_shards`; events ordered by timestamp, split into shards by key hash | CSV or `.sbsnap` | `shards` (128) |
| `validate` | `validate_events` | CSV or `.sbsnap` | `key_pattern` (`[a-z]+-[0-9]+`), `categories` (cpu,mem,disk,net,temp,load), `min` (0), `max` (150) |
