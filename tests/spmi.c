// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include "ArtPower/Spmi.h"

static void arguments(void)
{
    static const struct ArtPmicPin pin = {3, 9, 2, 1};
    struct ArtSpmi spmi = {0};
    const struct ArtIo io = bridge(1);
    require(!art_spmi_open(0, &io) && !art_spmi_open(&spmi, 0));
    require(!art_pmic_pin_drive(0, &pin, true) && !art_pmic_pin_drive(&spmi, &pin, true));
    for (unsigned i = 0; i < 4; ++i) {
        const struct ArtIo bad = incomplete(i);
        spmi.channels = 1;
        require(!art_spmi_open(&spmi, &bad) && !art_pmic_pin_drive(&spmi, &pin, true));
    }
    // A bad request is refused without an access.
    spmi.channels = 1;
    static const struct ArtPmicPin bad[] = {{64, 9, 2, 1}, {3, 0, 2, 1}, {3, 19, 2, 1}, {3, 9, 2, 0}, {3, 9, 2, 4}};
    for (unsigned i = 0; i < sizeof(bad) / sizeof(*bad); ++i) require(!art_pmic_pin_drive(&spmi, &bad[i], true));
    require(!art_pmic_pin_drive(&spmi, 0, true));
}

int main(void)
{
    arguments();
    struct ArtSpmi spmi = {0};
    char op;
    while (scanf(" %c", &op) == 1) {
        const uint32_t first = number();
        bool ok;
        if (op == 'o') {
            const struct ArtIo io = bridge(first);
            ok = art_spmi_open(&spmi, &io);
        } else if (op == 'd') {
            struct ArtPmicPin pin;
            pin.slave = (uint8_t)first;
            pin.pin = (uint8_t)number();
            pin.supply = (uint8_t)number();
            pin.strength = (uint8_t)number();
            ok = art_pmic_pin_drive(&spmi, &pin, number());
        } else {
            abort();
        }
        printf("= %x\n", ok);
        fflush(stdout);
    }
    return 0;
}
