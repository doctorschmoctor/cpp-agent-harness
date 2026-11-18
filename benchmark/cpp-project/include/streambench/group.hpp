#pragma once

#include <map>
#include <string>
#include <vector>

#include "streambench/event.hpp"
#include "streambench/stats.hpp"

namespace streambench {

using EventGroups = std::map<std::string, std::vector<Event>>;

// Events grouped by key; each group keeps input order.
EventGroups group_by_key(const std::vector<Event>& events);

struct GroupSummary {
    std::string key;
    Summary summary;
};

// One summary per distinct key, ordered by key (byte-wise). Each summary is
// summarize() of that key's values in input order.
std::vector<GroupSummary> summarize_by_key(const std::vector<Event>& events);

}  // namespace streambench
