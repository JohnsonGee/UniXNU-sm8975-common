// SPDX-License-Identifier: MPL-2.0
// Copyright (c) 2027, JohnsonGee

#include "ArtPower/Clock.h"

enum {
    // Branches
    ENABLE = 1 << 0, HARDWARE_GATED = 1 << 1, KEEP_PERIPHERY = 1 << 13, KEEP_CORE = 1 << 14,
    NOC_STATE = 7 << 28, NOC_ON = 2 << 28,
    // Root clocks
    UPDATE = 1 << 0, CONFIG = 0x4, DIVIDER = 0x1f, SELECT = 7 << 8, FRACTION = 3 << 12, AUTOMATIC = 1 << 20,
    // Power domains
    COLLAPSE = 1 << 0, HARDWARE = 1 << 1, OVERRIDE = 1 << 2, WAITS = 0xfff << 12, RETAIN = 1 << 11,
    DOMAIN_STATUS = 0x4, DOWN = 1 << 15, UP = 1 << 16,
    // PLLs
    MODE = 0x0, OPERATION = 0x4, FACTOR = 0x10, ALPHA = 0x14, USER = 0x18, TUNING = 0x20, TEST = 0x2c,
    OUTPUT = 1 << 0, RELEASED = 1 << 2, UNCALIBRATED = 1 << 8, TAKEN = 1 << 13, TAKE = 1 << 14,
    OUTPUTS = 7, POST_DIVIDERS = 0xff << 10, VOTED_ON = 1 << 25, RUN = 1, CALIBRATION = 0x44440000,
    CRYSTAL = 19200000,
    FROM_CRYSTAL = 2,
    // Users of a clock or domain. HALF marks one that did not turn off completely, or
    // whose failed start was not undone. It cannot be turned on until turning it off
    // succeeds.
    LIMIT = UINT8_MAX - 1, HALF = UINT8_MAX,
    // Recorded with a rate that is not confirmed. The root may be on either side of
    // a switch and its PLL may run at another rate or be off, so no clock can be
    // turned on.
    MOVING = 0x80
};
static const uint32_t CLOCK_OFF = 1u << 31, LOCKED = 1u << 31, POWERED = 1u << 31;

// CHECKED branches report both directions. The state of VOTED ones also depends
// on other processors, so only turning on can be confirmed. SILENT ones report
// nothing useful. Once on, STAYS branches follow their domain. They are not turned
// off again unless something failed.
enum { CHECKED = 0, VOTED = 1, SILENT = 2, GATED = 4, CORE = 8, PERIPHERY = 16, STAYS = 32 };
enum {
    ROOT_UFS_AXI = 1, ROOT_UFS_UNIPRO, ROOT_UFS_ICE, ROOT_UFS_PHY_AUX, ROOT_USB_MASTER, ROOT_USB_UTMI,
    ROOT_USB_PHY_AUX, ROOT_PCIE_AUX, ROOT_PCIE_PHY_AUX, ROOT_PCIE_RCHNG, ROOT_GMU, ROOT_HUB,
    ROOT_VIDEO_CTL, ROOT_VIDEO_CORE, ROOT_VIDEO_BITSTREAM, ROOT_VIDEO_APV, ROOT_MCLK1, ROOT_MCLK2,
    ROOT_MCLK3, ROOT_MCLK4,
    ROOT_CAM_SLOW_AHB, ROOT_CAM_FAST_AHB, ROOT_CAM_NOC, ROOT_CAM_CPHY_RX, ROOT_CAM_IFE_LITE, ROOT_CAM_LITE_CSID,
    ROOT_CAM_XO, ROOT_CAM_PHY0_TIMER, ROOT_CAM_PHY1_TIMER, ROOT_CAM_PHY2_TIMER, ROOT_CAM_PHY3_TIMER,
    ROOT_CAM_PHY4_TIMER, ROOT_CAM_PHY5_TIMER,
    ROOTS
};
enum {
    SOURCE_CRYSTAL, SOURCE_GPLL0, SOURCE_GPLL0_GPU, SOURCE_GPLL0_GPU_DIV, SOURCE_GPLL4, SOURCE_GPLL5,
    SOURCE_GPU_PLL, SOURCE_VIDEO_PLL0, SOURCE_VIDEO_PLL1, SOURCE_VIDEO_PLL2, SOURCE_VIDEO_PLL3,
    SOURCE_CAM_PLL
};

// State register, vote register and bit, controller, root clock
static const struct {
    uint32_t state, vote;
    uint8_t bit, block, root, flags;
} clocks[ART_CLOCKS] = {
    [ART_UFS_AXI] = {0x77018, 0x77018, 0, ART_GCC, ROOT_UFS_AXI, VOTED | GATED},
    [ART_UFS_AGGRE] = {0x770f0, 0x770f0, 0, ART_GCC, ROOT_UFS_AXI, VOTED | GATED},
    [ART_UFS_AHB] = {0x77028, 0x77028, 0, ART_GCC, 0, VOTED | GATED},
    [ART_UFS_UNIPRO] = {0x7706c, 0x7706c, 0, ART_GCC, ROOT_UFS_UNIPRO, VOTED | GATED},
    [ART_UFS_ICE] = {0x7707c, 0x7707c, 0, ART_GCC, ROOT_UFS_ICE, VOTED | GATED | CORE},
    [ART_UFS_PHY_AUX] = {0x770bc, 0x770bc, 0, ART_GCC, ROOT_UFS_PHY_AUX, VOTED | GATED},
    [ART_UFS_TX0] = {0x7702c, 0x7702c, 0, ART_GCC, 0, SILENT},
    [ART_UFS_RX0] = {0x77030, 0x77030, 0, ART_GCC, 0, SILENT},
    [ART_UFS_RX1] = {0x770d8, 0x770d8, 0, ART_GCC, 0, SILENT},
    [ART_UFS_REF] = {0x10, 0x10, 0, ART_TCSR, 0, SILENT},
    [ART_USB_MASTER] = {0x39018, 0x39018, 0, ART_GCC, ROOT_USB_MASTER, CHECKED},
    [ART_USB_CFG] = {0x39090, 0x39090, 0, ART_GCC, ROOT_USB_MASTER, VOTED | GATED},
    [ART_USB_AGGRE] = {0x39094, 0x39094, 0, ART_GCC, ROOT_USB_MASTER, VOTED | GATED},
    [ART_USB_UTMI] = {0x3902c, 0x3902c, 0, ART_GCC, ROOT_USB_UTMI, CHECKED},
    [ART_USB_SLEEP] = {0x39028, 0x39028, 0, ART_GCC, 0, CHECKED},
    [ART_USB_PHY_AUX] = {0x39068, 0x39068, 0, ART_GCC, ROOT_USB_PHY_AUX, CHECKED},
    [ART_USB_PHY_COM] = {0x3906c, 0x3906c, 0, ART_GCC, ROOT_USB_PHY_AUX, CHECKED},
    [ART_USB_PIPE] = {0x39070, 0x39070, 0, ART_GCC, 0, SILENT},
    [ART_USB2_REF] = {0x18, 0x18, 0, ART_TCSR, 0, SILENT},
    [ART_USB3_REF] = {0x8, 0x8, 0, ART_TCSR, 0, SILENT},
    [ART_PCIE_LINK_XO] = {0x43014, 0x43014, 0, ART_GCC, 0, SILENT},
    [ART_PCIE_AGGRE] = {0x10068, 0x52000, 24, ART_GCC, 0, SILENT},
    [ART_PCIE_CNOC] = {0x10058, 0x52008, 6, ART_GCC, 0, VOTED},
    [ART_PCIE_ANOC_AHB] = {0x10050, 0x52000, 20, ART_GCC, 0, SILENT},
    [ART_PCIE_AUX] = {0x6b044, 0x52020, 4, ART_GCC, ROOT_PCIE_AUX, VOTED | GATED | CORE | PERIPHERY},
    [ART_PCIE_CFG] = {0x6b040, 0x52020, 3, ART_GCC, 0, VOTED | GATED},
    [ART_PCIE_MASTER] = {0x6b030, 0x52020, 2, ART_GCC, 0, SILENT | CORE | PERIPHERY},
    [ART_PCIE_SLAVE] = {0x6b020, 0x52020, 1, ART_GCC, 0, VOTED | GATED | CORE | PERIPHERY},
    [ART_PCIE_SLAVE_Q2A] = {0x6b01c, 0x52020, 0, ART_GCC, 0, VOTED | GATED},
    [ART_PCIE_PHY_AUX] = {0x6b054, 0x52020, 5, ART_GCC, ROOT_PCIE_PHY_AUX, VOTED | GATED | CORE | PERIPHERY},
    [ART_PCIE_RCHNG] = {0x6b084, 0x52020, 8, ART_GCC, ROOT_PCIE_RCHNG, VOTED | GATED},
    [ART_PCIE_PIPE] = {0x6b074, 0x52020, 7, ART_GCC, 0, SILENT | CORE | PERIPHERY},
    [ART_PCIE_PIPE_DIV2] = {0x6b064, 0x52020, 6, ART_GCC, 0, SILENT | CORE | PERIPHERY},
    [ART_PCIE_REF] = {0x4c, 0x4c, 0, ART_TCSR, 0, SILENT},
    [ART_GPU_MEMNOC] = {0x71010, 0x71010, 0, ART_GCC, 0, VOTED | GATED},
    [ART_GPU_AHB] = {0x90bc, 0x90bc, 0, ART_GPUCC, ROOT_HUB, SILENT},
    [ART_GPU_GMU] = {0x90d4, 0x90d4, 0, ART_GPUCC, ROOT_GMU, VOTED | GATED | STAYS},
    [ART_GPU_HUB] = {0x90e8, 0x90e8, 0, ART_GPUCC, ROOT_HUB, VOTED | GATED | STAYS},
    [ART_GPU_MXG_AHB] = {0x9744, 0x9744, 0, ART_GPUCC, ROOT_HUB, VOTED},
    [ART_GPU_SMMU] = {0x7000, 0x7000, 0, ART_GPUCC, 0, VOTED},
    [ART_VIDEO_AXI0] = {0x32018, 0x32018, 0, ART_GCC, 0, SILENT},
    [ART_VIDEO_AXI0C] = {0x32020, 0x32020, 0, ART_GCC, 0, SILENT},
    [ART_VIDEO_CX_AXI0] = {0x81e8, 0x81e8, 0, ART_VIDEOCC, 0, VOTED | GATED},
    [ART_VIDEO_CTL] = {0x814c, 0x814c, 0, ART_VIDEOCC, ROOT_VIDEO_CTL, VOTED | GATED},
    [ART_VIDEO_CTL_FREERUN] = {0x815c, 0x815c, 0, ART_VIDEOCC, ROOT_VIDEO_CTL, CHECKED},
    [ART_VIDEO_CTL_CPU_FREERUN] = {0x8160, 0x8160, 0, ART_VIDEOCC, ROOT_VIDEO_CTL, CHECKED},
    [ART_VIDEO_CTL_DEBUG] = {0x8148, 0x8148, 0, ART_VIDEOCC, ROOT_VIDEO_CTL, CHECKED},
    [ART_VIDEO_CORE] = {0x80cc, 0x80cc, 0, ART_VIDEOCC, ROOT_VIDEO_CORE, VOTED | GATED | STAYS},
    [ART_VIDEO_BITSTREAM] = {0x80b8, 0x80b8, 0, ART_VIDEOCC, ROOT_VIDEO_BITSTREAM, VOTED | GATED},
    [ART_VIDEO_VPP_GATING] = {0x80c8, 0x80c8, 0, ART_VIDEOCC, ROOT_VIDEO_CORE, VOTED | GATED},
    [ART_VIDEO_VPP0] = {0x811c, 0x811c, 0, ART_VIDEOCC, ROOT_VIDEO_CORE, VOTED | GATED | STAYS},
    [ART_VIDEO_VPP1] = {0x80f4, 0x80f4, 0, ART_VIDEOCC, ROOT_VIDEO_CORE, VOTED | GATED | STAYS},
    [ART_VIDEO_APV] = {0x8090, 0x8090, 0, ART_VIDEOCC, ROOT_VIDEO_APV, VOTED | GATED},
    [ART_CAMERA_MCLK1] = {0x4034, 0x4034, 0, ART_MCLKCC, ROOT_MCLK1, CHECKED},
    [ART_CAMERA_MCLK2] = {0x4050, 0x4050, 0, ART_MCLKCC, ROOT_MCLK2, CHECKED},
    [ART_CAMERA_MCLK3] = {0x406c, 0x406c, 0, ART_MCLKCC, ROOT_MCLK3, CHECKED},
    [ART_CAMERA_MCLK4] = {0x4088, 0x4088, 0, ART_MCLKCC, ROOT_MCLK4, CHECKED},
    [ART_CAMERA_HF_AXI] = {0x26014, 0x26014, 0, ART_GCC, 0, SILENT},
    [ART_CAMERA_SF_AXI] = {0x2601c, 0x2601c, 0, ART_GCC, 0, SILENT},
    [ART_CAM_TOP_AHB] = {0x21378, 0x21378, 0, ART_CAMCC, ROOT_CAM_SLOW_AHB, CHECKED},
    [ART_CAM_TOP_FAST_AHB] = {0x21368, 0x21368, 0, ART_CAMCC, ROOT_CAM_FAST_AHB, CHECKED},
    [ART_CAMNOC_NRT_AXI] = {0x212f8, 0x212f8, 0, ART_CAMCC, ROOT_CAM_NOC, CHECKED},
    [ART_CAMNOC_RT_AXI] = {0x212e4, 0x212e4, 0, ART_CAMCC, ROOT_CAM_NOC, CHECKED},
    [ART_CAM_CORE_AHB] = {0x21344, 0x21344, 0, ART_CAMCC, ROOT_CAM_SLOW_AHB, SILENT},
    [ART_CAM_TITAN_MNOC_HF] = {0x213a4, 0x213a4, 0, ART_CAMCC, 0, CHECKED},
    [ART_CAM_TITAN_MNOC_SF] = {0x213b4, 0x213b4, 0, ART_CAMCC, 0, CHECKED},
    [ART_CAM_QDSS_DEBUG_XO] = {0x2132c, 0x2132c, 0, ART_CAMCC, ROOT_CAM_XO, CHECKED},
    [ART_CAM_CSID_CSIPHY_RX] = {0x20020, 0x20020, 0, ART_CAMCC, ROOT_CAM_CPHY_RX, CHECKED},
    [ART_CAM_IFE_LITE_AHB] = {0x2119c, 0x2119c, 0, ART_CAMCC, ROOT_CAM_SLOW_AHB, CHECKED},
    [ART_CAM_IFE_LITE] = {0x2115c, 0x2115c, 0, ART_CAMCC, ROOT_CAM_IFE_LITE, CHECKED},
    [ART_CAM_IFE_LITE_CPHY_RX] = {0x21198, 0x21198, 0, ART_CAMCC, ROOT_CAM_CPHY_RX, CHECKED},
    [ART_CAM_IFE_LITE_CSID] = {0x21188, 0x21188, 0, ART_CAMCC, ROOT_CAM_LITE_CSID, CHECKED},
    [ART_CAMNOC_RT_IFE_LITE] = {0x2116c, 0x2116c, 0, ART_CAMCC, ROOT_CAM_IFE_LITE, CHECKED},
    [ART_CAM_CSIPHY0] = {0x2001c, 0x2001c, 0, ART_CAMCC, ROOT_CAM_CPHY_RX, CHECKED},
    [ART_CAM_CSI0PHYTIMER] = {0x20018, 0x20018, 0, ART_CAMCC, ROOT_CAM_PHY0_TIMER, CHECKED},
    [ART_CAM_CSIPHY1] = {0x20040, 0x20040, 0, ART_CAMCC, ROOT_CAM_CPHY_RX, CHECKED},
    [ART_CAM_CSI1PHYTIMER] = {0x2003c, 0x2003c, 0, ART_CAMCC, ROOT_CAM_PHY1_TIMER, CHECKED},
    [ART_CAM_CSIPHY2] = {0x20060, 0x20060, 0, ART_CAMCC, ROOT_CAM_CPHY_RX, CHECKED},
    [ART_CAM_CSI2PHYTIMER] = {0x2005c, 0x2005c, 0, ART_CAMCC, ROOT_CAM_PHY2_TIMER, CHECKED},
    [ART_CAM_CSIPHY3] = {0x20080, 0x20080, 0, ART_CAMCC, ROOT_CAM_CPHY_RX, CHECKED},
    [ART_CAM_CSI3PHYTIMER] = {0x2007c, 0x2007c, 0, ART_CAMCC, ROOT_CAM_PHY3_TIMER, CHECKED},
    [ART_CAM_CSIPHY4] = {0x200a0, 0x200a0, 0, ART_CAMCC, ROOT_CAM_CPHY_RX, CHECKED},
    [ART_CAM_CSI4PHYTIMER] = {0x2009c, 0x2009c, 0, ART_CAMCC, ROOT_CAM_PHY4_TIMER, CHECKED},
    [ART_CAM_CSIPHY5] = {0x200c0, 0x200c0, 0, ART_CAMCC, ROOT_CAM_CPHY_RX, CHECKED},
    [ART_CAM_CSI5PHYTIMER] = {0x200bc, 0x200bc, 0, ART_CAMCC, ROOT_CAM_PHY5_TIMER, CHECKED},
};

// Command registers. The configuration follows.
static const struct { uint32_t command; uint8_t block; } roots[ROOTS] = {
    [ROOT_UFS_AXI] = {0x77034, ART_GCC},
    [ROOT_UFS_UNIPRO] = {0x770a4, ART_GCC},
    [ROOT_UFS_ICE] = {0x7708c, ART_GCC},
    [ROOT_UFS_PHY_AUX] = {0x770c0, ART_GCC},
    [ROOT_USB_MASTER] = {0x39034, ART_GCC},
    [ROOT_USB_UTMI] = {0x3904c, ART_GCC},
    [ROOT_USB_PHY_AUX] = {0x39078, ART_GCC},
    [ROOT_PCIE_AUX] = {0x6b0ac, ART_GCC},
    [ROOT_PCIE_PHY_AUX] = {0x6b0c4, ART_GCC},
    [ROOT_PCIE_RCHNG] = {0x6b08c, ART_GCC},
    [ROOT_GMU] = {0x9318, ART_GPUCC},
    [ROOT_HUB] = {0x93f0, ART_GPUCC},
    [ROOT_VIDEO_CTL] = {0x8048, ART_VIDEOCC},
    [ROOT_VIDEO_CORE] = {0x8030, ART_VIDEOCC},
    [ROOT_VIDEO_BITSTREAM] = {0x8018, ART_VIDEOCC},
    [ROOT_VIDEO_APV] = {0x8000, ART_VIDEOCC},
    [ROOT_MCLK1] = {0x401c, ART_MCLKCC},
    [ROOT_MCLK2] = {0x4038, ART_MCLKCC},
    [ROOT_MCLK3] = {0x4054, ART_MCLKCC},
    [ROOT_MCLK4] = {0x4070, ART_MCLKCC},
    [ROOT_CAM_SLOW_AHB] = {0x20104, ART_CAMCC},
    [ROOT_CAM_FAST_AHB] = {0x200dc, ART_CAMCC},
    [ROOT_CAM_NOC] = {0x212cc, ART_CAMCC},
    [ROOT_CAM_CPHY_RX] = {0x21064, ART_CAMCC},
    [ROOT_CAM_IFE_LITE] = {0x21144, ART_CAMCC},
    [ROOT_CAM_LITE_CSID] = {0x21170, ART_CAMCC},
    [ROOT_CAM_XO] = {0x21348, ART_CAMCC},
    [ROOT_CAM_PHY0_TIMER] = {0x20000, ART_CAMCC},
    [ROOT_CAM_PHY1_TIMER] = {0x20024, ART_CAMCC},
    [ROOT_CAM_PHY2_TIMER] = {0x20044, ART_CAMCC},
    [ROOT_CAM_PHY3_TIMER] = {0x20064, ART_CAMCC},
    [ROOT_CAM_PHY4_TIMER] = {0x20084, ART_CAMCC},
    [ROOT_CAM_PHY5_TIMER] = {0x200a4, ART_CAMCC},
};

// The divider field holds twice the ratio minus one. The level covers the root
// clock and its PLL. The first entry is the crystal, where a camera root rests.
static const struct {
    uint32_t hz;
    uint8_t root, source, select, divider;
    uint16_t level;
} rates[] = {
    {0, 0, 0, 0, 1, 0},
    {25000000, ROOT_UFS_AXI, SOURCE_GPLL0, 6, 23, 56},
    {100000000, ROOT_UFS_AXI, SOURCE_GPLL0, 6, 5, 56},
    {225000000, ROOT_UFS_AXI, SOURCE_GPLL5, 3, 7, 128},
    {450000000, ROOT_UFS_AXI, SOURCE_GPLL5, 3, 3, 256},
    {75000000, ROOT_UFS_UNIPRO, SOURCE_GPLL0, 6, 7, 56},
    {100000000, ROOT_UFS_UNIPRO, SOURCE_GPLL0, 6, 5, 64},
    {201500000, ROOT_UFS_UNIPRO, SOURCE_GPLL4, 5, 7, 128},
    {403000000, ROOT_UFS_UNIPRO, SOURCE_GPLL4, 5, 3, 256},
    {100000000, ROOT_UFS_ICE, SOURCE_GPLL0, 6, 5, 56},
    {225000000, ROOT_UFS_ICE, SOURCE_GPLL5, 3, 7, 128},
    {450000000, ROOT_UFS_ICE, SOURCE_GPLL5, 3, 3, 256},
    {9600000, ROOT_UFS_PHY_AUX, SOURCE_CRYSTAL, 0, 3, 56},
    {19200000, ROOT_UFS_PHY_AUX, SOURCE_CRYSTAL, 0, 1, 56},
    {66666667, ROOT_USB_MASTER, SOURCE_GPLL0, 6, 8, 56},
    {133333333, ROOT_USB_MASTER, SOURCE_GPLL0, 1, 8, 128},
    {200000000, ROOT_USB_MASTER, SOURCE_GPLL0, 1, 5, 256},
    {240000000, ROOT_USB_MASTER, SOURCE_GPLL0, 1, 4, 384},
    {19200000, ROOT_USB_UTMI, SOURCE_CRYSTAL, 0, 1, 56},
    {19200000, ROOT_USB_PHY_AUX, SOURCE_CRYSTAL, 0, 1, 56},
    {19200000, ROOT_PCIE_AUX, SOURCE_CRYSTAL, 0, 1, 56},
    {19200000, ROOT_PCIE_PHY_AUX, SOURCE_CRYSTAL, 0, 1, 56},
    {19200000, ROOT_PCIE_RCHNG, SOURCE_CRYSTAL, 0, 1, 56},
    {100000000, ROOT_PCIE_RCHNG, SOURCE_GPLL0, 6, 5, 56},
    {556000000, ROOT_GMU, SOURCE_GPU_PLL, 1, 1, 52},
    {788000000, ROOT_GMU, SOURCE_GPU_PLL, 1, 1, 128},
    {825000000, ROOT_GMU, SOURCE_GPU_PLL, 1, 1, 192},
    {880000000, ROOT_GMU, SOURCE_GPU_PLL, 1, 1, 384},
    {917000000, ROOT_GMU, SOURCE_GPU_PLL, 1, 1, 416},
    {150000000, ROOT_HUB, SOURCE_GPLL0_GPU_DIV, 6, 3, 50},
    {200000000, ROOT_HUB, SOURCE_GPLL0_GPU, 5, 5, 64},
    {300000000, ROOT_HUB, SOURCE_GPLL0_GPU, 5, 3, 128},
    {400000000, ROOT_HUB, SOURCE_GPLL0_GPU, 5, 2, 192},
    {360000000, ROOT_VIDEO_CTL, SOURCE_VIDEO_PLL0, 1, 1, 56},
    {430000000, ROOT_VIDEO_CTL, SOURCE_VIDEO_PLL0, 1, 1, 64},
    {557000000, ROOT_VIDEO_CTL, SOURCE_VIDEO_PLL0, 1, 1, 128},
    {634000000, ROOT_VIDEO_CTL, SOURCE_VIDEO_PLL0, 1, 1, 192},
    {782000000, ROOT_VIDEO_CTL, SOURCE_VIDEO_PLL0, 1, 1, 256},
    {928000000, ROOT_VIDEO_CTL, SOURCE_VIDEO_PLL0, 1, 1, 384},
    {1060000000, ROOT_VIDEO_CTL, SOURCE_VIDEO_PLL0, 1, 1, 416},
    {1170000000, ROOT_VIDEO_CTL, SOURCE_VIDEO_PLL0, 1, 1, 448},
    {150000000, ROOT_VIDEO_CORE, SOURCE_VIDEO_PLL1, 1, 3, 52},
    {240000000, ROOT_VIDEO_CORE, SOURCE_VIDEO_PLL1, 1, 3, 56},
    {285000000, ROOT_VIDEO_CORE, SOURCE_VIDEO_PLL1, 1, 3, 60},
    {311000000, ROOT_VIDEO_CORE, SOURCE_VIDEO_PLL1, 1, 3, 64},
    {420000000, ROOT_VIDEO_CORE, SOURCE_VIDEO_PLL1, 1, 3, 128},
    {444000000, ROOT_VIDEO_CORE, SOURCE_VIDEO_PLL1, 1, 3, 192},
    {533000000, ROOT_VIDEO_CORE, SOURCE_VIDEO_PLL1, 1, 3, 256},
    {630000000, ROOT_VIDEO_CORE, SOURCE_VIDEO_PLL1, 1, 3, 384},
    {714000000, ROOT_VIDEO_CORE, SOURCE_VIDEO_PLL1, 1, 3, 416},
    {826000000, ROOT_VIDEO_CORE, SOURCE_VIDEO_PLL1, 1, 3, 448},
    {150000000, ROOT_VIDEO_BITSTREAM, SOURCE_VIDEO_PLL2, 1, 3, 52},
    {240000000, ROOT_VIDEO_BITSTREAM, SOURCE_VIDEO_PLL2, 1, 3, 56},
    {311000000, ROOT_VIDEO_BITSTREAM, SOURCE_VIDEO_PLL2, 1, 3, 64},
    {420000000, ROOT_VIDEO_BITSTREAM, SOURCE_VIDEO_PLL2, 1, 3, 128},
    {444000000, ROOT_VIDEO_BITSTREAM, SOURCE_VIDEO_PLL2, 1, 3, 192},
    {533000000, ROOT_VIDEO_BITSTREAM, SOURCE_VIDEO_PLL2, 1, 3, 256},
    {630000000, ROOT_VIDEO_BITSTREAM, SOURCE_VIDEO_PLL2, 1, 3, 384},
    {667000000, ROOT_VIDEO_BITSTREAM, SOURCE_VIDEO_PLL2, 1, 3, 416},
    {710000000, ROOT_VIDEO_BITSTREAM, SOURCE_VIDEO_PLL2, 1, 3, 448},
    {150000000, ROOT_VIDEO_APV, SOURCE_VIDEO_PLL3, 1, 3, 52},
    {240000000, ROOT_VIDEO_APV, SOURCE_VIDEO_PLL3, 1, 3, 56},
    {338000000, ROOT_VIDEO_APV, SOURCE_VIDEO_PLL3, 1, 3, 64},
    {420000000, ROOT_VIDEO_APV, SOURCE_VIDEO_PLL3, 1, 3, 128},
    {444000000, ROOT_VIDEO_APV, SOURCE_VIDEO_PLL3, 1, 3, 192},
    {533000000, ROOT_VIDEO_APV, SOURCE_VIDEO_PLL3, 1, 3, 256},
    {630000000, ROOT_VIDEO_APV, SOURCE_VIDEO_PLL3, 1, 3, 384},
    {710000000, ROOT_VIDEO_APV, SOURCE_VIDEO_PLL3, 1, 3, 416},
    {19200000, ROOT_MCLK1, SOURCE_CRYSTAL, 0, 1, 56},
    {19200000, ROOT_MCLK2, SOURCE_CRYSTAL, 0, 1, 56},
    {19200000, ROOT_MCLK3, SOURCE_CRYSTAL, 0, 1, 56},
    {19200000, ROOT_MCLK4, SOURCE_CRYSTAL, 0, 1, 56},
    {80000000, ROOT_CAM_SLOW_AHB, SOURCE_CAM_PLL, 2, 14, 64},
    {300000000, ROOT_CAM_FAST_AHB, SOURCE_CAM_PLL, 2, 3, 64},
    {400000000, ROOT_CAM_NOC, SOURCE_CAM_PLL, 1, 5, 64},
    {480000000, ROOT_CAM_CPHY_RX, SOURCE_CAM_PLL, 1, 4, 64},
    {400000000, ROOT_CAM_IFE_LITE, SOURCE_CAM_PLL, 1, 5, 56},
    {480000000, ROOT_CAM_LITE_CSID, SOURCE_CAM_PLL, 1, 4, 64},
    {19200000, ROOT_CAM_XO, SOURCE_CRYSTAL, 0, 1, 52},
    {400000000, ROOT_CAM_PHY0_TIMER, SOURCE_CAM_PLL, 3, 1, 52},
    {400000000, ROOT_CAM_PHY1_TIMER, SOURCE_CAM_PLL, 3, 1, 52},
    {400000000, ROOT_CAM_PHY2_TIMER, SOURCE_CAM_PLL, 3, 1, 52},
    {400000000, ROOT_CAM_PHY3_TIMER, SOURCE_CAM_PLL, 3, 1, 52},
    {400000000, ROOT_CAM_PHY4_TIMER, SOURCE_CAM_PLL, 3, 1, 52},
    {400000000, ROOT_CAM_PHY5_TIMER, SOURCE_CAM_PLL, 3, 1, 52},
};
enum { RATES = sizeof(rates) / sizeof(*rates) };
_Static_assert(RATES <= MOVING, "a rate does not fit its record");

// PLLs that run while the application processor votes for them. The second
// register holds votes for the outputs to the GPU.
static const uint32_t votes[2] = {0x52028, 0x52000};
static const struct { uint32_t mode, wanted[2]; } sources[SOURCE_GPU_PLL] = {
    [SOURCE_GPLL0] = {0x0, {1 << 0, 0}},
    [SOURCE_GPLL0_GPU] = {0x0, {1 << 0, 1 << 15}},
    [SOURCE_GPLL0_GPU_DIV] = {0x0, {1 << 0, 1 << 16}},
    [SOURCE_GPLL4] = {0x4000, {1 << 4, 0}},
    [SOURCE_GPLL5] = {0x5000, {1 << 5, 0}}};

// A PLL belongs to one root clock and follows its rate, or has a rate of its own
// and serves many. Leaving reset calibrates them at 1306 MHz, which needs its own
// level.
static const struct { uint32_t base, user, tuning, hz; uint8_t block, level; } plls[] = {
    {0x0, 0, 0x0a806160, 0, ART_GPUCC, 192},
    {0x0, 0x400, 0x0a806160, 0, ART_VIDEOCC, 52},
    {0x1000, 0, 0x0a806160, 0, ART_VIDEOCC, 52},
    {0x2000, 0, 0x0a806160, 0, ART_VIDEOCC, 52},
    {0x3000, 0, 0x0a806160, 0, ART_VIDEOCC, 52},
    // The vendor driver writes this tuning and skips its second table. Linux has the same for this PLL on Hawi.
    {0x0, 0x8400, 0x0a8060e0, 1200000000, ART_CAMCC, 52}};

// Domains that other processors vote for cannot be seen turning off. A domain
// without a status register reports in the next register.
static const struct {
    uint32_t control, status;
    uint8_t block, settle;
    bool shared;
} domains[ART_DOMAINS] = {
    [ART_UFS_DOMAIN] = {0x77004, 0, ART_GCC, 15, false},
    [ART_UFS_PHY_DOMAIN] = {0x9e000, 0, ART_GCC, 2, false},
    [ART_USB_DOMAIN] = {0x39004, 0, ART_GCC, 15, false},
    [ART_USB_PHY_DOMAIN] = {0x50018, 0, ART_GCC, 2, false},
    [ART_PCIE_DOMAIN] = {0x6b004, 0, ART_GCC, 15, true},
    [ART_PCIE_PHY_DOMAIN] = {0x6c000, 0, ART_GCC, 2, true},
    [ART_GPU_CX_DOMAIN] = {0x9080, 0x9094, ART_GPUCC, 15, true},
    [ART_GPU_MXG_DOMAIN] = {0x961c, 0, ART_GPUCC, 15, false},
    [ART_VIDEO_CTL_DOMAIN] = {0x8130, 0, ART_VIDEOCC, 6, false},
    [ART_VIDEO_CORE_DOMAIN] = {0x80a4, 0, ART_VIDEOCC, 6, false},
    [ART_VIDEO_VPP0_DOMAIN] = {0x8108, 0, ART_VIDEOCC, 15, false},
    [ART_VIDEO_VPP1_DOMAIN] = {0x80e0, 0, ART_VIDEOCC, 15, false},
    [ART_VIDEO_APV_DOMAIN] = {0x807c, 0, ART_VIDEOCC, 15, false},
    [ART_VIDEO_MM_DOMAIN] = {0x81b4, 0, ART_VIDEOCC, 2, false},
    [ART_VIDEO_CX_DOMAIN] = {0x81cc, 0, ART_VIDEOCC, 15, false},
    [ART_CAM_TITAN_TOP_CX_DOMAIN] = {0x21388, 0, ART_CAMCC, 15, false},
    [ART_CAM_TITAN_TOP_DOMAIN] = {0x21330, 0, ART_CAMCC, 15, false}};

static const struct { uint32_t control; uint8_t block, bit; } resets[ART_RESETS] = {
    [ART_UFS_RESET] = {0x77000, ART_GCC, 0},
    [ART_USB_RESET] = {0x39000, ART_GCC, 0},
    [ART_USB2_PHY_RESET] = {0x12000, ART_GCC, 0},
    [ART_USB3_PHY_RESET] = {0x50000, ART_GCC, 0},
    [ART_USB3_COMMON_RESET] = {0x50008, ART_GCC, 0},
    [ART_PCIE_RESET] = {0x6b000, ART_GCC, 0},
    [ART_PCIE_PHY_RESET] = {0x6c01c, ART_GCC, 0},
    [ART_VIDEO_AXI0C_RESET] = {0x32020, ART_GCC, 2},
    [ART_VIDEO_CTL_FREERUN_RESET] = {0x8160, ART_VIDEOCC, 2}};

static const struct { uint32_t select; uint8_t clock; } phys[] = {
    {0x77058, ART_UFS_TX0}, {0x77068, ART_UFS_RX0}, {0x770ec, ART_UFS_RX1},
    {0x39074, ART_USB_PIPE}, {0x6b0a8, ART_PCIE_PIPE}};

// Branches that stay on while a controller is in use, in the order of need
static const struct { uint32_t branch; uint8_t user, block; } standing[] = {
    {0x71004, ART_GPUCC, ART_GCC}, {0x7101c, ART_GPUCC, ART_GCC},
    {0x93a4, ART_GPUCC, ART_GPUCC}, {0x9704, ART_GPUCC, ART_GPUCC},
    {0x90e4, ART_GPUCC, ART_GPUCC}, {0x9008, ART_GPUCC, ART_GPUCC},
    {0x8060, ART_GPUCC, ART_GPUCC}, {0x93e8, ART_GPUCC, ART_GPUCC},
    {0x9004, ART_GPUCC, ART_GPUCC}, {0x90cc, ART_GPUCC, ART_GPUCC},
    {0x32004, ART_VIDEOCC, ART_GCC}, {0x32028, ART_VIDEOCC, ART_GCC},
    {0x8168, ART_VIDEOCC, ART_VIDEOCC}, {0x81e4, ART_VIDEOCC, ART_VIDEOCC},
    {0x81e0, ART_VIDEOCC, ART_VIDEOCC}, {0x81a0, ART_VIDEOCC, ART_VIDEOCC},
    {0x81ac, ART_VIDEOCC, ART_VIDEOCC}, {0x819c, ART_VIDEOCC, ART_VIDEOCC},
    {0x8198, ART_VIDEOCC, ART_VIDEOCC},
    {0xa0004, ART_MCLKCC, ART_GCC}, {0x40e0, ART_MCLKCC, ART_MCLKCC},
    {0x26004, ART_CAMCC, ART_GCC}, {0x26028, ART_CAMCC, ART_GCC}, {0x26024, ART_CAMCC, ART_GCC},
    {0x21308, ART_CAMCC, ART_CAMCC}, {0x2139c, ART_CAMCC, ART_CAMCC},
    {0x213e0, ART_CAMCC, ART_CAMCC}, {0x213d8, ART_CAMCC, ART_CAMCC},
    {0x21360, ART_CAMCC, ART_CAMCC}, {0x213d0, ART_CAMCC, ART_CAMCC},
    {0x21364, ART_CAMCC, ART_CAMCC}, {0x213a0, ART_CAMCC, ART_CAMCC},
    {0x212f4, ART_CAMCC, ART_CAMCC}};

static void rest(const struct ArtIo *io, unsigned microseconds)
{
    while (microseconds--) io->pause(io->context);
}

// Registers also report status, so only the written bits are compared.
static bool change(const struct ArtIo *io, uint32_t offset, uint32_t mask, uint32_t value)
{
    const uint32_t before = art_get(io, offset);
    if (before == UINT32_MAX) return false;
    art_put(io, offset, (before & ~mask) | value);
    return art_reaches(io, offset, mask, value);
}

static bool started(const struct ArtClocks *c, unsigned block)
{
    return c && c->ready >> block & 1;
}

bool art_clocks_open(struct ArtClocks *c, const struct ArtIo io[ART_BLOCKS])
{
    _Static_assert(sizeof(c->rates) >= ROOTS && sizeof(c->tried) >= ROOTS, "a root clock has no state");
    _Static_assert(SOURCE_GPU_PLL < 8, "a source does not fit its record");
    if (!c || !io || c->io[ART_GCC].read32 || !art_io_bind(&c->io[ART_GCC], &io[ART_GCC])) return false;
    for (unsigned b = ART_GCC + 1; b < ART_BLOCKS; ++b) art_io_bind(&c->io[b], &io[b]);
    return true;
}

bool art_clocks_start(struct ArtClocks *c, unsigned block)
{
    if (!c || block >= ART_BLOCKS || !c->io[block].read32) return false;
    for (unsigned i = 0; i < sizeof(standing) / sizeof(*standing); ++i)
        if (standing[i].user == block && !change(&c->io[standing[i].block], standing[i].branch, ENABLE, ENABLE))
            return false;
    c->ready |= (uint8_t)(1 << block);
    return true;
}

// The firmware may have left a domain or branch on. A failed start turns that off too.
static bool collapse(struct ArtClocks *c, unsigned domain)
{
    const struct ArtIo *io = &c->io[domains[domain].block];
    const uint32_t control = domains[domain].control;
    c->domains[domain] = HALF;
    // A domain below this one goes first, unless it has a user.
    if (domain == ART_CAM_TITAN_TOP_CX_DOMAIN &&
        (!c->domains[ART_CAM_TITAN_TOP_DOMAIN] || c->domains[ART_CAM_TITAN_TOP_DOMAIN] == HALF) &&
        !collapse(c, ART_CAM_TITAN_TOP_DOMAIN)) return false;
    // The request has no effect while hardware controls the domain.
    if (!change(io, control, COLLAPSE | HARDWARE | OVERRIDE, COLLAPSE)) return false;
    if (domains[domain].shared) rest(io, 500);
    else if (!art_reaches(io, control + DOMAIN_STATUS, DOWN, DOWN)) return false;
    c->domains[domain] = 0;
    return true;
}

bool art_domain_on(struct ArtClocks *c, unsigned domain)
{
    if (domain >= ART_DOMAINS || !started(c, domains[domain].block) || c->domains[domain] >= LIMIT) return false;
    if (c->domains[domain]) return ++c->domains[domain];
    const struct ArtIo *io = &c->io[domains[domain].block];
    const uint32_t control = domains[domain].control, status = domains[domain].status;
    const uint32_t up = status ? POWERED : (uint32_t)UP;
    // Two cycles for each half of the supply, then until the clocks stop
    const uint32_t waits = 2u << 20 | 2u << 16 | (uint32_t)domains[domain].settle << 12;
    bool ok = change(io, control, WAITS | HARDWARE | OVERRIDE, waits) && change(io, control, COLLAPSE, 0);
    // The status may still be the old one at first.
    rest(io, 1);
    if (ok && art_reaches(io, status ? status : control + DOMAIN_STATUS, up, up)) {
        // The memories must not see a clock right after their supply.
        rest(io, 1);
        ok = change(io, control, RETAIN, RETAIN);
    } else {
        ok = false;
    }
    if (ok) c->domains[domain] = 1;
    else collapse(c, domain);
    return ok;
}

bool art_domain_off(struct ArtClocks *c, unsigned domain)
{
    if (domain >= ART_DOMAINS || !started(c, domains[domain].block) || !c->domains[domain]) return false;
    if (c->domains[domain] > 1 && c->domains[domain] != HALF) return c->domains[domain]--;
    return collapse(c, domain);
}

// The vendor driver also leaves turning it on to the GMU and only ever turns it off.
bool art_gx_off(struct ArtClocks *c)
{
    if (!started(c, ART_GXCLK) || !c->domains[ART_GPU_CX_DOMAIN] || c->domains[ART_GPU_CX_DOMAIN] == HALF)
        return false;
    const struct ArtIo *io = &c->io[ART_GXCLK];
    return change(io, 0, COLLAPSE | HARDWARE | OVERRIDE, COLLAPSE) && art_reaches(io, DOMAIN_STATUS, DOWN, DOWN);
}

bool art_domain_idle(const struct ArtClocks *c, unsigned domain)
{
    return c && domain < ART_DOMAINS && !c->domains[domain];
}

// The rate of a root, whether or not its switch is confirmed.
static unsigned recorded(const struct ArtClocks *c, unsigned root)
{
    return c->rates[root] & ~(unsigned)MOVING;
}

// The votes for the PLLs of all current rates and one more. A root whose switch was
// not confirmed may use any source that was tried since.
static uint32_t votes_for(const struct ArtClocks *c, unsigned more, unsigned v)
{
    uint32_t wanted = 0;
    for (unsigned r = 0; r < ROOTS; ++r) {
        const unsigned source = rates[r ? recorded(c, r) : more].source;
        if (source < SOURCE_GPU_PLL) wanted |= sources[source].wanted[v];
        for (unsigned tried = 0; tried < SOURCE_GPU_PLL; ++tried)
            if (c->tried[r] >> tried & 1) wanted |= sources[tried].wanted[v];
    }
    return wanted;
}

// Cast these votes and drop own ones that no longer serve any rate.
static bool vote(struct ArtClocks *c, unsigned more)
{
    bool ok = true;
    for (unsigned v = 0; v < 2; ++v) {
        const uint32_t wanted = votes_for(c, more, v);
        if (!(wanted | c->added[v])) continue;
        const struct ArtIo *io = &c->io[ART_GCC];
        const uint32_t before = art_get(io, votes[v]), stale = c->added[v] & ~wanted;
        if (before == UINT32_MAX) return false;
        c->added[v] |= wanted & ~before;
        if (art_set(io, votes[v], (before | wanted) & ~stale)) c->added[v] &= ~stale;
        else ok = false;
    }
    return ok;
}

static bool pll_stop(struct ArtClocks *c, unsigned pll)
{
    const struct ArtIo *io = &c->io[plls[pll].block];
    return change(io, plls[pll].base + MODE, OUTPUT, 0) && art_set(io, plls[pll].base + OPERATION, 0);
}

// The records of the other roots tell whether one of them needs a PLL. Only a
// confirmed one tells that the PLL has its rate.
static bool pll_used(const struct ArtClocks *c, unsigned pll, unsigned root, bool confirmed)
{
    for (unsigned r = 1; r < ROOTS; ++r)
        if (r != root && rates[recorded(c, r)].source == SOURCE_GPU_PLL + pll && !(confirmed && c->rates[r] & MOVING))
            return true;
    return false;
}

static bool pll_run(struct ArtClocks *c, unsigned root, unsigned rate, unsigned level)
{
    const unsigned pll = rates[rate].source - SOURCE_GPU_PLL;
    const struct ArtIo *io = &c->io[plls[pll].block];
    const uint32_t shared = plls[pll].hz, hz = shared ? shared : rates[rate].hz * ((rates[rate].divider + 1u) / 2);
    const uint32_t base = plls[pll].base, factor = hz / CRYSTAL;
    const uint32_t alpha = (uint32_t)(((uint64_t)(hz % CRYSTAL) << 16) / CRYSTAL);
    const uint32_t mode = art_get(io, base + MODE), operation = art_get(io, base + OPERATION);
    const uint32_t user = art_get(io, base + USER), old = art_get(io, base + FACTOR);
    if (mode == UINT32_MAX || operation == UINT32_MAX || user == UINT32_MAX || old == UINT32_MAX || user & VOTED_ON)
        return false;
    const bool runs = mode & OUTPUT && operation & RUN;
    if (!runs && mode & UNCALIBRATED && level < plls[pll].level) return false;
    c->rates[root] = (uint8_t)(MOVING | rate);
    if (runs && mode & LOCKED && pll_used(c, pll, root, true)) return true;
    const uint32_t outputs = shared ? OUTPUTS | POST_DIVIDERS : OUTPUTS;
    bool ok = (runs && !shared) || change(io, base + USER, outputs, (plls[pll].user | OUTPUTS) & outputs);
    if (ok && !runs && !(old & UINT16_MAX)) {
        // First use since reset
        ok = art_set(io, base + FACTOR, CALIBRATION) && art_set(io, base + USER, plls[pll].user | OUTPUTS) &&
             art_set(io, base + USER + 4, 2) && art_set(io, base + TEST, 0) && art_set(io, base + TEST + 4, 0);
        ok = ok && art_set(io, base + TUNING, 0xa5c400e7) && art_set(io, base + TUNING + 4, plls[pll].tuning) &&
             art_set(io, base + TUNING + 8, 0xf51dea20) && change(io, base + MODE, OUTPUT, 0);
    }
    // A request that an earlier failure left standing would hide the next one.
    if (mode & TAKE) ok = ok && change(io, base + MODE, TAKE, 0) && art_reaches(io, base + MODE, TAKEN, 0);
    ok = ok && change(io, base + FACTOR, UINT16_MAX, factor) && art_set(io, base + ALPHA, alpha);
    // A PLL out of reset takes new factors only on request.
    if (ok && mode & RELEASED) {
        ok = change(io, base + MODE, TAKE, TAKE) && art_reaches(io, base + MODE, TAKEN, TAKEN);
        ok = change(io, base + MODE, TAKE, 0) && ok;
    }
    if (!runs) ok = ok && change(io, base + MODE, RELEASED, RELEASED) && art_set(io, base + OPERATION, RUN);
    ok = ok && art_reaches(io, base + MODE, LOCKED, LOCKED);
    if (ok && runs) rest(io, 100);
    if (!runs) ok = ok && change(io, base + MODE, OUTPUT, OUTPUT);
    if (!ok && !runs) pll_stop(c, pll);
    return ok;
}

// Selections one to three of a root that can use a PLL are its outputs.
static bool on_pll(uint32_t config)
{
    return (config & SELECT) && (config & SELECT) <= 3 << 8;
}

static bool select_rate(struct ArtClocks *c, unsigned root, unsigned rate)
{
    const struct ArtIo *io = &c->io[roots[root].block];
    const uint32_t command = roots[root].command;
    // Only the clock for PCIe rate changes ignores idle requests.
    const uint32_t config = (uint32_t)rates[rate].select << 8 | rates[rate].divider |
                            (root == ROOT_PCIE_RCHNG ? 0 : (uint32_t)AUTOMATIC);
    const uint32_t before = art_get(io, command + CONFIG);
    if (before == UINT32_MAX) return false;
    // The register forgets this before the switch is confirmed.
    if (on_pll(before)) c->tried[root] |= 1 << SOURCE_GPU_PLL;
    if (!change(io, command + CONFIG, DIVIDER | SELECT | FRACTION | AUTOMATIC, config)) return false;
    // The bit reads as one from the request until the switch. An earlier request may still
    // wait and end with the old selection, so only one made while the bit was zero counts.
    // One made while the registers did not answer may be lost. Both are made again.
    bool asked = false;
    for (uint32_t i = 0; i <= io->polls; ++i) {
        const uint32_t state = art_get(io, command);
        const bool answers = state != UINT32_MAX, waits = state & UPDATE;
        if (answers && asked && !waits) {
            c->tried[root] &= (uint8_t)~(1 << SOURCE_GPU_PLL);
            return true;
        }
        if (answers && !asked) art_put(io, command, state | UPDATE);
        asked = answers && (asked || !waits);
        io->pause(io->context);
    }
    return false;
}

// A branch of the root that the firmware left on needs a source that runs. This owner
// has none on, and those that stay on follow their domain.
static bool inherited(const struct ArtClocks *c, unsigned root)
{
    for (unsigned i = 0; i < ART_CLOCKS; ++i)
        if (clocks[i].root == root && !(clocks[i].flags & STAYS) && started(c, clocks[i].block) &&
            art_get(&c->io[clocks[i].block], clocks[i].vote) >> clocks[i].bit & 1) return true;
    return false;
}

// A root cannot leave a source that stopped, so other roots that the firmware left on a
// PLL return to the crystal before it stops. Each PLL for video feeds one root.
static bool pll_leave(struct ArtClocks *c, unsigned pll, unsigned root)
{
    const struct ArtIo *io = &c->io[plls[pll].block];
    if (plls[pll].block == ART_VIDEOCC) return true;
    for (unsigned r = 1; r < ROOTS; ++r) {
        if (r == root || roots[r].block != plls[pll].block) continue;
        const uint32_t config = art_get(io, roots[r].command + CONFIG);
        if (config == UINT32_MAX) return false;
        if ((on_pll(config) || c->tried[r] >> SOURCE_GPU_PLL) && !select_rate(c, r, 0)) return false;
    }
    return true;
}

// Take a rate back and stop its source with the last user. The roots of a shared
// PLL return to the crystal first because a root cannot leave a source that stopped.
// So does one that may be between two sources or that feeds a clock of the firmware.
static bool rate_drop(struct ArtClocks *c, unsigned root)
{
    const unsigned rate = recorded(c, root), source = rates[rate].source;
    const bool feeds = inherited(c, root);
    bool ok;
    c->rates[root] = 0;
    if (source >= SOURCE_GPU_PLL) {
        const unsigned pll = source - SOURCE_GPU_PLL;
        ok = (!(plls[pll].hz || feeds) || select_rate(c, root, 0)) &&
             (pll_used(c, pll, root, false) || (pll_leave(c, pll, root) && pll_stop(c, pll)));
    } else {
        ok = !(c->tried[root] || feeds) || select_rate(c, root, 0);
        if (ok) c->tried[root] = 0;
        ok = ok && vote(c, 0);
    }
    if (!ok) c->rates[root] = (uint8_t)(MOVING | rate);
    return ok;
}

// No clock of a root is on, except for one that is turning off.
static bool idle(const struct ArtClocks *c, unsigned root, unsigned clock)
{
    for (unsigned i = 0; i < ART_CLOCKS; ++i)
        if (i != clock && clocks[i].root == root && c->clocks[i]) return false;
    return true;
}

static bool usable(const struct ArtClocks *c, unsigned clock)
{
    return clock < ART_CLOCKS && started(c, clocks[clock].block);
}

bool art_clock_rate(struct ArtClocks *c, unsigned clock, uint32_t hz, unsigned level)
{
    if (!usable(c, clock) || !clocks[clock].root || !started(c, ART_GCC)) return false;
    const unsigned root = clocks[clock].root, now = c->rates[root];
    unsigned next = 1;
    while (next < RATES && (rates[next].root != root || rates[next].hz != hz)) ++next;
    if (next == RATES || rates[next].level > level) return false;
    if (next == now) return true;
    const unsigned source = rates[next].source;
    if (source >= SOURCE_GPU_PLL) {
        if (!pll_run(c, root, next, level)) return false;
        // The selection is the same at all rates of this root.
        if ((!now || now & MOVING) && !select_rate(c, root, next)) return false;
        c->rates[root] = (uint8_t)next;
        return true;
    }
    if (!vote(c, next) || (source && !art_reaches(&c->io[ART_GCC], sources[source].mode, LOCKED, LOCKED))) {
        vote(c, 0);
        // A vote that may still stand has to be given up later.
        for (unsigned v = 0; v < 2; ++v) if (c->added[v] & ~votes_for(c, 0, v)) c->rates[root] |= MOVING;
        return false;
    }
    if (!select_rate(c, root, next)) {
        // The root may use either source now, so both votes must stay.
        c->tried[root] |= (uint8_t)(1u << source);
        c->rates[root] |= MOVING;
        return false;
    }
    c->tried[root] = 0;
    c->rates[root] = (uint8_t)next;
    vote(c, 0);
    return true;
}

static bool branch_runs(const struct ArtIo *io, unsigned clock)
{
    for (uint32_t i = 0;; ++i) {
        const uint32_t value = art_get(io, clocks[clock].state);
        if (value != UINT32_MAX && (!(value & CLOCK_OFF) || (value & NOC_STATE) == NOC_ON ||
                                    (clocks[clock].flags & GATED && value & HARDWARE_GATED))) return true;
        if (i == io->polls) return false;
        io->pause(io->context);
    }
}

bool art_clock_forget(struct ArtClocks *c, unsigned clock)
{
    if (!usable(c, clock) || !clocks[clock].root) return false;
    const unsigned root = clocks[clock].root;
    return !c->rates[root] || !idle(c, root, ART_CLOCKS) || rate_drop(c, root);
}

static bool branch_stop(const struct ArtIo *io, unsigned clock, bool stays)
{
    const unsigned flags = clocks[clock].flags;
    if (!stays && !change(io, clocks[clock].vote, 1u << clocks[clock].bit, 0)) return false;
    if (!(flags & (VOTED | SILENT))) return art_reaches(io, clocks[clock].state, CLOCK_OFF, CLOCK_OFF);
    rest(io, 10);
    return true;
}

bool art_clock_on(struct ArtClocks *c, unsigned clock)
{
    if (!usable(c, clock) || c->clocks[clock] >= LIMIT) return false;
    const unsigned rate = c->rates[clocks[clock].root];
    if (clocks[clock].root && (!rate || rate & MOVING)) return false;
    if (c->clocks[clock]) return ++c->clocks[clock];
    const struct ArtIo *io = &c->io[clocks[clock].block];
    const uint32_t at = clocks[clock].vote, bit = 1u << clocks[clock].bit;
    const unsigned flags = clocks[clock].flags;
    const uint32_t keep = (flags & CORE ? KEEP_CORE : 0) | (flags & PERIPHERY ? KEEP_PERIPHERY : 0);
    bool ok = (!keep || change(io, clocks[clock].state, keep, keep)) && change(io, at, bit, bit);
    if (flags & SILENT) rest(io, 10);
    else ok = ok && branch_runs(io, clock);
    c->clocks[clock] = ok ? 1 : branch_stop(io, clock, false) ? 0 : HALF;
    return ok;
}

bool art_clock_off(struct ArtClocks *c, unsigned clock)
{
    if (!usable(c, clock) || !c->clocks[clock]) return false;
    if (c->clocks[clock] > 1 && c->clocks[clock] != HALF) return c->clocks[clock]--;
    const unsigned root = clocks[clock].root;
    const bool stays = clocks[clock].flags & STAYS && c->clocks[clock] == 1;
    c->clocks[clock] = HALF;
    if (!branch_stop(&c->io[clocks[clock].block], clock, stays)) return false;
    if (root && idle(c, root, clock) && !rate_drop(c, root)) return false;
    c->clocks[clock] = 0;
    return true;
}

bool art_clock_idle(const struct ArtClocks *c, unsigned clock)
{
    return c && clock < ART_CLOCKS && !c->clocks[clock];
}

bool art_clock_from_phy(struct ArtClocks *c, unsigned clock, bool phy)
{
    if (!usable(c, clock)) return false;
    for (unsigned i = 0; i < sizeof(phys) / sizeof(*phys); ++i)
        if (phys[i].clock == clock) return change(&c->io[ART_GCC], phys[i].select, 3, phy ? 0 : FROM_CRYSTAL);
    return false;
}

bool art_reset(struct ArtClocks *c, unsigned reset, bool asserted)
{
    if (reset >= ART_RESETS || !started(c, resets[reset].block)) return false;
    const struct ArtIo *io = &c->io[resets[reset].block];
    const bool ok = change(io, resets[reset].control, 1u << resets[reset].bit, (uint32_t)asserted << resets[reset].bit);
    rest(io, 1);
    return ok;
}
