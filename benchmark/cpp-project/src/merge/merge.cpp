#include "streambench/merge.hpp"

#include <stdexcept>

namespace streambench {

std::vector<Event> merge_shards(const std::vector<std::vector<Event>>& shards) {
    for (const auto& shard : shards) {
        for (std::size_t i = 1; i < shard.size(); ++i) {
            if (shard[i].timestamp < shard[i - 1].timestamp) {
                throw std::invalid_argument("shard is not sorted by timestamp");
            }
        }
    }

    std::vector<std::size_t> next(shards.size(), 0);
    std::vector<Event> merged;
    while (true) {
        std::size_t best = shards.size();
        for (std::size_t s = 0; s < shards.size(); ++s) {
            if (next[s] == shards[s].size()) {
                continue;
            }
            if (best == shards.size() ||
                shards[s][next[s]].timestamp < shards[best][next[best]].timestamp) {
                best = s;
            }
        }
        if (best == shards.size()) {
            break;
        }
        merged.push_back(shards[best][next[best]]);
        ++next[best];
    }
    return merged;
}

}  // namespace streambench
