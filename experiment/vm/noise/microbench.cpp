// CPU-bound sanity microbenchmark: hashes a pseudo-random stream into an open-addressing
// table (integer ALU work plus cache-resident memory traffic). Prints elapsed ms and a
// checksum so the work cannot be optimized away.
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <vector>

int main() {
  std::vector<std::uint64_t> table(1 << 16);
  std::uint64_t x = 0x9E3779B97F4A7C15ull, sum = 0;
  auto t0 = std::chrono::steady_clock::now();
  for (int i = 0; i < 60'000'000; ++i) {
    x ^= x << 13; x ^= x >> 7; x ^= x << 17;
    std::uint64_t& slot = table[(x * 0xff51afd7ed558ccdull) >> 48];
    slot += x;
    sum += slot >> 3;
  }
  auto t1 = std::chrono::steady_clock::now();
  std::printf("%.3f %llu\n", std::chrono::duration<double, std::milli>(t1 - t0).count(), (unsigned long long)sum);
}
