"""Independent reference for read_snapshot (docs/FORMAT.md, snapshot.hpp).

Written from the documented layout and error rules; shares no code with the
C++ library. Works on bytes and never converts a value to a Python float, so
every bit pattern (NaN payloads, negative zero) passes through unchanged.

Error precedence follows the documented reading order: the file is read
front to back, the magic one byte at a time, and the first problem wins.
"""

from __future__ import annotations

import struct

MAGIC = b"SBSNAP01"
VERSION = 1


class _Truncated(Exception):
    pass


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def take(self, n: int) -> bytes:
        if self.pos + n > len(self.data):
            raise _Truncated()
        out = self.data[self.pos:self.pos + n]
        self.pos += n
        return out

    def unpack(self, fmt: str):
        return struct.unpack(fmt, self.take(struct.calcsize(fmt)))[0]


def read(kind: str, path: str, data: bytes):
    """Returns ("OK", [records]) or ("ERR", message); message "*" means any SnapshotError.

    A record is (timestamp, key bytes, category bytes, value bits, flags).
    """
    if kind == "missing":
        return "ERR", f"cannot open {path}"
    if kind == "dir":
        return "ERR", "*"
    r = _Reader(data)
    try:
        for expected in MAGIC:
            if r.take(1)[0] != expected:
                return "ERR", "not a streambench snapshot"
        if r.unpack("<I") != VERSION:
            return "ERR", "unsupported snapshot version"
        count = r.unpack("<Q")
        records = []
        for _ in range(count):  # a damaged count ends in _Truncated long before it is exhausted
            ts = r.unpack("<q")
            key = r.take(r.unpack("<H"))
            cat = r.take(r.unpack("<H"))
            bits = r.unpack("<Q")
            flags = r.unpack("<I")
            records.append((ts, key, cat, bits, flags))
    except _Truncated:
        return "ERR", "snapshot is truncated"
    if r.pos != len(data):
        return "ERR", "unexpected data after the last record"
    return "OK", records


def canonical(kind: str, path: str, data: bytes) -> str:
    """Result text for one case, identical to what probe.cpp prints before its PEAK/RETAINED lines."""
    status, payload = read(kind, path, data)
    if status == "ERR":
        return f"ERR {payload}\n"
    out = [f"OK {len(payload)}\n"]
    for ts, key, cat, bits, flags in payload:
        out.append(f"{ts}\t{key.hex()}\t{cat.hex()}\t{bits:016x}\t{flags}\n")
    return "".join(out)


def encode(records, count: int | None = None, version: int = VERSION, magic: bytes = MAGIC) -> bytes:
    """Snapshot bytes for records of (timestamp, key, category, value bits, flags)."""
    out = [magic, struct.pack("<I", version), struct.pack("<Q", len(records) if count is None else count)]
    for ts, key, cat, bits, flags in records:
        out.append(struct.pack("<qH", ts, len(key)) + key + struct.pack("<H", len(cat)) + cat
                   + struct.pack("<QI", bits, flags))
    return b"".join(out)
