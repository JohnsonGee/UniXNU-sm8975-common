// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Whole messages on one channel of a link (GLINK). This puts the parts together
// and keeps account of the buffers that both sides have lent each other.
#pragma once
#include "ArtRemote/Glink.h"

#ifdef __cplusplus
extern "C" {
#endif

// Buffers of the other side that are remembered, and the longest message that
// can be sent with its head. Longer ones would need more than one record.
enum { ART_MESSAGE_LENT = 32, ART_MESSAGE_LIMIT = 0x2000, ART_MESSAGE_HEAD = 8 };

// Private to the kit. A bit stands for one of our buffers.
struct ArtMessages {
    struct ArtGlink *link;  // null while closed
    uint32_t channel;
    uint8_t *in;
    uint32_t room;
    struct { uint32_t number, bytes; bool busy; } lent[ART_MESSAGE_LENT];
    uint32_t current, filled;       // buffer of the message that arrives in parts
    uint32_t taken, spoiled, due;   // with data, of a broken message, to be returned
    uint32_t dropped;               // messages that broke the rules of the channel
    bool asked;
};

enum ArtSent {
    ART_SENT_NEVER,  // not now and not later
    ART_SENT_LATER,  // nothing was sent, try again after more records
    ART_SENT
};

// Call this after art_glink_open. in has room for the largest message that the
// channel can receive.
bool art_messages_open(struct ArtMessages *messages, struct ArtGlink *link, uint32_t channel, void *in,
                          uint32_t room);

// Forget all buffers after the channel was opened or closed or the link failed.
void art_messages_reset(struct ArtMessages *messages);

// Take a record that art_glink_next has reported for the channel. If it ends a
// message, buffer is not zero and the message is in the memory of the owner. The
// owner must be done with it before the next record.
bool art_messages_take(struct ArtMessages *messages, uint32_t bytes, uint32_t *buffer, uint32_t *length);

// The buffer of a message goes back as soon as there is room in the ring.
void art_messages_done(struct ArtMessages *messages, uint32_t buffer);
void art_messages_flush(struct ArtMessages *messages);

// Send one message: some words, then the data, then zeros up to a multiple of
// four bytes. If no buffer of the other side is large enough, it is asked for one.
enum ArtSent art_messages_send(struct ArtMessages *messages, const uint32_t *head, uint32_t words,
                                  const void *data, uint32_t bytes);

#ifdef __cplusplus
}
#endif
