// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtCamera/Csid.h"

// CSID-lite with its path RDI 0.
enum {
    CSID_VERSION = 0x0, RESET_MODE = 0x108, RESET = 0x10c, APPLY = 0x110, UPDATE_REGISTERS = 0x114,
    UPDATE_ADDRESS = 0x118, UPDATE = 0x11c, TOP = 0x180, TOP_MASK = 0x184, TOP_CLEAR = 0x188,
    ENDS = 0x1a0, ENDS_MASK = 0x1a4, ENDS_CLEAR = 0x1a8, LINK = 0x880, LINK_CHECKS = 0x884,
    PATH = 0x3080, PATH_RUN = 0x3088, PATH_PACKING = 0x3094,
    AT_ONCE = 0x11, ALL = 0x5, RESET_DONE = 1 << 0, RDI0 = 1 << 8, ENDED = 1 << 16, STARTED = 1 << 4,
    CORRECT = 1 << 0, MANY_CHANNELS = 1 << 2, EPD = 1 << 8, PAYLOAD_ONLY = 0xf << 12, MIPI_PACKED = 1 << 15
};
// IFE-lite with the write master of the same path.
enum {
    BUS_VERSION = 0x9800, BUS_APPLY = 0x9848, WRITER = 0xa800, NEXT = 0xa804, INCREMENT = 0xa808,
    PREFETCH_END = 0xa868, IN_USE = 0xa88c, WHOLE_IMAGES = 1 << 16 | 1 << 0, AHEAD = 2
};
enum { CLOSED, IDLE, RUNNING, STUCK };

// Lines and strides end where the receiver ends them, so their limits are open.
static const struct { uint16_t offset, value; } writer[] = {
    {0xa80c, 0xffff}, {0xa814, 0xffff}, {0xa818, 0x0}, {0xa830, 0x0}, {0xa834, 0x1}, {0xa864, 0x1},
    {0xa870, 0x0}};  // the low eight bits of every address

// Events in the order of the public errors. Damage spoils an image but leaves
// the path running.
static const struct { uint16_t status, mask, clear; uint32_t wanted, fatal, damage; } sources[] = {
    {TOP, TOP_MASK, TOP_CLEAR, 1 << 16 | 0xd, 0x2, 0x0},
    {0x190, 0x194, 0x198, 0x0, 0x220, 0x0},
    {0x1b0, 0x1b4, 0x1b8, 0x0, 0x25fff000, 0xa000000},
    {0x1c0, 0x1c4, 0x1c8, 0x0, 0x18e8, 0x0},
    {0x9838, 0x9810, 0x9824, 0x0, 0xd0000000, 0x0},
    {0x224, 0x228, 0x22c, STARTED, 0x2c1c6081, 0x12000000}};
enum { SOURCES = sizeof(sources) / sizeof(*sources) };

// Clients of the bus that broke a rule. The vendor driver never clears them.
static const uint16_t offenders[] = {0x98b0, 0x98b8, 0x98c0};

// The oldest buffers as a mask.
static uint8_t oldest(unsigned count) { return (uint8_t)((1u << count) - 1); }

uint32_t art_csi_bytes(const struct ArtCsiStream *s)
{
    static const uint8_t bits[] = {6, 7, 8, 10, 12, 14, 16, 20};  // by data type
    if (!s || s->link.source > ART_CSI_GENERATOR || !art_csi_lanes(&s->link) ||
        s->channel > (s->link.cphy ? 31 : 15) || s->type < 0x28 || s->type > 0x2f ||
        s->bits != bits[s->type - 0x28] || !s->width || !s->height ||
        (s->epd && s->link.source == ART_CSI_GENERATOR)) return 0;
    const uint32_t line = (uint32_t)s->width*s->bits;
    const uint64_t bytes = (uint64_t)s->stride*s->height;
    // The write master pads each line to 16 bytes and knows no other stride.
    return line % 8 || s->stride != (line/8 + 15) / 16*16 || bytes > UINT32_MAX ? 0 : (uint32_t)bytes;
}

static bool fits(const struct ArtCapture *c, uint64_t buffer)
{
    const uint64_t end = (uint64_t)1 << 32;
    if (buffer % 256 || buffer >= end || end - buffer < c->bytes) return false;
    for (unsigned i = 0; i < c->count; ++i) {
        const uint64_t other = (uint64_t)c->pages[i] << 8;
        if ((buffer < other ? other - buffer : buffer - other) < c->bytes) return false;
    }
    return true;
}

static bool reset(const struct ArtIo *io)
{
    if (!art_set(io, TOP_MASK, RESET_DONE)) return false;
    art_put(io, TOP_CLEAR, RESET_DONE);
    art_put(io, APPLY, 1);
    if (!art_reaches(io, TOP, RESET_DONE, 0) || !art_set(io, RESET_MODE, AT_ONCE)) return false;
    art_put(io, RESET, ALL);
    return art_reaches(io, TOP, RESET_DONE, RESET_DONE);
}

// Reset the receiver and turn everything off that the reset may have kept. The
// write master goes last because it must not miss what it expects.
static bool quiet(const struct ArtIo *io)
{
    art_put(io, PATH_RUN, 0);
    return reset(io) && art_set(io, PATH_RUN, 0) && art_set(io, PATH, 0) && art_set(io, WRITER, 0);
}

// Take the report that the write master has finished an image.
static bool take_end(struct ArtCapture *c, bool *end)
{
    const uint32_t ends = art_get(&c->io, ENDS);
    *end = ends & ENDED;
    if (ends == UINT32_MAX) return false;
    if (!*end) return true;
    ++c->ended;
    art_put(&c->io, ENDS_CLEAR, ENDED);
    art_put(&c->io, APPLY, 1);
    return art_reaches(&c->io, ENDS, ENDED, 0);
}

// Queue addresses until two of them lie ahead of the one in use.
static bool feed(struct ArtCapture *c)
{
    const unsigned last = c->queued;
    unsigned used = 0;
    bool end;
    if (last == c->count || last >= c->taken + AHEAD) return true;
    for (; c->queued < c->count && c->queued < c->taken + AHEAD; ++c->queued) {
        if (!art_set(&c->io, NEXT, c->pages[c->queued])) return false;
        art_put(&c->io, UPDATE_ADDRESS, RDI0);
        art_put(&c->io, UPDATE, 1);
    }
    if (!last) return true;
    const uint32_t address = art_get(&c->io, IN_USE);
    if (address == UINT32_MAX) return false;
    while (used + 1 < last && c->pages[used] != address) ++used;
    if (used + 1 < last) return true;
    // Without another address the buffer that was the last may have been written
    // again, so an end that was or will be reported may belong to an earlier
    // image in it.
    if (!take_end(c, &end)) return false;
    c->open &= !end;
    if (c->over == last) --c->over;
    c->doubt = true;
    return true;
}

// Find the address in use. Each one has to be seen, because one that was passed
// over may never have been written.
static bool follow(struct ArtCapture *c)
{
    c->address = art_get(&c->io, IN_USE);
    // Until the first image the register shows a buffer of an earlier capture.
    if (c->address != c->before) c->moved = true;
    if (!c->moved) return true;
    unsigned taken = 0;
    while (taken < c->queued && c->pages[taken] != c->address) ++taken;
    if (taken == c->queued || ++taken < c->taken) return false;
    c->damaged |= oldest(taken - 1) & ~oldest(c->taken);
    c->taken = (uint8_t)taken;
    return true;
}

static void finish(struct ArtCapture *c, unsigned count) { if (c->over < count) c->over = (uint8_t)count; }

// Collect all events. False means that the capture cannot go on.
static bool look(struct ArtCapture *c)
{
    const struct ArtIo *io = &c->io;
    const uint8_t before = c->taken;
    uint32_t news = 0;
    bool fatal = false, damage = false, end;
    // Errors are read before the address, so that it covers their image. It is
    // read before the start, so that the image in it has been seen to start. The
    // start is read before the end, which the image before it has to report.
    for (unsigned i = 0; i < SOURCES; ++i) {
        if (i == ART_CAPTURE_PATH && !follow(c)) return false;
        news = art_get(io, sources[i].status);
        if (news == UINT32_MAX) return false;
        if (!news) continue;
        c->errors[i] |= news & (sources[i].fatal | sources[i].damage);
        fatal |= (news & sources[i].fatal) != 0;
        damage |= (news & sources[i].damage) != 0;
        art_put(io, sources[i].clear, news);
        art_put(io, i == ART_CAPTURE_WRITER ? BUS_APPLY : APPLY, 1);
    }
    const bool start = news & STARTED;
    if (start && !art_reaches(io, sources[ART_CAPTURE_PATH].status, STARTED, 0)) return false;
    if (!take_end(c, &end)) return false;
    for (unsigned i = 0; i < 3; ++i) {
        const uint32_t clients = art_get(io, offenders[i]);
        if (clients == UINT32_MAX) return false;
        c->errors[ART_CAPTURE_VIOLATION + i] = clients & ~c->ignored[i];
        fatal |= c->errors[ART_CAPTURE_VIOLATION + i] != 0;
    }

    const bool lost = start && !end && c->open;
    // An error may be as old as the last look, or as new as an image whose
    // address is not shown yet. A lost end is missing from an image that is not
    // known to have one.
    if (damage) c->damaged |= oldest(c->taken + 1u);
    if (lost) c->damaged |= oldest(c->taken) & ~oldest(c->over);
    if (end) {
        // It belongs to the buffer that was in use, or to the one before if the
        // end of that one was still missing.
        finish(c, before - (before && c->doubt));
        c->doubt = false;
    }
    if (start) {
        // Another whole image has passed since these were left. This start may
        // be as old as the last look, so only what was left by then counts.
        finish(c, c->left);
        c->left = before ? before - 1 : 0;
    }
    c->doubt |= c->over + 1u < c->taken;
    c->lost += lost;
    c->started += start;
    // Of a start and an end, the end comes first if an image was open.
    if (start != end) c->open = start;
    return !fatal;
}

// The last error of an image may have come after look() read its register. It
// stays there for the next look, because a newer image may have caused it.
static bool look_again(struct ArtCapture *c)
{
    for (unsigned i = 0; i < SOURCES; ++i) {
        const uint32_t news = art_get(&c->io, sources[i].status);
        if (news == UINT32_MAX) return false;
        if (news & (sources[i].fatal | sources[i].damage)) c->damaged |= 1;
    }
    return true;
}

bool art_capture_open(struct ArtCapture *c, const struct ArtIo *io)
{
    if (!c || c->state > IDLE) return false;
    c->state = art_io_bind(&c->io, io) ? IDLE : CLOSED;
    return c->state == IDLE;
}

bool art_capture_identify(const struct ArtCapture *c, uint32_t versions[2])
{
    if (!c || c->state == CLOSED || !versions) return false;
    versions[0] = art_get(&c->io, CSID_VERSION);
    versions[1] = art_get(&c->io, BUS_VERSION);
    return versions[0] && versions[0] != UINT32_MAX && versions[1] && versions[1] != UINT32_MAX;
}

static bool configure(struct ArtCapture *c, const struct ArtCsiStream *s)
{
    const struct ArtIo *io = &c->io;
    const struct ArtCsiLink *l = &s->link;
    if (!quiet(io) || !art_set(io, INCREMENT, c->bytes >> 8)) return false;
    for (unsigned i = 0; i < sizeof(writer) / sizeof(*writer); ++i)
        if (!art_set(io, writer[i].offset, writer[i].value)) return false;
    art_put(io, PREFETCH_END, UINT32_MAX);
    c->before = art_get(io, IN_USE);
    if (c->before == UINT32_MAX || !art_set(io, WRITER, WHOLE_IMAGES)) return false;
    if (c->before == c->pages[0]) {
        // The register has to change when the first buffer is taken.
        c->pages[0] = c->pages[1];
        c->pages[1] = c->before;
    }

    const uint32_t input = l->source == ART_CSI_GENERATOR ? 1u << 27 | 1u << 28 : (l->source + 1u) << 20;
    if (!art_set(io, LINK, input | (uint32_t)l->cphy << 24 | (uint32_t)l->order << 4 | (l->lanes - 1u)) ||
        !art_set(io, LINK_CHECKS, CORRECT | (s->channel > 3 ? MANY_CHANNELS : 0) | (s->epd ? EPD : 0)) ||
        !art_set(io, PATH, 1u << 31 | (uint32_t)s->channel << 22 | (uint32_t)s->type << 16 | PAYLOAD_ONLY) ||
        !art_set(io, PATH_PACKING, MIPI_PACKED)) return false;

    for (unsigned i = 0; i < SOURCES; ++i) {
        const uint32_t events = sources[i].wanted | sources[i].fatal | sources[i].damage;
        art_put(io, sources[i].clear, events);
        if (!art_set(io, sources[i].mask, events)) return false;
    }
    art_put(io, ENDS_CLEAR, ENDED);
    art_put(io, APPLY, 1);
    art_put(io, BUS_APPLY, 1);
    for (unsigned i = 0; i < 3; ++i) {
        c->ignored[i] = art_get(io, offenders[i]);
        if (c->ignored[i] == UINT32_MAX) return false;
    }
    return art_set(io, ENDS_MASK, ENDED) && art_reaches(io, ENDS, ENDED, 0) &&
           art_reaches(io, sources[ART_CAPTURE_PATH].status, STARTED, 0);
}

bool art_capture_start(struct ArtCapture *c, const struct ArtCsiStream *s, const uint64_t *buffers,
                          unsigned count)
{
    const uint32_t bytes = art_csi_bytes(s);
    if (!c || c->state != IDLE || !bytes || !buffers || count < 2 || count > ART_CAPTURE_BUFFERS) return false;
    c->bytes = bytes;
    for (c->count = 0; c->count < count; ++c->count) {
        if (!fits(c, buffers[c->count])) return false;
        c->pages[c->count] = (uint32_t)(buffers[c->count] >> 8);
    }
    c->address = c->started = c->ended = c->lost = 0;
    for (unsigned i = 0; i < ART_CAPTURE_ERRORS; ++i) c->errors[i] = 0;
    c->queued = c->taken = c->over = c->left = c->damaged = 0;
    c->moved = c->open = c->doubt = false;
    c->state = STUCK;
    if (!configure(c, s) || !feed(c)) return false;
    art_put(&c->io, UPDATE_REGISTERS, RDI0);
    art_put(&c->io, UPDATE, 1);
    if (!art_set(&c->io, PATH_RUN, 1)) return false;
    c->state = RUNNING;
    return true;
}

enum ArtCaptureResult art_capture_next(struct ArtCapture *c, struct ArtCaptureReport *report)
{
    if (!c || !report) return ART_CAPTURE_FAILED;
    if (c->state == RUNNING && (!look(c) || !feed(c))) c->state = STUCK;
    // The last buffer in use stays, because it may be written again.
    const bool ready = c->over && c->taken > 1;
    if (c->state == RUNNING && ready && !look_again(c)) c->state = STUCK;
    enum ArtCaptureResult result = c->state == RUNNING ? ART_CAPTURE_NOTHING : ART_CAPTURE_FAILED;
    report->buffer = 0;
    if (c->state == RUNNING && ready) {
        result = c->damaged & 1 ? ART_CAPTURE_DAMAGED : ART_CAPTURE_DONE;
        report->buffer = (uint64_t)c->pages[0] << 8;
        for (unsigned i = 1; i < c->count; ++i) c->pages[i - 1] = c->pages[i];
        --c->count;
        --c->queued;
        --c->taken;
        --c->over;
        if (c->left) --c->left;
        c->damaged >>= 1;
    }
    report->started = c->started;
    report->ended = c->ended;
    report->lost = c->lost;
    report->address = c->address;
    for (unsigned i = 0; i < ART_CAPTURE_ERRORS; ++i) report->errors[i] = c->errors[i];
    return result;
}

bool art_capture_give(struct ArtCapture *c, uint64_t buffer)
{
    if (!c || c->state != RUNNING || c->count == ART_CAPTURE_BUFFERS || !fits(c, buffer)) return false;
    c->pages[c->count++] = (uint32_t)(buffer >> 8);
    const bool ok = feed(c);
    if (!ok) c->state = STUCK;
    return ok;
}

bool art_capture_stop(struct ArtCapture *c)
{
    if (!c || c->state == CLOSED) return false;
    if (c->state == IDLE) return true;
    c->state = quiet(&c->io) ? IDLE : STUCK;
    return c->state == IDLE;
}
