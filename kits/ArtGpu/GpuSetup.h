// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// The registers of Adreno 850 v2 that are set before its command processor
// starts: memory ranges, clock gating, work arounds and the ranges of registers
// that commands from user space cannot reach. Gpu.c calls these two.
#pragma once
#include "ArtCore/Io.h"

#ifdef __cplusplus
extern "C" {
#endif

enum { ART_GPU_POWER_UP_WORDS = 0x714 / 4 };

// What this chip has. The GPU is built from equal slices and some may be fused off.
struct ArtGpuParts {
    uint32_t slices;   // one bit each
    uint32_t tile_memory;   // bytes, from 0x4000000 on for shaders
    bool lpac;   // the second, low priority compute queue works
};

// Needed each time after GX was turned on. The memory layout of compressed images is
// the one for LPDDR5X (UBWC 6, highest bank bit 16). Fails if no slice answers, if
// the clock gating does not report back or if a protected range does not read back.
bool art_gpu_configure(const struct ArtIo *io, struct ArtGpuParts *parts);

// Call it once the command processor has left the secure mode. Sets the protection of
// tile memory again, as the vendor driver does, and stores the registers that the
// command processor restores by itself after it lost its power.
bool art_gpu_record(const struct ArtIo *io, const struct ArtGpuParts *parts,
                       volatile uint32_t list[ART_GPU_POWER_UP_WORDS]);

#ifdef __cplusplus
}
#endif
