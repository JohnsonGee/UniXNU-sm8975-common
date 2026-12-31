// Clocks of the serial engines that boards use behind QUP wrappers 1, 2 and 4.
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
    ART_ENGINES
};

// Private to the kit. One instance owns every vote of the kernel for these wrappers.
struct ArtQup {
    struct ArtIo io;
    uint32_t added[3];  // votes of each wrapper that were not already set by the firmware
    unsigned active;    // engines in use
};

struct ArtQupRate {
    uint8_t level;        // SE_GENI_CLK_SEL
    uint32_t source_hz;   // rate of that level
    uint32_t serial_hz;   // resulting bus rate, never above the request
};

// Offsets are relative to the GCC. No register is accessed.
bool art_qup_open(struct ArtQup *qup, const struct ArtIo *io);

// The bandwidth vote of the wrapper, QUP1, QUP2 or QUP4, must be acknowledged first
// because it feeds the core clocks. True means that all five clocks run, so the
// engine registers may be accessed. On failure the votes added by the call are
// withdrawn. Call off to confirm that. A repeated call restores and checks the
// votes.
bool art_qup_on(struct ArtQup *qup, unsigned engine);

// Stop using the engine first. A wrapper stays on for its other engines and
// firmware votes stay in place. False means that a vote may remain, so call
// again. An engine that is already off is accepted.
bool art_qup_off(struct ArtQup *qup, unsigned engine);

// Read the frequency levels prepared by the firmware and select one for a bus
// rate. The ceiling follows from the lower of the CX and MX votes: 60 MHz at
// level 56, 75 MHz at 64 and, at 128, 120 MHz for wrapper 4 and 100 MHz for the
// others. Nothing is written.
bool art_qup_rate(const struct ArtQup *qup, unsigned engine, uint32_t serial_hz, uint32_t ceiling_hz,
                     unsigned oversampling, struct ArtQupRate *out);

#ifdef __cplusplus
}
#endif
