#include <stdexcept>

#include "check.hpp"
#include "streambench/merge.hpp"

using namespace streambench;
using check::ev;

TEST(merges_with_stable_ties) {
    std::vector<std::vector<Event>> shards = {{ev(1, "s0", 0), ev(3, "s0", 1), ev(3, "s0", 2)},
                                              {},
                                              {ev(0, "s2", 3), ev(3, "s2", 4), ev(9, "s2", 5)}};
    auto merged = merge_shards(shards);
    std::vector<double> order;
    for (const Event& e : merged) order.push_back(e.value);
    CHECK((order == std::vector<double>{3, 0, 1, 2, 4, 5}));
}

TEST(edge_cases) {
    CHECK(merge_shards({}).empty());
    CHECK(merge_shards({{}, {}}).empty());
    CHECK(merge_shards({{ev(1, "a", 1)}}).size() == 1);
    CHECK_THROWS(std::invalid_argument, merge_shards({{ev(1, "a", 1)}, {ev(2, "a", 1), ev(1, "a", 1)}}));
}

TEST_MAIN()
