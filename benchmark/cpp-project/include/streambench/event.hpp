#pragma once

#include <cstdint>
#include <string>

namespace streambench {

// One observation from a monitored source.
struct Event {
    std::int64_t timestamp = 0;  // microseconds since the Unix epoch
    std::string key;             // source identifier, e.g. "host-0042"
    std::string category;        // metric family, e.g. "cpu"
    double value = 0.0;
    std::uint32_t flags = 0;     // source-defined bit mask

    friend bool operator==(const Event&, const Event&) = default;
};

// Canonical event order: by timestamp, then by key (byte-wise).
bool event_before(Event lhs, Event rhs);

}  // namespace streambench
