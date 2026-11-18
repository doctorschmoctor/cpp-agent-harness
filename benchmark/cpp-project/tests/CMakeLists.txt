set(STREAMBENCH_TESTS
  test_parse
  test_snapshot
  test_filter
  test_group
  test_rolling
  test_detect
  test_order
  test_dedup
  test_format
  test_session
  test_merge
  test_validate
  test_cli)

foreach(name IN LISTS STREAMBENCH_TESTS)
  add_executable(${name} ${name}.cpp)
  target_link_libraries(${name} PRIVATE streambench)
  add_test(NAME ${name} COMMAND ${name})
endforeach()

target_sources(test_cli PRIVATE ${PROJECT_SOURCE_DIR}/cli/commands.cpp)
target_include_directories(test_cli PRIVATE ${PROJECT_SOURCE_DIR}/cli)
set_tests_properties(test_snapshot test_cli PROPERTIES
  ENVIRONMENT "STREAMBENCH_TEST_TMP=${CMAKE_CURRENT_BINARY_DIR}")
