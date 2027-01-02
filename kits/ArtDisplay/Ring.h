// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// One direction of a queue between two processors, a split ring as in virtio 1.0.
// Only Link.c uses it.
#pragma once
#include "ArtCore/Io.h"

#ifdef __cplusplus
extern "C" {
#endif

enum { ART_RING_MOST = 64 };  // entries

// Private to the kit.
struct ArtRing {
    const struct ArtIo *memory;
    uint32_t entries, buffers;      // offsets in the memory
    uint32_t offered, used;         // the same for the rings of each side
    uint32_t size;
    uint16_t head, tail;            // entries that were lent and that came back
    uint64_t lent;                  // buffers that the other side may use
};

// Bytes of a ring. The next one begins right behind it, which is no multiple of four.
uint32_t art_ring_bytes(uint32_t size);

// at is the offset of a ring in cleared memory. The other side knows that memory
// by address. Each entry has one buffer of bytes, from the offset buffers on.
void art_ring_open(struct ArtRing *ring, const struct ArtIo *memory, uint32_t address, uint32_t at,
                   uint32_t size, uint32_t buffers, uint32_t bytes, bool receives);

// Lend a buffer. One that is filled has this many bytes.
void art_ring_lend(struct ArtRing *ring, uint32_t index, uint32_t bytes);

enum ArtTaken { ART_TAKEN_NONE, ART_TAKEN_ONE, ART_TAKEN_WRONG };

// Take one buffer back. It is wrong if the other side does not have it.
enum ArtTaken art_ring_take(struct ArtRing *ring, uint32_t *index, uint32_t *bytes);

#ifdef __cplusplus
}
#endif
