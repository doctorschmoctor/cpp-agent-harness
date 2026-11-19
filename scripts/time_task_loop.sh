#!/bin/bash
# Time one agent's edit loop for a task in a throwaway container from the golden image, on the
# first agent CPU set with the agent memory limit: clean configure + build, an incremental rebuild
# after touching one allowed source file, the public tests, the public workload generation, and
# the public benchmark. Input for the wall-clock limit decision (PROJECT_PLAN.md, 2026-11-18).
#   scripts/time_task_loop.sh [TASK]     (default T01; run only when no other runvm session runs)
set -euo pipefail
cd "$(dirname "$0")/.."
task=${1:-T01}
name=cpph-test-timing-$$
tar=$(mktemp --suffix=.tar)
trap 'incus delete -f "$name" >/dev/null 2>&1 || true; rm -f "$tar"' EXIT
git ls-files -z benchmark/cpp-project | tar --null -T - --transform 's,^benchmark/cpp-project,project,' -cf "$tar"
read -r uid cpus mem < <(python3 -c '
import json
h = json.load(open("experiment/vm/host/host.json")); l = json.load(open("experiment/vm/golden.lock.json"))
print(l["guest_uid"], h["agent_cpusets"][0], h["memory_mib"])')
task_json=benchmark/tasks/$task/task.json
q() { python3 -c 'import json,sys; t=json.load(open(sys.argv[1])); v=t[sys.argv[2]]; print(" && ".join(v) if isinstance(v, list) else v)' "$task_json" "$1"; }
build=$(q build); test_cmd=$(q public_test); workload=$(q public_workload); bench=$(q public_bench)
touch_file=$(cd benchmark/cpp-project && python3 -c '
import json,glob,sys
pats = json.load(open(sys.argv[1]))["allowed_paths"]
print(sorted(f for p in pats for f in glob.glob(p, recursive=True) if f.endswith(".cpp"))[0])' "../tasks/$task/task.json")
incus init -q cpph-golden "$name" -s cpph -n cpphbr0 -c security.nesting=true -c security.guestapi=false \
  -c limits.cpu="$cpus" -c limits.memory="${mem}MiB" >/dev/null
incus start "$name"
for _ in $(seq 120); do incus exec "$name" -T -n -- test -e /run/cpph-ready && break; sleep 0.5; done
incus file push -q --uid "$uid" --gid "$uid" --mode 0644 "$tar" "$name/home/cpph/p.tar"
echo "task $task  cpus $cpus  memory ${mem} MiB  touch $touch_file"
incus exec "$name" -T -n --user "$uid" --group "$uid" --cwd /home/cpph -- env -i PATH=/usr/local/bin:/usr/bin:/bin HOME=/home/cpph \
  bash -c '
set -e
tar -xf p.tar
cd project
t() { local s=$EPOCHREALTIME; eval "$2" >/tmp/out.log 2>&1 || { tail -20 /tmp/out.log; exit 1; }; awk -v n="$1" -v a="$s" -v b="$EPOCHREALTIME" "BEGIN { printf \"%-22s %8.1f s\\n\", n, b - a }"; }
t "clean build" "$1"
touch "$5"
t "incremental rebuild" "cmake --build build -j"
t "public tests" "$2"
t "workload generation" "$3"
t "public benchmark" "$4"
tail -5 /tmp/out.log' _ "$build" "$test_cmd" "$workload" "$bench" "$touch_file"
