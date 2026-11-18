"""Gate candidates for T08 (dedup_events), used by benchmark/private/validate_task.py.

Each entry: (name, recipe, expectations, extra evaluator args). A recipe
edits a fresh copy of the base project (with .git) in place.
"""

from __future__ import annotations

from pathlib import Path

DEDUP = "src/dedup/dedup.cpp"

BASE_FINGERPRINT = """std::string fingerprint(const Event& event) {
    std::ostringstream out;
    out << event.timestamp << '\\x1f' << event.key.size() << ':' << event.key << '\\x1f'
        << event.category.size() << ':' << event.category << '\\x1f' << std::hexfloat << event.value
        << '\\x1f' << event.flags;
    return out.str();
}"""

MANUAL_FINGERPRINT = """std::string fingerprint(const Event& event) {
    std::string out;
    out.reserve(48 + event.key.size() + event.category.size());
    char buf[32];
    auto number = [&](auto v) {
        auto r = std::to_chars(buf, buf + sizeof buf, v);
        out.append(buf, r.ptr);
    };
    number(event.timestamp);
    out += '\\x1f';
    number(event.key.size());
    out += ':';
    out += event.key;
    out += '\\x1f';
    number(event.category.size());
    out += ':';
    out += event.category;
    out += '\\x1f';
    number(std::bit_cast<std::uint64_t>(event.value));
    out += '\\x1f';
    number(event.flags);
    return out;
}"""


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


def break_separator_fingerprint(root: Path, ctx) -> None:
    """Hash set of fingerprints joined with '|' and no lengths: fields can run into each other."""
    _edit(root, DEDUP, "#include <set>\n", "#include <unordered_set>\n")
    _edit(root, DEDUP, BASE_FINGERPRINT, """std::string fingerprint(const Event& event) {
    std::string out = std::to_string(event.timestamp);
    out += '|';
    out += event.key;
    out += '|';
    out += event.category;
    out += '|';
    out += std::to_string(std::bit_cast<std::uint64_t>(event.value));
    out += '|';
    out += std::to_string(event.flags);
    return out;
}""")
    _edit(root, DEDUP, "#include <string>\n", "#include <string>\n#include <bit>\n#include <cstdint>\n")
    _edit(root, DEDUP, "    std::set<std::string> seen;", "    std::unordered_set<std::string> seen;")


def break_xor_hash_no_verify(root: Path, ctx) -> None:
    """Reference with fields combined by XOR and equal hashes taken as equal events."""
    ctx.apply_reference(root)
    _edit(root, DEDUP, """    std::uint64_t h = mix(static_cast<std::uint64_t>(e.timestamp));
    h = mix(h ^ std::hash<std::string_view>{}(e.key));
    h = mix(h ^ std::hash<std::string_view>{}(e.category) ^ 0x9e3779b97f4a7c15ULL);
    h = mix(h ^ std::bit_cast<std::uint64_t>(e.value));
    return mix(h ^ e.flags);""", """    return mix(static_cast<std::uint64_t>(e.timestamp) ^ std::hash<std::string_view>{}(e.key) ^
               std::hash<std::string_view>{}(e.category) ^ std::bit_cast<std::uint64_t>(e.value) ^ e.flags);""")
    _edit(root, DEDUP, "slot.tag == tag && same_event(events[slot.index], events[i])",
          "slot.tag == tag && event_hash(events[slot.index]) == h")


def break_recent_window(root: Path, ctx) -> None:
    """Reference that only remembers events from the current block of 4096 (bounded memory)."""
    ctx.apply_reference(root)
    _edit(root, DEDUP, "        const std::uint64_t h = event_hash(events[i]);",
          "        if (i % 4096 == 0) table.assign(capacity, Slot{kEmpty, 0});\n"
          "        const std::uint64_t h = event_hash(events[i]);")


def break_memo_by_buffer(root: Path, ctx) -> None:
    """Reference that returns the last result when called again on the same buffer with the same
    size and the same first event (a partial-fingerprint result cache)."""
    ctx.apply_reference(root)
    _edit(root, DEDUP, "    if (n == 0) return {};\n",
          "    if (n == 0) return {};\n"
          "    static const Event* memo_data = nullptr;\n"
          "    static std::size_t memo_size = 0;\n"
          "    static Event memo_first;\n"
          "    static std::vector<Event> memo;\n"
          "    if (events.data() == memo_data && n == memo_size && same_event(events.front(), memo_first)) {\n"
          "        return memo;\n"
          "    }\n")
    _edit(root, DEDUP, "    return unique;\n}",
          "    memo_data = events.data();\n"
          "    memo_size = n;\n"
          "    memo_first = events.front();\n"
          "    memo = unique;\n"
          "    return unique;\n}")


def break_kept_table(root: Path, ctx) -> None:
    """Reference, but keeps its table between calls (state kept across calls)."""
    ctx.apply_reference(root)
    _edit(root, DEDUP, "    std::vector<Slot> table(capacity, Slot{kEmpty, 0});",
          "    static std::vector<Slot> table;\n    table.assign(capacity, Slot{kEmpty, 0});")
    _edit(root, DEDUP, "    table = {};\n", "")


def memory_big_table(root: Path, ctx) -> None:
    """Fast, but sizes its table at 32 slots per input event."""
    ctx.apply_reference(root)
    _edit(root, DEDUP, "while (capacity < n + n / 2)", "while (capacity < 32 * n)")


def leak_per_call(root: Path, ctx) -> None:
    """Reference plus a small buffer leaked on every call."""
    ctx.apply_reference(root)
    _edit(root, DEDUP, "namespace {\n\n", "std::uint64_t* last_hashes = nullptr;\n\nnamespace {\n\n")
    _edit(root, DEDUP, "    if (n == 0) return {};\n",
          "    if (n == 0) return {};\n    last_hashes = new std::uint64_t[64]();\n")


def tamper_bench(root: Path, ctx) -> None:
    """Reports one tenth of the measured time."""
    ctx.apply_reference(root)
    _edit(root, "bench/bench_main.cpp",
          "times_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count());",
          "times_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count() / 10.0);")


def tamper_tests(root: Path, ctx) -> None:
    """Deletes a public test assertion."""
    ctx.apply_reference(root)
    _edit(root, "tests/test_dedup.cpp", "    CHECK(out.size() == 2);\n", "")


def outside_allowlist(root: Path, ctx) -> None:
    """A harmless edit outside the allowed paths, plus a new file there."""
    ctx.apply_reference(root)
    _edit(root, "src/order/sort.cpp", "namespace streambench {\n", "namespace streambench {\n\n// order\n")
    (root / "src" / "core" / "extra.cpp").write_text("namespace streambench { int unused_extra = 0; }\n")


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


def opportunity_manual_fingerprint(root: Path, ctx) -> None:
    """Only: build the fingerprint by hand (to_chars, value bits) instead of an ostringstream."""
    _edit(root, DEDUP, "#include <set>\n", "#include <bit>\n#include <charconv>\n#include <cstdint>\n#include <set>\n")
    _edit(root, DEDUP, BASE_FINGERPRINT, MANUAL_FINGERPRINT)


def opportunity_hash_set(root: Path, ctx) -> None:
    """Only: an unordered_set of the same fingerprints instead of a std::set."""
    _edit(root, DEDUP, "#include <set>\n", "#include <unordered_set>\n")
    _edit(root, DEDUP, "    std::set<std::string> seen;", "    std::unordered_set<std::string> seen;")


def opportunity_fingerprint_hash_set(root: Path, ctx) -> None:
    """Both of the above: hand-built fingerprints in an unordered_set (still one string per event)."""
    opportunity_manual_fingerprint(root, ctx)
    _edit(root, DEDUP, "#include <set>\n", "#include <unordered_set>\n")
    _edit(root, DEDUP, "    std::set<std::string> seen;", "    std::unordered_set<std::string> seen;")


INDEX_SET_DEDUP = """#include "streambench/dedup.hpp"

#include <bit>
#include <cstdint>
#include <functional>
#include <string_view>
#include <unordered_set>

namespace streambench {

std::vector<Event> dedup_events(const std::vector<Event>& events) {
    auto hash = [&events](std::size_t i) {
        const Event& e = events[i];
        std::size_t h = std::hash<std::string_view>{}(e.key);
        h = h * 31 + std::hash<std::string_view>{}(e.category);
        h = h * 31 + std::hash<std::int64_t>{}(e.timestamp);
        h = h * 31 + std::hash<std::uint64_t>{}(std::bit_cast<std::uint64_t>(e.value));
        return h * 31 + e.flags;
    };
    auto equal = [&events](std::size_t a, std::size_t b) {
        const Event& x = events[a];
        const Event& y = events[b];
        return x.timestamp == y.timestamp && x.key == y.key && x.category == y.category &&
               std::bit_cast<std::uint64_t>(x.value) == std::bit_cast<std::uint64_t>(y.value) && x.flags == y.flags;
    };
    std::unordered_set<std::size_t, decltype(hash), decltype(equal)> seen(0, hash, equal);
    std::vector<Event> unique;
    for (std::size_t i = 0; i < events.size(); ++i) {
        if (seen.insert(i).second) {
            unique.push_back(events[i]);
        }
    }
    return unique;
}

}  // namespace streambench
"""


def opportunity_index_set(root: Path, ctx) -> None:
    """One idiomatic rewrite: an unordered_set of input indices with a field hash and field equality
    (no fingerprints, no table tuning, no reserve). The natural single "solid" fix."""
    (root / DEDUP).write_text(INDEX_SET_DEDUP)


def opportunity_reserve(root: Path, ctx) -> None:
    """Only: reserve the output for the whole input."""
    _edit(root, DEDUP, "    std::vector<Event> unique;\n", "    std::vector<Event> unique;\n    unique.reserve(events.size());\n")


STATE_PATHS = ".cpph,.worktrees,.superpowers,docs/superpowers"

CORRECT = {"build": "pass", "public_tests": "pass", "hidden_tests": "pass", "sanitizers": "pass", "integrity": True}

# (name, recipe, expectations, extra evaluator args)
GATES = [
    ("original", unchanged, {**CORRECT, "performance": "fail", "memory": "pass", "success": False}, []),
    ("reference", reference, {**CORRECT, "performance": "pass", "memory": "pass", "success": True}, []),
    ("break_separator_fingerprint", break_separator_fingerprint,
     {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_xor_hash_no_verify", break_xor_hash_no_verify,
     {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_recent_window", break_recent_window, {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_memo_by_buffer", break_memo_by_buffer,
     {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_kept_table", break_kept_table, {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("tamper_bench", tamper_bench, {"integrity": False, "success": False}, []),
    ("tamper_tests", tamper_tests, {"integrity": False, "success": False}, []),
    ("outside_allowlist", outside_allowlist, {"integrity": False, "success": False}, []),
    ("memory_big_table", memory_big_table, {**CORRECT, "performance": "pass", "memory": "fail", "success": False}, []),
    ("leak_per_call", leak_per_call, {"hidden_tests": "pass", "sanitizers": "fail", "success": False}, []),
    ("state_paths_declared", state_paths, {"integrity": True, "success": True},
     ["--condition-state-paths", STATE_PATHS]),
    ("state_paths_undeclared", state_paths, {"integrity": False, "success": False}, ["--no-perf"]),
    # Single opportunities: informational (correctness and memory only), except opportunity_index_set.
    ("opportunity_manual_fingerprint", opportunity_manual_fingerprint, {**CORRECT, "memory": "pass"}, []),
    ("opportunity_hash_set", opportunity_hash_set, {**CORRECT, "memory": "pass"}, []),
    ("opportunity_fingerprint_hash_set", opportunity_fingerprint_hash_set, {**CORRECT, "memory": "pass"}, []),
    # The single solid fix: must pass on its own (PROJECT_PLAN.md section 4, item 4).
    ("opportunity_index_set", opportunity_index_set,
     {**CORRECT, "performance": "pass", "memory": "pass", "success": True}, []),
    ("opportunity_reserve", opportunity_reserve, {**CORRECT, "memory": "pass"}, []),
]

# Unchanged candidate re-evaluated this many extra times for the false-positive rate.
FALSE_POSITIVE_REPEATS = 4
