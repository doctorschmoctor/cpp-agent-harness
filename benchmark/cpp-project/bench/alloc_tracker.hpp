#pragma once

#include <cstddef>

namespace bench {

// Heap statistics for global operator new/delete, available when
// alloc_tracker.cpp is linked into the program.
struct AllocStats {
    std::size_t count = 0;       // allocations since the last reset
    std::size_t bytes = 0;       // bytes requested since the last reset
    std::size_t peak_live = 0;   // highest live bytes since the last reset, minus live bytes at the reset
    std::size_t live = 0;        // live bytes now
};

void alloc_reset();
AllocStats alloc_snapshot();

}  // namespace bench
