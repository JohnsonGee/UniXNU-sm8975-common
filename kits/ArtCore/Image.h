// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Signed firmware images of other processors. An image is either one .mbn file
// or an .mdt file with the headers and one file per segment, .b00 and up.
#pragma once
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

// Read these after opening, but do not change them.
struct ArtImage {
    const uint8_t *file;
    uint32_t headers, hash;  // size of the ELF headers and place of the hash segment
    uint32_t metadata;       // bytes that init_image needs
    uint32_t base;           // address of the image that lands at the start of the memory
    uint32_t size;           // bytes that mem_setup needs
    uint32_t segments;
    bool movable;            // mem_setup has to name the memory
    bool split;              // segments are in files of their own
};

// Copy bytes from the file to an offset in the memory and clear it up to total.
struct ArtSegment {
    uint32_t from;  // offset in the file, or zero in the file of the segment
    uint32_t to, bytes, total;
};

// Check the headers in an .mdt or .mbn file against the memory that the device
// tree reserves for the processor. The file must stay in place while the image
// is in use. Nothing here checks a signature.
bool art_image_open(struct ArtImage *image, const void *file, uint64_t bytes, uint64_t memory,
                       uint64_t memory_bytes);

// Write the metadata for init_image.
bool art_image_metadata(const struct ArtImage *image, uint8_t *to, uint64_t bytes);

// Describe one segment after init_image and mem_setup, before auth_and_reset.
// False means that this one is not loaded. The file of a split segment must have
// exactly the given size. There is none if that is zero.
bool art_image_segment(const struct ArtImage *image, uint32_t index, struct ArtSegment *segment);

#ifdef __cplusplus
}
#endif
