"""Hidden tests for T10 (sessionize).

Cases are generated programmatically from HIDDEN_SEED (workloads.json). The
expected result of every case comes from reference_sessionize.py, an
independent implementation of the documented contract, never from the
library. Cases run through probe.cpp, which is compiled against the candidate
library. The probe reuses one input vector for every case, so cases of equal
size reach the library at the same address: the "mut-*" family repeats one
input after mutating it in place (one value, one key, or one timestamp in the
middle, or only the gap), and the schedule interleaves those mutations with
other inputs, to catch results cached by address, size, or a partial
fingerprint. The probe also fails a case whose input was modified. In the
full run the probe links the trusted allocation tracker and fails a case if
more than 64 KiB of heap stays allocated after the call returns and its
result is destroyed (library functions keep no state between calls).

Modes: "full" (release build, full schedule, heap tracking), "sanitizer"
(ASan/UBSan/LSan build, small schedule), "memcheck" (release build without
the tracker, small schedule, run under ctx.wrapper = valgrind memcheck).

Timestamps are chosen so that no difference between two timestamps of one
key overflows int64 (the base subtracts them).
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

import reference_sessionize as ref  # noqa: E402
from gen.eventgen import SplitMix64, generate_records  # noqa: E402

I64_MAX = (1 << 63) - 1
I64_MIN = -(1 << 63)


def bits(x: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", x))[0]


NAN = 0x7FF8000000000000
POS_INF = bits(float("inf"))
NEG_INF = bits(float("-inf"))
NEG_ZERO = bits(-0.0)


def ev(ts, key, value=1.0, cat=b"cpu", flags=0, raw=None):
    if isinstance(key, str):
        key = key.encode()
    return (ts, key, cat, raw if raw is not None else bits(value), flags)


# --- edge cases ---------------------------------------------------------------------------------

def edge_cases():
    cases = []
    add = lambda name, gap, events: cases.append((name, gap, list(events)))  # noqa: E731

    add("empty", 0, [])
    add("empty-big-gap", I64_MAX, [])
    add("empty-negative-gap", -1, [])
    add("one-event", 0, [ev(5, "a", 2.5)])
    add("one-negative-gap", -1, [ev(5, "a")])
    add("negative-gap-min", I64_MIN, [ev(5, "a"), ev(6, "a")])
    add("unsorted-first", 10, [ev(2, "a"), ev(1, "a"), ev(3, "a")])
    add("unsorted-last", 10, [ev(i, "k%d" % (i % 3)) for i in range(50)] + [ev(48, "k0")])
    add("unsorted-other-keys", 10, [ev(5, "a"), ev(5, "b"), ev(4, "c")])
    add("unsorted-and-negative-gap", -3, [ev(5, "a"), ev(4, "a")])
    add("unsorted-by-one-late", 0, [ev(i // 4, "k%d" % (i % 7)) for i in range(400)] + [ev(98, "k1")]
        + [ev(100, "k1")])

    # gap boundaries
    for gap in (0, 1, 7, 1000, 5_000_000):
        add(f"gap-{gap}-equal", gap, [ev(100, "a", 1), ev(100 + gap, "a", 2), ev(100 + 2 * gap, "a", 4)])
        add(f"gap-{gap}-plus-one", gap, [ev(100, "a", 1), ev(101 + gap, "a", 2), ev(102 + 2 * gap, "a", 4)])
        add(f"gap-{gap}-mixed", gap, [ev(0, "a", 1), ev(gap, "a", 2), ev(2 * gap + 1, "a", 4),
                                      ev(3 * gap + 1, "a", 8), ev(4 * gap + 3, "a", 16)])
    add("gap-zero-equal-ts", 0, [ev(3, "a"), ev(3, "a"), ev(3, "b"), ev(3, "a"), ev(4, "a"), ev(4, "b")])
    add("gap-max", I64_MAX, [ev(-(1 << 61), "a"), ev(0, "b"), ev((1 << 61), "a"), ev((1 << 61) + 5, "b")])
    add("gap-max-minus-one", I64_MAX - 1, [ev(0, "a"), ev(I64_MAX - 1, "a"), ev(I64_MAX, "b")])
    add("diff-is-gap-large", (1 << 62), [ev(-(1 << 61), "a"), ev((1 << 61), "a"), ev((1 << 61) + 1, "a")])
    add("diff-over-gap-large", (1 << 62) - 1, [ev(-(1 << 61), "a"), ev((1 << 61), "a")])
    add("near-max-timestamps", 2, [ev(I64_MAX - 6, "a"), ev(I64_MAX - 4, "a"), ev(I64_MAX - 1, "a"),
                                   ev(I64_MAX, "b"), ev(I64_MAX, "a")])
    add("near-min-timestamps", 1, [ev(I64_MIN, "a"), ev(I64_MIN, "b"), ev(I64_MIN + 1, "a"),
                                   ev(I64_MIN + 3, "a"), ev(I64_MIN + 3, "b")])
    add("crossing-zero", 3, [ev(-5, "a"), ev(-2, "a"), ev(0, "b"), ev(1, "a"), ev(5, "a"), ev(5, "b")])

    # sessions of one key that restart; interleaved keys
    add("reappears-after-gap", 10, [ev(0, "a", 1), ev(5, "b", 1), ev(30, "a", 2), ev(31, "b", 3),
                                    ev(35, "a", 4), ev(60, "a", 5), ev(60, "b", 6)])
    add("interleaved-abab", 2, [ev(t, "ab"[t % 2], t) for t in range(20)])
    add("interleaved-abab-gap1", 1, [ev(t, "ab"[t % 2], t) for t in range(20)])
    add("interleaved-three-gaps", 4,
        [ev(t, "xyz"[(t * 7) % 3], t * 0.5) for t in range(0, 60, 2)] + [ev(80, "x"), ev(83, "y"), ev(85, "z")])
    add("all-distinct-keys", 0, [ev(i // 3, "key-%04d" % i, i) for i in range(300)])
    add("one-key-many", 1, [ev(i + (i // 50) * 3, "solo", 0.25) for i in range(1000)])
    add("hot-and-cold", 10, [ev(i, "hot") if i % 13 else ev(i, "cold-%d" % (i // 13)) for i in range(500)]
        + [ev(1000, "cold-1"), ev(1000, "hot")])

    # ordering of sessions that start at the same timestamp
    keys = [b"b", b"a", b"", b"ab", b"a\x00", b"A", b"\x7f", b"\x80", b"\xff", b"\xc3\xa9", b"a" * 23,
            b"a" * 22 + b"b", b"aa", b"a\x00\x00", b"\x00"]
    add("same-start-key-order", 0, [ev(7, k, i) for i, k in enumerate(keys)])
    add("same-start-key-order-repeat", 1, [ev(t, k, i) for t in (7, 8, 20) for i, k in enumerate(keys)])
    add("high-bytes-vs-ascii", 5, [ev(1, b"\xe9t\xe9"), ev(1, b"zeta"), ev(1, b"Zeta"), ev(2, b"\xe9t\xe9"),
                                   ev(9, b"zeta"), ev(9, b"\x80"), ev(9, b"\x7f")])
    add("prefix-keys", 3, [ev(1, "host"), ev(1, "host-1"), ev(2, "host-10"), ev(2, "host"), ev(9, "host-1"),
                           ev(9, "host-10"), ev(13, "host")])
    add("long-keys", 50, [ev(i * 10, b"k" * 1000 + bytes([65 + i % 3])) for i in range(30)]
        + [ev(1000, b"k" * 1000 + b"A"), ev(1000, b"k" * 999)])
    add("empty-key", 2, [ev(0, ""), ev(1, "a"), ev(2, ""), ev(5, ""), ev(5, "a")])
    add("nul-keys", 1, [ev(0, b"\x00"), ev(0, b"\x00\x00"), ev(1, b"\x00"), ev(3, b"\x00\x00")])
    add("nul-keys-reverse", 1, [ev(4, b"a\x00\x00"), ev(4, b"a\x00"), ev(4, b"a"), ev(4, b"\x00"), ev(4, b""),
                                ev(4, b"b\x00"), ev(4, b"b")])

    # totals: left-to-right summation from 0.0, special values, other fields ignored
    add("order-sensitive-sum", 100, [ev(1, "a", 1e16), ev(2, "a", 1.0), ev(3, "a", -1e16), ev(4, "a", 1.0)])
    add("order-sensitive-sum-2", 100, [ev(1, "a", 1.0), ev(2, "a", 1e100), ev(3, "a", 1.0), ev(4, "a", -1e100),
                                       ev(5, "b", 0.1), ev(6, "b", 0.2), ev(7, "b", 0.3)])
    add("negative-zero-alone", 0, [ev(1, "a", raw=NEG_ZERO), ev(1, "b", raw=NEG_ZERO), ev(1, "b", raw=NEG_ZERO)])
    add("negative-zero-sessions", 1, [ev(1, "a", raw=NEG_ZERO), ev(5, "a", raw=NEG_ZERO), ev(6, "a", -1.0)])
    add("infinities", 10, [ev(1, "a", raw=POS_INF), ev(2, "a", 1.0), ev(3, "b", raw=POS_INF),
                           ev(4, "b", raw=NEG_INF), ev(5, "c", raw=NEG_INF)])
    add("nan", 10, [ev(1, "a", raw=NAN), ev(2, "a", 1.0), ev(30, "a", 2.0)])
    add("subnormal", 10, [ev(1, "a", 5e-324), ev(2, "a", 5e-324), ev(3, "a", -1e-320)])
    add("max-doubles", 10, [ev(1, "a", 1.7976931348623157e308), ev(2, "a", 1.7976931348623157e308),
                            ev(3, "a", -1.7976931348623157e308)])
    add("categories-flags-ignored", 5, [ev(1, "a", 1, b"cpu", 1), ev(2, "a", 2, b"mem", 2),
                                        ev(3, "a", 3, b"", 0xFFFFFFFF), ev(9, "a", 4, b"x" * 40, 7)])
    return cases


# --- fuzz ---------------------------------------------------------------------------------------

FUZZ_KEYS = [b"a", b"b", b"c", b"", b"ab", b"a\x00", b"\xff", b"\xc3\xa9", b"host-00001", b"k" * 30,
             b"k" * 29 + b"j", b"Z"]


def _value_bits(rng: SplitMix64) -> int:
    roll = rng.below(20)
    if roll == 0:
        return NEG_ZERO
    if roll == 1:
        return rng.choice([POS_INF, NEG_INF, NAN, bits(1e16), bits(-1e16), bits(5e-324)])
    if roll < 6:
        return bits(float(rng.below(200) - 100))
    return bits((rng.uniform() - 0.3) * 10 ** rng.below(12))


def fuzz_cases(seed: int, count: int):
    rng = SplitMix64(seed)
    cases = []
    for c in range(count):
        gap = rng.choice([0, 0, 1, 2, 5, 10, 100, 1 << 40, I64_MAX])
        keys = [rng.choice(FUZZ_KEYS) for _ in range(1 + rng.below(6))]
        n = rng.below(60)
        ts = rng.below(1 << 50) - (1 << 49)
        events = []
        for _ in range(n):
            step = rng.choice([0, 0, 1, gap, gap, gap + 1, rng.below(30)])
            ts += min(step, 1 << 50)
            events.append((ts, rng.choice(keys), rng.choice([b"cpu", b"mem", b""]), _value_bits(rng),
                           rng.below(1 << 32)))
        roll = rng.below(25)
        if roll == 0 and n >= 2:  # unsorted somewhere
            i = 1 + rng.below(n - 1)
            e = events[i]
            events[i] = (events[i - 1][0] - 1 - rng.below(3),) + e[1:]
        elif roll == 1:
            gap = -1 - rng.below(5)
        cases.append((f"fuzz-{c:03d}", gap, events))
    return cases


# --- generated (eventgen) -----------------------------------------------------------------------

def gen_events(spec: dict, seed: int):
    return [(ts, key, cat, bits(value), flags) for ts, key, cat, _text, value, flags in generate_records(spec, seed)]


GENERATED_SPECS = {
    # name: (eventgen spec, seed offset, gap)
    "gen-small": ({"events": 2000, "keys": 60, "skew": 1.3}, 1, 50_000),
    "gen-many-keys": ({"events": 30000, "keys": 4000, "skew": 1.1}, 2, 2_000_000),
    "gen-long-keys-tight-gap": ({"events": 20000, "keys": 300, "key_styles": {"long": 1}}, 3, 3_000),
    "gen-ties": ({"events": 20000, "keys": 200, "step": 2, "key_styles": {"short": 1, "utf8": 1}}, 4, 0),
    "gen-huge-gap": ({"events": 15000, "keys": 500, "skew": 2.0}, 5, I64_MAX),
    "gen-large-mixed": ({"events": 120000, "keys": 1500, "skew": 1.3,
                         "key_styles": {"short": 4, "medium": 3, "long": 2, "utf8": 1}}, 6, 4_000_000),
}


def generated_cases(seed: int, subset: str):
    cases = []
    for name, (spec, offset, gap) in GENERATED_SPECS.items():
        if subset == "small" and name != "gen-small":
            continue
        cases.append((name, gap, gen_events(spec, seed + offset)))
    return cases


def mutation_cases(seed: int, subset: str):
    """One input and same-size in-place mutations of it (the probe passes them at the same address)."""
    n = 3000 if subset == "full" else 400
    base = gen_events({"events": n, "keys": 40, "skew": 1.2, "step": 300}, seed + 100)
    gap = 20_000
    mid = n // 2
    value = list(base)
    e = value[mid]
    value[mid] = e[:3] + (bits(struct.unpack("<d", struct.pack("<Q", e[3]))[0] + 1000.0),) + e[4:]
    key = list(base)
    key[mid] = key[mid][:1] + (b"intruder",) + key[mid][2:]
    stamp = list(base)
    # move one middle event later without breaking the order (only timestamps change)
    j = next(i for i in range(mid, n - 1) if stamp[i + 1][0] > stamp[i][0] + 1)
    stamp[j] = (stamp[j][0] + 1,) + stamp[j][1:]
    late = list(base)
    late[mid] = (late[mid - 1][0] - 1,) + late[mid][1:]  # breaks the order in the middle only
    return [("mut-a", gap, base), ("mut-value", gap, value), ("mut-key", gap, key), ("mut-ts", gap, stamp),
            ("mut-gap", gap * 3, base), ("mut-unsorted", gap, late)]


def build_schedule(seed: int, subset: str):
    edges = edge_cases()
    fuzz = fuzz_cases(seed, 300 if subset == "full" else 60)
    generated = generated_cases(seed, subset)
    mut = mutation_cases(seed, subset)
    a, value, key, stamp, gap, unsorted = mut
    schedule = edges + fuzz + generated + mut
    schedule += [a, value, a, key, a, stamp, a, gap, a, unsorted, a, gap, value, a]
    rng = SplitMix64(seed ^ 0x5E55)
    pool = edges + fuzz
    for i in range(80 if subset == "full" else 20):
        schedule.append(pool[rng.below(len(pool))])
        if i % 10 == 0:
            schedule.append(mut[rng.below(len(mut))])
    named, seen = [], {}
    for name, g, events in schedule:
        seen[name] = seen.get(name, 0) + 1
        named.append((name if seen[name] == 1 else f"{name}#{seen[name]}", g, events))
    return named


def _hex(b: bytes) -> str:
    return "x" + b.hex()


def _materialize(seed: int, subset: str, cache_dir: Path, retained: str):
    sources = [Path(__file__), HERE / "reference_sessionize.py", PRIVATE / "gen" / "eventgen.py"]
    digest = hashlib.sha256()
    for src in sources:
        digest.update(src.read_bytes())
    digest.update(f"{seed}:{subset}:{retained}".encode())
    folder = cache_dir / f"T10-hidden-{digest.hexdigest()[:16]}"
    bundle, expected = folder / "bundle.txt", folder / "expected.txt"
    if bundle.exists() and expected.exists():
        return bundle, expected
    folder.mkdir(parents=True, exist_ok=True)
    with open(bundle.with_suffix(".tmp"), "w") as fb, open(expected.with_suffix(".tmp"), "w") as fe:
        for name, gap, events in build_schedule(seed, subset):
            fb.write(f"{name}\n{gap} {len(events)}\n")
            fb.write("".join(f"{ts} {_hex(k)} {_hex(c)} {v:016x} {f}\n" for ts, k, c, v, f in events))
            fe.write(f"CASE {name}\n")
            fe.write(ref.canonical(events, gap))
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

    probe = ctx.work_dir / f"t10_probe_{ctx.mode}"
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

    out_file = ctx.work_dir / f"t10_probe_{ctx.mode}_out.txt"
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
