#pragma once

#include <cstddef>
#include <vector>

namespace streambench {

// The most recent `capacity` values pushed, oldest first.
class SlidingWindow {
public:
    explicit SlidingWindow(std::size_t capacity);

    void push(double value);
    std::size_t size() const { return values_.size(); }
    std::size_t capacity() const { return capacity_; }
    bool full() const { return values_.size() == capacity_; }

    // Median of the values in the window; mean of the two middle values when
    // the size is even. Throws std::logic_error when empty.
    double median() const;

private:
    std::size_t capacity_;
    std::vector<double> values_;
};

}  // namespace streambench
