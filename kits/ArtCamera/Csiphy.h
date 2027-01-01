// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// CSI-2 receiver PHYs and the switch between the main and the always-on camera
// path.
#pragma once
#include "ArtCamera/Csi.h"

#ifdef __cplusplus
extern "C" {
#endif

enum {
    ART_CSIPHY_SETTLE = 0x19,  // settle count in the D-PHY table of the vendor driver
    // Parts of a sensor that both camera paths can use.
    ART_CAMERA_PHY = 1 << 0,
    ART_CAMERA_MCLK = 1 << 8
};

// Start a PHY whose rails, clocks and always-on switch are ready. Offsets are
// relative to the PHY, 0x9523000 + 0x2000 * source, and reach 0x1188. The
// receiver starts before and the sensor after the PHY. kbps is the rate of one
// trio of C-PHY, which selects its timing. D-PHY has one timing for all rates
// and ignores it. A D-PHY link without lane 0 is refused, because its clock would
// arrive on lane 3. settle is the settle count, which the module file of the
// sensor names for each mode. D-PHY takes at most 255. Zero takes the count of
// the timing table, which the vendor driver always replaces. sleep_us gets the
// context of io and waits at least the given time. The limit of io must allow
// 10 ms for the reference generator.
// True means that the reference is up, the lanes read back as enabled and the
// PHY still answers after its release from reset. The other settings and the
// release are written blindly, as in the vendor driver. After a failure call
// stop, or start again.
bool art_csiphy_start(const struct ArtIo *io, const struct ArtCsiLink *link, uint32_t kbps, uint16_t settle,
                         void (*sleep_us)(void *context, uint32_t us));

// Stop the sensor first. Works in any state of a PHY that has its clocks. True
// means that the lanes read back as off and the PHY still answers after its
// reset, so that its clocks and rails may go. After a failure leave them on and
// stop again.
bool art_csiphy_stop(const struct ArtIo *io, void (*sleep_us)(void *context, uint32_t us));

// Give parts of the front (0) or ultrawide (1) camera to the main path or back
// to the always-on path. Offsets are relative to 0x900b000. The master clock
// moves to the main path before the sensor gets its supplies and back after they
// are off. The PHY moves before its start and after its stop. False means that
// the path is unknown.
bool art_camera_path(const struct ArtIo *io, unsigned camera, uint32_t parts, bool always_on);

#ifdef __cplusplus
}
#endif
