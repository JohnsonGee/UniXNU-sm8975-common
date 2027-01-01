// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include <string.h>
#include "bridge.h"
#include "ArtGpu/Gmu.h"
#include "ArtGpu/GmuImage.h"

// Memory of the GMU, shared by all calls. The simulated device names its pages.
enum { PAGES = 24, PAGE_WORDS = ART_GMU_PAGE / 4 };
static _Alignas(ART_GMU_PAGE) uint32_t pool[PAGES * PAGE_WORDS];

// The mailbox lies behind the registers: the number of a message, its words and its answer.
enum { MAIL = 0x100000, MAIL_WORD = MAIL + 4, MAIL_ANSWER = MAIL + 8 };
static int sender;

static bool send(void *context, uint32_t id, const uint32_t *payload, uint32_t words)
{
    require(context == &sender && (payload || !words));
    write32(&cookie, MAIL, id);
    for (uint32_t i = 0; i < words; ++i) write32(&cookie, MAIL_WORD, payload[i]);
    return read32(&cookie, MAIL_ANSWER);
}

// Exactly as large as the input, so that the sanitizer sees any read behind it.
static uint8_t *bytes_of(uint32_t count)
{
    uint8_t *data = malloc(count ? count : 1);
    for (uint32_t i = 0; i < count; ++i) data[i] = (uint8_t)number();
    return data;
}

static void spans(const struct ArtGmuSpan *list, unsigned count, unsigned limit)
{
    printf(" %x", count);
    for (unsigned i = 0; i < limit; ++i)
        if (i < count) printf(" %x %x %x", list[i].address, list[i].bytes, list[i].offset);
        else require(!list[i].address && !list[i].bytes && !list[i].offset);
}

static void parse(void)
{
    const uint32_t count = number();
    uint8_t *file = bytes_of(count);
    struct ArtGmuImage image, before;
    memset(&image, 0xa5, sizeof(image));
    memcpy(&before, &image, sizeof(image));
    const bool ok = art_gmu_parse(file, count, &image);
    require(ok || !memcmp(&before, &image, sizeof(image)));
    printf("= %x", ok);
    if (ok) {
        printf(" %x %x %x", image.core, image.power, image.messages);
        spans(image.span, image.spans, ART_GMU_SPANS);
        spans(image.block, image.blocks, ART_GMU_BLOCKS);
    }
    putchar('\n');
    free(file);
}

static unsigned points(struct ArtGmuPoint **list)
{
    const unsigned count = number();
    *list = malloc((count ? count : 1) * sizeof(**list));
    for (unsigned i = 0; i < count; ++i) {
        (*list)[i].khz = number();
        (*list)[i].level = (uint16_t)number();
    }
    return count;
}

static void build(struct ArtGmuPower *power)
{
    struct ArtGmuSupply supply;
    const uint32_t size = number();
    uint8_t *db = bytes_of(size);
    struct ArtGmuPoint *gpu, *gmu;
    const unsigned gpus = points(&gpu), gmus = points(&gmu), count = number();
    uint32_t *rates = malloc((count ? count : 1) * sizeof(*rates));
    for (unsigned i = 0; i < count; ++i) rates[i] = number();
    struct ArtGmuPower before;
    memset(power, 0xa5, sizeof(*power));
    memcpy(&before, power, sizeof(before));
    const enum ArtDbStatus status = art_gmu_supply(db, size, &supply);
    const bool ok = !status && art_gmu_power(&supply, gpu, gpus, gmu, gmus, rates, count, power);
    require(ok || !memcmp(&before, power, sizeof(before)));
    printf("= %x %x", status, ok);
    if (ok) {
        printf(" %x %x %x", power->levels, power->rate_count, power->point_words);
        for (unsigned i = 0; i < ART_GMU_POINT_WORDS; ++i)
            if (i < power->point_words) printf(" %x", power->points[i]);
            else require(!power->points[i]);
        for (unsigned i = 0; i < ART_GMU_RATE_WORDS; ++i) printf(" %x", power->rates[i]);
    }
    putchar('\n');
    free(rates);
    free(gmu);
    free(gpu);
    free(db);
}

static struct ArtGmuMemory region(void)
{
    struct ArtGmuMemory m;
    const uint32_t word = number();
    m.cpu = word == UINT32_MAX ? 0 : pool + word;
    m.address = number();
    m.bytes = number();
    return m;
}

static bool load(struct ArtGmu *gmu)
{
    struct ArtGmuSetup setup = {0};
    setup.queues = number();
    setup.log = region();
    setup.memories = number();
    struct ArtGmuMemory *memory = malloc((setup.memories ? setup.memories : 1) * sizeof(*memory));
    for (unsigned i = 0; i < setup.memories; ++i) memory[i] = region();
    setup.memory = memory;
    setup.bytes = number();
    uint8_t *file = bytes_of((uint32_t)setup.bytes);
    setup.file = file;
    const bool ok = art_gmu_load(gmu, &setup);
    free(file);
    free(memory);
    return ok;
}

static void refuses_all(struct ArtGmu *gmu)
{
    static struct ArtGmuPower power;
    const struct ArtGmuSetup setup = {0};
    require(!art_gmu_load(gmu, &setup) && !art_gmu_load(gmu, 0) && !art_gmu_start(gmu));
    require(!art_gmu_begin(gmu, &power, 1, 1) && !art_gmu_begin(gmu, 0, 1, 1) && !art_gmu_vote(gmu, 1, 1));
    require(!art_gmu_hold(gmu) && !art_gmu_healthy(gmu) && art_gmu_stop(gmu) == ART_GMU_STOPPED);
    art_gmu_release(gmu);
    art_gmu_notify(gmu);
}

static void arguments(void)
{
    static struct ArtGmu gmu;
    static struct ArtGmuSupply supply;
    static struct ArtGmuPower power;
    struct ArtGmuImage image;
    const struct ArtGmuPoint point = {1, 1};
    const uint32_t rates[2] = {0, 1};
    const uint8_t file[1] = {0};
    const struct ArtIo io = bridge(1);
    refuses_all(0);
    refuses_all(&gmu);
    require(!art_gmu_open(0, &io, send, &sender) && !art_gmu_open(&gmu, 0, send, &sender));
    require(!art_gmu_open(&gmu, &io, 0, &sender));
    for (unsigned i = 0; i < 4; ++i) {
        const struct ArtIo bad = incomplete(i);
        require(art_gmu_open(&gmu, &io, send, &sender) && !art_gmu_open(&gmu, &bad, send, &sender));
        refuses_all(&gmu);
    }
    require(art_gmu_open(&gmu, &io, send, &sender));
    refuses_all(&gmu);
    require(!art_gmu_parse(0, 1, &image) && !art_gmu_parse(file, 1, 0) && !art_gmu_parse(file, 0, &image));
    require(!art_gmu_parse(file, (1 << 24) + 1, &image));
    require(art_gmu_supply(0, 0, &supply) == ART_DB_ARGUMENT && art_gmu_supply(file, 1, 0) == ART_DB_ARGUMENT);
    require(!art_gmu_power(0, &point, 1, &point, 1, rates, 2, &power) &&
            !art_gmu_power(&supply, 0, 1, &point, 1, rates, 2, &power) &&
            !art_gmu_power(&supply, &point, 1, 0, 1, rates, 2, &power) &&
            !art_gmu_power(&supply, &point, 1, &point, 1, 0, 2, &power) &&
            !art_gmu_power(&supply, &point, 1, &point, 1, rates, 2, 0) &&
            !art_gmu_power(&supply, &point, 1, &point, 1, rates, 2, &power));
}

int main(void)
{
    arguments();
    static struct ArtGmu gmu;
    static struct ArtGmuPower power;
    char op;
    while (scanf(" %c", &op) == 1) {
        uint32_t result = 0;
        if (op == 'i') {
            parse();
            fflush(stdout);
            continue;
        } else if (op == 'p') {
            build(&power);
            fflush(stdout);
            continue;
        } else if (op == 'd') {
            const uint32_t word = number(), count = number();
            putchar('=');
            for (uint32_t i = 0; i < count; ++i) printf(" %x", pool[word + i]);
            putchar('\n');
            fflush(stdout);
            continue;
        } else if (op == 'w') {
            // The firmware stores something.
            const uint32_t word = number();
            pool[word] = number();
        } else if (op == 'o') {
            const struct ArtIo io = bridge(number());
            if (gmu.state < 2) memset(pool, 0xa5, sizeof(pool));
            result = art_gmu_open(&gmu, &io, send, &sender);
        } else if (op == 'O') {
            const struct ArtIo io = incomplete(0);
            result = art_gmu_open(&gmu, &io, send, &sender);
        } else if (op == 'l') {
            result = load(&gmu);
        } else if (op == 's') {
            result = art_gmu_start(&gmu);
        } else if (op == 'b') {
            const unsigned level = number(), rate = number();
            result = art_gmu_begin(&gmu, &power, level, rate);
        } else if (op == 'B') {
            // Tables that the kit did not build
            struct ArtGmuPower odd = power;
            const unsigned field = number(), value = number();
            if (field == 0) odd.levels = (uint8_t)value;
            if (field == 1) odd.rate_count = (uint8_t)value;
            if (field == 2) odd.point_words = (uint16_t)value;
            result = art_gmu_begin(&gmu, &odd, 1, 1);
        } else if (op == 'v') {
            const unsigned level = number(), rate = number();
            result = art_gmu_vote(&gmu, level, rate);
        } else if (op == 'h') {
            result = art_gmu_hold(&gmu);
        } else if (op == 'u') {
            art_gmu_release(&gmu);
        } else if (op == 'n') {
            art_gmu_notify(&gmu);
        } else if (op == 'c') {
            result = art_gmu_healthy(&gmu);
        } else if (op == 'x') {
            result = art_gmu_stop(&gmu);
        } else {
            abort();
        }
        printf("= %x %x\n", result, gmu.faults);
        fflush(stdout);
    }
    return 0;
}
