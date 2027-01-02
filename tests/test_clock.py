# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the clock kit against simulated clock controllers."""
import copy
import hashlib
import random
import re
import unittest

from bridge import KIT, ONES, Bridge, Violation

XO = 19200000
# Each clock: state register, vote register and bit, root clock, and how its state behaves
CLOCKS = """
UFS_AXI 0x177018 0x177018 0 UFS_AXI vote,gated
UFS_AGGRE 0x1770f0 0x1770f0 0 UFS_AXI vote,gated
UFS_AHB 0x177028 0x177028 0 - vote,gated
UFS_UNIPRO 0x17706c 0x17706c 0 UFS_UNIPRO vote,gated
UFS_ICE 0x17707c 0x17707c 0 UFS_ICE vote,gated,core
UFS_PHY_AUX 0x1770bc 0x1770bc 0 UFS_PHY_AUX vote,gated
UFS_TX0 0x17702c 0x17702c 0 - silent
UFS_RX0 0x177030 0x177030 0 - silent
UFS_RX1 0x1770d8 0x1770d8 0 - silent
UFS_REF 0x3b13050 0x3b13050 0 - silent
USB_MASTER 0x139018 0x139018 0 USB_MASTER check
USB_CFG 0x139090 0x139090 0 USB_MASTER vote,gated
USB_AGGRE 0x139094 0x139094 0 USB_MASTER vote,gated
USB_UTMI 0x13902c 0x13902c 0 USB_UTMI check
USB_SLEEP 0x139028 0x139028 0 - check
USB_PHY_AUX 0x139068 0x139068 0 USB_PHY_AUX check
USB_PHY_COM 0x13906c 0x13906c 0 USB_PHY_AUX check
USB_PIPE 0x139070 0x139070 0 - silent
USB2_REF 0x3b13058 0x3b13058 0 - silent
USB3_REF 0x3b13048 0x3b13048 0 - silent
PCIE_LINK_XO 0x143014 0x143014 0 - silent
PCIE_AGGRE 0x110068 0x152000 24 - silent
PCIE_CNOC 0x110058 0x152008 6 - vote
PCIE_ANOC_AHB 0x110050 0x152000 20 - silent
PCIE_AUX 0x16b044 0x152020 4 PCIE_AUX vote,gated,core,periphery
PCIE_CFG 0x16b040 0x152020 3 - vote,gated
PCIE_MASTER 0x16b030 0x152020 2 - silent,core,periphery
PCIE_SLAVE 0x16b020 0x152020 1 - vote,gated,core,periphery
PCIE_SLAVE_Q2A 0x16b01c 0x152020 0 - vote,gated
PCIE_PHY_AUX 0x16b054 0x152020 5 PCIE_PHY_AUX vote,gated,core,periphery
PCIE_RCHNG 0x16b084 0x152020 8 PCIE_RCHNG vote,gated
PCIE_PIPE 0x16b074 0x152020 7 - silent,core,periphery
PCIE_PIPE_DIV2 0x16b064 0x152020 6 - silent,core,periphery
PCIE_REF 0x3b1308c 0x3b1308c 0 - silent
GPU_MEMNOC 0x171010 0x171010 0 - vote,gated
GPU_AHB 0x3d990bc 0x3d990bc 0 HUB silent
GPU_GMU 0x3d990d4 0x3d990d4 0 GMU vote,gated,stays
GPU_HUB 0x3d990e8 0x3d990e8 0 HUB vote,gated,stays
GPU_MXG_AHB 0x3d99744 0x3d99744 0 HUB vote
GPU_SMMU 0x3d97000 0x3d97000 0 - vote
VIDEO_AXI0 0x132018 0x132018 0 - silent
VIDEO_AXI0C 0x132020 0x132020 0 - silent
VIDEO_CX_AXI0 0x20f81e8 0x20f81e8 0 - vote,gated
VIDEO_CTL 0x20f814c 0x20f814c 0 VIDEO_CTL vote,gated
VIDEO_CTL_FREERUN 0x20f815c 0x20f815c 0 VIDEO_CTL check
VIDEO_CTL_CPU_FREERUN 0x20f8160 0x20f8160 0 VIDEO_CTL check
VIDEO_CTL_DEBUG 0x20f8148 0x20f8148 0 VIDEO_CTL check
VIDEO_CORE 0x20f80cc 0x20f80cc 0 VIDEO_CORE vote,gated,stays
VIDEO_BITSTREAM 0x20f80b8 0x20f80b8 0 VIDEO_BITSTREAM vote,gated
VIDEO_VPP_GATING 0x20f80c8 0x20f80c8 0 VIDEO_CORE vote,gated
VIDEO_VPP0 0x20f811c 0x20f811c 0 VIDEO_CORE vote,gated,stays
VIDEO_VPP1 0x20f80f4 0x20f80f4 0 VIDEO_CORE vote,gated,stays
VIDEO_APV 0x20f8090 0x20f8090 0 VIDEO_APV vote,gated
CAMERA_MCLK1 0x1764034 0x1764034 0 MCLK1 check
CAMERA_MCLK2 0x1764050 0x1764050 0 MCLK2 check
CAMERA_MCLK3 0x176406c 0x176406c 0 MCLK3 check
CAMERA_MCLK4 0x1764088 0x1764088 0 MCLK4 check
CAMERA_HF_AXI 0x126014 0x126014 0 - silent
CAMERA_SF_AXI 0x12601c 0x12601c 0 - silent
CAM_TOP_AHB 0x958e378 0x958e378 0 CAM_SLOW_AHB check
CAM_TOP_FAST_AHB 0x958e368 0x958e368 0 CAM_FAST_AHB check
CAMNOC_NRT_AXI 0x958e2f8 0x958e2f8 0 CAM_NOC check
CAMNOC_RT_AXI 0x958e2e4 0x958e2e4 0 CAM_NOC check
CAM_CORE_AHB 0x958e344 0x958e344 0 CAM_SLOW_AHB silent
CAM_TITAN_MNOC_HF 0x958e3a4 0x958e3a4 0 - check
CAM_TITAN_MNOC_SF 0x958e3b4 0x958e3b4 0 - check
CAM_QDSS_DEBUG_XO 0x958e32c 0x958e32c 0 CAM_XO check
CAM_CSID_CSIPHY_RX 0x958d020 0x958d020 0 CAM_CPHY_RX check
CAM_IFE_LITE_AHB 0x958e19c 0x958e19c 0 CAM_SLOW_AHB check
CAM_IFE_LITE 0x958e15c 0x958e15c 0 CAM_IFE_LITE check
CAM_IFE_LITE_CPHY_RX 0x958e198 0x958e198 0 CAM_CPHY_RX check
CAM_IFE_LITE_CSID 0x958e188 0x958e188 0 CAM_LITE_CSID check
CAMNOC_RT_IFE_LITE 0x958e16c 0x958e16c 0 CAM_IFE_LITE check
CAM_CSIPHY0 0x958d01c 0x958d01c 0 CAM_CPHY_RX check
CAM_CSI0PHYTIMER 0x958d018 0x958d018 0 CAM_PHY0_TIMER check
CAM_CSIPHY1 0x958d040 0x958d040 0 CAM_CPHY_RX check
CAM_CSI1PHYTIMER 0x958d03c 0x958d03c 0 CAM_PHY1_TIMER check
CAM_CSIPHY2 0x958d060 0x958d060 0 CAM_CPHY_RX check
CAM_CSI2PHYTIMER 0x958d05c 0x958d05c 0 CAM_PHY2_TIMER check
CAM_CSIPHY3 0x958d080 0x958d080 0 CAM_CPHY_RX check
CAM_CSI3PHYTIMER 0x958d07c 0x958d07c 0 CAM_PHY3_TIMER check
CAM_CSIPHY4 0x958d0a0 0x958d0a0 0 CAM_CPHY_RX check
CAM_CSI4PHYTIMER 0x958d09c 0x958d09c 0 CAM_PHY4_TIMER check
CAM_CSIPHY5 0x958d0c0 0x958d0c0 0 CAM_CPHY_RX check
CAM_CSI5PHYTIMER 0x958d0bc 0x958d0bc 0 CAM_PHY5_TIMER check
"""
# Command register and sources by the value of the selection field
ROOTS = """
UFS_AXI 0x177034 0:XO,1:GPLL0,3:GPLL5,5:GPLL4,6:GPLL0_HALF
UFS_UNIPRO 0x1770a4 0:XO,1:GPLL0,3:GPLL5,5:GPLL4,6:GPLL0_HALF
UFS_ICE 0x17708c 0:XO,1:GPLL0,3:GPLL5,5:GPLL4,6:GPLL0_HALF
UFS_PHY_AUX 0x1770c0 0:XO
USB_MASTER 0x139034 0:XO,1:GPLL0,6:GPLL0_HALF
USB_UTMI 0x13904c 0:XO,1:GPLL0,6:GPLL0_HALF
USB_PHY_AUX 0x139078 0:XO
PCIE_AUX 0x16b0ac 0:XO
PCIE_PHY_AUX 0x16b0c4 0:XO,1:GPLL0,6:GPLL0_HALF
PCIE_RCHNG 0x16b08c 0:XO,1:GPLL0,6:GPLL0_HALF
GMU 0x3d99318 0:XO,1:GPU_PLL,2:GPU_PLL,3:GPU_PLL,5:GPU_GPLL0,6:GPU_GPLL0_HALF
HUB 0x3d993f0 0:XO,1:GPU_PLL,2:GPU_PLL,3:GPU_PLL,5:GPU_GPLL0,6:GPU_GPLL0_HALF
VIDEO_CTL 0x20f8048 0:XO,1:VIDEO_PLL0
VIDEO_CORE 0x20f8030 0:XO,1:VIDEO_PLL1
VIDEO_BITSTREAM 0x20f8018 0:XO,1:VIDEO_PLL2
VIDEO_APV 0x20f8000 0:XO,1:VIDEO_PLL3
MCLK1 0x176401c 0:XO
MCLK2 0x1764038 0:XO
MCLK3 0x1764054 0:XO
MCLK4 0x1764070 0:XO
CAM_SLOW_AHB 0x958d104 0:XO,1:CAM_PLL0,2:CAM_PLL0_EVEN
CAM_FAST_AHB 0x958d0dc 0:XO,1:CAM_PLL0,2:CAM_PLL0_EVEN
CAM_NOC 0x958e2cc 0:XO,1:CAM_PLL0
CAM_CPHY_RX 0x958e064 0:XO,1:CAM_PLL0
CAM_IFE_LITE 0x958e144 0:XO,1:CAM_PLL0
CAM_LITE_CSID 0x958e170 0:XO,1:CAM_PLL0
CAM_XO 0x958e348 0:XO
CAM_PHY0_TIMER 0x958d000 0:XO,3:CAM_PLL0_ODD
CAM_PHY1_TIMER 0x958d024 0:XO,3:CAM_PLL0_ODD
CAM_PHY2_TIMER 0x958d044 0:XO,3:CAM_PLL0_ODD
CAM_PHY3_TIMER 0x958d064 0:XO,3:CAM_PLL0_ODD
CAM_PHY4_TIMER 0x958d084 0:XO,3:CAM_PLL0_ODD
CAM_PHY5_TIMER 0x958d0a4 0:XO,3:CAM_PLL0_ODD
"""
# Rates in Hz and the lowest level for each
RATES = {
    "UFS_AXI": {25000000: 56, 100000000: 56, 225000000: 128, 450000000: 256},
    "UFS_UNIPRO": {75000000: 56, 100000000: 64, 201500000: 128, 403000000: 256},
    "UFS_ICE": {100000000: 56, 225000000: 128, 450000000: 256},
    "UFS_PHY_AUX": {9600000: 56, 19200000: 56},
    "USB_MASTER": {66666667: 56, 133333333: 128, 200000000: 256, 240000000: 384},
    "USB_UTMI": {19200000: 56},
    "USB_PHY_AUX": {19200000: 56},
    "PCIE_AUX": {19200000: 56},
    "PCIE_PHY_AUX": {19200000: 56},
    "PCIE_RCHNG": {19200000: 56, 100000000: 56},
    "GMU": {556000000: 52, 788000000: 128, 825000000: 192, 880000000: 384, 917000000: 416},
    "HUB": {150000000: 50, 200000000: 64, 300000000: 128, 400000000: 192},
    "VIDEO_CTL": {360000000: 56, 430000000: 64, 557000000: 128, 634000000: 192, 782000000: 256, 928000000: 384,
        1060000000: 416, 1170000000: 448},
    "VIDEO_CORE": {150000000: 52, 240000000: 56, 285000000: 60, 311000000: 64, 420000000: 128, 444000000: 192,
        533000000: 256, 630000000: 384, 714000000: 416, 826000000: 448},
    "VIDEO_BITSTREAM": {150000000: 52, 240000000: 56, 311000000: 64, 420000000: 128, 444000000: 192, 533000000: 256,
        630000000: 384, 667000000: 416, 710000000: 448},
    "VIDEO_APV": {150000000: 52, 240000000: 56, 338000000: 64, 420000000: 128, 444000000: 192, 533000000: 256,
        630000000: 384, 710000000: 416},
    "MCLK1": {19200000: 56},
    "MCLK2": {19200000: 56},
    "MCLK3": {19200000: 56},
    "MCLK4": {19200000: 56},
    "CAM_SLOW_AHB": {80000000: 64}, "CAM_FAST_AHB": {300000000: 64}, "CAM_NOC": {400000000: 64},
    "CAM_CPHY_RX": {480000000: 64}, "CAM_IFE_LITE": {400000000: 56}, "CAM_LITE_CSID": {480000000: 64},
    "CAM_XO": {19200000: 52}, "CAM_PHY0_TIMER": {400000000: 52}, "CAM_PHY1_TIMER": {400000000: 52},
    "CAM_PHY2_TIMER": {400000000: 52}, "CAM_PHY3_TIMER": {400000000: 52}, "CAM_PHY4_TIMER": {400000000: 52},
    "CAM_PHY5_TIMER": {400000000: 52}
}
# Control and status registers, settling time of each domain and whether others vote for it
DOMAINS = {
    "UFS": (0x177004, 0x177008, 15, False), "UFS_PHY": (0x19e000, 0x19e004, 2, False),
    "USB": (0x139004, 0x139008, 15, False), "USB_PHY": (0x150018, 0x15001c, 2, False),
    "PCIE": (0x16b004, 0x16b008, 15, True), "PCIE_PHY": (0x16c000, 0x16c004, 2, True),
    "GPU_CX": (0x3d99080, 0x3d99094, 15, True), "GPU_MXG": (0x3d9961c, 0x3d99620, 15, False),
    "VIDEO_CTL": (0x20f8130, 0x20f8134, 6, False), "VIDEO_CORE": (0x20f80a4, 0x20f80a8, 6, False),
    "VIDEO_VPP0": (0x20f8108, 0x20f810c, 15, False), "VIDEO_VPP1": (0x20f80e0, 0x20f80e4, 15, False),
    "VIDEO_APV": (0x20f807c, 0x20f8080, 15, False), "VIDEO_MM": (0x20f81b4, 0x20f81b8, 2, False),
    "VIDEO_CX": (0x20f81cc, 0x20f81d0, 15, False),
    "CAM_TITAN_TOP_CX": (0x958e388, 0x958e38c, 15, False), "CAM_TITAN_TOP": (0x958e330, 0x958e334, 15, False)}
PARENTS = {"CAM_TITAN_TOP": "CAM_TITAN_TOP_CX"}
GX = 0x3d68024
RESETS = {"UFS": (0x177000, 0), "USB": (0x139000, 0), "USB2_PHY": (0x112000, 0), "USB3_PHY": (0x150000, 0),
          "USB3_COMMON": (0x150008, 0), "PCIE": (0x16b000, 0), "PCIE_PHY": (0x16c01c, 0),
          "VIDEO_AXI0C": (0x132020, 2), "VIDEO_CTL_FREERUN": (0x20f8160, 2)}
PHYS = {"UFS_TX0": 0x177058, "UFS_RX0": 0x177068, "UFS_RX1": 0x1770ec, "USB_PIPE": 0x139074, "PCIE_PIPE": 0x16b0a8}
# Register clocks of each controller: first those in GCC, then its own
GATES = {"GPUCC": (0x171004, 0x17101c), "VIDEOCC": (0x132004, 0x132028), "MCLKCC": (0x1a0004,),
         "CAMCC": (0x126004, 0x126028, 0x126024)}
STANDING = {"GPUCC": (0x3d993a4, 0x3d99704, 0x3d990e4, 0x3d99008, 0x3d98060, 0x3d993e8, 0x3d99004, 0x3d990cc),
            "VIDEOCC": (0x20f8168, 0x20f81e4, 0x20f81e0, 0x20f81a0, 0x20f81ac, 0x20f819c, 0x20f8198),
            "MCLKCC": (0x17640e0,),
            "CAMCC": (0x958e308, 0x958e39c, 0x958e3e0, 0x958e3d8, 0x958e360, 0x958e3d0, 0x958e364, 0x958e3a0,
                      0x958e2f4)}
BLOCKS = {"GCC": (0x100000, 0x2f4200), "TCSR": (0x3b13040, 0x1000), "GPUCC": (0x3d90000, 0x9800),
          "VIDEOCC": (0x20f0000, 0x10000), "MCLKCC": (0x1760000, 0x6000), "CAMCC": (0x956d000, 0x80000),
          "GXCLK": (0x3d68024, 8)}
PLLS = {"GPU_PLL": 0x3d90000, "VIDEO_PLL0": 0x20f0000, "VIDEO_PLL1": 0x20f1000, "VIDEO_PLL2": 0x20f2000,
        "VIDEO_PLL3": 0x20f3000, "CAM_PLL0": 0x956d000}
# Output bit, position of the divider field in the user register, its value and the ratio
OUTPUTS = {"CAM_PLL0": (0, None, 0, 1), "CAM_PLL0_EVEN": (1, 10, 1, 2), "CAM_PLL0_ODD": (2, 14, 2, 3)}
# Rate, mode register, vote bit and gate bit
FIXED = {"GPLL0": (600000000, 0x100000, 0, None), "GPLL0_HALF": (300000000, 0x100000, 0, None),
         "GPU_GPLL0": (600000000, 0x100000, 0, 15), "GPU_GPLL0_HALF": (300000000, 0x100000, 0, 16),
         "GPLL4": (806000000, 0x104000, 4, None), "GPLL5": (900000000, 0x105000, 5, None)}
PLL_VOTES, GATE_VOTES = 0x152028, 0x152000
OFF = 1 << 31

CLOCKS = {f[0]: (int(f[1], 16), int(f[2], 16), int(f[3]), f[4], f[5].split(","))
          for f in (line.split() for line in CLOCKS.strip().splitlines())}
ROOTS = {f[0]: (int(f[1], 16), {int(k): v for k, v in (pair.split(":") for pair in f[2].split(","))})
         for f in (line.split() for line in ROOTS.strip().splitlines())}
CAMERA = [name for name in ROOTS if name.startswith("CAM_")]
# Clocks of the RAW path in the order in which a board turns them on, and a part with one of each kind
CAMERA_CLOCKS = [name for name in CLOCKS if name.startswith("CAM") and not name.startswith("CAMERA_")]
FEW_CLOCKS = ["CAM_TOP_AHB", "CAM_CORE_AHB", "CAM_TITAN_MNOC_HF", "CAM_QDSS_DEBUG_XO", "CAM_CSIPHY2",
              "CAM_CSI2PHYTIMER", "CAM_IFE_LITE_CPHY_RX"]
USERS = {root: [(vote, bit) for _, vote, bit, of, kinds in CLOCKS.values() if of == root and "stays" not in kinds]
         for root in ROOTS}
KNOWN = {*(a for clock in CLOCKS.values() for a in clock[:2]), *PHYS.values(), *(c + 4 for c, _ in ROOTS.values()),
         *(r[0] for r in RESETS.values()),
         *(a for group in (GATES, STANDING) for gates in group.values() for a in gates)}


def names(kind):
    """Order of the public names in the header."""
    body = re.search(rf"enum {kind} {{(.*?)}};", (KIT / "ArtPower/Clock.h").read_text(), re.S).group(1)
    found = re.findall(r"\bART_(\w+)", re.sub(r"//.*", "", body))[:-1]
    return {name: i for i, name in enumerate(found)}


def block_of(address):
    return next(name for name, (base, size) in BLOCKS.items() if base <= address < base + size)


class Board:
    """Controllers with real dependencies between sources, roots, domains and branches."""

    def __init__(self, seed=0):
        self.store = {}
        self.pending = []      # (reads left, action)
        self.lag = 0
        self.late = 0          # reads before a root switches
        self.switching = set() # roots with a request in progress
        self.dead = False
        self.refuse = None     # register whose writes are lost
        self.stuck = set()     # names of parts that never change state
        self.hung = set()      # domains that report neither on nor off
        self.silent = range(0) # accesses without an answer
        self.held = set()      # branches that run on after they were turned off
        self.glued = None      # register and bit that no write can change
        self.log = []          # bits that each write changed
        self.style = 0         # how a running branch reports: clear, NOC state or hardware gating
        self.reads = self.writes = self.accesses = 0
        self.fail_at = None
        self.warm = {}         # reads before a branch reports that it runs
        self.up = set()        # powered domains
        self.locked = set()    # fixed PLL mode registers
        self.config = dict.fromkeys(ROOTS, 0)  # configuration in effect
        self.factors = dict.fromkeys(PLLS, (0, 0))
        self.roots_at = {command: name for name, (command, _) in ROOTS.items()}
        self.votes = {}
        for name, (state, vote, bit, _, _) in CLOCKS.items():
            self.votes.setdefault(vote, {})[bit] = name
        self.states = {}
        for name, clock in CLOCKS.items():
            self.states[clock[0]] = name
        self.controls = {d[0]: name for name, d in DOMAINS.items()}
        self.statuses = {d[1]: name for name, d in DOMAINS.items()}
        self.others = {}       # bits that belong to someone else
        rng = random.Random(seed)
        for register in (PLL_VOTES, GATE_VOTES, 0x152008, 0x152020):
            known = sum(1 << bit for bit in self.votes.get(register, {}))
            if register == PLL_VOTES:
                known = 1 << 0 | 1 << 4 | 1 << 5
            if register == GATE_VOTES:
                known |= 1 << 15 | 1 << 16
            self.others[register] = rng.getrandbits(31) & ~known
            self.store[register] = self.others[register]
        for base in PLLS.values():
            self.store[base] = 1 << 8   # not calibrated
        for control in self.controls:
            self.store[control] = 1     # off

    def copy(self):
        """A second device in the same state while nothing is in progress."""
        assert not self.pending
        other = copy.copy(self)
        vars(other).update({k: v.copy() for k, v in vars(self).items() if isinstance(v, (dict, list, set))}, log=[])
        return other

    def get(self, address):
        return self.store.get(address, 0)

    def later(self, action):
        if self.lag:
            self.pending.append([self.lag, action])
        else:
            action()

    def tick(self):
        pass

    def reachable(self, address):
        block = block_of(address)
        if block in GATES and not all(self.get(gate) & 1 for gate in GATES[block]):
            raise Violation(f"{block} has no register clock")
        if block == "GXCLK" and "GPU_CX" not in self.up:
            raise Violation("the registers of GX are not powered")

    # State of the clock tree

    def source(self, name):
        """Rate of a source, zero while it is off."""
        if name == "XO":
            return XO
        if name in FIXED:
            hz, mode, _, gate = FIXED[name]
            return hz if mode in self.locked and (gate is None or self.get(GATE_VOTES) >> gate & 1) else 0
        output, shift, field, ratio = OUTPUTS.get(name, (0, None, 0, 1))
        name = name.removesuffix("_EVEN").removesuffix("_ODD")
        base = PLLS[name]
        factor, alpha = self.factors[name]
        runs = self.get(base) & 1 << 31 and self.get(base) & 1 and self.get(base + 0x18) >> output & 1
        if runs and shift and self.get(base + 0x18) >> shift & 15 != field:
            raise Violation(f"{name} has the wrong divider")
        return (factor * 65536 + alpha) * XO / 65536 / ratio if runs else 0

    def root(self, name, config=None):
        config = self.config[name] if config is None else config
        hz = self.source(ROOTS[name][1].get(config >> 8 & 7))
        if config >> 12 & 3:
            raise Violation("fractional mode")
        return hz * 2 / ((config & 31) + 1) if config & 31 else hz

    def enabled(self, name):
        _, vote, bit, _, _ = CLOCKS[name]
        return self.get(vote) >> bit & 1

    def hz(self, name):
        root = CLOCKS[name][3]
        return 0 if not self.enabled(name) else 1 if root == "-" else self.root(root)

    def active(self, root):
        return any(self.get(vote) >> bit & 1 for vote, bit in USERS[root])

    # Registers

    def read(self, address):
        self.reads += 1
        self.accesses += 1
        if self.accesses == self.fail_at:
            self.dead = True
        if self.dead or self.accesses in self.silent:
            return ONES
        self.reachable(address)
        for item in self.pending:
            item[0] -= 1
        ready = [action for left, action in self.pending if left <= 0]
        self.pending = [item for item in self.pending if item[0] > 0]
        for action in ready:
            action()
        value = self.get(address)
        if address in self.states:
            name = self.states[address]
            runs = name in self.held or self.hz(name) and name not in self.stuck and self.warm.get(name, 0) <= 0
            self.warm[name] = self.warm.get(name, 0) - 1
            if "silent" in CLOCKS[name][4] or not runs:
                value |= OFF
            elif self.style == 1:
                value |= OFF | 2 << 28
            elif self.style == 2 and "gated" in CLOCKS[name][4]:
                value |= OFF | 2
        elif address in self.statuses:
            name = self.statuses[address]
            up = name in self.up
            if name == "GPU_CX":
                value = OFF if up else 0
            else:
                value = 0 if name in self.hung else 1 << 16 if up else 1 << 15
        elif address in self.roots_at:
            value |= 0 if self.active(self.roots_at[address]) else OFF
        elif address in (0x100000, 0x104000, 0x105000):
            value = OFF if address in self.locked else 0
        elif address == GX + 4:
            value = 0 if "GX" in self.hung else 1 << 16 if "GX" in self.up else 1 << 15
        elif not (address == GX or self.expected(address) or address in self.controls or address in self.others or any(
                0 <= address - base < 0x40 and not address % 4 for base in PLLS.values())):
            raise Violation(f"unknown register {address:#x}")
        return value

    def write(self, address, value):
        self.writes += 1
        self.accesses += 1
        if self.accesses == self.fail_at:
            self.dead = True
        if self.dead or self.accesses in self.silent:
            return
        self.reachable(address)
        if address == self.refuse:
            return
        before = self.get(address)
        if self.glued and address == self.glued[0]:
            value = value & ~self.glued[1] | before & self.glued[1]
        written = value
        camera = self.source("CAM_PLL0")
        if address in self.others and value & ~self.known(address) != self.others[address]:
            raise Violation(f"a foreign vote changed in {address:#x}")
        if address in self.controls:
            self.domain(self.controls[address], before, value)
        elif address == GX:
            if value & 7 != 1:
                raise Violation("only the GMU turns GX on")
            if "GX" not in self.stuck:
                self.later(lambda: self.up.discard("GX"))
        elif address in self.roots_at:
            value = self.command(self.roots_at[address], value)
        elif address == PLL_VOTES:
            for name, (_, mode, bit, _) in FIXED.items():
                if value >> bit & 1 and name not in self.stuck:
                    self.later(lambda mode=mode: self.locked.add(mode))
                elif not value >> bit & 1:
                    self.locked.discard(mode)
        elif block_of(address) in ("GPUCC", "VIDEOCC", "CAMCC") and (name := next(
                (n for n, base in PLLS.items() if base <= address < base + 0x40), None)):
            value = self.pll(name, address - PLLS[name], before, value)
        elif not self.expected(address):
            raise Violation(f"unknown register {address:#x}")
        for bit, name in self.votes.get(address, {}).items():
            if (value & ~before) >> bit & 1:
                self.warm[name] = self.lag
        if address in self.states:
            value &= ~(15 << 28 | 2)   # status
        self.store[address] = value
        self.log.append((address, (before ^ value) & (before ^ written)))
        for name in ROOTS:
            if self.active(name) and not self.root(name):
                raise Violation(f"{name} lost its source")
            # Clocks outside of the kit keep some of these roots active all the time.
            if name in CAMERA and camera and not self.root(name):
                raise Violation(f"{name} was left on a dead PLL")

    def known(self, address):
        known = sum(1 << bit for bit in self.votes.get(address, {}))
        return {PLL_VOTES: 1 << 0 | 1 << 4 | 1 << 5, GATE_VOTES: known | 1 << 15 | 1 << 16}.get(address, known)

    def expected(self, address):
        return address in KNOWN

    def domain(self, name, before, value):
        settle = DOMAINS[name][2]
        if value & 3 == 3:
            return            # hardware decides
        if not value & 1:
            if value >> 12 & 0xfff != (2 << 8 | 2 << 4 | settle) or value & 6:
                raise Violation("domain on with the wrong timing or owner")
            if name not in self.stuck and PARENTS.get(name, name) in {name, *self.up}:
                self.later(lambda: self.up.add(name))
        elif name in self.up and name not in self.stuck:
            if any(PARENTS.get(child) == name for child in self.up):
                raise Violation(f"{name} turns off below another domain")
            self.later(lambda: self.up.discard(name))

    def command(self, name, value):
        value &= ~OFF
        if not value & 1 or name in self.switching:
            return value
        new = self.get(ROOTS[name][0] + 4)
        dead = (name in CAMERA or self.active(name)) and not self.root(name)
        if dead or not self.root(name, new) or name in self.stuck:
            return value      # the switch never completes

        def done():
            self.config[name] = new
            self.store[ROOTS[name][0]] = value & ~1
            self.switching.discard(name)
        if self.lag or self.late:
            self.switching.add(name)
            self.pending.append([self.late or self.lag, done])
            return value
        self.config[name] = new
        return value & ~1

    def pll(self, name, offset, before, value):
        base = PLLS[name]
        mode, run = self.get(base), self.get(base + 4)
        if offset == 0:
            value = value & ~(OFF | 1 << 13) | before & (OFF | 1 << 13)
            if value & 1 and not before & (OFF | 1):
                raise Violation("output of a PLL that is not locked")
            if value & 1 << 14 and not before & 1 << 14:
                if not before & 4:
                    raise Violation("factors offered to a PLL in reset")
                if name + "_TAKE" not in self.stuck:
                    self.factors[name] = (self.get(base + 0x10) & 0xffff, self.get(base + 0x14))
                    value |= 1 << 13
            if not value & 1 << 14:
                value &= ~(1 << 13)
            if value & 4 and not before & 4:
                self.factors[name] = (self.get(base + 0x10) & 0xffff, self.get(base + 0x14))
            mode = value
        elif offset == 4:
            run = value
        elif offset in (0x10, 0x14, 0x18, 0x1c, 0x20, 0x24, 0x28, 0x2c, 0x30):
            # The vendor driver sets the outputs and dividers of a PLL that already runs.
            if offset >= 0x18 and mode & 1 and (value ^ before) & ~(0x3fc07 if offset == 0x18 else 0):
                raise Violation("tuning a running PLL")
            return value
        else:
            raise Violation("unknown PLL register")
        if run == 1 and mode & 4:
            want = {0x20: 0xa5c400e7, 0x24: 0x0a8060e0 if name == "CAM_PLL0" else 0x0a806160, 0x28: 0xf51dea20,
                    0x1c: 2, 0x2c: 0, 0x30: 0, 0x18: {"VIDEO_PLL0": 0x407, "CAM_PLL0": 0x8407}.get(name, 7)}
            if any(self.get(base + at) != value for at, value in want.items()) or self.get(base + 0x10) >> 16 != 0x4444:
                raise Violation("PLL started without its settings")
            factor, alpha = self.factors[name]
            if not 249600000 <= (factor + alpha / 65536) * XO <= 2500000000:
                raise Violation("PLL out of range")
            if not mode & OFF and name not in self.stuck:
                if self.lag:
                    self.later(lambda: self.store.__setitem__(base, self.get(base) & ~(1 << 8) | OFF))
                else:
                    mode = mode & ~(1 << 8) | OFF
        else:
            mode &= ~OFF
        if offset:
            self.store[base] = mode
            return value
        return mode


class Clock(Bridge):
    source, harness = "ArtPower/Clock.c", "clock.c"
    clocks, domains, resets, blocks = (names("Art" + kind) for kind in ("Clock", "Domain", "Reset", "Block"))

    def attach(self, polls=4, mapped=127, start=True, **state):
        """A new device. The process stays and starts over with a closed owner."""
        device = Board(**state)
        if self.kit:
            self.device = device
            self.call("z", 0)
        else:
            self.start(device)
        self.assertEqual(self.call("o", polls, mapped), [1])
        if start:
            for i, name in enumerate(self.blocks):
                if mapped >> i & 1:
                    self.assertEqual(self.call("s", i), [1], name)
        return device

    def domain(self, name, on=True):
        return self.call("d" if on else "D", self.domains[name + "_DOMAIN"])[0]

    def on(self, name):
        return self.call("c", self.clocks[name])[0]

    def off(self, name):
        return self.call("C", self.clocks[name])[0]

    def idle(self, name, domain=False):
        return self.call("I", self.domains[name + "_DOMAIN"])[0] if domain else self.call("i", self.clocks[name])[0]

    def give_back(self, name, domain=False):
        """Turn off what a failed start left on. It is refused again until then."""
        on, off = (self.domain, lambda name: self.domain(name, False)) if domain else (self.on, self.off)
        self.assertEqual((on(name), off(name), self.idle(name, domain), off(name)), (0, 1, 1, 0), name)

    def rate(self, name, hz, level=448):
        return self.call("f", self.clocks[name], hz, level)[0]

    def forget(self, name):
        return self.call("g", self.clocks[name])[0]

    def reset(self, name, asserted):
        return self.call("x", self.resets[name + "_RESET"], asserted)[0]

    def test_names(self):
        self.assertEqual(list(self.clocks), [{"CAMERA_MCLK": n}.get(n, n) for n in CLOCKS])
        self.assertEqual([n.removesuffix("_DOMAIN") for n in self.domains], list(DOMAINS))
        self.assertEqual([n.removesuffix("_RESET") for n in self.resets], list(RESETS))
        self.assertEqual(list(self.blocks), list(BLOCKS))

    def test_controllers_start_in_order(self):
        device = self.attach(start=False)
        self.assertEqual(device.writes, 0)
        self.assertEqual((self.on("UFS_AHB"), self.on("GPU_SMMU"), self.domain("UFS")), (0, 0, 0))
        for i, name in enumerate(self.blocks):
            self.assertEqual(self.call("s", i), [1])
            for register in GATES.get(name, ()) + STANDING.get(name, ()):
                self.assertEqual(device.store[register], 1)
        self.assertEqual(device.writes, sum(len(r) for group in (GATES, STANDING) for r in group.values()))
        for name, groups in STANDING.items():
            for register in GATES[name] + groups:
                device = self.attach(start=False)
                device.refuse = register
                self.assertEqual(self.call("s", self.blocks[name]), [0])
                device.refuse = None
                self.assertEqual(self.call("s", self.blocks[name]), [1])

    def test_each_clock(self):
        for style in range(3):
            for name, (state, vote, bit, root, kinds) in CLOCKS.items():
                device = self.attach()
                device.style = style
                device.lag = style
                before = {a: v for a, v in device.store.items() if a >> 12 != 0x20f0 and not a >> 12 == 0x3d90}
                if root != "-":
                    self.assertEqual(self.on(name), 0)
                    self.assertEqual(self.rate(name, next(iter(RATES[root]))), 1)
                self.assertEqual((self.on(name), self.on(name)), (1, 1), name)
                self.assertEqual(device.get(vote) >> bit & 1, 1)
                want = (1 << 14 if "core" in kinds else 0) | (1 << 13 if "periphery" in kinds else 0)
                self.assertEqual(device.get(state) & 3 << 13, want)
                self.assertEqual((self.off(name), device.get(vote) >> bit & 1), (1, 1))
                self.assertEqual((self.off(name), device.get(vote) >> bit & 1), (1, int("stays" in kinds)))
                self.assertEqual(self.off(name), 0)
                if root != "-":
                    self.assertEqual(self.on(name), 0)   # the rate is forgotten
                for register in (PLL_VOTES, GATE_VOTES, 0x152008, 0x152020):
                    self.assertEqual(device.get(register), before[register])
                for base in PLLS.values():
                    self.assertEqual((device.get(base) & 1, device.get(base + 4)), (0, 0))

    def test_each_rate(self):
        for root, rates in RATES.items():
            users = [name for name, clock in CLOCKS.items() if clock[3] == root]
            device = self.attach()
            order = list(rates) + random.Random(1).choices(list(rates), k=12)
            for hz in order:
                count = device.writes
                self.assertEqual(self.rate(users[0], hz, rates[hz] - 1), 0)
                self.assertEqual(device.writes, count)
                self.assertEqual(self.rate(users[-1], hz, max(rates[hz], 192 if root == "GMU" else 0)), 1, (root, hz))
                self.assertAlmostEqual(device.root(root), hz, delta=600)
                for name in users:
                    self.assertEqual(self.on(name), 1)
                self.assertEqual(device.config[root] >> 20 & 1, int(root != "PCIE_RCHNG"))
                count = device.writes
                self.assertEqual((self.rate(users[0], hz), device.writes), (1, count))
            self.assertEqual(self.rate(users[0], order[0] + 1), 0)
            # Each rate can be the first one, whatever the boot firmware left in the configuration.
            for hz in rates:
                device = self.attach()
                device.store[ROOTS[root][0] + 4] = 0x0010_371f
                self.assertEqual(self.rate(users[0], hz), 1)
                self.assertAlmostEqual(device.root(root), hz, delta=600)
                self.assertEqual(device.get(ROOTS[root][0] + 4) >> 20, int(root != "PCIE_RCHNG"))
            self.assertEqual(RATES.keys(), ROOTS.keys())

    def test_sources_follow_their_users(self):
        device = self.attach()
        free = device.others[PLL_VOTES], device.others[GATE_VOTES]
        votes = lambda: (device.get(PLL_VOTES) ^ free[0], device.get(GATE_VOTES) ^ free[1])
        self.assertEqual((self.rate("UFS_AXI", 450000000), votes()), (1, (1 << 5, 0)))
        self.assertEqual((self.rate("UFS_ICE", 450000000), votes()), (1, (1 << 5, 0)))
        self.assertEqual((self.rate("UFS_AXI", 100000000), votes()), (1, (1 << 5 | 1, 0)))
        self.assertEqual((self.rate("GPU_HUB", 150000000), votes()), (1, (1 << 5 | 1, 1 << 16)))
        self.assertEqual((self.rate("GPU_HUB", 400000000), votes()), (1, (1 << 5 | 1, 1 << 15)))
        for name in ("UFS_AXI", "UFS_AGGRE", "UFS_ICE", "GPU_HUB"):
            self.assertEqual(self.on(name), 1)
        self.assertEqual((self.off("UFS_ICE"), votes()), (1, (1, 1 << 15)))
        self.assertEqual((self.off("GPU_HUB"), votes()), (1, (1, 0)))
        self.assertEqual((self.off("UFS_AXI"), votes()), (1, (1, 0)))
        self.assertEqual((self.off("UFS_AGGRE"), votes()), (1, (0, 0)))
        self.assertEqual(self.rate("UFS_AXI", 100000000), 1)
        self.assertEqual((self.on("UFS_AXI"), self.on("UFS_AGGRE"), self.off("UFS_AGGRE"), votes()), (1, 1, 1, (1, 0)))

    def test_votes_of_the_firmware_stay(self):
        device = self.attach()
        device.store[PLL_VOTES] |= 1
        device.locked.add(0x100000)
        for _ in range(2):
            self.assertEqual((self.rate("UFS_AXI", 100000000), self.on("UFS_AXI"), self.off("UFS_AXI")), (1, 1, 1))
            self.assertEqual(device.get(PLL_VOTES), device.others[PLL_VOTES] | 1)

    def test_calibration_needs_a_level(self):
        device = self.attach()
        self.assertEqual((self.rate("GPU_GMU", 556000000, 191), device.factors["GPU_PLL"]), (0, (0, 0)))
        self.assertEqual(self.rate("GPU_GMU", 556000000, 192), 1)
        self.assertEqual((self.on("GPU_GMU"), self.off("GPU_GMU")), (1, 1))
        # It is calibrated by now, so the level of each rate is enough.
        for hz, level in RATES["GMU"].items():
            self.assertEqual((self.rate("GPU_GMU", hz, level - 1), self.rate("GPU_GMU", hz, level)), (0, 1))

    def test_pll_under_hardware_votes(self):
        device = self.attach()
        device.store[PLLS["GPU_PLL"] + 0x18] = 1 << 25
        count = device.writes
        self.assertEqual((self.rate("GPU_GMU", 556000000), device.writes), (0, count))

    def test_domains(self):
        for name, (control, _, _, shared) in DOMAINS.items():
            for lag in (0, 3):
                device = self.attach()
                if name in PARENTS:
                    self.assertEqual(self.domain(PARENTS[name]), 1)
                device.lag = lag
                # Off, under hardware control, with other waiting times and one foreign bit
                device.store[control] = 0x01ff_f007
                self.assertEqual(self.domain(name, False), 0)
                self.assertEqual((self.domain(name), self.domain(name)), (1, 1))
                self.assertIn(name, device.up)
                self.assertEqual(device.get(control) & ~0xfff000, 0x0100_0800)
                self.assertEqual((self.domain(name, False), name in device.up), (1, True))
                self.assertEqual(self.domain(name, False), 1)
                if not shared:
                    self.assertNotIn(name, device.up)
                self.assertEqual(self.domain(name, False), 0)
            device = self.attach()
            if name in PARENTS:
                self.assertEqual(self.domain(PARENTS[name]), 1)
            device.stuck.add(name)
            # A failed start turns it off, whatever it was before.
            for before in (0, 1):
                device.store[control] = before
                self.assertEqual((self.domain(name), device.get(control) & 1, self.idle(name, True)), (0, 1, 1))
            device.stuck.clear()
            if name != "GPU_CX":
                # It hangs halfway, so it has to be turned off until it is off.
                device.hung.add(name)
                self.assertEqual((self.domain(name), self.idle(name, True)), (0, int(shared)))
                self.assertEqual((self.domain(name, False), self.domain(name)), (0, 0))
                device.hung.clear()
                device.up.discard(name)
                self.assertEqual(self.domain(name, False), int(not shared))
            self.assertEqual(self.domain(name), 1)
            device.stuck.add(name)
            self.assertEqual(self.domain(name, False), int(shared))
            device.stuck.clear()
            if not shared:
                device.up.discard(name)
                self.assertEqual(self.domain(name, False), 1)

    def test_domains_under_hardware_control(self):
        """The firmware left each domain on like this, and the registers do not answer for a while."""
        for name, (control, *_) in DOMAINS.items():
            device = self.attach()
            if name in PARENTS:
                self.assertEqual(self.domain(PARENTS[name]), 1)
            device.store[control] = 6
            device.up.add(name)
            before, idle = self.keep(), 0
            for length in (1, 2, 5, 1000):
                for first in range(1, 20):
                    device = self.back(before)
                    last = device.accesses + first
                    device.silent = range(last, last + length)
                    ok = self.domain(name)
                    ended, device.silent = device.accesses < last, range(0)
                    if ended:
                        break
                    if not ok and self.idle(name, True):
                        idle += 1
                        self.assertNotIn(name, device.up)
                    else:
                        self.assertEqual((self.domain(name, False), name in device.up), (1, False))
                    self.assertEqual(device.get(control) & 7, 1)
                    self.assertEqual((self.domain(name), name in device.up), (1, True))
                self.assertGreater(first, 4)
            self.assertGreater(idle, 4)

    def test_domain_above_one_of_the_firmware(self):
        """The firmware left both camera domains on. Whatever fails, the upper one never goes first."""
        above, below = PARENTS["CAM_TITAN_TOP"], "CAM_TITAN_TOP"
        for control in (0, 6):
            device = self.attach(polls=10)
            for name in (above, below):
                device.store[DOMAINS[name][0]] = control
                device.up.add(name)
            before, failed = self.keep(), 0
            for length in (1, 2, 5, 12, 1000):
                for first in range(1, 40):
                    device = self.back(before)
                    last = device.accesses + first
                    device.silent = range(last, last + length)
                    ok = self.domain(above)
                    ended, device.silent = device.accesses < last, range(0)
                    if ended:
                        break
                    failed += not ok
                    if ok or not self.idle(above, True):
                        self.assertEqual(self.domain(above, False), 1)
                    self.assertEqual((device.up, self.idle(below, True)), (set(), 1))
                    self.assertEqual((self.domain(above), self.domain(below)), (1, 1))
                self.assertGreater(first, 4)
            self.assertGreater(failed, 20)
            # It waits for one that does not turn off.
            device = self.back(before)
            device.stuck = {below}
            device.silent = range(device.accesses + 1, device.accesses + 2)
            self.assertEqual((self.domain(above), self.domain(above, False), above in device.up), (0, 0, True))
            device.stuck = set()
            self.assertEqual((self.domain(above, False), device.up, self.idle(below, True)), (1, set(), 1))

    def test_old_status_is_not_trusted(self):
        # The status of the GPU domain follows its control with a delay.
        device = self.attach()
        device.up.add("GPU_CX")
        paused = []
        device.tick = lambda: (paused.append(1), device.up.discard("GPU_CX"))
        device.stuck.add("GPU_CX")
        self.assertEqual(self.domain("GPU_CX"), 0)
        self.assertTrue(paused)

    def test_domain_of_the_gmu(self):
        """GX is only ever turned off, whatever state the GMU has left it in, and only on top of GPU_CX."""
        for control in (0, 2, 4, 6, 0x0022_f800):
            for lag in (0, 3):
                device = self.attach()
                self.assertEqual((self.call("G", 0), device.accesses > 0), ([0], True))
                count = device.accesses
                self.assertEqual((self.call("G", 0), device.accesses), ([0], count))
                self.assertEqual(self.domain("GPU_CX"), 1)
                device.up.add("GX")
                device.store[GX], device.lag = control, lag
                device.stuck.add("GX")
                self.assertEqual((self.call("G", 0), "GX" in device.up), ([0], True))
                device.stuck.clear()
                for _ in range(2):
                    self.assertEqual((self.call("G", 0), device.up), ([1], {"GPU_CX"}))
                    self.assertEqual(device.get(GX), control & ~6 | 1)
                # A domain that reports nothing is not off.
                device.up.add("GX")
                device.hung.add("GX")
                self.assertEqual(self.call("G", 0), [0])
                device.hung.clear()
                device.dead = True
                self.assertEqual((self.call("G", 0), self.domain("GPU_CX", False)), ([0], 0))
                # The first step of GPU_CX to turn off is not confirmed.
                device.dead, count = False, device.accesses
                self.assertEqual((self.call("G", 0), device.accesses), ([0], count))
        device = self.attach(mapped=63)
        self.assertEqual((self.domain("GPU_CX"), self.call("G", 0)), (1, [0]))

    def test_resets_and_selectors(self):
        device = self.attach()
        for name, (control, bit) in RESETS.items():
            device.store[control] = 0x100
            self.assertEqual((self.reset(name, 1), device.get(control)), (1, 0x100 | 1 << bit))
            self.assertEqual((self.reset(name, 0), device.get(control)), (1, 0x100))
            device.refuse = control
            self.assertEqual(self.reset(name, 1), 0)
            device.refuse = None
        for name in CLOCKS:
            if name not in PHYS:
                self.assertEqual(self.call("m", self.clocks[name], 1), [0])
                continue
            for phy, want in ((0, 2), (1, 0)):
                self.assertEqual(self.call("m", self.clocks[name], phy), [1])
                self.assertEqual(device.get(PHYS[name]), want)

    def test_controllers_that_are_not_mapped(self):
        self.attach(mapped=0b00001)
        self.assertEqual([self.call("s", i)[0] for i in range(1, 6)], [0]*5)
        self.assertEqual((self.on("UFS_REF"), self.on("UFS_AHB")), (0, 1))

    def test_stuck_parts(self):
        device = self.attach()
        device.stuck.add("GPLL5")
        self.assertEqual((self.rate("UFS_AXI", 450000000), device.get(PLL_VOTES)), (0, device.others[PLL_VOTES]))
        device.stuck = {"UFS_AXI"}     # both a root and a branch
        self.assertEqual(self.rate("UFS_AXI", 450000000), 0)
        # The root may use the new source, so the vote stays.
        self.assertEqual(device.get(PLL_VOTES), device.others[PLL_VOTES] | 1 << 5)
        device.stuck = set()
        self.assertEqual(self.rate("UFS_AXI", 450000000), 1)
        device.stuck = {"UFS_AXI"}
        self.assertEqual((self.on("UFS_AXI"), device.enabled("UFS_AXI")), (0, 0))
        device.stuck = set()
        self.assertEqual(self.on("UFS_AXI"), 1)
        device.stuck = {"VIDEO_PLL0"}
        self.assertEqual(self.rate("VIDEO_CTL", 360000000), 0)
        self.assertEqual((device.get(PLLS["VIDEO_PLL0"]) & 1, device.get(PLLS["VIDEO_PLL0"] + 4)), (0, 0))
        device.stuck = set()
        self.assertEqual((self.rate("VIDEO_CTL", 360000000), self.on("VIDEO_CTL")), (1, 1))
        device.stuck = {"VIDEO_PLL0_TAKE"}
        self.assertEqual(self.rate("VIDEO_CTL", 430000000), 0)
        device.stuck = set()
        self.assertEqual(self.rate("VIDEO_CTL", 430000000), 1)
        # A branch that keeps running can be turned off again later.
        self.assertEqual((self.rate("USB_MASTER", 200000000), self.on("USB_MASTER")), (1, 1))
        hz, device.hz = device.hz, lambda name: 1
        self.assertEqual(self.off("USB_MASTER"), 0)
        device.hz = hz
        self.assertEqual(self.off("USB_MASTER"), 1)

    def steps(self):
        return ((self.domain, "UFS"), (self.rate, "UFS_AXI", 450000000), (self.on, "UFS_AXI"), (self.on, "UFS_ICE", 0),
                (self.rate, "UFS_ICE", 225000000), (self.on, "UFS_ICE"), (self.on, "USB_SLEEP"), (self.on, "PCIE_PIPE"),
                (self.rate, "UFS_AXI", 100000000), (self.domain, "VIDEO_CTL"), (self.rate, "VIDEO_CTL", 360000000),
                (self.on, "VIDEO_CTL"), (self.rate, "VIDEO_CTL", 557000000), (self.reset, "UFS", 1),
                (self.reset, "UFS", 0), (self.off, "VIDEO_CTL"), (self.domain, "VIDEO_CTL", False),
                (self.off, "PCIE_PIPE"), (self.off, "USB_SLEEP"), (self.off, "UFS_ICE"), (self.off, "UFS_AXI"),
                (self.domain, "UFS", False))

    def keep(self):
        """Remember the owner and the device, so that a test can return to this point."""
        self.call("k", 0)
        return self.device.copy()

    def back(self, device):
        self.call("b", 0)
        self.device = device.copy()
        return self.device

    def state(self):
        d = self.device
        return self.call("h", 0), d.store, d.up, d.locked, d.config, d.factors

    def sweep(self, steps, check, failed=lambda step, values: None):
        """The bus dies at every single access once. Each step then fails, and works again later."""
        total = reported = left = 0
        for i, (step, *values) in enumerate(steps):
            before = self.keep()
            self.assertEqual(step(*values), 1, values)
            count, good = self.device.accesses - before.accesses, self.state()
            for access in range(1, count + 1):
                device = self.back(before)
                device.fail_at = device.accesses + access
                ok = step(*values)
                device.fail_at, device.dead = None, False
                if not ok:
                    reported += 1
                    if values[-1] is False or step == self.off:
                        turn_on = self.domain if step == self.domain else self.on
                        self.assertEqual(turn_on(values[0]), 0)
                    elif step in (self.on, self.domain) and self.idle(values[0], step == self.domain):
                        # What counts as off is off.
                        self.assertFalse(device.enabled(values[0]) if step == self.on else values[0] in device.up)
                    elif step in (self.on, self.domain):
                        left += 1
                        self.give_back(values[0], step == self.domain)
                        # The last clock of a root takes its rate along.
                        rates = [more for other, *more in steps[:i] if other == self.rate and step == self.on and
                                 CLOCKS[more[0]][3] == CLOCKS[values[0]][3]]
                        self.assertEqual([self.rate(*more) for more in rates[-1:]], [1] * len(rates[-1:]))
                    failed(step, values)
                    self.assertEqual(step(*values), 1, (values, access))
                # What follows is known already if the step ended in the usual state.
                if self.state() != good:
                    for later, *more in steps[i + 1:]:
                        self.assertEqual(later(*more), 1, (values, access, more))
                    check(self.device)
            total += count
            self.back(before)
            self.assertEqual(step(*values), 1)
        check(self.device)
        self.assertGreater(reported, total * 0.9)
        self.assertGreater(left, 10)

    def test_bus_failures(self):
        device = self.attach()
        steps = [step for step in self.steps() if step[1:] != ("UFS_ICE", 0)]
        before = self.keep()
        for step, *values in steps:
            self.assertEqual(step(*values), 1, values)
        final = {a: self.device.get(a) for a in (PLL_VOTES, GATE_VOTES, 0x152020, 0x177018, 0x17707c, 0x139028)}

        def check(device):
            self.assertEqual({a: device.get(a) for a in final}, final)
        self.back(before)
        self.sweep(steps, check)

    def test_source_votes_are_returned(self):
        """Turning off the last user succeeds only if the vote for its source is gone."""
        for access in range(1, 20):
            device = self.attach()
            self.assertEqual((self.rate("UFS_AXI", 450000000), self.on("UFS_AXI")), (1, 1))
            device.fail_at = device.accesses + access
            ok = self.off("UFS_AXI")
            if ok:
                self.assertEqual(device.get(PLL_VOTES), device.others[PLL_VOTES])
            if not device.dead:
                break
        self.assertGreater(access, 4)

    def test_votes_end_with_their_rate(self):
        """A rate that failed anywhere can be given up, and no vote of its sources stays."""
        for name, old, new in (("UFS_AXI", None, 450000000), ("UFS_AXI", 450000000, 100000000),
                               ("UFS_AXI", 100000000, 450000000), ("GPU_HUB", None, 400000000),
                               ("GPU_HUB", 400000000, 150000000), ("USB_UTMI", None, XO)):
            for again in (False, True):
                access = 0
                while True:
                    access += 1
                    device = self.attach()
                    votes = [device.get(register) for register in (PLL_VOTES, GATE_VOTES)]
                    self.assertTrue(old is None or self.rate(name, old))
                    device.fail_at = device.accesses + access
                    ok = self.rate(name, new)
                    if not device.dead:
                        break
                    device.fail_at, device.dead = None, False
                    if again and not ok:
                        # Another failed change must not hide the first one.
                        device.stuck = {CLOCKS[name][3]}
                        self.assertEqual(self.rate(name, new), 0)
                        self.assertEqual(self.forget(name), 0)
                        device.stuck = set()
                    self.assertEqual((self.forget(name), self.on(name)), (1, 0), (name, old, new, access))
                    self.assertEqual([device.get(register) for register in (PLL_VOTES, GATE_VOTES)], votes)
                self.assertGreater(access, 4)

    def test_lost_requests(self):
        """The registers stop answering for a while and lose what is written. No switch that did not happen is
        reported, and the source that the root still uses stays on. A single lost write leaves no trace, so the
        next read fails here as well."""
        confirmed = 0
        for name, root, old, new in (("UFS_AXI", "UFS_AXI", 450000000, 100000000), ("UFS_AXI", "UFS_AXI", 450000000, 0),
                                     ("UFS_AXI", "UFS_AXI", 100000000, 225000000),
                                     ("CAM_TOP_AHB", "CAM_SLOW_AHB", 80000000, 0)):
            for length in (2, 3, 5, 8):
                for first in range(1, 60):
                    device = self.attach(polls=10)
                    self.assertEqual(self.rate(name, old), 1)
                    if new:
                        self.assertEqual(self.on(name), 1)
                    device.silent = range(device.accesses + first, device.accesses + first + length)
                    last = device.accesses
                    ok = self.rate(name, new) if new else self.forget(name)
                    if last + first > device.accesses:
                        break
                    device.silent = range(0)
                    if ok:
                        confirmed += 1
                        self.assertAlmostEqual(device.root(root), new or device.root(root), delta=600)
                    else:
                        self.assertEqual(self.rate(name, new) if new else self.forget(name), 1)
                    if new:
                        self.assertEqual(self.off(name), 1)
                    self.assertEqual(device.get(PLL_VOTES), device.others[PLL_VOTES])
                self.assertGreater(first, 4)
        self.assertGreater(confirmed, 50)

    def test_switches_that_end_late(self):
        """The end of a switch that was given up is not taken for the end of the next one."""
        refused = 0
        for name, root, rates in (("UFS_AXI", "UFS_AXI", (100000000, 225000000)),
                                  ("UFS_AXI", "UFS_AXI", (450000000, 100000000)),
                                  ("GPU_AHB", "HUB", (150000000, 400000000))):
            for polls in (4, 9):
                for late in range(1, 4 * polls):
                    for back in (True, False):
                        device = self.attach(polls=polls)
                        self.assertEqual(self.rate(name, rates[0]), 1)
                        if back:
                            self.assertEqual(self.on(name), 1)
                        device.late = late
                        moved = self.rate(name, rates[1])
                        refused += not moved
                        ok = self.rate(name, rates[0]) if back else self.forget(name)
                        if ok and (back or not moved):
                            self.assertAlmostEqual(device.root(root), rates[0] if back else XO, delta=600)
                        device.late = 0
                        for _ in range(4):
                            ok = ok or (self.rate(name, rates[0]) if back else self.forget(name))
                        self.assertEqual((ok, device.switching), (1, set()))
                        if back or not moved:
                            self.assertAlmostEqual(device.root(root), rates[0] if back else XO, delta=600)
                        if back:
                            self.assertEqual(self.off(name), 1)
                        self.assertEqual([device.get(register) for register in (PLL_VOTES, GATE_VOTES)],
                                         [device.others[register] for register in (PLL_VOTES, GATE_VOTES)])
        self.assertGreater(refused, 100)

    def test_failed_clocks_are_off(self):
        """A clock that did not turn on counts as off only if its bit is clear, also if it was set before."""
        idle = 0
        self.attach()
        for name, (_, vote, bit, root, _) in CLOCKS.items():
            if root != "-":
                self.assertEqual(self.rate(name, min(RATES[root])), 1)
        start = self.keep()
        for name, (_, vote, bit, root, kinds) in CLOCKS.items():
            for left in (0, 1):
                device = self.back(start)
                device.store[vote] = device.get(vote) | left << bit
                before = self.keep()
                for length in (1, 3, 1000):
                    for first in range(1, 30):
                        device = self.back(before)
                        last = device.accesses + first
                        device.silent = range(last, last + length)
                        ok = self.on(name)
                        ended, device.silent = device.accesses < last, range(0)
                        if ended:
                            break
                        if not ok and not self.idle(name):
                            self.give_back(name)
                        idle += not ok
                        self.assertEqual(device.enabled(name), ok, (name, left, length, first))
                    self.assertGreater(first, 2)
                if "silent" not in kinds:
                    device = self.back(before)
                    device.stuck.add(name)
                    self.assertEqual((self.on(name), self.idle(name), device.enabled(name)), (0, 1, 0))
        self.assertGreater(idle, 1000)

    def test_clocks_of_the_firmware(self):
        """The boot firmware left storage running. Giving up a rate moves its clocks to the crystal first, and a
        failed start leaves nothing on."""
        for voted in (0, 1 << 4, 1 << 5):
            for steps in range(1, 5):
                device = self.attach()
                device.store[PLL_VOTES] |= 1 | voted
                device.locked.update(mode for _, mode, bit, _ in FIXED.values() if (1 | voted) >> bit & 1)
                votes = device.get(PLL_VOTES)
                device.up.add("UFS")
                device.store[DOMAINS["UFS"][0]] = 0
                for name in ("UFS_AXI", "UFS_AGGRE", "UFS_UNIPRO", "UFS_ICE", "UFS_AHB"):
                    device.store[CLOCKS[name][1]] = 1
                for root in ("UFS_AXI", "UFS_UNIPRO", "UFS_ICE"):
                    device.config[root] = device.store[ROOTS[root][0] + 4] = 0x100101
                self.assertEqual(self.rate("UFS_AXI", 450000000), 1)
                if steps > 1:
                    self.assertEqual(self.rate("UFS_UNIPRO", 403000000), 1)
                if steps > 2:
                    self.assertEqual(self.on("UFS_AXI"), 1)
                if steps > 3:
                    device.stuck.add("UFS_AGGRE")
                    self.assertEqual((self.on("UFS_AGGRE"), device.enabled("UFS_AGGRE")), (0, 0))
                if steps > 2:
                    self.assertEqual(self.off("UFS_AXI"), 1)
                self.assertEqual((self.forget("UFS_AXI"), self.forget("UFS_UNIPRO")), (1, 1))
                self.assertEqual(device.get(PLL_VOTES), votes)
                self.assertEqual((device.root("UFS_AXI"), device.root("UFS_UNIPRO")),
                                 (XO if steps < 4 else device.root("UFS_AXI"), XO if steps > 1 else 600000000))

    def test_video_clocks_of_the_firmware(self):
        """The same for a PLL with one user. A branch that stays on after its first use does not count."""
        for name, hz, pll in (("VIDEO_CTL", 360000000, "VIDEO_PLL0"), ("GPU_GMU", 556000000, "GPU_PLL")):
            for left in (False, True):
                device = self.attach()
                root, vote = CLOCKS[name][3], CLOCKS[name][1]
                crystal = device.get(ROOTS[root][0] + 4) >> 8 & 7
                device.store[vote] = device.get(vote) | int(left)
                self.assertEqual(self.rate(name, hz), 1)
                chosen = device.config[root] >> 8 & 7
                self.assertEqual((crystal, chosen > 0, self.forget(name)), (0, True, 1))
                self.assertEqual(device.config[root] >> 8 & 7, crystal if left and name == "VIDEO_CTL" else chosen)
                self.assertEqual((device.get(PLLS[pll]) & 1, device.get(PLLS[pll] + 4)), (0, 0))

    def firmware_pll(self, device, name, hz, user):
        """The firmware left a PLL running."""
        base, factor = PLLS[name], divmod(hz, XO)
        factor = factor[0], (factor[1] << 16) // XO
        device.store.update({base: OFF | 5, base + 4: 1, base + 0x10: 0x44440000 | factor[0], base + 0x14: factor[1],
                             base + 0x18: user, base + 0x1c: 2, base + 0x20: 0xa5c400e7,
                             base + 0x24: 0x0a8060e0 if name == "CAM_PLL0" else 0x0a806160, base + 0x28: 0xf51dea20})
        device.factors[name] = factor

    def test_other_roots_of_the_firmware(self):
        """The firmware left another root on the PLL of a rate that is given up. It goes to the crystal before the
        PLL stops, also if the registers do not answer for a while."""
        for name, hz, pll, rate, user, other, config, clock in (
                ("CAM_TOP_AHB", 80000000, "CAM_PLL0", 1200000000, 0x8407, "CAM_NOC", 0x100105, "CAMNOC_RT_AXI"),
                ("CAM_TOP_AHB", 80000000, "CAM_PLL0", 1200000000, 0x8407, "CAM_FAST_AHB", 0x100203, "CAM_TOP_FAST_AHB"),
                ("GPU_GMU", 556000000, "GPU_PLL", 556000000, 7, "HUB", 0x100101, "GPU_AHB")):
            device = self.attach(polls=10)
            self.firmware_pll(device, pll, rate, user)
            device.config[other] = device.store[ROOTS[other][0] + 4] = config
            device.store[CLOCKS[clock][1]] = 1
            self.assertEqual(self.rate(name, hz), 1)
            before = self.keep()
            self.assertEqual((self.forget(name), device.root(other), device.get(PLLS[pll]) & 1), (1, XO, 0))
            refused = 0
            for length in (2, 3, 5, 8, 1000):
                for first in range(1, 200):
                    device = self.back(before)
                    last = device.accesses + first
                    device.silent = range(last, last + length)
                    ok = self.forget(name)
                    ended, device.silent = device.accesses < last, range(0)
                    if ended:
                        break
                    refused += not ok
                    if not ok and first % 2:
                        # Its own user may come and go in between.
                        self.assertEqual((self.rate(clock, min(RATES[other])), self.on(clock)), (1, 1))
                        self.assertEqual(self.off(clock), 1)
                    elif not ok:
                        self.assertEqual(self.forget(clock), 1)
                    self.assertEqual(self.forget(name), 1)
                    source = ROOTS[other][1][device.config[other] >> 8 & 7]
                    self.assertEqual((source.startswith(pll), device.get(PLLS[pll]) & 1), (False, 0))
                self.assertGreater(first, 8)
            self.assertGreater(refused, 30)
            # A switch that hangs keeps the PLL running.
            device = self.back(before)
            device.stuck.add(other)
            self.assertEqual((self.forget(name), self.forget(name), device.get(PLLS[pll]) & 1), (0, 0, 1))
            device.stuck.clear()
            self.assertEqual((self.forget(name), device.root(other), device.get(PLLS[pll]) & 1), (1, XO, 0))
            # Now it is known to rest there.
            device.log.clear()
            self.assertEqual((self.rate(name, hz), self.forget(name)), (1, 1))
            self.assertNotIn(ROOTS[other][0], [address for address, _ in device.log])

    def test_failed_switches_of_other_roots(self):
        """A root that was never on the PLL does not hold it, and keeps the rate that it has."""
        for refuse in (True, False):
            device = self.attach()
            self.assertEqual((self.rate("GPU_AHB", 400000000), self.on("GPU_AHB")), (1, 1))
            self.assertEqual((self.rate("GPU_GMU", 556000000), self.on("GPU_GMU")), (1, 1))
            if refuse:
                device.refuse = ROOTS["HUB"][0] + 4
            else:
                device.stuck.add("HUB")
            self.assertEqual(self.rate("GPU_AHB", 150000000), 0)
            device.refuse = None
            self.assertEqual((self.off("GPU_GMU"), device.get(PLLS["GPU_PLL"]) & 1), (1, 0))
            self.assertEqual(device.root("HUB"), 400000000)
            device.stuck.clear()
            self.assertEqual((self.rate("GPU_AHB", 400000000), self.off("GPU_AHB")), (1, 1))
        device = self.attach()
        self.assertEqual((self.rate("CAM_TOP_AHB", 80000000), self.on("CAM_TOP_AHB")), (1, 1))
        device.stuck.add("CAM_XO")
        self.assertEqual((self.rate("CAM_QDSS_DEBUG_XO", XO), self.off("CAM_TOP_AHB")), (0, 1))
        self.assertEqual(device.get(PLLS["CAM_PLL0"]) & 1, 0)
        # A confirmed switch ends the doubt.
        device = self.attach()
        self.firmware_pll(device, "CAM_PLL0", 1200000000, 0x8407)
        device.config["CAM_NOC"] = device.store[ROOTS["CAM_NOC"][0] + 4] = 0x100105
        self.assertEqual(self.rate("CAM_TOP_AHB", 80000000), 1)
        device.stuck.add("CAM_NOC")
        self.assertEqual(self.forget("CAM_TOP_AHB"), 0)
        device.stuck.clear()
        self.assertEqual((self.rate("CAMNOC_RT_AXI", 400000000), self.forget("CAMNOC_RT_AXI")), (1, 1))
        device.stuck.add("CAM_NOC")
        self.assertEqual((self.forget("CAM_TOP_AHB"), device.get(PLLS["CAM_PLL0"]) & 1), (1, 0))

    def test_roots_of_other_sources(self):
        """A root that is not on the PLL is left alone, unless its last switch may not have happened."""
        for name, hz, pll, other, config, clock in (
                ("GPU_GMU", 556000000, "GPU_PLL", "HUB", 0x100505, "GPU_AHB"),
                ("VIDEO_CTL", 360000000, "VIDEO_PLL0", "VIDEO_BITSTREAM", 0x100103, "VIDEO_BITSTREAM")):
            device = self.attach()
            self.firmware_pll(device, "VIDEO_PLL2", 840000000, 7)
            device.store[PLL_VOTES] |= 1
            device.store[GATE_VOTES] |= 1 << 15
            device.locked.add(FIXED["GPLL0"][1])
            device.config[other] = device.store[ROOTS[other][0] + 4] = config
            device.store[CLOCKS[clock][1]] = 1
            self.assertEqual((self.rate(name, hz), self.forget(name)), (1, 1))
            self.assertEqual((device.config[other], device.get(PLLS[pll]) & 1), (config, 0))
        device = self.attach()
        self.firmware_pll(device, "GPU_PLL", 556000000, 7)
        device.config["HUB"] = device.store[ROOTS["HUB"][0] + 4] = 0x100101
        device.store[CLOCKS["GPU_AHB"][1]] = 1
        self.assertEqual(self.rate("GPU_GMU", 556000000), 1)
        device.stuck.add("HUB")
        # Also if one of the accesses before the switch got no answer
        before = self.keep()
        for first in range(1, 12):
            device = self.back(before)
            device.silent = range(device.accesses + first, device.accesses + first + 1)
            self.assertEqual(self.rate("GPU_AHB", 150000000), 0)
            device.silent = range(0)
            self.assertEqual((self.forget("GPU_GMU"), device.get(PLLS["GPU_PLL"]) & 1), (0, 1))
        device = self.back(before)
        self.assertEqual((self.rate("GPU_AHB", 150000000), self.forget("GPU_GMU")), (0, 0))
        device.stuck.clear()
        self.assertEqual((self.forget("GPU_GMU"), device.root("HUB"), self.forget("GPU_AHB")), (1, XO, 1))

    def left_by_firmware(self, device, rng):
        """Some domains, clocks and PLLs run already, in any state that hardware allows."""
        for name in rng.sample(list(DOMAINS), 5):
            if name not in PARENTS or PARENTS[name] in device.up:
                device.store[DOMAINS[name][0]] = rng.choice((0, 2, 4, 6))
                device.up.add(name)
        for name, (hz, mode, bit, gate) in FIXED.items():
            if rng.random() < .5:
                device.store[PLL_VOTES] |= 1 << bit
                device.store[GATE_VOTES] |= 1 << gate if gate else 0
                device.locked.add(mode)
        for name, hz, user in (("CAM_PLL0", 1200000000, 0x8407), ("GPU_PLL", 556000000, 7)):
            if rng.random() < .5:
                self.firmware_pll(device, name, hz, user)
        for root, (command, sources) in ROOTS.items():
            config = rng.choice([s for s in sources if device.source(sources[s])]) << 8 | 1
            device.config[root] = device.store[command + 4] = config
        for name in rng.sample(list(CLOCKS), 12):
            _, vote, bit, _, _ = CLOCKS[name]
            if vote not in device.others:
                device.store[vote] = device.get(vote) | 1 << bit

    def test_random_faults(self, seeds=range(25), steps=40):
        """Random calls with random faults after any firmware. The device objects to a lost source or a domain that
        goes first. What counts as off is off, roots of others stay, and everything can be turned off at the end."""
        again = {self.rate: self.forget, self.on: self.off, self.domain: lambda name: self.domain(name, False)}
        for seed in seeds:
            rng = random.Random(seed)
            device = self.attach(polls=10)
            self.left_by_firmware(device, rng)
            votes = [device.get(register) for register in (PLL_VOTES, GATE_VOTES)]
            groups = rng.sample(("UFS", "USB", "GPU", "VIDEO", "CAM"), 2)
            used = [name for name in CLOCKS if name.startswith(tuple(groups))]
            domains = [name for name in DOMAINS if name.startswith(tuple(groups))]
            rated, touched = {}, set()
            for _ in range(steps):
                action = rng.choice((self.rate, self.rate, self.on, self.on, self.off, self.forget, self.domain,
                                     again[self.domain]))
                name = rng.choice(used if action not in (self.domain, again[self.domain]) else domains)
                if name in used:
                    root, values = CLOCKS[name][3], (name,)
                    if action == self.rate and root == "-":
                        continue
                    values += (rng.choice(list(RATES[root])),) if action == self.rate else ()
                else:
                    root, values = None, (name,)
                    # The owner keeps the order of its own domains.
                    if name in PARENTS.values() and action != self.domain and any(
                            not self.idle(child, True) for child, parent in PARENTS.items() if parent == name):
                        continue
                    if name in PARENTS and self.idle(PARENTS[name], True):
                        continue
                fault = rng.randrange(5)
                if fault == 1:
                    first = device.accesses + rng.randrange(1, 30)
                    device.silent = range(first, first + rng.choice((2, 3, 8, 40)))   # see test_lost_requests
                elif fault == 2:
                    device.stuck = {rng.choice((root or name, name))}
                elif fault == 3:
                    device.late = rng.randrange(1, 30)
                elif fault == 4 and root:
                    device.refuse = rng.choice((CLOCKS[name][1], *([ROOTS[root][0] + 4] if root != "-" else ())))
                before, writes, late = dict(device.config), device.writes, set(device.switching)
                with self.subTest(seed=seed, call=(action.__name__, *values), fault=fault):
                    ok = action(*values)
                    for other, config in device.config.items():
                        # An earlier switch may end only now.
                        if other not in late | {root} and config != before[other]:
                            self.assertTrue("PLL" in ROOTS[other][1][before[other] >> 8 & 7] and other not in rated)
                            self.assertEqual(config >> 8 & 7, 0)
                    if device.writes == writes:
                        pass
                    elif root is None:
                        touched.add(name)
                        if self.idle(name, True) and not DOMAINS[name][3]:
                            self.assertNotIn(name, device.up)
                    elif action in (self.on, self.off) and self.idle(name) and not (ok and "stays" in CLOCKS[name][4]):
                        self.assertFalse(device.enabled(name))
                    if action == self.rate and ok:
                        rated[root] = values[1]
                    elif action != self.on:
                        rated.pop(root, None)
                    for other, hz in rated.items():
                        self.assertAlmostEqual(device.root(other), hz, delta=600)
                device.silent, device.stuck, device.late, device.refuse = range(0), set(), 0, None
            with self.subTest(seed=seed, call="end"):
                for name in used:
                    for _ in range(50):
                        if self.idle(name):
                            break
                        self.off(name)
                    self.assertEqual(self.idle(name), 1, name)
                for name in used:
                    if CLOCKS[name][3] != "-":
                        self.assertIn(1, [self.forget(name) for _ in range(5)], name)
                for name in reversed(domains):
                    for _ in range(50):
                        if self.idle(name, True):
                            break
                        self.domain(name, False)
                    self.assertEqual(self.idle(name, True), 1, name)
                    if name in touched and not DOMAINS[name][3]:
                        self.assertNotIn(name, device.up)
                self.assertEqual([device.get(register) & ~sum(1 << bit for bit in self.votes_of(register))
                                  for register in (PLL_VOTES, GATE_VOTES)],
                                 [vote & ~sum(1 << bit for bit in self.votes_of(register))
                                  for register, vote in zip((PLL_VOTES, GATE_VOTES), votes)])

    def votes_of(self, register):
        return [bit for _, vote, bit, _, _ in CLOCKS.values() if vote == register]

    def test_counts_have_a_limit(self):
        self.attach()
        for on, off in ((self.on, self.off), (self.domain, lambda name: self.domain(name, False))):
            name = "UFS_AHB" if on == self.on else "UFS"
            self.assertEqual([on(name) for _ in range(256)], [1]*254 + [0]*2)
            self.assertEqual([off(name) for _ in range(255)], [1]*254 + [0])

    def test_random_use(self):
        rng = random.Random(7)
        device = self.attach()
        device.style, device.lag = 1, 1
        counts, rates, domains = dict.fromkeys(CLOCKS, 0), {}, dict.fromkeys(DOMAINS, 0)
        stayed = set()
        for _ in range(4000):
            action = rng.randrange(4)
            name = rng.choice(list(CLOCKS))
            root = CLOCKS[name][3]
            if action == 0 and root != "-":
                hz, level = rng.choice(list(RATES[root].items())), rng.choice((0, 128, 448))
                fits = hz[1] <= level and (root != "GMU" or level >= 192)
                if rates.get(root) == hz[0] and hz[1] <= level:
                    fits = True
                if root == "GMU" and not device.get(PLLS["GPU_PLL"]) >> 8 & 1:
                    fits = hz[1] <= level
                self.assertEqual(self.rate(name, hz[0], level), int(fits))
                if fits:
                    rates[root] = hz[0]
            elif action == 1:
                ok = root == "-" or root in rates
                self.assertEqual(self.on(name), int(ok))
                counts[name] += ok
                stayed |= {name} if ok and "stays" in CLOCKS[name][4] else set()
            elif action == 2:
                self.assertEqual(self.off(name), int(counts[name] > 0))
                if counts[name]:
                    counts[name] -= 1
                    if root != "-" and not any(counts[n] for n in CLOCKS if CLOCKS[n][3] == root):
                        del rates[root]
            else:
                name, on = rng.choice(list(DOMAINS)), rng.random() < .5
                if (not domains[PARENTS.get(name, name)] if on and name in PARENTS else
                        domains[name] < 2 and any(PARENTS.get(child) == name and domains[child] for child in DOMAINS)):
                    continue
                self.assertEqual(self.domain(name, on), int(on or domains[name] > 0))
                domains[name] = max(0, domains[name] + (1 if on else -1))
            for name in CLOCKS:
                self.assertEqual(device.enabled(name), int(counts[name] > 0 or name in stayed))
            for root, hz in rates.items():
                self.assertAlmostEqual(device.root(root), hz, delta=600)

    # Camera

    def begin(self, block):
        return self.call("s", self.blocks[block])[0]

    def camera_up(self, clocks):
        steps = [(self.begin, "GCC"), (self.begin, "CAMCC"), (self.on, "CAMERA_HF_AXI"), (self.on, "CAMERA_SF_AXI"),
                 (self.domain, "CAM_TITAN_TOP_CX"), (self.domain, "CAM_TITAN_TOP")]
        ready = {"-"}
        for name in clocks:
            root = CLOCKS[name][3]
            if root not in ready:
                steps.append((self.rate, name, *RATES[root], 64))
            steps.append((self.on, name))
            ready.add(root)
        return steps

    def camera_down(self, clocks):
        return [*((self.off, name) for name in reversed(clocks)),
                (self.domain, "CAM_TITAN_TOP", False), (self.domain, "CAM_TITAN_TOP_CX", False),
                (self.off, "CAMERA_SF_AXI"), (self.off, "CAMERA_HF_AXI")]

    def run_steps(self, steps):
        for step, *values in steps:
            self.assertEqual(step(*values), 1, values)

    def check_sources(self, *users):
        """The PLL runs for these roots, and all others rest at the crystal."""
        device = self.device
        on = {name for name in CAMERA if device.config[name] >> 8 & 7}
        self.assertEqual(on, set(users))
        self.assertEqual((device.get(PLLS["CAM_PLL0"]) & 1, device.get(PLLS["CAM_PLL0"] + 4)), (int(bool(on)),)*2)

    def check_camera_off(self, device):
        self.check_sources()
        self.assertFalse([name for name in CLOCKS if name.startswith("CAM") and device.enabled(name)])
        self.assertFalse([name for name in device.up if name.startswith("CAM")])

    def test_camera_registers(self):
        """Every clock of the RAW path at once."""
        for lag in (0, 2):
            device = self.attach(start=False)
            device.lag = lag
            self.run_steps(self.camera_up(CAMERA_CLOCKS))
            for name in CAMERA:
                self.assertEqual(device.root(name), *RATES[name])
            base, size = BLOCKS["CAMCC"]
            text = "".join(f"{a:x} {v:x}\n" for a, v in sorted(device.store.items())
                           if base <= a < base + size or a >> 12 == 0x126)
            # Computed from the clock, domain and PLL tables in the camcc-art and gcc-art modules of
            # Madrid OS4.0.37.0.XEOCNXM for the same clocks at the same rates, without this kit.
            self.assertEqual(hashlib.sha256(text.encode()).hexdigest(),
                             "5263a4957bb5aab78a865a8e60dd1fb96e7a7eabf1a1ab454919effd4ce43fa1")
            self.run_steps(self.camera_down(CAMERA_CLOCKS))
            self.check_camera_off(device)
            # The crystal undivided, as the vendor driver leaves a root.
            self.assertEqual({device.get(ROOTS[name][0] + 4) for name in CAMERA}, {0x100001})

    def test_camera_bus_failures(self):
        steps = self.camera_up(FEW_CLOCKS) + self.camera_down(FEW_CLOCKS)

        def retry(step, values):
            if step == self.rate:
                self.assertEqual(self.on(values[0]), 0)

        def give_up(step, values):
            if step == self.rate:
                users = [name for name in CAMERA if name != CLOCKS[values[0]][3] and self.device.config[name] >> 8 & 7]
                self.assertEqual((self.forget(values[0]), self.on(values[0])), (1, 0))
                self.check_sources(*users)
        for failed in (retry, give_up):
            self.attach(start=False)
            self.sweep(steps, self.check_camera_off, failed)

    def test_camera_bits_that_stay(self):
        """One bit of one register keeps its value during a step that changes it."""
        device = self.attach(start=False)
        for name in ("CAM_TITAN_TOP_CX", "CAM_TITAN_TOP"):
            device.store[DOMAINS[name][0]] = 1      # as after reset
        count = 0
        for step, *values in self.camera_up(FEW_CLOCKS) + self.camera_down(FEW_CLOCKS):
            before = self.keep()
            self.device.log.clear()
            self.assertEqual(step(*values), 1, values)
            good = self.state()
            # The update bit in a command register clears itself.
            bits = {(address, 1 << bit) for address, changed in self.device.log for bit in range(32)
                    if changed >> bit & 1 and address not in self.device.roots_at}
            for glued in sorted(bits):
                device = self.back(before)
                device.glued = glued
                self.assertEqual(step(*values), 0, (values, glued))
                device.glued = None
                self.assertEqual(step(*values), 1, (values, glued))
                self.assertEqual(self.state(), good)
            count += len(bits)
            self.back(before)
            self.assertEqual(step(*values), 1)
        self.check_camera_off(self.device)
        self.assertGreater(count, 120)

    def test_camera_parts_that_hang(self):
        """Each wait runs out once. The next try works, and so does giving up."""
        self.attach(start=False)
        for step, *values in self.camera_up(FEW_CLOCKS) + self.camera_down(FEW_CLOCKS):
            before = self.keep()
            self.assertEqual(step(*values), 1, values)
            good, name = self.state(), values[0]
            stuck, held = set(), set()
            if step == self.domain:
                stuck = {name}
            elif step == self.rate:
                stuck = {CLOCKS[name][3]}
                if "XO" not in name and not before.source("CAM_PLL0"):
                    stuck.add("CAM_PLL0")
            elif step in (self.on, self.off) and "check" in CLOCKS[name][4]:
                stuck, held = ({name}, set()) if step == self.on else (set(), {name})
            if step == self.off and before.config.get(CLOCKS[name][3]) != self.device.config.get(CLOCKS[name][3]):
                stuck = {CLOCKS[name][3]}
            for part in stuck | held:
                for give_up in (False, True):
                    device = self.back(before)
                    (device.stuck if part in stuck else device.held).add(part)
                    self.assertEqual(step(*values), 0, (values, part))
                    if step == self.on:
                        self.assertEqual(device.enabled(name), 0)
                    device.stuck, device.held = set(), set()
                    if step == self.rate:
                        self.assertEqual(self.on(name), 0)
                        if give_up:
                            self.assertEqual(self.forget(name), 1)
                            self.check_sources(*(n for n in CAMERA if before.config[n] >> 8 & 7))
                    self.assertEqual(step(*values), 1, (values, part))
                    self.assertEqual(self.state(), good, (values, part))
            self.back(before)
            self.assertEqual(step(*values), 1)
        self.check_camera_off(self.device)

    def test_one_pll_for_many_roots(self):
        rng = random.Random(5)
        names = [next(n for n in CAMERA_CLOCKS if CLOCKS[n][3] == root) for root in CAMERA if root != "CAM_XO"]
        device = self.attach()
        for _ in range(8):
            users = []
            for name in rng.sample(names, len(names)):
                device.log.clear()
                users.append(CLOCKS[name][3])
                self.assertEqual((self.rate(name, *RATES[users[-1]], 64), self.on(name)), (1, 1))
                self.check_sources(*users)
                # Only the first root touches the PLL.
                touched = any(0 <= address - PLLS["CAM_PLL0"] < 0x40 for address, _ in device.log)
                self.assertEqual(touched, len(users) == 1)
            self.assertEqual((self.rate("CAM_QDSS_DEBUG_XO", XO, 64), self.on("CAM_QDSS_DEBUG_XO")), (1, 1))
            for name in rng.sample(names, len(names)):
                device.log.clear()
                users.remove(CLOCKS[name][3])
                self.assertEqual(self.off(name), 1)
                self.check_sources(*users)
                touched = any(0 <= address - PLLS["CAM_PLL0"] < 0x40 for address, _ in device.log)
                self.assertEqual(touched, not users)
            self.assertEqual(self.off("CAM_QDSS_DEBUG_XO"), 1)

    def test_pll_that_did_not_stop(self):
        """Another root can start before the last one has stopped the PLL for good."""
        base = PLLS["CAM_PLL0"]
        for register in (base, base + 4):
            for finish_first in (False, True):
                device = self.attach()
                self.assertEqual((self.rate("CAM_TOP_AHB", 80000000, 64), self.on("CAM_TOP_AHB")), (1, 1))
                device.refuse = register
                self.assertEqual((self.off("CAM_TOP_AHB"), self.on("CAM_TOP_AHB")), (0, 0))
                self.assertEqual(self.on("CAM_IFE_LITE_AHB"), 0)
                device.refuse = None
                if finish_first:
                    self.assertEqual(self.off("CAM_TOP_AHB"), 1)
                    self.check_sources()
                self.assertEqual((self.rate("CAMNOC_RT_AXI", 400000000, 64), self.on("CAMNOC_RT_AXI")), (1, 1))
                self.assertEqual(device.root("CAM_NOC"), 400000000)
                self.assertEqual(self.off("CAM_TOP_AHB"), int(not finish_first))
                self.check_sources("CAM_NOC")
                self.assertEqual(self.off("CAMNOC_RT_AXI"), 1)
                self.check_sources()

    def test_root_that_did_not_leave(self):
        """A root that may still use the PLL keeps it on, and none of its clocks can start."""
        device = self.attach()
        self.assertEqual((self.rate("CAM_CSIPHY2", 480000000, 64), self.on("CAM_CSIPHY2")), (1, 1))
        self.assertEqual((self.rate("CAM_TOP_AHB", 80000000, 64), self.on("CAM_TOP_AHB")), (1, 1))
        device.stuck = {"CAM_CPHY_RX"}
        self.assertEqual((self.off("CAM_CSIPHY2"), self.on("CAM_CSIPHY0"), self.off("CAM_TOP_AHB")), (0, 0, 1))
        # The clock that did not turn off gives up the rate later.
        count = device.writes
        self.assertEqual((self.forget("CAM_CSIPHY0"), device.writes), (1, count))
        self.check_sources("CAM_CPHY_RX")
        self.assertEqual(self.rate("CAM_CSIPHY0", 480000000, 64), 0)
        device.stuck = set()
        self.assertEqual((self.rate("CAM_CSIPHY0", 480000000, 64), self.on("CAM_CSIPHY0")), (1, 1))
        self.assertEqual((self.on("CAM_CSIPHY2"), self.off("CAM_CSIPHY2")), (0, 1))
        self.check_sources("CAM_CPHY_RX")
        self.assertEqual(self.off("CAM_CSIPHY0"), 1)
        self.check_sources()

    def test_pll_as_the_firmware_left_it(self):
        base = PLLS["CAM_PLL0"]
        for mode, run, lock in ((0, 0, 0), (4, 0, 0), (4, 1, 0), (5, 0, 0), (5, 1, OFF)):
            for factor, alpha, user in ((0x3e, 0x8000, 0x8407), (0x19, 0xb000, 7), (0x3e, 0x8000, 0x3fc00)):
                for root in (0, 0x105):
                    device = self.attach()
                    device.store.update({base: mode | lock, base + 4: run, base + 0x10: 0x44440000 | factor,
                                         base + 0x14: alpha, base + 0x18: user, base + 0x1c: 2, base + 0x20: 0xa5c400e7,
                                         base + 0x24: 0x0a8060e0, base + 0x28: 0xf51dea20})
                    device.factors["CAM_PLL0"] = factor, alpha
                    device.config["CAM_NOC"] = root
                    self.assertEqual((self.rate("CAMNOC_RT_AXI", 400000000, 64), self.on("CAMNOC_RT_AXI")), (1, 1))
                    self.assertEqual((self.rate("CAM_TOP_AHB", 80000000, 64), self.on("CAM_TOP_AHB")), (1, 1))
                    self.assertEqual((device.root("CAM_NOC"), device.root("CAM_SLOW_AHB")), (400000000, 80000000))
                    self.assertEqual((self.off("CAMNOC_RT_AXI"), self.off("CAM_TOP_AHB")), (1, 1))
                    self.check_sources()
        device = self.attach()
        device.store[base + 0x18] = 1 << 25      # others vote for it
        count = device.writes
        self.assertEqual((self.rate("CAM_TOP_AHB", 80000000, 64), self.forget("CAM_TOP_AHB")), (0, 1))
        self.assertEqual(device.writes, count)

    def test_pll_that_lost_its_lock(self):
        """Nobody else may switch to a PLL that other roots use but that does not run."""
        base = PLLS["CAM_PLL0"]
        device = self.attach()
        self.assertEqual(self.rate("CAM_TOP_AHB", 80000000, 64), 1)
        device.store[base] &= ~OFF
        device.stuck = {"CAM_PLL0"}
        self.assertEqual((self.rate("CAMNOC_RT_AXI", 400000000, 64), self.on("CAMNOC_RT_AXI")), (0, 0))
        self.assertEqual(device.config["CAM_NOC"], 0)
        device.stuck = set()
        self.assertEqual((self.rate("CAMNOC_RT_AXI", 400000000, 64), self.on("CAMNOC_RT_AXI")), (1, 1))
        self.assertEqual((self.off("CAMNOC_RT_AXI"), self.forget("CAM_TOP_AHB")), (1, 1))
        self.check_sources()

    def test_running_pll_that_was_not_set(self):
        """A PLL of the firmware keeps its rate if the first root fails, which the next one must notice."""
        base, access, failed = PLLS["CAM_PLL0"], 0, 0
        while True:
            access += 1
            device = self.attach()
            device.store.update({base: OFF | 5, base + 4: 1, base + 0x10: 0x44440019, base + 0x14: 0xb000,
                                 base + 0x18: 7, base + 0x1c: 2, base + 0x20: 0xa5c400e7, base + 0x24: 0x0a8060e0,
                                 base + 0x28: 0xf51dea20})
            device.factors["CAM_PLL0"] = 0x19, 0xb000
            device.fail_at = device.accesses + access
            ok = self.rate("CAM_TOP_AHB", 80000000, 64)
            if not device.dead:
                break
            failed += not ok
            device.fail_at, device.dead = None, False
            self.assertEqual((self.rate("CAMNOC_RT_AXI", 400000000, 64), self.on("CAMNOC_RT_AXI")), (1, 1))
            self.assertEqual(device.root("CAM_NOC"), 400000000)
            self.assertEqual((self.off("CAMNOC_RT_AXI"), self.forget("CAM_TOP_AHB")), (1, 1))
            self.check_sources()
        self.assertGreater(failed, 10)

    def test_factors_that_are_not_taken(self):
        device = self.attach()
        self.assertEqual((self.rate("CAM_TOP_AHB", 80000000, 64), self.forget("CAM_TOP_AHB")), (1, 1))
        device.stuck = {"CAM_PLL0_TAKE"}
        self.assertEqual((self.rate("CAM_TOP_AHB", 80000000, 64), self.on("CAM_TOP_AHB")), (0, 0))
        device.stuck = set()
        self.assertEqual(self.rate("CAM_TOP_AHB", 80000000, 64), 1)
        self.check_sources("CAM_SLOW_AHB")

    def test_rates_that_are_given_up(self):
        for name, hz in (("UFS_AXI", 450000000), ("GPU_HUB", 400000000), ("USB_UTMI", XO), ("VIDEO_CTL", 360000000),
                         ("GPU_GMU", 556000000), ("CAM_TOP_AHB", 80000000), ("CAM_QDSS_DEBUG_XO", XO)):
            device = self.attach()
            votes = [device.get(register) for register in (PLL_VOTES, GATE_VOTES)]
            self.assertEqual((self.forget(name), self.rate(name, hz), self.on(name)), (1, 1, 1))
            count = device.writes
            self.assertEqual((self.forget(name), device.writes), (1, count))
            self.assertTrue(device.enabled(name))
            self.assertEqual((self.off(name), self.rate(name, hz)), (1, 1))
            self.assertEqual((self.forget(name), self.on(name), self.forget(name)), (1, 0, 1))
            self.assertEqual([device.get(register) for register in (PLL_VOTES, GATE_VOTES)], votes)
            for base in PLLS.values():
                self.assertEqual((device.get(base) & 1, device.get(base + 4)), (0, 0))
        self.assertEqual(self.forget("UFS_AHB"), 0)
        # Another clock of the root keeps the rate until it turns off.
        device = self.attach()
        self.assertEqual((self.rate("CAM_CSIPHY0", 480000000, 64), self.on("CAM_CSIPHY0")), (1, 1))
        self.assertEqual((self.rate("CAM_CSIPHY1", 480000000, 64), self.forget("CAM_CSIPHY1")), (1, 1))
        self.assertAlmostEqual(device.root("CAM_CPHY_RX"), 480000000, delta=600)
        self.assertEqual(self.off("CAM_CSIPHY0"), 1)
        for base in PLLS.values():
            self.assertEqual((device.get(base) & 1, device.get(base + 4)), (0, 0))
        # A vote that was not taken back is still known.
        device = self.attach()
        votes = device.get(PLL_VOTES)
        self.assertEqual(self.rate("UFS_AXI", 450000000), 1)
        self.assertNotEqual(device.get(PLL_VOTES), votes)
        device.refuse = PLL_VOTES
        self.assertEqual((self.forget("UFS_AXI"), self.forget("UFS_AXI")), (0, 0))
        device.refuse = None
        self.assertEqual((self.forget("UFS_AXI"), device.get(PLL_VOTES)), (1, votes))
        # The PLL of a root that did not switch runs on until then.
        device = self.attach()
        device.stuck = {"VIDEO_CTL"}
        self.assertEqual((self.rate("VIDEO_CTL", 360000000), self.on("VIDEO_CTL"), device.get(0x20f0004)), (0, 0, 1))
        self.assertEqual((self.forget("VIDEO_CTL"), device.get(0x20f0004)), (1, 0))

    def test_rates_are_true_after_faults(self):
        """Success means the right rate, whatever failed before."""
        rng = random.Random(3)
        used = ["UFS_AXI", "UFS_AGGRE", "UFS_ICE", "GPU_HUB", "GPU_GMU", "VIDEO_CTL", "VIDEO_CTL_FREERUN",
                "CAM_TOP_AHB", "CAM_IFE_LITE_AHB", "CAMNOC_RT_AXI", "CAM_CSIPHY2", "CAM_CSI2PHYTIMER"]
        device = self.attach()
        rates, failures = {}, 0
        for _ in range(1500):
            name, action = rng.choice(used), rng.choice((self.rate, self.rate, self.on, self.off, self.forget))
            root = CLOCKS[name][3]
            fault = rng.randrange(4)
            if fault == 1:
                device.fail_at = device.accesses + rng.randrange(1, 40)
            elif fault == 2:
                device.stuck = {rng.choice((root, name, *ROOTS[root][1].values()))}
            hz = rng.choice(list(RATES[root]))
            ok = action(name, hz) if action == self.rate else action(name)
            died, device.fail_at, device.dead, device.stuck = device.dead, None, False, set()
            failures += not ok
            if not ok and action == self.on and CLOCKS[name][3] in rates and not self.idle(name) and died:
                self.give_back(name)
            if ok and action == self.rate:
                rates[root] = hz
            if ok and action in (self.rate, self.on):
                self.assertAlmostEqual(device.root(root), rates[root], delta=600, msg=(name, hz))
                self.assertTrue(action == self.rate or device.enabled(name))
        self.assertGreater(failures, 200)
        for name in used:
            while self.off(name):
                pass
            self.forget(name)
        self.assertFalse([n for n in used if device.enabled(n) and "stays" not in CLOCKS[n][4]])
        for base in PLLS.values():
            self.assertEqual((device.get(base) & 1, device.get(base + 4)), (0, 0))

    def test_rate_that_did_not_change(self):
        """The old rate must be set again after a new one failed half way."""
        for name, other, old, new in (("UFS_AXI", "UFS_AGGRE", 450000000, 100000000),
                                      ("GPU_HUB", "GPU_MXG_AHB", 400000000, 150000000),
                                      ("VIDEO_CTL", "VIDEO_CTL_FREERUN", 360000000, 430000000)):
            root, access, kept = CLOCKS[name][3], 0, []
            while True:
                access += 1
                device = self.attach()
                self.assertEqual((self.rate(name, old), self.on(name)), (1, 1))
                device.fail_at = device.accesses + access
                ok = self.rate(name, new)
                if not device.dead:
                    break
                device.fail_at, device.dead = None, False
                if not ok:
                    kept.append(self.on(other))
                    self.assertTrue(not kept[-1] or abs(device.root(root) - old) < 600)
                self.assertEqual(self.rate(name, old), 1)
                self.assertAlmostEqual(device.root(root), old, delta=600)
                self.assertEqual((self.on(other), self.off(name)), (1, 1))
            self.assertEqual(set(kept), {0, 1})
        # Its source must also survive the next vote.
        device = self.attach()
        self.assertEqual((self.rate("UFS_AXI", 225000000), self.on("UFS_AXI")), (1, 1))
        device.stuck = {"UFS_AXI"}
        self.assertEqual(self.rate("UFS_AXI", 100000000), 0)
        self.assertEqual((self.rate("UFS_ICE", 100000000), self.forget("UFS_ICE")), (1, 1))
        self.assertEqual(device.root("UFS_AXI"), 225000000)

    def test_source_that_did_not_stop(self):
        """Its rate is gone for the other clocks of the root, too."""
        for name, other, hz in (("UFS_AXI", "UFS_AGGRE", 450000000), ("VIDEO_CTL", "VIDEO_CTL_FREERUN", 360000000),
                                ("CAM_TOP_AHB", "CAM_IFE_LITE_AHB", 80000000)):
            root, access = CLOCKS[name][3], 0
            while True:
                access += 1
                device = self.attach()
                self.assertEqual((self.rate(name, hz), self.on(name)), (1, 1))
                device.fail_at = device.accesses + access
                ok = self.off(name)
                if not device.dead:
                    break
                device.fail_at, device.dead = None, False
                if not ok and not device.root(root):
                    self.assertEqual(self.on(other), 0)
                self.assertEqual((self.rate(other, hz), self.on(other)), (1, 1))
                self.assertAlmostEqual(device.root(root), hz, delta=600)
                self.assertEqual((self.on(name), self.off(name)), (int(ok), 1))
                self.assertEqual(self.off(other), 1)
            self.assertGreater(access, 5)

    def test_camera_domains_in_order(self):
        device = self.attach()
        self.assertEqual((self.domain("CAM_TITAN_TOP"), self.domain("CAM_TITAN_TOP_CX")), (0, 1))
        self.assertEqual((self.domain("CAM_TITAN_TOP"), device.up), (1, {"CAM_TITAN_TOP_CX", "CAM_TITAN_TOP"}))


if __name__ == "__main__":
    unittest.main()
