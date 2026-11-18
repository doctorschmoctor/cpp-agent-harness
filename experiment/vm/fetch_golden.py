"""Download the published golden image, verify its sha256, and import it as cpph-golden.

    uv run python experiment/vm/fetch_golden.py [--force-download] [--no-import] [--dest-dir DIR] [--via auto|gh|url]

The asset named in golden.image.json ("release") is saved to ../vm-images/ (export_dir).
The download uses `gh release download` first; if that fails, it falls back to the asset
URL. For a private repository the fallback needs GH_TOKEN or GITHUB_TOKEN, which is sent
to the GitHub API only and never printed. A file that is already present with the
recorded sha256 is not downloaded again. The import is the same as
`runvm.py refresh-golden`: it checks the sha256 again, replaces cpph-golden, and records
the refresh.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import runvm  # noqa: E402


def via_gh(rel: dict, dest_dir: Path) -> Path | None:
    if shutil.which("gh") is None:
        print("gh not found; using the direct URL")
        return None
    proc = subprocess.run(["gh", "release", "download", rel["tag"], "--repo", rel["repo"], "--pattern", rel["asset"],
                           "--dir", str(dest_dir), "--clobber"], capture_output=True, text=True)
    if proc.returncode != 0:
        print(f"gh release download failed ({proc.returncode}): {proc.stderr.strip()[:300]}; using the direct URL")
        return None
    return dest_dir / rel["asset"]


def via_url(rel: dict, dest_dir: Path) -> Path:
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        # Private repositories serve release assets through the API, not the browser URL.
        api = f"https://api.github.com/repos/{rel['repo']}/releases/tags/{rel['tag']}"
        req = urllib.request.Request(api, headers={"Accept": "application/vnd.github+json"})
        req.add_unredirected_header("Authorization", f"Bearer {token}")
        with urllib.request.urlopen(req, timeout=60) as resp:
            assets = json.load(resp)["assets"]
        asset = next((a for a in assets if a["name"] == rel["asset"]), None)
        if asset is None:
            raise SystemExit(f"release {rel['tag']} has no asset {rel['asset']}")
        req = urllib.request.Request(asset["url"], headers={"Accept": "application/octet-stream"})
        req.add_unredirected_header("Authorization", f"Bearer {token}")
    else:
        req = urllib.request.Request(rel["url"])
    out = dest_dir / rel["asset"]
    with urllib.request.urlopen(req, timeout=60) as resp, open(out, "wb") as f:
        shutil.copyfileobj(resp, f, length=1 << 20)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force-download", action="store_true", help="download even if a verified file is present")
    ap.add_argument("--no-import", action="store_true", help="only download and verify")
    ap.add_argument("--dest-dir", type=Path, help="download here instead of export_dir (the import then uses this copy)")
    ap.add_argument("--via", choices=("auto", "gh", "url"), default="auto", help="download method (default: gh, then URL)")
    a = ap.parse_args(argv)
    image = runvm.golden_image()
    rel = image.get("release")
    if not rel:
        print("golden.image.json has no release; build the image with build_golden.py instead", file=sys.stderr)
        return 1
    dest = (a.dest_dir.resolve() / rel["asset"]) if a.dest_dir else Path(image["file"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and not a.force_download and runvm.sha256_file(dest) == image["sha256"]:
        print(f"{dest} present with the recorded sha256; not downloading")
    else:
        with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".fetch-") as tmp:
            got = via_gh(rel, Path(tmp)) if a.via in ("auto", "gh") else None
            if got is None:
                if a.via == "gh":
                    return 1
                try:
                    got = via_url(rel, Path(tmp))
                except urllib.error.HTTPError as exc:
                    hint = " (private repository: log in with `gh auth login` or set GH_TOKEN)" if exc.code in (401, 403, 404) else ""
                    print(f"download failed: HTTP {exc.code}{hint}", file=sys.stderr)
                    return 1
            sha = runvm.sha256_file(got)
            if sha != image["sha256"]:
                print(f"downloaded {rel['asset']} has sha256 {sha}, golden.image.json expects {image['sha256']}",
                      file=sys.stderr)
                return 1
            os.replace(got, dest)
        print(f"downloaded and verified {dest}")
    if a.no_import:
        return 0
    try:
        with runvm.serial_lock():
            print(json.dumps(runvm.import_golden({**image, "file": str(dest)}), indent=2))
    except runvm.VMError as exc:
        print(f"fetch_golden: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
