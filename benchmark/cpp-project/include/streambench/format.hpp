#pragma once

#include <string>
#include <vector>

#include "streambench/event.hpp"
#include "streambench/group.hpp"

namespace streambench {

// CSV with the standard header line; values printed in fixed notation with
// six digits after the decimal point. Every line ends with '\n'.
std::string format_events_csv(const std::vector<Event>& events);

// Human-readable, column-aligned table of group summaries.
std::string format_summary_table(const std::vector<GroupSummary>& groups);

}  // namespace streambench
