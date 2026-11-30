"""The identical task prompt: <condition prefix><statement body>\\n\\n<unattended clause>."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

from . import config

# The statements end with this sentence; the unattended clause already says it, so it is
# dropped to avoid saying it twice. Matched across line wraps.
_TRAILING_DELIVERABLE = re.compile(
    r"\s*Leave\s+your\s+final\s+change\s+in\s+the\s+working\s+tree\s+of\s+this\s+checkout\.\s*\Z"
)
_H1 = re.compile(r"\A\s*#\s+[^\n]*\n")


@dataclass(frozen=True)
class Prompt:
    task: str
    condition: str
    prefix: str
    text: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


def statement_body(statement: str) -> str:
    """Statement text without its leading `# Title` line and without the trailing
    deliverable sentence. Line breaks inside the body are kept as written."""
    body = _H1.sub("", statement, count=1)
    body = _TRAILING_DELIVERABLE.sub("", body)
    return body.strip()


def condition_prefix(condition: str) -> str:
    if condition == "none":
        return ""
    if condition in config.CPPH_CONDITIONS:
        return config.CPPH_PREFIX
    baseline = next(b for b in config.pins()["baselines"] if b["condition"] == condition)
    return baseline["hosts"][config.HOST].get("prompt_prefix", "")


def build(task: str, condition: str, tasks_dir: Path = config.TASKS_DIR) -> Prompt:
    manifest = json.loads((tasks_dir / task / "task.json").read_text())
    statement = (tasks_dir / task / manifest.get("statement", "statement.md")).read_text()
    prefix = condition_prefix(condition)
    text = f"{prefix}{statement_body(statement)}\n\n{config.UNATTENDED_CLAUSE}"
    return Prompt(task, condition, prefix, text)
