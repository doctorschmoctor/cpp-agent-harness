#include <cmath>

#include "check.hpp"
#include "streambench/group.hpp"
#include "streambench/stats.hpp"

using namespace streambench;
using check::ev;

TEST(summarize_values) {
    Summary s = summarize({3.0, -1.0, 4.0});
    CHECK(s.count == 3 && s.sum == 6.0 && s.min == -1.0 && s.max == 4.0 && s.mean == 2.0);
    Summary empty = summarize({});
    CHECK(empty.count == 0 && empty.sum == 0.0 && empty.mean == 0.0);
}

TEST(groups_sorted_by_key_with_input_order_sums) {
    std::vector<Event> events = {ev(1, "b", 1e16), ev(2, "a", 2.0), ev(3, "b", 1.0), ev(4, "b", -1e16),
                                 ev(5, "B", 7.0)};
    auto groups = summarize_by_key(events);
    CHECK(groups.size() == 3);
    CHECK(groups[0].key == "B" && groups[1].key == "a" && groups[2].key == "b");
    CHECK(groups[2].summary.count == 3);
    CHECK(groups[2].summary.sum == (1e16 + 1.0) + -1e16);
    CHECK(groups[2].summary.min == -1e16 && groups[2].summary.max == 1e16);
    CHECK(summarize_by_key({}).empty());
}

TEST(summarize_signed_zero_and_ties) {
    Summary pos_first = summarize({0.0, -0.0});
    CHECK(!std::signbit(pos_first.min) && !std::signbit(pos_first.max));
    Summary neg_first = summarize({-0.0, 0.0});
    CHECK(std::signbit(neg_first.min) && std::signbit(neg_first.max));
    CHECK(!std::signbit(summarize({-0.0}).sum));
    auto groups = summarize_by_key({ev(1, "z", -0.0), ev(2, "", 1.0), ev(3, "z", 0.0)});
    CHECK(groups.size() == 2 && groups[0].key.empty() && groups[1].key == "z");
    CHECK(std::signbit(groups[1].summary.min) && !std::signbit(groups[1].summary.sum));
}

TEST(group_by_key_keeps_order) {
    auto groups = group_by_key({ev(5, "x", 1), ev(1, "y", 1), ev(3, "x", 2)});
    CHECK(groups.size() == 2);
    CHECK(groups["x"].size() == 2 && groups["x"][0].timestamp == 5 && groups["x"][1].timestamp == 3);
}

TEST_MAIN()
