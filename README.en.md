# Bare-metal drivers for the Snapdragon SM8975

[![Check](https://github.com/JohnsonGee/UniXNU-sm8975-common/actions/workflows/check.yml/badge.svg)](https://github.com/JohnsonGee/UniXNU-sm8975-common/actions/workflows/check.yml)
[![MPL-2.0](https://img.shields.io/badge/license-MPL--2.0-blue)](LICENSE)

[中文](README.md) | English

For the Snapdragon 8 Elite Extreme Gen 6 (SM8975, code name Art) and ports of XNU to devices with this chip. They turn on supplies, clocks and buses, start the controllers and talk to the other processors of the SoC.

**So far everything was tested on simulated hardware only. Nothing has run on a device yet.**

| Directory | Content |
| --- | --- |
| [`kits/ArtCore`](docs/kits/core.md) | Pins, calls into the secure world, signed firmware images |
| [`kits/ArtPower`](docs/kits/power.md) | Votes for supplies and bandwidth, clocks, power domains, resets, PMIC pins and temperatures |
| [`kits/ArtLinks`](docs/kits/links.md) | I²C, UFS, USB and PCIe with their PHYs |
| [`kits/ArtRemote`](docs/kits/remote.md) | Shared memory, signals between processors, GLINK channels, QRTR messages and services, start and stop of the ADSP, files for the ADSP |
| [`kits/ArtAudio`](docs/kits/audio.md) | Playing and recording through the ADSP (AudioReach) with conversion of rate and channels |
| [`kits/ArtSensor`](docs/kits/sensor.md) | Sensors behind the ADSP: finding them, turning them on and off, samples |
| [`kits/ArtGpu`](docs/kits/gpu.md) | Power processor, setup and command submission of Adreno 850 v2 |
| [`kits/ArtDisplay`](docs/kits/display.md) | Two screens through the firmware of the display processor: panels, on and off, pictures, start and stop |
| [`kits/ArtCamera`](docs/kits/camera.md) | CSI PHYs, RAW capture, test pattern |

[`patches/`](docs/native-metal.md) teach NativeMetal, the Metal driver of UniXNU, and the compiler of Mesa that it uses about Adreno 850, in about 200 lines.

`dts/`, `soc.toml` and `configs/` describe the processors, interrupts and timer for UniXNU.

Video and the modem protocols are missing, see the [roadmap](docs/roadmap.md).

- The kits know no phone. Pins, voltage limits and addresses come from the device repository.
- They are plain C11 without allocation and without any dependency, not even on `memset`.
- Every step is confirmed by the hardware. After an unknown result the block stays untouched until a stop is confirmed.

Pin a commit in the `feeds.toml` of a device, add `kits/` to the include path and write `#include "ArtPower/Clock.h"`. [UniXNU-madrid](https://github.com/JohnsonGee/UniXNU-madrid) (Xiaomi 18 Pro Max) is an example. [Architecture](docs/architecture.md) explains the rules.

Run `python3 tools/check.py` for all checks. It needs Python 3.11, clang, LLVM and dtc.

## License

[MPL-2.0](LICENSE), copyright JohnsonGee. Use it freely, also commercially. Changed files have to be published under the same license when they are distributed, with the copyright notice kept.

Register facts come from public kernel sources and from comparisons with the vendor firmware. No code of either was copied, and no firmware is included. This project is not affiliated with Qualcomm, Xiaomi or Apple.