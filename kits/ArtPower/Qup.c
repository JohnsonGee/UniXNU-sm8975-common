// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtPower/Qup.h"

enum {
    NOC_STATE = 7 << 28, NOC_ON = 2 << 28, HARDWARE_GATED = 1 << 1,
    // From the root clock of an engine to its level tables
    LEVEL_CONTROL = 0x14, LEVEL_CONFIG = 0x1c, LEVEL_M = 0x5c, LEVEL_N = 0x9c,
    LEVELS = 8, DIVIDER_MAX = 0xfff, VOTES = 3
};

static const uint32_t CLOCK_OFF = 1u << 31;
// The application processor's vote registers also hold votes for other clocks.
static const uint32_t votes[VOTES] = {0x52008, 0x52010, 0x52018};
static const struct {
    uint32_t shared;
    uint8_t votes;
    uint32_t bus[2];   // memory and register side of the wrapper
    uint32_t core[2];  // CORE and CORE_2X
} wrappers[] = {{0xfu << 18, 0, {0x23140, 0x23144}, {0x23148, 0x2315c}},
                {0xfu, 1, {0x23298, 0x2329c}, {0x232a0, 0x232b4}},
                {0xfu << 8, 2, {0x233f0, 0x233f4}, {0x233f8, 0x2340c}},
                {0xfu << 22, 2, {0x23548, 0x2354c}, {0x23550, 0x23564}}};
// The second engine of wrapper 3 shares the root clock for its QSPI mode, which
// is faster and has a divider behind it. Ceilings are in MHz at levels 56, 64
// and 128.
static const struct {
    uint32_t branch, root, divider;
    uint8_t wrapper, votes, vote, ceiling[3];
} engines[ART_ENGINES] = {
    [ART_QUP1_SE0] = {0x18004, 0x18014, 0, 0, 0, 22, {60, 75, 100}},
    [ART_QUP1_SE3] = {0x18290, 0x182a0, 0, 0, 0, 25, {60, 75, 100}},
    [ART_QUP1_SE5] = {0x18508, 0x18518, 0, 0, 0, 27, {60, 75, 100}},
    [ART_QUP1_SE6] = {0x18644, 0x18654, 0, 0, 0, 28, {60, 75, 100}},
    [ART_QUP1_SE7] = {0x18780, 0x18790, 0, 0, 1, 16, {60, 75, 120}},
    [ART_QUP2_SE0] = {0x1e004, 0x1e01c, 0, 1, 1, 4, {60, 75, 120}},
    [ART_QUP2_SE1] = {0x1e148, 0x1e160, 0, 1, 1, 5, {60, 75, 120}},
    [ART_QUP2_SE4] = {0x1e504, 0x1e514, 0, 1, 1, 8, {60, 75, 100}},
    [ART_QUP3_SE0] = {0xa8004, 0xa8014, 0, 2, 2, 12, {60, 75, 100}},
    [ART_QUP3_SE1] = {0xa8140, 0xa8650, 0xa8154, 2, 2, 13, {120, 150, 240}},
    [ART_QUP3_SE2] = {0xa8158, 0xa8168, 0, 2, 2, 14, {60, 75, 120}},
    [ART_QUP3_SE4] = {0xa83d0, 0xa83e0, 0, 2, 2, 16, {60, 75, 100}},
    [ART_QUP3_SE5] = {0xa850c, 0xa851c, 0, 2, 2, 17, {60, 75, 120}},
    [ART_QUP4_SE0] = {0xa9004, 0xa9014, 0, 3, 2, 26, {60, 75, 120}},
    [ART_QUP4_SE1] = {0xa9140, 0xa9150, 0, 3, 2, 27, {60, 75, 120}},
    [ART_QUP4_SE2] = {0xa927c, 0xa928c, 0, 3, 2, 28, {60, 75, 120}},
    [ART_QUP4_SE4] = {0xa94f4, 0xa9504, 0, 3, 2, 30, {60, 75, 100}}};

static bool usable(const struct ArtQup *q, unsigned engine)
{
    return q && q->io.read32 && engine < ART_ENGINES;
}

// A hardware gated bus clock may stop between accesses while its vote holds.
// All ones come from a dead bus and never count as running.
static bool runs(const struct ArtIo *io, uint32_t branch, bool gated)
{
    for (uint32_t i = 0;; ++i) {
        const uint32_t value = art_get(io, branch);
        if (value != UINT32_MAX && (value < CLOCK_OFF || (value & NOC_STATE) == NOC_ON ||
                                    (gated && value & HARDWARE_GATED))) return true;
        if (i == io->polls) return false;
        io->pause(io->context);
    }
}

bool art_qup_open(struct ArtQup *q, const struct ArtIo *io)
{
    if (!q) return false;
    q->io.read32 = 0;
    q->added[0] = q->added[1] = q->added[2] = q->active = 0;
    return art_io_bind(&q->io, io);
}

// The votes of an engine and its wrapper in one of the registers
static uint32_t needs(unsigned engine, unsigned v)
{
    const unsigned w = engines[engine].wrapper;
    return (wrappers[w].votes == v ? wrappers[w].shared : 0) | (engines[engine].votes == v ? 1u << engines[engine].vote : 0);
}

bool art_qup_on(struct ArtQup *q, unsigned engine)
{
    if (!usable(q, engine)) return false;
    const struct ArtIo *io = &q->io;
    const unsigned w = engines[engine].wrapper, v = wrappers[w].votes, o = engines[engine].votes;
    // The last one is zero if all votes are in one register.
    const uint32_t wanted = needs(engine, v), own = o == v ? 0 : needs(engine, o);
    const uint32_t before = art_get(io, votes[v]), other = own ? art_get(io, votes[o]) : 0;
    if (before == UINT32_MAX || other == UINT32_MAX) return false;
    const bool ok = art_set(io, votes[v], before | wanted) && (!own || art_set(io, votes[o], other | own)) &&
                    runs(io, wrappers[w].bus[0], true) && runs(io, wrappers[w].bus[1], true) &&
                    runs(io, wrappers[w].core[0], false) && runs(io, wrappers[w].core[1], false) &&
                    runs(io, engines[engine].branch, false);
    // Remember votes that cannot be withdrawn now. They must not pass for
    // firmware votes later.
    if (ok || !art_set(io, votes[v], before)) q->added[v] |= wanted & ~before;
    if (own && (ok || !art_set(io, votes[o], other))) q->added[o] |= own & ~other;
    if (ok) q->active |= 1u << engine;
    return ok;
}

bool art_qup_off(struct ArtQup *q, unsigned engine)
{
    if (!usable(q, engine)) return false;
    const unsigned active = q->active & ~(1u << engine);
    bool ok = true;
    for (unsigned v = 0; v < VOTES; ++v) {
        uint32_t drop = needs(engine, v) & q->added[v];
        for (unsigned i = 0; i < ART_ENGINES; ++i) if (active >> i & 1) drop &= ~needs(i, v);
        if (!needs(engine, v)) continue;
        const uint32_t before = art_get(&q->io, votes[v]);
        if (before != UINT32_MAX && art_set(&q->io, votes[v], before & ~drop)) q->added[v] &= ~drop;
        else ok = false;
    }
    if (ok) q->active = active;
    return ok;
}

uint32_t art_qup_ceiling(unsigned engine, unsigned level)
{
    if (engine >= ART_ENGINES || level < 56) return 0;
    return engines[engine].ceiling[level < 64 ? 0 : level < 128 ? 1 : 2] * 1000000u;
}

// Zero marks a level whose source rate is unknown or whose fraction is invalid.
static uint32_t level_rate(const struct ArtIo *io, uint32_t base, unsigned level)
{
    const uint32_t config = art_get(io, base + LEVEL_CONFIG + 4*level);
    const unsigned source = (config >> 8) & 7, divider = config & 0x1f;
    uint64_t hz = source == 0 ? 19200000 : source == 1 ? 600000000 : source == 6 ? 300000000 : 0;
    if (divider) hz = 2*hz / (divider + 1);
    if ((config >> 12) & 3) {
        const uint32_t m = art_get(io, base + LEVEL_M + 4*level) & 0xffff;
        const uint32_t n = (~art_get(io, base + LEVEL_N + 4*level) & 0xffff) + m;
        if (!m || m == n) return 0;
        hz = hz * m / n;
    }
    return (uint32_t)hz;
}

bool art_qup_rate(const struct ArtQup *q, unsigned engine, uint32_t serial_hz, uint32_t ceiling_hz,
                     unsigned oversampling, struct ArtQupRate *out)
{
    if (!usable(q, engine) || !serial_hz || !out || !oversampling || oversampling > 32) return false;
    const uint32_t base = engines[engine].root, control = art_get(&q->io, base + LEVEL_CONTROL);
    // Without level control the selector in the serial engine has no effect.
    if (control == UINT32_MAX || !(control & 1)) return false;
    uint32_t behind = 1;
    if (engines[engine].divider) {
        const uint32_t value = art_get(&q->io, engines[engine].divider);
        if (value == UINT32_MAX) return false;
        behind += value & 15;
    }
    struct ArtQupRate best = {0, 0, 0};
    for (unsigned level = 0; level < LEVELS; ++level) {
        const uint32_t root = level_rate(&q->io, base, level), source = root / behind;
        if (!source || root > ceiling_hz) continue;
        const uint64_t step = (uint64_t)oversampling * serial_hz, divider = (source + step - 1) / step;
        if (divider > DIVIDER_MAX) continue;
        const uint32_t actual = (uint32_t)(source / (oversampling * divider));
        if (actual > best.serial_hz || (actual == best.serial_hz && source < best.source_hz)) {
            best.level = (uint8_t)level;
            best.source_hz = source;
            best.serial_hz = actual;
        }
    }
    if (!best.serial_hz) return false;
    out->level = best.level;
    out->source_hz = best.source_hz;
    out->serial_hz = best.serial_hz;
    return true;
}
