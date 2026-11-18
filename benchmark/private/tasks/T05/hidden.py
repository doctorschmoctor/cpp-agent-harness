"""Hidden tests for T05 (rolling_stats).

Cases are generated programmatically from HIDDEN_SEED (workloads.json). The
expected result of every case comes from reference_rolling.py, an
independent implementation of the documented contract, never from the
library. Cases run through probe.cpp, compiled against the candidate
library, which loads every case into one reused event vector. The schedule
repeats and permutes cases, and includes same-size inputs that differ in one
value, one key, or only in the window, to catch caching and hard-coded
answers. Mutation chains load one input and then patch a few elements of
the probe's vector in place (same address and size, usually the same first
and last elements) before calling again, including a patch that makes the
input unsorted and a revert; they are interleaved with unrelated inputs and
full reloads. Results are compared bit for bit (count, and the IEEE bits of min
and max): the operation does no arithmetic on values, so no tolerance is
needed, and the sign of zero is part of the documented tie rule. NaN values
are never used (the header leaves them unspecified). Timestamps and windows
are chosen so that |timestamp| + window stays below 2^63 for every event,
so no timestamp difference and no timestamp plus or minus the window
overflows int64 (only the error case uses INT64_MIN as the window).
In the full run the probe links the trusted allocation tracker and fails a
case if more than 64 KiB of heap stays allocated after the call returns and
its result is destroyed.

Modes: "full" (release build, full schedule, heap tracking), "sanitizer"
(ASan/UBSan/LSan build, small schedule), "memcheck" (release build without
the tracker, small schedule, run under ctx.wrapper = valgrind memcheck).
"""

from __future__ import annotations

import hashlib
import json
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRIVATE = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(PRIVATE))

import reference_rolling  # noqa: E402
from gen.eventgen import SplitMix64, generate_records  # noqa: E402

INF = float("inf")
MAXD = 1.7976931348623157e308
TINY = 5e-324
INT64_MAX = (1 << 63) - 1
INT64_MIN = -(1 << 63)
T0 = 1_700_000_000_000_000

# Value pool for fuzz cases: many ties (including signed zeros), infinities, extremes.
POOL = [0.0, -0.0, 0.0, -0.0, 1.0, -1.0, 2.5, 2.5, 3.0, -3.0, INF, -INF, TINY, -TINY, MAXD, -MAXD, 1e-300]
KEYS = [b"a", b"b", b"", b"\x00", b"a\x00", b"aa", b"k" * 15, b"k" * 16, b"k" * 15 + b"\x01",
        b"us-east-1/cluster-07/host-00007/agent", b"us-east-1/cluster-07/host-00008/agent",
        "датчик-µ".encode(), b"A"]


def ev(ts, key, value):
    return (int(ts), bytes(key), float(value))


def edge_cases():
    cases = []
    add = lambda name, window, events: cases.append((name, window, events, None))  # noqa: E731
    add("empty", 1, [])
    add("empty-window-0", 0, [])
    add("empty-window-neg", -5, [])
    add("window-int64-min", INT64_MIN, [ev(1, b"a", 1)])
    add("window-0", 0, [ev(1, b"a", 1), ev(2, b"a", 2)])
    add("window-neg-1", -1, [ev(1, b"a", 1)])
    add("single", 1, [ev(5, b"a", 7.5)])
    add("single-neg-ts", 3, [ev(-5, b"a", -7.5)])
    add("unsorted-pair", 10, [ev(2, b"a", 1), ev(1, b"a", 1)])
    add("unsorted-other-keys", 10, [ev(2, b"a", 1), ev(1, b"b", 1)])
    add("unsorted-late", 5, [ev(i, b"a", i) for i in range(500)] + [ev(498, b"a", 0)])
    add("unsorted-after-equal", 5, [ev(1, b"a", 1), ev(1, b"b", 1), ev(0, b"a", 1)])
    add("unsorted-and-window-0", 0, [ev(2, b"a", 1), ev(1, b"a", 1)])
    add("sorted-equal-ts", 1, [ev(7, k, i) for i, k in enumerate([b"a", b"b", b"a", b"a", b"b"])])
    add("all-same-ts-window-1", 1, [ev(0, b"a", v) for v in [3, 1, 4, 1, 5, 9, 2, 6]])
    add("exact-boundary", 10, [ev(0, b"a", 5), ev(9, b"a", 1), ev(10, b"a", 3), ev(19, b"a", 9), ev(20, b"a", 0),
                                ev(29, b"a", 8), ev(30, b"a", 4), ev(31, b"a", 4)])
    add("boundary-two-keys", 3, [ev(t, k, t * (1 if k == b"a" else -1)) for t in range(0, 12) for k in (b"a", b"b")])
    add("window-1-steps", 1, [ev(t // 2, b"a", t) for t in range(20)])
    add("window-2-steps", 2, [ev(t // 3, k, (t * 7) % 5) for t, k in enumerate([b"a", b"b"] * 15)])
    add("window-huge-positive-ts", 1 << 62, [ev(T0 + i * 1000, KEYS[i % 3], (i * 37) % 11 - 5) for i in range(60)])
    add("window-huge-negative-ts", 1 << 62, [ev(-(1 << 60) + i * (1 << 50), KEYS[i % 2], i % 7) for i in range(40)])
    add("negative-timestamps", 100, [ev(-1000 + i * 17, KEYS[i % 4], (i * 13) % 9) for i in range(120)])
    add("ts-near-int64-max", 50, [ev(INT64_MAX - 1000 + i * 2, b"a", i % 5) for i in range(100)])
    add("ts-near-int64-min", 50, [ev(INT64_MIN + 1000 + i * 3, b"a", -(i % 6)) for i in range(60)])
    # Ties between signed zeros: the most recent equal value is reported.
    zero_orders = [[0.0, -0.0], [-0.0, 0.0], [0.0, -0.0, 0.0], [-0.0, 0.0, -0.0], [0.0, 0.0, -0.0, -0.0],
                   [1.0, -0.0, 0.0, 1.0], [-1.0, 0.0, -0.0, -1.0], [0.0, 1.0, -0.0, -1.0, 0.0]]
    for i, values in enumerate(zero_orders):
        add(f"zero-ties-{i}", 1000, [ev(t, b"z", v) for t, v in enumerate(values)])
        add(f"zero-ties-expire-{i}", 2, [ev(t, b"z", v) for t, v in enumerate(values)])
        add(f"zero-ties-same-ts-{i}", 1, [ev(4, b"z", v) for v in values])
    add("zero-ties-interleaved", 5, [ev(t, KEYS[t % 3], [0.0, -0.0][(t // 3) % 2]) for t in range(40)])
    add("infinities", 4, [ev(t, b"i", v) for t, v in enumerate([INF, -INF, 1.0, INF, -INF, -INF, 0.0, INF])])
    add("extremes", 3, [ev(t, b"x", v) for t, v in enumerate([MAXD, -MAXD, TINY, -TINY, 0.0, MAXD, -0.0, TINY])])
    add("increasing", 25, [ev(t, b"m", t * 0.5) for t in range(200)])
    add("decreasing", 25, [ev(t, b"m", -t * 0.5) for t in range(200)])
    add("zigzag", 9, [ev(t, b"m", (t % 7) * (-1) ** t) for t in range(200)])
    add("keys-all-distinct", 1000, [ev(t, b"key-%04d" % t, t % 13) for t in range(300)])
    add("keys-tricky", 50, [ev(t, KEYS[(t * 5) % len(KEYS)], (t * 31) % 17 - 8) for t in range(400)])
    add("key-reappears", 10, [ev(0, b"r", 5), ev(1, b"r", -5), ev(50, b"q", 1), ev(100, b"r", 2), ev(105, b"r", 1),
                              ev(115, b"r", 0), ev(1000, b"r", 7)])
    add("long-key-prefix", 20, [ev(t, b"p" * 40 + bytes([65 + t % 3]), t % 4) for t in range(90)])
    add("long-key-only", 1 << 40, [ev(t, b"L" * 5000, (t * 3) % 10) for t in range(50)])
    return cases


def fuzz_cases(seed: int, count: int):
    rng = SplitMix64(seed)
    cases = []
    for c in range(count):
        n = 1 + rng.below(60)
        nkeys = 1 + rng.below(5)
        keys = [KEYS[rng.below(len(KEYS))] for _ in range(nkeys)]
        ts = rng.below(5) - 2
        events = []
        for _ in range(n):
            ts += rng.below(4) if rng.below(3) else 0
            value = POOL[rng.below(len(POOL))] if rng.below(4) else float(rng.below(7) - 3)
            events.append(ev(ts, keys[rng.below(nkeys)], value))
        window = 1 + rng.below(8)
        if rng.below(25) == 0 and n > 1:  # an unsorted step
            i = 1 + rng.below(n - 1)
            events[i] = ev(events[i - 1][0] - 1 - rng.below(3), events[i][1], events[i][2])
        if rng.below(30) == 0:
            window = -rng.below(3)
        cases.append((f"fuzz-{c:03d}", window, events, None))
    return cases


def gen_events(spec: dict, seed: int):
    return [ev(r[0], r[1], r[4]) for r in generate_records(spec, seed) if r[0] not in ("#", "")]


GENERATED_SPECS = {
    # name: (spec, seed offset, window, timestamp transform)
    "gen-small": ({"events": 2000, "keys": 20}, 1, 50_000, None),
    "gen-medium": ({"events": 20000, "keys": 300, "skew": 1.3}, 2, 400_000, None),
    "gen-large-long-keys": ({"events": 60000, "keys": 2000, "skew": 1.2,
                             "key_styles": {"short": 1, "medium": 2, "long": 4, "utf8": 1}}, 3, 1_000_000, None),
    "gen-one-key": ({"events": 5000, "keys": 1}, 4, 100_000, None),
    "gen-bursty": ({"events": 20000, "keys": 50}, 5, 3, "bursts"),
    "gen-negative-ts": ({"events": 8000, "keys": 40, "negative_rate": 0.5}, 6, 30_000, "negative"),
    "gen-huge-window": ({"events": 3000, "keys": 30, "skew": 2.0}, 7, 1 << 62, None),
    "gen-window-1": ({"events": 20000, "keys": 100, "step": 2}, 8, 1, None),
    "gen-sorted-values": ({"events": 10000, "keys": 10}, 9, 200_000, "sorted-values"),
}


def _transform(events, how):
    if how == "bursts":
        return [ev(i // 64, k, v) for i, (_, k, v) in enumerate(events)]
    if how == "negative":
        return [ev(t - 2 * T0, k, v) for t, k, v in events]
    if how == "sorted-values":
        values = sorted((v for _, _, v in events), reverse=True)
        return [ev(t, k, values[i]) for i, (t, k, _) in enumerate(events)]
    return events


def generated_cases(seed: int):
    cases = []
    for name, (spec, offset, window, how) in GENERATED_SPECS.items():
        cases.append((name, window, _transform(gen_events(spec, seed + offset), how), None))
    base = gen_events({"events": 2000, "keys": 25}, seed + 100)
    i = 1500
    changed_value = list(base)
    changed_value[i] = ev(base[i][0], base[i][1], -base[i][2] * 3)
    changed_key = list(base)
    changed_key[i] = ev(base[i][0], base[i - 7][1] if base[i - 7][1] != base[i][1] else b"other", base[i][2])
    pairs = [("pair-a", 80_000, base, None), ("pair-b", 80_000, changed_value, None),
             ("pair-c", 80_000, changed_key, None), ("pair-d", 20_000, base, None)]
    return cases, pairs, base


def mutation_chain(prefix: str, window: int, base, variant: int):
    """A full load of `base`, then cases that patch the probe's vector in place and call again.

    Each patch case changes only a few elements of the vector loaded by the
    previous case (same data pointer, same size, usually the same first and
    last elements), so a result cache keyed on address, size, window, or a
    partial fingerprint returns a stale answer. Patches keep timestamps
    sorted except one step that must raise, followed by its revert.
    """
    n = len(base)
    mid, late = n // 2 + variant, (3 * n) // 4 + variant
    other_key = next(k for _, k, _ in base if k != base[late][1])
    steps = [
        ("value-mid", [(mid, ev(base[mid][0], base[mid][1], -1e6 - variant))]),
        ("revert-mid", [(mid, base[mid])]),
        ("key-late", [(late, ev(base[late][0], other_key, base[late][2]))]),
        ("value-first", [(0, ev(base[0][0], base[0][1], 1e9))]),
        ("value-last", [(n - 1, ev(base[n - 1][0], base[n - 1][1], -0.0))]),
        ("unsorted-mid", [(mid, ev(base[mid - 1][0] - 1, base[mid][1], base[mid][2]))]),
        ("revert-all", [(i, base[i]) for i in (0, mid, late, n - 1)]),
    ]
    chain = [(f"{prefix}-load", window, list(base), None)]
    current = list(base)
    for label, patch in steps:
        current = list(current)
        for i, e in patch:
            current[i] = e
        chain.append((f"{prefix}-{label}", window, current, patch))
    chain.append((f"{prefix}-window-only", window // 3, current, []))
    return chain


def build_schedule(seed: int, subset: str):
    edges = edge_cases()
    fuzz = fuzz_cases(seed, 400)
    generated, pairs, base = generated_cases(seed)
    if subset == "small":
        generated = generated[:1]
    first_pass = edges + fuzz + generated + pairs
    a, b, c, d = pairs
    schedule = list(first_pass) + [a, b, a, c, a, d, d, a]
    # In-place mutation chains, interleaved with unrelated inputs and full reloads.
    schedule += mutation_chain("mut1", 80_000, base, 0)
    schedule += [fuzz[0], c, a]
    schedule += mutation_chain("mut2", 80_000, base, 1)
    schedule += [edges[-1], a]
    schedule += mutation_chain("mut3", 20_000, base, 2)
    rng = SplitMix64(seed ^ 0x5EED)
    pool = edges + fuzz
    for _ in range(60):
        schedule.append(pool[rng.below(len(pool))])
    named = []
    seen = {}
    for name, window, events, patch in schedule:
        seen[name] = seen.get(name, 0) + 1
        named.append((name if seen[name] == 1 else f"{name}#{seen[name]}", window, events, patch))
    return named


def _encode(name: str, window: int, events, patch) -> bytes:
    if patch is not None:  # in-place patch of the probe's current vector
        lines = [b"%s\nP %d %d\n" % (name.encode(), window, len(patch))]
        for i, (ts, key, value) in patch:
            lines.append(b"%d %d x%s %s\n" % (i, ts, key.hex().encode(), struct.pack(">d", value).hex().encode()))
        return b"".join(lines)
    lines = [b"%s\n%d %d\n" % (name.encode(), window, len(events))]
    for ts, key, value in events:
        lines.append(b"%d x%s %s\n" % (ts, key.hex().encode(), struct.pack(">d", value).hex().encode()))
    return b"".join(lines)


def _materialize(seed: int, subset: str, cache_dir: Path, retained: str):
    """Writes (or reuses) the bundle and the expected output for this schedule."""
    sources = [Path(__file__), HERE / "reference_rolling.py", PRIVATE / "gen" / "eventgen.py"]
    digest = hashlib.sha256()
    for src in sources:
        digest.update(src.read_bytes())
    digest.update(f"{seed}:{subset}:{retained}".encode())
    folder = cache_dir / f"T05-hidden-{digest.hexdigest()[:16]}"
    bundle, expected = folder / "bundle.txt", folder / "expected.txt"
    if bundle.exists() and expected.exists():
        return bundle, expected
    folder.mkdir(parents=True, exist_ok=True)
    memo = {}
    with open(bundle.with_suffix(".tmp"), "wb") as fb, open(expected.with_suffix(".tmp"), "w") as fe:
        for name, window, events, patch in build_schedule(seed, subset):
            fb.write(_encode(name, window, events, patch))
            key = (window, id(events))
            if key not in memo:
                memo[key] = reference_rolling.canonical(events, window)
            fe.write(f"CASE {name}\n{memo[key]}RETAINED {retained}\n")
    bundle.with_suffix(".tmp").replace(bundle)
    expected.with_suffix(".tmp").replace(expected)
    return bundle, expected


def _split_blocks(text: str):
    blocks = []
    for chunk in text.split("CASE ")[1:]:
        name, _, body = chunk.partition("\n")
        blocks.append((name, body))
    return blocks


def compare(expected_text: str, actual_text: str):
    expected = _split_blocks(expected_text)
    actual = _split_blocks(actual_text)
    failed, notes = [], []
    actual_map = dict(actual)
    if len(actual) != len(expected):
        notes.append(f"probe produced {len(actual)} case results, expected {len(expected)}")
    for name, body in expected:
        got = actual_map.get(name)
        if got == body:
            continue
        failed.append(name)
        if len(notes) < 12:
            exp_lines, got_lines = body.splitlines(), (got or "<missing>").splitlines()
            for k in range(max(len(exp_lines), len(got_lines))):
                e = exp_lines[k] if k < len(exp_lines) else "<end>"
                g = got_lines[k] if k < len(got_lines) else "<end>"
                if e != g:
                    notes.append(f"{name}: line {k + 1}: expected {e[:160]!r}, got {g[:160]!r}")
                    break
    return failed, notes


def run(ctx) -> dict:
    """ctx: see evaluator.HiddenContext. Returns {status, failed, log}."""
    workloads = json.loads((HERE / "workloads.json").read_text())
    seed = int(workloads["hidden_tests"]["seed"])
    track = ctx.mode == "full"
    subset = "full" if ctx.mode == "full" else "small"
    bundle, expected = _materialize(seed, subset, ctx.cache_dir, "ok" if track else "n/a")

    probe = ctx.work_dir / f"t05_probe_{ctx.mode}"
    sources = [str(HERE / "probe.cpp")]
    defines = []
    if track:
        sources.append(str(ctx.src_dir / "bench" / "alloc_tracker.cpp"))
        defines = ["-DPROBE_TRACK_HEAP=1", "-I", str(ctx.src_dir / "bench")]
    compile_cmd = [ctx.cxx, *ctx.cxxflags, *defines, "-I", str(ctx.src_dir / "include"), *sources,
                   str(ctx.library), "-o", str(probe), *ctx.ldflags]
    res = ctx.run(compile_cmd, cwd=ctx.work_dir, timeout=180)
    if res.returncode != 0:
        return {"status": "fail", "failed": ["probe-compile"], "log": "probe compile failed\n" + res.output[-4000:]}

    out_file = ctx.work_dir / f"t05_probe_{ctx.mode}_out.txt"
    res = ctx.run([*ctx.wrapper, str(probe), str(bundle), str(out_file)], cwd=ctx.work_dir,
                  timeout=ctx.timeout, env=ctx.env)
    if res.returncode != 0 or not out_file.exists():
        return {"status": "fail", "failed": ["probe-run"],
                "log": f"probe exited with {res.returncode}{' (timeout)' if res.timed_out else ''}\n"
                       + res.output[-4000:]}
    expected_text = expected.read_text()
    failed, notes = compare(expected_text, out_file.read_text(errors="replace"))
    total = sum(1 for line in expected_text.splitlines() if line.startswith("CASE "))
    log = f"{total - len(failed)}/{total} cases matched the reference\n" + "\n".join(notes)
    if res.output.strip():
        log += "\nprobe stderr:\n" + res.output[-2000:]
    return {"status": "pass" if not failed else "fail", "failed": failed[:200], "log": log}
