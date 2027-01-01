# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the QUP clock kit against a simulated clock controller."""
from fractions import Fraction
import random
import unittest

from bridge import ONES, Bridge, Violation

POLLS = 5
OFF, GATED = 1 << 31, 1 << 1
VOTES = (0x52018, 0x52008, 0x52010)
# One number holds all votes. Each register adds 32 to the position of its bits.
WRAPPER1, WRAPPER2, WRAPPER3, WRAPPER = 0xf << 50, 0xf << 64, 0xf << 8, 0xf << 22
BUS = {22: 0x23548, 23: 0x2354c, 52: 0x23140, 53: 0x23144, 65: 0x2329c, 66: 0x23298, 8: 0x233f0, 9: 0x233f4}
CORE = {24: 0x23550, 25: 0x23564, 50: 0x2315c, 51: 0x23148, 64: 0x232a0, 67: 0x232b4, 10: 0x233f8, 11: 0x2340c}
# Wrapper votes, own vote, branch, root clock and ceilings of each engine
WIRING = [(WRAPPER, 26, 0xa9004, 0xa9014, 120), (WRAPPER, 27, 0xa9140, 0xa9150, 120),
          (WRAPPER1, 57, 0x18290, 0x182a0, 100), (WRAPPER2, 72, 0x1e504, 0x1e514, 100),
          (WRAPPER1, 54, 0x18004, 0x18014, 100), (WRAPPER1, 59, 0x18508, 0x18518, 100),
          (WRAPPER1, 60, 0x18644, 0x18654, 100), (WRAPPER1, 80, 0x18780, 0x18790, 120),
          (WRAPPER2, 68, 0x1e004, 0x1e01c, 120), (WRAPPER2, 69, 0x1e148, 0x1e160, 120),
          (WRAPPER3, 12, 0xa8004, 0xa8014, 100), (WRAPPER3, 13, 0xa8140, 0xa8650, 240),
          (WRAPPER3, 14, 0xa8158, 0xa8168, 120), (WRAPPER3, 16, 0xa83d0, 0xa83e0, 100),
          (WRAPPER3, 17, 0xa850c, 0xa851c, 120), (WRAPPER, 28, 0xa927c, 0xa928c, 120),
          (WRAPPER, 30, 0xa94f4, 0xa9504, 100)]
SHARED, OWN, OWN_BRANCH, ROOTS, CEILING = zip(*WIRING)
ENGINES = range(len(WIRING))
SPLIT = 7                    # the engine whose vote is not beside those of its wrapper
QSPI, DIVIDER = 11, 0xa8154  # the engine with a divider behind its root clock
BRANCHES = BUS | CORE | dict(zip(OWN, OWN_BRANCH))
KNOWN = sum(1 << bit for bit in BRANCHES)
SOURCES = {0: 19200000, 1: 600000000, 6: 300000000}
TARGET = 15000000  # limit of both touch controllers


def user(bit):
    """An engine that needs the clock with this vote bit."""
    return next(e for e in ENGINES if (SHARED[e] | 1 << OWN[e]) >> bit & 1)


def level(source, divider=0, m=0, n=0):
    """Register values for source / divider * m / n. A divider of 2.5 is allowed."""
    config = source << 8 | (int(2*divider) - 1 if divider else 0) | (2 << 12 if n else 0) | 1 << 20
    return config, m, ~(n - m) & 0xffff if n else 0


# Rates that the vendor clock table lists for these root clocks.
TABLE = [level(6, 1, 384, 15625), level(6, 1, 768, 15625), level(0, 1), level(6, 1, 1536, 15625),
         level(6, 1, 8, 75), level(6, 1, 4, 25), level(6, 4), level(1, 5)]
RATES = [7372800, 14745600, 19200000, 29491200, 32000000, 48000000, 75000000, 120000000]


def rate(config, m, n):
    source = SOURCES.get(config >> 8 & 7)
    if source is None:
        return 0
    half = config & 31
    hz = int(source / Fraction(half + 1, 2)) if half else source
    if config >> 12 & 3:
        m &= 0xffff
        total = (~n & 0xffff) + m
        if not m or m == total:
            return 0
        hz = int(hz * Fraction(m, total))
    return hz


def choose(levels, target, ceiling, oversampling, behind=1):
    best = None
    for index, words in enumerate(levels):
        hz = rate(*words)
        if hz > ceiling:
            continue
        hz //= behind
        if not hz:
            continue
        # The serial engine only divides by whole numbers.
        divider = max(1, -(-hz // (oversampling*target)))
        serial = hz // (oversampling*divider)
        if divider <= 0xfff and serial and (best is None or (-serial, hz) < best[0]):
            best = (-serial, hz), [1, index, hz, serial]
    return best[1] if best else [0]


class Gcc:
    def __init__(self, votes=0):
        self.votes = votes
        self.latency = 1       # ticks from a vote until its clock runs
        self.broken = set()    # vote bits whose clock never starts
        self.gated = True      # bus clocks stop between accesses
        self.on = {bit: self.latency if votes >> bit & 1 else 0 for bit in BRANCHES}
        self.levels = [list(TABLE) for _ in ENGINES]
        self.control = [1]*len(ENGINES)
        self.behind = 0        # divider register of the QSPI engine
        self.writes = []
        self.stuck = self.dead = False

    def tick(self):
        for bit in BRANCHES:
            if self.votes >> bit & 1:
                self.on[bit] += 1

    def running(self, bit):
        return bit not in self.broken and self.votes >> bit & 1 and self.on[bit] >= self.latency

    def read(self, offset):
        if self.dead:
            return ONES
        if offset in VOTES:
            return self.votes >> 32*VOTES.index(offset) & ONES
        for bit, branch in BRANCHES.items():
            if offset == branch:
                gated = GATED if self.gated and bit in BUS else 0
                return gated | (0 if self.running(bit) and not gated else OFF)
        if offset == DIVIDER:
            return self.behind
        for engine, root in enumerate(ROOTS):
            if offset == root + 0x14:
                return self.control[engine]
            for field, first in enumerate((0x1c, 0x5c, 0x9c)):
                index, rest = divmod(offset - root - first, 4)
                if index in range(8) and not rest:
                    return self.levels[engine][index][field]
        raise Violation(f"read of {offset:#x}")

    def write(self, offset, value):
        if offset not in VOTES:
            raise Violation(f"write to {offset:#x}")
        self.writes.append(value)
        if self.dead or self.stuck:
            return
        shift = 32*VOTES.index(offset)
        value = value << shift | self.votes & ~(ONES << shift)
        if (value ^ self.votes) & ~KNOWN:
            raise Violation("vote of another clock changed")
        for bit in BRANCHES:
            if not value >> bit & 1:
                self.on[bit] = 0
        self.votes = value


class Qup(Bridge):
    source, harness = "ArtPower/Qup.c", "qup.c"

    def attach(self, votes=0):
        device = self.start(Gcc(votes))
        self.assertEqual(self.call("o", POLLS), [1])
        self.assertEqual(device.writes, [])
        return device

    def on(self, engine):
        ok, = self.call("+", engine)
        if ok:
            for bit in BRANCHES:
                if (SHARED[engine] | 1 << OWN[engine]) >> bit & 1:
                    self.assertTrue(self.device.running(bit) or bit in BUS and self.device.gated)
        return ok

    def off(self, engine):
        return self.call("-", engine)[0]

    def test_engines_share_the_wrapper(self):
        others = (1 << 96) - 1 & ~(1 << 31 | 1 << 63 | 1 << 95) & ~KNOWN
        for first, second in ((0, 1), (1, 0)):
            device = self.attach(others)
            self.assertEqual(self.on(first), 1)
            self.assertEqual(device.votes, others | WRAPPER | 1 << 26 + first)
            self.assertEqual(self.on(second), 1)
            self.assertEqual(self.off(first), 1)
            self.assertEqual(device.votes, others | WRAPPER | 1 << 26 + second)
            self.assertEqual(self.off(second), 1)
            self.assertEqual(device.votes, others)
        self.assertEqual((self.on(17), self.off(17), self.on(ONES)), (0, 0, 0))

    def test_wrappers_are_separate(self):
        votes = lambda *engines: sum({SHARED[e] for e in engines}) | sum(1 << OWN[e] for e in engines)
        other = 1 << 3 | 1 << 33 | 1 << 90
        rng = random.Random(4)
        device = self.attach(other)
        for _ in range(40):
            order, leaving = (rng.sample(ENGINES, len(ENGINES)) for _ in range(2))
            for i in ENGINES:
                self.assertEqual(self.on(order[i]), 1)
                self.assertEqual(device.votes, other | votes(*order[:i+1]))
            for i in ENGINES:
                self.assertEqual(self.off(leaving[i]), 1)
                self.assertEqual(device.votes, other | votes(*leaving[i+1:]))
        # A dead or refused register of one wrapper does not disturb the other.
        self.assertEqual((self.on(2), device.votes), (1, other | votes(2)))
        device.broken = {24}
        self.assertEqual((self.on(0), device.votes), (0, other | votes(2)))

    def test_firmware_votes_survive(self):
        for inherited in (WRAPPER, WRAPPER | 1 << 26, 1 << 22, 1 << 27, WRAPPER1, 1 << 52, 1 << 57,
                          WRAPPER2, 1 << 66, 1 << 72, WRAPPER3, 1 << 80, WRAPPER1 | 1 << 80):
            device = self.attach(inherited)
            for engine in (*ENGINES, 0, 2, 3, 7):
                self.assertEqual(self.on(engine), 1)
                self.assertEqual(self.off(engine), 1)
                self.assertEqual(device.votes, inherited)

    def test_clock_that_does_not_start(self):
        for bit in BRANCHES:
            for gated in (False, True):
                device = self.attach(1 << 3)
                device.gated = gated
                device.broken = {bit}
                engine = user(bit)
                # A gated bus clock cannot report a failure.
                expected = int(gated and bit in BUS)
                self.assertEqual(self.on(engine), expected, bit)
                if not expected:
                    self.assertEqual(device.votes, 1 << 3)
                    device.broken = set()
                    self.assertEqual(self.on(engine), 1)

    def test_failure_keeps_the_other_engine(self):
        device = self.attach()
        self.assertEqual(self.on(0), 1)
        before = device.votes
        device.broken = {27}
        self.assertEqual(self.on(1), 0)
        self.assertEqual(device.votes, before)
        self.assertEqual(self.off(0), 1)
        self.assertEqual(device.votes, 0)

    def test_deadline(self):
        for latency, expected in ((POLLS, 1), (POLLS + 1, 0)):
            for engine in ENGINES:
                device = self.attach()
                device.gated = False
                device.latency = latency
                self.assertEqual(self.on(engine), expected)

    def test_noc_state(self):
        device = self.attach()
        original = device.read
        for state, expected in ((2, 1), (0, 0), (1, 0), (3, 0), (6, 0)):
            device.read = lambda at, s=state: OFF | s << 28 if at == 0xa9004 else original(at)
            self.assertEqual(self.on(0), expected, state)

    def test_gating_only_excuses_the_bus_clocks(self):
        device = self.attach()
        original = device.read
        for bit in BRANCHES.keys() - BUS.keys():
            device.read = lambda at, b=bit: OFF | GATED if at == BRANCHES[b] else original(at)
            self.assertEqual(self.on(user(bit)), 0, bit)

    def test_votes_of_others_after_release(self):
        device = self.attach()
        self.assertEqual((self.on(0), self.off(0)), (1, 1))
        # Somebody else needs the same clocks later.
        device.votes = WRAPPER | 1 << 26
        self.assertEqual((self.on(0), self.off(0)), (1, 1))
        self.assertEqual(device.votes, WRAPPER | 1 << 26)

    def test_open_forgets_old_votes(self):
        device = self.attach()
        self.assertEqual((self.on(0), self.on(2), self.on(3)), (1, 1, 1))
        self.assertEqual(self.call("o", POLLS), [1])
        for engine in (1, 2, 3, 0):
            self.assertEqual((self.on(engine), self.off(engine)), (1, 1))
            self.assertEqual(device.votes, WRAPPER | 1 << 26 | WRAPPER1 | 1 << 57 | WRAPPER2 | 1 << 72)
        # It also forgets that an engine was in use.
        self.assertEqual(self.on(0), 1)
        device.votes = 0
        self.assertEqual(self.call("o", POLLS), [1])
        self.assertEqual((self.on(1), self.off(1), device.votes), (1, 1, 0))

    def test_dead_bus(self):
        device = self.attach()
        device.dead = True
        for engine in ENGINES:
            self.assertEqual((self.on(engine), self.off(engine)), (0, 0))
            self.assertEqual(self.call("f", engine, TARGET, 75000000, 1), [0])
        self.assertEqual(device.writes, [])
        device.dead = False
        # The bus dies after the votes were set.
        original = device.read
        for bit, branch in BRANCHES.items():
            device.read = lambda at, b=branch: ONES if at == b else original(at)
            self.assertEqual(self.on(user(bit)), 0)
            self.assertEqual(device.votes, 0)

    def test_failure_that_cannot_be_undone(self):
        for engine, count in [(engine, 1) for engine in ENGINES] + [(SPLIT, 2)]:
            device = self.attach(1 << 3)
            original = device.read
            # The bus dies once the votes have reached the registers.
            def dying(at):
                device.dead = device.dead or len(device.writes) >= count
                return ONES if device.dead else original(at)
            device.read = dying
            self.assertEqual((self.on(engine), self.off(engine)), (0, 0))
            own = 0 if (engine, count) == (SPLIT, 1) else 1 << OWN[engine]
            self.assertEqual(device.votes, 1 << 3 | SHARED[engine] | own)
            device.read, device.dead = original, False
            self.assertEqual(self.off(engine), 1)
            self.assertEqual(device.votes, 1 << 3)

    def test_votes_in_two_registers(self):
        device = self.attach()
        original = device.write
        refused = None
        device.write = lambda at, value: None if at == refused else original(at, value)
        for refused in VOTES[1:]:
            self.assertEqual((self.on(SPLIT), device.votes), (0, 0))
        refused = None
        self.assertEqual(self.on(SPLIT), 1)
        for refused, left in ((VOTES[2], 1 << OWN[SPLIT]), (VOTES[1], WRAPPER1)):
            # The register that still works gives up its votes at once.
            self.assertEqual((self.off(SPLIT), device.votes), (0, left))
            # The engine counts as active, so others do not stop its wrapper.
            self.assertEqual((self.on(2), self.off(2)), (int(refused != VOTES[1]), 1))
            refused = None
            self.assertEqual((self.on(SPLIT), device.votes), (1, WRAPPER1 | 1 << OWN[SPLIT]))
        self.assertEqual((self.off(SPLIT), device.votes), (1, 0))
        # A dead register is never written.
        device.read = lambda at, read=device.read: ONES if at == VOTES[2] else read(at)
        before = len(device.writes)
        self.assertEqual((self.on(SPLIT), len(device.writes)), (0, before))

    def test_votes_that_do_not_stick(self):
        device = self.attach()
        device.stuck = True
        self.assertEqual(self.on(0), 0)
        device.stuck = False
        self.assertEqual(self.on(0), 1)
        device.stuck = True
        self.assertEqual(self.off(0), 0)
        # The engine still counts as active, so the wrapper must stay on.
        device.stuck = False
        self.assertEqual((self.on(1), self.off(1)), (1, 1))
        self.assertEqual(device.votes, WRAPPER | 1 << 26)
        self.assertEqual(self.off(0), 1)
        self.assertEqual(device.votes, 0)

    def test_lost_votes_are_restored(self):
        device = self.attach()
        self.assertEqual(self.on(0), 1)
        device.votes = 0
        self.assertEqual(self.on(0), 1)
        self.assertEqual(device.votes, WRAPPER | 1 << 26)
        self.assertEqual(self.off(0), 1)
        self.assertEqual(device.votes, 0)

    def test_known_rates(self):
        self.assertEqual([rate(*words) for words in TABLE], RATES)
        device = self.attach()
        for ceiling, expected in ((75000000, [1, 6, 75000000, 15000000]), (60000000, [1, 1, 14745600, 14745600]),
                                  (120000000, [1, 6, 75000000, 15000000]), (7000000, [0])):
            # The ceiling applies before the divider of the QSPI engine.
            for engine in ENGINES:
                self.assertEqual(self.call("f", engine, TARGET, ceiling, 1), expected)
        # The I2C engines run from the 19.2 MHz source, which must match exactly.
        for engine in (2, 3):
            self.assertEqual(self.call("f", engine, 19200000, 19200000, 1), [1, 2, 19200000, 19200000])
        self.assertEqual(self.call("f", 0, TARGET, 60000000, 2), [1, 3, 29491200, 14745600])
        self.assertEqual(self.call("f", 0, 4000000, 75000000, 1), [1, 4, 32000000, 4000000])
        for bad in ((17, TARGET, 75000000, 1), (0, 0, 75000000, 1), (0, TARGET, 0, 1), (0, TARGET, 75000000, 0),
                    (0, TARGET, 75000000, 33), (0, 1, 75000000, 1)):
            self.assertEqual(self.call("f", *bad), [0])
        # The divider of the serial engine has twelve bits.
        device.levels[0] = [TABLE[2]]*8
        self.assertEqual(self.call("f", 0, 4689, 75000000, 1), [1, 0, 19200000, 4688])
        self.assertEqual(self.call("f", 0, 4688, 75000000, 1), [0])
        for off in ENGINES:
            device.control = [int(engine != off) for engine in ENGINES]
            self.assertEqual([self.call("f", engine, TARGET, 75000000, 1)[0] for engine in ENGINES], device.control)
        self.assertEqual(device.writes, [])

    def test_ceilings(self):
        self.attach()
        for engine, top in enumerate(CEILING):
            twice = 1 + (engine == QSPI)
            for level, mhz in ((0, 0), (55, 0), (56, 60*twice), (63, 60*twice), (64, 75*twice), (127, 75*twice),
                               (128, top), (416, top)):
                self.assertEqual(self.call("c", engine, level), [mhz * 1000000])
        self.assertEqual(self.call("c", 17, 128), [0])

    def test_divider_behind_the_root(self):
        device = self.attach()
        device.behind = 0xfffffff3
        self.assertEqual(self.call("f", QSPI, 400000, 120000000, 1), [1, 2, 4800000, 400000])
        self.assertEqual(self.call("f", QSPI, 19200000, 75000000, 1), [1, 6, 18750000, 18750000])
        self.assertEqual(self.call("f", 0, 19200000, 75000000, 1), [1, 2, 19200000, 19200000])
        device.behind = ONES
        self.assertEqual(self.call("f", QSPI, 400000, 120000000, 1), [0])
        self.assertEqual(self.call("f", 0, 19200000, 75000000, 1), [1, 2, 19200000, 19200000])

    def test_random_rates(self):
        rng = random.Random(1201)
        device = self.attach()
        found = 0
        for _ in range(1500):
            engine = rng.choice(ENGINES)
            device.levels[engine] = [
                rng.choice((rng.choice(TABLE), (rng.randrange(1 << 21), rng.randrange(1 << 17), rng.randrange(1 << 17)),
                            (rng.randrange(8) << 8 | rng.randrange(32) | 2 << 12, rng.randrange(4), 0xffff)))
                for _ in range(8)]
            request = (rng.choice((TARGET, 400000, 100000, 1, rng.randrange(1, 1 << 32))),
                       rng.choice((60000000, 75000000, 120000000, ONES)), rng.choice((1, 2, 32)))
            device.behind = rng.randrange(1 << 20)
            behind = 1 + (device.behind & 15) if engine == QSPI else 1
            expected = choose(device.levels[engine], *request, behind)
            found += expected[0]
            self.assertEqual(self.call("f", engine, *request), expected, (device.levels[engine], request))
        self.assertGreater(found, 500)

    def test_random_sequences(self):
        rng = random.Random(27)
        for _ in range(20):
            inherited = rng.getrandbits(96) & ~(1 << 31 | 1 << 63 | 1 << 95)
            device = self.attach(inherited)
            active, seen = set(), set()
            for _ in range(60):
                device.gated = bool(rng.randrange(2))
                device.latency = rng.choice((0, 1, POLLS, POLLS + 1))
                device.broken = {rng.choice(list(BRANCHES))} if not rng.randrange(5) else set()
                engine, before = rng.choice(ENGINES), device.votes
                if rng.randrange(2):
                    ok = self.on(engine)
                    active |= {engine} if ok else set()
                    if not ok:
                        self.assertEqual(device.votes, before)
                else:
                    ok = self.off(engine)
                    self.assertEqual(ok, 1)
                    active.discard(engine)
                seen.add(ok)
                needed = sum({SHARED[e] for e in active}) | sum(1 << OWN[e] for e in active)
                self.assertEqual(device.votes, inherited | needed)
            self.assertIn(1, seen)


if __name__ == "__main__":
    unittest.main()
