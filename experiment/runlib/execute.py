"""One attempt end to end, and the batch loop with the predeclared rerun policy.

Per attempt (results/<batch>/runs/<attempt_id>/):
  prompt.txt, condition.json, base.json        inputs
  agent.stdout/.stderr [agent.resume.*]        the --json stream(s) and stderr
  codex-home/sessions/                         every thread's rollout
  workspace.tar.zst                            the checkout at agent termination (with .git and state
                                               dirs, no build dirs); unpacked only for scoring
  patch.diff                                   git diff from the frozen base (state paths excluded)
  usage.json, activation.json, token_watch.jsonl, setup-*.{stdout,stderr} (cpph)
  vm.json                                      agent VM lifecycle and exec timings (runvm)
  eval/vm.json, eval/evaluator.*, score.json, score.logs/   evaluator VM (separate time)
  record.json                                  everything above summarized; one runs.jsonl row

Staging happens outside the repository (<runs_root>/<run_id>.out, runs_root from experiment/vm/host/host.json). A staged run is
secret-scanned and redacted before it is moved under results/.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import random
import shutil
import subprocess
import tarfile
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import (activation, classify, conditions, config, guards, notify, profile_rounds, prompts, schedule, secretscan,
               usage, workspace)

PULL_EXCLUDE = ("./build*", "./.cpph/worktrees/*/build*", "./.cpph/context-build", "./.worktrees/*/build*")
GUEST_RUNNER_DIR = "/opt/cpph-runner"
GUEST_FAKE_DIR = "/opt/cpph-fake"
LOCK_BUSY = "another runvm session holds"
NEEDS_REFRESH = "refresh-golden"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class StopBatch(Exception):
    pass


@dataclass
class Settings:
    timeout_s: float = config.DEFAULTS["timeout_s"]
    token_limit: int | None = config.DEFAULTS["token_limit"]
    token_poll_s: float = config.DEFAULTS["token_poll_s"]
    max_infra_reruns: int = config.DEFAULTS["max_infra_reruns"]
    rate_limit_default_wait_s: float = config.DEFAULTS["rate_limit_default_wait_s"]
    infra_retry_wait_s: float = config.DEFAULTS["infra_retry_wait_s"]
    usage_pause_percent: float = config.DEFAULTS["usage_pause_percent"]
    login_margin_s: float = config.DEFAULTS["login_margin_s"]
    resume_poll_s: float = config.DEFAULTS["resume_poll_s"]
    resume_min_remaining_s: float = config.DEFAULTS["resume_min_remaining_s"]
    cpus: int = config.DEFAULTS["cpus"]
    memory_mib: int = config.DEFAULTS["memory_mib"]
    eval_timeout_s: float = config.DEFAULTS["eval_timeout_s"]
    codex_auth: str | None = None
    fake_scenario: dict | None = None       # TEST ONLY: replaces codex with experiment/fake_agent
    skip_eval: bool = False

    def frozen_view(self) -> dict:
        """The settings that define the protocol (not paths or test switches)."""
        d = asdict(self)
        for k in ("codex_auth", "fake_scenario", "skip_eval"):
            d.pop(k)
        return d


# --------------------------------------------------------------------------- VM helpers


def _with_vm_retry(fn, events: list, settings: Settings):
    """Wait while another runvm session holds the host lock (the benchmark workstream evaluates
    on the same host), and re-import the golden image once if its integrity check fails.
    Neither counts as an attempt: nothing has run yet."""
    rv = config.runvm()
    refreshed = False
    waited = 0.0
    while True:
        try:
            return fn()
        except rv.VMError as exc:
            msg = str(exc)
            if LOCK_BUSY in msg and waited < 6 * 3600:
                if not events or events[-1].get("event") != "lock_wait":
                    events.append({"event": "lock_wait", "at": now()})
                time.sleep(15)
                waited += 15
                continue
            if NEEDS_REFRESH in msg and not refreshed:
                events.append({"event": "golden_refresh", "at": now(), "reason": msg[:300],
                               "record": rv.refresh_golden()})
                refreshed = True
                continue
            raise


def _guest_write(rv, m, path: str, data: bytes, mode: str = "0644") -> None:
    rv.guest(m.name, ["sh", "-c", f'cat > "$1" && chmod {mode} "$1"', "sh", path], input=data)


class TokenWatch:
    """Polls the guest's rollouts while the agent runs; kills the agent user's processes when
    the summed total_tokens reaches the limit."""

    def __init__(self, rv, m, sessions_dir: str, limit: int | None, poll_s: float, log: Path):
        self.rv, self.m, self.dir, self.limit, self.poll_s, self.log = rv, m, sessions_dir, limit, poll_s, log
        self.stop = threading.Event()
        self.hit: dict | None = None
        self.last: int | None = None
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _sample(self) -> int | None:
        r = self.rv.guest(self.m.name, ["python3", f"{GUEST_RUNNER_DIR}/token_watch.py", self.dir], user="root",
                          check=False, timeout=60)
        if r.returncode != 0:
            return None
        try:
            obj = json.loads(r.stdout.decode())
        except ValueError:
            return None
        with open(self.log, "a") as f:
            f.write(json.dumps({"at": now(), "files": obj["files"], "total_tokens": obj["total_tokens"]}) + "\n")
        return obj["total_tokens"]

    def _run(self) -> None:
        while not self.stop.wait(self.poll_s):
            total = self._sample()
            if total is None:
                continue
            self.last = total
            if self.limit is not None and total >= self.limit:
                self.hit = {"at": now(), "total_tokens": total, "limit": self.limit}
                self.rv.guest(self.m.name, ["pkill", "-TERM", "-u", self.rv.GUEST_USER], user="root", check=False)
                time.sleep(10)
                self.rv.guest(self.m.name, ["pkill", "-KILL", "-u", self.rv.GUEST_USER], user="root", check=False)
                return

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(timeout=120)
        final = self._sample()
        if final is not None:
            self.last = final


# --------------------------------------------------------------------------- one attempt


def _has_change(ws: Path, state_paths: list[str], base_tree: str) -> bool:
    files, links = workspace.snapshot(ws, state_paths)
    return bool(links) or workspace.tree_sha256(files) != base_tree


def _last_agent_message(stream: dict) -> str | None:
    msgs = stream.get("agent_messages") or []
    return msgs[-1] if msgs else None


def _execution(stream: dict, rec: dict, token_hit: bool) -> classify.Execution:
    return classify.Execution(
        exit_code=rec["exit_code"], timed_out=bool(rec["timed_out"]), token_limit_hit=token_hit,
        turns_completed=stream.get("turns_completed", 0), turns_failed=stream.get("turns_failed", 0),
        error_messages=[e["message"] for e in stream.get("errors", [])],
        stderr_tail=_tail(Path(rec["stderr"]), 4000))


def _tail(p: Path, n: int) -> str:
    try:
        return p.read_bytes()[-n:].decode(errors="replace")
    except OSError:
        return ""


def run_attempt(batch: "Batch", slot: schedule.Slot, attempt_no: int, settings: Settings, events: list) -> dict:
    rv = config.runvm()
    attempt_id = f"{slot.slot_id}-a{attempt_no}"
    run_id = f"{batch.name}-{attempt_id}"
    rv.runs_root()  # creates the shared-host run directory with mode 0700
    run_root = config.RUNS_ROOT / run_id
    staging = config.RUNS_ROOT / f"{run_id}.out"
    for d in (run_root, staging):
        if d.exists():
            shutil.rmtree(d)
    staging.mkdir(parents=True)
    ws = run_root / "workspace"
    rec: dict = {
        "schema": 1, "batch": batch.name, "attempt_id": attempt_id, "run_id": run_id, "slot": slot.to_dict(),
        "task": slot.task, "condition": slot.condition, "repeat": slot.repeat, "attempt": attempt_no,
        "fake_agent": settings.fake_scenario is not None, "settings": settings.frozen_view(),
        "timestamps": {"attempt_start": now()}, "events": [],
    }

    # Inputs (host side). A failure here is a runner bug or a changed benchmark: stop the batch.
    try:
        cond = conditions.materialize(slot.condition, run_root, ws)
        base = workspace.create(ws)
    except Exception as exc:
        raise StopBatch(f"setup failed for {attempt_id}: {exc}") from exc
    expected = batch.expected_base
    if (base["git_tree"], base["tree_sha256"]) != (expected["git_tree"], expected["tree_sha256"]):
        raise StopBatch(f"workspace base {base} does not match the frozen base {expected}")
    rec["base"] = {**base, "matches_frozen_base": True, "frozen_base_source": batch.expected_base_source}
    (staging / "base.json").write_text(json.dumps(rec["base"], indent=2) + "\n")
    prompt = prompts.build(slot.task, slot.condition)
    (staging / "prompt.txt").write_text(prompt.text)
    rec["prompt"] = {"sha256": prompt.sha256, "prefix": prompt.prefix, "chars": len(prompt.text)}
    shutil.copy2(run_root / "condition.json", staging / "condition.json")
    state_paths = cond["state_paths"]
    rec["state_paths"] = state_paths
    argv = list(cond["argv"]) + [prompt.text]
    if settings.fake_scenario is not None:
        argv[0] = f"{GUEST_FAKE_DIR}/fake_codex.py"
    env = {"PATH": conditions.GUEST_PATH, **cond["env"]}
    sessions_guest = f"{env['CODEX_HOME']}/sessions"
    codex_auth = Path(settings.codex_auth).expanduser() if settings.codex_auth else None
    needles = secretscan.needles_from_auth(codex_auth or Path.home() / ".codex" / "auth.json")

    invocations: list[dict] = []
    streams: list[Path] = []
    token_hit: dict | None = None
    vm_error = None
    auth_sync = None
    setup = None
    resume = {"eligible": False, "done": False, "reason": None}

    def agent_vm():
        nonlocal token_hit, auth_sync, setup
        invocations.clear()
        streams.clear()
        with rv.session(run_id, staging, kind="run", cpus=settings.cpus, memory_mib=settings.memory_mib) as m:
            rec["timestamps"]["vm_ready"] = now()
            rv.push_run_root(m, run_root)
            rv.push_dir(m, config.GUEST_HELPERS_DIR, GUEST_RUNNER_DIR, exclude=("__pycache__",), owner="root")
            rv.guest(m.name, ["chmod", "-R", "go-rwx", GUEST_RUNNER_DIR])
            if settings.fake_scenario is not None:
                rv.push_dir(m, config.FAKE_AGENT_DIR, GUEST_FAKE_DIR, exclude=("__pycache__",), owner="root")
                _guest_write(rv, m, f"{GUEST_FAKE_DIR}/scenario.json", json.dumps(settings.fake_scenario).encode())
                rv.guest(m.name, ["chmod", "-R", "a+rX,go-w", GUEST_FAKE_DIR])
                rv.guest(m.name, ["chmod", "0755", f"{GUEST_FAKE_DIR}/fake_codex.py"])
            if slot.condition in config.CPPH_CONDITIONS:
                setup = conditions.guest_setup(rv, m, cond, staging)
            if codex_auth is not None and settings.fake_scenario is None:
                rv.push_codex_auth(m, env["CODEX_HOME"], codex_auth)
            pulled = False
            try:
                t_start = time.monotonic()
                rec["timestamps"]["agent_start"] = now()
                with TokenWatch(rv, m, sessions_guest, settings.token_limit, settings.token_poll_s,
                                staging / "token_watch.jsonl") as tw:
                    r = rv.exec_in(m, argv, cwd=str(ws), env=env, timeout_s=settings.timeout_s, label="agent",
                                   stdout_path=staging / "agent.stdout", stderr_path=staging / "agent.stderr")
                invocations.append({**r, "token_watch_last": tw.last})
                streams.append(staging / "agent.stdout")
                token_hit = tw.hit
                rv.pull_dir(m, str(ws), staging / "workspace", exclude=PULL_EXCLUDE)
                pulled = True
                s0 = usage.parse_stream(staging / "agent.stdout")
                ex = _execution(s0, r, bool(token_hit))
                changed = _has_change(staging / "workspace", state_paths, base["tree_sha256"])
                remaining = settings.timeout_s - (time.monotonic() - t_start)
                if classify.should_resume(ex, changed, _last_agent_message(s0), already_resumed=False):
                    resume["eligible"] = True
                    if remaining < settings.resume_min_remaining_s or not s0.get("thread_id"):
                        resume["reason"] = f"no resume: {remaining:.0f}s left or no thread id"
                    else:
                        resume.update(done=True, reason="ended with a question and no change",
                                      message=config.RESUME_MESSAGE, thread_id=s0["thread_id"])
                        rargv = argv[:-1] + ["resume", s0["thread_id"], config.RESUME_MESSAGE]
                        rec["timestamps"]["resume_start"] = now()
                        with TokenWatch(rv, m, sessions_guest, settings.token_limit, settings.token_poll_s,
                                        staging / "token_watch.jsonl") as tw2:
                            r2 = rv.exec_in(m, rargv, cwd=str(ws), env=env, timeout_s=remaining, label="resume",
                                            stdout_path=staging / "agent.resume.stdout",
                                            stderr_path=staging / "agent.resume.stderr")
                        invocations.append({**r2, "token_watch_last": tw2.last})
                        streams.append(staging / "agent.resume.stdout")
                        token_hit = token_hit or tw2.hit
                        shutil.rmtree(staging / "workspace")
                        pulled = False
                        rv.pull_dir(m, str(ws), staging / "workspace", exclude=PULL_EXCLUDE)
                        pulled = True
                rec["timestamps"]["agent_end"] = now()
            finally:
                # Auth first: a lost rotation would lock the owner out of Codex.
                if codex_auth is not None and settings.fake_scenario is None:
                    auth_sync = rv.sync_codex_auth_back(m)
                if not pulled:
                    if (staging / "workspace").exists():
                        shutil.rmtree(staging / "workspace")
                    rv.pull_dir(m, str(ws), staging / "workspace", exclude=PULL_EXCLUDE)
                if rv.guest(m.name, ["test", "-d", sessions_guest], check=False).returncode == 0:
                    rv.pull_dir(m, sessions_guest, staging / "codex-home" / "sessions")

    try:
        _with_vm_retry(agent_vm, rec["events"], settings)
    except rv.VMError as exc:
        vm_error = f"VMError: {exc}"
    except Exception as exc:  # orbctl/tar/subprocess failures are infrastructure
        vm_error = f"{type(exc).__name__}: {exc}"
    rec["timestamps"]["vm_destroyed"] = now()

    # Secret scan before anything is read into the record or moved under results/.
    needles_after = secretscan.needles_from_auth(codex_auth) if codex_auth else []
    rec["secret_scan"] = secretscan.scan_and_redact(staging, sorted(set(needles + needles_after), key=len, reverse=True))

    parsed = [usage.parse_stream(p) for p in streams]
    final = parsed[-1] if parsed else {}
    last_inv = invocations[-1] if invocations else {"exit_code": None, "timed_out": False, "stderr": str(staging / "x")}
    ex = _execution(final, last_inv, bool(token_hit))
    ex.vm_error, ex.auth_sync = vm_error, auth_sync
    ex.timed_out = any(i.get("timed_out") for i in invocations)
    has_ws = (staging / "workspace").is_dir()
    changed = has_ws and _has_change(staging / "workspace", state_paths, base["tree_sha256"])
    cls = classify.classify(ex, changed)
    rec["classification"] = cls
    rec["resume"] = resume
    rec["token_limit"] = {"limit": settings.token_limit, "enforced": settings.token_limit is not None,
                          "method": "guest poll of rollout token_count totals, kill agent user's processes",
                          "hit": token_hit}
    rec["invocations"] = [{k: i.get(k) for k in ("label", "exit_code", "timed_out", "wall_s", "started", "ended",
                                                 "host_backstop_kill", "token_watch_last")} for i in invocations]
    rec["agent_wall_s"] = round(sum(i.get("wall_s") or 0 for i in invocations), 3) if invocations else None
    rec["auth"] = {"pushed": codex_auth is not None and settings.fake_scenario is None, "sync_back": auth_sync}
    rec["vm_error"] = vm_error
    if setup is not None:
        rec["cpph_setup"] = setup

    raw_threads = usage.parse_threads(staging / "codex-home" / "sessions")
    acct = usage.account(staging / "codex-home" / "sessions", streams, config.pricing(),
                         expect_model=config.SUBJECT_MODEL, expect_effort=config.SUBJECT_EFFORT)
    (staging / "usage.json").write_text(json.dumps(acct, indent=2) + "\n")
    act = activation.collect(slot.condition, raw_threads, parsed, staging / "workspace" if has_ws else None,
                             base["commit"])
    (staging / "activation.json").write_text(json.dumps(act, indent=2) + "\n")
    pr = profile_rounds.from_workspace(staging / "workspace") if has_ws else None
    if pr is not None:
        (staging / profile_rounds.FILENAME).write_text(json.dumps(pr, indent=2) + "\n")
        rec["profile_rounds"] = pr["summary"]
    if has_ws:
        patch, changed_paths = workspace.make_patch(staging / "workspace", state_paths)
        (staging / "patch.diff").write_bytes(patch)
        rec["patch"] = {"bytes": len(patch), "changed_paths": changed_paths}
        files, links = workspace.snapshot(staging / "workspace", state_paths)
        rec["candidate_tree_sha256"] = workspace.tree_sha256(files)
    rec["usage"] = {"total": acct["total"], "total_complete": acct["total_complete"], "threads": acct["thread_count"],
                    "subagent_threads": acct["subagent_threads"], "served_models": acct["served_models"],
                    "model_deviations": acct["model_deviations"], "reconciliation": acct["reconciliation"]["status"],
                    "tool_calls": acct["tool_calls"]["rollout_total_all_threads"],
                    "subagent_calls": acct["subagent_calls"]["spawn_agent_rollout"],
                    "cost_estimate_usd": acct["cost_estimate"]["usd"]}
    rec["activation"] = {"activated": act["activated"], "rule": act["activated_rule"]}
    rec["rate_limits_last"] = acct["rate_limits_last"]
    rec["timestamps"]["post_end"] = now()

    # Move under results/. Refuse if anything still looks like a credential.
    leftover = secretscan.scan_only(staging, needles + needles_after)
    if leftover:
        rec["secret_scan"]["withheld"] = leftover
        raise StopBatch(f"secret scan still finds credential material after redaction in {leftover}; "
                        f"staged run left at {staging}")
    run_dir = batch.runs_dir / attempt_id
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(staging), run_dir)
    shutil.rmtree(run_root, ignore_errors=True)
    rec["run_dir"] = str(run_dir.relative_to(config.REPO_ROOT))

    # Scoring happens later, one candidate at a time with no agent running (finish_attempt).
    rec["score"] = None
    if cls["category"] != classify.INFRA and changed and not settings.skip_eval:
        rec["score_pending"] = True
    elif cls["category"] != classify.INFRA and changed:
        rec["score_skipped"] = "skip_eval"
    else:
        rec["score_skipped"] = "infrastructure failure" if cls["category"] == classify.INFRA else "no change"
    finalize(rec)
    if not rec.get("score_pending") and has_ws:
        rec["workspace_archive"] = archive_workspace(run_dir)
    (run_dir / "record.json").write_text(json.dumps(rec, indent=2) + "\n")
    return rec


def finish_attempt(rec: dict, settings: Settings, events: list) -> dict:
    """Score an attempt whose agent phase ended (score_pending), then archive its workspace.
    Runs in the exclusive scoring phase of a block (runvm refuses while any run container exists)."""
    run_dir = config.REPO_ROOT / rec["run_dir"]
    score_attempt(rec, run_dir, run_dir / "workspace", settings, events)
    rec.pop("score_pending", None)
    finalize(rec)
    if (run_dir / "workspace").is_dir():
        rec["workspace_archive"] = archive_workspace(run_dir)
    (run_dir / "record.json").write_text(json.dumps(rec, indent=2) + "\n")
    return rec


WORKSPACE_ARCHIVE = "workspace.tar.zst"


def archive_workspace(run_dir: Path) -> dict:
    """Replace run_dir/workspace (with its .git and state dirs) by workspace.tar.zst, so results/
    holds no embedded Git repositories. patch.diff stays alongside."""
    ws = run_dir / "workspace"
    out = run_dir / WORKSPACE_ARCHIVE
    tmp = out.with_suffix(".zst.tmp")
    count = 0
    with tarfile.open(tmp, "w:zst", format=tarfile.PAX_FORMAT) as tar:
        for p in sorted(ws.rglob("*")):
            info = tar.gettarinfo(str(p), arcname=str(Path("workspace") / p.relative_to(ws)))
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            if info.isfile():
                with open(p, "rb") as f:
                    tar.addfile(info, f)
                count += 1
            elif info.isdir() or info.issym():
                tar.addfile(info)
    os.replace(tmp, out)
    shutil.rmtree(ws)
    return {"path": WORKSPACE_ARCHIVE, "files": count, "bytes": out.stat().st_size,
            "sha256": hashlib.sha256(out.read_bytes()).hexdigest()}


def extract_workspace(run_dir: Path, dest: Path) -> Path:
    """Unpack workspace.tar.zst into dest (outside the repository) and return the workspace path."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    with tarfile.open(run_dir / WORKSPACE_ARCHIVE, "r:zst") as tar:
        tar.extractall(dest, filter="data")
    return dest / "workspace"


def score_attempt(rec: dict, run_dir: Path, candidate: Path, settings: Settings, events: list) -> None:
    rv = config.runvm()
    out = run_dir / "score.json"
    rec["timestamps"]["eval_start"] = now()
    eval_dir = run_dir / "eval"
    if eval_dir.exists():
        shutil.rmtree(eval_dir)
    try:
        meta = _with_vm_retry(lambda: rv.evaluate(
            rec["run_id"], eval_dir, task=rec["task"], candidate=candidate, out=out,
            timeout_s=settings.eval_timeout_s, condition_state_paths=",".join(rec["state_paths"]) or None,
            cpus=settings.cpus, memory_mib=settings.memory_mib), events, settings)
        ev = next((e for e in meta.get("execs", []) if e.get("label") == "evaluator"), {})
        rec["evaluator"] = {"exit_code": meta.get("evaluator_exit"), "wall_s": ev.get("wall_s"),
                            "vm_durations_s": meta.get("durations_s"), "score_json": bool(meta.get("score_json"))}
        rec["score_error"] = None if meta.get("score_json") else f"evaluator exited {meta.get('evaluator_exit')} without score.json"
    except Exception as exc:
        rec["evaluator"] = None
        rec["score_error"] = f"{type(exc).__name__}: {exc}"
    rec["timestamps"]["eval_end"] = now()
    rec["score"] = summarize_score(out) if out.exists() else None
    if rec["score"] is not None:
        rec["score"]["candidate_tree_matches_runner"] = rec["score"].get("candidate_tree_sha256") == rec.get("candidate_tree_sha256")
        rec["score"]["base_tree_matches_runner"] = rec["score"].get("base_tree_sha256") == rec["base"]["tree_sha256"]


def summarize_score(path: Path) -> dict:
    s = json.loads(path.read_text())
    perf, mem = s.get("performance") or {}, s.get("memory") or {}
    return {
        "success": s.get("success"),
        "edit_integrity": (s.get("edit_integrity") or {}).get("pass"),
        "build": (s.get("build") or {}).get("status"),
        "public_tests": (s.get("public_tests") or {}).get("status"),
        "hidden_tests": (s.get("hidden_tests") or {}).get("status"),
        "sanitizers": (s.get("sanitizers") or {}).get("status"),
        "performance": perf.get("status"), "ratio_median": perf.get("ratio_median"), "ratio_ucb": perf.get("ratio_ucb"),
        "ratio_threshold": perf.get("ratio_threshold"),
        "memory": mem.get("status"),
        # Secondary outcome (PROTOCOL.md "Memory reduction"): candidate/base ratios, not gated here.
        "memory_ratios": {"peak_live": mem.get("peak_live_ratio"), "peak_rss": mem.get("ratio_median"),
                          "alloc_count": mem.get("alloc_count_ratio"), "alloc_bytes": mem.get("alloc_bytes_ratio"),
                          "massif_heap": (mem.get("massif") or {}).get("heap_ratio"),
                          "massif_pages": (mem.get("massif") or {}).get("pages_ratio"),
                          "tracker_stable": mem.get("stable")},
        "evaluator_seconds": s.get("evaluator_seconds"), "evaluator_version": s.get("evaluator_version"),
        "candidate_tree_sha256": s.get("candidate_tree_sha256"), "base_tree_sha256": s.get("base_tree_sha256"),
    }


def finalize(rec: dict) -> None:
    """outcome and primary success. Timeouts and token-limit stops are failures whatever the tree
    scores (plan section 6); infrastructure failures are not outcomes and are rerun."""
    cat, kind = rec["classification"]["category"], rec["classification"]["kind"]
    score = rec.get("score")
    if cat == classify.INFRA:
        outcome = f"infra_{kind}"
    elif cat == classify.MODEL:
        outcome = kind
    elif kind == "no_change":
        outcome = "no_change"
    elif score is None:
        outcome = "unscored"
    else:
        outcome = "success" if score.get("success") is True else "wrong_change"
    rec["outcome"] = outcome
    rec["primary_success"] = None if cat == classify.INFRA or outcome == "unscored" else outcome == "success"


def row(rec: dict) -> dict:
    """The runs.jsonl row: one per attempt."""
    keys = ("batch", "attempt_id", "task", "condition", "repeat", "attempt", "fake_agent", "outcome",
            "primary_success", "agent_wall_s", "run_dir", "score_error", "score_skipped", "vm_error")
    out = {k: rec.get(k) for k in keys}
    out.update({
        "slot_index": rec["slot"]["index"], "category": rec["classification"]["category"],
        "kind": rec["classification"]["kind"], "prompt_sha256": rec.get("prompt", {}).get("sha256"),
        "resumed": rec.get("resume", {}).get("done"), "token_limit_hit": bool((rec.get("token_limit") or {}).get("hit")),
        "score": rec.get("score"), "usage": rec.get("usage"), "activated": (rec.get("activation") or {}).get("activated"),
        "evaluator_wall_s": (rec.get("evaluator") or {}).get("wall_s"), "timestamps": rec.get("timestamps"),
        "rerun": rec.get("rerun"), "changed_paths": (rec.get("patch") or {}).get("changed_paths"),
        "profile_rounds": rec.get("profile_rounds"),
    })
    return out


# --------------------------------------------------------------------------- batch


@dataclass
class Batch:
    name: str
    kind: str                         # smoke | final | one
    tasks: list[str]
    conditions: list[str]
    repeats: int
    seed: int
    expected_base: dict = field(default_factory=dict)
    expected_base_source: str = ""

    @property
    def dir(self) -> Path:
        return config.RESULTS / self.name

    @property
    def runs_dir(self) -> Path:
        return self.dir / "runs"

    def schedule(self) -> list[schedule.Slot]:
        return schedule.build(self.tasks, self.conditions, self.repeats, self.seed)

    def records(self) -> list[dict]:
        if not self.runs_dir.is_dir():
            return []
        recs = [json.loads(p.read_text()) for p in self.runs_dir.glob("*/record.json")]
        return sorted(recs, key=lambda r: (r["slot"]["index"], r["attempt"]))

    def write_runs_jsonl(self) -> None:
        tmp = self.dir / "runs.jsonl.tmp"
        tmp.write_text("".join(json.dumps(row(r)) + "\n" for r in self.records()))
        os.replace(tmp, self.dir / "runs.jsonl")


def resolve_expected_base() -> tuple[dict, str]:
    """The frozen base: FREEZE.json if present, else benchmark/private/manifest.json, else the
    base project as it is now (recorded as unfrozen)."""
    if config.FREEZE_PATH.exists():
        b = json.loads(config.FREEZE_PATH.read_text())["base_project"]
        return b, "experiment/FREEZE.json"
    current = workspace.expected_base()
    mf = config.BENCHMARK / "private" / "manifest.json"
    if mf.exists():
        recorded = json.loads(mf.read_text()).get("base_project", {})
        if recorded.get("git_tree") not in (None, current["git_tree"]) or \
                recorded.get("tree_sha256") not in (None, current["tree_sha256"]):
            raise StopBatch(f"benchmark/private/manifest.json base {recorded} differs from benchmark/cpp-project now "
                            f"{current}")
        return current, "benchmark/private/manifest.json"
    return current, "unfrozen: benchmark/cpp-project at batch start"


def host_info() -> dict:
    def sh(*a):
        try:
            return subprocess.run(a, capture_output=True, text=True, timeout=20).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            return None

    def read(path, key=None):
        try:
            text = Path(path).read_text()
        except OSError:
            return None
        if key is None:
            return text.strip()
        return next((ln.split(":", 1)[1].strip() for ln in text.splitlines() if ln.startswith(key)), None)
    os_release = dict(ln.split("=", 1) for ln in (read("/etc/os-release") or "").splitlines() if "=" in ln)
    return {"platform": platform.platform(), "machine": platform.machine(), "hostname": platform.node(),
            "cpu": read("/proc/cpuinfo", "model name"), "cpus_online": os.cpu_count(),
            "mem_total": read("/proc/meminfo", "MemTotal"), "kernel": platform.release(),
            "os": os_release.get("PRETTY_NAME", "").strip('"'), "incus": sh("incus", "--version"),
            "loadavg": read("/proc/loadavg"), "python": platform.python_version()}


def repo_state() -> dict:
    def git(*a):
        p = subprocess.run(["git", "-C", str(config.REPO_ROOT), *a], capture_output=True, text=True)
        return p.stdout.strip() if p.returncode == 0 else None
    status = git("status", "--porcelain") or ""
    return {"head": git("rev-parse", "HEAD"), "dirty_paths": len(status.splitlines()),
            "dirty_top_level": sorted({line[3:].split("/")[0] for line in status.splitlines()})}


def write_manifest(batch: Batch, settings: Settings, slots: list[schedule.Slot], status: dict) -> None:
    pins = config.pins()
    golden = json.loads((config.VM_DIR / "golden.image.json").read_text())
    rv = config.runvm()
    try:
        refresh = json.loads(rv.refresh_record_path().read_text())
    except (OSError, ValueError):
        refresh = None
    prompt_hashes = {t: {c: prompts.build(t, c).sha256 for c in batch.conditions} for t in batch.tasks}
    from . import freeze
    man = {
        "batch": batch.name, "kind": batch.kind, "seed": batch.seed, "tasks": batch.tasks,
        "conditions": batch.conditions, "repeats": batch.repeats, "slots": len(slots),
        "task_split": {"smoke": list(config.SMOKE_TASKS), "final": list(config.FINAL_TASKS)},
        "settings": settings.frozen_view(), "fake_agent": settings.fake_scenario,
        "prompt_sha256": prompt_hashes, "unattended_clause": config.UNATTENDED_CLAUSE,
        "resume_message": config.RESUME_MESSAGE,
        "subject": {"model": config.SUBJECT_MODEL, "effort": config.SUBJECT_EFFORT,
                    "argv_codex": pins["hosts"]["codex"]["argv"]},
        "versions": {"codex": pins["hosts"]["codex"]["version"], "codex_source": pins["hosts"]["codex"]["source"],
                     "baselines": {b["condition"]: {k: {"url": v["url"], "sha": v["sha"], "version": v.get("version")}
                                                    for k, v in b["sources"].items()} for b in pins["baselines"]},
                     "golden_image": {"file": golden.get("file"), "sha256": golden.get("sha256"),
                                      "lock_sha256": golden.get("lock_sha256")},
                     "golden_refresh": refresh},
        "pricing": config.pricing(),
        "base": {**batch.expected_base, "source": batch.expected_base_source},
        "repo": repo_state(), "host": host_info(),
        "runner_files": freeze.files(sorted([config.EXPERIMENT / "run.py", *(config.EXPERIMENT / "runlib").glob("*.py"),
                                             *(config.EXPERIMENT / "guest").glob("*"), config.CPPH_INIT_CONFIG])),
        "freeze": {"path": "experiment/FREEZE.json", "exists": config.FREEZE_PATH.exists(),
                   "sha256": freeze.sha_file(config.FREEZE_PATH) if config.FREEZE_PATH.exists() else None},
        "position_balance": schedule.position_balance(slots),
        "status": status,
    }
    batch.dir.mkdir(parents=True, exist_ok=True)
    (batch.dir / "manifest.json").write_text(json.dumps(man, indent=2) + "\n")


def slot_state(recs: list[dict], max_reruns: int) -> tuple[bool, int, int]:
    """(done, attempts so far, infrastructure failures so far) for one slot's records."""
    infra = sum(1 for r in recs if r["classification"]["category"] == classify.INFRA)
    done = any(r["classification"]["category"] != classify.INFRA for r in recs) or infra > max_reruns
    return done, len(recs), infra


def _log(*a) -> None:
    print(*a, flush=True)


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def wait_until(batch: Batch, until: float, reason: str, events: list, settings: Settings, log=_log) -> str:
    """Pause the batch until `until` (epoch seconds). Every resume_poll_s, results/<batch>/RESUME
    ends the wait early (the file is consumed). Returns "elapsed" or "resume_file"."""
    resume = batch.dir / "RESUME"
    events.append({"event": "pause", "at": now(), "until": _iso(until), "seconds": round(until - time.time()),
                   "reason": reason, "notify": notify.send(f"cpph {batch.name} paused",
                                                           f"{reason}. Waiting until {_iso(until)} UTC. "
                                                           f"Create results/{batch.name}/RESUME to continue now.",
                                                           "high" if "rate limit hit" in reason else "default", "pause_button")})
    log(f"[{now()}] paused until {_iso(until)}: {reason} (touch {resume} to continue now)")
    how = "elapsed"
    while time.time() < until:
        if resume.exists():
            resume.unlink(missing_ok=True)
            how = "resume_file"
            break
        time.sleep(max(0.0, min(settings.resume_poll_s, until - time.time())))
    events.append({"event": "resume", "at": now(), "how": how,
                   "notify": notify.send(f"cpph {batch.name} resumed",
                                         "RESUME file found" if how == "resume_file" else "wait elapsed", "low")})
    log(f"[{now()}] resumed ({how})")
    return how


def _pre_block_checks(batch: Batch, settings: Settings, events: list, log) -> None:
    """Usage window above usage_pause_percent: wait for its reset. Login that would refresh
    during the block: stop (real runs only)."""
    rv = config.runvm()
    fake = settings.fake_scenario is not None
    while True:
        w = guards.usage_wait(guards.load_snapshot(guards.state_path(rv.export_dir(), fake)),
                              settings.usage_pause_percent)
        if w is None:
            break
        if wait_until(batch, w["until"], f"usage {w['window']} window at {w['used_percent']:.0f}% "
                                         f"(> {settings.usage_pause_percent:.0f}%)", events, settings, log) == "resume_file":
            break
    if not fake and settings.codex_auth:
        g = guards.login_guard(Path(settings.codex_auth).expanduser(), settings.timeout_s + settings.login_margin_s)
        events.append({"event": "login_guard", "at": now(), **{k: g.get(k) for k in ("ok", "runway_s", "reason")}})
        if not g["ok"]:
            raise StopBatch(g["reason"])


def _run_wave(batch: Batch, slots: list[schedule.Slot], settings: Settings, events: list, log) -> list[dict]:
    """Run the given slots' next attempts in parallel (one thread and one container each)."""
    recs: dict[int, dict] = {}
    errors: list[BaseException] = []

    def one(slot: schedule.Slot) -> None:
        try:
            n = len([r for r in batch.records() if r["slot"]["index"] == slot.index])
            log(f"[{now()}] start {slot.slot_id} attempt {n + 1}")
            recs[slot.index] = run_attempt(batch, slot, n + 1, settings, events)
        except BaseException as exc:  # surfaced after every thread has finished
            errors.append(exc)

    threads = [threading.Thread(target=one, args=(s,), name=s.slot_id) for s in slots]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    stop = next((e for e in errors if isinstance(e, StopBatch)), None)
    if stop:
        raise stop
    if errors:
        raise StopBatch(f"runner error in a parallel run: {type(errors[0]).__name__}: {errors[0]}")
    return [recs[s.index] for s in slots]


def _score_serially(batch: Batch, recs: list[dict], settings: Settings, events: list, order_seed: int, log) -> None:
    pending = [r for r in recs if r.get("score_pending")]
    random.Random(order_seed).shuffle(pending)
    for rec in pending:
        log(f"[{now()}] scoring {rec['attempt_id']}")
        finish_attempt(rec, settings, events)
        batch.write_runs_jsonl()
        log(f"    -> {rec['outcome']}")


def run_batch(batch: Batch, settings: Settings, refresh: bool = True, log=_log) -> dict:
    """Blocks run in schedule order. In a block, every pending slot's attempt runs in parallel;
    then the wave's candidates are scored one at a time; then infrastructure failures rerun
    together, after a batch-level wait if any of them hit a rate limit (PROTOCOL.md)."""
    rv = config.runvm()
    config.install()  # load shared modules before any parallel thread needs them
    batch.dir.mkdir(parents=True, exist_ok=True)
    slots = batch.schedule()
    sched_path = batch.dir / "schedule.json"
    sched = {"seed": batch.seed, "tasks": batch.tasks, "conditions": batch.conditions, "repeats": batch.repeats,
             "slots": [s.to_dict() for s in slots]}
    if sched_path.exists() and json.loads(sched_path.read_text()) != sched:
        raise StopBatch(f"{sched_path} exists with a different schedule; use a new --batch name")
    sched_path.write_text(json.dumps(sched, indent=2) + "\n")
    events: list = []
    status = {"started_at": now(), "state": "running", "events": events}
    blocks = schedule.blocks(slots)
    events.append({"event": "start", "at": now(), "notify": notify.send(
        f"cpph {batch.name} started", f"{len(slots)} runs in {len(blocks)} blocks", "low", "rocket")})
    write_manifest(batch, settings, slots, status)
    if refresh:
        events.append({"event": "golden_refresh", "at": now(), "record": rv.refresh_golden()})
        write_manifest(batch, settings, slots, status)
    fake = settings.fake_scenario is not None
    usage_state = guards.state_path(rv.export_dir(), fake)
    try:
        for bi, block in enumerate(blocks):
            # A batch stopped between the agent phase and scoring resumes by scoring first.
            left = [r for r in batch.records() if r.get("score_pending") and r["slot"]["block"] == block[0].block]
            _score_serially(batch, left, settings, events, batch.seed * 1000 + bi, log)
            wave = 0
            while True:
                by_slot = {s.index: [r for r in batch.records() if r["slot"]["index"] == s.index] for s in block}
                todo = [s for s in block if not slot_state(by_slot[s.index], settings.max_infra_reruns)[0]]
                if not todo:
                    break
                _pre_block_checks(batch, settings, events, log)
                log(f"[{now()}] block {bi + 1}/{len(blocks)} ({block[0].task}) wave {wave + 1}: "
                    f"{', '.join(s.condition for s in todo)}")
                recs = _run_wave(batch, todo, settings, events, log)
                wave_end = time.time()
                stop_reason, waits = None, []
                for rec in recs:
                    guards.record_snapshot(usage_state, rec.get("rate_limits_last"), rec["attempt_id"])
                    infra_n = len([r for r in batch.records() if r["slot"]["index"] == rec["slot"]["index"]
                                   and r["classification"]["category"] == classify.INFRA])
                    decision = classify.rerun_decision(rec["classification"]["category"], rec["classification"]["kind"],
                                                       infra_n, settings.max_infra_reruns)
                    rec["rerun"] = decision
                    (config.REPO_ROOT / rec["run_dir"] / "record.json").write_text(json.dumps(rec, indent=2) + "\n")
                    log(f"    {rec['attempt_id']}: {rec['outcome']} ({rec['classification']['kind']}), agent "
                        f"{rec['agent_wall_s']}s, tokens {rec['usage']['total'].get('total_tokens')}, rerun={decision['rerun']}")
                    if decision["stop_batch"]:
                        stop_reason = f"{rec['attempt_id']}: {decision['reason']}; run `codex login`, then rerun the same command"
                    elif decision["rerun"]:
                        if rec["classification"]["kind"] == "rate_limit":
                            w, why = classify.rate_limit_wait_s(rec.get("rate_limits_last"), settings.rate_limit_default_wait_s,
                                                                now=wave_end)
                            waits.append((wave_end + w, f"rate limit hit ({why})"))
                        else:
                            waits.append((wave_end + settings.infra_retry_wait_s, "infrastructure retry wait"))
                batch.write_runs_jsonl()
                _score_serially(batch, recs, settings, events, batch.seed * 1000 + bi * 10 + wave, log)
                if stop_reason:
                    raise StopBatch(stop_reason)
                if waits:
                    until, why = max(waits)
                    if until > time.time():
                        wait_until(batch, until, why, events, settings, log)
                wave += 1
            done = sum(1 for s in slots if s.block <= block[0].block)
            events.append({"event": "block_done", "at": now(), "block": bi + 1, "notify": notify.send(
                f"cpph {batch.name}: block {bi + 1}/{len(blocks)} done", f"{done}/{len(slots)} slots done", "low")})
            write_manifest(batch, settings, slots, status)
        status["state"] = "complete"
        events.append({"event": "complete", "at": now(), "notify": notify.send(
            f"cpph {batch.name} finished", f"all {len(slots)} runs done and scored", "default", "white_check_mark")})
    except StopBatch as exc:
        status["state"] = "stopped"
        status["reason"] = str(exc)
        events.append({"event": "stopped", "at": now(), "notify": notify.send(
            f"cpph {batch.name} STOPPED", str(exc)[:300], "urgent", "warning")})
        log(f"batch stopped: {exc}")
    except BaseException as exc:
        status["state"] = "stopped"
        status["reason"] = f"{type(exc).__name__}: {exc}"
        events.append({"event": "stopped", "at": now(), "notify": notify.send(
            f"cpph {batch.name} STOPPED", f"runner exited: {type(exc).__name__}", "urgent", "warning")})
        raise
    finally:
        status["ended_at"] = now()
        batch.write_runs_jsonl()
        write_manifest(batch, settings, slots, status)
    return status
