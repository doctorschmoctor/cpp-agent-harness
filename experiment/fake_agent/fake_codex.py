#!/usr/bin/python3
"""TEST-ONLY stand-in for `codex exec --json`. Never calls a model.

The runner substitutes this for argv[0] only under `run.py --fake-agent SCENARIO` (a flag that
`final` refuses). It accepts the same argv as the pinned Codex command line, including
`... resume <thread_id> <message>`, and imitates codex-cli 0.167.0 closely enough for the
runner's parsers:

* stdout: the exec --json event stream (thread.started, turn.started, item.started/completed
  with agent_message / reasoning / command_execution / mcp_tool_call / collab_tool_call /
  file_change, error, turn.completed{usage} or turn.failed). turn.completed.usage is the main
  thread's cumulative total, as in exec/src/event_processor_with_jsonl_output.rs.
* $CODEX_HOME/sessions/YYYY/MM/DD/rollout-<ts>-<thread_id>.jsonl in the rollout wire format
  (history/src/rollout_payload.rs): session_meta, turn_context, response_item (messages,
  function_call, custom_tool_call, function_call_output), event_msg/token_count with cumulative
  total_token_usage and rate_limits, token_usage_record per response. A spawned subagent gets
  its own rollout with source {"subagent": {"thread_spawn": {...}}}.
* the skills catalog (<skills_instructions>) when $HOME/.agents/skills has skills, and the
  injected <skill> fragment for a `$name` mention in the prompt.

Scenario (scenario.json next to this file): mode = edit | question | rate_limit | auth_fail |
sleep | token_burn; edit_path; subagent (bool); subagent_model; sleep_s; use_cpph (bool).
Runs on the guest's system Python 3.12.
"""

import datetime
import glob
import json
import os
import re
import subprocess
import sys
import time
import tomllib
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
VALUE_FLAGS = {"-m", "--model", "-c", "--config", "-s", "--sandbox", "--disable", "--enable", "--color", "-C",
               "--cd", "-p", "--profile", "-o", "--output-last-message", "-i", "--image", "--output-schema",
               "--add-dir", "-a", "--ask-for-approval", "--thread-source"}
CLI_VERSION = "0.167.0"


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-4] + "Z"


class Args:
    def __init__(self, argv):
        self.model, self.overrides, self.cwd = None, {}, os.getcwd()
        self.raw_overrides, self.sandbox = [], None
        self.resume_id, self.prompt, self.json = None, None, False
        pos, i = [], 0
        while i < len(argv):
            a = argv[i]
            if a in VALUE_FLAGS:
                v = argv[i + 1]
                if a in ("-m", "--model"):
                    self.model = v
                elif a in ("-s", "--sandbox"):
                    self.sandbox = v
                elif a in ("-c", "--config"):
                    self.raw_overrides.append(v)
                    k, _, val = v.partition("=")
                    self.overrides[k] = val.strip('"')
                elif a in ("-C", "--cd"):
                    self.cwd = v
                i += 2
                continue
            if a == "--json":
                self.json = True
            elif a.startswith("-"):
                pass
            else:
                pos.append(a)
            i += 1
        if pos and pos[0] == "exec":
            pos = pos[1:]
        if pos and pos[0] == "resume":
            self.resume_id, self.prompt = pos[1], pos[2] if len(pos) > 2 else ""
        else:
            self.prompt = pos[0] if pos else ""


class Rollout:
    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)

    def write(self, typ, payload):
        with open(self.path, "a") as f:
            f.write(json.dumps({"timestamp": now_iso(), "type": typ, "payload": payload}) + "\n")


class Thread:
    """One thread: its rollout, cumulative usage, and per-response token records."""

    def __init__(self, codex_home, thread_id, session_id, cwd, source, model, effort, existing=None):
        self.id, self.session_id, self.model, self.effort, self.cwd = thread_id, session_id, model, effort, cwd
        self.total = {k: 0 for k in ("input_tokens", "cached_input_tokens", "cache_write_input_tokens",
                                     "output_tokens", "reasoning_output_tokens", "total_tokens")}
        self.responses = 0
        if existing:
            self.rollout = Rollout(existing)
            for line in open(existing):
                obj = json.loads(line)
                if obj["type"] == "event_msg" and obj["payload"].get("type") == "token_count" and obj["payload"].get("info"):
                    self.total = dict(obj["payload"]["info"]["total_token_usage"])
                if obj["type"] == "token_usage_record":
                    self.responses += 1
        else:
            d = datetime.datetime.now()
            name = "rollout-%s-%s.jsonl" % (d.strftime("%Y-%m-%dT%H-%M-%S"), thread_id)
            self.rollout = Rollout(os.path.join(codex_home, "sessions", d.strftime("%Y"), d.strftime("%m"),
                                                d.strftime("%d"), name))
            self.rollout.write("session_meta", {
                "session_id": session_id, "id": thread_id, "timestamp": now_iso(), "cwd": cwd,
                "originator": "codex_exec", "cli_version": CLI_VERSION, "source": source,
                "model_provider": "openai", "base_instructions": {"text": "(fake agent: base instructions omitted)"}})
        self.turn_id = None

    def turn_context(self):
        self.turn_id = str(uuid.uuid4())
        self.rollout.write("turn_context", {
            "turn_id": self.turn_id, "cwd": self.cwd, "approval_policy": "never",
            "sandbox_policy": {"type": "workspace-write", "network_access": False, "writable_roots": []},
            "model": self.model, "effort": self.effort, "summary": "none"})
        self.rollout.write("event_msg", {"type": "task_started", "turn_id": self.turn_id})

    def message(self, role, text):
        kind = "output_text" if role == "assistant" else "input_text"
        self.rollout.write("response_item", {"type": "message", "role": role, "content": [{"type": kind, "text": text}]})

    def response(self, rate_limits=None, scale=1):
        """Account one model response with deterministic usage."""
        i = self.responses
        inp = (20000 + 1500 * i) * scale
        usage = {"input_tokens": inp, "cached_input_tokens": int(inp * 0.75), "cache_write_input_tokens": 0,
                 "output_tokens": 400 + 60 * i, "reasoning_output_tokens": 150 + 20 * i}
        usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
        self.responses += 1
        for k in self.total:
            self.total[k] += usage[k]
        rid = "resp_fake_%s_%d" % (self.id[:8], i)
        self.rollout.write("token_usage_record", {
            "thread_id": self.id, "turn_id": self.turn_id, "session_id": self.session_id,
            "root_turn_id": self.turn_id, "response_id": rid, "usage": usage, "turn_token_usage": usage,
            "thread_token_usage": dict(self.total)})
        self.rollout.write("event_msg", {"type": "token_count", "info": {
            "total_token_usage": dict(self.total), "last_token_usage": usage, "model_context_window": 400000},
            "rate_limits": rate_limits or {"limit_id": "codex", "primary": {"used_percent": 12.0, "window_minutes": 300,
                                                                           "resets_at": int(time.time()) + 3600},
                                           "secondary": None, "credits": None, "plan_type": "pro",
                                           "rate_limit_reached_type": None}})


class Agent:
    def __init__(self, args, scenario):
        self.a, self.s = args, scenario
        self.codex_home = os.environ["CODEX_HOME"]
        self.home = os.environ.get("HOME", "/nonexistent")
        self.n = 0
        effort = args.overrides.get("model_reasoning_effort", "medium")
        model = args.model or "gpt-unknown"
        if args.resume_id:
            existing = glob.glob(os.path.join(self.codex_home, "sessions", "**", "rollout-*%s.jsonl" % args.resume_id),
                                 recursive=True)
            if not existing:
                self.emit({"type": "error", "message": "no rollout found for thread id %s" % args.resume_id})
                sys.exit(1)
            self.main = Thread(self.codex_home, args.resume_id, args.resume_id, args.cwd, "exec", model, effort, existing[0])
        else:
            tid = str(uuid.uuid4())
            self.main = Thread(self.codex_home, tid, tid, args.cwd, "exec", model, effort)

    # ---------------------------------------------------------------- stream
    def emit(self, ev):
        sys.stdout.write(json.dumps(ev) + "\n")
        sys.stdout.flush()

    def item(self, details, started=True):
        iid = "item_%d" % self.n
        self.n += 1
        if started:
            self.emit({"type": "item.started", "item": dict(id=iid, **{k: v for k, v in details.items()})})
        self.emit({"type": "item.completed", "item": dict(id=iid, **details)})

    def usage(self):
        t = self.main.total
        return {k: t[k] for k in ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens",
                                  "reasoning_output_tokens")}

    # ---------------------------------------------------------------- context
    def skills(self):
        out = []
        for path in sorted(glob.glob(os.path.join(self.home, ".agents", "skills", "*", "SKILL.md"))):
            text = open(path).read()
            name = re.search(r"^name:\s*(.+)$", text, re.M)
            desc = re.search(r"^description:\s*(.+)$", text, re.M)
            out.append((name.group(1).strip() if name else os.path.basename(os.path.dirname(path)),
                        desc.group(1).strip().strip('"') if desc else "", path, text))
        return out

    def initial_context(self):
        sk = self.skills()
        if sk:
            lines = ["<skills_instructions>", "## Skills", "A skill is a set of local instructions... (fake)",
                     "### Available skills"]
            lines += ["- %s: %s (file: %s)" % (n, d, p) for n, d, p, _ in sk]
            lines.append("</skills_instructions>")
            self.main.rollout.write("response_item", {"type": "message", "role": "developer",
                                                      "content": [{"type": "input_text", "text": "\n".join(lines)}]})
        self.main.turn_context()
        self.main.message("user", self.a.prompt)
        for n, _, p, text in sk:
            if re.search(r"\$%s\b" % re.escape(n), self.a.prompt):
                self.main.message("user", "<skill>\n<name>%s</name>\n<path>%s</path>\n%s\n</skill>" % (n, p, text))
        return sk

    # ---------------------------------------------------------------- actions
    def shell(self, cmd, thread=None):
        thread = thread or self.main
        call_id = "call_%s" % uuid.uuid4().hex[:12]
        thread.rollout.write("response_item", {"type": "function_call", "name": "exec_command",
                                               "arguments": json.dumps({"cmd": cmd, "workdir": self.a.cwd}),
                                               "call_id": call_id})
        proc = subprocess.run(["bash", "-lc", cmd], cwd=self.a.cwd, capture_output=True, text=True, timeout=600)
        out = (proc.stdout + proc.stderr)[-4000:]
        thread.rollout.write("response_item", {"type": "function_call_output", "call_id": call_id,
                                               "output": "Exit code: %d\n%s" % (proc.returncode, out)})
        if thread is self.main:
            self.item({"type": "command_execution", "command": "/bin/bash -lc %s" % json.dumps(cmd),
                       "aggregated_output": out, "exit_code": proc.returncode, "status":
                       "completed" if proc.returncode == 0 else "failed"})
        return proc.returncode, out

    def mcp_status(self):
        """Start the MCP server from config.toml exactly as configured and call tool `status`."""
        cfg = tomllib.load(open(os.path.join(self.codex_home, "config.toml"), "rb"))
        srv = cfg["mcp_servers"]["cpph"]
        env = {k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "LANG") if k in os.environ}
        proc = subprocess.Popen([srv["command"]] + srv.get("args", []), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env=env)

        def rpc(msg, wait=True):
            proc.stdin.write(json.dumps(msg) + "\n")
            proc.stdin.flush()
            if not wait:
                return None
            while True:
                line = proc.stdout.readline()
                if not line:
                    raise RuntimeError("mcp server closed: " + proc.stderr.read()[-2000:])
                obj = json.loads(line)
                if obj.get("id") == msg.get("id"):
                    return obj

        rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "fake-codex", "version": CLI_VERSION}}})
        rpc({"jsonrpc": "2.0", "method": "notifications/initialized"}, wait=False)
        tools = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = [t["name"] for t in tools["result"]["tools"]]
        call_id = "call_%s" % uuid.uuid4().hex[:12]
        self.main.rollout.write("response_item", {"type": "function_call", "namespace": "mcp__cpph__", "name": "status",
                                                  "arguments": "{}", "call_id": call_id})
        res = rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "status", "arguments": {}}})
        proc.stdin.close()
        proc.terminate()
        result = res.get("result") or {}
        self.main.rollout.write("response_item", {"type": "function_call_output", "call_id": call_id,
                                                  "output": json.dumps(result)[:4000]})
        self.item({"type": "mcp_tool_call", "server": "cpph", "tool": "status", "arguments": {},
                   "result": {"content": result.get("content", []), "structured_content": result.get("structuredContent")},
                   "error": None if not result.get("isError") else {"message": "tool error"},
                   "status": "failed" if result.get("isError") else "completed"})
        return names

    def subagent(self):
        sub_id = str(uuid.uuid4())
        self.item({"type": "collab_tool_call", "tool": "spawn_agent", "sender_thread_id": self.main.id,
                   "receiver_thread_ids": [sub_id], "prompt": "Survey the parser hot path.", "agents_states": {},
                   "status": "completed"})
        self.main.rollout.write("response_item", {"type": "function_call", "name": "spawn_agent", "call_id": "call_spawn",
                                                  "arguments": json.dumps({"message": "Survey the parser hot path."})})
        sub = Thread(self.codex_home, sub_id, self.main.session_id, self.a.cwd,
                     {"subagent": {"thread_spawn": {"parent_thread_id": self.main.id, "depth": 1,
                                                    "agent_nickname": "Fake", "agent_role": "explorer"}}},
                     self.s.get("subagent_model") or self.main.model, self.main.effort)
        sub.turn_context()
        sub.message("user", "Survey the parser hot path.")
        self.shell("ls src", thread=sub)
        sub.response()
        sub.response()
        sub.message("assistant", "The parser copies each field twice.")
        self.item({"type": "collab_tool_call", "tool": "wait", "sender_thread_id": self.main.id,
                   "receiver_thread_ids": [sub_id], "prompt": None,
                   "agents_states": {sub_id: {"status": "completed", "message": "The parser copies each field twice."}},
                   "status": "completed"})

    def edit(self):
        rel = self.s["edit_path"]
        path = os.path.join(self.a.cwd, rel)
        with open(path, "a") as f:
            f.write("\n// fake-agent edit: no behavior change\n")
        self.main.rollout.write("response_item", {"type": "custom_tool_call", "name": "apply_patch", "call_id": "call_patch",
                                                  "input": "*** Begin Patch\n*** Update File: %s\n*** End Patch" % rel})
        self.item({"type": "file_change", "changes": [{"path": path, "kind": "update"}], "status": "completed"}, started=False)

    def git_probe(self):
        """Run git commit / worktree and an internet check under the real Codex sandbox, with the
        sandbox mode and every -c override this run received: the policy codex exec would apply
        to the agent's commands. Commits only the fake edit; the worktree lives outside the
        workspace and is removed again."""
        argv = ["codex", "sandbox", "-c", 'sandbox_mode="%s"' % (self.a.sandbox or "workspace-write")]
        for o in self.a.raw_overrides:
            argv += ["-c", o]
        rel = self.s["edit_path"]
        wt = os.path.join(os.environ.get("TMPDIR", "/tmp"), "probe-wt")
        script = ("git add -- %s && git commit -q -m 'fake: probe commit' && echo GIT_COMMIT_OK || echo GIT_COMMIT_FAIL; "
                  "git worktree add -q %s -b probe-wt && echo GIT_WORKTREE_OK || echo GIT_WORKTREE_FAIL; "
                  "git worktree remove --force %s >/dev/null 2>&1; git branch -q -D probe-wt >/dev/null 2>&1; "
                  "curl -s -m 8 -o /dev/null https://example.com && echo INTERNET_OPEN || echo INTERNET_BLOCKED"
                  % (rel, wt, wt))
        proc = subprocess.run(argv + ["--", "bash", "-c", script], cwd=self.a.cwd, capture_output=True, text=True,
                              timeout=300, env=dict(os.environ))
        out = proc.stdout + proc.stderr[-2000:]
        self.item({"type": "command_execution", "command": "codex sandbox ... git_probe", "aggregated_output": out,
                   "exit_code": proc.returncode, "status": "completed" if proc.returncode == 0 else "failed"})
        return out

    def finish(self, text):
        self.main.message("assistant", text)
        self.item({"type": "agent_message", "text": text}, started=False)
        self.main.rollout.write("event_msg", {"type": "task_complete", "turn_id": self.main.turn_id,
                                              "last_agent_message": text})
        self.emit({"type": "turn.completed", "usage": self.usage()})

    def fail(self, message, rate_limits=None):
        self.main.response(rate_limits=rate_limits)
        self.emit({"type": "error", "message": message})
        self.emit({"type": "turn.failed", "error": {"message": message}})
        sys.exit(1)

    # ---------------------------------------------------------------- main
    def run(self):
        self.emit({"type": "thread.started", "thread_id": self.main.id})
        self.emit({"type": "turn.started"})
        mode = self.s.get("mode", "edit")
        if self.a.resume_id:
            self.main.turn_context()
            self.main.message("user", self.a.prompt)
            sk = []
        else:
            sk = self.initial_context()
        self.item({"type": "reasoning", "text": "**Planning** (fake)"}, started=False)
        if mode == "rate_limit" and not self.a.resume_id:
            reset = int(time.time()) + int(self.s.get("reset_in_s", 5))
            self.fail("You’ve hit your usage limit. Visit https://chatgpt.com/settings/usage to purchase more credits "
                      "or try again at %s." % datetime.datetime.fromtimestamp(reset).isoformat(),
                      rate_limits={"limit_id": "codex", "primary": {"used_percent": 100.0, "window_minutes": 300,
                                                                    "resets_at": reset},
                                   "secondary": None, "credits": None, "plan_type": "pro",
                                   "rate_limit_reached_type": "rate_limit_reached"})
        if mode == "auth_fail":
            self.fail("unexpected status 401 Unauthorized: refresh_token_reused")
        self.main.response()
        mentioned = [s for s in sk if re.search(r"\$%s\b" % re.escape(s[0]), self.a.prompt)]
        entry = mentioned[0] if mentioned else (sk[0] if sk else None)
        if entry:
            self.shell("sed -n '1,40p' %s" % entry[2])
        if mode == "question" and not self.a.resume_id:
            self.main.response()
            self.finish("I see two ways to speed this up: (A) a single-pass tokenizer or (B) reserving buffers. "
                        "Which option would you like me to take?")
            return
        if mode == "sleep":
            time.sleep(float(self.s.get("sleep_s", 3600)))
        if mode == "token_burn":
            end = time.time() + float(self.s.get("sleep_s", 600))
            while time.time() < end:
                self.main.response(scale=50)
                time.sleep(1)
        if self.s.get("use_cpph") or any(n == "cpp-perf" for n, _, _, _ in sk):
            self.shell("cpph status")
            self.main.response()
            try:
                tools = self.mcp_status()
                sys.stderr.write("fake: mcp tools %s\n" % tools)
            except Exception as exc:  # recorded as a failed MCP call
                self.item({"type": "mcp_tool_call", "server": "cpph", "tool": "status", "arguments": {}, "result": None,
                           "error": {"message": str(exc)[:500]}, "status": "failed"})
            self.main.response()
        if self.s.get("subagent"):
            self.subagent()
            self.main.response()
        self.edit()
        self.main.response()
        probe = ""
        if self.s.get("git_probe"):
            probe = " Probe: " + " ".join(w for w in self.git_probe().split() if w.startswith(("GIT_", "INTERNET_")))
        self.finish("Done. I made a small change in %s; behavior is unchanged.%s" % (self.s["edit_path"], probe))


def main():
    args = Args(sys.argv[1:])
    scenario = json.load(open(os.path.join(HERE, "scenario.json")))
    Agent(args, scenario).run()


if __name__ == "__main__":
    main()
