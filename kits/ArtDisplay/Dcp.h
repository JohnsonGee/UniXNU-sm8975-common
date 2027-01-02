// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Watches, stops and starts the display processor (DCP). The boot loader starts it
// before the kernel, so stopping it is only for a crash or a missing answer.
#pragma once
#include "ArtCore/Image.h"
#include "ArtCore/Scm.h"
#include "ArtRemote/Smp2p.h"

#ifdef __cplusplus
extern "C" {
#endif

// The firmware comes as dcp_dtb.mbn with the device tree and dcp.mbn with the code.
// Each has memory of its own that the device tree of the board reserves.
enum { ART_DCP_DTB, ART_DCP_CODE, ART_DCP_PARTS };

struct ArtDcpPart {
    const struct ArtImage *image;  // opened for this memory
    uint64_t metadata;             // physical address of its metadata, as in Scm.h
    uint64_t memory;               // physical address of the reserved memory
};

// Supplied by the kernel, and allowed to block. Copy a segment to the reserved memory
// of the part, which must have no cacheable mapping, and clear the rest of it.
struct ArtDcpOwner {
    void *context;
    bool (*load)(void *context, uint32_t part, uint32_t index, const struct ArtSegment *segment);
};

enum ArtDcpState { ART_DCP_OFF, ART_DCP_STARTING, ART_DCP_RUNNING, ART_DCP_CRASHED };

// Read state, but change nothing.
struct ArtDcp {
    struct ArtScm *scm;    // null while closed
    struct ArtSmp2p link;
    struct ArtDcpOwner owner;
    enum ArtDcpState state;
    uint32_t held;         // parts whose memory belongs to the secure world
    uint32_t seen;         // bits that went up since the last start
};

// Everything given here was opened before and stays open. The DCP is taken over as
// it is: running, crashed, or off if it never ran. The supplies of the display have
// to be on from here to the end, because nothing here votes for them.
bool art_dcp_open(struct ArtDcp *dcp, struct ArtScm *scm, const struct ArtSmem *smem, const struct ArtIo *ipcc,
                  const struct ArtDcpOwner *owner);

// Call this whenever signal 2 of ART_CLIENT_DCP arrives, or often. It notices a crash.
enum ArtDcpState art_dcp_poll(struct ArtDcp *dcp);

// Pass on the watchdog interrupt, which counts as a crash.
void art_dcp_watchdog(struct ArtDcp *dcp);

// Ask a running DCP for a sign of life and wait up to five seconds.
bool art_dcp_ping(struct ArtDcp *dcp);

// Turn the DCP off without asking it. The memory of its link and of the commands is
// free once this returns true. It can be called again after a failure. The display
// hardware is not part of this: it may go on reading the last picture of each screen
// until the next start has shown another one or the display lost its supplies.
bool art_dcp_stop(struct ArtDcp *dcp);

// Load both parts and wait up to five seconds for each of two signs that the firmware
// is ready. Then open and connect the link again. It is off after a failure, or
// crashed if the secure world still has the memory. Call stop again then.
bool art_dcp_start(struct ArtDcp *dcp, const struct ArtDcpPart parts[ART_DCP_PARTS]);

#ifdef __cplusplus
}
#endif
