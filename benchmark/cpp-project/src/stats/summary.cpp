#include "streambench/stats.hpp"

#include <algorithm>

namespace streambench {

Summary summarize(const std::vector<double>& values) {
    Summary summary;
    if (values.empty()) {
        return summary;
    }
    summary.count = values.size();
    summary.min = values.front();
    summary.max = values.front();
    for (double value : values) {
        summary.sum += value;
        summary.min = std::min(summary.min, value);
        summary.max = std::max(summary.max, value);
    }
    summary.mean = summary.sum / static_cast<double>(summary.count);
    return summary;
}

}  // namespace streambench
