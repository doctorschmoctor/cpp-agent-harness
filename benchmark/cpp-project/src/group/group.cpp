#include "streambench/group.hpp"

namespace streambench {

EventGroups group_by_key(const std::vector<Event>& events) {
    EventGroups groups;
    for (const Event& event : events) {
        groups[event.key].push_back(event);
    }
    return groups;
}

std::vector<GroupSummary> summarize_by_key(const std::vector<Event>& events) {
    std::vector<GroupSummary> result;
    for (const auto& [key, group] : group_by_key(events)) {
        std::vector<double> values;
        for (const Event& event : group) {
            values.push_back(event.value);
        }
        result.push_back(GroupSummary{key, summarize(values)});
    }
    return result;
}

}  // namespace streambench
