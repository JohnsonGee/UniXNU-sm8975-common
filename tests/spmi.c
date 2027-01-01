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
    static const uint8_t tune[ART_USB_TUNES] = {0};
    require(!art_usb_repeater_on(0, 39, tune, false) && !art_usb_repeater_on(&spmi, 39, 0, false));
    require(!art_usb_repeater_on(&spmi, 64, tune, false));
    bool high;
    uint16_t code;
    require(!art_pmic_pin_read(0, 3, 9, &high) && !art_pmic_pin_read(&spmi, 3, 9, 0));
    require(!art_pmic_pin_read(&spmi, 64, 9, &high) && !art_pmic_pin_read(&spmi, 3, 0, &high) &&
            !art_pmic_pin_read(&spmi, 3, 19, &high));
    require(!art_adc_start(0, 1, 0x44) && !art_adc_start(&spmi, 64, 0x44));
    require(!art_adc_result(0, &code) && !art_adc_result(&spmi, 0));
    spmi.channels = 0;
    require(!art_usb_repeater_on(&spmi, 7, tune, false) && !art_pmic_pin_read(&spmi, 3, 9, &high));
    require(!art_adc_start(&spmi, 1, 0x44) && !art_adc_result(&spmi, &code));
}

int main(void)
{
    arguments();
    struct ArtSpmi spmi = {0};
    char op;
    while (scanf(" %c", &op) == 1) {
        const uint32_t first = number();
        unsigned ok;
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
        } else if (op == 'u') {
            const bool host = number();
            uint8_t tune[ART_USB_TUNES];
            for (unsigned i = 0; i < ART_USB_TUNES; ++i) tune[i] = (uint8_t)number();
            ok = art_usb_repeater_on(&spmi, (uint8_t)first, tune, host);
        } else if (op == 'i') {
            bool high = false;
            ok = art_pmic_pin_read(&spmi, (uint8_t)first, (uint8_t)number(), &high);
            if (ok) ok += high;
        } else if (op == 's') {
            ok = art_adc_start(&spmi, (uint8_t)first, (uint8_t)number());
        } else if (op == 'a') {
            uint16_t code = 0;
            ok = art_adc_result(&spmi, &code);
            if (ok == ART_ADC_DONE) ok |= (unsigned)code << 4;
        } else if (op == 't') {
            ok = (unsigned)art_thermistor((uint16_t)first);
        } else {
            abort();
        }
        printf("= %x\n", ok);
        fflush(stdout);
    }
    return 0;
}
