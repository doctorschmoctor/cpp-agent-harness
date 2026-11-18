"""Independent reference for T08: dedup_events.

Written from the documented contract in include/streambench/dedup.hpp: an
event is removed when it is identical in every field to an earlier event;
the first occurrence is kept and input order is preserved; values compare by
bit pattern. Uses a Python set of whole field tuples, so it shares no logic
with the C++ library.

An event is a tuple (timestamp, key: bytes, category: bytes, value_bits, flags).
"""

from __future__ import annotations


def dedup(events):
    seen = set()
    out = []
    for e in events:
        if e not in seen:
            seen.add(e)
            out.append(e)
    return out


def event_line(e) -> str:
    ts, key, category, bits, flags = e
    return f"{ts}\t{key.hex()}\t{category.hex()}\t{bits:016x}\t{flags}\n"


def canonical(events) -> str:
    """Canonical result text, identical to what probe.cpp prints for one case."""
    out = dedup(events)
    return f"OK {len(out)}\n" + "".join(event_line(e) for e in out) + "INPUT ok\n"
