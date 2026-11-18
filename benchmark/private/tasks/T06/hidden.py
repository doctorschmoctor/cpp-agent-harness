"""Hidden tests for T06 (detect_anomalies and the public SlidingWindow type).

Cases are generated programmatically from HIDDEN_SEED (workloads.json). The
expected result of every case comes from reference_detect.py, an independent
implementation of the documented contracts, never from the library. Cases
run through probe.cpp, compiled against the candidate library: detection
cases ("D") call detect_anomalies on one reused event vector ("U" cases
patch a few elements of that vector in place, keeping its address and size,
and call again), and window
scripts ("W") drive SlidingWindow directly (push, median, size, full,
capacity, and copies). The schedule repeats and permutes cases, and includes
same-size inputs that differ in one value, one key, the tolerance, or the
window, to catch caching and hard-coded answers. Mutation chains (load,
patch in place, revert, change only the tolerance or the window) are
interleaved with unrelated inputs and full reloads.

Comparison: indices, flagged values, sizes and flags compare exactly, and
medians compare bit for bit after adding 0.0, which removes only the sign of
a zero median. The base sorts with std::sort, so which of 0.0 and -0.0 lands
in the middle is unspecified; every other bit of the median is determined by
the documented rule ((a + b) / 2.0 for even sizes). No other tolerance is
used, for the original and for every candidate. NaN values are never used
(NaN as the tolerance is, since the rule "|value - median| > tolerance" then
never flags). Window capacities include 10^7, far larger than any key's
count; the headers promise nothing beyond that, so no larger capacity is
tested.
In the full run the probe links the trusted allocation tracker and fails a
case if more than 64 KiB of heap stays allocated after the case returns.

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

import reference_detect  # noqa: E402
from gen.eventgen import SplitMix64, generate_records  # noqa: E402

INF = float("inf")
NAN = float("nan")
TINY = 5e-324
KEYS = [b"a", b"b", b"", b"\x00", b"a\x00", b"aa", b"k" * 15, b"k" * 16, b"k" * 15 + b"\x01",
        b"us-east-1/cluster-07/host-00007/agent", b"us-east-1/cluster-07/host-00008/agent",
        "датчик-µ".encode(), b"A"]
# Small values with many ties and exact half steps, so |value - median| often equals the tolerance exactly.
POOL = [0.0, -0.0, 0.5, 1.0, 1.0, 1.5, 2.0, 2.0, 2.5, 3.0, -1.0, -2.5, 4.0, 10.0]
TOLERANCES = [0.0, -0.0, 0.5, 1.0, 1.5, 2.0, 2.5, -1.0, INF, NAN, 0.25]
WINDOW_VALUES = [0.0, -0.0, 1.0, 1.0, 2.0, -3.5, 7.25, 1e300, -1e300, TINY, -TINY, 2.2250738585072014e-308,
                 123456.789, 0.1, 0.2, 0.30000000000000004]


def D(name, window, tolerance, events, patch=None):
    return (name, "D", window, float(tolerance), [(bytes(k), float(v)) for k, v in events], patch)


def W(name, capacity, ops):
    return (name, "W", capacity, None, ops, None)


def edge_cases():
    cases = []
    add = cases.append
    simple = [(b"a", v) for v in [10, 11, 12, 13, 40, 13, 16, 12, 12, 11]]
    add(D("empty", 1, 1.0, []))
    add(D("empty-window-0", 0, 1.0, []))
    add(D("window-0", 0, 1.0, simple))
    add(D("single", 1, 0.0, [(b"a", 5.0)]))
    for w in (1, 2, 3, 4, 5):
        add(D(f"simple-window-{w}", w, 1.5, simple))
    add(D("tolerance-exact-not-flagged", 2, 2.5, [(b"a", 10.0), (b"a", 10.0), (b"a", 12.5), (b"a", 7.5)]))
    add(D("tolerance-just-above", 2, 2.5, [(b"a", 10.0), (b"a", 10.0), (b"a", 12.500000000000002),
                                           (b"a", 7.499999999999999)]))
    add(D("tolerance-zero", 3, 0.0, [(b"a", v) for v in [1, 1, 1, 1, 1.0000000000000002, 1, 0.9999999999999999]]))
    add(D("tolerance-neg-zero", 3, -0.0, [(b"a", v) for v in [1, 1, 1, 1, 2, 1]]))
    add(D("tolerance-negative", 2, -1.0, [(b"a", v) for v in [5, 5, 5, 5, 5]]))
    add(D("tolerance-inf", 1, INF, [(b"a", v) for v in [1, 1e300, -1e300, INF, -INF, 0]]))
    add(D("tolerance-nan", 1, NAN, [(b"a", v) for v in [1, 1e300, -1e300, 0]]))
    add(D("flagged-values-enter-window", 3, 2.0,
          [(b"s", v) for v in [10, 10, 10, 50, 50, 10, 10, 10, 50, 10, 50, 50, 10, 50]]))
    add(D("spike-train", 4, 1.0, [(b"s", 100.0 if i % 5 == 4 else float(i % 3)) for i in range(60)]))
    add(D("even-median-means", 4, 0.1, [(b"e", v) for v in [1, 2, 3, 4, 2.5, 2.5, 0, 9, 9, 9, 2.5, 4.75]]))
    add(D("all-equal", 5, 0.0, [(b"q", 3.0)] * 30))
    add(D("signed-zeros", 2, 0.0, [(b"z", v) for v in [0.0, -0.0, 0.0, -0.0, -0.0, 0.0, 1.0, -0.0, 0.0]]))
    add(D("signed-zeros-odd", 3, 0.0, [(b"z", v) for v in [-0.0, 0.0, -0.0, 0.0, 0.5, -0.0, -0.5, 0.0]]))
    add(D("infinities", 3, 5.0, [(b"i", v) for v in [1, INF, 2, -INF, 3, INF, INF, -INF, -INF, 0, 1, 2, 3]]))
    add(D("huge-values", 2, 1e299, [(b"h", v) for v in [1e300, 1.5e300, 1e300, -1e300, 1e300, 1.7e300, 0.0]]))
    add(D("subnormals", 2, 0.0, [(b"t", v) for v in [TINY, 3 * TINY, TINY, 2 * TINY, -TINY, TINY, 0.0]]))
    add(D("increasing", 7, 3.0, [(b"m", float(i)) for i in range(100)]))
    add(D("decreasing", 8, 3.0, [(b"m", float(-i * 1.5)) for i in range(100)]))
    add(D("interleaved-keys", 3, 1.0, [(KEYS[i % len(KEYS)], float((i * 7) % 11)) for i in range(400)]))
    add(D("window-larger-than-counts", 50, 0.0, [(KEYS[i % 5], float(i)) for i in range(200)]))
    add(D("window-1e7", 10_000_000, 0.0, [(KEYS[i % 3], float(i)) for i in range(300)]))
    add(D("key-reappears", 2, 1.0, [(b"r", 1), (b"r", 2), (b"x", 9), (b"r", 9), (b"x", 9), (b"x", 9),
                                    (b"x", 1), (b"r", 1.5)]))
    add(D("long-key-prefix", 3, 0.5, [(b"p" * 40 + bytes([65 + i % 3]), float(i % 4)) for i in range(90)]))
    add(D("many-keys-window-1", 1, 0.5, [(b"key-%04d" % (i % 700), float(i % 3)) for i in range(2800)]))

    add(W("capacity-0", 0, [("S",)]))
    add(W("empty-median", 3, [("M",), ("S",)]))
    add(W("public-example", 3, [("M",), ("P", 5.0), ("M",), ("P", 1.0), ("M",), ("P", 9.0), ("S",), ("M",),
                                ("P", 2.0), ("S",), ("M",)]))
    add(W("capacity-1", 1, [("P", 4.0), ("M",), ("S",), ("P", -1.0), ("M",), ("S",), ("K", 7.0), ("M",)]))
    add(W("capacity-2", 2, [("P", 1.0), ("P", 2.0), ("M",), ("P", 4.0), ("M",), ("P", 4.0), ("M",),
                            ("K", -4.0), ("S",)]))
    add(W("capacity-1e7", 10_000_000, [("S",)] + [("P", float(i % 9)) for i in range(25)] + [("M",), ("S",),
                                                                                           ("K", 100.0)]))
    add(W("copy-is-independent", 4, [("P", 1.0), ("P", 2.0), ("K", 10.0), ("K", 20.0), ("P", 3.0), ("P", 4.0),
                                      ("K", 0.0), ("P", 5.0), ("K", 5.0), ("M",), ("S",)]))
    add(W("copy-of-empty", 2, [("K", 3.0), ("M",), ("S",)]))
    add(W("evicts-oldest-first", 3, [("P", v) for v in [1, 2, 3]] + [("M",)]
          + [x for v in [100, 100, 100, -5, -5, -5, 7] for x in (("P", float(v)), ("M",), ("S",))]))
    add(W("signed-zeros", 4, [x for v in [0.0, -0.0, -0.0, 0.0, 1.0, -0.0, 0.0, -1.0] for x in (("P", v), ("M",))]))
    add(W("duplicates", 5, [x for v in [2, 2, 2, 1, 2, 3, 2, 2, 1, 1, 1, 1, 1] for x in (("P", float(v)), ("M",))]))
    add(W("extremes", 4, [x for v in [1e300, -1e300, TINY, -TINY, 0.1, 0.2, 1e300, 1e300] for x in (("P", v), ("M",))]))
    return cases


def fuzz_cases(seed: int, count: int):
    rng = SplitMix64(seed)
    cases = []
    for c in range(count):
        if rng.below(3) == 0:
            capacity = 1 + rng.below(9) if rng.below(20) else 0
            ops = []
            for _ in range(1 + rng.below(50)):
                roll = rng.below(10)
                value = WINDOW_VALUES[rng.below(len(WINDOW_VALUES))] if rng.below(2) else float(rng.below(9) - 4)
                if roll < 6:
                    ops.append(("P", value))
                elif roll < 8:
                    ops.append(("M",))
                elif roll < 9:
                    ops.append(("S",))
                else:
                    ops.append(("K", value))
            cases.append(W(f"fuzz-w-{c:03d}", capacity, ops))
            continue
        n = 1 + rng.below(80)
        nkeys = 1 + rng.below(4)
        keys = [KEYS[rng.below(len(KEYS))] for _ in range(nkeys)]
        events = [(keys[rng.below(nkeys)], POOL[rng.below(len(POOL))]) for _ in range(n)]
        window = 1 + rng.below(6) if rng.below(30) else 0
        cases.append(D(f"fuzz-d-{c:03d}", window, TOLERANCES[rng.below(len(TOLERANCES))], events))
    return cases


def gen_events(spec: dict, seed: int, quantize: bool = False):
    out = []
    for r in generate_records(spec, seed):
        if r[0] in ("#", ""):
            continue
        out.append((r[1], float(round(r[4])) if quantize else r[4]))
    return out


GENERATED_SPECS = {
    # name: (spec, seed offset, window, tolerance, quantize values)
    "gen-small": ({"events": 3000, "keys": 20}, 1, 16, 100.0, False),
    "gen-medium": ({"events": 30000, "keys": 300, "skew": 1.3}, 2, 64, 250.0, False),
    "gen-large-even": ({"events": 80000, "keys": 500, "skew": 1.3,
                        "key_styles": {"short": 2, "medium": 2, "long": 3, "utf8": 1}}, 3, 96, 250.0, False),
    "gen-odd-window": ({"events": 20000, "keys": 50}, 4, 33, 80.0, False),
    "gen-one-key": ({"events": 10000, "keys": 1}, 5, 101, 300.0, False),
    "gen-quantized": ({"events": 20000, "keys": 40, "negative_rate": 0.02}, 6, 20, 3.0, True),
    "gen-window-1": ({"events": 5000, "keys": 30}, 7, 1, 50.0, False),
    "gen-window-2": ({"events": 5000, "keys": 30}, 8, 2, 50.0, False),
}


def generated_cases(seed: int):
    cases = []
    for name, (spec, offset, window, tolerance, quantize) in GENERATED_SPECS.items():
        cases.append(D(name, window, tolerance, gen_events(spec, seed + offset, quantize)))
    base = gen_events({"events": 3000, "keys": 25}, seed + 100)
    i = 2500
    changed_value = list(base)
    changed_value[i] = (base[i][0], base[i][1] * 4.0)
    changed_key = list(base)
    changed_key[i] = (base[i - 3][0] if base[i - 3][0] != base[i][0] else b"other", base[i][1])
    pairs = [D("pair-a", 16, 120.0, base), D("pair-b", 16, 120.0, changed_value), D("pair-c", 16, 120.0, changed_key),
             D("pair-d", 16, 40.0, base), D("pair-e", 15, 120.0, base)]
    return cases, pairs, base


def mutation_chain(prefix: str, window: int, tolerance: float, base, variant: int):
    """A full load of `base`, then cases that patch the probe's vector in place and call again.

    Each patch case changes only a few elements of the vector loaded by the
    previous case (same data pointer, same size, usually the same first and
    last elements), so a result cache keyed on address, size, config, or a
    partial fingerprint returns a stale answer.
    """
    n = len(base)
    mid, late = n // 2 + variant, (3 * n) // 4 + variant
    other_key = next(k for k, _ in base if k != base[late][0])
    steps = [
        ("value-mid", [(mid, (base[mid][0], 1e6 + variant))]),
        ("revert-mid", [(mid, base[mid])]),
        ("key-late", [(late, (other_key, base[late][1]))]),
        ("value-first", [(0, (base[0][0], -5e5))]),
        ("value-last", [(n - 1, (base[n - 1][0], 7e5))]),
        ("revert-all", [(i, base[i]) for i in (0, mid, late, n - 1)]),
    ]
    chain = [D(f"{prefix}-load", window, tolerance, base)]
    current = list(base)
    for label, patch in steps:
        current = list(current)
        for i, e in patch:
            current[i] = e
        chain.append(D(f"{prefix}-{label}", window, tolerance, current, patch))
    chain.append(D(f"{prefix}-tolerance-only", window, tolerance / 3, current, []))
    chain.append(D(f"{prefix}-window-only", window + 1, tolerance, current, []))
    return chain


def build_schedule(seed: int, subset: str):
    edges = edge_cases()
    fuzz = fuzz_cases(seed, 450)
    generated, pairs, base = generated_cases(seed)
    if subset == "small":
        generated = generated[:1]
    first_pass = edges + fuzz + generated + pairs
    a, b, c, d, e = pairs
    schedule = list(first_pass) + [a, b, a, c, a, d, a, e, e, a]
    # In-place mutation chains, interleaved with unrelated inputs and full reloads.
    schedule += mutation_chain("mut1", 16, 120.0, base, 0)
    schedule += [fuzz[0], c, a]
    schedule += mutation_chain("mut2", 16, 120.0, base, 1)
    schedule += [edges[-1], a]
    schedule += mutation_chain("mut3", 7, 60.0, base, 2)
    rng = SplitMix64(seed ^ 0x5EED)
    pool = edges + fuzz
    for _ in range(80):
        schedule.append(pool[rng.below(len(pool))])
    named = []
    seen = {}
    for case in schedule:
        name = case[0]
        seen[name] = seen.get(name, 0) + 1
        named.append((name if seen[name] == 1 else f"{name}#{seen[name]}",) + case[1:])
    return named


def _hexbits(x: float) -> bytes:
    return struct.pack(">d", x).hex().encode()


def _encode(case) -> bytes:
    name, kind, size, tolerance, body, patch = case
    if patch is not None:  # in-place patch of the probe's current vector
        out = [b"%s\nU %d %s %d\n" % (name.encode(), size, _hexbits(tolerance), len(patch))]
        out += [b"%d x%s %s\n" % (i, key.hex().encode(), _hexbits(value)) for i, (key, value) in patch]
        return b"".join(out)
    if kind == "D":
        out = [b"%s\nD %d %s %d\n" % (name.encode(), size, _hexbits(tolerance), len(body))]
        out += [b"x%s %s\n" % (key.hex().encode(), _hexbits(value)) for key, value in body]
        return b"".join(out)
    out = [b"%s\nW %d %d\n" % (name.encode(), size, len(body))]
    for op in body:
        out.append(b"%s %s\n" % (op[0].encode(), _hexbits(op[1])) if len(op) > 1 else op[0].encode() + b"\n")
    return b"".join(out)


def _expected(case) -> str:
    _, kind, size, tolerance, body, _ = case
    if kind == "D":
        return reference_detect.canonical_detect(body, size, tolerance)
    return reference_detect.canonical_script(size, body)


def _materialize(seed: int, subset: str, cache_dir: Path, retained: str):
    """Writes (or reuses) the bundle and the expected output for this schedule."""
    sources = [Path(__file__), HERE / "reference_detect.py", PRIVATE / "gen" / "eventgen.py"]
    digest = hashlib.sha256()
    for src in sources:
        digest.update(src.read_bytes())
    digest.update(f"{seed}:{subset}:{retained}".encode())
    folder = cache_dir / f"T06-hidden-{digest.hexdigest()[:16]}"
    bundle, expected = folder / "bundle.txt", folder / "expected.txt"
    if bundle.exists() and expected.exists():
        return bundle, expected
    folder.mkdir(parents=True, exist_ok=True)
    memo = {}
    with open(bundle.with_suffix(".tmp"), "wb") as fb, open(expected.with_suffix(".tmp"), "w") as fe:
        for case in build_schedule(seed, subset):
            fb.write(_encode(case))
            key = (case[1], case[2], struct.pack(">d", case[3]) if case[3] is not None else b"", id(case[4]))
            if key not in memo:
                memo[key] = _expected(case)
            fe.write(f"CASE {case[0]}\n{memo[key]}RETAINED {retained}\n")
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

    probe = ctx.work_dir / f"t06_probe_{ctx.mode}"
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

    out_file = ctx.work_dir / f"t06_probe_{ctx.mode}_out.txt"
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
