"""Independent reference for streambench::sessionize (T10).

Written from the contract in include/streambench/session.hpp, not from the
library code: consecutive events of one key stay in one session while the
timestamp difference is <= gap; a session records the key, the first and
last timestamps, the event count, and the sum of its values in input order
(starting from 0.0); sessions are ordered by (start, key bytes). A negative
gap or input not sorted by timestamp raises.

Events are tuples (timestamp, key: bytes, category: bytes, value_bits, flags).
Python floats are IEEE doubles and `+=` rounds after every step, so totals are
bit-identical to a C++ left-to-right sum.
"""

from __future__ import annotations

import struct


class InvalidArgument(Exception):
    pass


def to_float(bits: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", bits))[0]


def to_bits(value: float) -> int:
    return struct.unpack("<Q", struct.pack("<d", value))[0]


def sessionize(events, gap: int):
    if gap < 0:
        raise InvalidArgument("gap")
    for i in range(1, len(events)):
        if events[i][0] < events[i - 1][0]:
            raise InvalidArgument("unsorted")
    current = {}
    sessions = []
    for ts, key, _cat, bits, _flags in events:
        s = current.get(key)
        if s is not None and ts - s[2] > gap:
            sessions.append(tuple(s))
            s = None
        if s is None:
            s = [key, ts, ts, 0, 0.0]
            current[key] = s
        s[2] = ts
        s[3] += 1
        s[4] += to_float(bits)
    sessions.extend(tuple(s) for s in current.values())
    sessions.sort(key=lambda s: (s[1], s[0]))
    return sessions


def canonical(events, gap: int) -> str:
    """The probe's output block for one case (without the CASE line)."""
    try:
        sessions = sessionize(events, gap)
    except InvalidArgument:
        return "ERR invalid_argument\nINPUT ok\n"
    out = [f"OK {len(sessions)}\n"]
    for key, start, end, count, total in sessions:
        out.append(f"x{key.hex()} {start} {end} {count} {to_bits(total):016x}\n")
    out.append("INPUT ok\n")
    return "".join(out)
