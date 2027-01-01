// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// RAW images of a camera or the test generator and the way they reach the
// receiver.
#pragma once
#include "ArtCore/Io.h"

#ifdef __cplusplus
extern "C" {
#endif

enum {
    ART_CSI_GENERATOR = 6  // source of the test generator. The CSI PHYs are 0 to 5.
};

struct ArtCsiLink {
    uint8_t source;
    bool cphy;
    uint8_t lanes;   // 1 to 4 lanes of D-PHY without the clock, or 1 to 3 trios of C-PHY
    uint16_t order;  // lane of the PHY that carries each logical lane, lane 0 in the low four bits, unused ones 0
};

struct ArtCsiStream {
    struct ArtCsiLink link;
    uint8_t channel;         // virtual channel, up to 15 on D-PHY and 31 on C-PHY
    uint8_t type;            // CSI-2 data type, 0x28 (RAW6) to 0x2f (RAW20)
    uint8_t bits;            // per pixel. Must be the one of the data type.
    uint16_t width, height;  // in pixels. A packed line must end on a whole byte.
    uint32_t stride;         // bytes of a packed line rounded up to 16
    bool epd;                // packets end with the EPD of CSI-2, which the generator does not send
};

// Bytes of a packed image in memory, or zero if the stream cannot be received.
uint32_t art_csi_bytes(const struct ArtCsiStream *stream);

// The rest is internal to the kit. Returns the lanes in use as a mask, or zero
// for a link that cannot work.
static inline uint32_t art_csi_lanes(const struct ArtCsiLink *link)
{
    const unsigned most = link->cphy ? 3 : 4;
    uint32_t used = 0;
    if (!link->lanes || link->lanes > most || link->order >> 4*link->lanes) return 0;
    for (unsigned i = 0; i < link->lanes; ++i) {
        const unsigned lane = link->order >> 4*i & 15;
        if (lane >= most || used & 1u << lane) return 0;
        used |= 1u << lane;
    }
    return used;
}

#ifdef __cplusplus
}
#endif
