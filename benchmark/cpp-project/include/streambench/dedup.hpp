#pragma once

#include <vector>

#include "streambench/event.hpp"

namespace streambench {

// Removes events identical in every field to an earlier event, keeping the
// first occurrence and input order. Values compare by bit pattern, so 0.0
// and -0.0 are different.
std::vector<Event> dedup_events(const std::vector<Event>& events);

}  // namespace streambench
