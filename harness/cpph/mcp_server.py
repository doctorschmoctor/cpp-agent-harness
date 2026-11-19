"""MCP stdio adapter. Each tool calls the same Harness/Context method as the CLI; no enforcement lives here."""

from __future__ import annotations

from pathlib import Path

from mcp.server.mcpserver import MCPServer

from .context import Context
from .errors import HarnessError
from .service import Harness


def build_server(root_arg: str | None) -> MCPServer:
    from .cli import resolve_root

    server = MCPServer(
        name="cpph",
        instructions="C++ evidence and acceptance harness. Typical order: status, context_*, goal_set, attempt_open, "
                     "edit files in the attempt worktree, check_run, diff, review_record, deliver.",
    )

    def call(fn, *args, for_init: bool = False, **kwargs) -> dict:
        try:
            return fn(Harness(resolve_root(root_arg, for_init=for_init)), *args, **kwargs)
        except HarnessError as e:
            return e.to_dict()

    @server.tool()
    def init() -> dict:
        """Create .cpph state in the managed git checkout (no-op if it exists)."""
        return call(lambda h: h.init(), for_init=True)

    @server.tool()
    def status() -> dict:
        """Goal, active attempt, current snapshot hash, check status, and readiness blockers."""
        return call(lambda h: h.status())

    @server.tool()
    def goal_set(goal: dict) -> dict:
        """Declare the goal: task_id, scope (path globs), constraints, acceptance_criteria, checks (allowlisted steps).
        Rejected once evidence exists; use goal_amend."""
        return call(lambda h: h.goal_set(goal))

    @server.tool()
    def goal_amend(goal: dict, reason: str) -> dict:
        """Replace the goal with an audited amendment. Invalidates all existing evidence."""
        return call(lambda h: h.goal_amend(goal, reason))

    @server.tool()
    def attempt_open(assignee: str, prompt: str = "") -> dict:
        """Create an isolated git worktree from HEAD under .cpph/worktrees/<id>. Edit files only there."""
        return call(lambda h: h.attempt_open(assignee, prompt))

    @server.tool()
    def attempt_fail(reason: str) -> dict:
        """Close the active attempt without delivering it."""
        return call(lambda h: h.attempt_fail(reason))

    @server.tool()
    def attempt_cleanup(attempt: str) -> dict:
        """Remove a delivered or failed attempt's worktree and branch."""
        return call(lambda h: h.attempt_cleanup(attempt))

    @server.tool()
    def check_run(check_id: str) -> dict:
        """Run a declared check in the attempt worktree and record evidence bound to the snapshot hash."""
        return call(lambda h: h.check_run(check_id))

    @server.tool()
    def check_run_all() -> dict:
        """Run every declared check in order on the current snapshot; stops at the first failure."""
        return call(lambda h: h.check_run_all())

    @server.tool()
    def exec_command(argv: list[str], where: str = "attempt") -> dict:
        """Run an allowlisted command (no shell) in the attempt worktree or the checkout. Not evidence."""
        return call(lambda h: h.exec(argv, where=where))

    @server.tool()
    def profile(argv: list[str]) -> dict:
        """Profile an allowlisted program under callgrind in the attempt worktree; in-scope functions ranked by own cost (inclusive minus in-scope callees), compared with the previous profile of the same command. Not evidence."""
        return call(lambda h: h.profile(argv))

    @server.tool()
    def diff() -> dict:
        """Unified diff of the attempt against its base, with the snapshot hash. Required before review_record."""
        return call(lambda h: h.diff())

    @server.tool()
    def review_record(reviewer: str, kind: str, snapshot: str, verdict: str, summary: str) -> dict:
        """Record a diff review of the current snapshot. kind: human|automated; verdict: approve|reject."""
        return call(lambda h: h.review_record(reviewer, kind, snapshot, verdict, summary))

    @server.tool()
    def deliver(snapshot: str) -> dict:
        """Write the ready attempt's snapshot into the checkout's working tree. Never commits."""
        return call(lambda h: h.deliver(snapshot))

    @server.tool()
    def context_targets() -> dict:
        """CMake targets, compile options, and tests via the CMake file API and ctest."""
        return call(lambda h: Context(h).targets())

    @server.tool()
    def context_read(path: str, start: int = 1, lines: int | None = None) -> dict:
        """Bounded file read in the attempt worktree (or checkout if no attempt)."""
        return call(lambda h: Context(h).read(path, start, lines))

    @server.tool()
    def context_search(pattern: str, glob: str | None = None, max_results: int | None = None) -> dict:
        """Bounded regex search over snapshot files."""
        return call(lambda h: Context(h).search(pattern, glob, max_results))

    @server.tool()
    def context_symbol(name: str) -> dict:
        """Declarations (clang AST) and textual references of a C++ symbol."""
        return call(lambda h: Context(h).symbol(name))

    @server.tool()
    def audit_tail(n: int = 20) -> dict:
        """Last n audit events and hash-chain integrity."""
        return call(lambda h: h.audit_tail(n))

    return server


def serve(root_arg: str | None) -> None:
    build_server(root_arg).run("stdio")
