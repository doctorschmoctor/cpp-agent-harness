#include <stdexcept>

#include "check.hpp"
#include "streambench/session.hpp"

using namespace streambench;
using check::ev;

TEST(splits_on_gaps_per_key) {
    std::vector<Event> events = {ev(0, "a", 1), ev(1, "b", 10), ev(5, "a", 2), ev(11, "a", 4), ev(20, "b", 5),
                                 ev(20, "c", 1)};
    auto sessions = sessionize(events, 5);
    CHECK(sessions.size() == 5);
    CHECK(sessions[0].key == "a" && sessions[0].start == 0 && sessions[0].end == 5 && sessions[0].count == 2 &&
          sessions[0].total == 3);
    CHECK(sessions[1].key == "b" && sessions[1].start == 1 && sessions[1].count == 1);
    CHECK(sessions[2].key == "a" && sessions[2].start == 11 && sessions[2].total == 4);
    CHECK(sessions[3].key == "b" && sessions[3].start == 20);
    CHECK(sessions[4].key == "c" && sessions[4].start == 20);
}

TEST(gap_is_inclusive_and_zero_gap) {
    auto sessions = sessionize({ev(0, "a", 1), ev(5, "a", 1), ev(5, "a", 1)}, 5);
    CHECK(sessions.size() == 1 && sessions[0].count == 3);
    sessions = sessionize({ev(0, "a", 1), ev(0, "a", 1), ev(1, "a", 1)}, 0);
    CHECK(sessions.size() == 2 && sessions[0].count == 2);
}

TEST(errors_and_empty) {
    CHECK(sessionize({}, 3).empty());
    CHECK_THROWS(std::invalid_argument, sessionize({ev(1, "a", 1)}, -1));
    CHECK_THROWS(std::invalid_argument, sessionize({ev(2, "a", 1), ev(1, "b", 1)}, 1));
}

TEST_MAIN()
