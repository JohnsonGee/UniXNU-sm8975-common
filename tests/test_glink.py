# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the rings and channels of the kit against the other end of a GLINK connection."""
import random
import struct
import unittest

from bridge import ONES, Violation
from remote import ADSP, Device, RemoteBridge, align

POLLS, SIGNAL = 5, 3 << 16
CURSORS, OUT, IN, OUT_BYTES = 478, 479, 480, 0x4000
NOTHING, OPENED, CLOSED, RECORD, FAILED = range(5)
(VERSION, VERSION_SEEN, OPEN, CLOSE, OPEN_SEEN, BUFFERS, DONE, WANT, GRANTED, DATA, _, CLOSE_SEEN, MORE, WAKE,
 DONE_KEEP, SIGNALS) = range(16)
CHANNELS = (("IPCRTR", 2048, 3), ("adsp_apps", 512, 2))


def chunk(size, left):
    return struct.pack("<II", size, left)


class Wide(Device):
    """Partitions with room for both rings."""
    size, extent = 0x20000, 0x6000

    def __init__(self):
        super().__init__(hosts=((0, ADSP),), items=512)


class End:
    """The other processor. It reads our ring after every signal and keeps what it got."""

    def __init__(self, device, size=0x400):
        self.device, self.size = device, size
        self.at = None           # its ring
        self.records = []
        self.signals = 0
        self.reads = True
        self.before = bytes(OUT_BYTES)
        device.controller.sent[SIGNAL] = self.signal

    @property
    def cursors(self):
        return self.device.mine[CURSORS][0]

    def cursor(self, index, value=None):
        if value is None:
            return self.device.get(self.cursors + 4*index)
        return self.device.set(self.cursors + 4*index, value)

    def start(self, place=0):
        self.at = self.device.allocate(ADSP, IN, self.size)
        self.cursor(2, place)
        self.cursor(3, place)

    def put(self, data):
        head, tail = self.cursor(3), self.cursor(2)
        if len(data) >= (tail - head - 1) % self.size + 1:
            raise AssertionError("the test overruns the ring")
        for i, byte in enumerate(data):
            self.device.data[self.at + (head + i) % self.size] = byte
        self.cursor(3, (head + len(data)) % self.size)

    def say(self, command, number, word=0, data=b""):
        self.put(struct.pack("<HHI", command, number, word) + data.ljust(align(len(data)), b"\xaa"))

    def name(self, number, name):
        self.say(OPEN, number, len(name) + 1, name.encode() + b"\0")

    def signal(self):
        self.signals += 1
        if self.reads:
            self.read()

    def read(self):
        begin, _ = self.device.mine[OUT]
        tail, head = self.cursor(0), self.cursor(1)
        ring = bytes(self.device.data[begin:begin + OUT_BYTES])
        data = (ring*2)[tail:head + OUT_BYTES*(head < tail)]
        while data:
            command, number, word = struct.unpack("<HHI", data[:8])
            size = {OPEN: word, BUFFERS: 8*word}.get(command, 0)
            if command == DATA:
                size = 8 + struct.unpack("<I", data[8:12])[0]
            self.records.append((command, number, word, data[8:8 + size]))
            if any(data[8 + size:8 + align(size)]) or len(data) < 8 + align(size):
                raise Violation("padding of a record")
            data = data[8 + align(size):]
        self.cursor(0, head)

    def take(self):
        records, self.records = self.records, []
        return records


def buffers(channel, size, count):
    return [(BUFFERS, channel, 1, struct.pack("<II", size, i + 1)) for i in range(count)]


class GlinkTest(RemoteBridge):
    def attach(self, place=0, size=0x400, channels=CHANNELS):
        device = self.start(Wide())
        self.assertEqual((self.call("o", POLLS, device.size), self.call("I")), ([1], [1]))
        self.end = end = End(device, size)
        words = [w for name, bytes_, count in channels for w in (bytes_, count, len(name), *name.encode())]
        self.words = ADSP, 3, 0, 0, len(channels), *words
        self.assertEqual(self.call("H", *self.words), [1])
        if place is not None:
            end.start(place)
        return device, end

    def next(self):
        return self.call("n")

    def connect(self, place=0, keep=1, size=0x400):
        """Both channels are open and all buffers are lent."""
        device, end = self.attach(place, size)
        self.assertEqual(self.call("h"), [1])
        self.assertEqual(end.take(), [(VERSION, 1, 1, b"")])
        end.say(VERSION_SEEN, 1, keep)
        end.say(VERSION, 1, keep)
        for number, (name, *_) in enumerate(CHANNELS):
            end.name(40 + number, name)
            self.assertEqual(self.next(), [OPENED, number, 0])
            end.say(OPEN_SEEN, 1 + number)
            self.assertEqual(self.next()[0], NOTHING)
        end.take()
        return device, end

    # Rings

    def test_empty(self):
        device, end = self.attach(None)
        self.assertEqual(self.call("v"), [0, OUT_BYTES - 16])
        self.assertEqual((self.call("k", 0, 1), self.call("d", 8), self.call("d", 0)), ([0], [0], [1]))
        self.assertEqual([end.cursor(i) for i in range(4)], [0]*4)
        self.assertEqual([end - start for start, end in device.mine.values()], [32, OUT_BYTES])
        self.assertEqual((end.signals, self.next()[0]), (0, NOTHING))

    def test_old_cursors(self):
        """What the last run left is gone, whoever wrote it."""
        device, end = self.attach()
        for i in range(8):
            end.cursor(i, 8*i + 8)
        self.assertEqual(self.call("H", *self.words), [1])
        self.assertEqual([end.cursor(i) for i in range(8)], [0]*4 + [40, 48, 56, 64])

    def test_running(self):
        """One that runs already has said hello before we were there."""
        device, end = self.attach()
        end.say(VERSION, 1, 1)
        for i, value in ((0, 48), (1, 48), (2, 0x80)):
            end.cursor(i, value)
        self.assertEqual(self.call("H", *self.words[:3], 1, *self.words[4:]), [1])
        self.assertEqual([end.cursor(i) for i in range(4)], [48, 0, 0, 8])
        end.cursor(0, 0)
        self.assertEqual((self.next()[0], end.take()), (NOTHING, [(VERSION_SEEN, 1, 1, b"")]))

    def test_other_items(self):
        for item, size in ((CURSORS, 40), (OUT, OUT_BYTES - 8)):
            device = self.start(Wide())
            self.call("o", POLLS, device.size)
            device.allocate(ADSP, item, size)
            self.assertEqual(self.call("H", ADSP, 3, 0, 0, 1, 8, 1, 1, 0x61), [0])
            self.assertEqual((self.call("h"), self.next()[0]), ([0], FAILED))
        for size, found in ((56, False), (0x44, False), (64, True)):
            device, end = self.attach(None, size)
            end.start()
            end.say(WAKE, 0)
            self.assertEqual(self.call("v")[0], 8 if found else 0)

    def test_read(self):
        for place in (0, 8, 0x3f0, 0x3f8):
            device, end = self.attach(place)
            data = bytes(range(1, 65))
            end.put(data)
            self.assertEqual(self.call("v")[0], 64)
            for at, size in ((0, 64), (0, 0), (64, 0), (1, 3), (5, 11), (7, 1), (63, 1), (8, 56)):
                self.assertEqual(self.call("k", at, size), [1, *data[at:at + size]])
            for at, size in ((0, 65), (64, 1), (65, 0), (ONES, 1), (1, ONES)):
                self.assertEqual(self.call("k", at, size), [0])
            for size in (4, 7, 9, 72, ONES, 0xfffffff8):
                self.assertEqual(self.call("d", size), [0])
            self.assertEqual(end.cursor(2), place)
            self.assertEqual((self.call("d", 16), self.call("k", 0, 4)), ([1], [1, *data[16:20]]))
            self.assertEqual((self.call("d", 48), self.call("v")[0]), ([1], 0))
            self.assertEqual(end.cursor(2), (place + 64) % 0x400)

    def test_write(self):
        device, end = self.attach()
        generator = random.Random(2)
        end.reads = False
        total = 0
        for size in (0, 1, 7, 8, 9, 64, *(generator.randrange(3000) for _ in range(30))):
            data = bytes(generator.randrange(1, 256) for _ in range(size))
            self.assertEqual(self.call("w", DATA | 9 << 16, 7, size + 8, *chunk(size, 0), *data), [1])
            self.assertEqual((end.signals, self.call("v")[1]), (1, OUT_BYTES - 16 - align(size) - 16))
            end.read()
            self.assertEqual(end.take(), [(DATA, 9, 7, chunk(size, 0) + data)])
            end.signals = 0
            total += align(size) + 16
        self.assertGreater(total, 2*OUT_BYTES)

    def test_full(self):
        device, end = self.attach()
        end.reads = False
        room = OUT_BYTES - 16
        # Nothing of a record that does not fit is ever seen.
        for size in (room - 7, room, ONES, ONES - 7):
            if size <= room:
                self.assertEqual(self.call("w", 1, 2, size, *bytes(size)), [0])
        self.assertEqual((end.signals, end.cursor(1)), (0, 0))
        self.assertEqual(self.call("w", 1, 2, room - 16, *bytes(room - 16)), [1])
        self.assertEqual((self.call("v")[1], self.call("w", 1, 2, 1, 0), self.call("w", 1, 2, 0)), (8, [0], [1]))
        self.assertEqual((self.call("v")[1], self.call("w", 1, 2, 0), end.signals), (0, [0], 2))
        end.cursor(0, end.cursor(1))
        self.assertEqual(self.call("v")[1], room)
        for free in (0, 8, 16, 24):
            end.cursor(0, (end.cursor(1) + free) % OUT_BYTES)
            self.assertEqual(self.call("v")[1], max(0, free - 16) if free else room)

    def test_damaged_cursors(self):
        for index, value in ((0, OUT_BYTES), (1, OUT_BYTES), (0, 4), (1, 4), (0, ONES), (1, 0xfffffff8),
                             (2, 0x400), (3, 0x400), (2, 4), (3, 4), (2, ONES), (3, 0xfffffff8)):
            device, end = self.attach()
            self.call("v")
            end.put(bytes(16))
            old = end.cursor(index), end.cursor(index ^ 1)
            end.cursor(index, value)
            result = self.call("v")
            self.assertEqual(result[index < 2], ONES)
            self.assertNotEqual(result[index >= 2], ONES)
            if index < 2:
                self.assertEqual((self.call("w", 1, 2, 0), end.signals), ([0], 0))
            else:
                self.assertEqual((self.call("k", 0, 1), self.call("d", 0), self.call("d", 8)), ([0], [0], [0]))
            self.assertEqual(self.next()[0], FAILED)
            end.cursor(index ^ 1, value)
            self.assertEqual(self.call("v")[index < 2], ONES)
            # It does not recover on its own.
            end.cursor(index, old[0])
            end.cursor(index ^ 1, old[1])
            self.assertEqual((self.next()[0], self.call("h")), (FAILED, [0]))

    # Channels

    def test_connect(self):
        device, end = self.attach()
        self.assertEqual((self.call("h"), end.take()), ([1], [(VERSION, 1, 1, b"")]))
        end.say(VERSION_SEEN, 1, 1)
        end.say(VERSION, 1, 0xf)
        self.assertEqual((self.next()[0], end.take()), (NOTHING, [(VERSION_SEEN, 1, 1, b"")]))
        end.name(9, "other")
        end.name(7, "adsp_apps")
        self.assertEqual(self.next(), [OPENED, 1, 0])
        self.assertEqual(end.take(), [(OPEN_SEEN, 9, 0, b""), (OPEN_SEEN, 7, 0, b""), (OPEN, 2, 10, b"adsp_apps\0")])
        # Before the answer nothing can be asked.
        self.assertEqual((self.call("q", 1, 64), self.call("y", 1, 1)), ([0], [0]))
        end.say(OPEN_SEEN, 2)
        self.assertEqual((self.next()[0], end.take()), (NOTHING, buffers(2, 512, 2)))
        for channel, number, want in ((1, 1, 1), (1, 2, 1), (1, 0, 0), (1, 3, 0), (0, 1, 0), (2, 1, 0), (ONES, 1, 0)):
            self.assertEqual(self.call("y", channel, number), [want])
        self.assertEqual(end.take(), [(DONE_KEEP, 2, 1, b""), (DONE_KEEP, 2, 2, b"")])
        for channel, size, want in ((1, 64, 1), (1, 0, 0), (0, 64, 0), (2, 64, 0)):
            self.assertEqual(self.call("q", channel, size), [want])
        self.assertEqual(end.take(), [(WANT, 2, 64, b"")])

    def test_wrapped(self):
        """Every record may lie across the end of the ring."""
        for place in range(0x3c0, 0x400, 8):
            device, end = self.connect(place)
            end.say(DATA, 41, 1, chunk(21, 0) + bytes(range(21)))
            self.assertEqual(self.next(), [RECORD, 1, 40])
            self.assertEqual(self.call("k", 16, 21), [1, *range(21)])

    def test_versions(self):
        for command, version, features, answer, keeps in (
                (VERSION, 1, 1, (VERSION_SEEN, 1, 1, b""), True), (VERSION, 1, 8, (VERSION_SEEN, 1, 0, b""), False),
                (VERSION, 2, 0, (VERSION_SEEN, 1, 1, b""), True), (VERSION, 0, 0, None, True),
                (VERSION_SEEN, 1, 1, None, True), (VERSION_SEEN, 1, 9, None, True),
                (VERSION_SEEN, 1, 2, (VERSION, 1, 0, b""), False), (VERSION_SEEN, 3, 0, (VERSION, 1, 1, b""), True)):
            device, end = self.attach()
            end.say(command, version, features)
            self.assertEqual((self.next()[0], end.take()), (NOTHING, [answer] if answer else []))
            # It no longer matters what the other side can do alone.
            end.say(VERSION, 1, 1)
            self.assertEqual((self.next()[0], end.take()), (NOTHING, [(VERSION_SEEN, 1, int(keeps), b"")]))
            end.say(VERSION_SEEN, 1, int(keeps))
            self.assertEqual((self.next()[0], end.take()), (NOTHING, []))
        device, end = self.attach()
        end.say(VERSION_SEEN, 0)
        self.assertEqual(self.next()[0], FAILED)

    def test_without_reuse(self):
        device, end = self.connect(keep=0)
        self.assertEqual((self.call("y", 0, 3), end.take()), ([1], [
            (DONE, 1, 3, b""), (BUFFERS, 1, 1, chunk(2048, 3))]))
        # Both or none
        end.reads = False
        self.call("w", 1, 2, OUT_BYTES - 48, *bytes(OUT_BYTES - 48))
        self.assertEqual((self.call("v")[1], self.call("y", 0, 3)), (24, [1]))
        end.cursor(0, (end.cursor(1) + 32) % OUT_BYTES)
        self.assertEqual((self.call("v")[1], self.call("y", 0, 3), self.call("v")[1]), (16, [0], 16))
        end.cursor(0, 4)
        self.assertEqual(self.call("y", 0, 3), [0])

    def test_records(self):
        device, end = self.connect()
        for command, word, data in ((DATA, 2, bytes(8)), (DATA, 2, chunk(5, 9) + b"abcde"),
                                    (MORE, 2, chunk(9, 0) + b"fghijklmn"),
                                    (BUFFERS, 3, bytes(24)), (DONE, 7, b""), (DONE_KEEP, 7, b""), (GRANTED, 1, b""),
                                    (SIGNALS, 0xf, b"")):
            # Those of a channel that is not ours are dropped.
            end.say(command, 77, word, data)
            end.say(command, 0, word, data)
            end.say(command, 41, word, data)
            size = 8 + align(len(data))
            for _ in range(2):
                self.assertEqual(self.next(), [RECORD, 1, size])
            self.assertEqual(self.call("v")[0], size)
            self.assertEqual(self.call("k", 0, 8 + len(data)), [1, *struct.pack("<HHI", command, 41, word), *data])
            self.assertEqual((self.call("d", size), self.next()[0]), ([1], NOTHING))
        self.assertEqual(end.take(), [])

    def test_partial_records(self):
        device, end = self.connect()
        for data in (struct.pack("<HHIII", DATA, 40, 1, 20, 0) + bytes(24),
                     struct.pack("<HHI", BUFFERS, 40, 2) + bytes(16),
                     struct.pack("<HHI", MORE, 40, 2) + chunk(1, 1) + bytes(8)):
            for at in range(0, len(data), 8):
                self.assertEqual(self.next()[0], NOTHING)
                end.put(data[at:at + 8])
            self.assertEqual(self.next(), [RECORD, 0, len(data)])
            self.call("d", len(data))
        end.say(CLOSE, 40)
        self.assertEqual(self.next()[0], CLOSED)
        end.take()
        data = struct.pack("<HHI", OPEN, 40, 7) + b"IPCRTR\0\0"
        end.put(data[:8])
        self.assertEqual((self.next()[0], end.take()), (NOTHING, []))
        end.put(data[8:])
        self.assertEqual(self.next(), [OPENED, 0, 0])

    def test_bad_records(self):
        for command, word, data in (
                (10, 0, b""), (16, 0, b""), (0xffff, 0, b""), (OPEN, 0, b""), (OPEN, 33, bytes(40)), (OPEN, ONES, b""),
                (BUFFERS, 0, b""), (BUFFERS, 0x7f, b""), (BUFFERS, 0x80, b""), (BUFFERS, 0x20000001, b""),
                (DATA, 1, chunk(0x3e9, 0)), (DATA, 1, chunk(0x401, 0)), (DATA, 1, chunk(0xfffffff0, 0)),
                (MORE, 1, chunk(ONES, 0))):
            device, end = self.connect()
            end.say(command, 40, word, data)
            self.assertEqual(self.next()[0], FAILED, (command, word))
            self.assertEqual((self.next()[0], self.call("y", 0, 1), self.call("q", 0, 1)), (FAILED, [0], [0]))
        # The longest ones that can ever arrive
        for command, word, data in ((BUFFERS, 0x7e, b""), (DATA, 1, chunk(0x3e8, 0))):
            device, end = self.connect()
            end.say(command, 40, word, data)
            self.assertEqual(self.next()[0], NOTHING)

    def test_names(self):
        for name, found in (("IPCRTR\0junk", True), ("IPCRTRx", False), ("IPCRT", False), ("ipcrtr", False),
                            ("xPCRTR", False), ("", False), ("x"*31, False)):
            device, end = self.attach()
            end.name(5, name)
            self.assertEqual(self.next()[0], OPENED if found else NOTHING)
            self.assertEqual(end.take(), [(OPEN_SEEN, 5, 0, b"")] + [(OPEN, 1, 7, b"IPCRTR\0")]*found)
        # Without its zero a name is not complete.
        device, end = self.attach()
        end.put(struct.pack("<HHI", OPEN, 5, 6) + b"IPCRTR\0\0")
        self.assertEqual(self.next()[0], NOTHING)
        long = "n"*31
        device, end = self.attach(channels=((long, 64, 32),))
        end.name(5, long)
        self.assertEqual((self.next(), end.take()[1]), ([OPENED, 0, 0], (OPEN, 1, 32, long.encode() + b"\0")))
        end.say(OPEN_SEEN, 1)
        self.assertEqual((self.next()[0], end.take()), (NOTHING, buffers(1, 64, 32)))

    def test_close(self):
        device, end = self.connect()
        end.say(CLOSE, 41)
        end.say(DATA, 41, 1, chunk(1, 0) + b"x")
        end.say(CLOSE_SEEN, 2)
        self.assertEqual(self.next(), [CLOSED, 1, 0])
        self.assertEqual((self.next()[0], end.take()), (NOTHING, [(CLOSE_SEEN, 41, 0, b""), (CLOSE, 2, 0, b"")]))
        self.assertEqual((self.call("y", 1, 1), self.call("y", 0, 1)), ([0], [1]))
        end.take()
        # It comes back under another number.
        end.name(50, "adsp_apps")
        end.say(OPEN_SEEN, 2)
        self.assertEqual((self.next(), self.next()[0]), ([OPENED, 1, 0], NOTHING))
        self.assertEqual(end.take(), [(OPEN_SEEN, 50, 0, b""), (OPEN, 2, 10, b"adsp_apps\0"), *buffers(2, 512, 2)])
        # One that nobody here knows gets its answer as well.
        end.say(CLOSE, 99)
        self.assertEqual((self.next()[0], end.take()), (NOTHING, [(CLOSE_SEEN, 99, 0, b"")]))

    def test_late_answer(self):
        """A channel closes before our request was answered and opens again at once."""
        device, end = self.attach()
        end.name(5, "IPCRTR")
        end.say(CLOSE, 5)
        end.name(6, "IPCRTR")
        end.say(OPEN_SEEN, 1)
        self.assertEqual([self.next()[0] for _ in range(4)], [OPENED, CLOSED, OPENED, NOTHING])
        self.assertEqual([r[0] for r in end.take()], [OPEN_SEEN, OPEN, CLOSE_SEEN, CLOSE, OPEN_SEEN, OPEN])
        self.assertEqual(self.call("y", 0, 1), [0])
        end.say(CLOSE_SEEN, 1)
        end.say(OPEN_SEEN, 1)
        self.assertEqual((self.next()[0], end.take()), (NOTHING, buffers(1, 2048, 3)))
        device, end = self.attach()
        end.name(5, "IPCRTR")
        end.say(CLOSE, 5)
        end.say(OPEN_SEEN, 1)
        self.assertEqual([self.next()[0] for _ in range(3)], [OPENED, CLOSED, NOTHING])
        self.assertNotIn(BUFFERS, [r[0] for r in end.take()])

    def test_odd_answers(self):
        device, end = self.connect()
        for number in (0, 1, 2, 3, 0xffff):
            end.say(OPEN_SEEN, number)
        self.assertEqual((self.next()[0], end.take()), (NOTHING, []))
        end.name(60, "IPCRTR")
        self.assertEqual(self.next()[0], FAILED)
        device, end = self.attach()
        end.name(0, "IPCRTR")
        self.assertEqual(self.next()[0], FAILED)

    def test_endless_reopening(self):
        device, end = self.attach()
        for number in range(1, 257):
            end.name(number, "IPCRTR")
            self.assertEqual(self.next()[0], OPENED if number < 256 else FAILED)
            end.say(CLOSE, number)
            self.next()

    def test_wants(self):
        device, end = self.connect()
        end.say(WANT, 41, 100)
        end.say(WANT, 99, 100)
        end.say(WAKE, 0)
        end.signals = 0
        self.assertEqual((self.next()[0], end.take(), end.signals), (NOTHING, [(GRANTED, 2, 0, b"")], 2))

    def test_no_room(self):
        """What needs an answer waits until there is room for it, and records do not."""
        for command, number, word, data in ((VERSION, 1, 1, b""), (OPEN, 60, 3, b"ab\0"), (CLOSE, 41, 0, b""),
                                            (WANT, 41, 8, b""), (OPEN_SEEN, 9, 0, b"")):
            device, end = self.connect()
            end.reads = False
            fill = OUT_BYTES - 16 - 512
            self.call("w", 0xaa, 0, fill, *bytes(fill))
            self.assertEqual(self.call("v")[1], 504)
            end.say(command, number, word, data)
            left = self.call("v")[0]
            self.assertEqual((self.next()[0], self.call("v")), (NOTHING, [left, 504]))
            end.cursor(0, 8 + end.cursor(0))
            self.assertEqual((self.next()[0], self.call("v")[0]), (CLOSED if command == CLOSE else NOTHING, 0))
            end.cursor(0, (end.cursor(1) + 16) % OUT_BYTES)
            for kind, size in ((DONE, 0), (BUFFERS, 8)):
                end.say(kind, 40, 1, bytes(size))
                self.assertEqual(self.next(), [RECORD, 0, 8 + size])
                self.assertEqual(self.call("d", 8 + size), [1])
            self.assertEqual((self.call("h"), self.call("q", 0, 1)), ([0], [0]))
            end.say(CLOSE_SEEN, 1)
            self.assertEqual((self.next()[0], self.call("v")[0]), (NOTHING, 0))


if __name__ == "__main__":
    unittest.main()
