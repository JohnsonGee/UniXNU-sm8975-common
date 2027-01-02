# ArtPower

Votes, clocks and the PMICs. It is built on ArtCore.

| File | Content |
| --- | --- |
| `Rpmh.c` | command database and vote encoding |
| `Rsc.c` | sends votes and waits for them |
| `Bandwidth.c` | interconnect votes |
| `Clock.c` | clocks, power domains and resets |
| `Qup.c` | clocks of the serial engines |
| `Spmi.c` | PMIC GPIOs, temperature sensors and USB repeaters |

## Vote encoding

`kits/ArtPower/Rpmh.c` looks up a named resource in a copy of the AOP command database and encodes regulator, power level and bandwidth votes. It has no register access, no allocation and no board data. Submit each result as one ordered request.

- A lookup fails on a truncated table, a repeated name, a misaligned address, an address that disagrees with its slave record or an ambiguous ARC level list.
- A voltage outside the board limits is refused. Enabling sends voltage, then mode, then enable. Boards must supply the limits and the regulator family for each rail.
- A bandwidth vote above the 14-bit field is refused. Average and peak of 1 keep the clocks of a QUP wrapper on.
- Clock buffers such as `C8A_E0` have an enable register only.
- An ARC request selects the lowest sufficient level. It fails above the highest listed level instead of lowering the request.

The database layout, register offsets and mode numbers were checked against the public [SM8975 kernel source](https://github.com/OnePlusOSS/android_kernel_oneplus_sm8975/tree/oneplus/sm8975_c_17.0_oneplus_16). The implementation is independent. The tests compare the kit with a separate Python model on synthetic databases. The AOP image of the Madrid release `OS4.0.37.0.XEOCNXM` holds three sets of ARC and BCM records. Placed behind a generated database header, all three were read correctly. They list `cx.lvl` at `0x30000`, `mx.lvl` at `0x30010` and `QUP4` at `0x50058`. The database that AOP builds at boot was not available.

## Vote transport

`kits/ArtPower/Rsc.c` sends one ordered request at a time through the three active command sets of the application RSC (DRV 2) and waits for every acknowledgement. The owner supplies register access, a pause and a poll limit, and serializes the calls.

| Result | Meaning |
| --- | --- |
| `OK` | The completion bit is set and every command reports issued and completed. |
| `ARGUMENT`, `BUSY`, `FAULT` | The request was not sent. A set that refuses register writes is retired. |
| `UNKNOWN` | The request was sent without full acknowledgement. Any part may have taken effect or may still do so. |

- After `UNKNOWN` the set is left untouched and stays reserved. Further votes for the same resource return `BUSY`, including votes for another register of the same regulator. Other resources can use the remaining sets.
- A late acknowledgement releases the set and its resources at the next call. The earlier result stays unknown, so the caller must send the wanted state again.
- An active set that is busy without a request from this owner blocks all votes, because another agent is driving the controller.
- Opening accepts major versions 3 and 4 with at least eight command sets. It does not write any register. Sleep, wake and fast path sets are never touched.

The register layout and the 3 active, 2 sleep, 2 wake and 1 fast path split come from the public [SM8975 device tree](https://github.com/OnePlusOSS/android_kernel_modules_and_devicetree_oneplus_sm8975) and kernel source. Upstream Linux documents that [version 4 keeps the version 3 offsets](https://github.com/torvalds/linux/commit/84684c57c9cd) and that [the trigger must be cleared after completion](https://github.com/torvalds/linux/commit/f87412d18edb). The base address, split and register offsets match the device tree and `qcom_rpmh` module of that Madrid release. The controller version is only known on a running device.

## Bandwidth

`kits/ArtPower/Bandwidth.c` turns the requests of 29 interconnect paths into votes for 17 RPMh resources. Requests are in units of 1000 bytes per second. Averages add up and the highest peak counts.

- The command database supplies the unit and width of each resource. Rounding follows the vendor driver, so a small request never becomes zero.
- The firmware and the CPU depend on votes that nobody here knows. A resource they may share therefore goes to its highest vote with its first user. This ends with `art_bandwidth_release`, which the owner calls after every user has asked.
- A vote without acknowledgement is sent again by the next request for that path.
- Only active votes are sent. Sleep and wake sets are not used.
- The camera path stands for its HF and SF ports together. The vendor device tree sets 3000000 as the lowest peak for it.

The paths, port widths and vote types match the `qnoc-art` and `icc-bcm-voter` modules of the same Madrid release. The units are only known on a running device.

## Clocks, power domains and resets

`kits/ArtPower/Clock.c` controls 85 branches, 33 root clocks, 17 power domains and 9 resets of the blocks that Madrid uses. They belong to UFS, USB, PCIe, the GPU with its GMU, video, the camera sensor clocks and the raw path of the camera. Six controllers hold them: GCC, TCSR, GPUCC, VIDEOCC, the camera MCLK controller and CAMCC. A seventh has the GX domain of the GPU.

- Starting a controller first turns on its register clocks in GCC, then the clocks that its vendor driver keeps on.
- Clocks and domains are counted. The last user turns them off. Votes of the firmware are never withdrawn, and a few clocks stay on because the vendor driver never stops them.
- A clock with a root needs a rate first. The kit offers the vendor rates only and refuses one whose level is above the level that the caller holds. Changing the rate turns on the new source before the switch and drops the old one afterwards.
- The GPU and video controllers own five PLLs. Each is set up once, calibrated at its first use and stopped with its last user. Calibration of the GPU PLL needs level 192.
- CAMCC PLL0 stays at 1200 MHz and serves twelve roots. It starts before the first of them switches to it. Each root returns to the crystal when its last clock stops, and the PLL stops after the last root has left.
- A rate that no clock uses keeps its source on. `art_clock_forget` gives it up, which a board needs after a failed start and before it drops a rail. It leaves the rate alone while another clock of the same root uses it.
- A clock or domain that fails to turn off must be turned off again before it can be used. After a rate change that was not confirmed, no clock of that root can be turned on until a rate is set, even if it is the old one.
- The firmware of the GMU turns the GX domain on and off. `art_gx_off` is only for a GMU that was stopped and has left it on. Nothing in the kit turns it on.
- The camera image processors, display processing and the second PCIe port are not covered.

All offsets, votes, sources, dividers, rates, levels, PLL settings and waits match the `gcc-art`, `tcsrcc-art`, `gpucc-art`, `videocc-art`, `cambistmclkcc-art` and `camcc-art` modules of Madrid `OS4.0.37.0.XEOCNXM`.

Only the GX domain was not compared with a module. Its register, and that only the GMU turns it on, come from the public [SM8975 kernel source](https://github.com/OnePlusOSS/android_kernel_oneplus_sm8975/blob/oneplus/sm8975_c_17.0_oneplus_16/drivers/clk/qcom/gpucc-art.c), and the address agrees with the Madrid device tree. [Linux](https://github.com/torvalds/linux/blob/master/drivers/clk/qcom/gdsc.c) turns this domain off only while it recovers the GMU. The vendor driver also sets its waits once when it loads, which the kit does not.

The camera part covers one operating point with level 64 on MX, CX, MMCX and MXC. It is enough for the IFE-lite blocks, their test generators and all six CSI PHYs.

| Root | Rate | Clocks |
| --- | --- | --- |
| Slow AHB | 80 MHz | `CAM_TOP_AHB`, `CAM_CORE_AHB`, `CAM_IFE_LITE_AHB` |
| Fast AHB | 300 MHz | `CAM_TOP_FAST_AHB` |
| Camera NoC | 400 MHz | `CAMNOC_RT_AXI`, `CAMNOC_NRT_AXI` |
| CSI PHY receivers | 480 MHz | `CAM_CSIPHY0` to `CAM_CSIPHY5`, `CAM_CSID_CSIPHY_RX`, `CAM_IFE_LITE_CPHY_RX` |
| IFE-lite | 400 MHz | `CAM_IFE_LITE`, `CAMNOC_RT_IFE_LITE` |
| IFE-lite CSID | 480 MHz | `CAM_IFE_LITE_CSID` |
| CSI PHY timers | 400 MHz | `CAM_CSI0PHYTIMER` to `CAM_CSI5PHYTIMER`, one root each |
| Crystal | 19.2 MHz | `CAM_QDSS_DEBUG_XO` |

- The order is rails, bandwidth, the start of GCC and CAMCC, `CAMERA_HF_AXI` and `CAMERA_SF_AXI`, the domains `CAM_TITAN_TOP_CX` and `CAM_TITAN_TOP`, rates, then clocks. Turning off goes the other way.
- CAMCC uses `0x0a8060e0` as the second tuning word of PLL0. The vendor module holds a second table with `0x0a806160` for this revision, but skips it because the first one has already set up the PLL. Which of them the silicon prefers is not verified.
- The vendor driver forces a root on while it switches its source. The kit does not, as on the other controllers. A switch that does not finish is a failure.
- The vendor driver sends the rates of the camera NoC and of the CSI PHY receivers through the camera resource manager. The kit writes the roots directly. Whether the hardware accepts that while the manager is idle is not verified.
- The state that the boot firmware leaves in CAMCC is not known. A PLL0 that already runs is set to the rate and dividers above.

## Serial engine clocks

`kits/ArtPower/Qup.c` controls the clocks of the 17 serial engines that the Madrid device tree uses. Send the bandwidth vote of the wrapper first because it feeds the core clocks.

| Wrapper | Bandwidth vote | Engines | GCC vote registers |
| --- | --- | --- | --- |
| 1 | `QUP1` | `0xa80000`, `0xa8c000`, `0xa94000`, `0xa98000`, `0xa9c000` | `0x52008`, and `0x52010` for the last engine |
| 2 | `QUP2` | `0x880000`, `0x884000`, `0x890000` | `0x52010` |
| 3 | `QUP3` | `0x1980000`, `0x1984000`, `0x1988000`, `0x1990000`, `0x1994000` | `0x52018` |
| 4 | `QUP4` | `0x1a80000`, `0x1a84000`, `0x1a88000`, `0x1a90000` | `0x52018` |

- Turning an engine on sets five votes and succeeds only when every clock reports running. Hardware gated bus clocks are accepted while their vote holds. A failure withdraws the votes of that call.
- The clocks of a wrapper stay on until none of its engines uses them. Votes already set by the firmware and votes for other clocks are never cleared.
- The root clock is not reprogrammed. The kit reads the eight levels prepared by the firmware and returns the selector for the fastest bus rate within the request. It fails if level control is off, and it skips a level with an unknown source.
- Both CX and MX feed the source clocks. The caller votes for both. `art_qup_ceiling` gives the limit of the source clock for the lower level: 60 MHz at 56, 75 MHz at 64 and 100 or 120 MHz at 128.
- The engine at `0x1984000` runs from the QSPI clock of its wrapper through a fixed divider. Its source clock may be twice as fast.

This path needs no GDSC. The [SM8975 clock driver](https://github.com/OnePlusOSS/android_kernel_oneplus_sm8975/blob/oneplus/sm8975_c_17.0_oneplus_16/drivers/clk/qcom/gcc-art.c) defines them only for PCIe, UFS and USB. The offsets for the first engine of wrapper 4 match the SM8850P values used by the [Iceland touch driver](https://github.com/UniXNU/UniXNU-iceland/blob/main/package/touch/IcelandTouchBoard.h). All offsets, vote bits, clock sources, dividers and ceilings of the 17 engines match the `gcc-art` module of Madrid `OS4.0.37.0.XEOCNXM`. The eight prepared levels are only known on a running device.

## PMIC GPIOs and temperature sensors

`kits/ArtPower/Spmi.c` drives and reads a GPIO of a PMIC on SPMI bus 0 or 1 through the version 8 arbiter. Boards use such pins to enable external regulators. The kit offers no general PMIC register access.

- The channel table is read on every call. A pin is written only through a channel that the application processor owns, and only after its type and supply count have been checked.
- The supply, the drive strength and the level are set before the pin starts to drive, and every setting is read back. The board names the supply because it decides the voltage of the high level.
- A command that times out may still take effect. Later calls fail without sending anything until it finishes.
- Interrupts and special functions are not supported.
- `art_adc_start` and `art_adc_result` measure a 100 kohm thermistor of any PMIC with the generation 4 ADC. The call sequence, the settings and the temperature curve match the `qcom-spmi-adc5-gen3` and `qcom-vadc-common` modules of the same release. Other inputs are not supported.

The register layout comes from the public SM8975 kernel source. The channel strides, ownership table, status bits of versions 8.0 and 8.5 and the GPIO registers match the `spmi-pmic-arb` and `pinctrl-spmi-gpio` modules of Madrid `OS4.0.37.0.XEOCNXM`. The arbiter version and the owner of each channel are only known on a running device.
