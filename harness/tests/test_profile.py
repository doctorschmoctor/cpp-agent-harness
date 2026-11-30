import shutil
import textwrap
from pathlib import Path

import pytest
from conftest import TEST_CONFIG, make_goal, make_ready, rejects, wt

from cpph.profile import StopRule, parse_callgrind, rank, rounds_of, stop_state, summary, tracked_history
from cpph.service import Harness

CALLGRIND = textwrap.dedent("""\
    version: 1
    creator: callgrind-3.22.0
    positions: line
    events: Ir
    summary: 1000

    ob=(1) /w/build/app
    fl=(1) /w/src/work.cpp
    fn=(1) run()
    10 20
    cfl=(1)
    cfn=(2) heavy()
    calls=1 30
    11 700
    cfn=(3) light()
    calls=1 40
    12 100
    fn=(2)
    30 600
    cfl=(2) /usr/lib/libc.so
    cfn=(4) memcpy
    calls=5 0
    31 100
    fn=(3)
    40 100
    fl=(3) /w/tools/main.cpp
    fn=(5) main
    1 0
    cfl=(1)
    cfn=(1)
    calls=1 10
    2 820
    """)


def test_own_cost_excludes_in_scope_callees_and_keeps_library_calls():
    total, funcs = parse_callgrind(CALLGRIND)
    assert total == 1000
    assert funcs["heavy()"].self_ir == 600 and funcs["heavy()"].calls == {"memcpy": 100}
    rows = rank(funcs, Path("/w"), ["src/**"], total)
    assert [(r["function"], r["own_ir"]) for r in rows] == [("heavy()", 700), ("light()", 100), ("run()", 20)]
    assert rows[0]["share_pct"] == 70.0 and rows[2]["inclusive_ir"] == 820


def test_function_starting_in_inlined_header_is_still_in_scope():
    text = CALLGRIND.replace("fn=(3)\n40 100\n", "fl=(9) /usr/include/c++/13/charconv\nfn=(3)\n5 60\nfi=(1)\n40 40\n")
    total, funcs = parse_callgrind(text)
    assert funcs["light()"].files == {"/usr/include/c++/13/charconv", "/w/src/work.cpp"}
    rows = {r["function"]: r for r in rank(funcs, Path("/w"), ["src/**"], total)}
    assert rows["light()"]["own_ir"] == 100 and rows["light()"]["files"] == ["src/work.cpp"]
    assert rows["run()"]["own_ir"] == 20


def test_no_debug_info_means_no_scope_match():
    total, funcs = parse_callgrind(CALLGRIND.replace("/w/src/work.cpp", "???"))
    assert rank(funcs, Path("/w"), ["src/**"], total) == []


def prof(pid, total, *rows):
    return {"profile_id": pid, "total_ir": total,
            "in_scope": [{"function": f, "own_ir": own, "share_pct": 100.0 * own / total} for f, own in rows]}


def test_round_counts_when_total_drops_by_half_the_target():
    p1 = prof("P1", 1000, ("heavy", 600), ("light", 100))
    moved = rounds_of([p1, prof("P2", 990, ("light", 100))])[0]  # target inlined away, little saved
    assert moved["target"] == "heavy" and not moved["counts"] and moved["total_change_pct"] == -1.0
    real = rounds_of([p1, prof("P2", 650, ("heavy", 250), ("light", 100))])[0]
    assert real["counts"] and real["saved_ir"] == 350


def test_failed_round_rotates_the_target_and_stop_needs_every_big_function_tried():
    p1 = prof("P1", 1000, ("lump", 450), ("convert", 400), ("small", 30))
    p2 = prof("P2", 980, ("lump", 430), ("convert", 400), ("small", 30))
    p3 = prof("P3", 970, ("lump", 420), ("convert", 390), ("small", 30))
    rounds = rounds_of([p1, p2, p3])
    assert [r["target"] for r in rounds] == ["lump", "convert"] and not any(r["counts"] for r in rounds)
    assert stop_state(rounds[:1], p2) == {"reached": False, "next_target": "convert",
                                          "reason": "keep going; next target convert"}
    assert [r["touched_target"] for r in rounds] == [True, True]
    assert stop_state(rounds, p3)["reached"]


def test_round_that_leaves_its_target_alone_neither_counts_nor_uses_it_up():
    p1 = prof("P1", 1000, ("lump", 450), ("convert", 400))
    p2 = prof("P2", 700, ("convert", 400), ("lump", 200))
    p3 = prof("P3", 650, ("convert", 400), ("lump", 150))
    rounds = rounds_of([p1, p2, p3])
    assert rounds[0]["counts"] and rounds[1]["target"] == "convert"
    assert rounds[1]["touched_target"] is False and rounds[1]["counts"] is False
    assert stop_state(rounds, p3) == {"reached": False, "next_target": "convert",
                                      "reason": "keep going; next target convert"}


def test_reverted_change_does_not_use_up_its_target_and_signatures_do_not_matter():
    p1 = prof("P1", 1000, ("conv(std::string)", 400), ("lump()", 300))
    p2 = prof("P2", 900, ("conv(std::string)", 300), ("lump()", 300))
    p3 = prof("P3", 1000, ("conv(std::string_view)", 400), ("lump()", 300))
    rounds = rounds_of([p1, p2])
    assert rounds[0]["target"] == "conv" and rounds[0]["touched_target"] and not rounds[0]["counts"]
    assert stop_state(rounds, p2)["next_target"] == "lump()"
    rounds = rounds_of([p1, p2, p3])
    assert stop_state(rounds, p3)["next_target"] == "conv(std::string_view)"


def test_counted_round_with_small_gain_stops():
    p1 = prof("P1", 400, ("a", 60), ("b", 50))
    p2 = prof("P2", 370, ("b", 50), ("a", 25))
    rounds = rounds_of([p1, p2])
    assert rounds[0]["counts"] and stop_state(rounds, p2)["reached"]
    assert not stop_state([], p1)["reached"]
    assert stop_state([], prof("P9", 1000, ("tiny", 40)))["reached"]


PROGRAM = """#include <cstdio>
__attribute__((noinline)) long heavy(long n) { long s = 0; for (long i = 0; i < n * LOOPS; ++i) s += i % 7; return s; }
__attribute__((noinline)) long light(long n) { long s = 0; for (long i = 0; i < n; ++i) s += i; return s; }
__attribute__((noinline)) long run(long n) { return heavy(n) + light(n); }
"""
MAIN = """#include <cstdio>
long run(long n);
int main() { std::printf("%ld\\n", run(20000)); return 0; }
"""


@pytest.mark.skipif(not (shutil.which("valgrind") and shutil.which("clang++")), reason="needs valgrind and clang++")
def test_profile_ranks_real_program_and_tracks_rounds(repo):
    h = Harness(repo)
    h.init({"allowlist": [{"program": "clang++"}, {"program": "valgrind", "wrapper": True}, {"program": "build/**"},
                             {"program": "scripts/**"}]})
    h.goal_set(make_goal())
    h.attempt_open("tester", "fixture prompt")
    w = wt(h)
    (w / "tools").mkdir(exist_ok=True)
    (w / "tools/main.cpp").write_text(MAIN)

    def build(loops: int) -> None:
        (w / "src/work.cpp").write_text(PROGRAM.replace("LOOPS", str(loops)))
        (w / "build").mkdir(exist_ok=True)
        out = h.exec(["clang++", "-O1", "-g", "src/work.cpp", "tools/main.cpp", "-o", "build/prog"])
        assert out["exit_code"] == 0, out["output_tail"]

    build(40)
    first = h.profile(["build/prog"])
    names = [r["function"] for r in first["in_scope"]]
    assert names[0].startswith("heavy") and first["in_scope"][0]["share_pct"] > 50
    assert not any(n.startswith("main") for n in names)
    assert first["rounds"] == [] and not first["stop"]["reached"]
    blockers = h.status()["active_attempt"]["readiness"]["blockers"]
    assert any(b["kind"] == "profile_stop_not_reached" for b in blockers)

    build(4)
    assert any(b["kind"] == "profile_stale" for b in h.status()["active_attempt"]["readiness"]["blockers"])
    second = h.profile(["build/prog"])
    r = second["rounds"][-1]
    assert r["target"].startswith("heavy") and r["counts"] and r["total_change_pct"] < -50
    assert second["snapshot"] != first["snapshot"] and not second["stop"]["reached"]

    build(3)
    third = h.profile(["build/prog"])
    assert third["rounds"][-1]["counts"] is False or third["stop"]["reached"]
    kinds = {b["kind"] for b in h.status()["active_attempt"]["readiness"]["blockers"]}
    assert ("profile_stop_not_reached" in kinds) != third["stop"]["reached"]


def test_profile_requires_an_allowlisted_program(opened):
    rejects("disallowed_command", opened.profile, ["python3", "-c", "1"])
    rejects("bad_argument", opened.profile, [])


def test_stop_thresholds_are_settings():
    p1 = prof("P1", 400, ("a", 60), ("b", 50))
    p2 = prof("P2", 370, ("b", 50), ("a", 25))  # counted round, total -7.5%
    rounds = rounds_of([p1, p2])
    assert stop_state(rounds, p2)["reached"]
    assert not stop_state(rounds, p2, StopRule(stop_gain_pct=5))["reached"]
    big = prof("P9", 1000, ("only", 80))  # 8% of the total
    assert not stop_state([], big)["reached"] and stop_state([], big, StopRule(min_target_pct=10))["reached"]


def test_tracked_history_follows_the_first_command_and_rewinds_on_revert():
    a = [{"argv": ["build/x"], "snapshot": s, "profile_id": f"P{i}"} for i, s in enumerate("abcb", 1)]
    other = {"argv": ["build/y"], "snapshot": "z", "profile_id": "P9"}
    assert [p["profile_id"] for p in tracked_history([a[0], other, a[1], a[2], a[3]])] == ["P1", "P4"]


def _record_profiles(h, *profiles):
    """Write a profile index as `cpph profile` would, without running callgrind."""
    att = h.store.load_state()["active_attempt"]
    d = h.store.dir / "attempts" / att / "profiles"
    d.mkdir(parents=True, exist_ok=True)
    h.store.write_json(d / "index.json", list(profiles))


def _keep_going_profile(snapshot):
    return {**prof("P1", 1000, ("heavy", 600), ("light", 100)), "argv": ["build/prog"], "snapshot": snapshot}


def test_enforced_stop_blocks_delivery_and_status_summarizes_it(opened):
    snap = make_ready(opened)
    _record_profiles(opened, _keep_going_profile(snap))
    st = opened.status()["active_attempt"]
    assert st["state"] == "open"  # an unreached stop counts like a failing check
    assert any(b["kind"] == "profile_stop_not_reached" for b in st["readiness"]["blockers"])
    p = st["profile"]
    assert p["enforced"] and p["current"] and p["rounds"] == 0 and not p["stop"]["reached"]
    assert "not done: keep going; next target heavy" in p["line"]
    rejects("not_ready", opened.deliver, snap)


def test_advisory_stop_reports_but_does_not_block(repo):
    h = Harness(repo)
    h.init({**TEST_CONFIG, "profile_stop": {"enforce": False}})
    h.goal_set(make_goal())
    h.attempt_open("tester", "fixture prompt")
    snap = make_ready(h)
    _record_profiles(h, _keep_going_profile(snap))
    st = h.status()["active_attempt"]
    assert st["state"] == "ready" and st["readiness"]["blockers"] == []
    assert not st["profile"]["enforced"] and "advisory only" in st["profile"]["line"]
    assert h.deliver(snap)["state"] == "delivered"


def test_profile_stop_config_is_validated(repo):
    rejects("invalid_config", Harness(repo).init, {**TEST_CONFIG, "profile_stop": {"enforce": "no"}})
    rejects("invalid_config", Harness(repo).init, {**TEST_CONFIG, "profile_stop": {"stop_gain": 5}})


def test_summary_is_none_without_profiles():
    assert summary([]) is None
