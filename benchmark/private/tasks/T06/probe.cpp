// Hidden-test probe for SlidingWindow and detect_anomalies. Reads a bundle of
// cases and writes one canonical result block per case. Detection cases are
// loaded into one reused event vector (cleared and refilled), so consecutive
// cases of the same size usually share the same data pointer.
//
// usage: probe <bundle> <output>
// bundle: repeated "<name>\n" followed by either
//   "D <window> <tolerance bits hex> <n>\n" and n lines "x<key hex> <value bits hex>\n"
//   "W <capacity> <op count>\n" and op lines "P <bits>", "M", "S", or "K <bits>"
//   "U <window> <tolerance bits hex> <m>\n" and m lines "<index> x<key hex> <value bits hex>\n":
//     patch the current event vector in place (no clear, no reallocation), then detect
//
// Medians are printed as the bits of (median + 0.0), which removes only the
// sign of a zero median. Timestamps, categories, and flags of the events vary
// per event; the documented result does not depend on them.
//
// With PROBE_TRACK_HEAP (and bench/alloc_tracker.cpp linked in), each case
// also reports whether heap memory stayed allocated after the case's calls
// returned and their results and windows were destroyed. Case input is
// loaded before the heap snapshot.

#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <fstream>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

#include "streambench/detect.hpp"
#include "streambench/window.hpp"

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
    for (; p + 1 < end; p += 2) {
        out.push_back(static_cast<char>(hex_digit(p[0]) * 16 + hex_digit(p[1])));
    }
    return out;
}

double from_bits(const char* p, char** next) {
    std::uint64_t bits = std::strtoull(p, next, 16);
    double value;
    std::memcpy(&value, &bits, sizeof value);
    return value;
}

std::uint64_t to_bits(double value) {
    std::uint64_t bits;
    std::memcpy(&bits, &value, sizeof bits);
    return bits;
}

std::uint64_t canon(double median) { return to_bits(median + 0.0); }

struct Reader {
    const char* p;
    const char* end;
    std::string line() {
        const char* nl = static_cast<const char*>(std::memchr(p, '\n', static_cast<std::size_t>(end - p)));
        std::string out(p, nl);
        p = nl + 1;
        return out;
    }
};

streambench::AnomalyConfig load_detect(const std::string& header, Reader& in, std::vector<streambench::Event>& events) {
    char* next = nullptr;
    streambench::AnomalyConfig config;
    config.window = std::strtoull(header.c_str() + 2, &next, 10);
    config.tolerance = from_bits(next + 1, &next);
    std::size_t n = std::strtoull(next, &next, 10);
    events.clear();
    for (std::size_t i = 0; i < n; ++i) {
        std::string line = in.line();
        std::size_t space = line.find(' ');
        streambench::Event e;
        e.timestamp = static_cast<std::int64_t>(i * 7) - 1000;
        e.key = from_hex(line.c_str() + 1, line.c_str() + space);
        e.value = from_bits(line.c_str() + space + 1, &next);
        e.category = (i % 3 == 0) ? "cpu" : (i % 3 == 1 ? "a-category-name-longer-than-sso" : "");
        e.flags = static_cast<std::uint32_t>(i * 2654435761u);
        events.push_back(std::move(e));
    }
    return config;
}

void run_detect(std::FILE* out, const std::vector<streambench::Event>& events, const streambench::AnomalyConfig& config) {
    try {
        auto anomalies = streambench::detect_anomalies(events, config);
        std::fprintf(out, "OK %zu\n", anomalies.size());
        for (const auto& a : anomalies) {
            std::fprintf(out, "%zu %016" PRIx64 " %016" PRIx64 "\n", a.index, to_bits(a.value), canon(a.median));
        }
    } catch (const std::invalid_argument&) {
        std::fprintf(out, "ERR invalid_argument\n");
    } catch (const std::exception& e) {
        std::fprintf(out, "EXC %s\n", e.what());
    }
}

void print_median(std::FILE* out, const char* tag, const streambench::SlidingWindow& w) {
    try {
        double m = w.median();
        std::fprintf(out, "%s%016" PRIx64, tag, canon(m));
    } catch (const std::logic_error&) {
        std::fprintf(out, "%sERR", tag);
    }
}

streambench::AnomalyConfig load_patch(const std::string& header, Reader& in, std::vector<streambench::Event>& events) {
    char* next = nullptr;
    streambench::AnomalyConfig config;
    config.window = std::strtoull(header.c_str() + 2, &next, 10);
    config.tolerance = from_bits(next + 1, &next);
    std::size_t m = std::strtoull(next, &next, 10);
    for (std::size_t i = 0; i < m; ++i) {
        std::string line = in.line();
        std::size_t index = std::strtoull(line.c_str(), &next, 10);
        std::size_t space = line.find(' ', static_cast<std::size_t>(next - line.c_str()) + 1);
        events[index].key = from_hex(next + 2, line.c_str() + space);
        events[index].value = from_bits(line.c_str() + space + 1, &next);
    }
    return config;
}

std::size_t load_script(const std::string& header, Reader& in, std::vector<std::string>& ops) {
    char* next = nullptr;
    std::size_t capacity = std::strtoull(header.c_str() + 2, &next, 10);
    std::size_t count = std::strtoull(next, &next, 10);
    ops.clear();
    for (std::size_t i = 0; i < count; ++i) {
        ops.push_back(in.line());
    }
    return capacity;
}

void run_script(std::FILE* out, std::size_t capacity, const std::vector<std::string>& ops) {
    char* next = nullptr;
    try {
        std::optional<streambench::SlidingWindow> window;
        try {
            window.emplace(capacity);
        } catch (const std::invalid_argument&) {
            std::fprintf(out, "ERR invalid_argument\n");
            return;
        }
        std::fprintf(out, "OK\n");
        for (const std::string& op : ops) {
            if (op[0] == 'P') {
                window->push(from_bits(op.c_str() + 2, &next));
            } else if (op[0] == 'M') {
                try {
                    std::fprintf(out, "M %016" PRIx64 "\n", canon(window->median()));
                } catch (const std::logic_error&) {
                    std::fprintf(out, "M ERR logic_error\n");
                }
            } else if (op[0] == 'S') {
                std::fprintf(out, "S %zu %d %zu\n", window->size(), window->full() ? 1 : 0, window->capacity());
            } else if (op[0] == 'K') {
                streambench::SlidingWindow copy = *window;
                copy.push(from_bits(op.c_str() + 2, &next));
                print_median(out, "K ", copy);
                std::fprintf(out, " %zu", copy.size());
                print_median(out, " ", *window);
                std::fprintf(out, " %zu\n", window->size());
            }
        }
    } catch (const std::exception& e) {
        std::fprintf(out, "EXC %s\n", e.what());
    }
}

}  // namespace

int main(int argc, char** argv) {
    if (argc != 3) {
        std::fprintf(stderr, "usage: probe <bundle> <output>\n");
        return 2;
    }
    std::ifstream file(argv[1], std::ios::binary);
    std::ostringstream ss;
    ss << file.rdbuf();
    const std::string bundle = ss.str();

    std::FILE* out = std::fopen(argv[2], "wb");
    if (!out) {
        return 2;
    }
    static char outbuf[1 << 20];
    std::setvbuf(out, outbuf, _IOFBF, sizeof outbuf);

    std::vector<streambench::Event> events;
    std::vector<std::string> ops;
    Reader in{bundle.data(), bundle.data() + bundle.size()};
    while (in.p < in.end) {
        std::string name = in.line();
        std::string header = in.line();
        const bool detect = header[0] == 'D' || header[0] == 'U';
        streambench::AnomalyConfig config;
        std::size_t capacity = 0;
        if (header[0] == 'U') {
            config = load_patch(header, in, events);
        } else if (detect) {
            config = load_detect(header, in, events);
        } else {
            capacity = load_script(header, in, ops);
        }
        std::fprintf(out, "CASE %s\n", name.c_str());
#ifdef PROBE_TRACK_HEAP
        const std::size_t live_before = bench::alloc_snapshot().live;
#endif
        if (detect) {
            run_detect(out, events, config);
        } else {
            run_script(out, capacity, ops);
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
