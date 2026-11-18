#include <algorithm>
#include <cstdio>
#include <string>

#include "streambench/format.hpp"

namespace streambench {

namespace {

std::string number(double value) {
    char buffer[64];
    std::snprintf(buffer, sizeof buffer, "%.3f", value);
    return buffer;
}

std::string pad(const std::string& text, std::size_t width, bool right_align) {
    if (text.size() >= width) {
        return text;
    }
    std::string fill(width - text.size(), ' ');
    return right_align ? fill + text : text + fill;
}

}  // namespace

std::string format_summary_table(const std::vector<GroupSummary>& groups) {
    const std::vector<std::string> headers = {"key", "count", "sum", "min", "max", "mean"};
    std::vector<std::vector<std::string>> rows;
    for (const GroupSummary& group : groups) {
        const Summary& s = group.summary;
        rows.push_back({group.key, std::to_string(s.count), number(s.sum), number(s.min),
                        number(s.max), number(s.mean)});
    }
    std::vector<std::size_t> widths;
    for (const std::string& header : headers) {
        widths.push_back(header.size());
    }
    for (const auto& row : rows) {
        for (std::size_t c = 0; c < row.size(); ++c) {
            widths[c] = std::max(widths[c], row[c].size());
        }
    }
    std::string table;
    auto append_row = [&](const std::vector<std::string>& cells) {
        for (std::size_t c = 0; c < cells.size(); ++c) {
            if (c > 0) {
                table += "  ";
            }
            table += pad(cells[c], widths[c], c > 0);
        }
        table += '\n';
    };
    append_row(headers);
    for (const auto& row : rows) {
        append_row(row);
    }
    return table;
}

}  // namespace streambench
