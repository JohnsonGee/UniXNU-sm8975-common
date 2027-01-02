// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtDisplay/Link.h"

enum {
    PAGE = 0x1000, WAIT_MS = 10000,
    CONTROL = 8, CLOCK_OFF = 1 << 1,
    INFO = 0xc, PRESENT = 1, US = 1 << 24, ADDRESS_HIGH = 0x10, ADDRESS_LOW = 0x14,
    // Pages of the memory: the two tables, two for the rings of each queue, then
    // the buffers to send and to receive of each queue
    QUEUES = PAGE, RINGS = 2*PAGE, RING_PAGES = 2, BUFFERS = RINGS + ART_LINK_QUEUES*RING_PAGES*PAGE,
    SPEAK = 2              // the queue that carries all of our messages
};
// The vendor driver offers these queues. Zero is the highest priority.
static const struct { uint8_t priority, sends, receives; } queues[ART_LINK_QUEUES] = {
    {1, 32, 32}, {2, 32, 32}, {0, 64, 64}, {3, 16, 16}
};
static const uint8_t order[ART_LINK_QUEUES] = {2, 0, 1, 3};

static bool lose(struct ArtLink *l)
{
    l->state = ART_LINK_LOST;
    return false;
}

static void tell(const struct ArtLink *l, uint32_t number)
{
    const struct ArtSignal signal = {ART_CLIENT_DCP, (uint16_t)number};
    art_ipcc_send(&l->owner.ipcc, signal);
}

static bool arrived(const struct ArtLink *l, uint32_t number)
{
    return l->owner.arrived(l->owner.context, number);
}

// Send a signal and wait for the same one from the DCP.
static bool ask(const struct ArtLink *l, uint32_t number)
{
    (void)arrived(l, number);
    tell(l, number);
    for (uint32_t i = 0; !arrived(l, number); ++i) {
        if (i == WAIT_MS) return false;
        l->owner.memory.pause(l->owner.memory.context);
    }
    return true;
}

bool art_link_open(struct ArtLink *l, const struct ArtLinkOwner *owner)
{
    if (!l) return false;
    l->state = ART_LINK_CLOSED;
    l->holds = false;
    if (!owner || !owner->arrived || !owner->address || owner->address % PAGE ||
        owner->address > UINT32_MAX - ART_LINK_MEMORY || !art_io_bind(&l->owner.memory, &owner->memory) ||
        !art_io_bind(&l->owner.registers, &owner->registers) || !art_io_bind(&l->owner.ipcc, &owner->ipcc))
        return false;
    l->owner.address = owner->address;
    l->owner.context = owner->context;
    l->owner.arrived = owner->arrived;
    l->state = ART_LINK_OPEN;
    return true;
}

static void put(const struct ArtIo *memory, uint32_t *at, uint32_t word)
{
    art_put(memory, *at, word);
    *at += 4;
}

static uint32_t ring_bytes(uint32_t queue)
{
    return art_ring_bytes(queues[queue].sends + queues[queue].receives);
}

static uint32_t rings(uint32_t queue)
{
    return RINGS + queue*RING_PAGES*PAGE;
}

// Zeros are there already.
static void describe(const struct ArtLink *l)
{
    enum { VERSION = 1, HEADER_BYTES = 20, RESOURCE_BYTES = 24, IS_QUEUES = 1, READY = 1, BOTH_WAYS = 3 };
    enum { DEVICE_BYTES = 12, QUEUE_BYTES = 64 };
    const struct ArtIo *const memory = &l->owner.memory;
    const uint32_t base = l->owner.address;
    uint32_t at = 0;
    put(memory, &at, VERSION);
    put(memory, &at, HEADER_BYTES);
    put(memory, &at, HEADER_BYTES);  // where the only resource is
    put(memory, &at, RESOURCE_BYTES);
    put(memory, &at, 1);
    put(memory, &at, VERSION);
    put(memory, &at, IS_QUEUES);
    put(memory, &at, READY);
    at += 4;                         // upper half of the address
    put(memory, &at, base + QUEUES);
    put(memory, &at, DEVICE_BYTES + ART_LINK_QUEUES*QUEUE_BYTES);
    art_put(memory, QUEUES + 8, ART_LINK_QUEUES);
    for (uint32_t i = 0; i < ART_LINK_QUEUES; ++i) {
        at = QUEUES + DEVICE_BYTES + QUEUE_BYTES*i;
        put(memory, &at, i);
        put(memory, &at, queues[i].priority);
        put(memory, &at, BOTH_WAYS);
        put(memory, &at, queues[i].sends + queues[i].receives);
        put(memory, &at, base + rings(i));
        at += 4;
        put(memory, &at, PAGE);
        put(memory, &at, ring_bytes(i));
    }
}

static void open_rings(struct ArtLink *l)
{
    const struct ArtIo *const memory = &l->owner.memory;
    for (uint32_t i = 0; i < ART_LINK_QUEUES; ++i) {
        const uint32_t queue = order[i], at = rings(queue);
        uint32_t buffers = BUFFERS;
        for (uint32_t j = 0; j < queue; ++j) buffers += (queues[j].sends + queues[j].receives)*PAGE;
        // The others can carry messages of ours as well, but nobody sends any.
        struct ArtRing unused, *const out = queue == SPEAK ? &l->out : &unused;
        art_ring_open(out, memory, l->owner.address, at, queues[queue].sends, buffers, PAGE, false);
        art_ring_open(&l->in[i], memory, l->owner.address, at + art_ring_bytes(queues[queue].sends),
                      queues[queue].receives, buffers + queues[queue].sends*PAGE, PAGE, true);
    }
}

bool art_link_connect(struct ArtLink *l)
{
    if (!l || l->state != ART_LINK_OPEN) return false;
    const struct ArtIo *const registers = &l->owner.registers;
    for (uint32_t at = 0; at < BUFFERS; at += 4) art_put(&l->owner.memory, at, 0);
    describe(l);
    open_rings(l);
    // The registers have a clock only after the first answer.
    if (!ask(l, ART_DCP_POWER)) return lose(l);
    const uint32_t info = art_get(registers, INFO);
    if (info == UINT32_MAX) return lose(l);
    art_put(registers, INFO, info | US | PRESENT);
    art_put(registers, ADDRESS_HIGH, 0);
    art_put(registers, ADDRESS_LOW, l->owner.address);
    if (!ask(l, ART_DCP_QUEUE)) return lose(l);
    l->state = ART_LINK_AWAKE;
    return true;
}

bool art_link_rest(struct ArtLink *l)
{
    if (!l || l->state != ART_LINK_AWAKE) return false;
    const uint32_t control = art_get(&l->owner.registers, CONTROL);
    if (control == UINT32_MAX) return lose(l);
    art_put(&l->owner.registers, CONTROL, control | CLOCK_OFF);
    tell(l, ART_DCP_POWER);
    l->state = ART_LINK_RESTING;
    return true;
}

bool art_link_wake(struct ArtLink *l)
{
    if (!l || l->state != ART_LINK_RESTING) return false;
    if (!ask(l, ART_DCP_POWER)) return lose(l);
    l->state = ART_LINK_AWAKE;
    return true;
}

bool art_link_buffer(struct ArtLink *l, uint32_t *at)
{
    uint32_t index, bytes;
    enum ArtTaken taken;
    if (!l || l->state != ART_LINK_AWAKE || !at) return false;
    while ((taken = art_ring_take(&l->out, &index, &bytes)) == ART_TAKEN_ONE) {}
    if (taken == ART_TAKEN_WRONG) return lose(l);
    for (index = 0; index < l->out.size; ++index) {
        if (l->out.lent >> index & 1) continue;
        *at = l->out.buffers + index*PAGE;
        return true;
    }
    return false;
}

bool art_link_send(struct ArtLink *l, uint32_t at, uint32_t bytes)
{
    if (!l || l->state != ART_LINK_AWAKE || !bytes || bytes > PAGE || at < l->out.buffers) return false;
    const uint32_t index = (at - l->out.buffers) / PAGE;
    if (at % PAGE || index >= l->out.size || l->out.lent >> index & 1) return false;
    art_ring_lend(&l->out, index, bytes);
    tell(l, ART_DCP_QUEUE);
    return true;
}

bool art_link_take(struct ArtLink *l, uint32_t *at, uint32_t *bytes)
{
    if (!l || l->state != ART_LINK_AWAKE || !at || !bytes) return false;
    // A power signal that nobody asked for means that the display hardware and the
    // DCP lost their supply.
    if (arrived(l, ART_DCP_POWER)) return lose(l);
    if (l->holds) {
        art_ring_lend(&l->in[l->queue], l->held, PAGE);
        l->holds = false;
    }
    for (l->queue = 0; l->queue < ART_LINK_QUEUES; ++l->queue) {
        struct ArtRing *const in = &l->in[l->queue];
        const enum ArtTaken taken = art_ring_take(in, &l->held, bytes);
        if (taken == ART_TAKEN_NONE) continue;
        if (taken == ART_TAKEN_WRONG || *bytes > PAGE) return lose(l);
        *at = in->buffers + l->held*PAGE;
        return l->holds = true;
    }
    return false;
}
