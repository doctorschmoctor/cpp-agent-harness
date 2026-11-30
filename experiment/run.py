"""Experiment runner: conditions x tasks in fresh per-run VMs, scored by the independent evaluator.

  uv run python experiment/run.py smoke  [--dry-run] [--confirmed-by-owner]   # T01 x 4 conditions x 1
  uv run python experiment/run.py final  [--dry-run] [--confirmed-by-owner]   # 8 final tasks x 4 x 1, frozen
  uv run python experiment/run.py one --task T01 --condition cpph [--dry-run] [--confirmed-by-owner]
  uv run python experiment/run.py ablation [--tasks T05 T11] [--repeats 2] [--dry-run] [--confirmed-by-owner]
                                         # cpph vs cpph-nostop (stop rule advisory), side by side
  uv run python experiment/run.py profile-rounds --batch NAME [--force]
                                         # write profile_rounds.json from each run's workspace archive
  uv run python experiment/run.py freeze [--seed N]      # write experiment/FREEZE.json
  uv run python experiment/run.py check-freeze           # compare the current tree with FREEZE.json
  uv run python experiment/run.py rescore --batch NAME   # evaluate attempts that lack a score

Real agent runs (codex exec with the owner's ChatGPT login) start only with
--confirmed-by-owner. --dry-run prints the schedule and prompts and runs nothing.

TEST ONLY: --fake-agent MODE replaces codex with experiment/fake_agent/fake_codex.py inside the
run VM (no model calls). `final` refuses it. Results go to results/fake-*.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from runlib import config, execute, freeze, profile_rounds, prompts, workspace  # noqa: E402

FAKE_MODES = ("edit", "question", "rate_limit", "auth_fail", "sleep", "token_burn")


def glob_regex(pattern: str) -> re.Pattern:
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?"); i += 3
        elif pattern.startswith("**", i):
            out.append(".*"); i += 2
        elif pattern[i] == "*":
            out.append("[^/]*"); i += 1
        else:
            out.append(re.escape(pattern[i])); i += 1
    return re.compile("".join(out) + r"\Z")


def fake_edit_path(task: str) -> str:
    """First base file inside the task's allowed paths (the fake agent appends a comment to it)."""
    allowed = json.loads((config.TASKS_DIR / task / "task.json").read_text())["allowed_paths"]
    files = workspace.base_files()
    for f in files:
        if f.endswith((".cpp", ".hpp", ".h")) and any(glob_regex(p).match(f) for p in allowed):
            return f
    raise SystemExit(f"no editable file found for {task}")


def settings_from(a) -> execute.Settings:
    s = execute.Settings(
        timeout_s=a.timeout_s, token_limit=None if a.token_limit == 0 else a.token_limit,
        token_poll_s=a.token_poll_s, max_infra_reruns=a.max_infra_reruns, codex_auth=a.codex_auth,
        skip_eval=a.skip_eval)
    if a.rate_limit_default_wait_s is not None:
        s.rate_limit_default_wait_s = a.rate_limit_default_wait_s
    if a.infra_retry_wait_s is not None:
        s.infra_retry_wait_s = a.infra_retry_wait_s
    return s


def print_plan(batch: execute.Batch, settings: execute.Settings, show_prompts: bool) -> None:
    slots = batch.schedule()
    print(f"batch {batch.name} ({batch.kind}): {len(slots)} runs = {len(batch.tasks)} tasks x "
          f"{len(batch.conditions)} conditions x {batch.repeats} repeats, seed {batch.seed}")
    print(f"agent: {'FAKE (' + json.dumps(settings.fake_scenario) + ')' if settings.fake_scenario else 'real codex exec, ' + config.SUBJECT_MODEL + ' ' + config.SUBJECT_EFFORT}")
    print("limits: " + ", ".join(f"{k}={v}" for k, v in settings.frozen_view().items()))
    print(f"results: {batch.dir}")
    for s in slots:
        p = prompts.build(s.task, s.condition)
        print(f"  {s.index + 1:3d}. repeat {s.repeat} block {s.block} pos {s.position}  {s.task}  {s.condition:18s} "
              f"prompt sha256 {p.sha256[:16]}")
    if show_prompts:
        seen = set()
        for s in slots:
            if (s.task, s.condition) in seen:
                continue
            seen.add((s.task, s.condition))
            p = prompts.build(s.task, s.condition)
            print(f"\n----- prompt {s.task} / {s.condition} (sha256 {p.sha256}) -----\n{p.text}")


def default_name(kind: str, fake: bool) -> str:
    return f"{'fake-' if fake else ''}{kind}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def run_opts(p, final=False):
        p.add_argument("--batch", help="batch name under results/ (reuse a name to resume a stopped batch)")
        p.add_argument("--dry-run", action="store_true", help="print the schedule and prompts; run nothing")
        p.add_argument("--confirmed-by-owner", action="store_true",
                       help="required for any run with the real Codex agent (owner's go-ahead)")
        p.add_argument("--codex-auth", default=str(Path.home() / ".codex" / "auth.json"))
        p.add_argument("--no-refresh", action="store_true", help="skip refresh-golden at batch start (tests only)")
        if not final:
            p.add_argument("--seed", type=int, default=None)
            p.add_argument("--fake-agent", choices=FAKE_MODES, help="TEST ONLY: fake codex, no model calls")
            p.add_argument("--fake-subagent", action="store_true", help="TEST ONLY: fake agent spawns a subagent")
            p.add_argument("--fake-sleep-s", type=float, default=None)
            p.add_argument("--fake-git-probe", action="store_true",
                           help="TEST ONLY: fake agent runs git commit/worktree and an internet check under codex sandbox")
        limit_opts(p)

    def limit_opts(p):
        p.add_argument("--timeout-s", type=float, default=config.DEFAULTS["timeout_s"])
        p.add_argument("--token-limit", type=int, default=config.DEFAULTS["token_limit"], help="0 = not enforced")
        p.add_argument("--token-poll-s", type=float, default=config.DEFAULTS["token_poll_s"])
        p.add_argument("--max-infra-reruns", type=int, default=config.DEFAULTS["max_infra_reruns"])
        p.add_argument("--rate-limit-default-wait-s", type=float, default=None)
        p.add_argument("--infra-retry-wait-s", type=float, default=None)
        p.add_argument("--skip-eval", action="store_true", help="do not score (plumbing tests only)")

    run_opts(sub.add_parser("smoke", help="T01 x 4 conditions x 1"))
    run_opts(sub.add_parser("final", help="8 final tasks x 4 conditions x 1; requires FREEZE.json"), final=True)
    p = sub.add_parser("one", help="one task x one condition")
    p.add_argument("--task", required=True)
    p.add_argument("--condition", required=True, choices=config.ALL_CONDITIONS)
    run_opts(p)
    p = sub.add_parser("ablation", help="cpph vs cpph-nostop on the final tasks (not frozen)")
    p.add_argument("--tasks", nargs="+", default=list(config.FINAL_TASKS))
    p.add_argument("--repeats", type=int, default=config.ABLATION_REPEATS)
    run_opts(p)
    p = sub.add_parser("profile-rounds", help="write profile_rounds.json for each run of a batch")
    p.add_argument("--batch", required=True)
    p.add_argument("--force", action="store_true", help="rewrite existing profile_rounds.json files")
    p = sub.add_parser("freeze", help="record hashes and the final-run settings in experiment/FREEZE.json")
    p.add_argument("--seed", type=int, default=None)
    limit_opts(p)
    p.add_argument("--codex-auth", default=None)
    p = sub.add_parser("check-freeze")
    p.add_argument("--codex-auth", default=None)
    p = sub.add_parser("rescore")
    p.add_argument("--batch", required=True)
    limit_opts(p)
    p.add_argument("--codex-auth", default=None)
    a = ap.parse_args(argv)

    if a.cmd == "freeze":
        s = settings_from(a)
        seed = a.seed if a.seed is not None else random.SystemRandom().randrange(1, 2**31)
        rec = freeze.write({**s.frozen_view(), "seed": seed, "repeats": config.FINAL_REPEATS,
                            "conditions": list(config.CONDITIONS), "tasks": list(config.FINAL_TASKS)})
        missing = [t for t, h in rec["prompts"].items() if h is None]
        print(f"wrote {config.FREEZE_PATH} (seed {seed}); tasks without files: {missing or 'none'}")
        return 0
    if a.cmd == "check-freeze":
        if not config.FREEZE_PATH.exists():
            print("no FREEZE.json")
            return 1
        frozen = json.loads(config.FREEZE_PATH.read_text())
        d = freeze.check(frozen["settings"])
        print("matches FREEZE.json" if not d else "differs from FREEZE.json:\n  " + "\n  ".join(d))
        return 1 if d else 0
    if a.cmd == "profile-rounds":
        runs = sorted((config.RESULTS / a.batch / "runs").glob("*"))
        if not runs:
            print(f"profile-rounds: no runs under results/{a.batch}/runs", file=sys.stderr)
            return 2
        for run_dir in runs:
            out = run_dir / profile_rounds.FILENAME
            archive = run_dir / execute.WORKSPACE_ARCHIVE
            if out.exists() and not a.force:
                status = "exists"
            elif not archive.exists():
                status = "no workspace archive (kept on the run host only?)"
            else:
                pr = profile_rounds.from_archive(archive)
                if pr is None:
                    status = "no cpph state"
                else:
                    out.write_text(json.dumps(pr, indent=2) + "\n")
                    status = profile_rounds.one_line(pr)
            print(f"{run_dir.name:28s} {status}")
        return 0
    if a.cmd == "rescore":
        batch = execute.Batch(a.batch, "rescore", [], [], 0, 0)
        s = settings_from(a)
        for rec in batch.records():
            if rec.get("score") is None and rec.get("score_skipped") in (None, "skip_eval") \
                    and rec["classification"]["category"] != "infrastructure" and rec.get("patch", {}).get("changed_paths"):
                print(f"rescoring {rec['attempt_id']}")
                run_dir = config.REPO_ROOT / rec["run_dir"]
                rec.pop("score_skipped", None)
                config.runvm().runs_root()
                scratch = config.RUNS_ROOT / f"{rec['run_id']}.rescore"
                cand = execute.extract_workspace(run_dir, scratch)
                try:
                    execute.score_attempt(rec, run_dir, cand, s, [])
                finally:
                    shutil.rmtree(scratch, ignore_errors=True)
                execute.finalize(rec)
                (run_dir / "record.json").write_text(json.dumps(rec, indent=2) + "\n")
        batch.write_runs_jsonl()
        return 0

    # smoke / final / one
    fake = getattr(a, "fake_agent", None)
    s = settings_from(a)
    if a.cmd == "final":
        if not config.FREEZE_PATH.exists():
            print("final: experiment/FREEZE.json is missing; run `run.py freeze` first", file=sys.stderr)
            return 2
        frozen = json.loads(config.FREEZE_PATH.read_text())
        fs = frozen["settings"]
        mine = {**s.frozen_view(), "seed": fs["seed"], "repeats": config.FINAL_REPEATS,
                "conditions": list(config.CONDITIONS), "tasks": list(config.FINAL_TASKS)}
        d = freeze.check(mine)
        if d:
            print("final: refusing to start; the current tree or settings differ from FREEZE.json:\n  "
                  + "\n  ".join(d), file=sys.stderr)
            return 2
        bad = {t: sp for t, sp in frozen["task_split"]["task_json_split"].items()
               if t in config.FINAL_TASKS and sp != "final"}
        if bad:
            print(f"final: task.json split is not 'final' for {bad}", file=sys.stderr)
            return 2
        tasks, conds, repeats, seed = list(config.FINAL_TASKS), list(config.CONDITIONS), config.FINAL_REPEATS, fs["seed"]
    elif a.cmd == "ablation":
        unknown = [t for t in a.tasks if t not in config.FINAL_TASKS + config.SMOKE_TASKS]
        if unknown:
            print(f"ablation: unknown task(s) {unknown}", file=sys.stderr)
            return 2
        tasks, conds, repeats = list(a.tasks), list(config.ABLATION_CONDITIONS), a.repeats
        seed = a.seed if a.seed is not None else random.SystemRandom().randrange(1, 2**31)
    elif a.cmd == "smoke":
        tasks, conds, repeats = list(config.SMOKE_TASKS), list(config.CONDITIONS), config.SMOKE_REPEATS
        seed = a.seed if a.seed is not None else random.SystemRandom().randrange(1, 2**31)
    else:
        tasks, conds, repeats = [a.task], [a.condition], 1
        seed = a.seed if a.seed is not None else 0
    for t in tasks:
        if not (config.TASKS_DIR / t / "task.json").exists():
            print(f"{a.cmd}: task {t} has no benchmark/tasks/{t}/task.json yet", file=sys.stderr)
            return 2
    if fake:
        s.fake_scenario = {"mode": fake, "subagent": a.fake_subagent, "edit_path": fake_edit_path(tasks[0]),
                           "git_probe": a.fake_git_probe}
        if a.fake_sleep_s is not None:
            s.fake_scenario["sleep_s"] = a.fake_sleep_s
        if len(tasks) > 1:
            raise SystemExit("--fake-agent supports one task per batch")
    name = a.batch or default_name(a.cmd, bool(fake))
    if fake and not name.startswith("fake-"):
        name = "fake-" + name
    base, source = execute.resolve_expected_base()
    batch = execute.Batch(name, a.cmd, tasks, conds, repeats, seed, base, source)
    print_plan(batch, s, show_prompts=a.dry_run)
    if a.dry_run:
        return 0
    if not fake and not a.confirmed_by_owner:
        print(f"\n{a.cmd}: refusing to start real Codex runs without --confirmed-by-owner "
              f"(owner go-ahead required). Use --dry-run to inspect.", file=sys.stderr)
        return 2
    if not fake and not Path(a.codex_auth).expanduser().is_file():
        print(f"{a.cmd}: Codex auth file {a.codex_auth} not found; run `codex login`", file=sys.stderr)
        return 2
    status = execute.run_batch(batch, s, refresh=not a.no_refresh)
    print(json.dumps({k: v for k, v in status.items() if k != "events"}, indent=1))
    return 0 if status["state"] == "complete" else 1


if __name__ == "__main__":
    sys.exit(main())
