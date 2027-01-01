// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtGpu/Gpu.h"

// The vendor counts registers in words from the start of the GPU.
#define R(word) ((uint32_t)(word) * 4)
#define COUNT(list) (sizeof(list) / sizeof((list)[0]))

enum {
    BUSY = R(0x12), FAILED = R(0x61), FAILED_MASK = R(0x62), INTERRUPTS = R(0x6a), MISSING = R(0x71),
    MISSING_MASK = R(0x72), RING = R(0x800), RING_SIZE = R(0x802), POSITION = R(0x804), FRONT_POSITION = R(0x808),
    READ = R(0x806), WRITTEN = R(0x807), RUN = R(0x815), SQE = R(0x816), AQE = R(0x818), LPAC_AQE = R(0x81a),
    PIPE = R(0x81c), PROTECTION = R(0x84f), HARDWARE = R(0x8b3), ERRORS = R(0x8b5), COMMANDS = R(0x8b7),
    PACKET_SELECT = R(0x8f0), PACKET_VALUE = R(0x8f1), POWER = R(0x23b0c), FENCE = R(0x23b13),
    GPU_BUSY = 1 << 23, DROPPED = 1 << 0, UNKNOWN_PACKET = 1 << 8
};
// 8 bytes times two to the power of 12, written back in blocks of 32 bytes
enum { RING_WORDS = ART_GPU_RING_BYTES / 4, RING_SETUP = 0x20c };
// The ones that the vendor driver enables. Its two for a missing part that ends
// everything are ray tracing and LPAC; MALU is not covered.
enum { ALL_INTERRUPTS = 0x33d283c2, ALL_PARTS = 0xf, FATAL_PARTS = 6 };

// The shared page: first the registers that the command processor restores, then
// four words that it writes.
enum { AT_POSITION = 0x200, AT_FRONT_POSITION, AT_FRONT_DONE, AT_DONE };

// Packets of type 4 write a register, packets of type 7 are commands. The number of
// words that follow and the rest of the header carry one parity bit each.
#define ODD(value) ((uint32_t)!__builtin_parity(value))
#define WRITE(word) (4u << 28 | ODD(word) << 27 | (uint32_t)(word) << 8 | 1)
#define DO(code, count) (7u << 28 | ODD(code) << 23 | (uint32_t)(code) << 16 | ODD(count) << 15 | (uint32_t)(count))
enum {
    SKIP = 0x10, WAIT_TIME = 0x14, THREADS = 0x17, RESET = 0x1f, WAIT_REGISTER = 0x3c, BUFFER = 0x3f, EVENT = 0x46,
    INITIALIZE = 0x48, MARK = 0x65, SECURE = 0x66
};
// The command processor has one thread for drawing and one that sorts ahead of it.
enum { BACK = 1, FRONT = 2, BOTH = 3, NO_SORTING = 1 << 27 };
#define TOGETHER (1u << 31)
#define INTERRUPT (1u << 31)
enum { CLEAN = 0x31, DROP_DEPTH = 0x18, DROP_COLOR = 0x19, FLUSH_SORTED = 0x26, STORE = 1 << 27 };

enum { CLOSED, STARTED, READY, BROKEN };

static uint32_t get(const struct ArtGpu *g, uint32_t offset) { return art_get(&g->io, offset); }
static void put(const struct ArtGpu *g, uint32_t offset, uint32_t value) { art_put(&g->io, offset, value); }

static void put_address(const struct ArtGpu *g, uint32_t offset, uint64_t address)
{
    put(g, offset, (uint32_t)address);
    put(g, offset + 4, (uint32_t)(address >> 32));
}

// What the GPU has written before this word can be read afterwards.
static uint32_t told(const struct ArtGpu *g, unsigned at)
{
    return __atomic_load_n(&g->shared[at], __ATOMIC_ACQUIRE);
}

static void mask_interrupts(const struct ArtGpu *g)
{
    put(g, FAILED_MASK, 0);
    put(g, MISSING_MASK, 0);
}

// Nobody takes the interrupts of a broken GPU, so none may stay on.
static bool breaks(struct ArtGpu *g)
{
    mask_interrupts(g);
    g->state = BROKEN;
    return false;
}

bool art_gpu_healthy(struct ArtGpu *g)
{
    if (!g || g->state == CLOSED || g->state == BROKEN) return false;
    const uint32_t events = get(g, INTERRUPTS);
    if (events == UINT32_MAX) return breaks(g);
    if (!events) return true;
    put(g, FAILED, events);
    get(g, INTERRUPTS);   // Anything that is done from here on raises a new one.
    g->events |= events;
    bool fatal = events & (ART_GPU_HANG | ART_GPU_GPC_ERROR);
    if (events & ART_GPU_MISSING) {
        const uint32_t missing = get(g, MISSING);
        g->missing |= missing;
        put(g, MISSING_MASK, 0);
        fatal |= missing & FATAL_PARTS;
    }
    return !fatal || breaks(g);
}

bool art_gpu_finished(const struct ArtGpu *g, uint32_t number)
{
    if (!g || g->state == CLOSED || !number) return false;
    const uint32_t done = told(g, AT_DONE);
    return done && (int32_t)(done - number) >= 0 && (int32_t)(g->issued - done) >= 0;
}

static bool idles(struct ArtGpu *g)
{
    for (uint32_t i = 0;; ++i) {
        if (!art_gpu_healthy(g)) return false;
        const uint32_t power = get(g, POWER);
        if (power != UINT32_MAX && !(power & GPU_BUSY) && told(g, AT_POSITION) == g->end &&
            told(g, AT_DONE) == g->issued) return true;
        if (i == g->io.polls) return false;
        g->io.pause(g->io.context);
    }
}

bool art_gpu_idle(struct ArtGpu *g) { return g && idles(g); }

// The ring

// Make space for some words without a gap in between. The position of one thread
// does not tell how far the other one is, so only the words up to the last thing
// that both must have done are free. The vendor driver has at most 15 submissions in the ring.
static bool room(struct ArtGpu *g, uint32_t words)
{
    const uint32_t done = told(g, AT_DONE);
    if (g->issued - done >= ART_GPU_IN_FLIGHT) return false;
    const uint32_t position = g->passed[done % ART_GPU_IN_FLIGHT];
    if (position > g->end) return g->end + words < position;
    if (g->end + words <= RING_WORDS - 2) return true;
    if (words >= position) return false;
    g->ring[g->end] = DO(SKIP, RING_WORDS - 1 - g->end);
    g->end = 0;
    return true;
}

static void add(struct ArtGpu *g, uint32_t word) { g->ring[g->end++] = word; }

static void add_list(struct ArtGpu *g, const uint32_t *words, unsigned count)
{
    for (unsigned i = 0; i < count; ++i) add(g, words[i]);
}

static void add_address(struct ArtGpu *g, uint64_t address, uint32_t next)
{
    add(g, (uint32_t)address);
    add(g, (uint32_t)(address >> 32));
    add(g, next);
}

static void add_time(struct ArtGpu *g, uint32_t header, uint32_t what, unsigned at, uint32_t number)
{
    add(g, header);
    add(g, what);
    add_address(g, g->address + 4 * at, number);
}

// The GPU drops a write while GX is about to go off. That write turns it on again.
static bool kick(struct ArtGpu *g)
{
    for (uint32_t i = 0;; ++i) {
        put(g, WRITTEN, g->end);
        const uint32_t fence = get(g, FENCE);
        if (fence != UINT32_MAX && !(fence & DROPPED)) return true;
        if (i == g->io.polls) return breaks(g);
        g->io.pause(g->io.context);
    }
}

// Start

bool art_gpu_microcode(const uint8_t *file, size_t bytes, volatile uint32_t *to, size_t room)
{
    // The first word is not for the GPU.
    if (!file || !to || bytes % 4 || bytes < 8 || bytes - 4 > room) return false;
    bool same = true;
    for (unsigned compare = 0; compare < 2; ++compare)
        for (size_t at = 4; at < bytes; at += 4) {
            const uint8_t *p = file + at;
            const uint32_t word = p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
            if (compare) same &= to[at / 4 - 1] == word;
            else to[at / 4 - 1] = word;
        }
    return same;
}

static bool whole(const struct ArtGpuMemory *m)
{
    return m->cpu && !((uintptr_t)m->cpu % ART_GPU_PAGE) && m->address && !(m->address % ART_GPU_PAGE);
}

static bool initialize(struct ArtGpu *g)
{
    // The list of registers is still empty here, as in the first start of the vendor driver.
    static const uint32_t words[] = {DO(THREADS, 1), NO_SORTING, DO(INITIALIZE, 7), 0x14b, 3, 0x20000000, 2};
    add_list(g, words, COUNT(words));
    add_address(g, g->address, 1u << 31);
    return kick(g) && idles(g);
}

bool art_gpu_start(struct ArtGpu *g, const struct ArtIo *io, const struct ArtGpuLayout *l)
{
    if (!g || g->state != CLOSED || !l || !l->sqe || l->sqe % ART_GPU_PAGE || !l->aqe || l->aqe % ART_GPU_PAGE ||
        !whole(&l->ring) || !whole(&l->shared) || !art_io_bind(&g->io, io)) return false;
    g->ring = l->ring.cpu;
    g->shared = l->shared.cpu;
    g->address = l->shared.address;
    g->end = g->issued = g->events = g->missing = 0;
    for (unsigned i = 0; i < ART_GPU_IN_FLIGHT; ++i) g->passed[i] = 0;
    for (unsigned i = 0; i < ART_GPU_PAGE / 4; ++i) g->shared[i] = 0;
    if (!art_gpu_configure(io, &g->parts)) return breaks(g);
    put(g, FAILED_MASK, ALL_INTERRUPTS);
    put(g, MISSING_MASK, ALL_PARTS);
    put_address(g, POSITION, g->address + 4 * AT_POSITION);
    put_address(g, FRONT_POSITION, g->address + 4 * AT_FRONT_POSITION);
    put(g, RING_SIZE, RING_SETUP);
    put_address(g, RING, l->ring.address);
    put_address(g, SQE, l->sqe);
    put_address(g, AQE, l->aqe);
    if (g->parts.lpac) put_address(g, LPAC_AQE, l->aqe);
    put(g, RUN, 1);
    g->state = STARTED;
    return initialize(g) || breaks(g);
}

bool art_gpu_unlock(struct ArtGpu *g)
{
    static const uint32_t words[] = {DO(SECURE, 1), 0};
    if (!g || g->state != STARTED) return false;
    add_list(g, words, COUNT(words));
    // The list cannot tell whether the registers still answered.
    if (!kick(g) || !idles(g) || !art_gpu_record(&g->io, &g->parts, g->shared) || !art_gpu_healthy(g))
        return breaks(g);
    g->state = READY;
    return true;
}

// Commands

static const uint32_t BEGIN[] = {DO(THREADS, 1), BOTH, DO(MARK, 1), 0x101, DO(THREADS, 1), BACK};
// Forget all state and sorted triangles of the commands before. They must be done.
static const uint32_t FORGET[] = {
    DO(THREADS, 1), TOGETHER | BOTH, DO(RESET, 1), 0xf, DO(THREADS, 1), TOGETHER | BACK,
    DO(THREADS, 1), BOTH, DO(EVENT, 1), FLUSH_SORTED, DO(THREADS, 1), TOGETHER | BACK,
    // Clear the memory of the performance counters and wait for that.
    WRITE(0x449), 1, WRITE(0x5e8), 1, DO(WAIT_REGISTER, 6), 3, 0x19f, 0, 1, 1, 0,
    DO(EVENT, 1), CLEAN, DO(THREADS, 1), BOTH, DO(MARK, 1), 0xd
};
static const uint32_t AFTER[] = {
    DO(MARK, 1), 0xe, DO(THREADS, 1), BACK, DO(EVENT, 1), DROP_DEPTH, DO(EVENT, 1), DROP_COLOR, DO(THREADS, 1), FRONT
};
static const uint32_t BACK_AGAIN[] = {DO(THREADS, 1), BACK};
static const uint32_t END[] = {DO(THREADS, 1), BOTH, DO(MARK, 1), 0x100, DO(THREADS, 1), BACK};
enum {
    TAIL = COUNT(BACK_AGAIN) + 2 * 5 + COUNT(END),
    FRAME = COUNT(BEGIN) + 5 + COUNT(FORGET) + COUNT(AFTER) + 5 + TAIL
};
_Static_assert(2 * (FRAME + 4 * ART_GPU_MAX_BUFFERS) + TAIL < RING_WORDS - 1, "An idle ring takes everything.");

uint32_t art_gpu_submit(struct ArtGpu *g, const struct ArtGpuCommands *buffers, unsigned count)
{
    if (!g || g->state != READY || !buffers || !count || count > ART_GPU_MAX_BUFFERS) return 0;
    for (unsigned i = 0; i < count; ++i)
        if (!buffers[i].address || buffers[i].address % 4 || !buffers[i].words || buffers[i].words >> 20) return 0;
    if (!room(g, FRAME + 4 * count)) return 0;
    const uint32_t number = g->issued == UINT32_MAX ? 1 : g->issued + 1;
    add_list(g, BEGIN, COUNT(BEGIN));
    add_time(g, DO(WAIT_TIME, 4), 0, AT_DONE, g->issued);
    add_list(g, FORGET, COUNT(FORGET));
    for (unsigned i = 0; i < count; ++i) {
        add(g, DO(BUFFER, 3));
        add_address(g, buffers[i].address, buffers[i].words);
    }
    add_list(g, AFTER, COUNT(AFTER));
    add_time(g, DO(EVENT, 4), CLEAN | STORE, AT_FRONT_DONE, number);
    g->passed[number % ART_GPU_IN_FLIGHT] = (uint16_t)g->end;
    add_list(g, BACK_AGAIN, COUNT(BACK_AGAIN));
    add_time(g, DO(WAIT_TIME, 4), 0, AT_FRONT_DONE, number);
    add_time(g, DO(EVENT, 4), CLEAN | STORE | INTERRUPT, AT_DONE, number);
    add_list(g, END, COUNT(END));
    g->issued = number;
    return kick(g) ? number : 0;
}

// Failure and stop

void art_gpu_inspect(const struct ArtGpu *g, struct ArtGpuReport *r)
{
    if (!r) return;
    *r = (struct ArtGpuReport){0};
    if (!g || g->state == CLOSED) return;
    const uint32_t rest = (uint32_t)__builtin_ctz(g->parts.slices | 1u << 7) << 16;
    r->events = g->events;
    r->missing = g->missing;
    r->busy = get(g, BUSY);
    r->position = get(g, READ);
    r->end = g->end;
    r->finished = told(g, AT_DONE);
    r->issued = g->issued;
    r->errors = get(g, ERRORS);
    if (r->errors & 0x7f) put(g, PIPE, rest | ((uint32_t)__builtin_ctz(r->errors) + 1) << 12);
    r->hardware = get(g, HARDWARE);
    put(g, PIPE, rest);
    r->commands = get(g, COMMANDS);
    r->protection = get(g, PROTECTION);
    if (r->commands & UNKNOWN_PACKET) {
        put(g, PIPE, 0);
        put(g, PACKET_SELECT, 1);
        put(g, PIPE, rest);
        r->packet = get(g, PACKET_VALUE);
    }
}

bool art_gpu_stop(struct ArtGpu *g)
{
    if (!g || g->state == CLOSED) return true;
    const bool idle = idles(g);
    mask_interrupts(g);
    g->state = CLOSED;
    return idle;
}
