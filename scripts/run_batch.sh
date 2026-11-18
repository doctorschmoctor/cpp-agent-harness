#!/bin/bash
# Run a long experiment command as a systemd user service, so it survives disconnects, logouts
# (user lingering), and the end of whatever session started it (an agent session's process
# scope is torn down when that session stops, which killed a tmux-based calibration once).
# Output goes to a log, and an ntfy message is sent when the command exits (urgent if it failed;
# run.py also sends its own batch notifications).
#
#   scripts/run_batch.sh <name> <run.py arguments...>
#   scripts/run_batch.sh smoke smoke --confirmed-by-owner --batch smoke-1
#   scripts/run_batch.sh calib -- bash -c 'uv run python experiment/vm/runvm.py refresh-golden && ...'
#
# With `--` the rest is run as a command instead of `uv run python experiment/run.py ...`.
# Status:  systemctl --user status cpph-<name>     Follow:  tail -f ../batch-logs/<name>-<stamp>.log
# Stop:    systemctl --user stop cpph-<name>
# Requires `loginctl enable-linger <user>` (sudo, once) for the job to outlive the login session.
# Commands run under `sg incus-admin`, because the user manager may predate the group change.
set -euo pipefail
cd "$(dirname "$0")/.."
[ $# -ge 2 ] || { sed -n '2,17p' "$0"; exit 2; }
name=$1; shift
unit="cpph-$name"
if [ "$1" = "--" ]; then shift; cmd=$(printf '%q ' "$@"); else cmd="uv run python experiment/run.py $(printf '%q ' "$@")"; fi
if systemctl --user is-active --quiet "$unit"; then echo "$unit is already running" >&2; exit 1; fi
systemctl --user reset-failed "$unit" 2>/dev/null || true
[ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" = yes ] \
  || echo "warning: lingering is off; the job stops when you log out (sudo loginctl enable-linger $USER)" >&2
mkdir -p ../batch-logs
log="$(cd .. && pwd)/batch-logs/$name-$(date -u +%Y%m%dT%H%M%SZ).log"
inner="export PATH=\$HOME/.local/bin:\$PATH; $cmd; rc=\$?; echo \"EXIT \$rc\"; \
if [ \$rc -eq 0 ]; then p=low; else p=urgent; fi; uv run python -c 'import sys; sys.path.insert(0, \"experiment\"); \
from runlib import notify; notify.send(\"cpph $name exited\", \"exit code \" + sys.argv[1] + \"; see the log\", sys.argv[2])' \$rc \$p; exit \$rc"
systemd-run --user --quiet --unit "$unit" --collect --working-directory "$PWD" \
  -p StandardOutput="append:$log" -p StandardError="append:$log" \
  sg incus-admin -c "$inner"
echo "started $unit; log $log"
