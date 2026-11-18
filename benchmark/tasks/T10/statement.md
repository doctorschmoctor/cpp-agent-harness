# Splitting events into sessions is slow

Grouping a large event stream into per-key activity sessions with
streambench takes too long. Make this faster. Its behavior, including the
sessions it returns, their order, and how invalid input is reported, must
not change, and it must not use more memory than it does now. You may change
only `src/session/` and `include/streambench/session.hpp`; leave every other
file as it is. Leave your final change in the working tree of this checkout.
