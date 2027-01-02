// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtCore/Tlmm.h"

enum {
    BANK = 0x100000, PIN_BYTES = 0x1000,
    CONTROL = 0x0, LEVEL = 0x4, INTERRUPT = 0x8, STATUS = 0xc,
    PULL = 3, FUNCTION_SHIFT = 2, FUNCTION = 15 << 2, STRENGTH_SHIFT = 6, STRENGTH = 7 << 6, OUTPUT = 1 << 9,
    SHARED = 1 << 11, OWNED = 1 << 12,   // a pin shared with another processor and its claim
    STRONG = 1 << 13,                    // selects the I2C pull-up
    INPUT_HIGH = 1 << 0, DRIVE_HIGH = 1 << 1,
    UFS_RELEASE = 0x1f2000,
    IRQ_ENABLE = 1 << 0, IRQ_POLARITY = 1 << 1, IRQ_EDGES = 3 << 2, IRQ_RISING = 1 << 2, IRQ_FALLING = 2 << 2,
    IRQ_DETECT = 1 << 4, IRQ_TARGETS = 7 << 8, IRQ_TARGET = 3 << 8
};

// Returns false before any access unless the board listed the pin. A dead bus
// reads as all ones.
static bool load(const struct ArtTlmm *t, unsigned pin, uint32_t offset, uint32_t *at, uint32_t *value)
{
    if (!t || !t->io.read32) return false;
    unsigned i = 0;
    while (i < t->count && t->pins[i] != pin) ++i;
    if (i == t->count) return false;
    *at = BANK + PIN_BYTES*pin + offset;
    *value = art_get(&t->io, *at);
    return *value != UINT32_MAX;
}

bool art_tlmm_open(struct ArtTlmm *t, const struct ArtIo *io, const uint8_t *pins, unsigned count)
{
    if (!t) return false;
    t->io.read32 = 0;
    if (!pins || !count) return false;
    for (unsigned i = 0; i < count; ++i) if (pins[i] >= ART_PINS) return false;
    t->pins = pins;
    t->count = count;
    return art_io_bind(&t->io, io);
}

static bool drive(const struct ArtTlmm *t, unsigned pin, bool high)
{
    uint32_t at, value;
    if (!load(t, pin, LEVEL, &at, &value)) return false;
    art_put(&t->io, at, high ? value | DRIVE_HIGH : value & ~(uint32_t)DRIVE_HIGH);
    // The input bit follows the pad and may differ from the value written.
    return art_reaches(&t->io, at, DRIVE_HIGH, high ? DRIVE_HIGH : 0);
}

bool art_pin_set(const struct ArtTlmm *t, unsigned pin, const struct ArtPin *c)
{
    if (!c || c->function > 10 || c->milliamps < 2 || c->milliamps > 16 || c->milliamps % 2 ||
        (c->pull != ART_PULL_NONE && c->pull != ART_PULL_DOWN && c->pull != ART_PULL_UP &&
         c->pull != ART_PULL_I2C) ||
        (unsigned)c->drive > ART_PIN_HIGH || (c->function && c->drive != ART_PIN_INPUT)) return false;
    uint32_t at, value;
    if (!load(t, pin, CONTROL, &at, &value)) return false;
    if (c->drive != ART_PIN_INPUT && !drive(t, pin, c->drive == ART_PIN_HIGH)) return false;
    value &= ~(uint32_t)(PULL | FUNCTION | STRENGTH | OUTPUT | STRONG);
    value |= (c->pull == ART_PULL_I2C ? ART_PULL_UP | (uint32_t)STRONG : (uint32_t)c->pull) |
             (uint32_t)c->function << FUNCTION_SHIFT | (uint32_t)(c->milliamps/2 - 1) << STRENGTH_SHIFT;
    if (c->drive != ART_PIN_INPUT) value |= OUTPUT;
    if (value & SHARED) value |= OWNED;
    return art_set(&t->io, at, value);
}

bool art_pin_write(const struct ArtTlmm *t, unsigned pin, bool high)
{
    uint32_t at, value;
    return load(t, pin, CONTROL, &at, &value) && (value & (FUNCTION | OUTPUT)) == OUTPUT && drive(t, pin, high);
}

bool art_ufs_device_reset(const struct ArtTlmm *t, bool asserted)
{
    if (!t || !t->io.read32) return false;
    const uint32_t value = art_get(&t->io, UFS_RELEASE);
    return value != UINT32_MAX && art_set(&t->io, UFS_RELEASE, asserted ? value & ~1u : value | 1);
}

bool art_pin_read(const struct ArtTlmm *t, unsigned pin, bool *high)
{
    uint32_t at, value;
    if (!high || !load(t, pin, LEVEL, &at, &value)) return false;
    *high = value & INPUT_HIGH;
    return true;
}

bool art_pin_acknowledge(const struct ArtTlmm *t, unsigned pin)
{
    uint32_t at, value;
    if (!load(t, pin, STATUS, &at, &value)) return false;
    art_put(&t->io, at, 0);
    return true;
}

bool art_pin_arm(const struct ArtTlmm *t, unsigned pin, bool falling)
{
    uint32_t at, value;
    if (!load(t, pin, CONTROL, &at, &value) || value & (FUNCTION | OUTPUT)) return false;
    if (!load(t, pin, INTERRUPT, &at, &value)) return false;
    // Changing the detector can latch a false edge, which is discarded before
    // anybody listens.
    value &= ~(uint32_t)(IRQ_ENABLE | IRQ_EDGES | IRQ_TARGETS);
    value |= IRQ_TARGET | IRQ_DETECT | IRQ_POLARITY | (falling ? IRQ_FALLING : IRQ_RISING);
    return art_set(&t->io, at, value) && art_pin_acknowledge(t, pin);
}

bool art_pin_disarm(const struct ArtTlmm *t, unsigned pin)
{
    uint32_t at, value;
    // The detector stays on because switching it can latch a false edge.
    return load(t, pin, INTERRUPT, &at, &value) && art_set(&t->io, at, value & ~(uint32_t)IRQ_ENABLE);
}

bool art_pin_pending(const struct ArtTlmm *t, unsigned pin, bool *pending)
{
    uint32_t at, value;
    if (!pending || !load(t, pin, STATUS, &at, &value)) return false;
    *pending = value & 1;
    return true;
}

// The functions of the source read back at once instead of waiting. One look that fails alone
// gets a second one, because a pin must not be on while its user polls for the same edge.
static bool reads(const struct ArtIo *io, uint32_t at, uint32_t mask, uint32_t value)
{
    return (art_get(io, at) & mask) == value || (art_get(io, at) & mask) == value;
}

static bool listen(void *context, uint32_t pin, bool on)
{
    const struct ArtTlmm *t = context;
    uint32_t at, value;
    if (!load(t, pin, INTERRUPT, &at, &value)) return false;
    if (on && (!(value & IRQ_EDGES) || (value & (IRQ_DETECT | IRQ_TARGETS)) != (IRQ_DETECT | IRQ_TARGET)))
        return false;
    value = on ? value | IRQ_ENABLE : value & ~(uint32_t)IRQ_ENABLE;
    art_put(&t->io, at, value);
    return reads(&t->io, at, UINT32_MAX, value);
}

enum { QUIET, TAKEN, UNSURE };

static unsigned take_pin(const struct ArtTlmm *t, unsigned pin)
{
    uint32_t at, value, latch, edge;
    if (!load(t, pin, INTERRUPT, &at, &value) || !(value & IRQ_ENABLE) ||
        !load(t, pin, STATUS, &latch, &edge) || !(edge & 1)) return QUIET;
    art_put(&t->io, at, value & ~(uint32_t)IRQ_ENABLE);
    // The edge stays latched unless the pin is quiet. All ones have this bit too.
    if (!reads(&t->io, at, IRQ_ENABLE, 0)) return UNSURE;
    art_put(&t->io, latch, 0);
    return TAKEN;
}

static bool has(const uint32_t *pins, uint32_t used, unsigned pin)
{
    for (unsigned i = 0; i < ART_CAUSES; ++i) if (used >> i & 1 && pins[i] == pin) return true;
    return false;
}

static bool take(void *context, const uint32_t *pins, uint32_t used, uint32_t *fired)
{
    const struct ArtTlmm *t = context;
    bool found = false;
    for (unsigned i = 0; i < ART_CAUSES; ++i) {
        const unsigned result = used >> i & 1 ? take_pin(t, pins[i]) : QUIET;
        if (result == QUIET) continue;
        *fired |= UINT32_C(1) << i;
        found |= result == TAKEN;
    }
    // The firmware may have left another pin listening. Only those that the board
    // listed can be looked at. One with a user that did not answer above interrupts again.
    for (unsigned i = 0; !found && i < t->count; ++i)
        found = !has(pins, used, t->pins[i]) && take_pin(t, t->pins[i]) == TAKEN;
    return found;
}

void art_tlmm_source(struct ArtSource *source, const struct ArtTlmm *t)
{
    source->context = (void *)(uintptr_t)t;
    source->listen = listen;
    source->take = take;
}
