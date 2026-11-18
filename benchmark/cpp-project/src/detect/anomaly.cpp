#include "streambench/detect.hpp"

#include <cmath>
#include <map>
#include <stdexcept>
#include <string>

#include "streambench/window.hpp"

namespace streambench {

std::vector<Anomaly> detect_anomalies(const std::vector<Event>& events, const AnomalyConfig& config) {
    if (config.window == 0) {
        throw std::invalid_argument("anomaly window must be positive");
    }
    std::map<std::string, SlidingWindow> windows;
    std::vector<Anomaly> anomalies;
    for (std::size_t i = 0; i < events.size(); ++i) {
        const Event& event = events[i];
        auto it = windows.try_emplace(event.key, config.window).first;
        SlidingWindow& window = it->second;
        if (window.full()) {
            double median = window.median();
            if (std::fabs(event.value - median) > config.tolerance) {
                anomalies.push_back(Anomaly{i, event.value, median});
            }
        }
        window.push(event.value);
    }
    return anomalies;
}

}  // namespace streambench
