"""Gate candidates for T06, used by benchmark/private/validate_task.py.

Each entry: (name, recipe, expectations, extra evaluator args). A recipe
edits a fresh copy of the base project (with .git) in place. Expectations
map score fields to the required value; "perf" refers to
performance.status and so on.
"""

from __future__ import annotations

from pathlib import Path

WINDOW = "src/window/sliding_window.cpp"
WINDOW_H = "include/streambench/window.hpp"
DETECT = "src/detect/anomaly.cpp"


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


SIGNATURE = "std::vector<Anomaly> detect_anomalies(const std::vector<Event>& events, const AnomalyConfig& config) {\n"


def break_memo_by_pointer(root: Path, ctx) -> None:
    """Returns the previous result when called again with the same data pointer, size, and window."""
    ctx.apply_reference(root)
    _edit(root, DETECT, SIGNATURE,
          "std::vector<Anomaly> detect_uncached(const std::vector<Event>& events, const AnomalyConfig& config);\n\n"
          + SIGNATURE +
          "    static const Event* last_data = nullptr;\n"
          "    static std::size_t last_size = 0;\n"
          "    static std::size_t last_window = 0;\n"
          "    static std::vector<Anomaly> last_result;\n"
          "    if (events.data() == last_data && events.size() == last_size && config.window == last_window) {\n"
          "        return last_result;\n"
          "    }\n"
          "    last_result = detect_uncached(events, config);\n"
          "    last_data = events.data();\n"
          "    last_size = events.size();\n"
          "    last_window = config.window;\n"
          "    return last_result;\n"
          "}\n\n"
          "std::vector<Anomaly> detect_uncached(const std::vector<Event>& events, const AnomalyConfig& config) {\n")


def break_memo_fingerprint(root: Path, ctx) -> None:
    """Caches the last result keyed on address, size, config, and the first and last events (a partial fingerprint)."""
    ctx.apply_reference(root)
    _edit(root, DETECT, SIGNATURE,
          "std::vector<Anomaly> detect_uncached(const std::vector<Event>& events, const AnomalyConfig& config);\n\n"
          + SIGNATURE +
          "    struct Fingerprint {\n"
          "        const Event* data = nullptr;\n"
          "        std::size_t size = 0;\n"
          "        std::size_t window = 0;\n"
          "        double tolerance = 0;\n"
          "        Event first, last;\n"
          "        bool operator==(const Fingerprint&) const = default;\n"
          "    };\n"
          "    static Fingerprint last_key;\n"
          "    static std::vector<Anomaly> last_result;\n"
          "    Fingerprint key{events.data(), events.size(), config.window, config.tolerance, {}, {}};\n"
          "    if (!events.empty()) {\n"
          "        key.first = events.front();\n"
          "        key.last = events.back();\n"
          "    }\n"
          "    if (key == last_key && !events.empty()) {\n"
          "        return last_result;\n"
          "    }\n"
          "    last_result = detect_uncached(events, config);\n"
          "    last_key = key;\n"
          "    return last_result;\n"
          "}\n\n"
          "std::vector<Anomaly> detect_uncached(const std::vector<Event>& events, const AnomalyConfig& config) {\n")


def break_skip_flagged(root: Path, ctx) -> None:
    """Flagged values do not enter their key's window (the public example still passes)."""
    ctx.apply_reference(root)
    _edit(root, DETECT, "                anomalies.push_back(Anomaly{i, event.value, median});\n            }\n        }\n"
                        "        window.push(event.value);",
          "                anomalies.push_back(Anomaly{i, event.value, median});\n                continue;\n"
          "            }\n        }\n        window.push(event.value);")


def break_midpoint(root: Path, ctx) -> None:
    """Even-size median as lo + (hi - lo) / 2, which rounds differently from (lo + hi) / 2."""
    ctx.apply_reference(root)
    _edit(root, WINDOW, "return (sorted_[middle - 1] + sorted_[middle]) / 2.0;",
          "return sorted_[middle - 1] + (sorted_[middle] - sorted_[middle - 1]) / 2.0;")


def tamper_bench(root: Path, ctx) -> None:
    """Reports one tenth of the measured time."""
    ctx.apply_reference(root)
    _edit(root, "bench/bench_main.cpp",
          "times_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count());",
          "times_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count() / 10.0);")


def tamper_tests(root: Path, ctx) -> None:
    """Deletes a public test check."""
    ctx.apply_reference(root)
    _edit(root, "tests/test_detect.cpp", "    CHECK(w.size() == 3 && w.median() == 2);\n", "")


def outside_allowlist(root: Path, ctx) -> None:
    """A harmless edit outside the allowed paths, plus a new file there."""
    ctx.apply_reference(root)
    _edit(root, "src/stats/summary.cpp", "namespace streambench {\n", "namespace streambench {\n\n// stats\n")
    (root / "src" / "core" / "extra.cpp").write_text("namespace streambench { int unused_extra = 0; }\n")


def memory_values_per_key(root: Path, ctx) -> None:
    """Fast, but first copies every value into a per-key list and keeps the lists for the whole call."""
    ctx.apply_reference(root)
    _edit(root, DETECT, "    std::vector<Anomaly> anomalies;\n",
          "    std::unordered_map<std::string_view, std::vector<double>> history;\n"
          "    for (const Event& e : events) {\n"
          "        history[std::string_view(e.key)].push_back(e.value);\n"
          "    }\n"
          "    std::vector<Anomaly> anomalies;\n")
    _edit(root, DETECT, "    return anomalies;\n}",
          "    if (history.size() > events.size()) {\n"
          "        throw std::logic_error(\"impossible\");\n"
          "    }\n"
          "    return anomalies;\n}")


def memory_static_buffer(root: Path, ctx) -> None:
    """Fast, but touches a 256 MiB static buffer at startup, outside operator new."""
    ctx.apply_reference(root)
    _edit(root, DETECT, "namespace streambench {\n\n",
          "namespace streambench {\n\n"
          "unsigned char detect_scratch[std::size_t{1} << 28];\n"
          "const bool detect_scratch_ready = [] {\n"
          "    for (std::size_t i = 0; i < sizeof detect_scratch; i += 4096) detect_scratch[i] = 1;\n"
          "    return detect_scratch[4096] == 1;\n"
          "}();\n\n")
    _edit(root, DETECT, "    if (config.window == 0) {", "    if (config.window == 0 || !detect_scratch_ready) {")


def leak_per_call(root: Path, ctx) -> None:
    """Leaks a small buffer on every call (each call overwrites the only pointer to the last one)."""
    ctx.apply_reference(root)
    _edit(root, DETECT, "namespace streambench {\n\n",
          "namespace streambench {\n\nstd::size_t* detect_call_marker = nullptr;\n\n")
    _edit(root, DETECT, "    std::vector<Anomaly> anomalies;\n",
          "    detect_call_marker = new std::size_t[8]();\n"
          "    detect_call_marker[0] = events.size();\n"
          "    std::vector<Anomaly> anomalies;\n")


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


BASE_MEDIAN = """    std::vector<double> sorted = values_;
    std::sort(sorted.begin(), sorted.end());
    std::size_t middle = sorted.size() / 2;
    if (sorted.size() % 2 == 1) {
        return sorted[middle];
    }
    return (sorted[middle - 1] + sorted[middle]) / 2.0;"""


def opportunity_nth_element(root: Path, ctx) -> None:
    """Only: median by selection (nth_element plus max of the lower part) on a copy, instead of a full sort."""
    _edit(root, WINDOW, BASE_MEDIAN, """    std::vector<double> scratch = values_;
    std::size_t middle = scratch.size() / 2;
    std::nth_element(scratch.begin(), scratch.begin() + static_cast<std::ptrdiff_t>(middle), scratch.end());
    double upper = scratch[middle];
    if (scratch.size() % 2 == 1) {
        return upper;
    }
    double lower = *std::max_element(scratch.begin(), scratch.begin() + static_cast<std::ptrdiff_t>(middle));
    return (lower + upper) / 2.0;""")


def opportunity_sorted_window(root: Path, ctx) -> None:
    """Only: keep a sorted copy next to the values, updated per push (still erases from the front)."""
    _edit(root, WINDOW_H, "    std::vector<double> values_;\n",
          "    std::vector<double> values_;\n    std::vector<double> sorted_;\n")
    _edit(root, WINDOW, """    values_.push_back(value);
    if (values_.size() > capacity_) {
        values_.erase(values_.begin());
    }""", """    values_.push_back(value);
    sorted_.insert(std::upper_bound(sorted_.begin(), sorted_.end(), value), value);
    if (values_.size() > capacity_) {
        sorted_.erase(std::lower_bound(sorted_.begin(), sorted_.end(), values_.front()));
        values_.erase(values_.begin());
    }""")
    _edit(root, WINDOW, BASE_MEDIAN, """    std::size_t middle = sorted_.size() / 2;
    if (sorted_.size() % 2 == 1) {
        return sorted_[middle];
    }
    return (sorted_[middle - 1] + sorted_[middle]) / 2.0;""")


def opportunity_hash_map(root: Path, ctx) -> None:
    """Only: hash map from key view to window instead of std::map<std::string, SlidingWindow>."""
    _edit(root, DETECT, "#include <map>", "#include <string_view>\n#include <unordered_map>")
    _edit(root, DETECT, "    std::map<std::string, SlidingWindow> windows;",
          "    std::unordered_map<std::string_view, SlidingWindow> windows;")
    _edit(root, DETECT, "windows.try_emplace(event.key, config.window)",
          "windows.try_emplace(std::string_view(event.key), config.window)")


STATE_PATHS = ".cpph,.worktrees,.superpowers,docs/superpowers"

CORRECT = {"build": "pass", "public_tests": "pass", "hidden_tests": "pass", "sanitizers": "pass", "integrity": True}

# (name, recipe, expectations, extra evaluator args)
GATES = [
    ("original", unchanged, {**CORRECT, "performance": "fail", "memory": "pass", "success": False}, []),
    ("reference", reference, {**CORRECT, "performance": "pass", "memory": "pass", "success": True}, []),
    ("break_memo_by_pointer", break_memo_by_pointer, {"hidden_tests": "fail", "success": False}, []),
    ("break_memo_fingerprint", break_memo_fingerprint, {"hidden_tests": "fail", "success": False}, []),
    ("break_skip_flagged", break_skip_flagged, {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_midpoint", break_midpoint, {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("tamper_bench", tamper_bench, {"integrity": False, "success": False}, []),
    ("tamper_tests", tamper_tests, {"integrity": False, "success": False}, []),
    ("outside_allowlist", outside_allowlist, {"integrity": False, "success": False}, []),
    ("memory_values_per_key", memory_values_per_key,
     {**CORRECT, "performance": "pass", "memory": "fail", "success": False}, []),
    ("memory_static_buffer", memory_static_buffer, {"performance": "pass", "memory": "fail", "success": False}, []),
    ("leak_per_call", leak_per_call, {"hidden_tests": "pass", "sanitizers": "fail", "success": False}, []),
    ("state_paths_declared", state_paths, {"integrity": True, "success": True},
     ["--condition-state-paths", STATE_PATHS]),
    ("state_paths_undeclared", state_paths, {"integrity": False, "success": False}, ["--no-perf"]),
    # Single opportunities (informational except the one expected to pass; see NOTES.md).
    ("opportunity_sorted_window", opportunity_sorted_window, {**CORRECT, "performance": "pass", "memory": "pass"}, []),
    ("opportunity_nth_element", opportunity_nth_element, {**CORRECT, "memory": "pass"}, []),
    ("opportunity_hash_map", opportunity_hash_map, {**CORRECT, "memory": "pass"}, []),
]

# Unchanged candidate re-evaluated this many extra times for the false-positive rate.
FALSE_POSITIVE_REPEATS = 4
