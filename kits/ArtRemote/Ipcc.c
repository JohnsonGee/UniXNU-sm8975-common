// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtRemote/Ipcc.h"

// A signal is written and read as the client in the upper and its number in the
// lower half. All ones mean that there is none.
enum { CONFIG = 8, TAKEN_BY_READ = 1, SEND = 0xc, PENDING = 0x10, ENABLE = 0x14, DISABLE = 0x18, CLEAR = 0x1c };

static uint32_t encode(struct ArtSignal signal)
{
    return (uint32_t)signal.client << 16 | signal.number;
}

bool art_ipcc_open(const struct ArtIo *given)
{
    struct ArtIo io;
    return art_io_bind(&io, given) && art_change(&io, CONFIG, TAKEN_BY_READ, 0);
}

void art_ipcc_send(const struct ArtIo *io, struct ArtSignal signal)
{
    art_put(io, SEND, encode(signal));
}

void art_ipcc_listen(const struct ArtIo *io, struct ArtSignal signal, bool on)
{
    art_put(io, on ? ENABLE : DISABLE, encode(signal));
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
