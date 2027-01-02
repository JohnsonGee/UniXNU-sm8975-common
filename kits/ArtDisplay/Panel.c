// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtDisplay/Panel.h"

enum { DESCRIBE_PANEL = 0x03000001, DESCRIBE_MODE, DESCRIBE_GENERIC };
enum { MAX_MODES = 16, MAX_SEQUENCES = 50, FREE_BYTES = 0x1000, FREE_ALIGN = 0x400 };

// Properties
enum {
    MODE_COUNT = 0x40001, MODE_INDEX, LANE_RATE, RATE, RESOLUTION, JITTER, COMPRESSION, TOPOLOGY, TOPOLOGY_DEFAULT,
    TECHNOLOGY = 0x4000b, BITS, LANES, LANE_MAP, COLOUR_ORDER, COMMAND_TRIGGER, END_OF_TRANSMISSION,
    IDLE_AT_END, IDLE_BETWEEN, TRAFFIC, CHANNEL, WRITE_START, WRITE_CONTINUE, TEAR_COMMANDS, OPERATION,
    DIMMEST, BRIGHTEST, PEAK, CONTROLLERS, PHYS, BRIGHTNESS_BY = 0x40020, BRIGHTNESS_SWAPPED = 0x40022,
    COMMANDS = 0x40024, MEMORY_OF_DISPLAY, MEMORY_OF_DCP, PHY_TIMINGS, REFRESH_SIGNAL, FRAME_TRIGGER,
    TEAR_MODE, THREE_WIRE, FREE_FOR_DCP, FREE_FOR_DISPLAY, QUANTIZATION, SEND_LINE, LOW_POWER_START = 0x40035,
    SEND_LINES, SCREEN = 0x4003a, SLEEPS
};

// What the DCP reads about each command
enum { RECORD_BYTES = 28 };

// A command in the form of the device tree
enum { TYPE = 0, WHERE = 2, FLAGS = 3, DELAY = 4, LENGTH = 5, DATA = 7 };
enum { IS_LONG = 1 << 6, IS_READ = 1 << 5 };

struct Command {
    const uint8_t *from;
    uint32_t data, packed;   // bytes of its data and of what is sent
    bool is_long, is_read;
};

// Look at the next command. False at the end, and bytes is no zero then if the
// rest is none.
static bool next_command(const uint8_t **from, uint32_t *bytes, struct Command *c)
{
    const uint8_t *const p = *from;
    if (*bytes < DATA) return false;
    c->from = p;
    c->data = (uint32_t)p[LENGTH] << 8 | p[LENGTH + 1];
    c->is_read = p[TYPE] == 0x06 || p[TYPE] == 0x04 || p[TYPE] == 0x14 || p[TYPE] == 0x24;
    c->is_long = p[TYPE] == 0x29 || p[TYPE] == 0x39 || p[TYPE] == 0x0a;
    const bool is_short = p[TYPE] == 0x05 || p[TYPE] == 0x15 || p[TYPE] == 0x03 || p[TYPE] == 0x13 ||
                          p[TYPE] == 0x23 || p[TYPE] == 0x07 || p[TYPE] == 0x37;
    if (c->data > *bytes - DATA || p[WHERE] > 3 || p[FLAGS] || (!c->is_long && c->data > 2) ||
        !(c->is_long || c->is_read || is_short)) return false;
    c->packed = 4 + (c->is_long ? (c->data + 3) / 4*4 : 0);
    *from = p + DATA + c->data;
    *bytes -= DATA + c->data;
    return true;
}

// The hardware wants the header with its last byte first, then the data. Bytes
// behind its end are all ones.
static void write_command(const struct ArtIo *memory, uint32_t at, const struct Command *c)
{
    const uint8_t *const data = c->from + DATA;
    const uint32_t first = c->is_long ? c->data & 0xff : c->data > 0 ? data[0] : 0;
    const uint32_t second = c->is_long ? c->data >> 8 : c->data > 1 ? data[1] : 0;
    const uint32_t name = (uint32_t)c->from[WHERE] << 6 | c->from[TYPE];
    const uint32_t kind = (c->is_long ? IS_LONG : 0) | (c->is_read ? IS_READ : 0);
    art_put(memory, at, first | second << 8 | name << 16 | kind << 24);
    for (uint32_t i = 0; i + 4 < c->packed; i += 4) {
        uint32_t word = 0;
        for (uint32_t j = 0; j < 4; ++j) word |= (i + j < c->data ? data[i + j] : 0xffu) << 8*j;
        art_put(memory, at + 4 + i, word);
    }
}

static bool usable(const struct ArtPanel *p)
{
    return p && p->width && p->height && p->lane_hz && p->transfer_us && p->controller < 2 && p->refresh_pin < 6 &&
           p->lanes && p->lanes <= 4 && p->mixers && p->encoders && p->slices && p->slice_height && p->timings &&
           p->slices*p->slice_width == p->width && p->height % p->slice_height == 0 && p->jitter[1] && p->modes &&
           p->count && p->count <= MAX_MODES;
}

bool art_panel_plan(const struct ArtPanel *p, const struct ArtPanelMemory *memory, struct ArtPanelPlan *plan)
{
    if (!usable(p) || !memory || !memory->io.write32 || memory->display % 0x1000 || memory->dcp % 0x1000) return false;
    const uint32_t most = memory->bytes;
    uint32_t records = 0, bytes = 0;
    for (uint32_t i = 0; i < p->count; ++i) {
        const struct ArtPanelMode *const mode = &p->modes[i];
        if (!mode->hz || mode->count > MAX_SEQUENCES || (mode->count && !mode->sequences)) return false;
        for (uint32_t j = 0; j < mode->count; ++j) {
            const struct ArtPanelSequence *const s = &mode->sequences[j];
            const uint8_t *from = s->commands;
            uint32_t left = s->bytes;
            struct Command c;
            if (!from || !left || s->when > ART_PANEL_TIMING_SWITCH) return false;
            while (next_command(&from, &left, &c)) {
                records += RECORD_BYTES;
                bytes += (c.packed + 7) / 8*8;
                if (records > most || bytes > most) return false;
            }
            if (left) return false;
        }
    }
    plan->records = 0;
    plan->commands = (records + 7) / 8*8;
    plan->rest = (plan->commands + bytes + FREE_ALIGN - 1) / FREE_ALIGN*FREE_ALIGN;
    return plan->rest <= most && most - plan->rest >= FREE_BYTES;
}

static void put_zeros(struct ArtHfiOut *o, uint32_t count)
{
    while (count--) art_hfi_put(o, 0);
}

static void put_two(struct ArtHfiOut *o, uint32_t property, uint32_t first, uint32_t second)
{
    art_hfi_property(o, property, 2);
    art_hfi_put(o, first);
    art_hfi_put(o, second);
}

static void put_memory(struct ArtHfiOut *o, uint32_t property, uint32_t address, uint32_t bytes)
{
    art_hfi_property(o, property, 5);
    art_hfi_put(o, address);
    art_hfi_put(o, 0);
    art_hfi_put(o, bytes);
    put_zeros(o, 2);
}

// A list with one number and room for a second one
static void put_number(struct ArtHfiOut *o, uint32_t property, uint32_t number)
{
    art_hfi_property(o, property, 3);
    art_hfi_put(o, 1);
    art_hfi_put(o, number);
    art_hfi_put(o, 0);
}

static const struct { uint32_t property, value; } facts[] = {
    {TECHNOLOGY, 1},                            // OLED
    {COLOUR_ORDER, 1},                          // red first
    {COMMAND_TRIGGER, 3}, {FRAME_TRIGGER, 1},   // by software, none
    {TEAR_MODE, 1},                             // by a pin
    {TRAFFIC, 3}, {CHANNEL, 0},                 // in bursts
    {WRITE_START, 0x2c}, {WRITE_CONTINUE, 0x3c}, {TEAR_COMMANDS, 1},
    {OPERATION, 8}, {BITS, 7},                  // command mode with 30 bits for a pixel
    {THREE_WIRE, 0}, {LANE_MAP, 1}, {END_OF_TRANSMISSION, 1},
    {IDLE_AT_END, 1}, {IDLE_BETWEEN, 1}, {LOW_POWER_START, 1}, {SLEEPS, 1},
    {BRIGHTNESS_BY, 3}, {BRIGHTNESS_SWAPPED, 1}  // a command with the high byte first
};

void art_panel_describe(struct ArtHfiOut *o, const struct ArtPanel *p, uint32_t screen,
                        const struct ArtPanelMemory *memory, const struct ArtPanelPlan *plan, uint32_t ids)
{
    // The vendor driver names the wrong kind of content here, so this does as well.
    art_hfi_packet(o, DESCRIBE_PANEL, ART_HFI_WORD, ART_HFI_KEEP, 0, ids);
    art_hfi_list(o);
    art_hfi_one(o, MODE_COUNT, p->count);
    art_hfi_wide(o, MEMORY_OF_DISPLAY, memory->display);
    art_hfi_wide(o, MEMORY_OF_DCP, memory->dcp);
    put_memory(o, FREE_FOR_DCP, memory->dcp + plan->rest, memory->bytes - plan->rest);
    put_memory(o, FREE_FOR_DISPLAY, memory->display + plan->rest, memory->bytes - plan->rest);

    art_hfi_packet(o, DESCRIBE_GENERIC, ART_HFI_WORDS, ART_HFI_KEEP, 0, ids + 1);
    art_hfi_list(o);
    for (uint32_t i = 0; i < sizeof(facts) / sizeof(facts[0]); ++i) art_hfi_one(o, facts[i].property, facts[i].value);
    art_hfi_one(o, SCREEN, screen + 1);
    art_hfi_one(o, SEND_LINE, p->send_line);
    art_hfi_one(o, SEND_LINES, p->send_lines);
    art_hfi_one(o, DIMMEST, p->dimmest);
    art_hfi_one(o, BRIGHTEST, p->brightest);
    art_hfi_one(o, PEAK, p->peak);
    art_hfi_one(o, LANES, (1u << p->lanes) - 1);
    art_hfi_one(o, REFRESH_SIGNAL, p->refresh_pin);
    put_number(o, CONTROLLERS, p->controller);
    put_number(o, PHYS, p->controller);
}

// Write the commands of one point in time. Returns how many there are.
static uint32_t store(const struct ArtPanelSequence *s, const struct ArtPanelMemory *memory, struct ArtPanelPlan *plan)
{
    const uint8_t *from = s->commands;
    uint32_t left = s->bytes, count = 0;
    struct Command c;
    for (; next_command(&from, &left, &c); ++count) {
        write_command(&memory->io, plan->commands, &c);
        art_put(&memory->io, plan->records, memory->display + plan->commands);
        art_put(&memory->io, plan->records + 4, c.packed);
        art_put(&memory->io, plan->records + 8, c.from[DELAY]);
        art_put(&memory->io, plan->records + 12, 0);
        art_put(&memory->io, plan->records + 16, s->fast);
        art_put(&memory->io, plan->records + 20, 0);
        art_put(&memory->io, plan->records + 24, 0);
        plan->records += RECORD_BYTES;
        plan->commands += (c.packed + 7) / 8*8;
    }
    return count;
}

static void put_resolution(struct ArtHfiOut *o, const struct ArtPanel *p)
{
    art_hfi_property(o, RESOLUTION, 14);
    art_hfi_put(o, p->width);
    art_hfi_put(o, p->height);
    art_hfi_put(o, p->across.front);
    art_hfi_put(o, p->across.back);
    put_zeros(o, 2);                // borders
    art_hfi_put(o, p->across.pulse);
    put_zeros(o, 2);
    art_hfi_put(o, p->down.front);
    art_hfi_put(o, p->down.back);
    put_zeros(o, 2);
    art_hfi_put(o, p->down.pulse);
}

static void put_compression(struct ArtHfiOut *o, const struct ArtPanel *p)
{
    enum { DSC = 1, FULL_COLOUR = 1, RGB = 1, PREDICTS_BLOCKS = 1 };
    art_hfi_property(o, COMPRESSION, 12);
    art_hfi_put(o, DSC);
    art_hfi_put(o, p->dsc_version);
    art_hfi_put(o, 0);              // revision
    art_hfi_put(o, p->slice_height);
    art_hfi_put(o, p->slice_width);
    art_hfi_put(o, p->slices);
    art_hfi_put(o, 10);             // bits of a colour
    art_hfi_put(o, 0);              // wait after the parameters
    art_hfi_put(o, 8*16);           // sixteenths of a bit for each pixel
    art_hfi_put(o, FULL_COLOUR);
    art_hfi_put(o, RGB);
    art_hfi_put(o, PREDICTS_BLOCKS);
    if (!p->quantization) return;
    art_hfi_property(o, QUANTIZATION, ART_PANEL_QUANTIZATION);
    for (uint32_t i = 0; i < ART_PANEL_QUANTIZATION; ++i) art_hfi_put(o, p->quantization[i]);
}

void art_panel_describe_mode(struct ArtHfiOut *o, const struct ArtPanel *p, uint32_t index,
                             const struct ArtPanelMemory *memory, struct ArtPanelPlan *plan, uint32_t id)
{
    const struct ArtPanelMode *const mode = &p->modes[index];
    art_hfi_packet(o, DESCRIBE_MODE, ART_HFI_WORDS, ART_HFI_KEEP, 0, id);
    art_hfi_list(o);
    art_hfi_one(o, MODE_INDEX, index);
    put_two(o, LANE_RATE, p->lane_hz, 0);
    art_hfi_one(o, RATE, mode->hz);
    put_two(o, JITTER, p->jitter[0], p->jitter[1]);
    put_resolution(o, p);
    put_compression(o, p);
    art_hfi_property(o, TOPOLOGY, 4);
    art_hfi_put(o, 1);
    art_hfi_put(o, p->mixers);
    art_hfi_put(o, p->encoders);
    art_hfi_put(o, 1);              // one link
    art_hfi_one(o, TOPOLOGY_DEFAULT, 0);
    art_hfi_property(o, COMMANDS, 1 + 5*mode->count);
    art_hfi_put(o, mode->count);
    for (uint32_t i = 0; i < mode->count; ++i) {
        const uint32_t records = plan->records;
        art_hfi_put(o, plan->commands);
        art_hfi_put(o, mode->sequences[i].when);
        art_hfi_put(o, store(&mode->sequences[i], memory, plan));
        art_hfi_put(o, records);
        art_hfi_put(o, 0);
    }
    art_hfi_property(o, PHY_TIMINGS, 1 + ART_PANEL_TIMINGS);
    art_hfi_put(o, ART_PANEL_TIMINGS);
    for (uint32_t i = 0; i < ART_PANEL_TIMINGS; ++i) art_hfi_put(o, p->timings[i]);
}

static void put_sync(struct ArtHfiOut *o, uint32_t visible, const struct ArtPanelSync *s)
{
    art_hfi_put(o, visible);
    art_hfi_put(o, s->back);
    art_hfi_put(o, s->pulse);
    art_hfi_put(o, s->front);
}

void art_panel_choose_mode(struct ArtHfiOut *o, const struct ArtPanel *p, uint32_t index)
{
    enum { WORDS = 19, INDEX_IS_VALID = 1 << 12 };
    art_hfi_put(o, 4*WORDS);
    put_sync(o, p->width, &p->across);
    put_zeros(o, 2);                // skew and polarity
    put_sync(o, p->height, &p->down);
    art_hfi_put(o, 0);
    art_hfi_put(o, p->modes[index].hz);
    art_hfi_put(o, p->lane_hz);
    art_hfi_put(o, 0);
    art_hfi_put(o, INDEX_IS_VALID);
    art_hfi_put(o, 0);
    art_hfi_put(o, index);
    art_hfi_put(o, 0);
}
