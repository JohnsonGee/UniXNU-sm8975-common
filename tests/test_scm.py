# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the secure world calls of the kit against a simulated secure world."""
import itertools
import unittest

from bridge import ONES, Bridge, Violation

INTERRUPTED, SLEEP, WAKE = 1, 2, 3
BUSY, UNKNOWN, FAILED = -12 & 2**64 - 1, -1 & 2**64 - 1, -2 & 2**64 - 1
SUPPORTED, INIT, SETUP, AUTH, SHUTDOWN = 0x42000207, 0x42000201, 0x42000202, 0x42000205, 0x42000206
AVAILABLE, WOKEN, RESUME, EVENT = 0x42000601, 0x42002401, 0x42002402, 0x42002403
APERTURE, REGISTERS = 0x42000c1b, 0x42002801
ADSP, GPU = 1, 13
METADATA, REGION, BYTES = 0x8_81235000, 0xa1381000, 0x5f00000
STEPS = (("i", INIT, METADATA), ("m", SETUP, REGION, BYTES), ("a", AUTH))


class Secure:
    """Every call ends at once unless a test lists turns for it first."""

    def __init__(self):
        self.time = 0
        self.processors = {ADSP, GPU}
        self.functions = {n & 0x3fffffff for n in (
            AVAILABLE, SUPPORTED, INIT, SETUP, AUTH, SHUTDOWN, APERTURE, REGISTERS)}
        self.answers = {}        # function: x0 and x1 in place of success
        self.turns = []          # what the next calls do before they end
        self.events = []         # pauses until a queue wakes up, and the kind of event
        self.log = []            # calls that ended, with their arguments
        self.entries = 0
        self.session = 0x5e550000
        self.open = None         # the interrupted call
        self.asleep = None       # queue, call number and the call that waits
        self.woken = None
        self.x = None

    def tick(self):
        self.time += 1

    def read(self, register):
        return self.x[register]

    def write(self, *x):
        self.entries += 1
        if self.open:
            sent, session, call = self.open
            if x != (INTERRUPTED, *sent[1:6], session, 0):
                raise Violation(f"resumed as {x}")
            self.open = None
            answer = self.work(sent, call)
        else:
            if x[6:] != (0, 0):
                raise Violation(f"extra arguments {x}")
            answer = self.run(x)
        # The other registers hold leftovers.
        self.x = [*answer, *(0xdead0000 + i for i in range(8))][:8]

    def run(self, sent):
        call = sent
        function, kinds, *arguments = sent[:6]
        if function == EVENT:
            if kinds or any(arguments):
                raise Violation("arguments of an event")
            return self.event()
        if function in (RESUME, WOKEN):
            number = arguments[0]
            if kinds != 1 or any(arguments[1:]):
                raise Violation("arguments of a wait")
            waiting, self.asleep = self.asleep, None
            if not waiting or number != waiting[1] or function != waiting[2]:
                raise Violation("end of a wait that does not exist")
            if function == RESUME and self.woken != waiting[0]:
                raise Violation("the call is still asleep")
            self.woken = None
            call = waiting[3]
        elif self.asleep:
            raise Violation("a call while another one is asleep")
        return self.work(sent, call)

    def work(self, sent, call):
        if self.turns:
            turn, *rest = self.turns.pop(0)
            if turn == INTERRUPTED:
                self.session += 1
                self.open = sent, self.session, call
                return 1, 0xbad, 0xbad, 0xbad, 0xbad, 0xbad, self.session
            if turn in (SLEEP, WAKE):
                queue, number = rest
                self.asleep = queue, number, RESUME if turn == SLEEP else WOKEN, call
                if turn == SLEEP:
                    self.slept = self.time
                return turn, queue, number, 1
            return turn, *rest
        self.log.append(call[:6])
        return self.finish(*call[:6])

    def event(self):
        if not self.events:
            return 0, 0, 0, 0
        delay, queue, kind = self.events[0]
        if self.time - self.slept < delay:
            return 0, 0, 0, 0
        self.events.pop(0)
        if kind in (1, 2):
            self.woken = queue
        return 0, queue, kind, 0

    def finish(self, function, kinds, *arguments):
        if function in self.answers:
            return self.answers[function]
        if function & 0x3fffffff not in self.functions:
            return UNKNOWN, 0
        if kinds != {INIT: 0x82, SETUP: 3, APERTURE: 4}.get(function, 1) or any(arguments[kinds & 15:]):
            raise Violation(f"argument types {kinds:#x}")
        if function == AVAILABLE:
            return 0, int(arguments[0] in self.functions)
        if function in (APERTURE, REGISTERS):
            return 0, 7
        if function == SUPPORTED:
            return 0, int(arguments[0] in self.processors)
        return (0, 0) if arguments[0] in self.processors else (0, 2)


class ScmTest(Bridge):
    source, harness = "ArtCore/Scm.c", "scm.c"

    def attach(self):
        device = self.start(Secure())
        self.assertEqual(self.call("o"), [1, 0, 1])
        device.log.clear()
        return device

    def test_steps(self):
        device = self.attach()
        for processor in (ADSP, GPU, ADSP):
            self.assertEqual(self.call("s", processor), [1, 0, 1])
            for op, _, *arguments in STEPS:
                self.assertEqual(self.call(op, processor, *arguments), [1, 0, 0])
            self.assertEqual(self.call("x", processor), [1, 0, 0])
            self.assertEqual(device.log, [
                (AVAILABLE, 1, SUPPORTED & 0x3fffffff, 0, 0, 0), (SUPPORTED, 1, processor, 0, 0, 0),
                (INIT, 0x82, processor, METADATA, 0, 0), (SETUP, 3, processor, REGION, BYTES, 0),
                (AUTH, 1, processor, 0, 0, 0), (SHUTDOWN, 1, processor, 0, 0, 0)])
            device.log.clear()
        self.assertEqual(device.time, 0)

    def test_open(self):
        for answer in ((UNKNOWN, 0), (UNKNOWN, 1), (0, 0), (0, 2), (FAILED, 1)):
            device = self.start(Secure())
            device.answers[AVAILABLE] = answer
            self.assertEqual(self.call("o"), [0, *answer])
            entries = device.entries
            for op, _, *arguments in STEPS:
                self.assertEqual(self.call(op, ADSP, *arguments)[0], 0)
            self.assertEqual((self.call("s", ADSP)[0], self.call("x", ADSP)[0], device.entries), (0, 0, entries))
            device.answers.clear()
            self.assertEqual((self.call("o")[0], self.call("s", ADSP)[0]), (1, 1))

    def test_supported(self):
        device = self.attach()
        self.assertEqual(self.call("s", 2), [0, 0, 0])
        device.functions.remove(SUPPORTED & 0x3fffffff)
        self.assertEqual(self.call("s", ADSP), [0, 0, 0])
        self.assertEqual([c[0] for c in device.log], [AVAILABLE, SUPPORTED, AVAILABLE])
        device = self.attach()
        for function, answer in itertools.product((AVAILABLE, SUPPORTED), ((FAILED, 1), (UNKNOWN, 0), (0, 0))):
            device.answers = {function: answer}
            self.assertEqual(self.call("s", ADSP), [0, *answer])

    def test_errors(self):
        device = self.attach()
        for op, function, *arguments in (*STEPS, ("x", SHUTDOWN)):
            for answer in ((UNKNOWN, 0), (FAILED, 0), (0, 1), (0, UNKNOWN), (1 << 32, 0), (4, 0), (0xfffffffb, 0)):
                device.answers = {function: answer}
                self.assertEqual(self.call(op, ADSP, *arguments), [0, *answer])
            device.answers.clear()
            self.assertEqual(self.call(op, ADSP, *arguments), [1, 0, 0])
        self.assertEqual(device.time, 0)

    def test_gpu(self):
        device = self.attach()
        device.turns = [[INTERRUPTED], [SLEEP, 1, 5]]
        device.events = [(0, 1, 1)]
        self.assertEqual((self.call("g", 15), self.call("c", 4), self.call("c", 255)), ([1, 0, 7],)*3)
        self.assertEqual(device.log, [(REGISTERS, 1, 15, 0, 0, 0), (APERTURE, 4, 0xffff0004, ONES, ONES, ONES),
                                      (APERTURE, 4, 0xffff00ff, ONES, ONES, ONES)])
        entries = device.entries
        for context in (256, 0x10005, ONES):
            self.assertEqual(self.call("c", context)[0], 0)
        self.assertEqual(device.entries, entries)
        for answer, result in ((-4 & 2**64 - 1, 2), (-4 & ONES, 2), (UNKNOWN, 0), (FAILED, 0), (4, 0), (BUSY, 0)):
            device.answers = {REGISTERS: (answer, 0), APERTURE: (answer, 0)}
            self.assertEqual((self.call("g", 15), self.call("c", 5)), ([result, answer, 0], [0, answer, 0]))

    def test_busy_aperture(self):
        """The vendor driver asks once more after the usual repetitions."""
        device = self.attach()
        for times, done in ((21, 1), (22, 1), (43, 1), (44, 0)):
            device.time = 0
            device.turns = [[BUSY, 9]] * times
            self.assertEqual(self.call("c", 5), [1, 0, 7] if done else [0, BUSY, 9])
            self.assertEqual((device.time, device.turns), (30*(times - (times > 21) - (times > 43)), []))
        entries = device.entries
        device.turns = [[FAILED, 0]]
        self.assertEqual((self.call("c", 5)[0], device.entries - entries), (0, 1))
        # It closes while the second try sleeps.
        device.turns = [[BUSY, 9]] * 22 + [[SLEEP, 4, 0x77]]
        self.assertEqual((self.call("c", 5), self.call("c", 5)[0], self.call("g", 15)[0]), ([0, SLEEP, 4], 0, 0))

    def test_bad_memory(self):
        device = self.attach()
        entries = device.entries
        for metadata in (0, 1, METADATA + 4, METADATA + 0x800):
            self.assertEqual(self.call("i", ADSP, metadata)[0], 0)
        for address, size in ((0, BYTES), (REGION, 0), (REGION + 0x800, BYTES), (2**64 - 0x2000, 0x2000)):
            self.assertEqual(self.call("m", ADSP, address, size)[0], 0)
        self.assertEqual(device.entries, entries)
        self.assertEqual(self.call("m", ADSP, 2**64 - 0x2000, 0x1fff)[0], 1)

    def test_interrupted(self):
        """The session changes with every return and nothing else does."""
        device = self.attach()
        for op, function, *arguments in STEPS:
            for times in (1, 2, 300):
                device.turns = [[INTERRUPTED]] * times
                entries = device.entries
                self.assertEqual(self.call(op, ADSP, *arguments), [1, 0, 0])
                self.assertEqual((device.entries - entries, device.log.pop()[0]), (times + 1, function))
        device.turns = [[INTERRUPTED], [FAILED, 7]]
        self.assertEqual(self.call("a", ADSP), [0, FAILED, 7])
        self.assertEqual(device.time, 0)

    def test_busy(self):
        device = self.attach()
        for busy in (BUSY, 0xfffffff4):
            for times in (1, 21, 22):
                device.time = 0
                device.turns = [[busy, 9]] * times
                done = times < 22
                self.assertEqual(self.call("m", ADSP, REGION, BYTES), [1, 0, 0] if done else [0, busy, 9])
                self.assertEqual((device.time, device.turns), (30*min(times, 21), []))
        self.assertEqual(self.call("x", ADSP), [1, 0, 0])

    def test_sleep(self):
        for delay, kind in ((0, 1), (1, 2), (700, 1), (5000, 1)):
            device = self.attach()
            device.turns = [[SLEEP, 4, 0x77]]
            # Other queues and events without a wake are passed over.
            device.events = [(0, 9, 1), (0, 4, 0), (0, 4, 3), (delay, 4, kind)]
            self.assertEqual(self.call("a", ADSP), [1, 0, 0])
            self.assertEqual((device.time, device.events), (max(delay, 3), []))
            self.assertEqual(device.log, [(AUTH, 1, ADSP, 0, 0, 0)])

    def test_sleep_mixed(self):
        device = self.attach()
        device.turns = [[INTERRUPTED], [SLEEP, 1, 5], [INTERRUPTED], [WAKE, 2, 6], [SLEEP, 1, 7], [BUSY, 0],
                        [INTERRUPTED], [SLEEP, 1, 8]]
        device.events = [(3, 1, 1), (4, 1, 2), (0, 1, 1)]
        self.assertEqual(self.call("m", GPU, REGION, BYTES), [1, 0, 0])
        self.assertEqual((device.turns, device.events, device.time), ([], [], 37))
        self.assertEqual(device.log, [(SETUP, 3, GPU, REGION, BYTES, 0)])

    def test_never_woken(self):
        device = self.attach()
        device.turns = [[SLEEP, 4, 0x77]]
        self.assertEqual(self.call("i", ADSP, METADATA), [0, SLEEP, 4])
        self.assertEqual(device.time, 5000)
        # The call is still in the secure world, so nothing else enters it.
        entries = device.entries
        self.assertEqual((self.call("x", ADSP)[0], self.call("s", ADSP)[0], device.entries), (0, 0, entries))

    def test_wakes_without_end(self):
        device = self.attach()
        device.turns = [[WAKE, 2, 6]] * 100
        self.assertEqual(self.call("a", ADSP), [0, WAKE, 2])
        self.assertEqual((len(device.turns), self.call("a", ADSP)[0]), (35, 0))
        device = self.attach()
        device.turns = [[WAKE, 2, 6]] * 64
        self.assertEqual(self.call("a", ADSP), [1, 0, 0])


if __name__ == "__main__":
    unittest.main()
