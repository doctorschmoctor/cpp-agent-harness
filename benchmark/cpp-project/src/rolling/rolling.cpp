#include "streambench/rolling.hpp"

#include <algorithm>
#include <stdexcept>

namespace streambench {

std::vector<RollingPoint> rolling_stats(const std::vector<Event>& events, std::int64_t window) {
    if (window <= 0) {
        throw std::invalid_argument("window must be positive");
    }
    for (std::size_t i = 1; i < events.size(); ++i) {
        if (events[i].timestamp < events[i - 1].timestamp) {
            throw std::invalid_argument("events are not sorted by timestamp");
        }
    }

    std::vector<RollingPoint> points;
    for (std::size_t i = 0; i < events.size(); ++i) {
        const Event& current = events[i];
        RollingPoint point;
        point.min = current.value;
        point.max = current.value;
        for (std::size_t j = i + 1; j-- > 0;) {
            const Event& earlier = events[j];
            if (current.timestamp - earlier.timestamp >= window) {
                break;
            }
            if (earlier.key == current.key) {
                ++point.count;
                point.min = std::min(point.min, earlier.value);
                point.max = std::max(point.max, earlier.value);
            }
        }
        points.push_back(point);
    }
    return points;
}

}  // namespace streambench
