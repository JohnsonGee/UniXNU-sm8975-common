# Tests

`python3 tools/check.py` runs everything:

1. License notices, allowed includes and no firmware files.
2. All of `tests/test_*.py`, several at a time.

The tests run on Linux, macOS and Windows.

## Simulated hardware

A test builds the kit for the host with the address and undefined behavior sanitizers. The program sends every
register access through a pipe to a Python model of the block (`tests/bridge.py`). The model

- raises an error for an access that the block would not survive, such as a write without a clock,
- checks the order of writes and the waits between them,
- can answer late, wrongly, or not at all.

Most tests repeat a sequence and damage one access after the other. The kit then has to report a failure, and has to
be able to stop or to start again.

`tests/test_objects.py` builds all kits for arm64e as the kernel does. They must not need any symbol from outside,
define no name twice and export only names with `art_`.

`tests/test_platform.py` compiles `dts/sm8975.dtsi` and converts it with UniXNU, which has to be in `../UniXNU` or in
`UNIXNU_DIR`. Without it this test is skipped.

## Patches

`python3 tools/native_metal.py` applies `patches/` to the pinned versions of NativeMetal and Mesa and tests the result.
It needs the network and a compiler for Mesa, so `tools/check.py` leaves it out. GitHub runs it when a patch changes.
[NativeMetal on Adreno 850](native-metal.md) says what it shows.

## What they do not show

The models were written from the same facts as the kits. They find mistakes in the logic. They cannot show that a fact
is right, that the firmware leaves the expected state, or that a phone works.

## Adding a test

Put it into the file of the kit. Change the code on purpose and see it fail before you trust it.