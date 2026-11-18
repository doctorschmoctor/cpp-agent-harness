#include <stdexcept>

#include "check.hpp"
#include "streambench/rolling.hpp"

using namespace streambench;
using check::ev;

TEST(window_is_half_open_and_per_key) {
    std::vector<Event> events = {ev(0, "a", 5), ev(5, "b", 100), ev(9, "a", 1), ev(10, "a", 3), ev(10, "a", 9)};
    auto points = rolling_stats(events, 10);
    CHECK(points.size() == 5);
    CHECK(points[0].count == 1 && points[0].min == 5 && points[0].max == 5);
    CHECK(points[1].count == 1 && points[1].max == 100);
    CHECK(points[2].count == 2 && points[2].min == 1 && points[2].max == 5);
    CHECK(points[3].count == 2 && points[3].min == 1 && points[3].max == 3);  // ts 0 left the window
    CHECK(points[4].count == 3 && points[4].min == 1 && points[4].max == 9);
}

TEST(edge_cases) {
    CHECK(rolling_stats({}, 1).empty());
    auto points = rolling_stats({ev(0, "a", 1), ev(1, "a", 2)}, 1);
    CHECK(points[1].count == 1 && points[1].min == 2);
    CHECK_THROWS(std::invalid_argument, rolling_stats({ev(2, "a", 1), ev(1, "a", 1)}, 5));
    CHECK_THROWS(std::invalid_argument, rolling_stats({ev(1, "a", 1)}, 0));
}

TEST_MAIN()
