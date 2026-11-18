"""Fixtures: a throwaway C++/CMake git repository in tmp_path."""

import subprocess
import sys
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HARNESS))

from cpph.errors import HarnessError  # noqa: E402
from cpph.service import Harness  # noqa: E402

FILES = {
    ".gitignore": "build/\n*.local\n",
    "CMakeLists.txt": """cmake_minimum_required(VERSION 3.20)
project(fixture CXX)
set(CMAKE_CXX_STANDARD 20)
add_library(stats src/stats.cpp)
target_include_directories(stats PUBLIC include)
enable_testing()
add_executable(test_stats tests/test_stats.cpp)
target_link_libraries(test_stats stats)
add_test(NAME test_stats COMMAND test_stats)
""",
    "include/stats.hpp": """#pragma once
#include <vector>
namespace fx {
double mean(const std::vector<double>& xs);
}
""",
    "src/stats.cpp": """#include "stats.hpp"
namespace fx {
double mean(const std::vector<double>& xs) {
    double s = 0;
    for (double x : xs) s += x;
    return xs.empty() ? 0 : s / xs.size();
}
}
""",
    "tests/test_stats.cpp": """#include "stats.hpp"
int main() { return fx::mean({1, 2, 3}) == 2.0 ? 0 : 1; }
""",
    # Fast stand-in check: passes iff src/flag.txt says "pass".
    "scripts/check.sh": "#!/bin/sh\ntest \"$(cat src/flag.txt)\" = pass\n",
    # A misbehaving check that writes into the source tree.
    "scripts/mutate.sh": "#!/bin/sh\necho generated > src/generated.txt\n",
    # Spawns a grandchild that would outlive a naive timeout kill.
    "scripts/slow.sh": "#!/bin/sh\nsleep 30 &\nwait\n",
    "src/flag.txt": "fail\n",
    "docs/notes.md": "outside scope\n",
}

TEST_CONFIG = {"allowlist": [
    {"program": "cmake", "deny_args": ["-E", "-P"]}, {"program": "ctest"}, {"program": "clang++"},
    {"program": "build/**"}, {"program": "scripts/**"},
]}


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path) -> Path:
    root = tmp_path / "proj"
    for rel, text in FILES.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        if rel.endswith(".sh"):
            p.chmod(0o755)
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    git(root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "base")
    return root


def make_goal(**over):
    goal = {
        "task_id": "FX1",
        "summary": "make the flag check pass",
        "scope": ["src/**", "include/**"],
        "constraints": ["keep the public API"],
        "acceptance_criteria": [{"id": "C1", "description": "flag check passes"}],
        "checks": [{"id": "flag", "steps": ["scripts/check.sh"], "criteria": ["C1"]}],
    }
    goal.update(over)
    return goal


@pytest.fixture
def h(repo) -> Harness:
    h = Harness(repo)
    h.init(TEST_CONFIG)
    return h


@pytest.fixture
def opened(h) -> Harness:
    h.goal_set(make_goal())
    h.attempt_open("tester", "fixture prompt")
    return h


def wt(h: Harness) -> Path:
    state = h.store.load_state()
    return h.worktree(state["attempts"][state["active_attempt"]])


def make_ready(h: Harness) -> str:
    (wt(h) / "src/flag.txt").write_text("pass\n")
    assert h.check_run("flag")["passed"]
    snap = h.diff()["snapshot"]
    assert h.review_record("bot", "automated", snap, "approve", "looks fine")["state"] == "ready"
    return snap


def rejects(code, fn, *args, **kwargs) -> HarnessError:
    with pytest.raises(HarnessError) as ei:
        fn(*args, **kwargs)
    assert ei.value.code == code, ei.value.to_dict()
    return ei.value
