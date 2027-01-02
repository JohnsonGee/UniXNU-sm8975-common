// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Turns the screens on and off and shows pictures. Every step is a request to the
// firmware of the display processor, and none works without it.
#pragma once
#include "ArtDisplay/Link.h"
#include "ArtDisplay/Panel.h"

#ifdef __cplusplus
extern "C" {
#endif

enum { ART_SCREENS = 2 };

// What the firmware asks the kernel to do for it. Rates are bytes in a second.
enum ArtDisplayVote {
    ART_VOTE_MNOC_AVERAGE, ART_VOTE_MNOC_PEAK,
    ART_VOTE_RAILS,                            // the supplies of the display hardware on or off
    ART_VOTE_LLCC_AVERAGE, ART_VOTE_LLCC_PEAK, ART_VOTE_DRAM_AVERAGE, ART_VOTE_DRAM_PEAK, ART_VOTES
};
enum { ART_SUPPLY_PANEL = 1 << 0, ART_SUPPLY_CONTROLLER = 1 << 1, ART_SUPPLY_PHY = 1 << 2 };

// Supplied by the kernel. Both are called from the functions below, must be allowed
// to block and must not call this kit. The firmware gets no answer, so a failure
// is only counted in failures.
struct ArtDisplayOwner {
    void *context;
    bool (*vote)(void *context, enum ArtDisplayVote vote, uint64_t value);
    // Turn supplies and the reset pin of a panel, its DSI controller or its PHY on or off.
    bool (*supply)(void *context, uint32_t screen, uint32_t supplies, bool on);
};

// What became of a request. After UNKNOWN the firmware may still do it later, so
// its memory and supplies stay until the DCP was stopped.
enum ArtDisplayResult { ART_DISPLAY_NOT_SENT, ART_DISPLAY_REFUSED, ART_DISPLAY_UNKNOWN, ART_DISPLAY_DONE };

enum ArtScreenState {
    ART_SCREEN_ABSENT, ART_SCREEN_KNOWN, ART_SCREEN_OFF, ART_SCREEN_ON,
    ART_SCREEN_LOST  // an answer is missing
};

// Formats of a picture, four bytes for each pixel
enum { ART_PICTURE_BGRX8888 = 0x02000005, ART_PICTURE_BGRX1010102 = 0x02000012 };

struct ArtPicture {
    uint32_t address;  // for the display hardware
    uint32_t stride, format;
};

// Read these, but do not change them.
struct ArtScreen {
    enum ArtScreenState state;
    const struct ArtPanel *panel;
    uint32_t id, layer;         // numbers that the firmware uses
    uint32_t inherited;         // layers that the boot loader left on, one bit for each
    uint32_t mode;
    uint32_t sent, started, finished;  // number of the last frame
    bool dead;                  // the firmware gave the panel up
};
struct ArtDisplays {
    struct ArtLink *link;       // null while closed
    struct ArtDisplayOwner owner;
    struct ArtScreen screens[ART_SCREENS];
    uint32_t hardware, firmware;  // versions, for the log
    uint32_t failures;          // requests of the firmware that the owner could not meet
    uint32_t damaged, errors;   // messages that made no sense, and refusals that nobody waits for
    uint32_t ids;
    struct { uint32_t message, packet, command; bool answered, accepted; } request;
    struct { uint32_t id, layers; } inherited[ART_SCREENS];
    uint32_t layers;            // that can show a picture, one bit for each
};

// Ask the firmware what there is, once for each connected link. The screens have the
// order of the DSI controllers that the firmware reports. Stop the DCP if this fails.
enum ArtDisplayResult art_displays_open(struct ArtDisplays *d, struct ArtLink *link,
                                        const struct ArtDisplayOwner *owner);

// Describe the panel of a screen, once after each open. The panel and everything that
// it points to stay in place. DONE only says that it was sent: the firmware does not
// answer, and something that it does not like shows up when the screen is turned on.
enum ArtDisplayResult art_display_describe(struct ArtDisplays *d, uint32_t screen, const struct ArtPanel *panel,
                                           const struct ArtPanelMemory *memory);

// Turn a screen on, without a picture yet. It is off again if the firmware refused.
enum ArtDisplayResult art_display_on(struct ArtDisplays *d, uint32_t screen, uint32_t mode);

// Turn a screen off. Once this is done the hardware reads no picture any more. It
// can be called again, also after an unknown result.
enum ArtDisplayResult art_display_off(struct ArtDisplays *d, uint32_t screen);

// Send a picture that fills the screen. At most two can be on their way, and NOT_SENT
// means to try again later. REFUSED means that it does not fit. DONE only says that it
// was sent: the number of the frame shows up in started and then in finished. Every
// frame before the finished one is not read any more. What the boot loader had left
// on the screen goes away with the first picture.
enum ArtDisplayResult art_display_show(struct ArtDisplays *d, uint32_t screen, const struct ArtPicture *picture,
                                       uint32_t *frame);

// Wait until a frame is finished, up to this many milliseconds. The vendor driver
// gives up after 84. Turn the screen off then.
bool art_display_wait(struct ArtDisplays *d, uint32_t screen, uint32_t frame, uint32_t milliseconds);

// Handle what the firmware has sent. Call it when ART_DCP_QUEUE arrived, or often.
// False means that the link is lost, and with it every screen.
bool art_displays_poll(struct ArtDisplays *d);

#ifdef __cplusplus
}
#endif
