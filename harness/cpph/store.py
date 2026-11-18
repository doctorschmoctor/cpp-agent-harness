"""On-disk state under <checkout>/.cpph: state.json, config.json, audit.jsonl, runs/."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from contextlib import contextmanager
from pathlib import Path

from .commands import now_iso

STATE_DIR = ".cpph"


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


class Store:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.dir = self.root / STATE_DIR
        self.state_path = self.dir / "state.json"
        self.config_path = self.dir / "config.json"
        self.audit_path = self.dir / "audit.jsonl"

    def exists(self) -> bool:
        return self.state_path.is_file()

    @contextmanager
    def locked(self):
        """Serialize mutating operations across processes (CLI and MCP server)."""
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self.dir / "lock", "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def read_json(self, path: Path):
        return json.loads(path.read_text())

    def write_json(self, path: Path, obj) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n")
        os.replace(tmp, path)

    def load_state(self) -> dict:
        return self.read_json(self.state_path)

    def save_state(self, state: dict) -> None:
        self.write_json(self.state_path, state)

    def load_config(self) -> dict:
        return self.read_json(self.config_path)

    def config_sha256(self) -> str:
        return hashlib.sha256(self.config_path.read_bytes()).hexdigest()

    # --- audit log: append-only JSONL with a hash chain -------------------
    def _last_hash(self) -> str:
        if not self.audit_path.exists():
            return "0" * 64
        last = ""
        with open(self.audit_path) as f:
            for line in f:
                if line.strip():
                    last = line
        return json.loads(last)["hash"] if last else "0" * 64

    def audit(self, event: str, **data) -> dict:
        self.dir.mkdir(parents=True, exist_ok=True)
        body = {"ts": now_iso(), "event": event, **data, "prev": self._last_hash()}
        body["hash"] = hashlib.sha256(_canonical(body).encode()).hexdigest()
        with open(self.audit_path, "a") as f:
            f.write(json.dumps(body, sort_keys=True) + "\n")
        return body

    def audit_events(self) -> list[dict]:
        if not self.audit_path.exists():
            return []
        return [json.loads(line) for line in self.audit_path.read_text().splitlines() if line.strip()]

    def verify_audit(self) -> dict:
        prev = "0" * 64
        events = self.audit_events()
        for i, ev in enumerate(events):
            body = {k: v for k, v in ev.items() if k != "hash"}
            if ev.get("prev") != prev or hashlib.sha256(_canonical(body).encode()).hexdigest() != ev.get("hash"):
                return {"intact": False, "events": len(events), "first_bad_line": i + 1}
            prev = ev["hash"]
        return {"intact": True, "events": len(events)}
