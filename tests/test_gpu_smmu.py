# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Reset a simulated SMMU that starts with leftovers in every register."""
import random
import unittest

from bridge import ONES, Bridge, Violation

POLLS = 5
WINDOW = 0x40000
CONTROL, LAYOUT, BANKS, WIDTHS, FAULTS, DROP_GUESTS, DROP_HOST, SYNC, SYNCING = (
    0, 0x20, 0x24, 0x28, 0x48, 0x68, 0x6c, 0x70, 0x74)
MATCH, ROUTE = 0x800, 0xc00
MATCHING, LONG_STREAMS, LONG_GUESTS = 1 << 27, 1 << 8, 1 << 15
FAULT = 2 << 16


class Smmu:
    def __init__(self, groups=32, banks=25, wide=False, pages=32, layout=MATCHING, widths=0x5522, delay=POLLS):
        rng = random.Random(groups * banks)
        self.groups, self.banks = groups, banks
        self.page = 0x10000 if wide else 0x1000
        self.first = self.page * pages
        self.fixed = {LAYOUT: layout | 0x44000000 | groups, WIDTHS: widths,
                      BANKS: wide << 31 | (pages.bit_length() - 2) << 28 | banks}
        self.routes = [rng.getrandbits(32) for _ in range(groups)]
        self.matches = [rng.getrandbits(32) | 1 << 31 for _ in range(groups)]
        self.contexts = [rng.getrandbits(32) | 1 for _ in range(banks)]
        self.context_faults = [0x1fe] * banks
        self.control, self.faults = rng.getrandbits(32) | 1, 0x80000002
        self.cached, self.dropped = True, set()
        self.syncing, self.delay = 0, delay
        self.accesses = 0
        self.dies = self.loses = None
        self.changes = []

    def check(self, condition, rule):
        if not condition and not (self.dies or self.loses):
            raise Violation(rule)

    def tick(self):
        if self.syncing:
            self.syncing -= 1
            if not self.syncing and self.dropped == {DROP_HOST, DROP_GUESTS}:
                self.cached = False

    def place(self, offset):
        """Which register of a list this is, if any."""
        if MATCH <= offset < MATCH + 4 * self.groups:
            return self.matches, (offset - MATCH) // 4
        if ROUTE <= offset < ROUTE + 4 * self.groups:
            return self.routes, (offset - ROUTE) // 4
        bank, rest = divmod(offset - self.first, self.page)
        if 0 <= bank < self.banks and rest in (0, 0x58):
            return self.context_faults if rest else self.contexts, bank
        raise Violation(f"access to {offset:x}")

    def read(self, offset):
        self.accesses += 1
        if self.dies and self.accesses >= self.dies:
            return ONES
        if offset in self.fixed:
            return self.fixed[offset]
        if offset in (CONTROL, FAULTS, SYNCING):
            return {CONTROL: self.control, FAULTS: self.faults, SYNCING: self.syncing > 0}[offset]
        values, index = self.place(offset)
        self.check(values is not self.context_faults, "read of context faults")
        return values[index]

    def write(self, offset, value):
        self.accesses += 1
        if self.dies and self.accesses >= self.dies:
            return
        self.changes.append(offset)
        if len(self.changes) == self.loses:
            return
        if offset == FAULTS:
            self.faults &= ~value
        elif offset in (DROP_HOST, DROP_GUESTS):
            self.check(not any(c & 1 for c in self.contexts), "translations dropped too early")
            self.dropped.add(offset)
        elif offset == SYNC:
            self.syncing = self.delay
        elif offset == CONTROL:
            self.check(not self.cached and self.quiet(), "translation turned on too early")
            self.control = value
        else:
            values, index = self.place(offset)
            if values is self.context_faults:
                values[index] &= ~value
            else:
                values[index] = value

    def quiet(self):
        return set(self.routes) == {FAULT} and not any(m >> 31 for m in self.matches) and \
            not any(c & 1 for c in self.contexts) and not any(self.context_faults)


class GpuSmmu(Bridge):
    source, harness = "ArtGpu/GpuSmmu.c", "gpu_smmu.c"

    def reset(self, polls=POLLS, **options):
        device = self.start(Smmu(**options))
        return device, self.call("r", polls)[0]

    def test_reset(self):
        for options in ({}, {"groups": 255, "banks": 32}, {"groups": 1, "banks": 1, "pages": 2},
                        {"wide": True, "pages": 2, "banks": 2}, {"banks": 16, "pages": 16},
                        {"layout": MATCHING | LONG_STREAMS}, {"widths": LONG_GUESTS}):
            device, result = self.reset(**options)
            self.assertEqual(result, 1, options)
            self.assertTrue(device.quiet() and not device.cached and not device.faults)
            expected = 0xc01c36 | bool(options.get("layout", 0) & LONG_STREAMS) << 3 | \
                bool(options.get("widths", 0) & LONG_GUESTS) << 31
            # What the firmware has set for memory attributes and for streams with two entries stays.
            expected |= Smmu(**options).control & 0x7f3f03c0
            self.assertEqual(device.control, expected, options)

    def test_refused_layouts(self):
        for options in ({"layout": 0}, {"groups": 0}, {"banks": 0}, {"banks": 17, "pages": 16},
                        {"wide": True, "pages": 4, "banks": 2}, {"pages": 64}):
            device, result = self.reset(**options)
            self.assertEqual((result, device.changes), (0, []), options)
        for offset in (LAYOUT, BANKS, WIDTHS):
            device = self.start(Smmu())
            device.fixed[offset] = ONES
            self.assertEqual((self.call("r", POLLS), device.changes), ([0], []))

    def test_time_limit(self):
        for polls in (POLLS, POLLS - 1):
            self.assertEqual(self.reset(polls=polls)[1], polls == POLLS)

    def test_new_fault(self):
        """A fault that stays or comes back is not hidden."""
        device = self.start(Smmu())
        device.tick = lambda: (Smmu.tick(device), setattr(device, "faults", 2))
        self.assertEqual(self.call("r", POLLS), [0])

    def test_every_failure(self):
        """No access can go wrong unnoticed if it leaves a route, a context or the policy open."""
        device, result = self.reset()
        self.assertEqual(result, 1)
        accesses, changes = device.accesses, len(device.changes)
        for point in range(1, accesses + 1):
            device = self.start(Smmu())
            device.dies = point
            self.assertEqual(self.call("r", POLLS), [0], point)
        for point in range(1, changes + 1):
            device = self.start(Smmu())
            device.loses = point
            if self.call("r", POLLS)[0]:
                # The kit cannot see the caches, and ArmSmmu4K clears the faults of a context itself.
                device.cached = False
                device.context_faults = [0]
                self.assertTrue(device.quiet() and device.control & 0x407 == 0x406 and not device.faults, point)


if __name__ == "__main__":
    unittest.main()
