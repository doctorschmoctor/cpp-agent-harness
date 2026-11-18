#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "streambench/event.hpp"

namespace streambench {

struct Session {
    std::string key;
    std::int64_t start = 0;  // timestamp of the first event
    std::int64_t end = 0;    // timestamp of the last event
    std::size_t count = 0;
    double total = 0.0;      // sum of values in input order
};

// Splits each key's events into sessions: consecutive events of a key belong
// to one session while the timestamp difference is <= gap. Sessions are
// ordered by (start, key). Requires events sorted by timestamp and gap >= 0;
// throws std::invalid_argument otherwise.
std::vector<Session> sessionize(const std::vector<Event>& events, std::int64_t gap);

}  // namespace streambench
