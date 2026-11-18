#include "check.hpp"
#include "streambench/filter.hpp"

using namespace streambench;
using check::ev;

TEST(empty_spec_keeps_everything_in_order) {
    std::vector<Event> events = {ev(2, "b", 1), ev(1, "a", 2), ev(2, "b", 1)};
    CHECK(filter_events(events, FilterSpec{}) == events);
    CHECK(filter_events({}, FilterSpec{}).empty());
}

TEST(key_and_category_conditions) {
    std::vector<Event> events = {ev(1, "a", 1, "CPU"), ev(2, "b", 1, "cpu"), ev(3, "a", 1, "mem"),
                                 ev(4, "A", 1, "Cpu")};
    FilterSpec spec;
    spec.keys = {"a", "zzz"};
    spec.categories = {"cPu"};
    auto out = filter_events(events, spec);
    CHECK(out.size() == 1 && out[0].timestamp == 1);
    spec.keys.clear();
    CHECK(filter_events(events, spec).size() == 3);
}

TEST(numeric_and_time_bounds) {
    std::vector<Event> events = {ev(9, "k", -1.0), ev(10, "k", 0.0), ev(19, "k", 5.0), ev(20, "k", 5.5)};
    FilterSpec spec;
    spec.from = 10;
    spec.to = 20;
    CHECK(filter_events(events, spec).size() == 2);
    spec = FilterSpec{};
    spec.min_value = 0.0;
    spec.max_value = 5.0;
    auto out = filter_events(events, spec);
    CHECK(out.size() == 2 && out[0].timestamp == 10 && out[1].timestamp == 19);
}

TEST(required_flags) {
    std::vector<Event> events = {ev(1, "k", 0, "c", 0b101), ev(2, "k", 0, "c", 0b100), ev(3, "k", 0, "c", 0b111)};
    FilterSpec spec;
    spec.required_flags = 0b101;
    auto out = filter_events(events, spec);
    CHECK(out.size() == 2 && out[0].timestamp == 1 && out[1].timestamp == 3);
    CHECK(matches(events[0], spec) && !matches(events[1], spec));
}

TEST_MAIN()
