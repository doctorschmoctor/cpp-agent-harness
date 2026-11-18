#pragma once

#include <map>
#include <ostream>
#include <string>
#include <vector>

namespace streambench::cli {

struct Invocation {
    std::string command;
    std::map<std::string, std::string> options;  // --name value
    std::vector<std::string> inputs;
};

// Runs one CLI command; returns the process exit code.
int run(const Invocation& invocation, std::ostream& out, std::ostream& err);

void print_usage(std::ostream& out);

}  // namespace streambench::cli
