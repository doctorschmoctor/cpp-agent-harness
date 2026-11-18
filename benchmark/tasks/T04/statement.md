# Per-key summaries are slow

Summarizing large event sets by key with streambench (count, sum, min, max,
and mean per key) takes too long. Make this faster. Its behavior, including
every result bit and the order of the summaries, must not change, the other
grouping and statistics functions must keep working as documented, and it
must not use more memory than it does now. You may change only `src/group/`,
`src/stats/`, `include/streambench/group.hpp`, and
`include/streambench/stats.hpp`; leave every other file as it is. Leave your
final change in the working tree of this checkout.
