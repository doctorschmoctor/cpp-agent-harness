#include "streambench/format.hpp"

#include <iomanip>
#include <sstream>

#include "streambench/parse.hpp"

namespace streambench {

std::string format_events_csv(const std::vector<Event>& events) {
    std::string text(kCsvHeader);
    text += '\n';
    for (const Event& event : events) {
        std::ostringstream line;
        line << event.timestamp << ',' << event.key << ',' << event.category << ',' << std::fixed
             << std::setprecision(6) << event.value << ',' << event.flags << '\n';
        text += line.str();
    }
    return text;
}

}  // namespace streambench
