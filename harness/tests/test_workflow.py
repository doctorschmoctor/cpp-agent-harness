import json
import shutil

import pytest
from conftest import git, make_goal, make_ready, rejects, wt

from cpph import snapshot
from cpph.model import TRANSITIONS, State, next_state


def events(h, name):
    return [e for e in h.store.audit_events() if e["event"] == name]


# ------------------------------------------------------------ happy path
def test_passing_check_review_deliver(opened, repo):
    head = git(repo, "rev-parse", "HEAD")
    snap = make_ready(opened)
    out = opened.deliver(snap)
    assert out["state"] == "delivered" and out["written"] == ["src/flag.txt"]
    assert (repo / "src/flag.txt").read_text() == "pass\n"
    assert git(repo, "rev-parse", "HEAD") == head  # no commit
    assert git(repo, "status", "--porcelain") == "M src/flag.txt"
    assert snapshot.tree_hash(repo, opened.store.load_config()["snapshot_exclude"]) == snap
    ev = opened.store.load_state()["attempts"]["A1"]["evidence"][0]
    assert ev["snapshot"] == snap and ev["steps"][0]["exit_code"] == 0 and ev["criteria"] == ["C1"]


def test_failing_check_records_evidence_and_stays_open(opened):
    out = opened.check_run("flag")
    assert out["passed"] is False and out["state"] == "open"
    assert out["evidence"]["steps"][0]["exit_code"] == 1
    assert {"kind": "check_fail", "check": "flag"} in out["blockers"]
    assert events(opened, "check_result")[-1]["passed"] is False


def test_unknown_check_rejected(opened):
    rejects("unknown_check", opened.check_run, "nope")


# ------------------------------------------------------- stale evidence
def test_edit_after_pass_makes_evidence_stale(opened):
    (wt(opened) / "src/flag.txt").write_text("pass\n")
    assert opened.check_run("flag")["state"] == "verified"
    (wt(opened) / "src/stats.cpp").write_text("// changed\n")
    st = opened.status()["active_attempt"]
    assert st["state"] == "open"
    assert st["readiness"]["checks"]["flag"]["status"] == "missing"
    inv = events(opened, "transition")[-1]
    assert inv["trigger"] == "invalidate" and inv["reason"] == "snapshot_changed"


def test_edit_after_ready_invalidates_readiness(opened):
    snap = make_ready(opened)
    (wt(opened) / "include/stats.hpp").write_text("#pragma once\n")
    err = rejects("not_ready", opened.deliver, snap)
    assert err.details["state"] == "open"


def test_reverting_to_checked_content_restores_evidence(opened):
    snap = make_ready(opened)
    f = wt(opened) / "src/stats.cpp"
    original = f.read_text()
    f.write_text("// tmp\n")
    assert opened.status()["active_attempt"]["state"] == "open"
    f.write_text(original)
    assert opened.status()["active_attempt"]["state"] == "ready"
    assert opened.deliver(snap)["state"] == "delivered"


def test_untracked_and_ignored_files_change_hash(repo):
    ex = ["/.git", "/.cpph", "/build"]
    base = snapshot.tree_hash(repo, ex)
    (repo / "src/new_helper.hpp").write_text("// untracked\n")
    h1 = snapshot.tree_hash(repo, ex)
    assert h1 != base
    (repo / "src/config.local").write_text("x")  # git-ignored by *.local
    assert git(repo, "check-ignore", "src/config.local")
    h2 = snapshot.tree_hash(repo, ex)
    assert h2 != h1
    (repo / "build").mkdir()
    (repo / "build/out.o").write_text("obj")  # excluded build dir
    assert snapshot.tree_hash(repo, ex) == h2
    (repo / "src/flag.txt").chmod(0o755)  # mode is content
    assert snapshot.tree_hash(repo, ex) != h2


def test_untracked_file_in_attempt_invalidates(opened):
    (wt(opened) / "src/flag.txt").write_text("pass\n")
    assert opened.check_run("flag")["state"] == "verified"
    (wt(opened) / "src/extra.hpp").write_text("// new untracked file\n")
    assert opened.status()["active_attempt"]["state"] == "open"


def test_check_that_mutates_snapshot_is_not_evidence(h):
    h.goal_set(make_goal(checks=[{"id": "flag", "steps": ["scripts/check.sh"], "criteria": ["C1"]},
                                 {"id": "mut", "steps": ["scripts/mutate.sh"], "criteria": ["C1"]}]))
    h.attempt_open("tester")
    (wt(h) / "src/flag.txt").write_text("pass\n")
    out = h.check_run("mut")
    assert out["evidence"]["check_mutated_snapshot"] and not out["passed"]


# ------------------------------------------------------ review, deliver
def test_missing_review_blocks_deliver(opened):
    (wt(opened) / "src/flag.txt").write_text("pass\n")
    out = opened.check_run("flag")
    assert out["state"] == "verified" and out["blockers"] == [{"kind": "review_missing"}]
    rejects("not_ready", opened.deliver, out["evidence"]["snapshot"])


def test_review_requires_evidence_and_diff(opened):
    snap = opened.diff()["snapshot"]
    rejects("missing_evidence", opened.review_record, "bot", "automated", snap, "approve", "x")
    (wt(opened) / "src/flag.txt").write_text("pass\n")
    snap = opened.check_run("flag")["evidence"]["snapshot"]
    rejects("diff_not_viewed", opened.review_record, "bot", "automated", snap, "approve", "x")
    opened.diff()
    rejects("snapshot_mismatch", opened.review_record, "bot", "automated", "0" * 64, "approve", "x")
    rejects("bad_argument", opened.review_record, "bot", "robot", snap, "approve", "x")
    out = opened.review_record("bot", "automated", snap, "reject", "needs work")
    assert out["state"] == "verified" and out["blockers"] == [{"kind": "review_rejected"}]
    assert opened.review_record("bot", "automated", snap, "approve", "ok")["review"]["kind"] == "automated"


def test_snapshot_mismatch_at_deliver(opened):
    make_ready(opened)
    rejects("snapshot_mismatch", opened.deliver, "f" * 64)


def test_checkout_modified_outside_attempt_blocks_deliver(opened, repo):
    snap = make_ready(opened)
    (repo / "src/stats.cpp").write_text("// edited in the original checkout\n")
    rejects("checkout_modified", opened.deliver, snap)
    assert opened.store.load_state()["attempts"]["A1"]["state"] == "ready"


def test_out_of_scope_edit_blocks_verification(opened):
    (wt(opened) / "src/flag.txt").write_text("pass\n")
    (wt(opened) / "docs/notes.md").write_text("changed\n")
    out = opened.check_run("flag")
    assert out["passed"] and out["state"] == "open"
    assert {"kind": "out_of_scope", "paths": ["docs/notes.md"]} in out["blockers"]


def test_deliver_propagates_deletions_and_new_files(opened, repo):
    w = wt(opened)
    (w / "src/flag.txt").write_text("pass\n")
    (w / "src/stats.cpp").unlink()
    (w / "src/fast_stats.cpp").write_text("// new\n")
    opened.check_run("flag")
    snap = opened.diff()["snapshot"]
    opened.review_record("bot", "automated", snap, "approve", "ok")
    out = opened.deliver(snap)
    assert out["deleted"] == ["src/stats.cpp"] and "src/fast_stats.cpp" in out["written"]
    assert not (repo / "src/stats.cpp").exists() and (repo / "src/fast_stats.cpp").exists()


def test_attempt_cannot_open_from_dirty_checkout(h, repo):
    h.goal_set(make_goal())
    (repo / "src/stats.cpp").write_text("// dirty\n")
    err = rejects("checkout_dirty", h.attempt_open, "tester")
    assert err.details["changes"]["modified"] == ["src/stats.cpp"]
    assert not (repo / ".cpph/worktrees/A1").exists()  # rolled back


def test_attempt_worktree_is_isolated_from_checkout(opened, repo):
    (wt(opened) / "src/stats.cpp").write_text("// attempt edit\n")
    assert "attempt edit" not in (repo / "src/stats.cpp").read_text()
    assert git(repo, "status", "--porcelain") == ""  # .cpph is excluded via info/exclude
    att = opened.store.load_state()["attempts"]["A1"]
    assert att["base_commit"] == git(repo, "rev-parse", "HEAD") == git(wt(opened), "rev-parse", "HEAD")
    assert git(wt(opened), "branch", "--show-current") == "cpph/A1"
    # git inside the attempt operates on the attempt's own repository, never the checkout
    git(wt(opened), "checkout", "--", "src/stats.cpp")
    git(wt(opened), "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-qam", "agent commit", "--allow-empty")
    assert git(repo, "rev-parse", "HEAD") == att["base_commit"] and git(repo, "branch", "--list", "cpph/*") == ""
    assert att["assignee"] == "tester" and att["prompt"] == "fixture prompt"


# -------------------------------------------- disallowed commands
def test_disallowed_commands(opened):
    rejects("disallowed_command", opened.exec, ["python3", "-c", "print(1)"])
    rejects("disallowed_command", opened.exec, ["cmake", "-E", "rm", "-rf", "src"])
    rejects("disallowed_command", opened.exec, ["scripts/../../../x"])
    rejects("disallowed_command", opened.exec, ["/bin/sh", "-c", "true"])
    for step in ("sh -c 'true'", "cmake -P x.cmake"):
        err = rejects("invalid_goal", opened.goal_amend,
                      make_goal(checks=[{"id": "x", "steps": [step], "criteria": ["C1"]}]), "try")
        assert "allow" in err.message or "denied" in err.message
    assert len(events(opened, "rejected")) >= 6
    assert opened.exec(["scripts/check.sh"])["exit_code"] == 1  # allowed, recorded, not evidence
    assert opened.store.load_state()["attempts"]["A1"]["evidence"] == []


# ------------------------------------------- attempts and cleanup
def test_failed_attempt_and_new_attempt(opened):
    opened.check_run("flag")
    rejects("attempt_active", opened.attempt_open, "tester")
    assert opened.attempt_fail("approach did not work")["state"] == "failed"
    rejects("no_attempt", opened.check_run, "flag")
    rejects("attempt_closed", opened.deliver, "0" * 64, attempt_id="A1")
    out = opened.attempt_open("tester", "second try")
    assert out["attempt"] == "A2" and out["state"] == "open"


def test_worktree_cleanup(opened, repo):
    path = wt(opened)
    rejects("attempt_active", opened.attempt_cleanup, "A1")
    opened.attempt_fail("give up")
    assert opened.attempt_cleanup("A1")["worktree_removed"]
    assert not path.exists()
    assert git(repo, "worktree", "list").count("\n") == 0
    assert opened.attempt_cleanup("A1")["worktree_removed"]  # idempotent
    assert len(events(opened, "worktree_removed")) == 1


def test_cleanup_after_delivery_keeps_delivered_files(opened, repo):
    opened.deliver(make_ready(opened))
    opened.attempt_cleanup("A1")
    assert (repo / "src/flag.txt").read_text() == "pass\n"


# ------------------------------------------------ state machine
def test_transition_table_rejects_illegal_events():
    from cpph.errors import HarnessError
    for state in State:
        for event in ("verify", "review_approved", "invalidate", "review_revoked", "deliver", "fail"):
            if (state, event) in TRANSITIONS:
                assert next_state(state, event) == TRANSITIONS[(state, event)]
            else:
                with pytest.raises(HarnessError) as ei:
                    next_state(state, event)
                assert ei.value.code == "illegal_transition"
    assert not any(s in (State.DELIVERED, State.FAILED) for s, _ in TRANSITIONS)


def test_illegal_operations(h, opened):
    rejects("not_ready", opened.deliver, "0" * 64)  # open -> deliver
    opened.deliver(make_ready(opened))
    rejects("attempt_closed", opened.attempt_fail, "x", attempt_id="A1")  # delivered is terminal
    rejects("no_attempt", opened.diff)


def test_attempt_requires_goal(h):
    rejects("no_goal", h.attempt_open, "tester")


# ------------------------------------------------------- goal rules
def test_goal_schema_and_semantics(h):
    rejects("invalid_goal", h.goal_set, {"task_id": "X"})
    rejects("invalid_goal", h.goal_set, make_goal(extra=1))
    rejects("invalid_goal", h.goal_set, make_goal(checks=[{"id": "a", "steps": ["scripts/check.sh"], "criteria": ["C9"]}]))
    rejects("invalid_goal", h.goal_set, make_goal(
        acceptance_criteria=[{"id": "C1", "description": "a"}, {"id": "C2", "description": "b"}]))  # C2 uncovered
    rejects("invalid_goal", h.goal_set, make_goal(scope=["../elsewhere/**"]))
    assert h.goal_set(make_goal())["goal_version"] == 1
    assert h.goal_set(make_goal(summary="reworded before any evidence"))["goal_version"] == 2


def test_criteria_change_after_evidence(opened):
    (wt(opened) / "src/flag.txt").write_text("pass\n")
    assert opened.check_run("flag")["state"] == "verified"
    new = make_goal(acceptance_criteria=[{"id": "C1", "description": "a stricter criterion"}])
    rejects("goal_locked", opened.goal_set, new)
    rejects("reason_required", opened.goal_amend, new, "  ")
    out = opened.goal_amend(new, "criterion was too weak")
    assert out["goal_version"] == 2 and out["invalidated_evidence"] == ["E1"]
    st = opened.status()["active_attempt"]
    assert st["state"] == "open" and st["readiness"]["checks"]["flag"]["status"] == "missing"
    amend = events(opened, "goal_amended")[-1]
    assert amend["reason"] == "criterion was too weak" and amend["old"]["acceptance_criteria"][0]["description"] == "flag check passes"
    inv = [e for e in events(opened, "transition") if e["trigger"] == "invalidate"][-1]
    assert inv["reason"] == "goal_amended"


# ------------------------------------------------------ audit, config
def test_audit_chain_detects_tampering(opened):
    opened.check_run("flag")
    assert opened.audit_tail()["integrity"]["intact"]
    lines = opened.store.audit_path.read_text().splitlines()
    ev = json.loads(lines[2])
    ev["event"] = "edited"
    lines[2] = json.dumps(ev, sort_keys=True)
    opened.store.audit_path.write_text("\n".join(lines) + "\n")
    integ = opened.store.verify_audit()
    assert not integ["intact"] and integ["first_bad_line"] == 3


def test_config_change_is_rejected(opened):
    cfg = opened.store.load_config()
    cfg["allowlist"].append({"program": "python3"})
    opened.store.write_json(opened.store.config_path, cfg)
    rejects("config_changed", opened.check_run, "flag")


def test_required_checks_must_pass_in_declared_order(h):
    h.goal_set(make_goal(
        acceptance_criteria=[{"id": "C1", "description": "a"}, {"id": "C2", "description": "b"}],
        checks=[{"id": "first", "steps": ["scripts/check.sh"], "criteria": ["C1"]},
                {"id": "second", "steps": ["scripts/check.sh"], "criteria": ["C2"]}]))
    h.attempt_open("tester")
    (wt(h) / "src/flag.txt").write_text("pass\n")
    h.check_run("second")
    out = h.check_run("first")  # e.g. test before build: may have used stale build outputs
    assert out["state"] == "open" and out["blockers"][0]["kind"] == "check_order"
    out = h.check_run_all()
    assert out["state"] == "verified" and [r["check"] for r in out["results"]] == ["first", "second"]


def test_check_timeout_kills_process_tree_and_fails(h):
    import time
    h.goal_set(make_goal(checks=[{"id": "flag", "steps": ["scripts/slow.sh"], "criteria": ["C1"], "timeout_s": 1}]))
    h.attempt_open("tester")
    (wt(h) / "src/flag.txt").write_text("pass\n")
    t0 = time.monotonic()
    out = h.check_run("flag")
    assert time.monotonic() - t0 < 10
    step = out["evidence"]["steps"][0]
    assert not out["passed"] and step["timed_out"] and step["exit_code"] is None
    assert "PATH" in step["env"]


def test_wrapper_commands_check_the_wrapped_program(tmp_path):
    from cpph.commands import check_allowed
    from cpph.model import DEFAULT_CONFIG
    allow = DEFAULT_CONFIG["allowlist"]
    for argv in (["valgrind", "--tool=massif", "python3", "-c", "1"],
                 ["valgrind", "valgrind", "python3"],
                 ["heaptrack", "-o", "build/x", "sh", "-c", "true"],
                 ["valgrind", "--leak-check=full"]):
        rejects("disallowed_command", check_allowed, argv, tmp_path, allow)
    exe = tmp_path / "build" / "app"
    exe.parent.mkdir()
    exe.write_text("")
    if shutil.which("heaptrack"):
        assert check_allowed(["heaptrack", "-o", "out", "build/app"], tmp_path, allow).endswith("heaptrack")
    if shutil.which("valgrind"):
        assert check_allowed(["valgrind", "--tool=callgrind", "--callgrind-out-file=build/cg.out", "build/app"],
                             tmp_path, allow).endswith("valgrind")
    if shutil.which("callgrind_annotate"):
        assert check_allowed(["callgrind_annotate", "build/cg.out"], tmp_path, allow).endswith("callgrind_annotate")
