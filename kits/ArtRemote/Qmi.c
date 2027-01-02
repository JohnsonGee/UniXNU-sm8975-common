// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include <stddef.h>
#include "ArtRemote/Qmi.h"

enum { RESULT = 2 };  // field of every response: the result and the reason, 2 bytes each

static uint16_t half(const uint8_t *at)
{
    return (uint16_t)(at[0] | at[1] << 8);
}

static uint8_t *put(uint8_t *to, uint16_t value)
{
    to[0] = (uint8_t)value;
    to[1] = (uint8_t)(value >> 8);
    return to + 2;
}

bool art_qmi_read(const void *message, uint32_t length, struct ArtQmi *qmi)
{
    const uint8_t *const in = message;
    if (!in || !qmi || length < ART_QMI_HEADER) return false;
    *qmi = (struct ArtQmi){in[0], half(in + 1), half(in + 3), in + ART_QMI_HEADER, half(in + 5)};
    // QRTR fills a message with zeros up to a multiple of four bytes.
    const uint32_t rest = length - ART_QMI_HEADER;
    if (qmi->bytes > rest || rest - qmi->bytes > 3) return false;
    if (qmi->kind != ART_QMI_REQUEST && qmi->kind != ART_QMI_RESPONSE && qmi->kind != ART_QMI_INDICATION) return false;
    uint32_t at = 0;
    while (qmi->bytes - at >= ART_QMI_FIELD) {
        const uint32_t size = half(qmi->fields + at + 1);
        at += ART_QMI_FIELD;
        if (size > qmi->bytes - at) return false;
        at += size;
    }
    return at == qmi->bytes;
}

const uint8_t *art_qmi_field(const struct ArtQmi *qmi, uint8_t field, uint32_t *bytes)
{
    if (!qmi || !bytes) return NULL;
    for (uint32_t at = 0; at < qmi->bytes; at += ART_QMI_FIELD + *bytes) {
        *bytes = half(qmi->fields + at + 1);
        if (qmi->fields[at] == field) return qmi->fields + at + ART_QMI_FIELD;
    }
    *bytes = 0;
    return NULL;
}

bool art_qmi_accepted(const struct ArtQmi *response)
{
    uint32_t bytes;
    const uint8_t *const result = art_qmi_field(response, RESULT, &bytes);
    return result && bytes == 4 && !half(result);
}

uint8_t *art_qmi_request(uint8_t *to, uint16_t number, uint16_t id, uint16_t bytes)
{
    *to++ = ART_QMI_REQUEST;
    return put(put(put(to, number), id), bytes);
}

uint8_t *art_qmi_begin(uint8_t *to, uint8_t field, uint16_t bytes)
{
    *to++ = field;
    return put(to, bytes);
}
