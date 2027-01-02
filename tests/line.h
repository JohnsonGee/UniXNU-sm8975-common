// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// The owner of up to two lines of ArtCore/Line.h. It tells the test about each
// change of the mask and each wake call. Include bridge.h first.
#pragma once
#include "ArtCore/Line.h"

static struct ArtLine lines[2];
enum { LOCK_STATE = 0x10c4ed };

static uint64_t take_lock(void *context)
{
    require(!locked && (struct ArtLine *)context >= lines && (struct ArtLine *)context < lines + 2);
    locked = true;
    return LOCK_STATE;
}

static void drop_lock(void *context, uint64_t state)
{
    require(locked && context && state == LOCK_STATE);
    locked = false;
}

static void mask_line(void *context, bool masked)
{
    require(locked);
    printf("m %x %x\n", (unsigned)((struct ArtLine *)context - lines), masked);
}

static void wake_user(void *user)
{
    require(locked);
    printf("k %x\n", (unsigned)(uintptr_t)user);
}

// Reads which line and which call it is, then its arguments. Prints the result.
static void line_command(const struct ArtSource *sources)
{
    const uint32_t which = number(), call = number();
    struct ArtLine *const line = &lines[which];
    const struct ArtLineOwner owner = {line, take_lock, drop_lock, mask_line};
    uint32_t result = 1;
    if (call == 0) {
        result = art_line_open(line, &sources[which], &owner);
    } else if (call == 1) {
        result = art_line_start(line);
    } else if (call == 2) {
        art_line_stop(line);
    } else if (call == 3) {
        art_line_interrupt(line);
    } else if (call == 4) {
        const uint32_t id = number();
        result = (uint32_t)art_line_join(line, id, wake_user, (void *)(uintptr_t)number());
    } else if (call == 5) {
        art_line_leave(line, (int)number());
    } else if (call == 6) {
        result = art_line_listen(line, (int)number());
    } else if (call == 7) {
        result = art_line_check(line, (int)number());
    } else {
        require(call == 8);
        result = line->broken;
    }
    require(!locked);
    printf("= %x %x %x %x\n", result, (unsigned)line->interrupts, (unsigned)line->strays, (unsigned)line->missed);
    fflush(stdout);
}
