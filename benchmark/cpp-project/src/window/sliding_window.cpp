#include "streambench/window.hpp"

#include <algorithm>
#include <stdexcept>

namespace streambench {

SlidingWindow::SlidingWindow(std::size_t capacity) : capacity_(capacity) {
    if (capacity == 0) {
        throw std::invalid_argument("window capacity must be positive");
    }
}

void SlidingWindow::push(double value) {
    values_.push_back(value);
    if (values_.size() > capacity_) {
        values_.erase(values_.begin());
    }
}

double SlidingWindow::median() const {
    if (values_.empty()) {
        throw std::logic_error("median of an empty window");
    }
    std::vector<double> sorted = values_;
    std::sort(sorted.begin(), sorted.end());
    std::size_t middle = sorted.size() / 2;
    if (sorted.size() % 2 == 1) {
        return sorted[middle];
    }
    return (sorted[middle - 1] + sorted[middle]) / 2.0;
}

}  // namespace streambench
