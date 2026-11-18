add_executable(streambench_bench bench_main.cpp)
target_link_libraries(streambench_bench PRIVATE streambench)

# Same driver with counting operator new/delete; reports heap statistics for
# the timed call instead of being used for timing.
add_executable(streambench_memprobe bench_main.cpp alloc_tracker.cpp)
target_compile_definitions(streambench_memprobe PRIVATE STREAMBENCH_MEMPROBE=1)
target_link_libraries(streambench_memprobe PRIVATE streambench)
