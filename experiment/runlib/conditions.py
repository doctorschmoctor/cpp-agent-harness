"""Materialize a condition into a run root, and finish the cpph setup inside the run VM.

none / pstack / superpowers come from experiment/baselines/install.py
unchanged. cpph (and its ablation cpph-nostop) is built here on top of install.py's `none` layout:

  home/.agents/skills/cpp-perf/      copy of skill/cpp-perf
  cpph-harness/pyproject.toml,uv.lock the repository lock, so the guest venv matches it
  cpph-harness/harness/{bin,cpph}/    the CLI launcher and package (no tests, no demo)
  cpph-harness/init-config.json       fixed `cpph init` config (experiment/cpph_config.json;
                                      cpph-nostop adds "profile_stop": {"enforce": false})
  codex-home/config.toml              [mcp_servers.cpph]
  env PATH                            cpph-harness/harness/bin first

In the guest, before the agent starts (guest_setup): `uv sync --frozen --offline` builds
cpph-harness/.venv from the golden image's prewarmed uv cache with Python 3.15, the tree is
handed to root (read-only to the agent user), `cpph init` runs in the workspace, and
`codex mcp list --json` checks that Codex parses the MCP registration (no model call).
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from . import config

# cpph-nostop: the skill sentences that describe the enforced stop rule, and their replacements.
# Each must match exactly once, so a reworded skill fails loudly instead of silently diverging.
NOSTOP_SKILL_EDITS = [
    ("Once you have profiled, `deliver` refuses until the tracked command's profile on the delivered code "
     "says to stop.",
     "The stop rule is advice: `deliver` does not wait for it."),
]


def nostop_skill(text: str) -> str:
    for old, new in NOSTOP_SKILL_EDITS:
        if text.count(old) != 1:
            raise ValueError(f"cpph-nostop: skill sentence not found exactly once: {old[:60]!r}")
        text = text.replace(old, new)
    return text

GUEST_PATH = "/usr/local/bin:/usr/bin:/bin"
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def git_writable_args(workspace: Path) -> list[str]:
    """Same for every condition: keep workspace-write, but make <workspace>/.git writable.

    workspace-write makes the project root's .git read-only by default; an explicit writable
    rule for that path replaces the default carve-out (codex-rs protocol/src/permissions.rs,
    append_default_read_only_*_if_no_explicit_rule). Without it, git commit and git worktree
    fail for every agent. .agents, .codex and network stay as they were.
    """
    return ["-c", f"sandbox_workspace_write.writable_roots=[{json.dumps(str(workspace / '.git'))}]"]


def mcp_config_toml(cpph_bin: Path, workspace: Path) -> str:
    # default_tools_approval_mode = "approve": cpph's tools carry no MCP annotations, and under
    # Codex's default ("auto") an unannotated tool needs approval, which `codex exec`
    # (approval_policy = never) denies (codex-rs core/src/mcp_tool_call.rs).
    return (
        "[mcp_servers.cpph]\n"
        f"command = {json.dumps(str(cpph_bin))}\n"
        f"args = [\"--root\", {json.dumps(str(workspace))}, \"mcp\"]\n"
        "startup_timeout_sec = 60\n"
        "tool_timeout_sec = 3600\n"
        "default_tools_approval_mode = \"approve\"\n"
    )


def materialize(condition: str, run_root: Path, workspace: Path) -> dict:
    if condition not in config.ALL_CONDITIONS:
        raise ValueError(f"unknown condition {condition}")
    inst = config.install()
    base = "none" if condition in config.CPPH_CONDITIONS else condition
    rec = inst.materialize(base, config.HOST, run_root, inst.DEFAULT_CACHE, None, True)
    rec["condition"] = condition
    rec["argv"] = [a.replace("{workspace}", str(workspace)) for a in rec["argv"]] + git_writable_args(workspace)
    rec["workspace"] = str(workspace)
    if condition in config.CPPH_CONDITIONS:
        _add_cpph(rec, run_root, workspace, nostop=condition == "cpph-nostop")
    roots = [run_root / d for d in ("home", "codex-home", "licenses", config.CPPH_GUEST_DIRNAME)]
    rec["files"] = [{"path": str(p.relative_to(run_root)), "sha256": _sha(p)}
                    for r in roots if r.exists() for p in sorted(r.rglob("*")) if p.is_file()]
    (run_root / "condition.json").write_text(json.dumps(rec, indent=2) + "\n")
    return rec


def _add_cpph(rec: dict, run_root: Path, workspace: Path, nostop: bool = False) -> None:
    home, codex_home = run_root / "home", run_root / "codex-home"
    skill = home / ".agents" / "skills" / "cpp-perf"
    shutil.copytree(config.SKILL_DIR, skill, ignore=SKIP)
    if nostop:
        (skill / "SKILL.md").write_text(nostop_skill((skill / "SKILL.md").read_text()))
    h = run_root / config.CPPH_GUEST_DIRNAME
    (h / "harness").mkdir(parents=True)
    shutil.copy2(config.REPO_ROOT / "pyproject.toml", h / "pyproject.toml")
    shutil.copy2(config.REPO_ROOT / "uv.lock", h / "uv.lock")
    shutil.copytree(config.HARNESS_DIR / "bin", h / "harness" / "bin", ignore=SKIP)
    shutil.copytree(config.HARNESS_DIR / "cpph", h / "harness" / "cpph", ignore=SKIP)
    if nostop:
        init_config = {**json.loads(config.CPPH_INIT_CONFIG.read_text()), "profile_stop": config.NOSTOP_PROFILE_STOP}
        (h / "init-config.json").write_text(json.dumps(init_config, indent=2) + "\n")
    else:
        shutil.copy2(config.CPPH_INIT_CONFIG, h / "init-config.json")
    cpph_bin = h / "harness" / "bin" / "cpph"
    (codex_home / "config.toml").write_text(mcp_config_toml(cpph_bin, workspace))
    rec["env"]["PATH"] = f"{cpph_bin.parent}:{GUEST_PATH}"
    rec["prompt_prefix"] = config.CPPH_PREFIX
    rec["state_paths"] = list(config.CPPH_STATE_PATHS)
    rec["baseline"] = {
        "name": "cpph, stop rule advisory (ablation)" if nostop else "cpph (this repository)",
        "source": "harness/ and skill/cpp-perf" + (" with NOSTOP_SKILL_EDITS" if nostop else ""),
        "verdict": "controlled condition",
        "skill_sha256": _sha(skill / "SKILL.md"),
        "init_config_sha256": _sha(h / "init-config.json"),
        "uv_lock_sha256": _sha(config.REPO_ROOT / "uv.lock"),
    }
    rec["cpph"] = {"dir": str(h), "bin": str(cpph_bin), "init_config": str(h / "init-config.json"),
                   "mcp_config": str(codex_home / "config.toml")}


def guest_setup(rv, m, rec: dict, out_dir: Path) -> dict:
    """cpph only: build the venv, lock the tree, `cpph init`, and check the MCP registration.
    Each step's output goes to out_dir/setup-*.{stdout,stderr}. Raises on failure."""
    c = rec["cpph"]
    h = c["dir"]
    steps = []

    def step(label: str, argv: list[str], cwd: str, env: dict, user: str = rv.GUEST_USER, timeout_s: float = 900):
        r = rv.exec_in(m, argv, cwd=cwd, env=env, timeout_s=timeout_s, user=user, label=label,
                       stdout_path=out_dir / f"{label}.stdout", stderr_path=out_dir / f"{label}.stderr")
        steps.append({k: r[k] for k in ("label", "exit_code", "wall_s", "timed_out")})
        if r["exit_code"] != 0:
            raise rv.VMError(f"cpph setup step {label} exited {r['exit_code']}")
        return r

    uv_env = {"PATH": GUEST_PATH, "HOME": f"/home/{rv.GUEST_USER}", **rv.UV_ENV, "UV_LINK_MODE": "copy"}
    step("setup-cpph-venv", ["uv", "sync", "--frozen", "--offline", "--no-install-project", "--compile-bytecode",
                             "--python", config.guest_python_version()], h, uv_env)
    step("setup-cpph-lock", ["sh", "-c", 'chown -R root:root "$1" && chmod -R a+rX,go-w "$1"', "sh", h], "/", {"PATH": GUEST_PATH},
         user="root", timeout_s=120)
    agent_env = {"PATH": GUEST_PATH, **rec["env"]}
    init = step("setup-cpph-init", [c["bin"], "init", "--config", c["init_config"]], rec["workspace"], agent_env)
    step("setup-codex-mcp-list", ["codex", "mcp", "list", "--json"], rec["workspace"], agent_env, timeout_s=120)
    mcp = json.loads((out_dir / "setup-codex-mcp-list.stdout").read_text() or "null")
    names = [s.get("name") for s in mcp] if isinstance(mcp, list) else []
    if "cpph" not in names:
        raise rv.VMError(f"codex mcp list does not show cpph: {names}")
    init_out = json.loads((out_dir / "setup-cpph-init.stdout").read_text() or "{}")
    return {"steps": steps, "init": init_out, "mcp_servers": mcp, "init_wall_s": init["wall_s"]}
