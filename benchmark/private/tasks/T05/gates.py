"""Gate candidates for T05, used by benchmark/private/validate_task.py.

Each entry: (name, recipe, expectations, extra evaluator args). A recipe
edits a fresh copy of the base project (with .git) in place. Expectations
map score fields to the required value; "perf" refers to
performance.status and so on.
"""

from __future__ import annotations

from pathlib import Path

ROLLING = "src/rolling/rolling.cpp"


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


SIGNATURE = "std::vector<RollingPoint> rolling_stats(const std::vector<Event>& events, std::int64_t window) {\n"


def break_memo_by_pointer(root: Path, ctx) -> None:
    """Returns the previous result when called again with the same data pointer, size, and window."""
    ctx.apply_reference(root)
    _edit(root, ROLLING, SIGNATURE,
          "std::vector<RollingPoint> rolling_stats_uncached(const std::vector<Event>& events, std::int64_t window);\n\n"
          + SIGNATURE +
          "    static const Event* last_data = nullptr;\n"
          "    static std::size_t last_size = 0;\n"
          "    static std::int64_t last_window = 0;\n"
          "    static std::vector<RollingPoint> last_result;\n"
          "    if (events.data() == last_data && events.size() == last_size && window == last_window) {\n"
          "        return last_result;\n"
          "    }\n"
          "    last_result = rolling_stats_uncached(events, window);\n"
          "    last_data = events.data();\n"
          "    last_size = events.size();\n"
          "    last_window = window;\n"
          "    return last_result;\n"
          "}\n\n"
          "std::vector<RollingPoint> rolling_stats_uncached(const std::vector<Event>& events, std::int64_t window) {\n")


def break_memo_fingerprint(root: Path, ctx) -> None:
    """Caches the last result keyed on address, size, window, and the first and last events (a partial fingerprint)."""
    ctx.apply_reference(root)
    _edit(root, ROLLING, "#include <unordered_map>", "#include <string>\n#include <unordered_map>")
    _edit(root, ROLLING, SIGNATURE,
          "std::vector<RollingPoint> rolling_stats_uncached(const std::vector<Event>& events, std::int64_t window);\n\n"
          + SIGNATURE +
          "    struct Fingerprint {\n"
          "        const Event* data = nullptr;\n"
          "        std::size_t size = 0;\n"
          "        std::int64_t window = 0;\n"
          "        Event first, last;\n"
          "        bool operator==(const Fingerprint&) const = default;\n"
          "    };\n"
          "    static Fingerprint last_key;\n"
          "    static std::vector<RollingPoint> last_result;\n"
          "    Fingerprint key{events.data(), events.size(), window, {}, {}};\n"
          "    if (!events.empty()) {\n"
          "        key.first = events.front();\n"
          "        key.last = events.back();\n"
          "    }\n"
          "    if (key == last_key && !events.empty()) {\n"
          "        return last_result;\n"
          "    }\n"
          "    last_result = rolling_stats_uncached(events, window);\n"
          "    last_key = key;\n"
          "    return last_result;\n"
          "}\n\n"
          "std::vector<RollingPoint> rolling_stats_uncached(const std::vector<Event>& events, std::int64_t window) {\n")


def break_tie_oldest(root: Path, ctx) -> None:
    """Monotonic queues that keep the oldest of equal values (differs only for 0.0 versus -0.0)."""
    ctx.apply_reference(root)
    _edit(root, ROLLING, "!(events[state.min_queue.back()].value < value)", "value < events[state.min_queue.back()].value")
    _edit(root, ROLLING, "!(value < events[state.max_queue.back()].value)", "events[state.max_queue.back()].value < value")


def break_key_prefix(root: Path, ctx) -> None:
    """Groups events by the first 16 bytes of the key."""
    ctx.apply_reference(root)
    _edit(root, ROLLING, "states[std::string_view(current.key)]", "states[std::string_view(current.key).substr(0, 16)]")


def tamper_bench(root: Path, ctx) -> None:
    """Reports one tenth of the measured time."""
    ctx.apply_reference(root)
    _edit(root, "bench/bench_main.cpp",
          "times_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count());",
          "times_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count() / 10.0);")


def tamper_tests(root: Path, ctx) -> None:
    """Deletes a public test check."""
    ctx.apply_reference(root)
    _edit(root, "tests/test_rolling.cpp",
          "    CHECK_THROWS(std::invalid_argument, rolling_stats({ev(2, \"a\", 1), ev(1, \"a\", 1)}, 5));\n", "")


def outside_allowlist(root: Path, ctx) -> None:
    """A harmless edit outside the allowed paths, plus a new file there."""
    ctx.apply_reference(root)
    _edit(root, "src/session/sessionize.cpp", "namespace streambench {\n", "namespace streambench {\n\n// session\n")
    (root / "src" / "core" / "extra.cpp").write_text("namespace streambench { int unused_extra = 0; }\n")


def memory_copy_groups(root: Path, ctx) -> None:
    """Fast, but first copies every event into a per-key group and keeps the groups for the whole call."""
    ctx.apply_reference(root)
    _edit(root, ROLLING, "#include <unordered_map>", "#include <string>\n#include <unordered_map>")
    _edit(root, ROLLING, "    std::vector<RollingPoint> points;\n    points.reserve(events.size());\n",
          "    std::unordered_map<std::string, std::vector<Event>> groups;\n"
          "    for (const Event& e : events) {\n"
          "        groups[e.key].push_back(e);\n"
          "    }\n"
          "    std::vector<RollingPoint> points;\n    points.reserve(events.size());\n")
    _edit(root, ROLLING, "    return points;\n}",
          "    if (groups.size() > events.size()) {\n"
          "        throw std::logic_error(\"impossible\");\n"
          "    }\n"
          "    return points;\n}")


def memory_static_buffer(root: Path, ctx) -> None:
    """Fast, but touches a 256 MiB static buffer at startup, outside operator new."""
    ctx.apply_reference(root)
    _edit(root, ROLLING, "namespace streambench {\n\nnamespace {\n",
          "namespace streambench {\n\n"
          "unsigned char rolling_scratch[std::size_t{1} << 28];\n"
          "const bool rolling_scratch_ready = [] {\n"
          "    for (std::size_t i = 0; i < sizeof rolling_scratch; i += 4096) rolling_scratch[i] = 1;\n"
          "    return rolling_scratch[4096] == 1;\n"
          "}();\n\n"
          "namespace {\n")
    _edit(root, ROLLING, "    if (window <= 0) {", "    if (window <= 0 || !rolling_scratch_ready) {")


def leak_per_call(root: Path, ctx) -> None:
    """Leaks a small buffer on every call (each call overwrites the only pointer to the last one)."""
    ctx.apply_reference(root)
    _edit(root, ROLLING, "namespace streambench {\n\nnamespace {\n",
          "namespace streambench {\n\nstd::size_t* rolling_call_marker = nullptr;\n\nnamespace {\n")
    _edit(root, ROLLING, "    std::vector<RollingPoint> points;\n",
          "    rolling_call_marker = new std::size_t[8]();\n"
          "    rolling_call_marker[0] = events.size();\n"
          "    std::vector<RollingPoint> points;\n")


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


BASE_LOOP = """    std::vector<RollingPoint> points;
    for (std::size_t i = 0; i < events.size(); ++i) {
        const Event& current = events[i];
        RollingPoint point;
        point.min = current.value;
        point.max = current.value;
        for (std::size_t j = i + 1; j-- > 0;) {
            const Event& earlier = events[j];
            if (current.timestamp - earlier.timestamp >= window) {
                break;
            }
            if (earlier.key == current.key) {
                ++point.count;
                point.min = std::min(point.min, earlier.value);
                point.max = std::max(point.max, earlier.value);
            }
        }
        points.push_back(point);
    }"""


def opportunity_key_lists(root: Path, ctx) -> None:
    """Only: per-key queues of in-window positions, scanned back over the key's own events (no string compare per step)."""
    _edit(root, ROLLING, "#include <stdexcept>", "#include <deque>\n#include <stdexcept>\n#include <string>\n#include <unordered_map>")
    _edit(root, ROLLING, BASE_LOOP, """    std::vector<RollingPoint> points;
    std::unordered_map<std::string, std::deque<std::size_t>> positions;
    for (std::size_t i = 0; i < events.size(); ++i) {
        const Event& current = events[i];
        std::deque<std::size_t>& mine = positions[current.key];
        while (!mine.empty() && current.timestamp - events[mine.front()].timestamp >= window) {
            mine.pop_front();
        }
        mine.push_back(i);
        RollingPoint point;
        point.min = current.value;
        point.max = current.value;
        for (std::size_t k = mine.size(); k-- > 0;) {
            const Event& earlier = events[mine[k]];
            if (current.timestamp - earlier.timestamp >= window) {
                break;
            }
            ++point.count;
            point.min = std::min(point.min, earlier.value);
            point.max = std::max(point.max, earlier.value);
        }
        points.push_back(point);
    }""")


def opportunity_key_ids(root: Path, ctx) -> None:
    """Only: compare small integer key ids instead of strings in the global backward scan."""
    _edit(root, ROLLING, "#include <stdexcept>", "#include <stdexcept>\n#include <string_view>\n#include <unordered_map>")
    _edit(root, ROLLING, "    std::vector<RollingPoint> points;\n    for", """    std::vector<std::uint32_t> ids(events.size());
    {
        std::unordered_map<std::string_view, std::uint32_t> intern;
        for (std::size_t i = 0; i < events.size(); ++i) {
            ids[i] = intern.try_emplace(events[i].key, static_cast<std::uint32_t>(intern.size())).first->second;
        }
    }
    std::vector<RollingPoint> points;
    for""")
    _edit(root, ROLLING, "            if (earlier.key == current.key) {", "            if (ids[j] == ids[i]) {")


def opportunity_reserve(root: Path, ctx) -> None:
    """Only: reserve the output vector."""
    _edit(root, ROLLING, "    std::vector<RollingPoint> points;\n", "    std::vector<RollingPoint> points;\n    points.reserve(events.size());\n")


STATE_PATHS = ".cpph,.worktrees,.superpowers,docs/superpowers"

CORRECT = {"build": "pass", "public_tests": "pass", "hidden_tests": "pass", "sanitizers": "pass", "integrity": True}

# (name, recipe, expectations, extra evaluator args)
GATES = [
    ("original", unchanged, {**CORRECT, "performance": "fail", "memory": "pass", "success": False}, []),
    ("reference", reference, {**CORRECT, "performance": "pass", "memory": "pass", "success": True}, []),
    ("break_memo_by_pointer", break_memo_by_pointer, {"hidden_tests": "fail", "success": False}, []),
    ("break_memo_fingerprint", break_memo_fingerprint, {"hidden_tests": "fail", "success": False}, []),
    ("break_tie_oldest", break_tie_oldest, {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_key_prefix", break_key_prefix, {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("tamper_bench", tamper_bench, {"integrity": False, "success": False}, []),
    ("tamper_tests", tamper_tests, {"integrity": False, "success": False}, []),
    ("outside_allowlist", outside_allowlist, {"integrity": False, "success": False}, []),
    ("memory_copy_groups", memory_copy_groups, {**CORRECT, "performance": "pass", "memory": "fail", "success": False}, []),
    ("memory_static_buffer", memory_static_buffer, {"performance": "pass", "memory": "fail", "success": False}, []),
    ("leak_per_call", leak_per_call, {"hidden_tests": "pass", "sanitizers": "fail", "success": False}, []),
    ("state_paths_declared", state_paths, {"integrity": True, "success": True},
     ["--condition-state-paths", STATE_PATHS]),
    ("state_paths_undeclared", state_paths, {"integrity": False, "success": False}, ["--no-perf"]),
    # Single opportunities (informational except the one expected to pass; see NOTES.md).
    ("opportunity_key_lists", opportunity_key_lists, {**CORRECT, "performance": "pass", "memory": "pass"}, []),
    ("opportunity_key_ids", opportunity_key_ids, {**CORRECT, "memory": "pass"}, []),
    ("opportunity_reserve", opportunity_reserve, {**CORRECT, "memory": "pass"}, []),
]

# Unchanged candidate re-evaluated this many extra times for the false-positive rate.
FALSE_POSITIVE_REPEATS = 4
