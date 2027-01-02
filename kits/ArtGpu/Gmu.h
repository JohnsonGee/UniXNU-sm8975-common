// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// The GMU of Adreno 850 v2. It turns the GX domain of the GPU on and off and
// votes for its clock, voltage and bandwidth. The kit loads the firmware, starts
// it, hands over the tables and stops it again. It polls. Leave the interrupts
// of the GMU, SPI 368 and 369, disabled.
//
// Order of a start, with the steps of the board in brackets:
//   [GPU_CX and GPU_GMU_MX domains, the clocks of the GMU, before the first load
//    the secure world sets up the GPU: SCM service 0x28, command 1, request 0xf]
//   art_gmu_load   [message queues, SMMU, bandwidth vote of ART_GPU_PATH]
//   art_gmu_start, art_gmu_begin, art_gmu_hold, [set up the GPU]
// Order of a stop:
//   [the GPU is idle] art_gmu_release, art_gmu_stop
//   [bandwidth vote, clocks, both domains, memory]
#pragma once
#include <stddef.h>
#include "ArtGpu/GmuPower.h"
#include "ArtCore/Io.h"

#ifdef __cplusplus
extern "C" {
#endif

enum { ART_GMU_PAGE = 0x1000, ART_GMU_QUEUE_BYTES = 0x4000, ART_GMU_LOG_PAGES = 16 };

// Bits of the faults. The first two end everything but a stop.
enum {
    ART_GMU_WATCHDOG = 1 << 0, ART_GMU_CRASH = 1 << 15,
    ART_GMU_FENCE = 1 << 3, ART_GMU_BUS = 1 << 5
};

// Memory that the GMU can reach. It starts and ends on a page on both sides and
// must be coherent or uncached.
struct ArtGmuMemory {
    volatile uint32_t *cpu;
    uint32_t address, bytes;  // as the GMU sees it
};

// The GMU uses log and queues without its cache. For that they lie from
// 0x60000000 to 0x77ffffff.
struct ArtGmuSetup {
    const uint8_t *file;                   // authenticated by the board
    size_t bytes;
    const struct ArtGmuMemory *memory;  // covers every span that art_gmu_parse reports
    unsigned memories;
    struct ArtGmuMemory log;            // at most ART_GMU_LOG_PAGES
    uint32_t queues;                       // address of the message queues, ART_GMU_QUEUE_BYTES long
};

// Sends one message through the queues and waits for its answer, in the vendor
// driver for up to a second. True only if the GMU has accepted it. A sender that
// waits should give up once art_gmu_healthy returns false.
typedef bool (*ArtGmuSend)(void *context, uint32_t id, const uint32_t *payload, uint32_t words);

enum ArtGmuStop {
    ART_GMU_STOPPED,  // turn off the clocks and the domains, then unmap the memory
    ART_GMU_GX_ON,    // The GX domain is still on. Turn it off with art_gx_off (ArtPower/Clock.h), then stop again.
    ART_GMU_ACTIVE    // The GMU or the GPU may still use memory. Keep everything and stop again.
};

// Private to the kit, except that a log may read the faults. Zero initialization
// is a closed owner. Do that only once, because it remembers across stops whether
// the RSCC sleeps.
struct ArtGmu {
    struct ArtIo io;
    ArtGmuSend send;
    void *context;
    uint32_t faults;
    uint32_t log, queues, kept, message[3];
    uint8_t state, levels, rates;
    bool used, announced, settled, drowsy, asleep;
};

// Take the register access without using it. Offsets of io count from 0x3d00000
// and reach 0x9f000. write32 must also order earlier writes to the memory of the
// GMU before the register. The poll limit must allow 100 ms. A wait also reads
// two fault registers each time. Fails while the GMU is not stopped.
bool art_gmu_open(struct ArtGmu *gmu, const struct ArtIo *io, ArtGmuSend send, void *context);

// Write the firmware and read all of it back. The GMU must be held in reset, as
// after its domain was turned on. Can be repeated after a failure. The memory and
// the log are cleared until the first start after art_gmu_open. Pass the same
// ones from then on, because the firmware keeps its state there. Open again for
// other memory.
bool art_gmu_load(struct ArtGmu *gmu, const struct ArtGmuSetup *setup);

// Set up the message queues first. True means that the firmware runs and has
// taken them. After a failure of this or any later call only a stop is accepted,
// unless an argument was refused.
bool art_gmu_start(struct ArtGmu *gmu);

// Tell the GMU about a new message in its queue. For the sender.
void art_gmu_notify(struct ArtGmu *gmu);

// False if the watchdog has expired, the processor has crashed or the registers
// do not answer.
bool art_gmu_healthy(struct ArtGmu *gmu);

// Hand over the tables and cast the first vote.
bool art_gmu_begin(struct ArtGmu *gmu, const struct ArtGmuPower *power, unsigned level, unsigned rate);

// Ask for a level of the GPU clock and for a peak rate, both from 1. The average
// stays a bandwidth vote of the board. This kit does not hand over the protections
// BCL, CLX, ACD and TDCVS that the vendor driver sets up. High levels are not safe
// without them.
bool art_gmu_vote(struct ArtGmu *gmu, unsigned level, unsigned rate);

// Keep the GX domain on. Registers of the GPU behind it may be used only
// between these two. The first one after a start also announces the GPU.
bool art_gmu_hold(struct ArtGmu *gmu);
void art_gmu_release(struct ArtGmu *gmu);

// Ends in any state. The GPU must be idle for an orderly stop. If that fails or
// something failed before, the GMU is put into reset and its bus is halted. In
// the worst case this takes about 30 times the poll limit. A GMU that this owner
// has not started is not looked at.
enum ArtGmuStop art_gmu_stop(struct ArtGmu *gmu);

#ifdef __cplusplus
}
#endif
