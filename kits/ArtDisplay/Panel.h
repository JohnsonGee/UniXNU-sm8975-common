// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Describes a panel to the display firmware, which then sets up the DSI controller,
// its PHY and the clocks. Display.h calls these functions.
#pragma once
#include "ArtDisplay/Hfi.h"

#ifdef __cplusplus
extern "C" {
#endif

// Commands that the firmware sends by itself when it gets to this point.
enum {
    ART_PANEL_BEFORE_ON, ART_PANEL_ON, ART_PANEL_COMMAND_ON = 3, ART_PANEL_AFTER_ON, ART_PANEL_BEFORE_OFF,
    ART_PANEL_OFF, ART_PANEL_AFTER_OFF, ART_PANEL_TIMING_SWITCH = 0x21
};
struct ArtPanelSequence {
    uint8_t when;
    bool fast;                // not in the low power mode of the link
    uint32_t bytes;
    // One after another in the form that vendor device trees use: type, unused, channel,
    // flags, milliseconds to wait afterwards, two bytes with the length, then the data.
    // The flags have to be zero.
    const uint8_t *commands;
};

struct ArtPanelMode {
    uint8_t hz, count;
    const struct ArtPanelSequence *sequences;
};

struct ArtPanelSync {
    uint16_t front, pulse, back;
};

enum { ART_PANEL_TIMINGS = 14, ART_PANEL_QUANTIZATION = 12 };

// A panel that keeps its picture (command mode) on a D-PHY link with ten bits for
// each colour and DSC down to eight bits for each pixel. It signals the start of its
// refresh on a pin. The firmware knows other kinds as well, but this kit does not.
// Every mode differs only in its rate and its commands.
struct ArtPanel {
    uint16_t width, height;
    struct ArtPanelSync across, down;
    uint32_t lane_hz;                  // bits in a second on one lane
    uint32_t transfer_us;              // time in which a frame is sent
    uint8_t controller, lanes;
    uint8_t refresh_pin;               // number of the input that it signals its refresh on
    uint8_t mixers, encoders;          // that share the width
    uint8_t dsc_version;               // 0x11 is 1.1
    uint8_t slices;                    // in a packet, which holds one line
    uint16_t slice_width, slice_height;
    uint16_t jitter[2];                // of its refresh in percent, a fraction
    uint16_t send_line, send_lines;    // where commands fit between two frames
    uint16_t dimmest, brightest;
    uint32_t peak;                     // brightness in the unit of the device tree
    const uint8_t *timings;            // ART_PANEL_TIMINGS bytes for the PHY
    const uint32_t *quantization;      // ART_PANEL_QUANTIZATION words instead of the usual ones, or null
    const struct ArtPanelMode *modes;
    uint8_t count;
};

// Memory for the commands. Both the display hardware and the DCP have to reach it,
// each at its own address. Nobody else may use it until the DCP was stopped.
struct ArtPanelMemory {
    struct ArtIo io;
    uint32_t bytes;
    uint32_t display, dcp;    // multiples of 0x1000
};

// The rest is for Display.c.
struct ArtPanelPlan {
    uint32_t records, commands, rest;  // offsets in the memory
};
bool art_panel_plan(const struct ArtPanel *panel, const struct ArtPanelMemory *memory, struct ArtPanelPlan *plan);
void art_panel_describe(struct ArtHfiOut *out, const struct ArtPanel *panel, uint32_t screen,
                        const struct ArtPanelMemory *memory, const struct ArtPanelPlan *plan, uint32_t ids);
// Call this for each mode in turn. It writes the commands of the mode as well.
void art_panel_describe_mode(struct ArtHfiOut *out, const struct ArtPanel *panel, uint32_t mode,
                             const struct ArtPanelMemory *memory, struct ArtPanelPlan *plan, uint32_t id);
void art_panel_choose_mode(struct ArtHfiOut *out, const struct ArtPanel *panel, uint32_t mode);

#ifdef __cplusplus
}
#endif
