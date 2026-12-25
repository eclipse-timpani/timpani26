// SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
// SPDX-License-Identifier: MIT

/* Test-only wrapper of <sys/stat.h> for macOS, which rounds the size of a
 * shared memory object up to a page. libttsched maps the 009 object only when
 * its size is exact, and that check must stay strict. So the test registers
 * the size it gave to ftruncate(), and fstat() reports that size. fstat()
 * gives device 0 and inode 0 for these objects, therefore the object is found
 * by the name of the last shm_open(). For one active thread only. */

#pragma once

#include_next <sys/stat.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h> /* before the macro below: it declares shm_open() */
#include <unistd.h>

#define TIMPANI_COMPAT_SHM_SIZES 1
#define TIMPANI_COMPAT_SHM_NAME_LEN 32

struct timpani_compat_shm_size {
    const char* name; /* NULL ends the table */
    off_t size;       /* size the test gave to ftruncate() */
};

extern struct timpani_compat_shm_size timpani_compat_shm_sizes[]; /* test */

static struct {
    int fd;
    char name[TIMPANI_COMPAT_SHM_NAME_LEN];
} timpani_compat_last_open = {-1, ""};

/* Remembers fd and name of the last open; the library calls fstat() on the
 * descriptor right after shm_open(). */
static inline int timpani_compat_shm_open(const char* name, int flags,
                                          mode_t mode)
{
    const int fd = shm_open(name, flags, (int)mode);

    if (fd < 0) return fd;
    timpani_compat_last_open.fd = fd;
    (void)snprintf(timpani_compat_last_open.name,
                   sizeof(timpani_compat_last_open.name), "%s", name);
    return fd;
}

/* The real fstat(); then st_size = the registered size, but only when the real
 * size is that size rounded up to a page. */
static inline int timpani_compat_fstat(int fd, struct stat* status)
{
    const struct timpani_compat_shm_size* entry;
    const off_t page = (off_t)getpagesize();

    if (fstat(fd, status) != 0) return -1;
    if (fd != timpani_compat_last_open.fd) return 0;
    for (entry = timpani_compat_shm_sizes; entry->name; ++entry) {
        if (strcmp(entry->name, timpani_compat_last_open.name) == 0 &&
            status->st_size == (entry->size + page - 1) / page * page)
            status->st_size = entry->size;
    }
    return 0;
}

#define shm_open(name, flags, mode) timpani_compat_shm_open(name, flags, mode)
#define fstat(fd, status) timpani_compat_fstat(fd, status)
