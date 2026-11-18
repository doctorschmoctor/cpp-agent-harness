# streambench data formats

## Event CSV

Text in any 8-bit encoding. Lines are separated by `\n`; one trailing `\r`
on a line is removed, so CRLF files work. The last line may omit its newline.
Line numbers in errors are 1-based and count every physical line.

- Empty lines and lines whose first character is `#` are skipped.
- If the first line that is not skipped is exactly
  `timestamp,key,category,value,flags`, it is a header and is skipped. A header
  anywhere else is an ordinary record (and fails to parse).
- Every other line is a record of exactly five comma-separated fields. There
  is no quoting or escaping, and fields are not trimmed.

| Field | Syntax | Meaning |
|---|---|---|
| timestamp | `-?[0-9]+`, within the range of a signed 64-bit integer; leading zeros allowed | microseconds since the Unix epoch |
| key | one or more bytes, no comma | source identifier |
| category | one or more bytes, no comma | metric family |
| value | `-?D[.D][(e\|E)[+\|-]E]` where D is digits, either the integer or the fraction digits may be empty but not both, and E is one or more digits | parsed to the nearest double |
| flags | `[0-9]+`, at most 4294967295 | bit mask |

A value whose magnitude rounds to infinity is an error. A value smaller than
the smallest subnormal double rounds to zero with the sign of the input (so
`-1e-400` is `-0.0`). `inf`, `nan`, hexadecimal, a leading `+`, and spaces are
errors.

`parse_events` throws `ParseError` for the first malformed record; `line()`
gives its line number. Events are returned in input order.

## Snapshot (`.sbsnap`)

Binary, little-endian:

| Bytes | Content |
|---|---|
| 8 | magic `SBSNAP01` |
| 4 | version, `1` |
| 8 | record count |

followed by `count` records:

| Bytes | Content |
|---|---|
| 8 | timestamp (two's complement) |
| 2 | key length L |
| L | key bytes |
| 2 | category length M |
| M | category bytes |
| 8 | value (IEEE 754 binary64 bit pattern) |
| 4 | flags |

`read_snapshot` throws `SnapshotError` when the file cannot be opened, the
magic or version is wrong, the data ends early, or bytes follow the last
record. Strings in a snapshot may be empty.
