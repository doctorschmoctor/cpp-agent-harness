"""Hidden tests for T01 (parse_events).

Cases are generated programmatically from HIDDEN_SEED (workloads.json). The
expected result of every case comes from reference_parser.py, an independent
implementation of the documented grammar, never from the library. Cases run
through probe.cpp, which is compiled against the candidate library and parses
each case from a view into a reused buffer that has extra record bytes after
the view. The schedule repeats and permutes cases (including same-length
inputs that differ in one byte) to catch caching and hard-coded answers.
In the full run the probe links the trusted allocation tracker and fails a
case if more than 64 KiB of heap stays allocated after the call returns and
its result is destroyed (the statement forbids keeping data between calls).

Modes: "full" (release build, full schedule, heap tracking), "sanitizer"
(ASan/UBSan/LSan build, small schedule), "memcheck" (release build without
the tracker, small schedule, run under ctx.wrapper = valgrind memcheck; any
memcheck error or definite/indirect leak fails).
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRIVATE = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(PRIVATE))

import reference_parser  # noqa: E402
from gen.eventgen import SplitMix64, csv_bytes  # noqa: E402

VALID = b"1,k,c,1,0"

TS_VARIANTS = [b"0", b"-0", b"007", b"9223372036854775807", b"-9223372036854775808",
               b"9223372036854775808", b"-9223372036854775809", b"0000000000000000000009223372036854775807",
               b"-0000000000000000000009223372036854775808", b"99999999999999999999999999", b"+1", b" 1",
               b"1 ", b"1.0", b"", b"-", b"--1", b"1e3", b"0x1", "١".encode(), b"\t1"]
KEY_VARIANTS = [b"k", b"", b" ", b"#k", b"k\r", b"\x00", b"a" * 22, b"a" * 23, b"a" * 1000,
                "ключ-µ".encode(), b'"quoted"', b"timestamp", b"\xff\xfe"]
VALUE_VARIANTS = [b"0", b"-0", b"-0.0", b"0.0", b"5.", b".5", b"-.5", b"-5.", b".", b"-.", b"", b"-",
                  b"1e3", b"1E3", b"1e+3", b"1e-3", b"1E-03", b"1e", b"1e+", b"e3", b".e3", b"5.e3",
                  b".5e-3", b"1.7976931348623157e308", b"1.7976931348623158e308", b"1.8e308",
                  b"-1.8e308", b"1e309", b"4.9e-324", b"2.4703282292062327e-324",
                  b"2.4703282292062328e-324", b"1e-400", b"-1e-400", b"0e999999",
                  b"1e-99999999999999999999", b"1e99999999999999999999", b"0." + b"0" * 400 + b"1",
                  b"1" + b"0" * 400, b"1" * 30, b"0.1", b"0.30000000000000004441",
                  b"9007199254740993", b"123456789012345678901234567890.5", b"inf", b"-inf",
                  b"nan", b"NaN", b"infinity", b"0x1p3", b"+1", b" 1", b"1 ", b"1_000", b"1.2.3",
                  "١".encode(), b"1e3.5", b"1d3", b"1f", b"00.5", b"-00", b"1e0003"]
FLAGS_VARIANTS = [b"0", b"4294967295", b"4294967296", b"00004294967295", b"-1", b"-0", b"", b"+1",
                  b"1 ", b"1.0", b"18446744073709551616", b"99999999999999999999999", b"7\r"]


def _line(ts=b"1", key=b"k", cat=b"c", value=b"1", flags=b"0") -> bytes:
    return b",".join([ts, key, cat, value, flags])


def edge_cases():
    cases = []
    add = lambda name, data: cases.append((name, data))  # noqa: E731
    for i, v in enumerate(TS_VARIANTS):
        add(f"edge-ts-{i:02d}", VALID + b"\n" + _line(ts=v) + b"\n")
    for i, v in enumerate(KEY_VARIANTS):
        add(f"edge-key-{i:02d}", VALID + b"\n" + _line(key=v) + b"\n")
        add(f"edge-cat-{i:02d}", VALID + b"\n" + _line(cat=v) + b"\n")
    for i, v in enumerate(VALUE_VARIANTS):
        add(f"edge-value-{i:02d}", VALID + b"\n" + _line(value=v) + b"\n")
        add(f"edge-value-last-{i:02d}", _line(value=v) + b"\r\n")
    for i, v in enumerate(FLAGS_VARIANTS):
        add(f"edge-flags-{i:02d}", VALID + b"\n" + _line(flags=v) + b"\n")
        add(f"edge-flags-eof-{i:02d}", VALID + b"\n" + _line(flags=v))
    header = reference_parser.HEADER
    structural = {
        "empty": b"",
        "lf": b"\n",
        "crlf": b"\r\n",
        "cr": b"\r",
        "blank-lines": b"\n\n\n",
        "header-only": header + b"\n",
        "header-only-crlf": header + b"\r\n",
        "header-no-eol": header,
        "header-twice": header + b"\n" + header + b"\n",
        "comment-then-header": b"# c\n" + header + b"\n" + VALID + b"\n",
        "blank-then-header": b"\r\n\n" + header + b"\n" + VALID,
        "header-after-record": VALID + b"\n" + header + b"\n",
        "header-trailing-space": header + b" \n" + VALID + b"\n",
        "header-upper": header.upper() + b"\n",
        "header-five-fields-prefix": b"timestamp,key,category,value,flag\n",
        "comment-only": b"#",
        "comment-cr": b"#\r",
        "indented-comment": b" #x\n",
        "commas-only": b",,,,\n",
        "four-fields": b"1,k,c,1\n",
        "six-fields": b"1,k,c,1,0,\n",
        "one-field": b"1\n",
        "no-final-newline": VALID + b"\n" + b"2,k,c,2,1",
        "final-cr": VALID + b"\r",
        "double-cr": VALID + b"\r\r\n",
        "cr-in-middle": b"1,k\rx,c,1,0\n",
        "nul-line": VALID + b"\n\x00\n",
        "empty-last-line": VALID + b"\n\n",
        "hash-in-first-field": b"#5,k,c,1,0\n2,k,c,1,0\n",
        "late-error": b"".join(_line(ts=b"%d" % i) + b"\n" for i in range(999)) + b"x\n",
        "late-error-eof": b"".join(_line(ts=b"%d" % i) + b"\r\n" for i in range(500)) + b"1,k,c",
        "long-key": _line(key=b"q" * 100_000) + b"\n",
        "many-errors": b"a\nb\nc\n",
        "error-then-comment": b"# x\n\n1,k,c,1\n# y\n",
    }
    for name, data in structural.items():
        add(f"edge-{name}", data)
    return cases


def _digits(rng: SplitMix64, n: int) -> bytes:
    return bytes(48 + rng.below(10) for _ in range(n))


def _random_value(rng: SplitMix64) -> bytes:
    sign = b"-" if rng.below(4) == 0 else b""
    form = rng.below(6)
    if form == 0:
        return sign + _digits(rng, 1 + rng.below(19))
    if form == 1:
        return sign + _digits(rng, rng.below(12)) + b"." + _digits(rng, 1 + rng.below(20))
    if form == 2:
        return sign + _digits(rng, 1 + rng.below(8)) + b"." + _digits(rng, rng.below(8))
    exp = rng.below(700) - 350
    mark = rng.choice([b"e", b"E"])
    esign = b"-" if exp < 0 else rng.choice([b"", b"+"])
    mantissa = _digits(rng, 1 + rng.below(17))
    if rng.below(2):
        mantissa = mantissa[:1] + b"." + mantissa[1:]
    return sign + mantissa + mark + esign + b"%d" % abs(exp)


def _random_line(rng: SplitMix64) -> bytes:
    roll = rng.below(100)
    if roll < 4:
        return b"# " + _digits(rng, rng.below(5))
    if roll < 7:
        return b""
    if roll < 9:
        return reference_parser.HEADER
    ts = (b"-" if rng.below(8) == 0 else b"") + _digits(rng, 1 + rng.below(19))
    key = bytes(rng.choice(b"abcxyz0189-_./ \t\x00\xc3\xa9#") for _ in range(1 + rng.below(30)))
    cat = rng.choice([b"cpu", b"mem", b"Disk", b"x" * 25])
    value = _random_value(rng)
    flags = b"%d" % rng.below(1 << 33)
    fields = [ts, key, cat, value, flags]
    if roll < 12:  # corrupt one field
        i = rng.below(5)
        fields[i] = rng.choice([b"", b"+1", b"1x", b"inf", b"1,2", b" "])
    return b",".join(fields)


def fuzz_cases(seed: int, count: int):
    rng = SplitMix64(seed)
    cases = []
    for c in range(count):
        n = 1 + rng.below(25)
        eol = b"\r\n" if rng.below(3) == 0 else b"\n"
        data = eol.join(_random_line(rng) for _ in range(n))
        if rng.below(2):
            data += eol
        cases.append((f"fuzz-{c:03d}", data))
    return cases


GENERATED_SPECS = {
    "gen-small-lf": ({"events": 1000, "keys": 50}, 1),
    "gen-crlf-comments": ({"events": 20000, "keys": 400, "crlf": True, "comment_rate": 0.01,
                           "blank_rate": 0.01, "header": False}, 2),
    "gen-large-mixed": ({"events": 150000, "keys": 5000}, 3),
    "gen-tiny-values": ({"events": 5000, "keys": 100,
                         "value_styles": {"tiny": 1, "repr": 1, "sci": 1}}, 4),
    "gen-no-final-newline": ({"events": 3000, "keys": 30, "final_newline": False}, 5),
    "gen-one-long-key": ({"events": 20000, "keys": 1, "key_styles": {"long": 1}}, 6),
}


def generated_cases(seed: int):
    cases = []
    for name, (spec, offset) in GENERATED_SPECS.items():
        cases.append((name, csv_bytes(spec, seed + offset)))
    base = csv_bytes({"events": 2000, "keys": 40}, seed + 100)
    lines = base.split(b"\n")
    i = 1500
    changed = bytearray(lines[i])
    pos = changed.index(b",")  # last digit of the timestamp
    changed[pos - 1] = ord("0") + (changed[pos - 1] - ord("0") + 1) % 10
    variant_value = b"\n".join(lines[:i] + [bytes(changed)] + lines[i + 1:])
    broken = bytearray(lines[i])
    broken[broken.index(b",")] = ord(";")
    variant_error = b"\n".join(lines[:i] + [bytes(broken)] + lines[i + 1:])
    assert len(variant_value) == len(base) == len(variant_error)
    return cases, [("pair-a", base), ("pair-b", variant_value), ("pair-c", variant_error)]


def build_schedule(seed: int, subset: str):
    edges = edge_cases()
    fuzz = fuzz_cases(seed, 400)
    generated, pairs = generated_cases(seed)
    if subset == "small":
        generated = generated[:1]
    first_pass = edges + fuzz + generated + pairs
    a, b, c = pairs
    schedule = list(first_pass) + [a, b, a, c, a, b]
    rng = SplitMix64(seed ^ 0x5EED)
    pool = edges + fuzz
    for _ in range(60):
        schedule.append(pool[rng.below(len(pool))])
    named = []
    seen = {}
    for name, data in schedule:
        seen[name] = seen.get(name, 0) + 1
        named.append((name if seen[name] == 1 else f"{name}#{seen[name]}", data))
    return named


def _materialize(seed: int, subset: str, cache_dir: Path, retained: str):
    """Writes (or reuses) the bundle and the expected output for this schedule."""
    sources = [Path(__file__), HERE / "reference_parser.py", PRIVATE / "gen" / "eventgen.py"]
    digest = hashlib.sha256()
    for src in sources:
        digest.update(src.read_bytes())
    digest.update(f"{seed}:{subset}:{retained}".encode())
    folder = cache_dir / f"T01-hidden-{digest.hexdigest()[:16]}"
    bundle, expected = folder / "bundle.bin", folder / "expected.txt"
    if bundle.exists() and expected.exists():
        return bundle, expected
    folder.mkdir(parents=True, exist_ok=True)
    schedule = build_schedule(seed, subset)
    with open(bundle.with_suffix(".tmp"), "wb") as fb, open(expected.with_suffix(".tmp"), "w") as fe:
        for name, data in schedule:
            fb.write(b"%s\n%d\n" % (name.encode(), len(data)) + data + b"\n")
            fe.write(f"CASE {name}\n")
            fe.write(reference_parser.canonical(data))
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

    probe = ctx.work_dir / f"t01_probe_{ctx.mode}"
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

    out_file = ctx.work_dir / f"t01_probe_{ctx.mode}_out.txt"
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
