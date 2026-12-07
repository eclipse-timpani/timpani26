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
    project(timpani-n-tests LANGUAGES C CXX)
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

# timpani_evt_shm.h: /timpani_evt layout and the pure Event protocol
# (feature 008 P1), deterministic tests and thread races. Header-only.
foreach(evt_test timpani_evt_shm timpani_evt_edge timpani_evt_race)
    add_executable(test_${evt_test} test_${evt_test}.cpp)
    target_compile_options(test_${evt_test} PRIVATE -Wall -Wextra -Werror)
    target_link_libraries(test_${evt_test}
        GTest::gtest
        GTest::gtest_main
        pthread
    )
endforeach()

add_test(NAME TimpaniEvtShmTest COMMAND test_timpani_evt_shm)
set_tests_properties(TimpaniEvtShmTest PROPERTIES
    TIMEOUT 30
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)
add_test(NAME TimpaniEvtEdgeTest COMMAND test_timpani_evt_edge)
set_tests_properties(TimpaniEvtEdgeTest PROPERTIES
    TIMEOUT 30
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)
add_test(NAME TimpaniEvtRaceTest COMMAND test_timpani_evt_race)
set_tests_properties(TimpaniEvtRaceTest PROPERTIES
    TIMEOUT 120
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)

# libtimpani_evt through a real shared memory mapping. The library is built
# here with a test object name so a running timpani-n is not disturbed.
set(TIMPANI_EVT_TEST_SHM_PATH "/timpani_evt_hosttest")
add_library(timpani_evt_hosttest STATIC
    ${CMAKE_CURRENT_SOURCE_DIR}/../../sample-apps/src/libtimpani_evt.c
)
set_target_properties(timpani_evt_hosttest PROPERTIES
    C_STANDARD 11
    C_STANDARD_REQUIRED ON
)
target_compile_definitions(timpani_evt_hosttest PUBLIC
    TIMPANI_EVT_SHM_PATH="${TIMPANI_EVT_TEST_SHM_PATH}"
)
target_compile_options(timpani_evt_hosttest PRIVATE -Wall -Wextra -Werror)

add_executable(test_timpani_evt_lib test_timpani_evt_lib.cpp)
target_compile_options(test_timpani_evt_lib PRIVATE -Wall -Wextra -Werror)
target_link_libraries(test_timpani_evt_lib
    timpani_evt_hosttest
    GTest::gtest
    GTest::gtest_main
    pthread
)
if(NOT APPLE)
    target_link_libraries(test_timpani_evt_lib rt)
endif()

add_test(NAME TimpaniEvtLibTest COMMAND test_timpani_evt_lib)
set_tests_properties(TimpaniEvtLibTest PROPERTIES
    TIMEOUT 60
    RUN_SERIAL ON
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)
