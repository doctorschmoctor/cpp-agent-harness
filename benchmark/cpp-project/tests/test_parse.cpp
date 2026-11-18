#include <cmath>
#include <cstring>
#include <limits>
#include <string>

#include "check.hpp"
#include "streambench/parse.hpp"

using namespace streambench;

namespace {

// Line reported by ParseError, or 0 if parsing succeeded.
std::size_t error_line(const std::string& text) {
    try {
        parse_events(text);
    } catch (const ParseError& e) {
        return e.line();
    }
    return 0;
}

double value_of(const std::string& field) {
    auto events = parse_events("1,k,c," + field + ",0\n");
    return events.at(0).value;
}

bool same_bits(double a, double b) { return std::memcmp(&a, &b, sizeof a) == 0; }

}  // namespace

TEST(empty_input_yields_no_events) {
    CHECK(parse_events("").empty());
    CHECK(parse_events("\n\n").empty());
    CHECK(parse_events(std::string(kCsvHeader) + "\n").empty());
    CHECK(parse_events("# only a comment\n# another, with, commas\n").empty());
}

TEST(parses_all_fields) {
    auto events = parse_events("timestamp,key,category,value,flags\n"
                               "1700000000000001,host-00001,cpu,12.5,3\n"
                               "-5,a b,Mem,-0.25,4294967295\n");
    CHECK(events.size() == 2);
    CHECK(events[0] == (Event{1700000000000001LL, "host-00001", "cpu", 12.5, 3}));
    CHECK(events[1] == (Event{-5, "a b", "Mem", -0.25, 4294967295u}));
}

TEST(keeps_input_order_and_duplicates) {
    auto events = parse_events("3,b,x,1,0\n1,a,x,2,0\n3,b,x,1,0\n");
    CHECK(events.size() == 3);
    CHECK(events[0].timestamp == 3 && events[1].timestamp == 1 && events[2] == events[0]);
}

TEST(header_is_optional_and_only_skipped_first) {
    CHECK(parse_events("1,k,c,1,0\n").size() == 1);
    CHECK(parse_events("# comment\n\ntimestamp,key,category,value,flags\n1,k,c,1,0\n").size() == 1);
    CHECK(error_line("1,k,c,1,0\ntimestamp,key,category,value,flags\n") == 2);
}

TEST(line_endings) {
    CHECK(parse_events("1,k,c,1,0\r\n2,k,c,2,0\r\n").size() == 2);
    CHECK(parse_events("1,k,c,1,0").size() == 1);
    CHECK(parse_events("timestamp,key,category,value,flags\r\n\r\n1,k,c,1,0").size() == 1);
    auto events = parse_events("1,k,c,1,7\r\n");
    CHECK(events.at(0).flags == 7);
}

TEST(field_count_errors) {
    CHECK(error_line("1,k,c,1\n") == 1);
    CHECK(error_line("1,k,c,1,0,\n") == 1);
    CHECK(error_line("1,k,c,1,0\n\n# c\n1,k,c,1,0,9\n") == 4);
    CHECK(error_line(" \n") == 1);
}

TEST(empty_key_or_category_is_an_error) {
    CHECK(error_line("1,,c,1,0\n") == 1);
    CHECK(error_line("1,k,,1,0\n") == 1);
}

TEST(timestamp_range_and_syntax) {
    auto events = parse_events("9223372036854775807,k,c,0,0\n-9223372036854775808,k,c,0,0\n007,k,c,0,0\n-0,k,c,0,0\n");
    CHECK(events.at(0).timestamp == std::numeric_limits<std::int64_t>::max());
    CHECK(events.at(1).timestamp == std::numeric_limits<std::int64_t>::min());
    CHECK(events.at(2).timestamp == 7);
    CHECK(events.at(3).timestamp == 0);
    CHECK(error_line("9223372036854775808,k,c,0,0\n") == 1);
    CHECK(error_line("-9223372036854775809,k,c,0,0\n") == 1);
    CHECK(error_line("+1,k,c,0,0\n") == 1);
    CHECK(error_line(" 1,k,c,0,0\n") == 1);
    CHECK(error_line("1.0,k,c,0,0\n") == 1);
    CHECK(error_line(",k,c,0,0\n") == 1);
    CHECK(error_line("-,k,c,0,0\n") == 1);
}

TEST(value_grammar) {
    CHECK(value_of("5.") == 5.0);
    CHECK(value_of(".5") == 0.5);
    CHECK(value_of("-.5") == -0.5);
    CHECK(value_of("1e3") == 1000.0);
    CHECK(value_of("1E+3") == 1000.0);
    CHECK(value_of("2.5e-3") == 0.0025);
    CHECK(value_of("0.1") == 0.1);
    CHECK(same_bits(value_of("-0.0"), -0.0));
    for (const char* bad : {"", "-", ".", "e5", "1e", "1e+", "+1", "1.2.3", "inf", "nan", "0x10", " 1", "1 ", "1,5"}) {
        CHECK(error_line(std::string("1,k,c,") + bad + ",0\n") == 1);
    }
}

TEST(value_rounding_overflow_and_underflow) {
    CHECK(value_of("1.7976931348623157e308") == std::numeric_limits<double>::max());
    CHECK(error_line("1,k,c,1.8e308,0\n") == 1);
    CHECK(error_line("1,k,c,-1e400,0\n") == 1);
    CHECK(value_of("4.9e-324") == std::numeric_limits<double>::denorm_min());
    CHECK(same_bits(value_of("1e-400"), 0.0));
    CHECK(same_bits(value_of("-1e-400"), -0.0));
    CHECK(value_of("0.30000000000000004441") == 0.30000000000000004);
}

TEST(flags_range) {
    CHECK(parse_events("1,k,c,0,4294967295\n").at(0).flags == 4294967295u);
    CHECK(error_line("1,k,c,0,4294967296\n") == 1);
    CHECK(error_line("1,k,c,0,-1\n") == 1);
    CHECK(error_line("1,k,c,0,\n") == 1);
}

TEST(error_reports_first_bad_line) {
    CHECK(error_line("1,k,c,1,0\n2,k,c,x,0\n3,k,c,y,0\n") == 2);
    try {
        parse_events("1,k,c,1,0\r\n\r\n3,k,c,1\r\n");
        CHECK(false);
    } catch (const ParseError& e) {
        CHECK(e.line() == 3);
        CHECK(std::string(e.what()).rfind("line 3:", 0) == 0);
    }
}

TEST(keys_keep_arbitrary_bytes) {
    std::string long_key(300, 'k');
    auto events = parse_events("1," + long_key + ",c\tx,1,0\n2,caf\xc3\xa9 \r,c,1,0\n");
    CHECK(events.at(0).key == long_key);
    CHECK(events.at(0).category == "c\tx");
    CHECK(events.at(1).key == "caf\xc3\xa9 \r");
}

TEST_MAIN()
