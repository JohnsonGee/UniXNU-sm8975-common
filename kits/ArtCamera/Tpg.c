// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtCamera/Tpg.h"

// Generator version 1.4 with one virtual channel and one data type.
enum {
    VERSION = 0x0, CONTROL = 0x64, CHANNEL = 0x68, SEED = 0x6c, CLOCKS = 0x70, LINES = 0x74, BARS = 0x78,
    SIZE = 0x7c, TYPE = 0x80, FORMAT = 0x84, THROTTLE = 0xac,
    STATUS = 0x1e0, MASK = 0x1e4, CLEAR = 0x1e8, APPLY = 0x1f0, COMMAND = 0x1f4,
    ENDED = 1, COMMAND_RESET = 1, COMMAND_START = 1 << 4, CPHY = 1 << 3, LEAST_CLOCKS = 10, COLOUR_BARS = 8
};

static bool usable(const struct ArtIo *io) { return io && io->read32 && io->write32 && io->pause && io->polls; }

static bool reset(const struct ArtIo *io)
{
    art_put(io, CONTROL, 0);
    art_put(io, MASK, 0);
    art_put(io, CLEAR, ENDED);
    art_put(io, APPLY, 1);
    art_put(io, COMMAND, COMMAND_RESET);
    return art_reaches(io, CONTROL, UINT32_MAX, 0) && art_reaches(io, STATUS, ENDED, 0);
}

bool art_generator_identify(const struct ArtIo *io, uint32_t *version)
{
    if (!usable(io) || !version) return false;
    *version = art_get(io, VERSION);
    return *version && *version != UINT32_MAX;
}

bool art_generator_start(const struct ArtIo *io, const struct ArtCsiStream *s, uint16_t frames,
                            uint16_t clocks, uint16_t lines)
{
    if (!usable(io) || !art_csi_bytes(s) || s->link.source != ART_CSI_GENERATOR || s->type < 0x2a ||
        s->type > 0x2c || clocks < LEAST_CLOCKS || !lines || !reset(io)) return false;
    // The vendor driver writes this seed for all patterns. It may not read back.
    art_put(io, SEED, 0x12345678);
    const uint32_t control = (uint32_t)LEAST_CLOCKS << 16 | (s->link.lanes - 1u) << 4 | (s->link.cphy ? CPHY : 0);
    if (!art_set(io, MASK, ENDED) || !art_set(io, BARS, 0) || !art_set(io, CLOCKS, clocks) ||
        !art_set(io, LINES, lines) || !art_set(io, THROTTLE, 0) ||
        !art_set(io, CHANNEL, (uint32_t)frames << 16 | s->channel) ||
        !art_set(io, SIZE, (uint32_t)s->width << 16 | s->height) || !art_set(io, TYPE, s->type) ||
        !art_set(io, FORMAT, (s->type - 0x29u) << 28 | COLOUR_BARS) ||
        !art_set(io, CONTROL, control)) return false;
    art_put(io, COMMAND, COMMAND_START);
    return art_get(io, CONTROL) == control;
}

bool art_generator_stop(const struct ArtIo *io)
{
    if (!usable(io)) return false;
    // A start sets the register and only a reset clears it.
    const uint32_t control = art_get(io, CONTROL);
    if (!control) return true;
    if (control == UINT32_MAX) return false;
    art_put(io, COMMAND, 0);
    const bool ended = art_reaches(io, STATUS, ENDED, ENDED);
    return reset(io) && ended;
}
