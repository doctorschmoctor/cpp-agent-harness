"""Hidden tests for T11 (merge_shards).

Cases are generated programmatically from HIDDEN_SEED (workloads.json). The
expected result of every case comes from reference_merge.py, an independent
implementation of the documented contract (a stable sort by timestamp, then
shard index, then position), never from the library. Cases run through
probe.cpp, which is compiled against the candidate library. The probe reuses
one outer shard vector, so cases with the same shard count reach the library
at the same address: the "mut-*" family repeats one input after mutating it
in place (one value, key, or timestamp in a middle shard, or an order
violation in the middle), and the schedule interleaves those mutations with
other inputs, to catch results cached by address, size, or a partial
fingerprint. The probe also fails a case whose input was modified. In the
full run the probe links the trusted allocation tracker and fails a case if
more than 64 KiB of heap stays allocated after the call returns and its
result is destroyed.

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

import reference_merge as ref  # noqa: E402
from gen.eventgen import SplitMix64, generate_records  # noqa: E402

I64_MAX = (1 << 63) - 1
I64_MIN = -(1 << 63)


def bits(x: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", x))[0]


def ev(ts, tag, key=b"k", cat=b"cpu", raw=None):
    """`tag` makes events distinguishable (value and flags), so ordering and stability are observable."""
    if isinstance(key, str):
        key = key.encode()
    return (ts, key, cat, raw if raw is not None else bits(float(tag)), tag & 0xFFFFFFFF)


def tagged(shards_ts, key=b"k"):
    """Shards given as lists of timestamps; each event is tagged shard * 1000 + position."""
    return [[ev(ts, s * 1000 + i, key) for i, ts in enumerate(shard)] for s, shard in enumerate(shards_ts)]


# --- edge cases ---------------------------------------------------------------------------------

def edge_cases():
    cases = []
    add = lambda name, shards: cases.append((name, [list(s) for s in shards]))  # noqa: E731

    add("no-shards", [])
    add("one-empty", [[]])
    add("three-empty", [[], [], []])
    add("one-event", [[ev(5, 1)]])
    add("one-shard", tagged([[1, 2, 2, 3, 9, 9, 9, 12]]))
    add("one-shard-equal", tagged([[4] * 20]))
    add("all-equal-five-shards", tagged([[7] * 4, [7] * 3, [7] * 5, [7], [7] * 2]))
    add("ties-skip-empty", tagged([[1, 3, 3], [], [0, 3, 9], [], [3]]))
    add("ties-reverse-sizes", tagged([[5], [5, 5], [5, 5, 5], [5, 5, 5, 5]]))
    add("disjoint-ascending", tagged([[1, 2, 3], [4, 5, 6], [7, 8, 9]]))
    add("disjoint-descending", tagged([[7, 8, 9], [4, 5, 6], [1, 2, 3]]))
    add("interleaved", tagged([[0, 2, 4, 6, 8], [1, 3, 5, 7, 9]]))
    add("empty-first-and-last", tagged([[], [3, 4], [1, 4], []]))
    add("extremes", tagged([[I64_MIN, 0, I64_MAX], [I64_MIN, I64_MIN, -1, I64_MAX], [I64_MAX, I64_MAX]]))
    add("extremes-mixed-signs", tagged([[-(1 << 62), 1 << 62], [I64_MIN + 1, I64_MAX - 1], [0]]))
    add("negative", tagged([[-9, -5, -5, -1], [-7, -5, 0], [-10]]))
    add("many-single-shards", tagged([[i % 7] for i in range(200)]))
    add("many-shards-mostly-empty", tagged([[i] if i % 37 == 0 else [] for i in range(1000)]))
    add("one-big-many-tiny", tagged([list(range(0, 3000, 3))] + [[i * 97 % 3000] for i in range(60)]))
    add("identical-events", [[ev(1, 1), ev(2, 2)], [ev(1, 1), ev(2, 2)], [ev(1, 1)]])
    add("payloads", [[ev(1, 0, b"", b"", raw=bits(-0.0)), ev(2, 1, b"\x00", b"\x00\xff", raw=0x7FF4000000000001)],
                     [ev(1, 2, b"a" * 1000, b"c" * 40, raw=0xFFF8000000000000),
                      ev(2, 3, "датчик µ", b"x", raw=bits(float("inf")))]])
    add("long-keys", [[ev(t, s * 10 + t, b"k" * (16 + 13 * s)) for t in range(5)] for s in range(6)])

    # unsorted input anywhere is an error, and no partial result is returned
    add("unsorted-first-shard", tagged([[2, 1], [0, 5]]))
    add("unsorted-last-shard", tagged([[0, 5], [1, 2], [3, 9, 8]]))
    add("unsorted-middle-shard", tagged([[0, 5], [3, 4, 2, 6], [1]]))
    add("unsorted-last-position", tagged([[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 0]]))
    add("unsorted-first-le-last", tagged([[1, 3, 2], [0, 4]]))
    add("unsorted-late-shard", tagged([[0, 1]] + [[] for _ in range(50)] + [[100, 99, 101]]))
    add("unsorted-extremes", tagged([[I64_MAX, I64_MIN]]))
    add("unsorted-among-many", tagged([[i, i + 1] for i in range(100)] + [[5, 4]] + [[i] for i in range(100)]))
    add("unsorted-tail-of-longest", tagged([[1, 2], list(range(10, 60)) + [5]]))
    return cases


# --- fuzz ---------------------------------------------------------------------------------------

FUZZ_KEYS = [b"a", b"b", b"", b"\x00", b"host-00001", b"k" * 30, b"\xc3\xa9"]


def fuzz_cases(seed: int, count: int):
    rng = SplitMix64(seed)
    cases = []
    for c in range(count):
        k = rng.below(13)
        span = rng.choice([1, 3, 10, 1000, 1 << 62])
        shards = []
        tag = 0
        for s in range(k):
            n = rng.below(16)
            stamps = sorted(rng.below(span) - span // 2 for _ in range(n))
            if rng.below(15) == 0:
                stamps = [rng.choice([I64_MIN, I64_MAX])] * n
            shard = []
            for ts in stamps:
                tag += 1
                shard.append((ts, rng.choice(FUZZ_KEYS), rng.choice([b"cpu", b""]), bits(float(tag)), tag))
            shards.append(shard)
        if rng.below(12) == 0:
            long = [s for s in shards if len(s) >= 2 and s[0][0] != s[-1][0]]
            if long:
                shard = long[rng.below(len(long))]
                i = 1 + rng.below(len(shard) - 1)
                j = next((j for j in range(i, len(shard)) if shard[j][0] > shard[j - 1][0]), None)
                if j is not None:  # swap a strictly increasing adjacent pair
                    shard[j - 1], shard[j] = shard[j], shard[j - 1]
        cases.append((f"fuzz-{c:03d}", shards))
    return cases


# --- generated (eventgen) -----------------------------------------------------------------------

def gen_events(spec: dict, seed: int):
    return [(ts, key, cat, bits(value), flags) for ts, key, cat, _text, value, flags in generate_records(spec, seed)]


def split(events, count: int, how: str, seed: int):
    shards = [[] for _ in range(count)]
    rng = SplitMix64(seed)
    for i, e in enumerate(events):
        if how == "hash":
            s = int.from_bytes(hashlib.blake2b(e[1], digest_size=8).digest(), "little") % count
        elif how == "round":
            s = i % count
        elif how == "random":
            s = rng.below(count)
        else:  # contiguous blocks
            s = min(i * count // max(len(events), 1), count - 1)
        shards[s].append(e)
    return shards


GENERATED_SPECS = {
    # name: (eventgen spec, seed offset, shards, split)
    "gen-small-hash": ({"events": 3000, "keys": 60, "skew": 1.2}, 1, 16, "hash"),
    "gen-ties-round": ({"events": 20000, "keys": 300, "step": 1}, 2, 7, "round"),
    "gen-random-128": ({"events": 30000, "keys": 2000, "step": 20}, 3, 128, "random"),
    "gen-blocks-300": ({"events": 20000, "keys": 500}, 4, 300, "blocks"),
    "gen-one-shard": ({"events": 10000, "keys": 100}, 5, 1, "hash"),
    "gen-large-mixed": ({"events": 150000, "keys": 20000, "skew": 1.1, "step": 20,
                         "key_styles": {"short": 4, "medium": 3, "long": 2, "utf8": 1}}, 6, 160, "hash"),
}


def generated_cases(seed: int, subset: str):
    cases = []
    for name, (spec, offset, count, how) in GENERATED_SPECS.items():
        if subset == "small" and name != "gen-small-hash":
            continue
        cases.append((name, split(gen_events(spec, seed + offset), count, how, seed + offset)))
    return cases


def mutation_cases(seed: int, subset: str):
    """One input and same-shape in-place mutations of it (same outer address, same shard sizes)."""
    n = 6000 if subset == "full" else 600
    base = split(gen_events({"events": n, "keys": 300, "step": 30}, seed + 100), 64, "hash", seed + 100)
    mid = max(range(len(base)), key=lambda s: len(base[s]) if s >= 20 else -1)
    shard = base[mid]
    i = len(shard) // 2

    def variant(new_event):
        out = [list(s) for s in base]
        out[mid][i] = new_event(out[mid][i])
        return out

    value = variant(lambda e: e[:3] + (e[3] ^ 1,) + e[4:])
    key = variant(lambda e: (e[0], b"intruder") + e[2:])
    # a later timestamp that keeps the shard sorted but moves the event past other shards' events
    room = shard[i + 1][0] if i + 1 < len(shard) else shard[i][0] + 1000
    stamp = variant(lambda e: (max(e[0], room - 1),) + e[1:])
    if stamp == base:
        stamp = variant(lambda e: (e[0] - 1 if i == 0 or shard[i - 1][0] < e[0] else e[0],) + e[1:4] + (e[4] ^ 2,))
    unsorted = variant(lambda e: (shard[i - 1][0] - 1,) + e[1:])
    return [("mut-a", base), ("mut-value", value), ("mut-key", key), ("mut-ts", stamp), ("mut-unsorted", unsorted)]


def build_schedule(seed: int, subset: str):
    edges = edge_cases()
    fuzz = fuzz_cases(seed, 300 if subset == "full" else 60)
    generated = generated_cases(seed, subset)
    mut = mutation_cases(seed, subset)
    a, value, key, stamp, unsorted = mut
    schedule = edges + fuzz + generated + mut
    schedule += [a, value, a, key, a, stamp, a, unsorted, a, value, key, a]
    rng = SplitMix64(seed ^ 0x3E76)
    pool = edges + fuzz
    for i in range(80 if subset == "full" else 20):
        schedule.append(pool[rng.below(len(pool))])
        if i % 10 == 0:
            schedule.append(mut[rng.below(len(mut))])
    named, seen = [], {}
    for name, shards in schedule:
        seen[name] = seen.get(name, 0) + 1
        named.append((name if seen[name] == 1 else f"{name}#{seen[name]}", shards))
    return named


def _materialize(seed: int, subset: str, cache_dir: Path, retained: str):
    sources = [Path(__file__), HERE / "reference_merge.py", PRIVATE / "gen" / "eventgen.py"]
    digest = hashlib.sha256()
    for src in sources:
        digest.update(src.read_bytes())
    digest.update(f"{seed}:{subset}:{retained}".encode())
    folder = cache_dir / f"T11-hidden-{digest.hexdigest()[:16]}"
    bundle, expected = folder / "bundle.txt", folder / "expected.txt"
    if bundle.exists() and expected.exists():
        return bundle, expected
    folder.mkdir(parents=True, exist_ok=True)
    with open(bundle.with_suffix(".tmp"), "w") as fb, open(expected.with_suffix(".tmp"), "w") as fe:
        for name, shards in build_schedule(seed, subset):
            fb.write(f"{name}\n{len(shards)}\n")
            for shard in shards:
                fb.write(f"{len(shard)}\n")
                fb.write("".join(ref.event_line(e) for e in shard))
            fe.write(f"CASE {name}\n")
            fe.write(ref.canonical(shards))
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

    probe = ctx.work_dir / f"t11_probe_{ctx.mode}"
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

    out_file = ctx.work_dir / f"t11_probe_{ctx.mode}_out.txt"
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
