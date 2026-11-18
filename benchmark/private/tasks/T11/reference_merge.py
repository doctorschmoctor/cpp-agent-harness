"""Independent reference for streambench::merge_shards (T11).

Written from the contract in include/streambench/merge.hpp, not from the
library code: if any shard is not sorted by timestamp, raise; otherwise
return every event of every shard ordered by (timestamp, shard index,
position in the shard). Events are copied unchanged.

Events are tuples (timestamp, key: bytes, category: bytes, value_bits, flags).
"""

from __future__ import annotations


class InvalidArgument(Exception):
    pass


def merge(shards):
    for shard in shards:
        for i in range(1, len(shard)):
            if shard[i][0] < shard[i - 1][0]:
                raise InvalidArgument("unsorted shard")
    items = [(e[0], s, i, e) for s, shard in enumerate(shards) for i, e in enumerate(shard)]
    items.sort(key=lambda t: (t[0], t[1], t[2]))
    return [t[3] for t in items]


def event_line(e) -> str:
    ts, key, cat, bits, flags = e
    return f"{ts} x{key.hex()} x{cat.hex()} {bits:016x} {flags}\n"


def canonical(shards) -> str:
    """The probe's output block for one case (without the CASE line)."""
    try:
        merged = merge(shards)
    except InvalidArgument:
        return "ERR invalid_argument\nINPUT ok\n"
    return f"OK {len(merged)}\n" + "".join(event_line(e) for e in merged) + "INPUT ok\n"
