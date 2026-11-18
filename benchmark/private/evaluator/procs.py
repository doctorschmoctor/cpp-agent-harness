"""Bounded subprocess execution for the evaluator."""

from __future__ import annotations

import os
import resource
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

# Variables that could change how the trusted recipe compiles or links.
_KEEP_ENV = ("PATH", "HOME", "TMPDIR", "USER", "LOGNAME", "SDKROOT", "DEVELOPER_DIR")
MAX_OUTPUT = 200_000
FILE_SIZE_LIMIT = 8 << 30


@dataclass
class Result:
    returncode: int
    output: str          # stdout+stderr when merged, else stderr
    stdout: str
    timed_out: bool
    seconds: float


def clean_env(extra: dict | None = None) -> dict:
    env = {k: os.environ[k] for k in _KEEP_ENV if k in os.environ}
    env["LANG"] = env["LC_ALL"] = "C"
    if extra:
        env.update(extra)
    return env


def _limits(cpu_seconds: int):
    def apply():
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_SIZE_LIMIT, FILE_SIZE_LIMIT))
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 5))
    return apply


def _tail(data: bytes) -> str:
    text = data.decode("utf-8", errors="replace")
    return text if len(text) <= MAX_OUTPUT else "...[truncated]...\n" + text[-MAX_OUTPUT:]


def run(cmd, cwd: Path, timeout: float, env: dict | None = None, merge_stderr: bool = True) -> Result:
    """Runs cmd (a list, no shell) in its own process group; kills the group on timeout."""
    start = time.monotonic()
    proc = subprocess.Popen(
        [str(c) for c in cmd], cwd=str(cwd), env=env if env is not None else clean_env(),
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT if merge_stderr else subprocess.PIPE,
        start_new_session=True, preexec_fn=_limits(int(timeout) * 4 + 60))
    timed_out = False
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        out, err = proc.communicate()
    seconds = time.monotonic() - start
    stdout = _tail(out or b"")
    if merge_stderr:
        return Result(proc.returncode if not timed_out else -9, stdout, stdout, timed_out, seconds)
    return Result(proc.returncode if not timed_out else -9, _tail(err or b""), stdout, timed_out, seconds)


def maxrss_bytes(ru_maxrss: int) -> int:
    """ru_maxrss is in KiB on Linux (the only supported platform)."""
    return int(ru_maxrss) * 1024


def run_with_rusage(cmd, cwd: Path, timeout: float, env: dict | None = None) -> tuple[Result, int]:
    """Like run(merge_stderr=False), and also returns the child's peak RSS in bytes (0 if unknown)."""
    start = time.monotonic()
    proc = subprocess.Popen(
        [str(c) for c in cmd], cwd=str(cwd), env=env if env is not None else clean_env(),
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        start_new_session=True, preexec_fn=_limits(int(timeout) * 4 + 60))
    chunks = {"out": [], "err": []}

    def drain(stream, key):
        for block in iter(lambda: stream.read(65536), b""):
            chunks[key].append(block)

    readers = [threading.Thread(target=drain, args=(proc.stdout, "out"), daemon=True),
               threading.Thread(target=drain, args=(proc.stderr, "err"), daemon=True)]
    for t in readers:
        t.start()
    timed_out = threading.Event()

    def kill():
        timed_out.set()
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    timer = threading.Timer(timeout, kill)
    timer.start()
    try:
        _, status, usage = os.wait4(proc.pid, 0)
    finally:
        timer.cancel()
    proc.returncode = os.waitstatus_to_exitcode(status)
    for t in readers:
        t.join()
    seconds = time.monotonic() - start
    rc = -9 if timed_out.is_set() else proc.returncode
    result = Result(rc, _tail(b"".join(chunks["err"])), _tail(b"".join(chunks["out"])), timed_out.is_set(),
                    seconds)
    return result, maxrss_bytes(usage.ru_maxrss)
