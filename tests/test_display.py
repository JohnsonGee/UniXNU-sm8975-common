# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Show pictures on two simulated screens through the simulated firmware of the display processor."""
import struct
import unittest

from bridge import ONES
from display import (ABSENT, AFTER_DISABLE, AFTER_ENABLE, AWAKE, BASE, BGRX, BGRX10, DEAD, DISABLE, DONE, ENABLE, GONE, INIT,
                     KNOWN, LOST, MODE, NOT_SENT, OFF, ON, PAGE, POWER, QUEUE, REFUSED, RESTING, SET_MODE, STARTED, SUPPLY,
                     UNKNOWN, VOTE, DisplayBridge, Ring, numbers, on_off, packets_of, panel, rear)

FIRST, SECOND, THIRD = 0x80000000, 0x81000000, 0x82000000
STRIDES = 4832, 2384


def pattern(screen, turn):
    """A picture in which every line and every frame is different."""
    width, height = ((1208, 2624), (596, 976))[screen]
    line = bytearray(4*width)
    data = bytearray()
    for y in range(height):
        struct.pack_into("<4I", line, 16*(y % (width // 4)), y, turn, screen, 0xff00ff00 ^ y*turn)
        data += line
    return data


class Queues(DisplayBridge):
    def test_connect(self):
        phone = self.link()
        firmware = phone.firmware
        self.assertEqual(self.call("C"), [1, AWAKE])
        self.assertEqual((phone.time, firmware.registers[0x14]), (2, BASE))
        self.assertEqual(self.call("C"), [0, AWAKE])
        log = phone.controller.log[:]
        self.assertEqual(log, [13 << 16 | POWER, 13 << 16 | QUEUE])
        # While it rests nothing goes out, and nothing touches its registers.
        self.assertEqual((self.call("W"), self.call("R"), self.call("R")), ([0, AWAKE], [1, RESTING], [0, RESTING]))
        self.assertFalse(firmware.clock)
        self.assertEqual((self.call("B")[0], self.call("S", 0x4a000, 32), self.call("T")[0]), (0, [0], 0))
        self.assertEqual(self.call("O"), [NOT_SENT])
        self.assertEqual((self.call("W"), firmware.clock), ([1, AWAKE], True))

    def test_no_answer(self):
        """Ten seconds each, and then only a stop of the processor helps."""
        for name, value, pauses in (("power_delay", None, 10000), ("power_delay", 10001, 10000), ("silent", {"connect"}, 10001),
                                    ("delay", 10001, 10001)):
            phone = self.link()
            setattr(phone.firmware, name, value)
            self.assertEqual((self.call("C"), phone.time), ([0, GONE], pauses), name)
            self.assertEqual((self.call("C"), self.call("W"), self.call("B")[0]), ([0, GONE], [0, GONE], 0))
        phone = self.link()
        phone.firmware.power_delay = phone.firmware.delay = 10000
        self.assertEqual(self.call("C"), [1, AWAKE])
        self.assertEqual(self.call("R"), [1, RESTING])
        phone.firmware.power_delay = None
        self.assertEqual(self.call("W"), [0, GONE])

    def test_old_signals(self):
        """A signal from before the question is no answer."""
        phone = self.link()
        phone.arrive(POWER)
        phone.arrive(QUEUE)
        phone.firmware.power_delay = None
        self.assertEqual(self.call("C"), [0, GONE])

    def test_registers_without_clock(self):
        phone = self.link()
        phone.firmware.wake = lambda: phone.arrive(POWER)
        self.assertEqual(self.call("C"), [0, GONE])
        phone = self.link()
        self.assertEqual(self.call("C"), [1, AWAKE])
        phone.firmware.clock = False
        self.assertEqual(self.call("R"), [0, GONE])

    def test_all_buffers(self):
        phone = self.link()
        self.assertEqual(self.call("C"), [1, AWAKE])
        phone.firmware.take = lambda ring, index, at, data: (got.append((index, data)), phone.rings.lent.discard(at),
                                                             ring.give(index, 0))
        got = []
        # The counters wrap around.
        self.call("A", 0xfff0)
        firmware, memory = phone.firmware, phone.rings
        for ring in firmware.out + firmware.into:
            ring.seen, ring.done = (ring.seen + 0xfff0) & 0xffff, (ring.done + 0xfff0) & 0xffff
            memory.put_half(ring.offered + 2, ring.seen)
            memory.put_half(ring.used + 2, ring.done)
        for turn in range(3):
            places = []
            while (found := self.call("B"))[0]:
                places.append(found[1])
                self.assertEqual(self.call("B"), found)
                memory.data[found[1]:found[1] + 4] = struct.pack("<I", len(places))
                self.assertEqual(self.call("S", found[1], 4), [1])
                self.assertEqual(self.call("S", found[1], 4), [0])
            self.assertEqual((len(places), len(set(places))), (64, 64))
            phone.tick()
            self.assertEqual([struct.unpack("<I", data)[0] for _, data in got], list(range(1, 65)))
            got.clear()
        good = self.call("B")[1]
        for at, size in ((good, 0), (good, PAGE + 1), (good + 4, 4), (good - 64*PAGE, 4), (good + 64*PAGE, 4), (0, 4)):
            self.assertEqual(self.call("S", at, size), [0])
        # And in the other direction, the most important queue first
        sizes = (16, 32, 32, 64)
        for queue, size in ((3, 16), (1, 32), (0, 32), (2, 64)):
            for i in range(size):
                firmware.send(struct.pack("<2I", queue, i), queue)
        found = []
        while (taken := self.call("T"))[0]:
            self.assertEqual(taken[2], 8)
            found.append(struct.unpack_from("<2I", memory.data, taken[1]))
        self.assertEqual(found, [(queue, i) for queue, size in zip((2, 0, 1, 3), reversed(sizes)) for i in range(size)])
        for queue in range(4):
            for i in range(20):
                firmware.send(struct.pack("<2I", queue, i), queue)
                self.assertEqual(self.call("T")[0], 1)

    def test_wrong_rings(self):
        """An entry that the firmware does not have, or more than there are, ends the link."""
        def spoil(ring, index, length, more):
            def change(phone):
                target = ring(phone.firmware)
                struct.pack_into("<II", phone.rings.data, target.used + 4, index, length)
                phone.rings.put_half(target.used + 2, more)
            return change
        cases = [(spoil(lambda f, i=i: f.into[i], index, length, more), "T") for i in range(4)
                 for index, length, more in ((64, 4, 1), (ONES, 4, 1), (0, PAGE + 1, 1), (0, 4, 65))]
        cases += [(spoil(lambda f: f.out[2], index, 0, more), "B") for index, more in ((0, 1), (64, 1), (0, 65))]
        cases.append((lambda phone: phone.arrive(POWER), "T"))
        for change, op in cases:
            phone = self.link()
            self.assertEqual(self.call("C"), [1, AWAKE])
            change(phone)
            self.assertEqual((self.call(op)[0], self.call("C"), self.call("T")[0]), (0, [0, GONE], 0))

    def test_sizes(self):
        """The layout is that of the rings in Linux."""
        self.assertEqual([Ring.size_of(n) for n in (16, 32, 64, 128)], [0x486, 0x506, 0xa06, 0x1006])


class Screens(DisplayBridge):
    def draw(self, screen, address, turn=1):
        self.device.pictures[address] = data = pattern(screen, turn)
        return data

    def show(self, screen, address, want=DONE, form=BGRX):
        result, number = self.call("s", screen, address, STRIDES[screen], form)
        self.assertEqual(result, want)
        return number

    def glass(self, screen):
        return b"".join(self.device.firmware.screens[self.device.firmware.ids[screen]].glass)

    def states(self):
        return [s["state"] for s in self.info()[1]]

    def test_what_there_is(self):
        phone = self.link()
        self.assertEqual((self.call("C"), self.call("O")), ([1, AWAKE], [DONE]))
        counters, screens = self.info()
        self.assertEqual(counters, [0xd0000, 0x10002, 0, 0, 0])
        # Layer 3 still shows the picture of the boot loader, and only the first screen may take it.
        want = dict(state=KNOWN, sent=0, started=0, finished=0, dead=0)
        self.assertEqual(screens, [dict(want, id=4, layer=3, inherited=8), dict(want, id=9, layer=4, inherited=0)])
        self.assertEqual(phone.firmware.log, [INIT])
        for op in (("n", 0, 0), ("f", 0), ("d", 2, 0, 0x3000, 0xc0000000, 0x86000000), ("n", 2, 0), ("f", 2)):
            self.assertEqual(self.call(*op), [NOT_SENT])

    def test_other_firmware(self):
        """Screens without a layer do not count, and neither do numbers that cannot be."""
        def key(number, *values):
            return number | len(values) << 24, *values
        for some, want in (
                ((key(0x10005, 2, 0, 1), key(0x1000a, 1, 7)), [(KNOWN, 7, 0), (ABSENT, 0, 0)]),
                ((key(0x1001c, 1, 7, 3), key(0x1000a, 2, 8, 7), key(0x10005, 3, 0, 1, 2)), [(KNOWN, 8, 2), (KNOWN, 7, 0)]),
                ((key(0x10005, 1, 31), key(0x1000a, 2, 1, 2)), [(KNOWN, 1, 31), (ABSENT, 2, 0)]),
                ((key(0x10005, 9, 1 << 24, 32, 5, 6), key(0x1000a, 200, 1, 2, 3)), [(KNOWN, 1, 5), (KNOWN, 2, 6)]),
                ((key(0x10005, 2, 0, 1),), None), ((key(0x1000a, 2, 1, 2),), None), ((key(0x1000a), key(0x10005)), None),
                ((key(0x10005, 2, 0, 1), key(0x1000a, 0, 1, 2)), None)):
            phone = self.link()
            phone.firmware.capabilities = some
            self.assertEqual((self.call("C"), self.call("O")), ([1, AWAKE], [DONE if want else REFUSED]), some)
            if want:
                self.assertEqual([(s["state"], s["id"], s["layer"]) for s in self.info()[1]], want)

    def test_pictures(self):
        """What a screen shows is what was drawn, also while the next one comes and the old memory changes."""
        phone = self.ready()
        for screen in range(2):
            self.assertEqual(self.call("n", screen, 0), [DONE])
        self.assertEqual(self.states(), [ON, ON])
        for turn in range(1, 5):
            places = [FIRST, SECOND] if turn % 2 else [SECOND, FIRST]
            for screen in (0, 1):
                address = places[0] + THIRD*screen - FIRST*screen
                drawn = self.draw(screen, address, turn)
                number = self.show(screen, address, form=BGRX10 if turn == 4 else BGRX)
                self.assertEqual(number, turn)
                self.assertEqual(self.call("w", screen, number, 84), [1])
                self.assertEqual(self.glass(screen), drawn)
                # Nobody reads the one before any more.
                phone.pictures.pop(places[1] + THIRD*screen - FIRST*screen, None)
        info = self.info()
        self.assertEqual((info[0][2:], [s["finished"] for s in info[1]]), ([0, 0, 0], [4, 4]))
        self.assertEqual([s["inherited"] for s in info[1]], [0, 0])
        for screen in range(2):
            self.assertEqual(self.call("f", screen), [DONE])
        self.assertEqual(self.states(), [OFF, OFF])
        self.assertEqual(phone.kernel.supplies, [(0, 7, 1), (1, 7, 1), (0, 7, 0), (1, 7, 0)])
        phone.tick()
        self.assertEqual([s.events for s in phone.firmware.screens.values()], [set(), set()])
        self.assertEqual(self.call("R"), [1, RESTING])

    def test_modes(self):
        phone = self.ready()
        for mode, hz in enumerate((120, 90, 60, 30, 24)):
            self.assertEqual(self.call("n", 0, mode), [DONE])
            self.draw(0, FIRST, mode)
            number = self.show(0, FIRST)
            self.assertEqual((number, self.call("w", 0, number, 84)), (mode + 1, [1]))
            screen = phone.firmware.screens[4]
            peak, average = 1208*2624*4*1000000 // 7300, 1208*2624*4*hz
            clock = 1208*2624*1050000 // 7300 // 2
            wide = [(0, value & ONES, value >> 32) for value in (peak, average)*3 + (clock,)]
            self.assertEqual([screen.needs[0x20011 + i] for i in range(7)], wide)
            self.assertEqual(self.call("f", 0), [DONE])
        for mode in (5, ONES):
            self.assertEqual(self.call("n", 0, mode), [NOT_SENT])

    def test_first_picture(self):
        """Everything that the boot loader left goes away, wherever it was."""
        for mask, layer in ((0, 3), (1 << 3, 3), (1 << 0 | 1 << 9 | 1 << 31, 3), (1 << 4, 3)):
            phone = self.ready(left=((4, mask),))
            # Turning it off and on first changes nothing about that.
            self.assertEqual([self.call(*op) for op in (("n", 0, 0), ("f", 0), ("n", 0, 1))], [[DONE]]*3)
            self.draw(0, FIRST)
            self.assertEqual(self.call("w", 0, self.show(0, FIRST), 84), [1])
            self.assertEqual(list(phone.firmware.screens[4].layers), [layer])
            self.assertEqual(self.info()[1][1]["layer"], 4 if mask != 1 << 4 else 5)

    def test_queue_of_pictures(self):
        """Two at once, and the memory of the first stays in use until the second is finished."""
        phone = self.ready()
        self.assertEqual(self.call("n", 0, 0), [DONE])
        screen = phone.firmware.screens[4]
        screen.slow = 3
        drawn = [self.draw(0, address, turn) for turn, address in enumerate((FIRST, SECOND, THIRD), 1)]
        self.assertEqual((self.show(0, FIRST), self.show(0, SECOND), self.show(0, THIRD, NOT_SENT)), (1, 2, 0))
        self.assertEqual(self.call("w", 0, 2, 2), [0])
        now = self.info()[1][0]
        self.assertEqual((now["sent"], now["started"], now["finished"]), (2, 1, 0))
        self.assertEqual(self.call("w", 0, 1, 84), [1])
        self.assertEqual(self.glass(0), drawn[0])
        self.assertEqual(self.show(0, THIRD), 3)
        self.assertEqual((self.call("w", 0, 3, 84), self.glass(0)), ([1], drawn[2]))
        self.assertEqual(screen.shown, [1, 2, 3])
        # The number of a frame that was never sent is no reason to wait for ever.
        self.assertEqual(self.call("w", 0, 9, 50), [0])

    def test_frame_numbers(self):
        """They wrap around and leave out zero, which means nothing to the firmware."""
        self.ready()
        self.assertEqual(self.call("n", 0, 0), [DONE])
        self.call("N", 0xfffffffd)
        self.draw(0, FIRST)
        for want in (0xfffffffe, 0xffffffff, 1, 2):
            self.assertEqual(self.show(0, FIRST), want)
            self.assertEqual(self.call("w", 0, want, 84), [1])

    def test_wrong_pictures(self):
        phone = self.ready()
        self.assertEqual(self.show(0, FIRST, NOT_SENT), 0)
        self.assertEqual(self.call("n", 0, 0), [DONE])
        count = len(phone.controller.log)
        for address, stride, form in ((0, 4832, BGRX), (FIRST + 2, 4832, BGRX), (FIRST, 4828, BGRX), (FIRST, 4834, BGRX),
                                      (FIRST, 0, BGRX), (FIRST, 4832, 0), (FIRST, 4832, 0x01000005),
                                      (2**32 - 4832*2624 + 4, 4832, BGRX), (FIRST, 0xfffffffc, BGRX)):
            self.assertEqual(self.call("s", 0, address, stride, form), [REFUSED, 0])
        self.assertEqual(self.call("s", 2, FIRST, 4832, BGRX), [NOT_SENT, 0])
        self.assertEqual(self.call("s", 1, FIRST, 2384, BGRX), [NOT_SENT, 0])
        self.assertEqual(len(phone.controller.log), count)
        address = 2**32 - 4836*2624
        phone.pictures[address] = bytes(4836*2624)
        self.assertEqual(self.call("s", 0, address, 4836, BGRX), [DONE, 1])
        self.assertEqual(self.call("w", 0, 1, 84), [1])

    def test_silence(self):
        """Each command that gets no answer. The other screen goes on, and the firmware may come back."""
        for command, before in ((SET_MODE, False), (ENABLE, False), (AFTER_ENABLE, False), (DISABLE, True), (AFTER_DISABLE, True)):
            phone = self.ready()
            firmware = phone.firmware
            self.assertEqual(self.call("n", 1, 1), [DONE])
            if before:
                self.assertEqual(self.call("n", 0, 0), [DONE])
            firmware.silent = {command}
            began = phone.time
            self.assertEqual(self.call("f", 0) if before else self.call("n", 0, 0), [UNKNOWN])
            self.assertTrue(2000 <= phone.time - began <= 2030, phone.time - began)
            self.assertEqual(self.states(), [LOST, ON])
            self.assertEqual((self.call("n", 0, 0), self.show(0, FIRST, NOT_SENT)), ([NOT_SENT], 0))
            drawn = self.draw(1, SECOND)
            self.assertEqual(self.call("w", 1, self.show(1, SECOND), 84), [1])
            self.assertEqual(self.glass(1), drawn)
            firmware.silent = set()
            if firmware.screens[4].state != "off":
                self.assertEqual((self.call("f", 0), self.states()), ([DONE], [OFF, ON]))
                self.assertEqual(self.call("n", 0, 0), [DONE])

    def test_late_answers(self):
        """An answer after the end of the wait is not taken for the one to the next question."""
        phone = self.ready()
        phone.firmware.delay = 2100
        self.assertEqual(self.call("n", 0, 0), [UNKNOWN])
        for _ in range(200):
            phone.tick()
        self.assertEqual((self.call("p"), self.info()[0][2:]), ([1], [0, 0, 0]))
        phone.firmware.delay, phone.firmware.refused = 2100, {DISABLE}
        self.assertEqual(self.call("f", 0), [UNKNOWN])
        for _ in range(200):
            phone.tick()
        # A refusal that nobody waits for any more is at least counted.
        self.assertEqual((self.call("p"), self.info()[0][2:]), ([1], [0, 0, 1]))
        phone.firmware.delay = 1990
        phone.firmware.refused = {DISABLE}
        self.assertEqual(self.call("f", 0), [REFUSED])
        phone.firmware.refused = set()
        self.assertEqual((self.call("f", 0), self.states()[0]), ([DONE], OFF))

    def test_refusals(self):
        for command, before, result, state in (
                (SET_MODE, False, REFUSED, OFF), (ENABLE, False, REFUSED, OFF), (AFTER_ENABLE, False, REFUSED, OFF),
                (DISABLE, True, REFUSED, LOST), (AFTER_DISABLE, True, REFUSED, LOST)):
            phone = self.ready()
            if before:
                self.assertEqual(self.call("n", 0, 0), [DONE])
            phone.firmware.refused = {command}
            if command == ENABLE:
                # It did nothing, so there is nothing to undo for it.
                phone.firmware.screens[4].state = "set"
            self.assertEqual(self.call("f", 0) if before else self.call("n", 0, 0), [result], hex(command))
            self.assertEqual(self.states(), [state, OFF])
            self.assertEqual(self.info()[0][3:], [0, 0])
        # One that cannot even be undone
        phone = self.ready()
        phone.firmware.refused = {AFTER_ENABLE, DISABLE}
        self.assertEqual((self.call("n", 0, 0), self.states()), ([UNKNOWN], [LOST, OFF]))

    def test_silent_start(self):
        phone = self.link()
        self.assertEqual(self.call("C"), [1, AWAKE])
        phone.firmware.silent = {INIT}
        self.assertEqual((self.call("O"), self.call("p")), ([UNKNOWN], [0]))

    def test_stuck_picture(self):
        """A screen that takes no picture does not stop the other one, and off is the way out."""
        phone = self.ready()
        for screen in range(2):
            self.assertEqual(self.call("n", screen, 0), [DONE])
        phone.firmware.screens[4].stuck = True
        self.draw(0, FIRST)
        drawn = self.draw(1, THIRD)
        number, began = self.show(0, FIRST), phone.time
        self.assertEqual((self.call("w", 0, number, 84), phone.time - began), ([0], 84))
        self.assertEqual((self.show(0, FIRST), self.show(0, FIRST, NOT_SENT)), (2, 0))
        self.assertEqual((self.call("w", 1, self.show(1, THIRD), 84), self.glass(1)), ([1], drawn))
        self.assertEqual((self.call("f", 0), self.states()), ([DONE], [OFF, ON]))
        now = self.info()[1][0]
        self.assertEqual((now["sent"], now["finished"]), (2, 2))
        phone.firmware.screens[4].stuck = False
        self.assertEqual((self.call("n", 0, 0), self.show(0, FIRST), self.call("w", 0, 3, 84)), ([DONE], 3, [1]))

    def test_dead_panel(self):
        phone = self.ready()
        self.assertEqual(self.call("n", 0, 0), [DONE])
        phone.tick()
        self.draw(0, FIRST)
        phone.firmware.screens[4].stuck = True
        number = self.show(0, FIRST)
        phone.firmware.event(phone.firmware.screens[4], DEAD, 1)
        began = phone.time
        self.assertEqual((self.call("w", 0, number, 84), phone.time - began), ([0], 0))
        self.assertEqual((self.info()[1][0]["dead"], self.show(0, FIRST, REFUSED)), (1, 0))
        phone.firmware.screens[4].stuck = False
        self.assertEqual((self.call("f", 0), self.call("n", 0, 0), self.info()[1][0]["dead"]), ([DONE], [DONE], 0))

    def test_requests_of_the_firmware(self):
        phone = self.ready()
        firmware, kernel = phone.firmware, phone.kernel
        firmware.vote((0x10012, 1), (0x10010, 5, 1), (0x10011, ONES, 0), (0x10013, 1, 0), (0x10016, 7, 0))
        firmware.vote((0x10017, 1), (0x1000f, 1), (0x10012,), (0x10012, 0))
        self.assertEqual(self.call("p"), [1])
        self.assertEqual(kernel.votes, [(2, 1), (0, 5 | 1 << 32), (1, ONES), (3, 1), (6, 7), (2, 0)])
        kernel.refuse = True
        firmware.vote((0x10012, 1), (0x10010, 0, 0))
        firmware.supply(firmware.screens[9], 2, 1)
        self.assertEqual((self.call("p"), self.info()[0][2:]), ([1], [3, 0, 0]))
        self.assertEqual(kernel.supplies, [(1, 2, 1)])
        # For a screen that does not exist, or without all of its words
        firmware.send(firmware.message([(SUPPLY, 0, 1, 7, 1)], 5), 0)
        firmware.send(firmware.message([(SUPPLY, 0, 1, 7)], 4), 0)
        firmware.send(firmware.message([(0x02000077, 4, 1)], 4), 0)
        self.assertEqual((self.call("p"), self.info()[0][2:], len(kernel.supplies)), ([1], [3, 1, 1], 1))

    def test_events_that_cannot_be(self):
        phone = self.ready()
        self.assertEqual(self.call("n", 0, 0), [DONE])
        phone.tick()
        firmware = phone.firmware
        screen = firmware.screens[4]
        for which in (STARTED, STARTED + 1):
            for words in ((1, 1, 1), (1, 1, ONES), (1, 1, 0), (1, 1), ()):
                firmware.event(screen, which, *words)
        self.assertEqual(self.call("p"), [1])
        now = self.info()[1][0]
        self.assertEqual((now["sent"], now["started"], now["finished"]), (0, 0, 0))
        self.draw(0, FIRST)
        for _ in range(3):
            self.assertEqual(self.call("w", 0, self.show(0, FIRST), 84), [1])
        firmware.event(screen, STARTED, 0, 0, 1)
        firmware.event(screen, STARTED + 1, 0, 0, 2)
        self.assertEqual(self.call("p"), [1])
        now = self.info()[1][0]
        self.assertEqual((now["sent"], now["started"], now["finished"]), (3, 3, 3))

    def test_damaged_answers(self):
        """One word at a time. Nothing outside of the message is read, and the next question works."""
        values = (0, 1, 31, 33, 0x7fffffff, ONES)
        phone = self.ready()
        firmware = phone.firmware
        for at in range(0, 64, 4):
            for value in values:
                def change(command, data, at=at, value=value):
                    return data[:at] + struct.pack("<I", value) + data[at + 4:]
                firmware.change = change
                firmware.delay = 1
                # Skip the long wait for those without an end.
                before = phone.time
                result = self.call("n", 0, 0)[0]
                firmware.change = lambda command, data: data
                self.assertIn(result, (REFUSED, UNKNOWN, DONE), (at, value))
                self.assertLess(phone.time - before, 4100)
                if self.states()[0] != OFF:
                    firmware.screens[4].state = "on"
                    self.assertEqual(self.call("f", 0), [DONE], (at, value))
                firmware.screens[4].state = "off"

    def test_damaged_start(self):
        """The same for the long answer that says what there is, and for one that is too short."""
        sample = self.ready().firmware.message(self.device.firmware.introduction(1), 0, 2, 1)
        values = 0, 0x00ffffff, ONES
        changes = [lambda data, at=at: data[:at] + struct.pack("<I", values[at // 4 % 3]) + data[at + 4:]
                   for at in range(0, len(sample), 4)]
        changes += [lambda data, size=size: data[:size] for size in range(1, 160, 9)]
        for change in changes:
            phone = self.link()
            phone.firmware.change = lambda command, data: change(data)
            self.assertEqual(self.call("C"), [1, AWAKE])
            self.assertIn(self.call("O")[0], (REFUSED, UNKNOWN, DONE))


class Panels(DisplayBridge):
    def encoded(self, data):
        """A command as the hardware reads it."""
        kind, channel, rest, _ = data
        name = channel << 6 | kind
        if kind in (0x29, 0x39, 0x0a):
            body = rest + b"\xff"*(-len(rest) % 4)
            return bytes((len(rest) & 255, len(rest) >> 8, name, 0x40)) + body
        return bytes((*rest.ljust(2, b"\0"), name, 0x20 if kind in (4, 6, 0x14, 0x24) else 0))

    def check(self, screen, want):
        """Compare all that the firmware heard, and the commands in memory, with the panel."""
        phone = self.device
        memory, told = phone.commands[screen], phone.firmware.screens[phone.firmware.ids[screen]]
        facts = {key: value for key, value in told.panel.items()}
        lanes, pin, controller = want["lanes"], want["refresh_pin"], want["controller"]
        free = facts[0x4002c][0] - memory.dcp
        self.assertEqual(facts, {
            0x40001: (len(want["modes"]),), 0x40025: (0, memory.display, 0), 0x40026: (0, memory.dcp, 0),
            0x4002c: (memory.dcp + free, 0, memory.size - free, 0, 0),
            0x4002d: (memory.display + free, 0, memory.size - free, 0, 0),
            0x4000b: (1,), 0x4000c: (7,), 0x4000d: ((1 << lanes) - 1,), 0x4000e: (1,), 0x4000f: (1,), 0x40010: (3,),
            0x40011: (1,), 0x40012: (1,), 0x40013: (1,), 0x40014: (3,), 0x40015: (0,), 0x40016: (0x2c,), 0x40017: (0x3c,),
            0x40018: (1,), 0x40019: (8,), 0x4001a: (want["brightness"][0],), 0x4001b: (want["brightness"][1],),
            0x4001c: (want["peak"],), 0x4001d: (1, controller, 0), 0x4001e: (1, controller, 0), 0x40020: (3,), 0x40022: (1,),
            0x40028: (pin,), 0x40029: (1,), 0x4002a: (1,), 0x4002b: (0,), 0x4002f: (want["send"][0],),
            0x40035: (1,), 0x40036: (want["send"][1],), 0x4003a: (screen + 1,), 0x4003b: (1,)})
        self.assertEqual((free % 1024, memory.size - free >= PAGE), (0, True))
        used = []
        for index, (hz, sequences) in enumerate(want["modes"]):
            mode = dict(told.modes[index])
            count, *rest = mode.pop(0x40024)
            (front, pulse, back), (above, high, below) = want["across"], want["down"]
            expected = {0x40002: (index,), 0x40003: (want["lane_hz"], 0), 0x40004: (hz,), 0x40006: want["jitter"],
                        0x40005: (want["width"], want["height"], front, back, 0, 0, pulse, 0, 0, above, below, 0, 0, high),
                        0x40007: (1, want["dsc_version"], 0, want["slice_height"], want["slice_width"], want["slices"], 10, 0,
                                  128, 1, 1, 1),
                        0x40008: (1, want["mixers"], want["encoders"], 1), 0x40009: (0,), 0x40027: (14, *want["timings"])}
            if want["quantization"]:
                expected[0x4002e] = tuple(want["quantization"])
            self.assertEqual(mode, expected)
            self.assertEqual((count, len(rest)), (len(sequences), 5*count))
            for (when, fast, data), info in zip(sequences, zip(*[iter(rest)]*5)):
                commands = list(packets_of(data))
                at, kind, number, records, zero = info
                self.assertEqual((kind, number, zero), (when, len(commands), 0))
                for i, command in enumerate(commands):
                    place, size, wait, *flags = struct.unpack_from("<7I", memory.data, records + 28*i)
                    self.assertEqual((wait, flags), (command[3], [0, fast, 0, 0]))
                    start = place - memory.display
                    self.assertEqual(memory.data[start:start + size], self.encoded(command))
                    self.assertEqual((i or start == at, start % 8), (i or True, 0))
                    used += [(start, start + size), (records + 28*i, records + 28*i + 28)]
        used.sort()
        self.assertTrue(all(end <= start for (_, end), (start, _) in zip(used, used[1:])))
        self.assertLessEqual(max((end for _, end in used), default=0), free)

    def test_both(self):
        self.ready()
        self.call("n", 0, 0)
        for screen, want in enumerate((panel(), rear())):
            self.check(screen, want)

    def test_other_panels(self):
        every = b"".join(bytes([kind, 1, 2, 0, 3, 0, size, *range(1, size + 1)])
                         for kind, size in ((0x03, 0), (0x13, 1), (0x23, 2), (0x07, 2), (0x37, 2), (0x06, 1), (0x14, 1), (0x24, 2),
                                            (0x29, 0), (0x29, 1), (0x39, 4), (0x0a, 7), (0x39, 200)))
        for want in (panel(modes=[(60, [])]), panel(lanes=1, modes=[(1, [(0, 0, every), (7, 1, every)])]),
                     panel(modes=[(60, [(1, 0, b"\5\1\0\0\0\0\1\x29"*120)])]),
                     panel(modes=[(60, [(4, 0, on_off(1)["on"])])]*16), panel(modes=[(60, [(1, 0, on_off(1)["rate"])]*50)])):
            self.link()
            self.assertEqual((self.call("C"), self.call("O")), ([1, AWAKE], [DONE]))
            self.assertEqual(self.describe(0, want), DONE)
            self.assertEqual(self.describe(0, want), NOT_SENT)
            self.assertEqual(self.call("n", 0, 0), [DONE])
            self.check(0, want)

    def test_wrong_panels(self):
        phone = self.link()
        self.assertEqual((self.call("C"), self.call("O")), ([1, AWAKE], [DONE]))
        count, good = len(phone.controller.log), on_off(1)["on"]
        wrong = [dict([(name, 0)]) for name in ("width", "height", "lane_hz", "transfer_us", "lanes", "mixers", "encoders",
                                                "slices", "slice_width", "slice_height")]
        wrong += [dict(lanes=5), dict(controller=2), dict(refresh_pin=6), dict(slices=1), dict(slice_height=17),
                  dict(jitter=(1, 0)), dict(modes=[]), dict(modes=[(60, [])]*17), dict(modes=[(0, [])]),
                  dict(modes=[(60, [(1, 0, good)]*51)])]
        for data in (b"", good[:-1], good[:6], good + b"\5", b"\5\1\0\0\0\0\3abc", b"\5\1\4\0\0\0\1a", b"\5\1\0\1\0\0\1a",
                     b"\x08\1\0\0\0\0\1a", b"\xff"*20, b"\x39\1\0\0\0\xff\xffabc"):
            wrong.append(dict(modes=[(60, [(1, 0, data)])]))
        wrong.append(dict(modes=[(60, [(0x22, 0, good)])]))
        # Too much for the memory
        wrong.append(dict(modes=[(60, [(1, 0, good*300)])]))
        for change in wrong:
            self.assertEqual(self.describe(0, panel(**change)), NOT_SENT, change)
        self.call("m", 0, *numbers(panel()))
        for size, display, dcp in ((0, 0xc0000000, 0x86000000), (0xfff, 0xc0000000, 0x86000000), (0x1400, 0xc0000000, 0x86000000),
                                   (0x3000, 0xc0000800, 0x86000000), (0x3000, 0xc0000000, 0x86000001)):
            self.assertEqual(self.call("d", 0, 0, size, display, dcp), [NOT_SENT])
        self.assertEqual(len(phone.controller.log), count)
        self.assertEqual(self.describe(0, panel()), DONE)
        self.assertEqual(phone.firmware.log.count(MODE), 0)

    def test_lost_while_describing(self):
        """The firmware takes no messages any more, or its processor loses its supply."""
        phone = self.link()
        self.assertEqual((self.call("C"), self.call("O")), ([1, AWAKE], [DONE]))
        while (found := self.call("B"))[0]:
            phone.firmware.take = lambda *arguments: None
            self.assertEqual(self.call("S", found[1], 4), [1])
        began = phone.time
        self.assertEqual((self.describe(0, panel()), phone.time - began), (UNKNOWN, 2000))
        self.assertEqual(self.info()[1][0]["state"], LOST)
        phone.arrive(POWER)
        self.assertEqual((self.call("p"), [s["state"] for s in self.info()[1]]), ([0], [LOST, LOST]))
        self.assertEqual(self.call("f", 0), [NOT_SENT])

    def test_votes_at_start(self):
        """The firmware may need supplies before it can answer."""
        phone = self.link()
        firmware, answer = phone.firmware, phone.firmware.answer
        firmware.answer = lambda *arguments: (firmware.vote((0x10012, 1)), answer(*arguments))
        self.assertEqual((self.call("C"), self.call("O")), ([1, AWAKE], [DONE]))
        self.assertEqual(phone.kernel.votes, [(VOTE - VOTE + 2, 1)])


if __name__ == "__main__":
    unittest.main()
