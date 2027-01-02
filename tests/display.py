# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""A simulated display processor with its firmware, its screens and the memory that they read.

It is written from the layouts of the protocol and not from the kit. Anything that the real firmware could
not understand is a Violation."""
import struct

from bridge import ONES, Bridge, Violation
from remote import ANY, HANDOVER, MODEM, READY, Device, Peer
from test_image import mdt, parts
from test_scm import AVAILABLE, INIT as INIT_IMAGE, SETUP, SHUTDOWN, SUPPORTED, Secure

RINGS, COMMANDS, REGISTERS, OWNER = 0x6000000, 0x7000000, 0x8000000, 0x5000000
BASE, BYTES = 0x84000000, 0x12a000
PAGE = 0x1000
DCP, POWER, QUEUE, BITS = 13, 5, 6, 2
DCP_HOST, CODE, DTB = 22, 63, 64
# Metadata and memory of each part of the firmware
PLACES = {DTB: (0x8_81230000, 0xa1380000), CODE: (0x8_81240000, 0xa1400000)}
NOT_SENT, REFUSED, UNKNOWN, DONE = range(4)                                # results
ABSENT, KNOWN, OFF, ON, LOST = range(5)                                    # screens
CLOSED, OPEN, AWAKE, RESTING, GONE = range(5)                              # link
BGRX, BGRX10 = 0x02000005, 0x02000012
INIT, VOTE = 0x01000001, 0x01000009
SET, SHOW, REGISTER, DEREGISTER, ENABLE, AFTER_ENABLE, DISABLE, AFTER_DISABLE, SET_MODE = (
    0x02000000 | i for i in (1, 3, 4, 5, 6, 7, 8, 9, 10))
SUPPLY, SUPPLY_REGISTER = 0x0200000c, 0x0200000d
PANEL, MODE, GENERIC = 0x03000001, 0x03000002, 0x03000003
STARTED, FINISHED, DEAD = 0x04000002, 0x04000003, 0x04000008
ANSWERED = {INIT, ENABLE, AFTER_ENABLE, DISABLE, AFTER_DISABLE, SET_MODE}
QUEUES = ((1, 32, 32), (2, 32, 32), (0, 64, 64), (3, 16, 16))               # priority, entries of both directions


def on_off(kind):
    """Commands in the form of a device tree, one of each kind, with waits."""
    return {"on": bytes([0x39, 1, 0, 0, 0, 0, 6, 0xf0, 0x55, 0xaa, 0x52, 8, kind, 0x05, 1, 0, 0, 120, 0, 1, 0x11,
                         0x05, 1, 0, 0, 20, 0, 1, 0x29]),
            "off": bytes([0x05, 1, 0, 0, 20, 0, 1, 0x28, 0x15, 1, 0, 0, 0, 0, 2, 0x51, 7, 0x05, 1, 0, 0, 120, 0, 1, 0x10]),
            "rate": bytes([0x39, 0, 1, 0, 0, 0, 4, 0x2f, kind, 2, 3])}


def panel(**changes):
    """The main screen of Madrid with commands that are not those of the vendor."""
    value = dict(width=1208, height=2624, across=(64, 32, 64), down=(64, 32, 64), lane_hz=1198000000, transfer_us=7300,
                 controller=0, lanes=4, refresh_pin=0, mixers=2, encoders=2, dsc_version=0x11, slices=2, slice_width=604,
                 slice_height=16, jitter=(5, 1), send=(2625, 50), brightness=(7, 0x3fff), peak=0x401640,
                 timings=bytes.fromhex("00270a0a1b190a0b0a020400200f"), quantization=[0x1000 + i for i in range(12)],
                 modes=[(hz, [(1, 0, on_off(hz)["on"]), (6, 0, on_off(hz)["off"]), (0x21, 1, on_off(hz)["rate"])])
                        for hz in (120, 90, 60, 30, 24)])
    value.update(changes)
    return value


def rear(**changes):
    value = dict(width=596, height=976, across=(64, 32, 32), down=(32, 32, 32), lane_hz=640000000, controller=1, lanes=2,
                 refresh_pin=1, mixers=1, encoders=1, dsc_version=0x12, slices=1, slice_width=596, send=(0, 0),
                 timings=bytes.fromhex("001606051413060606020400140b"), quantization=None)
    value.update(changes)
    return panel(**value)


def numbers(p):
    """What the harness reads."""
    yield from (p["width"], p["height"], *p["across"], *p["down"], p["lane_hz"], p["transfer_us"])
    yield from (p[name] for name in ("controller", "lanes", "refresh_pin", "mixers", "encoders", "dsc_version", "slices",
                                     "slice_width", "slice_height"))
    yield from (*p["jitter"], *p["send"], *p["brightness"], p["peak"], *p["timings"])
    yield from (1, *p["quantization"]) if p["quantization"] else (0,)
    yield len(p["modes"])
    for hz, sequences in p["modes"]:
        yield from (hz, len(sequences))
        for when, fast, data in sequences:
            yield from (when, fast, len(data), *data)


def packets_of(data):
    """What the panel gets, as type, channel, data and the wait."""
    while data:
        size = data[5] << 8 | data[6]
        yield data[0], data[2], data[7:7 + size], data[4]
        data = data[7 + size:]


class Ring:
    """The far end of a split ring of virtio. All offsets are from the start of the memory."""

    def __init__(self, memory, at, size):
        self.memory, self.at, self.size = memory, at, size
        self.offered = at + 16*size
        self.used = -(-(self.offered + 2*(3 + size)) // 1024)*1024
        self.seen = self.done = 0
        self.have = []
        if memory.half(self.offered) != 1 or memory.half(self.used):
            raise Violation("flags of a ring")

    @staticmethod
    def size_of(size):
        return -(-(16*size + 2*(3 + size)) // 1024)*1024 + 6 + 8*size

    def look(self):
        """Take what was offered. Returns index, offset of the buffer and its length."""
        new = []
        count = (self.memory.half(self.offered + 2) - self.seen) & 0xffff
        if count > self.size - len(self.have):
            raise Violation("more entries than there are")
        for _ in range(count):
            index = self.memory.half(self.offered + 4 + 2*(self.seen % self.size))
            if index >= self.size or index in self.have:
                raise Violation("entry that is lent already")
            address, length, flags, after = struct.unpack_from("<QIHH", self.memory.data, self.at + 16*index)
            if not BASE <= address <= BASE + BYTES - PAGE or address % PAGE or after:
                raise Violation(f"entry {address:#x}")
            self.seen = (self.seen + 1) & 0xffff
            self.have.append(index)
            new.append((index, address - BASE, length, flags))
        return new

    def give(self, index, length):
        at = self.used + 4 + 8*(self.done % self.size)
        struct.pack_into("<II", self.memory.data, at, index, length)
        self.done = (self.done + 1) & 0xffff
        self.memory.put_half(self.used + 2, self.done)
        self.have.remove(index)


class Rings:
    """Memory of the link. The side that has a buffer is the only one that may touch it."""

    def __init__(self):
        self.data = bytearray(b"\xee"*BYTES)
        self.lent = set()

    def half(self, at):
        return struct.unpack_from("<H", self.data, at)[0]

    def put_half(self, at, value):
        struct.pack_into("<H", self.data, at, value)

    def read(self, offset):
        if offset & ~(PAGE - 1) in self.lent:
            raise Violation(f"read of {offset:#x}, which the firmware has")
        return struct.unpack_from("<I", self.data, offset)[0]

    def write(self, offset, value):
        if offset & ~(PAGE - 1) in self.lent:
            raise Violation(f"write to {offset:#x}, which the firmware has")
        struct.pack_into("<I", self.data, offset, value)


class Commands:
    """Memory for the commands of one panel, at one address for each reader."""

    def __init__(self, index, size=0x3000):
        self.data = bytearray(b"\xee"*size)
        self.size, self.display, self.dcp = size, 0xc0000000 + index*0x100000, 0x86000000 + index*0x100000

    def read(self, offset):
        raise Violation("the kit has no reason to read here")

    def write(self, offset, value):
        if offset + 4 > self.size:
            raise Violation(f"command at {offset:#x}")
        struct.pack_into("<I", self.data, offset, value)


class Screen:
    """One panel and the hardware that feeds it."""

    def __init__(self, number):
        self.id = number
        self.panel = {}
        self.modes = {}
        self.supplies = 0
        self.state = "off"
        self.mode = None
        self.events = set()
        self.layers = {}         # number: properties
        self.waiting = []        # frames that were committed
        self.scan = None         # frame, lines that were sent, ticks until the next part
        self.glass = None        # what the panel shows
        self.shown = []
        self.needs = {}
        self.slow = 1            # ticks for each half of a frame
        self.stuck = False
        self.refresh = False     # repeats the picture by itself


class Firmware:
    """The display processor after the boot loader has started it."""

    def __init__(self, phone, ids=(4, 9), left=((4, 1 << 3),)):
        self.phone = phone
        self.ids, self.left = ids, left
        self.reset()
        self.silent = set()      # commands without an answer
        self.refused = set()     # commands that end with an error
        self.delay = 1           # ticks until an answer
        self.crash_at = None     # command
        self.change = lambda command, data: data  # a last change of an answer
        self.dead = False
        self.channel = {"answer": 2, "event": 0, "vote": 1}
        self.capabilities = None
        self.power_delay = 1     # None for no answer

    def reset(self):
        self.clock = self.ready = self.dead = False
        self.todo = []
        self.registers = {0: 0, 4: 0, 8: 0, 0xc: 0x5a00, 0x10: 0x77, 0x14: 0x77}
        self.out = self.into = None
        self.screens = {number: Screen(number) for number in self.ids}
        for number, mask in self.left:
            self.screens[number].layers = {i: None for i in range(32) if mask >> i & 1}
            self.screens[number].refresh = bool(mask)
        self.seen = set()
        self.names = {}          # screen: packet that asked for supplies
        self.number = 0x7000
        self.log = []

    def later(self, ticks, action):
        self.todo.append([self.phone.time + ticks, action])

    def tick(self):
        if self.dead:
            return
        for job in [job for job in self.todo if job[0] <= self.phone.time]:
            self.todo.remove(job)
            job[1]()
        for screen in self.screens.values():
            self.advance(screen)

    def crash(self):
        self.dead = True

    # Signals and registers

    def power(self):
        if self.dead:
            return
        if self.registers[8] & 2:
            self.registers[8] &= ~2
            self.clock = False
        elif self.power_delay is not None:
            self.later(self.power_delay, self.wake)

    def wake(self):
        self.clock = True
        self.phone.arrive(POWER)

    def queue(self):
        if self.dead:
            return
        if not self.clock:
            raise Violation("message without a clock")
        if not self.ready:
            self.connect()
            if "connect" not in self.silent:
                self.later(self.delay, lambda: self.phone.arrive(QUEUE))
            return
        for ring in self.out:
            for index, at, length, flags in ring.look():
                if flags or ring is not self.out[2] or length > PAGE:
                    raise Violation("message in a wrong queue")
                self.phone.rings.lent.add(at)
                data = bytes(self.phone.rings.data[at:at + length])
                self.later(self.delay, lambda ring=ring, index=index, at=at, data=data: self.take(ring, index, at, data))
        self.refill()

    def refill(self):
        for ring, buffers in zip(self.into, self.buffers):
            for index, at, length, flags in ring.look():
                if flags != 2 or length != PAGE:
                    raise Violation("buffer to receive")
                self.phone.rings.lent.add(at)
                buffers.append((index, at))

    def connect(self):
        r, memory = self.registers, self.phone.rings
        if (r[0xc], r[0x10], r[0x14]) != (0x5a00 | 1 << 24 | 1, 0, BASE):
            raise Violation(f"registers {r}")
        words = struct.unpack_from("<11I", memory.data)
        if words != (1, 20, 20, 24, 1, 1, 1, 1, 0, words[9], 12 + 64*4):
            raise Violation(f"resource table {words}")
        at = words[9] - BASE
        if struct.unpack_from("<3I", memory.data, at) != (0, 0, 4):
            raise Violation("device of the queues")
        self.out, self.into, self.buffers, places = [], [], [], []
        for i, (priority, sends, receives) in enumerate(QUEUES):
            number, rank, kind, count, low, high, align, size, *rest = struct.unpack_from("<16I", memory.data, at + 12 + 64*i)
            if (number, rank, kind, count, high, align, size) != (
                    i, priority, 3, sends + receives, 0, PAGE, Ring.size_of(sends + receives)) or any(rest):
                raise Violation(f"queue {i}")
            self.out.append(Ring(memory, low - BASE, sends))
            self.into.append(Ring(memory, low - BASE + Ring.size_of(sends), receives))
            self.buffers.append([])
            places.append((low - BASE, low - BASE + Ring.size_of(sends) + Ring.size_of(receives)))
        self.ready = True
        self.refill()
        used = sorted([(0, 44), (at, at + 268), *places, *((b, b + PAGE) for some in self.buffers for _, b in some)])
        if any(end > start for (_, end), (start, _) in zip(used, used[1:])) or len(used) != 6 + 144:
            raise Violation("two things in one place")

    # Messages

    def send(self, data, queue):
        """Put a message into a ring and tell the other side."""
        self.refill()
        if not self.buffers[queue]:
            raise Violation("no buffer to receive came back")
        index, at = self.buffers[queue].pop(0)
        memory = self.phone.rings
        memory.data[at:at + len(data)] = data
        memory.lent.discard(at)
        self.into[queue].give(index, len(data))
        self.phone.arrive(QUEUE)

    def message(self, packets, screen=0, kind=3, number=None):
        if number is None:
            self.number += 1
            number = self.number
        body = b""
        for command, flags, name, *words in packets:
            self.number += 1
            body += struct.pack("<8I", 32 + 4*len(words) | 2 << 21, command, flags, screen,
                                self.number if name is None else name, 0, 0, 0) + struct.pack(f"<{len(words)}I", *words)
        return struct.pack("<8I", 32 + len(body) | kind << 24, screen << 16, 9, 9, number, 0, 0, len(packets)) + body

    def parse(self, data):
        size, place, _, _, number, a, b, count = struct.unpack_from("<8I", data)
        if size & 0xffffff != len(data) or a or b or place & 0xffff or not count:
            raise Violation("header of a message")
        at, packets = 32, []
        for _ in range(count):
            info, command, flags, screen, name, *rest = struct.unpack_from("<8I", data, at)
            length = info & 0x1fffff
            if any(rest) or length % 4 or length < 32 or at + length > len(data):
                raise Violation("header of a packet")
            words = struct.unpack_from(f"<{length // 4 - 8}I", data, at + 32)
            packets.append((command, info >> 21, flags, screen, name, words))
            at += length
        new = [number, *(p[4] for p in packets)]
        if at != len(data) or 0 in new or len(set(new)) != len(new) or self.seen & set(new):
            raise Violation("numbers of a message")
        self.seen.update(new)
        return size >> 24, place >> 16, number, packets

    def take(self, ring, index, at, data):
        kind, screen, number, packets = self.parse(data)
        self.phone.rings.lent.discard(at)
        ring.give(index, 0)
        for command, form, flags, name_of, name, words in packets:
            self.log.append(command)
            if command == self.crash_at:
                return self.crash()
            if kind != (2 if command == INIT else 3) or flags != (
                    6 if command in ANSWERED | {SUPPLY_REGISTER} else 0 if command == SHOW else 4):
                raise Violation(f"flags {flags} of {command:#x}")
            if command in (INIT, SHOW) or command >> 24 == 3:
                if name_of:
                    raise Violation("number in a packet without a screen")
            elif name_of != screen:
                raise Violation("packet for another screen")
            if form != (0 if not words else 2 if command in (SET, SET_MODE, MODE, GENERIC) else 1):
                raise Violation(f"form {form} of {command:#x}")
            done = True
            if command == INIT:
                if screen or words or INIT in self.log[:-1]:
                    raise Violation("second start")
            elif command in self.refused:
                done = False
            else:
                done = self.execute(self.screens[screen], command, name, words, number)
            if command in ANSWERED and command not in self.silent:
                self.answer(command, screen, number, name, done)
        return None

    def answer(self, command, screen, number, name, done):
        if command == INIT:
            data = self.message(self.introduction(name), 0, 2, number)
        else:
            data = self.message([(command, 1 if done else 4, name)], screen, 3, number)
        data = self.change(command, data)
        if data:
            self.send(data, self.channel["answer"])

    def introduction(self, name):
        def listed(key, values):
            return key | (len(values) + 1) << 24, len(values), *values
        first = self.capabilities or [
            (0x10001 | 1 << 24, 0xd0000), (0x10002 | 1 << 24, 0xe0000000), (0x10003 | 1 << 24, 0x10002),
            listed(0x10004, (0, 1, 1 << 24, 1 << 24 | 1)), listed(0x10005, (3, 4, 5, 1 << 24 | 3)),
            listed(0x1000a, self.ids),
            (0x1001c | (1 + 2*len(self.left)) << 24, len(self.left), *(word for pair in self.left for word in pair))]
        return [(INIT, 1, name), (0x01000002, 0, None, len(first), *(word for p in first for word in p)),
                (0x01000003, 0, None, 1, 0x10020 | 1 << 24, 5120)]

    @staticmethod
    def properties(words):
        count, at, found = words[0], 1, []
        for _ in range(count):
            key, size = words[at] & 0xfffff, words[at] >> 24
            if at + 1 + size > len(words) or words[at] >> 20 & 15:
                raise Violation("property")
            found.append((key, words[at + 1:at + 1 + size]))
            at += 1 + size
        if at != len(words):
            raise Violation("words behind the properties")
        return found

    # What the commands do

    def execute(self, s, command, name, words, number):
        if command == SUPPLY_REGISTER:
            self.names[s.id] = name
        elif command in (PANEL, GENERIC):
            self.unique(s.panel, words)
        elif command == MODE:
            mode = dict(self.unique({}, words))
            s.modes[mode[0x40002][0]] = mode
        elif command == SET_MODE:
            self.set_mode(s, words)
        elif command == ENABLE:
            self.expect(s, "set", "enabled")
            self.supply(s, 7, 1)
        elif command == AFTER_ENABLE:
            self.expect(s, "enabled", "on")
        elif command == DISABLE:
            s.state, s.disabled = "disabled", self.phone.time
            s.waiting, s.scan, s.layers = [], None, {}
        elif command == AFTER_DISABLE:
            self.expect(s, "disabled", "off")
            if self.phone.time - s.disabled < 20:
                raise Violation("the hardware needs time to finish")
            s.glass = None
            self.supply(s, 7, 0)
        elif command in (REGISTER, DEREGISTER):
            (event,) = words
            (s.events.add if command == REGISTER else s.events.discard)(event)
        elif command == SET:
            self.set(s, self.properties(words))
        elif command == SHOW:
            if words != (2,):
                raise Violation("not a commit")
            self.commit(self.pending)
        else:
            raise Violation(f"command {command:#x}")
        return True

    def unique(self, into, words):
        for key, value in self.properties(words):
            if key in into:
                raise Violation(f"{key:#x} twice")
            into[key] = value
        return into

    @staticmethod
    def expect(s, before, after):
        if s.state != before:
            raise Violation(f"screen is {s.state}")
        s.state = after

    def supply(self, s, which, on):
        if s.id not in self.names:
            raise Violation("nobody would give supplies")
        self.send(self.message([(SUPPLY, 0, self.names[s.id], which, on)], s.id), self.channel["vote"])

    def set_mode(self, s, words):
        mode = s.modes[words[17]]
        width, height, *_ = mode[0x40005]
        size = mode[0x40005]
        want = (76, width, size[3], size[6], size[2], 0, 0, height, size[10], size[13], size[9], 0, mode[0x40004][0],
                *mode[0x40003], 1 << 12, 0, words[17], 0)
        if words != want or s.state not in ("off", "set") or len(s.modes) != s.panel[0x40001][0]:
            raise Violation(f"mode {words} of a screen that is {s.state}")
        s.state, s.mode = "set", words[17]

    def set(self, s, properties):
        if s.state != "on":
            raise Violation("picture for a screen that is off")
        changes = {}
        # Attached layers first, so that their order in the message does not matter here
        for key, value in sorted(properties, key=lambda p: p[0] != 0x20018):
            if key == 0x20018:
                changes[value[0]] = changes.get(value[0], {})
                changes[value[0]]["attached"] = True
            elif key == 0x20019:
                if value[0] not in s.layers and not dict(self.left).get(s.id, 0) >> value[0] & 1:
                    raise Violation("layer that was never there")
                if value[0] in changes:
                    raise Violation("layer that comes and goes at once")
                s.layers.pop(value[0], None)
            elif key >> 16 == 3:
                changes.setdefault(value[0], {})[key] = value[1:]
            elif key == 0x2001b:
                s.refresh = bool(value[0])
            elif key == 0x2001a:
                s.number = value[0]
            else:
                s.needs[key] = value
        for layer, value in changes.items():
            if not value.get("attached"):
                raise Violation("property of a layer that is not attached")
            s.layers[layer] = value
        self.pending = s

    def commit(self, s):
        """All layers that are left have to be readable, as the hardware would read them all."""
        if len(s.layers) != 1 or None in s.layers.values() or s.refresh:
            raise Violation(f"layers {s.layers} are left")
        (layer,) = s.layers.values()
        width, height = s.modes[s.mode][0x40005][:2]
        want = {0x30005: (0, 0, width, height), 0x30006: (0, 0, width, height), 0x30002: (1,), 0x30003: (0x3ff,),
                0x30004: (0,), 0x30016: (1,), 0x30017: (0,), 0x30024: (0, 0)}
        for key, value in want.items():
            if layer.get(key) != value:
                raise Violation(f"{key:#x} is {layer.get(key)}")
        address, *rest = layer[0x3000a]
        stride, *others = layer[0x3000c]
        if any(rest) or len(rest) != 11 or any(others) or len(others) != 3 or layer[0x3000b][0] not in (BGRX, BGRX10):
            raise Violation("address of the picture")
        s.waiting.append((s.number, address, stride, width, height))
        if len(s.waiting) + bool(s.scan) > 2:
            raise Violation("too many pictures")

    def advance(self, s):
        if s.stuck:
            return
        if s.scan:
            s.scan[2] -= 1
            if s.scan[2]:
                return
            frame, lines, _ = s.scan
            number, address, stride, width, height = frame
            half = height // 2
            for y in range(lines, lines + half):
                s.glass[y] = self.phone.picture(address + y*stride, 4*width)
            s.scan = [frame, lines + half, s.slow] if not lines else None
            if lines:
                s.shown.append(number)
                self.event(s, FINISHED, 0x1111, 1, number)
        elif s.waiting:
            s.scan = [s.waiting.pop(0), 0, s.slow]
            s.glass = list(s.glass or [None]*s.scan[0][4])
            self.event(s, STARTED, 0x1110, 1, s.scan[0][0])

    def event(self, s, which, *words):
        if which in s.events:
            self.send(self.message([(which, 0, None, *words)], s.id), self.channel["event"])

    def vote(self, *properties):
        words = [len(properties)]
        for key, *value in properties:
            words += [key | len(value) << 24, *value]
        self.send(self.message([(VOTE, 0, None, *words)], 0, 2), self.channel["vote"])


class Kernel:
    """What the owner supplies. Writes carry the arguments, and a read gets the answer."""

    def __init__(self, phone):
        self.phone = phone
        self.signals = set()
        self.words = {}
        self.votes, self.supplies = [], []
        self.refuse = False
        self.load = None

    def write(self, offset, value):
        self.words[offset] = value

    def read(self, offset):
        w = self.words
        if offset < 0x100:
            number = offset // 4
            there = number in self.signals
            self.signals.discard(number)
            return there
        if offset == 0x100:
            self.votes.append((w[0x100], w[0x104] | w[0x108] << 32))
        elif offset == 0x200:
            self.supplies.append((w[0x200], w[0x204], w[0x208]))
        elif offset == 0x300:
            return self.load(*(w[0x300 + 4*i] for i in range(6)))
        return not self.refuse


class Phone(Device):
    """Shared memory, the secure world and the controller come from the model for the ADSP."""
    hosts = ((0, MODEM), (DCP_HOST, 0), (ANY, ANY))

    def __init__(self, **options):
        super().__init__(self.hosts, 700)
        self.rings = Rings()
        self.commands = [Commands(0), Commands(1)]
        self.pictures = {}
        self.kernel = self.owner_of_adsp = Kernel(self)
        self.firmware = Firmware(self, **options)
        self.controller.sent.update({DCP << 16 | POWER: lambda: self.firmware.power(),
                                     DCP << 16 | QUEUE: lambda: self.firmware.queue()})

    def arrive(self, number):
        self.kernel.signals.add(number)

    def picture(self, address, size):
        for start, data in self.pictures.items():
            if start <= address and address + size <= start + len(data):
                return bytes(data[address - start:address - start + size])
        raise Violation(f"picture at {address:#x}")

    def tick(self):
        super().tick()
        self.firmware.tick()

    def far(self, offset):
        if offset >= REGISTERS:
            return self, offset - REGISTERS
        if offset >= COMMANDS:
            return self.commands[(offset - COMMANDS) // 0x100000], offset % 0x100000
        return self.rings, offset - RINGS

    def read(self, offset):
        if offset < RINGS:
            return int(super().read(offset))
        if offset >= REGISTERS:
            return self.firmware.registers[offset - REGISTERS] if self.firmware.clock else ONES
        block, offset = self.far(offset)
        return block.read(offset)

    def write(self, offset, value):
        if offset < RINGS:
            super().write(offset, value)
        elif offset >= REGISTERS:
            if not self.firmware.clock or offset - REGISTERS not in (8, 0xc, 0x10, 0x14):
                raise Violation(f"write to register {offset:#x}")
            self.firmware.registers[offset - REGISTERS] = value
        else:
            block, offset = self.far(offset)
            block.write(offset, value)


class Processor(Peer):
    """The single bits of the display processor. plan lists pauses after the start and the bits that go up then."""
    theirs, ours = 617, 616
    PING, PONG = 1 << 8, 1 << 9

    def __init__(self, phone, **options):
        super().__init__(phone, host=DCP_HOST, **options)
        self.plan = [(3, 0), (5, HANDOVER), (8, READY)]
        self.todo = []
        self.levels = 0
        self.since = None        # pauses since the start, or None while it is off
        self.answer = 2          # pauses until the answer to a ping, None for none

    def start(self):
        self.since, self.levels = 0, 0
        self.todo = list(self.plan)

    def tick(self):
        if self.since is None:
            return
        self.since += 1
        for when, bits in [job for job in self.todo if job[0] <= self.since]:
            self.todo.remove((when, bits))
            self.raise_bits(bits)

    def raise_bits(self, bits):
        if not self.levels and not bits:
            self.boot()
        self.levels |= bits
        self.show(self.levels)

    def signal(self):
        super().signal()
        kernel = self.heard[-1][3]
        if kernel & ~(1 | self.PING):
            raise Violation(f"request {kernel:#x}")
        if kernel & self.PING and self.answer is not None and self.since is not None:
            self.todo.append((self.since + self.answer, self.PONG))


class World(Secure):
    """The secure world, which owns the memory of the firmware while it runs."""

    def __init__(self, phone, runs):
        super().__init__()
        self.phone, self.bits = phone, Processor(phone)
        self.processors = {CODE, DTB}
        self.steps = dict.fromkeys((CODE, DTB), "runs" if runs else "off")
        self.refused = set()     # function and processor of calls that fail
        self.refuse_load = None  # processor and segment
        self.images = {}         # segments and size, or no size for an image with a fixed place
        self.loaded = {CODE: [], DTB: []}
        self.story = []

    def expect(self, processor, *steps):
        if self.steps[processor] not in steps:
            raise Violation(f"{processor} is {self.steps[processor]}")

    def finish(self, function, kinds, *arguments):
        result = super().finish(function, kinds, *arguments)
        if function in (AVAILABLE, SUPPORTED):
            return result
        processor = arguments[0]
        self.story.append((function, processor))
        if function == SHUTDOWN:
            if processor == DTB and self.steps[CODE] != "off":
                raise Violation("device tree first")
            if (function, processor) in self.refused:
                return 0, 5
            self.steps[processor] = "off"
            if processor == CODE:
                self.bits.since, self.phone.firmware.dead = None, True
                self.phone.rings.lent.clear()
            return 0, 0
        if processor == CODE:
            self.expect(DTB, "runs")
        size = self.images[processor][1]
        if function == INIT_IMAGE:
            self.expect(processor, "off")
            self.loaded[processor].clear()
            if arguments[1] != PLACES[processor][0]:
                raise Violation("metadata")
            step = "checked"
        elif function == SETUP:
            self.expect(processor, "checked")
            if arguments[1:3] != (PLACES[processor][1], size):
                raise Violation("memory")
            step = "placed"
        else:
            self.expect(processor, "placed" if size else "checked")
            if self.loaded[processor] != self.images[processor][0]:
                raise Violation("start of an incomplete image")
            step = "runs"
        # The secure world may keep the memory of a call that failed.
        self.steps[processor] = "broken" if (function, processor) in self.refused else step
        if (function, processor) in self.refused:
            return 0, 7
        if step == "runs" and processor == CODE:
            self.phone.firmware.left = ()
            self.phone.firmware.reset()
            self.bits.start()
        return 0, 0

    def load(self, part, *segment):
        processor = (DTB, CODE)[part]
        self.expect(processor, "checked", "placed")
        if self.refuse_load == (processor, segment[0]):
            return False
        self.loaded[processor].append(segment)
        return True

    def tick(self):
        super().tick()
        self.bits.tick()


class DisplayBridge(Bridge):
    source = " ".join(["ArtCore/Scm.c", "ArtCore/Image.c"] + [f"ArtRemote/{name}.c" for name in ("Smem", "Ipcc", "Smp2p")] +
                      [f"ArtDisplay/{name}.c" for name in ("Ring", "Link", "Hfi", "Panel", "Display", "Dcp")])
    harness = "display.c"

    def link(self, **options):
        """A phone whose link is open but not connected."""
        phone = self.start(Phone(**options))
        self.assertEqual(self.call("L", BASE), [1])
        return phone

    def describe(self, screen, panel, which=None):
        memory = self.device.commands[screen % 2]
        self.call("m", which or 0, *numbers(panel))
        return self.call("d", screen, which or 0, memory.size, memory.display, memory.dcp)[0]

    def ready(self, **options):
        """A phone with both screens described and off."""
        phone = self.link(**options)
        self.assertEqual((self.call("C"), self.call("O")), ([1, AWAKE], [DONE]))
        for screen, panel_of in enumerate((panel(), rear())):
            self.assertEqual(self.describe(screen, panel_of, screen), DONE)
        phone.tick()
        return phone

    def info(self):
        """Counters, then a dictionary for each screen."""
        names = "state", "id", "layer", "inherited", "sent", "started", "finished", "dead"
        values = self.call("i")
        return values[:5], [dict(zip(names, values[5 + 8*i:])) for i in range(2)]

    def processor(self, runs=True):
        """A phone with a display processor that the boot loader has started, or has not."""
        phone = self.start(Phone())
        phone.secure = world = World(phone, runs)
        phone.kernel.load = world.load
        phone.controller.sent[DCP << 16 | BITS] = world.bits.signal
        phone.firmware.dead = not runs
        if runs:
            world.bits.since = 0
            world.bits.raise_bits(0)
            world.bits.raise_bits(HANDOVER | READY)
        self.assertEqual(self.call("D", phone.size), [1, 2 if runs else 0])
        for index, processor in enumerate((DTB, CODE)):
            self.image(index, processor, parts(base=PLACES[processor][1], count=index + 1))
        phone.time = 0
        return phone

    def image(self, index, processor, table):
        metadata, memory = PLACES[processor]
        data = mdt(table)
        self.assertEqual(self.call("I", index, metadata >> 12, memory >> 12, len(data), *data), [1])
        segments = [(i, 0, s[3] - memory, s[4], s[5]) for i, s in enumerate(table) if s[0] == 1]
        self.device.secure.images[processor] = segments, 0x2000*(index + 1) + 0x3000 if table[1][6] & 1 << 27 else None
