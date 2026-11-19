"""Core operations. The CLI and the MCP server are thin adapters over Harness.

Every public method is decorated with @operation: it holds the state lock,
records rejected operations in the audit log, and returns a JSON-able dict.
"""

from __future__ import annotations

import difflib
import functools
import json
import shutil
import subprocess
from pathlib import Path

from . import commands
from . import profile as profiling, snapshot
from .commands import now_iso
from .errors import HarnessError
from .model import DEFAULT_CONFIG, TERMINAL, State, next_state, validate_config, validate_goal
from .store import STATE_DIR, Store


def find_root(start: Path) -> Path | None:
    start = Path(start).resolve()
    for p in (start, *start.parents):
        if (p / STATE_DIR / "state.json").is_file():
            return p
    return None


def git(*args: str, cwd: Path) -> str:
    """Internal git calls (worktree management, base content). Not agent-selectable."""
    proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise HarnessError("git_error", f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def operation(fn):
    @functools.wraps(fn)
    def wrapper(self: "Harness", *args, **kwargs):
        with self.store.locked():
            try:
                return {"ok": True, **fn(self, *args, **kwargs)}
            except HarnessError as e:
                if self.store.dir.is_dir():
                    self.store.audit("rejected", op=fn.__name__, error=e.code, message=e.message)
                raise
    return wrapper


class Harness:
    def __init__(self, root: Path):
        self.store = Store(root)
        self.root = self.store.root

    # ------------------------------------------------------------------ helpers
    def _state(self) -> dict:
        if not self.store.exists():
            raise HarnessError("not_initialized", f"no harness state in {self.root}; run `cpph init` first")
        return self.store.load_state()

    def _config(self, state: dict) -> dict:
        if self.store.config_sha256() != state["config_sha256"]:
            raise HarnessError("config_changed", ".cpph/config.json changed after init; refusing to continue")
        return self.store.load_config()

    def _attempt(self, state: dict, attempt_id: str | None = None) -> dict:
        attempt_id = attempt_id or state["active_attempt"]
        if not attempt_id:
            raise HarnessError("no_attempt", "no active attempt; run `cpph attempt open` first")
        if attempt_id not in state["attempts"]:
            raise HarnessError("unknown_attempt", f"no attempt {attempt_id!r}")
        return state["attempts"][attempt_id]

    def _active(self, state: dict, attempt_id: str | None = None) -> dict:
        att = self._attempt(state, attempt_id)
        if State(att["state"]) in TERMINAL:
            raise HarnessError("attempt_closed", f"attempt {att['id']} is {att['state']}")
        return att

    def worktree(self, att: dict) -> Path:
        return self.root / att["worktree"]

    def _snapshot(self, path: Path, config: dict) -> tuple[str, snapshot.Manifest]:
        m = snapshot.manifest(path, config["snapshot_exclude"])
        return snapshot.manifest_hash(m), m

    def _base_manifest(self, att: dict) -> snapshot.Manifest:
        raw = self.store.read_json(self.store.dir / "attempts" / att["id"] / "base_manifest.json")
        return {k: tuple(v) for k, v in raw.items()}

    def _transition(self, att: dict, event: str, **data) -> None:
        frm = State(att["state"])
        to = next_state(frm, event)
        att["state"] = to.value
        att["updated_at"] = now_iso()
        att["history"].append({"at": att["updated_at"], "event": event, "from": frm.value, "to": to.value, **data})
        self.store.audit("transition", attempt=att["id"], trigger=event, src=frm.value, dst=to.value, **data)

    def _readiness(self, state: dict, att: dict, cur_hash: str, cur_manifest: snapshot.Manifest) -> dict:
        goal, gv = state["goal"], state["goal_version"]
        cfg = state["config_sha256"]
        blockers: list[dict] = []
        changes = snapshot.changed_paths(self._base_manifest(att), cur_manifest)
        changed = changes["added"] + changes["modified"] + changes["deleted"]
        out_of_scope = [p for p in changed if not snapshot.path_matches(p, goal["scope"])]
        if out_of_scope:
            blockers.append({"kind": "out_of_scope", "paths": out_of_scope})
        if not changed:
            blockers.append({"kind": "no_changes"})
        checks = {}
        for c in goal["checks"]:
            runs = [e for e in att["evidence"] if e["check_id"] == c["id"] and e["snapshot"] == cur_hash
                    and e["goal_version"] == gv and e["config_sha256"] == cfg]
            latest = runs[-1] if runs else None
            status = "missing" if latest is None else ("pass" if latest["passed"] else "fail")
            checks[c["id"]] = {
                "required": c["required"], "status": status, "criteria": c["criteria"],
                "evidence_id": latest and latest["id"],
                "earlier_failures_on_snapshot": [e["id"] for e in runs[:-1] if not e["passed"]],
            }
            if c["required"] and status != "pass":
                blockers.append({"kind": f"check_{status}", "check": c["id"]})
        # Later checks may consume earlier checks' outputs (e.g. test uses build's binaries), so the
        # latest passing runs of required checks must be in declared order on this snapshot.
        seq = [int(checks[c["id"]]["evidence_id"][1:]) for c in goal["checks"]
               if c["required"] and checks[c["id"]]["status"] == "pass"]
        if any(b < a for a, b in zip(seq, seq[1:])):
            blockers.append({"kind": "check_order", "detail": "rerun required checks in declared order on this "
                             "snapshot (`cpph check run --all`)"})
        blockers += self._profile_blockers(att, cur_hash)
        checks_ok = not blockers
        reviews = [r for r in att["reviews"] if r["snapshot"] == cur_hash and r["goal_version"] == gv]
        review = reviews[-1] if reviews else None
        review_ok = bool(review and review["verdict"] == "approve")
        if not review_ok:
            blockers.append({"kind": "review_rejected" if review else "review_missing"})
        return {
            "snapshot": cur_hash, "goal_version": gv, "changes": changes, "checks": checks,
            "checks_ok": checks_ok, "review": review, "ready": checks_ok and review_ok, "blockers": blockers,
        }

    def _reconcile(self, state: dict, att: dict, config: dict) -> dict | None:
        """Move the attempt to the state its current evidence supports, via legal transitions only."""
        if State(att["state"]) in TERMINAL:
            return None
        cur_hash, cur_manifest = self._snapshot(self.worktree(att), config)
        r = self._readiness(state, att, cur_hash, cur_manifest)
        target = State.READY if r["ready"] else State.VERIFIED if r["checks_ok"] else State.OPEN
        cur = State(att["state"])
        if cur in (State.VERIFIED, State.READY) and target == State.OPEN:
            if att["state_snapshot"] != cur_hash:
                reason = "snapshot_changed"
            elif att["state_goal_version"] != state["goal_version"]:
                reason = "goal_amended"
            else:
                reason = "required_check_failed"
            self._transition(att, "invalidate", reason=reason, snapshot=cur_hash, blockers=r["blockers"])
        elif cur == State.READY and target == State.VERIFIED:
            self._transition(att, "review_revoked", snapshot=cur_hash)
        else:
            if cur == State.OPEN and target != State.OPEN:
                self._transition(att, "verify", snapshot=cur_hash)
            if State(att["state"]) == State.VERIFIED and target == State.READY:
                self._transition(att, "review_approved", snapshot=cur_hash, review=r["review"]["id"])
        att["state_snapshot"] = cur_hash if State(att["state"]) != State.OPEN else None
        att["state_goal_version"] = state["goal_version"]
        return r

    def _save(self, state: dict) -> None:
        self.store.save_state(state)

    # --------------------------------------------------------------- lifecycle
    @operation
    def init(self, config: dict | None = None) -> dict:
        if self.store.exists():
            return {"already_initialized": True, "root": str(self.root)}
        toplevel = Path(git("rev-parse", "--show-toplevel", cwd=self.root)).resolve()
        if toplevel != self.root:
            raise HarnessError("not_repo_root", f"{self.root} is not the top level of a git repository ({toplevel})")
        git("rev-parse", "--verify", "HEAD", cwd=self.root)
        config = {**DEFAULT_CONFIG, **(config or {})}
        validate_config(config)
        self.store.dir.mkdir(exist_ok=True)
        self.store.write_json(self.store.config_path, config)
        # Best effort: hide .cpph from `git status`. Sandboxes that protect .git (e.g. Codex
        # workspace-write) refuse this write; that is harmless because the evaluator ignores .cpph.
        exclude = Path(git("rev-parse", "--git-common-dir", cwd=self.root))
        exclude = (exclude if exclude.is_absolute() else self.root / exclude) / "info" / "exclude"
        try:
            exclude.parent.mkdir(parents=True, exist_ok=True)
            existing = exclude.read_text() if exclude.exists() else ""
            if "/.cpph/" not in existing.splitlines():
                exclude.write_text(existing + ("" if existing.endswith("\n") or not existing else "\n") + "/.cpph/\n")
            git_excluded = True
        except OSError:
            git_excluded = False
        state = {
            "version": 1, "root": str(self.root), "created_at": now_iso(),
            "config_sha256": self.store.config_sha256(),
            "goal": None, "goal_version": 0, "attempts": {}, "active_attempt": None, "next_attempt": 1,
        }
        self._save(state)
        self.store.audit("init", root=str(self.root), config_sha256=state["config_sha256"],
                         git_info_exclude=git_excluded)
        return {"root": str(self.root), "config": config, "git_info_exclude": git_excluded}

    @operation
    def status(self) -> dict:
        if not self.store.exists():
            return {"initialized": False, "root": str(self.root)}
        state = self._state()
        config = self._config(state)
        out = {"initialized": True, "root": str(self.root), "goal_version": state["goal_version"],
               "goal": state["goal"], "active_attempt": None,
               "attempts": {k: {"state": a["state"], "worktree_removed": a["worktree_removed"]}
                            for k, a in state["attempts"].items()}}
        if state["active_attempt"]:
            att = state["attempts"][state["active_attempt"]]
            r = self._reconcile(state, att, config)
            self._save(state)
            out["active_attempt"] = {"id": att["id"], "state": att["state"], "worktree": str(self.worktree(att)),
                                     "base_commit": att["base_commit"], "readiness": r}
        return out

    # -------------------------------------------------------------------- goal
    @operation
    def goal_set(self, goal: dict) -> dict:
        state = self._state()
        config = self._config(state)
        goal = validate_goal(goal, config, self.root)
        if state["goal"] is not None:
            has_evidence = any(e["goal_version"] == state["goal_version"]
                               for a in state["attempts"].values() for e in a["evidence"])
            if has_evidence:
                raise HarnessError("goal_locked", "evidence exists for the current goal; use `cpph goal amend --reason` "
                                   "(this invalidates all existing evidence)")
            if goal["task_id"] != state["goal"]["task_id"]:
                raise HarnessError("goal_locked", "task_id cannot change")
        state["goal"] = goal
        state["goal_version"] += 1
        self.store.audit("goal_set", goal_version=state["goal_version"], goal=goal)
        if state["active_attempt"]:
            self._reconcile(state, state["attempts"][state["active_attempt"]], config)
        self._save(state)
        return {"goal_version": state["goal_version"], "goal": goal}

    @operation
    def goal_amend(self, goal: dict, reason: str) -> dict:
        state = self._state()
        config = self._config(state)
        if state["goal"] is None:
            raise HarnessError("no_goal", "no goal to amend; use `cpph goal set`")
        if not reason or not reason.strip():
            raise HarnessError("reason_required", "an amendment needs a --reason")
        goal = validate_goal(goal, config, self.root)
        if goal["task_id"] != state["goal"]["task_id"]:
            raise HarnessError("goal_locked", "task_id cannot change")
        invalidated = [e["id"] for a in state["attempts"].values() for e in a["evidence"]
                       if e["goal_version"] == state["goal_version"]]
        old = state["goal"]
        state["goal"] = goal
        state["goal_version"] += 1
        self.store.audit("goal_amended", goal_version=state["goal_version"], reason=reason, old=old, new=goal,
                         invalidated_evidence=invalidated)
        if state["active_attempt"]:
            self._reconcile(state, state["attempts"][state["active_attempt"]], config)
        self._save(state)
        return {"goal_version": state["goal_version"], "invalidated_evidence": invalidated}

    # ----------------------------------------------------------------- attempt
    @operation
    def attempt_open(self, assignee: str, prompt: str = "") -> dict:
        state = self._state()
        config = self._config(state)
        if state["goal"] is None:
            raise HarnessError("no_goal", "declare the goal and checks (`cpph goal set`) before opening an attempt")
        if state["active_attempt"]:
            raise HarnessError("attempt_active", f"attempt {state['active_attempt']} is still active; "
                               "deliver it or `cpph attempt fail` it first")
        if not assignee.strip():
            raise HarnessError("assignee_required", "--assignee is required")
        attempt_id = f"A{state['next_attempt']}"
        branch = f"cpph/{attempt_id}"
        rel = f"{STATE_DIR}/worktrees/{attempt_id}"
        base = git("rev-parse", "HEAD", cwd=self.root)
        checkout_hash, checkout_manifest = self._snapshot(self.root, config)
        # The attempt is a separate clone (objects shared through alternates), not `git worktree`:
        # creating it never writes to the checkout's .git, which some sandboxes make read-only,
        # and git commands run inside it cannot touch the checkout.
        dest = self.root / rel
        if dest.exists():
            raise HarnessError("attempt_exists", f"{rel} already exists")
        git("clone", "--quiet", "--shared", "--no-checkout", str(self.root), str(dest), cwd=self.root)
        git("checkout", "--quiet", "-b", branch, base, cwd=dest)
        git("remote", "remove", "origin", cwd=dest)  # no push path back into the checkout's repository
        base_hash, base_manifest = self._snapshot(dest, config)
        if base_hash != checkout_hash:
            shutil.rmtree(dest)
            raise HarnessError("checkout_dirty", "the checkout differs from HEAD; the attempt would not start from it",
                               changes=snapshot.changed_paths(base_manifest, checkout_manifest))
        adir = self.store.dir / "attempts" / attempt_id
        adir.mkdir(parents=True, exist_ok=True)
        self.store.write_json(adir / "base_manifest.json", base_manifest)
        now = now_iso()
        att = {
            "id": attempt_id, "assignee": assignee, "prompt": prompt, "created_at": now, "updated_at": now,
            "base_commit": base, "branch": branch, "worktree": rel, "base_snapshot": base_hash,
            "checkout_snapshot_at_open": checkout_hash, "state": State.OPEN.value,
            "state_snapshot": None, "state_goal_version": state["goal_version"],
            "evidence": [], "reviews": [], "diff_views": [], "history": [],
            "delivered": None, "failure": None, "worktree_removed": False,
        }
        state["attempts"][attempt_id] = att
        state["active_attempt"] = attempt_id
        state["next_attempt"] += 1
        self.store.audit("attempt_opened", attempt=attempt_id, assignee=assignee, prompt=prompt, base_commit=base,
                         branch=branch, worktree=rel, base_snapshot=base_hash, dst=State.OPEN.value)
        self._save(state)
        return {"attempt": attempt_id, "worktree": str(self.root / rel), "branch": branch,
                "base_commit": base, "base_snapshot": base_hash, "state": att["state"]}

    @operation
    def attempt_fail(self, reason: str, attempt_id: str | None = None) -> dict:
        state = self._state()
        att = self._active(state, attempt_id)
        if not reason or not reason.strip():
            raise HarnessError("reason_required", "--reason is required")
        self._transition(att, "fail", reason=reason)
        att["failure"] = {"at": now_iso(), "reason": reason}
        state["active_attempt"] = None
        self._save(state)
        return {"attempt": att["id"], "state": att["state"]}

    @operation
    def attempt_cleanup(self, attempt_id: str | None = None) -> dict:
        state = self._state()
        if attempt_id is None:
            raise HarnessError("attempt_required", "name the attempt to clean up")
        att = self._attempt(state, attempt_id)
        if State(att["state"]) not in TERMINAL:
            raise HarnessError("attempt_active", f"attempt {att['id']} is {att['state']}; deliver or fail it first")
        if not att["worktree_removed"]:
            if self.worktree(att).exists():
                shutil.rmtree(self.worktree(att))
            att["worktree_removed"] = True
            self.store.audit("worktree_removed", attempt=att["id"], worktree=att["worktree"], branch=att["branch"])
            self._save(state)
        return {"attempt": att["id"], "worktree_removed": True}

    # ---------------------------------------------------------------- evidence
    @operation
    def check_run(self, check_id: str, attempt_id: str | None = None) -> dict:
        state = self._state()
        config = self._config(state)
        att = self._active(state, attempt_id)
        check = next((c for c in state["goal"]["checks"] if c["id"] == check_id), None)
        if check is None:
            raise HarnessError("unknown_check", f"no check {check_id!r} in the goal",
                               checks=[c["id"] for c in state["goal"]["checks"]])
        self._reconcile(state, att, config)
        wt = self.worktree(att)
        before, _ = self._snapshot(wt, config)
        steps, passed = [], True
        for step in check["steps"]:
            rec = commands.run(commands.parse_command(step), wt, config["allowlist"], self.store.dir,
                               purpose=f"check:{check_id}:{att['id']}",
                               timeout_s=check.get("timeout_s", config["default_timeout_s"]))
            steps.append({"run_id": rec.run_id, "argv": rec.argv, "exit_code": rec.exit_code, "env": rec.env,
                          "timed_out": rec.timed_out, "started_at": rec.started_at, "ended_at": rec.ended_at,
                          "duration_s": rec.duration_s, "log_path": rec.log_path, "output_tail": rec.output_tail})
            if not rec.ok:
                passed = False
                break
        after, _ = self._snapshot(wt, config)
        mutated = after != before
        evidence = {
            "id": f"E{sum(len(a['evidence']) for a in state['attempts'].values()) + 1}",
            "attempt": att["id"], "check_id": check_id, "required": check["required"], "criteria": check["criteria"],
            "goal_version": state["goal_version"], "config_sha256": state["config_sha256"],
            "snapshot": before, "snapshot_after": after, "check_mutated_snapshot": mutated,
            "passed": passed and not mutated, "recorded_at": now_iso(),
            "steps": [{k: v for k, v in s.items() if k != "output_tail"} for s in steps],
        }
        att["evidence"].append(evidence)
        self.store.audit("check_result", attempt=att["id"], evidence=evidence["id"], check=check_id,
                         passed=evidence["passed"], snapshot=before, mutated=mutated,
                         exit_codes=[s["exit_code"] for s in steps], runs=[s["run_id"] for s in steps])
        r = self._reconcile(state, att, config)
        self._save(state)
        return {"evidence": evidence, "passed": evidence["passed"], "output_tail": steps[-1]["output_tail"],
                "state": att["state"], "blockers": r["blockers"]}

    def check_run_all(self) -> dict:
        """Run every check in declared order (each under its own lock); stop at the first failure."""
        state = self._state()
        results = []
        for check in state["goal"]["checks"] if state["goal"] else []:
            out = self.check_run(check["id"])
            results.append({"check": check["id"], "passed": out["passed"], "evidence": out["evidence"]["id"]})
            if not out["passed"]:
                return {**out, "results": results}
        if not results:
            raise HarnessError("no_goal", "no goal declared")
        return {**out, "results": results}

    @operation
    def exec(self, argv: list[str], where: str = "attempt", timeout_s: float | None = None) -> dict:
        """Run an allowlisted command for exploration. Never counts as evidence."""
        state = self._state()
        config = self._config(state)
        if where == "attempt":
            att = self._active(state)
            cwd = self.worktree(att)
        elif where == "root":
            att, cwd = None, self.root
        else:
            raise HarnessError("bad_argument", "where must be 'attempt' or 'root'")
        rec = commands.run(argv, cwd, config["allowlist"], self.store.dir, purpose=f"exec:{where}",
                           timeout_s=min(timeout_s or config["default_timeout_s"], config["max_timeout_s"]))
        self.store.audit("exec", run=rec.run_id, argv=argv, cwd=str(cwd), exit_code=rec.exit_code)
        if att:
            self._reconcile(state, att, config)
            self._save(state)
        return {"run_id": rec.run_id, "exit_code": rec.exit_code, "timed_out": rec.timed_out,
                "duration_s": rec.duration_s, "log_path": rec.log_path, "output_tail": rec.output_tail,
                "note": "exec output is not evidence; use `cpph check run` for required checks"}

    def _profiles(self, att: dict) -> tuple[Path, list[dict]]:
        prof_dir = self.store.dir / "attempts" / att["id"] / "profiles"
        index_path = prof_dir / "index.json"
        return prof_dir, (self.store.read_json(index_path) if index_path.exists() else [])

    @staticmethod
    def _tracked(index: list[dict]) -> list[dict]:
        """The history of the attempt's first profiled command. A profile on a snapshot seen earlier
        rewinds the history to that point, so a reverted experiment leaves no round behind."""
        history: list[dict] = []
        for p in index:
            if p["argv"] != index[0]["argv"]:
                continue
            seen = next((i for i, h in enumerate(history) if h["snapshot"] == p["snapshot"]), None)
            if seen is not None:
                del history[seen:]
            history.append(p)
        return history

    @operation
    def profile(self, argv: list[str], timeout_s: float | None = None) -> dict:
        """Profile an allowlisted program under callgrind in the attempt worktree, rank the in-scope
        functions by own cost, and report the rounds of the tracked command. Not evidence."""
        state = self._state()
        config = self._config(state)
        att = self._active(state)
        if not state.get("goal"):
            raise HarnessError("no_goal", "declare the goal first; profiles are ranked by its scope")
        if not argv:
            raise HarnessError("bad_argument", "give the program to profile after --")
        wt = self.worktree(att)
        prof_dir, index = self._profiles(att)
        prof_dir.mkdir(parents=True, exist_ok=True)
        profile_id = f"P{len(index) + 1}"
        out_file = prof_dir / f"{profile_id}.callgrind"
        rec = commands.run(["valgrind", "--tool=callgrind", f"--callgrind-out-file={out_file}", *argv], wt,
                           config["allowlist"], self.store.dir, purpose="profile",
                           timeout_s=min(timeout_s or config["max_timeout_s"], config["max_timeout_s"]))
        if rec.exit_code != 0 or not out_file.exists():
            raise HarnessError("profile_failed", f"the profiled command exited {rec.exit_code}",
                               log_path=rec.log_path, output_tail=rec.output_tail, timed_out=rec.timed_out)
        total, funcs = profiling.parse_callgrind(out_file.read_text(errors="replace"))
        snap, _ = self._snapshot(wt, config)
        result = {"profile_id": profile_id, "snapshot": snap, "argv": argv, "total_ir": total,
                  "in_scope": profiling.rank(funcs, wt, state["goal"]["scope"], total)}
        index.append(result)
        self.store.write_json(prof_dir / "index.json", index)
        self.store.audit("profile", attempt=att["id"], profile=profile_id, snapshot=snap, total_ir=total)
        out = {**result, "callgrind_file": str(out_file), "tracked_command": index[0]["argv"],
               "note": "profiles are not evidence; own_ir = inclusive cost minus in-scope callees"}
        if not profiling.has_source_info(funcs):
            out["warning"] = ("the program has no debug info, so functions cannot be matched to scope; profile a "
                              "separate build with -g and the same optimization, e.g. "
                              "cmake -S . -B build-prof -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_FLAGS=-g")
        tracked = self._tracked(index)
        if argv == index[0]["argv"]:
            rounds = profiling.rounds_of(tracked)
            out["rounds"] = rounds
            out["stop"] = profiling.stop_state(rounds, tracked[-1])
        return out

    def _profile_blockers(self, att: dict, cur_hash: str) -> list[dict]:
        """Once an attempt has profiled, delivery needs a profile of the tracked command on this
        snapshot whose history says to stop."""
        _, index = self._profiles(att)
        tracked = self._tracked(index)
        if not tracked:
            return []
        if tracked[-1]["snapshot"] != cur_hash:
            return [{"kind": "profile_stale", "detail": "profile the tracked command on this snapshot: "
                     "cpph profile -- " + " ".join(index[0]["argv"])}]
        stop = profiling.stop_state(profiling.rounds_of(tracked), tracked[-1])
        return [] if stop["reached"] else [{"kind": "profile_stop_not_reached", "detail": stop["reason"]}]

    # ------------------------------------------------------------------ review
    @operation
    def diff(self, attempt_id: str | None = None) -> dict:
        state = self._state()
        config = self._config(state)
        att = self._active(state, attempt_id)
        self._reconcile(state, att, config)
        wt = self.worktree(att)
        cur_hash, cur_manifest = self._snapshot(wt, config)
        changes = snapshot.changed_paths(self._base_manifest(att), cur_manifest)
        parts = []
        for path in sorted(changes["added"] + changes["modified"] + changes["deleted"]):
            old = b"" if path in changes["added"] else subprocess.run(
                ["git", "show", f"{att['base_commit']}:{path}"], cwd=self.root, capture_output=True).stdout
            new = b"" if path in changes["deleted"] else (wt / path).read_bytes()
            try:
                old_t, new_t = old.decode(), new.decode()
            except UnicodeDecodeError:
                parts.append(f"Binary file {path} differs\n")
                continue
            parts.append("".join(difflib.unified_diff(
                old_t.splitlines(keepends=True), new_t.splitlines(keepends=True),
                fromfile="/dev/null" if path in changes["added"] else f"a/{path}",
                tofile="/dev/null" if path in changes["deleted"] else f"b/{path}")))
        text = "".join(parts)
        truncated = len(text) > config["max_diff_chars"]
        att["diff_views"].append({"snapshot": cur_hash, "goal_version": state["goal_version"], "at": now_iso()})
        self.store.audit("diff_viewed", attempt=att["id"], snapshot=cur_hash)
        self._save(state)
        return {"attempt": att["id"], "snapshot": cur_hash, "changes": changes,
                "diff": text[: config["max_diff_chars"]], "truncated": truncated}

    @operation
    def review_record(self, reviewer: str, kind: str, snapshot_hash: str, verdict: str, summary: str,
                      attempt_id: str | None = None) -> dict:
        state = self._state()
        config = self._config(state)
        att = self._active(state, attempt_id)
        if kind not in ("human", "automated"):
            raise HarnessError("bad_argument", "kind must be 'human' or 'automated'")
        if verdict not in ("approve", "reject"):
            raise HarnessError("bad_argument", "verdict must be 'approve' or 'reject'")
        if not reviewer.strip() or not summary.strip():
            raise HarnessError("bad_argument", "reviewer and summary are required")
        r = self._reconcile(state, att, config)
        self._save(state)
        if State(att["state"]) not in (State.VERIFIED, State.READY):
            raise HarnessError("missing_evidence", "a review needs every required check passing on the current snapshot",
                               state=att["state"], blockers=r["blockers"])
        if snapshot_hash != r["snapshot"]:
            raise HarnessError("snapshot_mismatch", "the reviewed snapshot is not the current snapshot",
                               current=r["snapshot"], given=snapshot_hash)
        if not any(v["snapshot"] == snapshot_hash and v["goal_version"] == state["goal_version"]
                   for v in att["diff_views"]):
            raise HarnessError("diff_not_viewed", "run `cpph diff` for this snapshot before recording a review")
        review = {"id": f"V{len(att['reviews']) + 1}", "reviewer": reviewer, "kind": kind, "verdict": verdict,
                  "summary": summary, "snapshot": snapshot_hash, "goal_version": state["goal_version"],
                  "at": now_iso()}
        att["reviews"].append(review)
        self.store.audit("review_recorded", attempt=att["id"], **{k: v for k, v in review.items() if k != "at"})
        r = self._reconcile(state, att, config)
        self._save(state)
        return {"review": review, "state": att["state"], "blockers": r["blockers"]}

    # ----------------------------------------------------------------- deliver
    @operation
    def deliver(self, snapshot_hash: str, attempt_id: str | None = None) -> dict:
        state = self._state()
        config = self._config(state)
        att = self._active(state, attempt_id)
        r = self._reconcile(state, att, config)
        self._save(state)
        if State(att["state"]) != State.READY:
            raise HarnessError("not_ready", f"attempt {att['id']} is {att['state']}, not ready",
                               state=att["state"], blockers=r["blockers"])
        if snapshot_hash != r["snapshot"]:
            raise HarnessError("snapshot_mismatch", "the requested snapshot is not the attempt's ready snapshot",
                               current=r["snapshot"], given=snapshot_hash)
        if git("rev-parse", "HEAD", cwd=self.root) != att["base_commit"]:
            raise HarnessError("checkout_moved", "the checkout's HEAD moved since the attempt opened")
        root_hash, root_manifest = self._snapshot(self.root, config)
        if root_hash != att["checkout_snapshot_at_open"]:
            raise HarnessError("checkout_modified", "the checkout was edited outside the attempt; restore it first",
                               changes=snapshot.changed_paths(self._base_manifest(att), root_manifest))
        wt = self.worktree(att)
        cur_manifest = snapshot.manifest(wt, config["snapshot_exclude"])
        written, deleted = [], []
        for path, entry in cur_manifest.items():
            if root_manifest.get(path) == entry:
                continue
            src, dst = wt / path, self.root / path
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.is_symlink() or dst.exists():
                dst.unlink()
            if src.is_symlink():
                dst.symlink_to(src.readlink())
            else:
                shutil.copy2(src, dst)
            written.append(path)
        for path in root_manifest:
            if path not in cur_manifest:
                (self.root / path).unlink()
                deleted.append(path)
        final = snapshot.tree_hash(self.root, config["snapshot_exclude"])
        if final != snapshot_hash:
            raise HarnessError("deliver_verification_failed", "checkout hash after writing does not match the snapshot",
                               checkout=final, snapshot=snapshot_hash)
        self._transition(att, "deliver", snapshot=snapshot_hash, written=written, deleted=deleted)
        att["delivered"] = {"at": now_iso(), "snapshot": snapshot_hash, "written": written, "deleted": deleted,
                            "review": r["review"]["id"],
                            "evidence": [c["evidence_id"] for c in r["checks"].values() if c["evidence_id"]]}
        state["active_attempt"] = None
        self._save(state)
        return {"attempt": att["id"], "state": att["state"], "snapshot": snapshot_hash,
                "written": written, "deleted": deleted,
                "note": "files written to the checkout's working tree; nothing was committed"}

    # ------------------------------------------------------------------- audit
    @operation
    def audit_tail(self, n: int = 20) -> dict:
        self._state()
        return {"events": self.store.audit_events()[-n:], "integrity": self.store.verify_audit()}
