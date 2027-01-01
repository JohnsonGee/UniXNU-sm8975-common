// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// The SMMU between the GPU with its GMU and memory. It loses its setup with the
// GPU_CX domain and may then let every address through. This is the setup that
// ArmSmmu4K of UniXNU expects before it programs a context and attaches streams.
//
// The vendor driver gives context bank 0 to stream 0 of the GPU and bank 1 to
// stream 1, which only LPAC uses. The GMU has stream 5 and a bank from 2.
#pragma once
#include "ArtCore/Io.h"

#ifdef __cplusplus
extern "C" {
#endif

// Let every stream fault, turn off all contexts and drop all translations. Call
// it each time after the domain was turned on, while the GMU is held in reset.
// Offsets of io count from 0x3da0000 and reach 0x40000.
bool art_gpu_smmu_reset(const struct ArtIo *io);

#ifdef __cplusplus
}
#endif
