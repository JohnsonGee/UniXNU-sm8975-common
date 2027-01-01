// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Named channels to one processor (GLINK, version 1). This opens them and lends
// it receive buffers. The data itself stays with the owner of each channel.
#pragma once
#include "ArtRemote/Pipe.h"

#ifdef __cplusplus
extern "C" {
#endif

// Commands that are left to the owner. The first word of a record is the command
// and, in its upper half, the number that the other side gave the channel.
enum {
    ART_GLINK_BUFFERS = 5, ART_GLINK_DONE = 6, ART_GLINK_GRANTED = 8, ART_GLINK_DATA = 9,
    ART_GLINK_MORE = 12, ART_GLINK_DONE_KEEP = 14, ART_GLINK_SIGNALS = 15
};
enum { ART_GLINK_MAX_BUFFERS = 32, ART_GLINK_MAX_NAME = 31 };

// The owner fills in the first line. Our number of a channel is its index plus
// one, and its buffers have the numbers from one.
struct ArtChannel {
    const char *name;
    uint32_t bytes, buffers;  // size of a receive buffer and how many there are
    uint16_t remote;          // number that the other side uses, zero while closed
    uint8_t unanswered;       // our requests to open it
};

struct ArtGlink {
    struct ArtPipe pipe;
    struct ArtChannel *channels;
    uint32_t count;
    bool keeps;               // both sides can keep a buffer after its use
    bool failed;
};

enum ArtGlinkEvent {
    ART_GLINK_NOTHING,     // call again after signal 0 of the client
    ART_GLINK_OPENED,      // both numbers of the channel are known
    ART_GLINK_CLOSED,      // forget its buffers, also those of the other side
    ART_GLINK_RECORD,      // the first bytes in the pipe are for the owner
    ART_GLINK_FAILED       // restart the processor
};

// Call this while the processor is off, or once with running set if the boot
// firmware has started it. The channels stay in place.
bool art_glink_open(struct ArtGlink *link, const struct ArtSmem *smem, const struct ArtIo *ipcc,
                       uint32_t host, struct ArtSignal signal, bool running, struct ArtChannel *channels,
                       uint32_t count);

// Say hello once the processor runs. It opens its channels afterwards.
bool art_glink_start(struct ArtGlink *link);

// Handle what arrived up to the next event. The owner has to read a record and
// drop all of its bytes with art_pipe_skip before the next call.
enum ArtGlinkEvent art_glink_next(struct ArtGlink *link, uint32_t *channel, uint32_t *bytes);

// Lend a receive buffer again after its message was used.
bool art_glink_return(struct ArtGlink *link, uint32_t channel, uint32_t buffer);

// Ask for a buffer on the other side. The answer is a record.
bool art_glink_request(struct ArtGlink *link, uint32_t channel, uint32_t bytes);

#ifdef __cplusplus
}
#endif
