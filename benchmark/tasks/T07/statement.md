# Sorting events is slow

Putting a large batch of events into order with streambench's `sort_events`
takes too long. Make this faster. Its behavior must not change: the
resulting order, including the relative order of events that compare equal,
and the meaning of `event_before` stay as documented. It must not use more
memory than it does now. You may change only `src/order/`, `src/core/`,
`include/streambench/order.hpp`, and `include/streambench/event.hpp`; leave
every other file as it is. Leave your final change in the working tree of
this checkout.
