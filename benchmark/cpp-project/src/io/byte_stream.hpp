#pragma once

#include <cstdint>
#include <istream>
#include <ostream>
#include <string>

namespace streambench::detail {

// A sequence of bytes read one at a time.
class ByteSource {
public:
    virtual ~ByteSource() = default;
    // Next byte, or -1 at the end of the data.
    virtual int next() = 0;
    virtual bool at_end() = 0;
};

class StreamSource : public ByteSource {
public:
    explicit StreamSource(std::istream& in) : in_(in) {}
    int next() override;
    bool at_end() override;

private:
    std::istream& in_;
};

// Little-endian primitive decoding on top of a byte source.
class ByteReader {
public:
    explicit ByteReader(ByteSource& source) : source_(source) {}

    std::uint8_t u8();
    std::uint16_t u16();
    std::uint32_t u32();
    std::uint64_t u64();
    std::int64_t i64() { return static_cast<std::int64_t>(u64()); }
    double f64();
    std::string bytes(std::size_t count);
    bool at_end() { return source_.at_end(); }

private:
    ByteSource& source_;
};

// Little-endian primitive encoding on top of an output stream.
class ByteWriter {
public:
    explicit ByteWriter(std::ostream& out) : out_(out) {}

    void u16(std::uint16_t value);
    void u32(std::uint32_t value);
    void u64(std::uint64_t value);
    void i64(std::int64_t value) { u64(static_cast<std::uint64_t>(value)); }
    void f64(double value);
    void bytes(const std::string& data);

private:
    std::ostream& out_;
};

}  // namespace streambench::detail
