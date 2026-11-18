# Anomaly detection is slow

Flagging anomalous values with streambench, where each value is compared
with the median of the same key's recent values, takes too long on large
event streams. Make this faster. Its behavior, including the flagged events,
the reported medians, how invalid input is reported, and the behavior of the
public `SlidingWindow` type, must not change, and it must not use more memory
than it does now. You may change only `src/window/`, `src/detect/`,
`include/streambench/window.hpp`, and `include/streambench/detect.hpp`; leave
every other file as it is. Leave your final change in the working tree of
this checkout.
