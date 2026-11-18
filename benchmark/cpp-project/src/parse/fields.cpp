#include "parse/fields.hpp"

#include <cctype>
#include <cmath>
#include <cstdlib>
#include <limits>
#include <stdexcept>

namespace streambench::detail {

namespace {

bool all_digits(const std::string& text, std::size_t from) {
    if (from >= text.size()) {
        return false;
    }
    for (std::size_t i = from; i < text.size(); ++i) {
        if (!std::isdigit(static_cast<unsigned char>(text[i]))) {
            return false;
        }
    }
    return true;
}

bool is_decimal_number(const std::string& text) {
    std::size_t i = 0;
    if (i < text.size() && text[i] == '-') {
        ++i;
    }
    std::size_t int_digits = 0;
    while (i < text.size() && std::isdigit(static_cast<unsigned char>(text[i]))) {
        ++i;
        ++int_digits;
    }
    std::size_t frac_digits = 0;
    if (i < text.size() && text[i] == '.') {
        ++i;
        while (i < text.size() && std::isdigit(static_cast<unsigned char>(text[i]))) {
            ++i;
            ++frac_digits;
        }
    }
    if (int_digits == 0 && frac_digits == 0) {
        return false;
    }
    if (i < text.size() && (text[i] == 'e' || text[i] == 'E')) {
        ++i;
        if (i < text.size() && (text[i] == '+' || text[i] == '-')) {
            ++i;
        }
        return all_digits(text, i);
    }
    return i == text.size();
}

}  // namespace

std::vector<std::string> split_fields(const std::string& line) {
    std::vector<std::string> fields;
    std::size_t start = 0;
    while (true) {
        std::size_t comma = line.find(',', start);
        if (comma == std::string::npos) {
            fields.push_back(line.substr(start));
            break;
        }
        fields.push_back(line.substr(start, comma - start));
        start = comma + 1;
    }
    return fields;
}

std::optional<std::int64_t> to_int64(const std::string& text) {
    std::size_t first_digit = (!text.empty() && text[0] == '-') ? 1 : 0;
    if (!all_digits(text, first_digit)) {
        return std::nullopt;
    }
    try {
        return static_cast<std::int64_t>(std::stoll(text));
    } catch (const std::out_of_range&) {
        return std::nullopt;
    }
}

std::optional<std::uint32_t> to_uint32(const std::string& text) {
    if (!all_digits(text, 0)) {
        return std::nullopt;
    }
    try {
        unsigned long long value = std::stoull(text);
        if (value > std::numeric_limits<std::uint32_t>::max()) {
            return std::nullopt;
        }
        return static_cast<std::uint32_t>(value);
    } catch (const std::out_of_range&) {
        return std::nullopt;
    }
}

std::optional<double> to_double(const std::string& text) {
    if (!is_decimal_number(text)) {
        return std::nullopt;
    }
    double value = std::strtod(text.c_str(), nullptr);
    if (std::isinf(value)) {
        return std::nullopt;
    }
    return value;
}

}  // namespace streambench::detail
