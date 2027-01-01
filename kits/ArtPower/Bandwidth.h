// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Bandwidth votes for the interconnect paths that Madrid uses.
// Several paths share each voted resource, so one owner sends all of them.
#pragma once
#include "ArtPower/Rsc.h"

#ifdef __cplusplus
extern "C" {
#endif

// A plain name is the way of that block to memory, and CONFIG is the way of the
// CPU to its registers.
enum ArtPath {
    ART_CPU_PATH, ART_UFS_PATH, ART_UFS_CONFIG_PATH,
    ART_USB_PATH, ART_USB_IPA_PATH, ART_USB_CONFIG_PATH,
    ART_PCIE_LINK_PATH, ART_PCIE_PATH,       // the link and the rest of its way to memory
    ART_GPU_PATH, ART_GPU_SMMU_PATH, ART_DISPLAY_PATH, ART_DISPLAY_CONFIG_PATH,
    ART_VIDEO_CACHE_PATH, ART_VIDEO_PATH,    // to the system cache, and from there to memory
    ART_VIDEO_CONFIG_PATH,
    ART_CAMERA_PATH, ART_CAMERA_CONFIG_PATH,  // the HF and SF ports together
    ART_MODEM_PATH, ART_ADSP_PATH, ART_CDSP_PATH, ART_SOCCP_PATH, ART_SOCCP_CONFIG_PATH,
    ART_CRYPTO_PATH,
    ART_QUP1_PATH, ART_QUP2_PATH, ART_QUP3_PATH, ART_QUP4_PATH,  // the core clocks of a wrapper
    ART_QUP_CONFIG_PATH, ART_QUP_PATH,       // shared by all wrappers
    ART_PATHS
};

enum { ART_BANDWIDTH_VOTES = 17 };

// Private. Start with zeroed storage.
struct ArtBandwidth {
    struct ArtRsc *rsc;  // NULL while closed
    bool released;
    struct ArtResource votes[ART_BANDWIDTH_VOTES];
    uint32_t sent[ART_BANDWIDTH_VOTES];  // the confirmed vote, or zero
    struct { uint32_t average, peak; } paths[ART_PATHS];
};

// Look up every resource. No register is accessed. The owner serializes every
// call that uses the RSC, which must outlive the instance. Open it once per boot.
bool art_bandwidth_open(struct ArtBandwidth *bandwidth, struct ArtRsc *rsc, const uint8_t *cmd_db,
                           size_t cmd_db_bytes);

// Replace the request of one path, in units of 1000 bytes per second. Ask before
// turning its user on and ask for zero after turning it off. False means that
// some votes are not confirmed. The request still counts, so repeat it to retry
// or ask for zero.
//
// The firmware and the CPU depend on votes that nobody has asked for here. Until
// the release, a resource they may share goes to its highest vote with its first
// user and stays there.
bool art_bandwidth_set(struct ArtBandwidth *bandwidth, unsigned path, uint32_t average, uint32_t peak);

// Every user has asked for its bandwidth, the CPU and the running display
// included. From now on all votes follow the requests. Repeat it after false.
bool art_bandwidth_release(struct ArtBandwidth *bandwidth);

#ifdef __cplusplus
}
#endif
