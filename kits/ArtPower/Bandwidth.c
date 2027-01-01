// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtPower/Bandwidth.h"

enum { MOST = 0x3fff };
// A switch has one bit that any request sets. SHARED votes may already have
// users outside of this kit. KEPT ones never turn off.
enum { SWITCH = 1, SHARED = 2, KEPT = 4, UNSCALED = 8 };
enum { SN0, SN2, SN3, SH0, SH1, MC0, MM0, MM1, CN0, CN1, LP0, CO0, CE0, QUP1, QUP2, QUP3, QUP4 };

// Name, bytes and channels of the port that is voted for, all from qnoc-art
static const struct { char name[5]; uint8_t bytes, channels, flags; } votes[] = {
    [SN0] = {"SN0", 32, 1, SHARED | KEPT}, [SN2] = {"SN2", 32, 1, SHARED}, [SN3] = {"SN3", 8, 1, 0},
    [SH0] = {"SH0", 32, 4, SHARED | KEPT}, [SH1] = {"SH1", 0, 0, SHARED | SWITCH},
    [MC0] = {"MC0", 4, 4, SHARED | KEPT}, [MM0] = {"MM0", 32, 2, SHARED}, [MM1] = {"MM1", 0, 0, SHARED | SWITCH},
    [CN0] = {"CN0", 0, 0, SHARED | KEPT | SWITCH}, [CN1] = {"CN1", 4, 1, SHARED}, [LP0] = {"LP0", 32, 1, 0},
    [CO0] = {"CO0", 0, 0, SWITCH}, [CE0] = {"CE0", 32, 1, 0}, [QUP1] = {"QUP1", 4, 1, UNSCALED},
    [QUP2] = {"QUP2", 4, 1, UNSCALED}, [QUP3] = {"QUP3", 4, 1, UNSCALED}, [QUP4] = {"QUP4", 4, 1, UNSCALED}};
_Static_assert(sizeof(votes) / sizeof(*votes) == ART_BANDWIDTH_VOTES, "one entry per vote");

#define V(vote) (1u << (vote))
enum {
    CONFIG = V(SH1) | V(CN0), MEMORY = V(SH0) | V(MC0), GEM = V(SH1) | MEMORY, SYSTEM = V(SN2) | V(SN0),
    THROUGH_SYSTEM = SYSTEM | GEM
};
static const uint32_t paths[ART_PATHS] = {
    [ART_CPU_PATH] = GEM, [ART_UFS_PATH] = THROUGH_SYSTEM, [ART_UFS_CONFIG_PATH] = CONFIG,
    [ART_USB_PATH] = THROUGH_SYSTEM, [ART_USB_IPA_PATH] = SYSTEM | CONFIG, [ART_USB_CONFIG_PATH] = CONFIG,
    [ART_PCIE_LINK_PATH] = V(SN3), [ART_PCIE_PATH] = GEM,
    [ART_GPU_PATH] = GEM, [ART_GPU_SMMU_PATH] = GEM,
    [ART_DISPLAY_PATH] = V(MM0) | GEM, [ART_DISPLAY_CONFIG_PATH] = CONFIG | V(CN1),
    [ART_VIDEO_CACHE_PATH] = V(MM1) | V(SH1) | V(SH0), [ART_VIDEO_PATH] = V(MC0),
    [ART_VIDEO_CONFIG_PATH] = CONFIG,
    [ART_CAMERA_PATH] = V(MM0) | V(MM1) | GEM, [ART_CAMERA_CONFIG_PATH] = CONFIG,
    [ART_MODEM_PATH] = V(MC0), [ART_ADSP_PATH] = V(LP0) | GEM, [ART_CDSP_PATH] = V(CO0) | GEM,
    [ART_SOCCP_PATH] = THROUGH_SYSTEM, [ART_SOCCP_CONFIG_PATH] = CONFIG,
    [ART_CRYPTO_PATH] = V(CE0) | THROUGH_SYSTEM,
    [ART_QUP1_PATH] = V(QUP1), [ART_QUP2_PATH] = V(QUP2), [ART_QUP3_PATH] = V(QUP3),
    [ART_QUP4_PATH] = V(QUP4), [ART_QUP_CONFIG_PATH] = CONFIG, [ART_QUP_PATH] = THROUGH_SYSTEM};

bool art_bandwidth_open(struct ArtBandwidth *b, struct ArtRsc *rsc, const uint8_t *cmd_db,
                           size_t cmd_db_bytes)
{
    // Opening again would forget the requests.
    if (!b || b->rsc || !rsc) return false;
    for (unsigned i = 0; i < ART_BANDWIDTH_VOTES; ++i) {
        struct ArtResource *r = &b->votes[i];
        if (art_cmd_db_find(cmd_db, cmd_db_bytes, votes[i].name, r) || r->kind != ART_BCM ||
            (!(votes[i].flags & SWITCH) && (!r->unit || !r->width))) return false;
    }
    b->rsc = rsc;
    return true;
}

// Round down, but never lose a small request.
static uint64_t portion(uint64_t value, uint32_t divisor)
{
    return value && value < divisor ? 1 : value / divisor;
}

static uint32_t scale(const struct ArtBandwidth *b, unsigned vote, uint64_t request, unsigned bytes)
{
    uint64_t value = portion(request * b->votes[vote].width, bytes);
    value = portion(value * (votes[vote].flags & UNSCALED ? 1 : 1000), b->votes[vote].unit);
    return value < MOST ? (uint32_t)value : MOST;
}

// Send one vote unless it is confirmed already.
static bool update(struct ArtBandwidth *b, unsigned vote)
{
    const unsigned flags = votes[vote].flags;
    uint64_t average = 0;
    uint32_t peak = 0, x = 0, y = 0;
    for (unsigned i = 0; i < ART_PATHS; ++i) {
        if (!(paths[i] & V(vote))) continue;
        average += b->paths[i].average;
        if (b->paths[i].peak > peak) peak = b->paths[i].peak;
    }
    if (flags & SHARED && !b->released) {
        // Without a vote from here, that of the firmware is still in effect.
        if (!average && !peak) return true;
        x = y = MOST;
    } else if (!(flags & SWITCH)) {
        x = scale(b, vote, average, votes[vote].bytes * votes[vote].channels);
        y = scale(b, vote, peak, votes[vote].bytes);
        if (flags & KEPT && !x && !y) x = y = 1;
    }
    if (flags & SWITCH) {
        x = 0;
        y = average || peak || flags & KEPT;
    }
    struct ArtCommand command;
    if (!art_bcm_vote(&b->votes[vote], x, y, &command)) return false;
    if (b->sent[vote] == command.value) return true;
    // A request that is not confirmed can still take effect.
    b->sent[vote] = 0;
    if (art_rsc_vote(b->rsc, &command, 1) != ART_RSC_OK) return false;
    b->sent[vote] = command.value;
    return true;
}

bool art_bandwidth_set(struct ArtBandwidth *b, unsigned path, uint32_t average, uint32_t peak)
{
    if (!b || !b->rsc || path >= ART_PATHS) return false;
    b->paths[path].average = average;
    b->paths[path].peak = peak;
    bool ok = true;
    for (unsigned i = 0; i < ART_BANDWIDTH_VOTES; ++i)
        if (paths[path] & V(i)) ok = update(b, i) && ok;
    return ok;
}

bool art_bandwidth_release(struct ArtBandwidth *b)
{
    if (!b || !b->rsc) return false;
    b->released = true;
    bool ok = true;
    for (unsigned i = 0; i < ART_BANDWIDTH_VOTES; ++i)
        if (votes[i].flags & SHARED) ok = update(b, i) && ok;
    return ok;
}
