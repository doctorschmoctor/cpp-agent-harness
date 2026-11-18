cmake_minimum_required(VERSION 3.28)
include(cmake/StreambenchToolchain.cmake)
project(streambench VERSION 1.0.0 LANGUAGES CXX)

include(cmake/StreambenchFlags.cmake)

# Every .cpp under src/ belongs to the library; modules may add files freely.
file(GLOB_RECURSE STREAMBENCH_SOURCES CONFIGURE_DEPENDS
     "${PROJECT_SOURCE_DIR}/src/*.cpp")

add_library(streambench STATIC ${STREAMBENCH_SOURCES})
target_include_directories(streambench
  PUBLIC  "${PROJECT_SOURCE_DIR}/include"
  PRIVATE "${PROJECT_SOURCE_DIR}/src")

add_executable(streambench_cli cli/main.cpp cli/commands.cpp)
target_link_libraries(streambench_cli PRIVATE streambench)
set_target_properties(streambench_cli PROPERTIES OUTPUT_NAME streambench)

add_subdirectory(tools/gen)
add_subdirectory(bench)

enable_testing()
add_subdirectory(tests)
