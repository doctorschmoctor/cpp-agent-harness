#!/bin/bash
# Run the harness tests inside a throwaway container from the golden image, where clang (which
# the harness's symbol lookup needs) is installed. The host needs no compiler.
#   scripts/harness_tests_in_golden.sh
set -euo pipefail
cd "$(dirname "$0")/.."
name=cpph-test-harness-$$
tar=$(mktemp --suffix=.tar)
trap 'incus delete -f "$name" >/dev/null 2>&1 || true; rm -f "$tar"' EXIT
git ls-files -z harness skill pyproject.toml uv.lock | tar --null -T - -cf "$tar"
uid=$(python3 -c 'import json; print(json.load(open("experiment/vm/golden.lock.json"))["guest_uid"])')
incus init -q cpph-golden "$name" -s cpph -n cpphbr0 -c security.nesting=true -c security.guestapi=false \
  -c limits.cpu="$(python3 -c 'import json; print(json.load(open("experiment/vm/host/host.json"))["eval_cpuset"])')" >/dev/null
incus start "$name"
for _ in $(seq 120); do incus exec "$name" -T -n -- test -e /run/cpph-ready && break; sleep 0.5; done
incus file push -q --uid "$uid" --gid "$uid" --mode 0644 "$tar" "$name/home/cpph/h.tar"
incus exec "$name" -T -n --user "$uid" --group "$uid" --cwd /home/cpph -- env -i PATH=/usr/local/bin:/usr/bin:/bin \
  HOME=/home/cpph UV_PYTHON_INSTALL_DIR=/opt/uv/python UV_CACHE_DIR=/opt/uv/cache UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy \
  sh -c 'mkdir r && tar -xf h.tar -C r && cd r && git init -q && uv sync --frozen --offline -q && uv run --frozen --offline pytest -q harness/tests'
