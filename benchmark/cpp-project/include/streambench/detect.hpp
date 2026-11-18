#pragma once

#include <cstddef>
#include <vector>

#include "streambench/event.hpp"

namespace streambench {

struct AnomalyConfig {
    std::size_t window = 64;  // previous values per key to compare against
    double tolerance = 10.0;  // allowed absolute distance from the median
};

struct Anomaly {
    std::size_t index = 0;  // position in the input
    double value = 0.0;
    double median = 0.0;    // median of the key's previous `window` values
};

// Flags event i when its key already has `window` earlier values and
// |value - median(previous window values)| > tolerance. Every event, flagged
// or not, then enters its key's window. Results are in input order.
std::vector<Anomaly> detect_anomalies(const std::vector<Event>& events, const AnomalyConfig& config);

}  // namespace streambench
