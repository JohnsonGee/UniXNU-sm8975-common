# Architecture

## Layers

```text
device repository                 board facts, order of blocks, IOKit classes
        |
        v
ArtLinks  ArtGpu  ArtDisplay  ArtAudio  ArtSensor
        |
        v
ArtPower  ArtRemote  ArtCamera
        |
        v
ArtCore                           register access, pins, secure world, images
```

A kit may include only the kits that it is built on. `BUILT_ON` in `tools/check.py` is the list.
The kits are compiled into one static library together with the board code. They contain no IOKit.

## Contract of every kit

- **Access.** The owner maps the registers and passes a `struct ArtIo` with functions to read, write and
  pause, and a limit for polls. A kit never computes a virtual address.
- **State.** Each kit has one struct. It starts zeroed, is not moved and is private to the kit.
- **Order.** The header states the order of the calls. A call out of order is refused and changes nothing.
- **One owner.** The owner serializes the calls. Two owners of the same block are not supported, because
  votes, pins and the secure world are shared by the whole SoC.
- **Results.** A function returns success only after the hardware has confirmed it. Where it matters, the
  result tells apart "nothing was sent", "failed and finished" and "unknown". After an unknown result
  memory stays mapped and supplies stay on until a stop is confirmed.
- **Limits.** Every wait ends. The limits come from the vendor driver.

## What belongs to the board

Voltage ranges, which supply feeds which block, pins, memory that the device reserves, SMMU routes, cache
maintenance, interrupts, firmware files and the decision to turn something on at all.

## Sources of the register data

Each page in `docs/kits` names them. They are public documents and kernel sources, compared with the modules of
Xiaomi `OS4.0.37.0.XEOCNXM`. Differences from the vendor driver and the facts that only a running device can
show are listed there too.

## Names

`art_` for functions, `Art` for types, `ART_` for constants. Art is the code name of the chip in the vendor sources.