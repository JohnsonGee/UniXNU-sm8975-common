// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtLinks/Ufs.h"

// QMP PHY. The registers of lane 1 follow those of lane 0.
enum {
    START = 0x400, POWER = 0x404, PHY_RESET = 0x408, READY = 0x56c,
    LANE0 = 0x2000, LANE1 = 0x3000, CLOCK_RECOVERY = 0x2e8, RECOVERY_HELD = 8, INTERFACE = 0x2ec, COLLAPSED = 1 << 6
};
// Host controller. Attributes of the link are reached through its commands.
enum {
    SLOTS = 0x0, AUTO_HIBERNATE = 0x18, EVENTS = 0x20, INTERRUPTS = 0x24, STATUS = 0x30, ENABLE = 0x34,
    AGGREGATION = 0x4c, REQUESTS = 0x50, REQUESTS_HIGH = 0x54, REQUEST_BELL = 0x58, REQUEST_CLEAR = 0x5c,
    REQUEST_RUN = 0x60, TASK_BELL = 0x78, TASK_CLEAR = 0x7c, TASK_RUN = 0x80,
    COMMAND = 0x90, ATTRIBUTE = 0x94, RESULT = 0x98, VALUE = 0x9c,
    AXI_CYCLES = 0xc0, LIMITS = 0xd0, OPTIONS = 0xd8, OLD_OPTIONS = 0x21, CONFIG = 0xdc, VERSION = 0xe4,
    QUEUES = 0x300, MULTIPLE = 1 << 0,
    STARTUP = 0x284c,                       // how the boot loader started the link, and facts about the device
    // EVENTS. Fatal are a lost link and every error that ends DMA.
    REQUEST_DONE = 1 << 0, GEAR_CHANGED = 1 << 4, AWAKE = 1 << 5, COMMAND_DONE = 1 << 10, FATAL = 0x71880,
    // STATUS
    CONNECTED = 1 << 0, LISTS_READY = 7 << 1, COMMANDS_READY = 1 << 3, CHANGE = 7 << 8, CHANGE_OK = 1 << 8,
    // CONFIG. The firmware sets other bits that must stay.
    UNIPRO = 1 << 0, PHY_HELD = 1 << 1, REFERENCE = 1 << 26
};
static const uint32_t AGGREGATED = 1u << 31;
static const uint32_t NO_CRYPTO_CHECK = 1u << 31;  // of CONFIG, for requests other than SCSI commands

enum { GET = 1, SET = 2, PEER_GET = 3, LINK_STARTUP = 0x16, HIBERNATE_EXIT = 0x18 };
enum {
    TRANSMITTER = 0x41, SLEEPS = 1,
    TX_LANES = 0x1560, TX_CONNECTED = 0x1561, TX_GEAR = 0x1568, TX_TERMINATION = 0x1569,
    RX_LANES = 0x1580, RX_CONNECTED = 0x1581, RX_GEAR = 0x1583, RX_TERMINATION = 0x1584, RX_LIMIT = 0x1587,
    LINE_CONTROL = 0x155e, RATE = 0x156a, RATE_B = 2, MODE = 0x1571, FAST = 0x11, ADAPT = 0x15d4,
    UNIPRO_CLOCK = 0xd002, UNIPRO_CYCLES = 0xfff << 16, FORTY_NS = 0x9007, FORTY_NS_CYCLES = 0x3f
};
// The vendor driver asks for 17 cycles in 40 ns from major version 7 on and for 16 before.
enum { CYCLES_IN_FORTY_NS = 17 };
enum { CLOSED, OPEN, SAVED, PHY_RUNS, LINKED, ENDED };  // ended needs stop or save
enum { STARTS = 4, ASKS = 3, LANES = 2, LAST_GEAR = 6, MAJOR = 7, AXI_MHZ = 450, UNIPRO_MHZ = 403, SLEEP_MS = 100 };

// The vendor sets both lanes through the registers of lane 0. The last entry ends that for two lanes.
struct Setting { uint16_t offset; uint8_t value; };
static const struct Setting settings[] = {
    {0x404, 0x1}, {0x5c0, 0xa}, {0x110, 0xd9}, {0x174, 0x16}, {0x3c, 0x11}, {0x9c, 0x0}, {0x120, 0x1}, {0x124, 0x60},
    {0xf4, 0x1f}, {0xf8, 0x1f}, {0xfc, 0x20}, {0x100, 0x22}, {0x140, 0x4}, {0x13c, 0x40}, {0x268, 0x6}, {0x88, 0x41},
    {0x70, 0x6}, {0x74, 0x18}, {0x78, 0x14}, {0x26c, 0x6}, {0x270, 0x18}, {0x274, 0x14}, {0x80, 0x7f}, {0x84, 0x6},
    {0x58, 0x92}, {0x5c, 0x1e}, {0x28, 0x4c}, {0x10, 0x6}, {0x14, 0x18}, {0x18, 0x14}, {0x278, 0x6}, {0x27c, 0x18},
    {0x280, 0x14}, {0x1c, 0xc}, {0x20, 0x54}, {0x24, 0x6}, {0x50, 0xbe}, {0x54, 0x23}, {0x2034, 0x1f},
    {0x2038, 0x1f}, {0x2080, 0xc}, {0x2084, 0xd0}, {0x21bc, 0xc}, {0x21c4, 0x8}, {0x21c8, 0x6}, {0x21dc, 0x4},
    {0x21e0, 0x2}, {0x22c8, 0x14}, {0x21e4, 0x7}, {0x22d0, 0xe}, {0x2120, 0x2}, {0x2138, 0x0}, {0x20d4, 0x14},
    {0x20d8, 0x14}, {0x20ec, 0x4}, {0x20f0, 0x4}, {0x2288, 0x8e}, {0x2204, 0x64}, {0x2208, 0x70}, {0x229c, 0x13},
    {0x22ac, 0x4b}, {0x22b0, 0xf}, {0x2324, 0xb8}, {0x233c, 0x68}, {0x2398, 0x9d}, {0x239c, 0x9d}, {0x23a4, 0x9a},
    {0x23a8, 0x1f}, {0x23ac, 0x2d}, {0x23b0, 0x68}, {0x23b4, 0x6}, {0x23b8, 0x43}, {0x23bc, 0x1f}, {0x23c4, 0x9d},
    {0x23c8, 0x9d}, {0x23d0, 0x9a}, {0x23d4, 0x1f}, {0x23d8, 0x2d}, {0x23dc, 0x68}, {0x23e0, 0x6}, {0x23e4, 0x43},
    {0x23e8, 0x1f}, {0x23f0, 0x5}, {0x23f4, 0x45}, {0x23f8, 0x20}, {0x23fc, 0x9a}, {0x2400, 0xf}, {0x2404, 0x80},
    {0x2408, 0x68}, {0x240c, 0x6}, {0x2410, 0x43}, {0x2414, 0x1f}, {0x241c, 0x4}, {0x2420, 0x55}, {0x2424, 0x20},
    {0x2428, 0x9a}, {0x242c, 0xf}, {0x2430, 0x88}, {0x2434, 0x68}, {0x2438, 0x6}, {0x243c, 0x43}, {0x2440, 0x1f},
    {0x247c, 0x0}, {0x2454, 0x20}, {0x20f4, 0x1f}, {0x21ac, 0x0}, {0x21b0, 0x0}, {0x2498, 0x30}, {0x24d0, 0x77},
    {0x2540, 0x0}, {0x2544, 0x17}, {0x259c, 0x4a}, {0x25a0, 0x4a}, {0x25a4, 0x4a}, {0x25a8, 0x4a}, {0x2368, 0x68},
    {0x2394, 0x68}, {0x23c0, 0x48}, {0x23ec, 0x48}, {0x2418, 0x98}, {0x2444, 0xa8}, {0x2574, 0xb7}, {0x2578, 0x7},
    {0x257c, 0x5c}, {0x2580, 0xf}, {0x2584, 0xa4}, {0x2588, 0x10}, {0x258c, 0x5c}, {0x2590, 0x2f}, {0x2594, 0xa4},
    {0x2598, 0x30}, {0x5b8, 0x43}, {0x5f4, 0xb}, {0x41c, 0x42}, {0x428, 0x3b}, {0x460, 0x6}, {0x494, 0x6},
    {0x42c, 0xf}, {0x550, 0x68}, {0x674, 0xe}, {0x678, 0xe}, {0x688, 0x8b}, {0x68c, 0x8b}, {0x518, 0x19},
    {0x6bc, 0x18}, {0x6c0, 0x0}, {0x6c4, 0xa}, {0x630, 0x80}, {0x674, 0xe}, {0x678, 0xe}, {0x688, 0x8b},
    {0x68c, 0x8b}, {0x5c0, 0x0}, {0x5c0, 0x2}};

// Protocol timers of the gear change.
static const struct { uint16_t attribute, value; } timers[] = {
    {0x15b0, 0x1fff}, {0x15b1, 0xffff}, {0x15b2, 0x7fff}, {0x15b3, 0x1fff}, {0x15b4, 0xffff}, {0x15b5, 0x7fff},
    {0xd041, 0x1fff}, {0xd042, 0xffff}, {0xd043, 0x7fff}};

static bool is(const struct ArtIo *io, uint32_t offset, uint32_t mask, uint32_t want)
{
    const uint32_t value = art_get(io, offset);
    return value != UINT32_MAX && (value & mask) == want;
}

// Written ones clear an event. Those of others are left alone.
static bool forget(const struct ArtIo *host, uint32_t events)
{
    art_put(host, EVENTS, events);
    return art_reaches(host, EVENTS, events, 0);
}

static bool happens(const struct ArtIo *host, uint32_t event)
{
    return art_reaches(host, EVENTS, event, event);
}

// value is written to an attribute or receives it.
static bool command(const struct ArtIo *host, uint32_t opcode, uint32_t attribute, uint32_t *value)
{
    if (!art_reaches(host, STATUS, COMMANDS_READY, COMMANDS_READY) || !forget(host, COMMAND_DONE)) return false;
    art_put(host, ATTRIBUTE, attribute << 16);
    art_put(host, RESULT, 0);
    art_put(host, VALUE, *value);
    art_put(host, COMMAND, opcode);
    if (!happens(host, COMMAND_DONE) || !is(host, RESULT, 0xff, 0)) return false;
    *value = art_get(host, VALUE);
    return *value != UINT32_MAX;
}

static bool get(const struct ArtIo *host, uint32_t attribute, uint32_t *value)
{
    *value = 0;
    return command(host, GET, attribute, value);
}

// The answer of the device can get lost, so the vendor also asks up to three times.
static bool get_peer(const struct ArtIo *host, uint32_t attribute, uint32_t *value)
{
    unsigned tries = 0;
    do {
        *value = 0;
        if (command(host, PEER_GET, attribute, value)) return true;
    } while (++tries < ASKS && is(host, STATUS, COMMANDS_READY, COMMANDS_READY));
    return false;
}

static bool set(const struct ArtIo *host, uint32_t attribute, uint32_t value)
{
    return command(host, SET, attribute, &value);
}

static bool adjust(const struct ArtIo *host, uint32_t attribute, uint32_t mask, uint32_t value)
{
    uint32_t now;
    return get(host, attribute, &now) && set(host, attribute, (now & ~mask) | value);
}

// A command that changes the state of the link ends twice.
static bool transition(const struct ArtIo *host, uint32_t opcode, uint32_t attribute, uint32_t value, uint32_t event)
{
    return forget(host, event) && command(host, opcode, attribute, &value) && happens(host, event) &&
           is(host, STATUS, CHANGE, CHANGE_OK);
}

static bool symmetric(const struct ArtIo *host, uint32_t transmit, uint32_t receive, uint32_t most, uint8_t *value)
{
    uint32_t tx, rx;
    if (!get(host, transmit, &tx) || !get(host, receive, &rx) || tx != rx || !tx || tx > most) return false;
    *value = (uint8_t)tx;
    return true;
}

static bool lists_idle(const struct ArtIo *host)
{
    return art_reaches(host, REQUEST_RUN, 1, 0) && art_reaches(host, TASK_RUN, 1, 0) &&
           art_reaches(host, REQUEST_BELL, UINT32_MAX, 0) && art_reaches(host, TASK_BELL, UINT32_MAX, 0);
}

static bool lists_off(const struct ArtIo *host)
{
    art_put(host, REQUEST_RUN, 0);
    art_put(host, TASK_RUN, 0);
    return lists_idle(host);
}

static bool host_off(const struct ArtIo *host)
{
    art_put(host, ENABLE, 0);
    return art_reaches(host, ENABLE, 1, 0);
}

// Zeros drop requests, which works only while the list runs.
static bool drop(const struct ArtIo *host, uint32_t bell, uint32_t clear)
{
    const uint32_t waiting = art_get(host, bell);
    if (waiting == UINT32_MAX) return false;
    if (waiting) art_put(host, clear, ~waiting);
    return art_reaches(host, bell, UINT32_MAX, 0);
}

// The list of task management requests stays stopped because nobody uses it.
static bool install(const struct ArtIo *host, uint64_t requests)
{
    // The other fields keep their values unless a further bit is written.
    art_put(host, AGGREGATION, 0);
    return art_reaches(host, AGGREGATION, AGGREGATED, 0) &&
           art_set(host, REQUESTS, (uint32_t)requests) &&
           art_set(host, REQUESTS_HIGH, (uint32_t)(requests >> 32)) &&
           art_reaches(host, STATUS, LISTS_READY, LISTS_READY) && forget(host, REQUEST_DONE | FATAL) &&
           art_set(host, REQUEST_RUN, 1);
}

static bool identify(struct ArtUfs *u, struct ArtUfsLink *link)
{
    const uint32_t slots = art_get(&u->host, SLOTS);
    link->version = art_get(&u->host, VERSION);
    u->slots = (slots & 31) + 1;
    return slots != UINT32_MAX && link->version >> 28 == MAJOR && is(&u->host, QUEUES, MULTIPLE, 0);
}

static bool power_up(const struct ArtIo *phy)
{
    if (!art_change(phy, LANE0 + INTERFACE, COLLAPSED, 0) || !art_change(phy, LANE1 + INTERFACE, COLLAPSED, 0) ||
        !art_change(phy, POWER, 1, 1)) return false;
    art_put(phy, LANE0 + CLOCK_RECOVERY, 0);
    art_put(phy, LANE1 + CLOCK_RECOVERY, 0);
    return true;
}

static bool power_down(const struct ArtIo *phy)
{
    art_put(phy, LANE0 + CLOCK_RECOVERY, RECOVERY_HELD);
    art_put(phy, LANE1 + CLOCK_RECOVERY, RECOVERY_HELD);
    return art_change(phy, POWER, 1, 0) && art_change(phy, LANE0 + INTERFACE, COLLAPSED, COLLAPSED) &&
           art_change(phy, LANE1 + INTERFACE, COLLAPSED, COLLAPSED);
}

// The host holds the PHY in reset while it takes its settings.
static bool calibrate(const struct ArtUfs *u)
{
    if (!art_change(&u->host, CONFIG, PHY_HELD, PHY_HELD)) return false;
    u->sleep_us(u->context, 1000);
    art_put(&u->phy, PHY_RESET, 1);
    for (unsigned i = 0; i < sizeof(settings) / sizeof(*settings); ++i)
        art_put(&u->phy, settings[i].offset, settings[i].value);
    art_put(&u->phy, PHY_RESET, 0);
    if (!art_change(&u->host, CONFIG, PHY_HELD, 0)) return false;
    u->sleep_us(u->context, 1000);
    return art_change(&u->phy, START, 1, 1) && art_reaches(&u->phy, READY, 1, 1);
}

static bool host_on(const struct ArtUfs *u)
{
    const struct ArtIo *host = &u->host;
    if (!art_change(host, CONFIG, UNIPRO | REFERENCE, UNIPRO | REFERENCE) ||
        !art_change(host, OPTIONS, OLD_OPTIONS, 0)) return false;
    art_put(host, ENABLE, 1);
    u->sleep_us(u->context, 1000);
    if (!art_reaches(host, ENABLE, 1, 1) || !art_set(host, INTERRUPTS, 0)) return false;
    uint32_t state;
    for (unsigned ms = 0; get(host, TRANSMITTER, &state); ++ms) {
        if (state == SLEEPS) return true;
        if (ms == SLEEP_MS) return false;
        u->sleep_us(u->context, 1000);
    }
    return false;
}

// A link that leaves hibernation needs the reference clock of the device.
static bool wake(const struct ArtUfs *u)
{
    const struct ArtIo *host = &u->host;
    if (!art_change(host, CONFIG, REFERENCE, REFERENCE)) return false;
    u->sleep_us(u->context, 50);
    uint32_t state;
    return get(host, TRANSMITTER, &state) && (state != SLEEPS || transition(host, HIBERNATE_EXIT, 0, 0, AWAKE));
}

static bool connect(const struct ArtUfs *u, uint8_t *lanes)
{
    const struct ArtIo *host = &u->host;
    uint32_t none = 0;
    return host_on(u) && art_set(host, AXI_CYCLES, AXI_MHZ) &&
           adjust(host, UNIPRO_CLOCK, UNIPRO_CYCLES, UNIPRO_MHZ << 16) &&
           adjust(host, FORTY_NS, FORTY_NS_CYCLES, CYCLES_IN_FORTY_NS) &&
           art_change(host, CONFIG, NO_CRYPTO_CHECK, NO_CRYPTO_CHECK) &&
           set(host, LINE_CONTROL, 0) && command(host, LINK_STARTUP, 0, &none) &&
           art_reaches(host, STATUS, CONNECTED, CONNECTED) &&
           symmetric(host, TX_CONNECTED, RX_CONNECTED, LANES, lanes);
}

// A reset or a loss of power changes the register, so the first value counts.
static bool keep_startup(struct ArtUfs *u)
{
    if (!u->saved) u->startup = art_get(&u->host, STARTUP);
    u->saved = u->startup != UINT32_MAX;
    return u->saved;
}

static bool usable(const struct ArtUfs *u, unsigned state, uint64_t requests, const struct ArtUfsLink *link)
{
    return u && u->state == state && link && requests && !(requests & (ART_UFS_LIST - 1));
}

bool art_ufs_open(struct ArtUfs *u, const struct ArtIo *phy, const struct ArtIo *host,
                     void (*sleep_us)(void *context, uint32_t us), void *context)
{
    if (!u || u->state != CLOSED || !sleep_us || !art_io_bind(&u->phy, phy) || !art_io_bind(&u->host, host))
        return false;
    u->sleep_us = sleep_us;
    u->context = context;
    u->state = OPEN;
    return true;
}

bool art_ufs_adopt(struct ArtUfs *u, uint64_t requests, struct ArtUfsLink *link)
{
    if (!usable(u, OPEN, requests, link) || !identify(u, link)) return false;
    const struct ArtIo *host = &u->host;
    if (!is(host, ENABLE, 1, 1) || !is(host, STATUS, CONNECTED, CONNECTED)) return false;
    u->state = ENDED;
    uint32_t rate, mode;
    if (!art_set(host, INTERRUPTS, 0) || !drop(host, REQUEST_BELL, REQUEST_CLEAR) ||
        !drop(host, TASK_BELL, TASK_CLEAR) || !art_set(host, AUTO_HIBERNATE, 0) || !wake(u) ||
        !symmetric(host, TX_GEAR, RX_GEAR, LAST_GEAR, &link->gear) ||
        !symmetric(host, TX_LANES, RX_LANES, LANES, &link->lanes) ||
        !get(host, RATE, &rate) || !rate || rate > RATE_B || !get(host, MODE, &mode) || mode != FAST ||
        !art_set(host, AXI_CYCLES, AXI_MHZ) || !lists_off(host) || !install(host, requests)) return false;
    link->rate = (uint8_t)rate;
    u->state = LINKED;
    return true;
}

bool art_ufs_save(struct ArtUfs *u)
{
    if (!u || u->state == CLOSED || !keep_startup(u)) return false;
    u->state = SAVED;
    return true;
}

bool art_ufs_phy_start(struct ArtUfs *u)
{
    if (!u || u->state != SAVED) return false;
    u->state = ENDED;
    // Only a host that is off has lost the requests of its last user.
    if (!is(&u->host, ENABLE, 1, 0) || !art_set(&u->host, STARTUP, u->startup) || !power_up(&u->phy) ||
        !calibrate(u)) return false;
    u->state = PHY_RUNS;
    return true;
}

bool art_ufs_link(struct ArtUfs *u, uint64_t requests, struct ArtUfsLink *link)
{
    if (!usable(u, PHY_RUNS, requests, link)) return false;
    u->state = ENDED;
    if (!identify(u, link)) return false;
    for (unsigned tries = 1; !connect(u, &link->lanes); ++tries)
        if (!host_off(&u->host) || tries == STARTS || !calibrate(u)) return false;
    if (!install(&u->host, requests)) return false;
    link->gear = link->rate = 0;
    u->state = LINKED;
    return true;
}

bool art_ufs_gear(struct ArtUfs *u, unsigned gear)
{
    if (!u || u->state != LINKED || !gear || gear > ART_UFS_GEARS) return false;
    const struct ArtIo *host = &u->host;
    const uint32_t limits = art_get(host, LIMITS);
    if (limits == UINT32_MAX || gear > (limits >> 4 & 7)) return false;
    u->state = ENDED;
    uint32_t receives, peer_receives;
    uint8_t lanes;
    if (!get(host, RX_LIMIT, &receives) || !get_peer(host, RX_LIMIT, &peer_receives)) return false;
    if (gear > receives || gear > peer_receives) {
        u->state = LINKED;
        return false;
    }
    if (!symmetric(host, TX_CONNECTED, RX_CONNECTED, LANES, &lanes) || !set(host, ADAPT, gear >= 4 ? 1 : 3) ||
        !set(host, RX_GEAR, gear) || !set(host, RX_LANES, lanes) || !set(host, RX_TERMINATION, 1) ||
        !set(host, TX_GEAR, gear) || !set(host, TX_LANES, lanes) || !set(host, TX_TERMINATION, 1) ||
        !set(host, RATE, RATE_B)) return false;
    for (unsigned i = 0; i < sizeof(timers) / sizeof(*timers); ++i)
        if (!set(host, timers[i].attribute, timers[i].value)) return false;
    if (!transition(host, SET, MODE, FAST, GEAR_CHANGED) || !art_set(host, AXI_CYCLES, AXI_MHZ)) return false;
    u->state = LINKED;
    return true;
}

enum ArtUfsResult art_ufs_submit(struct ArtUfs *u, unsigned slot, uint32_t polls)
{
    if (!u || u->state != LINKED || slot >= u->slots) return ART_UFS_REFUSED;
    const struct ArtIo *host = &u->host;
    const uint32_t bit = 1u << slot;
    u->state = ENDED;
    if (!is(host, REQUEST_RUN, 1, 1) || !is(host, REQUEST_BELL, UINT32_MAX, 0) || !is(host, EVENTS, FATAL, 0) ||
        !forget(host, REQUEST_DONE)) return ART_UFS_REFUSED;
    art_put(host, REQUEST_BELL, bit);
    for (uint32_t i = 0;; ++i) {
        const uint32_t events = art_get(host, EVENTS);
        if (events & FATAL) break;
        // The event alone could belong to an error, a silent bell to a lost write.
        if (events & REQUEST_DONE && is(host, REQUEST_BELL, bit, 0)) {
            u->state = LINKED;
            return ART_UFS_DONE;
        }
        if (i == polls) break;
        host->pause(host->context);
    }
    art_put(host, REQUEST_CLEAR, ~bit);
    return art_reaches(host, REQUEST_BELL, bit, 0) ? ART_UFS_RETIRED : ART_UFS_UNKNOWN;
}

bool art_ufs_stop(struct ArtUfs *u)
{
    if (!u || u->state == CLOSED) return false;
    u->state = ENDED;
    const bool saved = keep_startup(u), idle = lists_off(&u->host);
    // Turning the host off also stops lists that did not react.
    return host_off(&u->host) && (idle || lists_idle(&u->host)) && power_down(&u->phy) &&
           art_change(&u->host, CONFIG, REFERENCE, 0) && saved;
}
