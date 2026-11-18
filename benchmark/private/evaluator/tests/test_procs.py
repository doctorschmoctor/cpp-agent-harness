import sys
import time

import procs


def test_timeout_kills_process_group(tmp_path):
    start = time.monotonic()
    res = procs.run([sys.executable, "-c", "import time; time.sleep(30)"], tmp_path, 1.0)
    assert res.timed_out and res.returncode == -9
    assert time.monotonic() - start < 10


def test_clean_env_drops_build_flags(monkeypatch):
    monkeypatch.setenv("CXXFLAGS", "-O0")
    monkeypatch.setenv("LDFLAGS", "-lfoo")
    env = procs.clean_env({"X": "1"})
    assert "CXXFLAGS" not in env and "LDFLAGS" not in env and env["X"] == "1"


def test_rusage_runner_reports_peak_rss(tmp_path):
    code = "b = bytearray(64 << 20); b[::4096] = b'x' * len(b[::4096]); print('done')"
    res, rss = procs.run_with_rusage([sys.executable, "-c", code], tmp_path, 60)
    assert res.returncode == 0 and res.stdout.strip() == "done"
    assert rss > 64 << 20


def test_maxrss_units_are_kib():
    assert procs.maxrss_bytes(1000) == 1000 * 1024
