# Removing duplicate events is slow

Dropping repeated events from a large batch with streambench's
`dedup_events` takes too long. Make this faster. Its behavior must not
change: the same events are kept, in the same order, under the rules
documented in `include/streambench/dedup.hpp`. It must not use more memory
than it does now. You may change only `src/dedup/` and
`include/streambench/dedup.hpp`; leave every other file as it is. Leave your
final change in the working tree of this checkout.
