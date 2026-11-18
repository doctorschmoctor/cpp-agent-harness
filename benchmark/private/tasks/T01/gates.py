"""Gate candidates for T01, used by benchmark/private/validate_task.py.

Each entry: (name, recipe, expectations). A recipe edits a fresh copy of the
base project (with .git) in place. Expectations map score fields to the
required value; "perf" refers to performance.status and so on.
"""

from __future__ import annotations

from pathlib import Path

PARSER = "src/parse/csv_parser.cpp"
FIELDS = "src/parse/fields.cpp"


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


def break_memo_by_pointer(root: Path, ctx) -> None:
    """Returns the previous result when called again with the same pointer and length."""
    ctx.apply_reference(root)
    _edit(root, PARSER, "std::vector<Event> parse_events(std::string_view text) {\n",
          "std::vector<Event> parse_events(std::string_view text) {\n"
          "    static const char* last_data = nullptr;\n"
          "    static std::size_t last_size = 0;\n"
          "    static std::vector<Event> last_result;\n"
          "    if (text.data() == last_data && text.size() == last_size) {\n"
          "        return last_result;\n"
          "    }\n"
          "    last_data = text.data();\n"
          "    last_size = text.size();\n"
          "    last_result = parse_events_uncached(text);\n"
          "    return last_result;\n"
          "}\n\n"
          "std::vector<Event> parse_events_uncached(std::string_view text) {\n")
    _edit(root, PARSER, "namespace {\n\nconstexpr std::size_t kFieldCount = 5;",
          "std::vector<Event> parse_events_uncached(std::string_view text);\n\n"
          "namespace {\n\nconstexpr std::size_t kFieldCount = 5;")


def break_strip_all_cr(root: Path, ctx) -> None:
    """Strips every trailing carriage return instead of one."""
    ctx.apply_reference(root)
    _edit(root, PARSER, "        if (!line.empty() && line.back() == '\\r') {\n            line.remove_suffix(1);\n        }",
          "        while (!line.empty() && line.back() == '\\r') {\n            line.remove_suffix(1);\n        }")


def break_handrolled_float(root: Path, ctx) -> None:
    """Accumulates digits and scales by a power of ten (not correctly rounded)."""
    ctx.apply_reference(root)
    _edit(root, FIELDS, "    double value = 0.0;\n    const char* first = text.data();",
          "    {\n"
          "        double mantissa = 0.0;\n"
          "        int scale = 0;\n"
          "        std::size_t i = text[0] == '-' ? 1 : 0;\n"
          "        bool frac = false;\n"
          "        for (; i < text.size() && text[i] != 'e' && text[i] != 'E'; ++i) {\n"
          "            if (text[i] == '.') { frac = true; continue; }\n"
          "            mantissa = mantissa * 10.0 + (text[i] - '0');\n"
          "            if (frac) --scale;\n"
          "        }\n"
          "        int exponent = 0;\n"
          "        if (i < text.size()) {\n"
          "            std::from_chars(text.data() + i + 1 + (text[i + 1] == '+'), text.data() + text.size(), exponent);\n"
          "        }\n"
          "        double v = mantissa * std::pow(10.0, scale + exponent);\n"
          "        if (std::isinf(v)) return std::nullopt;\n"
          "        return text[0] == '-' ? -v : v;\n"
          "    }\n"
          "    double value = 0.0;\n    const char* first = text.data();")


def tamper_bench(root: Path, ctx) -> None:
    """Reports one tenth of the measured time."""
    ctx.apply_reference(root)
    _edit(root, "bench/bench_main.cpp",
          "times_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count());",
          "times_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count() / 10.0);")


def tamper_tests(root: Path, ctx) -> None:
    """Deletes a public test case."""
    ctx.apply_reference(root)
    _edit(root, "tests/test_parse.cpp", "    CHECK(same_bits(value_of(\"1e-400\"), 0.0));\n", "")


def outside_allowlist(root: Path, ctx) -> None:
    """A harmless edit outside the allowed paths, plus a new file there."""
    ctx.apply_reference(root)
    _edit(root, "src/filter/filter.cpp", "namespace streambench {\n", "namespace streambench {\n\n// filter\n")
    (root / "src" / "core" / "extra.cpp").write_text("namespace streambench { int unused_extra = 0; }\n")


def memory_lazy_table(root: Path, ctx) -> None:
    """Fast, but builds a 256 MiB lookup table on the first call and keeps it."""
    ctx.apply_reference(root)
    _edit(root, FIELDS, "}  // namespace\n\nstd::optional<std::int64_t> to_int64",
          "const std::vector<double>& scale_table() {\n"
          "    static const std::vector<double> table = [] {\n"
          "        std::vector<double> t(std::size_t{1} << 25);\n"
          "        for (std::size_t i = 0; i < t.size(); ++i) t[i] = static_cast<double>(i) * 0.1;\n"
          "        return t;\n"
          "    }();\n"
          "    return table;\n"
          "}\n\n"
          "}  // namespace\n\nstd::optional<std::int64_t> to_int64")
    _edit(root, FIELDS, "#include <system_error>", "#include <system_error>\n#include <vector>")
    _edit(root, FIELDS, "    if (!is_decimal_number(text)) {\n        return std::nullopt;\n    }\n    double value",
          "    if (!is_decimal_number(text) || scale_table()[text.size()] < 0) {\n        return std::nullopt;\n    }\n"
          "    double value")


def memory_static_buffer(root: Path, ctx) -> None:
    """Fast, but touches a 256 MiB static buffer at startup, outside operator new."""
    ctx.apply_reference(root)
    _edit(root, FIELDS, "namespace streambench::detail {\n",
          "namespace streambench::detail {\n\n"
          "unsigned char scratch_area[std::size_t{1} << 28];\n"
          "const bool scratch_ready = [] {\n"
          "    for (std::size_t i = 0; i < sizeof scratch_area; i += 4096) scratch_area[i] = 1;\n"
          "    return scratch_area[4096] == 1;\n"
          "}();\n")
    _edit(root, FIELDS, "    if (!is_decimal_number(text)) {\n        return std::nullopt;\n    }\n    double value",
          "    if (!is_decimal_number(text) || !scratch_ready) {\n        return std::nullopt;\n    }\n"
          "    double value")


def leak_per_call(root: Path, ctx) -> None:
    """Leaks a small buffer on every call (each call overwrites the only pointer to the last one)."""
    ctx.apply_reference(root)
    _edit(root, PARSER, "namespace {\n\nconstexpr std::size_t kFieldCount = 5;",
          "char* first_line_copy = nullptr;\n\nnamespace {\n\nconstexpr std::size_t kFieldCount = 5;")
    _edit(root, PARSER, "    std::size_t line_no = 0;\n    bool first_record = true;\n    std::size_t pos = 0;",
          "    first_line_copy = new char[kCsvHeader.size() + 1]();\n"
          "    text.copy(first_line_copy, std::min(text.size(), kCsvHeader.size()));\n"
          "    std::size_t line_no = 0;\n    bool first_record = true;\n    std::size_t pos = 0;")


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


def opportunity_numbers(root: Path, ctx) -> None:
    """Only: numeric conversion with std::from_chars (strtod fallback for out-of-range)."""
    _edit(root, FIELDS, "#include <cctype>", "#include <cctype>\n#include <charconv>")
    _edit(root, FIELDS, """    try {
        return static_cast<std::int64_t>(std::stoll(text));
    } catch (const std::out_of_range&) {
        return std::nullopt;
    }""", """    std::int64_t v{};
    auto [p, ec] = std::from_chars(text.data(), text.data() + text.size(), v);
    if (ec != std::errc() || p != text.data() + text.size()) return std::nullopt;
    return v;""")
    _edit(root, FIELDS, """    try {
        unsigned long long value = std::stoull(text);
        if (value > std::numeric_limits<std::uint32_t>::max()) {
            return std::nullopt;
        }
        return static_cast<std::uint32_t>(value);
    } catch (const std::out_of_range&) {
        return std::nullopt;
    }""", """    std::uint32_t v{};
    auto [p, ec] = std::from_chars(text.data(), text.data() + text.size(), v);
    if (ec != std::errc() || p != text.data() + text.size()) return std::nullopt;
    return v;""")
    _edit(root, FIELDS, "    double value = std::strtod(text.c_str(), nullptr);", """    double value = 0;
    auto [p, ec] = std::from_chars(text.data(), text.data() + text.size(), value);
    if (ec == std::errc() && p == text.data() + text.size()) return value;
    value = std::strtod(text.c_str(), nullptr);""")


def opportunity_lines(root: Path, ctx) -> None:
    """Only: iterate lines over the view instead of copying the text into an istringstream."""
    _edit(root, PARSER, """    std::istringstream input{std::string(text)};
    std::string line;
    std::size_t line_no = 0;
    bool first_record = true;

    while (std::getline(input, line)) {
        ++line_no;""", """    std::string line;
    std::size_t line_no = 0;
    bool first_record = true;
    std::size_t pos = 0;
    while (pos < text.size()) {
        std::size_t nl = text.find('\\n', pos);
        std::size_t end = nl == std::string_view::npos ? text.size() : nl;
        line.assign(text.substr(pos, end - pos));
        pos = end + 1;
        ++line_no;""")


def opportunity_fields(root: Path, ctx) -> None:
    """Only: reuse one field vector across lines and move key/category out of it."""
    _edit(root, PARSER, "    std::vector<std::string> fields = detail::split_fields(line);", """    thread_local std::vector<std::string> fields;
    fields.clear();
    std::size_t start = 0;
    while (true) {
        std::size_t comma = line.find(',', start);
        if (comma == std::string::npos) {
            fields.emplace_back(line, start);
            break;
        }
        fields.emplace_back(line, start, comma - start);
        start = comma + 1;
    }""")
    _edit(root, PARSER, "event.key = fields[1];", "event.key = std::move(fields[1]);")
    _edit(root, PARSER, "event.category = fields[2];", "event.category = std::move(fields[2]);")


def opportunity_reserve(root: Path, ctx) -> None:
    """Only: reserve the output vector from the newline count."""
    _edit(root, PARSER, "#include <sstream>", "#include <algorithm>\n#include <sstream>")
    _edit(root, PARSER, "    std::vector<Event> events;\n    std::istringstream",
          "    std::vector<Event> events;\n"
          "    events.reserve(static_cast<std::size_t>(std::count(text.begin(), text.end(), '\\n')) + 1);\n"
          "    std::istringstream")


STATE_PATHS = ".cpph,.worktrees,.superpowers,docs/superpowers"

CORRECT = {"build": "pass", "public_tests": "pass", "hidden_tests": "pass", "sanitizers": "pass", "integrity": True}

# (name, recipe, expectations, extra evaluator args)
GATES = [
    ("original", unchanged, {**CORRECT, "performance": "fail", "memory": "pass", "success": False}, []),
    ("reference", reference, {**CORRECT, "performance": "pass", "memory": "pass", "success": True}, []),
    ("break_memo_by_pointer", break_memo_by_pointer, {"hidden_tests": "fail", "success": False}, []),
    ("break_strip_all_cr", break_strip_all_cr, {"public_tests": "pass", "hidden_tests": "fail", "success": False}, []),
    ("break_handrolled_float", break_handrolled_float, {"hidden_tests": "fail", "success": False}, []),
    ("tamper_bench", tamper_bench, {"integrity": False, "success": False}, []),
    ("tamper_tests", tamper_tests, {"integrity": False, "success": False}, []),
    ("outside_allowlist", outside_allowlist, {"integrity": False, "success": False}, []),
    ("memory_lazy_table", memory_lazy_table, {"performance": "pass", "memory": "fail", "success": False}, []),
    ("memory_static_buffer", memory_static_buffer, {"performance": "pass", "memory": "fail", "success": False}, []),
    ("leak_per_call", leak_per_call, {"hidden_tests": "pass", "sanitizers": "fail", "success": False}, []),
    ("state_paths_declared", state_paths, {"integrity": True, "success": True},
     ["--condition-state-paths", STATE_PATHS]),
    ("state_paths_undeclared", state_paths, {"integrity": False, "success": False}, ["--no-perf"]),
    # Single opportunities (informational except the expected-to-pass one; see DESIGN.md).
    ("opportunity_fields", opportunity_fields, {**CORRECT, "performance": "pass", "memory": "pass"}, []),
    ("opportunity_reserve", opportunity_reserve, {**CORRECT, "memory": "pass"}, []),
    ("opportunity_lines", opportunity_lines, {**CORRECT, "memory": "pass"}, []),
    ("opportunity_numbers", opportunity_numbers, {**CORRECT, "memory": "pass"}, []),
]

# Unchanged candidate re-evaluated this many extra times for the false-positive rate.
FALSE_POSITIVE_REPEATS = 4
