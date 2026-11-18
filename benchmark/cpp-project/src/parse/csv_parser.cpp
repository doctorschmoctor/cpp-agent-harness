#include "streambench/parse.hpp"

#include <sstream>

#include "parse/fields.hpp"

namespace streambench {

ParseError::ParseError(std::size_t line, const std::string& reason)
    : std::runtime_error("line " + std::to_string(line) + ": " + reason), line_(line) {}

namespace {

constexpr std::size_t kFieldCount = 5;

Event parse_record(const std::string& line, std::size_t line_no) {
    std::vector<std::string> fields = detail::split_fields(line);
    if (fields.size() != kFieldCount) {
        throw ParseError(line_no, "expected 5 fields, found " + std::to_string(fields.size()));
    }

    Event event;
    auto timestamp = detail::to_int64(fields[0]);
    if (!timestamp) {
        throw ParseError(line_no, "invalid timestamp '" + fields[0] + "'");
    }
    event.timestamp = *timestamp;

    if (fields[1].empty()) {
        throw ParseError(line_no, "empty key");
    }
    event.key = fields[1];

    if (fields[2].empty()) {
        throw ParseError(line_no, "empty category");
    }
    event.category = fields[2];

    auto value = detail::to_double(fields[3]);
    if (!value) {
        throw ParseError(line_no, "invalid value '" + fields[3] + "'");
    }
    event.value = *value;

    auto flags = detail::to_uint32(fields[4]);
    if (!flags) {
        throw ParseError(line_no, "invalid flags '" + fields[4] + "'");
    }
    event.flags = *flags;
    return event;
}

}  // namespace

std::vector<Event> parse_events(std::string_view text) {
    std::vector<Event> events;
    std::istringstream input{std::string(text)};
    std::string line;
    std::size_t line_no = 0;
    bool first_record = true;

    while (std::getline(input, line)) {
        ++line_no;
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        if (line.empty() || line[0] == '#') {
            continue;
        }
        if (first_record) {
            first_record = false;
            if (line == kCsvHeader) {
                continue;
            }
        }
        events.push_back(parse_record(line, line_no));
    }
    return events;
}

}  // namespace streambench
