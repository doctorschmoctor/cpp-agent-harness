"""Evaluator-only event workload generator.

Deterministic: output depends only on the spec and the seed. Uses its own
SplitMix64 PRNG (not `random`), so results do not depend on the Python
version. Distributions differ deliberately from the public generator in
benchmark/cpp-project/tools/gen: several key shapes (including keys longer
than the small-string buffer and non-ASCII bytes), several value notations,
comment and blank lines, and optional CRLF line endings.
"""

from __future__ import annotations

import math
import struct

GENERATOR_VERSION = "eventgen 1.1"

MASK64 = (1 << 64) - 1


class SplitMix64:
    def __init__(self, seed: int) -> None:
        self.state = seed & MASK64

    def next(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & MASK64
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK64
        return z ^ (z >> 31)

    def uniform(self) -> float:
        return (self.next() >> 11) * (1.0 / (1 << 53))

    def below(self, n: int) -> int:
        return 0 if n <= 0 else self.next() % n

    def choice(self, items):
        return items[self.below(len(items))]

    def weighted(self, weights: dict):
        total = sum(weights.values())
        x = self.uniform() * total
        for name, w in weights.items():
            x -= w
            if x < 0:
                return name
        return next(reversed(weights))


REGIONS = ["us-east-1", "eu-central-1", "ap-southeast-2", "sa-east-1"]
CATEGORIES = [b"cpu", b"mem", b"disk", b"net", b"temp", b"load", b"latency_p99", b"queue.depth",
              b"Errors", b"gc pause"]


def make_key(style: str, index: int) -> bytes:
    if style == "short":
        return b"host-%05d" % index
    if style == "medium":
        return b"svc-%03d.node-%05d" % (index % 97, index)
    if style == "long":
        return ("%s/cluster-%02d/host-%05d/agent" % (REGIONS[index % 4], index % 23, index)).encode()
    if style == "utf8":
        return ("датчик-%04d µ" % index).encode("utf-8")
    raise ValueError(style)


def format_value(style: str, value: float, rng: SplitMix64) -> bytes:
    if style == "fixed":
        return b"%.*f" % (rng.below(7), value)
    if style == "sci":
        return b"%.*e" % (rng.below(9), value)
    if style == "int":
        return b"%d" % int(value)
    if style == "repr":
        return repr(value).encode()
    if style == "tiny":
        return b"%.*fe-%d" % (rng.below(4), value, 300 + rng.below(40))
    raise ValueError(style)


DEFAULT_SPEC = {
    "events": 1000,
    "keys": 500,
    "skew": 1.5,
    "key_styles": {"short": 5, "medium": 2, "long": 2, "utf8": 1},
    "value_styles": {"fixed": 4, "sci": 2, "int": 2, "repr": 2},
    "negative_rate": 0.1,
    "comment_rate": 0.0,
    "blank_rate": 0.0,
    "header": True,
    "crlf": False,
    "final_newline": True,
    "start": 1_700_000_000_000_000,
    "step": 800,
    # Off by default; when off they make no RNG draws, so older workloads are unchanged.
    "duplicate_rate": 0.0,   # probability a record exactly repeats an earlier record
    "duplicate_window": 0,   # 0: any earlier record; n > 0: one of the last n records
    "jitter_rate": 0.0,      # probability a record's timestamp is displaced
    "jitter_span": 0,        # displacement uniform in [-span, +span] microseconds
    "shuffle": False,        # emit records (not comments/blanks) in a seeded random order
}

SHUFFLE_SEED_XOR = 0x53485546464C45  # "SHUFFLE"


def generate_records(spec: dict, seed: int):
    """Yields (timestamp, key, category, value_text, value, flags) or ('#', text) / ('', b'').

    With `shuffle`, record items are permuted (Fisher-Yates with a separate
    SplitMix64 stream seeded with seed ^ SHUFFLE_SEED_XOR) while comment and
    blank items keep their positions.
    """
    s = dict(DEFAULT_SPEC)
    s.update(spec)
    items = _generate_items(s, seed)
    if not s["shuffle"]:
        yield from items
        return
    items = list(items)
    slots = [i for i, item in enumerate(items) if item[0] not in ("#", "")]
    records = [items[i] for i in slots]
    rng = SplitMix64(seed ^ SHUFFLE_SEED_XOR)
    for i in range(len(records) - 1, 0, -1):
        j = rng.below(i + 1)
        records[i], records[j] = records[j], records[i]
    for slot, record in zip(slots, records):
        items[slot] = record
    yield from items


def _generate_items(s: dict, seed: int):
    rng = SplitMix64(seed)
    history = [] if s["duplicate_rate"] > 0 else None
    key_style = [rng.weighted(s["key_styles"]) for _ in range(s["keys"])]
    level = [10.0 + rng.uniform() * 990.0 for _ in range(s["keys"])]
    now = s["start"]
    for _ in range(s["events"]):
        if s["comment_rate"] and rng.uniform() < s["comment_rate"]:
            yield ("#", b"# checkpoint, offset=%d" % rng.below(10**9))
            continue
        if s["blank_rate"] and rng.uniform() < s["blank_rate"]:
            yield ("", b"")
            continue
        if history and rng.uniform() < s["duplicate_rate"]:
            window = s["duplicate_window"]
            span = len(history) if window <= 0 else min(window, len(history))
            record = history[len(history) - 1 - rng.below(span)]
            history.append(record)
            yield record
            continue
        now += rng.below(2 * s["step"] + 1)
        k = min(int((rng.uniform() ** s["skew"]) * s["keys"]), s["keys"] - 1)
        value = level[k] * (0.5 + rng.uniform())
        if rng.uniform() < s["negative_rate"]:
            value = -value
        text = format_value(rng.weighted(s["value_styles"]), value, rng)
        category = CATEGORIES[(k * 3 + rng.below(2)) % len(CATEGORIES)]
        flags = rng.below(1 << 12) if rng.uniform() < 0.9 else rng.below(1 << 32)
        timestamp = now
        if s["jitter_rate"] > 0 and rng.uniform() < s["jitter_rate"]:
            timestamp += rng.below(2 * s["jitter_span"] + 1) - s["jitter_span"]
        record = (timestamp, make_key(key_style[k], k), category, text, float(text), flags)
        if history is not None:
            history.append(record)
        yield record


def csv_bytes(spec: dict, seed: int) -> bytes:
    s = dict(DEFAULT_SPEC)
    s.update(spec)
    eol = b"\r\n" if s["crlf"] else b"\n"
    lines = []
    if s["header"]:
        lines.append(b"timestamp,key,category,value,flags")
    for rec in generate_records(spec, seed):
        if rec[0] in ("#", ""):
            lines.append(rec[1])
        else:
            ts, key, cat, text, _value, flags = rec
            lines.append(b"%d,%s,%s,%s,%d" % (ts, key, cat, text, flags))
    data = eol.join(lines)
    if lines and s["final_newline"]:
        data += eol
    return data


def snapshot_bytes(spec: dict, seed: int) -> bytes:
    out = [b"SBSNAP01", struct.pack("<I", 1)]
    records = [r for r in generate_records(spec, seed) if r[0] not in ("#", "")]
    out.append(struct.pack("<Q", len(records)))
    for ts, key, cat, _text, value, flags in records:
        assert math.isfinite(value)
        out.append(struct.pack("<qH", ts, len(key)) + key + struct.pack("<H", len(cat)) + cat
                   + struct.pack("<dI", value, flags))
    return b"".join(out)


def generate(kind: str, spec: dict, seed: int) -> bytes:
    if kind == "csv":
        return csv_bytes(spec, seed)
    if kind == "sbsnap":
        return snapshot_bytes(spec, seed)
    raise ValueError(kind)
