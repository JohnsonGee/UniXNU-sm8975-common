# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run a shared interrupt line against a simulated block and interrupt controller."""
import random
import unittest

from bridge import ONES, Violation
from line import IDLE_LIMIT, NOBODY, SILENT_LIMIT, LineBridge


class Block:
    def __init__(self):
        self.on, self.events = set(), set()
        self.accepts = True      # whether turning a cause on works
        self.sure = True         # whether taking an event works, and not only turning the cause off
        self.stuck = False       # the line is high for a reason that nobody knows
        self.stopped = False     # without clocks
        self.accesses = 0

    def raised(self):
        return sorted(self.on & self.events)

    def high(self, which=0):
        return bool(self.raised()) or self.stuck

    def access(self):
        if self.stopped:
            raise Violation("access without clocks")
        self.accesses += 1

    def read(self, offset):
        self.access()
        return {8: (self.raised() or [ONES])[0], 16: int(self.accepts), 20: int(self.sure)}[offset]

    def write(self, offset, value):
        self.access()
        if offset == 0:
            if value in self.on:
                raise Violation("turned on twice")
            if self.accepts:
                self.on.add(value)
        else:
            self.on.discard(value)
            if offset == 12 and self.sure:
                self.events.discard(value)


class LineTest(LineBridge):
    source, harness = "ArtCore/Line.c", "line.c"

    def attach(self, *causes):
        device = self.start(Block())
        self.begin(*causes)
        return device

    def test_shared(self):
        """Each event wakes its own user, and several at once cost one interrupt."""
        device = self.attach(5, 70, 900)
        self.listen(0, 1, 2)
        device.events = {70}
        self.assertEqual(self.deliver(), (1, [70]))
        device.events = {5, 900}
        self.assertEqual(self.deliver(), (1, [5, 900]))
        # None of them is on now.
        device.events = {5, 70, 900}
        self.assertEqual(self.deliver(), (0, []))
        self.listen(1)
        self.assertEqual(self.deliver(), (1, [70]))
        self.assertEqual(self.counters, [3, 0, 0])

    def test_places(self):
        device = self.attach(*range(100, 132))
        self.assertEqual(self.line("join", 1, 1), NOBODY)
        self.line("leave", 7)
        self.assertEqual(self.line("join", 131, 1), NOBODY)   # somebody has it
        self.assertEqual(self.line("join", 1, 1), 7)
        self.line("leave", 31)
        for place in (31, 32, 33, 0x7fffffff, 0x80000000, ONES):
            self.line("leave", place)
            self.assertEqual((self.line("listen", place), self.line("check", place)), (0, 0))
        self.assertEqual(device.accesses, 0)
        self.listen(*range(31))
        device.events = set(range(200))
        self.assertEqual(self.deliver(), (1, [*range(100, 107), 1, *range(108, 131)]))

    def test_repeated(self):
        """A device that repeats itself costs one interrupt per look, and the last event is never lost."""
        device = self.attach(5, 6)
        self.listen(0, 1)
        for _ in range(1000):
            device.events.add(5)
            self.deliver()
        self.assertEqual(self.counters, [1, 0, 0])
        for _ in range(3):
            self.listen(0)
            self.assertEqual(self.deliver(), (1, [5]))
            device.events.add(5)
        # Listening again and again is harmless.
        self.listen(0, 0, 0)
        self.assertEqual(self.deliver(), (1, [5]))

    def test_revoked(self):
        device = self.attach(5, 6)
        self.listen(0, 1)
        device.events = {5, 6}
        # The interrupt is on its way while the user leaves.
        self.line("leave", 0)
        self.assertEqual(self.deliver(), (1, [6]))
        self.listen(1)
        self.assertEqual((self.deliver(), device.on), ((0, []), {6}))
        self.assertEqual((self.line("listen", 0), self.line("check", 0)), (0, 0))
        # The next user of the place gets its own events only.
        self.assertEqual(self.line("join", 7, 7), 0)
        self.assertEqual(self.deliver(), (0, []))
        self.listen(0)
        device.events |= {7}
        self.assertEqual(self.deliver(), (1, [7]))
        # Nobody was left on, and the line is not touched.
        self.line("leave", 1)
        self.line("leave", 0)
        self.assertEqual(device.on, set())

    def test_stopped(self):
        device = self.attach(5, 6, 7)
        self.listen(0, 1)
        self.assertEqual(self.line("start"), 0)
        self.woken = []
        self.line("stop")
        # Those who wait notice it, the third one does not wait.
        self.assertEqual((self.woken, device.on, self.masked[0]), ([5, 6], set(), True))
        device.stopped = True
        self.woken = []
        # An interrupt that was on its way
        self.masked[0] = False
        self.line("interrupt")
        self.assertEqual((self.masked[0], self.counters), (True, [1, 1, 0]))
        self.assertEqual((self.line("listen", 0), self.line("check", 0)), (0, 0))
        self.line("stop")
        # Coming and going is still possible.
        self.line("leave", 1)
        self.assertEqual(self.line("join", 8, 8), 1)
        self.assertEqual(self.woken, [])
        device.stopped = False
        self.assertEqual((self.line("start"), self.masked[0]), (1, False))
        device.events = {5, 6, 8}
        self.assertEqual(self.deliver(), (0, []))
        self.listen(0, 1)
        self.assertEqual(self.deliver(), (1, [5, 8]))

    def test_before_the_start(self):
        device = self.start(Block())
        self.assertEqual(self.line("open"), 1)
        device.stopped = True
        self.line("interrupt")
        self.assertTrue(self.masked[0])
        self.assertEqual((self.line("join", 5, 5), self.line("listen", 0)), (0, 0))
        device.stopped = False
        self.assertEqual(self.line("start"), 1)
        self.listen(0)
        device.events = {5}
        self.assertEqual(self.deliver(), (1, [5]))

    def test_timeout(self):
        """A lost interrupt is found by the look after a timeout, and a line that never interrupts is given up."""
        device = self.attach(5, 6)
        self.listen(0, 1)
        self.assertEqual((self.line("check", 0), self.counters), (0, [0, 0, 0]))
        self.woken = []
        device.events = {5, 6}
        self.assertEqual((self.line("check", 0), self.counters), (1, [0, 0, 1]))
        # The one that asked knows, and the other one is woken.
        self.assertEqual(self.woken, [6])
        accesses = device.accesses
        self.assertEqual((self.line("check", 1), device.accesses), (1, accesses))
        for late in range(1, SILENT_LIMIT - 1):
            self.listen(0)
            device.events = {5}
            self.assertEqual((self.line("check", 0), self.line("broken")), (1, 0))
        # An interrupt shows that the line works.
        self.listen(0)
        device.events = {5}
        self.assertEqual(self.deliver(), (1, [5]))
        for late in range(SILENT_LIMIT):
            self.assertEqual(self.line("broken"), 0)
            self.listen(0)
            device.events = {5}
            self.listen(1)
            self.woken = []
            self.assertEqual(self.line("check", 0), 1)
        # Both have to poll from now on. The other one waited and hears of it.
        self.assertEqual((self.line("broken"), self.woken, device.on, self.masked[0]), (1, [6], set(), True))
        self.assertEqual([self.line(name, 0) for name in ("listen", "check")], [0, 0])
        self.assertEqual(self.counters, [1, 0, SILENT_LIMIT - 1 + SILENT_LIMIT])
        # Starting again is another chance.
        self.line("stop")
        self.assertEqual(self.line("start"), 1)
        self.listen(0)
        device.events = {5}
        self.assertEqual(self.deliver(), (1, [5]))

    def test_unknown_reason(self):
        """A line that stays high without a cause does not keep the processor busy."""
        device = self.attach(5, 6)
        self.listen(0)
        device.stuck = True
        self.assertEqual(self.deliver(), (IDLE_LIMIT, [5]))
        self.assertEqual((self.masked[0], self.line("broken"), device.on), (True, 1, set()))
        self.assertEqual(self.line("listen", 0), 0)
        # A single one in between does not count, whatever their total is.
        device = self.attach(5, 6)
        self.masked[0] = False
        for _ in range(3):
            for _ in range(IDLE_LIMIT - 1):
                self.line("interrupt")
            self.listen(0)
            device.events = {5}
            self.assertEqual(self.deliver(), (1, [5]))
        self.assertEqual(self.line("broken"), 0)
        # An interrupt without a cause still shows that the line has the right number.
        for _ in range(2 * SILENT_LIMIT):
            self.listen(0)
            device.events = {5}
            self.assertEqual(self.line("check", 0), 1)
            self.line("interrupt")
        self.assertEqual(self.line("broken"), 0)

    def test_unsure(self):
        """The user of a cause that does not confirm that it is off is woken, and the event is not lost."""
        device = self.attach(5, 6)
        self.listen(0, 1)
        device.sure = False
        device.events = {5}
        self.assertEqual((self.deliver(), self.counters, device.on), ((1, [5]), [1, 1, 0], {6}))
        device.sure = True
        self.listen(0)
        self.assertEqual((self.deliver(), self.counters), ((1, [5]), [2, 1, 0]))

    def test_refused(self):
        """A cause that cannot be turned on leaves its user polling."""
        device = self.attach(5)
        device.accepts = False
        self.assertEqual((self.line("listen", 0), self.line("check", 0)), (0, 1))
        device.accepts = True
        self.listen(0)
        device.events = {5}
        self.assertEqual(self.deliver(), (1, [5]))

    def test_nothing_is_lost(self):
        """Users that come, go, wait and time out while interrupts are late or lost see every event."""
        late = 0
        for seed in range(6):
            rng = random.Random(seed)
            device = self.start(Block())
            self.setUp()
            self.begin(*range(8))
            waits, made, seen = [False] * 8, [0] * 8, [0] * 8

            def look(user):
                waits[user] = bool(self.line("listen", user))
                seen[user] = made[user]
            for _ in range(700):
                user, action = rng.randrange(8), rng.randrange(9)
                self.woken = []
                if action < 3:
                    made[user] += 1
                    device.events.add(user)
                elif action < 5:
                    self.deliver()
                elif action == 5 and not waits[user]:
                    look(user)
                elif action == 6 and waits[user]:
                    # The timeout of somebody, without a late interrupt in the way
                    late += device.high()
                    if self.line("check", user):
                        waits[user] = False
                elif action == 7 and rng.randrange(4) == 0:
                    self.line("stop")
                    self.assertEqual(sorted(self.woken), [u for u in range(8) if waits[u]])
                    self.assertEqual(self.line("start"), 1)
                elif action == 8:
                    self.line("leave", user)
                    waits[user] = False
                    self.assertEqual(self.line("join", user, user), user)
                for other in self.woken:
                    self.assertTrue(waits[other], "woken although it does not wait")
                    waits[other] = False
                if self.line("broken"):
                    self.assertFalse(any(waits))
                    self.line("stop")
                    self.line("start")
            self.deliver()
            for other in self.woken:
                waits[other] = False
            for user in range(8):
                if waits[user]:
                    self.assertEqual(seen[user], made[user], "an event was lost")
        self.assertGreater(late, 5)


if __name__ == "__main__":
    unittest.main()
