## SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
## SPDX-License-Identifier: MIT

cmake_minimum_required(VERSION 3.5)

# Host unit tests for timpani-n.
#
# Built from the timpani-n tree with -DBUILD_TESTS=ON, or on its own:
#   cmake -S timpani-n/tests -B build-tests && cmake --build build-tests
#   ctest --test-dir build-tests --output-on-failure
# The stand-alone form needs only a C++ compiler and GoogleTest, so the
# scheduler rules shared with the BPF program can be tested without the BPF
# toolchain. On a host without the Linux UAPI headers, compat/ supplies
# <linux/types.h>.
if(CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR)
    project(timpani-n-tests LANGUAGES CXX)
    set(CMAKE_CXX_STANDARD 17)
    set(CMAKE_CXX_STANDARD_REQUIRED ON)
    enable_testing()
endif()

find_package(GTest REQUIRED)

include(CheckIncludeFileCXX)
check_include_file_cxx(linux/types.h TIMPANI_HAVE_LINUX_TYPES_H)

# job_fsm.h: L2 execution-interval state machine and CBS window rules.
add_executable(test_job_fsm test_job_fsm.cpp)
target_include_directories(test_job_fsm PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../src/bpf
)
if(NOT TIMPANI_HAVE_LINUX_TYPES_H)
    target_include_directories(test_job_fsm PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/compat
    )
endif()
target_compile_options(test_job_fsm PRIVATE -Wall -Wextra -Werror)
target_link_libraries(test_job_fsm
    GTest::gtest
    GTest::gtest_main
    pthread
)

add_test(NAME JobFsmTest COMMAND test_job_fsm)
set_tests_properties(JobFsmTest PROPERTIES
    TIMEOUT 30
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)

# l2_queue.h: per-CPU L2 queue ids and the routing rules of the scheduler.
add_executable(test_l2_queue test_l2_queue.cpp)
target_include_directories(test_l2_queue PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../src/bpf
)
if(NOT TIMPANI_HAVE_LINUX_TYPES_H)
    target_include_directories(test_l2_queue PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/compat
    )
endif()
target_compile_options(test_l2_queue PRIVATE -Wall -Wextra -Werror)
target_link_libraries(test_l2_queue
    GTest::gtest
    GTest::gtest_main
    pthread
)

add_test(NAME L2QueueTest COMMAND test_l2_queue)
set_tests_properties(L2QueueTest PROPERTIES
    TIMEOUT 30
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)

# replenisher.{h,cpp}: backup replenishment loop, with a fake kick backend.
add_executable(test_replenisher
    test_replenisher.cpp
    ../src/replenisher.cpp
)
target_include_directories(test_replenisher PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../src
)
target_compile_options(test_replenisher PRIVATE -Wall -Wextra -Werror)
target_link_libraries(test_replenisher
    GTest::gtest
    GTest::gtest_main
    pthread
)

add_test(NAME ReplenisherTest COMMAND test_replenisher)
set_tests_properties(ReplenisherTest PROPERTIES
    TIMEOUT 60
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)

# replenish_kicker.{h,cpp}, bpf_replenish_port.h: kick backend that runs the
# BPF program timpani_replenish_kick, with a fake port in its place.
add_executable(test_replenish_kicker
    test_replenish_kicker.cpp
    ../src/replenish_kicker.cpp
    ../src/replenisher.cpp
)
target_include_directories(test_replenish_kicker PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../src
)
if(NOT TIMPANI_HAVE_LINUX_TYPES_H)
    target_include_directories(test_replenish_kicker PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/compat
    )
endif()
target_compile_options(test_replenish_kicker PRIVATE -Wall -Wextra -Werror)
target_link_libraries(test_replenish_kicker
    GTest::gtest
    GTest::gtest_main
    pthread
)

add_test(NAME ReplenishKickerTest COMMAND test_replenish_kicker)
set_tests_properties(ReplenishKickerTest PROPERTIES
    TIMEOUT 60
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)

# replenish_report.{h,cpp}: the log line with the counters of the backup
# replenishment.
add_executable(test_replenish_report
    test_replenish_report.cpp
    ../src/replenish_report.cpp
)
target_include_directories(test_replenish_report PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../src
)
if(NOT TIMPANI_HAVE_LINUX_TYPES_H)
    target_include_directories(test_replenish_report PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/compat
    )
endif()
target_compile_options(test_replenish_report PRIVATE -Wall -Wextra -Werror)
target_link_libraries(test_replenish_report
    GTest::gtest
    GTest::gtest_main
    pthread
)

add_test(NAME ReplenishReportTest COMMAND test_replenish_report)
set_tests_properties(ReplenishReportTest PROPERTIES
    TIMEOUT 30
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)
