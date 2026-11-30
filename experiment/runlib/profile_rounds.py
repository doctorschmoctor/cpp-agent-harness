"""profile_rounds.json: what `cpph profile` measured in a run, round by round.

Read from the pulled workspace's .cpph state (or later, from the run's workspace archive), with the
harness's own round and stop logic (harness/cpph/profile.py) and the thresholds in that run's
.cpph/config.json. Small enough to commit with the other per-run results, unlike the archive.
"""

from __future__ import annotations

import json
import sys
import tarfile
import tempfile
from dataclasses import asdict
from pathlib import Path

from . import config

FILENAME = "profile_rounds.json"
TOP_FUNCTIONS = 3
# Only these parts of .cpph are needed; worktrees, build output, and callgrind files are skipped.
_ARCHIVE_KEEP = ("state.json", "config.json")

if str(config.HARNESS_DIR) not in sys.path:
    sys.path.insert(0, str(config.HARNESS_DIR))
from cpph import profile as cpph_profile  # noqa: E402


def _attempt_key(name: str) -> tuple[int, str]:
    digits = name.lstrip("A")
    return (int(digits) if digits.isdigit() else 1 << 30, name)


def _profile_row(p: dict) -> dict:
    return {"profile_id": p["profile_id"], "snapshot": p["snapshot"], "argv": p["argv"], "total_ir": p["total_ir"],
            "top": [{k: r.get(k) for k in ("function", "own_ir", "share_pct")} for r in p["in_scope"][:TOP_FUNCTIONS]]}


def from_workspace(ws: Path) -> dict | None:
    """None when the workspace has no cpph state (not a cpph condition, or the agent never ran init)."""
    cpph = ws / ".cpph"
    if not (cpph / "state.json").is_file():
        return None
    state = json.loads((cpph / "state.json").read_text())
    cfg_path = cpph / "config.json"
    rule = cpph_profile.StopRule.from_config(json.loads(cfg_path.read_text()) if cfg_path.is_file() else {})
    attempts = []
    states = state.get("attempts") or {}
    for att_id in sorted(states, key=_attempt_key):
        att = states[att_id]
        idx = cpph / "attempts" / att_id / "profiles" / "index.json"
        index = json.loads(idx.read_text()) if idx.is_file() else []
        history = cpph_profile.tracked_history(index) if index else []
        rounds = cpph_profile.rounds_of(history, rule) if history else []
        delivered = (att.get("delivered") or {}).get("snapshot")
        attempts.append({
            "attempt": att_id, "state": att.get("state"),
            "tracked_command": index[0]["argv"] if index else None,
            "profiles": [_profile_row(p) for p in index],
            "tracked_profile_ids": [p["profile_id"] for p in history],
            "rounds": rounds,
            "stop": cpph_profile.stop_state(rounds, history[-1], rule) if history else None,
            "delivered_snapshot": delivered,
            "last_tracked_profile_is_delivered": bool(history and delivered and history[-1]["snapshot"] == delivered),
        })
    return {"schema": 1, "rule": asdict(rule), "attempts": attempts, "summary": summarize(attempts)}


def summarize(attempts: list[dict]) -> dict:
    """Totals over the run, led by the attempt that was delivered (else the last one)."""
    main = next((a for a in attempts if a["state"] == "delivered"), attempts[-1] if attempts else None)
    profiled = [a for a in attempts if a["profiles"]]
    out = {"attempts": len(attempts), "profiles": sum(len(a["profiles"]) for a in attempts),
           "attempts_profiled": len(profiled)}
    if main and main["profiles"]:
        tracked = [p for p in main["profiles"] if p["profile_id"] in main["tracked_profile_ids"]]
        first, last = tracked[0]["total_ir"], tracked[-1]["total_ir"]
        out.update({
            "main_attempt": main["attempt"], "rounds": len(main["rounds"]),
            "counted_rounds": sum(1 for r in main["rounds"] if r["counts"]),
            "targets": [r["target"] for r in main["rounds"]],
            "total_ir_first": first, "total_ir_last": last,
            "total_ir_change_pct": round(100.0 * (last - first) / first, 1) if first else None,
            "stop_reached": bool(main["stop"] and main["stop"]["reached"]),
            "stop_reason": main["stop"] and main["stop"]["reason"],
        })
    return out


def one_line(pr: dict) -> str:
    s = pr["summary"]
    if not s.get("rounds") and not s["profiles"]:
        return f"{s['attempts']} attempt(s), never profiled"
    return (f"{s['profiles']} profiles, {s.get('rounds', 0)} rounds ({s.get('counted_rounds', 0)} counted), "
            f"total {s.get('total_ir_change_pct')}%, stop {'reached' if s.get('stop_reached') else 'not reached'}")


def from_archive(archive: Path) -> dict | None:
    """Same, from a run's workspace.tar.zst: extracts only the .cpph files it needs."""
    with tempfile.TemporaryDirectory() as tmp, tarfile.open(archive, "r:*") as tar:
        members = []
        for m in tar.getmembers():
            parts = Path(m.name).parts
            if len(parts) < 3 or parts[:2] != ("workspace", ".cpph") or not m.isfile():
                continue
            rest = parts[2:]
            if rest in [(k,) for k in _ARCHIVE_KEEP] or (
                    len(rest) == 4 and rest[0] == "attempts" and rest[2:] == ("profiles", "index.json")):
                members.append(m)
        if not members:
            return None
        tar.extractall(tmp, members=members, filter="data")
        return from_workspace(Path(tmp) / "workspace")
