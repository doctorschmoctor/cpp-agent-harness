import base64
import json
import threading
import time
from pathlib import Path

from runlib import execute, guards, notify, schedule


def _jwt(exp: float) -> str:
    def b64(obj):
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    return f"{b64({'alg': 'none'})}.{b64({'exp': int(exp), 'iat': int(exp) - 864000})}.sig"


def _auth(tmp_path: Path, exp: float, last_refresh_ago_s: float, now: float) -> Path:
    from datetime import datetime, timezone
    lr = datetime.fromtimestamp(now - last_refresh_ago_s, timezone.utc).isoformat().replace("+00:00", "Z")
    p = tmp_path / "auth.json"
    p.write_text(json.dumps({"tokens": {"access_token": _jwt(exp), "refresh_token": "r" * 40}, "last_refresh": lr}))
    return p


def test_usage_wait_only_above_threshold_and_before_reset():
    now = 1_000_000.0
    snap = lambda used, resets: {"snapshot": {"timestamp": "t", "primary": {"used_percent": used, "resets_at": resets},
                                              "secondary": {"used_percent": 10, "resets_at": now + 9e5}}}
    assert guards.usage_wait(snap(85, now + 100), 85, now) is None          # not above 85
    assert guards.usage_wait(snap(90, now - 1), 85, now) is None            # already reset
    w = guards.usage_wait(snap(90, now + 100), 85, now)
    assert w["window"] == "primary" and w["until"] == now + 130
    assert guards.usage_wait(None, 85, now) is None


def test_record_snapshot_keeps_newest(tmp_path):
    p = tmp_path / "rl.json"
    assert guards.record_snapshot(p, {"timestamp": "2026-11-18T10:00:00Z", "primary": {}}, "a")
    assert not guards.record_snapshot(p, {"timestamp": "2026-11-18T09:00:00Z", "primary": {}}, "b")
    assert guards.record_snapshot(p, {"timestamp": "2026-11-18T11:00:00Z", "primary": {}}, "c")
    assert not guards.record_snapshot(p, None, "d")
    assert guards.load_snapshot(p)["source"] == "c"


def test_login_guard(tmp_path):
    now = time.time()
    fresh = _auth(tmp_path, now + 10 * 86400, 3600, now)
    assert guards.login_guard(fresh, 5400, now)["ok"]
    old = _auth(tmp_path, now + 10 * 86400, 8 * 86400 - 3000, now)       # 8-day refresh within the block
    g = guards.login_guard(old, 5400, now)
    assert not g["ok"] and "codex login" in g["reason"]
    expiring = _auth(tmp_path, now + 3000, 60, now)                         # token expiry within the block
    assert not guards.login_guard(expiring, 5400, now)["ok"]
    (tmp_path / "bad.json").write_text("{}")
    assert not guards.login_guard(tmp_path / "bad.json", 5400, now)["ok"]


def test_login_guard_never_returns_token_material(tmp_path):
    now = time.time()
    p = _auth(tmp_path, now + 10 * 86400, 60, now)
    assert "r" * 40 not in json.dumps(guards.login_guard(p, 5400, now))


def test_resume_file_ends_wait(tmp_path, monkeypatch):
    batch = execute.Batch("b", "one", ["T01"], ["none"], 1, 0)
    monkeypatch.setattr(execute.config, "RESULTS", tmp_path)
    batch.dir.mkdir(parents=True)
    s = execute.Settings(resume_poll_s=0.05)
    events = []
    threading.Timer(0.3, lambda: (batch.dir / "RESUME").write_text("")).start()
    t0 = time.time()
    how = execute.wait_until(batch, time.time() + 60, "test", events, s, log=lambda *a: None)
    assert how == "resume_file" and time.time() - t0 < 5 and not (batch.dir / "RESUME").exists()
    assert [e["event"] for e in events] == ["pause", "resume"]
    assert execute.wait_until(batch, time.time() + 0.1, "short", [], s, log=lambda *a: None) == "elapsed"


def test_notifications_disabled_in_tests():
    rec = notify.send("t", "m")
    assert rec["sent"] is False and "skipped" in rec


def test_blocks_group_one_task_per_block():
    slots = schedule.build(["T02", "T04"], ["none", "cpph", "pstack", "superpowers"], 1, 3)
    bl = schedule.blocks(slots)
    assert [len(b) for b in bl] == [4, 4] and all(len({s.task for s in b}) == 1 for b in bl)
