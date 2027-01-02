# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the messages and the service list of the kit against another processor that speaks QRTR."""
import random
import struct
import unittest

from bridge import ONES, Violation
from remote import ADSP, Device, RemoteBridge, align
import test_glink as glink
from test_glink import End, chunk

NOTHING, UP, FOUND, LOST, LEFT, DOWN, MESSAGE = range(7)
NEVER, LATER, SENT = range(3)
(DATA, HELLO, BYE, NEW_SERVICE, NO_SERVICE, NO_CLIENT, RESUME, EXIT, PING, LOOKUP, NO_LOOKUP, _,
 NO_NODE) = range(1, 14)
US, FAR, BEHIND, CONTROL = 1, 5, 9, 0xfffffffe
RECEIVE, LIMIT = 0x4400, 0x2000 - 32
ME = 0x4001                      # a port of ours


def control(kind, *words):
    return struct.pack("<5I", kind, *words, *[0]*(4 - len(words)))


def old(kind, body, source=(FAR, CONTROL), target=(US, CONTROL), confirm=0, size=None):
    """A packet as every firmware sends it."""
    head = struct.pack("<8I", 1, kind, *source, confirm, len(body) if size is None else size, *target)
    return head + body.ljust(align(len(body), 4), b"\xbb")


def new(kind, body, source=(FAR, CONTROL), target=(US, CONTROL), confirm=0, size=None, options=b""):
    """The same with the short header."""
    ports = source[0], source[1] & 0xffff, target[0], target[1] & 0xffff
    head = struct.pack("<4BI4H", 3, kind, confirm, len(options), len(body) if size is None else size, *ports)
    return head + options + body.ljust(align(len(body), 4), b"\xbb")


class Large(Device):
    size, extent = 0x20000, 0xc000

    def __init__(self):
        super().__init__(hosts=((0, ADSP),), items=512)


class Router(End):
    """The other end. It checks that no buffer is used that was not lent."""
    number = 40                  # of its channel

    def __init__(self, device, size):
        super().__init__(device, size)
        self.clear()
        self.holds = False       # keeps what it gets until release()

    def clear(self):
        self.credits = {}        # our free buffers and their sizes
        self.used = {}
        self.lent = {}           # its own ones: size and whether we use it
        self.packets = []
        self.wants = []
        self.returned = []

    def lend(self, *sizes):
        first = len(self.lent) + 100
        for number, size in enumerate(sizes, first):
            self.lent[number] = [size, False]
        self.say(glink.BUFFERS, self.number, len(sizes),
                 b"".join(struct.pack("<II", size, n) for n, size in enumerate(sizes, first)))

    def read(self):
        super().read()
        for command, _, word, data in self.take():
            if command == glink.BUFFERS:
                for size, number in struct.iter_unpack("<II", data):
                    if number in self.credits or number in self.used:
                        raise Violation(f"buffer {number} is lent already")
                    self.credits[number] = size
            elif command in (glink.DONE, glink.DONE_KEEP):
                size = self.used.pop(word, None)
                if size is None:
                    raise Violation(f"buffer {word} was not in use")
                self.returned.append(word)
                if command == glink.DONE_KEEP:
                    self.credits[word] = size
            elif command == glink.WANT:
                self.wants.append(word)
            elif command == glink.DATA:
                self.arrive(word, *struct.unpack("<II", data[:8]), data[8:])

    def arrive(self, number, size, left, data):
        buffer = self.lent.get(number)
        if not buffer or buffer[1] or size > buffer[0] or left:
            raise Violation(f"{size} bytes for buffer {number}")
        buffer[1] = True
        head = struct.unpack("<8I", data[:32])
        if head[0] != 1 or head[2] != US or size != 32 + align(head[5], 4) or any(data[32 + head[5]:]):
            raise Violation(f"header {head}")
        body = data[32:32 + head[5]]
        if head[1] != DATA and (len(body) != 20 or body[:4] != data[4:8]):
            raise Violation(f"control packet {head}")
        self.packets.append((head[1], head[3], head[6], head[7], head[4], body))
        if not self.holds:
            self.release()

    def release(self, count=ONES):
        for number, buffer in self.lent.items():
            if buffer[1] and count:
                buffer[1] = False
                self.say(glink.DONE_KEEP, self.number, number)
                count -= 1

    def send(self, packet, *cuts, number=None):
        """One message, cut at some places."""
        if number is None:
            number = min(n for n, size in self.credits.items() if size >= len(packet))
        if number in self.credits:
            self.used[number] = self.credits.pop(number)
        cuts = 0, *cuts, len(packet)
        for i, (start, stop) in enumerate(zip(cuts, cuts[1:])):
            self.say(glink.MORE if i else glink.DATA, self.number, number,
                     chunk(stop - start, len(packet) - stop) + packet[start:stop])

    def heard(self):
        packets, self.packets = self.packets, []
        return packets


def hello(node=ONES):
    return HELLO, CONTROL, node, CONTROL, 0, control(HELLO)


class QrtrTest(RemoteBridge):
    def attach(self, offers=(), places=4, buffers=5, bytes_=RECEIVE, size=0x1000):
        device = self.start(Large())
        self.assertEqual((self.call("o", 5, device.size), self.call("I")), ([1], [1]))
        self.end = Router(device, size)
        # Another channel in front, so that no number is right by accident
        self.link = ADSP, 3, 0, 0, 2, 64, 1, 1, 0x61, bytes_, buffers, 6, *b"IPCRTR"
        self.assertEqual(self.call("H", *self.link), [1])
        words = [w for offer in offers for w in offer]
        self.assertEqual(self.call("Q", 1, bytes_, places, len(offers), *words), [1])
        self.end.start()
        return self.end

    def open(self, sizes=(64, 0x2000)):
        self.end.name(self.end.number, "IPCRTR")
        self.end.say(glink.OPEN_SEEN, 2)
        if sizes:
            self.end.lend(*sizes)

    def connect(self, sizes=(64, 0x2000), **options):
        end = self.attach(**options)
        self.open(sizes)
        end.send_hello = old(HELLO, control(HELLO))
        self.assertEqual(self.run_all(), [])
        end.send(end.send_hello)
        self.assertEqual(self.run_all(), [(UP, 0, 0, FAR, 0, 0, b"")])
        end.heard()
        end.returned.clear()
        return end

    def event(self):
        words = self.call("x")
        return (*words[:6], bytes(words[6:])) if words[0] else None

    def run_all(self, done=True):
        """What the owner of the link does. Without done it stops at a message."""
        events = []
        while True:
            while event := self.event():
                events.append(event)
                if event[0] == MESSAGE:
                    if not done:
                        return events
                    self.assertEqual(self.call("z"), [1])
            found, *_, fed = self.call("g", 1)
            if found in (glink.NOTHING, glink.FAILED):
                while event := self.event():
                    events.append(event)
                return events
            self.assertEqual(fed, 1)

    def state(self):
        return self.call("j")

    def send(self, data=b"abcd", target=(FAR, 7), source=ME):
        return self.call("T", source, *target, len(data), *data)[0]

    def announce(self, service, instance, port, node=FAR):
        self.end.send(old(NEW_SERVICE, control(NEW_SERVICE, service, instance, node, port)))

    # Start

    def test_hello(self):
        """We say hello once, as soon as the channel and a buffer are there."""
        end = self.attach()
        self.assertEqual(self.run_all(), [])
        end.name(end.number, "IPCRTR")
        self.assertEqual((self.run_all(), end.packets, self.send()), ([], [], LATER))
        end.say(glink.OPEN_SEEN, 2)
        self.assertEqual((self.run_all(), end.wants), ([], [52]))
        self.assertEqual((self.run_all(), end.wants, self.send()), ([], [52], LATER))
        end.lend(48, 52)
        self.assertEqual((self.run_all(), end.heard()), ([], [hello()]))
        self.assertEqual((self.run_all(), end.heard()), ([], []))
        # A second hello changes nothing.
        for want in ([(UP, 0, 0, FAR, 0, 0, b"")], []):
            end.send(old(HELLO, control(HELLO)))
            self.assertEqual((self.run_all(), end.heard()), (want, []))
            self.assertEqual(end.credits, dict.fromkeys(range(1, 6), RECEIVE))
        self.assertEqual(self.state(), [0, 0, 0, 1])

    def test_answer(self):
        """Its hello can be there before ours."""
        for make in (old, new):
            end = self.attach()
            self.open(())
            self.assertEqual(self.run_all(), [])
            end.send(make(HELLO, control(HELLO), (0, CONTROL)))
            self.assertEqual(self.run_all(), [(UP, 0, 0, 0, 0, 0, b"")])
            end.lend(64)
            self.assertEqual((self.run_all(), end.heard()), ([], [hello(0)]))

    # Services

    def test_services(self):
        end = self.connect()
        found = {}
        for service, instance, port, node in ((66, 0x101, 20, FAR), (400, 2, 21, FAR), (400, 3, 22, BEHIND)):
            self.announce(service, instance, port, node)
            self.assertEqual(self.run_all(), [(FOUND, service, instance, node, port, 0, b"")])
            # It may say so again, and nobody has to hear that twice.
            self.announce(service, instance, port, node)
            self.assertEqual(self.run_all(), [])
            found[service, instance] = [instance, node, port]
        for service, instance, want in ((400, 0, found[400, 2]), (400, 3, found[400, 3]), (400, 4, []), (67, 0, []),
                                        (66, 0x101, found[66, 0x101]), (66, 1, []), (0, 0, [])):
            self.assertEqual(self.call("D", service, instance), want)
        end.send(new(NO_SERVICE, control(NO_SERVICE, 400, 2, FAR, 21)))
        end.send(old(NO_SERVICE, control(NO_SERVICE, 400, 2, FAR, 21)))
        end.send(old(NO_SERVICE, control(NO_SERVICE, 400, 2, FAR, 0)))
        self.assertEqual(self.run_all(), [(LOST, 400, 2, FAR, 21, 0, b"")])
        self.assertEqual((self.call("D", 400, 0), self.state()), (found[400, 3], [0, 0, 0, 1]))

    def test_replaced_service(self):
        """Another service at the same port means that the first one is gone."""
        end = self.connect(places=1)
        self.announce(66, 1, 20)
        self.run_all()
        for service, instance in ((66, 2), (67, 2)):
            before = self.call("D", 66, 0)[0]
            self.announce(service, instance, 20)
            self.assertEqual(self.run_all(), [(LOST, 66, before, FAR, 20, 0, b""),
                                              (FOUND, service, instance, FAR, 20, 0, b"")])
        self.assertEqual(end.returned, [1, 1, 1])

    def test_closed_ports(self):
        end = self.connect()
        self.announce(66, 1, 20)
        self.announce(67, 1, 20, BEHIND)
        self.run_all()
        for node, port, want in ((FAR, 20, [(LOST, 66, 1, FAR, 20, 0, b""), (LEFT, 0, 0, FAR, 20, 0, b"")]),
                                 (FAR, 21, [(LEFT, 0, 0, FAR, 21, 0, b"")]),
                                 (BEHIND, 20, [(LOST, 67, 1, BEHIND, 20, 0, b""), (LEFT, 0, 0, BEHIND, 20, 0, b"")])):
            # Nobody speaks for the ports of another processor.
            end.send(old(NO_CLIENT, control(NO_CLIENT, node, port), (77, CONTROL)))
            self.assertEqual(self.run_all(), [])
            end.send(old(NO_CLIENT, control(NO_CLIENT, node, port), (node, CONTROL)))
            self.assertEqual(self.run_all(), want)
        self.assertEqual(self.state(), [3, 0, 0, 1])

    def test_node_behind(self):
        for kind, source in ((BYE, BEHIND), (NO_NODE, FAR)):
            end = self.connect()
            for port in (20, 21):
                self.announce(66, port, port, BEHIND)
            self.announce(67, 1, 20)
            self.run_all()
            end.send(old(kind, control(kind, 0x1234, BEHIND), (source, CONTROL)))
            self.assertEqual(self.run_all(), [(LOST, 66, 20, BEHIND, 20, 0, b""), (LOST, 66, 21, BEHIND, 21, 0, b""),
                                              (DOWN, 0, 0, BEHIND, 0, 0, b"")])
            self.assertEqual((self.call("D", 67, 0), self.state()[3], self.send()), ([1, FAR, 20], 1, SENT))

    def test_goodbye(self):
        """The other processor says goodbye and later hello again on the same channel."""
        end = self.connect(offers=((14, 1, 30),))
        self.call("F", 0, 1)
        self.announce(66, 1, 20, BEHIND)
        self.run_all()
        end.heard()
        end.send(old(BYE, control(BYE)))
        self.assertEqual(self.run_all(), [(LOST, 66, 1, BEHIND, 20, 0, b""), (DOWN, 0, 0, FAR, 0, 0, b"")])
        self.assertEqual((self.send(), self.call("E", 9), end.heard()), (NEVER, [NEVER], []))
        end.send(end.send_hello)
        self.assertEqual(self.run_all(), [(UP, 0, 0, FAR, 0, 0, b"")])
        self.assertEqual(end.heard(), [hello(FAR), (NEW_SERVICE, CONTROL, FAR, CONTROL, 0,
                                                    control(NEW_SERVICE, 14, 1, US, 30))])

    def test_no_place(self):
        end = self.connect(places=2)
        for port in (20, 21, 22):
            self.announce(66, port, port)
        self.assertEqual([e[4] for e in self.run_all()], [20, 21])
        self.assertEqual(self.state(), [0, 1, 0, 1])
        end.send(old(NO_SERVICE, control(NO_SERVICE, 66, 20, FAR, 20)))
        self.announce(66, 22, 22)
        self.assertEqual([e[:5] for e in self.run_all()], [(LOST, 66, 20, FAR, 20), (FOUND, 66, 22, FAR, 22)])

    # Messages to us

    def test_messages(self):
        end = self.connect()
        for make, options in ((old, {}), (new, {}), (new, {"options": b"\1\2\3\4"*3})):
            for size in (1, 2, 3, 4, 5, 255):
                data = bytes(range(size))
                end.send(make(DATA, data, (BEHIND, 33), (US, ME), **options))
                want = [(MESSAGE, 0, 0, BEHIND, 33, ME, data)]
                self.assertEqual(self.run_all(done=False), want)
                # It stays until the owner has used it, and so does its buffer.
                end.say(glink.DATA, end.number, 2, chunk(4, 0) + b"next")
                left = self.call("v")[0]
                self.assertEqual((self.event(), self.call("g", 1)[3], self.call("v")[0]), (*want, 0, left))
                self.assertEqual(end.returned, [])
                self.call("d", left)
                self.assertEqual((self.call("z"), self.call("z"), self.event()), ([1], [0], None))
                self.assertEqual((end.returned, end.heard()), ([1], []))
                end.returned.clear()
        self.assertEqual(self.state(), [0, 0, 0, 1])

    def test_confirmation(self):
        """The sender hears of it once the message was used, and only then has its buffer again."""
        end = self.connect()
        for make in (old, new):
            end.send(make(DATA, b"data", (BEHIND, 33), (US, ME), confirm=1))
            self.run_all(done=False)
            self.assertEqual(end.heard(), [])
            end.holds = True
            # No buffer for the confirmation, so it has to wait.
            self.assertEqual((self.send(b"x"), self.send(b"x"*64)), (SENT, SENT))
            self.assertEqual((self.call("z"), self.call("z"), end.returned), ([1], [0], []))
            self.assertEqual((self.run_all(), len(end.heard())), ([], 2))
            end.release()
            self.assertEqual(self.run_all(), [])
            self.assertEqual(end.heard(), [(RESUME, ME, BEHIND, 33, 0, control(RESUME, US, ME))])
            self.assertEqual((end.returned, self.run_all(), end.heard()), ([1], [], []))
            end.holds = False
            end.release()
            end.returned.clear()
            self.run_all()

    def test_many_confirmations(self):
        """Every buffer may wait for its confirmation at the same time."""
        end = self.connect(buffers=32, size=0x2000)
        end.holds = True
        self.assertEqual((self.send(b"x"), self.send(b"x"*64)), (SENT, SENT))
        for port in range(32):
            end.send(old(DATA, b"data", (FAR, 50 + port), (US, ME), confirm=1))
        self.assertEqual([e[4] for e in self.run_all()], list(range(50, 82)))
        self.assertEqual((end.credits, end.returned), ({}, []))
        # Without a sender nobody waits for one.
        end.send(old(NO_CLIENT, control(NO_CLIENT, FAR, 60)), number=33)
        end.heard()
        end.holds = False
        end.release()
        self.assertEqual(self.run_all(), [])
        self.assertEqual([p[3] for p in end.heard()], list(range(50, 82)))
        self.assertEqual((sorted(end.returned), len(end.credits)), (list(range(1, 33)), 32))

    def test_forgotten_confirmations(self):
        for body, source in ((control(NO_CLIENT, FAR, 50), FAR), (control(BYE), BEHIND), (control(BYE), FAR)):
            end = self.connect()
            end.holds = True
            self.send(b"x"), self.send(b"x"*64)
            for node in (FAR, BEHIND):
                for port in (50, 51):
                    end.send(old(DATA, b"data", (node, port), (US, ME), confirm=1))
            self.run_all()
            self.assertEqual(end.returned, [])
            end.heard()
            end.send(old(body[0], body, (source, CONTROL)))
            self.run_all()
            end.holds = False
            end.release()
            self.run_all()
            left = {(FAR, 50), (FAR, 51), (BEHIND, 50), (BEHIND, 51)}
            left -= {(FAR, 50)} if body[0] == NO_CLIENT else left if source == FAR else {(BEHIND, 50), (BEHIND, 51)}
            self.assertEqual({p[2:4] for p in end.heard()}, left)
            self.assertEqual(len(end.credits), 5)

    def test_parts(self):
        end = self.connect(size=0x2000)
        data = bytes(random.Random(1).randrange(256) for _ in range(RECEIVE - 32))
        packet = old(DATA, data[:200], (FAR, 33), (US, ME))
        for cuts in ((8,), (4, 100), (1, 2, 3), (231,), (0,), (232,)):
            end.send(packet, *cuts)
            self.assertEqual(self.run_all(), [(MESSAGE, 0, 0, FAR, 33, ME, data[:200])])
        # The longest one is larger than the ring.
        packet = old(DATA, data, (FAR, 33), (US, ME))
        self.assertEqual(len(packet), RECEIVE)
        number, size = min(end.credits), 0x1100
        end.used[number] = end.credits.pop(number)
        for i in range(0, RECEIVE, size):
            end.say(glink.MORE if i else glink.DATA, end.number, number,
                    chunk(size, RECEIVE - size - i) + packet[i:i + size])
            self.assertEqual(self.run_all(), [(MESSAGE, 0, 0, FAR, 33, ME, data)] if i + size == RECEIVE else [])
        self.assertEqual((len(end.credits), self.state()), (5, [0, 0, 0, 1]))

    def test_broken_parts(self):
        """A message that breaks the rules is dropped, but its buffer goes back and the next one arrives."""
        end = self.connect(bytes_=64)
        good = old(DATA, b"good", (FAR, 33), (US, ME))
        long = old(DATA, bytes(40), (FAR, 33), (US, ME))
        want = [(MESSAGE, 0, 0, FAR, 33, ME, b"good")]
        def part(command, number, size, left, data=b""):
            end.say(command, end.number, number, chunk(size, left) + data[:size].ljust(size, b"\0"))
        # Longer than its buffer, at once and in the second part
        for cuts in ((), (60,), (64,)):
            end.send(long, *cuts, number=1)
            end.send(good)
            self.assertEqual((self.run_all(), len(end.credits)), (want, 5))
        self.assertEqual(self.state(), [0, 0, 3, 1])
        # Another message in the middle
        end.used.update({1: end.credits.pop(1), 2: end.credits.pop(2)})
        part(glink.DATA, 1, 8, 28, good)
        part(glink.DATA, 2, 8, 28, good)
        part(glink.MORE, 1, 20, 8)
        part(glink.MORE, 2, 28, 0, good[8:])
        self.assertEqual((self.run_all(), sorted(end.used)), (want, [1]))
        part(glink.MORE, 1, 8, 0)
        self.assertEqual((self.run_all(), end.used, self.state()), ([], {}, [0, 0, 4, 1]))
        # It starts again in the middle.
        end.used[1] = end.credits.pop(1)
        part(glink.DATA, 1, 8, 28, bytes(8))
        part(glink.DATA, 1, 36, 0, good)
        self.assertEqual((self.run_all(), end.used), (want, {}))
        # Buffers that we never lent, and the end of nothing
        for number in (0, 6, 33, ONES):
            part(glink.DATA, number, 36, 0, good)
            part(glink.MORE, number, 36, 0, good)
        part(glink.MORE, 1, 36, 0, good)
        self.assertEqual((self.run_all(), self.state()), ([], [0, 0, 8, 1]))
        # One that waits for its confirmation
        end.holds = True
        self.send(b"x"), self.send(b"x"*64)
        end.send(old(DATA, b"good", (FAR, 33), (US, ME), confirm=1), number=1)
        part(glink.DATA, 1, 36, 0, good)
        self.assertEqual((self.run_all(), sorted(end.used), self.state()), (want, [1], [0, 0, 9, 1]))
        end.holds = False
        end.release()
        self.run_all()
        self.assertEqual((end.used, len(end.credits)), ({}, 5))

    def test_bad_packets(self):
        data = dict(body=b"data", source=(FAR, 33), target=(US, ME))
        service = NEW_SERVICE, 66, 1, FAR, 20
        bad = [b"", b"\1", bytes(36), b"\2" + old(DATA, **data)[1:], old(DATA, **data)[:28], new(DATA, **data)[:12],
               old(DATA, **data) + bytes(4), old(DATA, **data)[:-4], new(DATA, **data) + b"\0",
               old(DATA, b"", (FAR, 33), (US, ME)), new(DATA, b"", (FAR, 33), (US, ME)),
               old(DATA, **data, size=ONES), old(DATA, **data, size=5), old(DATA, **data, size=0),
               old(DATA, **data, size=0xfffffffd), new(DATA, **data, size=ONES), new(DATA, **data, options=b"\0"),
               # From or for somebody that it cannot be
               old(DATA, b"data", (US, 33), (US, ME)), old(DATA, b"data", (ONES, 33), (US, ME)),
               old(DATA, b"data", (FAR, 33), (BEHIND, ME)), old(DATA, b"data", (FAR, 33)),
               old(DATA, b"data", (FAR, 33), (US, 0xffff)), new(DATA, b"data", (FAR, 33)),
               old(DATA, b"data", (FAR, 33), (US, 0)),
               # Control packets
               old(HELLO, control(HELLO), target=(US, ME)), old(HELLO, control(BYE)), old(HELLO, b"\2\0\0"),
               old(0, control(0)[:0]), old(NO_NODE, control(NO_NODE, 0, US)), old(NO_NODE, control(NO_NODE)[:8]),
               old(NEW_SERVICE, control(*service)[:16]), old(NEW_SERVICE, control(NEW_SERVICE, 0, 1, FAR, 20)),
               old(NEW_SERVICE, control(NEW_SERVICE, 66, 1, FAR, 0)),
               old(NEW_SERVICE, control(NEW_SERVICE, 66, 1, US, 20)),
               old(NEW_SERVICE, control(NEW_SERVICE, 66, 1, ONES, 20)),
               old(NEW_SERVICE, control(NEW_SERVICE, 66, 1, FAR, CONTROL)),
               old(NEW_SERVICE, control(*service), (US, CONTROL)), old(NEW_SERVICE, control(*service), target=(US, 7)),
               old(NO_SERVICE, control(NO_SERVICE, 66, 1, FAR, 20)[:16]),
               old(NO_CLIENT, control(NO_CLIENT, FAR, 20)[:8]),
               old(NO_CLIENT, control(NO_CLIENT, FAR, 0)), old(RESUME, control(RESUME, FAR, 7)[:8]),
               old(RESUME, control(RESUME, FAR, 7), (FAR, 7), (BEHIND, ME))]
        end = self.connect()
        for count, packet in enumerate(bad, 1):
            with self.subTest(packet.hex()):
                end.send(packet, number=3)
                self.assertEqual(self.run_all(), [])
                self.assertEqual((self.state(), len(end.credits)), ([count, 0, 0, 1], 5))
        # Types that are for others or ask for nothing
        for kind in (0, EXIT, PING, LOOKUP, NO_LOOKUP, 12, 14, ONES):
            end.send(old(kind, control(kind)))
            self.assertEqual((self.run_all(), len(end.credits)), ([], 5))
        # An old port number for the protocol, and a packet with no more than it needs
        end.send(old(NO_CLIENT, control(NO_CLIENT, FAR, 20)[:12], target=(US, 0xffff)))
        self.assertEqual(self.run_all(), [(LEFT, 0, 0, FAR, 20, 0, b"")])
        self.announce(*service[1:3], 20)
        self.assertEqual((self.run_all()[0][0], self.state(), end.heard()), (FOUND, [len(bad), 0, 0, 1], []))

    # Messages from us

    def test_send(self):
        end = self.connect(sizes=(0x2000, 64, 128))
        for size in (1, 2, 3, 4, 5, 32, 33, 200, LIMIT - 1, LIMIT):
            data = bytes(1 + i % 255 for i in range(size))
            self.assertEqual(self.send(data, (BEHIND, 100 + size), 0x4002), SENT)
            self.run_all()
            self.assertEqual(end.heard(), [(DATA, 0x4002, BEHIND, 100 + size, 0, data)])
        for change in (dict(data=b""), dict(data=bytes(LIMIT + 1)), dict(source=0), dict(source=CONTROL),
                       dict(target=(FAR, 0)), dict(target=(FAR, CONTROL)), dict(target=(US, 7)),
                       dict(target=(ONES, 7))):
            self.assertEqual(self.send(**change), NEVER)
        # The smallest buffer that is large enough
        end.holds = True
        for size, number in ((1, 101), (1, 102), (1, 100)):
            self.assertEqual(self.send(bytes(size)), SENT)
            self.assertTrue(end.lent[number][1])
        self.assertEqual(self.send(), LATER)

    def test_buffers(self):
        """Without a buffer that is large enough nothing is sent, and another one is asked for once."""
        end = self.connect(sizes=(64,))
        data = b"once"*9
        for answer in ((glink.GRANTED, 0), None, (glink.GRANTED, 1)):
            for _ in range(3):
                self.assertEqual((self.send(data), self.run_all()), (LATER, []))
            self.assertEqual((end.wants, end.heard()), ([68], []))
            if answer:
                end.wants.clear()
                if answer[1]:
                    end.lend(67, 68)
                end.say(answer[0], end.number, answer[1])
                self.run_all()
        self.assertEqual((self.send(data), self.send(data)), (SENT, LATER))
        self.assertEqual([p[5] for p in end.heard()], [data])
        # Taken back for good, and one without a size
        end.say(glink.DONE, end.number, 100)
        end.say(glink.BUFFERS, end.number, 1, struct.pack("<II", 0, 7))
        self.run_all()
        self.assertEqual(self.send(b"x"), SENT)
        self.assertEqual(self.send(b"x"*37), LATER)

    def test_many_buffers(self):
        """The kit remembers 32 of them and never uses one that it has forgotten."""
        end = self.connect(sizes=(64, ))
        end.lend(*[64]*20)
        end.lend(*[64]*20)
        self.run_all()
        end.holds = True
        sent = 0
        while self.send(target=(FAR, 200 + sent)) == SENT:
            sent += 1
        self.assertEqual((sent, len(end.heard())), (32, 32))

    def test_flow(self):
        """Ten messages may wait at a port. The fifth one asks for a confirmation."""
        end = self.connect(sizes=(64,)*8)
        for round_ in range(2):
            for i in range(10):
                self.assertEqual(self.send(bytes([i])), SENT)
                self.run_all()
            self.assertEqual([(p[5][0], p[4]) for p in end.heard()], [(i, int(i == 4)) for i in range(10)])
            self.assertEqual((self.send(), self.run_all(), self.send(), end.heard()), (LATER, [], LATER, []))
            # Another port, another node and a control packet do not wait.
            for target in ((FAR, 8), (BEHIND, 7)):
                self.assertEqual(self.send(target=target), SENT)
            self.assertEqual((self.call("E", ME), self.run_all(), len(end.heard())), ([SENT], [], 3))
            for node, port in ((FAR, 9), (FAR, 8), (BEHIND, 7), (FAR, 7)):
                self.assertEqual(self.send(), LATER)
                end.send(old(RESUME, control(RESUME, node, port), (node, port), (US, ME)))
                self.assertEqual(self.run_all(), [])

    def test_flow_of_lost_ports(self):
        for make in (lambda: old(NO_SERVICE, control(NO_SERVICE, 66, 1, FAR, 7)),
                     lambda: old(NO_CLIENT, control(NO_CLIENT, FAR, 7))):
            end = self.connect(sizes=(64,)*8)
            self.announce(66, 1, 7)
            self.run_all()
            for i in range(11):
                self.assertEqual(self.send(), SENT if i < 10 else LATER)
                self.run_all()
            end.send(make())
            self.assertEqual(self.run_all()[0], (LOST, 66, 1, FAR, 7, 0, b""))
            self.assertEqual(self.send(), SENT)

    def test_many_flows(self):
        """More ports than the kit can count for. Those that wait for a confirmation keep their place."""
        end = self.connect(sizes=(64,)*8)
        def fill(port, count):
            for _ in range(count):
                self.assertEqual(self.send(target=(FAR, port)), SENT)
                self.run_all()
        fill(50, 10)
        for port in range(100, 140):
            fill(port, 2)
        self.assertEqual(self.send(target=(FAR, 50)), LATER)
        for port in range(100, 131):
            fill(port, 5)
        self.assertEqual((self.send(target=(FAR, 131)), self.run_all()), (LATER, []))
        end.send(old(RESUME, control(RESUME, FAR, 104), (FAR, 104), (US, ME)))
        self.run_all()
        fill(131, 1)

    def test_full_ring(self):
        """What finds no room in the ring is sent once there is some, and only once."""
        end = self.connect(offers=((14, 1, 30),), sizes=(64, 64, 64, 64))
        end.reads = False
        number = end.number
        filled = self.call("v")[1]
        self.call("w", glink.WAKE, 0, filled - 8 - 40, *bytes(filled - 8 - 40))
        end.before = end.cursor(1)
        self.assertEqual((self.call("v")[1], self.call("F", 0, 1)), (40, [1]))
        end.send(old(DATA, b"data", (FAR, 33), (US, ME), confirm=1))
        end.send(old(DATA, b"more", (FAR, 33), (US, ME)))
        self.assertEqual([e[6] for e in self.run_all()], [b"data", b"more"])
        # Only the buffer of the second message was returned, which needs 8 bytes.
        self.assertEqual((self.call("v")[1], self.send(), self.run_all(), self.call("E", 9)), (32, LATER, [], [LATER]))
        self.call("w", glink.WAKE, 0, 24, *bytes(24))
        end.send(old(DATA, b"last", (FAR, 33), (US, ME)))
        self.assertEqual(([e[6] for e in self.run_all()], self.call("v")[1]), ([b"last"], 0))
        # The other side reads again. It skips what fills the ring.
        end.cursor(0, end.before)
        end.reads = True
        self.assertEqual(self.run_all(), [])
        end.read()
        self.run_all()
        self.assertEqual(self.send(), SENT)
        self.assertEqual([p[0] for p in end.heard()], [RESUME, NEW_SERVICE, DATA])
        self.assertEqual((sorted(end.returned), len(end.credits), number), ([1, 2, 3], 5, 40))

    # Services of ours

    def test_offers(self):
        end = self.attach(offers=((14, 1, 30), (4096, 0, 31)))
        def told(kind, service, instance, port):
            return kind, CONTROL, FAR, CONTROL, 0, control(kind, service, instance, US, port)
        self.assertEqual((self.call("F", 0, 1), self.call("F", 2, 1)), ([1], [0]))
        self.open()
        self.run_all()
        # Nobody is told before the other side has said hello.
        self.assertEqual((end.heard(), self.call("E", 9)), ([hello()], [NEVER]))
        end.send(old(HELLO, control(HELLO)))
        self.run_all()
        self.assertEqual(end.heard(), [told(NEW_SERVICE, 14, 1, 30)])
        self.assertEqual((self.call("F", 0, 1), self.call("F", 1, 0), self.run_all(), end.heard()), ([1], [1], [], []))
        # A service that was away has to be missing for a moment.
        self.assertEqual((self.call("F", 0, 0), self.call("F", 0, 1), self.call("F", 1, 1)), ([1], [0], [1]))
        self.assertEqual(self.call("E", 30), [NEVER])
        self.run_all()
        self.assertEqual(end.heard(), [told(NO_SERVICE, 14, 1, 30), told(NEW_SERVICE, 4096, 0, 31)])
        for port, want in ((30, SENT), (31, NEVER), (ME, SENT), (0, NEVER), (CONTROL, NEVER)):
            self.assertEqual(self.call("E", port), [want])
            self.run_all()
            told_all = [(NO_CLIENT, port, FAR, CONTROL, 0, control(NO_CLIENT, US, port))]
            self.assertEqual(end.heard(), told_all if want == SENT else [])
        self.assertEqual((self.call("F", 0, 1), self.run_all(), end.heard()), ([1], [], [told(NEW_SERVICE, 14, 1, 30)]))

    # End of a connection

    def busy(self):
        """Something of everything is under way."""
        end = self.connect(offers=((14, 1, 30),), places=3)
        self.call("F", 0, 1)
        self.announce(66, 1, 7)
        self.announce(67, 1, 8, BEHIND)
        self.run_all()
        for _ in range(10):
            self.send()
            self.run_all()
        end.holds = True
        self.send(b"x", (FAR, 8)), self.send(b"x"*64, (FAR, 8))
        end.send(old(DATA, b"data", (FAR, 33), (US, ME), confirm=1))
        self.run_all()
        end.send(old(DATA, b"lost", (FAR, 33), (US, ME), confirm=1))
        self.assertEqual(len(self.run_all(done=False)), 1)
        self.assertEqual((self.send(), len(end.used)), (LATER, 2))
        return end

    def reopened(self, end, number):
        """The end of the old connection comes first, then the new one without anything of the old."""
        gone = [(LOST, 66, 1, FAR, 7, 0, b""), (LOST, 67, 1, BEHIND, 8, 0, b""), (DOWN, 0, 0, FAR, 0, 0, b"")]
        for event in gone:
            self.assertEqual((self.send(), self.call("E", 9), self.call("D", 66, 0)), (NEVER, [NEVER], []))
            self.assertEqual(self.event(), event)
        end.clear()
        end.holds = False
        end.number = number
        self.assertEqual((self.call("z"), self.event()), ([0], None))

    def start_again(self, end):
        end.lend(64, 64)
        self.assertEqual((self.run_all(), end.heard(), len(end.credits)), ([], [hello()], 5))
        end.send(old(HELLO, control(HELLO)))
        self.assertEqual(self.run_all(), [(UP, 0, 0, FAR, 0, 0, b"")])
        self.assertEqual(end.heard(), [(NEW_SERVICE, CONTROL, FAR, CONTROL, 0, control(NEW_SERVICE, 14, 1, US, 30))])
        self.assertEqual(self.send(), SENT)
        self.assertEqual([p[4:] for p in end.heard()], [(0, b"abcd")])

    def test_closed(self):
        end = self.busy()
        end.say(glink.CLOSE, end.number)
        self.assertEqual(self.call("g", 1)[0], glink.CLOSED)
        self.reopened(end, 50)
        self.assertEqual((self.send(), self.run_all()), (NEVER, []))
        end.name(50, "IPCRTR")
        end.say(glink.OPEN_SEEN, 2)
        self.start_again(end)

    def test_closed_and_opened(self):
        """Both happen before the owner asks what was lost."""
        end = self.busy()
        end.say(glink.CLOSE, end.number)
        end.name(50, "IPCRTR")
        end.say(glink.OPEN_SEEN, 2)
        self.assertEqual([self.call("g", 1)[0] for _ in range(2)], [glink.CLOSED, glink.OPENED])
        self.reopened(end, 50)
        self.start_again(end)

    def test_crash(self):
        """A processor that has crashed closes nothing. The owner says so and opens the link again."""
        end = self.busy()
        self.assertEqual(self.call("C"), [1])
        self.reopened(end, 40)
        self.assertEqual(self.call("H", *self.link), [1])
        end.name(40, "IPCRTR")
        end.say(glink.OPEN_SEEN, 2)
        self.start_again(end)

    def test_failed_link(self):
        for index, value in ((3, 0x1000), (0, ONES)):
            end = self.busy()
            end.cursor(index, value)
            self.assertEqual(self.call("g", 1), [glink.FAILED, 0, 0, 1])
            self.reopened(end, 40)
            self.assertEqual((self.send(), self.call("g", 1)[0]), (NEVER, glink.FAILED))

    def test_changing_record(self):
        """The other side changes a record after it was measured."""
        end = self.connect()
        end.send(old(DATA, b"data", (FAR, 33), (US, ME)))
        at = end.at + end.cursor(2) + 8
        plain, reads = end.device.read, []
        def read(offset):
            value = plain(offset)
            if offset == at and (reads.append(1) or len(reads) > 1):
                return 0x10000
            return value
        end.device.read = read
        self.assertEqual(self.call("g", 1), [glink.RECORD, 1, 56, 0])
        self.assertEqual((len(reads), self.call("g", 1)[0]), (2, glink.FAILED))
        self.assertEqual(self.event(), (DOWN, 0, 0, FAR, 0, 0, b""))

    # Everything together

    def test_random(self):
        """Each message arrives once and in order, whatever waits for whom."""
        for seed in range(3):
            dice = random.Random(seed)
            end = self.connect(sizes=(64, 64, 128), places=6, buffers=3)
            sent, arrived, theirs, ours = [], [], [], []
            services, known, waiting = {}, {}, None
            asked = owed = 0         # confirmations that we and the other side have to send
            for step in range(400):
                end.holds = dice.random() < .5
                end.reads = dice.random() < .8
                if end.reads:
                    end.read()
                action = dice.randrange(5)
                if owed and end.credits:
                    owed -= 1
                    end.send(old(RESUME, control(RESUME, FAR, 7), (FAR, 7), (US, ME)))
                elif action == 0 and end.credits:
                    theirs.append(struct.pack("<I", step)*dice.randrange(1, 5))
                    confirm = dice.randrange(2)
                    asked += confirm
                    end.send(dice.choice((old, new))(DATA, theirs[-1], (FAR, 33), (US, ME), confirm=confirm))
                elif action == 1 and end.credits:
                    port = dice.randrange(20, 26)
                    if services.pop(port, None):
                        end.send(old(NO_SERVICE, control(NO_SERVICE, 0, 0, FAR, port)))
                    else:
                        services[port] = step + 1
                        self.announce(step + 1, 0, port)
                elif action == 2:
                    # The same message until it was sent
                    waiting = waiting or struct.pack("<I", step)*dice.randrange(1, 20)
                    result = self.send(waiting)
                    self.assertNotEqual(result, NEVER)
                    if result == SENT:
                        sent.append(waiting)
                        waiting = None
                elif action == 3 and not end.holds and end.reads:
                    end.release()
                for event in self.run_all(done=dice.random() < .7):
                    if event[0] == MESSAGE:
                        ours.append(event[6])
                    elif event[0] == FOUND:
                        known[event[4]] = event[1]
                    else:
                        self.assertEqual((event[0], known.pop(event[4])), (LOST, event[1]))
                # One that was not used will be reported again.
                if self.event():
                    ours.pop()
                for kind, *_, confirm, body in end.heard():
                    if kind == DATA:
                        arrived.append(body)
                        owed += confirm
                    else:
                        self.assertEqual(kind, RESUME)
                        asked -= 1
            end.holds, end.reads = False, True
            for _ in range(3):
                end.read()
                end.release()
                ours += [e[6] for e in self.run_all() if e[0] == MESSAGE]
            kinds = [p[0] for p in end.packets]
            arrived += [p[5] for p in end.packets if p[0] == DATA]
            self.assertEqual((ours, arrived, asked), (theirs, sent, kinds.count(RESUME)))
            self.assertEqual((len(end.credits), self.state()), (3, [0, 0, 0, 1]))
            self.assertGreater(min(len(ours), len(arrived)), 20)


if __name__ == "__main__":
    unittest.main()
