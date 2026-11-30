"""cpph-nostop (the stop-rule ablation), the ablation command, and profile_rounds.json."""

import json
import sys
import tarfile

import run
from runlib import conditions, config, execute, profile_rounds, prompts

sys.path.insert(0, str(config.REPO_ROOT / "harness"))
from cpph.model import validate_config  # noqa: E402


def test_nostop_changes_only_the_enforcement_sentence():
    text = (config.SKILL_DIR / "SKILL.md").read_text()
    out = conditions.nostop_skill(text)
    assert out != text and "deliver` does not wait for it" in out
    assert out.replace("The stop rule is advice: `deliver` does not wait for it.", "") == \
        text.replace(conditions.NOSTOP_SKILL_EDITS[0][0], "")


def test_cpph_and_nostop_materialize_with_the_same_prompt_and_different_stop_rule(tmp_path):
    recs = {}
    for c in config.CPPH_CONDITIONS:
        ws = tmp_path / c / "workspace"
        recs[c] = conditions.materialize(c, tmp_path / c, ws)
        assert recs[c]["prompt_prefix"] == config.CPPH_PREFIX and recs[c]["state_paths"] == [".cpph"]
    cpph_cfg = (tmp_path / "cpph" / config.CPPH_GUEST_DIRNAME / "init-config.json").read_bytes()
    assert cpph_cfg == config.CPPH_INIT_CONFIG.read_bytes()  # cpph unchanged from final-1
    nostop_cfg = json.loads((tmp_path / "cpph-nostop" / config.CPPH_GUEST_DIRNAME / "init-config.json").read_text())
    assert nostop_cfg == {**json.loads(cpph_cfg), "profile_stop": {"enforce": False}}
    validate_config(nostop_cfg)
    skill = tmp_path / "cpph-nostop" / "home" / ".agents" / "skills" / "cpp-perf" / "SKILL.md"
    assert "does not wait for it" in skill.read_text()
    assert recs["cpph"]["baseline"]["skill_sha256"] != recs["cpph-nostop"]["baseline"]["skill_sha256"]
    for t in config.FINAL_TASKS:
        assert prompts.build(t, "cpph").text == prompts.build(t, "cpph-nostop").text


def test_ablation_dry_run(capsys):
    assert run.main(["ablation", "--dry-run", "--seed", "3"]) == 0
    out = capsys.readouterr().out
    assert "32 runs = 8 tasks x 2 conditions x 2 repeats" in out and "cpph-nostop" in out
    assert run.main(["ablation", "--dry-run", "--seed", "3", "--tasks", "T05", "--repeats", "1"]) == 0
    assert "2 runs = 1 tasks x 2 conditions x 1 repeats" in capsys.readouterr().out


def test_ablation_refuses_real_runs_without_owner_confirmation(monkeypatch):
    monkeypatch.setattr(execute, "run_batch", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    assert run.main(["ablation", "--tasks", "T05", "--seed", "1"]) == 2


def _prof(pid, snap, total, *rows):
    return {"profile_id": pid, "snapshot": snap, "argv": ["build/bench"], "total_ir": total,
            "in_scope": [{"function": f, "own_ir": o, "share_pct": 100.0 * o / total} for f, o in rows]}


def _cpph_workspace(root, enforce=True):
    ws = root / "workspace"
    d = ws / ".cpph" / "attempts" / "A1" / "profiles"
    d.mkdir(parents=True)
    (ws / ".cpph" / "state.json").write_text(json.dumps(
        {"attempts": {"A1": {"state": "delivered", "delivered": {"snapshot": "s3"}}}}))
    (ws / ".cpph" / "config.json").write_text(json.dumps({"profile_stop": {"enforce": enforce}}))
    index = [_prof("P1", "s1", 1000, ("slow", 700), ("other", 100)),
             _prof("P2", "s2", 400, ("other", 100), ("slow", 100)),
             _prof("P3", "s3", 345, ("slow", 15), ("other", 5))]  # all under 5%: stop
    (d / "index.json").write_text(json.dumps(index))
    (ws / ".cpph" / "worktrees" / "A1" / "build").mkdir(parents=True)
    (ws / ".cpph" / "worktrees" / "A1" / "build" / "big.o").write_bytes(b"x" * 100)
    return ws


def test_profile_rounds_from_workspace(tmp_path):
    pr = profile_rounds.from_workspace(_cpph_workspace(tmp_path))
    s = pr["summary"]
    assert pr["rule"] == {"stop_gain_pct": 10.0, "min_target_pct": 5.0, "enforce": True}
    assert s["rounds"] == 2 and s["counted_rounds"] == 2 and s["targets"] == ["slow", "other"]
    assert s["total_ir_change_pct"] == -65.5 and s["stop_reached"]
    assert pr["attempts"][0]["last_tracked_profile_is_delivered"]
    assert "3 profiles, 2 rounds (2 counted), total -65.5%, stop reached" == profile_rounds.one_line(pr)
    assert profile_rounds.from_workspace(tmp_path / "nothing") is None


def test_profile_rounds_from_archive_reads_only_cpph_state(tmp_path):
    ws = _cpph_workspace(tmp_path, enforce=False)
    (ws / "src").mkdir()
    (ws / "src" / "a.cpp").write_text("int x;")
    run_dir = tmp_path / "run"
    (run_dir / "workspace").mkdir(parents=True)
    import shutil
    shutil.copytree(ws, run_dir / "workspace", dirs_exist_ok=True)
    execute.archive_workspace(run_dir)
    with tarfile.open(run_dir / execute.WORKSPACE_ARCHIVE, "r:*") as tar:
        assert any(n.endswith("big.o") for n in tar.getnames())
    pr = profile_rounds.from_archive(run_dir / execute.WORKSPACE_ARCHIVE)
    assert pr["rule"]["enforce"] is False and pr["summary"]["profiles"] == 3


def test_profile_rounds_command(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config, "RESULTS", tmp_path)
    run_dir = tmp_path / "b" / "runs" / "T05-cpph-r1-a1"
    shutil_ws = _cpph_workspace(tmp_path / "src")
    import shutil
    shutil.copytree(shutil_ws, run_dir / "workspace")
    execute.archive_workspace(run_dir)
    (tmp_path / "b" / "runs" / "T05-none-r1-a1").mkdir()
    assert run.main(["profile-rounds", "--batch", "b"]) == 0
    out = capsys.readouterr().out
    assert "2 rounds (2 counted)" in out and "no workspace archive" in out
    assert (run_dir / profile_rounds.FILENAME).is_file()
    assert run.main(["profile-rounds", "--batch", "b"]) == 0
    assert "exists" in capsys.readouterr().out
