# NativeMetal on Adreno 850

NativeMetal is the Metal driver of UniXNU. It turns the shaders of Apple into instructions for Adreno with the compiler
of Mesa and writes the commands itself. [ArtGpu](kits/gpu.md) only hands those commands over. The closest version is
the port for Adreno 840 of [unixnu-nezha](https://github.com/ht94911/unixnu-nezha) (BSD-2-Clause Plus Patent), because
both GPUs belong to the same generation. This repository keeps the difference to Adreno 850 as patches of about 200
lines, so neither project needs a copy.

| Patch | For | Content |
| --- | --- | --- |
| [`patches/native-metal/adreno-850.patch`](../patches/native-metal/adreno-850.patch) | `drivers/NativeMetalA840` of unixnu-nezha `5ac596ff` | chip number, one register, refused draws |
| [`patches/mesa/adreno-850-device.patch`](../patches/mesa/adreno-850-device.patch) | Mesa `85fda3b3`, the version that NativeMetal pins | size of memory, tiles and caches |
| [`patches/mesa/adreno-850-shaders.patch`](../patches/mesa/adreno-850-shaders.patch) | the same, after the one above | four differences of the shader processor |

```sh
python3 tools/native_metal.py                # everything, about six minutes the first time
python3 tools/native_metal.py commands       # only the commands, without Mesa
python3 tools/native_metal.py driver         # on macOS with Xcode: compile the Objective-C part for iOS
```

The tool fetches the two pinned sources into `build/native-metal`, applies the patches and runs the tests below. All
parts but the last run on Linux.

## The chip number

Android reports `0x44051431`. That is `0x44051401` of the device tree with the number of slices that answered, three,
in bits 4 to 7. The layout of the memory for tiles depends on that number. Only the one with three slices is public, so
every other number is refused. A phone whose GPU has fewer slices cannot use the driver yet.

## What is the same and what differs

Mesa merge request [45384](https://gitlab.freedesktop.org/mesa/mesa/-/merge_requests/45384) by engineers of Qualcomm
gives Adreno 850 the numbers of Adreno 840: 18 MiB for tiles, three slices, six CCUs, tiles in steps of 96 x 32 up to
16416 x 16384, and the same feature set. The differences were measured on a phone with this GPU by
[Banners-Turnip](https://github.com/The412Banner/Banners-Turnip) (commit `3d91ed88`). That project is under the GPL, so
only the facts come from it.

| Difference | Here |
| --- | --- |
| `PC_UNKNOWN_980B` is `0x00c00280` in the driver of Android. The merge request keeps `0x00800280` | the value of Android |
| The firmware does not write the base vertex, the base instance and the number of an indirect draw to the constants | an indirect draw whose shader reads one of them fails with `NM_EMIT_ERR_UNSUPPORTED_FEATURE` |
| Instructions of category 4, such as `rsq`, ignore a repeat | no repeat is generated |
| A write of `a0.x` or `a1.x` needs its source six slots before, not three | the compiler waits |
| The result of `dp2acc` and `dp4acc` is ready after six slots, not three | the compiler waits |
| `getinfo`, `getlod`, `getsize` and `rgetpos` write half registers, whatever they ask for | the compiler asks for half registers and converts |

Banners-Turnip also found that compute shaders with subgroups need their work items in linear order, which NativeMetal
always uses, and that interpolation at a sample gives the centre of the pixel without multisampling. NativeMetal does
not translate that function and reports it.

## What the tests show

- **Commands.** All 166 batches that the tests of the port build are built again for both GPUs. They agree in every
  word except for the one register. Each register that they write has a description for this generation in the register
  files of Mesa, and none lies in a range that ArtGpu closes to user space. Draws with and without the values that the
  firmware leaves out are accepted or refused as above.
- **Shaders.** Small shaders are compiled for both GPUs. The instructions differ in the four points above only.
- **Translator.** Its tests with made-up shaders pass for Adreno 740, 840 and 850 alike.
- **Driver.** The Objective-C part and the commands compile for iOS with the patch.

Four tests for commands and three of the translator fail in the port without our patches as well, for both older GPUs.
The tool names them and accepts no other failure.

Not shown is that the commands draw a picture. Nothing ran on a GPU, and no shader of iOS was compiled, because those
files belong to Apple. The bundle that iOS loads was not linked. Values that Banners-Turnip measured on another phone
may differ in a detail on this one.
