// Hidden-test probe for dedup_events. Reads a bundle of
// cases and writes one canonical result block per case.
//
// usage: probe <bundle> <output>
// bundle: repeated "<name>\n<op>\n<count>\n<records>\n", where op is D
// (dedup_events on a fresh vector) or R (overwrite one persistent vector in
// place with the events, then dedup_events on it), and each record is
// little-endian: i64 timestamp, u32 key length, key bytes,
// u32 category length, category bytes, u64 value bits, u32 flags.
//
// With PROBE_TRACK_HEAP (and bench/alloc_tracker.cpp linked in), each case
// also reports whether heap memory stayed allocated after the case's events
// and the result were destroyed. Every case also checks that the input was
// left unchanged.

#include <cinttypes>
#include <cstdio>
#include <cstring>
#include <exception>
#include <fstream>
#include <sstream>
#include <string>
#include <vector>

#include "streambench/dedup.hpp"
#include "streambench/event.hpp"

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

bool same_bits(const std::vector<streambench::Event>& a, const std::vector<streambench::Event>& b) {
    if (a.size() != b.size()) return false;
    for (std::size_t i = 0; i < a.size(); ++i) {
        if (a[i].timestamp != b[i].timestamp || a[i].key != b[i].key || a[i].category != b[i].category ||
            std::memcmp(&a[i].value, &b[i].value, sizeof(double)) != 0 || a[i].flags != b[i].flags) {
            return false;
        }
    }
    return true;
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
            const std::vector<streambench::Event> original = *target;
            const std::vector<streambench::Event>& input = *target;
            const std::size_t live_before = live_bytes();
            {
                std::vector<streambench::Event> unique = streambench::dedup_events(input);
                std::fprintf(out, "OK %zu\n", unique.size());
                for (const auto& e : unique) print_event(out, e);
            }
            const std::size_t after = live_bytes();
            retained = after > live_before ? after - live_before : 0;
            std::fprintf(out, same_bits(original, *target) ? "INPUT ok\n" : "INPUT changed\n");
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
