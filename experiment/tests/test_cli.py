"""The CLI refuses real runs without the owner's go-ahead, and `final` refuses without a freeze."""

import pytest

import run
from runlib import config, execute


@pytest.fixture
def no_batches(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("run_batch must not be called")
    monkeypatch.setattr(execute, "run_batch", boom)


def test_smoke_refuses_real_agent_without_owner_confirmation(no_batches, capsys):
    assert run.main(["smoke", "--seed", "1"]) == 2
    out = capsys.readouterr()
    assert "5 runs" in out.out and "timeout_s=3600" in out.out
    assert "--confirmed-by-owner" in out.err


def test_one_refuses_real_agent_without_owner_confirmation(no_batches):
    assert run.main(["one", "--task", "T01", "--condition", "cpph"]) == 2


def test_dry_run_needs_no_flag(no_batches, capsys):
    assert run.main(["smoke", "--dry-run", "--seed", "1"]) == 0
    assert "----- prompt T01 / cpph" in capsys.readouterr().out


def test_final_refuses_without_freeze(no_batches, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(config, "FREEZE_PATH", tmp_path / "FREEZE.json")
    assert run.main(["final", "--confirmed-by-owner"]) == 2
    assert "FREEZE.json is missing" in capsys.readouterr().err


def test_final_has_no_fake_agent_flag():
    with pytest.raises(SystemExit):
        run.main(["final", "--fake-agent", "edit"])
