// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// PMIC GPIO outputs and USB repeaters behind the SPMI arbiter.
#pragma once
#include "ArtCore/Io.h"

#ifdef __cplusplus
extern "C" {
#endif

enum {
    ART_PMIC_PINS = 18,   // of the largest PMIC. Others have fewer.
    ART_SPMI_BUS1 = 32,   // added to a slave address on bus 1
    ART_USB_TUNES = 12    // settings of a USB repeater
};

struct ArtPmicPin {
    uint8_t slave, pin;  // address on bus 0 or bus 1, and the GPIO counted from 1
    uint8_t supply;      // input that sets the high level, numbered by the PMIC
    uint8_t strength;    // 1 low, 2 medium, 3 high
};

// Private to the kit.
struct ArtSpmi {
    struct ArtIo io;
    uint32_t last;      // status register of the last command
    uint32_t channels;  // of bus 0, zero while closed
    uint32_t others;    // those of bus 1, which follow
    uint32_t failures;  // status bits that report an error
};

// Identify the arbiter without writing to it. Offsets are relative to 0xc400000
// and reach 0x900000. Only the windows listed in Spmi.c are used. Open it once
// per boot because opening again would forget an unfinished command.
bool art_spmi_open(struct ArtSpmi *spmi, const struct ArtIo *io);

// Drive a GPIO as a push-pull output. Nothing is written unless the peripheral
// is a GPIO with this supply and the application processor owns it. True means
// that every setting was read back. After a failure the pin may have either
// level. A command that times out blocks later calls until it finishes.
bool art_pmic_pin_drive(struct ArtSpmi *spmi, const struct ArtPmicPin *pin, bool high);

// Start the eUSB2 repeater of a PMIC after its rails and before the PHY of the
// SoC. slave is its address as above. tune holds the registers 0x50 to 0x5b in
// that order, for the role that host selects. Nothing is written unless the
// application processor owns the repeater. True means that it runs and every
// setting was read back. After a failure call it again or turn the rails off,
// which is also the only way to stop it.
bool art_usb_repeater_on(struct ArtSpmi *spmi, uint8_t slave, const uint8_t tune[ART_USB_TUNES], bool host);

#ifdef __cplusplus
}
#endif
