import hashlib

from gen import eventgen

# Regression pin for default output. Recorded with eventgen 1.1, whose T01 workloads were checked to be
# byte-identical to eventgen 1.0's; options left off must never change existing workloads.
SPEC = {"events": 3000, "keys": 50, "comment_rate": 0.01, "blank_rate": 0.01}
EXPECTED_DEFAULT = "8baa08c9306ae670f8c66d886bf35028cb1cbdb43093748ecc9fe30c04483f32"


def test_default_output_is_stable():
    digest = hashlib.sha256(eventgen.csv_bytes(SPEC, 11)).hexdigest()
    assert digest == EXPECTED_DEFAULT


def records(spec, seed):
    return [r for r in eventgen.generate_records(spec, seed) if r[0] not in ("#", "")]


def test_duplicates_jitter_shuffle():
    spec = {**SPEC, "duplicate_rate": 0.2, "duplicate_window": 30, "jitter_rate": 0.5, "jitter_span": 4000}
    plain = records(spec, 3)
    assert len(set(plain)) < len(plain)                      # exact repeats exist
    assert any(a[0] > b[0] for a, b in zip(plain, plain[1:]))  # jitter breaks timestamp order
    shuffled = records({**spec, "shuffle": True}, 3)
    assert sorted(shuffled) == sorted(plain) and shuffled != plain
    assert eventgen.csv_bytes({**spec, "shuffle": True}, 3) == eventgen.csv_bytes({**spec, "shuffle": True}, 3)
    lines = eventgen.csv_bytes({**spec, "shuffle": True}, 3).split(b"\n")
    plain_lines = eventgen.csv_bytes(spec, 3).split(b"\n")
    assert [i for i, x in enumerate(lines) if x.startswith(b"#") or not x] == \
           [i for i, x in enumerate(plain_lines) if x.startswith(b"#") or not x]  # comments/blanks stay put
