#pragma once

// Minimal test support: CHECK records a failure and continues; main()
// returns the failure count via TEST_MAIN.

#include <cstdlib>
#include <functional>
#include <iostream>
#include <string>
#include <vector>

#include "streambench/event.hpp"

namespace check {

inline int& failures() {
    static int count = 0;
    return count;
}

struct Case {
    const char* name;
    std::function<void()> body;
};

inline std::vector<Case>& cases() {
    static std::vector<Case> all;
    return all;
}

struct Register {
    Register(const char* name, std::function<void()> body) { cases().push_back({name, std::move(body)}); }
};

inline int run_all() {
    for (const Case& c : cases()) {
        int before = failures();
        try {
            c.body();
        } catch (const std::exception& e) {
            ++failures();
            std::cerr << c.name << ": unexpected exception: " << e.what() << '\n';
        }
        std::cout << (failures() == before ? "ok   " : "FAIL ") << c.name << '\n';
    }
    return failures() == 0 ? EXIT_SUCCESS : EXIT_FAILURE;
}

inline streambench::Event ev(std::int64_t ts, std::string key, double value,
                             std::string category = "cpu", std::uint32_t flags = 0) {
    return streambench::Event{ts, std::move(key), std::move(category), value, flags};
}

}  // namespace check

#define CHECK_CONCAT2(a, b) a##b
#define CHECK_CONCAT(a, b) CHECK_CONCAT2(a, b)
#define TEST(name)                                                                  \
    static void name();                                                             \
    static ::check::Register CHECK_CONCAT(register_, name)(#name, name);            \
    static void name()

#define CHECK(cond)                                                                 \
    do {                                                                            \
        if (!(cond)) {                                                              \
            ++::check::failures();                                                  \
            std::cerr << __FILE__ << ':' << __LINE__ << ": CHECK(" #cond ") failed\n"; \
        }                                                                           \
    } while (0)

#define CHECK_THROWS(type, expr)                                                    \
    do {                                                                            \
        bool caught_ = false;                                                       \
        try {                                                                       \
            (void)(expr);                                                           \
        } catch (const type&) {                                                     \
            caught_ = true;                                                         \
        }                                                                           \
        if (!caught_) {                                                             \
            ++::check::failures();                                                  \
            std::cerr << __FILE__ << ':' << __LINE__ << ": expected " #type " from " #expr "\n"; \
        }                                                                           \
    } while (0)

#define TEST_MAIN() \
    int main() { return ::check::run_all(); }
