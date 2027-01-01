// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include "ArtPower/Qup.h"

static void arguments(void)
{
    struct ArtQup qup = {0};
    struct ArtQupRate rate;
    const struct ArtIo io = bridge(1);
    for (unsigned closed = 0; closed < 5; ++closed) {
        const struct ArtIo bad = incomplete(closed);
        // A failed open must also close an open instance.
        require(art_qup_open(&qup, &io) && !art_qup_open(&qup, closed < 4 ? &bad : 0));
        require(!art_qup_on(&qup, 0) && !art_qup_off(&qup, 0) &&
                !art_qup_rate(&qup, 0, 1, 1, 1, &rate));
    }
    require(!art_qup_open(0, &io) && !art_qup_on(0, 0) && !art_qup_off(0, 0) &&
            !art_qup_rate(0, 0, 1, 1, 1, &rate));
    require(art_qup_open(&qup, &io) && !art_qup_rate(&qup, 0, 1, 1, 1, 0));
}

int main(void)
{
    arguments();
    struct ArtQup qup = {0};
    char op;
    while (scanf(" %c", &op) == 1) {
        const uint32_t first = number();
        if (op == 'o') {
            const struct ArtIo io = bridge(first);
            printf("= %x\n", art_qup_open(&qup, &io));
        } else if (op == '+') {
            printf("= %x\n", art_qup_on(&qup, first));
        } else if (op == '-') {
            printf("= %x\n", art_qup_off(&qup, first));
        } else if (op == 'c') {
            printf("= %x\n", art_qup_ceiling(first, number()));
        } else if (op == 'f') {
            const uint32_t serial = number(), ceiling = number(), oversampling = number();
            struct ArtQupRate rate = {0xa5, 0xa5, 0xa5};
            const bool ok = art_qup_rate(&qup, first, serial, ceiling, oversampling, &rate);
            require(ok || (rate.level == 0xa5 && rate.source_hz == 0xa5 && rate.serial_hz == 0xa5));
            if (ok) printf("= 1 %x %x %x\n", rate.level, rate.source_hz, rate.serial_hz);
            else puts("= 0");
        } else {
            abort();
        }
        fflush(stdout);
    }
    return 0;
}
