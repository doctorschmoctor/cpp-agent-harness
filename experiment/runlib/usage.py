"""Token accounting from Codex rollouts (all threads) and the main thread's --json stream.

Rollout format (codex-rs 0.167.0, history/src/rollout_payload.rs): one JSON object per line,
{"timestamp", "type", "payload"} with type in session_meta | turn_context | response_item |
event_msg | token_usage_record | compacted | ... . Per thread:

* token_usage_record payloads are per response (response_id, usage); they are the primary source,
  deduplicated by response_id within a thread, so a resumed thread that re-reads or appends to
  its rollout is not double counted.
* event_msg/token_count carries the thread's cumulative total_token_usage; it is the fallback and
  the cross-check.
* turn_context.model/effort is the served model per thread.

The exec --json `turn.completed.usage` covers only the main thread (exec/src/lib.rs drops other
threads' notifications), so it is reconciled against the main thread's rollout total.

Missing values are None, never 0.
"""

from __future__ import annotations

import json
from pathlib import Path

USAGE_FIELDS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens",
                "reasoning_output_tokens", "total_tokens")
STREAM_FIELDS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens",
                 "reasoning_output_tokens")
TOOL_CALL_TYPES = ("function_call", "custom_tool_call", "local_shell_call", "tool_search_call", "web_search_call")
SPAWN_TOOL_NAMES = ("spawn_agent",)
LONG_CONTEXT_INPUT = 272_000


# --------------------------------------------------------------------------- reading


def read_jsonl(path: Path) -> tuple[list[dict], int]:
    """Parsed objects and the number of lines that were not JSON objects."""
    data = path.read_bytes()
    if path.name.endswith(".zst"):
        from compression import zstd  # Python 3.14+ standard library
        data = zstd.decompress(data)
    rows, bad = [], 0
    for line in data.decode(errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            bad += 1
            continue
        if isinstance(obj, dict):
            rows.append(obj)
        else:
            bad += 1
    return rows, bad


def rollout_files(sessions_dir: Path) -> list[Path]:
    if not sessions_dir.is_dir():
        return []
    return sorted(p for p in sessions_dir.rglob("rollout-*") if p.is_file() and
                  (p.name.endswith(".jsonl") or p.name.endswith(".jsonl.zst")))


# --------------------------------------------------------------------------- usage arithmetic


def usage_of(obj) -> dict | None:
    """Normalize a usage object; absent fields become None."""
    if not isinstance(obj, dict):
        return None
    return {f: (obj[f] if isinstance(obj.get(f), (int, float)) and not isinstance(obj.get(f), bool) else None)
            for f in USAGE_FIELDS}


def add_usage(items: list[dict]) -> dict:
    """Field-wise sum; a field is None if any item lacks it (or there are no items)."""
    out = {}
    for f in USAGE_FIELDS:
        vals = [u.get(f) for u in items]
        out[f] = None if not vals or any(v is None for v in vals) else sum(vals)
    return out


def _subagent_info(source) -> dict | None:
    if isinstance(source, dict) and "subagent" in source:
        sub = source["subagent"]
        if isinstance(sub, dict) and "thread_spawn" in sub:
            ts = sub["thread_spawn"] or {}
            return {"kind": "thread_spawn", "parent_thread_id": ts.get("parent_thread_id"), "depth": ts.get("depth"),
                    "agent_role": ts.get("agent_role") or ts.get("agent_type"), "agent_nickname": ts.get("agent_nickname")}
        return {"kind": sub if isinstance(sub, str) else next(iter(sub), None) if isinstance(sub, dict) else None}
    return None


def tool_name(payload: dict) -> str:
    t = payload.get("type")
    if t in ("function_call", "custom_tool_call"):
        ns = payload.get("namespace") or ""
        return f"{ns}{payload.get('name', '')}"
    return t or "unknown"


# --------------------------------------------------------------------------- per thread


def parse_threads(sessions_dir: Path) -> dict[str, dict]:
    """Group rollout lines by thread id and summarize each thread."""
    threads: dict[str, dict] = {}
    for path in rollout_files(sessions_dir):
        rows, bad = read_jsonl(path)
        tid = None
        for row in rows:
            if row.get("type") == "session_meta":
                tid = (row.get("payload") or {}).get("id")
                break
        tid = tid or f"unknown:{path.name}"
        th = threads.setdefault(tid, {
            "thread_id": tid, "files": [], "bad_lines": 0, "session_meta": None, "turn_contexts": [],
            "records": {}, "records_without_id": [], "token_counts": [], "rate_limits": [], "tool_calls": {},
            "response_items": [], "user_texts": [], "developer_texts": [], "spawn_calls": 0,
        })
        th["files"].append(str(path.relative_to(sessions_dir)))
        th["bad_lines"] += bad
        for row in rows:
            typ, p = row.get("type"), row.get("payload") or {}
            if typ == "session_meta" and th["session_meta"] is None:
                th["session_meta"] = p
            elif typ == "turn_context":
                th["turn_contexts"].append({"model": p.get("model"), "effort": p.get("effort"),
                                            "turn_id": p.get("turn_id"), "timestamp": row.get("timestamp")})
            elif typ == "token_usage_record":
                rid = p.get("response_id")
                if rid:
                    th["records"].setdefault(rid, usage_of(p.get("usage")))
                else:
                    th["records_without_id"].append(usage_of(p.get("usage")))
            elif typ == "event_msg" and p.get("type") == "token_count":
                info = p.get("info")
                if isinstance(info, dict) and info.get("total_token_usage") is not None:
                    th["token_counts"].append(usage_of(info.get("total_token_usage")))
                if p.get("rate_limits"):
                    th["rate_limits"].append({"timestamp": row.get("timestamp"), **p["rate_limits"]})
            elif typ == "response_item":
                ptype = p.get("type")
                if ptype in TOOL_CALL_TYPES:
                    name = tool_name(p)
                    th["tool_calls"][name] = th["tool_calls"].get(name, 0) + 1
                    if ptype == "function_call" and p.get("name") in SPAWN_TOOL_NAMES:
                        th["spawn_calls"] += 1
                    th["response_items"].append(p)
                elif ptype == "message":
                    texts = [c.get("text", "") for c in p.get("content") or [] if isinstance(c, dict)]
                    if p.get("role") == "user":
                        th["user_texts"].extend(texts)
                    elif p.get("role") == "developer":
                        th["developer_texts"].extend(texts)
    return threads


def thread_summary(th: dict) -> dict:
    meta = th["session_meta"] or {}
    sub = _subagent_info(meta.get("source"))
    records = list(th["records"].values()) + th["records_without_id"]
    from_records = add_usage(records) if records else None
    last_total = th["token_counts"][-1] if th["token_counts"] else None
    if from_records is not None:
        totals, method = from_records, "token_usage_record"
    elif last_total is not None:
        totals, method = last_total, "token_count_total"
    else:
        totals, method = {f: None for f in USAGE_FIELDS}, "unavailable"
    consistent = None
    if from_records is not None and last_total is not None:
        consistent = all(from_records[f] == last_total[f] for f in USAGE_FIELDS if last_total[f] is not None
                         and from_records[f] is not None)
    models = sorted({t["model"] for t in th["turn_contexts"] if t.get("model")})
    efforts = sorted({t["effort"] for t in th["turn_contexts"] if t.get("effort")})
    return {
        "thread_id": th["thread_id"],
        "role": "subagent" if sub else "main",
        "source": meta.get("source"),
        "subagent": sub,
        "parent_thread_id": (sub or {}).get("parent_thread_id") or meta.get("parent_thread_id"),
        "cli_version": meta.get("cli_version"),
        "files": th["files"],
        "bad_lines": th["bad_lines"],
        "models": models,
        "efforts": efforts,
        "turn_contexts": len(th["turn_contexts"]),
        "responses": len(records),
        "usage": totals,
        "usage_method": method,
        "records_vs_token_count_consistent": consistent,
        "tool_calls": dict(sorted(th["tool_calls"].items())),
        "tool_calls_total": sum(th["tool_calls"].values()),
        "spawn_agent_calls": th["spawn_calls"],
    }


# --------------------------------------------------------------------------- cost


def cost_estimate(threads: dict[str, dict], prices: dict) -> dict:
    """Estimated USD at API list prices. Per response: uncached input = input - cached - cache_write
    (assumes input_tokens includes cached and cache-write tokens), output includes reasoning,
    cache writes at the 30-minute tier, long-context tier when a response's input exceeds 272K."""
    short, long_ = prices["usd_per_1m"], prices["usd_per_1m_long_context_over_272k_input"]
    total, notes, complete = 0.0, [], True

    def one(u: dict, tier: dict) -> float | None:
        need = ("input_tokens", "cached_input_tokens", "output_tokens")
        if any(u.get(f) is None for f in need):
            return None
        cw = u.get("cache_write_input_tokens") or 0
        uncached = u["input_tokens"] - u["cached_input_tokens"] - cw
        if uncached < 0:
            notes.append("negative uncached input; cache counts may not be included in input_tokens")
            uncached = max(0, u["input_tokens"] - u["cached_input_tokens"])
        return (uncached * tier["input"] + u["cached_input_tokens"] * tier["cached_input"]
                + cw * tier["cache_write_30m"] + u["output_tokens"] * tier["output"]) / 1e6

    per_thread = {}
    for tid, th in threads.items():
        records = list(th["records"].values()) + th["records_without_id"]
        if records:
            parts = [one(u, long_ if (u.get("input_tokens") or 0) > LONG_CONTEXT_INPUT else short) for u in records]
            c = None if any(p is None for p in parts) else sum(parts)
        elif th["token_counts"]:
            c = one(th["token_counts"][-1], short)
            notes.append(f"{tid}: no per-response records; short-context tier assumed")
        else:
            c = None
        per_thread[tid] = None if c is None else round(c, 6)
        if c is None:
            complete = False
        else:
            total += c
    return {"label": "ESTIMATE at API list prices; runs are billed to a ChatGPT subscription",
            "usd": round(total, 6) if any(v is not None for v in per_thread.values()) else None, "complete": complete and bool(per_thread),
            "per_thread_usd": per_thread, "price_source": prices.get("source"),
            "assumptions": ["input_tokens includes cached_input_tokens and cache_write_input_tokens",
                            "output_tokens includes reasoning_output_tokens",
                            "cache writes priced at the 30-minute tier"],
            "notes": sorted(set(notes))}


# --------------------------------------------------------------------------- --json stream


def parse_stream(path: Path) -> dict:
    """Summarize one `codex exec --json` stdout file."""
    if not path.exists():
        return {"present": False}
    rows, bad = read_jsonl(path)
    out = {"present": True, "events": len(rows), "non_json_lines": bad, "thread_id": None, "turns_started": 0,
           "turns_completed": 0, "turns_failed": 0, "last_usage": None, "usages": [], "errors": [],
           "agent_messages": [], "commands": [], "mcp_calls": [], "collab_calls": [], "file_changes": [],
           "item_counts": {}}
    for ev in rows:
        t = ev.get("type")
        if t == "thread.started":
            out["thread_id"] = out["thread_id"] or ev.get("thread_id")
        elif t == "turn.started":
            out["turns_started"] += 1
        elif t == "turn.completed":
            out["turns_completed"] += 1
            u = ev.get("usage")
            if isinstance(u, dict):
                norm = {f: (u.get(f) if isinstance(u.get(f), int) else None) for f in STREAM_FIELDS}
                out["usages"].append(norm)
                out["last_usage"] = norm
        elif t == "turn.failed":
            out["turns_failed"] += 1
            out["errors"].append({"kind": "turn.failed", "message": ((ev.get("error") or {}).get("message") or "")})
        elif t == "error":
            out["errors"].append({"kind": "error", "message": ev.get("message") or ""})
        elif t == "item.completed":
            item = ev.get("item") or {}
            it = item.get("type")
            out["item_counts"][it] = out["item_counts"].get(it, 0) + 1
            if it == "agent_message":
                out["agent_messages"].append(item.get("text") or "")
            elif it == "command_execution":
                out["commands"].append({"command": item.get("command"), "exit_code": item.get("exit_code"),
                                        "status": item.get("status")})
            elif it == "mcp_tool_call":
                out["mcp_calls"].append({"server": item.get("server"), "tool": item.get("tool"),
                                         "status": item.get("status"), "error": (item.get("error") or {}).get("message")})
            elif it == "collab_tool_call":
                out["collab_calls"].append({"tool": item.get("tool"), "receiver_thread_ids": item.get("receiver_thread_ids"),
                                            "status": item.get("status")})
            elif it == "file_change":
                out["file_changes"].extend(c.get("path") for c in item.get("changes") or [])
            elif it == "error":
                out["errors"].append({"kind": "item.error", "message": item.get("message") or ""})
    return out


# --------------------------------------------------------------------------- run level


def reconcile(main_rollout_usage: dict | None, streams: list[dict]) -> dict:
    """Compare the main thread's rollout total with the --json usage of the invocations
    (the initial exec and an optional resume)."""
    finals = [s["last_usage"] for s in streams if s.get("present") and s.get("last_usage")]
    if main_rollout_usage is None or all(main_rollout_usage.get(f) is None for f in STREAM_FIELDS):
        return {"status": "unavailable", "reason": "no main-thread rollout usage"}
    if not finals:
        return {"status": "unavailable", "reason": "no turn.completed usage in the --json stream",
                "rollout": {f: main_rollout_usage.get(f) for f in STREAM_FIELDS}}
    ro = {f: main_rollout_usage.get(f) for f in STREAM_FIELDS}
    cumulative = finals[-1]
    per_invocation = {f: (None if any(u.get(f) is None for u in finals) else sum(u[f] for u in finals))
                      for f in STREAM_FIELDS}
    complete_streams = all(s.get("last_usage") for s in streams if s.get("present"))
    if cumulative == ro:
        status = "match_cumulative"
    elif per_invocation == ro:
        status = "match_per_invocation"
    else:
        status = "mismatch"
    return {"status": status, "rollout": ro, "stream_last": cumulative, "stream_sum": per_invocation,
            "all_invocations_completed": complete_streams,
            "diff_vs_last": {f: (None if ro[f] is None or cumulative.get(f) is None else ro[f] - cumulative[f])
                             for f in STREAM_FIELDS}}


def account(sessions_dir: Path, stream_paths: list[Path], prices: dict, main_thread_id: str | None = None,
            expect_model: str = "gpt-6.1-terra", expect_effort: str = "high") -> dict:
    """Full usage record for one attempt."""
    raw = parse_threads(sessions_dir)
    threads = {tid: thread_summary(th) for tid, th in raw.items()}
    streams = [parse_stream(p) for p in stream_paths]
    main_id = main_thread_id or next((s["thread_id"] for s in streams if s.get("thread_id")), None)
    if main_id is None:
        mains = [t for t in threads.values() if t["role"] == "main"]
        main_id = mains[0]["thread_id"] if len(mains) == 1 else None
    with_usage = [t for t in threads.values() if t["usage_method"] != "unavailable"]
    total = add_usage([t["usage"] for t in with_usage]) if with_usage else {f: None for f in USAGE_FIELDS}
    subagents = [t for t in threads.values() if t["role"] == "subagent"]
    models = sorted({m for t in threads.values() for m in t["models"]})
    deviations = [{"thread_id": t["thread_id"], "role": t["role"], "models": t["models"], "efforts": t["efforts"]}
                  for t in threads.values()
                  if t["models"] != [expect_model] or t["efforts"] != [expect_effort]]
    stream_tools = {
        "command_execution": sum(len(s.get("commands", [])) for s in streams),
        "mcp_tool_call": sum(len(s.get("mcp_calls", [])) for s in streams),
        "collab_tool_call": sum(len(s.get("collab_calls", [])) for s in streams),
        "file_change": sum(s.get("item_counts", {}).get("file_change", 0) for s in streams),
    }
    return {
        "method": "sum over threads of per-response token_usage_record (fallback: final token_count total) "
                  "from CODEX_HOME/sessions rollouts",
        "main_thread_id": main_id,
        "threads": threads,
        "thread_count": len(threads),
        "subagent_threads": len(subagents),
        "threads_without_usage": sorted(t["thread_id"] for t in threads.values() if t["usage_method"] == "unavailable"),
        "total": total,
        "total_complete": bool(threads) and len(with_usage) == len(threads),
        "served_models": models,
        "model_deviations": deviations,
        "reconciliation": reconcile(threads.get(main_id, {}).get("usage") if main_id else None, streams),
        "tool_calls": {
            "rollout_total_all_threads": sum(t["tool_calls_total"] for t in threads.values()),
            "rollout_by_name": _merge_counts([t["tool_calls"] for t in threads.values()]),
            "stream_main_thread": stream_tools,
        },
        "subagent_calls": {
            "spawn_agent_rollout": sum(t["spawn_agent_calls"] for t in threads.values()),
            "spawn_agent_stream": sum(1 for s in streams for c in s.get("collab_calls", []) if c.get("tool") == "spawn_agent"),
            "subagent_threads": len(subagents),
        },
        "cost_estimate": cost_estimate(raw, prices),
        "rate_limits_last": max((rl for th in raw.values() for rl in th["rate_limits"]),
                                key=lambda rl: rl.get("timestamp") or "", default=None),
    }


def _merge_counts(dicts: list[dict]) -> dict:
    out: dict[str, int] = {}
    for d in dicts:
        for k, v in d.items():
            out[k] = out.get(k, 0) + v
    return dict(sorted(out.items()))
