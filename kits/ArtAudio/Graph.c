// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtAudio/Codes.h"
#include "ArtAudio/Graph.h"

enum {  // kinds of modules
    MEMORY_IN = 0x07001000, MEMORY_OUT = 0x07001001, ENCODER = 0x07001004, DECODER = 0x07001005,
    I2S_SINK = 0x0700100a, I2S_SOURCE = 0x0700100b, CONVERTER = 0x07001015, CODEC_SINK = 0x07001023,
    CODEC_SOURCE = 0x07001024, SLOTS_SINK = 0x0700117c, SLOTS_SOURCE = 0x0700117d
};
enum {  // what a block sets
    SUB_GRAPHS = 0x08001001, CONTAINERS = 0x08001000, MODULE_LIST = 0x08001002, MODULE_PORTS = 0x08001003,
    CONNECTIONS = 0x08001004, GRAPH_LIST = 0x08001005, CODER_FORMAT = 0x08001008, MEMORY_FORMAT = 0x0800100c,
    INTERFACE_FORMAT = 0x08001017, FRAME_FACTOR = 0x08001018, I2S_INTERFACE = 0x08001019,
    CONVERTER_FORMAT = 0x08001024, CLOCK = 0x0800102c, CODEC_INTERFACE = 0x08001063, POWER_MODE = 0x08001176,
    SLOTS_INTERFACE = 0x08001b11, FRAME_TIME = 0x08001b2f
};
enum {  // properties in the description of a graph
    SPEED = 0x0800100e, DIRECTION, SCENARIO, ABILITY, POSITION, STACK, PROCESSOR, PORTS
};
enum { PCM = 0x09001000, FIXED_POINT = 1, LITTLE_ENDIAN = 1 };
enum { ALTERNATING = 1, SEPARATE = 3 };  // channels in memory and between modules
enum { MODULES = 4, FROM = 1, INTO = 2 };  // in a chain, and the two ports of a module

static void add(struct ArtAudioCommand *c, uint32_t value)
{
    c->words[c->count++] = value;
}

static void add_four(struct ArtAudioCommand *c, uint32_t w, uint32_t x, uint32_t y, uint32_t z)
{
    add(c, w);
    add(c, x);
    add(c, y);
    add(c, z);
}

static uint32_t halves(uint32_t low, uint32_t high)
{
    return low | high << 16;
}

// A command starts with the place of its data. Zeros and a size mean: right here.
static void begin(struct ArtAudioCommand *c, uint32_t to, uint32_t opcode)
{
    c->to = to;
    c->opcode = opcode;
    c->count = 0;
    add_four(c, 0, 0, 0, 0);
}

static void end(struct ArtAudioCommand *c)
{
    c->words[3] = 4*(c->count - 4);
}

// A block sets one thing of a module. It is filled up to 8 bytes, which count.
static uint32_t block(struct ArtAudioCommand *c, uint32_t module, uint32_t what)
{
    add_four(c, module, what, 0, 0);
    return c->count;
}

static void close(struct ArtAudioCommand *c, uint32_t start)
{
    if (c->count % 2) add(c, 0);
    c->words[start - 2] = 4*(c->count - start);
}

static void property(struct ArtAudioCommand *c, uint32_t what, uint32_t value)
{
    add(c, what);
    add(c, 4);
    add(c, value);
}

uint64_t art_audio_places(uint32_t channels)
{
    switch (channels) {
    case 1: return 0x03;
    case 2: return 0x0201;
    case 3: return 0x030201;
    case 4: return 0x05040201;
    case 5: return UINT64_C(0x0504030201);
    case 6: return UINT64_C(0x050403060201);
    case 8: return UINT64_C(0x0908050403060201);
    default: return 0;
    }
}

// The numbers of everything that a stream consists of. They come from the ranges that
// fixed graphs use.

static uint32_t sub_graph(const struct ArtGraph *g)
{
    return 0x4001 + g->number;
}

static uint32_t container(const struct ArtGraph *g, bool device)
{
    return 0x5001 + 2*g->number + device;
}

// The modules count in the order of the samples. The ends of the chain are the memory
// and the interface, and the converter is next to the coder.
static uint32_t module(const struct ArtGraph *g, uint32_t place)
{
    return 0x6001 + MODULES*g->number + place;
}

uint32_t art_graph_memory(const struct ArtGraph *g)
{
    return module(g, g->record ? 3 : 0);
}

static uint32_t coder(const struct ArtGraph *g)
{
    return module(g, g->record ? 2 : 1);
}

static uint32_t converter(const struct ArtGraph *g)
{
    return module(g, g->record ? 1 : 2);
}

static uint32_t interface(const struct ArtGraph *g)
{
    return module(g, g->record ? 0 : 3);
}

static uint32_t kind(const struct ArtGraph *g, uint32_t number)
{
    if (number == art_graph_memory(g)) return g->record ? MEMORY_OUT : MEMORY_IN;
    if (number == coder(g)) return g->record ? ENCODER : DECODER;
    if (number == converter(g)) return CONVERTER;
    switch (g->endpoint->kind) {
    case ART_ENDPOINT_I2S: return g->record ? I2S_SOURCE : I2S_SINK;
    case ART_ENDPOINT_CODEC: return g->record ? CODEC_SOURCE : CODEC_SINK;
    default: return g->record ? SLOTS_SOURCE : SLOTS_SINK;
    }
}

static void add_container(struct ArtAudioCommand *c, const struct ArtGraph *g, bool device)
{
    enum { CODERS = 2, INTERFACES = 3, OF_STREAM = 1, OF_DEVICES = 4, STACK_BYTES = 8192, ADSP = 2 };
    add(c, container(g, device));
    add(c, 4);
    add_four(c, ABILITY, 8, 1, device ? INTERFACES : CODERS);
    property(c, POSITION, device ? OF_DEVICES : OF_STREAM);
    property(c, STACK, STACK_BYTES);
    property(c, PROCESSOR, ADSP);
}

static void add_modules(struct ArtAudioCommand *c, const struct ArtGraph *g, bool device)
{
    uint32_t count = 0;
    add(c, sub_graph(g));
    add(c, container(g, device));
    const uint32_t at = c->count;
    add(c, 0);
    for (uint32_t i = 0; i < MODULES; ++i) {
        if ((module(g, i) == interface(g)) != device) continue;
        add(c, kind(g, module(g, i)));
        add(c, module(g, i));
        ++count;
    }
    c->words[at] = count;
}

// 124 words, which is the longest command.
void art_command_open(struct ArtAudioCommand *c, const struct ArtGraph *g)
{
    enum { LOW_LATENCY = 2, RECORDING = 1, PLAYING = 2, FOR_PLAYING = 1, FOR_RECORDING = 2 };
    begin(c, ART_SERVICE_GRAPHS, ART_ASK_OPEN);

    uint32_t start = block(c, ART_SERVICE_GRAPHS, SUB_GRAPHS);
    add(c, 1);
    add(c, sub_graph(g));
    add(c, 3);
    property(c, SPEED, LOW_LATENCY);
    property(c, DIRECTION, g->record ? RECORDING : PLAYING);
    property(c, SCENARIO, g->record ? FOR_RECORDING : FOR_PLAYING);
    close(c, start);

    start = block(c, ART_SERVICE_GRAPHS, CONTAINERS);
    add(c, 2);
    add_container(c, g, false);
    add_container(c, g, true);
    close(c, start);

    start = block(c, ART_SERVICE_GRAPHS, MODULE_LIST);
    add(c, 2);
    add_modules(c, g, false);
    add_modules(c, g, true);
    close(c, start);

    start = block(c, ART_SERVICE_GRAPHS, MODULE_PORTS);
    add(c, MODULES);
    for (uint32_t i = 0; i < MODULES; ++i) {
        add(c, module(g, i));
        add(c, 1);
        add_four(c, PORTS, 8, i > 0, i < MODULES - 1);
    }
    close(c, start);

    start = block(c, ART_SERVICE_GRAPHS, CONNECTIONS);
    add(c, MODULES - 1);
    for (uint32_t i = 0; i < MODULES - 1; ++i) add_four(c, module(g, i), FROM, module(g, i + 1), INTO);
    close(c, start);
    end(c);
}

// The places of the channels, with bytes or with 16 bits for each
static void add_places(struct ArtAudioCommand *c, uint32_t channels, uint32_t bits)
{
    const uint64_t places = art_audio_places(channels);
    for (uint32_t i = 0; i < channels; i += 32 / bits) {
        uint32_t word = 0;
        for (uint32_t j = 0; j < 32 / bits && i + j < channels; ++j)
            word |= (uint32_t)(places >> 8*(i + j) & 0xff) << bits*j;
        add(c, word);
    }
}

// How one sample lies in memory. 24 bits use the lower ones of a word.
static void add_sample(struct ArtAudioCommand *c, const struct ArtFormat *f)
{
    enum { LOWER = 1 };
    add(c, halves(f->bits, LOWER));
    add(c, halves(f->bits == 16 ? 16 : 32, f->bits - 1));
}

static void add_i2s(struct ArtAudioCommand *c, const struct ArtGraph *g)
{
    const struct ArtEndpoint *const e = g->endpoint;
    const uint32_t start = block(c, interface(g), I2S_INTERFACE);
    add(c, e->group);
    add(c, e->index);
    add(c, halves(e->lines, !e->follows));
    close(c, start);
}

static void add_codec(struct ArtAudioCommand *c, const struct ArtGraph *g)
{
    const struct ArtEndpoint *const e = g->endpoint;
    uint32_t start = block(c, interface(g), CODEC_INTERFACE);
    add(c, e->group);
    add(c, e->index);
    add(c, e->lines);
    close(c, start);
    start = block(c, interface(g), POWER_MODE);
    add(c, 0);
    close(c, start);
}

static void add_slots(struct ArtAudioCommand *c, const struct ArtGraph *g)
{
    enum { FRAME_US = 1000, LONGEST_US = 100000 };
    const struct ArtEndpoint *const e = g->endpoint;
    uint32_t start = block(c, interface(g), SLOTS_INTERFACE);
    add(c, halves(e->group, e->index));
    add(c, halves(e->mode, e->shared));
    add(c, e->slots);
    add(c, halves(e->count, e->width));
    add(c, e->lines);
    add(c, e->format.rate);
    add(c, halves(!e->follows, e->sync));
    add(c, halves(e->inverted, e->delay));
    add(c, e->follows);  // the bit clock too, and neither edge is swapped
    close(c, start);
    start = block(c, interface(g), FRAME_TIME);
    add_four(c, FRAME_US, 0, 1, LONGEST_US);  // always the first number, so the range does not matter
    close(c, start);
}

void art_command_shape(struct ArtAudioCommand *c, const struct ArtGraph *g)
{
    // What leaves the converter is for the interface to play and for the memory to record.
    const struct ArtFormat *const memory = g->format, *const wire = &g->endpoint->format;
    const struct ArtFormat *const after = g->record ? memory : wire;
    begin(c, ART_SERVICE_GRAPHS, ART_ASK_SET);

    if (g->endpoint->kind == ART_ENDPOINT_I2S) add_i2s(c, g);
    else if (g->endpoint->kind == ART_ENDPOINT_CODEC) add_codec(c, g);
    else add_slots(c, g);
    uint32_t start = block(c, interface(g), INTERFACE_FORMAT);
    add(c, wire->rate);
    add(c, halves(wire->bits, wire->channels));
    add(c, FIXED_POINT);
    close(c, start);
    if (g->endpoint->kind != ART_ENDPOINT_SLOTS) {
        start = block(c, interface(g), FRAME_FACTOR);
        add(c, 1);
        close(c, start);
    }

    start = block(c, converter(g), CONVERTER_FORMAT);
    add(c, after->rate);
    add(c, halves(after->bits, after->channels));
    add_places(c, after->channels, 16);
    close(c, start);

    start = block(c, coder(g), CODER_FORMAT);
    add(c, FIXED_POINT);
    add(c, PCM);
    add(c, 16u + memory->channels);
    add_sample(c, memory);
    add(c, halves(LITTLE_ENDIAN, g->record ? ALTERNATING : SEPARATE));
    add(c, halves(0, memory->channels));
    add_places(c, memory->channels, 8);
    close(c, start);
    end(c);
}

void art_command_format(struct ArtAudioCommand *c, const struct ArtGraph *g)
{
    const struct ArtFormat *const f = g->format;
    begin(c, art_graph_memory(g), ART_ASK_SET);
    const uint32_t start = block(c, art_graph_memory(g), MEMORY_FORMAT);
    add(c, FIXED_POINT);
    add(c, PCM);
    add(c, 16u + f->channels);
    add(c, f->rate);
    add_sample(c, f);
    add(c, halves(LITTLE_ENDIAN, f->channels));
    add_places(c, f->channels, 8);
    close(c, start);
    end(c);
}

void art_command_graph(struct ArtAudioCommand *c, const struct ArtGraph *g, uint32_t opcode)
{
    begin(c, ART_SERVICE_GRAPHS, opcode);
    const uint32_t start = block(c, ART_SERVICE_GRAPHS, GRAPH_LIST);
    add(c, 1);
    add(c, sub_graph(g));
    close(c, start);
    end(c);
}

void art_command_state(struct ArtAudioCommand *c)
{
    begin(c, ART_SERVICE_GRAPHS, ART_ASK_STATE);
}

void art_command_clock(struct ArtAudioCommand *c, const struct ArtEndpoint *e, bool on)
{
    begin(c, ART_SERVICE_CLOCKS, on ? ART_ASK_CLOCK_ON : ART_ASK_CLOCK_OFF);
    const uint32_t start = block(c, ART_SERVICE_CLOCKS, CLOCK);
    add(c, 1);
    add(c, e->clock);
    if (on) {
        add(c, e->hertz);
        add(c, 1);  // shared with others
        add(c, 0);  // from the usual source
    }
    close(c, start);
    end(c);
}

// The commands for memory have their data in the place of the first words.

void art_command_map(struct ArtAudioCommand *c, uint64_t address, uint32_t bytes)
{
    enum { POOL = 3 };
    c->to = ART_SERVICE_GRAPHS;
    c->opcode = ART_ASK_MAP;
    c->count = 0;
    add(c, halves(POOL, 1));
    add(c, 0);
    add(c, (uint32_t)address);
    add(c, (uint32_t)(address >> 32));
    add(c, bytes);
}

void art_command_unmap(struct ArtAudioCommand *c, uint32_t handle)
{
    c->to = ART_SERVICE_GRAPHS;
    c->opcode = ART_ASK_UNMAP;
    c->count = 0;
    add(c, handle);
}

void art_command_buffer(struct ArtAudioCommand *c, const struct ArtGraph *g, uint32_t handle, uint64_t address,
                        uint32_t bytes)
{
    enum { WITHOUT_TIME = 0xff00 };
    c->to = art_graph_memory(g);
    c->opcode = g->record ? ART_ASK_READ : ART_ASK_WRITE;
    c->count = 0;
    add_four(c, (uint32_t)address, (uint32_t)(address >> 32), handle, bytes);
    if (!g->record) {
        add(c, 0);
        add(c, 0);
        add(c, WITHOUT_TIME);
    }
    add_four(c, 0, 0, 0, 0);
}
