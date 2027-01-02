// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtDisplay/Ring.h"

// An entry has an address of eight bytes, a length of four, then two halves. Our
// ring has flags, a counter and one half for each entry. The ring of the other
// side begins at the next multiple of ALIGN and has pairs of index and length.
enum { ENTRY_BYTES = 16, LENGTH = 8, FLAGS = 12, WRITES = 2, COUNTER = 2, FIRST = 4, ALIGN = 1024, NO_INTERRUPT = 1 };

static uint32_t aligned(uint32_t value)
{
    return (value + ALIGN - 1) & ~(uint32_t)(ALIGN - 1);
}

// A ring can begin in the middle of a word, so everything goes in halves. Both
// halves of such a word are ours, or the other one is never used.
static uint16_t half(const struct ArtRing *r, uint32_t at)
{
    return (uint16_t)(art_get(r->memory, at & ~3u) >> (at & 2)*8);
}

static void put_half(const struct ArtRing *r, uint32_t at, uint32_t value)
{
    const uint32_t shift = (at & 2)*8, word = art_get(r->memory, at & ~3u);
    art_put(r->memory, at & ~3u, (word & ~(0xffffu << shift)) | (value & 0xffff) << shift);
}

static void put_word(const struct ArtRing *r, uint32_t at, uint32_t value)
{
    put_half(r, at, value);
    put_half(r, at + 2, value >> 16);
}

uint32_t art_ring_bytes(uint32_t size)
{
    return aligned(ENTRY_BYTES*size + 2*(3 + size)) + 2*3 + 8*size;
}

void art_ring_open(struct ArtRing *r, const struct ArtIo *memory, uint32_t address, uint32_t at, uint32_t size,
                   uint32_t buffers, uint32_t bytes, bool receives)
{
    r->memory = memory;
    r->entries = at;
    r->buffers = buffers;
    r->offered = at + ENTRY_BYTES*size;
    r->used = aligned(r->offered + 2*(3 + size));
    r->size = size;
    r->head = r->tail = 0;
    r->lent = 0;
    put_half(r, r->offered, NO_INTERRUPT);
    for (uint32_t i = 0; i < size; ++i) {
        put_word(r, at + ENTRY_BYTES*i, address + buffers + bytes*i);
        put_half(r, at + ENTRY_BYTES*i + FLAGS, receives ? WRITES : 0);
        if (receives) art_ring_lend(r, i, bytes);
    }
}

void art_ring_lend(struct ArtRing *r, uint32_t index, uint32_t bytes)
{
    put_word(r, r->entries + ENTRY_BYTES*index + LENGTH, bytes);
    put_half(r, r->offered + FIRST + 2*(r->head % r->size), index);
    r->lent |= UINT64_C(1) << index;
    // The counter comes last because it hands the buffer over.
    put_half(r, r->offered + COUNTER, ++r->head);
}

enum ArtTaken art_ring_take(struct ArtRing *r, uint32_t *index, uint32_t *bytes)
{
    const uint16_t waiting = (uint16_t)(half(r, r->used + COUNTER) - r->tail);
    if (!waiting) return ART_TAKEN_NONE;
    const uint32_t at = r->used + FIRST + 8*(r->tail % r->size);
    *index = art_get(r->memory, at);
    *bytes = art_get(r->memory, at + 4);
    if (waiting > r->size || *index >= r->size || !(r->lent >> *index & 1)) return ART_TAKEN_WRONG;
    r->lent &= ~(UINT64_C(1) << *index);
    ++r->tail;
    return ART_TAKEN_ONE;
}
