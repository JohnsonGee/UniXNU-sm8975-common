# ArtCamera

RAW capture without the image processors. It is built on ArtCore.

| File | Content |
| --- | --- |
| `Csi.h` | image format and source |
| `Csid.c` | receiver and write master |
| `Csiphy.c` | CSI PHYs |
| `Tpg.c` | test generator |

## Capture

`kits/ArtCamera/Csid.c` writes RAW images to memory through the receiver CSID-lite 0, its path RDI 0 and write master 0 of IFE-lite 0. `Tpg.c` starts test generator 13, which can replace a camera. The kit polls and leaves the interrupts of these blocks disabled. Clocks, power domains, bandwidth votes and the SMMU stream `0x1800` belong to the owner.

- Lines stay packed as on the link and are padded to 16 bytes. Buffers are aligned to 256 bytes and lie below 4 GiB. Nothing stops a source that sends more lines than announced, so only the buffers may be mapped, with unmapped space after each.
- Two addresses are queued ahead. A buffer comes back after the write master has moved on to a newer one and has reported the end of the image, or after two more whole images. The last buffer stays until another image begins or the capture stops.
- Starts, ends and lost ends are counted separately. Errors do not name their image, so the buffers around one come back as damaged. After a lost end, or without a spare buffer, an end may be that of an earlier image, so buffers come back one image later. A fatal error ends the capture.
- Stopping succeeds only after the receiver has confirmed its reset and the write master reads back as off. Nothing in the evidence shows that the last writes have arrived. Unmap the buffers and wait for the SMMU before their memory is used again.
- The pattern of the generator is called colour bars. Its layout and values are not known, so a test can check the size and the arrival of an image but not its content.

The registers, error bits and modes match the `camera` module of Madrid `OS4.0.37.0.XEOCNXM`. The reset command, the packing word and the order of the start are those of the public [Linux CAMSS driver](https://github.com/torvalds/linux/tree/master/drivers/media/platform/qcom/camss). Not verified are the expected version numbers, the padding of lines, whether the address register, which the vendor driver calls the last consumed one, shows the buffer in use or the last finished one, that the end of an image is always reported before the next image is complete, blanking values, and a frame count of zero as no limit. Only simulated registers were used.

## PHY

`kits/ArtCamera/Csiphy.c` starts and stops CSI PHY 0 to 5 as D-PHY or C-PHY. The owner supplies the rails and clocks. The PHY, its lanes and their order are arguments.

- The receiver starts first, then the PHY, then the sensor. Stopping goes the other way.
- D-PHY has one timing and needs lane 0. Without it the vendor driver takes lane 3 as the clock, which is not covered. C-PHY has 29 timings, chosen by the rate of one trio at 2.28 bits per symbol. PHY 1 and 3 are revision 2.5.0-1, which differs at 3000 and 3500 million symbols per second.
- The settle count is the number that the module file of the sensor names for its mode. The counts in the timing tables are placeholders that the vendor driver always replaces.
- Only the lanes and the reference generator are read back. The vendor driver reads no other setting, so a lost write goes unnoticed.
- The front and ultrawide cameras share their master clock and PHY with the always-on camera path. `art_camera_path` clears bit 8 (clock) before the supplies of the sensor and bit 0 (PHY) before the start of its PHY. The state of this switch after a reset is not known.

The tables, waits and order match the same `camera` module. The tests compare digests of all writes with its tables. Skew calibration and the effect of EPD on the PHY are not covered.
