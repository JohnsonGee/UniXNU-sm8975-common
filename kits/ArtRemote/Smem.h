// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Shared memory of all processors (SMEM). Numbered items are its only content.
#pragma once
#include "ArtCore/Io.h"

#ifdef __cplusplus
extern "C" {
#endif

// Numbers of the processors in this memory. Any stands for the items that all of
// them share.
enum { ART_HOST_MODEM = 1, ART_HOST_ADSP = 2, ART_HOST_ANY = 0xfffe };

// Private to the kit.
struct ArtSmem {
    struct ArtIo memory, locks;
    uint32_t table;  // offset of the partition table, zero while closed
    uint32_t partitions, items;
};

// Offsets in the memory, which stays valid until the next boot.
struct ArtSmemItem {
    uint32_t offset, bytes;
};

// Check what the boot firmware left without writing to it. memory is the region
// at 0x82700000 with its full size, mapped without a cache. locks reaches 0x4000
// bytes from 0x3ad3000. One pause is a millisecond or less. Other processors
// write to this memory, so every offset is checked again at each use.
bool art_smem_open(struct ArtSmem *smem, const struct ArtIo *memory, uint32_t bytes,
                      const struct ArtIo *locks);

// Find an item that is shared with this processor.
bool art_smem_find(const struct ArtSmem *smem, uint32_t host, uint32_t item, struct ArtSmemItem *found);

// Find an item of exactly this size or add it. An item cannot be removed. The
// content of a new one is not cleared.
bool art_smem_claim(const struct ArtSmem *smem, uint32_t host, uint32_t item, uint32_t bytes,
                       struct ArtSmemItem *found);

// Take the lock back from a processor that was shut down while it held it.
bool art_smem_unlock_for(const struct ArtSmem *smem, uint32_t host);

#ifdef __cplusplus
}
#endif
