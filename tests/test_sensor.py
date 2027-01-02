# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Find sensors with the kit and read them through a simulated service of the ADSP."""
import math
import random
import struct
import unittest

import sensor as hub
from bridge import Bridge
from sensor import CHANGE, FINDER, ONCE, STEADY, Hub, Sensor, event, field, identifier, report, trait

NOTHING, CHANGED, SAMPLES, FULL = range(4)
ACCEL, GYRO, LIGHT, PROXIMITY = range(4)
TYPES = "accel", "gyro", "ambient_light", "proximity"
LATE = 5000


def signed(value):
    return value - (1 << 64) if value >> 63 else value


def single(value):
    return struct.unpack("<f", struct.pack("<f", value))[0]


class SensorTest(Bridge):
    source = "ArtRemote/Qmi.c ArtSensor/Fields.c ArtSensor/Sensor.c"
    harness = "sensor.c"

    def setUp(self):
        self.now = 0
        self.accel = Sensor("accel", (1, 2), name="lsm", vendor="ST", hardware=3)
        self.gyro = Sensor("gyro", (3, 4))
        self.light = Sensor("ambient_light", (5, 6), CHANGE, rates=())
        self.near = Sensor("proximity", (7, 8), CHANGE, rates=())
        self.hub = self.start(Hub(self.accel, self.gyro, self.light, self.near))

    def open(self, *types, count=None):
        text = [byte for kind in types for byte in kind.encode() + b"\0"]
        return self.call("o", len(types) if count is None else count, len(types), *text)[0]

    def write(self):
        return bytes(self.call("w", self.now))

    def read(self, message, room=16):
        """(event, sensor, [(ticks, quality, values)])"""
        result, which, count, *rest = self.call("r", self.now, room, len(message), *message)
        rows = [rest[i:i + 7] for i in range(0, len(rest), 7)]
        self.assertEqual(len(rows), min(count, room))
        return result, which, [(row[0], row[2], [signed(v) for v in row[3:3 + row[1]]]) for row in rows]

    def info(self, which):
        *values, name, vendor = self.texts(self.call("i", which))
        return dict(zip(("ready", "running", "stream", "rate", "top", "hardware", "refused", "old", "errors",
                         "error", "name", "vendor"),
                        (*values, name, vendor)))

    @staticmethod
    def texts(row):
        text = bytes(row[10:]).split(b"\0")
        return *row[:10], text[0].decode(), text[1].decode()

    def pump(self, limit=50):
        """Carry all messages until there is nothing to do. Returns what was sent and the samples."""
        begin, samples = len(self.hub.log), []
        for _ in range(limit):
            message = self.write()
            if not message:
                return self.hub.log[begin:], samples
            self.call("x", self.now)
            for reply in self.hub.handle(message):
                result, which, rows = self.read(reply)
                samples += [(which, *row) for row in rows]
        self.fail("the kit does not come to an end")

    def connect(self, *types):
        self.assertEqual(self.open(*(types or TYPES)), 1)
        self.call("c")
        return self.pump()

    def set(self, which, rate):
        self.assertEqual(self.call("s", which, rate), [1])

    def errors(self):
        return tuple(self.call("e"))

    def test_discovery(self):
        self.assertEqual(self.open(*TYPES), 1)
        self.assertEqual(self.write(), b"")  # not connected
        sent, samples = self.connect()
        self.assertEqual(sorted(sent), sorted([(512, FINDER)]*4 + [(1, s.pair) for s in self.hub.sensors]))
        self.assertEqual((sorted(self.hub.lookups), samples), (sorted(TYPES), []))
        self.assertEqual(self.info(ACCEL), {
            "ready": 1, "running": 0, "stream": STEADY, "rate": 0, "top": 400000, "hardware": 3, "refused": 0, "old": 0,
            "errors": 0, "error": 0, "name": "lsm", "vendor": "ST"})
        self.assertEqual([self.info(which)["stream"] for which in range(4)], [STEADY, STEADY, CHANGE, CHANGE])
        self.now = 10**9
        self.assertEqual(self.pump(), ([], []))
        self.assertEqual(self.errors(), (0, 0))

    def test_samples(self):
        self.connect()
        self.set(ACCEL, 100000)
        self.assertEqual(self.pump()[0], [(513, (1, 2))])
        self.assertEqual(self.accel.rate, 100.0)
        info = self.info(ACCEL)
        self.assertEqual((info["running"], info["rate"]), (1, 100000))
        rows = [(2000 + i, (0.5*i, -9.80665, 1e-3)) for i in range(5)]
        for packed in False, True:
            message = self.hub.samples(self.accel, *((ticks + 100*packed, values) for ticks, values in rows), packed=packed)
            self.assertEqual(self.read(message), (SAMPLES, ACCEL, [
                (ticks + 100*packed, 3, [micro(single(v)) for v in values]) for ticks, values in rows]))

    def test_state(self):
        """A sensor for changes tells its state when it is turned on, also for the second time."""
        self.near.state = 500, Hub.near(1, 77)
        self.light.state = 600, Hub.values((120.5, 33.0))
        self.connect()
        self.set(PROXIMITY, 1)
        self.set(LIGHT, 1)
        sent, samples = self.pump()
        self.assertEqual(sorted(sent), [(514, (5, 6)), (514, (7, 8))])
        self.assertEqual(sorted(samples), [(LIGHT, 600, 3, [120500000, 33000000]),
                                           (PROXIMITY, 500, 3, [1000000, 77000000])])
        self.set(PROXIMITY, 5)  # the rate does not matter
        self.assertEqual(self.pump(), ([], []))
        self.set(PROXIMITY, 0)
        self.set(PROXIMITY, 1)
        sent, samples = self.pump()
        self.assertEqual(sent, [(10, (7, 8)), (514, (7, 8))])
        self.assertEqual(samples, [(PROXIMITY, 500, 3, [1000000, 77000000])])

    def test_state_keeps_time(self):
        """A state is never lost, but its time does not go back. Measurements from the past are dropped."""
        self.connect()
        for which, rate in (PROXIMITY, 1), (ACCEL, 100000):
            self.set(which, rate)
        self.pump()
        near = lambda ticks, state: report((7, 8), event(hub.NEAR, ticks, Hub.near(state)))
        self.assertEqual(self.read(near(900, 1)), (SAMPLES, PROXIMITY, [(900, 3, [1000000, 0])]))
        self.assertEqual(self.read(near(800, 0)), (SAMPLES, PROXIMITY, [(900, 3, [0, 0])]))
        self.assertEqual(self.read(near(900, 1)), (SAMPLES, PROXIMITY, [(900, 3, [1000000, 0])]))
        rows = [(50, (1, 1, 1)), (50, (2, 2, 2)), (49, (3, 3, 3)), (51, (4, 4, 4))]
        result, _, samples = self.read(self.hub.samples(self.accel, *rows))
        self.assertEqual((result, [row[0] for row in samples]), (SAMPLES, [50, 51]))
        result, _, samples = self.read(self.hub.samples(self.accel, (51, (5, 5, 5)), (20, (6, 6, 6))))
        self.assertEqual((result, samples), (NOTHING, []))
        self.assertEqual((self.info(ACCEL)["old"], self.info(PROXIMITY)["old"]), (4, 1))

    def test_room(self):
        """A message is used as a whole or not at all."""
        self.connect()
        self.set(ACCEL, 100000)
        self.pump()
        before = self.info(ACCEL)
        message = self.hub.samples(self.accel, *((100 + i, (i, i, i)) for i in range(5)))
        for room in range(5):
            self.assertEqual(self.read(message, room)[0], FULL)
        self.assertEqual(self.info(ACCEL), before)
        result, which, samples = self.read(message, 5)
        self.assertEqual((result, which, [row[0] for row in samples]), (SAMPLES, ACCEL, [100, 101, 102, 103, 104]))
        self.assertEqual(self.read(message, 5)[0], NOTHING)  # not twice

    def test_rate(self):
        self.connect()
        self.set(GYRO, 50000)
        self.pump()
        self.set(GYRO, 50000)
        self.assertEqual(self.pump()[0], [])
        self.set(GYRO, 400000)
        self.assertEqual(self.pump()[0], [(513, (3, 4))])
        self.assertEqual((self.gyro.rate, self.info(GYRO)["rate"]), (400.0, 400000))
        self.set(GYRO, 0)
        self.assertEqual(self.info(GYRO)["running"], 0)
        late = self.hub.samples(self.gyro, (10, (1, 1, 1)))
        self.assertEqual(self.read(late)[0], NOTHING)
        self.assertEqual(self.pump()[0], [(10, (3, 4))])
        self.assertEqual((self.gyro.rate, self.read(late)[0], self.info(GYRO)["running"]), (None, NOTHING, 0))

    def test_stop_during_start(self):
        self.connect()
        self.set(ACCEL, 100000)
        message = self.write()
        self.call("x", self.now)
        replies = self.hub.handle(message)
        self.set(ACCEL, 0)
        for reply in replies + [self.hub.samples(self.accel, (10, (1, 1, 1)))]:
            self.assertEqual(self.read(reply)[2], [])
        self.assertEqual((self.info(ACCEL)["running"], self.pump()[0]), (0, [(10, (1, 2))]))
        # And once more before anything was sent
        self.set(ACCEL, 100000)
        self.set(ACCEL, 0)
        self.assertEqual((self.pump()[0], self.accel.rate), ([], None))

    def test_later_sensor(self):
        """The sensors appear when the ADSP has read their settings, which can take a while."""
        late = self.hub.sensors.pop(0)
        self.connect()
        self.set(ACCEL, 100000)
        self.assertEqual(self.info(ACCEL)["ready"], 0)
        self.now = 10**6
        self.assertEqual(self.pump()[0], [])
        self.hub.sensors.append(late)
        self.assertEqual(self.read(self.hub.found("accel"))[:2], (CHANGED, ACCEL))
        self.assertEqual(self.pump()[0], [(1, (1, 2)), (513, (1, 2))])
        self.assertEqual((self.info(ACCEL)["running"], self.read(self.hub.found("accel"))[0]), (1, NOTHING))

    def test_identifiers(self):
        """One identifier belongs to one sensor."""
        self.hub.sensors = []
        self.connect()
        found = self.hub.found
        self.assertEqual(self.read(found("accel", [FINDER, (0, 0), (1, 2), (1, 2), (9, 9)]))[:2], (CHANGED, ACCEL))
        self.assertEqual(self.info(ACCEL)["refused"], 3)
        self.assertEqual(self.read(found("gyro", [(1, 2)]))[0], NOTHING)
        self.assertEqual(self.info(GYRO)["refused"], 1)
        self.assertEqual(self.read(found("gyro", [(1, 2), (3, 4)]))[:2], (CHANGED, GYRO))
        self.hub.sensors = [self.accel, self.gyro]
        self.assertEqual(sorted(self.pump()[0]), [(1, (1, 2)), (1, (3, 4))])
        self.assertEqual(self.read(found("hinge", [(5, 5)]))[0], NOTHING)
        self.assertEqual(self.read(found("acce", [(5, 5)]))[0], NOTHING)
        self.assertEqual(self.read(found("accelerate", [(5, 5)]))[0], NOTHING)
        self.assertEqual(self.errors(), (0, 3))

    def test_other_default(self):
        """Another sensor becomes the default one while the first one runs."""
        self.connect()
        self.set(ACCEL, 100000)
        self.pump()
        other = Sensor("accel", (11, 12), name="bmi")
        self.hub.sensors.append(other)
        self.assertEqual(self.read(self.hub.found("accel", [(11, 12)]))[:2], (CHANGED, ACCEL))
        self.assertEqual(self.read(self.hub.samples(self.accel, (10, (1, 1, 1))))[0], NOTHING)
        self.assertEqual(self.pump()[0], [(10, (1, 2)), (1, (11, 12)), (513, (11, 12))])
        self.assertEqual((self.accel.rate, other.rate, self.info(ACCEL)["name"]), (None, 100.0, "bmi"))

    def test_any(self):
        """Two chips offer a type and neither is the default. The first one stays until it is gone."""
        first, second = Sensor("light_back", (11, 12), name="one"), Sensor("light_back", (13, 14), name="two")
        self.hub.sensors += first, second
        self.hub.no_default = "light_back",
        for wanted in False, True:
            self.assertEqual(self.open("accel", "light_back"), 1)
            self.assertEqual(self.call("a", 1) if wanted else [1], [1])
            self.assertEqual(self.call("a", 2), [0])
            self.set(1, 50000)
            self.call("c")
            self.pump()
            self.assertEqual((self.info(1)["ready"], self.info(1)["name"]), (1, "one") if wanted else (0, ""))
        self.assertEqual((self.call("a", 0), first.rate, second.rate), ([0], 50.0, None))
        self.assertEqual(self.read(self.hub.found("light_back", [(13, 14)]))[0], NOTHING)
        self.assertEqual((self.pump()[0], self.errors()), ([], (0, 0)))
        first.available = False
        self.read(self.hub.describe(first))
        self.assertEqual(self.info(1)["ready"], 0)
        self.assertEqual(self.read(self.hub.found("light_back"))[:2], (CHANGED, 1))
        self.pump()
        self.assertEqual((self.info(1)["name"], first.rate, second.rate), ("two", None, 50.0))

    def test_unavailable(self):
        self.connect()
        self.set(ACCEL, 100000)
        self.pump()
        self.accel.available = False
        self.assertEqual(self.read(self.hub.describe(self.accel))[:2], (CHANGED, ACCEL))
        self.assertEqual((self.info(ACCEL)["ready"], self.info(ACCEL)["running"]), (0, 0))
        self.assertEqual(self.pump()[0], [])
        self.accel.available = True
        self.read(self.hub.describe(self.accel))
        self.assertEqual((self.pump()[0], self.info(ACCEL)["running"]), ([(513, (1, 2))], 1))
        # And then it is gone from the list, too.
        self.assertEqual(self.read(self.hub.found("accel", []))[:2], (CHANGED, ACCEL))
        self.assertEqual((self.info(ACCEL)["ready"], self.pump()[0]), (0, []))
        self.read(self.hub.found("accel"))
        self.assertEqual(self.pump()[0], [(1, (1, 2)), (513, (1, 2))])

    def test_once(self):
        self.accel.stream = ONCE
        self.connect()
        self.set(ACCEL, 100000)
        self.now = 10**6
        self.assertEqual((self.pump()[0], self.info(ACCEL)["running"]), ([], 0))

    def test_reconnect(self):
        """Nothing of the old connection counts, and what was wanted starts again. Time goes on."""
        self.connect()
        self.set(ACCEL, 100000)
        self.pump()
        old = self.hub.samples(self.accel, (5000, (1, 1, 1)))
        self.assertEqual(self.read(old)[0], SAMPLES)
        self.call("d")
        self.assertEqual((self.write(), self.read(old)[0], self.info(ACCEL)["ready"]), (b"", NOTHING, 0))
        self.hub = Hub(Sensor("gyro", (1, 2)), Sensor("accel", (21, 22)))  # the same number for something else
        self.hub.number = None
        self.call("c")
        self.assertEqual(self.read(old)[0], NOTHING)
        sent, _ = self.pump()
        self.assertEqual(sent.count((513, (21, 22))), 1)
        self.assertEqual([what for what, _ in sent].count(513), 1)
        new = self.hub.sensors[1]
        self.assertEqual(self.read(self.hub.samples(new, (4999, (1, 1, 1))))[0], NOTHING)
        self.assertEqual(self.read(self.hub.samples(new, (5001, (1, 1, 1))))[0], SAMPLES)

    def test_patience(self):
        """A request without an answer is repeated after five seconds, and nothing else is sent before."""
        for what in 512, 1, 513, 10:
            for way in "ignore", "refuse", "silent":
                if what == 10 and way != "ignore" or (what, way) == (512, "silent"):
                    continue
                with self.subTest(what, way=way):
                    self.setUp()
                    self.hub.sensors = [self.accel]
                    self.assertEqual(self.open("accel"), 1)
                    self.call("c")
                    if what == 10:
                        self.set(ACCEL, 100000)
                        self.pump()
                    self.set(ACCEL, 0 if what == 10 else 100000)
                    if way == "silent":
                        self.hub.silent = {what}
                    else:
                        setattr(self.hub, way, {what: 2})
                    for _ in range(2):
                        self.assertEqual(self.pump()[0][-1][0], what)
                        self.now += LATE - 1
                        self.assertEqual(self.pump()[0], [])
                        self.now += 1
                    self.hub.silent = set()
                    self.assertEqual(self.pump()[0][0][0], what)
                    self.assertEqual(self.accel.rate, None if what == 10 else 100.0)

    def test_refused_stop(self):
        """A sensor that is gone cannot be turned off."""
        self.connect("accel")
        self.set(ACCEL, 100000)
        self.pump()
        self.set(ACCEL, 0)
        self.hub.refuse = {10: 1}
        self.assertEqual(self.pump()[0], [(10, (1, 2))])
        self.now += LATE
        self.assertEqual(self.pump()[0], [])

    def test_errors(self):
        """A sensor says why it does not start. The request comes again later."""
        self.connect("accel")
        self.hub.silent = {513}
        self.set(ACCEL, 100000)
        self.assertEqual(self.pump()[0], [(513, (1, 2))])
        for count, code in enumerate((6, 1, 7), 1):
            told = self.read(report((1, 2), event(hub.ERROR, 1, field(1, code))))
            self.assertEqual(told, (CHANGED, ACCEL, []))
            row = self.info(ACCEL)
            self.assertEqual((row["errors"], row["error"], row["running"]), (count, code, 0))
        self.assertEqual(self.read(report((1, 2), event(hub.ERROR, 1, b"\x08"))), (NOTHING, ACCEL, []))  # cut off
        self.assertEqual((self.errors(), self.info(ACCEL)["errors"], self.pump()[0]), ((1, 0), 3, []))
        self.hub.silent = set()
        self.now += LATE
        self.assertEqual((self.pump()[0], self.info(ACCEL)["running"]), ([(513, (1, 2))], 1))

    def test_answers(self):
        """Only the response to the last request counts, and it can say no in two ways."""
        self.assertEqual(self.open("accel"), 1)
        self.call("c")
        first = self.write()
        self.assertEqual(self.write(), first)  # until it was sent
        self.call("x", self.now)
        self.call("x", self.now)
        number = struct.unpack_from("<H", first, 1)[0]
        for answer in self.hub.answer(number + 1), self.hub.answer(number - 1):
            self.assertEqual((self.read(answer)[0], self.write()), (NOTHING, b""))
        self.read(self.hub.answer(number, fine=3))
        self.assertEqual((self.write(), self.errors()), (b"", (0, 2)))
        self.now += LATE
        again = self.write()
        self.assertEqual((again[3:], struct.unpack_from("<H", again, 1)[0]), (first[3:], number + 1))

    def test_quality(self):
        self.connect()
        self.set(ACCEL, 100000)
        self.pump()
        self.assertEqual(self.read(self.hub.samples(self.accel, (10, (1, 2, 3)), quality=0))[2],
                         [(10, 0, [1000000, 2000000, 3000000])])
        for ticks, bad in (11, math.nan), (12, math.inf), (13, -math.inf):
            self.assertEqual(self.read(self.hub.samples(self.accel, (ticks, (1, bad, 3))))[2],
                             [(ticks, 0, [1000000, 0, 3000000])])
        # More values than there is room for
        self.assertEqual(self.read(self.hub.samples(self.accel, (5000, range(9))))[2],
                         [(5000, 3, [0, 1000000, 2000000, 3000000])])

    def test_broken(self):
        """A message that is wrong anywhere changes nothing."""
        self.connect()
        self.set(ACCEL, 100000)
        self.pump()
        good = event(hub.SAMPLE, 10, Hub.values((1, 2, 3)))
        before = self.info(ACCEL)
        cases = {
            "values without a place": good + event(hub.SAMPLE, 11, field(2, 3)),
            "half a float": good + event(hub.SAMPLE, 11, field(1, b"12345") + field(2, 3)),
            "cut value": good + event(hub.SAMPLE, 11, field(1, 1.0)[:-1]),
            "no time": good + field(2, field(1, hub.SAMPLE, "I") + field(3, b"")),
            "no kind": good + field(2, field(2, 11, "Q") + field(3, b"")),
            "no payload": good + field(2, field(1, hub.SAMPLE, "I") + field(2, 11, "Q")),
            "group": good + b"\x1b",
            "field zero": good + b"\x00\x00",
            "endless number": good + b"\x18" + b"\xff"*10,
            "cut number": good + b"\x18\x80",
            "length behind the end": good + b"\x1a\x7f",
            "huge length": good + b"\x1a\xff\xff\xff\xff\xff\xff\xff\xff\xff\x01",
            "other type": good + event(hub.DESCRIPTION, 11, trait(2, "gyro")),
            "cut description": good + event(hub.DESCRIPTION, 11, trait(0, "name")[:-1]),
            "cut trait": good + event(hub.DESCRIPTION, 11, field(1, field(2, field(1, b"\x15")))),
            "cut setting": good + event(hub.SETTING, 11, b"\x0d\x00"),
        }
        for index, (name, events) in enumerate(cases.items()):
            with self.subTest(name):
                self.assertEqual(self.read(report((1, 2), events))[0], NOTHING)
                self.assertEqual((self.errors(), self.info(ACCEL)), ((index + 1, 0), before))
        self.assertEqual(self.read(report((1, 2), good))[0], SAMPLES)
        for name, message in {
            "no identifier": hub.qmi(4, 0, 0x22, (1, bytes(8)), (2, struct.pack("<H", len(good)) + good)),
            "half an identifier": hub.qmi(4, 0, 0x22, (2, b"\x0b\0" + field(1, field(1, 1, "Q")))),
            "no data": hub.qmi(4, 0, 0x22, (1, bytes(8))),
            "empty data": hub.qmi(4, 0, 0x22, (2, b"")),
            "other length": hub.qmi(4, 0, 0x22, (2, b"\x05\0" + good)),
            "second identifier": report(FINDER, event(hub.FOUND, 1, field(1, "gyro") + field(2, identifier((1, 9)))),
                                        event(hub.FOUND, 1, field(1, "gyro") + field(2, field(1, 1, "Q")))),
            "cut list": report(FINDER, event(hub.FOUND, 1, field(1, "gyro") + b"\x12")),
        }.items():
            with self.subTest(name):
                count = self.errors()[0]
                self.assertEqual((self.read(message)[0], self.errors()[0]), (NOTHING, count + 1))
        self.assertEqual(self.info(GYRO)["ready"], 1)

    def test_envelope(self):
        """Headers and fields that do not fit, unknown messages, and the zeros that QRTR adds."""
        self.connect()
        self.set(ACCEL, 100000)
        self.pump()
        good = self.hub.samples(self.accel, (10, (1, 2, 3)))
        bad = [good[:size] for size in range(len(good))]
        bad += [good + bytes(4), b"\1" + good[1:], good[:7] + b"\1\xff\xff" + good[10:]]
        for index, message in enumerate(bad):
            self.assertEqual((self.read(message)[0], self.errors()), (NOTHING, (index + 1, 0)))
        self.assertEqual(self.read(good + bytes(3))[0], SAMPLES)
        strays = [hub.qmi(4, 0, 0x23), hub.qmi(0, 0, 0x22), hub.qmi(2, 0, 0x21), self.hub.answer(1),
                  report((9, 9), event(hub.SAMPLE, 1, Hub.values((1,)))),
                  report((1, 2), event(hub.ERROR + 1, 1, field(1, 5))), report(FINDER, event(hub.ERROR, 1))]
        for index, message in enumerate(strays):
            self.assertEqual((self.read(message)[0], self.errors()), (NOTHING, (len(bad), index + 1)))

    def test_noise(self):
        """Changed bytes never do more than lose a message."""
        self.connect()
        self.set(ACCEL, 100000)
        self.pump()
        messages = [self.hub.samples(self.accel, (10, (1, 2, 3)), (11, (1, 2, 3)), packed=True), self.hub.found("gyro"),
                    self.hub.describe(self.accel), self.hub.answer(3)]
        choose = random.Random(8975)
        for _ in range(1500):
            message = bytearray(choose.choice(messages))
            for _ in range(choose.randint(1, 4)):
                message[choose.randrange(len(message))] = choose.randrange(256)
            self.assertLessEqual(len(self.read(bytes(message))[2]), 2)

    def test_floats(self):
        choose = random.Random(1)
        values = [0.0, 1.0, -1.0, 5e-7, 4.9e-7, 1e-30, 1e-45, 9.80665, 123456.789, 16777216.5, 4e12, -4e12, 3e38]
        values += [choose.uniform(-100, 100) for _ in range(200)] + [10**choose.uniform(-8, 12) for _ in range(200)]
        for value in map(single, values):
            bits = struct.unpack("<I", struct.pack("<f", value))[0]
            exact = micro(value)
            ok, got = self.call("f", bits)
            self.assertEqual((ok, signed(got)), (1, max(min(exact, 1 << 62), -(1 << 62))), value)
        for bits in 0x7f800000, 0xff800000, 0x7fc00000:
            self.assertEqual(self.call("f", bits)[0], 0)
        for rate in [0, 1, 999, 1000, 12500, 50000, 400000, 16777217, 2**32 - 1] + [choose.randrange(10**8) for _ in range(300)]:
            self.assertEqual(self.call("g", rate), [struct.unpack("<I", struct.pack("<f", rate/1000))[0]], rate)

    def test_arguments(self):
        self.assertEqual(self.open("a"*32), 1)
        self.call("n")
        for types in (), ("",), ("a"*33,), ("accel", "gyro", "accel"), tuple("abcdefghi"):
            self.assertEqual(self.open(*types), 0, types)
        self.assertEqual(self.open(*"abcdefgh"), 1)
        self.assertEqual(self.open("accel", "acce"), 1)
        self.assertEqual(self.call("s", 2, 1), [0])

    def test_long_name(self):
        """The longest request fits, and long texts are cut."""
        kind = "a"*32
        self.hub.sensors = [Sensor(kind, (1, 2), name="n"*50, vendor="v"*31)]
        self.assertEqual(self.connect(kind)[0], [(512, FINDER), (1, (1, 2))])
        self.assertEqual((self.info(0)["name"], self.info(0)["vendor"]), ("n"*31, "v"*31))


def micro(value):
    """Millionths of a float without an error of the calculation, halves away from zero"""
    top, bottom = value.as_integer_ratio()
    top *= 10**6
    return (2*abs(top) + bottom)//(2*bottom)*(-1 if top < 0 else 1)


if __name__ == "__main__":
    unittest.main()
