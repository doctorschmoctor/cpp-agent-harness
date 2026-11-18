#pragma once

#include <cstdint>
#include <limits>
#include <optional>
#include <string>
#include <vector>

#include "streambench/event.hpp"

namespace streambench {

// Conditions an event must meet to pass a filter. Every condition must hold.
struct FilterSpec {
    std::vector<std::string> keys;        // exact key match; empty means any key
    std::vector<std::string> categories;  // ASCII case-insensitive; empty means any
    std::optional<double> min_value;      // inclusive
    std::optional<double> max_value;      // inclusive
    std::int64_t from = std::numeric_limits<std::int64_t>::min();  // inclusive
    std::int64_t to = std::numeric_limits<std::int64_t>::max();    // exclusive
    std::uint32_t required_flags = 0;     // all of these bits must be set
};

bool matches(const Event& event, const FilterSpec& spec);

// Returns the matching events in input order.
std::vector<Event> filter_events(const std::vector<Event>& events, const FilterSpec& spec);

}  // namespace streambench
