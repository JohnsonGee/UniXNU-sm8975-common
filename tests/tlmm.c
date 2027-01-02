// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "bridge.h"
#include "line.h"
#include "ArtCore/Tlmm.h"

static void refused(const struct ArtTlmm *tlmm, unsigned pin)
{
    const struct ArtPin config = {0, 2, ART_PULL_NONE, ART_PIN_INPUT};
    bool value;
    require(!art_pin_set(tlmm, pin, &config) && !art_pin_write(tlmm, pin, true) &&
            !art_pin_read(tlmm, pin, &value) && !art_pin_arm(tlmm, pin, true) &&
            !art_pin_disarm(tlmm, pin) && !art_pin_pending(tlmm, pin, &value) &&
            !art_pin_acknowledge(tlmm, pin));
}

static void closed(const struct ArtTlmm *tlmm)
{
    refused(tlmm, 48);
    require(!art_ufs_device_reset(tlmm, true));
}

static void arguments(void)
{
    static const uint8_t pins[] = {48, 225}, beyond[] = {48, 226};
    struct ArtTlmm tlmm = {0};
    const struct ArtIo io = bridge(1);
    closed(0);
    closed(&tlmm);
    for (unsigned i = 0; i < 4; ++i) {
        const struct ArtIo bad = incomplete(i);
        require(art_tlmm_open(&tlmm, &io, pins, 2) && !art_tlmm_open(&tlmm, &bad, pins, 2));
        closed(&tlmm);
    }
    require(!art_tlmm_open(0, &io, pins, 2) && !art_tlmm_open(&tlmm, 0, pins, 2) &&
            !art_tlmm_open(&tlmm, &io, 0, 2) && !art_tlmm_open(&tlmm, &io, pins, 0) &&
            !art_tlmm_open(&tlmm, &io, beyond, 2));
    closed(&tlmm);
    // No access happens for a pin the board did not list.
    require(art_tlmm_open(&tlmm, &io, pins, 2));
    for (unsigned pin = 0; pin < 600; ++pin) if (pin != 48 && pin != 225) refused(&tlmm, pin);
    require(!art_pin_set(&tlmm, 48, 0) && !art_pin_read(&tlmm, 48, 0) && !art_pin_pending(&tlmm, 48, 0));
}

int main(void)
{
    arguments();
    uint8_t *pins = 0;
    struct ArtTlmm tlmm = {0};
    struct ArtSource source;
    art_tlmm_source(&source, &tlmm);
    char op;
    while (scanf(" %c", &op) == 1) {
        if (op == 'J') {
            line_command(&source);
            continue;
        }
        const uint32_t first = number();
        bool ok = false, value = false;
        if (op == 'o') {
            const struct ArtIo io = bridge(first);
            const unsigned count = number();
            free(pins);
            pins = malloc(count);
            for (unsigned i = 0; i < count; ++i) pins[i] = (uint8_t)number();
            ok = art_tlmm_open(&tlmm, &io, pins, count);
        } else if (op == 's') {
            struct ArtPin config;
            config.function = (uint8_t)number();
            config.milliamps = (uint8_t)number();
            config.pull = (enum ArtPull)number();
            config.drive = (enum ArtDrive)number();
            ok = art_pin_set(&tlmm, first, &config);
        } else if (op == 'w') {
            ok = art_pin_write(&tlmm, first, number());
        } else if (op == 'r') {
            ok = art_pin_read(&tlmm, first, &value);
        } else if (op == 'a') {
            ok = art_pin_arm(&tlmm, first, number());
        } else if (op == 'd') {
            ok = art_pin_disarm(&tlmm, first);
        } else if (op == 'p') {
            ok = art_pin_pending(&tlmm, first, &value);
        } else if (op == 'u') {
            ok = art_ufs_device_reset(&tlmm, first);
        } else if (op == 'c') {
            ok = art_pin_acknowledge(&tlmm, first);
        } else {
            abort();
        }
        printf("= %x %x\n", ok, value);
        fflush(stdout);
    }
    free(pins);
    return 0;
}
