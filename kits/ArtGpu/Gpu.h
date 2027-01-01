// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// The command processor of Adreno 850 v2. The kit sets up the GPU, starts the
// firmware of the command processor, hands over commands that a user space driver
// has built and reports when they are done or the GPU has failed. There is one
// queue, and all commands run in the address space that the board has put into
// context bank 0 of the SMMU.
//
// Order of a start, with the steps of the board in brackets:
//   [each time after the GPU_CX domain was turned on, before the GMU starts:
//    art_gpu_smmu_reset and context bank 0 with stream 0]
//   [art_gmu_hold] for the first start art_gpu_microcode, art_gpu_start
//   [the secure world checks gen81100_zap.mbn and starts it with PAS number 13.
//    The vendor driver does this only once and not again after GX was off.]
//   art_gpu_unlock, art_gpu_submit, ...
// Order of a stop:
//   art_gpu_stop [art_gmu_release, art_gmu_stop, memory]
#pragma once
#include <stddef.h>
#include "ArtGpu/GpuSetup.h"
#include "ArtCore/Io.h"

#ifdef __cplusplus
extern "C" {
#endif

enum {
    ART_GPU_PAGE = 0x1000, ART_GPU_RING_BYTES = 0x8000, ART_GPU_MAX_BUFFERS = 1000, ART_GPU_IN_FLIGHT = 16
};

// Interrupts that are kept in the field events
enum {
    ART_GPU_BUS = 1 << 1, ART_GPU_GPC_ERROR = 1 << 7, ART_GPU_COMMAND_ERROR = 1 << 9, ART_GPU_DONE = 1 << 20,
    ART_GPU_HANG = 1 << 23, ART_GPU_ADDRESS = 1 << 24, ART_GPU_TRAP = 1 << 25, ART_GPU_MISSING = 1 << 29
};

// Memory that starts on a page on both sides and is coherent or uncached. No
// address of the GPU may lie in tile memory, which takes 24 MiB from 0x4000000.
struct ArtGpuMemory {
    volatile uint32_t *cpu;
    uint64_t address;   // as the GPU sees it
};

// Commands cannot change any of it if it is mapped for privileged access only.
// The GPU writes to the page named shared and only reads the others.
struct ArtGpuLayout {
    uint64_t sqe, aqe;               // what art_gpu_microcode has stored
    struct ArtGpuMemory ring;     // ART_GPU_RING_BYTES
    struct ArtGpuMemory shared;   // one page
};

// Commands in memory that the GPU can read
struct ArtGpuCommands {
    uint64_t address;
    uint32_t words;
};

// For a log after a failure. The last three mean something only if a bit asks for them.
struct ArtGpuReport {
    uint32_t events, missing;     // since the start, and which disabled part was used
    uint32_t busy;                // register 0x12
    uint32_t position, end;       // of the command processor and of the kit in the ring, in words
    uint32_t finished, issued;    // commands
    uint32_t errors;              // register 0x8b5. Bits 0 to 6: hardware, bits 16 to 22: commands, by pipe
    uint32_t hardware, commands;  // registers 0x8b3 of the first failed pipe and 0x8b7
    uint32_t packet;              // for bit 8 of commands: the one that is not known
    uint32_t protection;          // for bit 10 of commands: register in bits 0 to 17, bit 20 for a read
};

// Private to the kit. Zero initialization is a closed owner.
struct ArtGpu {
    struct ArtIo io;
    struct ArtGpuParts parts;
    volatile uint32_t *ring, *shared;
    uint64_t address;
    uint32_t end, issued, events, missing;
    uint16_t passed[ART_GPU_IN_FLIGHT];
    uint8_t state;
};

// Store gen81100_sqe.fw or gen81100_aqe.fw, which the board has authenticated, and
// read it back. The memory must be coherent or uncached, and the GPU must see it
// from the start of a page. Both stay as long as the GPU is used.
bool art_gpu_microcode(const uint8_t *file, size_t bytes, volatile uint32_t *to, size_t room);

// Set up the GPU and start its command processor. GX must have been off since the
// last start. Offsets of io count from 0x3d00000 and reach 0xa0000. write32 must
// also order earlier writes to memory before the register. The poll limit must
// allow 2 s. After a failure of this or any later call only a stop is accepted,
// unless an argument was refused.
bool art_gpu_start(struct ArtGpu *gpu, const struct ArtIo *io, const struct ArtGpuLayout *layout);

// Leave the secure mode in which the GPU starts.
bool art_gpu_unlock(struct ArtGpu *gpu);

// Run these buffers in order, after everything before, and with a clean state. The
// commands themselves must drop what the caches of the GPU hold of changed memory.
// Returns a number that counts up from 1 after each start, or 0 if an argument was
// refused, after a failure, or if too much is waiting. ART_GPU_IN_FLIGHT small
// submissions or one of any size always fit.
uint32_t art_gpu_submit(struct ArtGpu *gpu, const struct ArtGpuCommands *buffers, unsigned count);

// True once the commands with this number are done and have left the caches.
bool art_gpu_finished(const struct ArtGpu *gpu, uint32_t number);

// Take the interrupts of the GPU. Call it while waiting, or after SPI 364 from
// where all other calls are made, not from the first interrupt handler. Look for
// finished commands after it. False after a hang or another failure that ends
// everything and turns off the interrupts. Other errors are only kept in events,
// as the vendor driver does.
bool art_gpu_healthy(struct ArtGpu *gpu);

// Wait until all commands are done, up to the poll limit. It can be called again if the poll limit was
// too short and the GPU is still healthy.
bool art_gpu_idle(struct ArtGpu *gpu);

// Zero if the GPU was not started. Changes registers, but no state.
void art_gpu_inspect(const struct ArtGpu *gpu, struct ArtGpuReport *report);

// Turn off the interrupts. True if the GPU was idle before. Otherwise it may still
// use memory until art_gmu_stop has succeeded.
bool art_gpu_stop(struct ArtGpu *gpu);

#ifdef __cplusplus
}
#endif
