// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtLinks/I2c.h"

enum {
    FORCE_DEFAULT = 0x20, OUTPUT_CONTROL = 0x24, CLOCK_GATING = 0x28, STATE = 0x40, SERIAL_CLOCK = 0x48,
    MODES_OFF = 0x64, FIRMWARE = 0x68, CLOCK_SELECT = 0x7c, GRANULARITY = 0x254, DMA_MODE = 0x258,
    TX_PACKING = 0x260, WRITE_BYTES = 0x26c, READ_BYTES = 0x270, SCL_TIMING = 0x278, RX_PACKING = 0x284,
    COMMAND = 0x600, CONTROL = 0x604, EVENTS = 0x610, EVENT_ENABLE = 0x614, EVENT_CLEAR = 0x618,
    TX_FIFO = 0x700, RX_FIFO = 0x780, TX_STATE = 0x800, RX_STATE = 0x804,
    TX_WATERMARK = 0x80c, RX_WATERMARK = 0x810, RX_LIMIT = 0x814,
    DMA_EVENTS = 0xe18, INTERRUPTS = 0xe1c, HARDWARE = 0xe24, DMA_GATING = 0xe30
};
enum {
    ACTIVE = 1, FIFO_OFF = 1, I2C = 3, WORD_BITS = 32,
    TX_WORDS = 0xfffffff, RX_WORDS = 0x1ffffff,
    WRITE = 1 << 27, READ = 2 << 27, KEEP_BUS = 1 << 2, ADDRESS_SHIFT = 9, BYTES_MAX = 0xffffff,
    ABORT = 1 << 1,
    DONE = 1 << 0, ABORTED = 1 << 5, NO_ACK = 1 << 10,
    // Overrun, illegal and failed command, an abort, the engine's own error,
    // misplaced START or STOP and lost arbitration
    DISTURBED = 7 << 1 | ABORTED | 1 << 9 | 1 << 12 | 1 << 13
};

// The 400 kHz row of the vendor table for the 19.2 MHz source: divider, then
// high, low and total cycles.
enum { DIVIDER = 2, HIGH = 5, LOW = 11, CYCLE = 22 };

// Four bytes per word, first byte in the low bits, most significant bit first
static const uint32_t packing[2] = {0x7f8fe, 0xffefe};

// An engine that lost its clock reads as all ones, which is never idle.
static bool idle(const struct ArtIo *io)
{
    return art_reaches(io, STATE, ACTIVE, 0) && !(art_get(io, TX_STATE) & TX_WORDS) &&
           !(art_get(io, RX_STATE) & RX_WORDS);
}

// Leave nothing behind that could reach the next device. The abort may lose the
// race against the end of the command, so only the final state counts.
static bool stop(const struct ArtIo *io)
{
    art_put(io, CONTROL, ABORT);
    (void)art_reaches(io, EVENTS, ABORTED, ABORTED);
    for (unsigned n = 0; n < 256 && art_get(io, RX_STATE) & RX_WORDS; ++n) (void)art_get(io, RX_FIFO);
    return idle(io);
}

static enum ArtI2cStatus prepare(struct ArtI2c *i, uint8_t clock_select)
{
    const struct ArtIo *io = &i->io;
    const uint32_t hardware = art_get(io, HARDWARE);
    i->depth = (hardware >> 16) & 0xff;
    if (((art_get(io, FIRMWARE) >> 8) & 0xff) != I2C || ((hardware >> 24) & 0x3f) != WORD_BITS || !i->depth)
        return ART_I2C_PROTOCOL;
    if (art_get(io, MODES_OFF) & FIFO_OFF) return ART_I2C_NO_FIFO;
    if (i->stuck && (idle(io) || stop(io))) i->stuck = false;
    // Any other running command belongs to somebody else and must not be disturbed.
    if (i->stuck || art_get(io, STATE) & ACTIVE) return ART_I2C_BUSY;

    art_put(io, DMA_EVENTS, 0);
    art_put(io, INTERRUPTS, 0);
    art_put(io, EVENT_ENABLE, DONE | NO_ACK | DISTURBED);
    art_put(io, CLOCK_GATING, art_get(io, CLOCK_GATING) | 0x7f);
    art_put(io, DMA_GATING, art_get(io, DMA_GATING) | 0xf);
    art_put(io, OUTPUT_CONTROL, 0x7f);
    art_put(io, FORCE_DEFAULT, 1);
    art_put(io, TX_WATERMARK, 0);
    art_put(io, RX_WATERMARK, i->depth - 1);
    art_put(io, RX_LIMIT, i->depth);
    for (unsigned k = 0; k < 2; ++k) {
        art_put(io, TX_PACKING + 4*k, packing[k]);
        art_put(io, RX_PACKING + 4*k, packing[k]);
    }
    art_put(io, GRANULARITY, 0);
    art_put(io, CLOCK_SELECT, clock_select);
    art_put(io, SCL_TIMING, HIGH << 20 | LOW << 10 | CYCLE);
    if (!art_set(io, DMA_MODE, art_get(io, DMA_MODE) & ~1u) ||
        !art_set(io, SERIAL_CLOCK, DIVIDER << 4 | 1)) return ART_I2C_PROTOCOL;
    return idle(io) ? ART_I2C_OK : ART_I2C_BUSY;
}

enum ArtI2cStatus art_i2c_open(struct ArtI2c *i, const struct ArtIo *io, uint8_t clock_select)
{
    if (!i) return ART_I2C_ARGUMENT;
    const enum ArtI2cStatus status = clock_select < 8 && art_io_bind(&i->io, io) ? prepare(i, clock_select)
                                                                                       : ART_I2C_ARGUMENT;
    if (status != ART_I2C_OK) i->io.read32 = 0;
    return status;
}

static unsigned fill(const struct ArtI2c *i, uint32_t words, const uint8_t *out, unsigned moved, unsigned bytes)
{
    for (; words < i->depth && moved < bytes; ++words) {
        uint32_t word = 0;
        for (unsigned k = 0; k < 4 && moved < bytes; ++k) word |= (uint32_t)out[moved++] << 8*k;
        art_put(&i->io, TX_FIFO, word);
    }
    return moved;
}

static unsigned drain(const struct ArtI2c *i, uint32_t words, uint8_t *in, unsigned moved, unsigned bytes)
{
    for (; words && moved < bytes; --words) {
        const uint32_t word = art_get(&i->io, RX_FIFO);
        for (unsigned k = 0; k < 4 && moved < bytes; ++k) in[moved++] = (uint8_t)(word >> 8*k);
    }
    return moved;
}

// The engine reports DONE for a failed command too, after it has released the bus.
static enum ArtI2cStatus run(const struct ArtI2c *i, uint32_t command, const uint8_t *out, uint8_t *in,
                                unsigned bytes)
{
    const struct ArtIo *io = &i->io;
    art_put(io, in ? READ_BYTES : WRITE_BYTES, bytes);
    art_put(io, EVENT_CLEAR, UINT32_MAX);
    art_put(io, COMMAND, command);
    unsigned moved = 0, furthest = 0;
    for (uint32_t waits = 0;; ++waits) {
        const uint32_t events = art_get(io, EVENTS), level = art_get(io, in ? RX_STATE : TX_STATE);
        unsigned progress = furthest;
        if (events != UINT32_MAX && level != UINT32_MAX) {
            const uint32_t errors = events & (NO_ACK | DISTURBED);
            if (in) {
                progress = moved = drain(i, level & RX_WORDS, in, moved, bytes);
            } else {
                // A write proceeds when a word leaves the FIFO, not when it enters.
                progress = (moved + 3)/4 - (level & TX_WORDS);
                if (!(events & DONE) && !errors) moved = fill(i, level & TX_WORDS, out, moved, bytes);
            }
            if (events & DONE)
                return errors & DISTURBED ? ART_I2C_BUS : errors ? ART_I2C_NACK
                    : moved == bytes ? ART_I2C_OK : ART_I2C_BUS;
        }
        if (progress > furthest) {
            furthest = progress;
            waits = 0;
        } else if (waits == io->polls) {
            return ART_I2C_TIMEOUT;
        }
        io->pause(io->context);
    }
}

enum ArtI2cStatus art_i2c_transfer(struct ArtI2c *i, uint8_t address, const uint8_t *out,
                                         unsigned out_bytes, uint8_t *in, unsigned in_bytes)
{
    // The other addresses are reserved.
    if (!i || address < 0x08 || address > 0x77 || (out_bytes && !out) || (in_bytes && !in) ||
        out_bytes > BYTES_MAX || in_bytes > BYTES_MAX || !(out_bytes | in_bytes)) return ART_I2C_ARGUMENT;
    if (!i->io.read32) return ART_I2C_CLOSED;
    if (!idle(&i->io)) return ART_I2C_BUSY;
    const uint32_t target = (uint32_t)address << ADDRESS_SHIFT;
    enum ArtI2cStatus status = ART_I2C_OK;
    if (out_bytes) status = run(i, WRITE | target | (in_bytes ? KEEP_BUS : 0), out, 0, out_bytes);
    if (in_bytes && status == ART_I2C_OK) status = run(i, READ | target, 0, in, in_bytes);
    // A success also needs a live engine, because a dead one returns ones as data.
    const bool clean = idle(&i->io);
    if (status == ART_I2C_OK) {
        if (clean) return status;
        status = ART_I2C_BUS;
    }
    if (!clean && !stop(&i->io)) {
        i->stuck = true;
        i->io.read32 = 0;
    }
    return status;
}
