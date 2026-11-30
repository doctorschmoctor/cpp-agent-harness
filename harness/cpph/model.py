"""Attempt state machine, goal schema, and default configuration."""

from __future__ import annotations

from enum import StrEnum

import jsonschema

from .commands import check_allowed, parse_command
from .errors import HarnessError


class State(StrEnum):
    OPEN = "open"            # worktree exists; required evidence incomplete or stale
    VERIFIED = "verified"    # every required check passed on the current snapshot
    READY = "ready"          # verified + approving diff review of the same snapshot
    DELIVERED = "delivered"  # snapshot written to the original checkout (terminal)
    FAILED = "failed"        # closed without delivery (terminal)


TERMINAL = {State.DELIVERED, State.FAILED}

# (from, event) -> to. Anything not listed is an illegal transition.
TRANSITIONS: dict[tuple[State, str], State] = {
    (State.OPEN, "verify"): State.VERIFIED,
    (State.VERIFIED, "review_approved"): State.READY,
    (State.VERIFIED, "invalidate"): State.OPEN,
    (State.READY, "invalidate"): State.OPEN,
    (State.READY, "review_revoked"): State.VERIFIED,
    (State.READY, "deliver"): State.DELIVERED,
    (State.OPEN, "fail"): State.FAILED,
    (State.VERIFIED, "fail"): State.FAILED,
    (State.READY, "fail"): State.FAILED,
}


def next_state(current: State, event: str) -> State:
    try:
        return TRANSITIONS[(current, event)]
    except KeyError:
        raise HarnessError(
            "illegal_transition", f"event {event!r} is not allowed in state {current.value!r}",
            state=current.value, event=event,
        ) from None


DEFAULT_CONFIG: dict = {
    "version": 1,
    # Programs that checks, `exec`, and context tools may run. Never through a shell.
    "allowlist": [
        {"program": "cmake", "deny_args": ["-E", "-P"]},
        {"program": "ctest"},
        {"program": "clang++"},
        {"program": "valgrind", "wrapper": True},
        {"program": "heaptrack", "wrapper": True, "value_options": ["-o", "--output"]},
        {"program": "heaptrack_print"},
        {"program": "ms_print"},
        {"program": "callgrind_annotate"},
        {"program": "build/**"},
        {"program": "build-*/**"},
    ],
    # See snapshot.py for the matching rules.
    "snapshot_exclude": ["/.git", ".git", "/.cpph", "/build", "/build-*", "/cmake-build-*", "/.cache", ".DS_Store"],
    "configure_args": ["-DCMAKE_BUILD_TYPE=Release"],
    "max_timeout_s": 3600,
    "default_timeout_s": 900,
    "max_read_lines": 400,
    "max_search_results": 200,
    "max_symbol_tus": 64,
    "max_diff_chars": 200000,
}

CONFIG_SCHEMA = {
    "type": "object",
    "required": ["version", "allowlist", "snapshot_exclude"],
    "properties": {
        "version": {"const": 1},
        "allowlist": {
            "type": "array",
            "items": {
                "type": "object", "required": ["program"], "additionalProperties": False,
                "properties": {"program": {"type": "string", "minLength": 1},
                               "deny_args": {"type": "array", "items": {"type": "string"}},
                               "wrapper": {"type": "boolean"},
                               "value_options": {"type": "array", "items": {"type": "string"}}},
            },
        },
        "snapshot_exclude": {"type": "array", "items": {"type": "string", "minLength": 1}},
        "configure_args": {"type": "array", "items": {"type": "string"}},
        # Optional; omitted means the defaults in profile.StopRule (the rule the final experiment used).
        "profile_stop": {
            "type": "object", "additionalProperties": False,
            "properties": {"stop_gain_pct": {"type": "number", "exclusiveMinimum": 0, "maximum": 100},
                           "min_target_pct": {"type": "number", "exclusiveMinimum": 0, "maximum": 100},
                           "enforce": {"type": "boolean"}},
        },
    },
}

_ID = {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"}

GOAL_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["task_id", "scope", "acceptance_criteria", "checks"],
    "additionalProperties": False,
    "properties": {
        "task_id": _ID,
        "summary": {"type": "string"},
        "scope": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1}},
        "constraints": {"type": "array", "items": {"type": "string"}},
        "acceptance_criteria": {
            "type": "array", "minItems": 1,
            "items": {
                "type": "object", "required": ["id", "description"], "additionalProperties": False,
                "properties": {"id": _ID, "description": {"type": "string", "minLength": 1}},
            },
        },
        "checks": {
            "type": "array", "minItems": 1,
            "items": {
                "type": "object", "required": ["id", "steps", "criteria"], "additionalProperties": False,
                "properties": {
                    "id": _ID,
                    "steps": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1}},
                    "criteria": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                    "required": {"type": "boolean"},
                    "timeout_s": {"type": "integer", "minimum": 1},
                },
            },
        },
    },
}


def validate_config(config: dict) -> None:
    try:
        jsonschema.validate(config, CONFIG_SCHEMA)
    except jsonschema.ValidationError as e:
        raise HarnessError("invalid_config", e.message, path=list(e.absolute_path)) from None


def validate_goal(goal: dict, config: dict, workdir) -> dict:
    """Schema plus semantic checks. Returns the goal with defaults filled in."""
    try:
        jsonschema.validate(goal, GOAL_SCHEMA)
    except jsonschema.ValidationError as e:
        raise HarnessError("invalid_goal", e.message, path=list(e.absolute_path)) from None
    goal = {**goal, "constraints": goal.get("constraints", [])}
    goal["checks"] = [{"required": True, **c} for c in goal["checks"]]
    crit_ids = [c["id"] for c in goal["acceptance_criteria"]]
    check_ids = [c["id"] for c in goal["checks"]]
    for label, ids in (("criterion", crit_ids), ("check", check_ids)):
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise HarnessError("invalid_goal", f"duplicate {label} id(s): {sorted(dupes)}")
    for pat in goal["scope"]:
        if pat.startswith("/") or ".." in pat.split("/"):
            raise HarnessError("invalid_goal", f"scope pattern {pat!r} must be relative and must not contain '..'")
    covered = set()
    for check in goal["checks"]:
        unknown = set(check["criteria"]) - set(crit_ids)
        if unknown:
            raise HarnessError("invalid_goal", f"check {check['id']!r} maps to unknown criteria {sorted(unknown)}")
        if check.get("timeout_s", 0) > config["max_timeout_s"]:
            raise HarnessError("invalid_goal", f"check {check['id']!r} timeout exceeds {config['max_timeout_s']}s")
        for step in check["steps"]:
            argv = parse_command(step)
            try:
                check_allowed(argv, workdir, config["allowlist"])
            except HarnessError as e:
                if e.code != "command_not_found":  # build outputs may not exist yet
                    raise HarnessError("invalid_goal", f"check {check['id']!r}: {e.message}") from None
        if check["required"]:
            covered |= set(check["criteria"])
    uncovered = set(crit_ids) - covered
    if uncovered:
        raise HarnessError("invalid_goal", f"criteria not covered by any required check: {sorted(uncovered)}")
    return goal
