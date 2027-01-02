// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include <string.h>
#include "bridge.h"
#include "ArtLinks/RadioBoot.h"

static uint32_t window = 0x40000000;   // of the shared memory

static uint32_t read_memory(void *context, uint32_t offset)
{
    require(context == &window);
    return read32(&cookie, window + offset);
}

static void write_memory(void *context, uint32_t offset, uint32_t value)
{
    require(context == &window);
    write32(&cookie, window + offset, value);
}

static uint64_t wide(void)
{
    const uint64_t high = number();
    return high << 32 | number();
}

static struct ArtRadioBoot boot;

static struct ArtRadioAccess access_to(uint64_t address, uint64_t start, uint64_t end, uint32_t bytes)
{
    return (struct ArtRadioAccess){
        .chip = bridge(1), .chip_bytes = bytes, .memory = {&window, read_memory, write_memory, pause_once, 1},
        .address = address, .start = start, .end = end
    };
}

// None of these may touch the hardware.
static void arguments(void)
{
    const struct ArtRadioImage image = {.bytes = 0x1000, .loader_bytes = 0x1000};
    struct ArtRadioAccess a = access_to(0x1000, 0, 0x100000, 0x200000);
    struct ArtRadioChip chip;
    const struct ArtIo io = bridge(1);
    require(art_radio_step(0) == ART_RADIO_OFF && art_radio_step(&boot) == ART_RADIO_OFF);
    require(!art_radio_chip(0, &chip) && !art_radio_chip(&io, 0));
    require(!art_radio_boot(0, &a, &image, 0x10000) && !art_radio_boot(&boot, 0, &image, 0x10000));
    require(!art_radio_boot(&boot, &a, 0, 0x10000));
    for (unsigned i = 0; i < 4; ++i) {
        const struct ArtIo bad = incomplete(i);
        require(!art_radio_chip(&bad, &chip));
        a = access_to(0x1000, 0, 0x100000, 0x200000);
        a.chip = bad;
        require(!art_radio_boot(&boot, &a, &image, 0x10000));
        a = access_to(0x1000, 0, 0x100000, 0x200000);
        a.memory = bad;
        require(!art_radio_boot(&boot, &a, &image, 0x10000));
    }
    memset(&boot, 0, sizeof(boot));
}

int main(void)
{
    arguments();
    char op;
    while (scanf(" %c", &op) == 1) {
        if (op == 'c') {
            struct ArtRadioChip chip = {0};
            const struct ArtIo io = bridge(1);
            const bool ok = art_radio_chip(&io, &chip);
            printf("= %x %x %x %x %x\n", ok, chip.family, chip.number, chip.major, chip.minor);
        } else if (op == 'b') {
            const uint64_t address = wide(), start = wide(), end = wide(), file = wide();
            const uint32_t window_bytes = number();
            struct ArtRadioImage image = {0};
            image.bytes = number();
            image.loader_bytes = number();
            image.main = number();
            const struct ArtRadioAccess a = access_to(address, start, end, window_bytes);
            printf("= %x %x\n", art_radio_boot(&boot, &a, &image, file), boot.stage);
        } else if (op == 's') {
            const enum ArtRadioStage stage = art_radio_step(&boot);
            require(stage == boot.stage);
            printf("= %x %x %x %x %x %x\n", stage, boot.last, boot.errors[0], boot.errors[1], boot.errors[2],
                   boot.errors[3]);
        } else {   // the chip lost its power
            memset(&boot, 0, sizeof(boot));
            puts("=");
        }
        fflush(stdout);
    }
    return 0;
}
