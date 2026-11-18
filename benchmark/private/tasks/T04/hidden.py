"""Hidden tests for T04 (summarize_by_key; group_by_key and summarize must keep working).

Cases are generated programmatically from HIDDEN_SEED (workloads.json). The
expected result of every case comes from reference_summary.py, an
independent implementation of the documented semantics, never from the
library. Cases run through probe.cpp, which is compiled against the
candidate library and decodes every case into one reused event vector, so
cases of equal size share a buffer address. Results are compared bit for
bit: per-key count, sum, min, max and mean, keys in byte order, and for
smaller cases every group's events in input order. The schedule includes
permutations of the same events (sums depend on order), equal-size inputs
that differ in one value or one key byte, and repeats, to catch caching and
hard-coded answers.

In the full run the probe links the trusted allocation tracker and fails a
case if more than 64 KiB of heap stays allocated after the calls return and
their results are destroyed (the project keeps no state between calls).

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

import reference_summary as ref  # noqa: E402
from gen.eventgen import SplitMix64, generate_records  # noqa: E402

GROUPS_MAX = 3000  # cases up to this size also check group_by_key


def b(x: float) -> int:
    return ref.from_float(x)


POS_ZERO, NEG_ZERO = 0x0000000000000000, 0x8000000000000000
QNAN, NEG_QNAN, SNAN = 0x7FF8000000000000, 0xFFF8000000000000, 0x7FF4DEADBEEF0001
PINF, NINF = 0x7FF0000000000000, 0xFFF0000000000000
SPECIAL_BITS = [POS_ZERO, NEG_ZERO, QNAN, NEG_QNAN, SNAN, PINF, NINF, 0x0000000000000001, 0x800FFFFFFFFFFFFF,
                0x7FEFFFFFFFFFFFFF, 0xFFEFFFFFFFFFFFFF, b(1e16), b(-1e16), b(1.0), b(0.1), b(-0.1), b(3.0)]
SPECIAL_KEYS = [b"", b"\x00", b"a\x00b", b"a\x00c", b"a", b"a\x00", b"ab", b"abc", b"\xff", b"\x80", b"\x7f",
                "é".encode(), "датчик".encode(), b"B", b"b", b"x" * 15, b"x" * 16, b"x" * 15 + b"y",
                b"k" * 999 + b"1", b"k" * 999 + b"2", b"k" * 1000]


def ev(key: bytes, bits: int, ts: int = 0, cat: bytes = b"cpu", flags: int = 0):
    return (ts, key, cat, bits, flags)


def values_case(key: bytes, values):
    return [ev(key, v, ts=i) for i, v in enumerate(values)]


def edge_cases():
    cases = []

    def add(name, events, kind=None):
        cases.append((name, kind or ("sum+groups" if len(events) <= GROUPS_MAX else "sum"), events))

    add("edge-empty", [])
    add("edge-one", [ev(b"host-1", b(42.5), 7, b"mem", 3)])
    order = [b(1e16), b(1.0), b(-1e16), b(1.0), b(0.1), b(0.2), b(0.3)]
    add("edge-order-a", values_case(b"k", order))
    add("edge-order-b", values_case(b"k", order[::-1]))
    add("edge-order-c", values_case(b"k", order[2:] + order[:2]))
    add("edge-small-many", values_case(b"k", [b(0.1)] * 1000 + [b(1e16), b(-1e16)] + [b(0.1)] * 1000))
    zero_lists = {"pos-neg": [POS_ZERO, NEG_ZERO], "neg-pos": [NEG_ZERO, POS_ZERO], "neg": [NEG_ZERO],
                  "neg-neg": [NEG_ZERO, NEG_ZERO], "neg-one-neg": [NEG_ZERO, b(1.0), b(-1.0), NEG_ZERO]}
    for name, vals in zero_lists.items():
        add(f"edge-zero-{name}", values_case(b"z", vals))
        add(f"edge-values-zero-{name}", values_case(b"z", vals), "values")
    nan_lists = {"first": [QNAN, b(1.0), b(-5.0)], "middle": [b(1.0), QNAN, b(-5.0)], "last": [b(2.0), b(-1.0), QNAN],
                 "snan-first": [SNAN, b(3.0)], "neg-nan-first": [NEG_QNAN, b(-3.0), b(9.0)],
                 "inf-ninf": [PINF, NINF], "ninf-first": [NINF, b(1.0), PINF], "only-nan": [SNAN],
                 "overflow": [b(1.7e308), b(1.7e308), b(-1.7e308)],
                 "subnormal": [0x0000000000000001, 0x8000000000000001, 0x000FFFFFFFFFFFFF]}
    for name, vals in nan_lists.items():
        add(f"edge-special-{name}", values_case(b"s", vals))
        add(f"edge-values-{name}", values_case(b"s", vals), "values")
    add("edge-values-empty", [], "values")
    add("edge-values-order", values_case(b"k", order), "values")
    # Keys: byte order with embedded NUL, prefixes, high bytes, the 15/16-byte boundary, long shared prefixes.
    keyed = [ev(k, b(float(i + 1)), ts=i, flags=i) for i, k in enumerate(SPECIAL_KEYS)]
    add("edge-keys", keyed)
    add("edge-keys-reversed", keyed[::-1])
    add("edge-keys-twice", keyed + [ev(k, b(-0.5 * i), ts=100 + i) for i, k in enumerate(SPECIAL_KEYS)])
    add("edge-interleaved", [ev(SPECIAL_KEYS[i % 5], b(i * 0.25), ts=i, cat=b"c%d" % (i % 3)) for i in range(60)])
    add("edge-all-distinct", [ev(b"key-%05d" % ((i * 7919) % 5000), b(i * 1.5), ts=i) for i in range(5000)])
    add("edge-one-key", [ev(b"same", b(((i * 2654435761) % 1000) / 7.0 - 50.0), ts=i) for i in range(20000)])
    return cases


def _random_bits(rng: SplitMix64) -> int:
    roll = rng.below(10)
    if roll == 0:
        return rng.choice(SPECIAL_BITS)
    if roll == 1:
        return rng.next()  # any bit pattern, NaNs included
    mantissa = (rng.uniform() - 0.5) * 2.0
    return b(mantissa * 10.0 ** (rng.below(40) - 20))


def _random_key(rng: SplitMix64, pool) -> bytes:
    if rng.below(4) == 0:
        return rng.choice(SPECIAL_KEYS)
    return rng.choice(pool)


def fuzz_cases(seed: int, count: int):
    rng = SplitMix64(seed)
    cases = []
    for c in range(count):
        pool = [bytes(rng.below(256) if rng.below(5) == 0 else 97 + rng.below(4) for _ in range(rng.below(20)))
                for _ in range(1 + rng.below(12))]
        n = rng.below(200)
        events = [ev(_random_key(rng, pool), _random_bits(rng), rng.next() - (1 << 63),
                     rng.choice([b"", b"cpu", b"mem"]), rng.next() & 0xFFFFFFFF) for _ in range(n)]
        cases.append((f"fuzz-{c:03d}", "sum+groups" if c % 2 == 0 else "sum", events))
    return cases


def generated_events(spec: dict, seed: int):
    return [(ts, key, cat, b(value), flags) for ts, key, cat, _text, value, flags in generate_records(spec, seed)]


GENERATED_SPECS = {
    "gen-small": ({"events": 1000, "keys": 50}, 1),
    "gen-mid": ({"events": 50000, "keys": 3000, "key_styles": {"long": 2, "utf8": 1, "short": 1}}, 2),
    "gen-one-key": ({"events": 20000, "keys": 1}, 3),
    "gen-large": ({"events": 300000, "keys": 30000, "skew": 1.3}, 4),
}


def _permuted(events, rng: SplitMix64):
    out = list(events)
    for i in range(len(out) - 1, 0, -1):
        j = rng.below(i + 1)
        out[i], out[j] = out[j], out[i]
    return out


def generated_cases(seed: int):
    cases = []
    for name, (spec, offset) in GENERATED_SPECS.items():
        events = generated_events(spec, seed + offset)
        cases.append((name, "sum+groups" if len(events) <= GROUPS_MAX else "sum", events))
    rng = SplitMix64(seed ^ 0xBEEF)
    mid = cases[1][2]
    cases.append(("gen-mid-permuted", "sum", _permuted(mid, rng)))
    base = generated_events({"events": 3000, "keys": 40}, seed + 100)
    i = 1500
    same_key = next(j for j in range(i + 1, len(base)) if base[j][1] == base[i][1])
    variant_value = list(base)
    ts, key, cat, bits, flags = base[i]
    variant_value[i] = (ts, key, cat, bits ^ 1, flags)
    variant_key = list(base)
    variant_key[i] = (ts, key[:-1] + bytes([key[-1] ^ 1]), cat, bits, flags)
    variant_order = list(base)
    variant_order[i], variant_order[same_key] = variant_order[same_key], variant_order[i]
    pairs = [("pair-a", "sum", base), ("pair-b", "sum", variant_value), ("pair-c", "sum", variant_key),
             ("pair-d", "sum", variant_order)]
    return cases, pairs


def build_schedule(seed: int, subset: str):
    edges = edge_cases()
    fuzz = fuzz_cases(seed, 300)
    generated, pairs = generated_cases(seed)
    if subset == "small":
        generated = generated[:1]
        fuzz = fuzz[:120]
    first_pass = edges + fuzz + generated + pairs
    a, b_, c, d = pairs
    schedule = list(first_pass) + [a, b_, a, c, d, a, b_]
    rng = SplitMix64(seed ^ 0x5EED)
    pool = edges + fuzz
    for _ in range(60):
        schedule.append(pool[rng.below(len(pool))])
    named = []
    seen = {}
    for name, kind, events in schedule:
        seen[name] = seen.get(name, 0) + 1
        named.append((name if seen[name] == 1 else f"{name}#{seen[name]}", kind, events))
    return named


def encode(events) -> bytes:
    out = []
    for ts, key, cat, bits, flags in events:
        out.append(struct.pack("<qH", ts, len(key)) + key + struct.pack("<H", len(cat)) + cat
                   + struct.pack("<QI", bits, flags))
    return b"".join(out)


def _materialize(seed: int, subset: str, cache_dir: Path, tracked: bool):
    """Writes (or reuses) the bundle and the expected output for this schedule."""
    sources = [Path(__file__), HERE / "reference_summary.py", PRIVATE / "gen" / "eventgen.py"]
    digest = hashlib.sha256()
    for src in sources:
        digest.update(src.read_bytes())
    digest.update(f"{seed}:{subset}:{tracked}".encode())
    folder = cache_dir / f"T04-hidden-{digest.hexdigest()[:16]}"
    bundle, expected = folder / "bundle.bin", folder / "expected.txt"
    if bundle.exists() and expected.exists():
        return bundle, expected
    folder.mkdir(parents=True, exist_ok=True)
    tail = "RETAINED ok\n" if tracked else "RETAINED n/a\n"
    with open(bundle.with_suffix(".tmp"), "wb") as fb, open(expected.with_suffix(".tmp"), "w") as fe:
        for name, kind, events in build_schedule(seed, subset):
            fb.write(f"{name}\n{kind}\n{len(events)}\n".encode() + encode(events) + b"\n")
            fe.write(f"CASE {name}\n")
            fe.write(ref.canonical(kind, events))
            fe.write(tail)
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
    bundle, expected = _materialize(seed, subset, ctx.cache_dir, track)

    probe = ctx.work_dir / f"t04_probe_{ctx.mode}"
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

    out_file = ctx.work_dir / f"t04_probe_{ctx.mode}_out.txt"
    res = ctx.run([*ctx.wrapper, str(probe), str(bundle), str(out_file)], cwd=ctx.work_dir,
                  timeout=ctx.timeout, env=ctx.env)
    if res.returncode != 0 or not out_file.exists():
        return {"status": "fail", "failed": ["probe-run"],
                "log": f"probe exited with {res.returncode}{' (timeout)' if res.timed_out else ''}\n"
                       + res.output[-4000:]}
    failed, notes = compare(expected.read_text(), out_file.read_text(errors="replace"))
    total = sum(1 for line in expected.read_text().splitlines() if line.startswith("CASE "))
    log = f"{total - len(failed)}/{total} cases matched the reference\n" + "\n".join(notes)
    if res.output.strip():
        log += "\nprobe stderr:\n" + res.output[-2000:]
    return {"status": "pass" if not failed else "fail", "failed": failed[:200], "log": log}
