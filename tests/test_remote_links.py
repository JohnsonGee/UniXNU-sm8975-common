# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the signals, messages and shared bits of the kit against simulated processors."""
import itertools
import unittest

from bridge import ONES
from line import SILENT_LIMIT
from remote import ADSP, FATAL, HANDOVER, MODEM, OURS, READY, SIGNAL, STOPPED, THEIRS, Device, Peer, RemoteBridge

POLLS = 5


class ControllerTest(RemoteBridge):
    def test_open(self):
        for config in (0xe00, 0xe01, 0):
            device = self.start(Device())
            device.controller.config = config
            self.assertEqual((self.call("I"), device.controller.config), ([1], config & ~1))
        device = self.start(Device())
        device.controller.config = ONES
        self.assertEqual((self.call("I"), device.controller.config), ([0], ONES))

    def test_signals(self):
        device = self.start(Device())
        self.call("I")
        heard = []
        for signal in (0, SIGNAL, 0x12348765):
            device.controller.sent[signal] = lambda s=signal: heard.append(s)
            self.assertEqual(self.call("s", signal >> 16, signal & 0xffff), [])
        self.assertEqual(heard, [0, SIGNAL, 0x12348765])
        for signal in (SIGNAL, 0, 0xfffeffff):
            device.controller.arrive(signal)
        self.assertEqual(self.call("t"), [0, 0, 0])
        self.call("l", 0xfffe, 0xffff, 1)
        self.call("l", 3, 2, 1)
        self.assertEqual([self.call("t") for _ in range(3)], [[1, 3, 2], [1, 0xfffe, 0xffff], [0, 0, 0]])
        # It is kept while it is off.
        self.call("l", 3, 2, 0)
        device.controller.arrive(SIGNAL)
        self.assertEqual(self.call("t"), [0, 0, 0])
        self.call("l", 3, 2, 1)
        self.assertEqual((self.call("t"), device.controller.pending), ([1, 3, 2], [0]))

    def watch(self, *signals):
        device = self.start(Device())
        self.call("I")
        self.begin(*signals)
        self.listen(*range(len(signals)))
        return device

    def test_shared_line(self):
        device = self.watch(SIGNAL, 0, 0xfffeffff)
        controller = device.controller
        self.assertEqual(self.deliver(), (0, []))
        controller.arrive(0)
        self.assertEqual(self.deliver(), (1, [0]))
        for signal in (0xfffeffff, 0, SIGNAL):
            controller.arrive(signal)
        # The user of 0 does not listen yet, and its signal is kept.
        self.assertEqual(self.deliver(), (1, [SIGNAL, 0xfffeffff]))
        self.assertEqual(controller.pending, [0])
        self.listen(1)
        self.assertEqual((self.deliver(), controller.pending), ((1, [0]), []))
        # A processor that repeats itself while nobody listens
        for _ in range(500):
            controller.arrive(SIGNAL)
            self.deliver()
        self.assertEqual(self.counters, [3, 0, 0])
        self.listen(0)
        self.assertEqual(self.deliver(), (1, [SIGNAL]))

    def test_line_revoked_and_stopped(self):
        device = self.watch(SIGNAL, 7)
        controller = device.controller
        controller.arrive(SIGNAL)
        controller.arrive(7)
        self.line("leave", 0)
        self.assertEqual((self.deliver(), controller.enabled), ((1, [7]), set()))
        self.listen(1)
        self.line("stop")
        self.assertEqual((self.woken, controller.enabled), ([7, 7], set()))
        controller.arrive(7)
        self.masked[0] = False
        self.line("interrupt")
        self.assertEqual((controller.pending, self.masked[0]), ([SIGNAL, 7], True))

    def test_line_timeout(self):
        device = self.watch(SIGNAL)
        self.assertEqual(self.line("check", 0), 0)
        for _ in range(SILENT_LIMIT):
            self.listen(0)
            device.controller.arrive(SIGNAL)
            self.assertEqual((self.line("check", 0), device.controller.pending), (1, []))
        self.assertEqual((self.line("broken"), self.line("listen", 0)), (1, 0))

    def test_line_with_strange_signals(self):
        """The firmware left signals on that nobody uses. Each comes once."""
        device = self.watch(SIGNAL)
        controller = device.controller
        strange = list(range(0x100, 0x100 + 100))
        controller.enabled |= set(strange)
        for signal in (*strange, SIGNAL):
            controller.arrive(signal)
        # Not all of them in one go
        self.assertEqual((self.deliver(), controller.enabled, controller.pending), ((2, [SIGNAL]), set(), []))
        for signal in strange:
            controller.arrive(signal)
        self.assertEqual((self.deliver(), self.counters), ((0, []), [2, 0, 0]))


class ChannelTest(RemoteBridge):
    def connect(self, want=1, **changes):
        device = self.start(Device())
        for name, value in changes.items():
            setattr(device.channel, name, value)
        self.assertEqual(self.call("A", POLLS), [want])
        return device, device.channel

    def send(self, text):
        return self.call("m", len(text), *text.encode())[0]

    def test_messages(self):
        for delay in (0, 1, POLLS):
            device, channel = self.connect(delay=delay)
            self.assertTrue(channel.up)
            texts = ["{class: image, res: load_state, name: adsp, val: on}", "a", "", "x"*99, "abc", "\x7f\x01"]
            for text in texts:
                self.assertEqual(self.send(text), 1)
            self.assertEqual((channel.messages, device.time), (texts, delay*(3 + len(texts))))
            self.assertEqual((self.send("x"*100), self.send("x"*500), len(channel.messages)), (0, 0, len(texts)))

    def test_high_characters(self):
        device, channel = self.connect()
        channel.take = lambda: channel.answer((channel.BOX, 0))
        self.assertEqual(self.call("m", 4, 0x80, 0xff, 0x81, 0xfe), [1])
        self.assertEqual(channel.r[channel.BOX + 4], 0xfe81ff80)

    def test_open_again(self):
        """Firmware that ran before us may have used the channel."""
        device, channel = self.connect()
        self.assertEqual((self.call("A", POLLS), self.send("x")), ([1], 1))

    def test_bad_block(self):
        for offset, value in ((0, 0), (0, ONES), (4, 0), (4, 2), (0x34, 0), (0x38, 0), (0x38, 0x38), (0x38, 0x3a),
                              (0x38, 0x3b), (0x38, 0x39), (0x38, 0x39c), (0x38, 0xffffff00)):
            device = self.start(Device())
            device.channel.r[offset] = value
            self.assertEqual((self.call("A", POLLS), self.send("x"), device.channel.r[0x24]), ([0], 0, 0xffff0000))
        for box in (0x3c, 0x398):
            device = self.start(Device())
            device.channel.r.update({0x38: box, box: 0})
            device.channel.BOX = box
            self.assertEqual((self.call("A", POLLS), self.send("x")), ([1], 1))

    def test_no_answer(self):
        for register in (0x28, 0x14, 0x30):
            for silent, delay in ((register, 1), (None, POLLS + 1)):
                device, channel = self.connect(0, silent=silent, delay=delay)
                self.assertEqual((channel.r[0x24], channel.r[0x2c]), (0xffff0000, 0xffff0000))
                self.assertEqual(device.controller.log[-1], 0)
                self.assertEqual(self.send("x"), 0)
                # Nothing is left over when it comes back.
                channel.silent, channel.delay = None, 1
                channel.todo.clear()
                channel.r.update(dict.fromkeys((0x14, 0x28, 0x30), 0xffff0000))
                self.assertEqual((self.call("A", POLLS), self.send("x")), ([1], 1))

    def test_unread_message(self):
        device, channel = self.connect()
        channel.broken = True
        device.time = 0
        self.assertEqual((self.send("x"), device.time, channel.r[channel.BOX]), (0, POLLS, 0))
        channel.broken = False
        self.assertEqual((self.send("y"), channel.messages), (1, ["x", "y"]))


class SharedBitsTest(RemoteBridge):
    def attach(self, running=False, opened=1, **options):
        device = self.start(Device())
        peer = Peer(device, **options)
        device.controller.sent[SIGNAL] = peer.signal
        self.assertEqual(self.call("o", POLLS, device.size), [1])
        if running:
            peer.boot()
        self.assertEqual(self.call("L", ADSP, THEIRS, OURS, 3, 2), [opened])
        return device, peer

    def poll(self):
        rising, = self.call("p")
        return rising

    def test_our_bits(self):
        device, peer = self.attach()
        self.assertEqual(peer.heard, [(1, 1, 0, 0, 0)])
        for entry, mask, value, *want in ((0, 1, 1, 1, 0), (1, 1 << 12, 1 << 12, 1, 1 << 12), (0, 6, 2, 3, 1 << 12),
                                          (0, 1, ~1 & ONES, 2, 1 << 12), (1, 0xf000, 0x2fff, 2, 0x2000)):
            self.assertEqual(self.call("S", entry, mask, value), [1])
            self.assertEqual(peer.heard.pop(), (1, 1, 0, *want))
        # Without a change there is no signal.
        count = len(peer.heard)
        self.assertEqual((self.call("S", 0, 3, 2), self.call("S", 2, 1, 1), len(peer.heard)), ([1], [0], count))

    def test_version_last(self):
        """Nobody can take the item for valid before it is complete."""
        device = self.start(Device())
        device.controller.sent[SIGNAL] = lambda: None
        seen = []
        store = device.store

        def watch(offset, value):
            store(offset, value)
            at = device.mine.get(OURS, (None, 0))[0]
            if at and offset == at + 4:
                seen.append((value, [device.get(at + i) for i in (0, 8, 12, 20, 40)]))
        device.store = watch
        # Another kernel left these bits.
        self.call("o", POLLS, device.size)
        at = device.allocate(ADSP, OURS, 340)
        device.mine[OURS] = at, at + 340
        for i in range(0, 340, 4):
            device.set(at + i, 0x01010101)
        self.assertEqual(self.call("L", ADSP, THEIRS, OURS, 3, 2), [1])
        self.assertEqual(seen, [(0, [0x01010101]*5),
                                (0x101, [0x504d5324, ADSP << 16, 0x20010, 0x7473616d, 0x65656c73])])
        self.assertEqual([device.get(at + i) for i in (16, 36, 56, 60, 336)], [0]*5)

    def test_start(self):
        device, peer = self.attach()
        self.assertEqual(self.poll(), 0)
        peer.boot()
        self.assertEqual(self.poll(), 0)
        for levels, rising in ((HANDOVER, HANDOVER), (HANDOVER | READY, READY), (READY, 0),
                               (READY | HANDOVER, HANDOVER), (ONES, ONES & ~6), (0, 0), (FATAL, FATAL), (FATAL, 0)):
            peer.show(levels)
            peer.show(ONES, "rdbg")
            self.assertEqual(self.poll(), rising)
        self.assertEqual(len(peer.heard), 1)

    def test_running(self):
        for version, flags in itertools.product((0, 1, 2, 5), (0, 1)):
            device = self.start(Device())
            peer = Peer(device, version=version)
            device.controller.sent[SIGNAL] = peer.signal
            self.call("o", POLLS, device.size)
            peer.flags = flags
            peer.boot()
            peer.show(READY)
            self.assertEqual(self.call("L", ADSP, THEIRS, OURS, 3, 2), [1])
            self.assertEqual(peer.heard, [(version or 1, 1, 0, 0, 0)])
            self.assertEqual(self.poll(), READY if version else 0)
            self.assertEqual(peer.heard[1:], [(version, 1, 2, 0, 0)] if version and flags else [])

    def test_restart(self):
        for version in (1, 2):
            device, peer = self.attach(running=version > 1, version=version)
            if version == 1:
                peer.boot()
            peer.show(READY)
            self.assertEqual(self.poll(), READY)
            self.call("S", 0, 1, 1)
            heard = len(peer.heard)
            # Only version 2 tells that every bit is new.
            both = READY | STOPPED
            for flag, rising in zip((2, 0, 2), (both,)*3 if version > 1 else (STOPPED, 0, 0)):
                peer.boot()
                peer.show(both)
                self.assertEqual((self.poll(), peer.heard[heard:]), (rising, [(version, 1, flag, 1, 0)]))
                writes = device.writes
                self.assertEqual((self.poll(), len(peer.heard), device.writes), (0, heard + 1, writes))
                heard += 1
            peer.boot()
            peer.show(FATAL)
            self.assertEqual(self.poll(), FATAL)

    def test_no_restart_feature(self):
        device, peer = self.attach(features=0xfffffe)
        peer.boot()
        peer.show(READY)
        self.assertEqual(self.poll(), READY)
        begin, _ = device.mine[OURS]
        self.assertEqual(device.get(begin + 4), 1)
        peer.boot()
        self.assertEqual((self.poll(), len(peer.heard)), (0, 1))
        device, peer = self.attach(features=0xffffff)
        peer.boot()
        self.poll()
        self.assertEqual(device.get(device.mine[OURS][0] + 4), 0x101)

    def test_other_version(self):
        device, peer = self.attach(version=2)
        peer.boot()
        peer.show(READY)
        self.assertEqual(self.poll(), 0)
        device.set(peer.at + 4, 0x101)
        self.assertEqual(self.poll(), READY)

    def test_damaged_item(self):
        for offset, value in ((0, 0), (8, 1), (8, ADSP | 1 << 16), (4, 0), (4, 0x102), (12, 0x10010)):
            device, peer = self.attach()
            peer.boot()
            peer.show(READY)
            old = device.get(peer.at + offset)
            device.set(peer.at + offset, value)
            self.assertEqual(self.poll(), 0)
            device.set(peer.at + offset, old)
            self.assertEqual(self.poll(), READY)
        device, peer = self.attach(size=336)
        peer.boot()
        peer.show(READY)
        self.assertEqual(self.poll(), 0)
        device, peer = self.attach(size=344)
        peer.boot()
        peer.show(READY)
        self.assertEqual(self.poll(), READY)

    def test_names(self):
        near = ("slave-kernel2", "slave-kerne", "Slave-kernel", "slave-kernem", "slave-lernel", "slave-kernel\0x")
        for names, found in ((near + ("slave-kernel",), True), (near, False), (("a",)*15 + ("slave-kernel",), True)):
            device, peer = self.attach(names=names)
            peer.boot()
            peer.show(READY, names[-1])
            self.assertEqual(self.poll(), READY if found else 0)
        # No more than 16 entries exist, whatever the count says.
        device, peer = self.attach(size=360, names=("a",)*16 + ("slave-kernel",))
        peer.boot()
        peer.show(READY)
        self.assertEqual(self.poll(), 0)

    def test_first_entry_counts(self):
        device, peer = self.attach(names=("slave-kernel", "slave-kernel"))
        peer.boot()
        peer.show(READY)
        self.assertEqual(self.poll(), READY)

    def test_open_again(self):
        """Nothing of the first processor is left for the second one."""
        device, peer = self.attach()
        peer.boot()
        peer.boot()
        peer.show(READY)
        self.assertEqual(self.poll(), READY)
        other = Peer(device, version=2, host=MODEM, names=("slave-kernel",))
        device.controller.sent[SIGNAL] = other.signal
        self.assertEqual((self.call("L", MODEM, THEIRS, OURS, 3, 2), self.poll()), ([1], 0))
        other.boot()
        other.show(READY)
        self.assertEqual(self.poll(), 0)
        device.set(other.at + 4, 0x101)
        self.assertEqual((self.poll(), other.heard), (READY, [(1, 1, 0, 0, 0)]))

    def test_open_failures(self):
        device = self.start(Device())
        self.call("o", POLLS, device.size)
        device.allocate(ADSP, OURS, 336)
        self.assertEqual(self.call("L", ADSP, THEIRS, OURS, 3, 2), [0])
        self.assertEqual((self.poll(), self.call("S", 0, 1, 1)), (0, [0]))
        self.assertEqual(device.controller.log, [])


if __name__ == "__main__":
    unittest.main()
