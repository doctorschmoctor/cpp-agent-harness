"""Independent reference for streambench::SlidingWindow and detect_anomalies (T06).

Written from the documented contracts in include/streambench/window.hpp and
include/streambench/detect.hpp, not from the library code:

- SlidingWindow(capacity) holds the most recent `capacity` values, oldest
  first; capacity 0 raises std::invalid_argument. median() sorts the values
  and returns the middle one, or (a + b) / 2.0 of the two middle ones when
  the size is even; an empty window raises std::logic_error.
- detect_anomalies: window 0 raises std::invalid_argument. Event i is
  flagged when its key already has `window` earlier values and
  |value - median| > tolerance; every event then enters its key's window.

Medians are reported with the sign of zero removed (m + 0.0): when a window
holds both 0.0 and -0.0, which of the equal values sorts into the middle is
not specified, so only the numeric value is compared. Values and flags
compare bit for bit.
"""

from __future__ import annotations

import struct


def bits(x: float) -> str:
    return struct.pack(">d", x).hex()


def median(values) -> float:
    s = sorted(values)
    m = len(s) // 2
    if len(s) % 2 == 1:
        return s[m]
    return (s[m - 1] + s[m]) / 2.0


def canon(x: float) -> str:
    return bits(x + 0.0)


def detect(events, window: int, tolerance: float):
    """events: list of (key bytes, value). Returns list of (index, value, median) or 'ERR'."""
    if window == 0:
        return "ERR"
    windows: dict[bytes, list[float]] = {}
    out = []
    for i, (key, value) in enumerate(events):
        held = windows.setdefault(key, [])
        if len(held) == window:
            m = median(held)
            if abs(value - m) > tolerance:
                out.append((i, value, m))
        held.append(value)
        if len(held) > window:
            held.pop(0)
    return out


def canonical_detect(events, window: int, tolerance: float) -> str:
    result = detect(events, window, tolerance)
    if result == "ERR":
        return "ERR invalid_argument\n"
    lines = [f"OK {len(result)}\n"]
    lines += [f"{i} {bits(v)} {canon(m)}\n" for i, v, m in result]
    return "".join(lines)


def canonical_script(capacity: int, ops) -> str:
    """ops: list of ("P", x) push, ("M",) median, ("S",) size/full/capacity, ("K", x) copy, push x to the copy."""
    if capacity == 0:
        return "ERR invalid_argument\n"
    held: list[float] = []
    lines = []

    def push(values, x):
        values.append(x)
        if len(values) > capacity:
            values.pop(0)

    for op in ops:
        if op[0] == "P":
            push(held, op[1])
        elif op[0] == "M":
            lines.append(f"M {canon(median(held))}\n" if held else "M ERR logic_error\n")
        elif op[0] == "S":
            lines.append(f"S {len(held)} {int(len(held) == capacity)} {capacity}\n")
        elif op[0] == "K":
            copy = list(held)
            push(copy, op[1])
            orig = canon(median(held)) if held else "ERR"
            lines.append(f"K {canon(median(copy))} {len(copy)} {orig} {len(held)}\n")
        else:
            raise ValueError(op)
    return "OK\n" + "".join(lines)
