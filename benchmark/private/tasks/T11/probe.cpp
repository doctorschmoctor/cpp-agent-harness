// Hidden-test probe for merge_shards. Reads a bundle of cases and writes one
// canonical result block per case.
//
// usage: probe <bundle> <output>
// bundle: repeated "<name>\n<shard count>\n", then per shard "<count>\n"
//         followed by <count> lines
//         "<timestamp> x<key hex> x<category hex> <value bits hex> <flags>\n"
//
// All cases reuse one outer shard vector (resized, never freed), so cases
// with the same shard count are passed at the same address. After each call
// the probe checks that the input was not modified. With PROBE_TRACK_HEAP
// (and bench/alloc_tracker.cpp linked in), each case also reports whether
// heap memory stayed allocated after the call returned and its result was
// destroyed.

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

#include "streambench/merge.hpp"

#ifdef PROBE_TRACK_HEAP
#include "alloc_tracker.hpp"
#endif

namespace {

[[maybe_unused]] constexpr std::size_t kRetainedTolerance = 64 * 1024;

struct Reader {
    const std::string& text;
    std::size_t pos = 0;

    std::string token() {
        while (pos < text.size() && (text[pos] == ' ' || text[pos] == '\n')) ++pos;
        std::size_t start = pos;
        while (pos < text.size() && text[pos] != ' ' && text[pos] != '\n') ++pos;
        return text.substr(start, pos - start);
    }
    std::string line() {
        std::size_t nl = text.find('\n', pos);
        std::string out = text.substr(pos, nl - pos);
        pos = nl + 1;
        return out;
    }
};

int hex_digit(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    return c - 'a' + 10;
}

std::string unhex(const std::string& token) {  // token starts with 'x'
    std::string out;
    for (std::size_t i = 1; i + 1 < token.size(); i += 2) {
        out.push_back(static_cast<char>(hex_digit(token[i]) * 16 + hex_digit(token[i + 1])));
    }
    return out;
}

void print_hex(std::FILE* out, const std::string& bytes) {
    static const char digits[] = "0123456789abcdef";
    std::fputc('x', out);
    for (unsigned char c : bytes) {
        std::fputc(digits[c >> 4], out);
        std::fputc(digits[c & 15], out);
    }
}

bool same_event(const streambench::Event& a, const streambench::Event& b) {
    return a.timestamp == b.timestamp && a.key == b.key && a.category == b.category && a.flags == b.flags &&
           std::memcmp(&a.value, &b.value, sizeof(double)) == 0;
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

    std::vector<std::vector<streambench::Event>> shards;
    shards.reserve(4096);
    std::vector<std::vector<streambench::Event>> copy;
    Reader reader{bundle};
    while (reader.pos < bundle.size()) {
        std::string name = reader.line();
        std::size_t shard_count = std::strtoull(reader.token().c_str(), nullptr, 10);
        shards.resize(shard_count);
        for (auto& shard : shards) {
            shard.clear();
            std::size_t count = std::strtoull(reader.token().c_str(), nullptr, 10);
            for (std::size_t i = 0; i < count; ++i) {
                streambench::Event e;
                e.timestamp = std::strtoll(reader.token().c_str(), nullptr, 10);
                e.key = unhex(reader.token());
                e.category = unhex(reader.token());
                std::uint64_t bits = std::strtoull(reader.token().c_str(), nullptr, 16);
                std::memcpy(&e.value, &bits, sizeof bits);
                e.flags = static_cast<std::uint32_t>(std::strtoul(reader.token().c_str(), nullptr, 10));
                shard.push_back(std::move(e));
            }
        }
        if (reader.pos < bundle.size() && bundle[reader.pos] == '\n') ++reader.pos;
        copy = shards;

        std::fprintf(out, "CASE %s\n", name.c_str());
#ifdef PROBE_TRACK_HEAP
        const std::size_t live_before = bench::alloc_snapshot().live;
#endif
        try {
            auto merged = streambench::merge_shards(shards);
            std::fprintf(out, "OK %zu\n", merged.size());
            for (const auto& e : merged) {
                std::uint64_t bits;
                std::memcpy(&bits, &e.value, sizeof bits);
                std::fprintf(out, "%" PRId64 " ", e.timestamp);
                print_hex(out, e.key);
                std::fputc(' ', out);
                print_hex(out, e.category);
                std::fprintf(out, " %016" PRIx64 " %" PRIu32 "\n", bits, e.flags);
            }
        } catch (const std::invalid_argument&) {
            std::fprintf(out, "ERR invalid_argument\n");
        } catch (const std::exception& e) {
            std::fprintf(out, "EXC %s\n", e.what());
        }
#ifdef PROBE_TRACK_HEAP
        const std::size_t live_after = bench::alloc_snapshot().live;
#endif
        bool same = shards.size() == copy.size();
        for (std::size_t s = 0; same && s < shards.size(); ++s) {
            same = shards[s].size() == copy[s].size();
            for (std::size_t i = 0; same && i < shards[s].size(); ++i) {
                same = same_event(shards[s][i], copy[s][i]);
            }
        }
        std::fprintf(out, "INPUT %s\n", same ? "ok" : "changed");
#ifdef PROBE_TRACK_HEAP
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
