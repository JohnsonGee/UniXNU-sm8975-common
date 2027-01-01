// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtPower/Spmi.h"

// Arbiter version 8. Each channel serves one peripheral of one slave. Reads go
// through the observer channels of the application processor, writes through
// channels that only their owner may use.
enum {
    VERSION = 0x0, CHANNELS = 0x4, CHANNELS1 = 0x8, CHANNEL_MASK = 0x1fff, LIMIT = 0x2000,
    MAP = 0x3000,                             // four bytes per channel
    OWNERS = 0x2a000, OWNERS1 = 0x3b000,      // likewise, counted from the first channel of each bus
    OBSERVERS = 0xc0000, OBSERVER_BYTES = 0x20,
    WRITERS = 0x500000, WRITER_BYTES = 0x200,
    COMMAND = 0x0, STATUS = 0x8, WRITE_DATA = 0x10, READ_DATA = 0x18,
    READ = 1 << 27, DONE = 1 << 0,
    PERIPHERAL = 0x1fff, OWNER = 7, US = 0
};
// Registers of a GPIO peripheral.
enum {
    FIRST_PIN = 0x88, TYPE = 0x04, SUBTYPE = 0x05, GPIO = 0x10,
    MODE = 0x40, SUPPLY = 0x41, PULL = 0x42, LEVEL = 0x44, BUFFER = 0x45, ENABLE = 0x46,
    MODE_OUTPUT = 1, PULL_NONE = 5, LEVEL_HIGH = 1 << 7, ENABLED = 1 << 7
};

// Registers of an eUSB2 repeater.
enum {
    REPEATER = 0xfd, STATE = 0x08, RUNNING = 1 << 7, TUNE = 0x50,
    CLOCK_FORCED = 0xe8, CLOCK_VALUE = 0xed, CLOCK_ON = 1 << 6,
    READY_US = 25, READ_EVERY_US = 5
};

// Zero means that the last command is still running.
static uint32_t finish(const struct ArtSpmi *s)
{
    if (!s->last) return DONE;
    return art_reaches(&s->io, s->last, DONE, DONE) ? art_get(&s->io, s->last) : 0;
}

static bool command(struct ArtSpmi *s, uint32_t channel, uint32_t value)
{
    s->last = channel + STATUS;
    art_put(&s->io, channel + COMMAND, value);
    const uint32_t status = finish(s);
    return status && !(status & s->failures);
}

static bool load(struct ArtSpmi *s, uint32_t channel, uint32_t at, uint8_t *value)
{
    const uint32_t observer = OBSERVERS + OBSERVER_BYTES*channel;
    if (!command(s, observer, READ | at << 4)) return false;
    const uint32_t data = art_get(&s->io, observer + READ_DATA);
    *value = (uint8_t)data;
    return data != UINT32_MAX;
}

static bool store(struct ArtSpmi *s, uint32_t channel, uint32_t at, uint8_t value)
{
    const uint32_t writer = WRITERS + WRITER_BYTES*channel;
    uint8_t now;
    art_put(&s->io, writer + WRITE_DATA, value);
    return command(s, writer, at << 4) && load(s, channel, at, &now) && now == value;
}

// A peripheral can have one channel per processor. The last one of an owner is
// the one in use. All ones from a dead bus match neither table.
static bool find(const struct ArtSpmi *s, uint32_t peripheral, uint32_t *channel)
{
    bool found = false;
    const bool second = peripheral >= ART_SPMI_BUS1 << 8;
    const uint32_t first = second ? s->channels : 0, count = second ? s->others : s->channels;
    peripheral &= PERIPHERAL;
    for (uint32_t i = 0; i < count; ++i) {
        const uint32_t map = art_get(&s->io, MAP + 4*(first + i));
        if ((map & PERIPHERAL) != peripheral ||
            (art_get(&s->io, (second ? OWNERS1 : OWNERS) + 4*i) & OWNER) != US) continue;
        *channel = first + i;
        found = true;
    }
    return found;
}

static unsigned supplies(uint8_t subtype)
{
    switch (subtype) {
    case 0x10: return 1;
    case 0x11: case 0x12: case 0x14: return 2;
    case 0x13: case 0x15: return 3;
    default: return 0;  // older types have another register layout
    }
}

bool art_spmi_open(struct ArtSpmi *s, const struct ArtIo *io)
{
    if (!s) return false;
    s->last = s->channels = 0;
    if (!art_io_bind(&s->io, io)) return false;
    const uint32_t version = art_get(&s->io, VERSION), channels = art_get(&s->io, CHANNELS);
    const uint32_t others = art_get(&s->io, CHANNELS1);
    if (version >> 28 != 8 || channels == UINT32_MAX || others == UINT32_MAX ||
        (channels & CHANNEL_MASK) + (others & CHANNEL_MASK) > LIMIT) return false;
    // Failed, denied and dropped. Version 8.5 moved the last two.
    s->failures = version < 0x80050000 ? 0x0e : 0x62;
    s->others = others & CHANNEL_MASK;
    s->channels = channels & CHANNEL_MASK;
    return s->channels;
}

bool art_pmic_pin_drive(struct ArtSpmi *s, const struct ArtPmicPin *p, bool high)
{
    if (!s || !p || p->slave >= 2*ART_SPMI_BUS1 || !p->pin || p->pin > ART_PMIC_PINS ||
        !p->strength || p->strength > 3 || !finish(s)) return false;
    uint32_t channel;
    uint8_t type, subtype;
    if (!find(s, (uint32_t)p->slave << 8 | (FIRST_PIN + p->pin - 1u), &channel) ||
        !load(s, channel, TYPE, &type) || type != GPIO ||
        !load(s, channel, SUBTYPE, &subtype) || p->supply >= supplies(subtype)) return false;
    // The level is set before the pin starts to drive. The pull goes last so
    // that a pin which was an input does not float.
    return store(s, channel, SUPPLY, p->supply) && store(s, channel, BUFFER, p->strength) &&
           store(s, channel, LEVEL, high ? LEVEL_HIGH : 0) && store(s, channel, MODE, MODE_OUTPUT) &&
           store(s, channel, ENABLE, ENABLED) && store(s, channel, PULL, PULL_NONE);
}

// Each read is a transfer on a bus that others share, so they are spaced out.
static bool ready(struct ArtSpmi *s, uint32_t channel)
{
    for (unsigned waited = 0;; waited += READ_EVERY_US) {
        uint8_t state;
        if (!load(s, channel, STATE, &state)) return false;
        if (state & RUNNING) return true;
        if (waited == READY_US) return false;
        for (unsigned i = 0; i < READ_EVERY_US; ++i) s->io.pause(s->io.context);
    }
}

bool art_usb_repeater_on(struct ArtSpmi *s, uint8_t slave, const uint8_t tune[ART_USB_TUNES], bool host)
{
    uint32_t channel;
    if (!s || !tune || slave >= 2*ART_SPMI_BUS1 || !finish(s) ||
        !find(s, (uint32_t)slave << 8 | REPEATER, &channel) || !store(s, channel, ENABLE, ENABLED)) return false;
    for (unsigned i = 0; i < ART_USB_TUNES; ++i)
        if (!store(s, channel, TUNE + i, tune[i])) return false;
    // A host forces the 19.2 MHz clock on. A device clears that again because the
    // repeater has no reset and its rails may have stayed on.
    const uint8_t clock = host ? CLOCK_ON : 0;
    return ready(s, channel) && store(s, channel, CLOCK_FORCED, clock) && store(s, channel, CLOCK_VALUE, clock);
}
