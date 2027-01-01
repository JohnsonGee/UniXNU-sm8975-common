// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include "ArtLinks/I2c.h"

static void arguments(void)
{
    struct ArtI2c i2c = {0};
    const struct ArtIo io = bridge(1);
    uint8_t byte = 0;
    require(art_i2c_open(0, &io, 0) == ART_I2C_ARGUMENT && art_i2c_open(&i2c, &io, 8) == ART_I2C_ARGUMENT &&
            art_i2c_open(&i2c, 0, 0) == ART_I2C_ARGUMENT);
    for (unsigned i = 0; i < 4; ++i) {
        const struct ArtIo bad = incomplete(i);
        i2c.io = io;
        require(art_i2c_open(&i2c, &bad, 0) == ART_I2C_ARGUMENT);
        require(art_i2c_transfer(&i2c, 0x34, &byte, 1, 0, 0) == ART_I2C_CLOSED);
    }
    i2c.io = io;
    require(art_i2c_transfer(0, 0x34, &byte, 1, &byte, 1) == ART_I2C_ARGUMENT &&
            art_i2c_transfer(&i2c, 0x07, &byte, 1, &byte, 1) == ART_I2C_ARGUMENT &&
            art_i2c_transfer(&i2c, 0x78, &byte, 1, &byte, 1) == ART_I2C_ARGUMENT &&
            art_i2c_transfer(&i2c, 0x34, 0, 1, &byte, 1) == ART_I2C_ARGUMENT &&
            art_i2c_transfer(&i2c, 0x34, &byte, 1, 0, 1) == ART_I2C_ARGUMENT &&
            art_i2c_transfer(&i2c, 0x34, &byte, 0, &byte, 0) == ART_I2C_ARGUMENT &&
            art_i2c_transfer(&i2c, 0x34, &byte, 1 << 24, 0, 0) == ART_I2C_ARGUMENT &&
            art_i2c_transfer(&i2c, 0x34, 0, 0, &byte, 1 << 24) == ART_I2C_ARGUMENT);
}

int main(void)
{
    arguments();
    struct ArtI2c i2c = {0};
    char op;
    while (scanf(" %c", &op) == 1) {
        const uint32_t first = number(), second = number();
        if (op == 'z') {
            i2c = (struct ArtI2c){0};
            puts("=");
        } else if (op == 'o') {
            const struct ArtIo io = bridge(first);
            printf("= %x\n", art_i2c_open(&i2c, &io, (uint8_t)second));
        } else if (op == 't') {
            // Separate blocks of the exact size expose any access outside them.
            const uint32_t count = number();
            uint8_t *out = second ? malloc(second) : 0, *in = count ? malloc(count) : 0;
            for (uint32_t i = 0; i < second; ++i) out[i] = (uint8_t)number();
            printf("= %x", art_i2c_transfer(&i2c, (uint8_t)first, out, second, in, count));
            for (uint32_t i = 0; i < count; ++i) printf(" %x", in[i]);
            putchar('\n');
            free(out);
            free(in);
        } else {
            abort();
        }
        fflush(stdout);
    }
    return 0;
}
