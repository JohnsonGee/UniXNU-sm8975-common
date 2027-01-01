# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the camera PHY kit against a simulated PHY and the switch of the always-on path."""
import hashlib
import itertools
import json
import random
import unittest

from bridge import ONES, Bridge, Violation

POLLS = 4
RESET, RELEASE, LANES, REFERENCE, TOP, CLOCK = 0x1000, 0x10a0, 0x1014, 0x1184, 0x10000, 0x20000
COMMON = {0x1084, 0x108c, 0x101c, 0x1018}
MASKS = range(0x102c, 0x1058, 4)
SWITCHES = TOP + 0x1e0, TOP + 0x1e4
# Highest symbol rate of each C-PHY timing in millions, at 2.28 bits each.
SYMBOLS = [80, 100, 200, 300, 350, 400, 500, 600, 700, 800, 900, 1000, 1200, 1500, 1700, 2000, 2100, 2350, 2500, 2600,
           2800, 3000, 3300, 3500, 4000, 4500, 5000, 5500, 6000]
# SHA-256 of all writes of a start with the rests after them, sorted by register
# and for each register in the order of the writes. They were calculated from the
# tables of the camera.ko module in Madrid OS4.0.37.0.XEOCNXM: four lanes of
# D-PHY, and three trios of C-PHY at all 29 rates for both revisions.
DPHY = "e03f42d77537535971335b70a2dfc2ac6a9371cb443be0b87b10e9261da87a69"
CPHY = {False: "52c81fd7ffdd91b1fbdfa9bae2490230b1e00d38f40c88b8e0e0553bf816ef31",
        True: "1374f16b913c3c421417d2c3767046234daf134675bd5ae318e879f98667f9a3"}
TRIOS = 1, 3, 0x210


def digest(starts):
    return hashlib.sha256(json.dumps([sorted(writes, key=lambda w: w[0]) for writes in starts]).encode()).hexdigest()


class Phy:
    def __init__(self, running=False):
        # What an earlier owner left behind.
        self.registers = {RESET: 2, LANES: 0xff} if running else {}
        self.writes = []         # since the last reset, with the rest after each
        self.left = {}           # registers before that reset
        self.rested = 0          # since the last write
        self.held = False        # in reset for long enough
        self.reference = None    # polls until the reference is up
        self.delay = 1           # the same after a reset, or None for never
        self.up = running
        self.seen = False        # the kit has seen the reference after the reset
        self.switches = dict.fromkeys(SWITCHES, 0xa5a5_a4a4)
        self.accesses = 0
        self.fault = None        # number of an access that reads all ones or is lost
        self.stays = self.dead = False
        self.stuck = None        # register and bits that do not follow a write
        self.log = []

    @property
    def running(self):
        return self.registers.get(RESET) in (2, 0xe)

    def damaged(self, offset, write):
        self.log.append((offset, write))
        self.accesses += 1
        if self.accesses == self.fault:
            self.dead = self.stays
            return True
        return self.dead

    def tick(self):
        if self.reference is not None:
            self.reference -= 1
            if self.reference <= 0:
                self.reference, self.up = None, True

    def read(self, offset):
        if self.damaged(offset, False):
            return ONES
        flip = self.stuck[1] if self.stuck and self.stuck[0] == offset else 0
        if offset in self.switches:
            return self.switches[offset] ^ flip
        if offset == REFERENCE:
            self.seen |= self.up
            return 0x12 | self.up << 7
        if offset == LANES:
            return self.registers.get(LANES, 0) ^ flip
        raise Violation(f"read of {offset:#x}")

    def write(self, offset, value):
        if offset == CLOCK:
            self.rested += value
            if self.writes:
                self.writes[-1][2] += value
            self.held |= self.registers.get(RESET) == 1 and self.rested >= 20
            return
        if self.damaged(offset, True):
            return
        if offset in self.switches:
            if (value ^ self.switches[offset]) & ~0x101:
                raise Violation("change of a bit that has to be kept")
            self.switches[offset] = value
            return
        self.rested = 0
        if offset == RESET:
            self.reset(value)
        elif value and not (self.held and self.seen) and self.fault is None:
            raise Violation(f"write of {offset:#x} outside of a reset")
        elif offset not in (LANES, RELEASE, *MASKS, *COMMON):
            self.lane(offset)
        self.registers[offset] = value
        self.writes.append([offset, value, 0])

    def reset(self, value):
        if value == 1:
            self.held = self.seen = self.up = False
            self.left = self.registers
            self.reference = self.delay
            if self.delay == 0:
                self.up, self.reference = True, None
            self.registers, self.writes = {LANES: self.registers.get(LANES, 0)}, []
            return
        cphy = bool(self.registers.get(LANES, 0) & 0x2a)
        ready = self.registers.get(RELEASE) == (0x40 if cphy else None) and self.registers.get(MASKS[-1])
        if value != (0xe if cphy else 2) or not (self.held and ready) and self.fault is None:
            raise Violation(f"early or wrong release {value:#x}")

    def lane(self, offset):
        lanes = self.registers[LANES]
        index, rest = divmod(offset, 0x400)
        trio = 0x200 <= offset and rest >= 0x200
        enabled = lanes >> 7 if offset >= 0xe00 else lanes >> 2*index + trio & 1
        if offset >= 0x1000 or not enabled or rest % 0x200 > 0x110:
            raise Violation(f"write of {offset:#x} with lanes {lanes:#x}")


class CsiphyTest(Bridge):
    source, harness = "ArtCamera/Csiphy.c", "csiphy.c"

    def attach(self, **arguments):
        # One process serves all devices of a test, because the kit has no state.
        self.device = Phy(**arguments) if self.kit else self.start(Phy(**arguments))
        return self.device

    def run_phy(self, source=2, cphy=0, lanes=4, order=0x3210, kbps=0, settle=0):
        ok, = self.call("s", POLLS, source, cphy, lanes, order, kbps, settle)
        if ok:
            self.assertTrue(self.device.up)
        return ok

    def stop_phy(self):
        ok, = self.call("x", POLLS)
        if ok:
            self.assertEqual(self.device.registers.get(LANES, 0), 0)
        return ok

    def stopped(self):
        device = self.device
        return device.held and {device.left.get(offset) for offset in (LANES, *MASKS, *COMMON)} == {0}

    def test_dphy(self):
        for source in range(6):
            for running in (False, True):
                device = self.attach(running=running)
                self.assertEqual(self.run_phy(source), 1)
                self.assertEqual(digest([device.writes]), DPHY)
                self.assertEqual(self.stop_phy(), 1)
                self.assertTrue(self.stopped())

    def test_cphy(self):
        for source in range(6):
            # The lowest and the highest rate of each timing.
            for rates in ([2280*s + 1 for s in [0, *SYMBOLS[:-1]]], [2280*s for s in SYMBOLS]):
                starts = []
                for rate in rates:
                    device = self.attach()
                    self.assertEqual(self.run_phy(source, *TRIOS, rate), 1)
                    starts.append(device.writes)
                self.assertEqual(digest(starts), CPHY[source in (1, 3)])
            self.assertEqual(self.stop_phy(), 1)
            self.assertTrue(self.stopped())
        before = device.accesses
        self.assertEqual(self.run_phy(1, *TRIOS, 6000*2280 + 1), 0)
        self.assertEqual(device.accesses, before)

    def test_lanes(self):
        """The order names the lanes that are set up. All others stay untouched."""
        full = self.attach()
        self.run_phy()
        four = full.registers
        for lanes in range(1, 5):
            for order in itertools.permutations(range(4), lanes):
                device = self.attach()
                # Without lane 0 the vendor driver takes lane 3 as the clock.
                self.assertEqual(self.run_phy(lanes=lanes, order=sum(l << 4*i for i, l in enumerate(order))),
                                 0 in order)
                if 0 not in order:
                    self.assertEqual(device.accesses, 0)
                    continue
                used = {0xe00, *(0x400*l for l in order)}
                self.assertEqual(device.registers[LANES], 1 << 7 | sum(1 << 2*l for l in order))
                self.assertEqual(device.registers, {LANES: device.registers[LANES], **{
                    o: v for o, v in four.items() if o != LANES and (o >= 0x1000 or o & 0xe00 in used)}})
        full = self.attach()
        self.run_phy(3, *TRIOS, 7880000)
        three = full.registers
        for lanes in range(1, 4):
            for order in itertools.permutations(range(3), lanes):
                device = self.attach()
                self.assertEqual(self.run_phy(3, 1, lanes, sum(l << 4*i for i, l in enumerate(order)), 7880000), 1)
                used = {0x200 + 0x400*l for l in order}
                self.assertEqual(device.registers, {LANES: sum(2 << 2*l for l in order), **{
                    o: v for o, v in three.items() if o != LANES and (o >= 0x1000 or o & 0xe00 in used)}})

    def test_settle(self):
        for settle in (1, 25, 42, 255):
            device = self.attach()
            self.assertEqual(self.run_phy(settle=settle), 1)
            self.assertEqual([device.registers[l + 8] for l in (0, 0x400, 0x800, 0xc00, 0xe00)], [settle]*5)
            for write in device.writes:
                if write[0] in (8, 0x408, 0x808, 0xc08, 0xe08):
                    write[1] = 25
            self.assertEqual(digest([device.writes]), DPHY)
        for settle in (1, 0x21f, 0xffff):
            device = self.attach()
            self.assertEqual(self.run_phy(3, *TRIOS, 7880000, settle), 1)
            self.assertEqual([device.registers[l + 8] << 8 | device.registers[l + 0xc] for l in (0x200, 0x600, 0xa00)],
                             [settle]*3)

    def test_reference(self):
        for delay in (0, 1, POLLS):
            device = self.attach()
            device.delay = delay
            self.assertEqual(self.run_phy(), 1)
        for delay in (POLLS + 1, None):
            device = self.attach()
            device.delay = delay
            self.assertEqual(self.run_phy(), 0)
            self.assertEqual({*device.registers} - {LANES}, {RESET})
            # Stopping does not need the reference, and the next start may work.
            self.assertEqual(self.stop_phy(), 1)
            device.delay = 1
            self.assertEqual(self.run_phy(), 1)
        # It fails while the lanes are set up.
        device = self.attach()
        original = device.write

        def write(offset, value):
            original(offset, value)
            if (offset, value) == (RESET, 2):
                device.up = False
        device.write = write
        self.assertEqual(self.run_phy(), 0)

    def test_repeat(self):
        rng = random.Random(1)
        device = self.attach()
        for _ in range(40):
            if rng.random() < 0.3:
                self.assertEqual(self.stop_phy(), 1)
                self.assertTrue(self.stopped())
            elif rng.random() < 0.5:
                self.assertEqual(self.run_phy(), 1)
                self.assertEqual(digest([device.writes]), DPHY)
            else:
                self.assertEqual(self.run_phy(3, *TRIOS, 7880000), 1)
                self.assertEqual(device.registers[LANES], 0x2a)

    def test_failed_accesses(self):
        """Every access fails once and then works again or stays dead."""
        for link in ((2, 0, 4, 0x3210, 0), (3, *TRIOS, 7880000)):
            device = self.attach()
            self.assertEqual(self.run_phy(*link), 1)
            good, started = device.registers.copy(), device.accesses
            self.assertEqual(self.stop_phy(), 1)
            for stays in (False, True):
                for fault in range(1, device.accesses + 1):
                    offset, write = device.log[fault - 1]
                    with self.subTest(stays=stays, access=(hex(offset), write)):
                        other = self.attach()
                        other.fault, other.stays = fault, stays
                        ok = self.run_phy(*link)
                        if stays and fault <= started:
                            self.assertEqual(ok, 0)
                        elif fault <= started:
                            # Lanes and reference are checked. One lost setting goes unnoticed.
                            self.assertEqual(ok and other.registers[LANES], ok and good[LANES])
                            if ok and write:
                                self.assertNotIn(offset, (LANES, REFERENCE))
                                self.assertLessEqual({o for o in good if other.registers.get(o) != good[o]}, {offset})
                        stopped = self.stop_phy()
                        if stays:
                            self.assertEqual(stopped, 0)
                        other.fault, other.dead = None, False
                        self.assertEqual(self.stop_phy(), 1)
                        self.assertTrue(self.stopped())
                        self.assertEqual(self.run_phy(*link), 1)
                        self.assertEqual(other.registers, good)

    def test_stuck_lanes(self):
        for bit in range(32):
            device = self.attach()
            device.stuck = LANES, 1 << bit
            self.assertEqual((self.run_phy(), self.stop_phy()), (0, 0))
            device.stuck = None
            self.assertEqual((self.stop_phy(), self.run_phy()), (1, 1))

    def test_path(self):
        device = self.attach()
        for camera, offset in enumerate(SWITCHES):
            untouched = device.switches[SWITCHES[1 - camera]]
            for parts in (1, 0x100, 0x101):
                for other in (0x7fff_fefe, 0, 0x1234_5678 & ~0x101):
                    device.switches[offset] = other | 0x101
                    for on, want in ((0, other | 0x101 & ~parts), (0, other | 0x101 & ~parts), (1, other | 0x101)):
                        self.assertEqual(self.call("m", POLLS, camera, parts, on), [1])
                        self.assertEqual(device.switches[offset], want)
                self.assertEqual(device.switches[SWITCHES[1 - camera]], untouched)
                for bit in (0, 8):
                    device.stuck = offset, parts & 1 << bit
                    self.assertEqual(self.call("m", POLLS, camera, parts, 0), [not parts & 1 << bit])
                    device.stuck = None
        for stays in (False, True):
            for fault in (1, 2, 3):
                device = self.attach()
                device.switches[SWITCHES[0]] = 0x5601
                device.fault, device.stays = fault, stays
                # Only the check after the write is repeated.
                self.assertEqual(self.call("m", POLLS, 0, 1, 0), [fault == 3 and not stays])
                # All ones are never written back.
                self.assertIn(device.switches[SWITCHES[0]], (0x5600, 0x5601))
                device.fault, device.dead = None, False
                self.assertEqual(self.call("m", POLLS, 0, 1, 0), [1])
                self.assertEqual(device.switches[SWITCHES[0]], 0x5600)


if __name__ == "__main__":
    unittest.main()
