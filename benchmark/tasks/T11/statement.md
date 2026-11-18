# Merging event shards is slow

Combining many timestamp-sorted event shards into one stream with
streambench takes too long. Make this faster. Its behavior, including the
order of the merged events and how unsorted input is reported, must not
change, and it must not use more memory than it does now. You may change
only `src/merge/` and `include/streambench/merge.hpp`; leave every other
file as it is. Leave your final change in the working tree of this checkout.
