# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the camera capture kit against a simulated receiver, write master and test generator."""
import itertools
import random
import subprocess
import tempfile
import unittest
from pathlib import Path

from bridge import ONES, ROOT, Bridge, Violation

POLLS = 4
NOTHING, DONE, DAMAGED, FAILED = range(4)
GENERATOR = 6
CHECKSUM = 1 << 25              # an event of the receiver that spoils an image
# Registers relative to the receiver.
MODE, RESET, APPLY, REGISTERS, ADDRESS, UPDATE = 0x108, 0x10c, 0x110, 0x114, 0x118, 0x11c
TOP, ENDS, LINK, CHECKS, PATH, RUN, PACKING = 0x180, 0x1a0, 0x880, 0x884, 0x3080, 0x3088, 0x3094
BUS_APPLY, WRITER, NEXT, INCREMENT, IN_USE = 0x9848, 0xa800, 0xa804, 0xa808, 0xa88c
FRAME = {0xa80c: 0xffff, 0xa814: 0xffff, 0xa818: 0, 0xa830: 0, 0xa834: 1, 0xa864: 1, 0xa870: 0, 0xa868: ONES}
# Status: its mask, its clear register and the register that applies the clear.
EVENTS = {TOP: (0x184, 0x188, APPLY), 0x190: (0x194, 0x198, APPLY), ENDS: (0x1a4, 0x1a8, APPLY),
          0x1b0: (0x1b4, 0x1b8, APPLY), 0x1c0: (0x1c4, 0x1c8, APPLY), 0x224: (0x228, 0x22c, APPLY),
          0x9838: (0x9810, 0x9824, BUS_APPLY)}
MASKS = {0x184: 0x1000f, 0x194: 0x220, 0x1a4: 0x10000, 0x1b4: 0x2ffff000, 0x1c4: 0x18e8, 0x228: 0x3e1c6091,
         0x9810: 0xd0000000}
CLEARS = {clear: status for status, (_, clear, _) in EVENTS.items()}
OFFENDERS = (0x98b0, 0x98b8, 0x98c0)
# Registers of the generator.
TPG = 0x93fd000 - 0x92d3000
CONTROL, SEED, T_STATUS, T_MASK, T_CLEAR, T_APPLY, COMMAND = (TPG + o for o in (0x64, 0x6c, 0x1e0, 0x1e4, 0x1e8, 0x1f0,
                                                                                0x1f4))
T_SETTINGS = [TPG + o for o in (0x68, 0x70, 0x74, 0x78, 0x7c, 0x80, 0x84, 0xac)]


class Stream:
    """Arguments of the kit for a RAW10 image unless a test says otherwise."""

    def __init__(self, source=GENERATOR, cphy=0, lanes=4, order=None, channel=0, type=0x2b, width=64, height=4,
                 bits=None, stride=None, epd=0):
        self.source, self.cphy, self.lanes, self.channel, self.type = source, cphy, lanes, channel, type
        self.order = order if order is not None else 0x3210 & (1 << 4*lanes) - 1
        self.width, self.height, self.epd = width, height, epd
        self.bits = bits or {0x28: 6, 0x29: 7, 0x2a: 8, 0x2b: 10, 0x2c: 12, 0x2d: 14, 0x2e: 16, 0x2f: 20}.get(type, 8)
        self.stride = -(-width*self.bits // 128)*16 if stride is None else stride

    @property
    def words(self):
        return (self.source, self.cphy, self.lanes, self.order, self.channel, self.type, self.bits, self.width,
                self.height, self.stride, self.epd)

    @property
    def size(self):
        return self.stride*self.height

    @property
    def link(self):
        source = 3 << 27 if self.source == GENERATOR else self.source + 1 << 20
        return source | self.cphy << 24 | self.order << 4 | self.lanes - 1

    @property
    def path(self):
        return 1 << 31 | self.channel << 22 | self.type << 16 | 0xf << 12


class Camera:
    """Receiver and write master. Images begin and end when a test says so.

    The address register shows the buffer that the write master took. With
    late set it shows the last finished one instead, because the name of the
    register in the vendor driver leaves that open. With keeps set a reset stops
    the path but leaves the settings alone, because nothing says what it clears."""

    def __init__(self, late=False, keeps=False):
        self.late, self.keeps = late, keeps
        self.stream = None
        self.status = dict.fromkeys(EVENTS, 0)
        self.masks = {mask: 0 for mask, _, _ in EVENTS.values()}
        self.clears = {}
        self.offenders = dict.fromkeys(OFFENDERS, 0)
        self.r = {MODE: 0, LINK: 0x7, CHECKS: 0, PATH: 0, RUN: 0, PACKING: 0, WRITER: 1, NEXT: 0x55, INCREMENT: 7,
                  **dict.fromkeys(FRAME, 0x33)}
        self.commands = {}
        self.updated = False     # the path knows its settings
        self.queue = []
        self.current = None      # buffer that the write master uses
        self.active = False      # an image is being written
        self.draining = []       # buffers of images whose end is not reported
        self.shown = 0x55
        self.held = set()        # buffers that belong to the hardware
        self.sizes = {}          # all buffers of the owner
        self.memory = {}         # buffer: number of the image in it, negative while it is not whole
        self.history = {}        # buffer: all images written since the hardware got it
        self.images = 0
        self.resetting = None    # polls until the reset is done
        self.reset_delay = 1     # None for a reset that never finishes
        self.stuck = None        # register and bits that do not follow a write
        self.sticky = None       # status register that cannot be cleared
        self.accesses = 0
        self.fault = None        # number of an access that reads all ones or is lost
        self.stays = False
        self.dead = False
        self.log = []
        self.lost_writes = []
        self.between = None      # runs before every access
        self.reset_tpg()

    # Images.

    def latch(self, status, bits):
        self.status[status] |= bits & self.masks[EVENTS[status][0]]

    @property
    def running(self):
        return self.r[RUN] == 1 and self.updated

    def start(self):
        """The first line arrives."""
        if self.running:
            self.latch(0x224, 1 << 4 | 1 << 12)

    def take(self):
        """The write master needs an address. Without a new one it keeps the last."""
        if not self.running:
            return
        if self.queue:
            self.current = self.queue.pop(0)
        if self.current is None:
            raise Violation("an image without a buffer")
        if not self.late:
            self.shown = self.current >> 8
        self.active = True
        self.images += 1
        self.touch(self.current, -self.images)
        self.history.setdefault(self.current, []).append(self.images)

    def finish(self):
        """The last line arrived, but the memory may not have all of it."""
        if self.active:
            # The image before is complete by now.
            self.report(lose=True)
            self.active = False
            self.draining.append((self.current, self.images))

    def report(self, lose=False):
        """The oldest finished image is in memory."""
        if not self.draining:
            return
        buffer, image = self.draining.pop(0)
        if self.memory.get(buffer) == -image:
            self.touch(buffer, image)
        if self.late:
            self.shown = buffer >> 8
        if not lose:
            self.latch(ENDS, 1 << 16)

    def image_ends_and_next_begins(self):
        self.finish()
        self.report()
        self.start()
        self.take()

    def image(self, lose=False):
        self.start()
        self.take()
        self.finish()
        self.report(lose)

    def touch(self, buffer, value):
        if buffer not in self.held:
            raise Violation(f"write to {buffer:#x}, which is not in use")
        if self.stream.size > self.sizes[buffer]:
            raise Violation("write beyond a buffer")
        self.memory[buffer] = value

    def returned(self, buffer):
        """The kit gave a buffer back. Nothing may write to it any more."""
        if buffer not in self.held:
            raise Violation(f"{buffer:#x} was not in use")
        if self.running and (buffer == self.current or buffer in self.queue or
                             buffer in [b for b, _ in self.draining]):
            raise Violation(f"{buffer:#x} came back early")
        self.held.remove(buffer)

    # Registers.

    def damaged(self, offset, write):
        if self.between:
            self.between()
        self.log.append((offset, write))
        self.accesses += 1
        if self.accesses == self.fault:
            self.dead = self.stays
            if write:
                self.lost_writes.append(offset)
            return True
        return self.dead

    def tick(self):
        if self.resetting is not None and self.reset_delay is not None:
            self.resetting -= 1
            if self.resetting <= 0:
                self.reset()

    def reset(self):
        self.resetting = None
        if not self.keeps:
            self.r.update({LINK: 0, CHECKS: 0, PATH: 0, RUN: 0, PACKING: 0})
        self.updated = False
        # Writes under way still finish.
        self.active = False
        self.latch(TOP, 1)

    def read(self, offset):
        if self.damaged(offset, False):
            return ONES
        if offset >= TPG:
            return self.read_tpg(offset)
        if offset in (0, 0x9800):
            return 0xa0080000 + offset
        if offset in self.status:
            return self.status[offset]
        if offset in self.offenders:
            return self.offenders[offset]
        if offset == IN_USE:
            return self.shown
        value = self.masks.get(offset, self.r.get(offset))
        if value is None or offset == 0xa868:
            raise Violation(f"read of {offset:#x}")
        if self.stuck and self.stuck[0] == offset:
            value ^= self.stuck[1]
        return value

    def write(self, offset, value):
        if self.damaged(offset, True):
            return
        if offset >= TPG:
            self.write_tpg(offset, value)
        elif offset in CLEARS:
            self.clears[CLEARS[offset]] = value
        elif offset in (APPLY, BUS_APPLY):
            self.only(value, 1)
            for status in [s for s in self.clears if EVENTS[s][2] == offset]:
                bits = self.clears.pop(status)
                if status != self.sticky:
                    self.status[status] &= ~bits
        elif offset in self.masks:
            self.masks[offset] = value
        elif offset == RESET:
            self.only((self.r[MODE], value), (0x11, 5))
            if self.r[RUN] and RUN not in self.lost_writes:
                raise Violation("reset of a path that runs")
            if not self.masks[0x184] & 1 or self.status[TOP] & 1:
                raise Violation("the end of the reset would go unnoticed")
            self.resetting = self.reset_delay
            if self.reset_delay == 0:
                self.reset()
        elif offset in (REGISTERS, ADDRESS):
            self.only(value, 0x100)
            self.commands[offset] = value
        elif offset == UPDATE:
            self.only(value, 1)
            self.update()
        elif offset in self.r:
            self.configure(offset, value)
        else:
            raise Violation(f"write of {offset:#x}")

    @staticmethod
    def only(value, wanted):
        if value != wanted:
            raise Violation(f"{value} instead of {wanted}")

    def update(self):
        commands, self.commands = self.commands, {}
        if not commands and not self.lost_writes:
            raise Violation("an update of nothing")
        if ADDRESS in commands:
            buffer = self.r[NEXT] << 8
            if self.r[WRITER] != 0x10001:
                raise Violation("an address for a closed write master")
            if buffer not in self.held:
                raise Violation(f"{buffer:#x} does not belong to the hardware")
            if len(self.queue) == 2:
                raise Violation("more than two addresses ahead")
            self.queue.append(buffer)
        if REGISTERS in commands:
            self.updated = True

    def configure(self, offset, value):
        if self.resetting is not None and (offset, value) not in ((RUN, 0), (MODE, 0x11)):
            raise Violation("write during a reset")
        if offset == RUN and value:
            self.only(value, 1)
            self.check()
        elif offset == PATH and value >> 31 and self.r[RUN]:
            raise Violation("the path runs before it knows its buffers")
        elif offset == WRITER:
            if self.running or value not in (0, 0x10001):
                raise Violation("change of a write master in use, or to a mode that is not known")
            if not value:
                self.queue, self.current, self.draining = [], None, []
        elif self.running and offset not in (RUN, NEXT, MODE):
            raise Violation(f"change of {offset:#x} during a capture")
        self.r[offset] = value

    def check(self):
        """All settings of a path that is about to run."""
        s = self.stream
        checks = (5 if s.channel > 3 else 1) | s.epd << 8
        wanted = {LINK: s.link, CHECKS: checks, PATH: s.path, PACKING: 0x8000, WRITER: 0x10001,
                  INCREMENT: s.size >> 8, **FRAME}
        for offset, value in wanted.items():
            # Only this one cannot be read back.
            if self.r[offset] != value and (offset, self.lost_writes) != (0xa868, [0xa868]):
                raise Violation(f"{offset:#x} is {self.r[offset]:#x} instead of {value:#x}")
        if self.masks != MASKS:
            raise Violation("an event is not watched")
        if (not self.updated or len(self.queue) != 2) and not {REGISTERS, ADDRESS, UPDATE} & {*self.lost_writes}:
            raise Violation("the path does not know its settings or its buffers")

    # Generator.

    def reset_tpg(self):
        self.t = {**dict.fromkeys(T_SETTINGS, 0x77), CONTROL: 0, SEED: 0, T_MASK: 0, T_STATUS: 0}
        self.tpg = False         # settings of a running generator, or None while it stops
        self.frames = self.cleared = 0
        self.end_delay = 1       # polls until it reports its end, or None for never
        self.left = None

    def read_tpg(self, offset):
        if offset == TPG:
            return 0x10000005
        if offset == T_STATUS and self.left is not None and self.tpg is None:
            if self.left == 0:
                self.t[T_STATUS] |= self.t[T_MASK] & 1
            self.left -= 1
        if offset in (SEED, COMMAND) or offset not in self.t:
            raise Violation(f"read of {offset:#x}")
        value = self.t[offset]
        if self.stuck and self.stuck[0] == offset:
            value ^= self.stuck[1]
        return value

    def write_tpg(self, offset, value):
        if offset == T_CLEAR:
            self.only(value, 1)
            self.cleared = 1
        elif offset == T_APPLY:
            self.only(value, 1)
            self.t[T_STATUS] &= ~self.cleared
        elif offset == COMMAND:
            if value == 1:
                self.t.update(dict.fromkeys(T_SETTINGS, 0x77))
                self.tpg = False
            elif value == 0x10:
                if self.t[T_STATUS] & 1:
                    raise Violation("start over the end of the last run")
                s = self.stream
                self.tpg = [self.t[o] for o in (CONTROL, *T_SETTINGS)]
                wanted = 0xa0000 | s.lanes - 1 << 4 | s.cphy << 3
                self.only(self.tpg, [wanted, self.frames << 16 | s.channel, 300, 100, 0, s.width << 16 | s.height,
                                     s.type, s.type - 0x29 << 28 | 8, 0])
                self.only(self.t[T_MASK], 1)
                # Nothing shows that this write was lost.
                if self.lost_writes != [SEED]:
                    self.only(self.t[SEED], 0x12345678)
            else:
                self.only(value, 0)
                if self.tpg:
                    self.tpg, self.left = None, self.end_delay
        elif offset in self.t and offset != T_STATUS:
            if offset in T_SETTINGS and self.tpg:
                raise Violation("change of a running generator")
            self.t[offset] = value
        else:
            raise Violation(f"write of {offset:#x}")


class CaptureTest(Bridge):
    source, harness = "ArtCamera/Csid.c ArtCamera/Tpg.c", "camera_capture.c"

    def attach(self, stream=None, late=False, buffers=3, keeps=False):
        # One process serves all devices of a test.
        device = self.device = Camera(late, keeps) if self.kit else self.start(Camera(late, keeps))
        device.stream = stream or Stream()
        size = -(-device.stream.size // 256)*256
        # Each buffer has free space behind it.
        self.buffers = [0x80000000 + 2*size*i for i in range(buffers)]
        device.sizes = dict.fromkeys(self.buffers, device.stream.size)
        self.assertEqual(self.call("o", POLLS, 1), [1])
        self.assertEqual(device.accesses, 0)
        return device

    def begin(self, device, buffers=None):
        buffers = self.buffers if buffers is None else buffers
        device.held, before = {*buffers}, device.accesses
        ok, = self.call("s", *device.stream.words, len(buffers), *(w for b in buffers for w in (b >> 32, b & ONES)))
        if device.accesses == before:
            self.assertEqual(ok, 0)
            device.held = set()
        return ok

    def next(self, device, orderly=True):
        """Result and buffer. The buffer goes back to the owner."""
        result, high, low, *numbers = self.call("n")
        self.started, self.ended, self.lost, self.address, *self.errors = numbers
        buffer = high << 32 | low
        if result in (DONE, DAMAGED):
            device.returned(buffer)
            if orderly and result == DONE and device.memory.get(buffer, 0) <= 0:
                self.fail(f"{buffer:#x} holds no image")
        else:
            self.assertEqual(buffer, 0)
        return result, buffer

    def give(self, device, buffer):
        device.held.add(buffer)
        device.history.pop(buffer, None)
        ok, = self.call("g", buffer >> 32, buffer & ONES)
        return ok

    def finish(self, device):
        ok, = self.call("x")
        if ok:
            self.assertEqual((device.r[RUN], device.r[WRITER], device.r[PATH], device.queue), (0, 0, 0, []))
            device.held = set()
        return ok

    def works(self, device):
        """A new capture delivers."""
        self.assertEqual(self.begin(device), 1)
        device.image()
        self.assertEqual(self.next(device), (NOTHING, 0))
        first = device.current
        device.image()
        self.assertEqual(self.next(device), (DONE, first))
        self.assertEqual(self.finish(device), 1)

    def test_images(self):
        for late in (False, True):
            for count in (3, 5, 8):
                device = self.attach(late=late, buffers=count)
                self.assertEqual(self.begin(device), 1)
                self.assertEqual(self.next(device), (NOTHING, 0))
                device.start()
                device.take()
                self.assertEqual(self.next(device), (NOTHING, 0))
                for i in range(20):
                    device.finish()
                    device.report()
                    # The next image has to begin before the last one comes back.
                    want = (DONE, self.buffers[(i - late) % count]) if late and i else (NOTHING, 0)
                    self.assertEqual(self.next(device), want)
                    if late and i:
                        self.assertEqual(self.give(device, want[1]), 1)
                    device.start()
                    device.take()
                    want = (NOTHING, 0) if late else (DONE, self.buffers[i % count])
                    self.assertEqual(self.next(device), want)
                    if not late:
                        self.assertEqual(self.give(device, want[1]), 1)
                    self.assertEqual((self.started, self.ended, self.lost, any(self.errors)), (i + 2, i + 1, 0, False))
                self.assertEqual(self.finish(device), 1)
                self.works(device)

    def test_two_buffers(self):
        """A buffer comes back with the end of the next image, in time for the one after it."""
        device = self.attach(buffers=2)
        self.assertEqual(self.begin(device), 1)
        back = []
        for _ in range(12):
            for event in (device.start, device.take), (device.finish, device.report):
                for step in event:
                    step()
                result, buffer = self.next(device)
                if buffer:
                    back.append((result, device.memory[buffer]))
                    self.assertEqual(self.give(device, buffer), 1)
        self.assertEqual(back, [(DONE, i) for i in range(1, 12)])

    def test_settings(self):
        """The simulated device compares the registers with the arguments."""
        links = (0, 4, 0x3210), (0, 2, 0x13), (0, 1, 2), (1, 3, 0x210), (1, 3, 0x102), (1, 1, 1)
        streams = [Stream(source, *link) for source in range(7) for link in links]
        streams += [Stream(channel=c, cphy=c > 15, lanes=3) for c in (1, 3, 4, 15, 16, 31)]
        streams += [Stream(3, 1, 3, channel=c, epd=1) for c in (0, 4)]
        sizes = (1280, 720), (8, 1), (65528, 3)
        streams += [Stream(type=t, width=w, height=h) for t in range(0x28, 0x30) for w, h in sizes]
        for stream in streams:
            self.works(self.attach(stream))

    def test_size(self):
        device = self.attach()
        def size(**changes):
            return self.call("b", *Stream(**changes).words)[0]
        self.assertEqual(size(width=1280, height=720), 1600*720)
        self.assertEqual(size(width=4, height=1), 16)
        self.assertEqual(size(width=16, height=3, type=0x2a), 48)
        self.assertEqual(size(width=17, height=3, type=0x2a), 96)
        self.assertEqual(size(width=65532, height=65535, type=0x2d, stride=114688), 0)   # more than 32 bits
        self.assertEqual(size(width=32768, height=65535, type=0x2e), 65536*65535)
        for bad in (dict(width=0), dict(height=0), dict(width=65), dict(stride=79), dict(stride=81), dict(stride=96),
                    dict(stride=0), dict(stride=64), dict(bits=12), dict(type=0x27), dict(type=0x30),
                    dict(type=0x2c, bits=10), dict(source=7), dict(source=255), dict(lanes=0, order=0),
                    dict(lanes=5, order=0x3210),
                    dict(lanes=4, cphy=1), dict(lanes=3, order=0x3210), dict(lanes=4, order=0x3211), dict(order=0x4210),
                    dict(lanes=3, cphy=1, order=0x310), dict(lanes=2, order=0x00), dict(channel=16),
                    dict(channel=32, cphy=1, lanes=3), dict(epd=1)):
            self.assertEqual(size(**bad), 0, bad)
            device.stream = Stream(**bad)
            self.assertEqual(self.begin(device), 0)
        self.assertEqual(device.accesses, 0)

    def test_addresses(self):
        device = self.attach()
        size = device.stream.size
        a, b, c = self.buffers
        top = (1 << 32) - 512
        for bad in ([a], [], [a, a], [a, a + 256], [a + 256, a], [a, b, a], [a, b + 1], [a + 128, b], [a, top + 256],
                    [a, 1 << 32], [1 << 32 | a, b], [a, (1 << 64) - 256]):
            self.assertEqual(self.begin(device, bad), 0, bad)
        self.assertEqual(device.accesses, 0)
        # Without a gap between them, up to the end of the address space.
        whole = self.attach(Stream(height=16))
        end = (1 << 32) - whole.stream.size
        for buffers in ([end - whole.stream.size, end], [end, end - whole.stream.size]):
            whole.sizes = dict.fromkeys(buffers, whole.stream.size)
            self.assertEqual(self.begin(whole, buffers), 1)
            self.assertEqual(self.finish(whole), 1)
        device = self.attach()
        # The last one ends with the address space. The second touches the first.
        device.sizes = dict.fromkeys((0, 512, top), size)
        self.assertEqual(self.begin(device, [0, 512]), 1)
        for bad in (0, 512, 256, 768, 1, top + 256, 1 << 32, 1 << 40):
            self.assertEqual(self.call("g", bad >> 32, bad & ONES), [0], bad)
        self.assertEqual(self.give(device, top), 1)
        for _ in range(2):
            device.image()
        self.next(device)
        device.image()
        self.next(device)
        self.assertEqual(device.current, top)

    def test_full(self):
        device = self.attach(buffers=9)
        self.assertEqual(self.begin(device, self.buffers), 0)
        self.assertEqual(self.begin(device, self.buffers[:8]), 1)
        before = device.accesses
        self.assertEqual(self.call("g", 0, self.buffers[8]), [0])
        self.assertEqual(device.accesses, before)

    def test_order_of_calls(self):
        device = self.attach()
        self.assertEqual(self.call("x"), [1])
        self.assertEqual(self.call("g", 0, self.buffers[0]), [0])
        self.assertEqual(self.next(device), (FAILED, 0))
        self.assertEqual(device.accesses, 0)
        self.assertEqual(self.begin(device), 1)
        before = device.accesses
        # A running capture is neither started nor opened again.
        words = [w for b in self.buffers for w in (0, b)]
        self.assertEqual(self.call("s", *device.stream.words, 3, *words), [0])
        self.assertEqual(self.call("o", POLLS, 0), [0])
        self.assertEqual(device.accesses, before)
        self.assertEqual(self.finish(device), 1)
        before = device.accesses
        self.assertEqual(self.call("x"), [1])
        self.assertEqual(self.next(device), (FAILED, 0))
        self.assertEqual(self.call("g", 0, self.buffers[0]), [0])
        self.assertEqual(device.accesses, before)
        self.works(device)

    def test_starved(self):
        """Without another buffer the last one is written again and stays."""
        for late in (False, True):
            device = self.attach(late=late, buffers=2)
            a, b = self.buffers
            self.assertEqual(self.begin(device), 1)
            device.image()
            self.next(device)
            device.image()
            self.assertEqual(self.next(device), (DONE, a))
            for _ in range(4):
                device.image()
                self.assertEqual(self.next(device), (NOTHING, 0))
            # The end of an image from before does not release the buffer that
            # is being written again.
            device.start()
            device.take()
            self.assertEqual(self.give(device, a), 1)
            self.assertEqual(self.next(device), (NOTHING, 0))
            device.finish()
            device.report()
            self.assertEqual(self.next(device), (NOTHING, 0))
            device.image()
            self.assertEqual(self.next(device), (DONE, b))
            self.assertEqual(self.lost, 0)

    def test_give_while_writing(self):
        """A buffer that is written again is not finished by the end of the image before."""
        for again in (False, True):
            device = self.attach(buffers=2)
            a, b = self.buffers
            self.assertEqual(self.begin(device), 1)
            results = []
            for i in range(2):
                device.start()
                device.take()
                results.append(self.next(device))
                device.finish()
                device.report()
                if again or i == 0:
                    results.append(self.next(device))
            self.assertEqual([r for r in results if r[0]], [(DONE, a)])
            if again:
                device.start()
                device.take()
                self.assertEqual(self.give(device, a), 1)
                device.finish()
                device.start()
                device.take()
                self.assertEqual(self.next(device), (NOTHING, 0))
                device.report()
                self.assertEqual(self.next(device)[1], b)
            else:
                # The end that give took is not missing.
                self.assertEqual(self.give(device, a), 1)
                device.start()
                device.take()
                self.next(device)
                self.assertEqual((self.started, self.ended, self.lost), (3, 2, 0))

    def test_give_between(self):
        """While there are other buffers, give leaves the end of an image to next."""
        device = self.attach(buffers=4)
        self.assertEqual(self.begin(device), 1)
        results = []
        for spare in (None, None, self.buffers[0]):
            if spare:
                self.assertEqual(self.give(device, spare), 1)
            else:
                results.append(self.next(device))
            device.start()
            device.take()
            results.append(self.next(device))
            device.finish()
            device.report()
        self.assertEqual([r for r in results if r[0]], [(DONE, b) for b in self.buffers[:2]])
        self.assertEqual((self.ended, self.lost), (2, 0))

    def test_late_end(self):
        """An end that comes after the next start belongs to the image before."""
        device = self.attach(buffers=4)
        self.assertEqual(self.begin(device), 1)
        device.start()
        device.take()
        self.assertEqual(self.next(device), (NOTHING, 0))
        for buffer, want in zip(self.buffers, (DAMAGED, DAMAGED, DONE)):
            device.finish()
            device.start()
            device.take()
            self.assertEqual(self.next(device), (NOTHING, 0))
            device.report()
            self.assertEqual(self.next(device), (want, buffer))
        self.assertEqual((self.started, self.ended, self.lost), (4, 3, 1))

    def test_give_in_time(self):
        """The last buffer is taken, and then written again, at any point of the call that gives a new one."""
        for moment in range(1, 12):
            device = self.attach()
            a, b, c = self.buffers
            self.assertEqual(self.begin(device), 1)
            device.start()
            device.take()
            self.assertEqual(self.next(device), (NOTHING, 0))
            device.image_ends_and_next_begins()
            self.assertEqual(self.next(device), (DONE, a))
            device.finish()
            moment += device.accesses

            def between():
                if device.accesses == moment:
                    for _ in range(2):
                        device.start()
                        device.take()
                        if device.current == c and len(device.history[c]) == 1:
                            device.report()
                            device.finish()
            device.between = between
            self.assertEqual(self.give(device, a), 1)
            back = []
            for step in (device.report, device.finish, device.start, device.take)*2:
                back.append(self.next(device)[1])
                step()
            # Whatever comes back is no longer in use. The device checks that.
            self.assertEqual(next(buffer for buffer in back if buffer), b)

    def test_late_errors(self):
        """An error that comes with the end of an image is not too late for the result."""
        for status, bit in ((0x1b0, CHECKSUM), (0x1c0, 0x8), (0x224, 0x10000000)):
            seen = []
            for moment in range(1, 30):
                device = self.attach(buffers=4)
                self.assertEqual(self.begin(device), 1)
                device.start()
                device.take()
                self.assertEqual(self.next(device), (NOTHING, 0))
                moment += device.accesses

                def between():
                    if device.accesses == moment:
                        device.latch(status, bit)
                        device.image_ends_and_next_begins()
                device.between = between
                results = [self.next(device) for _ in range(2)]
                seen += [r for r, _ in results if r != NOTHING]
            self.assertEqual({*seen}, {FAILED, DAMAGED} if bit == 0x8 else {DAMAGED})

    def test_start_before_address(self):
        """The start of the first image, seen before its address, is not counted as a later one."""
        device = self.attach(buffers=4)
        self.assertEqual(self.begin(device), 1)
        device.start()
        self.assertEqual(self.next(device), (NOTHING, 0))
        device.take()
        device.finish()
        device.start()
        device.take()
        self.assertEqual(self.next(device), (NOTHING, 0))
        device.report()
        self.assertEqual(self.next(device), (DAMAGED, self.buffers[0]))

    def test_lost_end(self):
        for late in (False, True):
            device = self.attach(late=late, buffers=4)
            self.assertEqual(self.begin(device), 1)
            results = []
            for i in range(12):
                device.start()
                device.take()
                results.append(self.next(device))
                device.finish()
                device.report(lose=i == 3)
                results.append(self.next(device))
                for result, buffer in results[-2:]:
                    if result != NOTHING:
                        self.assertEqual(self.give(device, buffer), 1)
            self.assertEqual((self.started, self.ended, self.lost), (12, 11, 1))
            back = [r for r in results if r[0] != NOTHING]
            # Every buffer comes back in order, and the image without an end is not called good.
            self.assertEqual([b for _, b in back], [self.buffers[i % 4] for i in range(len(back))])
            self.assertGreaterEqual(len(back), 10)
            self.assertEqual(back[3][0], DAMAGED)
            self.assertLessEqual([r for r, _ in back].count(DAMAGED), 2)
            self.assertEqual([r for r, _ in back[5:]], [DONE]*(len(back) - 5))

    def test_many_lost_ends(self):
        """Losses do not add up. Each buffer comes back three images later at most."""
        for late in (False, True):
            rng = random.Random(1)
            device = self.attach(late=late, buffers=5)
            self.assertEqual(self.begin(device), 1)
            lost = set()
            for image in range(1, 80):
                device.start()
                device.take()
                back = [self.next(device)]
                lose = rng.random() < 0.6
                if lose:
                    lost.add(image)
                device.finish()
                device.report(lose)
                back.append(self.next(device))
                for result, buffer in back:
                    if buffer:
                        written = device.memory[buffer]
                        self.assertGreaterEqual(written, image - 3 - late)
                        if written in lost:
                            self.assertEqual(result, DAMAGED)
                        elif not {written - 1, *range(written, written + 2 + late)} & lost:
                            self.assertEqual(result, DONE)
                        self.assertEqual(self.give(device, buffer), 1)
                self.assertGreaterEqual(len(device.held), 2)

    def test_no_end_at_all(self):
        """Buffers still come back, after two more images and never as good."""
        device = self.attach(buffers=4)
        self.assertEqual(self.begin(device), 1)
        results = []
        for _ in range(5):
            device.image(lose=True)
            results.append(self.next(device))
        self.assertEqual(results, [(NOTHING, 0)]*3 + [(DAMAGED, b) for b in self.buffers[:2]])
        self.assertEqual((self.started, self.ended, self.lost), (5, 0, 4))

    def test_sequences(self):
        """Each letter is a start, a taken address, the finish of the lines, a report of the end, damage, a look at the
        news or a buffer given back. The device refuses a buffer that comes back early."""
        for count, steps, wanted in (
                # The end of the first image is reported after the second has begun, so it counts as lost at first.
                (3, "STFSTNRNFSTN", "-X-"),
                # The next address is taken before the end is reported, or before the next image shows its start.
                (4, "STNFTNRNSNFTNRN", "--D--D"),
                # A start that was seen late does not release the buffer of its own image.
                (3, "TSFTNSN", "--"),
                (4, "STNFTSFTNSNNRN", "----X"),
                # Nor does one that was seen before an older buffer came back.
                (3, "TSFTNRSFTNSN", "-X-"),
                # The last buffer is written again before or while a new one is queued. Its first end is not its last.
                (2, "TSNFRTSFTNGNRSFTN", "-D--"),
                (2, "TSNFRTSFNTSRFNGTN", "-D--"),
                (2, "TNSFRTSFNTGRSFTN", "-D-"),
                # A lost end does not clear the damage of an image that has one.
                (2, "STCNFRSNTFSN", "--X")):
            device = self.attach(buffers=count)
            self.assertEqual(self.begin(device), 1)
            actions = {"S": device.start, "T": device.take, "F": device.finish, "R": device.report,
                       "C": lambda: device.latch(0x1b0, CHECKSUM)}
            results, back = "", []
            for step in steps:
                if step == "N":
                    result, buffer = self.next(device)
                    results += "-DX"[result]
                    back += [buffer] if buffer else []
                elif step == "G":
                    self.assertEqual(self.give(device, back.pop(0)), 1)
                else:
                    actions[step]()
            self.assertEqual(results, wanted, steps)

    def test_start_is_no_pass(self):
        """A start that was seen late does not stand for another image."""
        device = self.attach(buffers=4)
        self.assertEqual(self.begin(device), 1)
        device.image(lose=True)
        self.next(device)
        device.take()
        self.assertEqual(self.next(device), (NOTHING, 0))
        device.start()
        self.assertEqual(self.next(device), (NOTHING, 0))

    def test_passed_over(self):
        """An address that the hardware never used does not count as an image."""
        for lost in (ADDRESS, UPDATE, NEXT):
            device = self.attach(buffers=4)
            self.assertEqual(self.begin(device), 1)
            device.image()
            self.next(device)
            original = device.write

            def write(offset, value):
                if offset == lost:
                    device.lost_writes.append(offset)
                    device.write = original
                else:
                    original(offset, value)
            device.write = write
            device.image()
            result = self.next(device)
            if lost == NEXT:
                self.assertEqual(result, (FAILED, 0))
                continue
            self.assertEqual(result, (DONE, self.buffers[0]))
            seen = []
            for _ in range(4):
                self.assertEqual(self.give(device, result[1]), 1)
                device.image()
                result = self.next(device)
                seen.append(result[0])
            self.assertEqual(seen, [DONE, DONE, DAMAGED, DONE])

    def test_stale_address(self):
        """A restart does not take the address of the last capture for news."""
        for count in range(1, 6):
            device = self.attach(buffers=3)
            self.assertEqual(self.begin(device), 1)
            for _ in range(count):
                device.image()
                result, buffer = self.next(device)
                if result == DONE:
                    self.give(device, buffer)
            self.assertEqual(self.finish(device), 1)
            for _ in range(2):
                order = self.buffers[:]
                if device.shown == order[0] >> 8:
                    order[:2] = order[1::-1]
                self.assertEqual(self.begin(device), 1)
                self.assertEqual(self.next(device), (NOTHING, 0))
                device.start()
                self.assertEqual(self.next(device), (NOTHING, 0))
                device.take()
                self.assertEqual(self.next(device), (NOTHING, 0))
                device.finish()
                device.report()
                self.assertEqual(self.next(device), (NOTHING, 0))
                for i in range(4):
                    device.image()
                    result = self.next(device)
                    self.assertEqual(result, (DONE, order[i % 3]))
                    self.give(device, result[1])
                self.assertEqual(self.finish(device), 1)

    def test_unknown_address(self):
        """An address that nobody gave ends the capture."""
        device = self.attach()
        self.assertEqual(self.begin(device), 1)
        device.image()
        self.next(device)
        device.shown = 0x1234
        self.assertEqual(self.next(device), (FAILED, 0))
        self.assertEqual((self.address, any(self.errors)), (0x1234, False))
        # It went back to a buffer that it had left.
        device = self.attach()
        self.assertEqual(self.begin(device), 1)
        device.image()
        self.next(device)
        device.take()
        self.next(device)
        device.shown = self.buffers[0] >> 8
        self.assertEqual(self.next(device), (FAILED, 0))

    def test_errors(self):
        groups = [(TOP, 0x2, 0), (0x190, 0x220, 0), (0x1b0, 0x25fff000, 0xa000000), (0x1c0, 0x18e8, 0),
                  (0x9838, 0xd0000000, 0), (0x224, 0x2c1c6081, 0x12000000)]
        for index, (status, fatal, damage) in enumerate(groups):
            for bit in range(32):
                if not (fatal | damage) >> bit & 1:
                    continue
                device = self.attach(buffers=5)
                self.assertEqual(self.begin(device), 1)
                device.start()
                device.take()
                self.next(device)
                device.finish()
                device.report()
                self.assertEqual(self.next(device), (NOTHING, 0))
                device.start()
                device.take()
                device.latch(status, 1 << bit)
                result = self.next(device)
                errors = [0]*9
                errors[index] = 1 << bit
                self.assertEqual(self.errors, errors)
                if fatal >> bit & 1:
                    self.assertEqual(result, (FAILED, 0))
                    before = device.accesses
                    self.assertEqual(self.next(device), (FAILED, 0))
                    self.assertEqual(self.call("g", 0, self.buffers[3] + 0x10000), [0])
                    self.assertEqual(self.errors, errors)
                    self.assertEqual(device.accesses, before)
                else:
                    self.assertEqual(result, (DAMAGED, self.buffers[0]))
                    device.finish()
                    device.report()
                    self.assertEqual(self.next(device), (NOTHING, 0))
                    for want in (DAMAGED, DAMAGED, DONE):
                        device.image()
                        self.assertEqual(self.next(device)[0], want)
                    self.assertEqual(self.errors, errors)
                self.assertEqual(self.finish(device), 1)
            self.works(device)

    def test_damage_to_the_first(self):
        device = self.attach()
        self.assertEqual(self.begin(device), 1)
        device.start()
        device.latch(0x1b0, CHECKSUM)
        self.assertEqual(self.next(device), (NOTHING, 0))
        device.take()
        device.finish()
        device.report()
        self.assertEqual(self.next(device), (NOTHING, 0))
        device.image()
        self.assertEqual(self.next(device), (DAMAGED, self.buffers[0]))

    def test_damage_between(self):
        """An error between the start of an image and its address spoils both buffers."""
        device = self.attach(buffers=4)
        self.assertEqual(self.begin(device), 1)
        device.image()
        self.assertEqual(self.next(device), (NOTHING, 0))
        device.start()
        device.latch(0x1b0, CHECKSUM)
        results = [self.next(device)]
        device.take()
        for _ in range(3):
            device.finish()
            device.report()
            results.append(self.next(device))
            device.start()
            device.take()
            results.append(self.next(device))
        self.assertEqual([r for r in results if r[0]],
                         [*zip((DAMAGED, DAMAGED, DONE), self.buffers)])

    def test_offenders(self):
        for index, register in enumerate(OFFENDERS):
            device = self.attach()
            # Bits that were set before the capture say nothing about it.
            device.offenders[register] = 0x2
            self.assertEqual(self.begin(device), 1)
            device.image()
            self.assertEqual(self.next(device), (NOTHING, 0))
            device.offenders[register] = 0x3
            self.assertEqual(self.next(device), (FAILED, 0))
            self.assertEqual(self.errors, [0]*(6 + index) + [1] + [0]*(2 - index))
            self.assertEqual(self.finish(device), 1)
            self.works(device)

    def test_sticky_events(self):
        """An event that cannot be cleared would count again and again."""
        for status, bits in ((ENDS, 1 << 16), (0x224, 1 << 4)):
            device = self.attach()
            device.status[status] = bits
            device.sticky = status
            self.assertEqual(self.begin(device), 0)
            self.assertEqual(self.next(device), (FAILED, 0))
            self.assertEqual(self.finish(device), 1)
            device.sticky = None
            self.assertEqual(self.begin(device), 1)
            device.sticky = status
            device.image()
            self.assertEqual(self.next(device), (FAILED, 0))
            device.sticky = None
            self.assertEqual(self.finish(device), 1)
            self.works(device)
        # Left over from before, but they go away.
        device = self.attach()
        device.status.update({ENDS: 1 << 16, 0x224: 1 << 4 | 1 << 19, TOP: 3, 0x9838: 1 << 30})
        self.works(device)

    def test_give_clears(self):
        device = self.attach(buffers=2)
        self.assertEqual(self.begin(device), 1)
        for _ in range(2):
            device.image()
            self.next(device)
        device.image()
        device.sticky = ENDS
        self.assertEqual(self.give(device, self.buffers[0]), 0)
        device.sticky = None
        self.assertEqual(self.next(device), (FAILED, 0))
        self.assertEqual(self.finish(device), 1)
        self.works(device)

    def test_reset(self):
        for delay in (0, 1, POLLS):
            device = self.attach()
            device.reset_delay = delay
            self.works(device)
        for delay in (POLLS + 1, None):
            device = self.attach()
            device.reset_delay = delay
            self.assertEqual(self.begin(device), 0)
            self.assertEqual(self.finish(device), 0)
            self.assertNotEqual(device.held, set())
            self.assertEqual(self.begin(device), 0)
            device.resetting, device.reset_delay = None, 1
            self.assertEqual(self.finish(device), 1)
            self.assertEqual(self.begin(device), 1)
            device.image()
            # The buffers stay with the hardware until it confirms the stop.
            device.reset_delay = None
            self.assertEqual(self.finish(device), 0)
            self.assertEqual(self.next(device), (FAILED, 0))
            self.assertEqual(self.call("g", 0, 0x1000), [0])
            self.assertEqual(self.begin(device), 0)
            device.held = {*self.buffers}
            device.resetting, device.reset_delay = None, 1
            self.assertEqual(self.finish(device), 1)
            self.works(device)
        # An old report does not stand for a new reset.
        device = self.attach()
        device.status[TOP] = 1
        device.sticky = TOP
        self.assertEqual(self.begin(device), 0)

    def test_kept_settings(self):
        """A reset may leave the path enabled. It must not run before the next start is ready."""
        device = self.attach(keeps=True)
        # Left behind by the firmware.
        device.r.update({RUN: 1, PATH: 1 << 31, PACKING: 0x55, CHECKS: 0x55})
        self.works(device)
        self.assertEqual(self.begin(device), 1)
        device.image()
        device.fault = device.accesses + 1
        self.assertEqual(self.finish(device), 1)
        self.assertEqual(device.lost_writes, [RUN])
        device.lost_writes.clear()
        self.works(device)

    def test_lost_run(self):
        """A path that was not switched on is no success."""
        device = self.attach()
        self.assertEqual(self.begin(device), 1)
        last = len(device.log) - device.log[::-1].index((RUN, True))
        device = self.attach()
        device.fault = last
        self.assertEqual(self.begin(device), 0)
        self.assertEqual(device.lost_writes, [RUN])
        self.assertEqual(self.finish(device), 1)
        device.lost_writes.clear()
        self.works(device)

    def scenario(self, device):
        """Results of a short capture."""
        results = [self.begin(device)]
        if results[0]:
            for i in range(3):
                device.image()
                result, buffer = self.next(device)
                results.append(result)
                if i == 1 and buffer:
                    results.append(self.give(device, buffer))
        results.append(self.finish(device))
        return results

    def test_failed_accesses(self):
        """Every access fails once and then works again or stays dead."""
        device = self.attach()
        good = self.scenario(device)
        self.assertEqual(good, [1, NOTHING, DONE, 1, DONE, 1])
        for stays, keeps in itertools.product((False, True), repeat=2):
            for fault in range(1, device.accesses + 1):
                with self.subTest(stays=stays, keeps=keeps, access=device.log[fault - 1]):
                    other = self.attach(keeps=keeps)
                    other.fault, other.stays = fault, stays
                    results = self.scenario(other)
                    if stays:
                        # Nothing succeeds after it, and the buffers are not free.
                        same = next(i for i, pair in enumerate(zip(results, good)) if pair[0] != pair[1])
                        self.assertEqual(results[-1], 0)
                        self.assertLessEqual({*results[same + 1:-1]}, {FAILED})
                        self.assertIn(results[same], (0, FAILED))
                        other.dead = False
                    other.fault = None
                    if not results[-1]:
                        self.assertEqual(self.finish(other), 1)
                    other.lost_writes.clear()
                    self.works(other)

    def test_dead_reads(self):
        """All ones are neither an event, nor an error bit, nor a state to start from."""
        def last_poll(images, fault=None):
            device = self.attach()
            self.assertEqual(self.begin(device), 1)
            for i in range(images):
                device.image()
                before, device.fault = device.accesses, fault if i == images - 1 else None
                result = self.next(device)
            return device, before, result

        for images, normal, count in ((1, (NOTHING, 0), 12), (2, (DONE, 0x80000000), 17)):
            device, before, result = last_poll(images)
            self.assertEqual(result, normal)
            log = device.log[:]
            # A check after a write is repeated and may fail once.
            reads = [i for i in range(before, len(log))
                     if not log[i][1] and (i == before or not log[i - 1][1] or log[i][0] == IN_USE)]
            self.assertEqual(len(reads), count)
            ends = log.index((ENDS, False), before)
            for read in reads:
                self.assertEqual(last_poll(images, read + 1)[2], (FAILED, 0), log[read])
                self.assertEqual((self.ended, self.errors), (images - (read <= ends), [0]*9), log[read])
        for register in (IN_USE, *OFFENDERS):
            other = self.attach()
            other.fault = log.index((register, False)) + 1
            self.assertEqual(self.begin(other), 0)
            self.assertEqual(self.finish(other), 1)

    def test_restart(self):
        """Counts and errors belong to one capture."""
        device = self.attach(buffers=4)
        self.assertEqual(self.begin(device), 1)
        for status, bits in ((0x1b0, CHECKSUM), (TOP, 2)):
            device.image()
            device.latch(status, bits)
            self.next(device)
        self.assertEqual((self.started, self.errors[0], self.errors[2]), (2, 2, CHECKSUM))
        self.assertEqual(self.finish(device), 1)
        self.assertEqual(self.begin(device), 1)
        self.assertEqual(self.next(device), (NOTHING, 0))
        self.assertEqual((self.started, self.ended, self.lost, self.errors), (0, 0, 0, [0]*9))

    def test_stuck_bits(self):
        registers = [MODE, LINK, CHECKS, PATH, PACKING, RUN, WRITER, NEXT, INCREMENT, *list(FRAME)[:-1], *MASKS]
        for register in registers:
            for bit in (0, 13, 26):
                device = self.attach()
                device.stuck = register, 1 << bit
                self.assertEqual(self.begin(device), 0, (hex(register), bit))
                self.assertEqual(self.finish(device), register not in (0x184, MODE, RUN, PATH, WRITER))
                device.stuck = None
                self.assertEqual(self.finish(device), 1)
                self.works(device)

    def test_time(self):
        """Images arrive on their own while the kit works and the owner polls twice per image."""
        for seed in range(12):
            rng = random.Random(seed)
            device = self.attach(late=seed % 2, buffers=rng.choice((2, 3, 4, 8)))
            clock, self.now, lost = [], 0, []

            def begin_image():
                lose = rng.random() < 0.05
                if lose:
                    lost.append(device.images + 1)
                finish = 75 + 5*rng.random()
                clock.extend([(self.now, device.start), (self.now + 3*rng.random(), device.take),
                              (self.now + finish, device.finish),
                              (self.now + finish + 4*rng.random(), lambda: device.report(lose)),
                              (self.now + 100, begin_image)])
                clock.sort(key=lambda event: event[0])

            def advance(time):
                while clock and clock[0][0] <= time:
                    self.now, event = clock.pop(0)
                    event()
                self.now = time
            self.assertEqual(self.begin(device), 1)
            clock.append((20, begin_image))
            device.between = lambda: advance(self.now + 0.2*rng.random())
            mine, back, last = [], 0, 0
            for _ in range(150):
                advance(self.now + rng.uniform(5, 40))
                result, buffer = self.next(device)
                self.assertNotEqual(result, FAILED)
                if buffer:
                    back += 1
                    mine.append(buffer)
                    self.assertGreater(device.memory[buffer], last)
                    last = device.memory[buffer]
                    if last in lost:
                        self.assertEqual(result, DAMAGED)
                    # A lost end also casts doubt on the neighbours, even if a
                    # later image has replaced them.
                    elif not any(-2 - device.late < image - l < 2 for image in device.history[buffer] for l in lost):
                        self.assertEqual(result, DONE)
                if mine and rng.random() < 0.7:
                    self.assertEqual(self.give(device, mine.pop(rng.randrange(len(mine)))), 1)
            # The last loss may not have shown yet.
            self.assertIn(len(lost) - self.lost, (0, 1, 2))
            self.assertGreater(back, 10)
            device.between = None
            self.assertEqual(self.finish(device), 1)

    def test_any_time(self):
        """Whatever happens between two accesses, no buffer comes back early."""
        for seed in range(25):
            rng = random.Random(seed)
            device = self.attach(late=seed % 2, buffers=rng.choice((2, 3, 5)))
            self.assertEqual(self.begin(device), 1)
            pace, phase, bad = rng.choice((0.02, 0.1, 0.5)), 0, set()
            # The address may change before the start of its image shows.
            events = device.start, device.take, device.finish
            if seed % 4 > 1:
                events = device.take, device.start, device.finish

            def step():
                nonlocal phase
                if rng.random() < pace:
                    events[phase % 3]()
                    phase += 1
                    if phase % 3 == 0 and rng.random() < 0.2:
                        device.latch(0x1b0, CHECKSUM)
                        bad.add(device.images)
                # The end may come late or never.
                elif rng.random() < pace/2:
                    device.report(lose=rng.random() < 0.3)
            device.between = step
            for _ in range(40):
                result, buffer = self.next(device, orderly=False)
                if result == FAILED:
                    break
                if buffer and abs(device.memory.get(buffer, 0)) in bad:
                    self.assertEqual(result, DAMAGED)
                if buffer and rng.random() < 0.8:
                    device.held.add(buffer)
                    if not self.call("g", 0, buffer)[0]:
                        break
            device.between = None
            self.assertEqual(self.finish(device), 1)
            self.works(device)

    def generate(self, device, frames=0, clocks=300, lines=100, **changes):
        device.frames = frames
        return self.call("G", *Stream(**changes).words, frames, clocks, lines)[0]

    def test_generator(self):
        for changes in ({}, {"type": 0x2a, "width": 1280, "height": 720}, {"type": 0x2c, "lanes": 1, "channel": 15},
                        {"cphy": 1, "lanes": 3, "channel": 31}, {"cphy": 1, "lanes": 2, "width": 65528, "height": 2}):
            for frames in (0, 5, 0xffff):
                device = self.attach(Stream(**changes))
                self.assertEqual(self.begin(device), 1)
                self.assertEqual(self.generate(device, frames, **changes), 1)
                self.assertTrue(device.tpg)
                for i in range(3):
                    device.image()
                    self.assertEqual(self.next(device)[0], DONE if i else NOTHING)
                self.assertEqual(self.call("X"), [1])
                self.assertEqual((device.tpg, device.t[CONTROL], device.t[T_MASK]), (False, 0, 0))
                # Stopping again only looks.
                before = len(device.log)
                self.assertEqual(self.call("X"), [1])
                self.assertEqual(device.log[before:], [(CONTROL, False)])
                self.assertEqual(self.finish(device), 1)

    def test_generator_arguments(self):
        device = self.attach()
        for bad in (dict(source=2), dict(type=0x29), dict(type=0x2d), dict(clocks=9), dict(lines=0), dict(width=0),
                    dict(stride=81), dict(lanes=0)):
            self.assertEqual(self.generate(device, **bad), 0, bad)
        self.assertEqual(device.accesses, 0)
        original = device.write_tpg
        device.write_tpg = lambda *write: None if write == (COMMAND, 0x10) else original(*write)
        self.assertEqual(self.generate(device, clocks=10, lines=1), 1)
        self.assertEqual((device.t[TPG + 0x70], device.t[TPG + 0x74]), (10, 1))

    def test_generator_end(self):
        for delay in (0, 1, POLLS):
            device = self.attach()
            self.assertEqual(self.generate(device), 1)
            device.end_delay = delay
            self.assertEqual(self.call("X"), [1])
            self.assertEqual(self.generate(device), 1)
            # A counted run has ended before the stop.
            device.t[T_STATUS] |= 1
            device.end_delay = None
            self.assertEqual(self.call("X"), [1])
        for delay in (POLLS + 1, None):
            device = self.attach()
            self.assertEqual(self.generate(device), 1)
            device.end_delay = delay
            self.assertEqual(self.call("X"), [0])
            # The reset stopped it without a report.
            self.assertIs(device.tpg, False)
            self.assertEqual(self.call("X"), [1])
            self.assertEqual(self.generate(device), 1)
            self.assertTrue(device.tpg)

    def test_generator_failures(self):
        device = self.attach()
        self.assertEqual((self.generate(device), self.call("X")), (1, [1]))
        for stays in (False, True):
            for fault in range(1, device.accesses + 1):
                with self.subTest(stays=stays, access=device.log[fault - 1]):
                    other = self.attach()
                    other.fault, other.stays = fault, stays
                    results = self.generate(other), self.call("X")[0]
                    if stays:
                        self.assertEqual(results[1], 0)
                    if results[1]:
                        self.assertFalse(other.tpg)
                    other.fault, other.dead = None, False
                    other.lost_writes.clear()
                    if not results[1]:
                        self.assertIn([1], (self.call("X"), self.call("X")))
                        self.assertFalse(other.tpg)
                    self.assertEqual((self.generate(other), self.call("X")), (1, [1]))
        for register in (CONTROL, T_MASK, *T_SETTINGS):
            for bit in (0, 9, 31):
                other = self.attach()
                other.stuck = register, 1 << bit
                self.assertEqual(self.generate(other), 0)
                self.assertFalse(other.tpg)
                other.stuck = None
                self.assertEqual((self.generate(other), self.call("X")), (1, [1]))
        # An end that cannot be cleared would stand for the next one.
        other = self.attach()
        other.t[T_STATUS] = 1
        original = other.write_tpg
        other.write_tpg = lambda *write: None if write == (T_CLEAR, 1) else original(*write)
        self.assertEqual(self.generate(other), 0)

    def test_identify(self):
        device = self.attach()
        self.assertEqual(self.call("i"), [1, 0xa0080000, 0xa0089800, 1, 0x10000005])
        for fault in (1, 2, 3):
            device.fault = device.accesses + fault
            result = self.call("i")
            self.assertEqual((result[0], result[3]), (fault == 3, fault != 3))
        original = device.read
        for silent in (0, 0x9800, TPG):
            device.read = lambda offset: 0 if offset == silent else original(offset)
            result = self.call("i")
            self.assertEqual((result[0], result[3]), (silent == TPG, silent != TPG))
        device.read = original

    def test_kernel_objects(self):
        """The kit builds for the kernel and depends on nothing, not even on memset."""
        with tempfile.TemporaryDirectory() as folder:
            defined, undefined = set(), set()
            for source in sorted((ROOT / "kits/ArtCamera").glob("*.c")):
                target = Path(folder) / f"{source.stem}.o"
                subprocess.run(["clang", "-target", "arm64e-apple-ios27.0", "-std=c11", "-Oz", "-mkernel",
                                "-ffreestanding", "-mgeneral-regs-only", "-fno-common", "-Wall", "-Wextra", "-Werror",
                                "-c", source, "-o", target], check=True)
                listing = subprocess.run(["llvm-nm", "-g", target], capture_output=True, text=True, check=True).stdout
                for line in listing.splitlines():
                    kind, name = line.split()[-2:]
                    (undefined if kind == "U" else defined).add(name)
            self.assertGreater(len(defined), 10)
            self.assertEqual(undefined - defined, set())
            # The headers also serve C++ code, each on its own.
            for header in sorted((ROOT / "kits/ArtCamera").glob("*.h")):
                subprocess.run(["clang++", "-std=c++17", "-Wall", "-Wextra", "-Werror", "-fsyntax-only", "-x", "c++",
                                "-"], input=f'#include "{header}"\n', text=True, check=True)


if __name__ == "__main__":
    unittest.main()
