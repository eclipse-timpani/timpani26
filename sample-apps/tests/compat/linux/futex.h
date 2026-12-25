// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

/* Test-only stand-in for <linux/futex.h> on a host without the Linux headers.
 * The waiter polls: a wake does nothing, and a wait sleeps for at most 1 ms and
 * then reports a timeout, so that the caller checks its words again. The real
 * library always uses the real header. */

#pragma once

#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h> /* before the macro below: it declares syscall() */

#define FUTEX_WAIT 0
#define FUTEX_WAKE 1
#define FUTEX_WAKE_BITSET 10
#define FUTEX_PRIVATE_FLAG 128

#define SYS_futex 202

/* The host has no TAI clock. For a host test it only has to move forward. */
#ifndef CLOCK_TAI
#define CLOCK_TAI CLOCK_REALTIME
#endif

#define TIMPANI_COMPAT_FUTEX_POLL_NS 1000000L

static inline int timpani_compat_futex(const uint32_t* word, int op,
                                       uint32_t expected,
                                       const struct timespec* timeout)
{
    struct timespec nap = {0, TIMPANI_COMPAT_FUTEX_POLL_NS};

    if (op != FUTEX_WAIT) return 0;
    if (__atomic_load_n(word, __ATOMIC_SEQ_CST) != expected) {
        errno = EAGAIN;
        return -1;
    }
    if (timeout && timeout->tv_sec == 0 && timeout->tv_nsec < nap.tv_nsec)
        nap = *timeout;
    (void)nanosleep(&nap, NULL);
    errno = ETIMEDOUT;
    return -1;
}

#define syscall(number, word, op, value, timeout, word2, value3)     \
    timpani_compat_futex((const uint32_t*)(const void*)(word), (op), \
                         (uint32_t)(value), (timeout))
