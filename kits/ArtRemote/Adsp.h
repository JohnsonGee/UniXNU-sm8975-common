// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Starts and stops the processor for audio and sensors (ADSP).
#pragma once
#include "ArtRemote/Aoss.h"
#include "ArtCore/Image.h"
#include "ArtCore/Scm.h"
#include "ArtRemote/Smp2p.h"

#ifdef __cplusplus
extern "C" {
#endif

// The firmware comes as adsp_dtb.mdt with the device tree and adsp.mdt with the
// code. Each has memory of its own that the device tree of the board reserves.
enum { ART_ADSP_DTB, ART_ADSP_CODE, ART_ADSP_PARTS };

struct ArtAdspPart {
    const struct ArtImage *image;  // opened for this memory
    uint64_t metadata;                // physical address of its metadata, as in Scm.h
    uint64_t memory;                  // physical address of the reserved memory
};

// Supplied by the kernel. Both must be allowed to block.
struct ArtAdspOwner {
    void *context;
    // Vote for the rails, the bandwidth and the clock that the ADSP needs while it
    // cannot vote itself, or take all of these votes back. A failed vote is taken
    // back as well. After a failure to take them back some may be gone, so this
    // asks for all of them again before it turns the ADSP off.
    bool (*power)(void *context, bool on);
    // Copy a segment to the reserved memory of the part, which must have no
    // cacheable mapping, and clear the rest of the segment.
    bool (*load)(void *context, uint32_t part, uint32_t index, const struct ArtSegment *segment);
};

enum ArtAdspState { ART_ADSP_OFF, ART_ADSP_STARTING, ART_ADSP_RUNNING, ART_ADSP_CRASHED };

// Read state, but change nothing.
struct ArtAdsp {
    struct ArtScm *scm;  // null while closed
    const struct ArtAoss *aoss;
    struct ArtSmp2p link;
    struct ArtAdspOwner owner;
    enum ArtAdspState state;
    uint32_t held;          // parts whose memory belongs to the secure world
    bool announced, powered, partial, handed, stopped;
};

// Everything given here was opened before and stays open. The ADSP learns that
// this processor is awake. Use art_smp2p_set on link to change that.
bool art_adsp_open(struct ArtAdsp *adsp, struct ArtScm *scm, const struct ArtAoss *aoss,
                      const struct ArtSmem *smem, const struct ArtIo *ipcc,
                      const struct ArtAdspOwner *owner);

// Load both parts and wait up to five seconds until the firmware says that it is
// ready. Everything is undone after a failure. Call stop again if state is not
// ART_ADSP_OFF then. Otherwise the pages with the metadata are free again.
bool art_adsp_start(struct ArtAdsp *adsp, const struct ArtAdspPart parts[ART_ADSP_PARTS]);

// Call this whenever signal 2 of ART_CLIENT_ADSP arrives, or often. It takes
// the votes back once the firmware has its own, tries that again after a failure,
// and notices a crash.
enum ArtAdspState art_adsp_poll(struct ArtAdsp *adsp);

// Pass on the watchdog interrupt, which a hanging ADSP raises. It counts as a
// crash, so art_adsp_stop does not wait for an answer.
void art_adsp_watchdog(struct ArtAdsp *adsp);

// Ask a running ADSP to stop, then turn it off in any case. Nothing may use its
// memory while this returns false. It can be called again then.
bool art_adsp_stop(struct ArtAdsp *adsp);

// Copy what a crashed ADSP says about the reason. The text ends with a zero.
bool art_adsp_reason(const struct ArtAdsp *adsp, char *text, uint32_t bytes);

#ifdef __cplusplus
}
#endif
