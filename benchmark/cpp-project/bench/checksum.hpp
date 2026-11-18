#pragma once

#include <bit>
#include <cstdint>
#include <string_view>

namespace bench {

// FNV-1a, 64-bit.
class Checksum {
public:
    void bytes(std::string_view data) {
        for (unsigned char c : data) {
            state_ = (state_ ^ c) * 0x100000001b3ULL;
        }
    }
    void u64(std::uint64_t value) {
        for (int i = 0; i < 8; ++i) {
            state_ = (state_ ^ ((value >> (8 * i)) & 0xff)) * 0x100000001b3ULL;
        }
    }
    void i64(std::int64_t value) { u64(static_cast<std::uint64_t>(value)); }
    void f64(double value) { u64(std::bit_cast<std::uint64_t>(value)); }
    void str(std::string_view text) {
        u64(text.size());
        bytes(text);
    }
    std::uint64_t value() const { return state_; }

private:
    std::uint64_t state_ = 0xcbf29ce484222325ULL;
};

}  // namespace bench
