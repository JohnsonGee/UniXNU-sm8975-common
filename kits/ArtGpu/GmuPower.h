// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// The tables from which the GMU takes its votes for voltage and bandwidth. Pure
// computation. A wrong voltage can damage the chip, so the points of operation
// must be those of the fused speed bin.
#pragma once
#include "ArtPower/Rpmh.h"

#ifdef __cplusplus
extern "C" {
#endif

enum {
    ART_GPU_POINTS = 31, ART_GMU_POINTS = 15, ART_GMU_RATES = 16,
    ART_GMU_POINT_WORDS = 6 + 3 * (ART_GPU_POINTS + 1) + 2 * (ART_GMU_POINTS + 1),
    ART_GMU_RATE_WORDS = 159
};

// What the GMU votes for, from the command database
struct ArtGmuSupply {
    struct ArtResource gfx, gmxc, gbx, cx, mx;  // voltage levels
    struct ArtResource sh0, mc0, acv, cn0;      // bandwidth
};

// Fails with the status of the first resource that cannot be used. out may then
// be incomplete.
enum ArtDbStatus art_gmu_supply(const uint8_t *db, size_t bytes, struct ArtGmuSupply *out);

struct ArtGmuPoint { uint32_t khz; uint16_t level; };

struct ArtGmuPower {
    uint32_t points[ART_GMU_POINT_WORDS];  // payload of the message with both clocks
    uint32_t rates[ART_GMU_RATE_WORDS];    // payload of the message with the bandwidth
    uint16_t point_words;
    uint8_t levels, rate_count;               // rows of the GPU clock and of the bandwidth, each with its off row
};

// gpu and gmu list clocks from low to high with their voltage level and without
// an off entry. rates starts with zero and rises, in units of 1000 bytes per
// second, as in qcom,bus-table-ddr. Level n of the GPU is then gpu[n - 1], and
// rate n is rates[n]. Each clock gets the lowest listed level that suffices. A
// level above the list fails instead of settling for less. out is written only on
// success.
bool art_gmu_power(const struct ArtGmuSupply *supply, const struct ArtGmuPoint *gpu, unsigned gpu_count,
                      const struct ArtGmuPoint *gmu, unsigned gmu_count, const uint32_t *rates,
                      unsigned rate_count, struct ArtGmuPower *out);

#ifdef __cplusplus
}
#endif
