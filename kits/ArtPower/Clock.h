// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

// Clocks, power domains and resets of the peripherals behind seven clock
// controllers. Serial engines have their own kit. All rates, sources and
// voltage levels come from the tables of the kit.
#pragma once
#include "ArtCore/Io.h"

#ifdef __cplusplus
extern "C" {
#endif

enum ArtBlock {
    ART_GCC,      // 0x100000
    ART_TCSR,     // 0x3b13040, reference clocks
    ART_GPUCC,    // 0x3d90000
    ART_VIDEOCC,  // 0x20f0000
    ART_MCLKCC,   // 0x1760000, camera master clocks
    ART_CAMCC,    // 0x956d000
    ART_GXCLK,    // 0x3d68024, the GX domain of the GPU
    ART_BLOCKS
};

enum ArtClock {
    ART_UFS_AXI, ART_UFS_AGGRE, ART_UFS_AHB, ART_UFS_UNIPRO, ART_UFS_ICE, ART_UFS_PHY_AUX,
    ART_UFS_TX0, ART_UFS_RX0, ART_UFS_RX1, ART_UFS_REF,
    ART_USB_MASTER, ART_USB_CFG, ART_USB_AGGRE, ART_USB_UTMI, ART_USB_SLEEP,
    ART_USB_PHY_AUX, ART_USB_PHY_COM, ART_USB_PIPE, ART_USB2_REF, ART_USB3_REF,
    ART_PCIE_LINK_XO, ART_PCIE_AGGRE, ART_PCIE_CNOC, ART_PCIE_ANOC_AHB, ART_PCIE_AUX,
    ART_PCIE_CFG, ART_PCIE_MASTER, ART_PCIE_SLAVE, ART_PCIE_SLAVE_Q2A, ART_PCIE_PHY_AUX,
    ART_PCIE_RCHNG, ART_PCIE_PIPE, ART_PCIE_PIPE_DIV2, ART_PCIE_REF,
    ART_GPU_MEMNOC, ART_GPU_AHB, ART_GPU_GMU, ART_GPU_HUB, ART_GPU_MXG_AHB, ART_GPU_SMMU,
    ART_VIDEO_AXI0, ART_VIDEO_AXI0C, ART_VIDEO_CX_AXI0, ART_VIDEO_CTL, ART_VIDEO_CTL_FREERUN,
    ART_VIDEO_CTL_CPU_FREERUN, ART_VIDEO_CTL_DEBUG, ART_VIDEO_CORE, ART_VIDEO_BITSTREAM,
    ART_VIDEO_VPP_GATING, ART_VIDEO_VPP0, ART_VIDEO_VPP1, ART_VIDEO_APV,
    ART_CAMERA_MCLK1, ART_CAMERA_MCLK2, ART_CAMERA_MCLK3, ART_CAMERA_MCLK4,
    ART_CAMERA_HF_AXI, ART_CAMERA_SF_AXI, ART_CAM_TOP_AHB, ART_CAM_TOP_FAST_AHB, ART_CAMNOC_NRT_AXI,
    ART_CAMNOC_RT_AXI, ART_CAM_CORE_AHB, ART_CAM_TITAN_MNOC_HF, ART_CAM_TITAN_MNOC_SF,
    ART_CAM_QDSS_DEBUG_XO, ART_CAM_CSID_CSIPHY_RX, ART_CAM_IFE_LITE_AHB, ART_CAM_IFE_LITE,
    ART_CAM_IFE_LITE_CPHY_RX, ART_CAM_IFE_LITE_CSID, ART_CAMNOC_RT_IFE_LITE, ART_CAM_CSIPHY0,
    ART_CAM_CSI0PHYTIMER, ART_CAM_CSIPHY1, ART_CAM_CSI1PHYTIMER, ART_CAM_CSIPHY2,
    ART_CAM_CSI2PHYTIMER, ART_CAM_CSIPHY3, ART_CAM_CSI3PHYTIMER, ART_CAM_CSIPHY4,
    ART_CAM_CSI4PHYTIMER, ART_CAM_CSIPHY5, ART_CAM_CSI5PHYTIMER,
    ART_CLOCKS
};

enum ArtDomain {
    ART_UFS_DOMAIN, ART_UFS_PHY_DOMAIN, ART_USB_DOMAIN, ART_USB_PHY_DOMAIN,
    ART_PCIE_DOMAIN, ART_PCIE_PHY_DOMAIN, ART_GPU_CX_DOMAIN, ART_GPU_MXG_DOMAIN,
    ART_VIDEO_CTL_DOMAIN, ART_VIDEO_CORE_DOMAIN, ART_VIDEO_VPP0_DOMAIN, ART_VIDEO_VPP1_DOMAIN,
    ART_VIDEO_APV_DOMAIN, ART_VIDEO_MM_DOMAIN, ART_VIDEO_CX_DOMAIN,
    ART_CAM_TITAN_TOP_CX_DOMAIN, ART_CAM_TITAN_TOP_DOMAIN,  // on in this order
    ART_DOMAINS
};

enum ArtReset {
    ART_UFS_RESET, ART_USB_RESET, ART_USB2_PHY_RESET, ART_USB3_PHY_RESET, ART_USB3_COMMON_RESET,
    ART_PCIE_RESET, ART_PCIE_PHY_RESET, ART_VIDEO_AXI0C_RESET, ART_VIDEO_CTL_FREERUN_RESET,
    ART_RESETS
};

// Private to the kit. Zero initialization is a closed owner.
struct ArtClocks {
    struct ArtIo io[ART_BLOCKS];
    uint8_t ready, clocks[ART_CLOCKS], domains[ART_DOMAINS];
    uint8_t rates[36];   // by root clock
    uint8_t tried[36];   // sources since the last confirmed switch, by root clock. One bit stands for all PLLs.
    uint32_t added[2];   // source votes that were not already set by the firmware
};

// Take the register access of every controller. A controller that the board
// does not map has no callbacks. One pause must last at least a microsecond
// and the limit must allow two milliseconds. Nothing is written.
bool art_clocks_open(struct ArtClocks *clocks, const struct ArtIo io[ART_BLOCKS]);

// Keep the register clocks of a controller on. All later calls need this once
// for each controller they touch. The rails of the controller must be voted on
// first, or its registers hang the bus.
bool art_clocks_start(struct ArtClocks *clocks, unsigned block);

// Domains and clocks are counted. Only the last user turns them off and only
// users of this owner can. If turning on fails it is turned off again, also if the
// firmware had left it on. It is not idle if that is not confirmed. If others may keep
// it on, only the own request is. Then, and if turning off fails, only turning off is
// allowed until it succeeds.
bool art_domain_on(struct ArtClocks *clocks, unsigned domain);
bool art_domain_off(struct ArtClocks *clocks, unsigned domain);

// The firmware of the GMU turns the GX domain of the GPU on and off, and it is not in the
// list for that reason. Turn it off only after that firmware was stopped and has left it
// on, as it does after a crash. GPU_CX must still be on for that. Repeat it after false.
bool art_gx_off(struct ArtClocks *clocks);

// This owner left nothing on. No register is accessed.
bool art_domain_idle(const struct ArtClocks *clocks, unsigned domain);
bool art_clock_idle(const struct ArtClocks *clocks, unsigned clock);

// Select one of the listed rates for a clock and all others with the same root.
// level is the lowest level that is voted for on CX, MX and, for video and
// camera, MMCX and MXC. A rate that needs more is refused and changes nothing.
// Clocks with a root cannot be turned on before this. Turning off the last of them
// forgets the rate. Any other failure can leave the root between two sources, and
// its PLL at either rate or stopped. Then no clock of this root can be turned on
// until a rate is set. Ask again, also for the old rate, or forget it.
bool art_clock_rate(struct ArtClocks *clocks, unsigned clock, uint32_t hz, unsigned level);

// Give up a rate, such as after one of its clocks failed to turn on or after a
// failed change. Without this its PLL runs on, and the rails must stay. True means
// that the root has no rate and its votes are gone, or that another clock holds on to
// it, which gives it up when it has turned off. After false ask again.
bool art_clock_forget(struct ArtClocks *clocks, unsigned clock);
bool art_clock_on(struct ArtClocks *clocks, unsigned clock);
bool art_clock_off(struct ArtClocks *clocks, unsigned clock);

// Feed a symbol or pipe clock from its PHY, or from the crystal while the PHY
// is not running.
bool art_clock_from_phy(struct ArtClocks *clocks, unsigned clock, bool phy);

bool art_reset(struct ArtClocks *clocks, unsigned reset, bool asserted);

#ifdef __cplusplus
}
#endif
