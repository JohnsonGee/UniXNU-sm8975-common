// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Messages to and from the display processor (DCP). Its firmware owns the display
// hardware, so everything else in this kit goes through here.
#pragma once
#include "ArtDisplay/Ring.h"
#include "ArtRemote/Ipcc.h"

#ifdef __cplusplus
extern "C" {
#endif

// Signals of ART_CLIENT_DCP in both directions. Number 2 belongs to Smp2p.h.
enum { ART_DCP_POWER = 5, ART_DCP_QUEUE = 6 };

enum { ART_LINK_MEMORY = 0x12a000, ART_MESSAGE_BYTES = 0x1000, ART_LINK_QUEUES = 4 };

// Supplied by the kernel.
struct ArtLinkOwner {
    // ART_LINK_MEMORY bytes that the DCP sees at address. Nothing else may be in
    // these pages. They need no cache maintenance, and they stay until the DCP was
    // stopped. One pause is a millisecond.
    struct ArtIo memory;
    uint32_t address;        // 0x84000000 or up to 64 MiB above, a multiple of 0x1000
    struct ArtIo registers;  // 0x1000 bytes at 0x9c61000
    struct ArtIo ipcc;       // an opened controller
    void *context;
    // Whether the DCP has sent a signal since the last question about the same one.
    // Waiting functions ask this, so it must not depend on another call of the kit.
    bool (*arrived)(void *context, uint32_t number);
};

enum ArtLinkState { ART_LINK_CLOSED, ART_LINK_OPEN, ART_LINK_AWAKE, ART_LINK_RESTING, ART_LINK_LOST };

// Read state, but change nothing.
struct ArtLink {
    enum ArtLinkState state;
    struct ArtLinkOwner owner;
    struct ArtRing out, in[ART_LINK_QUEUES];  // the one with the highest priority first
    uint32_t queue, held;    // where the message that take returned has to go back to
    bool holds;
};

// Check what the owner supplies. Nothing is accessed yet.
bool art_link_open(struct ArtLink *link, const struct ArtLinkOwner *owner);

// Show the queues to a DCP that runs and wait up to ten seconds for each of its
// two answers. This works once for each start of the DCP. After a failure the link
// is lost: the DCP may still know the memory, so stop it before the next open.
bool art_link_connect(struct ArtLink *link);

// Let the DCP turn its clock off while every screen is off, and wake it again.
// Nothing can be sent in between. A DCP that does not wake up is lost.
bool art_link_rest(struct ArtLink *link);
bool art_link_wake(struct ArtLink *link);

// Find a free buffer of ART_MESSAGE_BYTES, which is an offset in the memory, then
// send the message that was written there. A buffer that is not sent stays free.
bool art_link_buffer(struct ArtLink *link, uint32_t *at);
bool art_link_send(struct ArtLink *link, uint32_t at, uint32_t bytes);

// Take the next message. It is valid until the next call of this function. Call it
// when ART_DCP_QUEUE arrived, or often, until it returns false.
bool art_link_take(struct ArtLink *link, uint32_t *at, uint32_t *bytes);

#ifdef __cplusplus
}
#endif
