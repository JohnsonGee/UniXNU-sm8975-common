// PCIe root port 0 and its PHY.
#pragma once
#include "ArtCore/Io.h"

#ifdef __cplusplus
extern "C" {
#endif

// The two lane PCIe PHY at 0x1c06000. The pipe clock starts between load and start.
bool art_pcie_phy_load(const struct ArtIo *phy);
bool art_pcie_phy_start(const struct ArtIo *phy);
bool art_pcie_phy_stop(const struct ArtIo *phy);

#ifdef __cplusplus
}
#endif
