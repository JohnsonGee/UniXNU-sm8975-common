// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Polled 400 kHz transfers of a serial engine that runs the I2C firmware.
#pragma once
#include "ArtCore/Io.h"

#ifdef __cplusplus
extern "C" {
#endif

enum ArtI2cStatus {
    ART_I2C_OK,
    // Refused before anything was sent
    ART_I2C_ARGUMENT,
    ART_I2C_CLOSED,    // not open, or closed because a transfer could not be stopped
    ART_I2C_PROTOCOL,  // no clock, no access or no I2C firmware
    ART_I2C_NO_FIFO,   // the firmware reserves the engine for DMA
    ART_I2C_BUSY,      // somebody else uses the engine
    // The device may have received any part of the transfer
    ART_I2C_NACK,      // no device at the address, or it refused a byte
    ART_I2C_BUS,       // lost arbitration, or a disturbed or short transfer
    ART_I2C_TIMEOUT
};

// Private to the kit. Start with zeroed storage.
struct ArtI2c {
    struct ArtIo io;
    uint32_t depth;  // FIFO words
    bool stuck;      // the last command could not be stopped
};

// Offsets are relative to the engine. Its clocks must run and its pins must be
// connected before the first call and until the last one returns. The clock
// select is the level of the 19.2 MHz source from art_qup_rate. Open the
// engine again after its clocks were off or a transfer has closed it. That first
// stops the command left behind. The interrupt of the engine stays disabled.
enum ArtI2cStatus art_i2c_open(struct ArtI2c *i2c, const struct ArtIo *io, uint8_t clock_select);

// Write, then read after a repeated START. Either part may be empty. The poll
// limit covers the address and four bytes and starts again with every word that
// moves. After a failure the data read is undefined.
enum ArtI2cStatus art_i2c_transfer(struct ArtI2c *i2c, uint8_t address, const uint8_t *out,
                                         unsigned out_bytes, uint8_t *in, unsigned in_bytes);

#ifdef __cplusplus
}
#endif
