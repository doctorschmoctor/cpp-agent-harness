#pragma once

#include <cstdint>
#include <optional>
#include <string>
#include <vector>

namespace streambench::detail {

// Splits a line at every comma. "a,,b," yields {"a", "", "b", ""}.
std::vector<std::string> split_fields(const std::string& line);

// Decimal integer conversions; std::nullopt when the text is not a valid
// number in range.
std::optional<std::int64_t> to_int64(const std::string& text);
std::optional<std::uint32_t> to_uint32(const std::string& text);

// Decimal floating-point conversion: [-]digits[.digits][(e|E)[+|-]digits],
// where the integer or the fraction digits may be empty but not both.
// std::nullopt when the text is malformed or the value overflows.
std::optional<double> to_double(const std::string& text);

}  // namespace streambench::detail
