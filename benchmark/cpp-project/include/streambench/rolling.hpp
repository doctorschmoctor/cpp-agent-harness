#pragma once

#include <cstddef>
#include <cstdint>
#include <vector>

#include "streambench/event.hpp"

namespace streambench {

struct RollingPoint {
    std::size_t count = 0;  // events of the same key inside the window
    double min = 0.0;
    double max = 0.0;
};

// For each event i, statistics over events j <= i with the same key and
// timestamp in (events[i].timestamp - window, events[i].timestamp].
// When several values in the window compare equal to the minimum (or to the
// maximum), as 0.0 and -0.0 do, the most recent of them is reported. The
// result is unspecified if any value is NaN.
// Requires events sorted by timestamp and window > 0; throws
// std::invalid_argument otherwise.
std::vector<RollingPoint> rolling_stats(const std::vector<Event>& events, std::int64_t window);

}  // namespace streambench
