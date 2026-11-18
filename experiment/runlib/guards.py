"""Pre-block guards for parallel batches (decision log 2026-11-18): subscription usage and login.

Usage. After every attempt, the newest rollout `rate_limits` snapshot is kept in a host state
file next to the golden image (`codex-rate-limits.json`; fake runs use
`codex-rate-limits.fake.json`, so they never affect real batches). Before each block, if any
window of the latest snapshot is above `usage_pause_percent` (85) used and its `resets_at` is
still in the future, the batch waits until then plus 30 s.

Login. Four parallel copies of one ChatGPT login must not refresh during a block: refresh tokens
rotate, so the first refresh would invalidate the other copies. Codex 0.167 refreshes when the
access token is within 5 minutes of expiry or `last_refresh` is more than 8 days old
(HOST.md). Before each block the guard requires both to stay clear for the whole block
(timeout plus a margin). Only expiry times are read from auth.json; nothing from it is printed,
logged, or stored.
"""

from __future__ import annotations

import base64
import json
import time
from datetime import datetime
from pathlib import Path

REFRESH_AGE_S = 8 * 24 * 3600     # codex-rs login: refresh when last_refresh is older than 8 days
EXPIRY_SKEW_S = 5 * 60            # ... or the access token is within 5 minutes of expiry
WINDOWS = ("primary", "secondary")


# --------------------------------------------------------------------------- usage


def state_path(state_dir: Path, fake: bool) -> Path:
    return state_dir / ("codex-rate-limits.fake.json" if fake else "codex-rate-limits.json")


def load_snapshot(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def record_snapshot(path: Path, snapshot: dict | None, source: str) -> bool:
    """Keep the newest snapshot (by its rollout timestamp). Returns True if it replaced the old one."""
    if not isinstance(snapshot, dict) or not snapshot.get("timestamp"):
        return False
    old = load_snapshot(path)
    if old and (old.get("snapshot") or {}).get("timestamp", "") >= snapshot["timestamp"]:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"snapshot": snapshot, "source": source, "recorded_at": time.time()}, indent=2) + "\n")
    tmp.replace(path)
    return True


def usage_wait(state: dict | None, pause_percent: float, now: float | None = None) -> dict | None:
    """None when the batch may proceed; otherwise {"until", "window", "used_percent", ...}."""
    now = time.time() if now is None else now
    snap = (state or {}).get("snapshot") or {}
    worst = None
    for key in WINDOWS:
        w = snap.get(key) or {}
        used, resets = w.get("used_percent"), w.get("resets_at")
        if isinstance(used, (int, float)) and isinstance(resets, (int, float)) and used > pause_percent and resets > now:
            cand = {"until": resets + 30, "window": key, "used_percent": used,
                    "window_minutes": w.get("window_minutes"), "resets_at": resets}
            if worst is None or cand["until"] > worst["until"]:
                worst = cand
    return worst


# --------------------------------------------------------------------------- login


def _jwt_exp(token: str) -> float | None:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        exp = json.loads(base64.urlsafe_b64decode(payload)).get("exp")
        return float(exp) if isinstance(exp, (int, float)) else None
    except (IndexError, ValueError, TypeError):
        return None


def login_runway(auth_path: Path, now: float | None = None) -> dict:
    """Seconds until Codex would refresh this login on its own. Reads expiry fields only."""
    now = time.time() if now is None else now
    try:
        d = json.loads(auth_path.read_bytes())
    except (OSError, ValueError):
        return {"ok": False, "reason": "auth file unreadable"}
    exp = _jwt_exp(((d.get("tokens") or {}).get("access_token")) or "")
    try:
        last = datetime.fromisoformat(str(d.get("last_refresh")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        last = None
    if exp is None or last is None:
        return {"ok": False, "reason": "no access-token expiry or last_refresh in the auth file"}
    until_expiry_refresh = exp - EXPIRY_SKEW_S - now
    until_age_refresh = last + REFRESH_AGE_S - now
    return {"ok": True, "runway_s": round(min(until_expiry_refresh, until_age_refresh)),
            "access_token_refresh_in_s": round(until_expiry_refresh), "age_refresh_in_s": round(until_age_refresh)}


def login_guard(auth_path: Path, block_s: float, now: float | None = None) -> dict:
    """{"ok": True, ...} if no copy of the login would refresh within block_s seconds."""
    r = login_runway(auth_path, now)
    if not r["ok"]:
        return r
    if r["runway_s"] < block_s:
        return {**r, "ok": False, "reason": f"Codex would refresh the login within {r['runway_s'] / 3600:.1f} h, "
                                            f"inside the next block ({block_s / 3600:.1f} h); run `codex login` first"}
    return r
