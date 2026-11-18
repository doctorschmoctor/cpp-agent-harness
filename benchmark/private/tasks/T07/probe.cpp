// Hidden-test probe for sort_events and event_before. Reads a bundle of
// cases and writes one canonical result block per case.
//
// usage: probe <bundle> <output>
// bundle: repeated "<name>\n<op>\n<count>\n<records>\n", where op is S (sort
// a fresh vector with sort_events), R (overwrite one persistent vector in
// place with the events, then sort it), or C (event_before on consecutive
// pairs), and each record is little-endian: i64 timestamp, u32 key length, key bytes,
// u32 category length, category bytes, u64 value bits, u32 flags.
//
// With PROBE_TRACK_HEAP (and bench/alloc_tracker.cpp linked in), each case
// also reports whether heap memory stayed allocated after the case's events
// were destroyed.

#include <cinttypes>
#include <cstdio>
#include <cstring>
#include <exception>
#include <fstream>
#include <sstream>
#include <string>
#include <vector>

#include "streambench/event.hpp"
#include "streambench/order.hpp"

#ifdef PROBE_TRACK_HEAP
#include "alloc_tracker.hpp"
#endif

namespace {

[[maybe_unused]] constexpr std::size_t kRetainedTolerance = 64 * 1024;

struct Reader {
    const std::string& data;
    std::size_t pos = 0;

    std::uint64_t le(int bytes) {
        std::uint64_t v = 0;
        for (int i = 0; i < bytes; ++i) {
            v |= static_cast<std::uint64_t>(static_cast<unsigned char>(data[pos + i])) << (8 * i);
        }
        pos += bytes;
        return v;
    }
    std::string str() {
        std::size_t n = le(4);
        std::string s = data.substr(pos, n);
        pos += n;
        return s;
    }
    std::string line() {
        std::size_t nl = data.find('\n', pos);
        std::string s = data.substr(pos, nl - pos);
        pos = nl + 1;
        return s;
    }
};

void print_hex(std::FILE* out, const std::string& bytes) {
    static const char digits[] = "0123456789abcdef";
    for (unsigned char c : bytes) {
        std::fputc(digits[c >> 4], out);
        std::fputc(digits[c & 15], out);
    }
}

void print_event(std::FILE* out, const streambench::Event& e) {
    std::uint64_t bits;
    std::memcpy(&bits, &e.value, sizeof bits);
    std::fprintf(out, "%" PRId64 "\t", e.timestamp);
    print_hex(out, e.key);
    std::fputc('\t', out);
    print_hex(out, e.category);
    std::fprintf(out, "\t%016" PRIx64 "\t%" PRIu32 "\n", bits, e.flags);
}

std::size_t live_bytes() {
#ifdef PROBE_TRACK_HEAP
    return bench::alloc_snapshot().live;
#else
    return 0;
#endif
}

// Makes dst equal to src element by element, reusing dst's buffer and strings.
void overwrite(std::vector<streambench::Event>& dst, const std::vector<streambench::Event>& src) {
    dst.resize(src.size());
    for (std::size_t i = 0; i < src.size(); ++i) {
        dst[i].timestamp = src[i].timestamp;
        dst[i].key.assign(src[i].key);
        dst[i].category.assign(src[i].category);
        dst[i].value = src[i].value;
        dst[i].flags = src[i].flags;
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

    // Persistent input for "R" cases: rewritten in place (same object, same
    // buffer while the size allows) before each call.
    std::vector<streambench::Event> held;
    Reader r{bundle};
    while (r.pos < bundle.size()) {
        std::string name = r.line();
        std::string op = r.line();
        std::size_t count = std::stoull(r.line());
        std::fprintf(out, "CASE %s\n", name.c_str());
        std::size_t retained = 0;
        try {
            [[maybe_unused]] std::size_t live_case = live_bytes();
            std::vector<streambench::Event> incoming;
            incoming.reserve(count);
            for (std::size_t i = 0; i < count; ++i) {
                streambench::Event e;
                e.timestamp = static_cast<std::int64_t>(r.le(8));
                e.key = r.str();
                e.category = r.str();
                std::uint64_t bits = r.le(8);
                std::memcpy(&e.value, &bits, sizeof bits);
                e.flags = static_cast<std::uint32_t>(r.le(4));
                incoming.push_back(std::move(e));
            }
            r.pos += 1;  // record terminator
            std::vector<streambench::Event>* target = &incoming;
            if (op == "R") {
                overwrite(held, incoming);
                std::vector<streambench::Event>().swap(incoming);
                target = &held;
            }
            const std::size_t live_before = live_bytes();
            const std::size_t cap_before = target->capacity();
            if (op == "C") {
                const std::vector<streambench::Event>& pairs = *target;
                std::fprintf(out, "CMP ");
                for (std::size_t i = 0; i + 1 < pairs.size(); i += 2) {
                    std::fputc(streambench::event_before(pairs[i], pairs[i + 1]) ? '1' : '0', out);
                }
                std::fputc('\n', out);
            } else {
                streambench::sort_events(*target);
                std::fprintf(out, "OK %zu\n", target->size());
                for (const auto& e : *target) print_event(out, e);
            }
            if (op == "R") {
                // Heap still held after the call beyond any growth of the caller's own vector.
                const std::size_t grown = target->capacity() > cap_before
                                              ? (target->capacity() - cap_before) * sizeof(streambench::Event)
                                              : 0;
                const std::size_t after = live_bytes();
                retained = after > live_before + grown ? after - live_before - grown : 0;
            } else {
                std::vector<streambench::Event>().swap(incoming);
                const std::size_t after = live_bytes();
                retained = after > live_case ? after - live_case : 0;
            }
        } catch (const std::exception& e) {
            std::fprintf(out, "EXC %s\n", e.what());
        }
#ifdef PROBE_TRACK_HEAP
        if (retained <= kRetainedTolerance) {
            std::fprintf(out, "RETAINED ok\n");
        } else {
            std::fprintf(out, "RETAINED %zu\n", retained);
        }
#else
        (void)retained;
        std::fprintf(out, "RETAINED n/a\n");
#endif
    }
    std::fclose(out);
    return 0;
}
