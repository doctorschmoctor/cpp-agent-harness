#include "streambench/snapshot.hpp"

#include <fstream>
#include <limits>

#include "io/byte_stream.hpp"

namespace streambench {

namespace {

constexpr char kMagic[8] = {'S', 'B', 'S', 'N', 'A', 'P', '0', '1'};
constexpr std::uint32_t kVersion = 1;

void write_string(detail::ByteWriter& writer, const std::string& text) {
    if (text.size() > std::numeric_limits<std::uint16_t>::max()) {
        throw SnapshotError("string longer than 65535 bytes");
    }
    writer.u16(static_cast<std::uint16_t>(text.size()));
    writer.bytes(text);
}

}  // namespace

void write_snapshot(const std::filesystem::path& path, const std::vector<Event>& events) {
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        throw SnapshotError("cannot open " + path.string() + " for writing");
    }
    out.write(kMagic, sizeof kMagic);
    detail::ByteWriter writer(out);
    writer.u32(kVersion);
    writer.u64(events.size());
    for (const Event& event : events) {
        writer.i64(event.timestamp);
        write_string(writer, event.key);
        write_string(writer, event.category);
        writer.f64(event.value);
        writer.u32(event.flags);
    }
    if (!out) {
        throw SnapshotError("failed writing " + path.string());
    }
}

std::vector<Event> read_snapshot(const std::filesystem::path& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        throw SnapshotError("cannot open " + path.string());
    }
    detail::StreamSource source(in);
    detail::ByteReader reader(source);

    for (char expected : kMagic) {
        if (static_cast<char>(reader.u8()) != expected) {
            throw SnapshotError("not a streambench snapshot");
        }
    }
    if (reader.u32() != kVersion) {
        throw SnapshotError("unsupported snapshot version");
    }
    std::uint64_t count = reader.u64();

    std::vector<Event> events;
    for (std::uint64_t i = 0; i < count; ++i) {
        Event event;
        event.timestamp = reader.i64();
        event.key = reader.bytes(reader.u16());
        event.category = reader.bytes(reader.u16());
        event.value = reader.f64();
        event.flags = reader.u32();
        events.push_back(std::move(event));
    }
    if (!reader.at_end()) {
        throw SnapshotError("unexpected data after the last record");
    }
    return events;
}

}  // namespace streambench
