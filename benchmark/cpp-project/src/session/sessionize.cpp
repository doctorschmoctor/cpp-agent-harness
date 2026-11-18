#include "streambench/session.hpp"

#include <algorithm>
#include <stdexcept>

namespace streambench {

namespace {

struct OpenSession {
    std::string key;
    std::vector<Event> events;
};

Session close_session(const OpenSession& open) {
    Session session;
    session.key = open.key;
    session.start = open.events.front().timestamp;
    session.end = open.events.back().timestamp;
    session.count = open.events.size();
    for (const Event& event : open.events) {
        session.total += event.value;
    }
    return session;
}

}  // namespace

std::vector<Session> sessionize(const std::vector<Event>& events, std::int64_t gap) {
    if (gap < 0) {
        throw std::invalid_argument("gap must not be negative");
    }
    for (std::size_t i = 1; i < events.size(); ++i) {
        if (events[i].timestamp < events[i - 1].timestamp) {
            throw std::invalid_argument("events are not sorted by timestamp");
        }
    }

    std::vector<OpenSession> open;
    std::vector<Session> closed;
    for (const Event& event : events) {
        auto it = std::find_if(open.begin(), open.end(),
                               [&](const OpenSession& s) { return s.key == event.key; });
        if (it != open.end() && event.timestamp - it->events.back().timestamp > gap) {
            closed.push_back(close_session(*it));
            open.erase(it);
            it = open.end();
        }
        if (it == open.end()) {
            open.push_back(OpenSession{event.key, {}});
            it = open.end() - 1;
        }
        it->events.push_back(event);
    }
    for (const OpenSession& session : open) {
        closed.push_back(close_session(session));
    }
    std::sort(closed.begin(), closed.end(), [](const Session& a, const Session& b) {
        if (a.start != b.start) {
            return a.start < b.start;
        }
        return a.key < b.key;
    });
    return closed;
}

}  // namespace streambench
