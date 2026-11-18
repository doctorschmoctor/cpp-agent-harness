#pragma once

#include <cstddef>
#include <vector>

namespace streambench {

struct Summary {
    std::size_t count = 0;
    double sum = 0.0;
    double min = 0.0;
    double max = 0.0;
    double mean = 0.0;
};

// Summary of values. sum starts from +0.0 and adds each value left to right;
// mean is sum / count. min and max start from the first value and compare
// with operator<, keeping the earlier value unless a later one is strictly
// smaller (larger): of +0.0 and -0.0 the first wins, and a NaN is kept only
// when it comes first. All fields are zero when values is empty.
Summary summarize(const std::vector<double>& values);

}  // namespace streambench
