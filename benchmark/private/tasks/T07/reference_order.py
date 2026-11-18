"""Independent reference for T07: event order and sort_events.

Written from the documented contract in include/streambench/event.hpp and
order.hpp: events are ordered by timestamp, then by key compared byte-wise
(unsigned bytes, a proper prefix sorts first), and sort_events is stable.
Python's sort is stable and compares bytes as unsigned, so this shares no
logic with the C++ library.

An event is a tuple (timestamp, key: bytes, category: bytes, value_bits, flags).
"""

from __future__ import annotations


def before(a, b) -> bool:
    return (a[0], a[1]) < (b[0], b[1])


def sort_events(events):
    return sorted(events, key=lambda e: (e[0], e[1]))


def event_line(e) -> str:
    ts, key, category, bits, flags = e
    return f"{ts}\t{key.hex()}\t{category.hex()}\t{bits:016x}\t{flags}\n"


def canonical(op: str, events) -> str:
    """Canonical result text, identical to what probe.cpp prints for one case."""
    if op in ("S", "R"):
        out = sort_events(events)
        return f"OK {len(out)}\n" + "".join(event_line(e) for e in out)
    if op == "C":
        bits = "".join("1" if before(events[i], events[i + 1]) else "0" for i in range(0, len(events) - 1, 2))
        return f"CMP {bits}\n"
    raise ValueError(op)
