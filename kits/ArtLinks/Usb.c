// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtLinks/Usb.h"

// Both single registers of the embedded debugger use bit 0.
enum { TAKEN = 1 << 0, RELEASED = 1 << 0 };

// QMP PHY for USB 3 and DisplayPort. The registers of the USB link start at LINK.
enum {
    MODE = 0x0, COMMON_RESET = 0x4, COMMON_POWER = 0x8, SOFTWARE = 0xc, PLUG = 0x10, OVERRIDE = 0x1c, TOGGLE = 0x400,
    PLL = 0x1000, LANE_A = 0x1400, LANE_B = 0x1800, RECEIVER = 0x200, LANE_CONTROL = 0xe4,
    LINK = 0x1e00, LINK_RESET = LINK + 0x0, LINK_STATUS = LINK + 0x14, LINK_POWER = LINK + 0x40,
    LINK_START = LINK + 0x44,
    ON = 1 << 0, USB_AND_DP = 3, FORCE_RESETS = 0xf, FLIPPED = 1 << 0, PLUG_BY_SOFTWARE = 1 << 1,
    START = 3 << 0, BUSY = 1 << 6
};

// The controller, then its glue
enum {
    GLOBAL_CONTROL = 0xc110, USER_CONTROL = 0xc11c, IDENTITY = 0xc120, RELEASE = 0xc1a0, USB2_CONFIG = 0xc200,
    USB3_CONFIG = 0xc2c0, DEVICE_CONTROL = 0xc704, DEVICE_STATUS = 0xc70c, LINK_TIMER = 0xd010,
    GLUE_CONFIG = 0xf8808, USB2_CONTROL = 0xf8810, USB3_CONTROL = 0xf8830, EVENTS = 0xf8858, EVENT_MASK = 0xf885c,
    ROLE = 3 << 12, DEVICE = 2 << 12, L1_THRESHOLD = 1 << 8,
    USB2_SUSPEND = 1 << 6, USB2_SLEEP = 1 << 8, USB3_SUSPEND = 1 << 17, USB3_LEAVE_PX = 1 << 27,
    SOFT_RESET = 1 << 30, LINK_REQUEST = 0xf << 5, HALTED = 1 << 22,
    UTMI_CLOCK = 1 << 0, NO_PIPE_STATUS = 1 << 3, CLOCK_OFF = 1 << 8,
    USB2_VBUS = 1 << 20, USB3_VBUS = 1 << 24,
    // Entering and leaving P3, activity on the SuperSpeed lanes and leaving L1
    POWER_EVENTS = 1 << 2 | 1 << 3 | 1 << 12 | 1 << 13,
    USB30 = 0x5533, USB31 = 0x3331, USB32 = 0x3332,
    V170 = 0x3137302a, V180 = 0x3138302a, V190 = 0x3139302a
};
static const uint32_t RUN = 1u << 31;

// Progress of each PHY and of the controller
enum { OFF, BEGUN, LOADED, RUNNING, CLAIMED };

// eUSB2 PHY with a 38.4 MHz reference
static const struct { uint16_t offset; uint8_t mask, value; } usb2[] = {
    {0x94, 0x02, 0x02},   // take control from the controller
    {0x50, 0x02, 0x02},   // power-on reset
    {0x54, 0x01, 0x01}, {0xb8, 0x01, 0x01}, {0x54, 0x70, 0x60},   // reference
    {0x1a8, 0x80, 0x80}, {0x16c, 0x0c, 0x00}, {0x17c, 0x0f, 0x07}, {0x168, 0x07, 0x00}, {0x15c, 0x03, 0x00},
    {0x64, 0x08, 0x08}, {0x64, 0x04, 0x04}, {0x3c, 0x01, 0x01}, {0x54, 0x02, 0x02}, {0x54, 0x04, 0x00},
    {0x50, 0x02, 0x00}, {0x64, 0x08, 0x00}, {0x94, 0x02, 0x00}};

struct Setting { uint16_t offset; uint8_t value; };
static const struct Setting usb3_pll[] = {
    {0x0, 0xc0}, {0x4, 0x1}, {0x10, 0x2}, {0x14, 0x16}, {0x18, 0x36}, {0x1c, 0x4}, {0x20, 0x16}, {0x24, 0x41},
    {0x28, 0x41}, {0x2c, 0x0}, {0x30, 0x55}, {0x34, 0x75}, {0x38, 0x1}, {0x3c, 0x1}, {0x48, 0x25}, {0x4c, 0x2},
    {0x50, 0x5c}, {0x54, 0xf}, {0x58, 0x5c}, {0x5c, 0xf}, {0x60, 0xc0}, {0x64, 0x1}, {0x70, 0x2}, {0x74, 0x16},
    {0x78, 0x36}, {0x7c, 0xa}, {0x80, 0x8}, {0x84, 0x1a}, {0x88, 0x41}, {0x8c, 0x0}, {0x90, 0x55}, {0x94, 0x75},
    {0x98, 0x1}, {0xa8, 0x25}, {0xac, 0x2}, {0xbc, 0xa}, {0xc0, 0x1}, {0xcc, 0x62}, {0xd0, 0x2}, {0xe8, 0xc},
    {0x110, 0x1a}, {0x124, 0x14}, {0x140, 0x4}, {0x170, 0x20}, {0x174, 0x16}, {0x1a4, 0xb6}, {0x1a8, 0x4a},
    {0x1ac, 0x36}, {0x1b4, 0xc}};

// The lanes differ in one more register.
static const struct Setting usb3_transmitter[] = {
    {0x34, 0x0}, {0x38, 0x0}, {0x3c, 0x1f}, {0x40, 0x9}, {0x84, 0xe5}, {0x88, 0x2}, {0x8c, 0x11}, {0x90, 0x31},
    {0x94, 0x5d}, {0xa4, 0x12}};

static const struct Setting usb3_receiver[] = {
    {0x8, 0xa}, {0x14, 0x6}, {0x30, 0x2f}, {0x34, 0x7f}, {0x3c, 0xff}, {0x40, 0xf}, {0x44, 0x99}, {0x4c, 0x8},
    {0x50, 0x8}, {0x54, 0x0}, {0x58, 0xa}, {0x60, 0x20}, {0xd4, 0x54}, {0xd8, 0xf}, {0xdc, 0x13}, {0xec, 0xe},
    {0xf0, 0x4a}, {0xf4, 0xa}, {0xf8, 0x7}, {0xfc, 0x0}, {0x110, 0x27}, {0x118, 0xc}, {0x11c, 0x4}, {0x124, 0xe},
    {0x15c, 0x3f}, {0x160, 0xbf}, {0x164, 0xff}, {0x168, 0xdf}, {0x16c, 0xed}, {0x170, 0x19}, {0x174, 0x9},
    {0x178, 0x91}, {0x17c, 0xb7}, {0x180, 0xaa}, {0x1a0, 0x4}, {0x1a4, 0x38}, {0x1a8, 0xc}, {0x1b0, 0x10},
    {0x1e4, 0x14}, {0x1f8, 0x8}};

// Without the two registers in eyes, which the board supplies
static const struct Setting usb3_link[] = {
    {0xc4, 0xc4}, {0xc8, 0x89}, {0xcc, 0x20}, {0xd8, 0x13}, {0xdc, 0x21}, {0x188, 0x55}, {0x190, 0xe7},
    {0x194, 0x3}, {0x1b0, 0xa}, {0x1c0, 0x88}, {0x1c4, 0x13}, {0x1d0, 0x4}, {0x1d4, 0x1}, {0x1e0, 0x4b},
    {0x1f0, 0x10}, {0x318, 0xf8}, {0x33c, 0x7}, {0x340, 0x40}, {0x344, 0x0}};
static const uint16_t eyes[ART_USB3_EYES] = {LINK + 0x138, LINK + 0x16c};

static bool opened(const struct ArtUsb *u) { return u && u->io[ART_USB_CORE].read32; }

static bool holds(const struct ArtIo *io, uint32_t offset, uint32_t mask, uint32_t want)
{
    const uint32_t value = art_get(io, offset);
    return value != UINT32_MAX && (value & mask) == want;
}

// For registers that the vendor writes as a whole. Only the known bits are compared.
static bool replace(const struct ArtIo *io, uint32_t offset, uint32_t mask, uint32_t value)
{
    art_put(io, offset, value);
    return art_reaches(io, offset, mask, value);
}

bool art_usb_open(struct ArtUsb *u, const struct ArtIo io[ART_USB_WINDOWS],
                     void (*sleep_us)(void *context, uint32_t us))
{
    if (!u) return false;
    u->usb2 = u->usb3 = u->controller = OFF;
    u->sleep_us = sleep_us;
    // io may be the windows that are open already, so nothing is cleared before its use.
    bool ok = io && sleep_us;
    for (unsigned i = 0; i < ART_USB_WINDOWS; ++i) {
        const bool bound = ok && art_io_bind(&u->io[i], &io[i]);
        if (i == ART_USB_PHY3 && ok && !bound) u->io[i].read32 = 0;
        else ok = bound;
    }
    // The callbacks of the controller mark an open owner.
    if (!ok) u->io[ART_USB_CORE].read32 = 0;
    return ok;
}

// eUSB2 PHY

bool art_usb2_phy_free(const struct ArtUsb *u)
{
    return opened(u) && holds(&u->io[ART_USB_DEBUGGER], 0, TAKEN, 0);
}

bool art_usb2_phy_rails(struct ArtUsb *u, bool on)
{
    if (!opened(u) || u->controller != OFF || (!on && !art_usb2_phy_free(u))) return false;
    const struct ArtIo *io = &u->io[ART_USB_NOTICE];
    u->usb2 = OFF;
    if (!(on ? replace(io, 0, RELEASED, RELEASED) : art_change(io, 0, RELEASED, 0))) return false;
    if (on) u->usb2 = BEGUN;
    return true;
}

bool art_usb2_phy_start(struct ArtUsb *u)
{
    if (!opened(u) || u->usb2 == OFF || u->controller != OFF || !art_usb2_phy_free(u)) return false;
    u->usb2 = BEGUN;
    for (unsigned i = 0; i < sizeof(usb2) / sizeof(*usb2); ++i)
        if (!art_change(&u->io[ART_USB_PHY2], usb2[i].offset, usb2[i].mask, usb2[i].value)) return false;
    u->usb2 = RUNNING;
    return true;
}

// USB 3 PHY

static void load(const struct ArtIo *io, uint32_t base, const struct Setting *settings, unsigned count)
{
    for (unsigned i = 0; i < count; ++i) art_put(io, base + settings[i].offset, settings[i].value);
}
#define LOAD(io, base, table) load(io, base, table, sizeof(table) / sizeof(*(table)))

// The mode and the side of the plug change only while all parts are held in reset.
static bool prepare(const struct ArtIo *io, bool flipped)
{
    return art_change(io, COMMON_POWER, ON, ON) && art_change(io, OVERRIDE, FORCE_RESETS, FORCE_RESETS) &&
           art_change(io, TOGGLE, ON, 0) &&
           replace(io, PLUG, PLUG_BY_SOFTWARE | FLIPPED, PLUG_BY_SOFTWARE | (flipped ? FLIPPED : 0)) &&
           replace(io, MODE, USB_AND_DP, USB_AND_DP) && art_change(io, OVERRIDE, FORCE_RESETS, 0) &&
           art_change(io, SOFTWARE, 3, 0) && art_change(io, COMMON_RESET, ON, 0) &&
           art_change(io, LINK_POWER, ON, ON);
}

bool art_usb3_phy_load(struct ArtUsb *u, bool flipped)
{
    if (!opened(u) || !u->io[ART_USB_PHY3].read32 || u->usb3 != OFF) return false;
    const struct ArtIo *io = &u->io[ART_USB_PHY3];
    u->usb3 = BEGUN;
    if (!prepare(io, flipped)) return false;
    LOAD(io, PLL, usb3_pll);
    // The table is not read back, so at least make sure that the PHY still answers.
    if (!holds(io, LINK_POWER, ON, ON)) return false;
    u->usb3 = LOADED;
    return true;
}

bool art_usb3_phy_start(struct ArtUsb *u, const uint8_t eye[ART_USB3_EYES])
{
    if (!opened(u) || !eye || u->usb3 != LOADED) return false;
    const struct ArtIo *io = &u->io[ART_USB_PHY3];
    u->usb3 = BEGUN;
    LOAD(io, LANE_A, usb3_transmitter);
    art_put(io, LANE_A + LANE_CONTROL, 0x21);
    LOAD(io, LANE_B, usb3_transmitter);
    art_put(io, LANE_B + LANE_CONTROL, 0x05);
    LOAD(io, LANE_A + RECEIVER, usb3_receiver);
    LOAD(io, LANE_B + RECEIVER, usb3_receiver);
    LOAD(io, LINK, usb3_link);
    for (unsigned i = 0; i < ART_USB3_EYES; ++i) art_put(io, eyes[i], eye[i]);
    if (!art_change(io, LINK_RESET, ON, 0) || !art_change(io, LINK_START, START, START) ||
        !art_reaches(io, LINK_STATUS, BUSY, 0)) return false;
    u->usb3 = RUNNING;
    return true;
}

bool art_usb3_phy_stop(struct ArtUsb *u)
{
    if (!opened(u) || u->controller != OFF) return false;
    if (u->usb3 == OFF) return true;
    const struct ArtIo *io = &u->io[ART_USB_PHY3];
    u->usb3 = BEGUN;
    if (!art_change(io, LINK_RESET, ON, ON) || !art_change(io, LINK_START, START, 0) ||
        !art_change(io, LINK_POWER, ON, 0)) return false;
    u->usb3 = OFF;
    return true;
}

// Controller

static void sleep_us(const struct ArtUsb *u, uint32_t us) { u->sleep_us(u->io[ART_USB_CORE].context, us); }

static bool identify(struct ArtUsb *u)
{
    const struct ArtIo *io = &u->io[ART_USB_CORE];
    const uint32_t identity = art_get(io, IDENTITY);
    u->core = identity >> 16;
    u->version = identity;
    if (u->core == USB30) return true;
    if (u->core != USB31 && u->core != USB32) return false;
    u->version = art_get(io, RELEASE);
    return u->version && u->version != UINT32_MAX;
}

// The link runs from the pipe clock of the USB 3 PHY or without that PHY from the
// UTMI clock. The mux changes only while its output is off.
static bool select_clock(const struct ArtUsb *u)
{
    const struct ArtIo *io = &u->io[ART_USB_CORE];
    const uint32_t choice = UTMI_CLOCK | NO_PIPE_STATUS, wanted = u->super_speed ? 0 : choice;
    if (holds(io, GLUE_CONFIG, choice | CLOCK_OFF, wanted)) return true;
    if (!art_change(io, GLUE_CONFIG, CLOCK_OFF, CLOCK_OFF)) return false;
    sleep_us(u, 5);
    if (!art_change(io, GLUE_CONFIG, choice, wanted)) return false;
    sleep_us(u, 5);
    return art_change(io, GLUE_CONFIG, CLOCK_OFF, 0);
}

// A suspended PHY cannot finish a reset or a command of the driver.
static bool keep_awake(const struct ArtIo *io)
{
    return art_change(io, USB3_CONFIG, USB3_SUSPEND | USB3_LEAVE_PX, 0) &&
           art_change(io, USB2_CONFIG, USB2_SUSPEND | USB2_SLEEP, 0);
}

// From release 1.90a a reset ends when all clocks agree, which takes more than
// 50 ms. Before that it ends at once, but the PHY side needs the time anyway.
static bool settled(const struct ArtUsb *u)
{
    const struct ArtIo *io = &u->io[ART_USB_CORE];
    if (u->core == USB32 || (u->core == USB31 && u->version >= V190))
        for (unsigned i = 0; i < 10 && !holds(io, DEVICE_CONTROL, SOFT_RESET, 0); ++i) sleep_us(u, 20000);
    if (!art_reaches(io, DEVICE_CONTROL, SOFT_RESET, 0)) return false;
    if (u->core == USB31 && u->version <= V180) sleep_us(u, 50000);
    return true;
}

static bool reset(const struct ArtUsb *u)
{
    const struct ArtIo *io = &u->io[ART_USB_CORE];
    // A reset needs a clock on the link side. A failed start can leave it off.
    if (!select_clock(u) || !keep_awake(io) || !art_change(io, GLOBAL_CONTROL, ROLE, DEVICE)) return false;
    const uint32_t now = art_get(io, DEVICE_CONTROL);
    if (now == UINT32_MAX) return false;
    // A link request that reads back must not be sent again.
    art_put(io, DEVICE_CONTROL, (now & ~(RUN | LINK_REQUEST)) | SOFT_RESET);
    return settled(u) && holds(io, DEVICE_CONTROL, RUN, 0);
}

// Nobody handles the power events. Writing the status back clears it.
static bool mask_events(const struct ArtIo *io)
{
    if (!art_change(io, EVENT_MASK, POWER_EVENTS, 0)) return false;
    const uint32_t pending = art_get(io, EVENTS);
    if (pending == UINT32_MAX) return false;
    art_put(io, EVENTS, pending);
    return true;
}

// The handshake for leaving U3 gets 300 ns instead of 8 us, which some hosts need.
static bool tune(const struct ArtUsb *u)
{
    return u->core != USB31 || u->version != V170 ||
           art_change(&u->io[ART_USB_CORE], LINK_TIMER, 0xff00ff, 6 << 16 | 5);
}

static bool report_vbus(const struct ArtUsb *u, bool present)
{
    const struct ArtIo *io = &u->io[ART_USB_CORE];
    return art_change(io, USB2_CONTROL, USB2_VBUS, present ? USB2_VBUS : 0) &&
           art_change(io, USB3_CONTROL, USB3_VBUS, present && u->super_speed ? USB3_VBUS : 0);
}

bool art_usb_start(struct ArtUsb *u, bool super_speed)
{
    if (!opened(u) || u->controller != OFF || u->usb2 != RUNNING || (super_speed && u->usb3 != RUNNING) || !identify(u))
        return false;
    const struct ArtIo *io = &u->io[ART_USB_CORE];
    u->super_speed = super_speed;
    u->controller = BEGUN;
    // The last settings belong to the controller, whose reset could undo them.
    if (!reset(u) || !mask_events(io) || !tune(u) || !art_change(io, USER_CONTROL, L1_THRESHOLD, 0)) return false;
    u->controller = RUNNING;
    return true;
}

bool art_usb_claimed(const struct ArtUsb *u) { return opened(u) && u->controller == CLAIMED; }

bool art_usb_claim(struct ArtUsb *u)
{
    if (!opened(u) || u->controller != RUNNING) return false;
    u->controller = CLAIMED;
    return true;
}

bool art_usb_vbus(struct ArtUsb *u, bool present)
{
    return opened(u) && u->controller >= RUNNING && report_vbus(u, present);
}

bool art_usb_stop(struct ArtUsb *u)
{
    if (!opened(u)) return false;
    if (u->controller == OFF) return true;
    u->controller = BEGUN;
    // A start may have failed within its reset. A reset that got lost looks like
    // one that is done, but only a halted controller leaves the memory alone.
    if (!settled(u) || !report_vbus(u, false) || !reset(u) ||
        !art_reaches(&u->io[ART_USB_CORE], DEVICE_STATUS, HALTED, HALTED)) return false;
    u->controller = OFF;
    return true;
}
