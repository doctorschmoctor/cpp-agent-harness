"""Independent reference for streambench::rolling_stats (T05).

Written from the documented contract in include/streambench/rolling.hpp, not
from the library code:

- window <= 0, or timestamps that ever decrease, raise std::invalid_argument
  (reported as ERR invalid_argument).
- For event i: count, min and max over events j <= i with the same key and
  events[i].timestamp - events[j].timestamp < window.
- Ties: among values that compare equal to the minimum (or maximum), such as
  0.0 and -0.0, the most recent one is reported.

Deliberately simple: one list of positions per key, scanned backwards from
the newest event, keeping a candidate only when it is strictly better. Cost
is the sum over events of the key's events in the window, so hidden cases
are sized to keep that sum small.
"""

from __future__ import annotations

import struct


def bits(x: float) -> str:
    return struct.pack(">d", x).hex()


def rolling(events, window: int):
    """events: list of (timestamp, key bytes, value float). Returns list of (count, min, max) or 'ERR'."""
    if window <= 0:
        return "ERR"
    for i in range(1, len(events)):
        if events[i][0] < events[i - 1][0]:
            return "ERR"
    positions: dict[bytes, list[int]] = {}
    out = []
    for i, (ts, key, value) in enumerate(events):
        mine = positions.setdefault(key, [])
        mine.append(i)
        count = 0
        lo = hi = value
        for j in reversed(mine):
            other_ts, _, other = events[j]
            if ts - other_ts >= window:
                break
            count += 1
            if other < lo:
                lo = other
            if other > hi:
                hi = other
        out.append((count, lo, hi))
    return out


def canonical(events, window: int) -> str:
    result = rolling(events, window)
    if result == "ERR":
        return "ERR invalid_argument\n"
    lines = [f"OK {len(result)}\n"]
    lines += [f"{count} {bits(lo)} {bits(hi)}\n" for count, lo, hi in result]
    return "".join(lines)
