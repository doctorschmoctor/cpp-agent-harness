#include <iostream>
#include <string>

#include "commands.hpp"

int main(int argc, char** argv) {
    using streambench::cli::Invocation;
    if (argc < 2) {
        streambench::cli::print_usage(std::cerr);
        return 2;
    }
    Invocation invocation;
    invocation.command = argv[1];
    for (int i = 2; i < argc; ++i) {
        std::string arg = argv[i];
        if (arg.rfind("--", 0) == 0) {
            if (i + 1 >= argc) {
                std::cerr << "missing value for " << arg << '\n';
                return 2;
            }
            invocation.options[arg.substr(2)] = argv[++i];
        } else {
            invocation.inputs.push_back(arg);
        }
    }
    return streambench::cli::run(invocation, std::cout, std::cerr);
}
