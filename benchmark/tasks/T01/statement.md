# Parsing event CSV files is slow

Loading large event CSV exports with streambench takes too long, and most of
that time is spent turning the text into events. Make this faster. Its
behavior, including the results and how malformed input is reported, must
not change, and it must not use more memory than it does now. You may change
only `src/parse/` and `include/streambench/parse.hpp`; leave every other file
as it is. Leave your final change in the working tree of this checkout.
