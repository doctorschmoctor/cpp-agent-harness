#!/bin/sh
# End-to-end CLI demo on a throwaway C++/CMake repository.
#   harness/demo/e2e_demo.sh [WORKDIR]
# Creates WORKDIR/proj (default: a new temp dir), then drives the full workflow:
# context -> goal -> attempt -> failing check -> fix -> passing checks -> diff -> review -> deliver.
# Set CPPH_DEMO_SKIP_SETUP=1 to reuse an existing WORKDIR/proj (e.g. when the setup ran outside a sandbox).
set -eu
CPPH="$(cd "$(dirname "$0")/../bin" && pwd)/cpph"
WORK=${1:-$(mktemp -d)}
P="$WORK/proj"
step() { printf '\n== %s\n' "$*"; }
field() { python3 -c "import json,sys; d=json.load(sys.stdin); print(d$1)"; }

if [ "${CPPH_DEMO_SKIP_SETUP:-0}" != 1 ]; then
  step "create fixture repository in $P"
  mkdir -p "$P/include" "$P/src" "$P/tests"
  printf 'build/\n' > "$P/.gitignore"
  cat > "$P/CMakeLists.txt" <<'CM'
cmake_minimum_required(VERSION 3.20)
project(demo CXX)
set(CMAKE_CXX_STANDARD 20)
add_library(stats src/stats.cpp)
target_include_directories(stats PUBLIC include)
enable_testing()
add_executable(test_stats tests/test_stats.cpp)
target_link_libraries(test_stats stats)
add_test(NAME test_stats COMMAND test_stats)
CM
  printf '#pragma once\n#include <vector>\nnamespace demo {\ndouble sum(const std::vector<double>& xs);\n}\n' > "$P/include/stats.hpp"
  cat > "$P/src/stats.cpp" <<'CPP'
#include "stats.hpp"
namespace demo {
double sum(const std::vector<double>& xs) {
    double s = 0;
    for (std::size_t i = 0; i < xs.size(); ++i) { std::vector<double> copy = xs; s += copy[i]; }
    return s;
}
}
CPP
  printf '#include "stats.hpp"\nint main() { return demo::sum({1, 2, 3.5}) == 6.5 ? 0 : 1; }\n' > "$P/tests/test_stats.cpp"
  git -C "$P" init -q -b main
  git -C "$P" add -A
  git -C "$P" -c user.name=demo -c user.email=demo@example.com commit -qm base
fi
cd "$P"

step "init and repository context"
"$CPPH" init | field '["ok"]'
"$CPPH" context targets | field '["targets"][0]["name"]'
"$CPPH" context symbol demo::sum | python3 -c "import json,sys; d=json.load(sys.stdin); [print(x['file'], x['line'], 'definition' if x['definition'] else 'declaration') for x in d['declarations']]"

step "declare goal and verification plan"
cat > "$WORK/goal.json" <<'G'
{"task_id": "DEMO", "summary": "remove the per-element copy in demo::sum",
 "scope": ["src/**"], "constraints": ["public header unchanged"],
 "acceptance_criteria": [{"id": "builds", "description": "Release build succeeds"},
                         {"id": "correct", "description": "public tests pass"}],
 "checks": [{"id": "build", "criteria": ["builds"],
             "steps": ["cmake -S . -B build -DCMAKE_BUILD_TYPE=Release", "cmake --build build -j --clean-first"]},
            {"id": "test", "criteria": ["correct"], "steps": ["ctest --test-dir build --output-on-failure"]}]}
G
"$CPPH" goal set --file "$WORK/goal.json" | field '["goal_version"]'

step "open attempt"
WT=$("$CPPH" attempt open --assignee demo-agent --prompt "demo run" | field '["worktree"]')
echo "worktree: $WT"
cd "$WT"

step "a wrong edit: test check fails, attempt stays open"
sed -i.bak 's/s += copy\[i\];/s += copy[i] * 2;/' src/stats.cpp && rm src/stats.cpp.bak
"$CPPH" check run build | field '["passed"]'
"$CPPH" check run test | field '["state"]' || true

step "deliver is rejected while not ready"
"$CPPH" deliver --snapshot 0000 | field '["error"]' || true

step "fix: passing checks on the current snapshot"
sed -i.bak 's/{ std::vector<double> copy = xs; s += copy\[i\] \* 2; }/s += xs[i];/' src/stats.cpp && rm src/stats.cpp.bak
"$CPPH" check run build | field '["passed"]'
"$CPPH" check run test | field '["state"]'

step "diff, review, deliver"
SNAP=$("$CPPH" diff | tee "$WORK/diff.json" | field '["snapshot"]')
field '["diff"]' < "$WORK/diff.json"
"$CPPH" review record --reviewer demo-agent --kind automated --snapshot "$SNAP" --verdict approve \
  --summary "removes the per-element vector copy; behavior unchanged" | field '["state"]'
"$CPPH" deliver --snapshot "$SNAP" | field '["written"]'

step "checkout now holds the change (uncommitted)"
cd "$P"
git status --porcelain
"$CPPH" audit tail -n 100 | python3 -c "import json,sys; d=json.load(sys.stdin); print('audit events:', len(d['events']), 'intact:', d['integrity']['intact'])"
"$CPPH" attempt cleanup A1 | field '["worktree_removed"]'
