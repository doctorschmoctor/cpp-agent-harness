// Hidden-test probe for summarize_by_key, group_by_key and summarize. Reads a
// bundle of cases and writes one canonical result block per case. All cases
// are decoded into one reused event vector, overwritten element by element,
// so cases of equal size share the same buffer address.
//
// usage: probe <bundle> <output>
// bundle: repeated "<name>\n<kind>\n<count>\n<records>\n", kind is
//   sum         summarize_by_key(events)
//   sum+groups  summarize_by_key(events), then group_by_key(events)
//   values      summarize(values of the events, in order)
// and each record is: i64 timestamp, u16 key length, key, u16 category
// length, category, u64 value bits, u32 flags (little-endian).
//
// With PROBE_TRACK_HEAP (and bench/alloc_tracker.cpp linked in), each case
// also reports whether heap memory stayed allocated after the calls returned
// and their results were destroyed.

#include <cinttypes>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <exception>
#include <fstream>
#include <sstream>
#include <string>
#include <vector>

#include "streambench/group.hpp"
#include "streambench/stats.hpp"

#ifdef PROBE_TRACK_HEAP
#include "alloc_tracker.hpp"
#endif

namespace {

[[maybe_unused]] constexpr std::size_t kRetainedTolerance = 64 * 1024;

struct Cursor {
    const std::string& data;
    std::size_t pos;

    std::uint64_t le(int width) {
        std::uint64_t v = 0;
        for (int i = 0; i < width; ++i) {
            v |= static_cast<std::uint64_t>(static_cast<unsigned char>(data[pos + i])) << (8 * i);
        }
        pos += width;
        return v;
    }
    std::string str() {
        std::size_t n = le(2);
        std::string s = data.substr(pos, n);
        pos += n;
        return s;
    }
};

std::uint64_t bits_of(double x) {
    std::uint64_t b;
    std::memcpy(&b, &x, sizeof b);
    return b;
}

void print_hex(std::FILE* out, const std::string& bytes) {
    static const char digits[] = "0123456789abcdef";
    for (unsigned char c : bytes) {
        std::fputc(digits[c >> 4], out);
        std::fputc(digits[c & 15], out);
    }
}

void print_arith(std::FILE* out, double x) {
    if (std::isnan(x)) {
        std::fputs("nan", out);
    } else {
        std::fprintf(out, "%016" PRIx64, bits_of(x));
    }
}

void print_summary(std::FILE* out, const streambench::Summary& s) {
    std::fprintf(out, "%zu\t", s.count);
    print_arith(out, s.sum);
    std::fprintf(out, "\t%016" PRIx64 "\t%016" PRIx64 "\t", bits_of(s.min), bits_of(s.max));
    print_arith(out, s.mean);
    std::fputc('\n', out);
}

void print_event(std::FILE* out, const streambench::Event& e) {
    std::fprintf(out, "%" PRId64 "\t", e.timestamp);
    print_hex(out, e.key);
    std::fputc('\t', out);
    print_hex(out, e.category);
    std::fprintf(out, "\t%016" PRIx64 "\t%" PRIu32 "\n", bits_of(e.value), e.flags);
}

void run_case(std::FILE* out, const std::string& kind, const std::vector<streambench::Event>& events) {
    if (kind == "values") {
        std::vector<double> values;
        values.reserve(events.size());
        for (const auto& e : events) {
            values.push_back(e.value);
        }
        streambench::Summary s = streambench::summarize(values);
        std::fputs("S ", out);
        print_summary(out, s);
        return;
    }
    {
        auto groups = streambench::summarize_by_key(events);
        std::fprintf(out, "G %zu\n", groups.size());
        for (const auto& g : groups) {
            print_hex(out, g.key);
            std::fputc('\t', out);
            print_summary(out, g.summary);
        }
    }
    if (kind == "sum+groups") {
        auto groups = streambench::group_by_key(events);
        std::fprintf(out, "E %zu\n", groups.size());
        for (const auto& [key, members] : groups) {
            print_hex(out, key);
            std::fprintf(out, "\t%zu\n", members.size());
            for (const auto& e : members) {
                print_event(out, e);
            }
        }
    }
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
    std::size_t pos = 0;
    while (pos < bundle.size()) {
        std::size_t nl = bundle.find('\n', pos);
        std::string name = bundle.substr(pos, nl - pos);
        std::size_t nl2 = bundle.find('\n', nl + 1);
        std::string kind = bundle.substr(nl + 1, nl2 - nl - 1);
        std::size_t nl3 = bundle.find('\n', nl2 + 1);
        std::size_t count = std::stoull(bundle.substr(nl2 + 1, nl3 - nl2 - 1));
        Cursor cur{bundle, nl3 + 1};
        events.resize(count);
        for (std::size_t i = 0; i < count; ++i) {
            streambench::Event& e = events[i];
            e.timestamp = static_cast<std::int64_t>(cur.le(8));
            e.key = cur.str();
            e.category = cur.str();
            std::uint64_t b = cur.le(8);
            std::memcpy(&e.value, &b, sizeof b);
            e.flags = static_cast<std::uint32_t>(cur.le(4));
        }
        pos = cur.pos + 1;

        std::fprintf(out, "CASE %s\n", name.c_str());
#ifdef PROBE_TRACK_HEAP
        const std::size_t live_before = bench::alloc_snapshot().live;
#endif
        try {
            run_case(out, kind, events);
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
