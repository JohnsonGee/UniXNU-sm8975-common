# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the pin kit against a simulated pin controller."""
import itertools
import random
import unittest

from bridge import ONES, Violation
from line import IDLE_LIMIT, SILENT_LIMIT, LineBridge

POLLS = 4
# The main touch pins of a board: SPI, reset, interrupt, supply and sync.
SPI, RESET, IRQ, SUPPLY, SYNC = (48, 49, 50, 51), 66, 158, 159, 223
PINS = (*SPI, RESET, IRQ, SUPPLY, SYNC)
NONE, DOWN, UP, I2C = 0, 1, 3, 4
INPUT, LOW, HIGH = range(3)
FUNCTION, OUTPUT, SHARED, OWNED = 15 << 2, 1 << 9, 1 << 11, 1 << 12
STRONG = 1 << 13
ENABLE, DETECT, TARGET_US = 1, 1 << 4, 3 << 8


class Pin:
    def __init__(self, control=0x0c1, external=1):
        self.control, self.level, self.interrupt, self.status = control, 0, 0x0e2, 0
        self.external = external
        self.pads = [self.pad()]

    def driven(self):
        return self.control & OUTPUT and not self.control & FUNCTION and (not self.control & SHARED or
                                                                          self.control & OWNED)

    def pad(self):
        return self.level >> 1 & 1 if self.driven() else self.external

    def settle(self):
        """Record the pad and latch a configured edge."""
        now, before = self.pad(), self.pads[-1]
        if now == before:
            return
        self.pads.append(now)
        kind = self.interrupt >> 2 & 3
        if self.interrupt & DETECT and (kind == 1 and now or kind == 2 and not now or kind == 3):
            self.status = 1

    def outside(self, level):
        self.external = level
        self.settle()


class Tlmm:
    def __init__(self):
        self.pins = {pin: Pin(0x0c1 | (SHARED if pin in SPI else 0) | 1 << 15) for pin in PINS}
        self.reads = self.writes = 0
        self.dies_at = None   # accesses until the block is dead
        self.bad = None   # accesses until one fails alone: a read returns all ones, or a write gets lost
        self.stuck = None
        self.dead = False
        self.storage = 0x5a000000   # its other bits must stay

    def tick(self):
        pass

    def high(self, which=0):
        return any(pin.status and pin.interrupt & (ENABLE | 0x700) == ENABLE | TARGET_US for pin in self.pins.values())

    def fails(self):
        if self.bad is not None:
            self.bad -= 1
        if self.dies_at is not None:
            self.dies_at -= 1
            self.dead |= not self.dies_at
        return self.bad == -1

    def locate(self, offset):
        pin, field = divmod(offset - 0x100000, 0x1000)
        if pin not in self.pins or field not in (0, 4, 8, 12):
            raise Violation(f"access to {offset:#x}")
        return self.pins[pin], field

    def read(self, offset):
        if offset == 0x1f2000:
            return ONES if self.dead else self.storage
        pin, field = self.locate(offset)
        self.reads += 1
        if self.fails() or self.dead:
            return ONES
        return {0: pin.control, 4: pin.level & ~1 | pin.pad(), 8: pin.interrupt, 12: pin.status}[field]

    def write(self, offset, value):
        if offset == 0x1f2000:
            if value >> 1 != self.storage >> 1:
                raise Violation("unknown bits of the storage reset changed")
            if not self.dead and self.stuck is None:
                self.storage = value
            return
        pin, field = self.locate(offset)
        self.writes += 1
        if self.fails() or self.dead or field == self.stuck:
            return
        if field == 0:
            if (value ^ pin.control) & ~(0x13ff | STRONG):
                raise Violation("unknown control bits changed")
            pin.control = value
        elif field == 4:
            pin.level = value & 2
        elif field == 8:
            if (value ^ pin.interrupt) & ~0x71f:
                raise Violation("unknown interrupt bits changed")
            if (value ^ pin.interrupt) & (DETECT | 0xe):
                if value & ENABLE:
                    raise Violation("detector changed while the interrupt is enabled")
                pin.status = 1  # the hardware may latch a false edge here
            pin.interrupt = value
        else:
            if value:
                raise Violation("interrupt status is cleared by writing zero")
            pin.status = 0
        pin.settle()


class TlmmTest(LineBridge):
    source, harness = "ArtCore/Tlmm.c ArtCore/Line.c", "tlmm.c"

    def attach(self):
        device = self.start(Tlmm())
        self.assertEqual(self.call("o", POLLS, len(PINS), *PINS), [1, 0])
        self.assertEqual(device.writes, 0)
        return device

    def set(self, pin, function=0, milliamps=2, pull=NONE, drive=INPUT):
        return self.call("s", pin, function, milliamps, pull, drive)[0]

    def test_spi_pins(self):
        device = self.attach()
        for pin in SPI:
            self.assertEqual(self.set(pin, 1, 6), 1)
            # Function 1 at 6 mA, claimed from the other processor.
            self.assertEqual(device.pins[pin].control, 1 << 15 | SHARED | OWNED | 2 << 6 | 1 << 2)
        self.assertEqual(self.set(IRQ, 0, 8, UP), 1)
        self.assertEqual(device.pins[IRQ].control, 1 << 15 | 3 << 6 | 3)

    def test_all_settings(self):
        device = self.attach()
        for function in range(17):
            for milliamps in range(19):
                for pull in range(6):
                    for drive in range(4):
                        valid = (function <= 10 and milliamps in range(2, 17, 2) and pull in (NONE, DOWN, UP, I2C) and
                                 drive <= HIGH and (not function or drive == INPUT))
                        before = device.pins[SYNC].control
                        self.assertEqual(self.set(SYNC, function, milliamps, pull, drive), int(valid))
                        after = device.pins[SYNC].control
                        bias = UP | STRONG if pull == I2C else pull
                        expected = (1 << 15 | bias | function << 2 | (milliamps // 2 - 1) << 6 |
                                    (OUTPUT if drive else 0)) if valid else before
                        self.assertEqual(after, expected)

    def test_reset_line_has_no_glitch(self):
        for external in (0, 1):
            for old in (0, 2):
                for drive in (LOW, HIGH):
                    device = self.attach()
                    pin = device.pins[RESET]
                    pin.external, pin.level, pin.pads = external, old, [external]
                    self.assertEqual(self.set(RESET, 0, 2, NONE, drive), 1)
                    level = int(drive == HIGH)
                    self.assertEqual(pin.pads, [external] if external == level else [external, level])

    def test_reset_pulse(self):
        device = self.attach()
        pin = device.pins[RESET]
        self.assertEqual(self.call("w", RESET, 1), [0, 0])
        self.assertEqual(device.writes, 0)
        self.assertEqual(self.set(RESET, 0, 2, NONE, LOW), 1)
        for level in (1, 1, 0, 1):
            self.assertEqual(self.call("w", RESET, level), [1, 0])
            self.assertEqual(self.call("r", RESET), [1, level])
        self.assertEqual(pin.pads, [1, 0, 1, 0, 1])
        # A peripheral function ignores the latch, so a write is refused.
        for leftover in (0, OUTPUT):
            self.assertEqual(self.set(RESET, 1), 1)
            pin.control |= leftover
            self.assertEqual(self.call("w", RESET, 0), [0, 0])

    def test_shorted_output(self):
        """The latch is checked, the pad is reported separately."""
        device = self.attach()
        pin = device.pins[SUPPLY]
        pin.pad = lambda: 0
        self.assertEqual(self.set(SUPPLY, 0, 2, NONE, HIGH), 1)
        self.assertEqual(self.call("r", SUPPLY), [1, 0])

    def test_edges(self):
        for falling in (0, 1):
            device = self.attach()
            pin = device.pins[IRQ]
            active, idle = 1 - falling, falling
            self.assertEqual(self.set(IRQ, 0, 2, UP), 1)
            pin.outside(idle)
            self.assertEqual(self.call("a", IRQ, falling), [1, 0])
            self.assertEqual(pin.interrupt, 0x0e0 & ~0xc | 2 | DETECT | TARGET_US | (8 if falling else 4))
            # The false edge of the detector is gone.
            self.assertEqual(self.call("p", IRQ), [1, 0])
            pin.outside(active)
            self.assertEqual(self.call("p", IRQ), [1, 1])
            self.assertEqual(self.call("c", IRQ), [1, 0])
            pin.outside(idle)
            self.assertEqual(self.call("p", IRQ), [1, 0])
            # An edge during the service is kept.
            pin.outside(active)
            self.assertEqual(self.call("p", IRQ), [1, 1])
            # The firmware may have left the interrupt on. Arming again changes the
            # edge without raising the line.
            pin.interrupt |= ENABLE
            self.assertEqual(self.call("d", IRQ), [1, 0])
            self.assertEqual(pin.interrupt & (ENABLE | DETECT), DETECT)
            for edge in (active, idle):
                pin.interrupt |= ENABLE
                self.assertEqual(self.call("a", IRQ, edge), [1, 0])
                self.assertEqual((device.high(), pin.status), (False, 0))

    def watch(self, *pins):
        """Three users of the shared line, each waiting for a falling edge."""
        device = self.attach()
        for pin in pins:
            self.assertEqual(self.set(pin, 0, 2, UP), 1)
            self.assertEqual(self.call("a", pin, 1), [1, 0])
        self.begin(*pins)
        self.listen(*range(len(pins)))
        return device

    def pulse(self, device, *pins):
        for pin in pins:
            device.pins[pin].outside(0)
            device.pins[pin].outside(1)

    def test_shared_line(self):
        device = self.watch(IRQ, SUPPLY, SYNC)
        self.assertEqual(self.deliver(), (0, []))
        self.pulse(device, SUPPLY)
        self.assertEqual(self.deliver(), (1, [SUPPLY]))
        self.pulse(device, SYNC, IRQ, SUPPLY)
        # The user of SUPPLY does not listen yet.
        self.assertEqual(self.deliver(), (1, [IRQ, SYNC]))
        self.listen(1)
        self.assertEqual(self.deliver(), (1, [SUPPLY]))
        # A touch controller that repeats itself
        for _ in range(500):
            self.pulse(device, IRQ)
            self.deliver()
        self.assertEqual(self.counters, [3, 0, 0])
        self.listen(0)
        self.assertEqual(self.deliver(), (1, [IRQ]))
        # Polling another pin next to the line
        self.assertEqual(self.call("a", RESET, 1), [1, 0])
        self.pulse(device, RESET)
        self.assertEqual((self.deliver(), self.call("p", RESET)), ((0, []), [1, 1]))

    def test_line_revoked_and_stopped(self):
        device = self.watch(IRQ, SUPPLY)
        self.pulse(device, IRQ, SUPPLY)
        self.line("leave", 0)
        self.assertEqual(self.deliver(), (1, [SUPPLY]))
        self.pulse(device, IRQ)
        self.assertEqual(self.deliver(), (0, []))
        self.listen(1)
        self.line("stop")
        self.assertEqual(self.woken, [SUPPLY])
        reads, writes = device.reads, device.writes
        self.pulse(device, IRQ, SUPPLY)
        self.masked[0] = False
        self.line("interrupt")
        self.assertEqual((device.reads, device.writes, device.high()), (reads, writes, False))

    def test_line_timeout(self):
        device = self.watch(IRQ)
        self.assertEqual(self.line("check", 0), 0)
        for _ in range(SILENT_LIMIT):
            self.listen(0)
            self.pulse(device, IRQ)
            self.assertEqual((self.line("check", 0), device.pins[IRQ].status), (1, 0))
        # Without the interrupt the edge is still there for a user that polls.
        self.assertEqual((self.line("broken"), self.line("listen", 0)), (1, 0))
        self.pulse(device, IRQ)
        self.assertEqual(self.call("p", IRQ), [1, 1])

    def test_line_with_a_bad_access(self):
        """One access of the line fails alone. Every edge still reaches a user that sleeps when it may."""
        for number in itertools.count():
            device = self.attach()
            self.assertEqual((self.set(IRQ, 0, 2, UP), self.call("a", IRQ, 1)), (1, [1, 0]))
            self.begin(IRQ)
            device.bad = number
            for _ in range(3):
                listening = self.line("listen", 0)
                self.pulse(device, IRQ)
                woken = self.deliver()[1]
                if not listening:
                    left, device.bad = device.bad, None
                    self.assertEqual((woken, self.call("p", IRQ), self.call("c", IRQ)), ([], [1, 1], [1, 0]), number)
                    device.bad = left
                else:
                    self.assertEqual(woken, [IRQ], number)
            if device.bad >= 0:
                break
        self.assertGreater(number, 20)

    def test_line_after_a_dead_moment(self):
        """The block dies in the handler and comes back. The user of the pin was woken or is woken then."""
        for number in itertools.count(1):
            device = self.watch(IRQ, SUPPLY)
            self.pulse(device, IRQ)
            before, device.dies_at = device.reads + device.writes, number
            self.woken = []
            self.line("interrupt")
            over = device.reads + device.writes - before < number
            device.dies_at, device.dead = None, False
            self.assertEqual(self.woken + self.deliver()[1], [IRQ], number)
            self.listen(0)
            self.pulse(device, IRQ)
            self.assertEqual(self.deliver()[1], [IRQ])
            if over:
                break
        self.assertGreater(number, 4)

    def test_line_of_the_firmware(self):
        """A pin that the firmware left listening is turned off if the board knows it."""
        device = self.watch(IRQ)
        device.pins[SUPPLY].interrupt = DETECT | TARGET_US | ENABLE | 2 | 8
        self.pulse(device, SUPPLY)
        self.assertEqual(self.deliver(), (1, []))
        self.assertEqual(device.pins[SUPPLY].interrupt & ENABLE, 0)
        self.pulse(device, IRQ)
        self.assertEqual((self.deliver(), self.counters), ((1, [IRQ]), [2, 0, 0]))

    def test_line_refused(self):
        device = self.watch()
        self.assertEqual([self.line("join", pin, pin) for pin in (IRQ, 7, SUPPLY)], [0, 1, 2])
        # Not armed, not listed by the board, and armed for somebody else
        device.pins[SUPPLY].interrupt = DETECT | 2 | 8
        self.assertEqual([self.line("listen", place) for place in range(3)], [0, 0, 0])
        self.assertEqual(device.writes, 0)
        self.assertEqual(self.call("a", IRQ, 1), [1, 0])
        device.stuck = 8
        self.assertEqual(self.line("listen", 0), 0)
        device.stuck = None
        # A dead or stuck block raises the line for a moment at most.
        for name, value in (("dead", True), ("stuck", 8)):
            self.line("stop")
            self.line("start")
            self.listen(0)
            self.pulse(device, IRQ)
            setattr(device, name, value)
            self.assertEqual(self.deliver(), (IDLE_LIMIT, [IRQ]))
            device.dead, device.stuck = False, None

    def test_only_inputs_can_be_armed(self):
        device = self.attach()
        self.assertEqual(self.set(IRQ, 0, 2, NONE, LOW), 1)
        writes = device.writes
        self.assertEqual(self.call("a", IRQ, 1), [0, 0])
        self.assertEqual(self.call("a", SPI[0], 1), [1, 0])
        self.assertEqual(self.set(SPI[0], 1), 1)
        self.assertEqual(self.call("a", SPI[0], 1), [0, 0])
        self.assertEqual(device.pins[IRQ].interrupt, 0x0e2)
        self.assertGreater(device.writes, writes)

    def test_refused_writes(self):
        for field, calls in ((0, [("s", RESET, 0, 2, 0, HIGH), ("s", SPI[0], 1, 6, 0, INPUT)]),
                             (4, [("s", RESET, 0, 2, 0, HIGH)]), (8, [("a", IRQ, 1)])):
            for request in calls:
                device = self.attach()
                device.stuck = field
                self.assertEqual(self.call(*request), [0, 0])
                # A level that did not latch must never reach the pad.
                self.assertEqual(device.pins[RESET].pads, [1])
                self.assertFalse(device.high())
        device = self.attach()
        self.assertEqual(self.set(RESET, 0, 2, NONE, LOW), 1)
        device.stuck = 4
        self.assertEqual(self.call("w", RESET, 1), [0, 0])
        device = self.attach()
        self.assertEqual(self.call("a", IRQ, 1), [1, 0])
        device.pins[IRQ].interrupt |= ENABLE
        device.stuck = 8
        self.assertEqual(self.call("d", IRQ), [0, 0])

    def test_dead_bus(self):
        device = self.attach()
        device.dead = True
        for request in (("s", RESET, 0, 2, 0, HIGH), ("w", RESET, 1), ("r", RESET), ("a", IRQ, 1), ("d", IRQ),
                        ("p", IRQ), ("c", IRQ)):
            self.assertEqual(self.call(*request), [0, 0])
        self.assertEqual(device.writes, 0)

    def test_bus_lost_during_a_write(self):
        """All ones read back must not pass for a high level."""
        device = self.attach()
        self.assertEqual(self.set(RESET, 0, 2, NONE, LOW), 1)
        original = device.write

        def dying(offset, value):
            device.dead = True
            original(offset, value)
        device.write = dying
        self.assertEqual(self.call("w", RESET, 1), [0, 0])
        self.assertEqual(device.pins[RESET].pads[-1], 0)

    def test_random_sequences(self):
        rng = random.Random(226)
        device = self.attach()
        model = {pin: None for pin in PINS}
        for _ in range(4000):
            pin = rng.choice(PINS)
            action = rng.randrange(4)
            if action == 0:
                function = rng.choice((0, 0, 1, 10))
                setting = (function, rng.randrange(2, 17, 2), rng.choice((NONE, DOWN, UP, I2C)),
                           INPUT if function else rng.randrange(3))
                self.assertEqual(self.set(pin, *setting), 1)
                model[pin] = setting[0], setting[3]
            elif action == 1:
                output = model[pin] is not None and model[pin][0] == 0 and model[pin][1] != INPUT
                level = rng.randrange(2)
                self.assertEqual(self.call("w", pin, level)[0], int(output))
                if output:
                    model[pin] = 0, HIGH if level else LOW
            elif action == 2:
                device.pins[pin].outside(rng.randrange(2))
            state = model[pin]
            expected = device.pins[pin].external
            if state is not None and state[1] != INPUT:
                expected = int(state[1] == HIGH)
            self.assertEqual(self.call("r", pin), [1, expected])

    def test_storage_reset(self):
        device = self.attach()
        for asserted in (0, 1, 1, 0):
            self.assertEqual(self.call("u", asserted)[0], 1)
            self.assertEqual(device.storage & 1, 1 - asserted)
        device.stuck = 0
        self.assertEqual((self.call("u", 1)[0], self.call("u", 0)[0]), (0, 1))
        device.dead = True
        self.assertEqual(self.call("u", 0)[0], 0)


if __name__ == "__main__":
    unittest.main()
