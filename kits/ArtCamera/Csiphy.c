// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtCamera/Csiphy.h"

// CSI PHY 2.5.0. PHYs 1 and 3 are revision 2.5.0-1.
enum {
    RESET = 0x1000, HELD = 1, RUN_DPHY = 2, RUN_CPHY = 0xe, CPHY_RELEASE = 0x10a0, CPHY_RELEASED = 0x40,
    LANES = 0x1014, CLOCK_LANE = 0xe00, CLOCK_ENABLE = 1 << 7, TRIO = 0x200, LANE_STRIDE = 0x400,
    REFERENCE = 0x1184, REFERENCE_UP = 1 << 7, PHYS = 6, NEWER = 1 << 1 | 1 << 3
};
enum { SETTLE = 0x8, MAIN_PATH = 0x1e0, CAMERAS = 2 };

struct Setting { uint16_t offset; uint8_t value, rest; };  // rest in microseconds

static const struct Setting common[] = {{0x1084, 0x0, 0}, {0x108c, 0x0, 1}, {0x101c, 0x7a, 0}, {0x1018, 0x1, 0}};

// The settle count comes on top. The last four switch off the skew calibration.
static const struct Setting dphy_lane[] = {
    {0x94, 0x0, 0}, {0xa0, 0x0, 0}, {0x90, 0xf, 0}, {0x98, 0x8, 0}, {0x94, 0x7, 1}, {0x30, 0x0, 0}, {0x0, 0x8c, 0},
    {0x38, 0xfe, 0}, {0x2c, 0x1, 0}, {0x34, 0xf, 0}, {0x1c, 0xa, 0}, {0x14, 0x60, 0}, {0x3c, 0xb8, 0}, {0x4, 0xc, 0},
    {0x20, 0x0, 0}, {0x10, 0x72, 0}, {0x94, 0x0, 0}, {0x5c, 0x0, 0}, {0x60, 0x0, 0}, {0x64, 0x0, 0}};

static const struct Setting dphy_clock[] = {{0x28, 0x4, 0}, {0x0, 0x80, 0}, {0xc, 0xff, 0}, {0x38, 0x1f, 0}};

static const struct Setting cphy_lane[] = {
    {0x94, 0xd, 0}, {0xf4, 0x0, 0}, {0xf8, 0x0, 0}, {0xfc, 0x0, 0}, {0xf0, 0xef, 3}, {0x4, 0x0, 0}, {0xe4, 0x0, 0},
    {0xe8, 0x7f, 0}, {0xec, 0x7f, 0}, {0x18, 0x3e, 0}, {0x1c, 0x41, 0}, {0x20, 0x41, 0}, {0x24, 0x7f, 0},
    {0x28, 0x0, 0}, {0x2c, 0x0, 0}, {0x64, 0x1, 0}, {0x44, 0xb2, 0}, {0x110, 0x35, 0}, {0xbc, 0xd0, 0}, {0x54, 0x0, 0},
    {0x40, 0x0, 0}, {0x60, 0xa8, 0}, {0x84, 0x0, 0}, {0x90, 0x2, 0}};

static const struct Setting masks[] = {
    {0x102c, 0xff, 0}, {0x1030, 0xff, 0}, {0x1034, 0xfb, 0}, {0x1038, 0xff, 0}, {0x103c, 0x7f, 0}, {0x1040, 0xff, 0},
    {0x1044, 0xff, 0}, {0x1048, 0xef, 0}, {0x104c, 0xff, 0}, {0x1050, 0xff, 0}, {0x1054, 0xff, 0}};

// C-PHY timing up to a symbol rate. A symbol counts as 2.28 bits.
static const struct Rate {
    uint16_t msps, settle;
    uint8_t filter, recovery, last;  // 0x74, 0x78 and 0x14
} rates[] = {
    {80, 0x21f, 0x6, 0x5f, 0x6b}, {100, 0x1b6, 0x6, 0x5f, 0x6b}, {200, 0xe4, 0x6, 0x5f, 0x33},
    {300, 0x9e, 0x6, 0x5f, 0x20}, {350, 0x8a, 0x6, 0x5f, 0x20}, {400, 0x7b, 0x6, 0x5f, 0x20},
    {500, 0x66, 0x6, 0x5f, 0x20}, {600, 0x58, 0x6, 0x5f, 0x20}, {700, 0x4e, 0x6, 0x5f, 0x20},
    {800, 0x46, 0x6, 0x5f, 0x9}, {900, 0x40, 0x6, 0x5f, 0x9}, {1000, 0x3c, 0x6, 0x5f, 0x9},
    {1200, 0x35, 0x6, 0x36, 0x9}, {1500, 0x2e, 0x6, 0x36, 0x9}, {1700, 0x2a, 0x6, 0x36, 0x9},
    {2000, 0x27, 0x6, 0x36, 0x0}, {2100, 0x26, 0x6, 0x20, 0x0}, {2350, 0x23, 0x6, 0x20, 0x0},
    {2500, 0x22, 0x6, 0x20, 0x0}, {2600, 0x22, 0x6, 0x20, 0x0}, {2800, 0x21, 0x6, 0x20, 0x0},
    {3000, 0x20, 0x6, 0x20, 0x0}, {3300, 0x1e, 0x4, 0x13, 0x0}, {3500, 0x1e, 0x4, 0x13, 0x0},
    {4000, 0x1c, 0x4, 0x13, 0x0}, {4500, 0x1b, 0x4, 0xd, 0x0}, {5000, 0x1a, 0x4, 0xd, 0x0},
    {5500, 0x19, 0x4, 0xa, 0x0}, {6000, 0x19, 0x4, 0x7, 0x0}};

#define RATES (sizeof(rates) / sizeof(*rates))

static bool usable(const struct ArtIo *io) { return io && io->read32 && io->write32 && io->pause && io->polls; }

static void load(const struct ArtIo *io, uint32_t base, const struct Setting *settings, unsigned count, bool on,
                 void (*sleep_us)(void *, uint32_t))
{
    for (unsigned i = 0; i < count; ++i) {
        art_put(io, base + settings[i].offset, on ? settings[i].value : 0);
        if (settings[i].rest) sleep_us(io->context, settings[i].rest);
    }
}
#define LOAD(io, base, table, on) load(io, base, table, sizeof(table) / sizeof(*(table)), on, sleep_us)

// Settings that change with the rate. Revision 2.5.0-1 differs at two rates.
static void load_rate(const struct ArtIo *io, uint32_t trio, const struct Rate *r, bool newer, uint16_t settle)
{
    newer = newer && (r->msps == 3000 || r->msps == 3500);
    art_put(io, trio + 0x68, 0xf1);
    art_put(io, trio + 0x6c, newer ? 0x8 : 0x1a);
    art_put(io, trio + 0x70, newer ? 0x3 : 0x2);
    art_put(io, trio + 0x74, newer ? 0x3 : r->filter);
    art_put(io, trio + 0x78, r->recovery);
    art_put(io, trio + 0x88, 0x50);
    art_put(io, trio + 0x8c, newer ? 0x1 : 0x23);
    art_put(io, trio + 0x90, 0x2);
    art_put(io, trio + 0xc, settle & 0xff);
    art_put(io, trio + 0x8, settle >> 8);
    art_put(io, trio + 0x10, 0x0);
    art_put(io, trio + 0x14, r->last);
}

static void hold(const struct ArtIo *io, void (*sleep_us)(void *, uint32_t))
{
    art_put(io, RESET, HELD);
    sleep_us(io->context, 20);
}

bool art_csiphy_start(const struct ArtIo *io, const struct ArtCsiLink *link, uint32_t kbps, uint16_t settle,
                         void (*sleep_us)(void *, uint32_t))
{
    if (!usable(io) || !link || !sleep_us || link->source >= PHYS) return false;
    const uint32_t lanes = art_csi_lanes(link);
    unsigned rate = 0;
    if (link->cphy) while (rate < RATES && kbps > rates[rate].msps*2280u) ++rate;
    // Without lane 0 the clock of D-PHY arrives on lane 3, which is not covered.
    if (!lanes || (link->cphy ? !kbps || rate == RATES : settle > UINT8_MAX || !(lanes & 1))) return false;
    if (!settle) settle = link->cphy ? rates[rate].settle : ART_CSIPHY_SETTLE;

    hold(io, sleep_us);
    if (!art_reaches(io, REFERENCE, REFERENCE_UP, REFERENCE_UP)) return false;
    LOAD(io, 0, common, true);
    uint32_t enabled = link->cphy ? 0 : CLOCK_ENABLE;
    for (unsigned i = 0; i < 4; ++i) if (lanes & 1u << i) enabled |= 1u << (2*i + link->cphy);
    if (!art_set(io, LANES, enabled)) return false;
    for (unsigned i = 0; i < 4; ++i) {
        const uint32_t lane = LANE_STRIDE*i + (link->cphy ? TRIO : 0);
        if (!(lanes & 1u << i)) continue;
        if (link->cphy) {
            LOAD(io, lane, cphy_lane, true);
            load_rate(io, lane, &rates[rate], NEWER >> link->source & 1, settle);
        } else {
            LOAD(io, lane, dphy_lane, true);
            art_put(io, lane + SETTLE, settle);
        }
    }
    if (!link->cphy) {
        // The clock lane takes the settings of a data lane and some of its own.
        LOAD(io, CLOCK_LANE, dphy_lane, true);
        art_put(io, CLOCK_LANE + SETTLE, settle);
        LOAD(io, CLOCK_LANE, dphy_clock, true);
    }
    LOAD(io, 0, masks, true);
    if (link->cphy) art_put(io, CPHY_RELEASE, CPHY_RELEASED);
    art_put(io, RESET, link->cphy ? RUN_CPHY : RUN_DPHY);
    sleep_us(io->context, 10);
    return art_reaches(io, REFERENCE, REFERENCE_UP, REFERENCE_UP) && art_get(io, LANES) == enabled;
}

bool art_csiphy_stop(const struct ArtIo *io, void (*sleep_us)(void *, uint32_t))
{
    if (!usable(io) || !sleep_us) return false;
    LOAD(io, 0, common, false);
    const bool off = art_set(io, LANES, 0);
    LOAD(io, 0, masks, false);
    hold(io, sleep_us);
    return off && art_get(io, LANES) == 0;
}

bool art_camera_path(const struct ArtIo *io, unsigned camera, uint32_t parts, bool always_on)
{
    return usable(io) && camera < CAMERAS && parts && !(parts & ~(uint32_t)(ART_CAMERA_PHY | ART_CAMERA_MCLK)) &&
           art_change(io, MAIN_PATH + 4*camera, parts, always_on ? parts : 0);
}
