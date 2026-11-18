#include "streambench/dedup.hpp"

#include <set>
#include <sstream>
#include <string>

namespace streambench {

namespace {

std::string fingerprint(const Event& event) {
    std::ostringstream out;
    out << event.timestamp << '\x1f' << event.key.size() << ':' << event.key << '\x1f'
        << event.category.size() << ':' << event.category << '\x1f' << std::hexfloat << event.value
        << '\x1f' << event.flags;
    return out.str();
}

}  // namespace

std::vector<Event> dedup_events(const std::vector<Event>& events) {
    std::set<std::string> seen;
    std::vector<Event> unique;
    for (const Event& event : events) {
        if (seen.insert(fingerprint(event)).second) {
            unique.push_back(event);
        }
    }
    return unique;
}

}  // namespace streambench
