"""Scan and redact a staged run directory before it is moved under results/.

Two detectors: exact strings taken from the owner's Codex auth file (needles, read in memory
and never printed), and generic credential shapes (JWTs, OpenAI/Anthropic keys, token JSON
fields). Credential files themselves (auth.json, auth.lock, .env dumps) are deleted.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

CREDENTIAL_FILE_NAMES = {"auth.json", "auth.lock", ".credentials.json"}
GENERIC = (
    ("jwt", re.compile(rb"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("openai_key", re.compile(rb"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{20,}")),
    ("anthropic_key", re.compile(rb"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("token_field", re.compile(rb'"(?:refresh_token|access_token|id_token|api_key|OPENAI_API_KEY)"\s*:\s*"[^"]{12,}"')),
    ("env_key", re.compile(rb"\b(?:OPENAI_API_KEY|CODEX_API_KEY|ANTHROPIC_API_KEY|CLAUDE_CODE_OAUTH_TOKEN)=[^\s\"']{8,}")),
)
REDACTED = b"[REDACTED]"


def needles_from_auth(path: Path | None) -> list[bytes]:
    """High-entropy strings (>= 24 chars) in the auth file, plus JWT segments."""
    if path is None or not path.is_file():
        return []
    found: set[str] = set()

    def walk(v) -> None:
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, str) and len(v) >= 24:
            found.add(v)
            found.update(p for p in v.split(".") if len(p) >= 24)

    try:
        walk(json.loads(path.read_bytes()))
    except (OSError, ValueError):
        return []
    return sorted((n.encode() for n in found), key=len, reverse=True)


def scan_and_redact(root: Path, needles: list[bytes]) -> dict:
    """Redact in place. Returns what was found, by file and detector (never the secret)."""
    report = {"files_scanned": 0, "deleted_credential_files": [], "needle_hits": [], "generic_hits": [], "redactions": 0}
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        rel = str(path.relative_to(root))
        if path.name in CREDENTIAL_FILE_NAMES:
            path.unlink()
            report["deleted_credential_files"].append(rel)
            continue
        report["files_scanned"] += 1
        data = path.read_bytes()
        new = data
        for n in needles:
            if n in new:
                report["needle_hits"].append(rel)
                report["redactions"] += new.count(n)
                new = new.replace(n, REDACTED)
        for name, pat in GENERIC:
            hits = pat.findall(new)
            if hits:
                report["generic_hits"].append({"file": rel, "detector": name, "count": len(hits)})
                report["redactions"] += len(hits)
                new = pat.sub(REDACTED, new)
        if new != data:
            path.write_bytes(new)
    report["needle_hits"] = sorted(set(report["needle_hits"]))
    report["clean_after_redaction"] = not scan_only(root, needles)
    return report


def scan_only(root: Path, needles: list[bytes]) -> list[str]:
    hits = []
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        if path.name in CREDENTIAL_FILE_NAMES:
            hits.append(str(path.relative_to(root)))
            continue
        data = path.read_bytes()
        if any(n in data for n in needles) or any(p.search(data) for _, p in GENERIC):
            hits.append(str(path.relative_to(root)))
    return hits
