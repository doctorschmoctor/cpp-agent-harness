#!/bin/bash
# Write benchmark/private/manifest.json from inside a throwaway container from the golden image, so
# the recorded toolchain is the scoring toolchain (the host has no compiler). The repository's
# tracked and untracked, non-ignored files are pushed; the hashes depend only on file contents.
#   scripts/manifest_in_golden.sh [--check]     (run only when no other runvm session runs)
set -euo pipefail
cd "$(dirname "$0")/.."
name=cpph-test-manifest-$$
tar=$(mktemp --suffix=.tar)
trap 'incus delete -f "$name" >/dev/null 2>&1 || true; rm -f "$tar"' EXIT
git ls-files -co --exclude-standard -z | tar --null -T - -cf "$tar"
uid=$(python3 -c 'import json; print(json.load(open("experiment/vm/golden.lock.json"))["guest_uid"])')
incus init -q cpph-golden "$name" -s cpph -n cpphbr0 -c security.nesting=true -c security.guestapi=false \
  -c limits.cpu="$(python3 -c 'import json; print(json.load(open("experiment/vm/host/host.json"))["eval_cpuset"])')" >/dev/null
incus start "$name"
for _ in $(seq 120); do incus exec "$name" -T -n -- test -e /run/cpph-ready && break; sleep 0.5; done
incus file push -q --uid "$uid" --gid "$uid" --mode 0644 "$tar" "$name/home/cpph/r.tar"
incus exec "$name" -T -n --user "$uid" --group "$uid" --cwd /home/cpph -- env -i PATH=/usr/local/bin:/usr/bin:/bin \
  HOME=/home/cpph UV_PYTHON_INSTALL_DIR=/opt/uv/python UV_CACHE_DIR=/opt/uv/cache UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy \
  sh -c 'mkdir r && tar -xf r.tar -C r && cd r && git init -q && uv sync --frozen --offline -q &&
         uv run --frozen --offline python benchmark/private/make_manifest.py "$@"' sh "$@"
if [ "${1:-}" != "--check" ]; then
  incus file pull -q "$name/home/cpph/r/benchmark/private/manifest.json" benchmark/private/manifest.json
  echo "pulled benchmark/private/manifest.json"
fi
