"""Independent reference for summarize_by_key, group_by_key and summarize
(include/streambench/group.hpp and stats.hpp).

Written from the documented semantics; shares no code with the C++ library.
Values are carried as IEEE 754 binary64 bit patterns. min and max are chosen
by index, so the selected input's exact bits (NaN payloads, signed zeros) are
reported without a round trip through Python floats. Sums use Python float
addition, which is binary64 addition; a NaN sum or mean is reported as "nan"
because NaN payloads and signs from arithmetic differ between CPUs.
"""

from __future__ import annotations

import struct


def to_float(bits: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", bits))[0]


def from_float(x: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", x))[0]


def _arith(x: float) -> str:
    return "nan" if x != x else f"{from_float(x):016x}"


def summary_line(values_bits) -> str:
    """count, sum, min, max, mean, as the probe prints them."""
    if not values_bits:
        return "0\t0000000000000000\t0000000000000000\t0000000000000000\t0000000000000000"
    floats = [to_float(b) for b in values_bits]
    total = 0.0
    lo = hi = 0
    for i, v in enumerate(floats):
        total += v
        if v < floats[lo]:  # std::min(lo, v) == (v < lo ? v : lo)
            lo = i
        if floats[hi] < v:  # std::max(hi, v) == (hi < v ? v : hi)
            hi = i
    mean = total / float(len(floats))
    return (f"{len(floats)}\t{_arith(total)}\t{values_bits[lo]:016x}\t{values_bits[hi]:016x}\t"
            f"{_arith(mean)}")


def event_line(event) -> str:
    ts, key, cat, bits, flags = event
    return f"{ts}\t{key.hex()}\t{cat.hex()}\t{bits:016x}\t{flags}"


def group(events):
    """Key -> events in input order; keys sorted byte-wise."""
    groups: dict[bytes, list] = {}
    for e in events:
        groups.setdefault(e[1], []).append(e)
    return sorted(groups.items())


def canonical(kind: str, events) -> str:
    """Result text for one case, identical to what probe.cpp prints before its RETAINED line."""
    if kind == "values":
        return "S " + summary_line([e[3] for e in events]) + "\n"
    groups = group(events)
    out = [f"G {len(groups)}\n"]
    for key, members in groups:
        out.append(f"{key.hex()}\t{summary_line([e[3] for e in members])}\n")
    if kind == "sum+groups":
        out.append(f"E {len(groups)}\n")
        for key, members in groups:
            out.append(f"{key.hex()}\t{len(members)}\n")
            out.extend(event_line(e) + "\n" for e in members)
    return "".join(out)
