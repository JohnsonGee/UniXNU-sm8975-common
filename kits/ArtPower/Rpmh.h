// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Command database lookups and RPMh vote encoding.
// Pure computation. The RSC owner submits the commands and tracks completion.
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum { ART_ARC_LEVELS = 32, ART_VRM_COMMANDS = 3 };

// The slave record listing a resource, repeated in bits 18:16 of its address.
enum ArtKind { ART_ARC = 3, ART_VRM = 4, ART_BCM = 5 };

enum ArtDbStatus {
    ART_DB_OK,
    ART_DB_ARGUMENT,
    ART_DB_ABSENT,       // too short or wrong magic
    ART_DB_CORRUPT,
    ART_DB_MISSING,
    ART_DB_DUPLICATE
};

struct ArtResource {
    uint32_t address;
    uint8_t kind, level_count;
    uint16_t levels[ART_ARC_LEVELS];  // ARC only, strictly ascending
    uint32_t unit;                       // BCM only, zero if not listed, like the next two
    uint16_t width;
    uint8_t domain;                      // votes of one clock domain are committed together
};

// db is a stable private copy of the AOP region. Names have at most eight
// characters. out is written only on success.
enum ArtDbStatus art_cmd_db_find(const uint8_t *db, size_t bytes, const char *name,
                                       struct ArtResource *out);

// Regulator families named by the board. PLAIN rails never receive a mode vote.
enum ArtRegulator {
    ART_PLAIN, ART_PMIC5_LDO, ART_PMIC7_LDO, ART_HFSMPS, ART_FTSMPS, ART_BOB
};
// Values 0 to 4 match the vendor tree's qcom,init-mode numbering.
enum ArtMode {
    ART_MODE_PASS, ART_MODE_RET, ART_MODE_LPM, ART_MODE_AUTO, ART_MODE_HPM,
    ART_MODE_NONE
};

// Board limits. A rail without known limits must not be described.
struct ArtRail {
    uint32_t min_uv, max_uv;
    enum ArtRegulator regulator;
};

struct ArtCommand { uint32_t address, value; };

// All encoders return the number of commands, or 0 without touching out.
// Send one result as a single ordered request with completion on every
// command. An enabled LDO must never see its old mode or voltage, so the
// enable vote is always last.
unsigned art_vrm_on(const struct ArtResource *resource, const struct ArtRail *rail,
                       uint32_t microvolts, enum ArtMode mode,
                       struct ArtCommand out[ART_VRM_COMMANDS]);
unsigned art_vrm_off(const struct ArtResource *resource, struct ArtCommand *out);
// Turn on a clock buffer, which has neither voltage nor mode.
unsigned art_buffer_on(const struct ArtResource *resource, struct ArtCommand *out);

// Vote for the lowest listed level that satisfies the request. A request above
// the highest listed level fails instead of settling for less. Level 0 drops
// the vote and needs a listed off level.
unsigned art_arc_vote(const struct ArtResource *resource, uint32_t min_level, uint32_t max_level,
                         uint32_t level, struct ArtCommand *out);

// Vote bandwidth in the units of the resource. Both zero drop the vote. The
// request is committed at once, so send one resource per request.
unsigned art_bcm_vote(const struct ArtResource *resource, uint32_t average, uint32_t peak,
                         struct ArtCommand *out);

#ifdef __cplusplus
}
#endif
