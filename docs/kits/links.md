# ArtLinks

Controllers that connect storage, peripherals and chips. It is built on ArtCore and ArtPower.

| File | Content |
| --- | --- |
| `I2c.c` | polled 400 kHz transfers |
| `Ufs.c` | UFS host and PHY |
| `Usb.c` | USB controller in the device role and its PHYs |
| `UsbDevice.c` | control transfers, endpoints and events of that controller |
| `Pcie.c` | PCIe root port 0 and its PHY |
| `RadioImage.c` | recognises the Wi-Fi firmware of the WCN8850 |
| `RadioBoot.c` | loads that firmware over PCIe |

## I2C

`kits/ArtLinks/I2c.c` writes and reads at 400 kHz through the FIFOs of a serial engine. Its clocks must run from the 19.2 MHz source and its pins must be connected first. The kit polls and leaves the interrupt of the engine disabled.

- Opening fails without the I2C firmware or without FIFO access, which the firmware may withhold in favour of DMA. A command of somebody else is never disturbed.
- A transfer writes, reads, or does both with a repeated START. It reports a missing acknowledgement, a disturbed bus and a timeout separately. The caller decides about retries.
- Success requires the expected number of bytes and an idle engine with empty FIFOs. A command that hangs is aborted. If the engine then stays busy, the instance closes. Opening it again first stops that command.

The registers, the command and packing words and the bus timing match the `i2c-qcom-geni` module of Madrid `OS4.0.37.0.XEOCNXM`. The setup order follows the [GENI SPI driver](https://github.com/UniXNU/UniXNU/blob/main/drivers/QcomGeniSpi/GeniSpi.c). Only simulated registers were used.

The base device tree marks `0xa8c000` as shared between processors. The access table of each firmware decides that per board. The hypervisor of the same Madrid release assigns both I2C engines above to Android alone in FIFO mode.

## UFS

`kits/ArtLinks/Ufs.c` runs the UFS host controller and its PHY for a board that polls the legacy request list. The board owns supplies, clocks, resets, the SMMU route and the DMA memory, and it builds the descriptors and UPIUs itself.

- `art_ufs_adopt` takes over the link that the firmware left, without a reset and without a write to the PHY. It checks the controller with reads alone, drops forgotten requests, feeds the reference clock to the device, wakes the link, requires high speed mode and installs the list of the board. The interrupts of the host are masked. The storage device may still be powered down.
- A cold start goes through `art_ufs_save`, the resets of the board, `art_ufs_phy_start`, the symbol clocks and `art_ufs_link`. The link gets up to four attempts, as with the vendor, each with a restart of host and PHY. `art_ufs_gear` then selects gear 1 to 5 at rate B within the limits of host and device. Gear 6 is refused because it needs an equalization that depends on board and device.
- `art_ufs_submit` tells apart a complete response, a failed request that the controller has dropped and one that it may still process. After the last two only `art_ufs_stop` or a cold start is accepted.
- Stopping confirms that the lists and the host are off before it powers down the PHY. The reference clock of the device ends last. The value of register `0x284c` is kept, so the board may turn off the supplies before the next cold start.
- Task management requests, interrupts, hibernation, inline encryption and multiple queues are not supported.

The PHY settings, registers, link attributes and their order match the `phy-qcom-ufs-qmp-v5-art`, `phy-qcom-ufs` and `ufs-qcom` modules of Madrid `OS4.0.37.0.XEOCNXM`. Only simulated registers were used. The kit differs from these modules in three points:

- It powers down the PHY while the symbol clocks are still on. The vendor turns them off first, but here they belong to the board.
- It leaves the optional clock gating of the host alone.
- It does not tune a cold started link for single devices. The vendor sets peer attribute `0x1552` for Samsung devices and `0x1566` for UFS 5 devices, attribute `0x9000` for SK hynix devices, and PHY register `0x63c` for seven Samsung models. The link of the firmware keeps its own tuning.

These points are only known on a running device:

- The major version 7 of the host, its highest gear and the contents of register `0x284c`, which must read back as saved. A mismatch ends the call with false.
- Whether the host still offers the legacy list. The capability bit that denies it is ignored, and a host in multiple queue mode is refused.
- Whether the settings written to lane 0 also reach lane 1. The vendor relies on that.
- Whether a reset of the host also resets the PHY. The cold start works in both cases.

## USB

`kits/ArtLinks/Usb.c` prepares the controller at `0xa600000` in the device role for the driver of the operating system, together with its eUSB2 PHY, its USB 3 PHY and the Qualcomm glue. `art_usb_repeater_on` in `Spmi.c` starts the repeater in the PMIC that the eUSB2 PHY needs. High speed works without the USB 3 PHY. `Usb.h` states the order of the calls and what the board does between them.

- The embedded debugger can own the eUSB2 PHY. The kit then leaves the PHY alone and fails, where the vendor driver reports success. One more register holds the debugger in reset while the PHY has no power.
- The USB 3 PHY starts in two calls because its PLL has to be set up before the pipe clock and its lanes after it.
- The controller is identified first. Its soft reset waits as its release requires and must finish before a start or a stop counts as done. A stop also needs the halted bit of the controller. Until a stop is confirmed, the kit refuses to touch the PHYs because the controller may still use memory.
- The board supplies the tuning of the repeater, two settings of the USB 3 PHY, the side of the plug and the speed.
- `Usb.c` sets up no event buffer, no endpoint and no interrupt. Either the driver of the operating system does that or `UsbDevice.c`. The host role, DisplayPort, the vendor endpoints and waking from suspend are not covered.

The settings of both PHYs and the repeater and the controls of the glue match the `phy-qcom-m31-eusb2`, `phy-qcom-qmp-combo`, `phy-qcom-eusb2-repeater` and `dwc3-msm` modules of Madrid `OS4.0.37.0.XEOCNXM`. The soft reset, its waits and the halted bit follow the public Linux driver for this controller family. The release of the controller is only known on a running device. It was not verified whether the register for the debugger reads back, which the kit requires, or which settings survive a later reset by the driver. Most settings of the USB 3 PHY are written without a check, as the vendor does.

### Device

`kits/ArtLinks/UsbDevice.c` is a driver for the prepared controller. It answers a host through 16 KiB of memory that it shares with the controller. It does not know what the device is: the owner supplies the descriptors and answers every request but SET_ADDRESS.

- The owner polls `art_usb_device_take` or lets the controller raise its interrupt and then calls it until nothing is left. Attaching, bus resets, sleep, requests of the host and finished buffers arrive there one by one.
- Up to 14 buffers wait at each bulk or interrupt endpoint. One more is reported as full and is not taken. Every accepted buffer comes back exactly once and in its order, as done or as cancelled.
- A buffer comes back only after the controller has given it up. Cancelling, a bus reset and unplugging end the transfers first and wait for the report of the controller. A setup packet that nobody has read can hold that report up, so the kit never ends another transfer during the later stages of a control transfer.
- A new request of the host, a request in the wrong direction and a host that goes to sleep end a control transfer at any point.
- `art_usb_device_stop` ends all transfers, takes the device off the bus and waits up to 200 ms until the controller reports that it has halted. Until then no buffer comes back. If it never halts, `art_usb_stop` with its reset or a reset by the board does the same job.
- A command that fails, a lost report or a count that cannot be true ends the operation. After that only stopping is accepted, because nobody knows who has which buffer.
- The fastest speed is 5 Gbit/s on one lane. Power saving states of the link are turned off. Isochronous endpoints, streams, test modes and waking the host are not supported. The kit leaves the sizes of the transmit buffers as the reset does and refuses an endpoint with larger packets.

The registers, transfer blocks, reports and the order of the calls follow the [public Linux driver](https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/tree/drivers/usb/dwc3) for this controller family. No code was copied. Only a simulated controller and host were used, which refuse what that driver avoids. These points are only known on a running device:

- The release of the controller, the number of its endpoints, the width of its memory and the size of each transmit buffer.
- Whether the controller also reports the end of a transfer that was already over, and the end of one while the cable is out. If it does not, the endpoint stays busy until the device stops.
- Whether the shared memory can be cached or needs another mapping.

## PCIe

`kits/ArtLinks/Pcie.c` starts root port 0 with its two lane PHY, reads and writes the configuration space behind it, opens one memory window and catches up to 32 MSIs, by polling or with an interrupt. It does not need the power controller of the SoC (CESTA).

- The calls that lead to a usable link have a fixed order, because the owner turns on the pipe clocks between loading and starting the PHY and releases PERST between the port setup and the training. Each is accepted once. After one of them fails only stopping is accepted, and stopping can be repeated until the hardware confirms it.
- A slower or narrower link counts as trained and is reported. L1 is forbidden, because a chip of the same family lost its link in it. A link that trains again still counts as up.
- A word of the configuration space that reads as all ones is a value only if the link is up and the identity of the device still answers. Otherwise the device is absent or the link is down.
- The board lists the stream of every device that sends requests. The kit fills the hash table that the port uses for them and refuses a list that does not fit.
- The window passes addresses on unchanged and may not reach past the memory space of the port.
- Turning off the bus master and losing the link must both be confirmed before the PHY stops. A port that somebody else left training is neither started nor stopped. A device that shall go to sleep in order can be told first.
- The MSIs raise an interrupt after somebody listens to them on a [shared line](core.md#shared-interrupts). A second line tells that the link was lost. Both have to stop before the port does, because its registers cannot be read without clocks.
- Port 1, the ECAM blocker, legacy interrupts and error interrupts are not covered.

The PHY table equals `qcom,phy-sequence` in the Madrid device tree. The other registers, the stream hash and the waits match the `pci-msm-drv` module of Madrid `OS4.0.37.0.XEOCNXM`. It also contains the MSI receiver, which the Madrid device tree does not select, and the event for a lost link. That the events 23 to 30 of the wrapper let the MSIs through is known from the public Linux driver, and the module turns them on as well. The bus numbers and the memory window follow the public Synopsys register layout. Like the public driver, the kit starts the PHY only after the pipe clocks and resets it at the end. It also ends the training and waits until the link is down, where the module relies on PERST alone.

Only simulated registers were used. Not verified on hardware are the value that firmware leaves in the clock request register, where the kit clears bit 0 like the module without CESTA and keeps bit 3, the meaning of the masks that two feature bits announce, whether a missing device reads as all ones instead of raising a bus error, and whether the MSI receiver really raises its interrupt. The Madrid device tree does not name that interrupt, because the vendor sends MSIs to the GIC.

## Wi-Fi firmware

The WCN8850 (`17cb:1111`) has no firmware of its own. Its ROM fetches a loader from the memory of the host, and the loader fetches the firmware. Both come from one local file that the owner supplies. Nothing is downloaded and no firmware belongs to this repository.

`kits/ArtLinks/RadioImage.c` checks the file. It accepts both layouts that are known: a loader in the first 512 KiB with the firmware behind it, or one image that holds both.

- Every segment must lie inside its own image, in the file and in the 32-bit addresses of the chip. A file that lost its end is refused, wherever it ends.
- The name of the firmware must belong to the family `WLAN.CNG`. A file with the name of another chip, also beside the right one, is refused.
- If the variant names a version of the chip, it must be the one that `art_radio_chip` has read. If it names none, the owner has to know the version from the name of the file: with `20` for version 2, without for version 1.
- The kit checks neither the signature nor the hashes. The ROM and the loader do.

`kits/ArtLinks/RadioBoot.c` starts the chip through MHI without interrupts. `RadioBoot.h` states what the owner does before and when the memory comes back.

- It starts only a chip that waits in its ROM without an error. All addresses must lie in the range that the owner names, which the chip is told as well. Until all of that is checked, nothing is written.
- `art_radio_step` does what is due and never waits. The owner decides how long a stage may take. Registers that read as all ones are no progress and no success, because only the owner knows the state of the link.
- A refused image, a system error, an event that tells of a crash or a wrong place in the event ring ends the start. The chip then needs a reset.
- The firmware counts as running after the transfer was confirmed, the event has arrived and the register says the same.
- All channels stay closed and the chip is kept awake. Channels, power saving, the board file, the calibration, the PHY microcode and the patch for the security processor are not covered. Those files go to the running firmware over its channels.
- The serial number and the hash of the key are never read.

The registers, the order of the steps and the size of the pieces follow the [public MHI driver](https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/tree/drivers/bus/mhi/host) and the [public platform driver](https://git.codelinaro.org/clo/la/platform/vendor/qcom-opensource/wlan/platform) for this chip. No code was copied. The layouts and texts were compared with the [public firmware](https://git.codelinaro.org/clo/ath-firmware/ath12k-firmware) of two sister chips, the WCN7850 and the QCC2072. The kit accepts the structure of both and refuses them for their names. Both files of the Madrid release `OS4.0.37.0.XEOCNXM` were checked on a computer and are accepted, each for the version of the chip that its variant names. Only a simulated chip was used. These points are only known on a running device:

- The version of the chip.
- Whether the chip starts while its MSIs are turned off. The public drivers always turn them on.
- How long each stage takes. The vendor allows a minute, which includes finding the file.
