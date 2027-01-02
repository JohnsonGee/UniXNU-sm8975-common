// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtLinks/RadioBoot.h"

// Registers of MHI at the start of the BAR. An address takes two words, the low one first.
enum {
    SIZES = 0x10, CHANNEL_BELLS = 0x18, EVENT_BELLS = 0x20, ROM_PART = 0x28, LOADER_PART = 0x2c,
    CONTROL = 0x38, STATUS = 0x48, CHANNELS_AT = 0x58, EVENTS_AT = 0x60, COMMANDS_AT = 0x68,
    CONTROL_START = 0x80, CONTROL_END = 0x88, DATA_START = 0x98, DATA_END = 0xa0,
    CHIP = 0x224,
    EVENT_RINGS = 0xff << 16, IN_RESET = 1 << 1, STATE = 0xff << 8, AWAKE = 2,
    READY = 1 << 0, ERROR = 1 << 2, BELL = 8, WAKE_BELL = 127
};
static const uint32_t HARDWARE_RINGS = 0xffu << 24;

enum {   // the part for the ROM, which also tells what runs
    IMAGE_AT = 0x08, IMAGE_BYTES = 0x10, IMAGE_BELL = 0x18, RUNNING = 0x28, IMAGE_STATUS = 0x2c, ERRORS = 0x30,
    ROM_BYTES = 0x100
};
enum { TABLE_AT = 0x2c, TABLE_BYTES = 0x34, TABLE_BELL = 0x3c, TABLE_STATUS = 0x44, LOADER_BYTES = 0x100 };
enum { RESULT = 30, PENDING = 0, DONE = 2 };   // of both status registers
enum { IN_ROM = 0, IN_LOADER = 1, IN_FIRMWARE = 2, IN_WIFI = 4 };

// The shared memory: one context for each channel that the chip can have, all disabled, one for
// the events and one for commands, the list of pieces and both rings. Each ring starts at a
// multiple of its size.
enum {
    CONTEXT = 44, CHANNELS = 0, CHANNEL_COUNT = 256, EVENTS = 0x2c00, COMMANDS = 0x2c40, TABLE = 0x2c80,
    EVENT_RING = 0x3200, EVENT_RING_BYTES = 0x200, COMMAND_RING = 0x3800, COMMAND_RING_BYTES = 0x800,
    ENTRY = 16,
    VALID = 4, RING = 12, LENGTH = 20, READ = 28, WRITE = 36   // in a context
};
_Static_assert(CONTEXT * CHANNEL_COUNT <= EVENTS && TABLE + ENTRY * ART_RADIO_PIECES <= EVENT_RING &&
               COMMAND_RING + COMMAND_RING_BYTES == ART_RADIO_MEMORY, "the parts overlap");

enum { STATE_CHANGED = 0x20, NOW_RUNS = 0x40, SYSTEM_ERROR = 0xff };   // events

static uint32_t get(const struct ArtRadioBoot *b, uint32_t at) { return art_get(&b->on.chip, at); }
static void put(const struct ArtRadioBoot *b, uint32_t at, uint32_t value) { art_put(&b->on.chip, at, value); }

// The high half goes first, because the low one of a bell rings it.
static void put_wide(const struct ArtIo *io, uint32_t at, uint64_t value)
{
    art_put(io, at + 4, (uint32_t)(value >> 32));
    art_put(io, at, (uint32_t)value);
}

bool art_radio_chip(const struct ArtIo *chip, struct ArtRadioChip *found)
{
    struct ArtIo io;
    if (!found || !art_io_bind(&io, chip)) return false;
    const uint32_t value = art_get(&io, CHIP);
    if (!value || value == UINT32_MAX) return false;
    found->family = (uint8_t)(value >> 28);
    found->number = value >> 16 & 0xfff;
    found->major = value >> 8 & 15;   // the other four bits mean something else
    found->minor = (uint8_t)value;
    return true;
}

static void ring(const struct ArtRadioBoot *b, uint32_t context, uint32_t at, uint32_t bytes)
{
    const struct ArtIo *const m = &b->on.memory;
    const uint64_t address = b->on.address + at;
    put_wide(m, context + RING, address);
    put_wide(m, context + LENGTH, bytes);
    put_wide(m, context + READ, address);
    put_wide(m, context + WRITE, address);
}

static void prepare(struct ArtRadioBoot *b, const struct ArtRadioImage *image, uint64_t file)
{
    const struct ArtIo *const m = &b->on.memory;
    for (uint32_t at = 0; at < ART_RADIO_MEMORY; at += 4) art_put(m, at, 0);
    art_put(m, EVENTS + VALID, 1);
    ring(b, EVENTS, EVENT_RING, EVENT_RING_BYTES);
    ring(b, COMMANDS, COMMAND_RING, COMMAND_RING_BYTES);
    b->pieces = 0;
    for (uint32_t at = image->main; at < image->bytes; at += ART_RADIO_PIECE) {
        const uint32_t left = image->bytes - at, entry = TABLE + ENTRY * b->pieces++;
        put_wide(m, entry, file + at);
        put_wide(m, entry + 8, left < ART_RADIO_PIECE ? left : ART_RADIO_PIECE);
    }
}

static bool inside(const struct ArtRadioAccess *a, uint64_t at, uint64_t bytes)
{
    return !(at % 0x1000) && at >= a->start && at <= a->end && bytes <= a->end - at;
}

static bool bind(struct ArtRadioBoot *b, const struct ArtRadioAccess *a)
{
    if (!a || !art_io_bind(&b->on.chip, &a->chip) || !art_io_bind(&b->on.memory, &a->memory)) return false;
    b->on.chip_bytes = a->chip_bytes;
    b->on.address = a->address;
    b->on.start = a->start;
    b->on.end = a->end;
    return true;
}

// Find a part of the registers. Its place is known from the chip alone.
static bool locate(const struct ArtRadioBoot *b, uint32_t from, uint32_t bytes, uint32_t *at)
{
    *at = get(b, from);
    return *at && !(*at % 4) && *at < b->on.chip_bytes && bytes <= b->on.chip_bytes - *at;
}

bool art_radio_boot(struct ArtRadioBoot *b, const struct ArtRadioAccess *a, const struct ArtRadioImage *image,
                       uint64_t file)
{
    if (!b || b->stage != ART_RADIO_OFF || !image || !image->loader_bytes || image->loader_bytes > image->bytes ||
        image->main >= image->bytes || image->bytes - image->main > (uint64_t)ART_RADIO_PIECE * ART_RADIO_PIECES ||
        !bind(b, a) || a->chip_bytes <= CHIP || !inside(a, a->address, ART_RADIO_MEMORY) ||
        !inside(a, file, image->bytes) ||
        (file < a->address + ART_RADIO_MEMORY && a->address < file + image->bytes)) return false;
    const uint32_t status = get(b, STATUS);
    if (status == UINT32_MAX || status & ERROR || !locate(b, ROM_PART, ROM_BYTES, &b->rom) ||
        !locate(b, LOADER_PART, LOADER_BYTES, &b->loader) || !locate(b, EVENT_BELLS, BELL, &b->events) ||
        !locate(b, CHANNEL_BELLS, BELL * (WAKE_BELL + 1), &b->wake) || get(b, b->rom + RUNNING) != IN_ROM) return false;
    b->wake += BELL * WAKE_BELL;
    prepare(b, image, file);
    b->stage = ART_RADIO_ROM;
    b->taken = 0;
    b->asks = b->started = b->sent = false;
    put(b, b->rom + IMAGE_STATUS, 0);
    put_wide(&b->on.chip, b->rom + IMAGE_AT, file);
    put(b, b->rom + IMAGE_BYTES, image->loader_bytes);
    put(b, b->rom + IMAGE_BELL, 1);
    return true;
}

static void fail(struct ArtRadioBoot *b)
{
    b->last = b->stage;
    b->stage = ART_RADIO_FAILED;
    for (uint32_t i = 0; i < 4; ++i) b->errors[i] = get(b, b->rom + ERRORS + 4*i);
}

// Return whether an image has arrived. Anything but success and waiting is a refusal.
static bool arrived(struct ArtRadioBoot *b, uint32_t at)
{
    const uint32_t value = get(b, at);
    if (value == UINT32_MAX || value >> RESULT == PENDING) return false;
    if (value >> RESULT == DONE) return true;
    fail(b);
    return false;
}

static void free_events(const struct ArtRadioBoot *b)
{
    // The place before the next event is the last free one.
    const uint32_t last = (b->taken + EVENT_RING_BYTES - ENTRY) % EVENT_RING_BYTES;
    const uint64_t address = b->on.address + EVENT_RING + last;
    put_wide(&b->on.memory, EVENTS + WRITE, address);
    put_wide(&b->on.chip, b->events, address);
}

static void wake_up(const struct ArtRadioBoot *b, uint32_t sizes, uint32_t control)
{
    const struct ArtIo *const io = &b->on.chip;
    put_wide(io, CHANNELS_AT, b->on.address + CHANNELS);
    put_wide(io, EVENTS_AT, b->on.address + EVENTS);
    put_wide(io, COMMANDS_AT, b->on.address + COMMANDS);
    put_wide(io, CONTROL_START, b->on.start);
    put_wide(io, CONTROL_END, b->on.end);
    put_wide(io, DATA_START, b->on.start);
    put_wide(io, DATA_END, b->on.end);
    put(b, SIZES, (sizes & ~(EVENT_RINGS | HARDWARE_RINGS)) | 1 << 16);
    free_events(b);
    put(b, CONTROL, (control & ~(uint32_t)STATE) | AWAKE << 8);
}

// Look at the events that the chip has written. False after a failure of the chip.
static bool listen(struct ArtRadioBoot *b)
{
    const struct ArtIo *const m = &b->on.memory;
    const uint64_t base = b->on.address + EVENT_RING, place = (uint64_t)art_get(m, EVENTS + READ + 4) << 32 |
                                                              art_get(m, EVENTS + READ);
    if (place < base || place - base >= EVENT_RING_BYTES || (place - base) % ENTRY) return false;
    const uint32_t before = b->taken;
    for (; b->taken != place - base; b->taken = (b->taken + ENTRY) % EVENT_RING_BYTES) {
        const uint32_t what = art_get(m, EVENT_RING + b->taken + 8) >> 24;
        const uint32_t kind = art_get(m, EVENT_RING + b->taken + 12) >> 16 & 0xff;
        if (kind == STATE_CHANGED) {
            if (what == SYSTEM_ERROR) return false;
            // Without this the chip may fall asleep, and then it does not hear the bells.
            if (what == AWAKE) put_wide(&b->on.chip, b->wake, 1);
        } else if (kind == NOW_RUNS) {
            if (what == IN_LOADER) b->asks = true;
            else if (what == IN_FIRMWARE || what == IN_WIFI) b->started = true;
            else return false;
        }
    }
    if (b->taken != before) free_events(b);
    return true;
}

static bool runs(const struct ArtRadioBoot *b)
{
    const uint32_t now = get(b, b->rom + RUNNING);
    return now == IN_FIRMWARE || now == IN_WIFI;
}

enum ArtRadioStage art_radio_step(struct ArtRadioBoot *b)
{
    if (!b) return ART_RADIO_OFF;
    if (b->stage == ART_RADIO_OFF || b->stage == ART_RADIO_FAILED) return b->stage;
    // All ones may be a link that is down for good or for a moment. Its owner can tell.
    const uint32_t status = get(b, STATUS);
    if (status == UINT32_MAX) return b->stage;
    if (status & ERROR || (b->stage > ART_RADIO_RESTART && !listen(b))) {
        fail(b);
        return b->stage;
    }
    switch (b->stage) {
    case ART_RADIO_ROM:
        if (arrived(b, b->rom + IMAGE_STATUS)) b->stage = ART_RADIO_RESTART;
        break;
    case ART_RADIO_RESTART: {
        const uint32_t control = get(b, CONTROL), sizes = get(b, SIZES);
        if (control == UINT32_MAX || control & IN_RESET || !(status & READY) || sizes == UINT32_MAX) break;
        wake_up(b, sizes, control);
        b->stage = ART_RADIO_LOADER;
        break;
    }
    case ART_RADIO_LOADER:
        if (!b->asks) break;
        put_wide(&b->on.chip, b->loader + TABLE_AT, b->on.address + TABLE);
        put(b, b->loader + TABLE_BYTES, ENTRY * b->pieces);
        put(b, b->loader + TABLE_BELL, 1);
        b->stage = ART_RADIO_MAIN;
        break;
    case ART_RADIO_MAIN:
        if (!b->sent) b->sent = arrived(b, b->loader + TABLE_STATUS);
        if (b->stage == ART_RADIO_MAIN && b->sent && b->started && runs(b)) b->stage = ART_RADIO_RUNS;
        break;
    default:
        break;
    }
    return b->stage;
}
