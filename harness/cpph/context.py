"""Repository context: CMake targets/tests, bounded read and search, symbol lookup.

Every result carries `provenance` (how it was obtained) and `incomplete`
(true when the result was bounded, heuristic, or partially failed).
Context runs in the active attempt's worktree if there is one, else the checkout.
"""

from __future__ import annotations

import json
import re
import shlex
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import commands, snapshot
from .errors import HarnessError
from .service import Harness, operation

MAX_FILE_BYTES = 2_000_000


def _where(h: Harness, state: dict) -> tuple[Path, str]:
    att_id = state["active_attempt"]
    if att_id:
        return h.worktree(state["attempts"][att_id]), att_id
    return h.root, "root"


def _confined(base: Path, rel: str, config: dict) -> Path:
    full = (base / rel).resolve()
    if not full.is_relative_to(base.resolve()):
        raise HarnessError("path_outside_workspace", f"{rel!r} is outside {base}")
    relp = full.relative_to(base.resolve()).as_posix()
    parts = relp.split("/")
    if any(snapshot._excluded("/".join(parts[: i + 1]), parts[i], config["snapshot_exclude"]) for i in range(len(parts))):
        raise HarnessError("path_excluded", f"{rel!r} is excluded from the snapshot (state, VCS, or build output)")
    return full


class Context:
    def __init__(self, harness: Harness):
        self.h = harness
        self.store = harness.store

    def _setup(self):
        state = self.h._state()
        config = self.h._config(state)
        base, label = _where(self.h, state)
        return state, config, base, label

    def _build_dir(self, label: str) -> Path:
        return self.store.dir / "context-build" / label

    def _configure(self, config: dict, base: Path, label: str) -> tuple[Path, commands.RunRecord]:
        bdir = self._build_dir(label)
        query = bdir / ".cmake" / "api" / "v1" / "query"
        query.mkdir(parents=True, exist_ok=True)
        for kind in ("codemodel-v2", "cache-v2", "toolchains-v1"):
            (query / kind).touch()
        rec = commands.run(["cmake", "-S", str(base), "-B", str(bdir), "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
                            *config.get("configure_args", [])], self.h.root, config["allowlist"], self.store.dir,
                           purpose=f"context:configure:{label}", timeout_s=config["default_timeout_s"])
        return bdir, rec

    @operation
    def targets(self) -> dict:
        state, config, base, label = self._setup()
        bdir, rec = self._configure(config, base, label)
        prov = {"source": "cmake file API (codemodel-v2) + ctest --show-only=json-v1", "workspace": str(base),
                "build_dir": str(bdir), "configure_run": rec.run_id, "configure_log": rec.log_path,
                "snapshot": snapshot.tree_hash(base, config["snapshot_exclude"])}
        if not rec.ok:
            return {"targets": [], "tests": [], "incomplete": True, "provenance": prov,
                    "error": "cmake configure failed", "output_tail": rec.output_tail}
        reply = bdir / ".cmake" / "api" / "v1" / "reply"
        index = json.loads(max(reply.glob("index-*.json")).read_text())
        objects = {o["kind"]: o for o in index["objects"]}
        cm = json.loads((reply / objects["codemodel"]["jsonFile"]).read_text())
        cfg = cm["configurations"][0]
        targets, truncated = [], False
        for t in cfg["targets"]:
            td = json.loads((reply / t["jsonFile"]).read_text())
            sources = [s["path"] for s in td.get("sources", []) if not s.get("isGenerated")]
            groups = []
            for g in td.get("compileGroups", []):
                groups.append({
                    "language": g.get("language"),
                    "flags": " ".join(f["fragment"] for f in g.get("compileCommandFragments", [])),
                    "defines": [d["define"] for d in g.get("defines", [])],
                    "includes": [i["path"] for i in g.get("includes", [])],
                    "std": g.get("languageStandard", {}).get("standard"),
                })
            truncated |= len(sources) > 100
            targets.append({"name": td["name"], "type": td["type"], "sources": sources[:100],
                            "dependencies": [d["id"].split("::")[0] for d in td.get("dependencies", [])],
                            "compile_groups": groups,
                            "link": " ".join(f["fragment"] for f in td.get("link", {}).get("commandFragments", []))})
        cache = json.loads((reply / objects["cache"]["jsonFile"]).read_text()) if "cache" in objects else {}
        cache_vars = {e["name"]: e["value"] for e in cache.get("entries", [])
                      if e["name"] in ("CMAKE_BUILD_TYPE", "CMAKE_CXX_COMPILER", "CMAKE_CXX_FLAGS",
                                       "CMAKE_CXX_FLAGS_RELEASE", "CMAKE_GENERATOR")}
        trec = commands.run(["ctest", "--test-dir", str(bdir), "--show-only=json-v1"], self.h.root,
                            config["allowlist"], self.store.dir, purpose=f"context:tests:{label}", timeout_s=120)
        tests, tests_ok = [], trec.ok
        if trec.ok:
            data = json.loads(Path(trec.log_path).read_text())
            tests = [{"name": t["name"], "command": t.get("command"),  # absent until the test binary exists
                      "labels": next((p["value"] for p in t.get("properties", []) if p["name"] == "LABELS"), [])}
                     for t in data.get("tests", [])]
        prov["tests_run"] = trec.run_id
        return {"build_type": cfg.get("name"), "cache": cache_vars, "targets": targets, "tests": tests,
                "incomplete": truncated or not tests_ok, "provenance": prov,
                "note": "options reflect the harness's own configure (configure_args in .cpph/config.json); "
                        "a check's build may use different flags"}

    @operation
    def read(self, path: str, start: int = 1, lines: int | None = None) -> dict:
        state, config, base, label = self._setup()
        full = _confined(base, path, config)
        if not full.is_file():
            raise HarnessError("not_found", f"{path!r} is not a file in {label}")
        limit = min(lines or config["max_read_lines"], config["max_read_lines"])
        text = full.read_text(errors="replace").splitlines()
        start = max(1, start)
        chunk = text[start - 1: start - 1 + limit]
        return {"path": path, "workspace": label, "start": start, "end": start - 1 + len(chunk),
                "total_lines": len(text), "content": "\n".join(f"{start + i:6}\t{l}" for i, l in enumerate(chunk)),
                "incomplete": start > 1 or start - 1 + len(chunk) < len(text),
                "provenance": {"source": "file read", "file": str(full)}}

    def _scan(self, base: Path, config: dict, regex: re.Pattern, glob: str | None, cap: int):
        matches, skipped, scanned = [], [], 0
        for rel, full in snapshot.iter_files(base, config["snapshot_exclude"]):
            if glob and not snapshot.path_matches(rel, [glob]):
                continue
            if full.is_symlink() or full.stat().st_size > MAX_FILE_BYTES:
                skipped.append(rel)
                continue
            data = full.read_bytes()
            if b"\0" in data[:8192]:
                continue
            scanned += 1
            for n, line in enumerate(data.decode(errors="replace").splitlines(), 1):
                if regex.search(line):
                    matches.append({"path": rel, "line": n, "text": line.strip()[:300]})
                    if len(matches) >= cap:
                        return matches, skipped, scanned, True
        return matches, skipped, scanned, False

    @operation
    def search(self, pattern: str, glob: str | None = None, max_results: int | None = None,
               ignore_case: bool = False) -> dict:
        state, config, base, label = self._setup()
        try:
            regex = re.compile(pattern, re.IGNORECASE if ignore_case else 0)
        except re.error as e:
            raise HarnessError("bad_pattern", str(e)) from None
        cap = min(max_results or config["max_search_results"], config["max_search_results"])
        matches, skipped, scanned, capped = self._scan(base, config, regex, glob, cap)
        return {"matches": matches, "workspace": label, "incomplete": capped or bool(skipped),
                "provenance": {"source": "python re scan of snapshot files (text files only)",
                               "files_scanned": scanned, "skipped_large_or_symlink": skipped, "capped_at": cap if capped else None}}

    # ------------------------------------------------------------- symbols
    def _tu_argv(self, entry: dict, name: str) -> list[str]:
        argv = entry.get("arguments") or shlex.split(entry["command"])
        out, skip = ["clang++"], False
        for a in argv[1:]:
            if skip:
                skip = False
                continue
            if a in ("-o", "-MF", "-MT", "-MQ"):
                skip = True
                continue
            if a in ("-c", "-MD", "-MMD"):
                continue
            out.append(a)
        return out + ["-fsyntax-only", "-Xclang", "-ast-dump=json", "-Xclang", f"-ast-dump-filter={name}"]

    @staticmethod
    def _decls(output: str, short: str):
        """Parse concatenated JSON AST dumps. clang elides unchanged file/line fields, so track them in order."""
        dec, i, last = json.JSONDecoder(), 0, {"file": None, "line": None}

        def walk(node, top):
            loc_found = None
            if isinstance(node, dict):
                for k, v in node.items():
                    if k in ("loc", "begin", "end") and isinstance(v, dict) and ("offset" in v or "spellingLoc" in v):
                        v = v.get("spellingLoc", v)
                        last["file"] = v.get("file", last["file"])
                        last["line"] = v.get("line", last["line"])
                        if k == "loc" and top and loc_found is None:
                            loc_found = (last["file"], last["line"], v.get("col"))
                    if isinstance(v, (dict, list)):
                        walk(v, False)
            elif isinstance(node, list):
                for x in node:
                    walk(x, False)
            return loc_found

        while True:
            while i < len(output) and output[i] != "{":
                i += 1
            if i >= len(output):
                return
            try:
                node, i = dec.raw_decode(output, i)
            except json.JSONDecodeError:
                return
            loc = walk(node, True)
            if node.get("name") == short and loc and loc[0]:
                is_def = bool(node.get("completeDefinition")) or any(
                    c.get("kind") == "CompoundStmt" for c in node.get("inner", []) if isinstance(c, dict))
                yield {"kind": node.get("kind"), "file": loc[0], "line": loc[1], "col": loc[2],
                       "type": node.get("type", {}).get("qualType"), "definition": is_def}

    @operation
    def symbol(self, name: str, max_refs: int = 100) -> dict:
        state, config, base, label = self._setup()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(::[A-Za-z_~][A-Za-z0-9_]*)*", name):
            raise HarnessError("bad_argument", "symbol must be an identifier, optionally qualified (ns::name)")
        short = name.split("::")[-1]
        base_r = base.resolve()
        defs, notes, incomplete = {}, [], False
        ccdb = self._build_dir(label) / "compile_commands.json"
        ccdb.unlink(missing_ok=True)  # always reconfigure so new or removed sources are reflected
        try:
            _, rec = self._configure(config, base, label)
            if not rec.ok:
                notes.append(f"cmake configure failed (run {rec.run_id}); no compile database")
        except HarnessError as e:
            notes.append(f"cmake configure not run: {e.message}")
        entries = json.loads(ccdb.read_text()) if ccdb.exists() else []
        entries = [e for e in entries if Path(e["directory"], e["file"]).resolve().is_relative_to(base_r)]
        if len(entries) > config["max_symbol_tus"]:
            notes.append(f"only the first {config['max_symbol_tus']} of {len(entries)} translation units examined")
            entries, incomplete = entries[: config["max_symbol_tus"]], True

        def one(entry):
            argv = self._tu_argv(entry, name)
            try:
                rec = commands.run(argv, Path(entry["directory"]), config["allowlist"],
                                   self.store.dir, purpose=f"context:symbol:{name}", timeout_s=120, tail_lines=0)
            except HarnessError as e:
                rec = commands.RunRecord(run_id=f"not-run: {e.message}", argv=argv, executable="", cwd=entry["directory"],
                                         purpose="context:symbol", started_at="", ended_at="", duration_s=0,
                                         exit_code=None, timed_out=False, log_path="", output_tail="")
                return entry, rec, []
            text = Path(rec.log_path).read_text(errors="replace")
            return entry, rec, list(self._decls(text, short))

        failed, tus = [], []
        with ThreadPoolExecutor(max_workers=8) as pool:
            for entry, rec, found in pool.map(one, entries):
                tus.append({"file": entry["file"], "argv": rec.argv, "run_id": rec.run_id, "exit_code": rec.exit_code,
                            "flags_source": f"compile_commands.json ({ccdb})"})
                if not rec.ok:
                    failed.append(entry["file"])
                for d in found:
                    p = Path(d["file"])
                    p = (p if p.is_absolute() else Path(entry["directory"]) / p).resolve()
                    if not p.is_relative_to(base_r):
                        continue  # system and third-party headers
                    rel = p.relative_to(base_r).as_posix()
                    defs[(rel, d["line"], d["kind"])] = {**d, "file": rel}
        if failed:
            incomplete = True
            notes.append(f"clang failed on {len(failed)} translation unit(s): {failed}; their declarations are missing")
        method = "clang -ast-dump-filter over compile_commands.json"
        if not entries:
            incomplete = True
            method = "regex heuristic (no compile database)"
            n = re.escape(short)
            # type/keyword declarations, or "<type tokens> [Qual::]name(" at line start (not a return/call)
            pat = re.compile(rf"\b(class|struct|union|enum(\s+class)?|namespace|using)\s+{n}\b"
                             rf"|^\s*(?!return\b)(?:[\w:<>*&,]+\s+)+[*&]*(?:\w+::)*{n}\s*\(")
            found, _, _, _ = self._scan(base, config, pat, None, 50)
            defs = {(m["path"], m["line"], "?"): {"file": m["path"], "line": m["line"], "kind": "heuristic",
                                                  "text": m["text"]} for m in found}
        refs, skipped, scanned, capped = self._scan(base, config, re.compile(rf"\b{re.escape(short)}\b"), None,
                                                    max_refs)
        return {
            "symbol": name, "workspace": label,
            "declarations": sorted(defs.values(), key=lambda d: (d["file"], d["line"] or 0)),
            "references": refs,
            "incomplete": True,  # references are always textual
            "provenance": {
                "declarations": {"method": method, "incomplete": incomplete, "notes": notes,
                                 "translation_units": tus},
                "references": {"method": "word-boundary text match on the unqualified name; includes comments, "
                                         "strings, and unrelated same-named entities; misses macro-built names",
                               "files_scanned": scanned, "capped": capped},
            },
        }
