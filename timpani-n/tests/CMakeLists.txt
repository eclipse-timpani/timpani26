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

# task_name_map.h: task hash to task name, for the task_id of a BPF fault
# report (feature 008 P1). Header-only.
add_executable(test_task_name_map test_task_name_map.cpp)
target_include_directories(test_task_name_map PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../src
)
target_compile_options(test_task_name_map PRIVATE -Wall -Wextra -Werror)
target_link_libraries(test_task_name_map
    GTest::gtest
    GTest::gtest_main
    pthread
)

add_test(NAME TaskNameMapTest COMMAND test_task_name_map)
set_tests_properties(TaskNameMapTest PROPERTIES
    TIMEOUT 30
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)

# fault_identity.h: node and time of a fault report sent by
# NodeClient::send_fault (feature 008 P1). Header-only.
add_executable(test_fault_identity test_fault_identity.cpp)
target_include_directories(test_fault_identity PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../src
)
target_compile_options(test_fault_identity PRIVATE -Wall -Wextra -Werror)
target_link_libraries(test_fault_identity
    GTest::gtest
    GTest::gtest_main
    pthread
)

add_test(NAME FaultIdentityTest COMMAND test_fault_identity)
set_tests_properties(FaultIdentityTest PROPERTIES
    TIMEOUT 30
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)

# dmiss_report_gate.h: one DMISS report per workload, shared by the TT
# path (FaultMonitor) and the L2 path (EvtRuntime); a report that was not
# sent gives its claim back. Header-only.
add_executable(test_dmiss_report_gate test_dmiss_report_gate.cpp)
target_include_directories(test_dmiss_report_gate PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../src
)
target_compile_options(test_dmiss_report_gate PRIVATE -Wall -Wextra -Werror)
target_link_libraries(test_dmiss_report_gate
    GTest::gtest
    GTest::gtest_main
    pthread
)

add_test(NAME DmissReportGateTest COMMAND test_dmiss_report_gate)
set_tests_properties(DmissReportGateTest PROPERTIES
    TIMEOUT 30
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)

# tt_dmiss_decision.h: what FaultMonitor does with one TT deadline miss
# (count, limit, workload gate) and with the claim of a report that was not
# sent. Header-only.
add_executable(test_tt_dmiss_decision test_tt_dmiss_decision.cpp)
target_include_directories(test_tt_dmiss_decision PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../src
)
target_compile_options(test_tt_dmiss_decision PRIVATE -Wall -Wextra -Werror)
target_link_libraries(test_tt_dmiss_decision
    GTest::gtest
    GTest::gtest_main
    pthread
)

add_test(NAME TtDmissDecisionTest COMMAND test_tt_dmiss_decision)
set_tests_properties(TtDmissDecisionTest PROPERTIES
    TIMEOUT 30
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)

# fault_send_result.h: result of NodeClient::send_fault and the node log
# line of a fault report that was not sent. Header-only.
add_executable(test_fault_send_result test_fault_send_result.cpp)
target_include_directories(test_fault_send_result PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../src
)
target_compile_options(test_fault_send_result PRIVATE -Wall -Wextra -Werror)
target_link_libraries(test_fault_send_result
    GTest::gtest
    GTest::gtest_main
    pthread
)

add_test(NAME FaultSendResultTest COMMAND test_fault_send_result)
set_tests_properties(FaultSendResultTest PROPERTIES
    TIMEOUT 30
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)

# late_binding.h: task names the last full-table apply could not find, for
# the late binding scan of main.cpp (feature 008 P1). Header-only.
add_executable(test_late_binding test_late_binding.cpp)
target_include_directories(test_late_binding PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../src
)
target_compile_options(test_late_binding PRIVATE -Wall -Wextra -Werror)
target_link_libraries(test_late_binding
    GTest::gtest
    GTest::gtest_main
    pthread
)

add_test(NAME LateBindingTest COMMAND test_late_binding)
set_tests_properties(LateBindingTest PROPERTIES
    TIMEOUT 30
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)

# l2_cpu_check.h: allowed-CPU check before an L2 task is bound, its error
# record and its answer to the late binding scan (SRS-008 FR-N-033).
# Header-only.
add_executable(test_l2_cpu_check test_l2_cpu_check.cpp)
target_include_directories(test_l2_cpu_check PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../src
)
target_compile_options(test_l2_cpu_check PRIVATE -Wall -Wextra -Werror)
target_link_libraries(test_l2_cpu_check
    GTest::gtest
    GTest::gtest_main
    pthread
)

add_test(NAME L2CpuCheckTest COMMAND test_l2_cpu_check)
set_tests_properties(L2CpuCheckTest PROPERTIES
    TIMEOUT 30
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

# evt_shm_owner.{h,cpp} and deadline_monitor.{h,cpp}: daemon side of the
# Event object (feature 008 P1). They use the library's test object name,
# so they run serially with the library test.
foreach(evtd_test evt_shm_owner deadline_monitor)
    add_executable(test_${evtd_test}
        test_${evtd_test}.cpp
        ../src/evt_shm_owner.cpp
        ../src/deadline_monitor.cpp
    )
    target_include_directories(test_${evtd_test} PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/../src
    )
    target_compile_options(test_${evtd_test} PRIVATE -Wall -Wextra -Werror)
    target_link_libraries(test_${evtd_test}
        timpani_evt_hosttest
        GTest::gtest
        GTest::gtest_main
        pthread
    )
    if(NOT APPLE)
        target_link_libraries(test_${evtd_test} rt)
    endif()
endforeach()

add_test(NAME EvtShmOwnerTest COMMAND test_evt_shm_owner)
set_tests_properties(EvtShmOwnerTest PROPERTIES
    TIMEOUT 60
    RUN_SERIAL ON
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)
add_test(NAME DeadlineMonitorTest COMMAND test_deadline_monitor)
set_tests_properties(DeadlineMonitorTest PROPERTIES
    TIMEOUT 120
    RUN_SERIAL ON
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)

# evt_fault_poller.{h,cpp}: count path of FaultMonitor for L2 sources
# (feature 008 P1). Uses an object on the heap only, no shared memory.
add_executable(test_evt_fault_poller
    test_evt_fault_poller.cpp
    ../src/evt_fault_poller.cpp
)
target_include_directories(test_evt_fault_poller PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../src
)
target_compile_options(test_evt_fault_poller PRIVATE -Wall -Wextra -Werror)
target_link_libraries(test_evt_fault_poller
    GTest::gtest
    GTest::gtest_main
    pthread
)

add_test(NAME EvtFaultPollerTest COMMAND test_evt_fault_poller)
set_tests_properties(EvtFaultPollerTest PROPERTIES
    TIMEOUT 60
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)

# evt_runtime.{h,cpp}: daemon wiring of the Event object (owner, fault
# poller) for main.cpp (feature 008 P1); the tests add a deadline monitor. Posts through the library
# under its test object name, so it runs serially with the other tests.
add_executable(test_evt_runtime
    test_evt_runtime.cpp
    ../src/evt_runtime.cpp
    ../src/evt_shm_owner.cpp
    ../src/deadline_monitor.cpp
    ../src/evt_fault_poller.cpp
)
target_include_directories(test_evt_runtime PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../src
)
target_compile_options(test_evt_runtime PRIVATE -Wall -Wextra -Werror)
target_link_libraries(test_evt_runtime
    timpani_evt_hosttest
    GTest::gtest
    GTest::gtest_main
    pthread
)
if(NOT APPLE)
    target_link_libraries(test_evt_runtime rt)
endif()

add_test(NAME EvtRuntimeTest COMMAND test_evt_runtime)
set_tests_properties(EvtRuntimeTest PROPERTIES
    TIMEOUT 60
    RUN_SERIAL ON
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)

# Feature 013 P1, deadline miss monitor.
# timpani_ttjob_shm*.h, tt_release_log.h, tt_owner_table.h, tt_monitor_stats.h
# and tt_release_publish.h are header-only; the others add their source file.
function(timpani_add_dm_test target test_name timeout)
    add_executable(${target} ${target}.cpp ${ARGN})
    target_include_directories(${target} PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/../src
    )
    target_compile_options(${target} PRIVATE -Wall -Wextra -Werror)
    target_link_libraries(${target}
        GTest::gtest
        GTest::gtest_main
        pthread
    )
    if(NOT APPLE)
        target_link_libraries(${target} rt)
    endif()
    add_test(NAME ${test_name} COMMAND ${target})
    set_tests_properties(${test_name} PROPERTIES
        TIMEOUT ${timeout}
        WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
    )
endfunction()

timpani_add_dm_test(test_timpani_ttjob_shm TimpaniTtjobShmTest 30)
timpani_add_dm_test(test_timpani_ttjob_race TimpaniTtjobRaceTest 120)
timpani_add_dm_test(test_tt_release_log TtReleaseLogTest 60)
timpani_add_dm_test(test_tt_owner_table TtOwnerTableTest 60)
timpani_add_dm_test(test_tt_jitter_stats TtJitterStatsTest 60
    ../src/tt_jitter_stats.cpp)
timpani_add_dm_test(test_tt_monitor_stats TtMonitorStatsTest 60)
timpani_add_dm_test(test_tt_release_publish TtReleasePublishTest 30)
timpani_add_dm_test(test_tt_owner_image TtOwnerImageTest 30
    ../src/tt_owner_image.cpp)
timpani_add_dm_test(test_tt_deadline_source TtDeadlineSourceTest 60
    ../src/tt_deadline_source.cpp)
timpani_add_dm_test(test_tt_scan_race TtScanRaceTest 120
    ../src/tt_deadline_source.cpp)
timpani_add_dm_test(test_tt_miss_reporter TtMissReporterTest 60
    ../src/tt_miss_reporter.cpp
    ../src/evt_fault_poller.cpp)
timpani_add_dm_test(test_ttjob_shm_owner TtjobShmOwnerTest 60
    ../src/ttjob_shm_owner.cpp)
set_tests_properties(TtjobShmOwnerTest PROPERTIES RUN_SERIAL ON)

# FaultMonitor::add_dmiss with the mock libbpf header of ../test.
timpani_add_dm_test(test_fault_monitor_dmiss FaultMonitorDmissTest 30
    ../src/fault_monitor.cpp)
target_include_directories(test_fault_monitor_dmiss BEFORE PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../test/mock_bpf
)
if(NOT TIMPANI_HAVE_LINUX_TYPES_H)
    target_include_directories(test_fault_monitor_dmiss PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/compat
    )
endif()

# deadline_service.{h,cpp}: start and stop order with a real Event object
# under the library's test name, so it runs serially.
timpani_add_dm_test(test_deadline_service DeadlineServiceTest 60
    ../src/deadline_service.cpp
    ../src/deadline_monitor.cpp
    ../src/tt_deadline_source.cpp
    ../src/tt_miss_reporter.cpp
    ../src/ttjob_shm_owner.cpp
    ../src/evt_runtime.cpp
    ../src/evt_shm_owner.cpp
    ../src/evt_fault_poller.cpp)
target_link_libraries(test_deadline_service timpani_evt_hosttest)
set_tests_properties(DeadlineServiceTest PROPERTIES RUN_SERIAL ON)

# spsc_ring.h: hand-over ring of the SOME/IP sample (feature 008 P1). The
# header lives in examples/someip; it is plain C++ so it is tested here.
add_executable(test_spsc_ring test_spsc_ring.cpp)
target_include_directories(test_spsc_ring PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/../../examples/someip/include
)
target_compile_options(test_spsc_ring PRIVATE -Wall -Wextra -Werror)
target_link_libraries(test_spsc_ring
    GTest::gtest
    GTest::gtest_main
    pthread
)

add_test(NAME SpscRingTest COMMAND test_spsc_ring)
set_tests_properties(SpscRingTest PROPERTIES
    TIMEOUT 30
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)

# explain/: host scenario runner of the explain mode and its tests.
add_subdirectory(explain)
