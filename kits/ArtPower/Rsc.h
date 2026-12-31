// Immediate votes through the active command sets of the application RSC.
// All register access goes through the owner's callbacks.
#pragma once
#include "ArtPower/Rpmh.h"

#ifdef __cplusplus
extern "C" {
#endif

enum { ART_RSC_SLOTS = 3, ART_RSC_COMMANDS = 16 };

enum ArtRscStatus {
    ART_RSC_OK,           // every command was acknowledged
    // The request was not sent.
    ART_RSC_ARGUMENT,
    ART_RSC_UNSUPPORTED,  // unknown version or command set layout
    ART_RSC_BUSY,         // no free set, foreign activity or an unresolved vote for the resource
    ART_RSC_FAULT,        // a register write did not stick, so its set was retired
    // The request was sent but not fully acknowledged. Any prefix may have
    // taken effect, now or later. Never report the resource as on or off.
    ART_RSC_UNKNOWN
};

// Offsets are relative to DRV 2 of the application RSC, not to the RSC itself.
// Accesses must reach the device in program order. Each wait reads at most
// polls + 1 times with one pause between reads.
struct ArtRscIo {
    void *context;
    uint32_t (*read32)(void *context, uint32_t offset);
    void (*write32)(void *context, uint32_t offset, uint32_t value);
    void (*pause)(void *context);
    uint32_t polls;
};

// Private to the kit. Zero initialization is a closed controller.
struct ArtRsc {
    struct ArtRscIo io;
    unsigned commands;
    struct {
        unsigned state, count;
        uint32_t address[ART_RSC_COMMANDS];
    } slots[ART_RSC_SLOTS];
};

// Identify the controller without writing to it. Open it once per boot because
// opening again would forget unresolved votes.
enum ArtRscStatus art_rsc_open(struct ArtRsc *rsc, const struct ArtRscIo *io);

// Send one ordered request and wait for every acknowledgement. The owner must
// serialize calls and must be allowed to block in pause. A set that times out
// stays reserved with its resources until the hardware acknowledges it.
enum ArtRscStatus art_rsc_vote(struct ArtRsc *rsc, const struct ArtCommand *commands, unsigned count);

#ifdef __cplusplus
}
#endif
