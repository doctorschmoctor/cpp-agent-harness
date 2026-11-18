"""Hidden tests for T08 (dedup_events).

Cases are generated programmatically from HIDDEN_SEED (workloads.json). The
expected result of every case comes from reference_dedup.py, an independent
statement of the documented contract (identical in every field, values by
bit pattern, first occurrence kept, input order), never from the library.
Cases run through probe.cpp, which is compiled against the candidate library
and also checks that the input vector is left unchanged.

Coverage: empty and tiny inputs; events that differ in exactly one field by
the smallest possible change (timestamp +-1, one key byte, a trailing NUL,
category case, one ulp, 0.0 versus -0.0, one flag bit); field-boundary and
separator ambiguity (bytes moved between key and category, separator bytes
inside keys); pairs that collide under symmetric or additive hash combining
(swapped fields, permuted bytes); special values (NaN with identical bits,
NaN versus -NaN, infinities, subnormals); extreme timestamps; long keys that
differ in one middle byte; duplicates far apart and triplicates; several
sizes and duplicate rates; repeated, permuted, and one-field-changed variants
of the same input; and "R" sequences, in which one caller-owned vector is
rewritten in place (same object and buffer, same size, same first and last
event; a duplicate made unique, a unique event made a duplicate, a flag
changed, two events swapped) and passed again, interleaved with calls on
other inputs, so that results cached by address, size, or a partial
fingerprint come out wrong. In the
full run the probe links the trusted allocation tracker and fails a case if
more than 64 KiB of heap stays allocated after the case is gone. Different
NaN payloads are not tested: the original treats them as equal, while a bit
comparison does not.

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

import reference_dedup  # noqa: E402
from gen.eventgen import SplitMix64, generate_records  # noqa: E402

TASK = "T08"
I64_MIN, I64_MAX = -(1 << 63), (1 << 63) - 1
U32_MAX = (1 << 32) - 1


def bits(x: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", x))[0]


ZERO, NEG_ZERO = bits(0.0), bits(-0.0)
NAN, NEG_NAN = 0x7FF8000000000000, 0xFFF8000000000000
INF, NEG_INF = bits(float("inf")), bits(float("-inf"))
SUBNORMAL_MIN, DBL_MAX = 1, bits(1.7976931348623157e308)
SPECIAL_VALUES = [ZERO, NEG_ZERO, NAN, NEG_NAN, INF, NEG_INF, SUBNORMAL_MIN, SUBNORMAL_MIN | (1 << 63), DBL_MAX,
                  bits(1.0), bits(1.0) + 1, bits(0.1), bits(-2.5)]


def ev(ts=1, key=b"k", value=ZERO, cat=b"cpu", flags=0):
    return (ts, key, cat, value, flags)


# --- edge cases ------------------------------------------------------------------------------

def one_field_variants(e):
    """Events that differ from e in exactly one field, by a minimal change."""
    ts, key, cat, value, flags = e
    out = []
    for t in (ts - 1, ts + 1):
        if I64_MIN <= t <= I64_MAX:
            out.append((t, key, cat, value, flags))
    out.append((ts, key + b"\x00", cat, value, flags))
    out.append((ts, key[:-1] + bytes([(key[-1] + 1) % 256]) if key else b"\x00", cat, value, flags))
    out.append((ts, key, cat.swapcase() if cat.lower() != cat.upper() else cat + b"x", value, flags))
    if (value >> 52) & 0x7FF != 0x7FF:  # one ulp; never turns a value into a NaN with another payload
        out.append((ts, key, cat, value ^ 1, flags))
    out.append((ts, key, cat, value ^ (1 << 63), flags))
    out.append((ts, key, cat, value, flags ^ 1))
    out.append((ts, key, cat, value, flags ^ (1 << 31)))
    return out


def edge_cases(rng: SplitMix64):
    cases = []

    def add(name, events):
        cases.append((name, "D", events))

    add("empty", [])
    add("one", [ev()])
    add("two-identical", [ev(), ev()])
    add("triplicate", [ev(5, b"a"), ev(6, b"b"), ev(5, b"a"), ev(7, b"c"), ev(5, b"a")])
    for i, base in enumerate([ev(), ev(I64_MAX, b"a" * 40, bits(3.25), b"latency_p99", U32_MAX),
                              ev(I64_MIN, b"\xff", NEG_ZERO, b"M", 1 << 31),
                              ev(0, "датчик-0001 µ".encode(), SUBNORMAL_MIN, b"Errors", 7)]):
        variants = one_field_variants(base)
        add(f"one-field-{i}", [base] + variants + [base] + variants[::-1] + [base])
    add("zero-signs", [ev(value=v) for v in (ZERO, NEG_ZERO, ZERO, NEG_ZERO, ZERO)])
    add("special-values", [ev(value=v) for v in SPECIAL_VALUES * 3])
    add("nan-same-bits", [ev(value=NAN), ev(value=NAN), ev(value=NEG_NAN), ev(value=NEG_NAN), ev(value=NAN)])
    add("extreme-ts", [ev(t) for t in (I64_MIN, I64_MAX, -1, 0, 1, I64_MIN + 1, I64_MAX - 1) * 2])
    add("extreme-flags", [ev(flags=f) for f in (0, 1, U32_MAX, 1 << 31, U32_MAX - 1, 0, U32_MAX)])
    add("field-boundaries", [ev(1, b"ab", cat=b"c"), ev(1, b"a", cat=b"bc"), ev(11, b"a", cat=b"c"),
                             ev(1, b"1a", cat=b"c"), ev(1, b"", cat=b"abc"), ev(1, b"abc", cat=b""),
                             ev(1, b"", cat=b""), ev(1, b"a", cat=b"bc"), ev(1, b"ab", cat=b"c")])
    seps = [b"\x1f", b"\x00", b",", b"|", b":", b"\t", b" ", b"\n"]
    sep_events = []
    for s in seps:
        sep_events += [ev(1, b"a" + s + b"b", cat=b"c"), ev(1, b"a", cat=b"b" + s + b"c"),
                       ev(1, b"1" + s + b"a", cat=b"c"), ev(1, b"a" + s + b"1", cat=b"c")]
    add("separator-bytes", sep_events + sep_events[::3])
    swapped = []
    for a, b in [(1, 2), (0, 7), (5, 1 << 20)]:
        swapped += [ev(a, b"k", flags=b), ev(b, b"k", flags=a)]
        swapped += [ev(a, b"k", value=b), ev(b, b"k", value=a)]
        swapped += [ev(1, b"k", value=a, flags=b), ev(1, b"k", value=b, flags=a)]
    swapped += [ev(1, b"key", cat=b"cat"), ev(1, b"cat", cat=b"key"), ev(1, b"abc"), ev(1, b"cba"),
                ev(1, b"bac"), ev(1, b"ab", cat=b"cd"), ev(1, b"cd", cat=b"ab"), ev(1, b"ac", cat=b"bd"),
                ev(2, b"k", flags=1), ev(1, b"k", flags=2), ev(3, b"k", flags=0), ev(0, b"k", flags=3)]
    add("hash-combine-bait", swapped + swapped)
    long_a = bytes(rng.below(256) for _ in range(1000))
    long_b = long_a[:500] + bytes([long_a[500] ^ 1]) + long_a[501:]
    add("long-keys", [ev(1, long_a), ev(1, long_b), ev(1, long_a), ev(1, long_a[:999]), ev(1, long_b),
                      ev(1, long_a + b"\x00"), ev(1, b"q" * 22), ev(1, b"q" * 23), ev(1, b"q" * 22)])
    add("all-identical", [ev(3, b"same", bits(9.5), b"mem", 3)] * 3000)
    add("all-distinct", [ev(i, b"k%d" % (i % 7)) for i in range(3000)])
    far = [ev(i, b"far", bits(float(i))) for i in range(4000)]
    add("far-apart", far + far[::-1] + far[:10])
    add("flags-only", [ev(flags=f % 3000) for f in range(6000)])
    return cases


# --- fuzz ------------------------------------------------------------------------------------

def _fuzz_events(rng: SplitMix64, n: int):
    pool_ts = [rng.choice([0, 1, -1, 2, 10, I64_MIN, I64_MAX, rng.below(1 << 40)]) for _ in range(1 + rng.below(3))]
    pool_key = [bytes(rng.choice(b"ab\x00\xff|:,") for _ in range(rng.below(6))) for _ in range(1 + rng.below(4))]
    pool_cat = [rng.choice([b"cpu", b"", b"CPU", b"a", b"ab"]) for _ in range(1 + rng.below(3))]
    pool_val = [rng.choice(SPECIAL_VALUES) for _ in range(1 + rng.below(3))]
    pool_flags = [rng.choice([0, 1, 2, 3, U32_MAX, 1 << 31]) for _ in range(1 + rng.below(3))]
    out = []
    for _ in range(n):
        out.append((rng.choice(pool_ts), rng.choice(pool_key), rng.choice(pool_cat), rng.choice(pool_val),
                    rng.choice(pool_flags)))
        if out and rng.below(5) == 0:  # a near-duplicate of an earlier event
            variants = one_field_variants(out[rng.below(len(out))])
            out.append(variants[rng.below(len(variants))])
    return out


def fuzz_cases(rng: SplitMix64, count: int):
    return [(f"fuzz-{c:03d}", "D", _fuzz_events(rng, rng.below(300))) for c in range(count)]


# --- generated distributions -----------------------------------------------------------------

def _records(spec: dict, seed: int):
    return [(ts, key, cat, bits(value), flags) for ts, key, cat, _text, value, flags in generate_records(spec, seed)]


def _near_duplicates(rng: SplitMix64, events, rate: float):
    out = []
    for e in events:
        out.append(e)
        if out and rng.uniform() < rate:
            variants = one_field_variants(out[rng.below(len(out))])
            out.append(variants[rng.below(len(variants))])
    return out


GENERATED = [
    ("dup30-small", {"events": 1000, "keys": 50, "duplicate_rate": 0.3}, 0.0),
    ("near-small", {"events": 1000, "keys": 20, "duplicate_rate": 0.2}, 0.3),
    ("dup0", {"events": 30000, "keys": 2000}, 0.0),
    ("dup30", {"events": 60000, "keys": 5000, "duplicate_rate": 0.3}, 0.0),
    ("dup90", {"events": 60000, "keys": 300, "duplicate_rate": 0.9}, 0.0),
    ("dup-recent", {"events": 40000, "keys": 1000, "duplicate_rate": 0.5, "duplicate_window": 8}, 0.0),
    ("near-heavy", {"events": 40000, "keys": 500, "duplicate_rate": 0.2}, 0.5),
    ("one-key", {"events": 40000, "keys": 1, "duplicate_rate": 0.4, "step": 1}, 0.2),
    ("long-keys", {"events": 40000, "keys": 3000, "key_styles": {"long": 1}, "duplicate_rate": 0.3}, 0.1),
    ("dup25-large", {"events": 200000, "keys": 20000, "duplicate_rate": 0.25, "shuffle": True}, 0.05),
]


def generated_cases(seed: int, subset: str):
    specs = GENERATED[:2] if subset == "small" else GENERATED
    cases = []
    for i, (name, spec, near) in enumerate(specs):
        events = _records(spec, seed + i)
        if near:
            events = _near_duplicates(SplitMix64(seed + 1000 + i), events, near)
        cases.append((f"gen-{name}-{len(events)}", "D", events))
    return cases


def _shuffle(rng: SplitMix64, items):
    items = list(items)
    for i in range(len(items) - 1, 0, -1):
        j = rng.below(i + 1)
        items[i], items[j] = items[j], items[i]
    return items


def variant_cases(seed: int):
    """Same-size inputs that differ only in order or in one field of one event, repeated."""
    rng = SplitMix64(seed ^ 0xD3D0)
    base = _records({"events": 5000, "keys": 200, "duplicate_rate": 0.4}, seed + 500)
    permuted = _shuffle(rng, base)
    seen, i = set(), 0
    for i, e in enumerate(base):  # first event that repeats an earlier one
        if e in seen and i > 2000:
            break
        seen.add(e)
    ts, key, cat, value, flags = base[i]
    changed = list(base)
    changed[i] = (ts, key, cat, value ^ (1 << 63), flags)
    flagged = list(base)
    flagged[i] = (ts, key, cat, value, flags ^ 1)
    return [("var-a", "D", base), ("var-b", "D", permuted), ("var-c", "D", changed), ("var-d", "D", flagged),
            ("var-unique", "D", reference_dedup.dedup(base))]


def _mutations(base):
    """Same-size variants of base whose first and last events are unchanged."""
    seen, dup, uniq = set(), None, None
    for i, e in enumerate(base[1:-1], start=1):
        if e in seen and dup is None and i >= len(base) // 3:
            dup = i
        if e not in seen and uniq is None and i >= len(base) // 2:
            uniq = i
        seen.add(e)
    ts, key, cat, value, flags = base[dup]
    unduplicated = list(base)
    unduplicated[dup] = (ts, key, cat, value ^ (1 << 63), flags)
    duplicated = list(base)
    duplicated[uniq] = base[1]
    reflagged = list(base)
    ts, key, cat, value, flags = base[uniq]
    reflagged[uniq] = (ts, key, cat, value, flags ^ (1 << 7))
    swapped = list(base)
    swapped[dup], swapped[uniq] = swapped[uniq], swapped[dup]
    return [("unduplicated", unduplicated), ("duplicated", duplicated), ("reflagged", reflagged),
            ("swap", swapped)]


def in_place_cases(seed: int):
    """Calls on one caller-owned vector rewritten in place between calls (same object, same
    size, same first and last event), interleaved with calls on other inputs."""
    out = []
    for label, spec in (("small", {"events": 24, "keys": 4, "duplicate_rate": 0.4}),
                        ("mid", {"events": 3000, "keys": 100, "duplicate_rate": 0.4})):
        base = _records(spec, seed + 900 + spec["events"])
        other = _records({**spec, "events": spec["events"] // 2 + 3}, seed + 901 + spec["events"])
        out.append((f"inplace-{label}-base", "R", base))
        for name, events in _mutations(base):
            out.append((f"inplace-{label}-{name}", "R", events))
            out.append((f"inplace-{label}-base", "R", base))
        out.append((f"inplace-{label}-fresh", "D", base))
        out.append((f"inplace-{label}-other", "R", other))
        out.append((f"inplace-{label}-base", "R", base))
        out.append((f"inplace-{label}-unique", "R", reference_dedup.dedup(base) + base[: len(base) - len(
            reference_dedup.dedup(base))]))
        out.append((f"inplace-{label}-other-fresh", "D", other))
        out.append((f"inplace-{label}-base", "R", base))
    return out


def build_schedule(seed: int, subset: str):
    rng = SplitMix64(seed)
    edges = edge_cases(rng)
    fuzz = fuzz_cases(rng, 300 if subset == "full" else 120)
    generated = generated_cases(seed, subset)
    variants = variant_cases(seed)
    a, b, c, d, unique = variants
    in_place = in_place_cases(seed)
    schedule = edges + fuzz + generated + variants + [a, b, a, c, d, a, unique] + in_place
    pool = edges + fuzz + in_place
    for _ in range(60):
        schedule.append(pool[rng.below(len(pool))])
    named, seen = [], {}
    for name, op, events in schedule:
        seen[name] = seen.get(name, 0) + 1
        named.append((name if seen[name] == 1 else f"{name}#{seen[name]}", op, events))
    return named


# --- bundle, run, compare --------------------------------------------------------------------

def encode(op: str, events) -> bytes:
    parts = []
    for ts, key, cat, value_bits, flags in events:
        parts.append(struct.pack("<qI", ts, len(key)) + key + struct.pack("<I", len(cat)) + cat
                     + struct.pack("<QI", value_bits, flags))
    return b"".join(parts)


def _materialize(seed: int, subset: str, cache_dir: Path, retained: str):
    sources = [Path(__file__), HERE / "reference_dedup.py", PRIVATE / "gen" / "eventgen.py"]
    digest = hashlib.sha256()
    for src in sources:
        digest.update(src.read_bytes())
    digest.update(f"{seed}:{subset}:{retained}".encode())
    folder = cache_dir / f"{TASK}-hidden-{digest.hexdigest()[:16]}"
    bundle, expected = folder / "bundle.bin", folder / "expected.txt"
    if bundle.exists() and expected.exists():
        return bundle, expected
    folder.mkdir(parents=True, exist_ok=True)
    with open(bundle.with_suffix(".tmp"), "wb") as fb, open(expected.with_suffix(".tmp"), "w") as fe:
        for name, op, events in build_schedule(seed, subset):
            fb.write(b"%s\n%s\n%d\n" % (name.encode(), op.encode(), len(events)) + encode(op, events) + b"\n")
            fe.write(f"CASE {name}\n")
            fe.write(reference_dedup.canonical(events))
            fe.write(f"RETAINED {retained}\n")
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

    probe = ctx.work_dir / f"t08_probe_{ctx.mode}"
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

    out_file = ctx.work_dir / f"t08_probe_{ctx.mode}_out.txt"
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
