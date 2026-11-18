#include "streambench/order.hpp"

#include <algorithm>

namespace streambench {

void sort_events(std::vector<Event>& events) {
    std::stable_sort(events.begin(), events.end(), event_before);
}

}  // namespace streambench
