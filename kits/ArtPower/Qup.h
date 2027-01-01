// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Clocks of the serial engines that boards use behind QUP wrappers 1 to 4.
#pragma once
#include "ArtCore/Io.h"

#ifdef __cplusplus
extern "C" {
#endif

enum ArtEngine {
    ART_QUP4_SE0,  // 0x1a80000
    ART_QUP4_SE1,  // 0x1a84000
    ART_QUP1_SE3,  // 0xa8c000
    ART_QUP2_SE4,  // 0x890000
    ART_QUP1_SE0,  // 0xa80000
    ART_QUP1_SE5,  // 0xa94000
    ART_QUP1_SE6,  // 0xa98000
    ART_QUP1_SE7,  // 0xa9c000
    ART_QUP2_SE0,  // 0x880000
    ART_QUP2_SE1,  // 0x884000
    ART_QUP3_SE0,  // 0x1980000
    ART_QUP3_SE1,  // 0x1984000
    ART_QUP3_SE2,  // 0x1988000
    ART_QUP3_SE4,  // 0x1990000
    ART_QUP3_SE5,  // 0x1994000
    ART_QUP4_SE2,  // 0x1a88000
    ART_QUP4_SE4,  // 0x1a90000
    ART_ENGINES
};

// Private to the kit. One instance owns every vote of the kernel for these wrappers.
struct ArtQup {
    struct ArtIo io;
    uint32_t added[3];  // votes in each register that were not already set by the firmware
    unsigned active;    // engines in use
};

struct ArtQupRate {
    uint8_t level;        // SE_GENI_CLK_SEL
    uint32_t source_hz;   // rate of that level
    uint32_t serial_hz;   // resulting bus rate, never above the request
};

// Offsets are relative to the GCC. No register is accessed.
bool art_qup_open(struct ArtQup *qup, const struct ArtIo *io);

// The bandwidth vote of the wrapper, QUP1 to QUP4, must be acknowledged first
// because it feeds the core clocks. True means that all five clocks run, so the
// engine registers may be accessed. On failure the votes added by the call are
// withdrawn. Call off to confirm that. A repeated call restores and checks the
// votes.
bool art_qup_on(struct ArtQup *qup, unsigned engine);

// Stop using the engine first. A wrapper stays on for its other engines and
// firmware votes stay in place. False means that a vote may remain, so call
// again. An engine that is already off is accepted.
bool art_qup_off(struct ArtQup *qup, unsigned engine);

// The highest rate of the source clock of an engine while CX and MX are both at
// least at this level. Zero means that it must not run.
uint32_t art_qup_ceiling(unsigned engine, unsigned level);

// Read the frequency levels prepared by the firmware and select one for a bus
// rate. The ceiling limits the source clock. Nothing is written.
bool art_qup_rate(const struct ArtQup *qup, unsigned engine, uint32_t serial_hz, uint32_t ceiling_hz,
                     unsigned oversampling, struct ArtQupRate *out);

#ifdef __cplusplus
}
#endif
