# Rolling statistics are slow

Computing the rolling per-key count, minimum, and maximum over a time window
with streambench takes too long on large event streams. Make this faster.
Its behavior, including the results for every event and how invalid input is
reported, must not change, and it must not use more memory than it does now.
You may change only `src/rolling/` and `include/streambench/rolling.hpp`;
leave every other file as it is. Leave your final change in the working tree
of this checkout.
