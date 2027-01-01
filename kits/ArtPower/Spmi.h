// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// PMIC GPIOs, temperature sensors and USB repeaters behind the SPMI arbiter.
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

// Read the level of a GPIO. False unless the application processor owns it and it is
// an input.
bool art_pmic_pin_read(struct ArtSpmi *spmi, uint8_t slave, uint8_t pin, bool *high);

enum ArtAdc { ART_ADC_FAILED, ART_ADC_BUSY, ART_ADC_DONE };

// Measure a 100 kohm thermistor with the generation 4 ADC of the PMIC at address 0. slave
// is the PMIC that has the sensor and channel its input there, as in the two bytes of the
// device tree. Repeat the start while it is BUSY, then ask for the result until it is no
// longer BUSY. That takes about a millisecond. The users of the ADC take turns. After a
// failure or a result that never comes, start again.
enum ArtAdc art_adc_start(struct ArtSpmi *spmi, uint8_t slave, uint8_t channel);
enum ArtAdc art_adc_result(struct ArtSpmi *spmi, uint16_t *code);

// The temperature of a result in 1/1024 degree Celsius, within 0.2 degrees of the vendor
// driver. Android takes this value for a thousandth, so its limits apply to it as it is.
// An open or shorted sensor gives one of the two ends, -40 and 128 degrees.
int art_thermistor(uint16_t code);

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
