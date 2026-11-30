import json

import pytest

from runlib import config, freeze, workspace


def test_workspace_is_deterministic_and_clean(tmp_path):
    a = workspace.create(tmp_path / "a")
    b = workspace.create(tmp_path / "b")
    assert a == b                                   # fixed author and date -> same commit
    assert not any(p.name.startswith("build") for p in (tmp_path / "a").iterdir())
    assert not (tmp_path / "a" / "AGENTS.md").exists()


def test_patch_excludes_state_and_build_and_sees_ignored_files(tmp_path):
    ws = tmp_path / "ws"
    base = workspace.create(ws)
    target = next(p for p in sorted((ws / "src").rglob("*.cpp")))
    target.write_text(target.read_text() + "// x\n")
    (ws / ".gitignore").write_text("*.local\n")
    (ws / "src" / "new.local").write_text("hidden?\n")
    (ws / ".cpph").mkdir()
    (ws / ".cpph" / "state.json").write_text("{}")
    (ws / "build").mkdir()
    (ws / "build" / "x.o").write_text("obj")
    patch, changed = workspace.make_patch(ws, [".cpph"])
    rel = target.relative_to(ws).as_posix()
    assert changed == sorted([rel, ".gitignore", "src/new.local"])
    assert b"// x" in patch and b".cpph" not in patch
    files, _ = workspace.snapshot(ws, [".cpph"])
    assert workspace.tree_sha256(files) != base["tree_sha256"]


def test_freeze_detects_changes(tmp_path, monkeypatch):
    # Other workstreams edit benchmark/ concurrently; pin one computation of the tree so the test
    # checks detection logic, not their edits.
    settings = {"timeout_s": 3600, "seed": 1}
    snap = freeze.compute(settings)
    monkeypatch.setattr(freeze, "compute", lambda s: {**snap, "settings": s})
    path = tmp_path / "FREEZE.json"
    freeze.write(settings, path)
    assert freeze.check(settings, path) == []
    assert freeze.check({**settings, "timeout_s": 60}, path) == ["settings.timeout_s"]
    rec = json.loads(path.read_text())
    rec["benchmark"]["files"]["cpp-project/README.md"] = "0" * 64
    rec["prompts"]["T01"]["cpph"] = "f" * 64
    path.write_text(json.dumps(rec))
    d = freeze.check(settings, path)
    assert "benchmark.files.cpp-project/README.md" in d and "prompts.T01.cpph" in d
    assert freeze.check(settings, tmp_path / "missing.json")[0].startswith("experiment/FREEZE.json does not exist")


def test_freeze_diff_is_recursive():
    assert freeze.diff({"a": {"b": 1, "c": 2}}, {"a": {"b": 1, "c": 3}, "d": 0}) == ["a.c", "d"]


def test_workspace_archive_roundtrip(tmp_path):
    from runlib import execute
    run_dir = tmp_path / "run"
    ws = run_dir / "workspace"
    base = workspace.create(ws)
    (ws / ".cpph").mkdir()
    (ws / ".cpph" / "state.json").write_text("{}")
    rec = execute.archive_workspace(run_dir)
    assert not ws.exists() and (run_dir / "workspace.tar.zst").is_file() and rec["files"] > 100
    out = execute.extract_workspace(run_dir, tmp_path / "x")
    files, _ = workspace.snapshot(out, [".cpph"])
    assert workspace.tree_sha256(files) == base["tree_sha256"]
    assert (out / ".git" / "HEAD").is_file() and (out / ".cpph" / "state.json").is_file()


def test_every_condition_gets_the_same_git_writable_rule(tmp_path):
    from runlib import conditions
    for c in config.ALL_CONDITIONS:
        ws = tmp_path / c / "workspace"
        rec = conditions.materialize(c, tmp_path / c, ws)
        assert rec["argv"][-2:] == ["-c", f'sandbox_workspace_write.writable_roots=["{ws}/.git"]']
        assert "{workspace}" not in " ".join(rec["argv"])
