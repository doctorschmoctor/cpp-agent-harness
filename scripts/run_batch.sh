#!/bin/bash
# Run an experiment command in a detached tmux session that survives disconnects, with a log
# and an ntfy message when the command exits (urgent if it failed; run.py also sends its own
# batch notifications, so a batch that stops cleanly is reported twice).
#
#   scripts/run_batch.sh <session-name> <run.py arguments...>
#   scripts/run_batch.sh smoke smoke --confirmed-by-owner --batch smoke-1
#   scripts/run_batch.sh calib -- uv run python benchmark/private/validate_task.py --all --vm --timing --fp-repeats 10
#
# With `--` the rest is run as a command instead of `uv run python experiment/run.py ...`.
# Attach with `tmux attach -t <session-name>`; the log is ../batch-logs/<session-name>-<UTC stamp>.log.
# Commands run under `sg incus-admin` so a session started before the group change still works.
set -euo pipefail
cd "$(dirname "$0")/.."
[ $# -ge 2 ] || { sed -n '2,10p' "$0"; exit 2; }
name=$1; shift
if [ "$1" = "--" ]; then shift; cmd=$(printf '%q ' "$@"); else cmd="uv run python experiment/run.py $(printf '%q ' "$@")"; fi
tmux has-session -t "$name" 2>/dev/null && { echo "tmux session $name already exists" >&2; exit 1; }
mkdir -p ../batch-logs
log="$(cd .. && pwd)/batch-logs/$name-$(date -u +%Y%m%dT%H%M%SZ).log"
inner="export PATH=\$HOME/.local/bin:\$PATH; cd $(printf '%q' "$PWD"); $cmd; rc=\$?; echo \"EXIT \$rc\"; \
if [ \$rc -eq 0 ]; then p=low; else p=urgent; fi; uv run python -c 'import sys; sys.path.insert(0, \"experiment\"); \
from runlib import notify; notify.send(\"cpph $name exited\", \"exit code \" + sys.argv[1] + \"; see the log\", sys.argv[2])' \$rc \$p"
tmux new-session -d -s "$name" "sg incus-admin -c $(printf '%q' "$inner") 2>&1 | tee $(printf '%q' "$log")"
echo "started tmux session $name; log $log"
