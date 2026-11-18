#include <regex>

#include "check.hpp"
#include "streambench/validate.hpp"

using namespace streambench;
using check::ev;

TEST(reports_issues_in_index_then_kind_order) {
    ValidationRules rules;
    rules.categories = {"cpu", "mem"};
    rules.min_value = 0;
    rules.max_value = 100;
    std::vector<Event> events = {ev(5, "host-1", 50, "cpu"), ev(4, "host-1", 101, "disk"), ev(1, "Host-2", -1, "mem"),
                                 ev(6, "host-1", 0, "CPU"), ev(5, "host-1x", 100, "cpu")};
    auto issues = validate_events(events, rules);
    std::vector<ValidationIssue> expected = {
        {1, IssueKind::UnknownCategory}, {1, IssueKind::ValueOutOfRange}, {1, IssueKind::TimeRegression},
        {2, IssueKind::BadKey},          {2, IssueKind::ValueOutOfRange}, {3, IssueKind::UnknownCategory},
        {4, IssueKind::BadKey}};
    CHECK(issues == expected);
}

TEST(regression_compares_with_previous_event_of_key) {
    ValidationRules rules;
    rules.key_pattern = ".*";
    auto issues = validate_events({ev(10, "a", 0), ev(5, "a", 0), ev(7, "a", 0), ev(1, "b", 0)}, rules);
    CHECK(issues.size() == 1 && issues[0].index == 1);
}

TEST(pattern_and_names) {
    ValidationRules rules;
    rules.key_pattern = "(";
    CHECK_THROWS(std::regex_error, validate_events({}, rules));
    CHECK(std::string(to_string(IssueKind::TimeRegression)) == "time_regression");
}

TEST_MAIN()
