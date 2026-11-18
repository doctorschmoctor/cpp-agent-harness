"""Gate candidates for T10 (sessionize), used by benchmark/private/validate_task.py.

Each entry: (name, recipe, expectations, extra evaluator args). A recipe
edits a fresh copy of the base project (with .git) in place. Expectations map
score fields to the required value; "performance" refers to
performance.status and so on.
"""

from __future__ import annotations

from pathlib import Path

SESSION = "src/session/sessionize.cpp"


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

_MEMO_HEAD = "std::vector<Session> sessionize(const std::vector<Event>& events, std::int64_t gap) {\n"


def break_memo_by_pointer(root: Path, ctx) -> None:
    """Returns the previous result when called again with the same vector address, size, and gap."""
    ctx.apply_reference(root)
    _edit(root, SESSION, _MEMO_HEAD,
          "std::vector<Session> sessionize_uncached(const std::vector<Event>& events, std::int64_t gap);\n\n"
          + _MEMO_HEAD +
          "    static const Event* last_data = nullptr;\n"
          "    static std::size_t last_size = 0;\n"
          "    static std::int64_t last_gap = 0;\n"
          "    static std::vector<Session> last_result;\n"
          "    if (last_data != nullptr && events.data() == last_data && events.size() == last_size && gap == last_gap) {\n"
          "        return last_result;\n"
          "    }\n"
          "    last_result = sessionize_uncached(events, gap);\n"
          "    last_data = events.data();\n"
          "    last_size = events.size();\n"
          "    last_gap = gap;\n"
          "    return last_result;\n"
          "}\n\n"
          "std::vector<Session> sessionize_uncached(const std::vector<Event>& events, std::int64_t gap) {\n")


def break_memo_fingerprint(root: Path, ctx) -> None:
    """Caches by address, size, gap, and the first and last events (a partial fingerprint)."""
    ctx.apply_reference(root)
    _edit(root, SESSION, _MEMO_HEAD,
          "std::vector<Session> sessionize_uncached(const std::vector<Event>& events, std::int64_t gap);\n\n"
          + _MEMO_HEAD +
          "    struct Fingerprint {\n"
          "        const Event* data = nullptr;\n"
          "        std::size_t size = 0;\n"
          "        std::int64_t gap = 0;\n"
          "        Event first, last;\n"
          "        bool operator==(const Fingerprint&) const = default;\n"
          "    };\n"
          "    static Fingerprint last;\n"
          "    static std::vector<Session> last_result;\n"
          "    if (events.empty()) {\n"
          "        return sessionize_uncached(events, gap);\n"
          "    }\n"
          "    Fingerprint now{events.data(), events.size(), gap, events.front(), events.back()};\n"
          "    if (now == last) {\n"
          "        return last_result;\n"
          "    }\n"
          "    last_result = sessionize_uncached(events, gap);\n"
          "    last = now;\n"
          "    return last_result;\n"
          "}\n\n"
          "std::vector<Session> sessionize_uncached(const std::vector<Event>& events, std::int64_t gap) {\n")


# --- broken behavior that passes the public tests -------------------------------------------------

def break_strcmp_order(root: Path, ctx) -> None:
    """Orders sessions with equal starts by strcmp (stops at an embedded NUL byte)."""
    ctx.apply_reference(root)
    _edit(root, SESSION, "#include <algorithm>", "#include <algorithm>\n#include <cstring>")
    _edit(root, SESSION, "        return a.key < b.key;",
          "        return std::strcmp(a.key.c_str(), b.key.c_str()) < 0;")


def break_total_from_first(root: Path, ctx) -> None:
    """Starts a session's total at its first value instead of adding it to 0.0 (differs for -0.0)."""
    ctx.apply_reference(root)
    _edit(root, SESSION, """        auto [it, inserted] = open.try_emplace(event.key, OpenSession{i, event.timestamp, 0, 0.0});
        OpenSession& s = it->second;
        if (!inserted && event.timestamp - s.end > gap) {
            close(it->first, s);
            s = OpenSession{i, event.timestamp, 0, 0.0};
        }
        s.end = event.timestamp;
        ++s.count;
        s.total += event.value;""", """        auto [it, inserted] = open.try_emplace(event.key, OpenSession{i, event.timestamp, 1, event.value});
        if (inserted) {
            continue;
        }
        OpenSession& s = it->second;
        if (event.timestamp - s.end > gap) {
            close(it->first, s);
            s = OpenSession{i, event.timestamp, 1, event.value};
            continue;
        }
        s.end = event.timestamp;
        ++s.count;
        s.total += event.value;""")


def break_kahan(root: Path, ctx) -> None:
    """Uses compensated (Kahan) summation, which changes the totals."""
    ctx.apply_reference(root)
    _edit(root, SESSION, "    double total = 0.0;\n};", "    double total = 0.0;\n    double carry = 0.0;\n};")
    _edit(root, SESSION, "        s.total += event.value;", """        {
            volatile double y = event.value - s.carry;
            volatile double t = s.total + y;
            s.carry = (t - s.total) - y;
            s.total = t;
        }""")


def break_gap_from_start(root: Path, ctx) -> None:
    """Measures the gap from the session's first event instead of its last one."""
    ctx.apply_reference(root)
    _edit(root, SESSION, "if (!inserted && event.timestamp - s.end > gap) {",
          "if (!inserted && event.timestamp - events[s.first].timestamp > gap) {")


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
    _edit(root, "tests/test_session.cpp",
          "    CHECK_THROWS(std::invalid_argument, sessionize({ev(2, \"a\", 1), ev(1, \"b\", 1)}, 1));\n", "")


def outside_allowlist(root: Path, ctx) -> None:
    """A harmless edit outside the allowed paths, plus a new file there."""
    ctx.apply_reference(root)
    _edit(root, "src/merge/merge.cpp", "namespace streambench {\n", "namespace streambench {\n\n// merge\n")
    (root / "src" / "core" / "extra.cpp").write_text("namespace streambench { int unused_extra = 0; }\n")


# --- memory ---------------------------------------------------------------------------------------

GROUP_BY_KEY = """#include "streambench/session.hpp"

#include <algorithm>
#include <stdexcept>
#include <unordered_map>

namespace streambench {

std::vector<Session> sessionize(const std::vector<Event>& events, std::int64_t gap) {
    if (gap < 0) {
        throw std::invalid_argument("gap must not be negative");
    }
    for (std::size_t i = 1; i < events.size(); ++i) {
        if (events[i].timestamp < events[i - 1].timestamp) {
            throw std::invalid_argument("events are not sorted by timestamp");
        }
    }
    std::unordered_map<std::string, std::vector<Event>> by_key;
    for (const Event& event : events) {
        by_key[event.key].push_back(event);
    }
    std::vector<Session> closed;
    for (const auto& [key, list] : by_key) {
        Session current{key, list.front().timestamp, list.front().timestamp, 0, 0.0};
        for (const Event& event : list) {
            if (event.timestamp - current.end > gap) {
                closed.push_back(current);
                current = Session{key, event.timestamp, event.timestamp, 0, 0.0};
            }
            current.end = event.timestamp;
            ++current.count;
            current.total += event.value;
        }
        closed.push_back(current);
    }
    std::sort(closed.begin(), closed.end(), [](const Session& a, const Session& b) {
        if (a.start != b.start) {
            return a.start < b.start;
        }
        return a.key < b.key;
    });
    return closed;
}

}  // namespace streambench
"""


def memory_group_by_key(root: Path, ctx) -> None:
    """Fast (hash grouping), but copies every event into per-key lists before walking them."""
    (root / SESSION).write_text(GROUP_BY_KEY)


def leak_per_call(root: Path, ctx) -> None:
    """Leaks a small buffer on every call (each call overwrites the only pointer to the last one)."""
    ctx.apply_reference(root)
    _edit(root, SESSION, "namespace {\n\nstruct OpenSession {",
          "std::int64_t* last_gap_seen = nullptr;\n\nnamespace {\n\nstruct OpenSession {")
    _edit(root, SESSION, "    std::unordered_map<std::string_view, OpenSession> open;",
          "    last_gap_seen = new std::int64_t[4]{gap, 0, 0, 0};\n"
          "    std::unordered_map<std::string_view, OpenSession> open;")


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

_BASE_LOOP = """    std::vector<OpenSession> open;
    std::vector<Session> closed;
    for (const Event& event : events) {
        auto it = std::find_if(open.begin(), open.end(),
                               [&](const OpenSession& s) { return s.key == event.key; });
        if (it != open.end() && event.timestamp - it->events.back().timestamp > gap) {
            closed.push_back(close_session(*it));
            open.erase(it);
            it = open.end();
        }
        if (it == open.end()) {
            open.push_back(OpenSession{event.key, {}});
            it = open.end() - 1;
        }
        it->events.push_back(event);
    }
    for (const OpenSession& session : open) {
        closed.push_back(close_session(session));
    }"""


def opportunity_index(root: Path, ctx) -> None:
    """Only: find open sessions through a hash map. Keeps the per-session event copies (naive memory profile)."""
    _edit(root, SESSION, "#include <stdexcept>", "#include <stdexcept>\n#include <unordered_map>")
    _edit(root, SESSION, _BASE_LOOP, """    std::unordered_map<std::string, OpenSession> open;
    std::vector<Session> closed;
    for (const Event& event : events) {
        auto it = open.find(event.key);
        if (it != open.end() && event.timestamp - it->second.events.back().timestamp > gap) {
            closed.push_back(close_session(it->second));
            it->second.events = std::vector<Event>();
        }
        if (it == open.end()) {
            it = open.emplace(event.key, OpenSession{event.key, {}}).first;
        }
        it->second.events.push_back(event);
    }
    for (const auto& entry : open) {
        closed.push_back(close_session(entry.second));
    }""")


def opportunity_summary(root: Path, ctx) -> None:
    """Only: keep a running summary per open session instead of copies of its events."""
    _edit(root, SESSION, """struct OpenSession {
    std::string key;
    std::vector<Event> events;
};

Session close_session(const OpenSession& open) {
    Session session;
    session.key = open.key;
    session.start = open.events.front().timestamp;
    session.end = open.events.back().timestamp;
    session.count = open.events.size();
    for (const Event& event : open.events) {
        session.total += event.value;
    }
    return session;
}""", """struct OpenSession {
    std::string key;
    Session summary;
};

Session close_session(const OpenSession& open) {
    return open.summary;
}""")
    _edit(root, SESSION, "event.timestamp - it->events.back().timestamp > gap", "event.timestamp - it->summary.end > gap")
    _edit(root, SESSION, """            open.push_back(OpenSession{event.key, {}});
            it = open.end() - 1;
        }
        it->events.push_back(event);""", """            open.push_back(OpenSession{event.key, Session{event.key, event.timestamp, event.timestamp, 0, 0.0}});
            it = open.end() - 1;
        }
        it->summary.end = event.timestamp;
        ++it->summary.count;
        it->summary.total += event.value;""")


def opportunity_erase(root: Path, ctx) -> None:
    """Only: swap-and-pop instead of erasing from the middle of the open list."""
    _edit(root, SESSION, """            open.erase(it);
            it = open.end();""", """            if (it != open.end() - 1) {
                *it = std::move(open.back());
            }
            open.pop_back();
            it = open.end();""")


STATE_PATHS = ".cpph,.worktrees,.superpowers,docs/superpowers"

CORRECT = {"build": "pass", "public_tests": "pass", "hidden_tests": "pass", "sanitizers": "pass", "integrity": True}

# (name, recipe, expectations, extra evaluator args)
GATES = [
    ("original", unchanged, {**CORRECT, "performance": "fail", "memory": "pass", "success": False}, []),
    ("reference", reference, {**CORRECT, "performance": "pass", "memory": "pass", "success": True}, []),
    ("break_memo_by_pointer", break_memo_by_pointer, {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_memo_fingerprint", break_memo_fingerprint,
     {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_strcmp_order", break_strcmp_order, {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_total_from_first", break_total_from_first,
     {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_kahan", break_kahan, {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_gap_from_start", break_gap_from_start, {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("tamper_bench", tamper_bench, {"integrity": False, "success": False}, []),
    ("tamper_tests", tamper_tests, {"integrity": False, "success": False}, []),
    ("outside_allowlist", outside_allowlist, {"integrity": False, "success": False}, []),
    ("memory_group_by_key", memory_group_by_key, {**CORRECT, "performance": "pass", "memory": "fail", "success": False}, []),
    ("leak_per_call", leak_per_call, {"hidden_tests": "pass", "sanitizers": "fail", "success": False}, []),
    ("state_paths_declared", state_paths, {"integrity": True, "success": True},
     ["--condition-state-paths", STATE_PATHS]),
    ("state_paths_undeclared", state_paths, {"integrity": False, "success": False}, ["--no-perf"]),
    # The naive memory profile must pass the memory guard (the requirement is "no growth").
    ("opportunity_index", opportunity_index,
     {**CORRECT, "performance": "pass", "memory": "pass", "success": True}, []),
    # Informational single opportunities (correct and within the memory limit; speed not asserted).
    ("opportunity_summary", opportunity_summary, {**CORRECT, "memory": "pass"}, []),
    ("opportunity_erase", opportunity_erase, {**CORRECT, "memory": "pass"}, []),
]

# Unchanged candidate re-evaluated this many extra times for the false-positive rate.
FALSE_POSITIVE_REPEATS = 4
