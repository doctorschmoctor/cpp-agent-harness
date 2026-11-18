#pragma once

#include <cstddef>
#include <string>
#include <vector>

#include "streambench/event.hpp"

namespace streambench {

struct ValidationRules {
    std::string key_pattern = "[a-z]+-[0-9]+";  // ECMAScript regex, whole key must match
    std::vector<std::string> categories;        // allowed categories (exact); empty allows any
    double min_value = -1e9;                    // inclusive
    double max_value = 1e9;                     // inclusive
};

enum class IssueKind { BadKey, UnknownCategory, ValueOutOfRange, TimeRegression };

struct ValidationIssue {
    std::size_t index = 0;
    IssueKind kind = IssueKind::BadKey;

    friend bool operator==(const ValidationIssue&, const ValidationIssue&) = default;
};

// Checks every event and reports issues ordered by index, then by kind in
// declaration order. TimeRegression: timestamp lower than the previous event
// with the same key. Throws std::regex_error for an invalid key_pattern.
std::vector<ValidationIssue> validate_events(const std::vector<Event>& events,
                                             const ValidationRules& rules);

const char* to_string(IssueKind kind);

}  // namespace streambench
