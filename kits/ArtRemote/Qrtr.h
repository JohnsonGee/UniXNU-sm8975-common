// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Messages between the programs of two processors and the list of their services
// (QRTR), over the channel "IPCRTR" of a link. One struct serves one processor.
//
// Call art_qrtr_next until there is nothing, then feed it the next event of the
// link, and call it once more after the link had nothing either:
//
//     do {
//         while ((event = art_qrtr_next(&qrtr, &item)) != ART_QRTR_NOTHING) ...
//         found = art_glink_next(&link, &channel, &bytes);
//         if (found == ART_GLINK_NOTHING || found == ART_GLINK_FAILED || channel == ours)
//             art_qrtr_feed(&qrtr, found, bytes);
//     } while (found != ART_GLINK_NOTHING && found != ART_GLINK_FAILED);
//     while ((event = art_qrtr_next(&qrtr, &item)) != ART_QRTR_NOTHING) ...
//
// An owner without room for a message leaves the loop and comes back later. Until
// then everything behind the message waits in the ring, also for other channels.
#pragma once
#include "ArtRemote/Message.h"

#ifdef __cplusplus
extern "C" {
#endif

// A port belongs to one program. Those of ours are numbers that the owner gives
// out. The last ones belong to the protocol itself.
#define ART_QRTR_CONTROL UINT32_C(0xfffffffe)
enum {
    ART_QRTR_US = 1,                 // number of this processor
    ART_QRTR_RECEIVE = 0x4400,       // size of the channel's buffers
    ART_QRTR_HEADER = 32,
    ART_QRTR_LIMIT = ART_MESSAGE_LIMIT - ART_QRTR_HEADER,  // bytes in one message that we send
    ART_QRTR_FLOWS = 32
};

// A service of another processor. The place is free while port is zero.
struct ArtQrtrService {
    uint32_t service, instance, node, port;
};

// A service of ours. The owner fills in the first line.
struct ArtQrtrOffer {
    uint32_t service, instance, port;
    bool shown, told;  // wanted by the owner, known to the other side
};

// Memory of the owner. It stays in place.
struct ArtQrtrMemory {
    void *message;              // aligned to 4 bytes, as large as a buffer of the channel
    uint32_t bytes;
    struct ArtQrtrService *services;
    uint32_t places;
    struct ArtQrtrOffer *offers;  // null without services of ours
    uint32_t offered;
};

// The owner may read the lines with a comment.
struct ArtQrtr {
    struct ArtMessages messages;
    struct ArtQrtrMemory memory;
    struct { uint32_t node, port, sent; } flows[ART_QRTR_FLOWS];
    struct { uint32_t node, port, to; } confirm[ART_GLINK_MAX_BUFFERS];
    uint32_t buffer, length;    // the packet that is handled
    uint32_t node;              // number of the other processor, if up
    uint32_t refused, missed;   // packets that made no sense, services without a free place
    bool up;                    // the other side has said hello
    bool open, said, left, ending, shown;
};

enum ArtQrtrEvent {
    ART_QRTR_NOTHING,
    ART_QRTR_UP,       // node has said hello
    ART_QRTR_FOUND,    // service and instance are at node and port
    ART_QRTR_LOST,     // no longer, and its port may be given to somebody else
    ART_QRTR_LEFT,     // port of node was closed, so forget what it has asked for
    ART_QRTR_DOWN,     // node is gone with all of its ports
    ART_QRTR_MESSAGE   // from port of node for our port to, until art_qrtr_done
};

struct ArtQrtrItem {
    uint32_t service, instance, node, port, to;
    const void *data;
    uint32_t bytes;
};

// Call this once after art_glink_open. channel is the index of "IPCRTR".
bool art_qrtr_open(struct ArtQrtr *qrtr, struct ArtGlink *link, uint32_t channel,
                      const struct ArtQrtrMemory *memory);

// Pass on an event of the link for this channel. After a processor was stopped
// or has crashed, pass ART_GLINK_CLOSED. False if the record stays in the pipe,
// because art_qrtr_next has something first or the link failed.
bool art_qrtr_feed(struct ArtQrtr *qrtr, enum ArtGlinkEvent event, uint32_t bytes);

// What has happened. A message is reported again until art_qrtr_done, and
// everything else once. After the end of a connection all of its services are
// reported as lost before anything of the next one.
enum ArtQrtrEvent art_qrtr_next(struct ArtQrtr *qrtr, struct ArtQrtrItem *item);

// The message was used or copied and is never reported again. The sender hears
// of it if it has asked. False if there was no message.
bool art_qrtr_done(struct ArtQrtr *qrtr);

// A service by its number. Instance zero stands for any. Null if there is none.
const struct ArtQrtrService *art_qrtr_find(const struct ArtQrtr *qrtr, uint32_t service, uint32_t instance);

// Send from a port of ours. Only after ART_SENT_LATER may the same message
// be sent again. ART_SENT_NEVER also means that the address is of no use any
// more, which art_qrtr_next explains.
enum ArtSent art_qrtr_send(struct ArtQrtr *qrtr, uint32_t from, uint32_t node, uint32_t port,
                              const void *data, uint32_t bytes);

// Show or hide one of our services. The other side is told by art_qrtr_next, and
// again after each start. False while it has not been told of the last change.
bool art_qrtr_offer(struct ArtQrtr *qrtr, uint32_t index, bool show);

// Tell the other side that a port of ours was closed, so that its services
// forget it. Hide a service on that port first.
enum ArtSent art_qrtr_leave(struct ArtQrtr *qrtr, uint32_t port);

#ifdef __cplusplus
}
#endif
