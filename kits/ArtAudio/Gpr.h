// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Packets to and from the services for audio (GPR), over the channel "adsp_apps" of
// a link to the ADSP.
#pragma once
#include "ArtRemote/Message.h"

#ifdef __cplusplus
extern "C" {
#endif

enum {
    ART_GPR_RECEIVE = 512,  // size of the channel's buffers
    ART_GPR_HEADER = 24,
    ART_GPR_LIMIT = ART_MESSAGE_LIMIT - ART_GPR_HEADER
};

struct ArtPacket {
    uint32_t from, to;  // numbers of services or of parts of a graph
    uint32_t token;     // comes back with the answer
    uint32_t opcode;
    const uint32_t *data;
    uint32_t words;
};

struct ArtGpr {
    struct ArtMessages messages;
    uint32_t buffer, length;  // the packet that is handled
    uint32_t refused;         // packets that made no sense
    bool open;
};

// Call this after art_glink_open. message is aligned to 4 bytes and as large as a
// buffer of the channel.
bool art_gpr_open(struct ArtGpr *gpr, struct ArtGlink *link, uint32_t channel, void *message, uint32_t bytes);

// Pass on an event of the link for this channel, and ART_GLINK_CLOSED after the
// processor was stopped. False if the record stays in the pipe, because the last
// packet is not done or the link failed.
bool art_gpr_feed(struct ArtGpr *gpr, enum ArtGlinkEvent event, uint32_t bytes);

// The packet that has arrived, again until art_gpr_done. False if there is none.
bool art_gpr_next(struct ArtGpr *gpr, struct ArtPacket *packet);
void art_gpr_done(struct ArtGpr *gpr);

enum ArtSent art_gpr_send(struct ArtGpr *gpr, const struct ArtPacket *packet);

#ifdef __cplusplus
}
#endif
