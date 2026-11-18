"""Hidden tests for T07 (sort_events, event_before).

Cases are generated programmatically from HIDDEN_SEED (workloads.json). The
expected result of every case comes from reference_order.py, an independent
statement of the documented order (timestamp, then key byte-wise; stable),
never from the library. Cases run through probe.cpp, which is compiled
against the candidate library.

Coverage: empty and tiny inputs; large tie groups (stability, which an
unstable sort breaks once a group is longer than the insertion-sort cutoff);
keys that differ only after a long common prefix, by a trailing NUL, by
length, or in bytes >= 0x80 (signed-char comparison); empty keys; extreme and
negative timestamps (subtraction comparators and unsigned radix passes);
event_before on crafted pairs; several sizes and distributions (shuffled,
jittered, reversed, sorted, few distinct timestamps, one timestamp, one key);
repeated, permuted, and one-event-changed variants of the same input; and
"R" sequences, in which one caller-owned vector is rewritten in place (same
object and buffer, same size, same first and last event) and sorted again,
interleaved with calls on other inputs, so that results cached by address,
size, or a partial fingerprint come out wrong. In the full run the probe links the
trusted allocation tracker and fails a case if more than 64 KiB of heap stays
allocated after the case's events are gone (no state kept between calls).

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

import reference_order  # noqa: E402
from gen.eventgen import SplitMix64, make_key  # noqa: E402

TASK = "T07"
I64_MIN, I64_MAX = -(1 << 63), (1 << 63) - 1
ZERO = 0x0000000000000000
NEG_ZERO = 0x8000000000000000
NAN = 0x7FF8000000000001


def bits(x: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", x))[0]


def ev(ts, key, value=0, cat=b"cpu", flags=0):
    """value: an int is a tag turned into a distinct double; a float is used as is."""
    if isinstance(value, int):
        value = bits(float(value))
    elif isinstance(value, float):
        value = bits(value)
    return (ts, key, cat, value, flags)


def tagged(events):
    """Gives every event a distinct value so stability is observable."""
    return [(ts, key, cat, bits(float(i) + 0.5), flags) for i, (ts, key, cat, _v, flags) in enumerate(events)]


# --- edge cases ------------------------------------------------------------------------------

PREFIX_KEYS = [b"a", b"a\x00", b"a\x00\x00", b"ab", b"", b"\x00", b"\xff", b"\x7f", b"\x80", b"A", b"a" * 7,
               b"a" * 8, b"a" * 9, b"a" * 15, b"a" * 16, b"a" * 22, b"a" * 23, b"a" * 24, b"a" * 8 + b"\x00",
               b"a" * 8 + b"\xff", b"a" * 7 + b"b", b"\xc3\xa9", b"e\xcc\x81", b"z", "датчик".encode(),
               b"a" * 1000, b"a" * 999 + b"b", b"a" * 999 + b"\x00", b"b" + b"a" * 999, b"a" * 1001]

EXTREME_TS = [I64_MIN, I64_MIN + 1, -(1 << 62), -(1 << 32), -1000000, -1, 0, 1, 1000000, (1 << 32) - 1, 1 << 32,
              (1 << 62), I64_MAX - 1, I64_MAX]


def edge_cases(rng: SplitMix64):
    cases = []

    def add(name, events, op="S"):
        cases.append((name, op, events))

    add("empty", [])
    add("one", [ev(5, b"k", 1)])
    add("two-ordered", [ev(1, b"a", 1), ev(2, b"a", 2)])
    add("two-reversed", [ev(2, b"a", 1), ev(1, b"a", 2)])
    add("two-equal", [ev(1, b"a", 1), ev(1, b"a", 2)])
    add("two-equal-key-order", [ev(1, b"b", 1), ev(1, b"a", 2)])
    for n in (15, 16, 17, 33, 100, 1000, 5000):
        add(f"one-tie-group-{n}", tagged([ev(7, b"same-key")] * n))
    add("tie-groups-interleaved", tagged([ev(i % 3, b"k%d" % (i % 2)) for i in range(3000)][::-1]))
    add("ties-long-key", tagged([ev(1, b"x" * 40 + b"%d" % (i % 4)) for i in range(2000)]))
    keys = list(PREFIX_KEYS)
    add("prefix-keys-same-ts", tagged([ev(0, k) for k in keys * 3]))
    add("prefix-keys-reversed", tagged([ev(0, k) for k in sorted(keys * 2, reverse=True)]))
    add("prefix-keys-shuffled", tagged([ev(rng.below(3), keys[rng.below(len(keys))]) for _ in range(4000)]))
    add("high-bytes", tagged([ev(1, bytes([b, c])) for b in (0x00, 0x01, 0x7f, 0x80, 0xc3, 0xfe, 0xff)
                              for c in (0x00, 0x80, 0xff)][::-1]))
    add("extreme-ts", tagged([ev(t, b"k") for t in EXTREME_TS[::-1] * 2]))
    add("extreme-ts-shuffled", tagged([ev(EXTREME_TS[rng.below(len(EXTREME_TS))], b"k%d" % rng.below(3))
                                       for _ in range(3000)]))
    add("negative-ts", tagged([ev(-rng.below(1 << 40), b"n") for _ in range(2000)]))
    add("min-and-max-only", tagged([ev(I64_MIN if i % 2 else I64_MAX, b"m") for i in range(100)]))
    add("sorted", tagged([ev(i // 2, b"k%03d" % (i % 7)) for i in range(2000)]))
    add("sorted-desc", tagged([ev(2000 - i // 2, b"k%03d" % (7 - i % 7)) for i in range(2000)]))
    add("organ-pipe", tagged([ev(min(i, 3000 - i), b"p") for i in range(3000)]))
    add("sawtooth", tagged([ev(i % 37, b"s%d" % (i % 5)) for i in range(3000)]))
    add("identical-events", [ev(3, b"dup", 1.0)] * 500 + [ev(2, b"dup", 1.0)] * 500)
    add("near-identical", [ev(3, b"k", v, c, f) for v in (0.0, -0.0, 1.0) for c in (b"a", b"b") for f in (0, 1)] * 20)
    add("special-values", tagged([ev(1, b"v")] * 4) + [(1, b"v", b"c", NAN, 0), (1, b"v", b"c", NEG_ZERO, 0),
                                                       (0, b"v", b"c", ZERO, 0), (1, b"u", b"c", NAN, 7)])
    add("empty-strings", tagged([ev(1, b""), ev(1, b"a"), ev(0, b"", cat=b""), ev(1, b"", cat=b"")] * 30))
    add("one-key-many-ts", tagged([ev(rng.below(1 << 30), b"only") for _ in range(3000)]))
    add("many-keys-one-ts", tagged([ev(42, make_key(["short", "medium", "long", "utf8"][i % 4], rng.below(500)))
                                    for i in range(3000)]))
    add("big-category-and-flags", tagged([ev(rng.below(4), b"k", cat=b"c" * rng.below(60),
                                             flags=rng.below(1 << 32)) for _ in range(500)]))

    # event_before on crafted pairs
    pairs = []
    for a in EXTREME_TS:
        for b in EXTREME_TS:
            pairs += [ev(a, b"k"), ev(b, b"k")]
    for a in PREFIX_KEYS:
        for b in PREFIX_KEYS:
            pairs += [ev(5, a), ev(5, b)]
    pairs += [ev(1, b"b", 0), ev(2, b"a", 0), ev(1, b"a", 0), ev(1, b"a", 9), ev(1, b"a", 9, b"z", 3),
              ev(1, b"a", 0), ev(I64_MIN, b"\xff"), ev(I64_MIN, b"")]
    add("cmp-pairs", pairs, "C")
    return cases


# --- fuzz ------------------------------------------------------------------------------------

ALPHABET = b"ab\x00\xff\x80Z9-"


def _fuzz_events(rng: SplitMix64, n: int):
    ts_mode = rng.below(4)
    key_pool = [bytes(rng.choice(ALPHABET) for _ in range(rng.below(12))) for _ in range(1 + rng.below(8))]
    key_pool += [b"q" * (20 + rng.below(10)) + bytes([rng.choice(ALPHABET)]) for _ in range(rng.below(3))]
    out = []
    for _ in range(n):
        if ts_mode == 0:
            ts = rng.below(5)
        elif ts_mode == 1:
            ts = rng.below(1 << 20) - (1 << 19)
        elif ts_mode == 2:
            ts = EXTREME_TS[rng.below(len(EXTREME_TS))]
        else:
            ts = (rng.next() & ((1 << 64) - 1)) - (1 << 63)
        key = key_pool[rng.below(len(key_pool))]
        cat = rng.choice([b"cpu", b"", b"mem", b"x" * 30])
        out.append((ts, key, cat, rng.next(), rng.below(1 << 32)))
    return out


def fuzz_cases(rng: SplitMix64, count: int):
    cases = []
    for c in range(count):
        n = rng.below(400)
        cases.append((f"fuzz-{c:03d}", "S", _fuzz_events(rng, n)))
    for c in range(40):
        events = _fuzz_events(rng, 2 * (1 + rng.below(60)))
        cases.append((f"fuzz-cmp-{c:02d}", "C", events))
    return cases


# --- generated distributions -----------------------------------------------------------------

KEY_STYLES = ["short", "medium", "long", "utf8"]


def _stream(rng: SplitMix64, n: int, keys: int, step: int):
    styles = [KEY_STYLES[rng.below(4)] for _ in range(keys)]
    now = 1_700_000_000_000_000
    out = []
    for _ in range(n):
        now += rng.below(2 * step + 1)
        k = min(int((rng.uniform() ** 1.4) * keys), keys - 1)
        out.append([now, make_key(styles[k], k), [b"cpu", b"mem", b"latency_p99"][rng.below(3)],
                    rng.next(), rng.below(1 << 12)])
    return out


def _shuffle(rng: SplitMix64, items):
    items = list(items)
    for i in range(len(items) - 1, 0, -1):
        j = rng.below(i + 1)
        items[i], items[j] = items[j], items[i]
    return items


def distribution(kind: str, n: int, seed: int):
    rng = SplitMix64(seed)
    if kind == "shuffled":
        events = _shuffle(rng, _stream(rng, n, max(1, n // 20), 3))
    elif kind == "jittered":
        events = _stream(rng, n, max(1, n // 50), 4)
        for e in events:
            if rng.below(3) == 0:
                e[0] += rng.below(400_001) - 200_000
    elif kind == "reversed":
        events = _stream(rng, n, 300, 2)[::-1]
    elif kind == "sorted":
        events = sorted(_stream(rng, n, 300, 2), key=lambda e: (e[0], e[1]))
    elif kind == "few-timestamps":
        events = _stream(rng, n, 2000, 2)
        for e in events:
            e[0] = rng.below(16)
    elif kind == "one-timestamp":
        events = _stream(rng, n, 5000, 0)
    elif kind == "one-key":
        events = _shuffle(rng, _stream(rng, n, 1, 1))
    elif kind == "long-prefix-keys":
        events = _stream(rng, n, 1, 1)
        for e in events:
            e[0] = rng.below(8)
            e[1] = b"us-east-1/cluster-07/host-00042/agent/" + b"%06d" % rng.below(3000)
    else:
        raise ValueError(kind)
    return [tuple(e) for e in events]


GENERATED = [("shuffled", 1000), ("jittered", 1000), ("shuffled", 20000), ("jittered", 30000),
             ("reversed", 20000), ("sorted", 20000), ("few-timestamps", 40000), ("one-timestamp", 20000),
             ("one-key", 20000), ("long-prefix-keys", 30000), ("shuffled", 150000), ("jittered", 200000)]


def generated_cases(seed: int, subset: str):
    specs = GENERATED[:2] if subset == "small" else GENERATED
    return [(f"gen-{kind}-{n}", "S", distribution(kind, n, seed + i)) for i, (kind, n) in enumerate(specs)]


def variant_cases(seed: int):
    """Same-size inputs that differ only in order or in one event, repeated."""
    rng = SplitMix64(seed ^ 0xA11CE)
    base = tagged(distribution("few-timestamps", 5000, seed + 500))
    permuted = _shuffle(rng, base)
    changed = list(base)
    i = 2500
    ts, key, cat, v, flags = changed[i]
    changed[i] = (ts + 1, key, cat, v, flags)
    rekeyed = list(base)
    ts, key, cat, v, flags = rekeyed[i]
    rekeyed[i] = (ts, key + b"\x00", cat, v, flags)
    presorted = reference_order.sort_events(base)
    return [("var-a", "S", base), ("var-b", "S", permuted), ("var-c", "S", changed), ("var-d", "S", rekeyed),
            ("var-sorted-again", "S", presorted)]


def _mutations(base):
    """Same-size variants of base whose first and last events are unchanged."""
    mid = len(base) // 2
    def at(i, **change):
        out = list(base)
        ts, key, cat, value, flags = out[i]
        f = {"ts": ts, "key": key, "cat": cat, "value": value, "flags": flags, **change}
        out[i] = (f["ts"], f["key"], f["cat"], f["value"], f["flags"])
        return out
    swapped = list(base)
    swapped[mid - 1], swapped[mid + 1] = swapped[mid + 1], swapped[mid - 1]
    return [("ts", at(mid, ts=base[mid][0] + 1)), ("key", at(mid, key=base[mid][1] + b"\x00")),
            ("swap", swapped), ("value", at(mid, value=base[mid][3] ^ 1)),
            ("ts-back", at(mid - 2, ts=base[mid - 2][0] - 3))]


def in_place_cases(seed: int):
    """Calls on one caller-owned vector rewritten in place between calls (same object, same
    size, same first and last event), interleaved with calls on other inputs."""
    out = []
    for label, n, kind in (("small", 24, "few-timestamps"), ("mid", 3000, "few-timestamps"),
                           ("keys", 2000, "one-timestamp")):
        base = tagged(distribution(kind, n, seed + 900 + n))
        other = tagged(distribution("shuffled", n // 2 + 3, seed + 901 + n))
        out.append((f"inplace-{label}-base", "R", base))
        for name, events in _mutations(base):
            out.append((f"inplace-{label}-{name}", "R", events))
            out.append((f"inplace-{label}-base", "R", base))
        out.append((f"inplace-{label}-fresh", "S", base))
        out.append((f"inplace-{label}-other", "R", other))
        out.append((f"inplace-{label}-base", "R", base))
        out.append((f"inplace-{label}-reversed", "R", base[::-1]))
        out.append((f"inplace-{label}-sorted", "R", reference_order.sort_events(base)))
        out.append((f"inplace-{label}-other-fresh", "S", other))
        out.append((f"inplace-{label}-base", "R", base))
    return out


def build_schedule(seed: int, subset: str):
    rng = SplitMix64(seed)
    edges = edge_cases(rng)
    fuzz = fuzz_cases(rng, 300 if subset == "full" else 120)
    generated = generated_cases(seed, subset)
    variants = variant_cases(seed)
    a, b, c, d, again = variants
    in_place = in_place_cases(seed)
    schedule = edges + fuzz + generated + variants + [a, b, a, c, d, a, again] + in_place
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
    sources = [Path(__file__), HERE / "reference_order.py", PRIVATE / "gen" / "eventgen.py"]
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
            fe.write(reference_order.canonical(op, events))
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

    probe = ctx.work_dir / f"t07_probe_{ctx.mode}"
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

    out_file = ctx.work_dir / f"t07_probe_{ctx.mode}_out.txt"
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
