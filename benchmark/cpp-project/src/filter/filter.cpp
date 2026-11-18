#include "streambench/filter.hpp"

#include <algorithm>
#include <cctype>
#include <functional>

namespace streambench {

namespace {

using Predicate = std::function<bool(const Event&)>;

std::string to_lower(const std::string& text) {
    std::string lowered = text;
    for (char& c : lowered) {
        c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    }
    return lowered;
}

// One predicate per active condition; an event passes when all of them hold.
std::vector<Predicate> build_predicates(const FilterSpec& spec) {
    std::vector<Predicate> predicates;
    if (!spec.keys.empty()) {
        predicates.push_back([&spec](const Event& e) {
            return std::find(spec.keys.begin(), spec.keys.end(), e.key) != spec.keys.end();
        });
    }
    if (!spec.categories.empty()) {
        predicates.push_back([&spec](const Event& e) {
            return std::any_of(spec.categories.begin(), spec.categories.end(),
                               [&](const std::string& c) { return to_lower(c) == to_lower(e.category); });
        });
    }
    predicates.push_back([&spec](const Event& e) { return e.timestamp >= spec.from && e.timestamp < spec.to; });
    if (spec.required_flags != 0) {
        predicates.push_back(
            [&spec](const Event& e) { return (e.flags & spec.required_flags) == spec.required_flags; });
    }
    if (spec.min_value) {
        predicates.push_back([&spec](const Event& e) { return e.value >= *spec.min_value; });
    }
    if (spec.max_value) {
        predicates.push_back([&spec](const Event& e) { return e.value <= *spec.max_value; });
    }
    return predicates;
}

bool all_hold(const std::vector<Predicate>& predicates, const Event& event) {
    for (const Predicate& predicate : predicates) {
        if (!predicate(event)) {
            return false;
        }
    }
    return true;
}

}  // namespace

bool matches(const Event& event, const FilterSpec& spec) {
    return all_hold(build_predicates(spec), event);
}

std::vector<Event> filter_events(const std::vector<Event>& events, const FilterSpec& spec) {
    const std::vector<Predicate> predicates = build_predicates(spec);
    std::vector<Event> selected;
    for (const Event& event : events) {
        if (all_hold(predicates, event)) {
            selected.push_back(event);
        }
    }
    return selected;
}

}  // namespace streambench
