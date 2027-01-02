// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtLinks/RadioImage.h"

// ELF for 32 bits. Bits 26:24 of the flags of a segment give its kind.
enum {
    MAGIC = 0x464c457f, CLASS32_LITTLE = 0x0101, TABLE = 28, TABLE_ENTRY = 42, TABLE_COUNT = 44,
    HEADER_BYTES = 52, ENTRY_BYTES = 32,
    TYPE = 0, OFFSET = 4, ADDRESS = 12, FILE_BYTES = 16, MEMORY_BYTES = 20, FLAGS = 24,
    LOAD = 1, KIND = 7 << 24, HEADERS = 7 << 24, HASHES = 2 << 24
};

static uint32_t half(const uint8_t *p) { return p[0] | (uint32_t)p[1] << 8; }
static uint32_t word(const uint8_t *p) { return half(p) | half(p + 2) << 16; }

static bool starts(const uint8_t *file, uint32_t bytes)
{
    return bytes >= HEADER_BYTES && word(file) == MAGIC;
}

static enum ArtRadioCheck segments(const uint8_t *file, uint32_t bytes)
{
    if (!starts(file, bytes) || half(file + 4) != CLASS32_LITTLE || word(file + TABLE) != HEADER_BYTES ||
        half(file + TABLE_ENTRY) != ENTRY_BYTES) return ART_RADIO_NO_IMAGE;
    const uint32_t count = half(file + TABLE_COUNT), headers = HEADER_BYTES + ENTRY_BYTES*count;
    if (headers > bytes) return ART_RADIO_CUT;
    bool hashed = false, loads = false;
    for (uint32_t i = 0; i < count; ++i) {
        const uint8_t *const entry = file + HEADER_BYTES + ENTRY_BYTES*i;
        const uint32_t kind = word(entry + FLAGS) & KIND, length = word(entry + FILE_BYTES);
        // The first one stands for the headers. The chip checks it like the others.
        if (!i && (kind != HEADERS || word(entry + OFFSET) || length < headers)) return ART_RADIO_NO_IMAGE;
        if (length && (uint64_t)word(entry + OFFSET) + length > bytes) return ART_RADIO_CUT;
        if (kind == HASHES && length) hashed = true;
        if (word(entry + TYPE) != LOAD) continue;
        const uint32_t total = word(entry + MEMORY_BYTES);
        if (length > total || (uint64_t)word(entry + ADDRESS) + total > 1ull << 32) return ART_RADIO_CUT;
        if (length) loads = true;
    }
    return hashed && loads ? ART_RADIO_FITS : ART_RADIO_NO_IMAGE;
}

// Return the place behind the next text that begins with key, from a place on, or zero.
static uint32_t find(const uint8_t *file, uint32_t bytes, uint32_t from, const char *key)
{
    for (; from < bytes; ++from) {
        uint32_t i = 0;
        while (key[i] && i < bytes - from && file[from + i] == (uint8_t)key[i]) ++i;
        if (!key[i]) return from + i;
    }
    return 0;
}

static bool follows(const uint8_t *file, uint32_t bytes, uint32_t at, const char *text)
{
    for (; *text; ++text, ++at)
        if (at >= bytes || file[at] != (uint8_t)*text) return false;
    return true;
}

static bool ends(const uint8_t *file, uint32_t bytes, uint32_t at)
{
    while (at < bytes && file[at]) ++at;
    return at < bytes;
}

// Both parts of the file may have a name. That of the Wi-Fi firmware starts with its family.
static uint32_t name(const uint8_t *file, uint32_t bytes)
{
    uint32_t found = 0;
    for (uint32_t at = 0; (at = find(file, bytes, at, "QC_IMAGE_VERSION_STRING=")) != 0;) {
        if (!follows(file, bytes, at, "WLAN.")) continue;
        if (!follows(file, bytes, at, "WLAN.CNG.") || !ends(file, bytes, at)) return 0;
        if (!found) found = at;
    }
    return found;
}

// The variant is a text such as 7850.wlanfw.eval_v2_TOQ, here for version 2 of another chip.
static uint32_t variant(const uint8_t *file, uint32_t bytes, uint8_t *version)
{
    *version = 0;
    for (uint32_t at = 0; (at = find(file, bytes, at, "IMAGE_VARIANT_STRING=")) != 0;) {
        if (!ends(file, bytes, at)) return 0;
        bool radio = false;
        for (uint32_t i = at; file[i]; ++i) {
            if (follows(file, bytes, i, ".wlanfw.")) radio = true;
            if (radio && follows(file, bytes, i, "_v") && file[i + 2] >= '1' && file[i + 2] <= '9' &&
                (!file[i + 3] || file[i + 3] == '_')) *version = file[i + 2] - '0';
        }
        if (radio) return at;
    }
    return 0;
}

enum ArtRadioCheck art_radio_image(const uint8_t *file, uint64_t bytes, uint8_t version, struct ArtRadioImage *image)
{
    if (!file || !image || bytes > (uint64_t)ART_RADIO_PIECE * ART_RADIO_PIECES) return ART_RADIO_NO_IMAGE;
    const uint32_t size = (uint32_t)bytes;
    // The file is a loader in a piece of its own and the firmware behind it, or one image that
    // has both. The loader fetches such an image again from its start.
    const bool two = size > ART_RADIO_PIECE && starts(file + ART_RADIO_PIECE, size - ART_RADIO_PIECE);
    struct ArtRadioImage found = {
        .bytes = size, .loader_bytes = size < ART_RADIO_PIECE ? size : ART_RADIO_PIECE,
        .main = two ? ART_RADIO_PIECE : 0
    };
    enum ArtRadioCheck result = segments(file, two ? ART_RADIO_PIECE : size);
    if (result == ART_RADIO_FITS && two) result = segments(file + found.main, size - found.main);
    if (result != ART_RADIO_FITS) return result;
    found.name = name(file, size);
    if (!found.name) return ART_RADIO_OTHER_CHIP;
    found.variant = variant(file, size, &found.version);
    if (found.version && found.version != version) return ART_RADIO_OTHER_VERSION;
    *image = found;
    return ART_RADIO_FITS;
}
