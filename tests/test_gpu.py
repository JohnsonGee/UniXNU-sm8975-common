# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Start a simulated command processor of Adreno 850 and let it run commands."""
import random
import unittest

from bridge import ONES, Bridge, Violation
from test_gpu_setup import Gpu

POLLS = 200
RING_WORDS = 0x2000
RING_COPY, SHARED_COPY, STORE, STORE_VALUE = 0x100000, 0x200000, 0x300000, 0x300004
RING, SHARED, SQE, AQE = 0x1fffff000, 0x1ffff0000, 0x120000000, 0x120030000
POSITION, FRONT_POSITION, FRONT_DONE, DONE = range(0x200, 0x204)
CLEAR, MASK, INTERRUPTS, MISSING, MISSING_MASK, READ, WRITTEN, RUN, POWER, FENCE = (
    w * 4 for w in (0x61, 0x62, 0x6a, 0x71, 0x72, 0x806, 0x807, 0x815, 0x23b0c, 0x23b13))
BACK, FRONT, BOTH = 1, 2, 3
HANG, UNKNOWN = 0x666000, 0x777000     # buffers with a defect

# gen8_rb_start
VENDOR_START = [0x70970001, 0x08000000, 0x70c80007, 0x14b, 3, 0x20000000, 2, SHARED & ONES, SHARED >> 32, 1 << 31,
                0x70e60001, 0]
# gen8_ringbuffer_addcmds and gen8_ringbuffer_submitcmd for two buffers. The vendor driver uses a
# submission of its own for the clean state, marks the parts with packets that do nothing, keeps
# the number also per context and stores it once before the commands. The wait for the number
# before, in the second line, comes from the A840 port of UniXNU and from Linux.
VENDOR_COMMANDS = [int(w, 16) for w in """
    70970001 3  70e50001 101  70970001 1
    70940004 0 ffff080c 1 0
    70970001 80000003  701f0001 f  70970001 80000001
    70970001 3  70460001 26  70970001 80000001
    48044901 1  4805e801 1  70bc8006 3 19f 0 1 1 0  70460001 31
    70970001 3  70e50001 d
    70bf8003 89abcd00 12 1234  70bf8003 2000 0 fffff
    70e50001 e  70970001 1  70460001 18  70460001 19
    70970001 2  70460004 08000031 ffff0808 1 1
    70970001 1  70940004 0 ffff0808 1 1
    70460004 88000031 ffff080c 1 1
    70970001 3  70e50001 100  70970001 1""".split()]


class Processor(Gpu):
    """Both threads read the whole ring and meet only where the packets say so."""

    def __init__(self, seed=1, steps=8, **options):
        super().__init__(**options)
        self.random, self.steps = random.Random(seed), steps
        self.ring, self.shared, self.stores = [0xdeadbeef] * RING_WORDS, [0] * 0x400, []
        self.end, self.at = 0, {BACK: 0, FRONT: 0}
        self.meetings = {BACK: 0, FRONT: 0}
        self.runs = {BACK: [], FRONT: []}
        self.done = []            # the number and what both threads had run by then
        self.threads = {}
        self.clean, self.marked = {}, {}
        self.ready = self.zap = self.open = False
        self.status = self.unknown = self.missing = 0
        self.drops = 0            # writes to come that the GPU does not take
        self.dropped = False
        self.hang_in = None
        self.events, self.time = [], 0     # what is not done yet, in order
        self.works_on = False     # busy without any packet
        self.late = False         # the sorting thread runs only while the other one waits for it
        self.waits = False

    # Registers

    def setting(self, word, pipe=0):
        return self.r.get((pipe, word * 4))

    def address(self, word):
        return self.setting(word) | self.setting(word + 1) << 32

    def raises(self, bit):
        if (self.setting(0x62) or 0) >> bit & 1:
            self.status |= 1 << bit

    def read(self, offset):
        if offset == STORE:
            return self.stores[0][0] if self.stores else ONES
        if offset == STORE_VALUE:
            return self.stores.pop(0)[1]
        value = super().read(offset)
        if self.dies and self.accesses >= self.dies:
            return ONES
        special = {INTERRUPTS: self.status, MISSING: self.missing, READ: self.at[BACK],
                   FENCE: 0xf0 | self.dropped, POWER: (self.busy() or self.works_on) << 23 | 1 << 30}
        return special.get(offset, value)

    def write(self, offset, value):
        if STORE > offset >= SHARED_COPY:
            self.shared[(offset - SHARED_COPY) // 4] = value
            return
        if offset >= RING_COPY:
            at = (offset - RING_COPY) // 4
            if any((at - start) % RING_WORDS < (self.end - start) % RING_WORDS for start in self.at.values()):
                raise Violation("packet replaced before it was read")
            self.ring[at] = value
            return
        if offset in (MASK, MISSING_MASK) and self.pipe is None:
            self.pipe = 0         # These two do not depend on it.
        before = len(self.writes)
        super().write(offset, value)
        if len(self.writes) == before:
            return
        if offset == CLEAR:
            self.status &= ~value
        elif offset == RUN:
            self.starts()
        elif offset == WRITTEN:
            self.dropped = self.drops > 0
            self.drops -= self.dropped
            if not self.dropped:
                if value >= RING_WORDS or not self.threads:
                    raise Violation("new packets")
                self.end = value

    def starts(self):
        if self.setting(0x815) != 1:
            raise Violation("start")
        addresses = {0x800: RING, 0x804: SHARED + 0x800, 0x808: SHARED + 0x804, 0x816: SQE, 0x818: AQE}
        if self.r[0, FUSE_WORD] & 2:
            addresses[0x81a] = AQE
        if {w: self.address(w) for w in addresses} != addresses or self.setting(0x802) != 0x20c or self.gating:
            raise Violation("start without a setup")
        self.threads = {t: self.thread(t) for t in (BACK, FRONT)}

    def busy(self):
        return bool(self.events) or any(at != self.end for at in self.at.values())

    def tick(self):
        super().tick()
        self.time += 1
        for thread in self.random.sample(sorted(self.threads), len(self.threads)):
            for _ in range(self.random.randrange(self.steps)):
                if thread == FRONT and self.late:
                    if self.events or not self.waits:
                        break
                    self.waits = False
                next(self.threads[thread])
        while self.events and self.events[0][0] <= self.time:
            self.finishes(*self.events.pop(0)[1:])
        if self.hang_in is not None:
            self.hang_in -= 1
            if self.hang_in == 0:
                self.raises(23)

    # Packets

    def finishes(self, index, value, interrupt):
        self.store(index, value)
        if index == DONE:
            self.done.append((value, len(self.runs[BACK]), len(self.runs[FRONT])))
        if interrupt:
            self.raises(20)

    def store(self, index, value):
        self.shared[index] = value
        self.stores.append((index, value))

    def word(self, address):
        if not SHARED <= address < SHARED + 0x1000 or address % 4:
            raise Violation("address")
        return (address - SHARED) // 4

    def stall(self):
        self.hang_in = 20
        while True:
            yield

    def thread(self, me):
        works = BOTH
        while True:
            while self.at[me] == self.end:
                yield
            at = self.at[me]
            header = self.ring[at]
            kind, count = header >> 28, header & (0x7f if kind_is_write(header) else 0x3fff)
            if kind not in (4, 7) or not good_parity(header):
                raise Violation(f"header {header:x} at {at:x}")
            words = [self.ring[(at + 1 + i) % RING_WORDS] for i in range(count)]
            if kind == 7 and header >> 16 & 0x7f == 0x17:
                works = words[0] & BOTH or BACK
                if words[0] >> 31:
                    self.meetings[me] += 1
                    while min(self.meetings.values()) < self.meetings[me]:
                        self.waits = me == BACK
                        yield
                    self.waits = False
            elif works & me:
                if kind == 4:
                    self.registers(header >> 8 & 0x3ffff, words)
                else:
                    yield from self.execute(header >> 16 & 0x7f, words, me, works)
            self.at[me] = (at + 1 + count) % RING_WORDS
            self.store(POSITION if me == BACK else FRONT_POSITION, self.at[me])
            yield

    def registers(self, first, words):
        if first not in (0x449, 0x5e8) or words != [1]:
            raise Violation("register in a packet")
        self.r[0, first * 4] = 1

    def execute(self, code, words, me, works):
        if code == 0x10:
            if self.at[me] + 1 + len(words) != RING_WORDS:
                raise Violation("skipped packets")
            return
        if code == 0x48:
            if self.ready or any(self.shared[:0x200]):
                raise Violation("initialized twice or with an old list")
            self.ready = True
        elif not self.ready:
            raise Violation("first packet")
        elif code == 0x66:
            if not self.zap:
                yield from self.stall()
            self.open = True
        elif not self.open:
            raise Violation("secure mode")
        elif code == 0x1f:
            if self.events:
                raise Violation("new state for running commands")
            self.clean[me] = words == [0xf]
        elif code == 0x65:
            self.marked[me] = words == [0xd]
        elif code == 0x3c:
            if words != [3, 0x19f, 0, 1, 1, 0] or not self.r.pop((0, 0x449 * 4), 0) or not self.r.pop((0, 0x5e8 * 4), 0):
                raise Violation("wait for a register")
        elif code == 0x3f:
            if not self.clean.get(me) or not self.marked.get(me) or works != BOTH:
                raise Violation("state of a buffer")
            self.runs[me].append((words[0] | words[1] << 32, words[2]))
            if words[0] == HANG:
                yield from self.stall()
            if words[0] == UNKNOWN and me == BACK:
                self.r[0, 0x8b5 * 4], self.r[0, 0x8b7 * 4] = 1 << 16, 1 << 8
                self.raises(9)
        elif code == 0x14:
            if words[0]:
                raise Violation("wait for a time")
            while (self.shared[self.word(words[1] | words[2] << 32)] - words[3]) & 1 << 31:
                self.waits = me == BACK
                yield
            self.waits = False
        elif code == 0x46 and len(words) == 4:
            if words[0] & ~(1 << 31) != 0x08000031:
                raise Violation("store")
            index = self.word(words[1] | words[2] << 32)
            last = self.events[-1][0] if self.events else 0
            self.events.append((max(last, self.time + self.random.randrange(6)), index, words[3], words[0] >> 31))
            self.clean[me] = False
        elif code != 0x46 or words[0] not in (0x18, 0x19, 0x26, 0x31):
            raise Violation(f"packet {code:x}")


FUSE_WORD = 0x27c00 * 4


def kind_is_write(header):
    return header >> 28 == 4


def good_parity(header):
    """Every number in the header makes an odd count of bits together with its parity bit."""
    if kind_is_write(header):
        parts = header & 0xff, header >> 8 & 0xfffff
    else:
        parts = header & 0xffff, header >> 16 & 0xff
    return all(part.bit_count() % 2 for part in parts)


def split(buffers):
    return [len(buffers)] + [v for address, words in buffers for v in (address >> 32, address & ONES, words)]


class Commands(Bridge):
    source, harness = "ArtGpu/Gpu.c ArtGpu/GpuSetup.c", "gpu.c"

    def up(self, polls=POLLS, **options):
        device = self.start(Processor(**options))
        self.assertEqual(self.call("s", polls)[0], 1)
        device.zap = True
        self.assertEqual(self.call("u")[0], 1)
        return device

    def submit(self, *buffers):
        return self.call("q", *split(buffers))[0]

    def finish(self):
        for _ in range(20000):
            self.device.tick()
            if not self.device.busy():
                return
        self.fail("still busy")

    def test_start(self):
        for fuses in (0xf, 0):
            device = self.up(fuses=fuses)
            self.assertEqual(device.ring[:12], VENDOR_START)
            self.assertEqual((device.setting(0x62), device.setting(0x72)), (0x33d283c2, 0xf))
            self.assertEqual((0, 0x81a * 4) in device.r, bool(fuses))
            # The list of registers has been stored after the secure mode, in the same page.
            page = self.call("d")
            self.assertEqual(page[:6], [0, 0, 0, 74 | 50 << 8 | 67 << 16, 0x8b6, 0x7f007f])
            self.assertEqual(page[0x200:0x204], [12, 12, 0, 0])
            self.assertFalse(any(page[0x714 // 4:0x200] + page[0x204:]))

    def test_secure_mode(self):
        """Without the zap shader the command processor cannot leave it."""
        device = self.start(Processor())
        self.assertEqual(self.call("s", POLLS)[0], 1)
        self.assertEqual(self.submit((0x1000, 1)), 0)
        self.assertEqual(self.call("s", POLLS)[0], 0)
        self.assertEqual(self.call("u"), [0, 1 << 23, 0])
        self.assertEqual(self.call("u")[0], 0)
        self.assertEqual(self.submit((0x1000, 1)), 0)
        self.assertEqual(self.call("x")[0], 0)
        self.assertEqual((device.setting(0x62), device.setting(0x72)), (0, 0))

    def test_packets(self):
        device = self.up()
        buffers = [(0x1289abcd00, 0x1234), (0x2000, 0xfffff)]
        self.assertEqual(self.submit(*buffers), 1)
        self.assertEqual(device.ring[12:12 + len(VENDOR_COMMANDS)], VENDOR_COMMANDS)
        self.assertEqual(device.end, 12 + len(VENDOR_COMMANDS))
        self.assertEqual(self.call("f", 1)[0], 0)
        self.assertEqual(self.call("i"), [1, 1 << 20, 0])
        self.assertEqual(device.runs, {BACK: buffers, FRONT: buffers})
        self.assertEqual(device.done, [(1, 2, 2)])
        self.assertEqual([self.call("f", n)[0] for n in (0, 1, 2, 1 << 31)], [0, 1, 0, 0])
        self.assertEqual(self.call("x")[0], 1)
        self.assertEqual(self.call("f", 1)[0], 0)

    def test_arguments(self):
        device = self.up()
        good, before = (0x1000, 1), list(device.ring)
        for bad in ((0, 1), (0x1002, 1), (0x1000, 0), (0x1000, 1 << 20)):
            self.assertEqual(self.submit(bad), 0)
            self.assertEqual(self.submit(good, bad), 0)
        self.assertEqual(self.submit(), 0)
        self.assertEqual(self.call("0")[0], 0)
        self.assertEqual(self.submit(*[good] * 1001), 0)
        self.assertEqual((device.ring, device.end), (before, 12))
        self.assertEqual(self.submit(*[good] * 1000), 1)
        self.assertEqual(self.call("s", POLLS)[0], 0)
        self.assertEqual(self.call("u")[0], 0)
        self.finish()
        self.assertEqual(self.call("i")[0], 1)
        self.assertEqual(len(device.runs[BACK]), 1000)

    def test_order(self):
        """Random commands run once and in order while the ring wraps many times and is often full."""
        for seed in range(4):
            device, chance = self.up(seed=seed, steps=(8, 60)[seed % 2]), random.Random(seed)
            sent, numbers, full, wraps, last = [], [], 0, 0, 0
            while len(numbers) < 150:
                buffers = [(4 * chance.randrange(1, 1 << 38), chance.randrange(1, 1 << 20))
                           for _ in range(chance.choice((1, 2, 5, 300, 1000)))]
                number = self.submit(*buffers)
                if number:
                    sent += buffers
                    numbers.append((number, len(sent)))
                    wraps, last = wraps + (device.end < last), device.end
                else:
                    full += 1
                    for _ in range(chance.randrange(200)):
                        device.tick()
                if chance.random() < 0.3 and numbers:
                    number = chance.choice(numbers[-5:])[0]
                    self.assertEqual(self.call("f", number)[0], number in [d[0] for d in device.done])
                self.assertEqual(self.call("h")[0], 1)
            self.finish()
            self.assertEqual(self.call("i")[0], 1)
            self.assertEqual(device.runs, {BACK: sent, FRONT: sent})
            self.assertEqual(device.done, [(n, c, c) for n, c in numbers])
            self.assertGreater(min(full, wraps), 5)

    def test_ring_end(self):
        """An idle ring takes any submission, and none is split at its end."""
        device, frame, chance = self.up(), len(VENDOR_COMMANDS) - 8, random.Random(3)
        end, exact, wraps = 12, 0, 0
        for i in range(1, 400):
            # As much as just fits, one buffer more or something in between
            fits = (RING_WORDS - 2 - end - frame) // 4
            count = chance.choice((fits, fits + 1, 1000)) if 0 < fits < 1000 else chance.randrange(1, 450)
            size = frame + 4 * count
            exact += end + size == RING_WORDS - 2
            wraps += end + size > RING_WORDS - 2
            end = size if end + size > RING_WORDS - 2 else end + size
            self.assertEqual(self.submit(*[(0x1000, 1)] * count), i)
            self.assertEqual(device.end, end)
            self.finish()
            self.assertEqual(self.call("i")[0], 1)
        self.assertGreater(min(exact, wraps), 5)

    def test_full(self):
        """Sixteen small submissions or two large ones can wait. That is no failure."""
        for size, count in ((1, 16), (1000, 2)):
            device = self.up()
            buffers, steps, device.steps = [(0x1000, 1)] * size, device.steps, 1     # does not move
            self.assertEqual([self.submit(*buffers) for _ in range(count + 1)], [*range(1, count + 1), 0])
            self.assertEqual(self.call("i")[0], 0)
            self.assertEqual(self.call("h")[0], 1)
            device.steps = steps
            self.finish()
            self.assertEqual(self.submit(*buffers), count + 1)
            self.finish()
            self.assertEqual(self.call("i")[0], 1)

    def test_late_thread(self):
        """The sorting thread does only what the other one waits for, and its packets are never replaced."""
        device, chance = self.up(), random.Random(5)
        device.late, count, sizes = True, 0, []
        while count < 120:
            size = chance.choice((1, 3, 200, 1000))
            if self.submit(*[(0x1000, 1)] * size):
                count += 1
                sizes.append(size)
            for _ in range(chance.randrange(400)):
                device.tick()
        device.late = False
        self.finish()
        self.assertEqual(self.call("i")[0], 1)
        self.assertEqual(len(device.runs[FRONT]), sum(sizes))
        # The ring is full, and only the first and smallest submission makes space for one more.
        for seed in range(5):
            device = self.up(seed=seed)
            device.late, device.steps = True, 2
            rest = (RING_WORDS - 2 - 12 - 3 * (len(VENDOR_COMMANDS) - 8)) // 4 - 1001
            self.assertEqual([self.submit(*[(0x1000, 1)] * n) for n in (1, 1000, rest)], [1, 2, 3])
            self.assertGreater(device.end, RING_WORDS - 40)
            while not self.submit((0x1000, 1)):
                device.tick()
            device.late = False
            self.finish()
            self.assertEqual(self.call("i")[0], 1)

    def test_exact_space(self):
        """The start of the ring fills up to the first word that may still be read, and no further."""
        frame = len(VENDOR_COMMANDS) - 8
        # Small submissions that are done, buffers behind the wrap that fit, one more that does not
        for small, parts in ((3, (37,)), (4, (10, 28))):
            for more in (0, 1):
                device = self.up()
                device.late = True
                space = 12 + small * (frame + 4) - 18         # before the last 18 words of the last one
                used = sum(frame + 4 * n for n in parts) + 4 * more
                self.assertEqual(space - used, 4 - 4 * more)
                rest = (RING_WORDS - 2 - 12 - small * (frame + 4) - 2 * frame) // 4 - 1000
                self.assertEqual([self.submit(*[(0x1000, 1)] * n) for n in [1] * small + [1000, rest]],
                                 [*range(1, small + 3)])
                device.steps = 2
                while self.call("f", small)[0] == 0:
                    device.tick()
                results = [self.submit(*[(0x1000, 1)] * n) for n in (*parts[:-1], parts[-1] + more)]
                self.assertEqual(results[-1] != 0, not more)
                if not more:
                    self.assertEqual(device.end, used)
                self.submit((0x1000, 1))
                device.late, device.steps = False, 60
                self.finish()
                self.assertEqual(self.call("i")[0], 1)

    def test_numbers(self):
        """The number skips 0 and may start again."""
        device = self.up()
        self.call("n", ONES - 1)
        for expected, earlier, later in ((ONES, ONES - 1, 1), (1, ONES, 2)):
            self.assertEqual(self.submit((0x1000, 1)), expected)
            self.assertEqual([self.call("f", n)[0] for n in (earlier, expected, later)], [1, 0, 0])
            self.assertEqual(self.call("i")[0], 1)
            self.assertEqual([self.call("f", n)[0] for n in (earlier, expected, later)], [1, 1, 0])
        self.assertEqual(len(device.done), 2)
        # A number that was never given out is not done, whatever the memory says.
        device.stores.append((DONE, 7))
        self.assertEqual([self.call("f", n)[0] for n in (1, 2, 7)], [0, 0, 0])
        self.assertEqual(self.call("i")[0], 0)

    def test_dropped_write(self):
        device = self.up()
        device.drops = 5
        self.assertEqual(self.submit((0x1000, 1)), 1)
        self.assertEqual(self.call("i")[0], 1)
        self.assertEqual(device.done, [(1, 1, 1)])
        device.drops, before = POLLS + 1, device.time
        self.assertEqual(self.submit((0x1000, 1)), 0)
        self.assertEqual((device.drops, device.time - before), (0, POLLS))
        # An interrupt that comes now must not keep the line high for ever.
        self.assertEqual((device.setting(0x62), device.setting(0x72)), (0, 0))
        self.assertEqual(self.call("h")[0], 0)
        self.assertEqual(self.submit((0x1000, 1)), 0)

    def test_busy(self):
        device = self.up()
        device.works_on, before = True, device.time
        self.assertEqual(self.call("i")[0], 0)
        self.assertEqual(device.time - before, POLLS)
        device.works_on = False
        self.assertEqual(self.call("i")[0], 1)

    def test_interrupt_order(self):
        """The interrupt is clear before anybody looks for finished commands, so that none is missed."""
        device, order = self.up(), []
        read, write = device.read, device.write
        device.read = lambda offset: (order.append(("r", offset)), read(offset))[1]
        device.write = lambda offset, value: (order.append(("w", offset)), write(offset, value))[1]
        device.status = 1 << 20
        self.assertEqual(self.call("h")[0], 1)
        self.assertEqual([o for o in order if o[1] != STORE], [("r", INTERRUPTS), ("w", CLEAR), ("r", INTERRUPTS)])

    def test_interrupts(self):
        for bit in range(31):
            device = self.up()
            device.status, device.missing = 1 << bit, 9
            fatal = bit in (7, 23)
            missing = 9 if bit == 29 else 0
            self.assertEqual(self.call("h"), [not fatal, 1 << bit, missing], bit)
            self.assertEqual(device.status, 0)
            self.assertEqual(device.setting(0x62), 0 if fatal else 0x33d283c2)
            self.assertEqual(device.setting(0x72), 0 if fatal or missing else 0xf)
            # Errors add up, and a failure stays.
            device.status = 1 << 1
            self.assertEqual(self.call("h"), [not fatal, 1 << bit | (0 if fatal else 2), missing])
            self.assertEqual(self.submit((0x1000, 1)), 0 if fatal else 1)
            self.assertEqual(self.call("x")[0], not fatal)
            self.assertEqual((device.setting(0x62), device.setting(0x72)), (0, 0))
        for missing in (2, 4, 6):
            device = self.up()
            device.status, device.missing = 1 << 29, missing
            self.assertEqual(self.call("h"), [0, 1 << 29, missing])
            self.assertEqual(device.setting(0x62), 0)

    def test_hang(self):
        device = self.up()
        self.assertEqual([self.submit((0x1000, 1)), self.submit((HANG, 1)), self.submit((0x3000, 1))], [1, 2, 3])
        self.assertEqual(self.call("i"), [0, 1 << 23 | 1 << 20, 0])
        self.assertEqual([self.call("f", n)[0] for n in (1, 2, 3)], [1, 0, 0])
        device.r.update({(0, 0x12 * 4): 0x1234, (0, 0x8b5 * 4): 0x42, (2, 0x8b3 * 4): 0x200, (0, 0x8b7 * 4): 0x400,
                         (0, 0x84f * 4): 0x100802})
        size = len(VENDOR_COMMANDS) - 4
        self.assertEqual(self.call("r"), [1 << 23 | 1 << 20, 0, 0x1234, device.at[BACK], 12 + 3 * size, 1, 3, 0x42, 0x200,
                                          0x400, 0, 0x100802])
        self.assertEqual(device.pipe, 0)
        self.assertEqual(self.call("x")[0], 0)

    def test_hardware_error(self):
        """The first pipe with an error is looked at, in the first slice that exists."""
        for errors, pipe in ((1, 1), (0x42, 2), (0x40, 7), (0x10000, 0)):
            device = self.up(slices=6)
            device.r.update({(p, 0x8b3 * 4): 0x100 + p for p in range(8)} | {(0, 0x8b5 * 4): errors})
            seen, read = [], device.read

            def note(offset):
                if offset == 0x8b3 * 4:
                    seen.append(device.pipe)
                return read(offset)
            device.read = note
            report = self.call("r")
            self.assertEqual((report[7], report[8], seen), (errors, 0x100 + pipe, [1 << 16 | pipe << 12]))
            self.assertEqual(device.pipe, 1 << 16)
        # Even if the GPU has never told its slices
        device = self.start(Processor(slices=0))
        self.assertEqual(self.call("s", POLLS)[0], 0)
        self.call("r")
        self.assertEqual(device.pipe, 7 << 16)

    def test_unknown_packet(self):
        """An error of the commands is reported, but does not end the work, as with the vendor driver."""
        device = self.up(slices=6)
        self.assertEqual(self.submit((UNKNOWN, 1)), 1)
        self.assertEqual(self.call("i"), [1, 1 << 20 | 1 << 9, 0])
        read, write = device.read, device.write

        def select(offset, value):
            write(offset, value)
            if offset == 0x8f0 * 4:
                self.assertEqual((device.pipe, value), (0, 1))
                device.r[0, 0x8f1 * 4] = 0x70818283
        device.write = select
        pipes = {}

        def note(offset):
            pipes[offset // 4] = device.pipe
            return read(offset)
        device.read = note
        report = self.call("r")
        self.assertEqual((report[7], report[9], report[10]), (1 << 16, 1 << 8, 0x70818283))
        # The first slice that exists is selected for everything.
        self.assertEqual({r: pipes[r] for r in (0x8b3, 0x8b7, 0x84f, 0x8f1)}, dict.fromkeys((0x8b3, 0x8b7, 0x84f, 0x8f1), 1 << 16))
        self.assertEqual(device.pipe, 1 << 16)

    def again(self):
        """GX was off. The memory still has its contents."""
        old, device = self.device, Processor()
        device.ring, device.shared = old.ring, old.shared
        self.device = device
        self.assertEqual(self.call("s", POLLS), [1, 0, 0])
        device.zap = True
        self.assertEqual(self.call("u")[0], 1)
        return device

    def test_stop_and_start(self):
        self.up()
        for i in range(1, 17):
            self.assertEqual(self.submit((0x1000, 1)), i)
        self.finish()
        self.assertEqual(self.call("i")[0], 1)
        self.assertEqual(self.call("x")[0], 1)
        for op in "uhi":
            self.assertEqual(self.call(op)[0], 0)
        self.assertEqual(self.call("r"), [0] * 12)
        self.assertEqual(self.call("x")[0], 1)
        # The page is cleared, the numbers start from 1 and the whole ring is free.
        device = self.again()
        self.assertEqual([self.call("f", n)[0] for n in (1, 16, ONES)], [0, 0, 0])
        self.assertEqual(self.submit(*[(0x1000, 1)] * 1000), 1)
        self.finish()
        self.assertEqual(self.call("i")[0], 1)
        self.assertEqual(device.done, [(1, 1000, 1000)])

    def test_start_after_a_failure(self):
        for step in "suq":
            device = self.start(Processor())
            for op in "suq"[:"suq".index(step) + 1]:
                if op == step:
                    device.dies = device.accesses + 5
                values = {"s": [POLLS], "q": split([(0x1000, 1)])}.get(op, [])
                result = self.call(op, *values)[0]
                device.zap = True
            self.assertEqual(result, 0 if step != "q" else 1)
            self.assertEqual(self.call("i")[0], 0)
            self.assertEqual(self.call("s", POLLS)[0], 0)
            self.assertEqual(self.call("x")[0], 0)
            self.again()
            self.assertEqual(self.submit((0x1000, 1)), 1)
            self.assertEqual(self.call("i")[0], 1)

    def test_slow(self):
        """A poll limit that is too short is an error only for the start."""
        device = self.start(Processor(steps=2))
        self.assertEqual(self.call("s", 5)[0], 0)
        self.assertEqual((device.setting(0x62), device.setting(0x72)), (0, 0))
        self.assertEqual(self.call("h")[0], 0)
        self.assertEqual(self.call("x")[0], 0)
        device = self.up(polls=20)
        device.steps = 2
        self.submit((0x1000, 1))
        self.assertEqual(self.call("i")[0], 0)
        self.finish()
        self.assertEqual(self.call("i")[0], 1)

    def test_every_access(self):
        """The GPU stops to answer at any time. No step reports a success after that."""
        device = self.up()
        started = device.accesses
        self.submit((0x1000, 1))
        self.call("i")
        self.call("x")
        # The setup has its own test for its many registers.
        for point in [*range(1, started, 7), *range(started - 40, device.accesses + 1)]:
            device = self.start(Processor())
            device.dies = point
            results = []
            for step in "suqix":
                values = {"s": [3 * POLLS], "q": split([(0x1000, 1)])}.get(step, [])
                results.append(self.call(step, *values)[0])
                device.zap = True
                if device.accesses >= point and step != "x":
                    self.assertEqual(results[-1], step == "q" and device.end > 12 and point > device.accesses, (point, step))
            for earlier, later in zip(results, results[1:]):
                self.assertLessEqual(later, earlier, (point, results))


if __name__ == "__main__":
    unittest.main()
