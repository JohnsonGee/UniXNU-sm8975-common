// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// The content of a message to or from a service that is reached through Qrtr.h (QMI):
// a header, then fields, each with a number of one byte, a length and data.
#pragma once
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
    ART_QMI_REQUEST = 0, ART_QMI_RESPONSE = 2, ART_QMI_INDICATION = 4,  // kinds
    ART_QMI_HEADER = 7,
    ART_QMI_FIELD = 3  // bytes before the data of a field
};

struct ArtQmi {
    uint8_t kind;
    uint16_t number;  // of a request, comes back with the response
    uint16_t id;      // what the message is about
    const uint8_t *fields;
    uint32_t bytes;
};

// False if it is no message, or if the length of anything in it is wrong.
bool art_qmi_read(const void *message, uint32_t length, struct ArtQmi *qmi);

// The data of a field of a message that was read. Null without the field.
const uint8_t *art_qmi_field(const struct ArtQmi *qmi, uint8_t field, uint32_t *bytes);

// The service did what the request asked for, as far as a response tells.
bool art_qmi_accepted(const struct ArtQmi *response);

// Write the header of a request or the beginning of a field. What follows has the given
// size. Both return the place behind what they wrote.
uint8_t *art_qmi_request(uint8_t *to, uint16_t number, uint16_t id, uint16_t bytes);
uint8_t *art_qmi_begin(uint8_t *to, uint8_t field, uint16_t bytes);

#ifdef __cplusplus
}
#endif
