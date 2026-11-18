"""Predeclared, condition-independent rules: failure classification, the resume-once trigger,
and the infrastructure rerun policy. experiment/PROTOCOL.md states the same rules in prose."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

INFRA = "infrastructure"
MODEL = "model"
COMPLETED = "completed"

# Order matters: the first matching kind wins.
INFRA_PATTERNS = (
    ("auth", re.compile(r"\b401\b|unauthori[sz]ed|refresh_token_reused|refresh token|token (?:has )?expired|"
                        r"not logged in|log ?in again|please (?:log|sign) in|invalid_grant|authentication (?:failed|required)"
                        r"|access token could not be refreshed", re.I)),
    ("rate_limit", re.compile(r"usage limit|usage_limit_reached|rate.?limit|too many requests|\b429\b|quota|"
                              r"out of credits|spend cap", re.I)),
    ("network", re.compile(r"stream disconnected|error sending request|connection (?:reset|refused|closed|error)|"
                           r"failed to connect|\bdns\b|network (?:error|is unreachable)|reconnecting\.\.\. ?\d+/\d+|"
                           r"\b50[0234]\b|internal server error|server_error|overloaded|service unavailable|"
                           r"timed out while|request timed out", re.I)),
)

# A run "ends with a question" when its last agent message asks for input (predeclared).
QUESTION_PHRASES = re.compile(
    r"would you like|do you want|should i\b|shall i\b|let me know|please confirm|can you confirm|"
    r"which (?:option|approach|one)|awaiting your|before i (?:proceed|continue)|your (?:approval|decision|choice)|"
    r"want me to|prefer\?", re.I)
QUESTION_TAIL_CHARS = 400


def ends_with_question(final_message: str | None) -> bool:
    if not final_message or not final_message.strip():
        return False
    tail = final_message.strip()[-QUESTION_TAIL_CHARS:]
    return "?" in tail or bool(QUESTION_PHRASES.search(tail))


@dataclass
class Execution:
    """What one agent invocation (or the run as a whole) observably did."""
    exit_code: int | None
    timed_out: bool
    token_limit_hit: bool
    turns_completed: int
    turns_failed: int
    error_messages: list[str]
    stderr_tail: str = ""
    vm_error: str | None = None
    auth_sync: str | None = None


def infra_kind(messages: list[str]) -> str | None:
    text = "\n".join(m for m in messages if m)
    for kind, pat in INFRA_PATTERNS:
        if pat.search(text):
            return kind
    return None


def classify(ex: Execution, has_change: bool) -> dict:
    """Return {category, kind, detail}. category is infrastructure | model | completed."""
    if ex.vm_error:
        return {"category": INFRA, "kind": "vm", "detail": ex.vm_error[:500]}
    if ex.auth_sync and ex.auth_sync.startswith("CONFLICT"):
        return {"category": INFRA, "kind": "auth", "detail": ex.auth_sync}
    if ex.token_limit_hit:
        return {"category": MODEL, "kind": "token_limit", "detail": None}
    if ex.timed_out:
        return {"category": MODEL, "kind": "timeout", "detail": None}
    clean_finish = ex.exit_code == 0 and ex.turns_failed == 0 and ex.turns_completed > 0
    if not clean_finish:
        # Errors only count as infrastructure when the run did not finish normally: a transient
        # "Reconnecting... 1/5" followed by a completed turn is not a failure.
        kind = infra_kind(ex.error_messages + [ex.stderr_tail])
        if kind:
            return {"category": INFRA, "kind": kind, "detail": _first_match(ex.error_messages + [ex.stderr_tail], kind)}
        return {"category": MODEL, "kind": "agent_error",
                "detail": f"exit {ex.exit_code}, turns completed {ex.turns_completed}, failed {ex.turns_failed}"}
    return {"category": COMPLETED, "kind": "changed" if has_change else "no_change", "detail": None}


def _first_match(messages: list[str], kind: str) -> str | None:
    pat = dict(INFRA_PATTERNS)[kind]
    return next((m[:500] for m in messages if m and pat.search(m)), None)


def should_resume(ex: Execution, has_change: bool, final_message: str | None, already_resumed: bool) -> bool:
    """Resume exactly once, in every condition, when the run finished normally with no change
    and its last agent message asks a question."""
    return (not already_resumed and not has_change and not ex.timed_out and not ex.token_limit_hit
            and ex.exit_code == 0 and ex.turns_completed > 0 and ends_with_question(final_message))


def rerun_decision(category: str, kind: str, infra_attempts_so_far: int, max_reruns: int) -> dict:
    """Only infrastructure failures are rerun, at most max_reruns times per slot; identical across
    conditions. infra_attempts_so_far counts infrastructure-failed attempts including this one."""
    if category != INFRA:
        return {"rerun": False, "reason": "not an infrastructure failure", "stop_batch": False}
    if infra_attempts_so_far > max_reruns:
        return {"rerun": False, "reason": f"infrastructure reruns exhausted ({max_reruns})", "stop_batch": kind == "auth"}
    # A broken login needs `codex login` from the owner; the slot reruns when the batch resumes.
    return {"rerun": True, "reason": f"infrastructure failure ({kind})", "stop_batch": kind == "auth"}


def rate_limit_wait_s(rate_limits: dict | None, default_s: float, now: float | None = None) -> tuple[float, str]:
    """Seconds to pause before the rerun after a rate-limit failure: until the exhausted
    window's resets_at when a rollout recorded one, else a fixed default."""
    now = time.time() if now is None else now
    if isinstance(rate_limits, dict):
        resets = []
        for key in ("primary", "secondary"):
            w = rate_limits.get(key) or {}
            if isinstance(w, dict) and isinstance(w.get("resets_at"), (int, float)) and (w.get("used_percent") or 0) >= 100:
                resets.append(w["resets_at"])
        if not resets and rate_limits.get("rate_limit_reached_type"):
            resets = [w.get("resets_at") for w in (rate_limits.get("primary") or {}, rate_limits.get("secondary") or {})
                      if isinstance(w, dict) and isinstance(w.get("resets_at"), (int, float))]
        if resets:
            return max(0.0, max(resets) - now + 30), "resets_at from rollout rate_limits"
    return float(default_s), "default wait (no resets_at recorded)"
