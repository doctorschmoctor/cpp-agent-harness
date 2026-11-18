#!/usr/bin/python3
"""Runs as root inside a run VM (system Python 3.12): print the token total so far.

Sums, over every rollout file under the sessions directory, the last
event_msg/token_count `info.total_token_usage.total_tokens`. Only the tail of each file is read.
Output: {"files": n, "total_tokens": n, "per_file": {...}} on one line.
"""

import glob
import json
import os
import sys

TAIL = 4 * 1024 * 1024


def last_total(path):
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - TAIL))
        data = f.read()
    for line in reversed(data.splitlines()):
        if b'"token_count"' not in line:
            continue
        try:
            info = json.loads(line)["payload"]["info"]
            return int(info["total_token_usage"]["total_tokens"])
        except (ValueError, KeyError, TypeError):
            continue
    return 0


def main():
    root = sys.argv[1]
    per = {}
    for path in sorted(glob.glob(os.path.join(root, "**", "rollout-*.jsonl"), recursive=True)):
        try:
            per[os.path.relpath(path, root)] = last_total(path)
        except OSError:
            continue
    print(json.dumps({"files": len(per), "total_tokens": sum(per.values()), "per_file": per}))


if __name__ == "__main__":
    main()
