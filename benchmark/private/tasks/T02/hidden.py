"""Hidden tests for T02 (read_snapshot).

Cases are generated programmatically from HIDDEN_SEED (workloads.json). The
expected result of every case comes from reference_snapshot.py, an
independent decoder of the documented layout, never from the library. Cases
run through probe.cpp, which is compiled against the candidate library,
writes each case to a file (most cases reuse one file name, and some pairs
have equal length and differ in one byte), and reads it back with
read_snapshot. The schedule repeats and permutes cases to catch caching and
hard-coded answers. The result includes the exact error message, since the
statement requires damaged files to be reported as before.

In the full run the probe links the trusted allocation tracker and fails a
case if (a) its peak heap use exceeds 64 MiB + 16 x the file size (the base
needs at most about 11 x; a reader that trusts a damaged record count and
reserves for it goes far above), or (b) more than 64 KiB of heap stays
allocated after the call returns and its result is destroyed (the project
keeps no state between calls).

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

import reference_snapshot as ref  # noqa: E402
from gen.eventgen import SplitMix64, snapshot_bytes  # noqa: E402

MAIN = "case.sbsnap"
INT64_MIN, INT64_MAX = -(1 << 63), (1 << 63) - 1


def bits(x: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", x))[0]


SPECIAL_BITS = [
    0x0000000000000000, 0x8000000000000000,  # +0, -0
    0x7FF8000000000000, 0xFFF8000000000000,  # quiet NaN, negative quiet NaN
    0x7FF0000000000001, 0x7FF4DEADBEEF0001,  # signalling NaNs with payloads
    0xFFFFFFFFFFFFFFFF, 0x7FF0000000000000, 0xFFF0000000000000,  # NaN, +inf, -inf
    0x0000000000000001, 0x800FFFFFFFFFFFFF, 0x7FEFFFFFFFFFFFFF,  # subnormals, max
    bits(1.5), bits(-2.25), bits(0.1),
]

BASE3 = [
    (1, b"host-1", b"cpu", bits(1.5), 7),
    (-5, b"", b"mem", 0x8000000000000000, 0),
    (INT64_MAX, b"k" * 20, b"", 0x7FF4DEADBEEF0001, 0xFFFFFFFF),
]


def _file(name, data, path=MAIN):
    return (name, "file", path, data)


def edge_cases():
    cases = []
    good = ref.encode(BASE3)
    # Truncation at every byte offset, including inside the magic and the header.
    for n in range(len(good)):
        cases.append(_file(f"edge-prefix-{n:03d}", good[:n]))
    cases.append(_file("edge-complete", good))
    for i, extra in enumerate([b"\x00", b"x" * 7, b"\x00" * 24, ref.encode(BASE3[:1])[20:], b"z" * 70000]):
        cases.append(_file(f"edge-trailing-{i}", good + extra))
    # Damaged counts.
    for i, count in enumerate([0, 1, 2, 4, 5, 1000, 20_000_000, 3_000_000_000, 1 << 32, 1 << 63,
                               (1 << 64) - 1, 0x7F00000000000002]):
        cases.append(_file(f"edge-count-{i:02d}", ref.encode(BASE3, count=count)))
    cases.append(_file("edge-count-huge-empty", ref.encode([], count=(1 << 40))))
    # Magic and version.
    for i in range(8):
        bad = bytearray(good)
        bad[i] ^= 0x20
        cases.append(_file(f"edge-magic-{i}", bytes(bad)))
        cases.append(_file(f"edge-magic-short-{i}", bytes(bad[:i + 1])))
    for i, magic in enumerate([b"SBSNAP02", b"sbsnap01", b"SBSNAP1\x00", b"\x00" * 8]):
        cases.append(_file(f"edge-magic-word-{i}", ref.encode(BASE3, magic=magic)))
    for i, version in enumerate([0, 2, 0x01000000, 0xFFFFFFFF, 0x101]):
        cases.append(_file(f"edge-version-{i}", ref.encode(BASE3, version=version)))
        cases.append(_file(f"edge-version-short-{i}", ref.encode(BASE3, version=version)[:10]))
    cases += [
        _file("edge-empty-file", b""),
        _file("edge-empty-snapshot", ref.encode([])),
        _file("edge-empty-snapshot-trailing", ref.encode([]) + b"\x01"),
        _file("edge-header-only-count-1", ref.encode([], count=1)),
        ("edge-missing", "missing", "missing.sbsnap", b""),
        ("edge-missing-dir", "missing", "nowhere/at all.sbsnap", b""),
        ("edge-directory", "dir", "folder.sbsnap", b""),
    ]
    # Strings: empty, embedded NUL and high bytes, the 15/16-byte boundary, the 65535 maximum,
    # lengths with the top bit set, and a length that runs past the end of the file.
    strings = [b"", b"\x00", b"a\x00b", b"\xff\xfe\x80", "датчик µ".encode(), b"x" * 15, b"x" * 16,
               b"y" * 255, b"y" * 256, b"z" * 32767, b"z" * 32768, b"w" * 65535]
    for i, s in enumerate(strings):
        cases.append(_file(f"edge-key-{i:02d}", ref.encode([(1, s, b"c", bits(1.0), 1), (2, b"k", b"c", 0, 0)])))
        cases.append(_file(f"edge-cat-{i:02d}", ref.encode([(1, b"k", s, bits(1.0), 1)])))
    long_keys = [(i, bytes([65 + i % 26]) * (65535 - i), b"c" * (i % 40), bits(i * 0.5), i) for i in range(24)]
    cases.append(_file("edge-many-max-keys", ref.encode(long_keys)))
    over = ref.encode([(1, b"k", b"c", 0, 0)])
    over = over[:28] + struct.pack("<H", 0xFFFF) + over[30:]
    cases.append(_file("edge-key-length-past-end", over))
    # Values, timestamps, flags.
    cases.append(_file("edge-values", ref.encode([(i, b"v", b"c", b, i) for i, b in enumerate(SPECIAL_BITS)])))
    cases.append(_file("edge-timestamps", ref.encode([(t, b"t", b"c", 0, 0) for t in
                                                       (INT64_MIN, INT64_MAX, -1, 0, 1, INT64_MIN + 1)])))
    cases.append(_file("edge-flags", ref.encode([(0, b"f", b"c", 0, f) for f in
                                                  (0, 1, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF)])))
    # Many minimal records: a reserve sized from the file must still be exact enough.
    cases.append(_file("edge-minimal-records", ref.encode([(i, b"", b"", 0, 0) for i in range(50_000)])))
    cases.append(_file("edge-minimal-records-short", ref.encode([(i, b"", b"", 0, 0) for i in range(50_000)])[:-1]))
    # Other file names (the reader must use the path it is given).
    cases.append(_file("edge-path-b", ref.encode(BASE3[:2]), "b.sbsnap"))
    cases.append(_file("edge-path-unicode", ref.encode(BASE3[1:]), "sub dir/снимок µ.sbsnap"))
    cases.append(_file("edge-path-no-suffix", ref.encode(BASE3[:1]), "snapshot"))
    return cases


def _random_string(rng: SplitMix64) -> bytes:
    roll = rng.below(10)
    if roll == 0:
        return b""
    if roll == 1:
        return bytes(rng.below(256) for _ in range(1 + rng.below(4)))
    if roll == 2:
        return bytes(97 + rng.below(26) for _ in range(rng.below(3000)))
    return bytes(97 + rng.below(26) for _ in range(1 + rng.below(40)))


def _random_records(rng: SplitMix64, n: int):
    out = []
    for _ in range(n):
        ts = rng.next() - (1 << 63) if rng.below(4) == 0 else rng.below(1 << 50)
        value = rng.choice(SPECIAL_BITS) if rng.below(5) == 0 else rng.next()
        flags = rng.next() & 0xFFFFFFFF if rng.below(3) == 0 else rng.below(16)
        out.append((ts, _random_string(rng), _random_string(rng), value, flags))
    return out


def fuzz_cases(seed: int, count: int):
    rng = SplitMix64(seed)
    cases = []
    for c in range(count):
        records = _random_records(rng, rng.below(30))
        data = bytearray(ref.encode(records))
        mutation = rng.below(8)
        if mutation == 0 and len(data) > 1:  # truncate anywhere
            data = data[:rng.below(len(data))]
        elif mutation == 1:  # trailing garbage
            data += bytes(rng.below(256) for _ in range(1 + rng.below(30)))
        elif mutation == 2:  # damaged count
            data[12:20] = struct.pack("<Q", rng.next() if rng.below(2) else len(records) + rng.below(3))
        elif mutation == 3 and len(data) > 21:  # one flipped bit anywhere after the header
            i = 20 + rng.below(len(data) - 20)
            data[i] ^= 1 << rng.below(8)
        cases.append(_file(f"fuzz-{c:03d}", bytes(data)))
    return cases


GENERATED_SPECS = {
    "gen-one": ({"events": 1, "keys": 1}, 1),
    "gen-small": ({"events": 1000, "keys": 50}, 2),
    "gen-utf8-long": ({"events": 30000, "keys": 3000, "key_styles": {"long": 2, "utf8": 1}}, 3),
    "gen-large": ({"events": 200000, "keys": 20000, "skew": 1.3}, 4),
    "gen-near-power-of-two": ({"events": 65537, "keys": 500}, 5),
}


def generated_cases(seed: int):
    cases = [_file(name, snapshot_bytes(spec, seed + offset)) for name, (spec, offset) in GENERATED_SPECS.items()]
    base = snapshot_bytes({"events": 3000, "keys": 40}, seed + 100)
    status, records = ref.read("file", MAIN, base)
    assert status == "OK"
    # Same file name and length, one byte different: a value bit, a key byte, and the count.
    value_at = len(base) - 12 - 24 * 0  # value of the last record starts 12 bytes before the end
    variant_value = bytearray(base)
    variant_value[value_at] ^= 0x01
    last_key = records[-1][1]
    key_at = len(base) - 4 - 8 - 2 - len(records[-1][2]) - len(last_key)
    variant_key = bytearray(base)
    variant_key[key_at] ^= 0x01
    variant_count = bytearray(base)
    variant_count[12] ^= 0x01  # count 2999 or 3001: trailing data or truncated
    pairs = [_file("pair-a", base), _file("pair-b", bytes(variant_value)), _file("pair-c", bytes(variant_key)),
             _file("pair-d", bytes(variant_count))]
    assert len({len(p[3]) for p in pairs}) == 1
    return cases, pairs


def build_schedule(seed: int, subset: str):
    edges = edge_cases()
    fuzz = fuzz_cases(seed, 300)
    generated, pairs = generated_cases(seed)
    if subset == "small":
        generated = generated[:2]
        edges = [c for c in edges if c[0] not in ("edge-many-max-keys", "edge-minimal-records",
                                                  "edge-minimal-records-short")]
    first_pass = edges + fuzz + generated + pairs
    a, b, c, d = pairs
    schedule = list(first_pass) + [a, b, a, c, d, a, b]
    rng = SplitMix64(seed ^ 0x5EED)
    pool = edges + fuzz
    for _ in range(60):
        schedule.append(pool[rng.below(len(pool))])
    named = []
    seen = {}
    for name, kind, path, data in schedule:
        seen[name] = seen.get(name, 0) + 1
        named.append((name if seen[name] == 1 else f"{name}#{seen[name]}", kind, path, data))
    return named


def _materialize(seed: int, subset: str, cache_dir: Path, tracked: bool):
    """Writes (or reuses) the bundle and the expected output for this schedule."""
    sources = [Path(__file__), HERE / "reference_snapshot.py", PRIVATE / "gen" / "eventgen.py"]
    digest = hashlib.sha256()
    for src in sources:
        digest.update(src.read_bytes())
    digest.update(f"{seed}:{subset}:{tracked}".encode())
    folder = cache_dir / f"T02-hidden-{digest.hexdigest()[:16]}"
    bundle, expected = folder / "bundle.bin", folder / "expected.txt"
    if bundle.exists() and expected.exists():
        return bundle, expected
    folder.mkdir(parents=True, exist_ok=True)
    tail = "PEAK ok\nRETAINED ok\n" if tracked else "PEAK n/a\nRETAINED n/a\n"
    with open(bundle.with_suffix(".tmp"), "wb") as fb, open(expected.with_suffix(".tmp"), "w") as fe:
        for name, kind, path, data in build_schedule(seed, subset):
            fb.write(f"{name}\n{kind} {path}\n{len(data)}\n".encode() + data + b"\n")
            fe.write(f"CASE {name}\n")
            fe.write(ref.canonical(kind, path, data))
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


def _matches(expected: str, got: str | None) -> bool:
    if got is None:
        return False
    if expected.startswith("ERR *\n"):  # any SnapshotError
        first, _, rest = got.partition("\n")
        return first.startswith("ERR ") and rest == expected[len("ERR *\n"):]
    return got == expected


def compare(expected_text: str, actual_text: str):
    expected = _split_blocks(expected_text)
    actual = _split_blocks(actual_text)
    failed, notes = [], []
    actual_map = dict(actual)
    if len(actual) != len(expected):
        notes.append(f"probe produced {len(actual)} case results, expected {len(expected)}")
    for name, body in expected:
        got = actual_map.get(name)
        if _matches(body, got):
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

    probe = ctx.work_dir / f"t02_probe_{ctx.mode}"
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

    files = ctx.work_dir / f"t02_files_{ctx.mode}"
    files.mkdir(parents=True, exist_ok=True)
    out_file = ctx.work_dir / f"t02_probe_{ctx.mode}_out.txt"
    res = ctx.run([*ctx.wrapper, str(probe), str(bundle), str(out_file)], cwd=files,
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
