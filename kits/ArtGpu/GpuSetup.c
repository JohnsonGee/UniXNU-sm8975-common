// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtGpu/GpuSetup.h"

// The vendor counts registers in words from the start of the GPU.
#define R(word) ((uint32_t)(word) * 4)
#define COUNT(list) (sizeof(list) / sizeof((list)[0]))

// Some numbers stand for one register per pipe. PIPE selects it.
enum { NONE, BR, BV, LPAC, AQE0, AQE1, DDE_BR, DDE_BV, PIPES };
enum { ALONE = 1 << NONE, FRONT = 1 << BV, BACK = 1 << BR, BOTH = FRONT | BACK };
enum {
    PIPE = R(0x81c), PROTECT = R(0x850), PROTECT_CONTROL = R(0x84e), PROTECT_LAST = R(0x8af), PRIVILEGE = R(0x84d),
    FAULT_MASK = R(0x8b4), EVENT_MASK = R(0x8b8), SHARED_EVENT_MASK = R(0x8b6),
    PROTECT_LAST_INDEX = 0x3f, SLICE_BYTES = 0x600000, TILE_MEMORY = 0x4000000, TILE_PROTECTION = 0x12000000,
    SLICES = R(0x27887), FUSES = R(0x27c00), LPAC_FUSE = 1 << 1, BUS_TIMEOUT = R(0x27810),
    LOAD_SELECT = R(0x1fc40), LOAD_COUNT = R(0x1fc10), LOAD_MASK = R(0x23b0e), GATING = R(0x23b09),
    GATING_HOLD = R(0x9a), GATING_LOAD = R(0x9b), GATING_START = R(0x9c), GATING_STATE = R(0x9f)
};

struct Fixed { uint32_t value; uint16_t word; uint8_t pipes; };
static const struct Fixed FIXED[] = {
    {0x00000101, 0x814, ALONE}, {0x00000001, 0x84a, ALONE}, {0x01000800, 0x8702, BOTH}, {0x00200000, 0x8600, BOTH},
    {0x00000001, 0x9e0a, BOTH}, {0x10010000, 0x9e0d, BOTH}, {0x00000002, 0x9e64, BOTH}, {0x00000803, 0x9e50, BOTH},
    {0x00000200, 0x9f20, BOTH}, {0x00400000, 0x9e22, BOTH}, {0x00500050, 0x9e23, BOTH}, {0x50000000, 0x9f23, BOTH},
    {0x00000068, 0x8e07, BACK}, {0x00000600, 0x8e06, BACK}, {0x00020000, 0x8e04, BOTH}, {TILE_PROTECTION, 0x8e09, BACK},
    {0x00000060, 0x8e01, BOTH}, {0x00000007, 0x8f01, BACK}, {0x00004000, 0x8f02, BACK}, {0x00000001, 0x440, ALONE},
    {0x00000001, 0x5ec, ALONE}, {0x00000001, 0x500, ALONE}, {0x70809060, 0x7d, ALONE}, {0x30000000, 0x7e, ALONE},
    {0x00000030, 0x10, ALONE}, {0x00000030, 0x11, ALONE}, {0x22122212, 0x8, ALONE}, {0x00000040, 0x9d, ALONE},
    {0x01000000, 0xae03, ALONE}, {0x00820800, 0xae09, ALONE}, {0x00300000, 0xae0a, ALONE}, {0x00000008, 0xae14, ALONE},
    {0x0000003f, 0xae0f, ALONE}, {0x04000000, 0xae6c, ALONE}, {0x00020000, 0xae73, ALONE}, {0x00000002, 0xae76, ALONE},
    {0x00000080, 0xae6b, ALONE}, {0x0001ff00, 0xae6d, ALONE}, {0x00000024, 0xae0e, ALONE}, {0x10100000, 0xb600, ALONE},
    {0x00000720, 0xb602, ALONE}, {0x80080000, 0xe01, ALONE}, {0x00001000, 0xf01, ALONE}, {0x80000000, 0xe15, ALONE},
    {0x01410000, 0xe16, ALONE}, {0x00000800, 0xf02, ALONE}, {0x010240e0, 0xe12, ALONE}, {0x00000020, 0xe10, ALONE},
    {0x00008000, 0xa600, BOTH}, {0x00500050, 0xa639, BOTH}, {0x00600060, 0xa63a, BOTH}, {0x00200020, 0xa63b, BOTH},
    {0x00080020, 0xa63c, BOTH}, {0x00000001, 0x9741, BOTH}, {0x00080004, 0xdf8, ALONE}
};

// Cubic filter, from 0xb607
static const uint32_t FILTER[] = {
    0x3fe05ff4, 0x3fa0ebee, 0x3f5193ed, 0x3f0243f0, 0x00000000, 0x3fd093e8, 0x3f4133dc, 0x3ea1dfdb, 0x3e0283e0, 0x0000ac2b,
    0x0000f01d, 0x00114412, 0x0021980a, 0x0051ec05, 0x0000380e, 0x3ff09001, 0x3fc10bfa, 0x3f9193f7, 0x3f7227f7
};

// Registers that commands from user space cannot write, or not even read. The
// last entry goes into the last place and the hardware extends it to the end.
#define WRITE(first, last) ((uint32_t)((last) - (first)) << 18 | (first))
#define READ(first, last) (1u << 31 | WRITE(first, last))
static const uint32_t PROTECTED[] = {
    WRITE(0x8, 0x3a3), WRITE(0x3b4, 0x43f), READ(0x440, 0x45f), WRITE(0x580, 0x5df), READ(0x5e0, 0x6ff),
    WRITE(0x74a, 0x74f), WRITE(0x759, 0x774), READ(0x775, 0x77f), WRITE(0x789, 0x789), WRITE(0x78c, 0x79f),
    READ(0x800, 0x829), READ(0x837, 0x8e6), WRITE(0x8e7, 0x9b0), READ(0x8ec, 0x9af), READ(0x9b1, 0xc01),
    READ(0xc07, 0xc0f), WRITE(0xce0, 0xce1), WRITE(0xdf0, 0xdf0), READ(0xdf1, 0xdf1), READ(0xdf5, 0xdf8),
    WRITE(0xdf9, 0xe00), READ(0xe01, 0xe01), READ(0xe03, 0x2e02), READ(0x3c00, 0x3cc5), WRITE(0x3cc6, 0x3cff),
    READ(0x3d00, 0x5cff), READ(0x8600, 0x87ff), READ(0x8e00, 0x8eff), WRITE(0x8f00, 0x8f00), READ(0x8f01, 0x90bf),
    READ(0x9600, 0x97ff), WRITE(0x981a, 0x9aff), READ(0x9e00, 0x9fff), READ(0xa600, 0xa7ff), READ(0xa82e, 0xa82e),
    READ(0xae00, 0xae00), READ(0xae02, 0xae06), READ(0xae08, 0xae0e), READ(0xae10, 0xaecf), WRITE(0xaed0, 0xaeff),
    READ(0xaf00, 0xb17f), READ(0xb600, 0xd5ff), READ(0xdc00, 0xfbff), WRITE(0xfc00, 0x11bff), READ(0x18400, 0x1843f),
    WRITE(0x18440, 0x1857f), READ(0x18580, 0x1a57f), READ(0x1ac00, 0x1cbff), READ(0x1cc00, 0x1ebff),
    READ(0x1f400, 0x1f877), WRITE(0x1f878, 0x1fd7f), READ(0x1f930, 0x1fc59), READ(0x1fd80, 0x21d7f),
    READ(0x27800, 0x2787f), WRITE(0x27880, 0x27c05), READ(0x27882, 0x278b7), READ(0x27c06, 0x27c06)
};
enum { RANGES = COUNT(PROTECTED) };

struct Gpu { struct ArtIo io; uint32_t rest, pipe; };

static uint32_t get(const struct Gpu *g, uint32_t offset) { return art_get(&g->io, offset); }
static void put(const struct Gpu *g, uint32_t offset, uint32_t value) { art_put(&g->io, offset, value); }

static void wide(const struct Gpu *g, uint32_t word, uint64_t value)
{
    put(g, R(word), (uint32_t)value);
    put(g, R(word) + 4, (uint32_t)(value >> 32));
}

static void use(struct Gpu *g, uint32_t pipe)
{
    if (g->pipe == pipe) return;
    put(g, PIPE, pipe);
    g->pipe = pipe;
}

static void in_pipe(struct Gpu *g, unsigned pipe, uint32_t offset, uint32_t value)
{
    use(g, (uint32_t)pipe << 12);
    put(g, offset, value);
}

static bool open(struct Gpu *g, const struct ArtIo *io, uint32_t slices)
{
    if (!art_io_bind(&g->io, io) || !slices) return false;
    g->rest = (uint32_t)__builtin_ctz(slices) << 16;
    g->pipe = UINT32_MAX;
    return true;
}

static uint32_t place(unsigned range) { return PROTECT + 4 * (range == RANGES - 1 ? PROTECT_LAST_INDEX : range); }

static void addresses(const struct Gpu *g, bool lpac)
{
    const uint64_t trap = UINT64_C(0x1fffffffff000);
    put(g, R(0x19e), UINT32_MAX);
    wide(g, 0xf08, TILE_MEMORY);
    wide(g, 0xae10, TILE_MEMORY);
    if (lpac) {
        wide(g, 0xf0a, TILE_MEMORY);
        wide(g, 0xae12, TILE_MEMORY);
    }
    wide(g, 0xe08, trap);
    wide(g, 0xe06, trap);
    wide(g, 0xf06, trap);
    wide(g, 0xf04, trap);
}

// Layout of compressed images, equal to the one of the display
static void compression(struct Gpu *g)
{
    in_pipe(g, BV, R(0x8700), 0x60);
    in_pipe(g, BR, R(0x8700), 0x60);
    in_pipe(g, BR, R(0x8e08), 0x46);
    in_pipe(g, BR, R(0x8f00), 0x28040);
    use(g, g->rest);
    put(g, R(0xae02), 0x26);
    put(g, R(0xb604), 0x6);
    for (unsigned i = 0; i < COUNT(FILTER); ++i) put(g, R(0xb607 + i), FILTER[i]);
    put(g, R(0xe11), 0x81);
}

static void fixed(struct Gpu *g)
{
    for (unsigned pipe = NONE; pipe <= BV; ++pipe)
        for (unsigned i = 0; i < COUNT(FIXED); ++i)
            if (FIXED[i].pipes >> pipe & 1) in_pipe(g, pipe, R(FIXED[i].word), FIXED[i].value);
    use(g, g->rest);
}

static void watch(struct Gpu *g)
{
    put(g, R(0x2f), 0x40cfffff);   // a hang is reported after this many cycles
    put(g, R(0x58f), 0x40000000);
    in_pipe(g, BR, R(0x8e50), 1);
    // The GMU counts the load.
    put(g, LOAD_MASK, 0xff000000);
    put(g, LOAD_SELECT, (get(g, LOAD_SELECT) & ~0xffu) | 0x20);
    put(g, LOAD_COUNT, 1);
}

static bool protect(struct Gpu *g, bool lpac)
{
    const unsigned last = lpac ? LPAC : BV;
    for (unsigned pipe = BR; pipe <= last; ++pipe) in_pipe(g, pipe, PROTECT_CONTROL, 0xffff000b);
    use(g, g->rest);
    for (unsigned i = 0; i < RANGES; ++i) put(g, place(i), PROTECTED[i]);
    for (unsigned pipe = BR; pipe <= last; ++pipe) in_pipe(g, pipe, PROTECT_LAST, PROTECTED[RANGES - 1]);
    use(g, g->rest);
    bool same = true;
    for (unsigned i = 0; i < RANGES; ++i) same &= get(g, place(i)) == PROTECTED[i];
    for (unsigned pipe = BR; pipe <= last; ++pipe) {
        use(g, (uint32_t)pipe << 12);
        same &= get(g, PROTECT_CONTROL) == 0xffff000b && get(g, PROTECT_LAST) == PROTECTED[RANGES - 1];
    }
    return same;
}

static void command_processor(struct Gpu *g)
{
    for (unsigned pipe = BR; pipe < PIPES; ++pipe) {
        in_pipe(g, pipe, PRIVILEGE, pipe == BR ? 0x6f : 0xf);
        put(g, EVENT_MASK, pipe == BV ? 0x7683f7f : 0x7e83f7f);
        put(g, FAULT_MASK, 0x77f);
    }
    use(g, g->rest);
    put(g, SHARED_EVENT_MASK, 0x7f007f);
    // No addresses for protected video, where other commands could not go. The vendor
    // sets 4 GiB from 0xf0000000 aside.
    put(g, R(0xf803), 0);
    wide(g, 0xf800, 0);
    put(g, R(0xf802), 0);
}

static bool gate(const struct Gpu *g)
{
    put(g, GATING, 0x2220000);
    put(g, GATING + 4, 0x110111);
    put(g, GATING + 8, 0x55555);
    put(g, GATING_HOLD, 1);
    put(g, GATING_LOAD, 1);
    put(g, GATING_START, 1);
    if (!art_reaches(&g->io, GATING_STATE, 1, 1)) return false;
    put(g, GATING_HOLD, 0);
    return true;
}

bool art_gpu_configure(const struct ArtIo *io, struct ArtGpuParts *parts)
{
    struct Gpu g;
    if (!parts || !open(&g, io, 1)) return false;
    const uint32_t slices = get(&g, SLICES), fuses = get(&g, FUSES);
    if (slices == UINT32_MAX || fuses == UINT32_MAX || !open(&g, io, slices & 0xf)) return false;
    const bool lpac = fuses & LPAC_FUSE;
    // An access that the GPU does not answer ends after 874 us instead of never.
    for (unsigned i = 0; i < 5; ++i) put(&g, BUS_TIMEOUT + 4 * i, i < 4 ? 0x1310 : 0x1311);
    use(&g, g.rest);
    addresses(&g, lpac);
    put(&g, LOAD_SELECT + 4, 4);
    compression(&g);
    fixed(&g);
    watch(&g);
    if (!protect(&g, lpac)) return false;
    command_processor(&g);
    if (!gate(&g)) return false;
    parts->slices = slices & 0xf;
    parts->tile_memory = (uint32_t)__builtin_popcount(slices & 0xf) * SLICE_BYTES;
    parts->lpac = lpac;
    return true;
}

// The list has a header with three counts, then pairs of register and value for
// two occasions, then triples with the pipe in front. The ranges follow the first
// pairs.
static const uint16_t RESTORED[] = {
    0x8b6, 0x440, 0x58f, 0x5ec, 0x500, 0xae03, 0xae09, 0xae0a, 0xae14, 0xae6c, 0xae73, 0xae76, 0xae12, 0xae13, 0xae02,
    0xae0f, 0xae0e
};
static const uint16_t SWITCHED[] = {
    0x8f00, 0xae10, 0xae11, 0xae6b, 0xae6d, 0x84a, 0xb606, 0xb607, 0xb608, 0xb609, 0xb60a, 0xb60b, 0xb60c, 0xb60d, 0xb60e,
    0xb60f, 0xb610, 0xb611, 0xb612, 0xb613, 0xb614, 0xb615, 0xb616, 0xb617, 0xb618, 0xb619, 0xb600, 0xb602, 0xb604, 0xe01,
    0xf01, 0xe16, 0xf02, 0xf08, 0xf09, 0xf0a, 0xf0b, 0xf06, 0xf07, 0xf04, 0xf05, 0xe11, 0xe15, 0xe12, 0xe08, 0xe09, 0xe10,
    0xe06, 0xe07, 0xdf8
};
static const struct { uint16_t word; uint8_t pipes; } PIPED[] = {
    {0x8b4, 0xfe}, {0x8b8, 0xfe}, {0x84e, 0xe}, {0x8af, 0xe}, {0x8702, BOTH}, {0x8600, BOTH}, {0x8700, BOTH}, {0x9e0a, BOTH},
    {0x9e0d, BOTH}, {0x9e64, BOTH}, {0x9e50, BOTH}, {0x9f20, BOTH}, {0x9e22, BOTH}, {0x9e23, BOTH}, {0x9f23, BOTH},
    {0x8e07, BACK}, {0x8e06, BACK}, {0x8e08, BACK}, {0x8f00, BACK}, {0x8e50, BACK}, {0x8e04, BOTH}, {0x8e01, BOTH},
    {0x8f01, BACK}, {0x8f02, BACK}, {0x8e09, BACK}, {0x8e0a, BACK}, {0xa600, BOTH}, {0xa639, BOTH}, {0xa63a, BOTH},
    {0xa63b, BOTH}, {0xa63c, BOTH}, {0x9741, BOTH}
};

static volatile uint32_t *pair(const struct Gpu *g, volatile uint32_t *to, uint32_t offset)
{
    to[0] = offset / 4;
    to[1] = get(g, offset);
    return to + 2;
}

bool art_gpu_record(const struct ArtIo *io, const struct ArtGpuParts *parts, volatile uint32_t *list)
{
    struct Gpu g;
    if (!parts || !list || !open(&g, io, parts->slices)) return false;
    volatile uint32_t *to = list + 4;
    in_pipe(&g, BR, R(0x8e09), TILE_PROTECTION);
    use(&g, g.rest);
    for (unsigned i = 0; i < COUNT(RESTORED); ++i) to = pair(&g, to, R(RESTORED[i]));
    for (unsigned i = 0; i < RANGES; ++i) to = pair(&g, to, place(i));
    for (unsigned i = 0; i < COUNT(SWITCHED); ++i) to = pair(&g, to, R(SWITCHED[i]));
    uint32_t piped = 0;
    for (unsigned pipe = BR; pipe < PIPES; ++pipe)
        for (unsigned i = 0; i < COUNT(PIPED); ++i) {
            if (!(PIPED[i].pipes >> pipe & 1)) continue;
            use(&g, (uint32_t)pipe << 12 | g.rest);
            *to++ = (uint32_t)pipe << 12;
            to = pair(&g, to, R(PIPED[i].word));
            ++piped;
        }
    use(&g, g.rest);
    for (unsigned i = 0; i < 3; ++i) list[i] = 0;
    list[3] = (uint32_t)(COUNT(RESTORED) + RANGES) | (uint32_t)COUNT(SWITCHED) << 8 | piped << 16;
    return true;
}
