// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtPower/Rsc.h"

// Major versions 3 and 4 share these offsets. DRV 2 owns eight command sets:
// three active, two sleep, two wake and one fast path. Only the active ones
// are touched here.
enum {
    DRV_ID = 0x00, DRV_CONFIG = 0x0c, DRV_SETS = 8,
    SETS = 0xd00, SET_BYTES = 0x2a0, COMMAND_BYTES = 24,
    IRQ_ENABLE = SETS, IRQ_STATUS = SETS + 0x04, IRQ_CLEAR = SETS + 0x08,
    WAIT = SETS + 0x20, CONTROL = SETS + 0x24, IDLE = SETS + 0x28, ENABLE = SETS + 0x2c,
    MESSAGE = SETS + 0x34, ADDRESS = SETS + 0x38, DATA = SETS + 0x3c, RESULT = SETS + 0x40,
    CONTROL_ACTIVE = 1 << 16, CONTROL_TRIGGER = 1 << 24,
    MESSAGE_WRITE = 1 << 16 | 1 << 8 | 8,  // write, response required, eight bytes
    RESULT_DONE = 1 << 16 | 1 << 8         // issued and completed
};
// SENT covers every set from its trigger until its acknowledgement.
enum { FREE, SENT, BROKEN };

// An unclocked or unmapped block reads as all ones and proves nothing.
static bool idle(const struct ArtRsc *r, unsigned slot)
{
    const struct ArtIo *io = &r->io;
    for (uint32_t i = 0;; ++i) {
        const uint32_t value = art_get(io, IDLE + SET_BYTES*slot);
        if (value && value != UINT32_MAX) return true;
        if (i == io->polls) return false;
        io->pause(io->context);
    }
}

static bool acknowledged(const struct ArtRsc *r, unsigned slot)
{
    const struct ArtIo *io = &r->io;
    if (!(art_get(io, IRQ_STATUS) & 1u << slot)) return false;
    for (unsigned i = 0; i < r->slots[slot].count; ++i) {
        const uint32_t value = art_get(io, RESULT + SET_BYTES*slot + COMMAND_BYTES*i);
        if (value == UINT32_MAX || (value & RESULT_DONE) != RESULT_DONE) return false;
    }
    return true;
}

// The trigger must drop before the mode. A trigger left set can raise a false
// completion after a low power state.
static bool quiesce(const struct ArtRsc *r, unsigned slot)
{
    const struct ArtIo *io = &r->io;
    const uint32_t base = SET_BYTES*slot, before = art_get(io, CONTROL + base);
    const uint32_t control = before & ~(uint32_t)CONTROL_TRIGGER;
    if (before == UINT32_MAX || !art_set(io, CONTROL + base, control) ||
        !art_set(io, CONTROL + base, control & ~(uint32_t)CONTROL_ACTIVE) ||
        !art_set(io, ENABLE + base, 0) || !art_set(io, WAIT + base, 0)) return false;
    art_put(io, IRQ_CLEAR, 1u << slot);
    return art_reaches(io, IRQ_STATUS, 1u << slot, 0);
}

static bool program(const struct ArtRsc *r, unsigned slot, const struct ArtCommand *commands, unsigned count)
{
    const struct ArtIo *io = &r->io;
    const uint32_t base = SET_BYTES*slot, mask = (1u << count) - 1;
    const uint32_t enabled = art_get(io, IRQ_ENABLE);
    // Writing back a failed read would enable the interrupts of other owners.
    if (enabled == UINT32_MAX || !quiesce(r, slot) || !art_set(io, IRQ_ENABLE, enabled | 1u << slot)) return false;
    for (unsigned i = 0; i < count; ++i) {
        const uint32_t at = base + COMMAND_BYTES*i;
        if (!art_set(io, MESSAGE + at, MESSAGE_WRITE) || !art_set(io, ADDRESS + at, commands[i].address) ||
            !art_set(io, DATA + at, commands[i].value)) return false;
    }
    return art_set(io, WAIT + base, mask) && art_set(io, ENABLE + base, mask) &&
           art_set(io, CONTROL + base, CONTROL_ACTIVE);
}

static unsigned kind(uint32_t address) { return (address >> 16) & 7; }

// The four registers of a VRM resource must not be in flight in two sets.
static bool same_resource(uint32_t a, uint32_t b)
{
    return a == b || (kind(a) == ART_VRM && !((a ^ b) & 0xffff0));
}

enum ArtRscStatus art_rsc_open(struct ArtRsc *r, const struct ArtIo *io)
{
    if (!r) return ART_RSC_ARGUMENT;
    r->commands = 0;
    if (!art_io_bind(&r->io, io)) return ART_RSC_ARGUMENT;
    const uint32_t version = (art_get(&r->io, DRV_ID) >> 16) & 0xff;
    if (version != 3 && version != 4) return ART_RSC_UNSUPPORTED;
    const uint32_t config = art_get(&r->io, DRV_CONFIG);
    const unsigned sets = (config >> 12) & 0x3f, commands = config >> 27;
    if (sets < DRV_SETS || sets > 32 || commands < ART_VRM_COMMANDS || commands > ART_RSC_COMMANDS)
        return ART_RSC_UNSUPPORTED;
    for (unsigned s = 0; s < ART_RSC_SLOTS; ++s) r->slots[s].state = FREE;
    r->commands = commands;
    return ART_RSC_OK;
}

enum ArtRscStatus art_rsc_vote(struct ArtRsc *r, const struct ArtCommand *commands,
                                     unsigned count)
{
    if (!r || !r->commands || !commands || !count || count > r->commands) return ART_RSC_ARGUMENT;
    for (unsigned i = 0; i < count; ++i) {
        const uint32_t address = commands[i].address;
        if (address % 4 || kind(address) < ART_ARC || kind(address) > ART_BCM) return ART_RSC_ARGUMENT;
    }

    unsigned slot = ART_RSC_SLOTS;
    bool waiting = false;
    for (unsigned s = 0; s < ART_RSC_SLOTS; ++s) {
        // A late acknowledgement frees the set. It does not revise the result
        // already returned for that request.
        if (r->slots[s].state == SENT && acknowledged(r, s)) r->slots[s].state = quiesce(r, s) ? FREE : BROKEN;
        if (r->slots[s].state == SENT) {
            waiting = true;
            for (unsigned i = 0; i < r->slots[s].count; ++i)
                for (unsigned j = 0; j < count; ++j)
                    if (same_resource(r->slots[s].address[i], commands[j].address)) return ART_RSC_BUSY;
        } else if (r->slots[s].state == FREE) {
            // Activity in a set this owner did not trigger means that another
            // agent drives the controller.
            if (!idle(r, s)) return ART_RSC_BUSY;
            if (slot == ART_RSC_SLOTS) slot = s;
        }
    }
    if (slot == ART_RSC_SLOTS) return waiting ? ART_RSC_BUSY : ART_RSC_FAULT;

    if (!program(r, slot, commands, count)) {
        r->slots[slot].state = BROKEN;
        return ART_RSC_FAULT;
    }
    r->slots[slot].state = SENT;
    r->slots[slot].count = count;
    for (unsigned i = 0; i < count; ++i) r->slots[slot].address[i] = commands[i].address;
    art_put(&r->io, CONTROL + SET_BYTES*slot, CONTROL_ACTIVE | CONTROL_TRIGGER);
    if (!art_reaches(&r->io, IRQ_STATUS, 1u << slot, 1u << slot) || !acknowledged(r, slot))
        return ART_RSC_UNKNOWN;
    r->slots[slot].state = quiesce(r, slot) ? FREE : BROKEN;
    return ART_RSC_OK;
}
