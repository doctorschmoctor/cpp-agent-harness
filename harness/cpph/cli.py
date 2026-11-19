"""`cpph` command line. Prints one JSON object per call.

Exit codes: 0 success, 1 the operation ran but a check failed, 2 rejected.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .context import Context
from .errors import HarnessError
from .service import Harness, find_root, git


def resolve_root(arg: str | None, for_init: bool = False) -> Path:
    if arg or os.environ.get("CPPH_ROOT"):
        return Path(arg or os.environ["CPPH_ROOT"]).resolve()
    found = find_root(Path.cwd())
    if found:
        return found
    if for_init:
        return Path(git("rev-parse", "--show-toplevel", cwd=Path.cwd())).resolve()
    raise HarnessError("not_initialized", "no .cpph state found above the current directory; "
                       "run `cpph init` in the checkout or pass --root")


def _load_json(path: str | None, inline: str | None) -> dict:
    try:
        if inline:
            return json.loads(inline)
        return json.loads(sys.stdin.read() if path == "-" else Path(path).read_text())
    except (OSError, json.JSONDecodeError) as e:
        raise HarnessError("bad_json", str(e)) from None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cpph", description="C++ evidence and acceptance harness")
    p.add_argument("--root", help="managed checkout (default: nearest ancestor with .cpph, or $CPPH_ROOT)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="create .cpph state in a git checkout")
    s.add_argument("--config", help="JSON config overriding defaults (allowlist, snapshot_exclude, ...)")
    sub.add_parser("status", help="goal, attempt state, readiness blockers")

    g = sub.add_parser("goal").add_subparsers(dest="sub", required=True)
    for name in ("set", "amend"):
        s = g.add_parser(name)
        s.add_argument("--file", help="goal JSON file, or - for stdin")
        s.add_argument("--json", help="goal JSON inline")
        if name == "amend":
            s.add_argument("--reason", required=True)
    g.add_parser("show")
    g.add_parser("schema")

    a = sub.add_parser("attempt").add_subparsers(dest="sub", required=True)
    s = a.add_parser("open")
    s.add_argument("--assignee", required=True)
    s.add_argument("--prompt", default="")
    s.add_argument("--prompt-file")
    s = a.add_parser("fail")
    s.add_argument("--reason", required=True)
    s = a.add_parser("cleanup")
    s.add_argument("attempt")

    c = sub.add_parser("check").add_subparsers(dest="sub", required=True)
    s = c.add_parser("run")
    s.add_argument("check_id", nargs="?")
    s.add_argument("--all", action="store_true", help="run every declared check in order")

    s = sub.add_parser("exec", help="run an allowlisted command (not evidence)")
    s.add_argument("--where", choices=["attempt", "root"], default="attempt")
    s.add_argument("--timeout", type=float)
    s.add_argument("argv", nargs=argparse.REMAINDER)

    s = sub.add_parser("profile", help="callgrind profile of a program, in-scope functions ranked by own cost (not evidence)")
    s.add_argument("--timeout", type=float)
    s.add_argument("argv", nargs=argparse.REMAINDER)

    sub.add_parser("diff", help="diff of the attempt snapshot against its base; required before review")

    r = sub.add_parser("review").add_subparsers(dest="sub", required=True)
    s = r.add_parser("record")
    s.add_argument("--reviewer", required=True)
    s.add_argument("--kind", choices=["human", "automated"], required=True)
    s.add_argument("--snapshot", required=True)
    s.add_argument("--verdict", choices=["approve", "reject"], required=True)
    s.add_argument("--summary", required=True)

    s = sub.add_parser("deliver", help="write a ready snapshot into the checkout's working tree")
    s.add_argument("--snapshot", required=True)

    x = sub.add_parser("context").add_subparsers(dest="sub", required=True)
    x.add_parser("targets")
    s = x.add_parser("read")
    s.add_argument("path")
    s.add_argument("--start", type=int, default=1)
    s.add_argument("--lines", type=int)
    s = x.add_parser("search")
    s.add_argument("pattern")
    s.add_argument("--glob")
    s.add_argument("--max", type=int)
    s.add_argument("-i", "--ignore-case", action="store_true")
    s = x.add_parser("symbol")
    s.add_argument("name")

    au = sub.add_parser("audit").add_subparsers(dest="sub", required=True)
    s = au.add_parser("tail")
    s.add_argument("-n", type=int, default=20)

    sub.add_parser("mcp", help="serve these operations over MCP stdio")
    return p


def dispatch(args) -> dict:
    if args.cmd == "goal" and args.sub == "schema":
        from .model import GOAL_SCHEMA
        return {"ok": True, "schema": GOAL_SCHEMA}
    h = Harness(resolve_root(args.root, for_init=args.cmd == "init"))
    match args.cmd, getattr(args, "sub", None):
        case "init", _:
            return h.init(_load_json(args.config, None) if args.config else None)
        case "status", _:
            return h.status()
        case "goal", "set":
            return h.goal_set(_load_json(args.file, args.json))
        case "goal", "amend":
            return h.goal_amend(_load_json(args.file, args.json), args.reason)
        case "goal", "show":
            st = h.status()
            return {"ok": True, "goal_version": st.get("goal_version"), "goal": st.get("goal")}
        case "attempt", "open":
            prompt = Path(args.prompt_file).read_text() if args.prompt_file else args.prompt
            return h.attempt_open(args.assignee, prompt)
        case "attempt", "fail":
            return h.attempt_fail(args.reason)
        case "attempt", "cleanup":
            return h.attempt_cleanup(args.attempt)
        case "check", "run":
            if args.all == bool(args.check_id):
                raise HarnessError("bad_argument", "give a check id or --all")
            return h.check_run_all() if args.all else h.check_run(args.check_id)
        case "exec", _:
            argv = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
            return h.exec(argv, where=args.where, timeout_s=args.timeout)
        case "profile", _:
            argv = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
            return h.profile(argv, timeout_s=args.timeout)
        case "diff", _:
            return h.diff()
        case "review", "record":
            return h.review_record(args.reviewer, args.kind, args.snapshot, args.verdict, args.summary)
        case "deliver", _:
            return h.deliver(args.snapshot)
        case "context", "targets":
            return Context(h).targets()
        case "context", "read":
            return Context(h).read(args.path, args.start, args.lines)
        case "context", "search":
            return Context(h).search(args.pattern, args.glob, args.max, args.ignore_case)
        case "context", "symbol":
            return Context(h).symbol(args.name)
        case "audit", "tail":
            return h.audit_tail(args.n)
    raise HarnessError("bad_argument", f"unknown command {args.cmd}")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "mcp":
        from .mcp_server import serve
        serve(args.root)
        return 0
    try:
        result = dispatch(args)
    except HarnessError as e:
        print(json.dumps(e.to_dict(), indent=2))
        return 2
    print(json.dumps(result, indent=2))
    return 1 if result.get("passed") is False else 0
