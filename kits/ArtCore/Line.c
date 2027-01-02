// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtCore/Line.h"

// A line that stays high without a known cause would interrupt forever, and one
// with a wrong number never does. Both are given up after so many in a row.
enum { IDLE_LIMIT = 32, SILENT_LIMIT = 3 };

static uint32_t bit(int cause) { return UINT32_C(1) << cause; }

static void wake(const struct ArtLine *l, uint32_t causes)
{
    for (int i = 0; causes; ++i, causes >>= 1) if (causes & 1) l->wake[i](l->user[i]);
}

// Nothing may raise the line from here on. Everybody who waits has to notice.
static void quiet(struct ArtLine *l)
{
    l->owner.mask(l->owner.context, true);
    for (int i = 0; i < ART_CAUSES; ++i)
        if (l->on & bit(i)) l->source.listen(l->source.context, l->ids[i], false);
    const uint32_t on = l->on;
    l->on = 0;
    wake(l, on);
}

// Everybody whose cause is off now looks at the device after listening again.
// So an event of a cause that is not on needs no wake call.
static uint32_t take(struct ArtLine *l, bool *found)
{
    uint32_t fired = 0;
    *found = l->source.take(l->source.context, l->ids, l->used, &fired);
    fired = *found ? fired & l->on : 0;
    l->on &= ~fired;
    return fired;
}

static bool valid(const struct ArtLine *l, int cause)
{
    return cause >= 0 && cause < ART_CAUSES && l->used & bit(cause);
}

bool art_line_open(struct ArtLine *l, const struct ArtSource *source, const struct ArtLineOwner *owner)
{
    if (!l || l->owner.lock || !source || !source->listen || !source->take || !owner || !owner->lock ||
        !owner->unlock || !owner->mask) return false;
    // Assigned one by one because a structure copy may call memcpy.
    l->source.context = source->context;
    l->source.listen = source->listen;
    l->source.take = source->take;
    l->owner.context = owner->context;
    l->owner.unlock = owner->unlock;
    l->owner.mask = owner->mask;
    l->owner.lock = owner->lock;
    return true;
}

bool art_line_start(struct ArtLine *l)
{
    if (!l || !l->owner.lock) return false;
    const uint64_t state = l->owner.lock(l->owner.context);
    const bool start = !l->started;
    if (start) {
        l->idle = l->silent = 0;
        l->broken = false;
        l->started = true;
        l->owner.mask(l->owner.context, false);
    }
    l->owner.unlock(l->owner.context, state);
    return start;
}

void art_line_stop(struct ArtLine *l)
{
    if (!l || !l->owner.lock) return;
    const uint64_t state = l->owner.lock(l->owner.context);
    if (l->started) quiet(l);
    l->started = false;
    l->owner.unlock(l->owner.context, state);
}

void art_line_interrupt(struct ArtLine *l)
{
    if (!l || !l->owner.lock) return;
    const uint64_t state = l->owner.lock(l->owner.context);
    ++l->interrupts;
    if (!l->started || l->broken) {
        ++l->strays;
        l->owner.mask(l->owner.context, true);
    } else {
        bool found;
        wake(l, take(l, &found));
        l->silent = 0;
        if (found) {
            l->idle = 0;
        } else {
            ++l->strays;
            l->broken = ++l->idle == IDLE_LIMIT;
            if (l->broken) quiet(l);
        }
    }
    l->owner.unlock(l->owner.context, state);
}

int art_line_join(struct ArtLine *l, uint32_t id, ArtWake call, void *user)
{
    if (!l || !l->owner.lock || !call) return ART_NO_CAUSE;
    const uint64_t state = l->owner.lock(l->owner.context);
    int place = ART_NO_CAUSE;
    for (int i = 0; i < ART_CAUSES; ++i) {
        if (!(l->used & bit(i))) {
            if (place == ART_NO_CAUSE) place = i;
        } else if (l->ids[i] == id) {
            place = ART_NO_CAUSE;
            break;
        }
    }
    if (place != ART_NO_CAUSE) {
        l->ids[place] = id;
        l->wake[place] = call;
        l->user[place] = user;
        l->used |= bit(place);
    }
    l->owner.unlock(l->owner.context, state);
    return place;
}

void art_line_leave(struct ArtLine *l, int cause)
{
    if (!l || !l->owner.lock) return;
    const uint64_t state = l->owner.lock(l->owner.context);
    if (valid(l, cause)) {
        if (l->on & bit(cause)) l->source.listen(l->source.context, l->ids[cause], false);
        l->on &= ~bit(cause);
        l->used &= ~bit(cause);
    }
    l->owner.unlock(l->owner.context, state);
}

bool art_line_listen(struct ArtLine *l, int cause)
{
    if (!l || !l->owner.lock) return false;
    const uint64_t state = l->owner.lock(l->owner.context);
    bool on = l->started && !l->broken && valid(l, cause);
    if (on && !(l->on & bit(cause))) {
        on = l->source.listen(l->source.context, l->ids[cause], true);
        if (on) l->on |= bit(cause);
    }
    l->owner.unlock(l->owner.context, state);
    return on;
}

bool art_line_check(struct ArtLine *l, int cause)
{
    if (!l || !l->owner.lock) return false;
    const uint64_t state = l->owner.lock(l->owner.context);
    bool arrived = false;
    if (l->started && !l->broken && valid(l, cause)) {
        if (l->on & bit(cause)) {
            bool found;
            const uint32_t fired = take(l, &found);
            if (fired) {
                ++l->missed;
                // The caller knows already. The others that share the line do not.
                wake(l, fired & ~bit(cause));
                l->broken = ++l->silent == SILENT_LIMIT;
                if (l->broken) quiet(l);
            }
        }
        arrived = !(l->on & bit(cause));
    }
    l->owner.unlock(l->owner.context, state);
    return arrived;
}
