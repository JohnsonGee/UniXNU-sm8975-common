# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Set up a simulated Adreno 850 and compare every write with the vendor driver."""
import hashlib
import struct
import unittest

from bridge import ONES, Bridge, Violation

POLLS = 4
PIPE, SLICES, FUSES, GATING_HOLD, GATING_START, GATING_STATE = (w * 4 for w in (0x81c, 0x27887, 0x27c00, 0x9a, 0x9c, 0x9f))
RANGES = [(0x850 + i) * 4 for i in range(0x40) if i < 56 or i == 0x3f]
GMU = 0x1f000 * 4    # from here on the pipe does not matter

# Pipe, register and value of every write in the order of gen8_enable_ahb_timeout_detection and gen8_start of msm_kgsl.ko,
# with its instructions interpreted. The system cache and the counter of BCL are left out, and
# the range of protected video is empty.
# SHA-256 31ba80f011f33c9af9ccababfbac8ce49bb45d36d7b3dec3fae1475c87349dd0
VENDOR = {0xf: "57133888976c04f1b9444e9b727a16f09cae11739a681c97119531a8de278b3b",
          0: "12865c2457999751f63f858b9624ddd33602f6b1b664b1da79537ba5a580edb9"}
RECORDED = "3a33fddd19cce678a47e099d4129fbc9c1c8ffc8f41167746658724b33304844"


class Gpu:
    def __init__(self, slices=7, fuses=0xf, delay=POLLS):
        self.r = {(0, SLICES): slices, (0, FUSES): fuses}
        self.pipe, self.writes = None, []
        self.accesses, self.dies = 0, None
        self.delay, self.gating = delay, None

    def bank(self, offset):
        return 0 if offset >= GMU or not self.pipe else self.pipe >> 12 & 7

    def tick(self):
        if self.gating:
            self.gating -= 1

    def gone(self):
        self.accesses += 1
        return bool(self.dies) and self.accesses >= self.dies

    def read(self, offset):
        if self.gone():
            return ONES
        if offset in RANGES and self.bank(offset):
            raise Violation("range read through one pipe")
        if offset == GATING_STATE:
            return self.gating == 0
        # A register that was never written has some other value.
        return self.r.get((self.bank(offset), offset), self.r.get((0, offset), offset ^ 0xa5000000))

    def write(self, offset, value):
        if self.gone():
            return
        if offset % 4:
            raise Violation("alignment")
        if offset == PIPE:
            if value >> 23 or value & 0xfff:
                raise Violation("pipe")
            self.pipe = value
            return
        if self.pipe is None and not offset >= GMU:
            raise Violation("register without a pipe")
        if offset == GATING_START:
            self.gating = self.delay
        if offset == 0x1fc40 * 4:
            if (value ^ offset ^ 0xa5000000) >> 8:
                raise Violation("counters of somebody else")
            value &= 0xff
        self.writes.append((self.pipe if offset < GMU else 0, offset // 4, value))
        self.r[self.bank(offset), offset] = value


def digest(numbers):
    return hashlib.sha256(struct.pack(f"<{len(numbers)}I", *numbers)).hexdigest()


class GpuSetup(Bridge):
    source, harness = "ArtGpu/GpuSetup.c", "gpu_setup.c"

    def configure(self, polls=POLLS, **options):
        device = self.start(Gpu(**options))
        return device, self.call("c", polls)

    def test_writes(self):
        for fuses, expected in VENDOR.items():
            device, result = self.configure(fuses=fuses)
            self.assertEqual(result, [1, 7, 18 << 20, bool(fuses)])
            self.assertEqual(digest(sum(device.writes, ())), expected)
            self.assertEqual(device.pipe, 0)

    def test_slices(self):
        for slices in range(1, 16):
            device, result = self.configure(slices=0xf0 | slices, fuses=2)
            self.assertEqual(result, [1, slices, slices.bit_count() * 6 << 20, 1])
            # Registers of all pipes are used through the first slice that exists.
            first = (slices & -slices).bit_length() - 1
            self.assertEqual(device.pipe, first << 16)
            self.assertEqual({p for p, r, _ in device.writes if r == 0xe08}, {first << 16})
        for slices in (0, 0xf0, ONES):
            device, result = self.configure(slices=slices)
            self.assertEqual((result, device.writes), ([0], []))
        device, result = self.configure(fuses=ONES)
        self.assertEqual((result, device.writes), ([0], []))

    def test_protection(self):
        """A range that is missing anywhere ends the setup."""
        for pipe, offset in [(0, r) for r in RANGES] + [(p, r * 4) for p in (1, 2, 3) for r in (0x84e, 0x8af)]:
            device = self.start(Gpu())
            write = device.write

            def lose(at, value):
                if (device.bank(at), at) != (pipe, offset):
                    write(at, value)
            device.write = lose
            self.assertEqual(self.call("c", POLLS), [0], (pipe, hex(offset // 4)))
        # LPAC does not exist without its fuse.
        device = self.start(Gpu(fuses=0))
        self.assertEqual(self.call("c", POLLS)[0], 1)
        self.assertNotIn((3, 0x84e * 4), device.r)

    def test_gating(self):
        device, result = self.configure(polls=POLLS - 1)
        self.assertEqual(result, [0])
        self.assertEqual(device.r[0, GATING_HOLD], 1)
        device, _ = self.configure()
        self.assertEqual(device.r[0, GATING_HOLD], 0)

    def test_every_access(self):
        """The GPU stops to answer at any time. Only the last writes can go missing."""
        device, _ = self.configure()
        for point in range(1, device.accesses):
            device = self.start(Gpu())
            device.dies = point
            self.assertEqual(self.call("c", POLLS), [0], point)

    def test_list(self):
        for slices in (7, 6, 8):
            device, _ = self.configure(slices=slices)
            count = len(device.writes)
            ok, *words = self.call("l")
            self.assertEqual((ok, device.writes[count:]), (1, [(1 << 12, 0x8e09, 0x12000000)]))
            self.assertEqual(words[:4], [0, 0, 0, 74 | 50 << 8 | 67 << 16])
            first = device.pipe
            pairs, triples = words[4:4 + 2 * 124], words[4 + 2 * 124:]
            for register, value in zip(pairs[::2], pairs[1::2]):
                device.pipe = first
                self.assertEqual(value, device.read(register * 4), hex(register))
            for pipe, register, value in zip(triples[::3], triples[1::3], triples[2::3]):
                device.pipe = pipe | first
                self.assertEqual(value, device.read(register * 4), (pipe, hex(register)))
            order = pairs[::2] + [v for i, v in enumerate(triples) if i % 3 != 2]
            self.assertEqual(digest(order), RECORDED)


if __name__ == "__main__":
    unittest.main()
