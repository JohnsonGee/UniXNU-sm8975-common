# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Simulated memory of all processors, the lock that guards it and the blocks that connect them."""
from bridge import ONES, Violation
from line import LineBridge

ADSP, MODEM, ANY = 2, 1, 0xfffe
PAGE, LINE = 0x1000, 0x80
TABLE, PARTITION, INFO = 0x434f5424, 0x54525024, 0x49494953
LOCKS, LOCK = 0x1000000, 0x3000
CONTROLLER, CHANNEL, SECURE, OWNER = 0x2000000, 0x3000000, 0x4000000, 0x5000000
US = 1
THEIRS, OURS, SIGNAL = 443, 429, 3 << 16 | 2
FATAL, READY, HANDOVER, STOPPED = 1, 2, 4, 8


def align(value, unit=8):
    return -(-value // unit)*unit


class Memory:
    """The boot firmware made the partitions. hosts lists their pairs in order of the table.

    Every write needs the lock and may only touch what no processor can see yet,
    except for the one word that makes an item visible. Items that the kit added
    are its own."""
    size = 0x10000
    extent = 0x1000              # size of a partition

    def __init__(self, hosts=((0, MODEM), (ADSP, 0), (ANY, ANY), (MODEM, ADSP)), items=480):
        self.data = bytearray(self.size)
        self.time = 0
        self.owner = 0           # of the lock
        self.release = None      # when another owner lets go of it
        self.stuck = False       # the lock does not open
        self.table = self.size - PAGE
        self.places = {}
        self.dead = set()        # hosts that cannot hold the lock any more
        self.writes = 0
        self.mine = {}           # item: where its data begins and ends
        self.set(0x5c, 12 << 16 | 1)
        self.set(0xc0, 1)
        for i, word in enumerate((TABLE, 1, len(hosts))):
            self.set(self.table + 4*i, word)
        for i, pair in enumerate(hosts):
            at = 2*PAGE + i*self.extent
            self.places[pair] = at, self.entry(i)
            for offset, word in ((0, at), (4, self.extent), (0xc, pair[0] | pair[1] << 16), (0x10, LINE)):
                self.set(self.entry(i) + offset, word)
            self.data[at:at + self.extent] = b"\xee"*self.extent
            for offset, word in ((0, PARTITION), (4, pair[0] | pair[1] << 16), (8, self.extent), (0xc, 0x20),
                                 (0x10, self.extent)):
                self.set(at + offset, word)
        if items is not None:
            # Its other words could pass for a partition.
            for offset, word in ((0, INFO), (4, self.size), (0xc, ADSP), (0x10, items)):
                self.set(self.entry(len(hosts)) + offset, word)

    def entry(self, index):
        return self.table + 0x20 + 0x30*index

    def get(self, at):
        return int.from_bytes(self.data[at:at + 4], "little")

    def set(self, at, value):
        self.data[at:at + 4] = value.to_bytes(4, "little")

    def place(self, host):
        """Partition for us and a host."""
        return next(at for pair, (at, _) in self.places.items() if pair in ((0, host), (host, 0), (host, host)))

    def allocate(self, host, item, size, cached=False):
        """What another processor does. Returns the offset of the data."""
        at = self.place(host)
        free, top = self.get(at + 0xc), self.get(at + 0x10)
        if cached:
            header = top - LINE
            data = header - align(size)
            self.set(at + 0x10, data)
        else:
            header, data = free, free + 0x10
            self.set(at + 0xc, data + align(size))
        for i, word in enumerate((0xa5a5 | item << 16, align(size), align(size) - size, 0)):
            self.set(at + header + 4*i, word)
        return at + data

    def tick(self):
        self.time += 1
        if self.time == self.release:
            self.owner, self.release = 0, None

    def read(self, offset):
        if offset == LOCKS + LOCK:
            return self.owner
        if offset % 4 or offset >= self.size:
            raise Violation(f"read of {offset:#x}")
        return self.get(offset)

    def write(self, offset, value):
        if offset == LOCKS + LOCK:
            if value not in (0, US):
                raise Violation("lock for somebody else")
            if value:
                self.owner = self.owner or value
            elif self.owner == US or self.owner - 1 in self.dead:
                self.owner = self.owner if self.stuck else 0
            else:
                raise Violation("lock of somebody else")
            return
        if offset % 4 or offset >= self.size:
            raise Violation(f"write to {offset:#x}")
        self.writes += 1
        self.store(offset, value)

    def store(self, offset, value):
        if any(start <= offset < end for start, end in self.mine.values()):
            return self.set(offset, value)
        if self.owner != US:
            raise Violation("write without the lock")
        at = next(at for at, _ in self.places.values() if at <= offset < at + self.extent)
        free, top = at + self.get(at + 0xc), at + self.get(at + 0x10)
        if offset != at + 0xc and not free <= offset < top:
            raise Violation(f"write to {offset - at:#x} of a partition")
        if offset == at + 0xc:
            size, padding = self.get(free + 4), self.get(free + 8)
            if value != free - at + 0x10 + size or at + value > top or padding >= 8 or self.get(free + 12):
                raise Violation("incomplete item")
            self.mine[self.get(free) >> 16] = free + 0x10, free + 0x10 + size - padding
        self.set(offset, value)


class Controller:
    """Interrupts between processors. sent calls a function when the kit sends a signal to a client."""

    def __init__(self):
        self.config = 0xe01
        self.pending = []
        self.enabled = set()
        self.sent = {}
        self.log = []

    def arrive(self, signal):
        if signal not in self.pending:
            self.pending.append(signal)

    def read(self, offset):
        if offset == 8:
            return self.config
        if offset == 0x10:
            if self.config & 1:
                raise Violation("a read takes the signal")
            return next((s for s in self.pending if s in self.enabled), 0xffffffff)
        raise Violation(f"read of {offset:#x} in the controller")

    def write(self, offset, value):
        if offset == 8:
            self.config = value
        elif offset == 0xc:
            self.log.append(value)
            if value not in self.sent:
                raise Violation(f"signal {value:#x}")
            self.sent[value]()
        elif offset == 0x14:
            self.enabled.add(value)
        elif offset == 0x18:
            self.enabled.discard(value)
        elif offset == 0x1c and value in self.pending and value in self.enabled:
            self.pending.remove(value)
        else:
            raise Violation(f"write of {value:#x} to {offset:#x} in the controller")


class Channel:
    """The always-on processor with its mailbox. It looks at the block only after a signal."""
    OUR_LINK, OUR_CHANNEL, BOX = 0x24, 0x2c, 0x180

    def __init__(self, controller):
        controller.sent[0] = self.signal
        self.r = dict.fromkeys(range(0, 0x400, 4), 0x5a5a5a5a)
        self.r.update({0: 0x4d41494c, 4: 1, 0xc: 0xffff, 0x10: 0, 0x14: 0xffff0000, 0x18: 0xffff0000, 0x24: 0xffff0000,
                       0x28: 0xffff0000, 0x2c: 0xffff0000, 0x30: 0xffff0000, 0x34: 0x68, 0x38: self.BOX, self.BOX: 0})
        self.delay = 1           # pauses until an answer
        self.silent = None       # register that never changes, or True for no answer at all
        self.todo = []
        self.messages = []
        self.accept = lambda message: None
        self.broken = False      # does not read messages
        self.last = None         # register that was read and not written since

    def answer(self, *changes):
        self.todo.append([self.delay, changes])
        if not self.delay:
            self.run()

    def run(self):
        for _, changes in self.todo:
            for offset, value in changes:
                if offset != self.silent:
                    self.r[offset] = value
        self.todo.clear()

    def tick(self):
        for job in self.todo:
            job[0] -= 1
        if self.todo and self.todo[0][0] <= 0:
            self.run()

    @property
    def up(self):
        return all(self.r[offset] == 0xffff for offset in (0x10, 0x18, 0x24, 0x28, 0x2c, 0x30))

    def signal(self):
        if self.r[0x24] == 0xffff != self.r[0x28]:
            self.answer((0x28, 0xffff))
        elif self.r[0x2c] == 0xffff != self.r[0x14]:
            self.answer((0x14, 0xffff))
        elif self.r[0x18] == 0xffff != self.r[0x30]:
            self.answer((0x30, 0xffff))
        elif self.r[self.BOX]:
            self.take()

    def take(self):
        if self.last != self.BOX:
            raise Violation("the signal may overtake the message")
        if not self.up or self.r[self.BOX] != 100:
            raise Violation("message without a channel or a length")
        text = b"".join(self.r[self.BOX + 4 + i].to_bytes(4, "little") for i in range(0, 100, 4))
        text, rest = text.split(b"\0", 1)
        if any(rest):
            raise Violation("leftovers behind the message")
        self.messages.append(text.decode())
        self.accept(text.decode())
        if not self.broken:
            self.answer((self.BOX, 0))

    def read(self, offset):
        self.last = offset
        return self.r[offset]

    def write(self, offset, value):
        if offset not in (0x10, 0x18, 0x24, 0x2c) and not self.BOX <= offset < self.BOX + 0x68:
            raise Violation(f"write to {offset:#x} in the channel")
        self.last = None
        self.r[offset] = value


class Device(Memory):
    """All blocks together."""

    def __init__(self, *arguments, **options):
        super().__init__(*arguments, **options)
        self.controller = Controller()
        self.channel = Channel(self.controller)
        self.secure = None       # answers the calls into the secure world
        self.owner_of_adsp = None
        self.x = [0]*16

    def tick(self):
        super().tick()
        self.channel.tick()
        if self.secure:
            self.secure.tick()

    def high(self, which=0):
        return self.controller.read(0x10) != ONES

    def block(self, offset):
        if offset >= OWNER:
            return self.owner_of_adsp, offset - OWNER
        if offset >= CHANNEL:
            return self.channel, offset - CHANNEL
        return self.controller, offset - CONTROLLER

    def read(self, offset):
        if offset < CONTROLLER:
            return super().read(offset)
        if SECURE <= offset < OWNER:
            return self.secure.read((offset - SECURE) // 8) >> offset % 8 * 8 & 0xffffffff
        block, offset = self.block(offset)
        return block.read(offset)

    def write(self, offset, value):
        if offset < CONTROLLER:
            return super().write(offset, value)
        if SECURE <= offset < OWNER:
            self.x[(offset - SECURE) // 4] = value
            if offset == SECURE + 60:
                self.secure.write(*(low | high << 32 for low, high in zip(self.x[::2], self.x[1::2])))
            return None
        block, offset = self.block(offset)
        block.write(offset, value)


class Peer:
    """The other end of the shared bits, as the firmware of a processor does it."""
    names = ("rdbg", "slave-kernel", "sleepstate_see")
    theirs, ours = THEIRS, OURS  # items

    def __init__(self, device, version=1, features=1, host=ADSP, names=names, size=340):
        self.device, self.version, self.features, self.host = device, version, features, host
        self.names, self.size = names, size
        self.flags = 0
        self.at = None
        self.heard = []          # our bits with every signal

    def boot(self):
        device = self.device
        if self.at is None:
            self.at = device.allocate(self.host, self.theirs, self.size)
        else:
            self.flags ^= 1
        for i in range(0, self.size, 4):
            device.set(self.at + i, 0)
        for i, name in enumerate(self.names):
            device.data[self.at + 20 + 20*i:self.at + 36 + 20*i] = name.encode().ljust(16, b"\0")
        for offset, word in ((0, 0x504d5324), (8, self.host), (12, 16 | len(self.names) << 16), (16, self.flags),
                             (4, self.version | self.features << 8)):
            device.set(self.at + offset, word)

    def show(self, levels, name="slave-kernel"):
        self.device.set(self.at + 36 + 20*self.names.index(name), levels)

    def signal(self):
        begin, end = self.device.mine[self.ours]
        words = [self.device.get(at) for at in range(begin, end, 4)]
        names = bytes(self.device.data[begin + 20:begin + 36]), bytes(self.device.data[begin + 40:begin + 56])
        if (words[0], words[2], words[3]) != (0x504d5324, self.host << 16, 16 | 2 << 16) or end - begin != 340:
            raise Violation(f"header {words[:5]}")
        if names != (b"master-kernel".ljust(16, b"\0"), b"sleepstate".ljust(16, b"\0")) or any(words[15:]):
            raise Violation(f"entries {names}")
        self.heard.append((words[1] & 0xff, words[1] >> 8, words[4], words[9], words[14]))


class RemoteBridge(LineBridge):
    source = " ".join(["ArtCore/Scm.c", "ArtCore/Image.c", "ArtCore/Line.c"] + [f"ArtRemote/{name}.c" for name in (
        "Smem", "Ipcc", "Aoss", "Smp2p", "Pipe", "Glink", "Message", "Qrtr", "Adsp")])
    harness = "remote.c"
