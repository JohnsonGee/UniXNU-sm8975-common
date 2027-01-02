// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtLinks/Pcie.h"

// Wrapper (PARF)
enum {
    SYSTEM = 0x0, POWER_STATES = 0x20, NO_L1 = 1 << 5, POWER_STATUS = 0x28, PHY_CONTROL = 0x40, PHY_PARKED = 1 << 0,
    REVISION = 0x170, REVISION_LATE = 0x1470, MHI_RESET = 0x174, WRITE_HALT = 0x1a8,
    TRAINING_CONTROL = 0x1b0, TRAIN = 1 << 8, OPTIONS = 0x2c4, OPTIONS_EARLY = 1 << 8,
    EVENTS = 0x224, EVENT_CLEAR = 0x228, EVENT_MASK = 0x22c, LINK_LOST = 1 << 1, MSI_GATES = 0xff << 23,
    PORT_BASE = 0x350, SPACE_BYTES = 0x358, EVENT_TYPES = 0x50c, TRANSLATION_BASE = 0x634, FEATURES = 0x640,
    DEVICE_TYPE = 0x1000, ROOT_COMPLEX = 4, STREAMS = 0x2000, STREAM_SLOTS = 256, STREAM_CONTROL = 0x2c00,
    CLOCK_REQUEST = 0x2c70
};

// PHY. The link layer starts at 0x400, the lanes at 0x1000 and 0x1800.
enum {
    PHY_RESET = 0x400, IN_RESET = 1 << 0, PHY_STATUS = 0x414, BUSY = 1 << 6, PHY_POWER = 0x440, POWERED = 3,
    PHY_START = 0x444, STARTED = 3, LANE0 = 0x1000, LANE1 = 0x1800
};

// Port, followed by the status of its controller. The capability list and the
// link registers have fixed places in this design.
enum {
    IDENTITY = 0x0, COMMAND = 0x4, MEMORY = 1 << 1, MASTER = 1 << 2, CLASS = 0x8, BRIDGE = 0x6040000,
    BUSES = 0x18, MEMORY_WINDOW = 0x20, BRIDGE_CONTROL = 0x3c,
    EXPRESS = 0x70, EXPRESS_KIND = 0xf000ff, EXPRESS_ROOT = 0x400010, DEVICE_CONTROL = 0x78, LINK_LIMITS = 0x7c,
    LINK = 0x80, LINK_TRAINING = 1 << 27, LINK_ACTIVE = 1 << 29, LINK_TARGET = 0xa0,
    EXTENDED = 0x100, EQUALIZATION = 0x19, PRESETS = 0xc,
    RETRAIN_COUNT = 0x70c, LANE_SKEW = 0x714, GEN2 = 0x80c, GEN3 = 0x890, GEN3_REQUESTS = 0x8a8,
    PROTECTION = 0x8bc, UNLOCKED = 1 << 0, AUX_CLOCK = 0xb40,
    MSI_ADDRESS = 0x820, MSI_ENABLE = 0x828, MSI_MASK = 0x82c, MSI_STATUS = 0x830,
    CONTROLLER = 0xf20, CONTROLLER_COMMAND = CONTROLLER + 0x4, TURN_OFF = 1 << 4,
    CONTROLLER_STATUS = CONTROLLER + 0x8, PHYSICAL_UP = 1 << 10
};

// Address translation
enum {
    TRANSLATION = 0x10000000, REGION_BYTES = 0x200, TYPE = 0x0, MODE = 0x4, BASE = 0x8, LIMIT = 0x10, TARGET = 0x14,
    TYPE_MEMORY = 0, TYPE_CONFIG0 = 4, TYPE_CONFIG1 = 5, WINDOW_REGION = 2
};
// The bus, device and function come from the address bits in configuration mode.
static const uint32_t REGION_ON = UINT32_C(1) << 31, REGION_CONFIG = UINT32_C(1) << 31 | 1 << 28;
static const uint32_t WINDOW_FIRST = 0x40300000, WINDOW_END = 0x44000000, MIB = 1 << 20;

enum { CLOSED, OPEN, PREPARED, LOADED, STARTED_PHY, SET_UP, TRAINED, ROUTED };

struct Setting { uint16_t offset; uint8_t value; };
static const struct Setting phy_pll[] = {
    {0xc0, 0x1}, {0xcc, 0x62}, {0xd0, 0x2}, {0x60, 0xf8}, {0x64, 0x1}, {0x0, 0x93}, {0x4, 0x1}, {0xe0, 0x90},
    {0xe4, 0x82}, {0xf4, 0x7}, {0x70, 0x2}, {0x10, 0x2}, {0x74, 0x16}, {0x14, 0x16}, {0x78, 0x36}, {0x18, 0x36},
    {0x110, 0x8}, {0xbc, 0xa}, {0x120, 0x42}, {0x80, 0x4}, {0x84, 0xd}, {0x20, 0xa}, {0x24, 0x1a}, {0x88, 0x41},
    {0x28, 0x34}, {0x90, 0xab}, {0x94, 0xaa}, {0x98, 0x1}, {0x30, 0x55}, {0x34, 0x55}, {0x38, 0x1}, {0x140, 0x14},
    {0x164, 0x34}, {0x3c, 0x1}, {0x1c, 0x4}, {0x174, 0x16}, {0x1bc, 0xf}, {0x170, 0xa0}};

static const struct Setting phy_receiver[] = {
    {0x3a4, 0x38}, {0x2dc, 0x11}, {0x360, 0xbf}, {0x364, 0xbf}, {0x368, 0xb7}, {0x36c, 0xec}, {0x35c, 0x3f},
    {0x374, 0x9}, {0x378, 0x49}, {0x37c, 0x1b}, {0x380, 0x9c}, {0x370, 0xd1}, {0x388, 0x9}, {0x38c, 0x49},
    {0x390, 0x1b}, {0x394, 0x9c}, {0x384, 0xd1}, {0x2c4, 0x3e}, {0x2c8, 0x1e}, {0x2cc, 0xd2}, {0x208, 0x9},
    {0x214, 0x5}, {0x24c, 0x8}, {0x250, 0x8}, {0x2d8, 0x9}, {0x318, 0x1c}, {0x31c, 0x60}, {0x2f8, 0x7}, {0x3f8, 0x8}};

static const struct Setting phy_transmitter[] = {
    {0x84, 0x25}, {0x8c, 0x10}, {0x90, 0x31}, {0x94, 0x7d}, {0xe4, 0x2}, {0x40, 0x9}, {0x3c, 0x14}};

static const struct Setting phy_link[] = {
    {0x4dc, 0x5}, {0x588, 0x77}, {0x598, 0xb}, {0x8a4, 0x1e}, {0x8f4, 0x27}, {0x5e4, 0xf}, {0x80c, 0x1d},
    {0x814, 0x7}, {0x8f8, 0x1f}, {0x820, 0xc1}, {0x894, 0x0}, {0x5d0, 0x8c}, {0x568, 0x17}, {0x570, 0x2e}};

struct Change { uint16_t offset; uint32_t mask, value; };
static const struct Change wrapper_setup[] = {
    // The clock request of the device counts, not the power controller of the SoC.
    {CLOCK_REQUEST, 1, 0},
    {DEVICE_TYPE, UINT32_MAX, ROOT_COMPLEX},
    {POWER_STATES, NO_L1, NO_L1},
    {PHY_CONTROL, PHY_PARKED, 0},
    {SYSTEM, UINT32_MAX, 0x365e},
    {MHI_RESET, 1 << 4, 1 << 4},
    {EVENT_MASK, UINT32_MAX, 0},
    {PORT_BASE, UINT32_MAX, 0},
    {PORT_BASE + 4, UINT32_MAX, 4},
    {TRANSLATION_BASE, UINT32_MAX, TRANSLATION},
    {TRANSLATION_BASE + 4, UINT32_MAX, 4},
    {SPACE_BYTES, UINT32_MAX, 0},
    {SPACE_BYTES + 4, UINT32_MAX, UINT32_C(1) << 31}};

// Equalization. The first bits select the speed that these registers belong to, here 8 GT/s.
static const struct Change port_gen3[] = {
    {GEN3, 3 << 24, 0}, {GEN3_REQUESTS, 0xffff00, 0}, {GEN3, 1, 0}};

static const struct Change port_linked[] = {
    {RETRAIN_COUNT, 1 << 15, 1 << 15}, {AUX_CLOCK, UINT32_MAX, 20},
    {BRIDGE_CONTROL, 3 << 16, 3 << 16}};  // report errors of the link

static void load(const struct ArtIo *io, uint32_t base, const struct Setting *settings, unsigned count)
{
    for (unsigned i = 0; i < count; ++i) art_put(io, base + settings[i].offset, settings[i].value);
}

static bool apply(const struct ArtIo *io, const struct Change *changes, unsigned count)
{
    for (unsigned i = 0; i < count; ++i) {
        const struct Change *c = &changes[i];
        // A register that is replaced as a whole may hold all ones before.
        if (!(c->mask == UINT32_MAX ? art_set(io, c->offset, c->value)
                                    : art_change(io, c->offset, c->mask, c->value))) return false;
    }
    return true;
}
#define COUNT(table) (sizeof(table) / sizeof(*(table)))

// Control bits in the low half. The status bits above them are cleared by ones.
static bool control(const struct ArtIo *io, uint32_t offset, uint32_t mask, uint32_t value)
{
    const uint32_t now = art_get(io, offset);
    if (now == UINT32_MAX) return false;
    art_put(io, offset, (now & 0xffff & ~mask) | value);
    return art_reaches(io, offset, mask, value);
}

static bool await(const struct ArtPcie *p, bool (*reached)(const struct ArtPcie *), uint32_t us, unsigned rounds)
{
    for (unsigned i = 0;; ++i) {
        if (reached(p)) return true;
        if (i == rounds) return false;
        p->on.sleep_us(p->on.context, us);
    }
}

// The step counts even if it fails then, so that stopping knows what was touched.
static bool begin(struct ArtPcie *p, uint8_t step)
{
    if (!p || p->failed || p->step + 1 != step) return false;
    p->step = step;
    return true;
}

static bool finish(struct ArtPcie *p, bool ok)
{
    p->failed = !ok;
    return ok;
}

static bool reached(const struct ArtPcie *p, uint8_t step) { return p && !p->failed && p->step >= step; }

bool art_pcie_open(struct ArtPcie *p, const struct ArtPcieAccess *access)
{
    if (!p) return false;
    p->step = CLOSED;
    p->failed = false;
    p->told = false;
    p->vectors = 0;
    if (!access || !access->sleep_us || !art_io_bind(&p->on.parf, &access->parf) ||
        !art_io_bind(&p->on.phy, &access->phy) || !art_io_bind(&p->on.port, &access->port)) return false;
    p->on.context = access->context;
    p->on.sleep_us = access->sleep_us;
    p->step = OPEN;
    return true;
}

static bool set_up_wrapper(const struct ArtIo *io)
{
    if (!art_reaches(io, TRAINING_CONTROL, TRAIN, 0) || !apply(io, wrapper_setup, COUNT(wrapper_setup)))
        return false;
    // The vendor gives no names for these masks. They exist on some revisions only.
    const uint32_t features = art_get(io, FEATURES);
    if (features == UINT32_MAX) return false;
    if (features >> 31)
        for (uint32_t at = 0x64c; at <= 0x650; at += 4) art_put(io, at, UINT32_MAX);
    if (features >> 30 & 1)
        for (uint32_t at = 0x2da8; at <= 0x2db4; at += 4) art_put(io, at, UINT32_MAX);
    return art_change(io, WRITE_HALT, UINT32_C(1) << 31, UINT32_C(1) << 31) &&
           art_change(io, EVENT_TYPES, 3 << 25, 0);
}

bool art_pcie_prepare(struct ArtPcie *p)
{
    return begin(p, PREPARED) && finish(p, set_up_wrapper(&p->on.parf));
}

// The PHY settings are written blindly, so the block must answer before and after.
static bool load_phy(const struct ArtIo *io)
{
    if (!art_reaches(io, PHY_START, STARTED, 0) || !art_set(io, PHY_POWER, POWERED)) return false;
    load(io, 0, phy_pll, COUNT(phy_pll));
    load(io, LANE0, phy_receiver, COUNT(phy_receiver));
    art_put(io, LANE1, 0);
    load(io, LANE0, phy_transmitter, COUNT(phy_transmitter));
    load(io, LANE1, phy_receiver, COUNT(phy_receiver));
    load(io, LANE1, phy_transmitter, COUNT(phy_transmitter));
    load(io, 0, phy_link, COUNT(phy_link));
    return art_reaches(io, PHY_POWER, UINT32_MAX, POWERED);
}

bool art_pcie_phy_load(struct ArtPcie *p) { return begin(p, LOADED) && finish(p, load_phy(&p->on.phy)); }

static bool phy_ready(const struct ArtPcie *p)
{
    const uint32_t status = art_get(&p->on.phy, PHY_STATUS);
    return status != UINT32_MAX && !(status & BUSY);
}

static bool start_phy(const struct ArtPcie *p)
{
    if (!art_change(&p->on.phy, PHY_RESET, IN_RESET, 0) ||
        !art_change(&p->on.phy, PHY_START, STARTED, STARTED)) return false;
    // The status is not valid at once.
    p->on.sleep_us(p->on.context, 1000);
    return await(p, phy_ready, 1000, 10);
}

bool art_pcie_phy_start(struct ArtPcie *p) { return begin(p, STARTED_PHY) && finish(p, start_phy(p)); }

static bool lock(const struct ArtIo *io, bool locked)
{
    return art_change(io, PROTECTION, UNLOCKED, locked ? 0 : UNLOCKED);
}

static bool set_up_port(const struct ArtIo *parf, const struct ArtIo *port)
{
    const uint32_t identity = art_get(port, IDENTITY);
    if (!identity || identity == UINT32_MAX || !art_reaches(port, EXPRESS, EXPRESS_KIND, EXPRESS_ROOT) ||
        !lock(port, false) || !art_change(port, CLASS, 0xffffff00, BRIDGE) || !lock(port, true) ||
        !art_change(parf, OPTIONS, 1, 0)) return false;
    const uint32_t revision = art_get(parf, REVISION);
    if (revision == UINT32_MAX) return false;
    if (revision < REVISION_LATE && !art_change(parf, OPTIONS, OPTIONS_EARLY, OPTIONS_EARLY)) return false;
    // Bus 0 is the port, bus 1 the device and the rest lies behind that.
    return art_change(port, LANE_SKEW, 1 << 5, 1 << 5) && art_change(port, BUSES, 0xffffff, 0xff0100);
}

bool art_pcie_port(struct ArtPcie *p)
{
    return begin(p, SET_UP) && finish(p, set_up_port(&p->on.parf, &p->on.port));
}

// Look up an extended capability. Zero means that the list ends without it. A
// list that is a loop or leaves the registers of the port is an error.
static bool find(const struct ArtIo *io, uint32_t id, uint32_t *at)
{
    *at = EXTENDED;
    for (unsigned n = 0; n < (CONTROLLER - EXTENDED) / 8; ++n) {
        const uint32_t header = art_get(io, *at);
        if (header == UINT32_MAX) return false;
        if ((header & 0xffff) == id) return true;
        *at = header >> 20 & 0xffc;
        if (!*at) return true;
        if (*at < EXTENDED || *at + PRESETS >= CONTROLLER) return false;
    }
    return false;
}

static bool set_up_gen3(const struct ArtIo *io)
{
    uint32_t equalization;
    if (!apply(io, port_gen3, COUNT(port_gen3)) || !find(io, EQUALIZATION, &equalization)) return false;
    // Without the capability the port keeps its own presets.
    return !equalization || (lock(io, false) && art_set(io, equalization + PRESETS, 0x55555555) && lock(io, true));
}

// Zero while the link is down. A working link may train again at any time and stays up meanwhile.
static uint32_t link_state(const struct ArtPcie *p)
{
    const uint32_t physical = art_get(&p->on.port, CONTROLLER_STATUS);
    if (physical == UINT32_MAX || !(physical & PHYSICAL_UP)) return 0;
    const uint32_t link = art_get(&p->on.port, LINK);
    return link != UINT32_MAX && link & LINK_ACTIVE ? link : 0;
}

static bool link_up(const struct ArtPcie *p) { return link_state(p); }

static bool link_trained(const struct ArtPcie *p)
{
    const uint32_t link = link_state(p);
    return link && !(link & LINK_TRAINING);
}

static bool at_rest(uint32_t status) { return (status & 7 << 7) == 3 << 7; }

static bool resting(const struct ArtPcie *p) { return at_rest(art_get(&p->on.parf, POWER_STATUS)); }

static bool link_down(const struct ArtPcie *p)
{
    if (p->told) {
        // A link at rest carries nothing, and its port may not answer. So ask the wrapper first.
        const uint32_t status = art_get(&p->on.parf, POWER_STATUS);
        if (status == UINT32_MAX) return false;
        if (at_rest(status)) return true;
    }
    const uint32_t physical = art_get(&p->on.port, CONTROLLER_STATUS), link = art_get(&p->on.port, LINK);
    return physical != UINT32_MAX && link != UINT32_MAX && !(physical & PHYSICAL_UP) && !(link & LINK_ACTIVE);
}

static bool report(const struct ArtPcie *p, struct ArtPcieLink *link)
{
    link->state = art_get(&p->on.port, CONTROLLER_STATUS) >> 12 & 0x3f;
    const uint32_t state = link_state(p);
    link->speed = state >> 16 & 0xf;
    link->lanes = state >> 20 & 0x3f;
    return link->speed && link->lanes;
}

// The vendor allows 105 ms in steps of 5 ms.
static bool settle(const struct ArtPcie *p, bool (*state)(const struct ArtPcie *))
{
    return await(p, state, 5000, 21);
}

static bool train(const struct ArtPcie *p, uint8_t speed)
{
    const struct ArtIo *io = &p->on.port;
    const uint32_t limits = art_get(io, LINK_LIMITS), fastest = limits & 0xf;
    if (limits == UINT32_MAX || !fastest || !art_change(io, GEN2, 0x1f00, 1 << 8) ||
        (fastest >= 3 && !set_up_gen3(io))) return false;
    // Requests of 4096 bytes
    return control(io, LINK_TARGET, 0xf, speed < fastest ? speed : fastest) &&
           control(io, DEVICE_CONTROL, 7 << 12, 5 << 12) &&
           art_change(&p->on.parf, TRAINING_CONTROL, TRAIN, TRAIN) && settle(p, link_trained) &&
           apply(io, port_linked, COUNT(port_linked)) && control(io, DEVICE_CONTROL, 0xf, 0xf);
}

bool art_pcie_train(struct ArtPcie *p, uint8_t speed, struct ArtPcieLink *link)
{
    if (!speed || speed > 3 || !link || !begin(p, TRAINED)) return false;
    const bool trained = train(p, speed);
    return finish(p, report(p, link) && trained);
}

bool art_pcie_link(const struct ArtPcie *p, struct ArtPcieLink *link)
{
    return link && reached(p, TRAINED) && report(p, link);
}

// Polynomial 0x107 over the high and then the low byte
static uint32_t hash(uint16_t device)
{
    uint32_t rest = device;
    for (unsigned i = 0; i < 16; ++i) rest = rest << 1 ^ (rest & 0x8000 ? 0x700 : 0);
    return rest >> 8 & 0xff;
}

// Each slot holds the device, its stream and the next slot with the same hash,
// where zero ends the chain. So no chain can go on behind the last slot.
static bool enter(const struct ArtIo *io, const struct ArtPcieStream *s)
{
    for (uint32_t slot = hash(s->device);; ++slot) {
        const uint32_t at = STREAMS + 4*slot, now = art_get(io, at);
        if (!now) return art_set(io, at, (uint32_t)s->device << 16 | (uint32_t)s->stream << 8);
        if (now == UINT32_MAX || now >> 16 == s->device || slot + 1 == STREAM_SLOTS) return false;
        if (!(now & 0xff) && !art_set(io, at, now | (slot + 1))) return false;
    }
}

static bool route_streams(const struct ArtIo *io, const struct ArtPcieStream *streams, unsigned count)
{
    if (!art_change(io, STREAM_CONTROL, 1, 0)) return false;
    for (unsigned i = 0; i < STREAM_SLOTS; ++i)
        if (!art_set(io, STREAMS + 4*i, 0)) return false;
    // The entry of device 0 with stream 0 is zero and its slot looks free, so it goes last.
    unsigned zeros = 0;
    for (unsigned i = 0; i < count; ++i) {
        if (!streams[i].device && !streams[i].stream) ++zeros;
        else if (!enter(io, &streams[i])) return false;
    }
    return !zeros || (zeros == 1 && enter(io, &(struct ArtPcieStream){0, 0}));
}

// Addresses from base to limit within the same 4 GiB
static bool region(const struct ArtIo *io, uint32_t number, uint32_t type, uint64_t base, uint32_t limit,
                   uint32_t target, uint32_t mode)
{
    const uint32_t at = TRANSLATION + REGION_BYTES*number;
    return art_set(io, at + MODE, 0) && art_set(io, at + TYPE, type) &&
           art_set(io, at + BASE, (uint32_t)base) && art_set(io, at + BASE + 4, (uint32_t)(base >> 32)) &&
           art_set(io, at + LIMIT, limit) && art_set(io, at + TARGET, target) &&
           art_set(io, at + TARGET + 4, 0) && art_set(io, at + MODE, mode);
}

bool art_pcie_route(struct ArtPcie *p, const struct ArtPcieStream *streams, unsigned count)
{
    return streams && count && count <= STREAM_SLOTS && begin(p, ROUTED) &&
           finish(p, route_streams(&p->on.parf, streams, count) &&
                         region(&p->on.port, 0, TYPE_CONFIG0, 0x400100000, 0x1fffff, 0, REGION_CONFIG) &&
                         region(&p->on.port, 1, TYPE_CONFIG1, 0x400200000, 0xfffffff, 0, REGION_CONFIG));
}

static enum ArtPcieStatus find_device(const struct ArtPcie *p, uint16_t device, uint32_t at)
{
    if (at & 3 || at > 0xffc || device >> 8 == 0) return ART_PCIE_ARGUMENT;
    if (!reached(p, ROUTED)) return ART_PCIE_CLOSED;
    // The other end of the link would answer for every device number.
    if (device >> 8 == 1 && device >> 3 & 0x1f) return ART_PCIE_ABSENT;
    return link_up(p) ? ART_PCIE_OK : ART_PCIE_LINK;
}

enum ArtPcieStatus art_pcie_read(const struct ArtPcie *p, uint16_t device, uint32_t at, uint32_t *value)
{
    if (!value) return ART_PCIE_ARGUMENT;
    const enum ArtPcieStatus status = find_device(p, device, at);
    if (status != ART_PCIE_OK) return status;
    const struct ArtIo *io = &p->on.port;
    const uint32_t space = (uint32_t)device << 12;
    uint32_t found = art_get(io, space + at);
    if (found == UINT32_MAX) {
        if (!link_up(p)) return ART_PCIE_LINK;
        found = art_get(io, space + at);
        // The identity is never all ones.
        const uint32_t identity = art_get(io, space + IDENTITY);
        if (identity == UINT32_MAX) return link_up(p) ? ART_PCIE_ABSENT : ART_PCIE_LINK;
        if (at == IDENTITY) found = identity;
    }
    *value = found;
    return ART_PCIE_OK;
}

enum ArtPcieStatus art_pcie_write(const struct ArtPcie *p, uint16_t device, uint32_t at, uint32_t value)
{
    const enum ArtPcieStatus status = find_device(p, device, at);
    if (status != ART_PCIE_OK) return status;
    art_put(&p->on.port, ((uint32_t)device << 12) + at, value);
    return link_up(p) ? ART_PCIE_OK : ART_PCIE_LINK;
}

bool art_pcie_window(const struct ArtPcie *p, uint32_t address, uint32_t bytes)
{
    if (!reached(p, ROUTED) || !bytes || (address | bytes) & (MIB - 1) || address < WINDOW_FIRST ||
        address >= WINDOW_END || bytes > WINDOW_END - address) return false;
    const uint32_t last = address + bytes - 1;
    return region(&p->on.port, WINDOW_REGION, TYPE_MEMORY, address, last, address, REGION_ON) &&
           art_change(&p->on.port, MEMORY_WINDOW, 0xfff0fff0, (last & 0xfff00000) | address >> 16) &&
           control(&p->on.port, COMMAND, MEMORY, MEMORY);
}

bool art_pcie_dma(const struct ArtPcie *p, bool on)
{
    return reached(p, ROUTED) && control(&p->on.port, COMMAND, MASTER, on ? MASTER : 0);
}

bool art_pcie_msi_open(struct ArtPcie *p, uint64_t address, unsigned count)
{
    if (!reached(p, ROUTED) || !address || address & 3 || !count || count > 32) return false;
    const struct ArtIo *io = &p->on.port;
    const uint32_t vectors = UINT32_MAX >> (32 - count);
    p->vectors = 0;
    if (!art_set(io, MSI_ENABLE, 0)) return false;
    // The mask only keeps the interrupt line quiet. The status clears with ones.
    // The wrapper lets the line through only with its own bits set.
    art_put(io, MSI_MASK, UINT32_MAX);
    art_put(io, MSI_STATUS, UINT32_MAX);
    if (!art_set(io, MSI_ADDRESS, (uint32_t)address) ||
        !art_set(io, MSI_ADDRESS + 4, (uint32_t)(address >> 32)) ||
        !art_change(&p->on.parf, EVENT_MASK, MSI_GATES, MSI_GATES)) return false;
    art_put(io, MSI_ENABLE, vectors);
    // All ones are valid here, so a register with another value shows that the port lives.
    if (art_get(io, MSI_ENABLE) != vectors || art_get(io, MSI_MASK) != UINT32_MAX ||
        art_get(io, MSI_ADDRESS) != (uint32_t)address) return false;
    p->vectors = vectors;
    return true;
}

bool art_pcie_msi_take(const struct ArtPcie *p, uint32_t *arrived)
{
    if (!arrived || !reached(p, ROUTED) || !p->vectors) return false;
    const struct ArtIo *io = &p->on.port;
    uint32_t status = art_get(io, MSI_STATUS);
    if (status == UINT32_MAX) {
        // All 32 can be pending, but the identity of a live port is never all ones.
        status = art_get(io, MSI_STATUS);
        if (art_get(io, IDENTITY) == UINT32_MAX) return false;
    }
    *arrived = status & p->vectors;
    if (status) art_put(io, MSI_STATUS, status);
    return true;
}

// The functions of the sources read back once instead of waiting.
static bool put_once(const struct ArtIo *io, uint32_t at, uint32_t value)
{
    art_put(io, at, value);
    return art_get(io, at) == value;
}

static bool msi_listen(void *context, uint32_t vector, bool on)
{
    const struct ArtPcie *p = context;
    if (!reached(p, ROUTED) || vector >= 32 || !(p->vectors >> vector & 1)) return false;
    const struct ArtIo *io = &p->on.port;
    const uint32_t mask = art_get(io, MSI_MASK), one = UINT32_C(1) << vector;
    // All ones are a valid mask, but never the identity of a live port.
    return art_get(io, IDENTITY) != UINT32_MAX && put_once(io, MSI_MASK, on ? mask & ~one : mask | one);
}

static bool msi_take(void *context, const uint32_t *vectors, uint32_t used, uint32_t *fired)
{
    const struct ArtPcie *p = context;
    if (!reached(p, ROUTED) || !p->vectors) return false;
    const struct ArtIo *io = &p->on.port;
    const uint32_t status = art_get(io, MSI_STATUS), mask = art_get(io, MSI_MASK), arrived = status & ~mask;
    if (!arrived || art_get(io, IDENTITY) == UINT32_MAX || !put_once(io, MSI_MASK, mask | arrived)) return false;
    art_put(io, MSI_STATUS, arrived);
    for (unsigned i = 0; i < ART_CAUSES; ++i)
        if (used >> i & 1 && arrived >> vectors[i] & 1) *fired |= UINT32_C(1) << i;
    (void)art_get(io, IDENTITY);   // lets the last write arrive
    return true;
}

static bool event_listen(void *context, uint32_t event, bool on)
{
    const struct ArtPcie *p = context;
    if (event != ART_PCIE_LINK_LOST || !reached(p, ROUTED)) return false;
    const struct ArtIo *io = &p->on.parf;
    const uint32_t mask = art_get(io, EVENT_MASK);
    return mask != UINT32_MAX && put_once(io, EVENT_MASK, on ? mask | LINK_LOST : mask & ~(uint32_t)LINK_LOST);
}

static bool event_take(void *context, const uint32_t *events, uint32_t used, uint32_t *fired)
{
    const struct ArtPcie *p = context;
    if (!reached(p, ROUTED)) return false;
    const struct ArtIo *io = &p->on.parf;
    const uint32_t mask = art_get(io, EVENT_MASK), seen = art_get(io, EVENTS) & mask;
    // The bits of the MSIs stay on, because the other line needs them.
    if (!seen || mask == UINT32_MAX || !put_once(io, EVENT_MASK, mask & ~(seen & LINK_LOST))) return false;
    art_put(io, EVENT_CLEAR, seen);
    for (unsigned i = 0; seen & LINK_LOST && i < ART_CAUSES; ++i)
        if (used >> i & 1 && events[i] == ART_PCIE_LINK_LOST) *fired |= UINT32_C(1) << i;
    (void)art_get(io, EVENT_MASK);
    return true;
}

void art_pcie_msi_source(struct ArtSource *source, const struct ArtPcie *p)
{
    source->context = (void *)(uintptr_t)p;
    source->listen = msi_listen;
    source->take = msi_take;
}

void art_pcie_event_source(struct ArtSource *source, const struct ArtPcie *p)
{
    source->context = (void *)(uintptr_t)p;
    source->listen = event_listen;
    source->take = event_take;
}

bool art_pcie_turn_off(struct ArtPcie *p)
{
    if (!reached(p, ROUTED)) return false;
    p->failed = true;
    if (!control(&p->on.port, COMMAND, MEMORY | MASTER, 0) || !link_up(p)) return false;
    p->told = true;
    art_put(&p->on.port, CONTROLLER_COMMAND, TURN_OFF);
    return await(p, resting, 5000, 20);
}

static bool stop_link(const struct ArtPcie *p)
{
    return (p->told || control(&p->on.port, COMMAND, MEMORY | MASTER, 0)) &&
           art_change(&p->on.parf, TRAINING_CONTROL, TRAIN, 0) && settle(p, link_down);
}

static bool stop_phy(const struct ArtIo *io)
{
    return art_change(io, PHY_RESET, IN_RESET, IN_RESET) && art_change(io, PHY_START, STARTED, 0) &&
           art_set(io, PHY_POWER, 0);
}

static bool park(const struct ArtIo *io)
{
    // Preparing refuses a port that somebody else left training. Its link may still be up.
    return art_reaches(io, TRAINING_CONTROL, TRAIN, 0) &&
           art_change(io, PHY_CONTROL, PHY_PARKED, PHY_PARKED) && art_change(io, OPTIONS, 1, 1);
}

// Goes back step by step, so that another call continues after a failure. The
// port is touched only if it may have a link, so a dead one cannot block the rest.
bool art_pcie_stop(struct ArtPcie *p)
{
    if (!p || p->step == CLOSED) return false;
    p->failed = true;
    p->vectors = 0;
    if (p->step >= TRAINED) {
        if (!stop_link(p)) return false;
        p->step = STARTED_PHY;
    }
    if (p->step >= LOADED) {
        if (!stop_phy(&p->on.phy)) return false;
        p->step = PREPARED;
    }
    if (p->step == PREPARED) {
        if (!park(&p->on.parf)) return false;
        p->step = OPEN;
    }
    p->told = false;
    p->failed = false;
    return true;
}
