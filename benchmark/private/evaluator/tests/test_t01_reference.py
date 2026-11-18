"""The T01 reference parser follows docs/FORMAT.md (spot checks of the spec)."""

import importlib.util
import struct
from pathlib import Path

import pytest

TASK = Path(__file__).resolve().parents[2] / "tasks" / "T01"
spec = importlib.util.spec_from_file_location("reference_parser", TASK / "reference_parser.py")
ref = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ref)


def bits(x):
    return struct.unpack("<Q", struct.pack("<d", x))[0]


def test_basic_and_header():
    assert ref.parse(b"") == []
    assert ref.parse(ref.HEADER + b"\r\n1,k,c,2.5,3\r\n") == [(1, b"k", b"c", 2.5, 3)]
    with pytest.raises(ref.RefParseError) as e:
        ref.parse(b"1,k,c,1,0\n" + ref.HEADER + b"\n")
    assert e.value.line == 2


@pytest.mark.parametrize("text,line", [
    (b"1,k,c,1\n", 1), (b"1,k,c,1,0,\n", 1), (b"# x\n\n+1,k,c,1,0\n", 3), (b"1,k,c,inf,0", 1),
    (b"1,k,c,1e309,0", 1), (b"1,k,c,1,4294967296", 1), (b"9223372036854775808,k,c,1,0", 1),
    (b"1,,c,1,0", 1), (b"1,k,c,1,0\r\r\n", 1), (b"1,k,c,1_0,0", 1),
])
def test_errors(text, line):
    with pytest.raises(ref.RefParseError) as e:
        ref.parse(text)
    assert e.value.line == line


def test_values():
    def value(t):
        return ref.parse(b"1,k,c," + t + b",0")[0][3]
    assert value(b"5.") == 5.0 and value(b".5") == 0.5
    assert bits(value(b"-1e-400")) == bits(-0.0)
    assert value(b"4.9e-324") == 5e-324
    assert value(b"1.7976931348623157e308") == 1.7976931348623157e308


def test_canonical_format():
    assert ref.canonical(b"1,k,c,1,0\nx\n") == "ERR 2\n"
    assert ref.canonical(b"-5,ab,c,0.5,7\n") == "OK 1\n-5\t6162\t63\t3fe0000000000000\t7\n"
