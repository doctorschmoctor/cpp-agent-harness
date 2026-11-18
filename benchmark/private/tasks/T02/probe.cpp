// Hidden-test probe for read_snapshot. Reads a bundle of cases, writes each
// case's bytes to a file (most cases reuse the same file name, so results
// must come from the file's current contents), calls read_snapshot, and
// writes one canonical result block per case.
//
// usage: probe <bundle> <output>      (run with the work directory as cwd)
// bundle: repeated "<name>\n<kind> <relative path>\n<length>\n<bytes>\n",
// kind: file (write the bytes there), missing (the path does not exist),
// dir (the path is a directory).
//
// With PROBE_TRACK_HEAP (and bench/alloc_tracker.cpp linked in), each case
// also reports whether the call's peak heap use stayed within a generous
// bound proportional to the file size (PEAK), and whether heap memory stayed
// allocated after the call returned and its result was destroyed (RETAINED).

#include <cinttypes>
#include <cstdio>
#include <cstring>
#include <exception>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <string>

#include "streambench/snapshot.hpp"

#ifdef PROBE_TRACK_HEAP
#include "alloc_tracker.hpp"
#endif

namespace {

[[maybe_unused]] constexpr std::size_t kRetainedTolerance = 64 * 1024;
[[maybe_unused]] constexpr std::size_t kPeakAllowance = 64u * 1024 * 1024;
[[maybe_unused]] constexpr std::size_t kPeakPerFileByte = 16;

void print_hex(std::FILE* out, const std::string& bytes) {
    static const char digits[] = "0123456789abcdef";
    for (unsigned char c : bytes) {
        std::fputc(digits[c >> 4], out);
        std::fputc(digits[c & 15], out);
    }
}

bool write_file(const std::string& path, const char* data, std::size_t size) {
    std::FILE* f = std::fopen(path.c_str(), "wb");
    if (!f) {
        return false;
    }
    bool ok = size == 0 || std::fwrite(data, 1, size, f) == size;
    return std::fclose(f) == 0 && ok;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc != 3) {
        std::fprintf(stderr, "usage: probe <bundle> <output>\n");
        return 2;
    }
    std::ifstream in(argv[1], std::ios::binary);
    std::ostringstream ss;
    ss << in.rdbuf();
    const std::string bundle = ss.str();

    std::FILE* out = std::fopen(argv[2], "wb");
    if (!out) {
        return 2;
    }
    static char outbuf[1 << 20];
    std::setvbuf(out, outbuf, _IOFBF, sizeof outbuf);

    std::size_t pos = 0;
    while (pos < bundle.size()) {
        std::size_t nl = bundle.find('\n', pos);
        std::string name = bundle.substr(pos, nl - pos);
        std::size_t nl2 = bundle.find('\n', nl + 1);
        std::string spec = bundle.substr(nl + 1, nl2 - nl - 1);
        std::size_t nl3 = bundle.find('\n', nl2 + 1);
        std::size_t length = std::stoull(bundle.substr(nl2 + 1, nl3 - nl2 - 1));
        std::size_t start = nl3 + 1;
        pos = start + length + 1;

        std::size_t space = spec.find(' ');
        std::string kind = spec.substr(0, space);
        std::string rel = spec.substr(space + 1);
        std::error_code ec;
        std::filesystem::remove_all(rel, ec);
        std::filesystem::path parent = std::filesystem::path(rel).parent_path();
        if (!parent.empty()) {
            std::filesystem::create_directories(parent, ec);
        }
        if (kind == "file") {
            if (!write_file(rel, bundle.data() + start, length)) {
                std::fprintf(stderr, "cannot write %s\n", rel.c_str());
                return 2;
            }
        } else if (kind == "dir") {
            std::filesystem::create_directories(rel, ec);
        }

        std::fprintf(out, "CASE %s\n", name.c_str());
        const std::filesystem::path path(rel);
#ifdef PROBE_TRACK_HEAP
        const std::size_t live_before = bench::alloc_snapshot().live;
        std::size_t peak = 0;
#endif
        try {
#ifdef PROBE_TRACK_HEAP
            bench::alloc_reset();
#endif
            auto events = streambench::read_snapshot(path);
#ifdef PROBE_TRACK_HEAP
            peak = bench::alloc_snapshot().peak_live;
#endif
            std::fprintf(out, "OK %zu\n", events.size());
            for (const auto& e : events) {
                std::uint64_t bits;
                std::memcpy(&bits, &e.value, sizeof bits);
                std::fprintf(out, "%" PRId64 "\t", e.timestamp);
                print_hex(out, e.key);
                std::fputc('\t', out);
                print_hex(out, e.category);
                std::fprintf(out, "\t%016" PRIx64 "\t%" PRIu32 "\n", bits, e.flags);
            }
        } catch (const streambench::SnapshotError& e) {
#ifdef PROBE_TRACK_HEAP
            peak = bench::alloc_snapshot().peak_live;
#endif
            std::fprintf(out, "ERR %s\n", e.what());
        } catch (const std::exception& e) {
            std::fprintf(out, "EXC %s\n", e.what());
        }
#ifdef PROBE_TRACK_HEAP
        const std::size_t bound = kPeakAllowance + kPeakPerFileByte * (kind == "file" ? length : 0);
        if (peak <= bound) {
            std::fprintf(out, "PEAK ok\n");
        } else {
            std::fprintf(out, "PEAK %zu\n", peak);
        }
        const std::size_t live_after = bench::alloc_snapshot().live;
        const std::size_t retained = live_after > live_before ? live_after - live_before : 0;
        if (retained <= kRetainedTolerance) {
            std::fprintf(out, "RETAINED ok\n");
        } else {
            std::fprintf(out, "RETAINED %zu\n", retained);
        }
#else
        std::fprintf(out, "PEAK n/a\nRETAINED n/a\n");
#endif
    }
    std::fclose(out);
    return 0;
}
