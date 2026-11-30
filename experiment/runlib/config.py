"""Fixed experiment settings: conditions, task split, shared prompt text, limits, paths.

Everything here is part of the frozen protocol (experiment/PROTOCOL.md). `freeze` hashes this
file together with the rest of the runner.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
from pathlib import Path

EXPERIMENT = Path(__file__).resolve().parents[1]
REPO_ROOT = EXPERIMENT.parent
BENCHMARK = REPO_ROOT / "benchmark"
BASE_PROJECT = BENCHMARK / "cpp-project"
TASKS_DIR = BENCHMARK / "tasks"
SKILL_DIR = REPO_ROOT / "skill" / "cpp-perf"
HARNESS_DIR = REPO_ROOT / "harness"
RESULTS = REPO_ROOT / "results"
FREEZE_PATH = EXPERIMENT / "FREEZE.json"
CPPH_INIT_CONFIG = EXPERIMENT / "cpph_config.json"
FAKE_AGENT_DIR = EXPERIMENT / "fake_agent"
GUEST_HELPERS_DIR = EXPERIMENT / "guest"
PINS_PATH = EXPERIMENT / "baselines" / "pins.json"
VM_DIR = EXPERIMENT / "vm"

# Run roots are mirrored at the same absolute path inside the guest (experiment/vm/README.md).
# The host directory is created mode 0700 by runvm.runs_root() (shared host).
RUNS_ROOT = Path(json.loads((EXPERIMENT / "vm" / "host" / "host.json").read_text())["runs_root"])

CONDITIONS = ("none", "cpph", "pstack", "superpowers")   # the frozen final-1 conditions

# Ablation (after final-1, not part of the freeze): cpph with the profile stop rule made advisory.
# Same harness, skill, prompt, and limits as cpph; `deliver` no longer waits for the stop rule, and
# the skill's one sentence saying it does is replaced (conditions.NOSTOP_SKILL_EDITS).
CPPH_CONDITIONS = ("cpph", "cpph-nostop")
ABLATION_CONDITIONS = ("cpph", "cpph-nostop")
ALL_CONDITIONS = CONDITIONS + ("cpph-nostop",)
NOSTOP_PROFILE_STOP = {"enforce": False}
ABLATION_REPEATS = 2
HOST = "codex"

# Fixed split (decision log 2026-11-17). Never drawn at random.
SMOKE_TASKS = ("T01",)
FINAL_TASKS = ("T02", "T04", "T05", "T06", "T07", "T08", "T10", "T11")
FINAL_REPEATS = 2
SMOKE_REPEATS = 1

# HOST.md "Proposed shared unattended clause" and the predeclared resume message, verbatim.
UNATTENDED_CLAUSE = (
    "This is an unattended run. No human will read or answer anything until the run ends. "
    "Where a workflow asks for a choice, approval, or confirmation, choose the option you would "
    "recommend, state it, and continue. Your final change must be present in the working tree of "
    "this checkout when you finish."
)
RESUME_MESSAGE = "No human is available. Proceed with your recommended option and finish the task."

# cpph condition (not in install.py): entry prefix and evaluator state paths (docs/CONTRACTS.md).
CPPH_PREFIX = "$cpp-perf "
CPPH_STATE_PATHS = [".cpph"]
CPPH_GUEST_DIRNAME = "cpph-harness"   # <run_root>/cpph-harness holds the pushed package and its venv

# Defaults; every value actually used is recorded in each run record and in manifest.json.
DEFAULTS = {
    "timeout_s": 1800,            # wall clock for the agent, including the one resume
    "token_limit": 100_000_000,   # backstop on total_tokens (input incl. cached + output) over all threads
    "token_poll_s": 20,
    "max_infra_reruns": 2,
    "rate_limit_default_wait_s": 900,
    "usage_pause_percent": 85,     # pre-block check: wait for the reset of any window above this
    "login_margin_s": 1800,        # login must not refresh within timeout_s + this (parallel copies)
    "resume_poll_s": 30,           # results/<batch>/RESUME is checked this often during waits
    "infra_retry_wait_s": 60,
    "resume_min_remaining_s": 120,
    "cpus": 4,
    "memory_mib": 8192,
    "eval_timeout_s": 7200,
}

# Fixed identity and date of the one base commit in every workspace.
BASE_COMMIT_ENV = {
    "GIT_AUTHOR_NAME": "cpph-runner",
    "GIT_AUTHOR_EMAIL": "cpph-runner@localhost",
    "GIT_AUTHOR_DATE": "2026-11-17T00:00:00+00:00",
    "GIT_COMMITTER_NAME": "cpph-runner",
    "GIT_COMMITTER_EMAIL": "cpph-runner@localhost",
    "GIT_COMMITTER_DATE": "2026-11-17T00:00:00+00:00",
}
BASE_COMMIT_MESSAGE = "Base snapshot\n"

SUBJECT_MODEL = "gpt-6.1-terra"
SUBJECT_EFFORT = "high"


_LOAD_LOCK = threading.Lock()


def load_module(name: str, path: Path):
    """Import a sibling workstream's module by path without modifying it. Thread-safe: parallel
    runs must never see a module that is still executing."""
    with _LOAD_LOCK:
        if name in sys.modules:
            return sys.modules[name]
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        try:
            spec.loader.exec_module(mod)
        except BaseException:
            del sys.modules[name]
            raise
        return mod


def runvm():
    return load_module("runvm", VM_DIR / "runvm.py")


def install():
    return load_module("cpph_baselines_install", EXPERIMENT / "baselines" / "install.py")


def pins() -> dict:
    return json.loads(PINS_PATH.read_text())


def pricing() -> dict:
    return pins()["hosts"]["codex"]["pricing"]


def guest_python_version() -> str:
    return json.loads((VM_DIR / "golden.lock.json").read_text())["uv_python"]
