#include "check.hpp"
#include "streambench/format.hpp"
#include "streambench/parse.hpp"

using namespace streambench;
using check::ev;

TEST(csv_layout) {
    CHECK(format_events_csv({}) == "timestamp,key,category,value,flags\n");
    std::string text = format_events_csv({ev(-5, "a", 1.0 / 3.0, "cpu", 9), ev(7, "b", -2.5e-7, "mem", 0),
                                          ev(8, "c", 1234567.25, "io", 4294967295u)});
    CHECK(text ==
          "timestamp,key,category,value,flags\n"
          "-5,a,cpu,0.333333,9\n"
          "7,b,mem,-0.000000,0\n"
          "8,c,io,1234567.250000,4294967295\n");
}

TEST(large_values_and_round_trip_through_parser) {
    std::string text = format_events_csv({ev(1, "k", 1e20, "c", 0), ev(2, "k", 0.125, "c", 1)});
    CHECK(text.find("1,k,c,100000000000000000000.000000,0\n") != std::string::npos);
    auto events = parse_events(text);
    CHECK(events.size() == 2 && events[0].value == 1e20 && events[1].value == 0.125);
}

TEST(summary_table) {
    std::vector<GroupSummary> groups = {{"a", Summary{2, 3.0, 1.0, 2.0, 1.5}}, {"long-key", Summary{1, -1.0, -1.0, -1.0, -1.0}}};
    std::string table = format_summary_table(groups);
    CHECK(table ==
          "key       count     sum     min     max    mean\n"
          "a             2   3.000   1.000   2.000   1.500\n"
          "long-key      1  -1.000  -1.000  -1.000  -1.000\n");
}

TEST_MAIN()
