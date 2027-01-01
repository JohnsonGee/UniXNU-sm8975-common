// The USB controller and its PHYs.
#pragma once
#include "ArtCore/Io.h"

#ifdef __cplusplus
extern "C" {
#endif

// The eUSB2 PHY at 0xfe3000, after the repeater in front of it. It has no lock
// signal. True means that every setting was read back.
bool art_usb2_phy_start(const struct ArtIo *phy);

// The USB 3 and DisplayPort PHY at 0xfe8000. flipped selects the other side of
// the connector. Turn on the pipe clock between the two calls because the PLL
// feeds it. equalizer is the setting that the board chooses for its role.
bool art_usb3_phy_load(const struct ArtIo *phy, bool flipped);
bool art_usb3_phy_start(const struct ArtIo *phy, uint8_t equalizer);
bool art_usb3_phy_stop(const struct ArtIo *phy);

#ifdef __cplusplus
}
#endif
