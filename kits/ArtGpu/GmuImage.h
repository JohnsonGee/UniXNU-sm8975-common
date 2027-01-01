// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// The firmware file of the GMU, the small processor that runs the power of the
// GPU. Pure computation without register access.
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
    ART_GMU_SPANS = 12, ART_GMU_BLOCKS = 8,
    // The two memories inside of the GMU, by the addresses that it uses itself
    ART_GMU_ITCM = 0, ART_GMU_DTCM = 0x10004000, ART_GMU_TCM_BYTES = 0x4000
};

struct ArtGmuSpan { uint32_t address, bytes, offset; };  // the offset counts from the start of the file

struct ArtGmuImage {
    uint32_t core, power, messages;                // versions that the file announces
    uint8_t spans, blocks;
    struct ArtGmuSpan span[ART_GMU_SPANS];   // memory that the board must map for the GMU, without offset
    struct ArtGmuSpan block[ART_GMU_BLOCKS]; // contents for that memory and for both TCMs
};

// Every record must be understood and complete. Contents must lie in one TCM or
// in one span. Neither spans nor contents may overlap. The file is not
// authenticated here, so compare its digest first. out is written only on success.
bool art_gmu_parse(const uint8_t *file, size_t bytes, struct ArtGmuImage *out);

#ifdef __cplusplus
}
#endif
