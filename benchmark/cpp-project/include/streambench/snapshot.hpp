#pragma once

#include <filesystem>
#include <stdexcept>
#include <string>
#include <vector>

#include "streambench/event.hpp"

namespace streambench {

class SnapshotError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

// Binary snapshot files. See docs/FORMAT.md for the layout.
//
// read_snapshot checks the file in order, front to back, and throws
// SnapshotError at the first problem it finds, with one of these messages:
// "cannot open <path>", "not a streambench snapshot" (a magic byte differs),
// "unsupported snapshot version", "snapshot is truncated" (the data ends
// before a value is complete), or "unexpected data after the last record".
void write_snapshot(const std::filesystem::path& path, const std::vector<Event>& events);
std::vector<Event> read_snapshot(const std::filesystem::path& path);

}  // namespace streambench
