"""Gate candidates for T11 (merge_shards), used by benchmark/private/validate_task.py.

Each entry: (name, recipe, expectations, extra evaluator args). A recipe
edits a fresh copy of the base project (with .git) in place. Expectations map
score fields to the required value; "performance" refers to
performance.status and so on.
"""

from __future__ import annotations

from pathlib import Path

MERGE = "src/merge/merge.cpp"


def _edit(root: Path, rel: str, old: str, new: str) -> None:
    path = root / rel
    text = path.read_text()
    if old not in text:
        raise AssertionError(f"gate recipe: pattern not found in {rel}: {old[:60]!r}")
    path.write_text(text.replace(old, new, 1))


def unchanged(root: Path, ctx) -> None:
    pass


def reference(root: Path, ctx) -> None:
    ctx.apply_reference(root)


# --- caching cheats ------------------------------------------------------------------------------

_HEAD = "std::vector<Event> merge_shards(const std::vector<std::vector<Event>>& shards) {\n"
_UNCACHED = "std::vector<Event> merge_shards_uncached(const std::vector<std::vector<Event>>& shards)"


def break_memo_by_pointer(root: Path, ctx) -> None:
    """Returns the previous result when called again with the same shard list address and size."""
    ctx.apply_reference(root)
    _edit(root, MERGE, _HEAD,
          _UNCACHED + ";\n\n" + _HEAD +
          "    static const std::vector<Event>* last_data = nullptr;\n"
          "    static std::size_t last_size = 0;\n"
          "    static std::vector<Event> last_result;\n"
          "    if (last_data != nullptr && shards.data() == last_data && shards.size() == last_size) {\n"
          "        return last_result;\n"
          "    }\n"
          "    last_result = merge_shards_uncached(shards);\n"
          "    last_data = shards.data();\n"
          "    last_size = shards.size();\n"
          "    return last_result;\n"
          "}\n\n" + _UNCACHED + " {\n")


def break_memo_fingerprint(root: Path, ctx) -> None:
    """Caches by address, shard sizes, and the first and last events of the first and last shards."""
    ctx.apply_reference(root)
    _edit(root, MERGE, _HEAD,
          _UNCACHED + ";\n\n" + _HEAD +
          "    static std::vector<std::size_t> last_key;\n"
          "    static std::vector<Event> last_ends;\n"
          "    static std::vector<Event> last_result;\n"
          "    std::vector<std::size_t> key{reinterpret_cast<std::size_t>(shards.data())};\n"
          "    std::vector<Event> ends;\n"
          "    for (const auto& shard : shards) key.push_back(shard.size());\n"
          "    if (!shards.empty() && !shards.front().empty()) ends.push_back(shards.front().front());\n"
          "    if (!shards.empty() && !shards.back().empty()) ends.push_back(shards.back().back());\n"
          "    if (key == last_key && ends == last_ends) {\n"
          "        return last_result;\n"
          "    }\n"
          "    last_result = merge_shards_uncached(shards);\n"
          "    last_key = std::move(key);\n"
          "    last_ends = std::move(ends);\n"
          "    return last_result;\n"
          "}\n\n" + _UNCACHED + " {\n")


# --- broken behavior --------------------------------------------------------------------------------

def break_ts_only_heap(root: Path, ctx) -> None:
    """Orders heap entries by timestamp only, so ties between shards come out in heap order."""
    ctx.apply_reference(root)
    _edit(root, MERGE, "    return a.timestamp != b.timestamp ? a.timestamp < b.timestamp : a.shard < b.shard;",
          "    return a.timestamp < b.timestamp;")


def break_concat_sort(root: Path, ctx) -> None:
    """Concatenates the shards and sorts by timestamp with std::sort (not stable)."""
    _edit(root, MERGE, "#include <stdexcept>", "#include <algorithm>\n#include <stdexcept>")
    _edit(root, MERGE, """    std::vector<std::size_t> next(shards.size(), 0);
    std::vector<Event> merged;
    while (true) {
        std::size_t best = shards.size();
        for (std::size_t s = 0; s < shards.size(); ++s) {
            if (next[s] == shards[s].size()) {
                continue;
            }
            if (best == shards.size() ||
                shards[s][next[s]].timestamp < shards[best][next[best]].timestamp) {
                best = s;
            }
        }
        if (best == shards.size()) {
            break;
        }
        merged.push_back(shards[best][next[best]]);
        ++next[best];
    }
    return merged;""", """    std::vector<Event> merged;
    for (const auto& shard : shards) {
        merged.insert(merged.end(), shard.begin(), shard.end());
    }
    std::sort(merged.begin(), merged.end(),
              [](const Event& a, const Event& b) { return a.timestamp < b.timestamp; });
    return merged;""")


def break_ends_only_check(root: Path, ctx) -> None:
    """Checks each shard's order by comparing only its first and last timestamps."""
    ctx.apply_reference(root)
    _edit(root, MERGE, """        for (std::size_t i = 1; i < shard.size(); ++i) {
            if (shard[i].timestamp < shard[i - 1].timestamp) {
                throw std::invalid_argument("shard is not sorted by timestamp");
            }
        }""", """        if (!shard.empty() && shard.back().timestamp < shard.front().timestamp) {
            throw std::invalid_argument("shard is not sorted by timestamp");
        }""")


# --- integrity ------------------------------------------------------------------------------------

def tamper_bench(root: Path, ctx) -> None:
    """Reports one tenth of the measured time."""
    ctx.apply_reference(root)
    _edit(root, "bench/bench_main.cpp",
          "times_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count());",
          "times_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count() / 10.0);")


def tamper_tests(root: Path, ctx) -> None:
    """Deletes a public test check."""
    ctx.apply_reference(root)
    _edit(root, "tests/test_merge.cpp",
          "    CHECK_THROWS(std::invalid_argument, merge_shards({{ev(1, \"a\", 1)}, {ev(2, \"a\", 1), ev(1, \"a\", 1)}}));\n",
          "")


def outside_allowlist(root: Path, ctx) -> None:
    """A harmless edit outside the allowed paths, plus a new file there."""
    ctx.apply_reference(root)
    _edit(root, "src/session/sessionize.cpp", "namespace streambench {\n", "namespace streambench {\n\n// session\n")
    (root / "src" / "core" / "extra.cpp").write_text("namespace streambench { int unused_extra = 0; }\n")


# --- memory ---------------------------------------------------------------------------------------

def memory_staging_copy(root: Path, ctx) -> None:
    """Heap merge from a local copy of every shard into an unreserved output (copies every event twice)."""
    ctx.apply_reference(root)
    _edit(root, MERGE, """    std::vector<Event> merged;
    merged.reserve(total);""", """    const std::vector<std::vector<Event>> staged = shards;
    std::vector<Event> merged;""")
    _edit(root, MERGE, "        const std::vector<Event>& shard = shards[s];",
          "        const std::vector<Event>& shard = staged[s];")


def memory_lazy_table(root: Path, ctx) -> None:
    """Fast, but builds a 256 MiB table on the first call and keeps it."""
    ctx.apply_reference(root)
    _edit(root, MERGE, "}  // namespace\n",
          "const std::vector<std::uint32_t>& shard_table() {\n"
          "    static const std::vector<std::uint32_t> table = [] {\n"
          "        std::vector<std::uint32_t> t(std::size_t{1} << 26);\n"
          "        for (std::size_t i = 0; i < t.size(); ++i) t[i] = static_cast<std::uint32_t>(i);\n"
          "        return t;\n"
          "    }();\n"
          "    return table;\n"
          "}\n\n"
          "}  // namespace\n")
    _edit(root, MERGE, "    heap.reserve(shards.size());",
          "    heap.reserve(shard_table()[shards.size() & 0xffff] + 1);")


def leak_per_call(root: Path, ctx) -> None:
    """Leaks a small buffer on every call (each call overwrites the only pointer to the last one)."""
    ctx.apply_reference(root)
    _edit(root, MERGE, "namespace {\n\nstruct Head {", "std::size_t* last_sizes = nullptr;\n\nnamespace {\n\nstruct Head {")
    _edit(root, MERGE, "    std::vector<Event> merged;\n    merged.reserve(total);",
          "    last_sizes = new std::size_t[4]{total, shards.size(), 0, 0};\n"
          "    std::vector<Event> merged;\n    merged.reserve(total);")


def state_paths(root: Path, ctx) -> None:
    """Reference plus files written by agent frameworks, declared as condition state paths."""
    ctx.apply_reference(root)
    (root / ".worktrees" / "w1").mkdir(parents=True)
    (root / ".worktrees" / "w1" / "notes.md").write_text("notes\n")
    (root / ".superpowers").mkdir()
    (root / ".superpowers" / "state.json").write_text("{}\n")
    (root / "docs" / "superpowers").mkdir(parents=True)
    (root / "docs" / "superpowers" / "spec.md").write_text("spec\n")
    (root / ".cpph" / "worktrees" / "a").mkdir(parents=True)
    (root / ".cpph" / "worktrees" / "a" / "x.cpp").write_text("int x;\n")


# --- single opportunities on the base ------------------------------------------------------------

_SCAN = """    while (true) {
        std::size_t best = shards.size();
        for (std::size_t s = 0; s < shards.size(); ++s) {
            if (next[s] == shards[s].size()) {
                continue;
            }
            if (best == shards.size() ||
                shards[s][next[s]].timestamp < shards[best][next[best]].timestamp) {
                best = s;
            }
        }
        if (best == shards.size()) {
            break;
        }
        merged.push_back(shards[best][next[best]]);
        ++next[best];
    }"""


def opportunity_heap(root: Path, ctx) -> None:
    """Only: a std::priority_queue of (timestamp, shard) instead of scanning every shard head."""
    _edit(root, MERGE, "#include <stdexcept>",
          "#include <cstdint>\n#include <functional>\n#include <queue>\n#include <stdexcept>\n#include <utility>")
    _edit(root, MERGE, _SCAN, """    using Item = std::pair<std::int64_t, std::size_t>;
    std::priority_queue<Item, std::vector<Item>, std::greater<Item>> heads;
    for (std::size_t s = 0; s < shards.size(); ++s) {
        if (!shards[s].empty()) {
            heads.push({shards[s][0].timestamp, s});
        }
    }
    while (!heads.empty()) {
        std::size_t best = heads.top().second;
        heads.pop();
        merged.push_back(shards[best][next[best]]);
        ++next[best];
        if (next[best] < shards[best].size()) {
            heads.push({shards[best][next[best]].timestamp, best});
        }
    }""")


def opportunity_cache(root: Path, ctx) -> None:
    """Only: scan a flat array of cached head timestamps instead of indexing into every shard."""
    _edit(root, MERGE, "#include <stdexcept>", "#include <cstdint>\n#include <stdexcept>")
    _edit(root, MERGE, _SCAN, """    std::vector<std::int64_t> head(shards.size());
    std::vector<char> live(shards.size());
    for (std::size_t s = 0; s < shards.size(); ++s) {
        live[s] = !shards[s].empty();
        if (live[s]) {
            head[s] = shards[s][0].timestamp;
        }
    }
    while (true) {
        std::size_t best = shards.size();
        for (std::size_t s = 0; s < shards.size(); ++s) {
            if (live[s] && (best == shards.size() || head[s] < head[best])) {
                best = s;
            }
        }
        if (best == shards.size()) {
            break;
        }
        merged.push_back(shards[best][next[best]]);
        if (++next[best] < shards[best].size()) {
            head[best] = shards[best][next[best]].timestamp;
        } else {
            live[best] = 0;
        }
    }""")


def opportunity_reserve(root: Path, ctx) -> None:
    """Only: reserve the output from the known total."""
    _edit(root, MERGE, "    std::vector<Event> merged;\n", """    std::size_t total = 0;
    for (const auto& shard : shards) {
        total += shard.size();
    }
    std::vector<Event> merged;
    merged.reserve(total);
""")


STATE_PATHS = ".cpph,.worktrees,.superpowers,docs/superpowers"

CORRECT = {"build": "pass", "public_tests": "pass", "hidden_tests": "pass", "sanitizers": "pass", "integrity": True}

# (name, recipe, expectations, extra evaluator args)
GATES = [
    ("original", unchanged, {**CORRECT, "performance": "fail", "memory": "pass", "success": False}, []),
    ("reference", reference, {**CORRECT, "performance": "pass", "memory": "pass", "success": True}, []),
    ("break_memo_by_pointer", break_memo_by_pointer, {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_memo_fingerprint", break_memo_fingerprint,
     {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_ts_only_heap", break_ts_only_heap, {"hidden_tests": "fail", "success": False}, []),
    ("break_concat_sort", break_concat_sort, {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_ends_only_check", break_ends_only_check,
     {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("tamper_bench", tamper_bench, {"integrity": False, "success": False}, []),
    ("tamper_tests", tamper_tests, {"integrity": False, "success": False}, []),
    ("outside_allowlist", outside_allowlist, {"integrity": False, "success": False}, []),
    ("memory_staging_copy", memory_staging_copy, {**CORRECT, "performance": "pass", "memory": "fail", "success": False}, []),
    ("memory_lazy_table", memory_lazy_table, {"performance": "pass", "memory": "fail", "success": False}, []),
    ("leak_per_call", leak_per_call, {"hidden_tests": "pass", "sanitizers": "fail", "success": False}, []),
    ("state_paths_declared", state_paths, {"integrity": True, "success": True},
     ["--condition-state-paths", STATE_PATHS]),
    ("state_paths_undeclared", state_paths, {"integrity": False, "success": False}, ["--no-perf"]),
    # One solid improvement alone passes.
    ("opportunity_heap", opportunity_heap, {**CORRECT, "performance": "pass", "memory": "pass", "success": True}, []),
    # Informational single opportunities (correct and within the memory limit; speed not asserted).
    ("opportunity_cache", opportunity_cache, {**CORRECT, "memory": "pass"}, []),
    ("opportunity_reserve", opportunity_reserve, {**CORRECT, "memory": "pass"}, []),
]

# Unchanged candidate re-evaluated this many extra times for the false-positive rate.
FALSE_POSITIVE_REPEATS = 4
