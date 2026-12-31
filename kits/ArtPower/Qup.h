// Clocks of the serial engines behind QUP wrapper 4.
#pragma once
#include "ArtCore/Io.h"

#ifdef __cplusplus
extern "C" {
#endif

enum { ART_QUP4_ENGINES = 2 };  // 0 at 0x1a80000, 1 at 0x1a84000

// Private to the kit. One instance owns every wrapper 4 vote of the kernel.
struct ArtQup4 {
    struct ArtIo io;
    uint32_t added;   // votes that were not already set by the firmware
    unsigned active;  // engines in use
};

struct ArtQupRate {
    uint8_t level;        // SE_GENI_CLK_SEL
    uint32_t source_hz;   // rate of that level
    uint32_t serial_hz;   // resulting bus rate, never above the request
};

// Offsets are relative to the GCC. No register is accessed.
bool art_qup4_open(struct ArtQup4 *qup, const struct ArtIo *io);

// The QUP4 bandwidth vote must be acknowledged first because it feeds the core
// clocks. True means that all five clocks run, so the engine registers may be
// accessed. On failure the votes added by the call are withdrawn. Call off to
// confirm that. A repeated call restores and checks the votes.
bool art_qup4_on(struct ArtQup4 *qup, unsigned engine);

// Stop using the engine first. The wrapper stays on for the other engine and
// firmware votes stay in place. False means that a vote may remain, so call
// again. An engine that is already off is accepted.
bool art_qup4_off(struct ArtQup4 *qup, unsigned engine);

// Read the frequency levels prepared by the firmware and select one for a bus
// rate. The ceiling follows from the lower of the CX and MX votes: 60 MHz at
// level 56, 75 MHz at 64 and 120 MHz at 128. Nothing is written.
bool art_qup4_rate(const struct ArtQup4 *qup, unsigned engine, uint32_t serial_hz, uint32_t ceiling_hz,
                      unsigned oversampling, struct ArtQupRate *out);

#ifdef __cplusplus
}
#endif
