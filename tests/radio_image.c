// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Each request is the version of the chip and the size of a file, followed by the file.
#include <stdlib.h>
#include <string.h>
#include "bridge.h"
#include "ArtLinks/RadioImage.h"

static void arguments(void)
{
    static const uint8_t nothing[100];
    struct ArtRadioImage image;
    require(art_radio_image(0, 100, 2, &image) == ART_RADIO_NO_IMAGE);
    require(art_radio_image(nothing, 100, 2, 0) == ART_RADIO_NO_IMAGE);
    require(art_radio_image(nothing, UINT64_MAX, 2, &image) == ART_RADIO_NO_IMAGE);
    require(art_radio_image(nothing, 0x2000001, 2, &image) == ART_RADIO_NO_IMAGE);
}

int main(void)
{
    (void)bridge;
    arguments();
    uint32_t version, bytes;
    while (scanf("%x %x", &version, &bytes) == 2) {
        // A buffer of the exact size shows every access outside of the file.
        uint8_t *const file = malloc(bytes ? bytes : 1);
        if (!file || getchar() != '\n' || fread(file, 1, bytes, stdin) != bytes) abort();
        struct ArtRadioImage image, before;
        memset(&image, 0x5a, sizeof(image));
        before = image;
        const enum ArtRadioCheck result = art_radio_image(file, bytes, (uint8_t)version, &image);
        if (result != ART_RADIO_FITS) require(!memcmp(&image, &before, sizeof(image)));
        printf("= %x %x %x %x %x %x %x\n", result, image.bytes, image.loader_bytes, image.main, image.name,
               image.variant, image.version);
        fflush(stdout);
        free(file);
    }
    return 0;
}
