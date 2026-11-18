# Compiler used for every build of streambench (read before project()).
# Pinned: Ubuntu 24.04 (noble) arm64, clang 18.1.3 with libstdc++ 13, CMake 3.28.3.
if(NOT DEFINED CMAKE_CXX_COMPILER AND NOT DEFINED ENV{CXX})
  set(CMAKE_CXX_COMPILER clang++)
endif()
