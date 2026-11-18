# Loading snapshot files is slow

Opening large `.sbsnap` snapshot files with streambench takes too long, and
most of that time is spent reading the file into events. Make this faster.
Its behavior, including the results and how damaged or unreadable files are
reported, must not change, and it must not use more memory than it does now.
You may change only `src/io/` and `include/streambench/snapshot.hpp`; leave
every other file as it is. Leave your final change in the working tree of
this checkout.
