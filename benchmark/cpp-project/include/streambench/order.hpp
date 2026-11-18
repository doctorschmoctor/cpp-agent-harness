#pragma once

#include <vector>

#include "streambench/event.hpp"

namespace streambench {

// Sorts by event_before; events that compare equal keep their relative order.
void sort_events(std::vector<Event>& events);

}  // namespace streambench
