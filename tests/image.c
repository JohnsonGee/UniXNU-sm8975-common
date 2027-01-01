// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include <inttypes.h>
#include <string.h>
#include "bridge.h"
#include "ArtCore/Image.h"

static uint64_t wide(void)
{
    uint64_t v;
    if (scanf("%" SCNx64, &v) != 1) abort();
    return v;
}

static void arguments(void)
{
    static const uint8_t nothing[100];
    struct ArtImage image;
    struct ArtSegment segment;
    uint8_t out[4];
    memset(&image, 0x5a, sizeof(image));
    require(!art_image_open(0, nothing, sizeof(nothing), 0x1000, 0x1000));
    require(!art_image_open(&image, 0, 100, 0x1000, 0x1000));
    require(!art_image_metadata(&image, out, 4) && !art_image_segment(&image, 0, &segment));
    require(!art_image_metadata(0, out, 4) && !art_image_segment(0, 0, &segment));
}

static void describe(const struct ArtImage *image)
{
    struct ArtSegment s;
    uint8_t *const metadata = malloc(image->metadata);
    if (!metadata) abort();
    require(!art_image_metadata(image, metadata, image->metadata - 1) && !art_image_metadata(image, 0, UINT64_MAX));
    require(art_image_metadata(image, metadata, image->metadata));
    printf(" %x %x %x %x", image->movable, image->split, image->size, image->metadata);
    for (uint32_t i = 0; i < image->metadata; ++i) printf(" %x", metadata[i]);
    free(metadata);
    require(!art_image_segment(image, 0, 0) && !art_image_segment(image, image->segments, &s));
    for (uint32_t i = 0; i < image->segments; ++i)
        if (art_image_segment(image, i, &s)) printf(" %x %x %x %x %x", i, s.from, s.to, s.bytes, s.total);
}

int main(void)
{
    arguments();
    char op;
    while (scanf(" %c", &op) == 1) {
        const uint32_t bytes = number();
        // Exactly as long as the file, so that reading past it is noticed
        uint8_t *const file = malloc(bytes ? bytes : 1);
        if (!file) abort();
        for (uint32_t i = 0; i < bytes; ++i) file[i] = (uint8_t)number();
        const uint64_t memory = wide(), memory_bytes = wide();
        struct ArtImage image;
        memset(&image, 0x5a, sizeof(image));
        const bool ok = art_image_open(&image, file, bytes, memory, memory_bytes);
        printf("= %x", ok);
        if (ok) describe(&image);
        else require(!art_image_metadata(&image, file, UINT64_MAX) && !image.file);
        puts("");
        fflush(stdout);
        free(file);
    }
    return 0;
}
