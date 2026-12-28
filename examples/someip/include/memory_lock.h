/*
 * SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
 * SPDX-License-Identifier: MIT
 */

/**
 * @file memory_lock.h
 * @brief Locks the memory of an example process at start.
 */

#pragma once

#include <sys/mman.h>

#include <cerrno>
#include <cstring>
#include <iostream>

/**
 * @brief Keeps every page of the process in RAM, later mappings included.
 *
 * A page fault in a Job is a delay that no deadline accounts for.
 * Compaction leaves locked pages in place only while
 * vm.compact_unevictable_allowed is 0, the default of a PREEMPT_RT kernel.
 * Call it once, before any thread starts, so that the thread stacks are
 * locked as they are mapped. The process needs CAP_IPC_LOCK or an
 * unlimited memlock limit; without them it ends here or at its first
 * thread.
 *
 * @param tag Log prefix of the program, for example "[fcw]".
 * @return true when the memory is locked; false after printing the reason.
 */
inline bool lock_process_memory(const char* tag)
{
    if (mlockall(MCL_CURRENT | MCL_FUTURE) != 0) {
        std::cerr << tag << " mlockall(MCL_CURRENT | MCL_FUTURE) failed: "
                  << std::strerror(errno)
                  << " (CAP_IPC_LOCK or an unlimited memlock limit is needed)"
                  << std::endl;
        return false;
    }
    std::cout << tag << " memory locked: mlockall(MCL_CURRENT | MCL_FUTURE)"
              << std::endl;
    return true;
}
