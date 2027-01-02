// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtRemote/Adsp.h"

enum { REASON = 423, WAIT_MS = 5000 };
static const uint32_t processors[ART_ADSP_PARTS] = {36, 1};
static const struct ArtSmp2pPeer peer = {ART_HOST_ADSP, 443, 429, {ART_CLIENT_ADSP, 2}};
static const char announcements[2][56] = {
    "{class: image, res: load_state, name: adsp, val: off}", "{class: image, res: load_state, name: adsp, val: on}"
};

static bool announce(struct ArtAdsp *a, bool on)
{
    if (a->announced != on && art_aoss_send(a->aoss, announcements[on])) a->announced = on;
    return a->announced == on;
}

static bool power(struct ArtAdsp *a, bool on)
{
    if (a->powered == on && !(on && a->partial)) return true;
    const bool done = a->owner.power(a->owner.context, on);
    a->partial = !on && !done;
    a->powered = a->partial || (on && done);
    return done;
}

static enum ArtAdspState look(struct ArtAdsp *a)
{
    const uint32_t rising = art_smp2p_poll(&a->link);
    if (a->state == ART_ADSP_OFF) return a->state;
    if (rising & ART_STOPPED) a->stopped = true;
    if (rising & ART_FATAL) a->state = ART_ADSP_CRASHED;
    else if (rising & ART_READY && a->state == ART_ADSP_STARTING) a->state = ART_ADSP_RUNNING;
    // The votes of a crashed one are needed until its memory is back.
    if (rising & ART_HANDOVER && a->state != ART_ADSP_CRASHED) {
        a->handed = true;
        (void)power(a, false);
    }
    return a->state;
}

enum ArtAdspState art_adsp_poll(struct ArtAdsp *a)
{
    if (!a || !a->scm) return ART_ADSP_OFF;
    const bool again = a->handed;
    if (look(a) == ART_ADSP_RUNNING && again) (void)power(a, false);
    return a->state;
}

void art_adsp_watchdog(struct ArtAdsp *a)
{
    if (a && a->scm && a->state == ART_ADSP_RUNNING) a->state = ART_ADSP_CRASHED;
}

static bool load(struct ArtAdsp *a, uint32_t index, const struct ArtAdspPart *part)
{
    const struct ArtImage *const image = part->image;
    struct ArtSegment segment;
    a->held |= 1u << index;
    if (!art_pas_init_image(a->scm, processors[index], part->metadata)) return false;
    if (image->movable && !art_pas_mem_setup(a->scm, processors[index], part->memory, image->size)) return false;
    for (uint32_t i = 0; i < image->segments; ++i)
        if (art_image_segment(image, i, &segment) && !a->owner.load(a->owner.context, index, i, &segment))
            return false;
    return art_pas_auth_and_reset(a->scm, processors[index]);
}

// The memory comes first, because the ADSP may run as long as it has that.
static bool release(struct ArtAdsp *a)
{
    a->state = ART_ADSP_CRASHED;
    a->handed = false;
    if (a->held && !power(a, true)) return false;
    for (uint32_t i = ART_ADSP_PARTS; i-- && !(a->held >> (i + 1));)
        if (a->held >> i & 1 && art_pas_shutdown(a->scm, processors[i])) a->held &= ~(1u << i);
    if (a->held) return false;
    const bool quiet = announce(a, false), dark = power(a, false);
    if (!art_smem_unlock_for(a->link.smem, peer.host) || !quiet || !dark) return false;
    a->state = ART_ADSP_OFF;
    return true;
}

bool art_adsp_start(struct ArtAdsp *a, const struct ArtAdspPart parts[ART_ADSP_PARTS])
{
    if (!a || !a->scm || a->state != ART_ADSP_OFF || !parts) return false;
    for (uint32_t i = 0; i < ART_ADSP_PARTS; ++i)
        if (!parts[i].image || !parts[i].image->file || !art_pas_supported(a->scm, processors[i])) return false;
    // Bits of an earlier run say nothing about this one.
    (void)look(a);
    a->state = ART_ADSP_STARTING;
    bool done = announce(a, true) && power(a, true) && load(a, ART_ADSP_DTB, &parts[ART_ADSP_DTB]) &&
                load(a, ART_ADSP_CODE, &parts[ART_ADSP_CODE]);
    for (uint32_t i = 0; done && look(a) == ART_ADSP_STARTING; ++i) {
        if (i == WAIT_MS) break;
        a->scm->monitor.pause(a->scm->monitor.context);
    }
    if (a->state == ART_ADSP_RUNNING) return true;
    (void)release(a);
    return false;
}

static void ask(struct ArtAdsp *a)
{
    a->stopped = false;
    (void)art_smp2p_set(&a->link, ART_OUR_KERNEL, ART_STOP, ART_STOP);
    for (uint32_t i = 0; look(a) == ART_ADSP_RUNNING && !a->stopped && i < WAIT_MS; ++i)
        a->scm->monitor.pause(a->scm->monitor.context);
    (void)art_smp2p_set(&a->link, ART_OUR_KERNEL, ART_STOP, 0);
}

bool art_adsp_stop(struct ArtAdsp *a)
{
    if (!a || !a->scm) return false;
    if (a->state == ART_ADSP_RUNNING) ask(a);
    return release(a);
}

bool art_adsp_reason(const struct ArtAdsp *a, char *text, uint32_t bytes)
{
    struct ArtSmemItem item;
    if (!text || !bytes) return false;
    *text = 0;
    if (!a || !a->scm || !art_smem_find(a->link.smem, ART_HOST_ANY, REASON, &item)) return false;
    uint32_t i = 0;
    for (uint32_t word = 0; i < item.bytes && i < bytes - 1; ++i, word >>= 8) {
        if (i % 4 == 0) word = art_get(&a->link.smem->memory, item.offset + i);
        if (!(word & 0xff)) break;
        text[i] = (char)word;
    }
    text[i] = 0;
    return i;
}

bool art_adsp_open(struct ArtAdsp *a, struct ArtScm *scm, const struct ArtAoss *aoss,
                      const struct ArtSmem *smem, const struct ArtIo *ipcc,
                      const struct ArtAdspOwner *owner)
{
    if (!a) return false;
    a->scm = 0;
    if (!scm || !aoss || !owner || !owner->power || !owner->load ||
        !art_smp2p_open(&a->link, smem, ipcc, &peer) ||
        !art_smp2p_set(&a->link, ART_OUR_SLEEP, ART_AWAKE, ART_AWAKE)) return false;
    a->aoss = aoss;
    a->owner.context = owner->context;
    a->owner.power = owner->power;
    a->owner.load = owner->load;
    a->state = ART_ADSP_OFF;
    a->held = 0;
    a->announced = a->powered = a->partial = a->handed = a->stopped = false;
    a->scm = scm;
    return true;
}
