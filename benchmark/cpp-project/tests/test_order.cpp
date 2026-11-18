#include "check.hpp"
#include "streambench/order.hpp"

using namespace streambench;
using check::ev;

TEST(sorts_by_timestamp_then_key_stably) {
    std::vector<Event> events = {ev(3, "b", 1), ev(1, "z", 2), ev(3, "a", 3), ev(3, "b", 4), ev(-1, "q", 5),
                                 ev(1, "Z", 6)};
    sort_events(events);
    std::vector<double> order;
    for (const Event& e : events) order.push_back(e.value);
    CHECK((order == std::vector<double>{5, 6, 2, 3, 1, 4}));
}

TEST(comparator) {
    CHECK(event_before(ev(1, "b", 0), ev(2, "a", 0)));
    CHECK(event_before(ev(1, "a", 0), ev(1, "b", 0)));
    CHECK(!event_before(ev(1, "a", 0), ev(1, "a", 9)));
    std::vector<Event> none;
    sort_events(none);
    CHECK(none.empty());
}

TEST_MAIN()
