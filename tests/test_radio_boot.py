# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the boot kit of the radio chip against a simulated chip that fetches from simulated memory."""
import struct
import unittest

from bridge import Bridge, ONES, Violation
from radio import PIECE, firmware

OFF, ROM, RESTART, LOADER, MAIN, RUNS, FAILED = range(7)
WINDOW, SHARED = 0x40000000, 0x4000     # the shared memory as the kit sees it
MEMORY, FILE = 0x90000000, 0x90004000   # and as the chip does, with the firmware behind it
START, END = 0x88000000, 0xb0000000
BAR = 0x200000
BHI, BHIE, EVENT_BELLS, CHANNEL_BELLS = 0x1000, 0x1200, 0x1800, 0x1400
CONTROL, STATUS = 0x38, 0x48
IN_ROM, IN_LOADER, IN_FIRMWARE, CRASHED, IN_WIFI = range(5)
STATE_CHANGED, COMMAND_DONE, NOW_RUNS, BANDWIDTH = 0x20, 0x21, 0x40, 0x50
CONTEXT, EVENTS, COMMANDS = 44, 0x2c00, 0x2c40
# What only the kit's reads may touch: the serial number and the key hash stay private.
PRIVATE = {BHI + 0x40} | {BHI + 0x64 + 4*i for i in range(24)}


class Chip:
    """It raises Violation for whatever MHI does not allow. A step of the clock moves it on."""

    def __init__(self, file, **settings):
        self.file = file
        self.memory = bytearray(b"\xa5" * SHARED)
        self.reset()
        self.version = 0x40180200
        self.image_result = self.table_result = 2   # 2 for success, 3 for an error
        self.silent = set()                         # steps that never come
        self.extra = []                             # events that it reports first
        self.final = IN_FIRMWARE
        self.delay = 3
        self.accesses, self.dies_at, self.misses_at = 0, None, None
        self.fetched = []
        self.__dict__.update(settings)

    def reset(self):
        self.regs = {0x10: 0x04020080, 0x18: CHANNEL_BELLS, 0x20: EVENT_BELLS, 0x28: BHI, 0x2c: BHIE, CONTROL: 0, STATUS: 0,
                     BHI + 0x28: IN_ROM, BHI + 0x2c: 0x12345678 & 0x3fffffff, BHIE + 0x44: 0,
                     **{BHI + 0x30 + 4*i: 0xe0 + i for i in range(4)}}
        self.step, self.clock, self.until = "rom", 0, None
        self.awake = self.woken = False
        self.place, self.given = 0, None            # of the next event, and the last free one

    # Accesses of the kit

    def alive(self):
        """Count an access and return whether it reaches the chip."""
        self.accesses += 1
        return self.dies_at is None or self.accesses < self.dies_at

    def read(self, at):
        if at >= WINDOW:
            return struct.unpack_from("<I", self.memory, at - WINDOW)[0]
        if at in PRIVATE or at % 4 or at >= BAR:
            raise Violation(f"read of {at:#x}")
        if not self.alive() or self.accesses == self.misses_at:
            return ONES
        if at == 0x224:
            return self.version
        if at not in self.regs:
            raise Violation(f"read of {at:#x}")
        return self.regs[at]

    def write(self, at, value):
        if at >= WINDOW:
            self.share(at - WINDOW, value)
        elif self.alive():
            self.put(at, value)

    def share(self, at, value):
        """A write to the shared memory. Once the chip reads it only the free place of the events moves."""
        if self.step != "rom" and not (self.awake and at in (EVENTS + 36, EVENTS + 40)) and not \
                (self.step == "ready" and at in (EVENTS + 36, EVENTS + 40)):
            raise Violation(f"write to shared memory {at:#x} during {self.step}")
        struct.pack_into("<I", self.memory, at, value)

    def put(self, at, value):
        regs = self.regs
        if BHI <= at < BHI + 0x100:
            if self.step != "rom" or at - BHI not in (0x08, 0x0c, 0x10, 0x18, 0x2c):
                raise Violation(f"write to {at:#x} during {self.step}")
            regs[at] = value
            if at == BHI + 0x18:
                self.fetch_loader(value)
        elif BHIE <= at < BHIE + 0x100:
            if self.step != "loader" or at - BHIE not in (0x2c, 0x30, 0x34, 0x3c):
                raise Violation(f"write to {at:#x} during {self.step}")
            regs[at] = value
            if at == BHIE + 0x3c:
                self.fetch_firmware(value)
        elif at in (EVENT_BELLS, EVENT_BELLS + 4):
            if self.step == "ready" or self.awake:
                regs[at] = value
                if at == EVENT_BELLS:
                    self.free(regs[at + 4] << 32 | value)
            else:
                raise Violation("bell for events")
        elif at in (CHANNEL_BELLS + 8*127, CHANNEL_BELLS + 8*127 + 4):
            if not self.awake or value != (at == CHANNEL_BELLS + 8*127):
                raise Violation("wake bell")
            self.woken = at == CHANNEL_BELLS + 8*127
        elif at in (0x10, 0x58, 0x5c, 0x60, 0x64, 0x68, 0x6c, *range(0x80, 0x90, 4), *range(0x98, 0xa8, 4), CONTROL):
            if self.step != "ready":
                raise Violation(f"write to {at:#x} during {self.step}")
            if at == 0x10 and value != 0x04020080 & 0xffff | 1 << 16:
                raise Violation("number of rings")
            regs[at] = value
            if at == CONTROL:
                self.wake(value)
        else:
            raise Violation(f"write to {at:#x}")

    def tick(self):
        raise Violation("the kit has nothing to wait for")

    # What the chip fetches

    def fetch(self, address, size):
        if not size or address < START or address + size > END:
            raise Violation(f"fetch from {address:#x}")
        for base, data in ((MEMORY, self.memory), (FILE, self.file)):
            if base <= address and address + size <= base + len(data):
                return bytes(data[address - base:address - base + size])
        raise Violation(f"fetch from {address:#x}")

    def wide(self, at):
        return self.regs[at + 4] << 32 | self.regs[at]

    def fetch_loader(self, bell):
        if not bell or bell >> 30 or self.regs[BHI + 0x2c]:
            raise Violation("image bell")
        size = self.regs[BHI + 0x10]
        if self.fetch(self.wide(BHI + 0x08), size) != self.file[:min(PIECE, len(self.file))]:
            raise Violation("not the loader")
        self.step, self.until = "fetches loader", self.clock + self.delay

    def fetch_firmware(self, bell):
        if not bell or bell >> 30:
            raise Violation("table bell")
        data = self.fetch(self.wide(BHIE + 0x2c), self.regs[BHIE + 0x34])
        if len(data) % 16:
            raise Violation("table size")
        self.fetched = [self.fetch(*struct.unpack_from("<2Q", data, at)) for at in range(0, len(data), 16)]
        if any(len(piece) != PIECE for piece in self.fetched[:-1]):
            raise Violation("size of a piece")
        self.step, self.until = "fetches firmware", self.clock + self.delay

    def context(self, base, index):
        return struct.unpack("<3I4Q", self.fetch(base + CONTEXT*index, CONTEXT))

    def wake(self, value):
        if value != 2 << 8:
            raise Violation("state")
        if [self.wide(at) for at in (0x80, 0x98, 0x88, 0xa0)] != [START, START, END, END]:
            raise Violation("limits")
        for i in range(self.regs[0x10] & 0xff):
            if any(self.context(self.wide(0x58), i)):
                raise Violation("a channel is not disabled")
        moderation, kind, vector, base, length, read, write = self.context(self.wide(0x60), 0)
        if (moderation, kind, vector, length, read) != (0, 1, 0, 512, base) or base % 512 or write != base + 496:
            raise Violation("event ring")
        self.ring = base
        if self.given != write:
            raise Violation("no room for events")
        *_, base, length, read, write = self.context(self.wide(0x68), 0)
        if length != 2048 or base % length or read != base or write != base:
            raise Violation("command ring")
        self.fetch(base, length)
        self.step, self.until = "wakes", self.clock + self.delay

    def free(self, address):
        if address % 16 or not MEMORY <= address < MEMORY + SHARED:
            raise Violation("event bell")
        self.given = address

    def report(self, kind, what, place=None):
        if self.ring + self.place == self.given:
            raise Violation("the event ring is full")
        struct.pack_into("<Q2I", self.memory, self.ring - MEMORY + self.place, 0, what << 24, kind << 16)
        self.place = (self.place + 16) % 512
        struct.pack_into("<Q", self.memory, EVENTS + 28, self.ring + self.place if place is None else place)

    # The clock

    def advance(self):
        self.clock += 1
        if self.until is None or self.clock < self.until or self.step in self.silent:
            return
        self.until = self.clock + self.delay
        if self.step == "fetches loader":
            self.regs[BHI + 0x2c] = self.image_result << 30
            self.step = "restarts" if self.image_result == 2 else "rom"
            self.regs[CONTROL] = 2
            if self.step == "rom":
                self.until = None
        elif self.step == "restarts":
            # The reset ends before the loader is ready.
            self.regs[BHI + 0x28] = IN_LOADER
            self.regs[CONTROL], self.step = 0, "nearly"
        elif self.step == "nearly":
            self.regs[STATUS], self.step, self.until = 1 << 8 | 1, "ready", None
        elif self.step == "wakes":
            self.awake = True
            self.regs[STATUS] = 2 << 8 | 1
            for kind, what in self.extra:
                self.report(kind, what)
            self.report(STATE_CHANGED, 2)
            self.step = "asks"
        elif self.step == "asks":
            self.report(NOW_RUNS, IN_LOADER)
            self.step, self.until = "loader", None
        elif self.step == "fetches firmware":
            self.regs[BHIE + 0x44] = self.table_result << 30 | 1
            self.step = "starts" if self.table_result == 2 else "loader"
            if self.step == "loader":
                self.until = None
        elif self.step == "starts":
            self.regs[BHI + 0x28] = self.final
            self.report(NOW_RUNS, self.final)
            self.step, self.until = "runs", None


class RadioBoot(Bridge):
    source, harness = "ArtLinks/RadioBoot.c", "radio_boot.c"
    files = {two: firmware(two) for two in (True, False)}

    def chip(self, two=True, **settings):
        """Every chip gets a kit without power. The process stays."""
        if self.kit is None:
            self.start(None)
        self.device = Chip(self.files[two], **settings)
        self.main = PIECE if two else 0
        self.call("z")
        return self.device

    def hand_over(self, memory=MEMORY, start=START, end=END, file=FILE, window=BAR, size=None, loader=PIECE, main=None):
        size = len(self.device.file) if size is None else size
        main = self.main if main is None else main
        halves = [half for value in (memory, start, end, file) for half in (value >> 32, value & ONES)]
        return self.call("b", *halves, window, size, loader, main)

    def boot(self, **arguments):
        ok, stage = self.hand_over(**arguments)
        self.assertEqual(stage, ROM if ok else OFF)
        return bool(ok)

    def run_to(self, *wanted, limit=100):
        """The stages until one of these, or until nothing has changed for too long."""
        seen = []
        for _ in range(limit):
            stage = self.call("s")[0]
            if not seen or seen[-1] != stage:
                seen.append(stage)
            if stage in wanted:
                break
            self.device.advance()
        return seen

    def test_start(self):
        for two in (True, False):
            for final in (IN_FIRMWARE, IN_WIFI):
                chip = self.chip(two, final=final)
                self.assertTrue(self.boot())
                self.assertEqual(self.run_to(RUNS, FAILED), [ROM, RESTART, LOADER, MAIN, RUNS])
                self.assertEqual(b"".join(chip.fetched), chip.file[self.main:])
                self.assertTrue(chip.woken)
                self.assertEqual(self.call("s")[0], RUNS)
                self.assertEqual(self.hand_over(), [0, RUNS])     # it is not waiting any more

    def test_slow_and_quick(self):
        for delay in (1, 30):
            self.chip(delay=delay)
            self.assertTrue(self.boot())
            self.assertEqual(self.run_to(RUNS, FAILED, limit=300)[-1], RUNS)

    def test_version(self):
        self.chip(version=0x40180213)
        self.assertEqual(self.call("c"), [1, 4, 0x18, 2, 0x13])
        self.chip(version=0xffe1f2a5)   # the upper half of the major version is something else
        self.assertEqual(self.call("c"), [1, 15, 0xfe1, 2, 0xa5])
        for nothing in (0, ONES):
            self.chip(version=nothing)
            self.assertEqual(self.call("c")[0], 0)

    def refused(self, **arguments):
        self.assertFalse(self.boot(**arguments))
        self.assertEqual(self.device.step, "rom")
        self.assertEqual(self.device.memory, b"\xa5" * SHARED)

    def test_wrong_ranges(self):
        """Nothing is written for memory that the chip may not reach."""
        self.chip()
        size = len(self.device.file)
        for arguments in (dict(memory=MEMORY + 0x800), dict(file=FILE + 0x200), dict(memory=START - 0x1000), dict(end=FILE),
                          dict(end=FILE + size - 1), dict(start=FILE), dict(file=MEMORY), dict(file=MEMORY + 0x3000),
                          dict(memory=FILE + size // 0x1000 * 0x1000), dict(file=END), dict(file=END + 0x1000),
                          dict(memory=END - 0x3000), dict(memory=(1 << 64) - 0x1000), dict(file=(1 << 64) - 0x1000),
                          dict(start=END, end=START), dict(window=0x200), dict(window=BHIE + 0xfc), dict(loader=0),
                          dict(loader=size + 1), dict(main=size), dict(main=size + 1), dict(size=0),
                          dict(size=0x2000001, main=0, file=START, memory=END - 0x4000)):
            with self.subTest(**arguments):
                self.refused(**arguments)
        self.assertEqual(self.device.accesses, 3)     # to find that one window ends too early
        self.assertTrue(self.boot(start=MEMORY, end=FILE + size))

    def test_not_waiting(self):
        """A chip that is not fresh, has no sane places or does not answer is left alone."""
        for at, values in ((BHI + 0x28, (IN_LOADER, IN_FIRMWARE, CRASHED, 6, ONES)), (STATUS, (0xff04, 4, ONES)),
                           (0x28, (0, ONES, BAR, BAR - 0xfc, 0x1002)), (0x2c, (0, ONES, BAR - 4)), (0x20, (0, ONES, BAR - 4)),
                           (0x18, (0, ONES, BAR - 0x3fc))):
            for value in values:
                with self.subTest(at=at, value=value):
                    chip = self.chip()
                    chip.regs[at] = value
                    if at == 0x28 and value == 0x1002:
                        chip.regs[value + 0x28] = IN_ROM
                    self.refused()

    def test_refusals(self):
        for changes, last in ((dict(image_result=3), ROM), (dict(image_result=1), ROM), (dict(table_result=3), MAIN),
                              (dict(table_result=1), MAIN), (dict(final=CRASHED), MAIN)):
            with self.subTest(**changes):
                self.chip(**changes)
                self.assertTrue(self.boot())
                self.assertEqual(self.run_to(RUNS, FAILED)[-1], FAILED)
                # It stays like this.
                self.assertEqual(self.call("s"), [FAILED, last, 0xe0, 0xe1, 0xe2, 0xe3])
                self.assertEqual(self.hand_over(), [0, FAILED])

    def test_silence(self):
        """A step that never comes leaves the stage as it is, for the owner to give up."""
        for silent, last in (("fetches loader", ROM), ("restarts", RESTART), ("nearly", RESTART), ("wakes", LOADER),
                             ("asks", LOADER), ("fetches firmware", MAIN), ("starts", MAIN)):
            with self.subTest(silent):
                self.chip(silent={silent})
                self.assertTrue(self.boot())
                self.assertEqual(self.run_to(RUNS, FAILED)[-1], last)

    def test_system_error(self):
        """The chip reports an error at any stage, also when the firmware runs."""
        for stage in (ROM, RESTART, LOADER, MAIN, RUNS):
            chip = self.chip()
            self.assertTrue(self.boot())
            self.assertEqual(self.run_to(stage)[-1], stage)
            chip.regs[STATUS] |= 0xff << 8 | 4
            self.assertEqual(self.call("s")[:2], [FAILED, stage])
        for kind, what in ((STATE_CHANGED, 0xff), (NOW_RUNS, CRASHED), (NOW_RUNS, 9)):
            chip = self.chip()
            self.assertTrue(self.boot())
            self.run_to(RUNS)
            chip.report(kind, what)
            self.assertEqual(self.call("s")[:2], [FAILED, RUNS])

    def test_events(self):
        """Other events are passed over, and the ring goes round."""
        chip = self.chip(extra=[(BANDWIDTH, 1), (COMMAND_DONE, 1), (STATE_CHANGED, 3)])
        self.assertTrue(self.boot())
        self.assertEqual(self.run_to(RUNS, FAILED)[-1], RUNS)
        for count in (31, 1, 30, 31, 7, 31):
            for _ in range(count):
                chip.report(BANDWIDTH, 1)
            self.assertEqual(self.call("s")[0], RUNS)
            last = struct.unpack_from("<Q", chip.memory, EVENTS + 36)[0]
            self.assertEqual((last, chip.given), (chip.ring + (chip.place - 16) % 512,) * 2)

    def test_wrong_place(self):
        """The chip writes the place of its next event itself, so it is checked."""
        for place in (0, 0x3200 + MEMORY - 16, 0x3400 + MEMORY, 0x3208 + MEMORY, 0x3210 + MEMORY + (1 << 32), (1 << 64) - 1):
            chip = self.chip()
            self.assertTrue(self.boot())
            self.run_to(RUNS)
            chip.report(BANDWIDTH, 0, place)
            with self.subTest(place):
                self.assertEqual(self.call("s")[:2], [FAILED, RUNS])

    def accesses(self):
        chip = self.chip(delay=1)
        self.assertTrue(self.boot())
        self.assertEqual(self.run_to(RUNS)[-1], RUNS)
        return chip.accesses

    def test_dead_link(self):
        """From any access on nothing reaches the chip any more. That is never taken for a success."""
        for at in range(1, self.accesses() + 1):
            self.chip(delay=1, dies_at=at)
            if self.boot():
                self.assertNotEqual(self.run_to(RUNS, FAILED, limit=12)[-1], RUNS, at)

    def test_lost_read(self):
        """One read gets no answer. The start is refused or goes on as if nothing had happened."""
        results = []
        for at in range(1, self.accesses() + 1):
            self.chip(delay=1, misses_at=at)
            results.append(self.run_to(RUNS, FAILED, limit=30)[-1] if self.boot() else OFF)
        self.assertEqual(set(results), {OFF, RUNS})
        self.assertEqual(results.count(OFF), 6)


if __name__ == "__main__":
    unittest.main()
