// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

/* Test-only stand-in for <sys/prctl.h> on a host without the Linux headers:
 * the name of the calling thread, cut to 15 characters as on Linux. */

#pragma once

#include <errno.h>
#include <pthread.h>
#include <stdio.h>

#define PR_SET_NAME 15
#define PR_GET_NAME 16

#define TIMPANI_COMPAT_COMM_LEN 16

static inline int timpani_compat_prctl(int option, void* name)
{
    char comm[TIMPANI_COMPAT_COMM_LEN];
    int error = EINVAL;

    if (option == PR_SET_NAME) {
        (void)snprintf(comm, sizeof(comm), "%s", (const char*)name);
        error = pthread_setname_np(comm);
    } else if (option == PR_GET_NAME) {
        error = pthread_getname_np(pthread_self(), (char*)name, sizeof(comm));
    }
    if (error == 0) return 0;
    errno = error;
    return -1;
}

#define prctl(option, name, arg3, arg4, arg5) \
    timpani_compat_prctl((option), (void*)(name))
