# ArtCore

Register access, pins, the secure world and firmware images. It is built on nothing else.

| File | Content |
| --- | --- |
| `Io.h` | register access that the owner of a mapped block supplies |
| `Tlmm.c` | pin functions, levels and edge interrupts |
| `Scm.c` | calls into the secure world |
| `Image.c` | signed firmware images |

## Pins

`kits/ArtCore/Tlmm.c` selects pin functions, drives and reads levels and handles edge interrupts. Some pins belong to the secure world and touching them can stop the system. A board therefore lists the pins it has traced, and any other pin is refused without an access.

- An output level is latched and verified before the pin drives it. Pins shared with another processor are claimed first.
- The I2C pull-up is the normal pull-up with control bit 13 set. Every other setting clears that bit.
- The detector is changed only while the interrupt is masked, and an edge latched by the change is discarded. Level triggers are not supported.
- `art_ufs_device_reset` drives the reset line of the storage device, which has its own register and is no GPIO.
- The kit configures the pin only. The owner handles the shared TLMM interrupt and any wake routing through the PDC.
- The register layout and the pin functions of these engines match the `pinctrl-art` and `pinctrl-msm` modules of Madrid `OS4.0.37.0.XEOCNXM`.

## Secure world calls

`kits/ArtCore/Scm.c` issues the SMC calls that check the firmware of another processor and start it. The kernel supplies the SMC instruction and a pause. The kit does not know any processor. The caller passes its PAS number, such as 1 for the ADSP, 36 for its device tree and 13 for the GPU.

- The order is `art_pas_init_image`, `art_pas_mem_setup` for an image that can be moved, the segments, then `art_pas_auth_and_reset`. After any failure the memory and the metadata stay untouched until `art_pas_shutdown` returns true.
- A call that an interrupt cut short goes on with its session. One that the secure world is too busy for is repeated 21 times with 30 ms between, as in the vendor module.
- A call can be put to sleep in the secure world. The device tree of Madrid lists no interrupt for the end of such a wait, so the kit asks once per millisecond for up to 5 seconds. If the call never wakes up, the kit closes, because the call still exists and another one could block for good.
- The GPU needs two more calls. `art_scm_gpu_registers` sets the registers that only the secure world can write, and tells an unsupported call apart from a failure. `art_scm_gpu_aperture` lets the GPU switch the page table of one SMMU context bank, and asks once more if the secure world stays busy.
- The firmware has to be signed for the device. The kit cannot tell whether it is. Both answers of the last call stay in `x` for a log.

The function numbers, argument types and retries match the `qcom-scm` module of Madrid `OS4.0.37.0.XEOCNXM`, and for the GPU also its `msm_kgsl` module. Only a simulated secure world was used.

## Firmware images

`kits/ArtCore/Image.c` reads the signed images that the calls above start, either one `.mbn` file or an `.mdt` file with one `.bNN` file per segment. It neither opens files nor maps memory. `art_image_open` checks every header against the memory that the device tree reserves, so a damaged file is refused before anything is copied.

- `art_image_metadata` joins the headers and the hash segment for `art_pas_init_image`. The first segment of the table stands for the headers.
- An image that can be moved starts at its lowest address and needs `art_pas_mem_setup` with `size`. Any other has to fit where its addresses say.
- `art_image_segment` says what to copy where and how much to clear behind it. The mapping must not be cached, or must be cleaned before `art_pas_auth_and_reset`.
- Only images for 32 bits are supported, and a hash segment in a file of its own is refused.

The rules match the `mdt_loader` module of the same Madrid release. Its images for the ADSP, the device tree of the ADSP and the GPU were read correctly, and the ADSP image fills its reserved memory exactly. They are not part of the tests.
