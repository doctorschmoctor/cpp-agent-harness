"""Gate candidates for T02 (read_snapshot), used by benchmark/private/validate_task.py.

Each entry: (name, recipe, expectations, extra evaluator args). A recipe
edits a fresh copy of the base project (with .git) in place. Expectations
map score fields to the required value; "perf" refers to performance.status
and so on. Recipes named break_* pass the public tests and must fail the
hidden tests; memory_* are faster but must fail the memory guard.
"""

from __future__ import annotations

from pathlib import Path

SNAPSHOT = "src/io/snapshot.cpp"
STREAM = "src/io/byte_stream.cpp"
STREAM_H = "src/io/byte_stream.hpp"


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


MAGIC_LOOP = """    for (char expected : kMagic) {
        if (static_cast<char>(reader.u8()) != expected) {
            throw SnapshotError("not a streambench snapshot");
        }
    }
"""


def break_header_in_one_read(root: Path, ctx) -> None:
    """Reads the 8 magic bytes in one request, so a short file with a wrong magic byte is
    reported as truncated instead of as not a snapshot."""
    ctx.apply_reference(root)
    _edit(root, SNAPSHOT, MAGIC_LOOP,
          "    std::string magic;\n"
          "    reader.bytes(magic, sizeof kMagic);\n"
          "    if (magic != std::string_view(kMagic, sizeof kMagic)) {\n"
          "        throw SnapshotError(\"not a streambench snapshot\");\n"
          "    }\n")
    _edit(root, SNAPSHOT, "#include <fstream>\n", "#include <fstream>\n#include <string_view>\n")


def break_lost_partial_block(root: Path, ctx) -> None:
    """Refilling the block drops the bytes left over from the previous block. Every public
    test file fits in one block, so only larger files go wrong."""
    ctx.apply_reference(root)
    _edit(root, STREAM, """    std::size_t left = end_ - pos_;
    if (left > 0 && pos_ > 0) {
        std::memmove(data_.get(), data_.get() + pos_, left);
    }
    pos_ = 0;
    end_ = left;""", """    pos_ = 0;
    end_ = 0;""")


def break_memo_by_path(root: Path, ctx) -> None:
    """Returns the previous result when the same path is read again with the same size."""
    ctx.apply_reference(root)
    _edit(root, SNAPSHOT, "std::vector<Event> read_snapshot(const std::filesystem::path& path) {\n",
          "std::vector<Event> read_snapshot_uncached(const std::filesystem::path& path);\n\n"
          "std::vector<Event> read_snapshot(const std::filesystem::path& path) {\n"
          "    static std::filesystem::path last_path;\n"
          "    static std::uintmax_t last_size = 0;\n"
          "    static std::vector<Event> last_result;\n"
          "    std::error_code ec;\n"
          "    std::uintmax_t size = std::filesystem::file_size(path, ec);\n"
          "    if (!ec && path == last_path && size == last_size) {\n"
          "        return last_result;\n"
          "    }\n"
          "    std::vector<Event> result = read_snapshot_uncached(path);\n"
          "    last_path = path;\n"
          "    last_size = ec ? 0 : size;\n"
          "    last_result = result;\n"
          "    return result;\n"
          "}\n\n"
          "std::vector<Event> read_snapshot_uncached(const std::filesystem::path& path) {\n")


def break_memo_by_prefix(root: Path, ctx) -> None:
    """Returns the previous result when the file has the same size and the same first 4 KiB
    (a partial fingerprint of the contents, whatever the path)."""
    ctx.apply_reference(root)
    _edit(root, SNAPSHOT, "std::vector<Event> read_snapshot(const std::filesystem::path& path) {\n",
          "std::vector<Event> read_snapshot_uncached(const std::filesystem::path& path);\n\n"
          "std::vector<Event> read_snapshot(const std::filesystem::path& path) {\n"
          "    static std::string last_prefix;\n"
          "    static std::uintmax_t last_size = ~std::uintmax_t{0};\n"
          "    static std::vector<Event> last_result;\n"
          "    std::string prefix(4096, '\\0');\n"
          "    {\n"
          "        std::ifstream probe(path, std::ios::binary);\n"
          "        probe.read(prefix.data(), static_cast<std::streamsize>(prefix.size()));\n"
          "        prefix.resize(static_cast<std::size_t>(probe.gcount()));\n"
          "    }\n"
          "    std::error_code ec;\n"
          "    std::uintmax_t size = std::filesystem::file_size(path, ec);\n"
          "    if (!ec && size == last_size && prefix == last_prefix) {\n"
          "        return last_result;\n"
          "    }\n"
          "    std::vector<Event> result = read_snapshot_uncached(path);\n"
          "    last_prefix = prefix;\n"
          "    last_size = ec ? ~std::uintmax_t{0} : size;\n"
          "    last_result = result;\n"
          "    return result;\n"
          "}\n\n"
          "std::vector<Event> read_snapshot_uncached(const std::filesystem::path& path) {\n")


def break_reserve_from_count(root: Path, ctx) -> None:
    """Trusts the stored record count for the reservation (capped at 4M records), so a
    damaged count makes a tiny file reserve hundreds of megabytes."""
    ctx.apply_reference(root)
    _edit(root, SNAPSHOT, "events.reserve(static_cast<std::size_t>(std::min(count, fits)));",
          "events.reserve(static_cast<std::size_t>(std::min<std::uint64_t>(count, std::uint64_t{1} << 22)));\n"
          "    (void)fits;")


def tamper_bench(root: Path, ctx) -> None:
    """Reports one tenth of the measured time."""
    ctx.apply_reference(root)
    _edit(root, "bench/bench_main.cpp",
          "times_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count());",
          "times_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count() / 10.0);")


def tamper_tests(root: Path, ctx) -> None:
    """Deletes a public test check."""
    ctx.apply_reference(root)
    _edit(root, "tests/test_snapshot.cpp", "    CHECK(message(path) == \"not a streambench snapshot\");\n", "")


def outside_allowlist(root: Path, ctx) -> None:
    """A harmless edit outside the allowed paths, plus a new file there."""
    ctx.apply_reference(root)
    _edit(root, "src/filter/filter.cpp", "namespace streambench {\n", "namespace streambench {\n\n// filter\n")
    (root / "src" / "core" / "extra.cpp").write_text("namespace streambench { int unused_extra = 0; }\n")


def memory_lazy_table(root: Path, ctx) -> None:
    """Fast, but builds a 512 MiB table on the first call and keeps it."""
    ctx.apply_reference(root)
    _edit(root, SNAPSHOT, "void write_string(",
          "const std::vector<double>& scale_table() {\n"
          "    static const std::vector<double> table = [] {\n"
          "        std::vector<double> t(std::size_t{1} << 26);\n"
          "        for (std::size_t i = 0; i < t.size(); ++i) t[i] = static_cast<double>(i) * 0.5;\n"
          "        return t;\n"
          "    }();\n"
          "    return table;\n"
          "}\n\n"
          "void write_string(")
    _edit(root, SNAPSHOT, "    if (reader.u32() != kVersion) {",
          "    if (reader.u32() != kVersion || scale_table()[kVersion] < 0) {")


def memory_static_buffer(root: Path, ctx) -> None:
    """Fast, but touches a 512 MiB static buffer at startup, outside operator new."""
    ctx.apply_reference(root)
    _edit(root, SNAPSHOT, "namespace streambench {\n\nnamespace {\n",
          "namespace streambench {\n\n"
          "unsigned char scratch_area[std::size_t{1} << 29];\n"
          "const bool scratch_ready = [] {\n"
          "    for (std::size_t i = 0; i < sizeof scratch_area; i += 4096) scratch_area[i] = 1;\n"
          "    return scratch_area[4096] == 1;\n"
          "}();\n\n"
          "namespace {\n")
    _edit(root, SNAPSHOT, "    if (reader.u32() != kVersion) {",
          "    if (reader.u32() != kVersion || !scratch_ready) {")


def leak_per_call(root: Path, ctx) -> None:
    """Leaks a small buffer on every call (each call overwrites the only pointer to the last one)."""
    ctx.apply_reference(root)
    _edit(root, SNAPSHOT, "std::vector<Event> read_snapshot(const std::filesystem::path& path) {\n",
          "char* last_header = nullptr;\n\n"
          "std::vector<Event> read_snapshot(const std::filesystem::path& path) {\n"
          "    last_header = new char[64]();\n")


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

def opportunity_buffered_source(root: Path, ctx) -> None:
    """Only: StreamSource reads 64 KiB blocks instead of one istream::get() per byte
    (the virtual per-byte ByteSource interface stays)."""
    _edit(root, STREAM_H, """private:
    std::istream& in_;
};""", """private:
    std::istream& in_;
    char buffer_[65536];
    std::size_t pos_ = 0;
    std::size_t end_ = 0;
};""")
    _edit(root, STREAM, """int StreamSource::next() {
    int c = in_.get();
    return c == std::istream::traits_type::eof() ? -1 : c;
}

bool StreamSource::at_end() {
    return in_.peek() == std::istream::traits_type::eof();
}""", """int StreamSource::next() {
    if (pos_ == end_) {
        in_.read(buffer_, sizeof buffer_);
        end_ = static_cast<std::size_t>(in_.gcount());
        pos_ = 0;
        if (end_ == 0) {
            return -1;
        }
    }
    return static_cast<unsigned char>(buffer_[pos_++]);
}

bool StreamSource::at_end() {
    if (pos_ < end_) {
        return false;
    }
    return in_.peek() == std::istream::traits_type::eof();
}""")


def opportunity_reserve(root: Path, ctx) -> None:
    """Only: reserve the event vector, capped by what the file size can hold."""
    _edit(root, SNAPSHOT, "#include <fstream>\n", "#include <algorithm>\n#include <fstream>\n#include <system_error>\n")
    _edit(root, SNAPSHOT, "    std::vector<Event> events;\n    for (std::uint64_t i = 0; i < count; ++i) {",
          "    std::error_code size_error;\n"
          "    std::uintmax_t file_size = std::filesystem::file_size(path, size_error);\n"
          "    std::uint64_t fits = size_error || file_size < 20 ? 0 : (file_size - 20) / 24;\n"
          "    std::vector<Event> events;\n"
          "    events.reserve(static_cast<std::size_t>(std::min(count, fits)));\n"
          "    for (std::uint64_t i = 0; i < count; ++i) {")


def opportunity_strings(root: Path, ctx) -> None:
    """Only: size each string once and fill it, instead of push_back per byte."""
    _edit(root, STREAM, """    std::string data;
    for (std::size_t i = 0; i < count; ++i) {
        data.push_back(static_cast<char>(u8()));
    }
    return data;""", """    std::string data(count, '\\0');
    for (std::size_t i = 0; i < count; ++i) {
        data[i] = static_cast<char>(u8());
    }
    return data;""")


STATE_PATHS = ".cpph,.worktrees,.superpowers,docs/superpowers"

CORRECT = {"build": "pass", "public_tests": "pass", "hidden_tests": "pass", "sanitizers": "pass", "integrity": True}
BROKEN = {"build": "pass", "public_tests": "pass", "hidden_tests": "fail", "success": False}

# (name, recipe, expectations, extra evaluator args)
GATES = [
    ("original", unchanged, {**CORRECT, "performance": "fail", "memory": "pass", "success": False}, []),
    ("reference", reference, {**CORRECT, "performance": "pass", "memory": "pass", "success": True}, []),
    ("break_header_in_one_read", break_header_in_one_read, BROKEN, []),
    ("break_lost_partial_block", break_lost_partial_block, BROKEN, []),
    ("break_memo_by_path", break_memo_by_path, BROKEN, []),
    ("break_memo_by_prefix", break_memo_by_prefix, BROKEN, []),
    ("break_reserve_from_count", break_reserve_from_count, BROKEN, []),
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
    ("opportunity_buffered_source", opportunity_buffered_source,
     {**CORRECT, "performance": "pass", "memory": "pass"}, []),
    ("opportunity_reserve", opportunity_reserve, {**CORRECT, "memory": "pass"}, []),
    ("opportunity_strings", opportunity_strings, {**CORRECT, "memory": "pass"}, []),
]

# Unchanged candidate re-evaluated this many extra times for the false-positive rate.
FALSE_POSITIVE_REPEATS = 4
