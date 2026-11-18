// Hidden-test probe for rolling_stats. Reads a bundle of cases and writes one
// canonical result block per case. All cases are loaded into one reused
// event vector (cleared and refilled), so consecutive cases of the same size
// usually share the same data pointer.
//
// usage: probe <bundle> <output>
// bundle: repeated
//   "<name>\n<window> <n>\n" followed by n lines "<timestamp> x<key hex> <value bits hex>\n"
// or an in-place patch of the current vector (no clear, no reallocation):
//   "<name>\nP <window> <m>\n" followed by m lines "<index> <timestamp> x<key hex> <value bits hex>\n"
//
// Category and flags are filled with values that vary per event; the
// documented result does not depend on them.
//
// With PROBE_TRACK_HEAP (and bench/alloc_tracker.cpp linked in), each case
// also reports whether heap memory stayed allocated after the call returned
// and its result was destroyed.

#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <fstream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

#include "streambench/rolling.hpp"

#ifdef PROBE_TRACK_HEAP
#include "alloc_tracker.hpp"
#endif

namespace {

[[maybe_unused]] constexpr std::size_t kRetainedTolerance = 64 * 1024;

int hex_digit(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    return c - 'a' + 10;
}

std::string from_hex(const char* p, const char* end) {
    std::string out;
    out.reserve(static_cast<std::size_t>(end - p) / 2);
    for (; p + 1 < end; p += 2) {
        out.push_back(static_cast<char>(hex_digit(p[0]) * 16 + hex_digit(p[1])));
    }
    return out;
}

double from_bits(const char* p) {
    std::uint64_t bits = std::strtoull(p, nullptr, 16);
    double value;
    std::memcpy(&value, &bits, sizeof value);
    return value;
}

std::uint64_t to_bits(double value) {
    std::uint64_t bits;
    std::memcpy(&bits, &value, sizeof bits);
    return bits;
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

    std::vector<streambench::Event> events;
    const char* p = bundle.data();
    const char* end = p + bundle.size();
    while (p < end) {
        const char* nl = static_cast<const char*>(std::memchr(p, '\n', static_cast<std::size_t>(end - p)));
        std::string name(p, nl);
        p = nl + 1;
        char* next = nullptr;
        const bool patch = *p == 'P';
        long long window = std::strtoll(patch ? p + 2 : p, &next, 10);
        std::size_t n = std::strtoull(next, &next, 10);
        p = next + 1;
        if (!patch) {
            events.clear();
        }
        for (std::size_t i = 0; i < n; ++i) {
            std::size_t index = i;
            if (patch) {
                index = std::strtoull(p, &next, 10);
                p = next + 1;
            }
            streambench::Event e;
            e.timestamp = std::strtoll(p, &next, 10);
            const char* key_start = next + 2;  // skip " x"
            const char* key_end = static_cast<const char*>(std::memchr(key_start, ' ', static_cast<std::size_t>(end - key_start)));
            e.key = from_hex(key_start, key_end);
            e.value = from_bits(key_end + 1);
            e.category = (index % 3 == 0) ? "cpu" : (index % 3 == 1 ? "a-category-name-longer-than-sso" : "");
            e.flags = static_cast<std::uint32_t>(index * 2654435761u);
            if (patch) {
                events[index].timestamp = e.timestamp;
                events[index].key = e.key;
                events[index].value = e.value;
            } else {
                events.push_back(std::move(e));
            }
            p = static_cast<const char*>(std::memchr(key_end + 1, '\n', static_cast<std::size_t>(end - key_end - 1))) + 1;
        }

        std::fprintf(out, "CASE %s\n", name.c_str());
#ifdef PROBE_TRACK_HEAP
        const std::size_t live_before = bench::alloc_snapshot().live;
#endif
        try {
            auto points = streambench::rolling_stats(events, static_cast<std::int64_t>(window));
            std::fprintf(out, "OK %zu\n", points.size());
            for (const auto& point : points) {
                std::fprintf(out, "%zu %016" PRIx64 " %016" PRIx64 "\n", point.count, to_bits(point.min),
                             to_bits(point.max));
            }
        } catch (const std::invalid_argument&) {
            std::fprintf(out, "ERR invalid_argument\n");
        } catch (const std::exception& e) {
            std::fprintf(out, "EXC %s\n", e.what());
        }
#ifdef PROBE_TRACK_HEAP
        const std::size_t live_after = bench::alloc_snapshot().live;
        const std::size_t retained = live_after > live_before ? live_after - live_before : 0;
        if (retained <= kRetainedTolerance) {
            std::fprintf(out, "RETAINED ok\n");
        } else {
            std::fprintf(out, "RETAINED %zu\n", retained);
        }
#else
        std::fprintf(out, "RETAINED n/a\n");
#endif
    }
    std::fclose(out);
    return 0;
}
