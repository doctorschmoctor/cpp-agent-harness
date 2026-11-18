// Hidden-test probe for parse_events. Reads a bundle of cases and writes one
// canonical result block per case. Every case is parsed from a view into a
// reused buffer that continues past the view with more record-like bytes.
//
// usage: probe <bundle> <output>
// bundle: repeated "<name>\n<length>\n<bytes>\n"
//
// With PROBE_TRACK_HEAP (and bench/alloc_tracker.cpp linked in), each case
// also reports whether heap memory stayed allocated after the call returned
// and its result was destroyed.

#include <cinttypes>
#include <cstdio>
#include <cstring>
#include <exception>
#include <fstream>
#include <sstream>
#include <string>
#include <string_view>

#include "streambench/parse.hpp"

#ifdef PROBE_TRACK_HEAP
#include "alloc_tracker.hpp"
#endif

namespace {

[[maybe_unused]] constexpr std::size_t kRetainedTolerance = 64 * 1024;

void print_hex(std::FILE* out, const std::string& bytes) {
    static const char digits[] = "0123456789abcdef";
    for (unsigned char c : bytes) {
        std::fputc(digits[c >> 4], out);
        std::fputc(digits[c & 15], out);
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

    const std::string guard = "7\n1,guard,guard,1,0\n";
    std::string buffer;
    std::size_t pos = 0;
    while (pos < bundle.size()) {
        std::size_t nl = bundle.find('\n', pos);
        std::string name = bundle.substr(pos, nl - pos);
        std::size_t nl2 = bundle.find('\n', nl + 1);
        std::size_t length = std::stoull(bundle.substr(nl + 1, nl2 - nl - 1));
        std::size_t start = nl2 + 1;
        pos = start + length + 1;

        buffer.assign(bundle, start, length);
        buffer += guard;
        std::string_view view(buffer.data(), length);

        std::fprintf(out, "CASE %s\n", name.c_str());
#ifdef PROBE_TRACK_HEAP
        const std::size_t live_before = bench::alloc_snapshot().live;
#endif
        try {
            auto events = streambench::parse_events(view);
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
        } catch (const streambench::ParseError& e) {
            std::fprintf(out, "ERR %zu\n", e.line());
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
