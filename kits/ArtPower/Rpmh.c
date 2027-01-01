// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtPower/Rpmh.h"

// Header: version, magic, eight 16-byte slave records, checksum, reserved.
// Record: slave id, entry offset, data offset, count, version, reserved.
// Entry: 8-byte name, two priorities, address, data length, data offset.
// Entry and data offsets count from the end of the header. All little endian.
enum {
    MAGIC = 0x0c0330db, HEADER_BYTES = 144, SLAVES = 8, SLAVE_BYTES = 16,
    ENTRY_BYTES = 24, NAME_BYTES = 8,
    VRM_VOLTAGE = 0, VRM_ENABLE = 4, VRM_MODE = 8, VRM_MAX_MILLIVOLTS = 8191,
    BCM_COMMIT = 1 << 30, BCM_VALID = 1 << 29, BCM_LIMIT = 0x3fff
};

static uint32_t get16(const uint8_t *p) { return p[0] | (uint32_t)p[1] << 8; }
static uint32_t get32(const uint8_t *p) { return get16(p) | get16(p+2) << 16; }

static bool fits(size_t at, size_t length, size_t size)
{
    return at <= size && length <= size - at;
}

static bool addressed(uint32_t address, unsigned kind)
{
    // A VRM resource owns four consecutive registers.
    return address && !(address % (kind == ART_VRM ? 16 : 4)) && ((address >> 16) & 7) == kind;
}

// The list may be zero padded. Anything after the padding or out of order
// would make a level index ambiguous.
static unsigned count_levels(const uint8_t *data, size_t length)
{
    if (!length || length % 2 || length > 2 * ART_ARC_LEVELS) return 0;
    unsigned count = 1;
    while (2*count < length && get16(data + 2*count) > get16(data + 2*(count-1))) ++count;
    for (size_t i = 2*count; i < length; ++i) if (data[i]) return 0;
    return count;
}

enum ArtDbStatus art_cmd_db_find(const uint8_t *db, size_t bytes, const char *name,
                                       struct ArtResource *out)
{
    if (!db || !name || !name[0] || !out) return ART_DB_ARGUMENT;
    unsigned size = 0;
    while (size < NAME_BYTES && name[size]) ++size;
    if (name[size]) return ART_DB_ARGUMENT;
    if (bytes < HEADER_BYTES || get32(db+4) != MAGIC) return ART_DB_ABSENT;

    const uint8_t *match = 0;
    size_t data = 0;
    unsigned kind = 0;
    for (unsigned s = 0; s < SLAVES; ++s) {
        const uint8_t *slave = db + 8 + SLAVE_BYTES*s;
        if (!get16(slave)) break;
        const size_t entries = HEADER_BYTES + get16(slave+2), count = get16(slave+6);
        if (!fits(entries, count * ENTRY_BYTES, bytes)) return ART_DB_CORRUPT;
        for (size_t e = 0; e < count; ++e) {
            const uint8_t *entry = db + entries + ENTRY_BYTES*e;
            unsigned i = 0;
            while (i < NAME_BYTES && entry[i] == (i < size ? (uint8_t)name[i] : 0)) ++i;
            if (i < NAME_BYTES) continue;
            if (match) return ART_DB_DUPLICATE;
            match = entry;
            data = HEADER_BYTES + get16(slave+4);
            kind = get16(slave);
        }
    }
    if (!match) return ART_DB_MISSING;

    const uint32_t address = get32(match+16);
    const size_t length = get16(match+20), at = data + get16(match+22);
    if (kind < ART_ARC || kind > ART_BCM || !addressed(address, kind) ||
        (length && !fits(at, length, bytes))) return ART_DB_CORRUPT;
    const unsigned levels = kind == ART_ARC ? count_levels(db + at, length) : 0;
    if (kind == ART_ARC && !levels) return ART_DB_CORRUPT;
    out->address = address;
    out->kind = (uint8_t)kind;
    out->level_count = (uint8_t)levels;
    for (unsigned i = 0; i < ART_ARC_LEVELS; ++i)
        out->levels[i] = i < levels ? (uint16_t)get16(db + at + 2*i) : 0;
    const bool scaled = kind == ART_BCM && length >= 6;
    out->unit = scaled ? get32(db + at) : 0;
    out->width = scaled ? (uint16_t)get16(db + at + 4) : 0;
    out->domain = kind == ART_BCM && length >= 7 ? db[at + 6] : 0;
    return ART_DB_OK;
}

// PMIC mode register values indexed by family and mode. Zero is unsupported.
static const uint8_t modes[][ART_MODE_NONE] = {
    [ART_PLAIN]     = {0, 0, 0, 0, 0},
    [ART_PMIC5_LDO] = {2, 3, 4, 0, 7},
    [ART_PMIC7_LDO] = {0, 3, 4, 5, 7},
    [ART_HFSMPS]    = {0, 3, 4, 6, 7},
    [ART_FTSMPS]    = {0, 3, 0, 0, 7},
    [ART_BOB]       = {2, 0, 4, 6, 7}
};

static bool usable(const struct ArtResource *r, unsigned kind)
{
    return r && r->kind == kind && addressed(r->address, kind);
}

unsigned art_vrm_on(const struct ArtResource *r, const struct ArtRail *rail,
                       uint32_t microvolts, enum ArtMode mode, struct ArtCommand *out)
{
    if (!usable(r, ART_VRM) || !rail || !out || !rail->min_uv || rail->min_uv > rail->max_uv ||
        microvolts < rail->min_uv || microvolts > rail->max_uv || microvolts % 1000 ||
        microvolts / 1000 > VRM_MAX_MILLIVOLTS) return 0;
    if ((unsigned)rail->regulator > ART_BOB || (unsigned)mode > ART_MODE_NONE ||
        (rail->regulator == ART_PLAIN) != (mode == ART_MODE_NONE)) return 0;
    const uint32_t value = mode == ART_MODE_NONE ? 0 : modes[rail->regulator][mode];
    if (mode != ART_MODE_NONE && !value) return 0;

    unsigned n = 0;
    out[n].address = r->address + VRM_VOLTAGE;
    out[n++].value = microvolts / 1000;
    if (value) {
        out[n].address = r->address + VRM_MODE;
        out[n++].value = value;
    }
    out[n].address = r->address + VRM_ENABLE;
    out[n++].value = 1;
    return n;
}

unsigned art_vrm_off(const struct ArtResource *r, struct ArtCommand *out)
{
    if (!usable(r, ART_VRM) || !out) return 0;
    out->address = r->address + VRM_ENABLE;
    out->value = 0;
    return 1;
}

unsigned art_buffer_on(const struct ArtResource *r, struct ArtCommand *out)
{
    if (!art_vrm_off(r, out)) return 0;
    out->value = 1;
    return 1;
}

unsigned art_arc_vote(const struct ArtResource *r, uint32_t min_level, uint32_t max_level,
                         uint32_t level, struct ArtCommand *out)
{
    if (!usable(r, ART_ARC) || !out || !r->level_count || r->level_count > ART_ARC_LEVELS) return 0;
    unsigned i = 0;
    if (!level) {
        if (r->levels[0]) return 0;
    } else {
        if (min_level > max_level || level < min_level || level > max_level) return 0;
        while (i < r->level_count && r->levels[i] < level) ++i;
        if (i == r->level_count || r->levels[i] > max_level) return 0;
    }
    out->address = r->address;
    out->value = i;
    return 1;
}

unsigned art_bcm_vote(const struct ArtResource *r, uint32_t average, uint32_t peak, struct ArtCommand *out)
{
    if (!usable(r, ART_BCM) || !out || average > BCM_LIMIT || peak > BCM_LIMIT) return 0;
    out->address = r->address;
    out->value = BCM_COMMIT | (average || peak ? BCM_VALID : 0) | average << 14 | peak;
    return 1;
}
