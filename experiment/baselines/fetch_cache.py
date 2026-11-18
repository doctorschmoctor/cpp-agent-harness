"""Create the pinned baseline cache that install.py reads.

The cache is a sibling of the repository (../baseline-cache). It holds the
upstream baseline repositories at the SHAs in pins.json. Two sources:

    # Default: the archived cache from the repository's GitHub release.
    uv run python experiment/baselines/fetch_cache.py

    # Alternative: clone each upstream repository at its pinned SHA.
    uv run python experiment/baselines/fetch_cache.py --from-upstream

Both paths verify what they fetch: the archive's sha256 or each commit SHA. install.py verifies pinned tree ids again when it
materializes a condition.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
DEFAULT_CACHE = REPO_ROOT.parent / "baseline-cache"
PINS = HERE / "pins.json"

RELEASE = {
    "repo": "doctorschmoctor/cpp-agent-harness",
    "tag": "assets-v1",
    "asset": "baseline-cache-v2.tar.zst",
    "sha256": "4978b3424c4f5f9f630ebd835954f679d0926ab8c8739331e57f0bd944953d68",
}


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git(*argv: str) -> None:
    subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *argv], check=True)


def from_release(cache: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["gh", "release", "download", RELEASE["tag"], "--repo", RELEASE["repo"],
                        "--pattern", RELEASE["asset"], "--dir", tmp], check=True)
        archive = Path(tmp) / RELEASE["asset"]
        actual = sha256_of(archive)
        if actual != RELEASE["sha256"]:
            sys.exit(f"sha256 mismatch for {RELEASE['asset']}: {actual}")
        # The archive's top-level directory is baseline-cache/.
        staging = Path(tmp) / "x"
        staging.mkdir()
        subprocess.run(["tar", "--zstd", "-xf", str(archive), "-C", str(staging)], check=True)
        shutil.move(str(staging / "baseline-cache"), cache)


def from_upstream(cache: Path) -> None:
    cache.mkdir(parents=True)
    for baseline in json.loads(PINS.read_text())["baselines"]:
        for source in baseline["sources"].values():
            repo = cache / source["cache_dir"]
            if not repo.exists():
                git("init", "-q", str(repo))
            git("-C", str(repo), "fetch", "-q", "--depth", "1", source["url"], source["sha"])
            got = subprocess.run(["git", "-C", str(repo), "rev-parse", "FETCH_HEAD"],
                                 capture_output=True, text=True, check=True).stdout.strip()
            if got != source["sha"]:
                sys.exit(f"{source['url']}: fetched {got}, pinned {source['sha']}")
            git("-C", str(repo), "checkout", "-q", "--detach", source["sha"])
            print(f"{baseline['name']}: {source['url']} @ {source['sha'][:12]}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    ap.add_argument("--from-upstream", action="store_true")
    ap.add_argument("--force", action="store_true", help="replace an existing cache")
    args = ap.parse_args()
    if args.cache.exists():
        if not args.force:
            sys.exit(f"{args.cache} exists; pass --force to replace it")
        shutil.rmtree(args.cache)
    (from_upstream if args.from_upstream else from_release)(args.cache)
    print(f"cache ready at {args.cache}")


if __name__ == "__main__":
    main()
