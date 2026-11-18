#include "io/byte_stream.hpp"

#include <bit>

#include "streambench/snapshot.hpp"

namespace streambench::detail {

int StreamSource::next() {
    int c = in_.get();
    return c == std::istream::traits_type::eof() ? -1 : c;
}

bool StreamSource::at_end() {
    return in_.peek() == std::istream::traits_type::eof();
}

std::uint8_t ByteReader::u8() {
    int c = source_.next();
    if (c < 0) {
        throw SnapshotError("snapshot is truncated");
    }
    return static_cast<std::uint8_t>(c);
}

std::uint16_t ByteReader::u16() {
    std::uint16_t lo = u8();
    std::uint16_t hi = u8();
    return static_cast<std::uint16_t>(lo | (hi << 8));
}

std::uint32_t ByteReader::u32() {
    std::uint32_t value = 0;
    for (int shift = 0; shift < 32; shift += 8) {
        value |= static_cast<std::uint32_t>(u8()) << shift;
    }
    return value;
}

std::uint64_t ByteReader::u64() {
    std::uint64_t value = 0;
    for (int shift = 0; shift < 64; shift += 8) {
        value |= static_cast<std::uint64_t>(u8()) << shift;
    }
    return value;
}

double ByteReader::f64() {
    return std::bit_cast<double>(u64());
}

std::string ByteReader::bytes(std::size_t count) {
    std::string data;
    for (std::size_t i = 0; i < count; ++i) {
        data.push_back(static_cast<char>(u8()));
    }
    return data;
}

void ByteWriter::u16(std::uint16_t value) {
    out_.put(static_cast<char>(value & 0xff));
    out_.put(static_cast<char>(value >> 8));
}

void ByteWriter::u32(std::uint32_t value) {
    for (int shift = 0; shift < 32; shift += 8) {
        out_.put(static_cast<char>((value >> shift) & 0xff));
    }
}

void ByteWriter::u64(std::uint64_t value) {
    for (int shift = 0; shift < 64; shift += 8) {
        out_.put(static_cast<char>((value >> shift) & 0xff));
    }
}

void ByteWriter::f64(double value) {
    u64(std::bit_cast<std::uint64_t>(value));
}

void ByteWriter::bytes(const std::string& data) {
    out_.write(data.data(), static_cast<std::streamsize>(data.size()));
}

}  // namespace streambench::detail
