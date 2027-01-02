// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include <stddef.h>
#include "ArtSensor/Fields.h"

struct ArtFields art_fields(const uint8_t *data, uint32_t bytes)
{
    return (struct ArtFields){data, bytes, false};
}

static bool number(struct ArtFields *f, uint64_t *value)
{
    *value = 0;
    for (unsigned shift = 0; shift < 64 && f->rest; shift += 7) {
        const uint8_t byte = *f->at++;
        --f->rest;
        if (shift == 63 && byte > 1) return false;
        *value |= (uint64_t)(byte & 127) << shift;
        if (byte < 128) return true;
    }
    return false;
}

static bool take(struct ArtFields *f, uint64_t bytes, const uint8_t **data)
{
    if (bytes > f->rest) return false;
    *data = f->at;
    f->at += bytes;
    f->rest -= (uint32_t)bytes;
    return true;
}

static bool read(struct ArtFields *f, struct ArtField *out)
{
    uint64_t key, size;
    if (!number(f, &key) || key >> 32 || key < 8) return false;
    *out = (struct ArtField){(uint32_t)key >> 3, key & 7, 0, NULL, 0};
    const uint8_t *data;
    switch (out->kind) {
    case ART_FIELD_NUMBER: return number(f, &out->value);
    case ART_FIELD_BYTES:
        if (!number(f, &size) || !take(f, size, &out->data)) return false;
        out->bytes = (uint32_t)size;
        return true;
    case ART_FIELD_64: case ART_FIELD_32: size = out->kind == ART_FIELD_64 ? 8 : 4; break;
    default: return false;
    }
    if (!take(f, size, &data)) return false;
    for (unsigned i = 0; i < size; ++i) out->value |= (uint64_t)data[i] << 8*i;
    return true;
}

bool art_field_next(struct ArtFields *f, struct ArtField *field)
{
    if (f->wrong || !f->rest) return false;
    f->wrong = !read(f, field);
    return !f->wrong;
}

bool art_float_read(uint32_t bits, int64_t *millionths)
{
    const uint32_t exponent = bits >> 23 & 255;
    if (exponent == 255) return false;
    uint64_t value = 0;
    if (exponent) value = (uint64_t)((bits & 0x7fffff) | 0x800000)*1000000;  // below 2^44, the rest is too small
    const int shift = (int)exponent - 150;
    if (shift > 0) value = shift > 18 ? UINT64_C(1) << 62 : value << shift;
    if (shift < 0) value = shift < -45 ? 0 : (value + (UINT64_C(1) << (-shift - 1))) >> -shift;
    *millionths = bits >> 31 ? -(int64_t)value : (int64_t)value;
    return true;
}

uint32_t art_float_write(uint32_t thousandths)
{
    if (!thousandths) return 0;
    // Divide with as many bits behind the point as there is room for.
    const unsigned point = 32 + (unsigned)__builtin_clz(thousandths);
    uint64_t value = ((uint64_t)thousandths << point)/1000;
    unsigned top = 63 - (unsigned)__builtin_clzll(value);
    value = (value + (UINT64_C(1) << (top - 24))) >> (top - 23);
    if (value >> 24) {  // rounded up to the next power of two
        value >>= 1;
        ++top;
    }
    return (top + 127 - point) << 23 | ((uint32_t)value & 0x7fffff);
}
