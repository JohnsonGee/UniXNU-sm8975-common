# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Simulated service for sensors in the ADSP. It reads and writes the messages by itself."""
import struct

from bridge import Violation

SERVICE = 400
FINDER = 0xabababababababab, 0xabababababababab
STEADY, CHANGE, ONCE = range(3)
DESCRIBE, TURN_OFF, FIND, TURN_ON, TELL_CHANGES = 1, 10, 512, 513, 514
DESCRIPTION, ERROR, FOUND, SETTING, NEAR, SAMPLE = 128, 130, 768, 768, 769, 1025


def varint(value):
    out = bytearray()
    while value > 127:
        out.append(value & 127 | 128)
        value >>= 7
    return bytes(out) + bytes([value])


def field(number, value, kind=None):
    """int: number, bytes or str: with a length, float: 32 bits, or a struct format for a fixed size"""
    if kind:
        return varint(number << 3 | (1 if struct.calcsize(kind) == 8 else 5)) + struct.pack("<" + kind, value)
    if isinstance(value, float):
        return field(number, value, "f")
    if isinstance(value, str):
        value = value.encode()
    if isinstance(value, bytes):
        return varint(number << 3 | 2) + varint(len(value)) + value
    return varint(number << 3) + varint(value)


def fields(data):
    """[(number, kind, value)] of a message, or a Violation"""
    at, out = 0, []

    def take(count):
        nonlocal at
        if at + count > len(data):
            raise Violation("a field ends behind the message")
        at += count
        return data[at - count:at]

    def number():
        value = shift = 0
        while True:
            (byte,) = take(1)
            value |= (byte & 127) << shift
            shift += 7
            if byte < 128:
                return value
    while at < len(data):
        key = number()
        kind = key & 7
        value = number() if kind == 0 else take(number()) if kind == 2 else \
            int.from_bytes(take({1: 8, 5: 4}[kind]), "little")
        out.append((key >> 3, kind, value))
    return out


def record(data, **kinds):
    """The fields by name. kinds says name=(number, kind), every one is there once and nothing else."""
    found = fields(data)
    if [(number, kind) for number, kind, _ in found] != list(kinds.values()):
        raise Violation(f"unexpected fields {found}")
    return {name: value for name, (_, _, value) in zip(kinds, found)}


def qmi(kind, number, what, *parts):
    """A message with fields (number, data)"""
    body = b"".join(struct.pack("<BH", tag, len(data)) + data for tag, data in parts)
    return struct.pack("<BHHH", kind, number, what, len(body)) + body


def identifier(pair):
    return field(1, pair[0], "Q") + field(2, pair[1], "Q")


def event(what, ticks, payload=b""):
    return field(2, field(1, what, "I") + field(2, ticks, "Q") + field(3, payload))


def report(pair, *events, what=0x22):
    data = field(1, identifier(pair)) + b"".join(events)
    return qmi(4, 0, what, (1, struct.pack("<Q", 7)), (2, struct.pack("<H", len(data)) + data))


def trait(number, *values):
    """values: str, float, bool or int as in a description"""
    out = b""
    for value in values:
        if isinstance(value, bool):
            entry = field(5, int(value))
        elif isinstance(value, int):
            entry = field(4, value, "Q")
        else:
            entry = field(3, value) if isinstance(value, float) else field(2, value)
        out += field(1, entry)
    return field(1, field(1, number) + field(2, out))


class Sensor:
    def __init__(self, kind, pair, stream=STEADY, rates=(50.0, 100.0, 400.0), name="chip", vendor="maker", hardware=0):
        self.kind, self.pair, self.stream, self.rates = kind, pair, stream, rates
        self.name, self.vendor, self.hardware = name, vendor, hardware
        self.available = True
        self.rate = None       # while it is on
        self.state = None      # of a sensor for changes: ticks, payload
        self.watched = False   # somebody wants to hear of a new description

    def description(self):
        return b"".join((trait(0, self.name + "\0"), trait(1, self.vendor + "\0"), trait(2, self.kind + "\0"),
                         trait(3, self.available), trait(4, 0x20036), trait(6, *self.rates), trait(16, self.stream),
                         trait(18, self.hardware), trait(21, True)))


class Hub:
    """What the ADSP does with one connection. handle() returns the messages that follow a request."""

    def __init__(self, *sensors):
        self.sensors = list(sensors)
        self.lookups = []       # types that were asked for
        self.log = []           # (what, identifier)
        self.ticks = 1000
        self.number = 0
        self.refuse = {}        # what: how often a request is refused
        self.ignore = {}        # the same without an answer
        self.silent = set()     # requests that are answered but have no effect
        self.no_default = ()    # types without a default sensor

    def find(self, pair):
        return next((sensor for sensor in self.sensors if sensor.pair == pair), None)

    def found(self, kind, pairs=None):
        if pairs is None:
            pairs = [sensor.pair for sensor in self.sensors if sensor.kind == kind and sensor.available]
            pairs = pairs if kind in self.no_default else pairs[:1]
        return report(FINDER, event(FOUND, self.ticks, field(1, kind) + b"".join(
            field(2, identifier(pair)) for pair in pairs)))

    def describe(self, sensor):
        return report(sensor.pair, event(DESCRIPTION, self.ticks, sensor.description()))

    def handle(self, message):
        kind, number, what, size = struct.unpack_from("<BHHH", message)
        body = message[7:]
        if (kind, what, size) != (0, 0x20, len(body)):
            raise Violation("this is no request")
        if number == self.number:
            raise Violation("the number was used before")
        self.number = number
        (tag, length), body = struct.unpack_from("<BH", body), body[3:]
        data, rest = body[:length], body[length:]
        if tag != 1 or rest != b"\x10\1\0\1" or len(data) < 2 or struct.unpack_from("<H", data)[0] != len(data) - 2:
            raise Violation("wrong envelope")
        ask = record(data[2:], pair=(1, 2), what=(2, 5), config=(3, 2), request=(4, 2))
        pair = tuple(value for _, _, value in fields(ask["pair"]))
        if fields(ask["pair"]) != [(1, 1, pair[0]), (2, 1, pair[1])]:
            raise Violation("wrong identifier")
        if fields(ask["config"]) != [(1, 0, 1), (2, 0, 0)]:
            raise Violation("wrong processor or delivery")
        payload = record(ask["request"], payload=(2, 2))["payload"] if ask["request"] else b""
        what = ask["what"]
        self.log.append((what, pair))
        if self.ignore.get(what, 0):
            self.ignore[what] -= 1
            return []
        if self.refuse.get(what, 0):
            self.refuse[what] -= 1
            return [self.answer(number, 1)]
        return [self.answer(number)] + ([] if what in self.silent else self.act(pair, what, payload))

    def answer(self, number, error=0, fine=0):
        return qmi(2, number, 0x20, (2, struct.pack("<HH", error, error)), (0x10, struct.pack("<Q", 7)),
                   (0x11, struct.pack("<I", fine)))

    def act(self, pair, what, payload):
        if pair == FINDER:
            if what != FIND:
                raise Violation("only the finder finds")
            ask = record(payload, kind=(1, 2), later=(2, 0), one=(3, 0))
            kind = ask["kind"].decode()
            if (ask["later"], ask["one"]) not in ((1, 1), (1, int(kind not in self.no_default))):
                raise Violation("later sensors or the default one are not asked for")
            self.lookups.append(kind)
            return [self.found(kind, [] if ask["one"] and kind in self.no_default else None)]
        sensor = self.find(pair)
        if not sensor:
            raise Violation("there is no such sensor")
        if what == DESCRIBE:
            record(payload, updates=(2, 0))
            sensor.watched = True
            return [self.describe(sensor)]
        if what == TURN_OFF:
            if payload or sensor.rate is None:
                raise Violation("this sensor is off")
            sensor.rate = None
            return []
        if what != (TELL_CHANGES if sensor.stream == CHANGE else TURN_ON):
            raise Violation(f"request {what} for a sensor with stream {sensor.stream}")
        rate = 0.0
        if what == TURN_ON:
            (rate,) = struct.unpack("<f", struct.pack("<I", record(payload, rate=(1, 5))["rate"]))
            rate = min((r for r in sensor.rates if r >= rate), default=max(sensor.rates))
        elif payload:
            raise Violation("a sensor for changes has no rate")
        sensor.rate = rate
        out = [report(pair, event(SETTING, self.ticks, field(1, rate) + field(5, "NORMAL")))]
        if sensor.state:
            out.append(report(pair, event(NEAR if sensor.kind == "proximity" else SAMPLE, *sensor.state), what=0x21))
        return out

    def samples(self, sensor, *rows, packed=False, quality=3):
        """rows: (ticks, values). Small reports, as for a few samples"""
        if sensor.rate is None:
            raise Violation("the sensor is off")
        return report(sensor.pair, *(event(SAMPLE, ticks, self.values(values, packed, quality))
                                     for ticks, values in rows), what=0x21)

    @staticmethod
    def values(values, packed=False, quality=3):
        data = field(1, struct.pack(f"<{len(values)}f", *values)) if packed else \
            b"".join(field(1, float(value)) for value in values)
        return data + field(2, quality)

    @staticmethod
    def near(near, raw=0, quality=3):
        return field(1, near) + field(2, raw) + field(3, quality)
