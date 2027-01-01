// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtGpu/GmuImage.h"

// Record: address, length, type, value, then the contents without padding. All little endian.
enum { HEADER_BYTES = 16, FILE_LIMIT = 1 << 24 };
// Types. A record without contents asks for memory or announces a version. The
// two capability records are the only ones with one and two bytes.
enum {
    MEMORY = 1, CORE = 2, POWER = 4, MESSAGES = 6, LASTING_MEMORY = 7,
    CAPABILITIES = 2, MORE_CAPABILITIES = 3
};
static const uint32_t CONTENTS = 0xefbeadde;

static uint32_t get32(const uint8_t *p)
{
    return p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

static bool within(uint32_t address, uint32_t bytes, uint32_t from, uint32_t size)
{
    return address >= from && address - from <= size && bytes <= size - (address - from);
}

static bool apart(uint32_t address, uint32_t bytes, uint32_t from, uint32_t size)
{
    return (uint64_t)address + bytes <= from || (uint64_t)from + size <= address;
}

static bool in_tcm(uint32_t address, uint32_t bytes)
{
    return within(address, bytes, ART_GMU_ITCM, ART_GMU_TCM_BYTES) ||
           within(address, bytes, ART_GMU_DTCM, ART_GMU_TCM_BYTES);
}

static bool add(struct ArtGmuSpan *list, uint8_t *count, unsigned limit, uint32_t address, uint32_t bytes,
                uint32_t offset)
{
    if (*count == limit) return false;
    for (unsigned i = 0; i < *count; ++i) if (!apart(address, bytes, list[i].address, list[i].bytes)) return false;
    list[*count].address = address;
    list[*count].bytes = bytes;
    list[*count].offset = offset;
    ++*count;
    return true;
}

static bool words(uint32_t address, uint32_t bytes)
{
    return bytes && !((address | bytes) & 3) && bytes - 1 <= UINT32_MAX - address;
}

static bool read_all(const uint8_t *file, size_t bytes, struct ArtGmuImage *out)
{
    out->core = out->power = out->messages = 0;
    out->spans = out->blocks = 0;
    for (size_t at = 0; at < bytes;) {
        if (bytes - at < HEADER_BYTES) return false;
        const uint32_t address = get32(file + at), length = get32(file + at + 4);
        const uint32_t type = get32(file + at + 8), value = get32(file + at + 12);
        at += HEADER_BYTES;
        if (length > bytes - at) return false;
        if (!length && (type == MEMORY || type == LASTING_MEMORY)) {
            if (!words(address, value)) return false;
            if (!in_tcm(address, value) &&
                (!apart(address, value, ART_GMU_ITCM, ART_GMU_TCM_BYTES) ||
                 !apart(address, value, ART_GMU_DTCM, ART_GMU_TCM_BYTES) ||
                 !add(out->span, &out->spans, ART_GMU_SPANS, address, value, 0))) return false;
        } else if (!length) {
            if (type < CORE || type > MESSAGES || address) return false;
            if (type == CORE) out->core = value;
            if (type == POWER) out->power = value;
            if (type == MESSAGES) out->messages = value;
        } else if (type == CONTENTS) {
            if (value != CONTENTS || !words(address, length) ||
                !add(out->block, &out->blocks, ART_GMU_BLOCKS, address, length, (uint32_t)at)) return false;
        } else if ((type != CAPABILITIES && type != MORE_CAPABILITIES) || length > 2 || address || value) {
            return false;
        }
        at += length;
    }
    // The processor starts with the vectors at address zero.
    bool vectors = false;
    for (unsigned b = 0; b < out->blocks; ++b) {
        const struct ArtGmuSpan *block = &out->block[b];
        bool covered = in_tcm(block->address, block->bytes);
        for (unsigned i = 0; i < out->spans; ++i)
            covered |= within(block->address, block->bytes, out->span[i].address, out->span[i].bytes);
        if (!covered) return false;
        vectors |= !block->address;
    }
    return vectors && out->core && out->messages;
}

bool art_gmu_parse(const uint8_t *file, size_t bytes, struct ArtGmuImage *out)
{
    struct ArtGmuImage image;
    if (!file || !out || bytes > FILE_LIMIT || !read_all(file, bytes, &image)) return false;
    out->core = image.core;
    out->power = image.power;
    out->messages = image.messages;
    out->spans = image.spans;
    out->blocks = image.blocks;
    // Unused entries read as zero. Assigned one by one because a structure copy may call memcpy.
    for (unsigned i = 0; i < ART_GMU_SPANS; ++i) {
        const bool used = i < image.spans;
        out->span[i].address = used ? image.span[i].address : 0;
        out->span[i].bytes = used ? image.span[i].bytes : 0;
        out->span[i].offset = 0;
    }
    for (unsigned i = 0; i < ART_GMU_BLOCKS; ++i) {
        const bool used = i < image.blocks;
        out->block[i].address = used ? image.block[i].address : 0;
        out->block[i].bytes = used ? image.block[i].bytes : 0;
        out->block[i].offset = used ? image.block[i].offset : 0;
    }
    return true;
}
