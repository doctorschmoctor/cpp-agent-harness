#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <string>

#include "check.hpp"
#include "streambench/snapshot.hpp"

using namespace streambench;
using check::ev;

namespace {

std::filesystem::path temp_path(const std::string& name) {
    const char* dir = std::getenv("STREAMBENCH_TEST_TMP");
    return std::filesystem::path(dir ? dir : ".") / name;
}

std::string read_bytes(const std::filesystem::path& path) {
    std::ifstream in(path, std::ios::binary);
    return std::string(std::istreambuf_iterator<char>(in), {});
}

void write_bytes(const std::filesystem::path& path, const std::string& data) {
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    out << data;
}

}  // namespace

TEST(round_trip) {
    std::vector<Event> events = {ev(-3, "a", -0.0, "x", 1), ev(7, std::string(1000, 'k'), 1e-300, "", 0xffffffffu),
                                 ev(7, "a,b\n", 12.5, "cpu", 2)};
    auto path = temp_path("round_trip.sbsnap");
    write_snapshot(path, events);
    CHECK(read_snapshot(path) == events);
}

TEST(empty_snapshot) {
    auto path = temp_path("empty.sbsnap");
    write_snapshot(path, {});
    CHECK(read_bytes(path).size() == 20);
    CHECK(read_snapshot(path).empty());
}

TEST(layout_is_little_endian) {
    auto path = temp_path("layout.sbsnap");
    write_snapshot(path, {ev(0x0102030405060708LL, "k", 1.0, "c", 0x0a0b0c0d)});
    std::string bytes = read_bytes(path);
    CHECK(bytes.substr(0, 8) == "SBSNAP01");
    CHECK(bytes.size() == 8 + 4 + 8 + 8 + 2 + 1 + 2 + 1 + 8 + 4);
    CHECK(bytes[20] == '\x08' && bytes[27] == '\x01');
    CHECK(bytes[bytes.size() - 4] == '\x0d');
}

TEST(rejects_damaged_files) {
    auto path = temp_path("damaged.sbsnap");
    write_snapshot(path, {ev(1, "k", 1.0), ev(2, "k", 2.0)});
    std::string good = read_bytes(path);

    write_bytes(path, good.substr(0, good.size() - 1));
    CHECK_THROWS(SnapshotError, read_snapshot(path));
    write_bytes(path, good + "x");
    CHECK_THROWS(SnapshotError, read_snapshot(path));
    std::string bad_magic = good;
    bad_magic[0] = 'X';
    write_bytes(path, bad_magic);
    CHECK_THROWS(SnapshotError, read_snapshot(path));
    std::string bad_version = good;
    bad_version[8] = 2;
    write_bytes(path, bad_version);
    CHECK_THROWS(SnapshotError, read_snapshot(path));
    std::string huge_count = good;
    huge_count[19] = '\x7f';
    write_bytes(path, huge_count);
    CHECK_THROWS(SnapshotError, read_snapshot(path));
    CHECK_THROWS(SnapshotError, read_snapshot(temp_path("does-not-exist.sbsnap")));
}

TEST(error_messages) {
    auto message = [](const std::filesystem::path& path) -> std::string {
        try {
            read_snapshot(path);
        } catch (const SnapshotError& e) {
            return e.what();
        }
        return "no error";
    };
    auto path = temp_path("messages.sbsnap");
    write_snapshot(path, {ev(1, "key", 1.0)});
    std::string good = read_bytes(path);

    write_bytes(path, good.substr(0, 10));
    CHECK(message(path) == "snapshot is truncated");
    write_bytes(path, good.substr(0, good.size() - 3));
    CHECK(message(path) == "snapshot is truncated");
    write_bytes(path, "");
    CHECK(message(path) == "snapshot is truncated");
    write_bytes(path, good + std::string(1, '\0'));
    CHECK(message(path) == "unexpected data after the last record");
    write_bytes(path, "XBSNAP01" + good.substr(8));
    CHECK(message(path) == "not a streambench snapshot");
    std::string bad_version = good;
    bad_version[9] = 1;
    write_bytes(path, bad_version);
    CHECK(message(path) == "unsupported snapshot version");
    auto missing = temp_path("missing.sbsnap");
    std::filesystem::remove(missing);
    CHECK(message(missing) == "cannot open " + missing.string());
}

TEST(special_values_round_trip) {
    std::vector<Event> events = {ev(INT64_MIN, "", -0.0, "", 0), ev(INT64_MAX, std::string(65535, 'k'), 5e-324, "c", 1)};
    auto path = temp_path("special.sbsnap");
    write_snapshot(path, events);
    auto back = read_snapshot(path);
    CHECK(back == events);
    CHECK(back.size() == 2 && std::signbit(back[0].value));
}

TEST_MAIN()
