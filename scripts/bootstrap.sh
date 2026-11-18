#!/bin/sh
# Set up a fresh clone on an Ubuntu 24.04 x86-64 host: Python environment, baseline cache,
# golden image, and checks.
#   scripts/bootstrap.sh            download the published assets (needs `gh auth login`)
#   scripts/bootstrap.sh --rebuild  build the golden image and the cache from upstream sources instead
# One-time host setup comes first and needs sudo:
#   sudo bash experiment/vm/host/setup_host.sh     (Incus, host firewall, ufw rules, incus-admin group)
# then log in again (or `newgrp incus-admin`) so the group applies.
set -eu
cd "$(dirname "$0")/.."

for tool in uv git gh incus; do
  command -v "$tool" >/dev/null || { echo "missing prerequisite: $tool (see README)"; exit 1; }
done
incus storage show cpph >/dev/null 2>&1 \
  || { echo "Incus is not set up for cpph, or you are not in incus-admin: run experiment/vm/host/setup_host.sh (sudo), then log in again"; exit 1; }

uv sync --frozen
if [ "${1:-}" = "--rebuild" ]; then
  [ -d ../baseline-cache ] || uv run python experiment/baselines/fetch_cache.py --from-upstream
  uv run python experiment/vm/build_golden.py
else
  [ -d ../baseline-cache ] || uv run python experiment/baselines/fetch_cache.py
  uv run python experiment/vm/fetch_golden.py
fi

uv run pytest -q experiment/tests
uv run pytest -q benchmark/private/evaluator/tests
uv run python experiment/vm/runvm.py refresh-golden
uv run python experiment/vm/runvm.py verify
echo "bootstrap complete (harness tests need clang: run them in the golden image, see README)"
