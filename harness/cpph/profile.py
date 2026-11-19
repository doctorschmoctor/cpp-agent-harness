"""Callgrind profiles ranked by in-scope cost, and the rounds between them.

A function's own cost is its inclusive instruction count minus the inclusive cost of the
in-scope functions it calls: the work it does itself plus the library code it calls. A function
is in scope when any of its own cost lines come from an in-scope file, so a function whose first
instructions come from an inlined library header still counts.

A round is the step between two profiles of the tracked command (the attempt's first profiled
command) on different snapshots. It targets the earlier profile's costliest in-scope function not
yet tried in a round that did not count, and counts when the total fell by at least half of that
function's own cost. A round whose target's own cost did not move did not touch it: it neither
counts nor uses the target up. Measuring the saving on the total keeps inlining or moving code from
passing as a saving. The search stops after a counted round that saved little, or once every in-scope
function above the minimum share has been tried.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import snapshot

COUNTED_SHARE = 0.5      # a round counts when the total fell by at least this share of the target's own cost
STOP_GAIN_PCT = 10.0     # stop after a counted round that cut the total by less than this
MIN_TARGET_PCT = 5.0     # stop when the top in-scope function is below this share of the total
TOUCH_SHARE = 0.01       # a round touched its target when the target's own cost moved by more than this share


@dataclass
class Function:
    name: str
    files: set[str] = field(default_factory=set)
    self_ir: int = 0
    calls: dict[str, int] = field(default_factory=dict)


def parse_callgrind(text: str) -> tuple[int, dict[str, Function]]:
    """Total Ir and per-function self cost, source files, and call costs, from a callgrind output file."""
    names: dict[str, dict[str, str]] = {"file": {}, "fn": {}}
    funcs: dict[str, Function] = {}
    npos, total = 1, None
    fl_file = cost_file = ""
    cur: Function | None = None
    callee: str | None = None
    pending_call = False

    def resolve(kind: str, value: str) -> str:
        value = value.strip()
        if value.startswith("("):
            ident, _, rest = value.partition(")")
            rest = rest.strip()
            if rest:
                names[kind][ident] = rest
            return names[kind].get(ident, rest)
        return value

    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        key, eq, value = line.partition("=")
        if eq and key in ("fl", "fi", "fe", "cfi", "cfl"):
            name = resolve("file", value)
            if key == "fl":
                fl_file = cost_file = name
            elif key in ("fi", "fe"):
                cost_file = name
            continue
        if eq and key in ("fn", "cfn"):
            name = resolve("fn", value)
            if key == "fn":
                cur = funcs.setdefault(name, Function(name))
                cost_file = fl_file
            else:
                callee = name
                funcs.setdefault(name, Function(name))
            continue
        if eq and key == "calls":
            pending_call = True
            continue
        if eq and key in ("ob", "cob", "jump", "jcnd"):
            continue
        if line.startswith("positions:"):
            npos = len(line.split(":", 1)[1].split())
            continue
        if line.startswith(("totals:", "summary:")):
            total = int(line.split(":", 1)[1].split()[0])
            continue
        if ":" in line.split()[0]:
            continue
        tokens = line.split()
        ir = int(tokens[npos]) if len(tokens) > npos else 0
        if cur is None:
            continue
        if pending_call:
            if callee and callee != cur.name:
                cur.calls[callee] = cur.calls.get(callee, 0) + ir
            pending_call = False
        else:
            cur.self_ir += ir
            if cost_file:
                cur.files.add(cost_file)
    if total is None:
        total = sum(f.self_ir for f in funcs.values())
    return total, funcs


def has_source_info(funcs: dict[str, Function]) -> bool:
    return any(path != "???" for f in funcs.values() for path in f.files)


def rank(funcs: dict[str, Function], root: Path, scope: list[str], total: int, top: int = 10) -> list[dict]:
    """In-scope functions by own cost, highest first."""
    def rel(path: str) -> str | None:
        p = Path(path)
        if p.is_absolute():
            try:
                return p.resolve().relative_to(root.resolve()).as_posix()
            except ValueError:
                return None
        return p.as_posix()

    scoped_files = {}
    for name, f in funcs.items():
        hits = sorted(r for path in f.files if (r := rel(path)) and snapshot.path_matches(r, scope))
        if hits:
            scoped_files[name] = hits
    rows = []
    for name, files in scoped_files.items():
        f = funcs[name]
        inclusive = f.self_ir + sum(f.calls.values())
        own = inclusive - sum(c for g, c in f.calls.items() if g in scoped_files)
        rows.append({"function": name, "files": files, "own_ir": own, "inclusive_ir": inclusive,
                     "share_pct": round(100.0 * own / total, 1) if total else None})
    rows.sort(key=lambda r: r["own_ir"], reverse=True)
    return rows[:top]


def base_name(function: str) -> str:
    """A function's name without its parameter list, so a changed signature is the same function."""
    return function.split("(", 1)[0]


def _own(profile: dict, name: str) -> int | None:
    return next((r["own_ir"] for r in profile["in_scope"] if base_name(r["function"]) == name), None)


def _exhausted(rounds: list[dict], latest: dict) -> set[str]:
    """Targets tried in a round that did not count, while their change is still in place: a target
    whose cost is back where it was when targeted (a reverted change) is not used up."""
    used = set()
    for r in rounds:
        if r["target"] and r["touched_target"] and not r["counts"]:
            now = _own(latest, r["target"])
            if now is None or abs(now - r["target_own_ir"]) > TOUCH_SHARE * r["target_own_ir"]:
                used.add(r["target"])
    return used


def next_target(profile: dict, exhausted: set[str]) -> dict | None:
    """The costliest in-scope function at or above the minimum share that no failed round has targeted."""
    for row in profile["in_scope"]:
        if row["share_pct"] is not None and row["share_pct"] < MIN_TARGET_PCT:
            return None
        if base_name(row["function"]) not in exhausted:
            return row
    return None


def rounds_of(history: list[dict]) -> list[dict]:
    """Rounds along a history of profiles. Each targets the earlier profile's costliest function not
    yet tried in a round that did not count, and counts when the total fell by at least half of
    that function's own cost."""
    rounds: list[dict] = []
    for previous, current in zip(history, history[1:]):
        target = next_target(previous, _exhausted(rounds, previous))
        name = target and base_name(target["function"])
        saved = previous["total_ir"] - current["total_ir"]
        now = _own(current, name) if target else None
        touched = bool(target) and (now is None or abs(now - target["own_ir"]) > TOUCH_SHARE * target["own_ir"])
        rounds.append({
            "from_profile": previous["profile_id"], "to_profile": current["profile_id"],
            "target": name, "target_own_ir": target and target["own_ir"],
            "target_own_ir_after": now, "touched_target": touched, "saved_ir": saved,
            "total_change_pct": round(100.0 * -saved / previous["total_ir"], 1) if previous["total_ir"] else None,
            "counts": touched and saved >= COUNTED_SHARE * target["own_ir"],
        })
    return rounds


def stop_state(rounds: list[dict], latest: dict) -> dict:
    """Whether the profile history says to stop, the reason, and the next target."""
    if rounds:
        last = rounds[-1]
        if last["counts"] and last["total_change_pct"] is not None and last["total_change_pct"] > -STOP_GAIN_PCT:
            return {"reached": True, "reason": f"the last counted round cut the total by less than {STOP_GAIN_PCT}%"}
    target = next_target(latest, _exhausted(rounds, latest))
    if target is None:
        return {"reached": True, "reason": f"every in-scope function at {MIN_TARGET_PCT}% or more of the total "
                                           "has been targeted"}
    return {"reached": False, "next_target": target["function"],
            "reason": f"keep going; next target {base_name(target['function'])}"}
