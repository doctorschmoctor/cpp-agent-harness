"""--perf-only: integrity, build, public tests, and timing run; correctness and memory checks do not."""

import shlex

import evaluate
import pytest


@pytest.fixture
def stubbed(tmp_path, monkeypatch):
    """evaluate() with the build, tests, and measurements replaced by recorders."""
    calls = []
    task = {"allowed_paths": ["src/parse/**"], "build": ["build"], "public_test": "ctest",
            "public_bench": "./build/bench/streambench_bench --op parse"}
    threshold = {"ratio_threshold": 0.85, "memory_ratio_limit": 1.25}
    bench_rel = shlex.split(task["public_bench"])[0]

    def fake_run_steps(commands, cwd, timeout, env=None):
        calls.append(("steps", tuple(commands)))
        binary = (cwd / bench_rel).resolve()
        binary.parent.mkdir(parents=True, exist_ok=True)
        binary.touch()
        (binary.parent / evaluate.MEMPROBE).touch()
        return True, ""

    def fake_base_build(task_, base):
        src = tmp_path / "base-src"
        fake_run_steps(task_["build"], src, 0)
        return src

    def record(name, result):
        def f(*args, **kwargs):
            calls.append((name,))
            return result
        return f

    monkeypatch.setattr(evaluate, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(evaluate, "load_task", lambda task_id: (task, threshold, {"op": "parse"}))
    monkeypatch.setattr(evaluate, "base_build", fake_base_build)
    monkeypatch.setattr(evaluate, "run_steps", fake_run_steps)
    monkeypatch.setattr(evaluate, "make_workload", lambda *a: tmp_path / "w.csv")
    monkeypatch.setattr(evaluate, "run_hidden", record("hidden", {"status": "pass", "failed": [], "log": ""}))
    monkeypatch.setattr(evaluate, "run_sanitizers", record("sanitizers", {"status": "pass", "log": ""}))
    monkeypatch.setattr(evaluate, "measure_memory", record("memory", {"status": "pass"}))
    monkeypatch.setattr(evaluate, "measure", record("perf", {"status": "fail", "ratio_ucb": 1.02}))
    return calls


def test_perf_only_skips_correctness_and_memory(stubbed):
    score = evaluate.evaluate("T01", evaluate.BASE_SRC, perf_only=True)
    assert score["mode"] == "perf-only"
    assert score["success"] is None
    assert score["edit_integrity"]["pass"] is True
    assert score["build"]["status"] == "pass" and score["public_tests"]["status"] == "pass"
    assert score["performance"] == {"status": "fail", "ratio_ucb": 1.02}
    for key in ("hidden_tests", "sanitizers", "memory"):
        assert score[key]["status"] == "not_run"
    names = [c[0] for c in stubbed]
    assert "perf" in names
    assert not {"hidden", "sanitizers", "memory"} & set(names)


def test_full_mode_runs_everything_and_has_no_mode(stubbed):
    score = evaluate.evaluate("T01", evaluate.BASE_SRC)
    assert "mode" not in score
    assert score["success"] is False  # performance failed
    assert {"hidden", "sanitizers", "memory", "perf"} <= {c[0] for c in stubbed}


def test_perf_only_excludes_no_perf(tmp_path):
    with pytest.raises(SystemExit):
        evaluate.main(["--task", "T01", "--candidate", str(tmp_path), "--out", str(tmp_path / "s.json"),
                       "--perf-only", "--no-perf"])
