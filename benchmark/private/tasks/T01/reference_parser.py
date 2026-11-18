"""Independent reference for the event CSV grammar (docs/FORMAT.md).

Written directly from the documented grammar; shares no code with the C++
library. Works on bytes.
"""

from __future__ import annotations

import math
import re
import struct

HEADER = b"timestamp,key,category,value,flags"
TIMESTAMP_RE = re.compile(rb"-?[0-9]+\Z")
FLAGS_RE = re.compile(rb"[0-9]+\Z")
VALUE_RE = re.compile(rb"-?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")
INT64_MIN, INT64_MAX = -(1 << 63), (1 << 63) - 1
UINT32_MAX = (1 << 32) - 1


class RefParseError(Exception):
    def __init__(self, line: int) -> None:
        super().__init__(f"line {line}")
        self.line = line


def _record(line: bytes, line_no: int):
    fields = line.split(b",")
    if len(fields) != 5:
        raise RefParseError(line_no)
    ts_text, key, category, value_text, flags_text = fields
    if not TIMESTAMP_RE.match(ts_text):
        raise RefParseError(line_no)
    ts = int(ts_text)
    if not INT64_MIN <= ts <= INT64_MAX:
        raise RefParseError(line_no)
    if not key or not category:
        raise RefParseError(line_no)
    if not VALUE_RE.match(value_text):
        raise RefParseError(line_no)
    value = float(value_text.decode("ascii"))
    if math.isinf(value):
        raise RefParseError(line_no)
    if not FLAGS_RE.match(flags_text):
        raise RefParseError(line_no)
    flags = int(flags_text)
    if flags > UINT32_MAX:
        raise RefParseError(line_no)
    return ts, key, category, value, flags


def parse(text: bytes):
    """Returns a list of (timestamp, key, category, value, flags); raises RefParseError."""
    lines = text.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    events = []
    first_record = True
    for number, line in enumerate(lines, start=1):
        if line.endswith(b"\r"):
            line = line[:-1]
        if not line or line.startswith(b"#"):
            continue
        if first_record:
            first_record = False
            if line == HEADER:
                continue
        events.append(_record(line, number))
    return events


def canonical(text: bytes) -> str:
    """Canonical result text, identical to what the probe prints for one case."""
    try:
        events = parse(text)
    except RefParseError as e:
        return f"ERR {e.line}\n"
    out = [f"OK {len(events)}\n"]
    for ts, key, category, value, flags in events:
        bits = struct.unpack("<Q", struct.pack("<d", value))[0]
        out.append(f"{ts}\t{key.hex()}\t{category.hex()}\t{bits:016x}\t{flags}\n")
    return "".join(out)
