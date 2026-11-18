#pragma once

#include <vector>

#include "streambench/event.hpp"

namespace streambench {

// Merges shards that are each sorted by timestamp into one sequence sorted by
// timestamp. Ties go to the lower shard index, then to the earlier position in
// the shard. Throws std::invalid_argument if a shard is not sorted.
std::vector<Event> merge_shards(const std::vector<std::vector<Event>>& shards);

}  // namespace streambench
