"""Owner notifications through ntfy (decision log 2026-11-18).

The topic lives outside the repository in ~/.config/cpph/ntfy.json ({"server": ..., "topic": ...},
mode 0600); CPPH_NTFY_CONFIG overrides the path, and CPPH_NTFY=0 turns notifications off (tests).
Messages carry only the batch name, its state, counts, and times: never prompts, scores, tokens,
or paths under results/. A failed send is logged and never stops a batch.
"""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path

DEFAULT_CONFIG = Path.home() / ".config" / "cpph" / "ntfy.json"
PRIORITY = {"low": "2", "default": "3", "high": "4", "urgent": "5"}


def config_path() -> Path:
    return Path(os.environ.get("CPPH_NTFY_CONFIG") or DEFAULT_CONFIG)


def enabled() -> bool:
    return os.environ.get("CPPH_NTFY", "1") != "0" and config_path().is_file()


def send(title: str, message: str, priority: str = "default", tags: str = "") -> dict:
    """POST one message. Returns a small record for the batch events (no topic in it)."""
    rec = {"title": title, "message": message, "priority": priority, "sent": False}
    if not enabled():
        rec["skipped"] = "notifications disabled or not configured"
        return rec
    try:
        cfg = json.loads(config_path().read_text())
        url = cfg.get("server", "https://ntfy.sh").rstrip("/") + "/" + cfg["topic"]
        headers = {"Title": title, "Priority": PRIORITY.get(priority, "3")}
        if tags:
            headers["Tags"] = tags
        req = urllib.request.Request(url, data=message.encode(), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=15) as resp:
            rec["sent"] = 200 <= resp.status < 300
    except Exception as exc:  # never fail a batch over a notification
        rec["error"] = type(exc).__name__
    return rec
