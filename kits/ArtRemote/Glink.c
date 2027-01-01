// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtRemote/Glink.h"

// Commands that are handled here. Each record is the command with the number of
// a channel above it, one more word and then the data.
enum {
    VERSION = 0, VERSION_SEEN = 1, OPEN = 2, CLOSE = 3, OPEN_SEEN = 4, WANT_BUFFER = 7, CLOSE_SEEN = 11, WAKE = 13,
    KEEP = 1,            // feature, both sides can reuse buffers
    UNIT = 8, DATA_HEADER = 16
};

static bool say(struct ArtGlink *g, uint32_t command, uint32_t number, uint32_t word, const void *data,
                uint32_t bytes)
{
    return art_pipe_send(&g->pipe, command | number << 16, word, data, bytes);
}

static bool lend(struct ArtGlink *g, uint32_t channel, uint32_t buffer)
{
    const struct { uint32_t bytes, number; } description = {g->channels[channel].bytes, buffer};
    return say(g, ART_GLINK_BUFFERS, channel + 1, 1, &description, sizeof(description));
}

static uint32_t name_bytes(const char *name)
{
    uint32_t length = 0;
    while (length <= ART_GLINK_MAX_NAME && name[length]) ++length;
    return length + 1;
}

static enum ArtGlinkEvent fail(struct ArtGlink *g)
{
    g->failed = true;
    return ART_GLINK_FAILED;
}

bool art_glink_open(struct ArtGlink *g, const struct ArtSmem *smem, const struct ArtIo *ipcc,
                       uint32_t host, struct ArtSignal signal, bool running, struct ArtChannel *channels,
                       uint32_t count)
{
    if (!g) return false;
    g->failed = true;
    if (!channels || !count || count > UINT16_MAX) return false;
    for (uint32_t i = 0; i < count; ++i) {
        struct ArtChannel *const c = &channels[i];
        if (!c->name || !*c->name || name_bytes(c->name) > ART_GLINK_MAX_NAME + 1 || !c->bytes || !c->buffers ||
            c->buffers > ART_GLINK_MAX_BUFFERS) return false;
        c->remote = 0;
        c->unanswered = 0;
    }
    if (!art_pipe_open(&g->pipe, smem, ipcc, host, signal, running)) return false;
    g->channels = channels;
    g->count = count;
    g->keeps = true;
    g->failed = false;
    return true;
}

bool art_glink_start(struct ArtGlink *g)
{
    return g && !g->failed && say(g, VERSION, 1, KEEP, 0, 0);
}

// Bytes of the record at the start of the pipe, or zero if it makes no sense. It
// may be longer than what has arrived so far.
static uint32_t measure(struct ArtGlink *g, uint32_t command, uint32_t word, uint32_t ready)
{
    uint32_t bytes = 0;
    const uint32_t limit = g->pipe.in_bytes;
    if (command == OPEN) {
        if (!word || word > ART_GLINK_MAX_NAME + 1) return 0;
        bytes = word;
    } else if (command == ART_GLINK_BUFFERS) {
        if (!word || word > limit / UNIT) return 0;
        bytes = UNIT*word;
    } else if (command == ART_GLINK_DATA || command == ART_GLINK_MORE) {
        if (ready < DATA_HEADER) return DATA_HEADER;
        if (!art_pipe_peek(&g->pipe, UNIT, &bytes, sizeof(bytes)) || bytes > limit) return 0;
        bytes += DATA_HEADER - UNIT;
    } else if (command > ART_GLINK_SIGNALS || command == 10) return 0;
    bytes = UNIT + (bytes + UNIT - 1) / UNIT * UNIT;
    return bytes < limit ? bytes : 0;
}

// The name in the record ends with a zero.
static bool named(struct ArtGlink *g, const char *name, uint32_t bytes)
{
    char c = 0;
    for (uint32_t i = 0; i < bytes; ++i) {
        if (!art_pipe_peek(&g->pipe, UNIT + i, &c, 1) || c != name[i]) return false;
        if (!c) return true;
    }
    return false;
}

// Every channel gets an answer, because the vendor driver does that as well.
static bool opened(struct ArtGlink *g, uint32_t number, uint32_t bytes, uint32_t *channel)
{
    *channel = 0;
    while (*channel < g->count && !named(g, g->channels[*channel].name, bytes)) ++*channel;
    if (!say(g, OPEN_SEEN, number, 0, 0, 0)) return false;
    if (*channel == g->count) return true;
    struct ArtChannel *const c = &g->channels[*channel];
    if (!number || c->remote || c->unanswered == UINT8_MAX) return false;
    c->remote = (uint16_t)number;
    ++c->unanswered;
    bytes = name_bytes(c->name);
    return say(g, OPEN, *channel + 1, bytes, c->name, bytes);
}

// The answer to an earlier request can be late, because the channel was closed
// and opened again since.
static bool answered(struct ArtGlink *g, uint32_t channel)
{
    if (channel >= g->count || !g->channels[channel].unanswered) return true;
    struct ArtChannel *const c = &g->channels[channel];
    if (--c->unanswered || !c->remote) return true;
    for (uint32_t i = 1; i <= c->buffers; ++i) if (!lend(g, channel, i)) return false;
    return true;
}

static bool closed(struct ArtGlink *g, uint32_t number, uint32_t channel)
{
    if (!say(g, CLOSE_SEEN, number, 0, 0, 0)) return false;
    if (channel == g->count) return true;
    g->channels[channel].remote = 0;
    return say(g, CLOSE, channel + 1, 0, 0, 0);
}

// Say what both sides can do until the answer is the same. Zero instead of a
// version refuses ours.
static bool versions(struct ArtGlink *g, uint32_t command, uint32_t version, uint32_t features)
{
    if (!version) return command == VERSION;
    const bool same = version == 1 && g->keeps == (features & KEEP);
    if (version == 1 && !(features & KEEP)) g->keeps = false;
    if (command == VERSION_SEEN && same) return true;
    return say(g, command == VERSION ? VERSION_SEEN : VERSION, 1, g->keeps ? KEEP : 0, 0, 0);
}

enum ArtGlinkEvent art_glink_next(struct ArtGlink *g, uint32_t *channel, uint32_t *bytes)
{
    if (!g || g->failed || !channel || !bytes) return ART_GLINK_FAILED;
    for (;;) {
        uint32_t command, word, found = 0;
        const uint32_t ready = art_pipe_readable(&g->pipe), room = art_pipe_writable(&g->pipe);
        if (ready == ART_PIPE_DAMAGED || room == ART_PIPE_DAMAGED) return fail(g);
        if (ready < UNIT) return ART_GLINK_NOTHING;
        if (!art_pipe_peek(&g->pipe, 0, &command, sizeof(command)) ||
            !art_pipe_peek(&g->pipe, sizeof(command), &word, sizeof(word))) return fail(g);
        const uint32_t number = command >> 16;
        command &= UINT16_MAX;
        const uint32_t length = measure(g, command, word, ready);
        if (!length) return fail(g);
        if (length > ready) return ART_GLINK_NOTHING;
        while (found < g->count && (!number || g->channels[found].remote != number)) ++found;

        enum ArtGlinkEvent event = ART_GLINK_NOTHING;
        bool good = true;
        // No answer takes more room than the description of all buffers.
        if (room < 2*UNIT*ART_GLINK_MAX_BUFFERS && (command < ART_GLINK_BUFFERS || command == WANT_BUFFER))
            return ART_GLINK_NOTHING;
        if (command <= VERSION_SEEN) good = versions(g, command, number, word);
        else if (command == OPEN) {
            good = opened(g, number, word, &found);
            if (found < g->count) event = ART_GLINK_OPENED;
        } else if (command == CLOSE) {
            good = closed(g, number, found);
            if (found < g->count) event = ART_GLINK_CLOSED;
        } else if (command == OPEN_SEEN) good = answered(g, number - 1);
        else if (command == WANT_BUFFER) {
            // All of them are lent already.
            if (found < g->count) good = say(g, ART_GLINK_GRANTED, found + 1, 0, 0, 0);
        } else if (command == WAKE) art_ipcc_send(&g->pipe.ipcc, g->pipe.signal);
        else if (command != CLOSE_SEEN && found < g->count) {
            *channel = found;
            *bytes = length;
            return ART_GLINK_RECORD;
        }
        if (!good || !art_pipe_skip(&g->pipe, length)) return fail(g);
        if (event != ART_GLINK_NOTHING) {
            *channel = found;
            *bytes = 0;
            return event;
        }
    }
}

static bool usable(const struct ArtGlink *g, uint32_t channel)
{
    return g && !g->failed && channel < g->count && g->channels[channel].remote && !g->channels[channel].unanswered;
}

bool art_glink_return(struct ArtGlink *g, uint32_t channel, uint32_t buffer)
{
    if (!usable(g, channel) || !buffer || buffer > g->channels[channel].buffers) return false;
    if (g->keeps) return say(g, ART_GLINK_DONE_KEEP, channel + 1, buffer, 0, 0);
    const uint32_t room = art_pipe_writable(&g->pipe);
    return room != ART_PIPE_DAMAGED && room >= 3*UNIT && say(g, ART_GLINK_DONE, channel + 1, buffer, 0, 0) &&
           lend(g, channel, buffer);
}

bool art_glink_request(struct ArtGlink *g, uint32_t channel, uint32_t bytes)
{
    return usable(g, channel) && bytes && say(g, WANT_BUFFER, channel + 1, bytes, 0, 0);
}
