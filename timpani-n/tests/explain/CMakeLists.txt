## SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
## SPDX-License-Identifier: MIT

# explain/: host scenario runner of the explain mode. It applies scripted
# inputs through job_fsm.h and prints the steps as JSON Lines (MODEL, not a
# measurement). See README.md.
set(EXPLAIN_DIR ${CMAKE_CURRENT_SOURCE_DIR})

add_executable(test_explain_engine
    test_explain_engine.cpp
    test_explain_checks.cpp
    test_explain_jobs.cpp
    test_explain_scenario.cpp
    test_explain_independence.cpp
    test_explain_tt.cpp
    test_explain_tt_cbs.cpp
    test_explain_tt_scenario.cpp
)
target_include_directories(test_explain_engine PRIVATE
    ${EXPLAIN_DIR}
    ${CMAKE_CURRENT_SOURCE_DIR}/../../src/bpf
)
if(NOT TIMPANI_HAVE_LINUX_TYPES_H)
    target_include_directories(test_explain_engine PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/../compat
    )
endif()
target_compile_options(test_explain_engine PRIVATE -Wall -Wextra -Werror)
target_link_libraries(test_explain_engine
    GTest::gtest
    GTest::gtest_main
    pthread
)

add_test(NAME ExplainEngineTest COMMAND test_explain_engine)
set_tests_properties(ExplainEngineTest PROPERTIES
    TIMEOUT 30
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
)

# explain_runner: reads a .scn file and prints JSON Lines. No GoogleTest.
add_executable(explain_runner explain_runner.cpp)
target_include_directories(explain_runner PRIVATE
    ${EXPLAIN_DIR}
    ${CMAKE_CURRENT_SOURCE_DIR}/../../src/bpf
)
if(NOT TIMPANI_HAVE_LINUX_TYPES_H)
    target_include_directories(explain_runner PRIVATE
        ${CMAKE_CURRENT_SOURCE_DIR}/../compat
    )
endif()
target_compile_options(explain_runner PRIVATE -Wall -Wextra -Werror)

# Check script for the runner tests, written into the build tree: runs the
# runner on SCENARIO, checks the exit status (EXPECT_RC), and either compares
# stdout with GOLDEN or checks that stdout is empty and stderr matches
# STDERR_REGEX.
set(EXPLAIN_CHECK ${CMAKE_CURRENT_BINARY_DIR}/explain_check.cmake)
file(WRITE ${EXPLAIN_CHECK} [=[
execute_process(COMMAND "${RUNNER}" "${SCENARIO}"
    OUTPUT_FILE "${OUT}" ERROR_VARIABLE err RESULT_VARIABLE rc)
if(NOT rc STREQUAL EXPECT_RC)
    message(FATAL_ERROR "exit status ${rc}, expected ${EXPECT_RC}; stderr: ${err}")
endif()
if(GOLDEN)
    execute_process(COMMAND ${CMAKE_COMMAND} -E compare_files "${OUT}" "${GOLDEN}"
        RESULT_VARIABLE differs)
    if(differs)
        # Name the first differing line (1-based) and show both versions.
        file(STRINGS "${OUT}" got_lines)
        file(STRINGS "${GOLDEN}" want_lines)
        list(LENGTH got_lines got_n)
        list(LENGTH want_lines want_n)
        set(n 0)
        set(got "<no line>")
        set(want "<no line>")
        while(n LESS got_n OR n LESS want_n)
            set(got "<no line>")
            set(want "<no line>")
            if(n LESS got_n)
                list(GET got_lines ${n} got)
            endif()
            if(n LESS want_n)
                list(GET want_lines ${n} want)
            endif()
            math(EXPR n "${n} + 1")
            if(NOT got STREQUAL want)
                break()
            endif()
        endwhile()
        if(got STREQUAL want)
            set(got "${got} (lines equal: line ends or final newline differ)")
        endif()
        message(FATAL_ERROR "runner output ${OUT} differs from golden "
            "${GOLDEN}; first difference at line ${n}:\n"
            "  runner: ${got}\n  golden: ${want}")
    endif()
endif()
if(STDERR_REGEX)
    file(READ "${OUT}" out_text)
    if(NOT out_text STREQUAL "")
        message(FATAL_ERROR "stdout is not empty on an error: ${out_text}")
    endif()
    if(NOT err MATCHES "${STDERR_REGEX}")
        message(FATAL_ERROR "stderr '${err}' does not match '${STDERR_REGEX}'")
    endif()
endif()
]=])

# One test per scenario: runner output must equal the hand-written golden.
# Every .scn file of scenarios/ is a scenario and needs its .golden, so a new
# scenario cannot go without a golden check (test_explain_independence reads
# the same directory).
file(GLOB EXPLAIN_SCENARIO_FILES CONFIGURE_DEPENDS
    ${EXPLAIN_DIR}/scenarios/*.scn)
set(EXPLAIN_SCENARIOS)
foreach(scn ${EXPLAIN_SCENARIO_FILES})
    get_filename_component(name ${scn} NAME_WE)
    if(NOT EXISTS ${EXPLAIN_DIR}/scenarios/${name}.golden)
        message(FATAL_ERROR "explain scenario ${name}.scn has no ${name}.golden")
    endif()
    list(APPEND EXPLAIN_SCENARIOS ${name})
endforeach()
foreach(name ${EXPLAIN_SCENARIOS})
    add_test(NAME ExplainScenario.${name}
        COMMAND ${CMAKE_COMMAND}
            -DRUNNER=$<TARGET_FILE:explain_runner>
            -DSCENARIO=${EXPLAIN_DIR}/scenarios/${name}.scn
            -DGOLDEN=${EXPLAIN_DIR}/scenarios/${name}.golden
            -DOUT=${CMAKE_CURRENT_BINARY_DIR}/explain_${name}.jsonl
            -DEXPECT_RC=0
            -P ${EXPLAIN_CHECK}
    )
endforeach()

# Command-line errors: a missing file, and a bad line with its number.
set(EXPLAIN_BAD_SCN ${CMAKE_CURRENT_BINARY_DIR}/explain_bad_line.scn)
file(WRITE ${EXPLAIN_BAD_SCN}
    "contract task=demo budget_us=2000 period_us=20000 deadline_us=5000\n"
    "0 post\n"
    "5 wake\n"
)
add_test(NAME ExplainRunner.missing_file
    COMMAND ${CMAKE_COMMAND}
        -DRUNNER=$<TARGET_FILE:explain_runner>
        -DSCENARIO=${CMAKE_CURRENT_BINARY_DIR}/explain_no_such_file.scn
        -DOUT=${CMAKE_CURRENT_BINARY_DIR}/explain_missing_file.out
        -DEXPECT_RC=2
        "-DSTDERR_REGEX=cannot read"
        -P ${EXPLAIN_CHECK}
)
add_test(NAME ExplainRunner.bad_line
    COMMAND ${CMAKE_COMMAND}
        -DRUNNER=$<TARGET_FILE:explain_runner>
        -DSCENARIO=${EXPLAIN_BAD_SCN}
        -DOUT=${CMAKE_CURRENT_BINARY_DIR}/explain_bad_line.out
        -DEXPECT_RC=1
        "-DSTDERR_REGEX=explain_bad_line.scn:3: unknown op 'wake'"
        -P ${EXPLAIN_CHECK}
)
