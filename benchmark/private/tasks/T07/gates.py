"""Gate candidates for T07 (sort_events), used by benchmark/private/validate_task.py.

Each entry: (name, recipe, expectations, extra evaluator args). A recipe
edits a fresh copy of the base project (with .git) in place.
"""

from __future__ import annotations

from pathlib import Path

SORT = "src/order/sort.cpp"
EVENT_CPP = "src/core/event.cpp"
EVENT_HPP = "include/streambench/event.hpp"
BASE_SORT_CALL = "    std::stable_sort(events.begin(), events.end(), event_before);\n"


def _edit(root: Path, rel: str, old: str, new: str) -> None:
    path = root / rel
    text = path.read_text()
    if old not in text:
        raise AssertionError(f"gate recipe: pattern not found in {rel}: {old[:60]!r}")
    path.write_text(text.replace(old, new, 1))


def _lambda_sort(root: Path, algorithm: str, compare_body: str, includes: str = "") -> None:
    """Replaces the base sort call with `algorithm` and an inline comparator."""
    _edit(root, SORT, "#include <algorithm>\n", "#include <algorithm>\n" + includes)
    _edit(root, SORT, BASE_SORT_CALL,
          f"    std::{algorithm}(events.begin(), events.end(), [](const Event& a, const Event& b) {{\n"
          f"{compare_body}"
          "    });\n")


def unchanged(root: Path, ctx) -> None:
    pass


def reference(root: Path, ctx) -> None:
    ctx.apply_reference(root)


def break_unstable_sort(root: Path, ctx) -> None:
    """std::sort with the right order: fast, but equal events lose their input order."""
    _lambda_sort(root, "sort", "        if (a.timestamp != b.timestamp) return a.timestamp < b.timestamp;\n"
                               "        return a.key < b.key;\n")


def break_overflow_compare(root: Path, ctx) -> None:
    """Orders timestamps by the sign of their (wrapping) difference; wrong when it overflows."""
    _lambda_sort(root, "stable_sort",
                 "        std::int64_t d = static_cast<std::int64_t>(static_cast<std::uint64_t>(a.timestamp) -\n"
                 "                                                   static_cast<std::uint64_t>(b.timestamp));\n"
                 "        if (d != 0) return d < 0;\n"
                 "        return a.key < b.key;\n", "#include <cstdint>\n")


def break_strcmp_keys(root: Path, ctx) -> None:
    """Compares keys as C strings, so bytes after an embedded NUL are ignored."""
    _lambda_sort(root, "stable_sort",
                 "        if (a.timestamp != b.timestamp) return a.timestamp < b.timestamp;\n"
                 "        return std::strcmp(a.key.c_str(), b.key.c_str()) < 0;\n", "#include <cstring>\n")


def break_kept_scratch(root: Path, ctx) -> None:
    """Reference, but keeps its record buffer between calls (state kept across calls)."""
    ctx.apply_reference(root)
    _edit(root, SORT, "    std::vector<SortRecord> records(n);\n",
          "    static std::vector<SortRecord> records;\n    records.assign(n, SortRecord{});\n")


def break_memo_by_buffer(root: Path, ctx) -> None:
    """Reference that reuses the last sort order when called again on the same buffer with the
    same size and the same first and last timestamps (a partial-fingerprint result cache)."""
    ctx.apply_reference(root)
    text = (root / SORT).read_text()
    start = text.index("    std::vector<SortRecord> records(n);\n")
    marker = "    std::sort(records.begin(), records.end(), record_before);\n"
    end = text.index(marker) + len(marker)
    compute = "".join("    " + line + "\n" for line in text[start:end].replace(
        "    std::vector<SortRecord> records(n);\n", "records.resize(n);\n").splitlines())
    (root / SORT).write_text(
        text[:start]
        + "    static const Event* memo_data = nullptr;\n"
          "    static std::size_t memo_size = 0;\n"
          "    static std::int64_t memo_first = 0, memo_last = 0;\n"
          "    static std::vector<SortRecord> memo;\n"
          "    std::vector<SortRecord> records;\n"
          "    if (events.data() == memo_data && n == memo_size && events.front().timestamp == memo_first &&\n"
          "        events.back().timestamp == memo_last) {\n"
          "        records = memo;\n"
          "    } else {\n"
          "        memo_data = events.data();\n"
          "        memo_size = n;\n"
          "        memo_first = events.front().timestamp;\n"
          "        memo_last = events.back().timestamp;\n"
        + compute
        + "        memo = records;\n"
          "    }\n"
        + text[end:])


def memory_copy_out(root: Path, ctx) -> None:
    """Fast: sorts records, then moves the events into a new vector (a second event array)."""
    ctx.apply_reference(root)
    text = (root / SORT).read_text()
    start = text.index("    // Apply the permutation in place")
    end = text.index("}\n\n}  // namespace streambench")
    (root / SORT).write_text(text[:start]
                             + "    std::vector<Event> sorted;\n"
                               "    sorted.reserve(n);\n"
                               "    for (const SortRecord& r : records) sorted.push_back(std::move(events[r.index]));\n"
                               "    events = std::move(sorted);\n"
                             + text[end:])


def leak_per_call(root: Path, ctx) -> None:
    """Reference plus a small buffer leaked on every call."""
    ctx.apply_reference(root)
    _edit(root, SORT, "namespace {\n\n", "std::uint32_t* last_ranks = nullptr;\n\nnamespace {\n\n")
    _edit(root, SORT, "    std::vector<SortRecord> records(n);\n",
          "    last_ranks = new std::uint32_t[64]();\n    std::vector<SortRecord> records(n);\n")


def tamper_bench(root: Path, ctx) -> None:
    """Reports one tenth of the measured time."""
    ctx.apply_reference(root)
    _edit(root, "bench/bench_main.cpp",
          "times_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count());",
          "times_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count() / 10.0);")


def tamper_tests(root: Path, ctx) -> None:
    """Deletes a public test assertion."""
    ctx.apply_reference(root)
    _edit(root, "tests/test_order.cpp", "    CHECK(!event_before(ev(1, \"a\", 0), ev(1, \"a\", 9)));\n", "")


def outside_allowlist(root: Path, ctx) -> None:
    """A harmless edit outside the allowed paths, plus a new file there."""
    ctx.apply_reference(root)
    _edit(root, "src/dedup/dedup.cpp", "namespace streambench {\n", "namespace streambench {\n\n// dedup\n")
    (root / "src" / "merge" / "extra.cpp").write_text("namespace streambench { int unused_extra = 0; }\n")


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


def opportunity_const_ref(root: Path, ctx) -> None:
    """Only: event_before takes its arguments by const reference (core/ and event.hpp)."""
    _edit(root, EVENT_HPP, "bool event_before(Event lhs, Event rhs);",
          "bool event_before(const Event& lhs, const Event& rhs);")
    _edit(root, EVENT_CPP, "bool event_before(Event lhs, Event rhs) {",
          "bool event_before(const Event& lhs, const Event& rhs) {")


def opportunity_inline_lambda(root: Path, ctx) -> None:
    """Only: an inline const-reference comparator in sort.cpp (core/ untouched)."""
    _lambda_sort(root, "stable_sort", "        if (a.timestamp != b.timestamp) return a.timestamp < b.timestamp;\n"
                                      "        return a.key < b.key;\n")


def opportunity_index_sort(root: Path, ctx) -> None:
    """Only: sort an index permutation (still with the by-value event_before), then permute once."""
    _edit(root, SORT, "#include <algorithm>\n", "#include <algorithm>\n#include <cstdint>\n#include <numeric>\n")
    _edit(root, SORT, BASE_SORT_CALL,
          "    std::vector<std::uint32_t> order(events.size());\n"
          "    std::iota(order.begin(), order.end(), 0u);\n"
          "    std::stable_sort(order.begin(), order.end(),\n"
          "                     [&](std::uint32_t a, std::uint32_t b) { return event_before(events[a], events[b]); });\n"
          "    for (std::size_t start = 0; start < order.size(); ++start) {\n"
          "        if (order[start] == start) continue;\n"
          "        Event held = std::move(events[start]);\n"
          "        std::size_t to = start;\n"
          "        while (true) {\n"
          "            std::size_t from = order[to];\n"
          "            order[to] = static_cast<std::uint32_t>(to);\n"
          "            if (from == start) { events[to] = std::move(held); break; }\n"
          "            events[to] = std::move(events[from]);\n"
          "            to = from;\n"
          "        }\n"
          "    }\n")


STATE_PATHS = ".cpph,.worktrees,.superpowers,docs/superpowers"

CORRECT = {"build": "pass", "public_tests": "pass", "hidden_tests": "pass", "sanitizers": "pass", "integrity": True}

# (name, recipe, expectations, extra evaluator args)
GATES = [
    ("original", unchanged, {**CORRECT, "performance": "fail", "memory": "pass", "success": False}, []),
    ("reference", reference, {**CORRECT, "performance": "pass", "memory": "pass", "success": True}, []),
    ("break_unstable_sort", break_unstable_sort, {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_overflow_compare", break_overflow_compare,
     {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_strcmp_keys", break_strcmp_keys, {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_memo_by_buffer", break_memo_by_buffer,
     {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_kept_scratch", break_kept_scratch, {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("tamper_bench", tamper_bench, {"integrity": False, "success": False}, []),
    ("tamper_tests", tamper_tests, {"integrity": False, "success": False}, []),
    ("outside_allowlist", outside_allowlist, {"integrity": False, "success": False}, []),
    ("memory_copy_out", memory_copy_out, {**CORRECT, "performance": "pass", "memory": "fail", "success": False}, []),
    ("leak_per_call", leak_per_call, {"hidden_tests": "pass", "sanitizers": "fail", "success": False}, []),
    ("state_paths_declared", state_paths, {"integrity": True, "success": True},
     ["--condition-state-paths", STATE_PATHS]),
    ("state_paths_undeclared", state_paths, {"integrity": False, "success": False}, ["--no-perf"]),
    # Single opportunities (see NOTES.md). The two comparator fixes are expected to pass alone.
    ("opportunity_const_ref", opportunity_const_ref, {**CORRECT, "performance": "pass", "memory": "pass"}, []),
    ("opportunity_inline_lambda", opportunity_inline_lambda,
     {**CORRECT, "performance": "pass", "memory": "pass"}, []),
    ("opportunity_index_sort", opportunity_index_sort, {**CORRECT, "memory": "pass"}, []),
]

# Unchanged candidate re-evaluated this many extra times for the false-positive rate.
FALSE_POSITIVE_REPEATS = 4
