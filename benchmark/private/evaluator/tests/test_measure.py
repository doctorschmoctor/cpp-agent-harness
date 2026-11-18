"""measure() and measure_memory() with fake driver programs."""

import json
import sys
from pathlib import Path

import evaluate
import pytest

FAKE = """#!{python}
import json, sys
from pathlib import Path
me = Path(sys.argv[0])
cfg = json.loads(Path(str(me) + ".json").read_text())
counter = Path(str(me) + ".count")
n = int(counter.read_text()) + 1 if counter.exists() else 1
counter.write_text(str(n))
if n in cfg.get("fail_calls", []):
    sys.exit(3)
if cfg.get("hog_mb"):
    b = bytearray(cfg["hog_mb"] << 20); b[::4096] = b"x" * len(b[::4096])
reps = int(sys.argv[sys.argv.index("--reps") + 1])
t = cfg["ms"]
out = {{"op": "parse", "checksum": cfg.get("checksum", "aa"), "items": 1,
       "times_ms": [t] * reps, "cpu_ms": [t * cfg.get("cpu_factor", 1.0)] * reps}}
if "peak" in cfg:
    out.update(alloc_count=[cfg.get("count", 10)] * reps, alloc_bytes=[cfg.get("bytes", 100)] * reps,
               peak_live_bytes=[cfg["peak"]] * reps)
print(json.dumps(out))
"""

THRESHOLD = {"ratio_threshold": 0.8, "blocks": 6, "reps_per_block": 3, "warmups": 1, "min_valid_blocks": 4,
             "bootstrap_resamples": 1000, "bootstrap_seed": 1, "confidence": 0.95,
             "memory_ratio_limit": 1.25, "rss_ratio_limit": 1.5, "memory_runs": 3}
WORKLOADS = {"op": "parse", "perf": {"params": {}}}


def fake(tmp_path: Path, name: str, **cfg) -> Path:
    path = tmp_path / name
    path.write_text(FAKE.format(python=sys.executable))
    path.chmod(0o755)
    Path(str(path) + ".json").write_text(json.dumps(cfg))
    return path


def run(tmp_path, base_cfg, cand_cfg):
    base = fake(tmp_path, "base", **base_cfg)
    cand = fake(tmp_path, "cand", **cand_cfg)
    return evaluate.measure(THRESHOLD, WORKLOADS, tmp_path / "w.csv", base, cand)


def test_faster_candidate_passes(tmp_path):
    perf = run(tmp_path, {"ms": 100.0}, {"ms": 50.0})
    assert perf["status"] == "pass"
    assert perf["ratio_ucb"] == pytest.approx(0.5) and len(perf["block_ratios"]) == 6
    assert [r["order"][0] for r in perf["runs"]] == ["base", "candidate"] * 3  # alternating order


def test_unchanged_candidate_fails(tmp_path):
    perf = run(tmp_path, {"ms": 100.0}, {"ms": 100.0})
    assert perf["status"] == "fail" and perf["ratio_ucb"] == pytest.approx(1.0)


def test_result_mismatch_fails_immediately(tmp_path):
    perf = run(tmp_path, {"ms": 100.0}, {"ms": 10.0, "checksum": "bb"})
    assert perf["status"] == "fail" and perf["reason"].startswith("result_mismatch")
    assert len(perf["runs"]) == 1


def test_candidate_crash_fails(tmp_path):
    perf = run(tmp_path, {"ms": 100.0}, {"ms": 10.0, "fail_calls": [2]})
    assert perf["status"] == "fail" and perf["reason"].startswith("candidate_run_failed")


def test_parallel_execution_fails(tmp_path):
    perf = run(tmp_path, {"ms": 100.0}, {"ms": 30.0, "cpu_factor": 3.0})
    assert perf["status"] == "fail" and perf["reason"].startswith("parallel_execution")


def test_invalid_base_block_is_dropped(tmp_path):
    perf = run(tmp_path, {"ms": 100.0, "fail_calls": [2]}, {"ms": 50.0})
    assert perf["status"] == "pass"
    assert [b["block"] for b in perf["invalid_blocks"]] == [1] and len(perf["base_ms"]) == 5


def test_too_many_invalid_blocks(tmp_path):
    perf = run(tmp_path, {"ms": 100.0, "fail_calls": [1, 2, 3]}, {"ms": 50.0})
    assert perf["status"] == "fail" and perf["reason"].startswith("insufficient_valid_blocks")


def mem(tmp_path, base_cfg, cand_cfg):
    dirs = {}
    for role, cfg in (("base", base_cfg), ("cand", cand_cfg)):
        folder = tmp_path / role
        folder.mkdir()
        fake(folder, "streambench_memprobe", **cfg)
        dirs[role] = folder / "streambench_bench"  # the memprobe is found next to the timing driver
    return evaluate.measure_memory(THRESHOLD, WORKLOADS, tmp_path / "w.csv", tmp_path / "small.csv", dirs["base"],
                                   dirs["cand"], tmp_path / "logs", external_tools=False)


def test_memory_pass_and_stable(tmp_path):
    m = mem(tmp_path, {"ms": 1.0, "peak": 1000, "count": 50}, {"ms": 1.0, "peak": 600, "count": 5})
    assert m["status"] == "pass" and m["stable"] is True
    assert m["peak_live_ratio"] == pytest.approx(0.6) and m["alloc_count_ratio"] == pytest.approx(0.1)
    assert len(m["base_peak_rss_bytes"]) == 3 and all(x > 0 for x in m["candidate_peak_rss_bytes"])


def test_memory_peak_live_limit(tmp_path):
    m = mem(tmp_path, {"ms": 1.0, "peak": 1000}, {"ms": 1.0, "peak": 1300})
    assert m["status"] == "fail" and "peak live" in m["reason"]


def test_memory_rss_backstop(tmp_path):
    m = mem(tmp_path, {"ms": 1.0, "peak": 1000}, {"ms": 1.0, "peak": 1000, "hog_mb": 400})
    assert m["status"] == "fail" and "RSS" in m["reason"]


def test_parse_massif():
    text = ("desc: x\ncmd: y\ntime_unit: i\n#-----------\nsnapshot=0\n#-----------\ntime=0\nmem_heap_B=10\n"
            "mem_heap_extra_B=5\nmem_stacks_B=0\nheap_tree=empty\n#-----------\nsnapshot=1\n#-----------\n"
            "time=5\nmem_heap_B=100\nmem_heap_extra_B=8\nmem_stacks_B=0\nheap_tree=peak\n")
    assert evaluate.parse_massif(text, pages=False) == 108
    assert evaluate.parse_massif(text, pages=True) == 100


def test_memory_checksum_mismatch(tmp_path):
    m = mem(tmp_path, {"ms": 1.0, "peak": 1000}, {"ms": 1.0, "peak": 10, "checksum": "zz"})
    assert m["status"] == "fail" and m["reason"].startswith("result_mismatch")
