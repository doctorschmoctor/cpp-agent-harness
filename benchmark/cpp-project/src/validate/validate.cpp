#include "streambench/validate.hpp"

#include <algorithm>
#include <map>
#include <regex>

namespace streambench {

const char* to_string(IssueKind kind) {
    switch (kind) {
        case IssueKind::BadKey:
            return "bad_key";
        case IssueKind::UnknownCategory:
            return "unknown_category";
        case IssueKind::ValueOutOfRange:
            return "value_out_of_range";
        case IssueKind::TimeRegression:
            return "time_regression";
    }
    return "unknown";
}

namespace {

bool key_is_valid(const std::string& key, const std::string& pattern) {
    return std::regex_match(key, std::regex(pattern));
}

}  // namespace

std::vector<ValidationIssue> validate_events(const std::vector<Event>& events,
                                             const ValidationRules& rules) {
    std::regex check(rules.key_pattern);  // reject an invalid pattern up front
    (void)check;

    std::vector<ValidationIssue> issues;
    std::map<std::string, std::int64_t> last_seen;
    for (std::size_t i = 0; i < events.size(); ++i) {
        const Event& event = events[i];
        if (!key_is_valid(event.key, rules.key_pattern)) {
            issues.push_back({i, IssueKind::BadKey});
        }
        if (!rules.categories.empty() &&
            std::find(rules.categories.begin(), rules.categories.end(), event.category) ==
                rules.categories.end()) {
            issues.push_back({i, IssueKind::UnknownCategory});
        }
        if (event.value < rules.min_value || event.value > rules.max_value) {
            issues.push_back({i, IssueKind::ValueOutOfRange});
        }
        auto [it, inserted] = last_seen.try_emplace(event.key, event.timestamp);
        if (!inserted) {
            if (event.timestamp < it->second) {
                issues.push_back({i, IssueKind::TimeRegression});
            }
            it->second = event.timestamp;
        }
    }
    return issues;
}

}  // namespace streambench
