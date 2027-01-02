// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtRemote/Ipcc.h"

// A signal is written and read as the number of its cause. All ones mean that
// there is none.
enum { CONFIG = 8, TAKEN_BY_READ = 1, SEND = 0xc, PENDING = 0x10, ENABLE = 0x14, DISABLE = 0x18, CLEAR = 0x1c };
// The rest raises the interrupt again at once.
enum { AT_ONCE = 64 };

bool art_ipcc_open(const struct ArtIo *given)
{
    struct ArtIo io;
    return art_io_bind(&io, given) && art_change(&io, CONFIG, TAKEN_BY_READ, 0);
}

void art_ipcc_send(const struct ArtIo *io, struct ArtSignal signal)
{
    art_put(io, SEND, art_ipcc_cause(signal));
}

void art_ipcc_listen(const struct ArtIo *io, struct ArtSignal signal, bool on)
{
    art_put(io, on ? ENABLE : DISABLE, art_ipcc_cause(signal));
}

bool art_ipcc_take(const struct ArtIo *io, struct ArtSignal *signal)
{
    const uint32_t pending = art_get(io, PENDING);
    if (pending == UINT32_MAX) return false;
    art_put(io, CLEAR, pending);
    signal->client = (uint16_t)(pending >> 16);
    signal->number = (uint16_t)pending;
    return true;
}

static bool listen(void *context, uint32_t signal, bool on)
{
    art_put(context, on ? ENABLE : DISABLE, signal);
    return true;
}

// The look that finds nothing more also lets the writes arrive.
static bool take(void *context, const uint32_t *signals, uint32_t used, uint32_t *fired)
{
    const struct ArtIo *io = context;
    bool found = false;
    for (unsigned n = 0; n < AT_ONCE; ++n) {
        const uint32_t pending = art_get(io, PENDING);
        if (pending == UINT32_MAX) break;
        // Only a signal that is on can be cleared.
        art_put(io, CLEAR, pending);
        art_put(io, DISABLE, pending);
        found = true;
        for (unsigned i = 0; i < ART_CAUSES; ++i)
            if (used >> i & 1 && signals[i] == pending) *fired |= UINT32_C(1) << i;
    }
    return found;
}

void art_ipcc_source(struct ArtSource *source, const struct ArtIo *io)
{
    source->context = (void *)(uintptr_t)io;
    source->listen = listen;
    source->take = take;
}
