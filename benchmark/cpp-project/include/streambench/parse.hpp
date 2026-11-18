#pragma once

#include <cstddef>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

#include "streambench/event.hpp"

namespace streambench {

// Thrown when CSV input does not follow the event format. line() is 1-based
// and counts every physical line of the input, including skipped ones.
class ParseError : public std::runtime_error {
public:
    ParseError(std::size_t line, const std::string& reason);
    std::size_t line() const noexcept { return line_; }

private:
    std::size_t line_;
};

inline constexpr std::string_view kCsvHeader = "timestamp,key,category,value,flags";

// Parses event CSV text. See docs/FORMAT.md for the grammar.
std::vector<Event> parse_events(std::string_view text);

}  // namespace streambench
