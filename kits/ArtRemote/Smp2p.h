// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Single bits that two processors show each other through shared memory (SMP2P).
#pragma once
#include "ArtRemote/Ipcc.h"
#include "ArtRemote/Smem.h"

#ifdef __cplusplus
extern "C" {
#endif

// What a processor shows in its entry "slave-kernel".
enum {
    ART_FATAL = 1 << 0, ART_READY = 1 << 1, ART_HANDOVER = 1 << 2, ART_STOPPED = 1 << 3,
    ART_SHUT_DOWN = 1 << 7
};

// Our entries "master-kernel" and "sleepstate" with the bits that are known.
// Android sets the second one for the ADSP while this processor does not sleep.
enum { ART_OUR_KERNEL, ART_OUR_SLEEP, ART_OUR_ENTRIES };
enum { ART_STOP = 1 << 0, ART_AWAKE = 1 << 12 };

// Private to the kit.
struct ArtSmp2p {
    const struct ArtSmem *smem;  // null while closed
    struct ArtIo ipcc;
    struct ArtSignal signal;
    uint32_t host, item;
    uint32_t ours, theirs, entry;   // offsets in the memory, zero until they exist
    uint32_t levels, version;
    bool agreed, acknowledges, restart;
};

// Number of the processor in shared memory, its items and its signal.
struct ArtSmp2pPeer {
    uint32_t host, theirs, ours;
    struct ArtSignal signal;
};

// Show our entries with all bits clear. This can come before the processor was
// started. smem must stay open and ipcc is an opened controller.
bool art_smp2p_open(struct ArtSmp2p *link, const struct ArtSmem *smem, const struct ArtIo *ipcc,
                       const struct ArtSmp2pPeer *peer);

// Change some bits of one of our entries.
bool art_smp2p_set(const struct ArtSmp2p *link, uint32_t entry, uint32_t mask, uint32_t value);

// Look at the bits of the other processor. Returns those that went up since the
// last call, including all that are up after it was restarted. Call it when its
// signal arrived or while waiting for a bit.
uint32_t art_smp2p_poll(struct ArtSmp2p *link);

#ifdef __cplusplus
}
#endif
