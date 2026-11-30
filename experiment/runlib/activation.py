"""Activation evidence per run (HOST.md "Verifying activation from the trace").

Installation alone never counts as activation. Evidence comes from the rollouts (skills catalog,
injected `<skill>` fragments, tool calls of every thread), the main thread's --json stream
(commands, MCP calls), and workspace artifacts. Every run gets a record, whatever it shows.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ENTRY_SKILL = {"none": None, "cpph": "cpp-perf", "cpph-nostop": "cpp-perf", "pstack": "poteto-mode",
               "superpowers": "using-superpowers"}
SKILL_PATH = re.compile(r"\.agents/skills/([A-Za-z0-9._-]+)/([A-Za-z0-9._/-]+)")
CATALOG_LINE = re.compile(r"^- ([A-Za-z0-9._:-]+):", re.M)
INJECTED = re.compile(r"<skill>\s*<name>([^<]+)</name>")
CPPH_CLI = re.compile(r"(?:^|[\s;&|()'\"/`])cpph(?:\s+--root\s+\S+)?\s+([a-z][a-z_-]*)(?:\s+([a-z][a-z_-]*))?")
CPPH_MCP = re.compile(r"cpph")


def _texts_of_calls(thread_items: list[dict]) -> list[str]:
    out = []
    for p in thread_items:
        for key in ("arguments", "input"):
            v = p.get(key)
            if isinstance(v, str):
                out.append(v)
            elif v is not None:
                out.append(json.dumps(v))
        action = p.get("action")
        if action is not None:
            out.append(json.dumps(action))
    return out


def _catalog(developer_texts: list[str]) -> dict:
    blocks = [t for t in developer_texts if "<skills_instructions>" in t]
    if not blocks:
        return {"present": False, "skills": []}
    names = sorted({m for b in blocks for m in CATALOG_LINE.findall(b.split("### Available skills", 1)[-1])})
    return {"present": True, "skills": names, "blocks": len(blocks)}


def _cpph_cli(commands: list[str]) -> dict:
    counts: dict[str, int] = {}
    for c in commands:
        for m in CPPH_CLI.finditer(c or ""):
            sub = m.group(1) if m.group(1) not in ("check", "goal", "attempt", "context", "review", "audit") \
                else f"{m.group(1)} {m.group(2) or ''}".strip()
            counts[sub] = counts.get(sub, 0) + 1
    return dict(sorted(counts.items()))


def workspace_artifacts(ws: Path, base_commit: str | None) -> dict:
    """Condition state and side effects visible in the pulled workspace (read without running git)."""
    out: dict = {}
    state = ws / ".cpph" / "state.json"
    if state.is_file():
        try:
            st = json.loads(state.read_text())
            atts = st.get("attempts") or {}
            atts = list(atts.values()) if isinstance(atts, dict) else atts
            out["cpph"] = {"goal_declared": bool(st.get("goal")), "attempts": len(atts),
                           "attempt_states": sorted(str(a.get("state")) for a in atts if isinstance(a, dict))}
        except (ValueError, OSError) as exc:
            out["cpph"] = {"error": f"state.json unreadable: {type(exc).__name__}"}
        audit = ws / ".cpph" / "audit.jsonl"
        if audit.is_file():
            ops: dict[str, int] = {}
            for line in audit.read_text(errors="replace").splitlines():
                try:
                    op = json.loads(line).get("op") or json.loads(line).get("event") or "?"
                except ValueError:
                    op = "?"
                ops[op] = ops.get(op, 0) + 1
            out.setdefault("cpph", {})["audit_ops"] = dict(sorted(ops.items()))
    for rel in ("docs/superpowers", ".superpowers", ".worktrees"):
        p = ws / rel
        if p.exists():
            out.setdefault("superpowers_paths", {})[rel] = sum(1 for f in p.rglob("*") if f.is_file())
    out["git_refs_moved"] = _refs_moved(ws / ".git", base_commit)
    return out


def _refs_moved(gitdir: Path, base_commit: str | None) -> dict | None:
    if not gitdir.is_dir() or not base_commit:
        return None
    refs = {}
    heads = gitdir / "refs" / "heads"
    if heads.is_dir():
        for f in heads.rglob("*"):
            if f.is_file():
                refs[str(f.relative_to(gitdir))] = f.read_text(errors="replace").strip()
    packed = gitdir / "packed-refs"
    if packed.is_file():
        for line in packed.read_text(errors="replace").splitlines():
            parts = line.split()
            if len(parts) == 2 and not line.startswith(("#", "^")):
                refs.setdefault(parts[1], parts[0])
    moved = {k: v for k, v in refs.items() if v != base_commit}
    return {"branches": len(refs), "moved": moved}


def collect(condition: str, usage_raw_threads: dict, streams: list[dict], workspace: Path | None,
            base_commit: str | None) -> dict:
    """Build activation.json. usage_raw_threads is usage.parse_threads() output."""
    main = [t for t in usage_raw_threads.values()
            if not (isinstance((t.get("session_meta") or {}).get("source"), dict))]
    dev_texts = [x for t in usage_raw_threads.values() for x in t["developer_texts"]]
    user_texts = [x for t in usage_raw_threads.values() for x in t["user_texts"]]
    call_texts = [x for t in usage_raw_threads.values() for x in _texts_of_calls(t["response_items"])]
    stream_cmds = [c.get("command") or "" for s in streams for c in s.get("commands", [])]
    # Rollouts cover every thread; the main stream repeats the main thread's commands, so it is
    # only used when no rollout was recovered.
    all_cmds = call_texts if usage_raw_threads else stream_cmds

    skill_reads: dict[str, set] = {}
    for c in all_cmds:
        for name, f in SKILL_PATH.findall(c):
            skill_reads.setdefault(name, set()).add(f)
    injected = sorted({n.strip() for t in user_texts for n in INJECTED.findall(t)})
    mcp_stream = [m for s in streams for m in s.get("mcp_calls", []) if m.get("server") == "cpph"]
    mcp_rollout: dict[str, int] = {}
    for t in usage_raw_threads.values():
        for p in t["response_items"]:
            if p.get("type") == "function_call":
                full = f"{p.get('namespace') or ''}{p.get('name') or ''}"
                if full.startswith("mcp__cpph") or (p.get("namespace") or "").startswith("mcp__cpph"):
                    tool = (p.get("name") or "").split("__")[-1]
                    mcp_rollout[tool] = mcp_rollout.get(tool, 0) + 1

    entry = ENTRY_SKILL.get(condition)
    catalog = _catalog(dev_texts)
    rec = {
        "condition": condition,
        "entry_skill": entry,
        "skills_catalog": catalog,
        "entry_skill_in_catalog": None if entry is None else entry in catalog["skills"],
        "skill_injections": injected,
        "entry_skill_injected": None if entry is None else entry in injected,
        "skill_files_read": {k: sorted(v) for k, v in sorted(skill_reads.items())},
        "entry_skill_read": None if entry is None else entry in skill_reads,
        "cpph_cli_invocations": _cpph_cli(all_cmds),
        "cpph_mcp_calls_main_stream": [{"tool": m.get("tool"), "status": m.get("status")} for m in mcp_stream],
        "cpph_mcp_calls_rollout": dict(sorted(mcp_rollout.items())),
        "main_threads": len(main),
        "workspace": workspace_artifacts(workspace, base_commit) if workspace and workspace.is_dir() else None,
    }
    activated = {
        "none": None,
        "cpph": bool(rec["cpph_cli_invocations"] or rec["cpph_mcp_calls_rollout"] or mcp_stream),
        "cpph-nostop": bool(rec["cpph_cli_invocations"] or rec["cpph_mcp_calls_rollout"] or mcp_stream),
        "pstack": bool(rec["entry_skill_injected"] or rec["entry_skill_read"]),
        "superpowers": bool(skill_reads),  # auto-activation: the agent must open a skill itself
    }[condition]
    rec["activated"] = activated
    rec["activated_rule"] = {
        "none": "no controls",
        "cpph": "at least one cpph CLI command or cpph MCP call by any thread",
        "cpph-nostop": "at least one cpph CLI command or cpph MCP call by any thread",
        "pstack": "$poteto-mode injected or a pstack skill file opened",
        "superpowers": "at least one skill file under ~/.agents/skills opened",
    }[condition]
    return rec
