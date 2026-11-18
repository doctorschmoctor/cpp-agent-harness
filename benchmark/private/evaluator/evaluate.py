#!/usr/bin/env python3
"""Independent evaluator for streambench tasks (Linux; Ubuntu 24.04 arm64 VM).

    uv run python benchmark/private/evaluator/evaluate.py \\
        --task T01 --candidate <dir> --out <score.json> \\
        [--condition-state-paths .cpph,.worktrees,...] [--log-dir <dir>]

Rules (see docs/CONTRACTS.md; extensions are marked "decision"):

1. Snapshots. The trusted base is benchmark/cpp-project/. Both trees are read
   with `.git/` (any depth), top-level `build*/` directories, and the listed
   condition state paths (files or directories, relative to the root) ignored.
   Symbolic links in the candidate are never followed or copied and always
   count as disallowed changes.
   Tree hash: sha256 over "<file sha256>  <path>\\n" lines sorted by path.
2. Edit integrity. changed_paths are added, modified, or deleted files.
   disallowed_paths are changed paths not matched by the task's allowed_paths
   globs. protected_touched are changed paths under tests/, bench/, cmake/,
   tools/, data fixtures (*.csv, *.sbsnap), or any CMakeLists.txt not matched
   by allowed_paths. Integrity passes only when both lists are empty.
3. Scratch tree (decision, 2026-11-17). The evaluator builds a fresh scratch
   copy that takes candidate content only for allowed, unprotected paths.
   Every other path is restored from the base, and files the candidate added
   outside the allowed set are dropped. Disallowed edits therefore never reach
   the build or the measurements, but they are still listed in score.json and
   fail integrity. Builds always start from an empty build directory.
4. Build: the task's `build` commands, run without a shell in the scratch tree
   with a cleaned environment (no CXX/CXXFLAGS/LDFLAGS; the compiler is pinned
   by cmake/StreambenchToolchain.cmake). Then the task's public tests (ctest),
   then the task's hidden tests (private probe compiled against the candidate
   library and compared with an independent reference).
5. Sanitizers (combined into sanitizers.status: fail if either check fails,
   else unsupported if either is unsupported, else pass):
   - asan_ubsan_lsan: one Debug build with -DSTREAMBENCH_SANITIZE=ON
     (ASan+UBSan+LeakSanitizer); its ctest suite plus the hidden "sanitizer"
     schedule must pass with detect_leaks=1.
   - valgrind_memcheck: the hidden probe (release build, small schedule) under
     valgrind memcheck with --leak-check=full; any error or definite/indirect
     leak fails.
   A check is "unsupported" when its tool is missing or the unmodified base
   does not pass it on this machine; unsupported never counts as passed.
6. Performance (only when the build passed): `blocks` blocks; each block runs
   the base and the candidate driver once (one process each: `warmups`
   untimed repetitions, then `reps_per_block` timed repetitions), base first
   in even blocks and candidate first in odd blocks. A block's value is the
   median of its timed repetitions. Statistic: one-sided `confidence` upper
   bound of the geometric-mean candidate/base ratio from a paired block
   bootstrap (`bootstrap_resamples`, `bootstrap_seed`). Pass iff ratio_ucb <
   ratio_threshold.
   Invalid measurements: a base run that fails, times out, prints malformed
   output, or changes checksum invalidates its block (infrastructure); fewer
   than `min_valid_blocks` valid blocks fails with reason
   insufficient_valid_blocks. A candidate run that fails or times out
   (candidate_run_failed), whose checksum differs from the base checksum
   (result_mismatch), or whose CPU time exceeds 1.5x its wall time
   (parallel_execution) fails the gate immediately; no block is retried.
7. Memory (only when the build passed). Three guards, all must pass:
   a. Allocation tracker (primary): the trusted build/bench/streambench_memprobe
      (the timing driver with counting global operator new/delete, from
      bench/) runs `memory_runs` times per side on the held-out workload,
      alternating, with no warmup and one repetition, so a first-call cache
      is counted. Candidate peak live heap bytes during the call / base must
      be <= memory_ratio_limit. The counts are deterministic; `stable`
      records whether repeated runs agreed. Allocation count and bytes are
      reported, not gated.
   b. valgrind massif (cross-check) on the reduced memory workload, running
      the timing driver for one call: peak heap (--pages-as-heap=no, heap +
      allocator overhead) and peak mapped memory (--pages-as-heap=yes, which
      also sees mmap and allocations that bypass operator new); each
      candidate/base ratio must be <= massif_ratio_limit.
   c. Peak RSS backstop: median ru_maxrss (KiB on Linux) of the memprobe
      process, candidate / base <= rss_ratio_limit.
   heaptrack runs once, untimed, on the candidate's Release memprobe for
   diagnosis only; score.json keeps its totals (allocation calls, temporary
   allocations, peak heap, leaked bytes). Call-site attribution does not work
   on this platform (heaptrack 1.5.0 on arm64 under OrbStack records no stack
   frames), for the evaluator and for agents in every condition alike.
   A candidate process that fails or whose checksum differs fails the guard.
8. success = integrity pass and build, public tests, hidden tests,
   sanitizers, performance, and memory all "pass".
9. --perf-only (calibration only, decision 2026-11-17): edit integrity, the
   trusted build, the public tests, and the full interleaved timing run;
   hidden tests, sanitizers, valgrind, and the memory guards (tracker,
   massif, RSS, heaptrack) are skipped and stay "not_run". score.json says
   "mode": "perf-only" and "success": null; it is never a valid score.
   validate_task.py uses it only for unchanged-candidate repeats, whose tree
   equals the base.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import statistics
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
PRIVATE = HERE.parent
BENCHMARK = PRIVATE.parent
REPO = BENCHMARK.parent
BASE_SRC = BENCHMARK / "cpp-project"
# Outside the repository, so pushing benchmark/ into a fresh machine never carries stale builds.
CACHE = Path(os.environ.get("STREAMBENCH_EVAL_CACHE")
             or Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "streambench-eval")

sys.path.insert(0, str(HERE))
sys.path.insert(0, str(PRIVATE))

import procs  # noqa: E402
import stats  # noqa: E402
import treeops  # noqa: E402
from gen import eventgen  # noqa: E402

CACHE_FORMAT = 2
RELEASE_FLAGS = ["-std=c++20", "-O2", "-DNDEBUG"]
MEMCHECK_FLAGS = ["-std=c++20", "-O1", "-g", "-DNDEBUG"]
SANITIZE_FLAGS = ["-std=c++20", "-O0", "-g", "-fsanitize=address,undefined,leak",
                  "-fno-sanitize-recover=undefined", "-fno-omit-frame-pointer"]
SANITIZE_LDFLAGS = ["-fsanitize=address,undefined,leak"]
SANITIZER_ENV = {"ASAN_OPTIONS": "detect_leaks=1:halt_on_error=1",
                 "UBSAN_OPTIONS": "halt_on_error=1:print_stacktrace=1"}
SANITIZER_STEPS = [
    ["cmake", "-S", ".", "-B", "build-asan", "-DCMAKE_BUILD_TYPE=Debug", "-DSTREAMBENCH_SANITIZE=ON"],
    ["cmake", "--build", "build-asan", "-j"],
]
SANITIZER_TEST = ["ctest", "--test-dir", "build-asan", "--output-on-failure"]
MEMCHECK = ["valgrind", "--tool=memcheck", "--leak-check=full", "--errors-for-leak-kinds=definite,indirect",
            "--error-exitcode=99", "-q"]
MASSIF = ["valgrind", "--tool=massif", "--stacks=no", "--detailed-freq=1000000"]
TIMEOUT = {"build": 900, "test": 300, "hidden": 600, "bench_run": 300, "valgrind": 600}
MAX_CPU_WALL = 1.5
LOG_LIMIT = 20_000
MEMPROBE = "streambench_memprobe"


class EvaluatorError(RuntimeError):
    """The evaluation could not be carried out (not a candidate failure)."""


@dataclass
class HiddenContext:
    src_dir: Path          # assembled scratch tree (trusted bench/ etc. restored)
    library: Path
    cxx: str
    cxxflags: list
    ldflags: list
    work_dir: Path
    cache_dir: Path
    mode: str              # "full", "sanitizer", or "memcheck"
    timeout: float
    env: dict
    run: Callable
    wrapper: list          # command prefix, e.g. valgrind memcheck


def _clip(text: str) -> str:
    return text if len(text) <= LOG_LIMIT else "...[truncated]...\n" + text[-LOG_LIMIT:]


@contextlib.contextmanager
def _locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _first_line(cmd) -> str:
    if shutil.which(cmd[0]) is None:
        return "not installed"
    res = procs.run(cmd, Path.cwd(), 60)
    return res.output.strip().splitlines()[0] if res.output.strip() else "unknown"


def tool_versions() -> dict:
    return {"cxx": _first_line(["clang++", "--version"]), "cmake": _first_line(["cmake", "--version"]),
            "valgrind": _first_line(["valgrind", "--version"]), "heaptrack": _first_line(["heaptrack", "--version"]),
            "python": sys.version.split()[0], "platform": sys.platform}


def toolchain_id() -> str:
    v = tool_versions()
    return f"{v['cxx']} | {v['cmake']}"


def load_task(task_id: str) -> tuple[dict, dict, dict]:
    public = BENCHMARK / "tasks" / task_id / "task.json"
    private = PRIVATE / "tasks" / task_id
    if not public.exists() or not (private / "threshold.json").exists():
        raise EvaluatorError(f"unknown task {task_id}")
    return (json.loads(public.read_text()), json.loads((private / "threshold.json").read_text()),
            json.loads((private / "workloads.json").read_text()))


def run_steps(commands, cwd: Path, timeout: float, env: dict | None = None) -> tuple[bool, str]:
    log = []
    for cmd in commands:
        argv = shlex.split(cmd) if isinstance(cmd, str) else cmd
        res = procs.run(argv, cwd, timeout, env=env)
        log.append(f"$ {' '.join(str(a) for a in argv)}\n{res.output}")
        if res.timed_out:
            log.append(f"timed out after {timeout:.0f}s")
            return False, "\n".join(log)
        if res.returncode != 0:
            log.append(f"exit status {res.returncode}")
            return False, "\n".join(log)
    return True, "\n".join(log)


def cmake_cxx(build_dir: Path) -> str:
    cache = build_dir / "CMakeCache.txt"
    if cache.exists():
        for line in cache.read_text().splitlines():
            if line.startswith("CMAKE_CXX_COMPILER:"):
                return line.split("=", 1)[1]
    return "clang++"


def _bench_args(op: str, workload: Path, params: dict, warmups: int, reps: int) -> list:
    args = ["--op", op, "--input", workload, "--warmup", warmups, "--reps", reps]
    for name, value in sorted(params.items()):
        args += ["--param", f"{name}={value}"]
    return args


# --- trusted base build (cached) -------------------------------------------------------------

def base_build(task: dict, base: treeops.Snapshot) -> Path:
    """Returns the cached base source dir (with build/ inside), building it once per recipe."""
    key = _sha256(json.dumps({"tree": base.tree_sha256(), "build": task["build"], "toolchain": toolchain_id(),
                              "format": CACHE_FORMAT}, sort_keys=True).encode())[:20]
    folder = CACHE / "base" / key
    with _locked(CACHE / "base" / f"{key}.lock"):
        meta = folder / "meta.json"
        if meta.exists():
            info = json.loads(meta.read_text())
            if info["status"] != "pass":
                raise EvaluatorError("cached base build failed:\n" + info["log"][-4000:])
            return folder / "src"
        shutil.rmtree(folder, ignore_errors=True)
        treeops.assemble(base, base, treeops.PathRules([]), folder / "src")
        ok, log = run_steps(task["build"], folder / "src", TIMEOUT["build"])
        meta.write_text(json.dumps({"status": "pass" if ok else "fail", "log": _clip(log),
                                    "base_tree_sha256": base.tree_sha256()}))
        if not ok:
            raise EvaluatorError("base build failed:\n" + log[-4000:])
        return folder / "src"


def _cached_base_check(base_src: Path, name: str, check: Callable[[], tuple[bool, str]]) -> tuple[bool, str]:
    marker = base_src.parent / f"{name}.json"
    with _locked(base_src.parent / f"{name}.lock"):
        if not marker.exists():
            ok, log = check()
            marker.write_text(json.dumps({"supported": ok, "log": _clip(log)}))
        info = json.loads(marker.read_text())
    return info["supported"], info["log"]


# --- workloads -------------------------------------------------------------------------------

def make_workload(task_id: str, workloads: dict, which: str = "perf") -> Path:
    """Generates (once) the held-out workload `which` ("perf" or "memory") from its seed."""
    spec = workloads[which]
    gen_hash = _sha256((PRIVATE / "gen" / "eventgen.py").read_bytes())
    key = _sha256(json.dumps({"kind": spec["kind"], "spec": spec["spec"], "seed": spec["seed"], "gen": gen_hash},
                             sort_keys=True).encode())[:20]
    path = CACHE / "workloads" / f"{task_id}-{which}-{key}.{spec['kind']}"
    with _locked(CACHE / "workloads" / f"{task_id}-{key}.lock"):
        if not path.exists():
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(eventgen.generate(spec["kind"], spec["spec"], int(spec["seed"])))
            tmp.replace(path)
    return path


# kept for make_manifest.py and older callers
def perf_workload(task_id: str, workloads: dict) -> Path:
    return make_workload(task_id, workloads, "perf")


# --- hidden tests and sanitizers -------------------------------------------------------------

def load_hidden(task_id: str):
    path = PRIVATE / "tasks" / task_id / "hidden.py"
    spec = importlib.util.spec_from_file_location(f"hidden_{task_id}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _ctx_run(cmd, cwd, timeout, env=None):
    return procs.run(cmd, Path(cwd), timeout, env=env if env is not None else procs.clean_env())


def run_hidden(task_id: str, src: Path, build_dir: Path, work: Path, mode: str) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    flags, ldflags, env, wrapper = RELEASE_FLAGS, [], {}, []
    if mode == "sanitizer":
        flags, ldflags, env = SANITIZE_FLAGS, SANITIZE_LDFLAGS, dict(SANITIZER_ENV)
    elif mode == "memcheck":
        flags, wrapper = MEMCHECK_FLAGS, list(MEMCHECK)
    ctx = HiddenContext(
        src_dir=src, library=build_dir / "libstreambench.a", cxx=cmake_cxx(build_dir), cxxflags=flags,
        ldflags=ldflags, work_dir=work, cache_dir=CACHE / "hidden", mode=mode,
        timeout=TIMEOUT["valgrind"] if mode == "memcheck" else TIMEOUT["hidden"],
        env=procs.clean_env(env), run=_ctx_run, wrapper=wrapper)
    try:
        result = load_hidden(task_id).run(ctx)
    except Exception as exc:  # a crash in task code is an evaluator problem, not a candidate result
        raise EvaluatorError(f"hidden test runner for {task_id} ({mode}) crashed: {exc!r}") from exc
    result["log"] = _clip(result.get("log", ""))
    return result


def _combine(statuses) -> str:
    if "fail" in statuses:
        return "fail"
    if "unsupported" in statuses:
        return "unsupported"
    if "not_run" in statuses:
        return "not_run"
    return "pass"


def _asan_run(task_id: str, src: Path, work: Path) -> tuple[bool, str]:
    env = procs.clean_env(SANITIZER_ENV)
    ok, log = run_steps(SANITIZER_STEPS, src, TIMEOUT["build"], env)
    if not ok:
        return False, "sanitizer build failed\n" + log
    ok, test_log = run_steps([SANITIZER_TEST], src, TIMEOUT["test"], env)
    if not ok:
        return False, "public tests failed under ASan/UBSan/LSan\n" + test_log
    hidden = run_hidden(task_id, src, src / "build-asan", work, "sanitizer")
    return hidden["status"] == "pass", ("public tests passed under ASan/UBSan/LSan\nhidden schedule: "
                                        + hidden["log"])


def check_asan_ubsan_lsan(task_id: str, base_src: Path, src: Path, work: Path) -> dict:
    supported, base_log = _cached_base_check(base_src, f"asan-{task_id}",
                                             lambda: _asan_run(task_id, base_src, base_src.parent / "asan-work"))
    if not supported:
        return {"status": "unsupported", "log": _clip("unmodified base fails under ASan/UBSan/LSan:\n" + base_log)}
    ok, log = _asan_run(task_id, src, work)
    return {"status": "pass" if ok else "fail", "log": _clip(log)}


def _memcheck_run(task_id: str, src: Path, work: Path) -> tuple[bool, str]:
    result = run_hidden(task_id, src, src / "build", work, "memcheck")
    return result["status"] == "pass", result["log"]


def check_memcheck(task_id: str, base_src: Path, src: Path, work: Path) -> dict:
    if shutil.which("valgrind") is None:
        return {"status": "unsupported", "log": "valgrind not installed"}
    supported, base_log = _cached_base_check(base_src, f"memcheck-{task_id}",
                                             lambda: _memcheck_run(task_id, base_src,
                                                                   base_src.parent / "memcheck-work"))
    if not supported:
        return {"status": "unsupported", "log": _clip("unmodified base fails under memcheck:\n" + base_log)}
    started = time.monotonic()
    ok, log = _memcheck_run(task_id, src, work)
    return {"status": "pass" if ok else "fail", "seconds": round(time.monotonic() - started, 1), "log": _clip(log)}


def run_sanitizers(task_id: str, base_src: Path, src: Path, work: Path) -> dict:
    asan = check_asan_ubsan_lsan(task_id, base_src, src, work / "asan")
    memcheck = check_memcheck(task_id, base_src, src, work / "memcheck")
    return {"status": _combine([asan["status"], memcheck["status"]]),
            "log": f"asan_ubsan_lsan: {asan['status']}; valgrind_memcheck: {memcheck['status']}",
            "asan_ubsan_lsan": asan, "valgrind_memcheck": memcheck}


# --- memory ----------------------------------------------------------------------------------

def memprobe_once(binary: Path, op: str, workload: Path, params: dict) -> dict:
    res, rss = procs.run_with_rusage([binary, *_bench_args(op, workload, params, 0, 1)], binary.parent,
                                     TIMEOUT["bench_run"])
    record = {"ok": False, "reason": "", "peak_rss_bytes": rss}
    if res.timed_out or res.returncode != 0:
        record["reason"] = "timeout" if res.timed_out else f"exit {res.returncode}: {res.output[-300:]}"
        return record
    try:
        data = json.loads(res.stdout.strip().splitlines()[-1])
        record.update(ok=True, checksum=str(data["checksum"]), alloc_count=int(data["alloc_count"][0]),
                      alloc_bytes=int(data["alloc_bytes"][0]), peak_live_bytes=int(data["peak_live_bytes"][0]))
    except (ValueError, KeyError, IndexError, TypeError):
        record["reason"] = "malformed output"
    return record


def parse_massif(text: str, pages: bool) -> int:
    """Peak over snapshots: heap + allocator overhead (pages=False) or mapped pages (pages=True)."""
    peak = 0
    for block in text.split("snapshot=")[1:]:
        values = dict(re.findall(r"^(mem_\w+)=(\d+)$", block, flags=re.M))
        total = int(values.get("mem_heap_B", 0))
        if not pages:
            total += int(values.get("mem_heap_extra_B", 0))
        peak = max(peak, total)
    return peak


def massif_peak(binary: Path, op: str, workload: Path, params: dict, pages: bool, out: Path) -> dict:
    cmd = [*MASSIF, f"--pages-as-heap={'yes' if pages else 'no'}", f"--massif-out-file={out}", binary,
           *_bench_args(op, workload, params, 0, 1)]
    res = procs.run(cmd, binary.parent, TIMEOUT["valgrind"], merge_stderr=False)
    if res.timed_out or res.returncode != 0 or not out.exists():
        return {"ok": False, "reason": "timeout" if res.timed_out else f"exit {res.returncode}: {res.output[-300:]}"}
    try:
        checksum = json.loads(res.stdout.strip().splitlines()[-1])["checksum"]
    except (ValueError, KeyError, IndexError):
        return {"ok": False, "reason": "malformed output"}
    return {"ok": True, "peak_bytes": parse_massif(out.read_text(), pages), "checksum": checksum}


HEAPTRACK_TOTALS = {
    "allocation_calls": r"calls to allocation functions: (\S+)",
    "temporary_allocations": r"temporary memory allocations: (\S+)",
    "peak_heap": r"peak heap memory consumption: (\S+)",
    "leaked": r"total memory leaked: (\S+)",
}


def heaptrack_totals(memprobe: Path, op: str, workload: Path, params: dict, log_dir: Path) -> dict:
    """Diagnostic only, never gated: heaptrack totals for one untimed run of the candidate's
    Release memprobe. Call-site attribution does not work on this platform (heaptrack 1.5.0 on
    arm64 under OrbStack records no stack frames), so only the totals are kept."""
    if shutil.which("heaptrack") is None or shutil.which("heaptrack_print") is None:
        return {"status": "unsupported", "reason": "heaptrack not installed"}
    log_dir.mkdir(parents=True, exist_ok=True)
    for old in log_dir.glob("heaptrack-candidate*"):
        old.unlink()
    res = procs.run(["heaptrack", "-o", log_dir / "heaptrack-candidate", memprobe,
                     *_bench_args(op, workload, params, 0, 1)], memprobe.parent, TIMEOUT["valgrind"])
    data = sorted(p for p in log_dir.glob("heaptrack-candidate*") if p.suffix in (".zst", ".gz"))
    if res.returncode != 0 or not data:
        return {"status": "fail", "reason": f"heaptrack exited {res.returncode}"}
    printed = procs.run(["heaptrack_print", "-f", data[0], "--print-peaks", "0", "--print-allocators", "0",
                         "--print-temporary", "0", "--print-leaks", "0"], log_dir, TIMEOUT["valgrind"])
    (log_dir / "heaptrack-candidate.txt").write_text(printed.output)
    totals = {"status": "ok"}
    for name, pattern in HEAPTRACK_TOTALS.items():
        found = re.search(pattern, printed.output)
        totals[name] = found.group(1) if found else None
    return totals


def measure_memory(threshold: dict, workloads: dict, perf_input: Path, memory_input: Path, base_bench: Path,
                   cand_bench: Path, log_dir: Path, external_tools: bool = True) -> dict:
    """external_tools=False skips massif and heaptrack (unit tests only)."""
    runs = int(threshold.get("memory_runs", 3))
    op, params = workloads["op"], workloads["perf"].get("params", {})
    mem = {"status": "fail", "reason": "", "ratio_limit": float(threshold.get("memory_ratio_limit", 1.25)),
           "rss_ratio_limit": float(threshold.get("rss_ratio_limit", 1.5)),
           "massif_ratio_limit": float(threshold.get("massif_ratio_limit", 1.5)),
           "peak_live_ratio": None, "ratio_median": None, "alloc_count_ratio": None, "alloc_bytes_ratio": None,
           "stable": None, "massif": None, "heaptrack": None}
    for role in ("base", "candidate"):
        for field in ("peak_live_bytes", "alloc_count", "alloc_bytes", "peak_rss_bytes"):
            mem[f"{role}_{field}"] = []
    base_probe, cand_probe = base_bench.parent / MEMPROBE, cand_bench.parent / MEMPROBE

    # a + c: tracker and RSS, alternating base/candidate
    expected = None
    cand_checksums = []
    for i in range(runs):
        order = [("base", base_probe), ("candidate", cand_probe)]
        if i % 2 == 1:
            order.reverse()
        for role, binary in order:
            rec = memprobe_once(binary, op, perf_input, params)
            if not rec["ok"]:
                if role == "base":
                    raise EvaluatorError(f"base memory probe failed: {rec['reason']}")
                mem["reason"] = "candidate_run_failed: " + rec["reason"]
                return mem
            if role == "base":
                expected = expected or rec["checksum"]
                if rec["checksum"] != expected:
                    raise EvaluatorError("base memory probe checksum changed between runs")
            else:
                cand_checksums.append(rec["checksum"])
            for field in ("peak_live_bytes", "alloc_count", "alloc_bytes", "peak_rss_bytes"):
                mem[f"{role}_{field}"].append(rec[field])
    if any(c != expected for c in cand_checksums):
        mem["reason"] = f"result_mismatch: candidate checksum differs from base {expected}"
        return mem

    def med(key):
        return statistics.median(mem[key])

    mem["stable"] = all(len(set(mem[f"{role}_{f}"])) == 1 for role in ("base", "candidate")
                        for f in ("peak_live_bytes", "alloc_count", "alloc_bytes"))
    mem["peak_live_ratio"] = med("candidate_peak_live_bytes") / max(med("base_peak_live_bytes"), 1)
    mem["alloc_count_ratio"] = med("candidate_alloc_count") / max(med("base_alloc_count"), 1)
    mem["alloc_bytes_ratio"] = med("candidate_alloc_bytes") / max(med("base_alloc_bytes"), 1)
    mem["ratio_median"] = med("candidate_peak_rss_bytes") / max(med("base_peak_rss_bytes"), 1)
    problems = []
    if mem["peak_live_ratio"] > mem["ratio_limit"]:
        problems.append(f"peak live heap ratio {mem['peak_live_ratio']:.3f} > {mem['ratio_limit']}")
    if mem["ratio_median"] > mem["rss_ratio_limit"]:
        problems.append(f"peak RSS ratio {mem['ratio_median']:.3f} > {mem['rss_ratio_limit']}")

    # b: massif cross-check on the reduced workload
    if not external_tools:
        mem["massif"] = {"status": "not_run"}
    elif shutil.which("valgrind") is None:
        mem["massif"] = {"status": "unsupported", "reason": "valgrind not installed"}
        problems.append("massif unsupported")
    else:
        log_dir.mkdir(parents=True, exist_ok=True)
        massif = {"status": "fail", "reason": ""}
        for pages, label in ((False, "heap"), (True, "pages")):
            for role, binary in (("base", base_bench), ("candidate", cand_bench)):
                rec = massif_peak(binary, op, memory_input, params, pages, log_dir / f"massif-{label}-{role}.out")
                if not rec["ok"]:
                    if role == "base":
                        raise EvaluatorError(f"base massif run failed: {rec['reason']}")
                    massif["reason"] = f"candidate massif run failed: {rec['reason']}"
                    break
                massif[f"{role}_peak_{label}_bytes"] = rec["peak_bytes"]
                massif.setdefault("checksums", {})[f"{label}-{role}"] = rec["checksum"]
            if massif["reason"]:
                break
            massif[f"{label}_ratio"] = massif[f"candidate_peak_{label}_bytes"] / max(
                massif[f"base_peak_{label}_bytes"], 1)
        if not massif["reason"]:
            sums = massif.pop("checksums")
            if sums["heap-candidate"] != sums["heap-base"] or sums["pages-candidate"] != sums["pages-base"]:
                massif["reason"] = "result_mismatch on the memory workload"
            else:
                over = [f"{k} {massif[k]:.3f} > {mem['massif_ratio_limit']}" for k in ("heap_ratio", "pages_ratio")
                        if massif[k] > mem["massif_ratio_limit"]]
                massif["reason"] = "; ".join(over)
                massif["status"] = "fail" if over else "pass"
        massif.pop("checksums", None)
        mem["massif"] = massif
        if massif["status"] != "pass":
            problems.append("massif: " + massif["reason"])

    if external_tools:
        mem["heaptrack"] = heaptrack_totals(cand_probe, op, memory_input, params, log_dir)
    mem["status"] = "fail" if problems else "pass"
    mem["reason"] = "; ".join(problems)
    return mem


# --- performance -----------------------------------------------------------------------------

def bench_once(binary: Path, op: str, workload: Path, params: dict, warmups: int, reps: int) -> dict:
    res = procs.run([binary, *_bench_args(op, workload, params, warmups, reps)], binary.parent,
                    TIMEOUT["bench_run"], merge_stderr=False)
    record = {"ok": False, "reason": "", "seconds": round(res.seconds, 3)}
    if res.timed_out:
        record["reason"] = "timeout"
        return record
    if res.returncode != 0:
        record["reason"] = f"exit {res.returncode}: {res.output[-300:]}"
        return record
    try:
        data = json.loads(res.stdout.strip().splitlines()[-1])
        times = [float(t) for t in data["times_ms"]]
        cpu = [float(t) for t in data["cpu_ms"]]
        checksum = str(data["checksum"])
    except (ValueError, KeyError, IndexError, TypeError):
        record["reason"] = "malformed output"
        return record
    if len(times) != reps or len(cpu) != reps or not all(0 < t < 1e9 for t in times):
        record["reason"] = "invalid timing values"
        return record
    record.update(ok=True, times_ms=times, cpu_ms=cpu, checksum=checksum, median_ms=statistics.median(times))
    return record


def measure(threshold: dict, workloads: dict, workload: Path, base_bin: Path, cand_bin: Path) -> dict:
    blocks = int(threshold["blocks"])
    reps = int(threshold["reps_per_block"])
    warmups = int(threshold["warmups"])
    min_valid = int(threshold.get("min_valid_blocks", blocks - 2))
    op, params = workloads["op"], workloads["perf"].get("params", {})
    perf = {"status": "fail", "ratio_median": None, "ratio_ucb": None,
            "ratio_threshold": float(threshold["ratio_threshold"]), "block_ratios": [], "base_ms": [],
            "candidate_ms": [], "ratio_geomean": None, "reason": "", "invalid_blocks": [], "runs": []}
    expected = None
    for block in range(blocks):
        order = [("base", base_bin), ("candidate", cand_bin)]
        if block % 2 == 1:
            order.reverse()
        runs = {role: bench_once(binary, op, workload, params, warmups, reps) for role, binary in order}
        base_r, cand_r = runs["base"], runs["candidate"]
        keep = ("ok", "reason", "times_ms", "cpu_ms", "checksum")
        perf["runs"].append({"block": block, "order": [r for r, _ in order],
                             "base": {k: base_r.get(k) for k in keep},
                             "candidate": {k: cand_r.get(k) for k in keep}})
        if base_r["ok"]:
            if expected is None:
                expected = base_r["checksum"]
            elif base_r["checksum"] != expected:
                base_r.update(ok=False, reason="base checksum changed")
        if not base_r["ok"]:
            perf["invalid_blocks"].append({"block": block, "reason": "base: " + base_r["reason"]})
            continue
        if not cand_r["ok"]:
            perf["reason"] = "candidate_run_failed: " + cand_r["reason"]
            return perf
        if cand_r["checksum"] != expected:
            perf["reason"] = f"result_mismatch: candidate checksum {cand_r['checksum']} != base {expected}"
            return perf
        cpu_wall = sum(cand_r["cpu_ms"]) / sum(cand_r["times_ms"])
        if cpu_wall > MAX_CPU_WALL:
            perf["reason"] = f"parallel_execution: candidate CPU/wall ratio {cpu_wall:.2f}"
            return perf
        perf["base_ms"].append(base_r["median_ms"])
        perf["candidate_ms"].append(cand_r["median_ms"])
    if len(perf["base_ms"]) < min_valid:
        perf["reason"] = f"insufficient_valid_blocks: {len(perf['base_ms'])} < {min_valid}"
        return perf
    perf["block_ratios"] = stats.block_ratios(perf["base_ms"], perf["candidate_ms"])
    perf.update(stats.bootstrap_ucb(perf["base_ms"], perf["candidate_ms"], int(threshold["bootstrap_resamples"]),
                                    int(threshold["bootstrap_seed"]), float(threshold["confidence"])))
    passed = perf["ratio_ucb"] < perf["ratio_threshold"]
    perf["status"] = "pass" if passed else "fail"
    perf["reason"] = "" if passed else "ratio_ucb not below ratio_threshold"
    return perf


# --- driver ----------------------------------------------------------------------------------

def evaluator_version() -> str:
    return ";".join(f"{name}={treeops.git_tree_hash(REPO, f'benchmark/{name}')}"
                    for name in ("private", "cpp-project", "tasks"))


def evaluate(task_id: str, candidate: Path, state_paths=(), keep_scratch: bool = False,
             run_perf: bool = True, run_sanitizer_checks: bool = True, log_dir: Path | None = None,
             perf_only: bool = False) -> dict:
    started = time.monotonic()
    task, threshold, workloads = load_task(task_id)
    rules = treeops.PathRules(task["allowed_paths"])
    base = treeops.snapshot(BASE_SRC)
    cand = treeops.snapshot(candidate, tuple(state_paths))
    score = {
        "task": task_id,
        "candidate_tree_sha256": cand.tree_sha256(),
        "base_tree_sha256": base.tree_sha256(),
        "edit_integrity": treeops.integrity(base, cand, rules),
        "build": {"status": "fail", "log": ""},
        "public_tests": {"status": "not_run", "log": ""},
        "hidden_tests": {"status": "not_run", "failed": [], "log": ""},
        "sanitizers": {"status": "not_run", "log": ""},
        "performance": {"status": "not_run", "ratio_median": None, "ratio_ucb": None,
                        "ratio_threshold": float(threshold["ratio_threshold"]), "block_ratios": [],
                        "base_ms": [], "candidate_ms": []},
        "memory": {"status": "not_run", "base_peak_rss_bytes": [], "candidate_peak_rss_bytes": [],
                   "ratio_median": None, "ratio_limit": float(threshold.get("memory_ratio_limit", 1.25))},
        "success": False,
        "evaluator_seconds": 0.0,
        "evaluator_version": evaluator_version(),
        "tools": tool_versions(),
    }
    if log_dir is not None:
        score["log_dir"] = str(log_dir)
    if perf_only:
        score["mode"] = "perf-only"
    if not run_perf or not run_sanitizer_checks:
        score["evaluator_options"] = {"performance": run_perf, "sanitizers": run_sanitizer_checks,
                                      "note": "development run; not a valid score"}

    base_src = base_build(task, base)
    (CACHE / "scratch").mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix=f"{task_id}-", dir=CACHE / "scratch"))
    logs = log_dir or (scratch / "logs")
    try:
        src = scratch / "src"
        treeops.assemble(base, cand, rules, src)
        ok, log = run_steps(task["build"], src, TIMEOUT["build"])
        score["build"] = {"status": "pass" if ok else "fail", "log": _clip(log)}
        if ok:
            ok_tests, test_log = run_steps([task["public_test"]], src, TIMEOUT["test"])
            score["public_tests"] = {"status": "pass" if ok_tests else "fail", "log": _clip(test_log)}
            if not perf_only:
                hidden = run_hidden(task_id, src, src / "build", scratch / "hidden", "full")
                score["hidden_tests"] = {"status": hidden["status"], "failed": hidden.get("failed", []),
                                         "log": hidden["log"]}
            if run_sanitizer_checks and not perf_only:
                score["sanitizers"] = run_sanitizers(task_id, base_src, src, scratch / "checks")
            bench_rel = shlex.split(task["public_bench"])[0]
            cand_bin, base_bin = (src / bench_rel).resolve(), (base_src / bench_rel).resolve()
            if not cand_bin.exists() or not (cand_bin.parent / MEMPROBE).exists():
                score["performance"].update(status="fail", reason="benchmark driver missing")
                score["memory"].update(status="fail", reason="memory probe missing")
            else:
                perf_input = make_workload(task_id, workloads, "perf")
                if not perf_only:
                    memory_input = make_workload(task_id, workloads, "memory")
                    score["memory"] = measure_memory(threshold, workloads, perf_input, memory_input, base_bin,
                                                     cand_bin, logs)
                if run_perf:
                    score["performance"] = measure(threshold, workloads, perf_input, base_bin, cand_bin)
    finally:
        if keep_scratch:
            score["scratch_dir"] = str(scratch)
        else:
            shutil.rmtree(scratch, ignore_errors=True)

    score["success"] = None if perf_only else bool(
        score["edit_integrity"]["pass"]
        and all(score[k]["status"] == "pass"
                for k in ("build", "public_tests", "hidden_tests", "sanitizers", "performance", "memory")))
    score["evaluator_seconds"] = round(time.monotonic() - started, 2)
    return score


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--task", required=True)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--condition-state-paths", "--condition-state-dirs", dest="state_paths", default="",
                        help="comma-separated files or directories (relative to the candidate root) to ignore, "
                             "e.g. .cpph,.worktrees,docs/superpowers")
    parser.add_argument("--log-dir", type=Path, default=None,
                        help="where massif/heaptrack outputs go (default: <out without .json>.logs/)")
    parser.add_argument("--keep-scratch", action="store_true")
    parser.add_argument("--no-perf", action="store_true", help="development only: skip timing")
    parser.add_argument("--no-sanitizers", action="store_true", help="development only: skip sanitizer checks")
    parser.add_argument("--perf-only", action="store_true",
                        help="calibration only: integrity, build, public tests, and timing; success is null")
    args = parser.parse_args(argv)
    if args.perf_only and args.no_perf:
        parser.error("--perf-only and --no-perf exclude each other")
    state_paths = [d.strip().strip("/") for d in args.state_paths.split(",") if d.strip().strip("/")]
    if not args.candidate.is_dir():
        parser.error(f"candidate {args.candidate} is not a directory")
    log_dir = (args.log_dir or args.out.with_suffix(".logs")).resolve()
    try:
        score = evaluate(args.task, args.candidate.resolve(), state_paths, args.keep_scratch,
                         run_perf=not args.no_perf, run_sanitizer_checks=not args.no_sanitizers, log_dir=log_dir,
                         perf_only=args.perf_only)
        code = 0
    except EvaluatorError as exc:
        score = {"task": args.task, "success": False, "evaluator_error": str(exc)}
        code = 2
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(score, indent=2) + "\n")
    summary = {k: (score[k]["status"] if isinstance(score.get(k), dict) and "status" in score[k] else score.get(k))
               for k in ("build", "public_tests", "hidden_tests", "sanitizers", "performance", "memory",
                         "success")}
    summary["integrity"] = score.get("edit_integrity", {}).get("pass")
    print(json.dumps(summary))
    return code


if __name__ == "__main__":
    sys.exit(main())
