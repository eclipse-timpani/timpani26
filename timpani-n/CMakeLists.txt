## SPDX header
# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: MIT

cmake_minimum_required(VERSION 3.5)

# Read version from VERSION file
# Try local VERSION first (for container/package builds), then parent directory
if(EXISTS "${CMAKE_SOURCE_DIR}/VERSION")
    file(READ "${CMAKE_SOURCE_DIR}/VERSION" VERSION_CONTENT)
elseif(EXISTS "${CMAKE_SOURCE_DIR}/../VERSION")
    file(READ "${CMAKE_SOURCE_DIR}/../VERSION" VERSION_CONTENT)
else()
    set(VERSION_CONTENT "0.0.0-dev")
    message(WARNING "VERSION file not found, using default: ${VERSION_CONTENT}")
endif()
string(STRIP "${VERSION_CONTENT}" PROJECT_VERSION_STRING)

# project name and version
project(timpani-n VERSION ${PROJECT_VERSION_STRING} DESCRIPTION "Timpani-n RT Execution Engine")

# Get Git commit hash for version tracking
# First check if passed via -DGIT_COMMIT_HASH (for container/package builds)
if(NOT DEFINED GIT_COMMIT_HASH OR GIT_COMMIT_HASH STREQUAL "unknown")
    execute_process(
        COMMAND git rev-parse --short HEAD
        WORKING_DIRECTORY ${CMAKE_SOURCE_DIR}
        OUTPUT_VARIABLE GIT_COMMIT_HASH
        OUTPUT_STRIP_TRAILING_WHITESPACE
        ERROR_QUIET
    )
endif()
if(NOT GIT_COMMIT_HASH)
    set(GIT_COMMIT_HASH "unknown")
endif()

# Get build timestamp
string(TIMESTAMP BUILD_TIMESTAMP "%Y-%m-%d %H:%M:%S UTC" UTC)

# Generate version header with actual source info
configure_file(
    ${CMAKE_SOURCE_DIR}/src/version.h.in
    ${CMAKE_BINARY_DIR}/version.h
    @ONLY
)

# Set cmake module path
list(APPEND CMAKE_MODULE_PATH "${CMAKE_SOURCE_DIR}")

# C++ standard
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

# BPF build option
option(CONFIG_TRACE_BPF "Enable eBPF sched_ext scheduler" ON)
option(CONFIG_TRACE_BPF_EVENT "Enable eBPF schedstat tracing for gpdata output" OFF)
option(BUILD_TESTS "Build unit tests" OFF)
set(TIMPANI_KERNEL_BTF_FILE "/sys/kernel/btf/vmlinux" CACHE FILEPATH
    "BTF ELF file for the kernel targeted by the sched_ext BPF build")
option(TIMPANI_SCX_ENQ_LAST
    "Throttle a CBS task that is alone on its CPU (SCX_OPS_ENQ_LAST). Not verified on a target; see src/bpf/timpani.bpf.c"
    OFF)
if(TIMPANI_SCX_ENQ_LAST)
    set(TIMPANI_SCX_ENQ_LAST_VALUE 1)
else()
    set(TIMPANI_SCX_ENQ_LAST_VALUE 0)
endif()
# The daemon and the BPF scheduler must agree on it.
add_compile_definitions(TIMPANI_SCX_ENQ_LAST=${TIMPANI_SCX_ENQ_LAST_VALUE})
set(TIMPANI_SCX_API "AUTO" CACHE STRING
    "sched_ext API family: AUTO, LEGACY, or DSQ")
set_property(CACHE TIMPANI_SCX_API PROPERTY STRINGS AUTO LEGACY DSQ)

if(CONFIG_TRACE_BPF)
    find_program(BPFTOOL_EXECUTABLE bpftool)
    if(NOT BPFTOOL_EXECUTABLE)
        message(FATAL_ERROR "bpftool is required when CONFIG_TRACE_BPF=ON")
    endif()
    if(NOT EXISTS "${TIMPANI_KERNEL_BTF_FILE}")
        message(FATAL_ERROR
            "Kernel BTF not found: ${TIMPANI_KERNEL_BTF_FILE}. Set TIMPANI_KERNEL_BTF_FILE to the target kernel's BTF ELF.")
    endif()
    # Re-run API detection when the target BTF changes (e.g. kernel upgrade)
    set_property(DIRECTORY APPEND PROPERTY
        CMAKE_CONFIGURE_DEPENDS "${TIMPANI_KERNEL_BTF_FILE}")

    execute_process(
        COMMAND "${BPFTOOL_EXECUTABLE}" btf dump file "${TIMPANI_KERNEL_BTF_FILE}" format raw
        RESULT_VARIABLE TIMPANI_BTF_RESULT
        OUTPUT_VARIABLE TIMPANI_KERNEL_BTF
        ERROR_VARIABLE TIMPANI_BTF_ERROR
    )
    if(NOT "${TIMPANI_BTF_RESULT}" STREQUAL "0")
        message(FATAL_ERROR
            "Could not read kernel BTF ${TIMPANI_KERNEL_BTF_FILE}: ${TIMPANI_BTF_ERROR}")
    endif()

    string(TOUPPER "${TIMPANI_SCX_API}" TIMPANI_SCX_API_SELECTED)
    if(TIMPANI_SCX_API_SELECTED STREQUAL "AUTO")
        set(TIMPANI_HAS_NEW_DSQ_API TRUE)
        foreach(symbol scx_bpf_dsq_insert scx_bpf_dsq_move scx_bpf_dsq_move_to_local)
            string(FIND "${TIMPANI_KERNEL_BTF}" "FUNC '${symbol}'" symbol_position)
            if(symbol_position EQUAL -1)
                set(TIMPANI_HAS_NEW_DSQ_API FALSE)
            endif()
        endforeach()

        set(TIMPANI_HAS_LEGACY_DSQ_API TRUE)
        foreach(symbol scx_bpf_dispatch scx_bpf_dispatch_from_dsq scx_bpf_consume)
            string(FIND "${TIMPANI_KERNEL_BTF}" "FUNC '${symbol}'" symbol_position)
            if(symbol_position EQUAL -1)
                set(TIMPANI_HAS_LEGACY_DSQ_API FALSE)
            endif()
        endforeach()

        if(TIMPANI_HAS_NEW_DSQ_API)
            set(TIMPANI_SCX_API_SELECTED "DSQ")
        elseif(TIMPANI_HAS_LEGACY_DSQ_API)
            set(TIMPANI_SCX_API_SELECTED "LEGACY")
        else()
            message(FATAL_ERROR
                "Target kernel BTF exposes neither the complete legacy nor DSQ sched_ext API")
        endif()
    elseif(NOT TIMPANI_SCX_API_SELECTED STREQUAL "LEGACY" AND
           NOT TIMPANI_SCX_API_SELECTED STREQUAL "DSQ")
        message(FATAL_ERROR
            "TIMPANI_SCX_API must be AUTO, LEGACY, or DSQ (got '${TIMPANI_SCX_API}')")
    endif()

    if(TIMPANI_SCX_API_SELECTED STREQUAL "DSQ")
        set(TIMPANI_SCX_USE_NEW_DSQ_API 1)
        set(TIMPANI_REQUIRED_DSQ_KFUNCS
            scx_bpf_dsq_insert scx_bpf_dsq_move scx_bpf_dsq_move_to_local)
    else()
        set(TIMPANI_SCX_USE_NEW_DSQ_API 0)
        set(TIMPANI_REQUIRED_DSQ_KFUNCS
            scx_bpf_dispatch scx_bpf_dispatch_from_dsq scx_bpf_consume)
    endif()
    list(APPEND TIMPANI_REQUIRED_DSQ_KFUNCS
        scx_bpf_create_dsq scx_bpf_kick_cpu
        bpf_iter_scx_dsq_new bpf_iter_scx_dsq_next bpf_iter_scx_dsq_destroy)
    foreach(symbol ${TIMPANI_REQUIRED_DSQ_KFUNCS})
        string(FIND "${TIMPANI_KERNEL_BTF}" "FUNC '${symbol}'" symbol_position)
        if(symbol_position EQUAL -1)
            message(FATAL_ERROR
                "Target kernel BTF is missing required sched_ext kfunc '${symbol}'")
        endif()
    endforeach()
    message(STATUS
        "Using sched_ext ${TIMPANI_SCX_API_SELECTED} API from ${TIMPANI_KERNEL_BTF_FILE}")
endif()

set(TIMPANI_ENABLE_GPDATA OFF)
if(CONFIG_TRACE_BPF_EVENT AND NOT CONFIG_TRACE_BPF)
    message(WARNING "CONFIG_TRACE_BPF_EVENT=ON requires CONFIG_TRACE_BPF=ON. gpdata tracing will be disabled.")
endif()
if(CONFIG_TRACE_BPF AND CONFIG_TRACE_BPF_EVENT)
    set(TIMPANI_ENABLE_GPDATA ON)
endif()

option(BUILD_TESTS "Build unit tests" OFF)

if(CONFIG_TRACE_BPF OR NOT BUILD_TESTS)
# GRPC / Protobuf definitions for node_control.proto
set(TIMPANI_O_PROTO_DIR "${CMAKE_SOURCE_DIR}/../timpani-o/proto")
find_package(gRPC QUIET)
if (gRPC_FOUND)
    set(NODE_GRPC_LIB gRPC::grpc++)
else()
    find_package(PkgConfig REQUIRED)
    pkg_search_module(GRPC REQUIRED IMPORTED_TARGET grpc)
    pkg_search_module(GRPCPP REQUIRED IMPORTED_TARGET grpc++)
    set(NODE_GRPC_LIB PkgConfig::GRPCPP)
endif()
find_package(Protobuf REQUIRED)

find_program(GRPC_CPP_PLUGIN_EXECUTABLE grpc_cpp_plugin)
if(NOT GRPC_CPP_PLUGIN_EXECUTABLE)
    message(FATAL_ERROR "grpc_cpp_plugin not found")
endif()

set(PROTO_FILE "${TIMPANI_O_PROTO_DIR}/node_control.proto")
set(NODE_CONTROL_PROTO_SRC "${CMAKE_BINARY_DIR}/node_control.pb.cc")
set(NODE_CONTROL_PROTO_HDR "${CMAKE_BINARY_DIR}/node_control.pb.h")
set(NODE_CONTROL_GRPC_SRC "${CMAKE_BINARY_DIR}/node_control.grpc.pb.cc")
set(NODE_CONTROL_GRPC_HDR "${CMAKE_BINARY_DIR}/node_control.grpc.pb.h")

add_custom_command(
    OUTPUT "${NODE_CONTROL_PROTO_SRC}" "${NODE_CONTROL_PROTO_HDR}" "${NODE_CONTROL_GRPC_SRC}" "${NODE_CONTROL_GRPC_HDR}"
    COMMAND ${PROTOBUF_PROTOC_EXECUTABLE}
    ARGS --grpc_out="${CMAKE_BINARY_DIR}"
         --cpp_out="${CMAKE_BINARY_DIR}"
         -I "${TIMPANI_O_PROTO_DIR}"
         --plugin=protoc-gen-grpc="${GRPC_CPP_PLUGIN_EXECUTABLE}"
         "${PROTO_FILE}"
    DEPENDS "${PROTO_FILE}"
)

if(CONFIG_TRACE_BPF)
    message(STATUS "CONFIG_TRACE_BPF is ON - Building sched_ext BPF scheduler")

    include(ExternalProject)

    # Path to the shared libbpf in the TIMPANI root
    set(SHARED_LIBBPF_PATH "${CMAKE_SOURCE_DIR}/../libbpf")

    # Manually define libbpf project to point to the shared root
    ExternalProject_Add(libbpf
        SOURCE_DIR "${SHARED_LIBBPF_PATH}"
        CONFIGURE_COMMAND ""
        BUILD_COMMAND make -C <SOURCE_DIR>/src BUILD_STATIC_ONLY=1 DESTDIR=<BINARY_DIR> OBJDIR=<BINARY_DIR>/obj install
        INSTALL_COMMAND ""
        BINARY_DIR "${CMAKE_BINARY_DIR}/libbpf"
    )

    # Load bpf.cmake
    include(bpf)

    # BPF include path and selected sched_ext API for clang
    set(BPF_EXTRA_CFLAGS
        "-I${SHARED_LIBBPF_PATH}/src"
        "-DTIMPANI_SCX_USE_NEW_DSQ_API=${TIMPANI_SCX_USE_NEW_DSQ_API}"
        "-DTIMPANI_SCX_ENQ_LAST=${TIMPANI_SCX_ENQ_LAST_VALUE}")

    add_compile_definitions(CONFIG_TRACE_BPF=1)

    include_directories(${CMAKE_BINARY_DIR}/libbpf/usr/include)

    # Build sched_ext BPF scheduler (timpani.bpf.c). The headers it includes
    # are listed so that a change in one of them rebuilds the object and the
    # skeleton: user space reads the same structs from maps.h.
    ADD_BPF(src/bpf_loader.cpp src/bpf/timpani.bpf.c timpani.bpf.o timpani.skel.h
        "${CMAKE_SOURCE_DIR}/src/bpf/maps.h"
        "${CMAKE_SOURCE_DIR}/src/bpf/job_fsm.h"
        "${CMAKE_SOURCE_DIR}/src/bpf/l2_queue.h")

    if(TIMPANI_ENABLE_GPDATA)
        message(STATUS "CONFIG_TRACE_BPF_EVENT is ON - Building schedstat BPF tracer")
        add_compile_definitions(CONFIG_TRACE_BPF_EVENT=1)
        ADD_BPF(src/schedstat_monitor.cpp src/bpf/schedstat.bpf.c schedstat.bpf.o schedstat.skel.h)
    endif()
endif()

# timpani-n C++ sources (DDR-006 rework)
set(TIMPANI_N_SOURCES
    src/main.cpp
    src/timer_master.cpp
    src/tt_jitter_stats.cpp
    src/bpf_loader.cpp
    src/fault_monitor.cpp
    src/replenisher.cpp
    src/replenish_kicker.cpp
    src/replenish_report.cpp
    src/task_registry.cpp
    src/phase0_prepare.cpp
    src/phase0_handover.cpp
    src/phase0_attempt.cpp
    # DDR-009: /timpani_data owner
    src/data_shm_owner.cpp
    # Feature 008 P1: L2 Event object /timpani_evt (daemon side)
    src/evt_shm_owner.cpp
    src/deadline_monitor.cpp
    src/evt_fault_poller.cpp
    src/evt_runtime.cpp
    # Feature 013 P1: deadline monitor for TT Jobs
    src/tt_owner_image.cpp
    src/tt_deadline_source.cpp
    src/tt_miss_reporter.cpp
    src/ttjob_shm_owner.cpp
    src/deadline_service.cpp
    src/grpc/node_client.cpp
    ${NODE_CONTROL_PROTO_SRC}
    ${NODE_CONTROL_GRPC_SRC}
)

if(TIMPANI_ENABLE_GPDATA)
    list(APPEND TIMPANI_N_SOURCES
        src/gpdata_writer.cpp
        src/schedstat_monitor.cpp
    )
endif()

add_executable(timpani-n ${TIMPANI_N_SOURCES})

# BPF dependencies
if(CONFIG_TRACE_BPF)
    add_dependencies(timpani-n libbpf)
    target_include_directories(timpani-n PRIVATE
        ${CMAKE_BINARY_DIR}
        ${CMAKE_BINARY_DIR}/libbpf/usr/include
    )
    target_link_libraries(timpani-n
        ${CMAKE_BINARY_DIR}/libbpf/obj/libbpf.a
        elf z
    )
endif()

# Optimization
target_compile_options(timpani-n PRIVATE -O3 -flto -funroll-loops -ffast-math -fomit-frame-pointer)
set_target_properties(timpani-n PROPERTIES LINK_FLAGS "-flto -O3")

# Link libraries
target_link_libraries(timpani-n
    ${NODE_GRPC_LIB}
    protobuf::libprotobuf
    pthread
    rt
)

target_include_directories(timpani-n
    PUBLIC ${CMAKE_SOURCE_DIR}/src
    PUBLIC ${CMAKE_BINARY_DIR}
)

# Unit tests. Defined here, not in a subdirectory, so they can reuse the
# generated node_control protobuf sources. They need neither BPF nor gRPC.
if(BUILD_TESTS)
    enable_testing()
    find_package(GTest REQUIRED)

    add_executable(test_phase0_prepare
        tests/test_phase0_prepare.cpp
        src/phase0_prepare.cpp
        ${NODE_CONTROL_PROTO_SRC}
    )
    target_include_directories(test_phase0_prepare PRIVATE
        ${CMAKE_SOURCE_DIR}/src
        ${CMAKE_BINARY_DIR}
    )
    target_link_libraries(test_phase0_prepare
        GTest::gtest
        GTest::gtest_main
        protobuf::libprotobuf
        pthread
    )
    if(NOT APPLE)
        target_link_libraries(test_phase0_prepare rt)
    endif()

    add_test(NAME Phase0PrepareTest COMMAND test_phase0_prepare)
    set_tests_properties(Phase0PrepareTest PROPERTIES TIMEOUT 30)

    # P0-T03: bank routing / handover / staging state machine. Header-only
    # free functions, so no BPF, libbpf, or protobuf dependency.
    add_executable(test_bpf_loader
        tests/test_bpf_loader.cpp
    )
    target_include_directories(test_bpf_loader PRIVATE
        ${CMAKE_SOURCE_DIR}/src
        ${CMAKE_BINARY_DIR}
    )
    target_link_libraries(test_bpf_loader
        GTest::gtest
        GTest::gtest_main
        pthread
    )

    add_test(NAME BpfLoaderBankTest COMMAND test_bpf_loader)
    set_tests_properties(BpfLoaderBankTest PROPERTIES TIMEOUT 30)

    # P0-T05: /timpani_ttsched publication protocol shared by TimerMaster and
    # libttsched. Header-only, so no futex, BPF, or protobuf dependency.
    add_executable(test_libttsched
        tests/test_libttsched.cpp
    )
    target_link_libraries(test_libttsched
        GTest::gtest
        GTest::gtest_main
        pthread
    )

    add_test(NAME TtschedShmTest COMMAND test_libttsched)
    set_tests_properties(TtschedShmTest PROPERTIES TIMEOUT 30)

    # P0-T04: boundary handover between the coordinator and the resident RT
    # engine, and the SHM writer. Kernel and clock access are injected.
    add_executable(test_phase0_handover
        tests/test_phase0_handover.cpp
        src/phase0_handover.cpp
        src/phase0_prepare.cpp
        ${NODE_CONTROL_PROTO_SRC}
    )
    target_include_directories(test_phase0_handover PRIVATE
        ${CMAKE_SOURCE_DIR}/src
        ${CMAKE_BINARY_DIR}
    )
    target_link_libraries(test_phase0_handover
        GTest::gtest
        GTest::gtest_main
        protobuf::libprotobuf
        pthread
    )
    if(NOT APPLE)
        target_link_libraries(test_phase0_handover rt)
    endif()

    add_test(NAME Phase0HandoverTest COMMAND test_phase0_handover)
    set_tests_properties(Phase0HandoverTest PROPERTIES TIMEOUT 60)

    # P0-T06: one attempt on the main non-RT loop and its ACK decision.
    # TimerMaster, BPF, SHM and FaultMonitor access is injected.
    add_executable(test_phase0_attempt
        tests/test_phase0_attempt.cpp
        src/phase0_attempt.cpp
        src/phase0_prepare.cpp
        ${NODE_CONTROL_PROTO_SRC}
    )
    target_include_directories(test_phase0_attempt PRIVATE
        ${CMAKE_SOURCE_DIR}/src
        ${CMAKE_BINARY_DIR}
    )
    target_link_libraries(test_phase0_attempt
        GTest::gtest
        GTest::gtest_main
        protobuf::libprotobuf
        pthread
    )
    if(NOT APPLE)
        target_link_libraries(test_phase0_attempt rt)
    endif()

    add_test(NAME Phase0AttemptTest COMMAND test_phase0_attempt)
    set_tests_properties(Phase0AttemptTest PROPERTIES TIMEOUT 30)

    # TimerMaster with a mock BpfLoader.
    add_executable(test_timer_master
        test/test_timer_master.cpp
        src/timer_master.cpp
        src/tt_jitter_stats.cpp
        src/tt_owner_image.cpp
        src/phase0_handover.cpp
        ${NODE_CONTROL_PROTO_SRC}
    )
    target_include_directories(test_timer_master PRIVATE
        ${CMAKE_SOURCE_DIR}/src
        ${CMAKE_BINARY_DIR}
    )
    target_link_libraries(test_timer_master
        GTest::gtest
        GTest::gtest_main
        protobuf::libprotobuf
        pthread
        rt
    )

    add_test(NAME TimerMasterTest COMMAND test_timer_master)
    set_tests_properties(TimerMasterTest PROPERTIES TIMEOUT 30)

    # DDR-009: table pre-check, 009 owner, Timer Master gate and libttsched
    # end to end. Futex-based, so Linux only. The object names are private to
    # this test.
    if(NOT APPLE)
        add_library(ttsched_pipeline_e2e STATIC
            ${CMAKE_SOURCE_DIR}/../sample-apps/src/libttsched.c
        )
        set_target_properties(ttsched_pipeline_e2e PROPERTIES
            C_STANDARD 11
            C_STANDARD_REQUIRED ON
        )
        target_compile_definitions(ttsched_pipeline_e2e PUBLIC
            TIMPANI_TTSCHED_SHM_NAME="/timpani_ttsched_e2e009"
            TIMPANI_DATA_NAME="/timpani_data_e2e009"
            TIMPANI_EVT_SHM_PATH="/timpani_evt_e2e009"
            TIMPANI_TTJOB_SHM_NAME="/timpani_ttjob_e2e009"
        )
        target_compile_options(ttsched_pipeline_e2e PRIVATE
            -Wall -Wextra -Werror)

        add_executable(test_pipeline_e2e
            tests/test_pipeline_e2e.cpp
            src/data_shm_owner.cpp
            src/phase0_handover.cpp
            src/phase0_prepare.cpp
            ${NODE_CONTROL_PROTO_SRC}
        )
        target_include_directories(test_pipeline_e2e PRIVATE
            ${CMAKE_SOURCE_DIR}/src
            ${CMAKE_BINARY_DIR}
        )
        target_link_libraries(test_pipeline_e2e
            ttsched_pipeline_e2e
            GTest::gtest
            GTest::gtest_main
            protobuf::libprotobuf
            pthread
            rt
        )

        add_test(NAME PipelineEndToEndTest COMMAND test_pipeline_e2e)
        set_tests_properties(PipelineEndToEndTest PROPERTIES TIMEOUT 60)
    endif()

    # Host tests of the CBS window rules (tests/); also builds stand-alone.
    add_subdirectory(tests)
endif()

    # ============================================================================
    # Installation
    # ============================================================================

    # Binary
    install(TARGETS timpani-n DESTINATION bin)

    # Systemd service file
    install(FILES ${CMAKE_SOURCE_DIR}/timpani-n.service
        DESTINATION lib/systemd/system)

    # Configuration file
    install(FILES ${CMAKE_SOURCE_DIR}/timpani-n.conf
        DESTINATION /etc/timpani)
endif()

# Unit tests (timpani-n/test)
if(BUILD_TESTS)
    enable_testing()
    add_subdirectory(test)
endif()

    # ============================================================================
    # CPack Configuration
    # ============================================================================

    set(CPACK_PACKAGE_NAME "timpani-n")
    set(CPACK_PACKAGE_VENDOR "LG Electronics")
    set(CPACK_PACKAGE_DESCRIPTION_SUMMARY "TIMPANI Node Executor - Real-time Scheduler with BPF/sched_ext")
    set(CPACK_PACKAGE_DESCRIPTION "TIMPANI-N is a real-time task executor that uses eBPF and sched_ext for deterministic scheduling. It connects to TIMPANI-O orchestrator via gRPC to receive schedule tables and executes time-triggered tasks with microsecond precision.")
    set(CPACK_PACKAGE_HOMEPAGE_URL "https://github.com/eclipse-timpani/timpani26")
    set(CPACK_PACKAGE_CONTACT "Timpani Developers")
    set(CPACK_PACKAGE_VERSION "${PROJECT_VERSION}")
    set(CPACK_RESOURCE_FILE_LICENSE "${CMAKE_SOURCE_DIR}/../LICENSE")

    # Package file name format
    set(CPACK_PACKAGE_FILE_NAME "${CPACK_PACKAGE_NAME}_${PROJECT_VERSION}_${CMAKE_SYSTEM_PROCESSOR}")

    # ============================================================================
    # DEB Package Configuration
    # ============================================================================

    set(CPACK_DEBIAN_PACKAGE_MAINTAINER "Timpani Developers")
    set(CPACK_DEBIAN_PACKAGE_SECTION "admin")
    set(CPACK_DEBIAN_PACKAGE_PRIORITY "optional")

    # Dependencies (Ubuntu 22.04+)
    set(CPACK_DEBIAN_PACKAGE_DEPENDS "libelf1, zlib1g, libprotobuf23 | libprotobuf32, libgrpc++1 | libgrpc++1.51")

    # Post-install/remove scripts
    set(CPACK_DEBIAN_PACKAGE_CONTROL_EXTRA
        "${CMAKE_SOURCE_DIR}/packaging/postinst;${CMAKE_SOURCE_DIR}/packaging/prerm;${CMAKE_SOURCE_DIR}/packaging/postrm")

    # ============================================================================
    # RPM Package Configuration
    # ============================================================================

    set(CPACK_RPM_PACKAGE_LICENSE "MIT")
    set(CPACK_RPM_PACKAGE_GROUP "System Environment/Daemons")
    set(CPACK_RPM_PACKAGE_DESCRIPTION "${CPACK_PACKAGE_DESCRIPTION}")

    # Dependencies (CentOS Stream 10)
    set(CPACK_RPM_PACKAGE_REQUIRES "elfutils-libelf, zlib, protobuf, grpc")

    # Post-install/remove scripts
    set(CPACK_RPM_POST_INSTALL_SCRIPT_FILE "${CMAKE_SOURCE_DIR}/packaging/postinst")
    set(CPACK_RPM_PRE_UNINSTALL_SCRIPT_FILE "${CMAKE_SOURCE_DIR}/packaging/prerm")
    set(CPACK_RPM_POST_UNINSTALL_SCRIPT_FILE "${CMAKE_SOURCE_DIR}/packaging/postrm")

include(CPack)
