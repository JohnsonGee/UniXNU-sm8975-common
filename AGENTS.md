# Working on the SM8975 kits

For coding agents and for people who change code here. A kit drives one part of the chip and knows nothing about the
phone around it. [docs/architecture.md](docs/architecture.md) has the contract that all kits share.

## Find your way

```text
kits/Art*/           code, with the order of the calls in each header
docs/kits/           sources of the register data and what is still unknown
tests/               models of the hardware, see docs/testing.md
dts/, soc.toml       what UniXNU reads about the chip
patches/             NativeMetal and Mesa for Adreno 850, see docs/native-metal.md
docs/roadmap.md      open tasks
```

Pins, rails, voltages, panels and memory of a phone belong to its device repository, such as
[UniXNU-madrid](https://github.com/JohnsonGee/UniXNU-madrid).

## How to change things

**A register value.** Name its source in the page of the kit: a public document, public kernel source, or a comparison
with the vendor module. Take the fact, never the code.

**A sequence.** Change the model in `tests/` first, so that the old code fails. Then change the kit.

**A new kit.** Add it to `BUILT_ON` in `tools/check.py` with the kits that it may include. Keep its state in a struct of
the caller. It may not allocate, keep globals or call a library.

**A patch.** Run `python3 tools/native_metal.py`. It applies the patches to the pinned sources and compares both GPUs.

**A failure.** Return it. Do not repeat a step that may have taken effect, and do not report success that the hardware
did not confirm.

## Hard limits

- No firmware, vendor module, decompiled code or phone dump in a commit.
- No claim about a real device without its model, release, command and log.

Run `python3 tools/check.py` before every commit.
