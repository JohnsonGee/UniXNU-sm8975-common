#include "ArtPower/Qup.h"

enum {
    NOC_STATE = 7 << 28, NOC_ON = 2 << 28, HARDWARE_GATED = 1 << 1,
    // From the branch of an engine to its root clock and level tables
    ROOT = 0x10,
    LEVEL_CONTROL = ROOT + 0x14, LEVEL_CONFIG = ROOT + 0x1c, LEVEL_M = ROOT + 0x5c, LEVEL_N = ROOT + 0x9c,
    LEVELS = 8, DIVIDER_MAX = 0xfff
};

static const uint32_t CLOCK_OFF = 1u << 31;
// The application processor's vote registers also hold votes for other clocks.
static const struct {
    uint32_t votes, shared;
    uint32_t bus[2];   // memory and register side of the wrapper
    uint32_t core[2];  // CORE and CORE_2X
} wrappers[] = {{0x52008, 0xfu << 18, {0x23140, 0x23144}, {0x23148, 0x2315c}},
                {0x52018, 0xfu << 22, {0x23548, 0x2354c}, {0x23550, 0x23564}},
                {0x52010, 0xfu, {0x23298, 0x2329c}, {0x232a0, 0x232b4}}};
static const struct { uint32_t branch, vote; uint8_t wrapper; } engines[ART_ENGINES] = {
    [ART_QUP4_SE0] = {0xa9004, 1u << 26, 1},
    [ART_QUP4_SE1] = {0xa9140, 1u << 27, 1},
    [ART_QUP1_SE3] = {0x18290, 1u << 25, 0},
    [ART_QUP2_SE4] = {0x1e504, 1u << 8, 2}};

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

bool art_qup_on(struct ArtQup *q, unsigned engine)
{
    if (!usable(q, engine)) return false;
    const struct ArtIo *io = &q->io;
    const unsigned w = engines[engine].wrapper;
    const uint32_t before = art_get(io, wrappers[w].votes), wanted = wrappers[w].shared | engines[engine].vote;
    if (before == UINT32_MAX) return false;
    if (art_set(io, wrappers[w].votes, before | wanted) && runs(io, wrappers[w].bus[0], true) &&
        runs(io, wrappers[w].bus[1], true) && runs(io, wrappers[w].core[0], false) &&
        runs(io, wrappers[w].core[1], false) && runs(io, engines[engine].branch, false)) {
        q->added[w] |= wanted & ~before;
        q->active |= 1u << engine;
        return true;
    }
    // Remember votes that cannot be withdrawn now. They must not pass for
    // firmware votes later.
    if (!art_set(io, wrappers[w].votes, before)) q->added[w] |= wanted & ~before;
    return false;
}

bool art_qup_off(struct ArtQup *q, unsigned engine)
{
    if (!usable(q, engine)) return false;
    const unsigned w = engines[engine].wrapper, active = q->active & ~(1u << engine);
    uint32_t drop = engines[engine].vote | wrappers[w].shared;
    for (unsigned i = 0; i < ART_ENGINES; ++i)
        if (active >> i & 1 && engines[i].wrapper == w) drop &= ~wrappers[w].shared;
    drop &= q->added[w];
    const uint32_t before = art_get(&q->io, wrappers[w].votes);
    if (before == UINT32_MAX || !art_set(&q->io, wrappers[w].votes, before & ~drop)) return false;
    q->added[w] &= ~drop;
    q->active = active;
    return true;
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
    const uint32_t base = engines[engine].branch, control = art_get(&q->io, base + LEVEL_CONTROL);
    // Without level control the selector in the serial engine has no effect.
    if (control == UINT32_MAX || !(control & 1)) return false;
    struct ArtQupRate best = {0, 0, 0};
    for (unsigned level = 0; level < LEVELS; ++level) {
        const uint32_t source = level_rate(&q->io, base, level);
        if (!source || source > ceiling_hz) continue;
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
