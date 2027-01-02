// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Reads messages in the format of Protocol Buffers and turns their floating point numbers
// into integers, because a kernel has no registers for them.
#pragma once
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

// How the value of a field is stored
enum { ART_FIELD_NUMBER = 0, ART_FIELD_64 = 1, ART_FIELD_BYTES = 2, ART_FIELD_32 = 5 };

struct ArtField {
    uint32_t number, kind;
    uint64_t value;       // unless it has bytes
    const uint8_t *data;  // null without bytes
    uint32_t bytes;
};

struct ArtFields {
    const uint8_t *at;
    uint32_t rest;
    bool wrong;
};

struct ArtFields art_fields(const uint8_t *data, uint32_t bytes);

// The next field. After false, wrong tells whether the message was broken or just at its end.
bool art_field_next(struct ArtFields *fields, struct ArtField *field);

// Millionths of a float, rounded. False if it is no number. Large ones are limited to 2^62.
bool art_float_read(uint32_t bits, int64_t *millionths);

// The nearest float to some thousandths
uint32_t art_float_write(uint32_t thousandths);

#ifdef __cplusplus
}
#endif
