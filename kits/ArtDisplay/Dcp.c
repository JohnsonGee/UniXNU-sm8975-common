// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtDisplay/Dcp.h"

enum { HOST = 22, THEIRS = 617, OURS = 616, WAIT_MS = 5000, PING = 1 << 8, PONG = 1 << 9 };
enum { BOTH_PARTS = (1 << ART_DCP_PARTS) - 1 };
static const uint32_t processors[ART_DCP_PARTS] = {64, 63};
static const struct ArtSmp2pPeer peer = {HOST, THEIRS, OURS, {ART_CLIENT_DCP, 2}};

enum ArtDcpState art_dcp_poll(struct ArtDcp *d)
{
    if (!d || !d->scm) return ART_DCP_OFF;
    d->seen |= art_smp2p_poll(&d->link);
    if (d->state == ART_DCP_OFF) return d->state;
    if (d->seen & ART_FATAL) d->state = ART_DCP_CRASHED;
    return d->state;
}

void art_dcp_watchdog(struct ArtDcp *d)
{
    if (d && d->scm && d->state == ART_DCP_RUNNING) d->state = ART_DCP_CRASHED;
}

bool art_dcp_open(struct ArtDcp *d, struct ArtScm *scm, const struct ArtSmem *smem, const struct ArtIo *ipcc,
                  const struct ArtDcpOwner *owner)
{
    struct ArtSmemItem item;
    if (!d) return false;
    d->scm = 0;
    if (!scm || !owner || !owner->load || !art_smp2p_open(&d->link, smem, ipcc, &peer)) return false;
    d->owner.context = owner->context;
    d->owner.load = owner->load;
    d->seen = 0;
    const bool ran = art_smem_find(smem, HOST, THEIRS, &item);
    d->held = ran ? BOTH_PARTS : 0;
    d->state = ran ? ART_DCP_RUNNING : ART_DCP_OFF;
    d->scm = scm;
    (void)art_dcp_poll(d);
    return true;
}

// Wait until the DCP shows some bits.
static bool shows(struct ArtDcp *d, uint32_t bits)
{
    for (uint32_t i = 0; art_dcp_poll(d) != ART_DCP_CRASHED; ++i) {
        if ((d->seen & bits) == bits) return true;
        if (i == WAIT_MS) return false;
        d->scm->monitor.pause(d->scm->monitor.context);
    }
    return false;
}

bool art_dcp_ping(struct ArtDcp *d)
{
    if (art_dcp_poll(d) != ART_DCP_RUNNING) return false;
    d->seen &= ~(uint32_t)PONG;
    (void)art_smp2p_set(&d->link, ART_OUR_KERNEL, PING, PING);
    const bool alive = shows(d, PONG);
    (void)art_smp2p_set(&d->link, ART_OUR_KERNEL, PING, 0);
    return alive;
}

bool art_dcp_stop(struct ArtDcp *d)
{
    if (!d || !d->scm) return false;
    if (d->state == ART_DCP_OFF) return true;
    d->state = ART_DCP_CRASHED;
    // The code runs as long as it has memory, and it needs the other part.
    for (uint32_t i = ART_DCP_PARTS; i-- && !(d->held >> (i + 1));)
        if (d->held >> i & 1 && art_pas_shutdown(d->scm, processors[i])) d->held &= ~(1u << i);
    if (d->held || !art_smem_unlock_for(d->link.smem, peer.host)) return false;
    d->state = ART_DCP_OFF;
    return true;
}

static bool load(struct ArtDcp *d, uint32_t index, const struct ArtDcpPart *part)
{
    const struct ArtImage *const image = part->image;
    struct ArtSegment segment;
    d->held |= 1u << index;
    if (!art_pas_init_image(d->scm, processors[index], part->metadata)) return false;
    if (image->movable && !art_pas_mem_setup(d->scm, processors[index], part->memory, image->size)) return false;
    for (uint32_t i = 0; i < image->segments; ++i)
        if (art_image_segment(image, i, &segment) && !d->owner.load(d->owner.context, index, i, &segment)) return false;
    return art_pas_auth_and_reset(d->scm, processors[index]);
}

bool art_dcp_start(struct ArtDcp *d, const struct ArtDcpPart parts[ART_DCP_PARTS])
{
    if (!d || !d->scm || d->state != ART_DCP_OFF || !parts) return false;
    for (uint32_t i = 0; i < ART_DCP_PARTS; ++i)
        if (!parts[i].image || !parts[i].image->file || !art_pas_supported(d->scm, processors[i])) return false;
    // Bits of an earlier run say nothing about this one.
    (void)art_dcp_poll(d);
    d->seen = 0;
    d->state = ART_DCP_STARTING;
    // First it has a clock, then it can take messages.
    if (load(d, ART_DCP_DTB, &parts[ART_DCP_DTB]) && load(d, ART_DCP_CODE, &parts[ART_DCP_CODE]) &&
        shows(d, ART_HANDOVER) && shows(d, ART_READY)) {
        d->state = ART_DCP_RUNNING;
        return true;
    }
    (void)art_dcp_stop(d);
    return false;
}
