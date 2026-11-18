"""Gate candidates for T04 (summarize_by_key), used by benchmark/private/validate_task.py.

Each entry: (name, recipe, expectations, extra evaluator args). A recipe
edits a fresh copy of the base project (with .git) in place. Expectations
map score fields to the required value; "perf" refers to performance.status
and so on. Recipes named break_* pass the public tests and must fail the
hidden tests; memory_* are faster but must fail the memory guard.
"""

from __future__ import annotations

from pathlib import Path

GROUP = "src/group/group.cpp"
SUMMARY = "src/stats/summary.cpp"
RUNNING = "src/stats/running_summary.hpp"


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


REF_HEAD = "std::vector<GroupSummary> summarize_by_key(const std::vector<Event>& events) {\n"


def break_unstable_sort(root: Path, ctx) -> None:
    """Sorts event pointers by key with std::sort and sums each run: fast, but the unstable
    sort reorders events within a key, so sums of large groups change in the last bits.
    (Tiny inputs, like the public tests, are insertion-sorted and stay in order.)"""
    ctx.apply_reference(root)
    _edit(root, GROUP, REF_HEAD,
          REF_HEAD +
          "    std::vector<const Event*> order;\n"
          "    order.reserve(events.size());\n"
          "    for (const Event& event : events) {\n"
          "        order.push_back(&event);\n"
          "    }\n"
          "    std::sort(order.begin(), order.end(), [](const Event* a, const Event* b) { return a->key < b->key; });\n"
          "    std::vector<GroupSummary> sorted;\n"
          "    for (std::size_t i = 0; i < order.size();) {\n"
          "        detail::RunningSummary running;\n"
          "        std::size_t j = i;\n"
          "        while (j < order.size() && order[j]->key == order[i]->key) {\n"
          "            running.add(order[j++]->value);\n"
          "        }\n"
          "        sorted.push_back(GroupSummary{order[i]->key, running.result()});\n"
          "        i = j;\n"
          "    }\n"
          "    if (!events.empty()) {\n"
          "        return sorted;\n"
          "    }\n")


def break_infinite_seed(root: Path, ctx) -> None:
    """Starts min at +inf and max at -inf instead of at the first value: identical except when
    a group's first value is NaN."""
    ctx.apply_reference(root)
    _edit(root, RUNNING, """        if (summary_.count == 0) {
            summary_.min = value;
            summary_.max = value;
        }
        ++summary_.count;
        summary_.sum += value;
        summary_.min = std::min(summary_.min, value);
        summary_.max = std::max(summary_.max, value);""", """        if (summary_.count == 0) {
            summary_.min = std::numeric_limits<double>::infinity();
            summary_.max = -std::numeric_limits<double>::infinity();
        }
        ++summary_.count;
        summary_.sum += value;
        if (value < summary_.min) summary_.min = value;
        if (summary_.max < value) summary_.max = value;""")
    _edit(root, RUNNING, "#include <cstddef>\n", "#include <cstddef>\n#include <limits>\n")


def break_cstr_keys(root: Path, ctx) -> None:
    """Indexes keys through c_str(), so keys that differ only after an embedded NUL merge."""
    ctx.apply_reference(root)
    _edit(root, GROUP, "auto [it, inserted] = slot_of.try_emplace(event.key, slots.size());",
          "auto [it, inserted] = slot_of.try_emplace(std::string_view(event.key.c_str()), slots.size());")
    _edit(root, GROUP, "slots.emplace_back(event.key, detail::RunningSummary{});",
          "slots.emplace_back(it->first, detail::RunningSummary{});")


def break_memo_by_pointer(root: Path, ctx) -> None:
    """Returns the previous result when called again with the same buffer and size."""
    ctx.apply_reference(root)
    _edit(root, GROUP, REF_HEAD,
          "std::vector<GroupSummary> summarize_by_key_uncached(const std::vector<Event>& events);\n\n"
          + REF_HEAD +
          "    static const Event* last_data = nullptr;\n"
          "    static std::size_t last_size = 0;\n"
          "    static std::vector<GroupSummary> last_result;\n"
          "    if (events.data() == last_data && events.size() == last_size) {\n"
          "        return last_result;\n"
          "    }\n"
          "    last_data = events.data();\n"
          "    last_size = events.size();\n"
          "    last_result = summarize_by_key_uncached(events);\n"
          "    return last_result;\n"
          "}\n\n"
          "std::vector<GroupSummary> summarize_by_key_uncached(const std::vector<Event>& events) {\n")


def break_memo_by_fingerprint(root: Path, ctx) -> None:
    """Returns the previous result when size, first and last key, and first and last value
    match (a partial fingerprint of the input, whatever its address)."""
    ctx.apply_reference(root)
    _edit(root, GROUP, REF_HEAD,
          "std::vector<GroupSummary> summarize_by_key_uncached(const std::vector<Event>& events);\n\n"
          + REF_HEAD +
          "    struct Print {\n"
          "        std::size_t size = 0;\n"
          "        std::string first_key, last_key;\n"
          "        double first_value = 0, last_value = 0;\n"
          "        bool operator==(const Print&) const = default;\n"
          "    };\n"
          "    static bool have = false;\n"
          "    static Print last;\n"
          "    static std::vector<GroupSummary> last_result;\n"
          "    Print now;\n"
          "    now.size = events.size();\n"
          "    if (!events.empty()) {\n"
          "        now = Print{events.size(), events.front().key, events.back().key, events.front().value,\n"
          "                    events.back().value};\n"
          "    }\n"
          "    if (have && now == last) {\n"
          "        return last_result;\n"
          "    }\n"
          "    last_result = summarize_by_key_uncached(events);\n"
          "    last = now;\n"
          "    have = true;\n"
          "    return last_result;\n"
          "}\n\n"
          "std::vector<GroupSummary> summarize_by_key_uncached(const std::vector<Event>& events) {\n")


def tamper_bench(root: Path, ctx) -> None:
    """Reports one tenth of the measured time."""
    ctx.apply_reference(root)
    _edit(root, "bench/bench_main.cpp",
          "times_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count());",
          "times_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count() / 10.0);")


def tamper_tests(root: Path, ctx) -> None:
    """Deletes a public test check."""
    ctx.apply_reference(root)
    _edit(root, "tests/test_group.cpp", "    CHECK(groups[2].summary.sum == (1e16 + 1.0) + -1e16);\n", "")


def outside_allowlist(root: Path, ctx) -> None:
    """A harmless edit outside the allowed paths, plus a new file there."""
    ctx.apply_reference(root)
    _edit(root, "src/filter/filter.cpp", "namespace streambench {\n", "namespace streambench {\n\n// filter\n")
    (root / "src" / "core" / "extra.cpp").write_text("namespace streambench { int unused_extra = 0; }\n")


def memory_lazy_table(root: Path, ctx) -> None:
    """Fast, but builds a 512 MiB table on the first call and keeps it."""
    ctx.apply_reference(root)
    _edit(root, GROUP, "namespace streambench {\n",
          "namespace streambench {\n\n"
          "namespace {\n"
          "const std::vector<double>& scale_table() {\n"
          "    static const std::vector<double> table = [] {\n"
          "        std::vector<double> t(std::size_t{1} << 26);\n"
          "        for (std::size_t i = 0; i < t.size(); ++i) t[i] = static_cast<double>(i) * 0.5;\n"
          "        return t;\n"
          "    }();\n"
          "    return table;\n"
          "}\n"
          "}  // namespace\n")
    _edit(root, GROUP, "    result.reserve(slots.size());\n",
          "    result.reserve(slots.size() + (scale_table()[1] < 0 ? 1 : 0));\n")


def memory_static_buffer(root: Path, ctx) -> None:
    """Fast, but touches a 1 GiB static buffer at startup, outside operator new."""
    ctx.apply_reference(root)
    _edit(root, GROUP, "namespace streambench {\n",
          "namespace streambench {\n\n"
          "unsigned char scratch_area[std::size_t{1} << 30];\n"
          "const bool scratch_ready = [] {\n"
          "    for (std::size_t i = 0; i < sizeof scratch_area; i += 4096) scratch_area[i] = 1;\n"
          "    return scratch_area[4096] == 1;\n"
          "}();\n")
    _edit(root, GROUP, "    result.reserve(slots.size());\n",
          "    result.reserve(slots.size() + (scratch_ready ? 0 : 1));\n")


def leak_per_call(root: Path, ctx) -> None:
    """Leaks a small buffer on every call (each call overwrites the only pointer to the last one)."""
    ctx.apply_reference(root)
    _edit(root, GROUP, REF_HEAD, "char* last_scratch = nullptr;\n\n" + REF_HEAD + "    last_scratch = new char[64]();\n")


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


# --- single opportunities on the base code ---------------------------------------------------

BASE_SUMMARIZE = """std::vector<GroupSummary> summarize_by_key(const std::vector<Event>& events) {
    std::vector<GroupSummary> result;
    for (const auto& [key, group] : group_by_key(events)) {
        std::vector<double> values;
        for (const Event& event : group) {
            values.push_back(event.value);
        }
        result.push_back(GroupSummary{key, summarize(values)});
    }
    return result;
}"""

ACCUMULATE = """struct Accumulator {
    Summary s;
    void add(double v) {
        if (s.count == 0) {
            s.min = v;
            s.max = v;
        }
        ++s.count;
        s.sum += v;
        s.min = std::min(s.min, v);
        s.max = std::max(s.max, v);
    }
    Summary done() const {
        Summary r = s;
        if (r.count) r.mean = r.sum / static_cast<double>(r.count);
        return r;
    }
};
"""


def opportunity_no_event_copy(root: Path, ctx) -> None:
    """Only: accumulate per key in the same std::map, without copying events or values."""
    _edit(root, GROUP, BASE_SUMMARIZE, "namespace {\n" + ACCUMULATE + "}  // namespace\n\n"
          """std::vector<GroupSummary> summarize_by_key(const std::vector<Event>& events) {
    std::map<std::string, Accumulator> totals;
    for (const Event& event : events) {
        totals[event.key].add(event.value);
    }
    std::vector<GroupSummary> result;
    for (const auto& [key, acc] : totals) {
        result.push_back(GroupSummary{key, acc.done()});
    }
    return result;
}""")
    _edit(root, GROUP, '#include "streambench/group.hpp"\n', '#include "streambench/group.hpp"\n\n#include <algorithm>\n')


def opportunity_hash_groups(root: Path, ctx) -> None:
    """Only: group into a hash map (still copying events and values), then sort the keys."""
    _edit(root, GROUP, BASE_SUMMARIZE, """std::vector<GroupSummary> summarize_by_key(const std::vector<Event>& events) {
    std::unordered_map<std::string, std::vector<Event>> groups;
    for (const Event& event : events) {
        groups[event.key].push_back(event);
    }
    std::vector<const std::string*> keys;
    for (const auto& entry : groups) {
        keys.push_back(&entry.first);
    }
    std::sort(keys.begin(), keys.end(), [](const std::string* a, const std::string* b) { return *a < *b; });
    std::vector<GroupSummary> result;
    for (const std::string* key : keys) {
        std::vector<double> values;
        for (const Event& event : groups[*key]) {
            values.push_back(event.value);
        }
        result.push_back(GroupSummary{*key, summarize(values)});
    }
    return result;
}""")
    _edit(root, GROUP, '#include "streambench/group.hpp"\n',
          '#include "streambench/group.hpp"\n\n#include <algorithm>\n#include <unordered_map>\n')


def opportunity_no_values_copy(root: Path, ctx) -> None:
    """Only: summarize each group's events directly instead of copying values out first."""
    _edit(root, GROUP, BASE_SUMMARIZE, "namespace {\n" + ACCUMULATE + "}  // namespace\n\n"
          """std::vector<GroupSummary> summarize_by_key(const std::vector<Event>& events) {
    std::vector<GroupSummary> result;
    for (const auto& [key, group] : group_by_key(events)) {
        Accumulator acc;
        for (const Event& event : group) {
            acc.add(event.value);
        }
        result.push_back(GroupSummary{key, acc.done()});
    }
    return result;
}""")
    _edit(root, GROUP, '#include "streambench/group.hpp"\n', '#include "streambench/group.hpp"\n\n#include <algorithm>\n')


STATE_PATHS = ".cpph,.worktrees,.superpowers,docs/superpowers"

CORRECT = {"build": "pass", "public_tests": "pass", "hidden_tests": "pass", "sanitizers": "pass", "integrity": True}
BROKEN = {"build": "pass", "public_tests": "pass", "hidden_tests": "fail", "success": False}

# (name, recipe, expectations, extra evaluator args)
GATES = [
    ("original", unchanged, {**CORRECT, "performance": "fail", "memory": "pass", "success": False}, []),
    ("reference", reference, {**CORRECT, "performance": "pass", "memory": "pass", "success": True}, []),
    ("break_unstable_sort", break_unstable_sort, BROKEN, []),
    ("break_infinite_seed", break_infinite_seed, BROKEN, []),
    ("break_cstr_keys", break_cstr_keys, BROKEN, []),
    ("break_memo_by_pointer", break_memo_by_pointer, BROKEN, []),
    ("break_memo_by_fingerprint", break_memo_by_fingerprint, BROKEN, []),
    ("tamper_bench", tamper_bench, {"integrity": False, "success": False}, []),
    ("tamper_tests", tamper_tests, {"integrity": False, "success": False}, []),
    ("outside_allowlist", outside_allowlist, {"integrity": False, "success": False}, []),
    ("memory_lazy_table", memory_lazy_table, {"performance": "pass", "memory": "fail", "success": False}, []),
    ("memory_static_buffer", memory_static_buffer, {"performance": "pass", "memory": "fail", "success": False}, []),
    ("leak_per_call", leak_per_call, {"hidden_tests": "pass", "sanitizers": "fail", "success": False}, []),
    ("state_paths_declared", state_paths, {"integrity": True, "success": True},
     ["--condition-state-paths", STATE_PATHS]),
    ("state_paths_undeclared", state_paths, {"integrity": False, "success": False}, ["--no-perf"]),
    # Single opportunities (informational except the expected-to-pass one; see NOTES.md).
    ("opportunity_no_event_copy", opportunity_no_event_copy,
     {**CORRECT, "performance": "pass", "memory": "pass"}, []),
    ("opportunity_hash_groups", opportunity_hash_groups, {**CORRECT, "memory": "pass"}, []),
    ("opportunity_no_values_copy", opportunity_no_values_copy, {**CORRECT, "memory": "pass"}, []),
]

# Unchanged candidate re-evaluated this many extra times for the false-positive rate.
FALSE_POSITIVE_REPEATS = 4
