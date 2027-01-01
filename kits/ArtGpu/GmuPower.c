// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtGpu/GmuPower.h"

// The GMU keeps the votes for the memory and for the configuration network as
// two lists of ready commands.
enum {
    COMMIT = 1 << 30, VALID = 1 << 29, MOST = 0x3fff,
    MEMORY_VOTES = 3, MEMORY_SLOTS = 8, NETWORK_SLOTS = 6, NETWORK_ROWS = 2,
    NETWORK_ADDRESSES = 5, NETWORK_ROW = NETWORK_ADDRESSES + NETWORK_SLOTS,
    MEMORY_ADDRESSES = NETWORK_ROW + NETWORK_ROWS * NETWORK_SLOTS, MEMORY_ROW = MEMORY_ADDRESSES + MEMORY_SLOTS,
    SH0_BYTES = 32, MC0_BYTES = 4, CN0_BYTES = 4,    // width of each port
    NETWORK_RATE = 100,                              // qcom,bus-table-cnoc
    FAST_RATE = 16500000, FAST_MEMORY = 1 << 2       // from here on ACV asks for its performance mode
};
_Static_assert(MEMORY_ROW + ART_GMU_RATES * MEMORY_SLOTS == ART_GMU_RATE_WORDS, "payload of the message");
// No request for the level of CX, and the bits that the vendor always sets on a chip with GBX
static const uint32_t DEPENDENCIES = 0xfc0fc0ff;

static enum ArtDbStatus find(const uint8_t *db, size_t bytes, const char *name, unsigned kind,
                                struct ArtResource *out)
{
    const enum ArtDbStatus status = art_cmd_db_find(db, bytes, name, out);
    return !status && out->kind != kind ? ART_DB_CORRUPT : status;
}

enum ArtDbStatus art_gmu_supply(const uint8_t *db, size_t bytes, struct ArtGmuSupply *out)
{
    if (!out) return ART_DB_ARGUMENT;
    enum ArtDbStatus status = find(db, bytes, "gfx.lvl", ART_ARC, &out->gfx);
    if (!status) status = find(db, bytes, "gmxc.lvl", ART_ARC, &out->gmxc);
    if (!status) status = find(db, bytes, "gbx.lvl", ART_ARC, &out->gbx);
    if (!status) status = find(db, bytes, "cx.lvl", ART_ARC, &out->cx);
    if (!status) status = find(db, bytes, "mx.lvl", ART_ARC, &out->mx);
    if (!status) status = find(db, bytes, "SH0", ART_BCM, &out->sh0);
    if (!status) status = find(db, bytes, "MC0", ART_BCM, &out->mc0);
    if (!status) status = find(db, bytes, "ACV", ART_BCM, &out->acv);
    if (!status) status = find(db, bytes, "CN0", ART_BCM, &out->cn0);
    return status;
}

static bool leveled(const struct ArtResource *r)
{
    return r->kind == ART_ARC && r->level_count && r->level_count <= ART_ARC_LEVELS;
}

static bool scaled(const struct ArtResource *r)
{
    return r->kind == ART_BCM && r->address && r->unit && r->width;
}

static unsigned at_least(const struct ArtResource *r, unsigned level)
{
    unsigned i = 0;
    while (i < r->level_count && r->levels[i] < level) ++i;
    return i;
}

// A rail that only follows goes as high as it can.
static unsigned follow(const struct ArtResource *r, unsigned level)
{
    const unsigned i = at_least(r, level);
    return i < r->level_count ? i : r->level_count - 1u;
}

static uint32_t rail_vote(const struct ArtResource *rail, const struct ArtResource *second, unsigned index)
{
    const uint32_t level = rail->levels[index];
    return level << 16 | follow(second, level) << 8 | index;
}

// Clocks rise without repetition and need at least as much voltage as the one before.
static bool rising(const struct ArtGmuPoint *points, unsigned count, const struct ArtResource *rail)
{
    for (unsigned i = 0; i < count; ++i)
        if (!points[i].khz || !points[i].level || at_least(rail, points[i].level) == rail->level_count ||
            (i && (points[i].khz <= points[i - 1].khz || points[i].level < points[i - 1].level))) return false;
    return true;
}

// Average and peak are the same. Rounding down never loses a small request.
static uint32_t rate_vote(const struct ArtResource *r, uint32_t rate, unsigned port)
{
    if (!rate) return 0;
    const uint64_t vote = (uint64_t)rate * r->width / port * 1000 / r->unit;
    const uint32_t x = vote > MOST ? MOST : vote ? (uint32_t)vote : 1;
    return VALID | x << 14 | x;
}

bool art_gmu_power(const struct ArtGmuSupply *s, const struct ArtGmuPoint *gpu, unsigned gpu_count,
                      const struct ArtGmuPoint *gmu, unsigned gmu_count, const uint32_t *rates,
                      unsigned rate_count, struct ArtGmuPower *out)
{
    if (!s || !gpu || !gmu || !rates || !out || !gpu_count || gpu_count > ART_GPU_POINTS || !gmu_count ||
        gmu_count > ART_GMU_POINTS || rate_count < 2 || rate_count > ART_GMU_RATES || rates[0]) return false;
    if (!leveled(&s->gfx) || !leveled(&s->gmxc) || !leveled(&s->gbx) || !leveled(&s->cx) || !leveled(&s->mx) ||
        !scaled(&s->sh0) || !scaled(&s->mc0) || !scaled(&s->cn0) || s->acv.kind != ART_BCM || !s->acv.address)
        return false;
    if (!rising(gpu, gpu_count, &s->gfx) || !rising(gmu, gmu_count, &s->cx)) return false;
    for (unsigned i = 1; i < rate_count; ++i) if (rates[i] <= rates[i - 1]) return false;

    uint32_t *p = out->points;
    for (unsigned i = 0; i < ART_GMU_POINT_WORDS; ++i) p[i] = 0;
    p[1] = 1;    // the table of the GPU clock
    p[2] = gpu_count + 1;
    p[3] = 3;    // words per row
    p += 4;
    p[1] = UINT32_MAX;
    p += 3;
    for (unsigned i = 0; i < gpu_count; ++i, p += 3) {
        const unsigned index = at_least(&s->gfx, gpu[i].level);
        p[0] = rail_vote(&s->gfx, &s->gmxc, index);
        p[1] = DEPENDENCIES | follow(&s->gbx, s->gfx.levels[index]) << 20 | follow(&s->mx, gpu[i].level) << 8;
        p[2] = gpu[i].khz;
    }
    p[0] = gmu_count + 1;
    p[1] = 2;
    p[2] = rail_vote(&s->cx, &s->mx, 0);
    p += 4;
    for (unsigned i = 0; i < gmu_count; ++i, p += 2) {
        p[0] = rail_vote(&s->cx, &s->mx, at_least(&s->cx, gmu[i].level));
        p[1] = gmu[i].khz;
    }
    out->point_words = (uint16_t)(p - out->points);
    out->levels = (uint8_t)(gpu_count + 1);

    // The last command of a clock domain commits the ones before.
    const uint32_t commits = (s->sh0.domain != s->mc0.domain ? 1 : 0) | (s->mc0.domain != s->acv.domain ? 2 : 0) | 4;
    unsigned fast = 0;
    while (fast < rate_count - 1 && rates[fast] < FAST_RATE) ++fast;
    p = out->rates;
    for (unsigned i = 0; i < ART_GMU_RATE_WORDS; ++i) p[i] = 0;
    p[0] = rate_count;
    p[1] = 1;
    p[2] = MEMORY_VOTES;
    p[3] = 1;
    p[4] = commits;
    p[NETWORK_ADDRESSES] = s->cn0.address;
    p[NETWORK_ROW] = COMMIT;
    p[NETWORK_ROW + NETWORK_SLOTS] = COMMIT | rate_vote(&s->cn0, NETWORK_RATE, CN0_BYTES);
    p[MEMORY_ADDRESSES] = s->sh0.address;
    p[MEMORY_ADDRESSES + 1] = s->mc0.address;
    p[MEMORY_ADDRESSES + 2] = s->acv.address;
    for (unsigned i = 0; i < rate_count; ++i) {
        uint32_t *row = p + MEMORY_ROW + i * MEMORY_SLOTS;
        row[0] = rate_vote(&s->sh0, rates[i], SH0_BYTES);
        row[1] = rate_vote(&s->mc0, rates[i], MC0_BYTES);
        row[2] = !rates[i] ? 0 : i < fast ? VALID : VALID | FAST_MEMORY;
        for (unsigned v = 0; v < MEMORY_VOTES; ++v) if (commits >> v & 1) row[v] |= COMMIT;
    }
    out->rate_count = (uint8_t)rate_count;
    return true;
}
