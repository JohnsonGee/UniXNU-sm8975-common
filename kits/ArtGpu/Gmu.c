// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtGpu/Gmu.h"
#include "ArtGpu/GmuImage.h"

// The vendor counts registers in words from the start of the GPU, and the ones
// of the RSCC from 0x3d50000.
#define R(word) ((word) * 4)
#define RSCC(word) (0x50000 + (word) * 4)

// The processor and its two memories
enum {
    ITCM = R(0x1b400), DTCM = R(0x1c400), INSTRUCTION_CACHE = R(0x1f400), DATA_CACHE = R(0x1f401),
    SYSTEM_BUS = R(0x1f40f), RESET = R(0x1f800), BOOT = R(0x1f801), RESULT = R(0x1f81c), PROCESSOR = R(0x1f82d),
    RESULT_MASK = 0x1ff, RUNNING = 0x100
};
// Messages and general registers that the firmware reads at its start
enum {
    QUEUES_STATUS = R(0x1f980), QUEUES_READY = R(0x1f984), QUEUES = R(0x1f985), QUEUES_START = R(0x1f986),
    TO_HOST_CLEAR = R(0x1f991), TO_HOST = R(0x1f992), TO_HOST_MASK = R(0x1f993), TO_GMU = R(0x1f994),
    LOG = R(0x1f9c8), KEPT = R(0x1f9c9), CHIP = R(0x1f9ca),
    MESSAGE = 1 << 0, HOLD = 1 << 30
};
static const uint32_t HELD_ANSWER = 1u << 31, RELEASE = 1u << 31, CHIP_ID = 0x080b0100;
// Power. The RSCC sends the votes of the GMU while the processor sleeps.
enum {
    GPU_STATE = R(0x1f7e9), CX_INTERFACE = R(0x1f7ec), CX_NEXT_INTERFACE = R(0x1f7ed), COUNTERS = R(0x1fc10),
    ALWAYS_ON_CLEAR = R(0x23b04), ALWAYS_ON = R(0x23b05), ALWAYS_ON_MASK = R(0x23b06),
    SLEEP = R(0x23b07), SLEEP_ANSWER = R(0x23b08), BUSY = R(0x23b0c), KEEP_ON = R(0x23b10), FENCED = R(0x23b11),
    FENCE = R(0x23b14), RSCC_STATUS = RSCC(0x4), RSCC_BUSY = RSCC(0x101), RSCC_VOTE = RSCC(0x34a),
    RSCC_VOTE_STEP = R(0xa8), RSCC_VOTES = 10,
    UNKNOWN_STATE = 0xf, PROCESSOR_BUSY = 1 << 30, ASLEEP = 1 << 30, TO_SLEEP = 1, TO_WAKE = 2
};
// The bus of the GPU and the GMU, and the state of the GX domain
enum {
    PORT = R(0x3c00), PORT_SIDES = R(0x3c03), PRIORITY = R(0x1f50b), HALT = R(0x3c45), HALTED = R(0x3c46),
    RESTART = R(0x3c49), RESTARTED = R(0x3c4a), DOMAINS = R(0x27883),
    CLIENTS = 1 << 0, ARBITER = 1 << 1, NORMAL = 1 << 3, GX_OFF = 3 << 3
};
enum {
    BANDWIDTH_TABLE = 3, GPU_START = 10, FIRMWARE_START = 14, CLOCK_TABLE = 15, VOTE = 30, SLUMBER = 33
};
static const uint32_t NO_AVERAGE = 0xffff0000;
// Where the GMU does not cache
static const uint32_t SHARED = 0x60000000, SHARED_BYTES = 0x18000000;

enum { CLOSED, OFF, LOADED, STARTED, READY, HELD, BROKEN };

static uint32_t get(const struct ArtGmu *g, uint32_t offset) { return art_get(&g->io, offset); }
static void put(const struct ArtGmu *g, uint32_t offset, uint32_t value) { art_put(&g->io, offset, value); }

bool art_gmu_healthy(struct ArtGmu *g)
{
    if (!g || g->state < STARTED) return false;
    const uint32_t power = get(g, ALWAYS_ON), host = get(g, TO_HOST);
    if (power == UINT32_MAX || host == UINT32_MAX) return false;
    g->faults |= (power & (ART_GMU_WATCHDOG | ART_GMU_FENCE | ART_GMU_BUS)) | (host & ART_GMU_CRASH);
    return !(g->faults & (ART_GMU_WATCHDOG | ART_GMU_CRASH));
}

// Wait for something that the firmware does.
static bool answers(struct ArtGmu *g, uint32_t offset, uint32_t mask, uint32_t want)
{
    for (uint32_t i = 0;; ++i) {
        if (!art_gmu_healthy(g)) return false;
        const uint32_t value = get(g, offset);
        if (value != UINT32_MAX && (value & mask) == want) return true;
        if (i == g->io.polls) return false;
        g->io.pause(g->io.context);
    }
}

// Every failure after the start ends here.
static bool ends(struct ArtGmu *g, bool ok)
{
    if (!ok) g->state = BROKEN;
    return ok;
}

bool art_gmu_open(struct ArtGmu *g, const struct ArtIo *io, ArtGmuSend send, void *context)
{
    if (!g || g->state > LOADED || !send) return false;
    g->state = CLOSED;
    if (!art_io_bind(&g->io, io)) return false;
    g->send = send;
    g->context = context;
    g->kept = 0;
    g->used = false;
    g->state = OFF;
    return true;
}

// Firmware

static bool whole(const struct ArtGmuMemory *m)
{
    return m->cpu && !((uintptr_t)m->cpu % ART_GMU_PAGE) && m->address && !(m->address % ART_GMU_PAGE) &&
           m->bytes && !(m->bytes % ART_GMU_PAGE) && m->bytes - 1 <= UINT32_MAX - m->address;
}

static bool shared(uint32_t address, uint32_t bytes)
{
    return !(address % ART_GMU_PAGE) && address >= SHARED && bytes <= SHARED_BYTES &&
           address - SHARED <= SHARED_BYTES - bytes;
}

static bool apart(uint64_t a, uint32_t a_bytes, uint64_t b, uint32_t b_bytes)
{
    return a < b ? b - a >= a_bytes : a - b >= b_bytes;
}

static bool distinct(const struct ArtGmuMemory *a, const struct ArtGmuMemory *b)
{
    return apart(a->address, a->bytes, b->address, b->bytes) &&
           apart((uintptr_t)a->cpu, a->bytes, (uintptr_t)b->cpu, b->bytes);
}

// Neither the kit nor the GMU may find two uses for one address.
static bool separate(const struct ArtGmuSetup *s)
{
    if (!s->memory || !s->memories || !whole(&s->log) || s->log.bytes > ART_GMU_LOG_PAGES * ART_GMU_PAGE ||
        !shared(s->log.address, s->log.bytes) || !shared(s->queues, ART_GMU_QUEUE_BYTES) ||
        !apart(s->log.address, s->log.bytes, s->queues, ART_GMU_QUEUE_BYTES)) return false;
    for (unsigned i = 0; i < s->memories; ++i) {
        const struct ArtGmuMemory *m = &s->memory[i];
        if (!whole(m) || !distinct(m, &s->log) || !apart(m->address, m->bytes, s->queues, ART_GMU_QUEUE_BYTES) ||
            !apart(m->address, m->bytes, ART_GMU_ITCM, ART_GMU_TCM_BYTES) ||
            !apart(m->address, m->bytes, ART_GMU_DTCM, ART_GMU_TCM_BYTES)) return false;
        for (unsigned j = 0; j < i; ++j) if (!distinct(m, &s->memory[j])) return false;
    }
    return true;
}

static const struct ArtGmuMemory *covering(const struct ArtGmuSetup *s, const struct ArtGmuSpan *span)
{
    for (unsigned i = 0; i < s->memories; ++i) {
        const struct ArtGmuMemory *m = &s->memory[i];
        if (span->address >= m->address && span->address - m->address < m->bytes &&
            span->bytes <= m->bytes - (span->address - m->address)) return m;
    }
    return 0;
}

static void clear(const struct ArtGmuMemory *m)
{
    for (uint32_t i = 0; i < m->bytes / 4; ++i) m->cpu[i] = 0;
}

// Write or compare one block. The file is not aligned.
static bool copy(const struct ArtGmu *g, const struct ArtGmuSetup *s, const struct ArtGmuSpan *block,
                 bool compare)
{
    const struct ArtGmuMemory *m = covering(s, block);
    const bool data = block->address >= ART_GMU_DTCM;
    const uint32_t tcm = data ? DTCM + (block->address - ART_GMU_DTCM) : ITCM + block->address;
    for (uint32_t at = 0; at < block->bytes; at += 4) {
        const uint8_t *p = s->file + block->offset + at;
        const uint32_t word = p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
        volatile uint32_t *cpu = m ? m->cpu + (block->address - m->address + at) / 4 : 0;
        if (compare && (cpu ? *cpu : get(g, tcm + at)) != word) return false;
        if (!compare && cpu) *cpu = word;
        if (!compare && !cpu) put(g, tcm + at, word);
    }
    return true;
}

static bool wake(struct ArtGmu *g)
{
    if (!g->drowsy) return true;
    put(g, SLEEP, TO_WAKE);
    if (!art_reaches(&g->io, SLEEP_ANSWER, TO_WAKE, TO_WAKE) ||
        !art_reaches(&g->io, RSCC_BUSY, UINT32_MAX, 0)) return false;
    put(g, SLEEP, 0);
    g->drowsy = g->asleep = false;
    return true;
}

bool art_gmu_load(struct ArtGmu *g, const struct ArtGmuSetup *s)
{
    struct ArtGmuImage image;
    if (!g || (g->state != OFF && g->state != LOADED) || !s || !separate(s) ||
        !art_gmu_parse(s->file, s->bytes, &image)) return false;
    for (unsigned i = 0; i < image.spans; ++i) if (!covering(s, &image.span[i])) return false;
    g->state = OFF;
    if (get(g, RESET) != 1 || !wake(g)) return false;
    // The firmware finds again what it has stored before, as with the vendor driver.
    for (unsigned i = 0; !g->used && i < s->memories; ++i) clear(&s->memory[i]);
    if (!g->used) clear(&s->log);
    for (unsigned i = 0; i < image.blocks; ++i) copy(g, s, &image.block[i], false);
    for (unsigned i = 0; i < image.blocks; ++i) if (!copy(g, s, &image.block[i], true)) return false;
    g->log = s->log.address | (s->log.bytes / ART_GMU_PAGE - 1);
    g->queues = s->queues;
    g->state = LOADED;
    return true;
}

static void configure(const struct ArtGmu *g)
{
    put(g, GPU_STATE, UNKNOWN_STATE);
    put(g, CX_NEXT_INTERFACE, 1);
    put(g, CX_INTERFACE, 1);
    put(g, RESULT, 0);
    put(g, BOOT, 2);
    put(g, QUEUES, g->queues);
    put(g, QUEUES_READY, 1);
    put(g, FENCED, 0x80c808c0);   // range of GPU registers behind the fence
    put(g, PROCESSOR, 0x4052);
    for (unsigned i = 0; i < 4; ++i) put(g, PORT_SIDES + 4 * i, 0x71e20);
    put(g, PORT, 0x20023020);
    put(g, PRIORITY, 0x33);
    put(g, HALT, NORMAL);
    put(g, KEPT, g->kept);
    put(g, CHIP, CHIP_ID);
    put(g, LOG, g->log);
    put(g, SYSTEM_BUS, 1);
    put(g, INSTRUCTION_CACHE, 1);
    put(g, DATA_CACHE, 1);
}

static void mask_interrupts(const struct ArtGmu *g)
{
    put(g, TO_HOST_MASK, UINT32_MAX);
    put(g, ALWAYS_ON_MASK, UINT32_MAX);
    put(g, TO_HOST_CLEAR, UINT32_MAX);
    put(g, ALWAYS_ON_CLEAR, UINT32_MAX);
}

bool art_gmu_start(struct ArtGmu *g)
{
    if (!g || g->state != LOADED) return false;
    configure(g);
    put(g, TO_HOST_CLEAR, UINT32_MAX);
    put(g, ALWAYS_ON_CLEAR, UINT32_MAX);
    // The sources that the vendor driver lets through. It is not known whether a
    // masked one still shows up in the status.
    put(g, TO_HOST_MASK, ~(ART_GMU_CRASH | 3u << 1));
    put(g, ALWAYS_ON_MASK, ~(uint32_t)(ART_GMU_WATCHDOG | ART_GMU_FENCE | ART_GMU_BUS));
    g->faults = 0;
    g->announced = false;
    g->used = true;
    g->state = STARTED;
    put(g, RESET, 0);
    if (!ends(g, answers(g, RESULT, RESULT_MASK, RUNNING))) return false;
    put(g, QUEUES_START, 1);
    return ends(g, answers(g, QUEUES_STATUS, 1, 1));
}

// Messages

void art_gmu_notify(struct ArtGmu *g)
{
    if (g && g->state >= STARTED) put(g, TO_GMU, MESSAGE);
}

static bool vote(struct ArtGmu *g, unsigned level, unsigned rate)
{
    g->message[0] = 1;   // answer once the vote has been cast
    g->message[1] = level;
    g->message[2] = NO_AVERAGE | rate;
    return ends(g, g->send(g->context, VOTE, g->message, 3));
}

bool art_gmu_begin(struct ArtGmu *g, const struct ArtGmuPower *p, unsigned level, unsigned rate)
{
    if (!g || g->state != STARTED || !p || p->levels > ART_GPU_POINTS + 1 || p->rate_count > ART_GMU_RATES ||
        p->point_words > ART_GMU_POINT_WORDS || !level || level >= p->levels || !rate || rate >= p->rate_count)
        return false;
    g->levels = p->levels;
    g->rates = p->rate_count;
    g->message[0] = 0;
    if (!ends(g, g->send(g->context, CLOCK_TABLE, p->points, p->point_words) &&
                 g->send(g->context, BANDWIDTH_TABLE, p->rates, ART_GMU_RATE_WORDS) &&
                 g->send(g->context, FIRMWARE_START, g->message, 1)) || !vote(g, level, rate)) return false;
    g->state = READY;
    return true;
}

bool art_gmu_vote(struct ArtGmu *g, unsigned level, unsigned rate)
{
    return g && (g->state == READY || g->state == HELD) && level && level < g->levels && rate && rate < g->rates &&
           vote(g, level, rate);
}

bool art_gmu_hold(struct ArtGmu *g)
{
    if (!g || g->state != READY) return false;
    put(g, TO_GMU, HOLD);
    const bool held = answers(g, TO_HOST, HELD_ANSWER, HELD_ANSWER);
    if (held) put(g, TO_HOST_CLEAR, HELD_ANSWER);
    const uint32_t domains = held ? get(g, DOMAINS) : 0;
    if (!held || domains == UINT32_MAX || (domains & GX_OFF) ||
        (!g->announced && !g->send(g->context, GPU_START, 0, 0))) {
        put(g, TO_GMU, RELEASE);
        return ends(g, false);
    }
    g->announced = true;
    g->settled = true;
    g->state = HELD;
    return true;
}

void art_gmu_release(struct ArtGmu *g)
{
    if (!g || g->state != HELD) return;
    put(g, TO_GMU, RELEASE);
    g->state = READY;
}

// Stop

static bool votes_sent(const struct ArtGmu *g)
{
    bool sent = true;
    for (unsigned i = 0; i < RSCC_VOTES; ++i)
        sent &= art_reaches(&g->io, RSCC_VOTE + i * RSCC_VOTE_STEP, 1, 1);
    return sent;
}

static bool reset(const struct ArtGmu *g)
{
    put(g, RESET, 1);
    return art_reaches(&g->io, RESET, UINT32_MAX, 1);
}

// Let the RSCC drop the votes. The vendor driver does not ask before the first
// complete start. Even a request without an answer needs the wake later.
static bool sleep(struct ArtGmu *g)
{
    if (g->asleep || !g->settled) return true;
    const uint32_t kept = get(g, KEPT);
    if (kept == UINT32_MAX) return false;
    g->kept = kept;
    g->drowsy = true;
    put(g, SLEEP, TO_SLEEP);
    if (!art_reaches(&g->io, RSCC_STATUS, ASLEEP, ASLEEP)) return false;
    put(g, SLEEP, 0);
    g->asleep = true;
    return true;
}

static bool halt(const struct ArtGmu *g, uint32_t part)
{
    put(g, HALT, part);
    return art_reaches(&g->io, HALTED, part, part);
}

static bool gx_is_off(const struct ArtGmu *g)
{
    const uint32_t value = get(g, DOMAINS);
    return value != UINT32_MAX && (value & GX_OFF);
}

// The GMU turns GX off by itself and drops its votes.
static bool doze(struct ArtGmu *g)
{
    if (!answers(g, GPU_STATE, UINT32_MAX, 0) || !votes_sent(g)) return false;
    g->message[0] = g->message[2];   // rate and level of the last vote
    put(g, COUNTERS, 0);
    const bool sent = g->send(g->context, SLUMBER, g->message, 2);
    put(g, KEEP_ON, 0);
    put(g, CX_NEXT_INTERFACE, 1);
    if (!sent || !answers(g, BUSY, PROCESSOR_BUSY, 0) || !reset(g) || !sleep(g) || !halt(g, CLIENTS) ||
        !halt(g, ARBITER) || !gx_is_off(g)) return false;
    put(g, HALT, 0);
    return true;
}

// The vendor driver ignores the votes, the restart of the bus and the RSCC here
// as well. Only the processor and its bus can reach memory.
static enum ArtGmuStop force(struct ArtGmu *g)
{
    put(g, CX_NEXT_INTERFACE, 1);
    votes_sent(g);
    put(g, FENCE, 7);
    put(g, KEEP_ON, 0);
    put(g, RESET, 1);
    put(g, RESTART, 1);
    put(g, RESTARTED, 0);
    art_reaches(&g->io, RESTARTED, 1, 1);
    if (!halt(g, ARBITER) || !reset(g)) return ART_GMU_ACTIVE;
    if (!gx_is_off(g)) return ART_GMU_GX_ON;
    sleep(g);
    return ART_GMU_STOPPED;
}

enum ArtGmuStop art_gmu_stop(struct ArtGmu *g)
{
    if (!g || g->state <= LOADED) {
        if (g && g->state == LOADED) g->state = OFF;
        return ART_GMU_STOPPED;
    }
    art_gmu_release(g);
    const enum ArtGmuStop result = g->state == READY && doze(g) ? ART_GMU_STOPPED : force(g);
    mask_interrupts(g);
    g->state = result == ART_GMU_STOPPED ? OFF : BROKEN;
    return result;
}
