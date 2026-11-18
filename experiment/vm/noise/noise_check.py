"""Timing-noise sanity check: run microbench.cpp N times on the host and in a fresh scoring container.

    uv run python experiment/vm/noise/noise_check.py [--n 20]

Both sides compile at -O2 with their own compiler (host: clang++ if present, else g++; guest:
the golden image's clang 18), so compare dispersion (IQR/median), not absolute times.
"""
from __future__ import annotations

import argparse
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import runvm  # noqa: E402

SRC = Path(__file__).resolve().parent / "microbench.cpp"


def summarize(ms: list[float]) -> dict:
    q = statistics.quantiles(ms, n=4, method="inclusive")
    med = statistics.median(ms)
    return {"n": len(ms), "median_ms": round(med, 2), "q1_ms": round(q[0], 2), "q3_ms": round(q[2], 2),
            "iqr_ms": round(q[2] - q[0], 2), "iqr_over_median_pct": round(100 * (q[2] - q[0]) / med, 2),
            "min_ms": round(min(ms), 2), "max_ms": round(max(ms), 2)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20)
    a = ap.parse_args()
    out_dir = runvm.export_dir() / "noise" / datetime.now().strftime("%Y%m%d-%H%M%S")
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "mb"
        subprocess.run([shutil.which("clang++") or "g++", "-std=c++20", "-O2", str(SRC), "-o", str(exe)], check=True)
        host = [float(subprocess.run([str(exe)], capture_output=True, text=True, check=True).stdout.split()[0])
                for _ in range(a.n)]
    with runvm.session("noise", out_dir, kind="test") as m:
        runvm.push_dir(m, SRC.parent, "/opt/noise", exclude=("__pycache__",))
        script = f"clang++ -std=c++20 -O2 microbench.cpp -o mb && for i in $(seq {a.n}); do ./mb; done"
        rec = runvm.exec_in(m, ["sh", "-c", script], cwd="/opt/noise", env={"PATH": runvm.GUEST_PATH},
                            timeout_s=600, stdout_path=out_dir / "guest.stdout", stderr_path=out_dir / "guest.stderr")
        if rec["exit_code"] != 0:
            raise SystemExit((out_dir / "guest.stderr").read_text())
    guest = [float(line.split()[0]) for line in (out_dir / "guest.stdout").read_text().splitlines()]
    result = {"host": summarize(host), "guest": summarize(guest), "guest_limits": m.meta["limits"],
              "host_ms": host, "guest_ms": guest}
    (out_dir / "noise.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: result[k] for k in ("host", "guest", "guest_limits")}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
