#include "check.hpp"
#include "streambench/dedup.hpp"

using namespace streambench;
using check::ev;

TEST(keeps_first_occurrence_in_order) {
    std::vector<Event> events = {ev(1, "a", 1.5), ev(2, "b", 2), ev(1, "a", 1.5), ev(1, "a", 1.5, "mem"),
                                 ev(1, "a", 1.5, "cpu", 1), ev(2, "b", 2)};
    auto out = dedup_events(events);
    CHECK(out.size() == 4);
    CHECK(out[0] == events[0] && out[1] == events[1] && out[2] == events[3] && out[3] == events[4]);
    CHECK(dedup_events({}).empty());
}

TEST(values_compare_bitwise) {
    auto out = dedup_events({ev(1, "a", 0.0), ev(1, "a", -0.0), ev(1, "a", 0.0)});
    CHECK(out.size() == 2);
}

TEST(field_boundaries_are_respected) {
    auto out = dedup_events({ev(1, "ab", 0, "c"), ev(1, "a", 0, "bc"), ev(11, "a", 0, "c"), ev(1, "1a", 0, "c")});
    CHECK(out.size() == 4);
}

TEST_MAIN()
