// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtCore/Image.h"

// ELF for 32 bits. Bits 26:24 of the flags of a segment give its kind and bit 27
// says that it can be moved.
enum {
    MAGIC = 0x464c457f, CLASS32_LITTLE = 0x0101, TABLE = 28, TABLE_ENTRY = 42, TABLE_COUNT = 44,
    HEADER_BYTES = 52, ENTRY_BYTES = 32,
    TYPE = 0, OFFSET = 4, ADDRESS = 12, FILE_BYTES = 16, MEMORY_BYTES = 20, FLAGS = 24,
    LOAD = 1, KIND = 7 << 24, KIND_HASH = 2 << 24, MOVABLE = 1 << 27,
    PAGE = 0x1000
};

static uint32_t word(const uint8_t *p)
{
    return p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

static uint32_t half(const uint8_t *p)
{
    return p[0] | (uint32_t)p[1] << 8;
}

static uint32_t field(const struct ArtImage *image, uint32_t index, uint32_t offset)
{
    return word(image->file + HEADER_BYTES + ENTRY_BYTES*index + offset);
}

static bool hashes(const struct ArtImage *image, uint32_t index)
{
    return (field(image, index, FLAGS) & KIND) == KIND_HASH;
}

static bool loads(const struct ArtImage *image, uint32_t index)
{
    return field(image, index, TYPE) == LOAD && !hashes(image, index) && field(image, index, MEMORY_BYTES);
}

// The first segment stands for the headers.
static bool find_metadata(struct ArtImage *image, uint64_t bytes)
{
    image->headers = field(image, 0, FILE_BYTES);
    if (field(image, 0, TYPE) == LOAD || image->headers < HEADER_BYTES + ENTRY_BYTES*image->segments ||
        image->headers > bytes) return false;
    for (uint32_t i = 1; i < image->segments; ++i) {
        if (!hashes(image, i)) continue;
        const uint32_t length = field(image, i, FILE_BYTES);
        // An .mdt file holds only the two parts.
        const uint64_t metadata = (uint64_t)image->headers + length;
        image->hash = metadata == bytes ? image->headers : field(image, i, OFFSET);
        image->metadata = (uint32_t)metadata;
        return length && metadata <= UINT32_MAX && (uint64_t)image->hash + length <= bytes;
    }
    return false;
}

bool art_image_open(struct ArtImage *image, const void *file, uint64_t bytes, uint64_t memory,
                       uint64_t memory_bytes)
{
    if (!image) return false;
    image->file = 0;
    const uint8_t *const head = file;
    if (!head || bytes < HEADER_BYTES || word(head) != MAGIC || half(head + 4) != CLASS32_LITTLE ||
        word(head + TABLE) != HEADER_BYTES || half(head + TABLE_ENTRY) != ENTRY_BYTES) return false;
    image->segments = half(head + TABLE_COUNT);
    if (!image->segments || bytes < HEADER_BYTES + ENTRY_BYTES*image->segments) return false;
    image->file = head;
    image->movable = image->split = false;
    uint64_t lowest = UINT64_MAX, end = 0;
    bool valid = find_metadata(image, bytes);
    for (uint32_t i = 0; i < image->segments; ++i) {
        const uint64_t length = field(image, i, FILE_BYTES);
        if (length && field(image, i, OFFSET) + length > bytes) image->split = true;
        if (!loads(image, i)) continue;
        const uint64_t address = field(image, i, ADDRESS), total = field(image, i, MEMORY_BYTES);
        if (field(image, i, FLAGS) & MOVABLE) image->movable = true;
        if (length > total) valid = false;
        if (address < lowest) lowest = address;
        if (address + total > end) end = address + total;
    }
    // An image that cannot be moved has to fit where its addresses say.
    const uint64_t base = image->movable ? lowest : memory;
    end = (end + PAGE - 1) / PAGE * PAGE;
    if (!valid || !end || base % PAGE || memory % PAGE || lowest < base || base > UINT32_MAX ||
        end - base > memory_bytes || end - base > UINT32_MAX) {
        image->file = 0;
        return false;
    }
    image->base = (uint32_t)base;
    image->size = (uint32_t)(end - base);
    return true;
}

static void copy(uint8_t *to, const uint8_t *from, uint32_t bytes)
{
    // Volatile keeps the compiler from calling memcpy and suits uncached memory.
    volatile uint8_t *const out = to;
    for (uint32_t i = 0; i < bytes; ++i) out[i] = from[i];
}

bool art_image_metadata(const struct ArtImage *image, uint8_t *to, uint64_t bytes)
{
    if (!image || !image->file || !to || bytes < image->metadata) return false;
    copy(to, image->file, image->headers);
    copy(to + image->headers, image->file + image->hash, image->metadata - image->headers);
    return true;
}

bool art_image_segment(const struct ArtImage *image, uint32_t index, struct ArtSegment *segment)
{
    if (!image || !image->file || !segment || index >= image->segments || !loads(image, index)) return false;
    segment->from = image->split ? 0 : field(image, index, OFFSET);
    segment->to = field(image, index, ADDRESS) - image->base;
    segment->bytes = field(image, index, FILE_BYTES);
    segment->total = field(image, index, MEMORY_BYTES);
    return true;
}
