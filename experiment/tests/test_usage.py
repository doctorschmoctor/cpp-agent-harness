"""Token parsing and reconciliation, against rollouts written by the fake agent (rollout wire
format of codex-rs 0.167.0) and against hand-written edge cases."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from runlib import config, usage

FAKE = config.FAKE_AGENT_DIR / "fake_codex.py"
ARGV = ["exec", "--json", "-m", "gpt-6.1-terra", "-c", 'model_reasoning_effort="high"', "--sandbox", "workspace-write",
        "--disable", "memories", "--ignore-rules", "--color", "never"]


def run_fake(tmp_path, scenario, prompt="Make it faster.", resume=None, home_skills=()):
    fake_dir = tmp_path / "fake"
    if not fake_dir.exists():
        fake_dir.mkdir()
        shutil.copy2(FAKE, fake_dir / "fake_codex.py")
    (fake_dir / "scenario.json").write_text(json.dumps(scenario))
    ws, home, ch = tmp_path / "ws", tmp_path / "home", tmp_path / "codex-home"
    for d in (ws, home, ch):
        d.mkdir(exist_ok=True)
    (ws / "a.cpp").touch()
    for name in home_skills:
        sk = home / ".agents" / "skills" / name
        sk.mkdir(parents=True, exist_ok=True)
        (sk / "SKILL.md").write_text(f"---\nname: {name}\ndescription: test skill {name}\n---\nbody\n")
    argv = [sys.executable, str(fake_dir / "fake_codex.py"), *ARGV, "-C", str(ws)]
    argv += ["resume", resume, prompt] if resume else [prompt]
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "CODEX_HOME": str(ch)}
    out = tmp_path / ("resume.stdout" if resume else "agent.stdout")
    proc = subprocess.run(argv, env=env, capture_output=True, text=True)
    out.write_text(proc.stdout)
    return proc.returncode, out, ch / "sessions"


def test_main_and_subagent_threads_summed_and_reconciled(tmp_path):
    rc, out, sessions = run_fake(tmp_path, {"mode": "edit", "edit_path": "a.cpp", "subagent": True},
                                 prompt="$demo Make it faster.", home_skills=("demo",))
    assert rc == 0
    acct = usage.account(sessions, [out], config.pricing())
    assert acct["thread_count"] == 2 and acct["subagent_threads"] == 1
    main = acct["threads"][acct["main_thread_id"]]
    sub = next(t for t in acct["threads"].values() if t["role"] == "subagent")
    assert sub["parent_thread_id"] == acct["main_thread_id"]
    assert main["usage_method"] == "token_usage_record" and main["records_vs_token_count_consistent"]
    # The run total includes the subagent, the --json usage does not.
    for f in usage.USAGE_FIELDS:
        assert acct["total"][f] == main["usage"][f] + sub["usage"][f]
    assert acct["reconciliation"]["status"] == "match_cumulative"
    assert acct["served_models"] == ["gpt-6.1-terra"] and acct["model_deviations"] == []
    assert acct["subagent_calls"] == {"spawn_agent_rollout": 1, "spawn_agent_stream": 1, "subagent_threads": 1}
    assert acct["tool_calls"]["rollout_by_name"]["spawn_agent"] == 1
    assert acct["cost_estimate"]["usd"] > 0 and acct["cost_estimate"]["complete"]
    assert "ESTIMATE" in acct["cost_estimate"]["label"]
    # Activation evidence from the same rollouts.
    from runlib import activation
    act = activation.collect("pstack", usage.parse_threads(sessions), [usage.parse_stream(out)], None, None)
    assert act["skills_catalog"] == {"present": True, "skills": ["demo"], "blocks": 1}
    assert act["skill_injections"] == ["demo"] and act["skill_files_read"] == {"demo": ["SKILL.md"]}


def test_subagent_model_deviation_is_reported(tmp_path):
    _, out, sessions = run_fake(tmp_path, {"mode": "edit", "edit_path": "a.cpp", "subagent": True,
                                           "subagent_model": "gpt-6.1-mini"})
    acct = usage.account(sessions, [out], config.pricing())
    assert acct["served_models"] == ["gpt-6.1-mini", "gpt-6.1-terra"]
    assert [d["role"] for d in acct["model_deviations"]] == ["subagent"]


def test_resume_appends_to_thread_and_reconciles(tmp_path):
    rc, out1, sessions = run_fake(tmp_path, {"mode": "question", "edit_path": "a.cpp"})
    s1 = usage.parse_stream(out1)
    assert rc == 0 and s1["agent_messages"][-1].endswith("?")
    rc, out2, _ = run_fake(tmp_path, {"mode": "question", "edit_path": "a.cpp"}, prompt=config.RESUME_MESSAGE,
                           resume=s1["thread_id"])
    assert rc == 0
    acct = usage.account(sessions, [out1, out2], config.pricing())
    assert acct["thread_count"] == 1
    assert acct["reconciliation"]["status"] == "match_cumulative"
    assert acct["threads"][s1["thread_id"]]["responses"] == 4   # 2 before the question, 2 after the resume


def test_rate_limit_stream_and_snapshot(tmp_path):
    rc, out, sessions = run_fake(tmp_path, {"mode": "rate_limit", "edit_path": "a.cpp"})
    s = usage.parse_stream(out)
    assert rc == 1 and s["turns_failed"] == 1 and "usage limit" in s["errors"][0]["message"]
    acct = usage.account(sessions, [out], config.pricing())
    assert acct["rate_limits_last"]["rate_limit_reached_type"] == "rate_limit_reached"
    assert acct["reconciliation"]["status"] == "unavailable"


def line(typ, payload, ts="2026-11-17T00:00:00.000Z"):
    return json.dumps({"timestamp": ts, "type": typ, "payload": payload}) + "\n"


def write_rollout(d: Path, tid: str, lines: list[str]) -> Path:
    p = d / "2026" / "11" / "17" / f"rollout-2026-11-17T00-00-00-{tid}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(line("session_meta", {"id": tid, "session_id": tid, "source": "exec"}) + "".join(lines))
    return p


U = {"input_tokens": 100, "cached_input_tokens": 60, "cache_write_input_tokens": 0, "output_tokens": 10,
     "reasoning_output_tokens": 4, "total_tokens": 110}


def test_duplicate_response_records_counted_once(tmp_path):
    rec = line("token_usage_record", {"thread_id": "t", "response_id": "r1", "usage": U})
    write_rollout(tmp_path, "t", [rec, rec, line("token_usage_record", {"thread_id": "t", "response_id": "r2", "usage": U})])
    th = usage.thread_summary(usage.parse_threads(tmp_path)["t"])
    assert th["usage"]["input_tokens"] == 200 and th["responses"] == 2


def test_missing_fields_are_null_not_zero(tmp_path):
    partial = {k: v for k, v in U.items() if k != "reasoning_output_tokens"}
    write_rollout(tmp_path, "t", [line("token_usage_record", {"response_id": "r1", "usage": partial})])
    th = usage.thread_summary(usage.parse_threads(tmp_path)["t"])
    assert th["usage"]["reasoning_output_tokens"] is None and th["usage"]["input_tokens"] == 100


def test_thread_without_usage_is_unavailable_and_total_incomplete(tmp_path):
    write_rollout(tmp_path, "t", [])
    acct = usage.account(tmp_path, [], config.pricing())
    assert acct["total"]["input_tokens"] is None and acct["total_complete"] is False
    assert acct["threads_without_usage"] == ["t"]
    assert acct["cost_estimate"]["usd"] is None


def test_token_count_fallback_and_mismatch_detection(tmp_path):
    write_rollout(tmp_path, "t", [line("event_msg", {"type": "token_count", "info": {"total_token_usage": U}})])
    stream = tmp_path / "s.jsonl"
    stream.write_text(json.dumps({"type": "thread.started", "thread_id": "t"}) + "\n" +
                      json.dumps({"type": "turn.completed", "usage": {**{k: U[k] for k in usage.STREAM_FIELDS},
                                                                       "output_tokens": 11}}) + "\n")
    acct = usage.account(tmp_path, [stream], config.pricing())
    assert acct["threads"]["t"]["usage_method"] == "token_count_total"
    assert acct["reconciliation"]["status"] == "mismatch"
    assert acct["reconciliation"]["diff_vs_last"]["output_tokens"] == -1


def test_zstd_rollouts_are_read(tmp_path):
    from compression import zstd
    p = write_rollout(tmp_path, "t", [line("token_usage_record", {"response_id": "r1", "usage": U})])
    p.with_name(p.name + ".zst").write_bytes(zstd.compress(p.read_bytes()))
    p.unlink()
    assert usage.thread_summary(usage.parse_threads(tmp_path)["t"])["usage"]["output_tokens"] == 10


def test_long_context_tier_per_response(tmp_path):
    big = {**U, "input_tokens": 300_000, "cached_input_tokens": 0, "total_tokens": 300_010}
    write_rollout(tmp_path, "t", [line("token_usage_record", {"response_id": "r1", "usage": big})])
    c = usage.account(tmp_path, [], config.pricing())["cost_estimate"]
    assert c["usd"] == pytest.approx((300_000 * 2.0 + 10 * 7.5) / 1e6)
