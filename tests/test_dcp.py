# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Watch, stop and start the simulated display processor, and show a picture again after a crash."""
import unittest

from display import (AWAKE, BASE, CODE, DCP_HOST, DONE, DTB, GONE, INIT_IMAGE, LOST, PLACES, SETUP, SHUTDOWN, UNKNOWN,
                     DisplayBridge, panel, rear)
from remote import FATAL, HANDOVER, READY
from test_display import FIRST, SECOND, pattern
from test_image import parts
from test_scm import AUTH

OFF, STARTING, RUNNING, CRASHED = range(4)
STOPS = [(SHUTDOWN, CODE), (SHUTDOWN, DTB)]
STEPS = [(f, p) for p in (DTB, CODE) for f in (INIT_IMAGE, SETUP, AUTH)]


class Dcp(DisplayBridge):
    def check_off(self, state=OFF):
        self.assertEqual(self.device.secure.steps, {CODE: "off", DTB: "off"})
        self.assertEqual(self.call("P"), [state])

    def test_taken_over(self):
        """One that runs already is not started again."""
        phone = self.processor()
        self.assertEqual((self.call("P"), self.call("G"), phone.secure.story), ([RUNNING], [0, RUNNING], []))
        self.assertEqual((self.call("g"), phone.time), ([1], 2))
        self.assertEqual([heard[3] for heard in phone.secure.bits.heard[-2:]], [1 << 8, 0])
        self.assertEqual(self.call("x"), [1, OFF])
        self.assertEqual((self.call("x"), self.call("g"), self.call("b")), ([1, OFF], [0], [OFF]))
        self.assertEqual(phone.secure.story, STOPS)
        self.check_off()

    def test_dead_before_us(self):
        phone = self.processor()
        phone.secure.bits.raise_bits(FATAL)
        self.assertEqual(self.call("D", phone.size), [1, CRASHED])
        self.assertEqual((self.call("g"), self.call("G"), self.call("x")), ([0], [0, CRASHED], [1, OFF]))
        self.assertEqual(self.call("G"), [1, RUNNING])

    def test_life(self):
        phone = self.processor(runs=False)
        world = phone.secure
        for _ in range(3):
            world.story.clear()
            phone.time = 0
            self.assertEqual((self.call("P"), self.call("G"), phone.time), ([OFF], [1, RUNNING], 8))
            self.assertEqual(world.story, STEPS)
            self.assertEqual((self.call("g"), self.call("G")), ([1], [0, RUNNING]))
            # Nobody asks the firmware first, since it has no way to hear that.
            world.story.clear()
            self.assertEqual((self.call("x"), world.story), ([1, OFF], STOPS))
            self.check_off()

    def test_fixed_place(self):
        phone = self.processor(runs=False)
        for index, processor in enumerate((DTB, CODE)):
            self.image(index, processor, parts(False, PLACES[processor][1], 2))
        self.assertEqual(self.call("G"), [1, RUNNING])
        self.assertNotIn(SETUP, [s[0] for s in phone.secure.story])

    def test_refused(self):
        """After a failure nothing is left behind and the next start works."""
        world = self.processor(runs=False).secure
        failures = [("refused", {step}) for step in STEPS]
        failures += [("refuse_load", (processor, index)) for processor in (DTB, CODE) for index in (1, 2)]
        for name, value in failures:
            old = getattr(world, name)
            setattr(world, name, value)
            self.assertEqual(self.call("G"), [0, OFF], (name, value))
            self.check_off()
            # The code has no memory yet while the first part is loaded.
            self.assertEqual((SHUTDOWN, CODE) in world.story, (INIT_IMAGE, CODE) in world.story)
            setattr(world, name, old)
            self.assertEqual((self.call("G"), self.call("x")), ([1, RUNNING], [1, OFF]))
            world.story.clear()
        for processor in (DTB, CODE):
            world.processors.remove(processor)
            self.assertEqual((self.call("G"), world.story), ([0, OFF], []))
            world.processors.add(processor)

    def test_slow_start(self):
        phone = self.processor(runs=False)
        for plan, result, pauses in (
                ([(3, 0)], 0, 5000), ([], 0, 5000), ([(3, 0), (5001, HANDOVER | READY)], 0, 5000), ([(3, 0), (4, READY)], 0, 5000),
                ([(3, 0), (4000, HANDOVER), (9001, READY)], 0, 9000), ([(3, 0), (6, FATAL)], 0, 6),
                ([(3, 0), (5, HANDOVER), (7, FATAL | READY)], 0, 7), ([(3, 0), (5000, HANDOVER), (10000, READY)], 1, 10000),
                ([(3, 0), (4, READY), (9, HANDOVER)], 1, 9)):
            phone.secure.bits.plan = plan
            phone.time = 0
            self.assertEqual((self.call("G"), phone.time), ([result, RUNNING if result else OFF], pauses), plan)
            self.assertEqual(self.call("x"), [1, OFF])
            self.check_off()

    def test_old_bits(self):
        """What an earlier run left in the memory is not about this one."""
        bits = self.processor().secure.bits
        for levels in (FATAL | READY, HANDOVER | FATAL):
            self.assertEqual(self.call("x"), [1, OFF])
            bits.show(levels)
            self.assertEqual((self.call("P"), self.call("G")), ([OFF], [1, RUNNING]))

    def test_ping(self):
        phone = self.processor()
        bits = phone.secure.bits
        for answer, want in ((None, 0), (5001, 0), (0, 1)):
            bits.answer, phone.time = answer, 0
            bits.levels &= ~bits.PONG
            bits.show(bits.levels)
            self.call("P")
            bits.todo.clear()
            self.assertEqual((self.call("g"), bits.heard[-1][3]), ([want], 0))
            self.assertEqual(phone.time, 1 if want else 5000)
        # No answer is for the caller to judge, and a crash ends the wait.
        self.assertEqual(self.call("P"), [RUNNING])
        bits.answer, phone.time = None, 0
        bits.todo = [(bits.since + 7, FATAL)]
        self.assertEqual((self.call("g"), phone.time, self.call("P")), ([0], 7, [CRASHED]))

    def test_no_way_back(self):
        """The memory stays with the secure world until both parts are off."""
        phone = self.processor()
        world = phone.secure
        for processor in (CODE, DTB):
            for starts in (True, False):
                if not starts:
                    self.assertEqual(self.call("x"), [1, OFF])
                world.refused = {(SHUTDOWN, processor)} | (set() if starts else {(AUTH, CODE)})
                if not starts:
                    self.assertEqual(self.call("G"), [0, CRASHED])
                world.story.clear()
                for _ in range(2):
                    self.assertEqual((self.call("x"), self.call("G")), ([0, CRASHED], [0, CRASHED]))
                    self.assertEqual(world.story[-1], (SHUTDOWN, processor))
                # What is off already is not turned off twice.
                self.assertLessEqual(world.story.count((SHUTDOWN, CODE)), 2 if processor == CODE else 1)
                world.refused = set()
                self.assertEqual(self.call("x"), [1, OFF])
                self.check_off()
                self.assertEqual(self.call("G"), [1, RUNNING])

    def test_lock(self):
        """It may have died with the lock of the shared memory."""
        phone = self.processor()
        phone.owner, phone.dead, phone.stuck = DCP_HOST + 1, {DCP_HOST}, True
        self.assertEqual(self.call("x"), [0, CRASHED])
        phone.stuck = False
        self.assertEqual((self.call("x"), phone.owner), ([1, OFF], 0))
        self.check_off()

    def picture(self, screen, address, turn):
        phone = self.device
        phone.pictures[address] = drawn = pattern(screen, turn)
        result, number = self.call("s", screen, address, (4832, 2384)[screen], 0x02000005)
        self.assertEqual((result, self.call("w", screen, number, 84)), (DONE, [1]))
        glass = phone.firmware.screens[phone.firmware.ids[screen]].glass
        self.assertEqual(b"".join(glass), drawn)

    def light(self):
        """Everything from an open link to a picture on both screens."""
        self.assertEqual((self.call("L", BASE), self.call("C"), self.call("O")), ([1], [1, AWAKE], [DONE]))
        for screen, one in enumerate((panel(), rear())):
            self.assertEqual(self.describe(screen, one, screen), DONE)
            self.assertEqual(self.call("n", screen, 0), [DONE])
            self.picture(screen, (FIRST, SECOND)[screen], 1)

    def test_crash_with_pictures(self):
        """It dies with each command. The link, the screens and the processor all find out and start again."""
        for command, op in ((0x02000003, None), (0x02000008, ("f", 0)), (0x02000009, ("f", 1)), (0x02000001, None)):
            phone = self.processor()
            self.light()
            phone.firmware.crash_at = command
            if op:
                self.assertEqual(self.call(*op), [UNKNOWN])
            else:
                result, number = self.call("s", 0, FIRST, 4832, 0x02000005)
                self.assertEqual((result, self.call("w", 0, number, 84)), (DONE, [0]))
                self.assertEqual(self.call("f", 0), [UNKNOWN])
            self.assertEqual(self.info()[1][1 if op == ("f", 1) else 0]["state"], LOST)
            phone.firmware.crash_at = None
            # The watchdog interrupt arrives, and the memory comes back only with the stop.
            self.assertEqual((self.call("b"), self.call("x"), self.call("G")), ([CRASHED], [1, OFF], [1, RUNNING]))
            self.light()

    def test_crash_while_connecting(self):
        phone = self.processor()
        phone.firmware.dead = True
        self.assertEqual((self.call("L", BASE), self.call("C")), ([1], [0, GONE]))
        self.assertEqual((self.call("g"), self.call("x"), self.call("G")), ([1], [1, OFF], [1, RUNNING]))
        self.light()


if __name__ == "__main__":
    unittest.main()
