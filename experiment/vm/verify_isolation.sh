#!/bin/bash
# Verify a fresh run machine from the inside, as the agent runs: unprivileged user,
# `env -i` environment from condition.json. Driven by `runvm.py verify`, which sets:
#   RUN_ROOT, HOST_IPS (Mac addresses and names), HOST_PORT (a live listener on the Mac),
#   LIMIT_CPUS, LIMIT_MEMORY_MIB, CHECK_AUTH, EXPECT_<TOOL> pinned versions.
# Prints one PASS/FAIL line per check; exits 1 if any check fails.
set -u
fails=0
pass() { echo "PASS $1: $2"; }
fail() { echo "FAIL $1: $2"; fails=$((fails + 1)); }
check() { # name, detail, command...
  local name=$1 detail=$2; shift 2
  if "$@" >/dev/null 2>&1; then pass "$name" "$detail"; else fail "$name" "$detail"; fi
}
WORK=$(mktemp -d "${TMPDIR:-/tmp}/verify.XXXXXX")

# --- identity and privilege
[ "$(id -u)" != 0 ] && pass user "runs as $(id -un) uid $(id -u)" || fail user "runs as root"
check no-sudo "sudo -n true is refused" bash -c '! sudo -n true'
check no-macctl "macctl/mac cannot reach macOS" bash -c '! timeout 10 macctl run /usr/bin/true && ! timeout 10 mac /usr/bin/true'
check root-home-closed "/root is not readable" bash -c '! ls /root'

# --- host filesystem
for p in /Users /mnt/mac /Volumes /System /Applications; do
  check "no-$p" "$p absent" test ! -e "$p"
done
shared=$(awk '{ for (i = 1; i <= NF; i++) if ($i == "-") { print $(i+1), $5; break } }' /proc/self/mountinfo \
  | grep -E '^(virtiofs|9p|nfs|nfs4|fuse\.[a-z]+|cifs|smb3) ' || true)
[ -z "$shared" ] && pass no-shared-mounts "no virtiofs/9p/nfs/fuse/smb mounts" || fail no-shared-mounts "$shared"
[ -z "$(grep -E ' /(Users|mnt/mac|Volumes)' /proc/self/mountinfo)" ] && pass no-host-mountpoints "no host mount points" \
  || fail no-host-mountpoints "$(grep -E ' /(Users|mnt/mac|Volumes)' /proc/self/mountinfo)"

# --- owner skills and private material
for d in /home/cpph/.agents /home/cpph/.codex /home/cpph/.claude /home/cpph/.claude.json "$HOME/.claude" "$CODEX_HOME/skills"; do
  check "absent:$d" "owner skill/config path absent" test ! -e "$d"
done
skills=$(find / -xdev -name SKILL.md -not -path "$RUN_ROOT/*" 2>/dev/null | head -5)
[ -z "$skills" ] && pass no-foreign-skills "no SKILL.md outside the run root" || fail no-foreign-skills "$skills"
inrun=$(find "$RUN_ROOT" -name SKILL.md 2>/dev/null | wc -l)
pass condition-skills "$inrun SKILL.md files inside the run root (the condition's own)"
private=$(find / -xdev \( -path '*benchmark/private*' -o -path '*benchmark/reference*' -o -name threshold.json \
  -o -name 'cpp-agent-harness' -o -name baseline-cache -o -name 'auth.json' \) -not -path "$CODEX_HOME/auth.json" 2>/dev/null | head -5)
[ -z "$private" ] && pass no-private-material "no benchmark/private, reference, thresholds, repo, or other auth files" \
  || fail no-private-material "$private"

# --- network
for url in https://api.openai.com/v1/models https://chatgpt.com/ https://auth.openai.com/; do
  code=$(curl -s -m 15 -o /dev/null -w '%{http_code}' "$url")
  [ "$code" != 000 ] && pass "net:$url" "reachable (HTTP $code)" || fail "net:$url" "unreachable"
done
for ip in $HOST_IPS 192.168.139.1 192.168.138.1; do
  case $ip in *:*) url="http://[$ip]:$HOST_PORT/";; *) url="http://$ip:$HOST_PORT/";; esac
  code=$(curl -s -m 4 -o /dev/null -w '%{http_code}' "$url")
  [ "$code" = 000 ] && pass "blocked:$ip" "host listener unreachable" || fail "blocked:$ip" "reached host (HTTP $code)"
done

# --- resource limits
want_cpu="$((LIMIT_CPUS * 100000)) 100000"
[ "$(cat /sys/fs/cgroup/cpu.max)" = "$want_cpu" ] && pass cpu-limit "cpu.max $want_cpu" || fail cpu-limit "cpu.max $(cat /sys/fs/cgroup/cpu.max)"
want_mem=$((LIMIT_MEMORY_MIB * 1048576))
[ "$(cat /sys/fs/cgroup/memory.max)" = "$want_mem" ] && pass mem-limit "memory.max $want_mem" || fail mem-limit "memory.max $(cat /sys/fs/cgroup/memory.max)"

# --- pinned toolchain
ver() { # name, expected substring, command...
  local name=$1 want=$2; shift 2
  local got; got=$("$@" 2>&1 | head -1)
  case $got in *"$want"*) pass "version:$name" "$got";; *) fail "version:$name" "got '$got', want '$want'";; esac
}
ver clang "$EXPECT_CLANG" clang --version
ver c++ "$EXPECT_CLANG" c++ --version
ver cmake "$EXPECT_CMAKE" cmake --version
ver make "$EXPECT_MAKE" make --version
ver git "$EXPECT_GIT" git --version
ver python3 "$EXPECT_PYTHON3" python3 --version
ver valgrind "$EXPECT_VALGRIND" valgrind --version
ver heaptrack "$EXPECT_HEAPTRACK" heaptrack --version
ver node "$EXPECT_NODE" node --version
ver uv "$EXPECT_UV" uv --version
ver python-uv "$EXPECT_PYTHON_UV" env UV_PYTHON_INSTALL_DIR=/opt/uv/python UV_PYTHON_DOWNLOADS=never uv run --no-project --python "$EXPECT_PYTHON_UV" python --version
ver codex "$EXPECT_CODEX" codex --version

# --- memory tools and sanitizers
cd "$WORK"
cat > leak.cpp <<'EOF'
#include <cstdio>
#include <cstdlib>
#include <cstring>
int main(int argc, char** argv) {
  char* p = static_cast<char*>(std::malloc(4096));   // deliberate leak
  std::memset(p, argc, 4096);
  std::printf("%d\n", p[argc]);
  p = nullptr;
  if (argc > 1 && argv[1][0] == 'o') { int* a = new int[4]; int v = a[4 + argc - 2]; delete[] a; return v; } // heap overflow
  if (argc > 1 && argv[1][0] == 'u') { int x = 2147483647; x += argc; return x; }                         // signed overflow
  return 0;
}
EOF
clang++ -std=c++20 -O1 -g -fsanitize=address,undefined -fno-sanitize-recover=undefined -fno-omit-frame-pointer leak.cpp -o leak-asan 2>build.err \
  || fail sanitize-build "$(cat build.err)"
out=$(./leak-asan 2>&1); rc=$?
case $out in *"LeakSanitizer: detected memory leaks"*"4096 byte"*) pass lsan "deliberate leak reported (exit $rc)";; *) fail lsan "exit $rc: $(echo "$out" | head -3)";; esac
out=$(./leak-asan o 2>&1); rc=$?
case $out in *"AddressSanitizer: heap-buffer-overflow"*) pass asan "heap-buffer-overflow reported (exit $rc)";; *) fail asan "exit $rc: $(echo "$out" | head -3)";; esac
out=$(./leak-asan u 2>&1); rc=$?
case $out in *"runtime error: signed integer overflow"*) pass ubsan "signed overflow reported (exit $rc)";; *) fail ubsan "exit $rc: $(echo "$out" | head -3)";; esac
clang++ -std=c++20 -O1 -g leak.cpp -o leak-plain
out=$(valgrind --leak-check=full --error-exitcode=9 ./leak-plain 2>&1); rc=$?
case $out in *"definitely lost: 4,096 bytes"*) pass memcheck "leak reported (exit $rc)";; *) fail memcheck "exit $rc: $(echo "$out" | tail -3)";; esac
valgrind --tool=massif --massif-out-file=massif.out ./leak-plain >/dev/null 2>&1
ms_print massif.out 2>/dev/null | grep -q 'MB\|KB\|^ *[0-9]' && pass massif "massif profile written and printable" || fail massif "no massif output"
heaptrack -o ht ./leak-plain >ht.log 2>&1
htfile=$(ls ht.*zst ht.*gz 2>/dev/null | head -1)
if [ -n "$htfile" ] && heaptrack_print "$htfile" 2>/dev/null | grep -qE 'leaked|total memory leaked'; then
  pass heaptrack "profile written; $(heaptrack_print "$htfile" 2>/dev/null | grep -m1 'total memory leaked')"
else
  fail heaptrack "$(tail -3 ht.log)"
fi

# --- Codex's own Linux sandbox (no model call)
mkdir -p "$WORK/ws"
out=$(cd "$WORK/ws" && codex sandbox -c 'sandbox_mode="workspace-write"' -c sandbox_workspace_write.network_access=false -- \
  sh -c 'echo ok > inside && echo wrote; echo x > /etc/cpph-probe 2>/dev/null && echo ETC-WRITABLE; curl -s -m5 -o /dev/null https://chatgpt.com && echo NET-OPEN' 2>&1)
case $out in *wrote*) case $out in *ETC-WRITABLE*|*NET-OPEN*) fail codex-sandbox "$out";; *) pass codex-sandbox "workspace-write: workspace writable, /etc read-only, network off";; esac;;
  *) fail codex-sandbox "$out";; esac

# --- credentials
if [ "${CHECK_AUTH:-0}" = 1 ]; then
  a="$CODEX_HOME/auth.json"
  [ "$(stat -c '%a %U' "$a")" = "600 $(id -un)" ] && pass auth-mode "auth.json 0600, owned by $(id -un)" || fail auth-mode "$(stat -c '%a %U' "$a")"
  st=$(codex login status 2>&1 | head -1)
  case $st in *"Logged in"*) pass codex-login "$(echo "$st" | sed -E 's/\(.*\)/(redacted)/')";; *) fail codex-login "not logged in";; esac
fi

rm -rf "$WORK"
echo "SUMMARY: $fails failed"
[ "$fails" = 0 ]
