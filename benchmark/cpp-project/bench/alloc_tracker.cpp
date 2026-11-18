// Replaces every global operator new/delete form with counting versions.
// Each block carries a header recording its size, so unsized deletes can be
// accounted. Counters are plain integers: the library is single-threaded.

#include "alloc_tracker.hpp"

#include <cstdint>
#include <cstdlib>
#include <new>

namespace {

constexpr std::size_t kHeader = 2 * sizeof(std::max_align_t) >= 32 ? 2 * sizeof(std::max_align_t) : 32;

std::size_t g_count = 0;
std::size_t g_bytes = 0;
std::size_t g_live = 0;
std::size_t g_peak = 0;
std::size_t g_base = 0;

void* allocate(std::size_t size, std::size_t alignment) {
    std::size_t header = alignment > kHeader ? alignment : kHeader;
    std::size_t total = header + (size == 0 ? 1 : size);
    void* raw = nullptr;
    if (alignment > alignof(std::max_align_t)) {
        total = (total + alignment - 1) / alignment * alignment;
        raw = std::aligned_alloc(alignment, total);
    } else {
        raw = std::malloc(total);
    }
    if (raw == nullptr) {
        return nullptr;
    }
    auto* user = static_cast<unsigned char*>(raw) + header;
    reinterpret_cast<std::size_t*>(user)[-1] = size;
    reinterpret_cast<std::size_t*>(user)[-2] = header;
    ++g_count;
    g_bytes += size;
    g_live += size;
    if (g_live > g_peak) {
        g_peak = g_live;
    }
    return user;
}

void release(void* ptr) noexcept {
    if (ptr == nullptr) {
        return;
    }
    auto* user = static_cast<unsigned char*>(ptr);
    std::size_t size = reinterpret_cast<std::size_t*>(user)[-1];
    std::size_t header = reinterpret_cast<std::size_t*>(user)[-2];
    g_live -= size;
    std::free(user - header);
}

void* allocate_or_throw(std::size_t size, std::size_t alignment) {
    void* p = allocate(size, alignment);
    if (p == nullptr) {
        throw std::bad_alloc();
    }
    return p;
}

constexpr std::size_t kDefault = alignof(std::max_align_t);

}  // namespace

namespace bench {

void alloc_reset() {
    g_count = 0;
    g_bytes = 0;
    g_base = g_live;
    g_peak = g_live;
}

AllocStats alloc_snapshot() {
    return AllocStats{g_count, g_bytes, g_peak - g_base, g_live};
}

}  // namespace bench

void* operator new(std::size_t size) { return allocate_or_throw(size, kDefault); }
void* operator new[](std::size_t size) { return allocate_or_throw(size, kDefault); }
void* operator new(std::size_t size, std::align_val_t al) {
    return allocate_or_throw(size, static_cast<std::size_t>(al));
}
void* operator new[](std::size_t size, std::align_val_t al) {
    return allocate_or_throw(size, static_cast<std::size_t>(al));
}
void* operator new(std::size_t size, const std::nothrow_t&) noexcept { return allocate(size, kDefault); }
void* operator new[](std::size_t size, const std::nothrow_t&) noexcept { return allocate(size, kDefault); }
void* operator new(std::size_t size, std::align_val_t al, const std::nothrow_t&) noexcept {
    return allocate(size, static_cast<std::size_t>(al));
}
void* operator new[](std::size_t size, std::align_val_t al, const std::nothrow_t&) noexcept {
    return allocate(size, static_cast<std::size_t>(al));
}

void operator delete(void* p) noexcept { release(p); }
void operator delete[](void* p) noexcept { release(p); }
void operator delete(void* p, std::size_t) noexcept { release(p); }
void operator delete[](void* p, std::size_t) noexcept { release(p); }
void operator delete(void* p, std::align_val_t) noexcept { release(p); }
void operator delete[](void* p, std::align_val_t) noexcept { release(p); }
void operator delete(void* p, std::size_t, std::align_val_t) noexcept { release(p); }
void operator delete[](void* p, std::size_t, std::align_val_t) noexcept { release(p); }
void operator delete(void* p, const std::nothrow_t&) noexcept { release(p); }
void operator delete[](void* p, const std::nothrow_t&) noexcept { release(p); }
void operator delete(void* p, std::align_val_t, const std::nothrow_t&) noexcept { release(p); }
void operator delete[](void* p, std::align_val_t, const std::nothrow_t&) noexcept { release(p); }
