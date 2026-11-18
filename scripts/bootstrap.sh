#!/bin/sh
# Set up a fresh clone: Python environment, baseline cache, golden VM image, and checks.
#   scripts/bootstrap.sh            download the published assets (needs `gh auth login`)
#   scripts/bootstrap.sh --rebuild  build the golden image and the cache from upstream sources instead
set -eu
cd "$(dirname "$0")/.."

for tool in uv git orb node; do
  command -v "$tool" >/dev/null || { echo "missing prerequisite: $tool (see README)"; exit 1; }
done

uv sync --frozen
if [ "${1:-}" = "--rebuild" ]; then
  [ -d ../baseline-cache ] || uv run python experiment/baselines/fetch_cache.py --from-upstream
  uv run python experiment/vm/build_golden.py
else
  [ -d ../baseline-cache ] || uv run python experiment/baselines/fetch_cache.py
  uv run python experiment/vm/fetch_golden.py
fi

uv run pytest -q harness/tests
uv run python experiment/vm/runvm.py refresh-golden
uv run python experiment/vm/runvm.py verify
echo "bootstrap complete"
