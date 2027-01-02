// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtDisplay/Hfi.h"

// Words of the headers. The first one of both has the size in its lower bits.
enum { SIZE = 0, OBJECT = 4, ID = 16, PACKETS = 28, SIZE_BITS = 24 };
enum { COMMAND = 4, FLAGS = 8, DISPLAY = 12, PACKET_ID = 16, PACKET_SIZE_BITS = 21 };
enum { WORDS_SHIFT = 24 };  // in the key of a property

static void store(struct ArtHfiOut *o, uint32_t at, uint32_t value)
{
    if (!o->wrong) art_put(o->memory, at, value);
}

void art_hfi_put(struct ArtHfiOut *o, uint32_t word)
{
    if (o->at == o->end) o->wrong = true;
    store(o, o->at, word);
    if (!o->wrong) o->at += 4;
}

// Both headers have eight words, and the last ones begin with zero.
static void put_header(struct ArtHfiOut *o, uint32_t a, uint32_t b, uint32_t c, uint32_t d, uint32_t e)
{
    art_hfi_put(o, a);
    art_hfi_put(o, b);
    art_hfi_put(o, c);
    art_hfi_put(o, d);
    art_hfi_put(o, e);
    for (uint32_t i = 0; i < 3; ++i) art_hfi_put(o, 0);
}

void art_hfi_begin(struct ArtHfiOut *o, const struct ArtIo *memory, uint32_t at, uint32_t bytes, uint32_t about,
                   uint32_t display, uint32_t id)
{
    o->memory = memory;
    o->begin = o->at = at;
    o->end = at + bytes / 4*4;
    o->packet = o->packets = o->list = o->listed = o->due = 0;
    o->wrong = false;
    put_header(o, about << SIZE_BITS, display << 16, 0, 0, id);
}

static void finish_packet(struct ArtHfiOut *o)
{
    if (!o->packet) return;
    if (o->list && o->at != o->due) o->wrong = true;
    if (o->list) store(o, o->list, o->listed);
    if (!o->wrong) store(o, o->packet, art_get(o->memory, o->packet) | (o->at - o->packet));
    o->packet = o->list = 0;
}

void art_hfi_packet(struct ArtHfiOut *o, uint32_t command, uint32_t carries, uint32_t flags, uint32_t display,
                    uint32_t id)
{
    finish_packet(o);
    o->packet = o->at;
    ++o->packets;
    put_header(o, carries << PACKET_SIZE_BITS, command, flags, display, id);
}

void art_hfi_list(struct ArtHfiOut *o)
{
    o->list = o->at;
    o->listed = 0;
    art_hfi_put(o, 0);
    o->due = o->at;
}

void art_hfi_property(struct ArtHfiOut *o, uint32_t property, uint32_t words)
{
    if (!o->list || o->at != o->due || words > 0xff) o->wrong = true;
    art_hfi_put(o, property | words << WORDS_SHIFT);
    ++o->listed;
    o->due = o->at + 4*words;
}

void art_hfi_one(struct ArtHfiOut *o, uint32_t property, uint32_t word)
{
    art_hfi_property(o, property, 1);
    art_hfi_put(o, word);
}

void art_hfi_wide(struct ArtHfiOut *o, uint32_t property, uint64_t value)
{
    art_hfi_property(o, property, 3);
    art_hfi_put(o, 0);
    art_hfi_put(o, (uint32_t)value);
    art_hfi_put(o, (uint32_t)(value >> 32));
}

uint32_t art_hfi_end(struct ArtHfiOut *o)
{
    finish_packet(o);
    if (o->wrong || !o->packets) return 0;
    store(o, o->begin + PACKETS, o->packets);
    const uint32_t bytes = o->at - o->begin;
    store(o, o->begin, art_get(o->memory, o->begin) | bytes);
    return bytes;
}

bool art_hfi_open(struct ArtHfiIn *in, const struct ArtIo *memory, uint32_t at, uint32_t bytes)
{
    in->packets = 0;
    in->wrong = true;
    if (bytes < ART_HFI_HEADER) return false;
    const uint32_t size = art_get(memory, at + SIZE) & ((1u << SIZE_BITS) - 1);
    if (size < ART_HFI_HEADER || size > bytes || size % 4) return false;
    in->memory = memory;
    in->at = at + ART_HFI_HEADER;
    in->end = at + size;
    in->id = art_get(memory, at + ID);
    in->packets = art_get(memory, at + PACKETS);
    in->wrong = false;
    return true;
}

bool art_hfi_next(struct ArtHfiIn *in, struct ArtHfiPacket *p)
{
    if (!in->packets) return false;
    --in->packets;
    const uint32_t left = in->end - in->at;
    const uint32_t size = left < ART_HFI_PACKET ? 0 : art_get(in->memory, in->at) & ((1u << PACKET_SIZE_BITS) - 1);
    if (size < ART_HFI_PACKET || size > left || size % 4) {
        in->packets = 0;
        in->wrong = true;
        return false;
    }
    p->command = art_get(in->memory, in->at + COMMAND);
    p->flags = art_get(in->memory, in->at + FLAGS);
    p->display = art_get(in->memory, in->at + DISPLAY) & 0xffff;
    p->id = art_get(in->memory, in->at + PACKET_ID);
    p->at = in->at + ART_HFI_PACKET;
    p->words = (size - ART_HFI_PACKET) / 4;
    in->at += size;
    return true;
}

uint32_t art_hfi_get(const struct ArtHfiIn *in, const struct ArtHfiPacket *p, uint32_t index)
{
    return index < p->words ? art_get(in->memory, p->at + 4*index) : 0;
}

bool art_hfi_property_next(const struct ArtHfiIn *in, const struct ArtHfiPacket *packet, struct ArtHfiProperty *p)
{
    if (!p->next) {
        p->next = 1;
        p->left = art_hfi_get(in, packet, 0);
    }
    if (!p->left || p->next >= packet->words) return false;
    const uint32_t key = art_hfi_get(in, packet, p->next);
    p->property = key & 0xfffff;
    p->words = key >> WORDS_SHIFT;
    p->value = p->next + 1;
    if (p->words > packet->words - p->value) return false;
    p->next = p->value + p->words;
    --p->left;
    return true;
}
