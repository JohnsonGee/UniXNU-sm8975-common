// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// The Wi-Fi firmware of the WCN8850, one file for each version of the chip. Pure
// computation without register access.
#pragma once
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
    ART_RADIO_PIECE = 0x80000,   // the chip fetches the file in pieces of this size
    ART_RADIO_PIECES = 64
};

enum ArtRadioCheck {
    ART_RADIO_FITS,
    ART_RADIO_NO_IMAGE,       // not the kind of file that the chip starts from
    ART_RADIO_CUT,            // the file ends before a segment does, or a segment makes no sense
    ART_RADIO_OTHER_CHIP,     // it names another chip or none
    ART_RADIO_OTHER_VERSION   // it names another version of the chip
};

// Places count from the start of the file.
struct ArtRadioImage {
    uint32_t bytes;
    uint32_t loader_bytes;       // from the start, for the ROM of the chip
    uint32_t main;               // from here to the end, for the loader
    uint32_t name, variant;      // texts for a log that end with a zero byte. variant is zero without one.
    uint8_t version;             // of the chip, as the variant names it, or zero
};

// Check the file against the chip, whose major version art_radio_chip reads. Every segment
// must lie inside its image. The signature and the hashes are left to the chip. image is
// written only if it fits.
enum ArtRadioCheck art_radio_image(const uint8_t *file, uint64_t bytes, uint8_t version, struct ArtRadioImage *image);

#ifdef __cplusplus
}
#endif
