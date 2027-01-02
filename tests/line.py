# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""The interrupt controller and the users of a line that many causes share."""
from bridge import ONES, Bridge

CALLS = ("open", "start", "stop", "interrupt", "join", "leave", "listen", "check", "broken")
NOBODY = ONES       # what joining returns without a place
IDLE_LIMIT, SILENT_LIMIT = 32, 3


class LineBridge(Bridge):
    """The simulated device tells with high(line) whether it raises a line."""

    def setUp(self):
        # Attaching a handler also lets the interrupt through.
        self.masked = [False, False]
        self.woken = []
        self.counters = [0, 0, 0]   # interrupts, those without a cause, events without an interrupt

    def notice(self, kind, *numbers):
        if kind == b"m":
            self.masked[numbers[0]] = bool(numbers[1])
        elif kind == b"k":
            self.woken.append(numbers[0])
        else:
            self.fail(kind)

    def line(self, name, *values, which=0):
        result, *self.counters = self.call("J", which, CALLS.index(name), *values)
        return result

    def deliver(self, which=0, limit=40):
        """Interrupt the processor as long as the line is high. Returns how often, and who was woken."""
        count, self.woken = 0, []
        while self.device.high(which) and not self.masked[which]:
            count += 1
            self.assertLessEqual(count, limit, "the line stays high")
            self.line("interrupt", which=which)
        return count, self.woken

    def begin(self, *causes, which=0):
        """Open and start the line. The user of each cause has the number of the cause."""
        self.assertEqual((self.line("open", which=which), self.line("start", which=which)), (1, 1))
        places = [self.line("join", cause, cause, which=which) for cause in causes]
        self.assertEqual(places, list(range(len(causes))))

    def listen(self, *places, which=0):
        self.assertEqual([self.line("listen", place, which=which) for place in places], [1] * len(places))
