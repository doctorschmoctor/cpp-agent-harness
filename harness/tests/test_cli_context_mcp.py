"""CLI over a real CMake build, context tools, and the MCP adapter."""

import asyncio
import json
import os
import shutil
import subprocess
import sys

import pytest
from conftest import HARNESS, TEST_CONFIG, git, make_goal, rejects, wt

from cpph.context import Context

CPPH = [sys.executable, "-P", "-m", "cpph"]
ENV = {**os.environ, "PYTHONPATH": str(HARNESS)}
needs_cmake = pytest.mark.skipif(not shutil.which("cmake"), reason="cmake not installed")


def cpph(cwd, *args, code=0):
    proc = subprocess.run([*CPPH, *args], cwd=cwd, env=ENV, capture_output=True, text=True)
    assert proc.returncode == code, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


@needs_cmake
def test_cli_end_to_end_real_build(repo, tmp_path):
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps(TEST_CONFIG))
    cpph(repo, "init", "--config", str(cfg))
    goal = make_goal(
        acceptance_criteria=[{"id": "C1", "description": "builds in Release"},
                             {"id": "C2", "description": "public tests pass"}],
        checks=[{"id": "build", "criteria": ["C1"],
                 "steps": ["cmake -S . -B build -DCMAKE_BUILD_TYPE=Release", "cmake --build build -j --clean-first"]},
                {"id": "test", "criteria": ["C2"], "steps": ["ctest --test-dir build --output-on-failure"]}])
    goal_file = tmp_path / "goal.json"
    goal_file.write_text(json.dumps(goal))
    cpph(repo, "goal", "set", "--file", str(goal_file))
    att = cpph(repo, "attempt", "open", "--assignee", "cli-test", "--prompt", "speed up mean")
    work = att["worktree"]
    # A broken edit: the test check fails and the attempt stays open.
    src = os.path.join(work, "src/stats.cpp")
    good = open(src).read()
    open(src, "w").write(good.replace("s / xs.size()", "s / (xs.size() + 1)"))
    assert cpph(work, "check", "run", "build")["passed"]  # run from inside the worktree
    out = cpph(work, "check", "run", "test", code=1)
    assert out["state"] == "open" and out["evidence"]["steps"][0]["exit_code"] != 0
    # A correct edit.
    open(src, "w").write(good.replace("double s = 0;", "double s = 0.0;"))
    assert cpph(work, "check", "run", "build")["passed"]
    assert cpph(work, "check", "run", "test")["state"] == "verified"
    d = cpph(work, "diff")
    assert "+    double s = 0.0;" in d["diff"]
    cpph(work, "review", "record", "--reviewer", "cli-test", "--kind", "automated",
         "--snapshot", d["snapshot"], "--verdict", "approve", "--summary", "one-line change")
    assert cpph(work, "deliver", "--snapshot", "deadbeef", code=2)["error"] == "snapshot_mismatch"
    out = cpph(work, "deliver", "--snapshot", d["snapshot"])
    assert out["written"] == ["src/stats.cpp"]
    assert git(repo, "status", "--porcelain") == "M src/stats.cpp"
    assert cpph(repo, "exec", "--where", "root", "--", "python3", "-c", "1", code=2)["error"] == "disallowed_command"
    tail = cpph(repo, "audit", "tail", "-n", "200")
    assert tail["integrity"]["intact"]
    kinds = [e["event"] for e in tail["events"]]
    for k in ("init", "goal_set", "attempt_opened", "check_result", "transition", "diff_viewed",
              "review_recorded", "rejected"):
        assert k in kinds


@needs_cmake
def test_context_targets_and_symbol(h):
    ctx = Context(h)
    t = ctx.targets()
    names = {x["name"]: x for x in t["targets"]}
    assert names["stats"]["type"] == "STATIC_LIBRARY" and "src/stats.cpp" in names["stats"]["sources"]
    assert names["stats"]["compile_groups"][0]["std"] == "20"
    assert [x["name"] for x in t["tests"]] == ["test_stats"]
    assert t["provenance"]["configure_run"].startswith("R") and t["incomplete"] is False
    s = ctx.symbol("fx::mean")
    decls = {(d["file"], d["definition"]) for d in s["declarations"]}
    assert ("include/stats.hpp", False) in decls and ("src/stats.cpp", True) in decls
    assert s["provenance"]["declarations"]["method"].startswith("clang")
    assert s["provenance"]["declarations"]["translation_units"][0]["flags_source"].startswith("compile_commands.json")
    assert any(r["path"] == "tests/test_stats.cpp" for r in s["references"])
    assert s["incomplete"] is True


def test_context_read_search_bounds(h, repo):
    ctx = Context(h)
    r = ctx.read("src/stats.cpp", start=2, lines=2)
    assert r["start"] == 2 and r["end"] == 3 and r["incomplete"]
    rejects("path_outside_workspace", ctx.read, "../outside.txt")
    rejects("path_excluded", ctx.read, ".git/HEAD")
    s = ctx.search(r"mean", max_results=1)
    assert len(s["matches"]) == 1 and s["incomplete"]
    assert ctx.search(r"fx::mean", glob="tests/**")["matches"][0]["path"] == "tests/test_stats.cpp"


def test_context_follows_active_attempt(h):
    h.goal_set(make_goal())
    h.attempt_open("t")
    (wt(h) / "src/stats.cpp").write_text("// only in the attempt: marker_xyz\n")
    s = Context(h).search("marker_xyz")
    assert s["workspace"] == "A1" and s["matches"][0]["path"] == "src/stats.cpp"


def test_symbol_falls_back_to_regex_without_compile_db(repo):
    from cpph.service import Harness
    h = Harness(repo)
    h.init({"allowlist": [{"program": "ctest"}]})  # cmake is not allowlisted, so no compile database
    s = Context(h).symbol("mean")
    prov = s["provenance"]["declarations"]
    assert prov["method"].startswith("regex") and prov["incomplete"]
    assert any("not run" in n for n in prov["notes"])
    assert {d["file"] for d in s["declarations"]} >= {"include/stats.hpp", "src/stats.cpp"}
    assert all(d["kind"] == "heuristic" for d in s["declarations"])


def test_mcp_server_lists_and_calls_tools(h, repo):
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    async def go():
        params = StdioServerParameters(command=sys.executable, args=["-P", "-m", "cpph", "--root", str(repo), "mcp"],
                                       env={**ENV}, cwd=str(repo))
        async with stdio_client(params) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                tools = {t.name for t in (await session.list_tools()).tools}
                status = await session.call_tool("status", {})
                bad = await session.call_tool("deliver", {"snapshot": "x"})
                return tools, status, bad

    tools, status, bad = asyncio.run(go())
    assert {"goal_set", "attempt_open", "check_run", "diff", "review_record", "deliver", "context_symbol"} <= tools
    payload = json.loads(status.content[0].text)
    assert payload["ok"] and payload["initialized"]
    assert json.loads(bad.content[0].text)["error"] == "no_attempt"
