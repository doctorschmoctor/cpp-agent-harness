#include <stdexcept>

#include "check.hpp"
#include "streambench/detect.hpp"
#include "streambench/window.hpp"

using namespace streambench;
using check::ev;

TEST(sliding_window_median) {
    SlidingWindow w(3);
    CHECK_THROWS(std::logic_error, w.median());
    w.push(5);
    CHECK(w.median() == 5);
    w.push(1);
    CHECK(w.median() == 3);
    w.push(9);
    CHECK(w.full() && w.median() == 5);
    w.push(2);  // window is now 1, 9, 2
    CHECK(w.size() == 3 && w.median() == 2);
    CHECK_THROWS(std::invalid_argument, SlidingWindow(0));
}

TEST(flags_values_far_from_previous_median) {
    AnomalyConfig config;
    config.window = 3;
    config.tolerance = 2.0;
    std::vector<Event> events = {ev(1, "a", 10), ev(2, "a", 11), ev(3, "b", 100), ev(4, "a", 12),
                                 ev(5, "a", 13), ev(6, "a", 40), ev(7, "a", 13), ev(8, "a", 16)};
    auto anomalies = detect_anomalies(events, config);
    CHECK(anomalies.size() == 2);
    CHECK(anomalies[0].index == 5 && anomalies[0].value == 40 && anomalies[0].median == 12);
    // Before index 6 the window is {12, 13, 40}; before index 7 it is {13, 40, 13}.
    CHECK(anomalies[1].index == 7 && anomalies[1].value == 16 && anomalies[1].median == 13);
    CHECK(detect_anomalies({}, config).empty());
    config.window = 0;
    CHECK_THROWS(std::invalid_argument, detect_anomalies(events, config));
}

TEST_MAIN()
