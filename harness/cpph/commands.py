"""Allowlisted command execution. Every subprocess the harness starts goes through run()."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import signal
import subprocess
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from .errors import HarnessError
from .snapshot import glob_to_regex

_append_lock = threading.Lock()

# Inherited environment variables that can change a build or test; recorded with every run.
BUILD_ENV = {"PATH", "CC", "CXX", "CFLAGS", "CXXFLAGS", "CPPFLAGS", "LDFLAGS", "SDKROOT", "DEVELOPER_DIR",
             "MACOSX_DEPLOYMENT_TARGET", "CTEST_OUTPUT_ON_FAILURE", "CTEST_PARALLEL_LEVEL"}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_command(command: str | list[str]) -> list[str]:
    argv = shlex.split(command) if isinstance(command, str) else list(command)
    if not argv:
        raise HarnessError("bad_command", "empty command")
    return argv


def check_allowed(argv: list[str], cwd: Path, allowlist: list[dict]) -> str:
    """Return the resolved executable path, or raise disallowed_command.

    An allowlist entry is {"program": glob, "deny_args": [...]}. A program
    containing "/" is a path relative to cwd and must resolve inside cwd; any
    other program is looked up on PATH. Commands never run through a shell.

    A "wrapper" entry (valgrind, heaptrack) runs another program: its first
    non-option argument, skipping values of "value_options", must itself pass
    the non-wrapper allowlist.
    """
    program = argv[0]
    is_path = "/" in program
    key = os.path.normpath(program) if is_path else program
    for entry in allowlist:
        if not glob_to_regex(entry["program"]).match(key):
            continue
        denied = [a for a in argv[1:] if a in entry.get("deny_args", [])]
        if denied:
            raise HarnessError("disallowed_command", f"argument(s) {denied} are denied for {entry['program']!r}")
        if entry.get("wrapper"):
            _check_wrapped(argv, entry, cwd, allowlist)
        if is_path:
            if os.path.isabs(program):
                raise HarnessError("disallowed_command", "absolute program paths are not allowed")
            resolved = (cwd / program).resolve()
            if not resolved.is_relative_to(cwd.resolve()):
                raise HarnessError("disallowed_command", f"{program!r} resolves outside the working directory")
            if not resolved.is_file():
                raise HarnessError("command_not_found", f"{program!r} does not exist in {cwd}")
            return str(resolved)
        found = shutil.which(program)
        if not found:
            raise HarnessError("command_not_found", f"{program!r} is not on PATH")
        return found
    raise HarnessError(
        "disallowed_command",
        f"{shlex.join(argv)!r} is not on the allowlist; allowed programs: {[e['program'] for e in allowlist]}",
    )


def _check_wrapped(argv: list[str], entry: dict, cwd: Path, allowlist: list[dict]) -> None:
    value_options = set(entry.get("value_options", []))
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        i += 2 if argv[i] in value_options else 1
    if i >= len(argv):
        raise HarnessError("disallowed_command", f"{entry['program']!r} needs a program to run")
    check_allowed(argv[i:], cwd, [e for e in allowlist if not e.get("wrapper")])


@dataclass
class RunRecord:
    run_id: str
    argv: list[str]
    executable: str
    cwd: str
    purpose: str
    started_at: str
    ended_at: str
    duration_s: float
    exit_code: int | None
    timed_out: bool
    log_path: str
    output_tail: str
    env: dict | None = None

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


def run(
    argv: list[str],
    cwd: Path,
    allowlist: list[dict],
    state_dir: Path,
    purpose: str,
    timeout_s: float,
    tail_lines: int = 40,
) -> RunRecord:
    executable = check_allowed(argv, cwd, allowlist)
    run_id = "R" + time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + "-" + uuid.uuid4().hex[:6]
    runs_dir = state_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    log_path = runs_dir / f"{run_id}.log"
    started, t0 = now_iso(), time.monotonic()
    timed_out, exit_code = False, None
    with open(log_path, "wb") as log:
        try:
            # Own process group, so a timeout kills the whole tree (make, compilers, tests).
            proc = subprocess.Popen([executable, *argv[1:]], cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, start_new_session=True)
            try:
                exit_code = proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
                log.write(f"\ncpph: killed after {timeout_s}s timeout\n".encode())
        except OSError as e:
            log.write(f"cpph: failed to start: {e}\n".encode())
            exit_code = 127
    duration = round(time.monotonic() - t0, 3)
    text = log_path.read_text(errors="replace")
    rec = RunRecord(
        run_id=run_id, argv=argv, executable=executable, cwd=str(cwd), purpose=purpose,
        started_at=started, ended_at=now_iso(), duration_s=duration, exit_code=exit_code,
        timed_out=timed_out, log_path=str(log_path), output_tail="\n".join(text.splitlines()[-tail_lines:]),
        env={k: v for k, v in os.environ.items() if k in BUILD_ENV or k.startswith("CMAKE_")},
    )
    line = {k: v for k, v in asdict(rec).items() if k != "output_tail"}
    with _append_lock, open(state_dir / "runs.jsonl", "a") as f:
        f.write(json.dumps(line) + "\n")
    return rec
