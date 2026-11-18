#include "streambench/event.hpp"

namespace streambench {

bool event_before(Event lhs, Event rhs) {
    if (lhs.timestamp != rhs.timestamp) {
        return lhs.timestamp < rhs.timestamp;
    }
    return lhs.key < rhs.key;
}

}  // namespace streambench
