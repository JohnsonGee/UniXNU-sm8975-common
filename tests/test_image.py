# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Compare the firmware image parser of the kit with a separate model on synthetic images."""
import random
import struct
import unittest

from bridge import Bridge

MEMORY, ROOM = 0xa1400000, 0x40000
HEADERS, HASH, MOVABLE = 7 << 24, 2 << 24, 1 << 27
NULL, LOAD = 0, 1


def segment(kind, offset, address, size, total, flags):
    return [kind, offset, address ^ 0x50000000, address, size, total, flags, 0x1000]


def parts(movable=True, base=MEMORY, count=3):
    """The table of an image like those of the vendor: headers, code and data, then hashes."""
    flag = MOVABLE if movable else 0
    table = [segment(NULL, 0, 0, 0, 0, HEADERS)]
    table += [segment(LOAD, 0x1000*i + 0x1000, base + 0x2000*i, 0x80 + i, 0x1800, flag | 5) for i in range(count)]
    table.append(segment(LOAD, 0x9000, base + 0x2000*count, 0, 0x3000, flag | 6))
    table.append(segment(NULL, 0x9000, 0, 0x50, 0x50, HASH))
    table[0][4] = 52 + 32*len(table)
    return table


def header(table, **changes):
    values = dict(magic=b"\x7fELF\1\1\1", type=2, machine=164, version=1, entry=MEMORY, phoff=52, shoff=0, flags=0,
                  ehsize=52, phentsize=32, phnum=len(table), shentsize=0, shnum=0, shstrndx=0)
    values.update(changes)
    return struct.pack("<16sHHIIIIIHHHHHH", *values.values()) + b"".join(struct.pack("<8I", *s) for s in table)


def hashes(table):
    """They begin like one more entry of the table, which nobody may use."""
    data = struct.pack("<8I", *segment(LOAD, 0, MEMORY, 1, 1, 0)) + bytes(0xc0 + i % 50 for i in range(0x30))
    return data[:table[-1][4]]


def mdt(table, **changes):
    return header(table, **changes) + hashes(table)


def mbn(table, **changes):
    """One file with every segment at its offset."""
    data = bytearray(header(table, **changes))
    for index, s in enumerate(table[1:], 1):
        data.extend(bytes(max(0, s[1] + s[4] - len(data))))
        data[s[1]:s[1] + s[4]] = hashes(table) if index == len(table) - 1 else bytes([index])*s[4]
    return bytes(data)


def model(data, memory, room):
    """The result of the kit as a list, in terms of the whole table."""
    if len(data) < 52 or data[:6] != b"\x7fELF\1\1":
        return [0]
    table_at, = struct.unpack_from("<I", data, 28)
    entry, count = struct.unpack_from("<HH", data, 42)
    if (table_at, entry) != (52, 32) or not count or len(data) < 52 + 32*count:
        return [0]
    table = list(struct.iter_unpack("<8I", data[52:52 + 32*count]))
    head = table[0][4]
    if table[0][0] == LOAD or not 52 + 32*count <= head <= len(data):
        return [0]
    found = [s for s in table[1:] if s[6] >> 24 & 7 == 2]
    if not found or not found[0][4]:
        return [0]
    length = found[0][4]
    at = head if head + length == len(data) else found[0][1]
    metadata = data[:head] + data[at:at + length]
    if len(metadata) != head + length:
        return [0]
    loaded = {i: s for i, s in enumerate(table) if s[0] == LOAD and s[6] >> 24 & 7 != 2 and s[5]}
    if not loaded or any(s[4] > s[5] for s in loaded.values()):
        return [0]
    movable = any(s[6] & MOVABLE for s in loaded.values())
    base = min(s[3] for s in loaded.values()) if movable else memory
    end = max(s[3] + s[5] for s in loaded.values()) + 4095 & ~4095
    if base & 4095 or memory & 4095 or base >> 32 or end - base > min(room, 2**32 - 1):
        return [0]
    if any(s[3] < base for s in loaded.values()):
        return [0]
    split = any(s[4] and s[1] + s[4] > len(data) for s in table)
    result = [1, int(movable), int(split), end - base, len(metadata), *metadata]
    for i, s in loaded.items():
        result += [i, 0 if split else s[1], s[3] - base, s[4], s[5]]
    return result


class ImageTest(Bridge):
    source, harness = "ArtCore/Image.c", "image.c"

    def setUp(self):
        self.start(None)

    def check(self, data, memory=MEMORY, room=ROOM, valid=None):
        result = self.call("i", len(data), *data, memory, room)
        self.assertEqual(result, model(data, memory, room))
        if valid is not None:
            self.assertEqual(result[0], int(valid))
        return result

    def test_split(self):
        table = parts()
        result = self.check(mdt(table), valid=True)
        self.assertEqual(result[:5], [1, 1, 1, 0x9000, len(mdt(table))])
        self.assertEqual(bytes(result[5:5 + result[4]]), mdt(table))
        self.assertEqual(result[5 + result[4]:], [1, 0, 0, 0x80, 0x1800, 2, 0, 0x2000, 0x81, 0x1800,
                                                  3, 0, 0x4000, 0x82, 0x1800, 4, 0, 0x6000, 0, 0x3000])

    def test_single_file(self):
        table = parts()
        result = self.check(mbn(table), valid=True)
        self.assertEqual(result[:5], [1, 1, 0, 0x9000, len(mdt(table))])
        self.assertEqual(bytes(result[5:5 + result[4]]), mdt(table))
        self.assertEqual(result[5 + result[4]:][:10], [1, 0x1000, 0, 0x80, 0x1800, 2, 0x2000, 0x2000, 0x81, 0x1800])
        # Any part outside the file means that there are more files.
        table[0][1] = len(mbn(parts()))
        self.assertEqual(self.check(mbn(table), valid=True)[2], 1)

    def test_place(self):
        """An image with a fixed place keeps it. Any other goes to the start of the memory."""
        for base in (MEMORY, MEMORY + 0x5000, 0x1000, 0, 0xffff0000):
            self.check(mdt(parts(True, base)), valid=True)
            inside = MEMORY <= base <= MEMORY + ROOM
            result = self.check(mdt(parts(False, base)), valid=inside)
            if inside:
                self.assertEqual(result[3], base - MEMORY + 0x9000)
        self.check(mdt(parts(False, MEMORY - 0x1000)), valid=False)
        for room, valid in ((0x9000, True), (0x8fff, False), (0, False), (2**64 - 1, True)):
            self.check(mdt(parts()), room=room, valid=valid)
            self.check(mdt(parts(False)), room=room, valid=valid)
        for memory, movable in ((2**32, False), (2**32, True), (0x8_80000000, True), (MEMORY + 0x800, True)):
            self.check(mdt(parts(movable)), memory, valid=movable and not memory % 4096)
        self.check(mdt(parts(False, 0xffffb000, 1)), 0xffffb000, valid=True)
        # Only the end is rounded up.
        table = parts()
        table[1][3] += 0x10
        self.check(mdt(table), valid=False)
        table = parts()
        table[2][3] += 0x10
        self.check(mdt(table), valid=True)
        table[4][5] = 0x2801
        self.assertEqual(self.check(mdt(table), valid=True)[3], 0x9000)
        # One segment that can be moved is enough.
        table = parts(False, 0x1000)
        table[3][6] |= MOVABLE
        self.check(mdt(table), valid=True)

    def test_largest(self):
        """Sizes near 4 GiB do not wrap."""
        for address, total, valid in ((0x1000, 0xffffe000, True), (0, 0xfffff000, True), (0, 0xfffff001, False),
                                      (0xfffff000, 0xfffff000, True), (0x1000, 0xffffffff, False)):
            table = parts(count=1)
            table[1][3], table[1][5], table[2][5] = address, total, 0
            self.check(mdt(table), room=2**64 - 1, valid=valid)
            self.check(mdt(table), room=ROOM, valid=False)

    def test_headers(self):
        table = parts()
        for changes in ({}, dict(type=9, machine=0, version=7, entry=1, flags=9, ehsize=0, shnum=9)):
            self.check(mdt(table, **changes), valid=True)
        for changes in (dict(magic=b"\x7fELF\2\1\1"), dict(magic=b"\x7fELF\1\2\1"), dict(magic=b"\x7fELG\1\1\1"),
                        dict(phoff=53), dict(phoff=0), dict(phentsize=56), dict(phnum=0), dict(phnum=0xffff),
                        dict(phnum=len(table) - 1), dict(phnum=len(table) + 1)):
            self.check(mdt(table, **changes), valid=False)
        for length in range(len(mdt(table))):
            self.check(mdt(table)[:length], valid=False)

    def test_table(self):
        for index, field, value, valid in (
                (0, 0, LOAD, False), (0, 0, 6, True), (0, 1, 0x200, True), (0, 6, HASH, True), (0, 4, 0, False), (0, 4, 52 + 32*6 - 1, False),
                (0, 4, 0xffffffff, False), (5, 4, 0, False), (5, 4, 0xffffffff, False), (5, 6, 0, False),
                (5, 6, 3 << 24, False), (5, 6, HASH | 0xf8ffffff, True), (5, 0, LOAD, True),
                (2, 4, 0x1800, True), (2, 4, 0x1801, False), (4, 4, 1, True), (2, 0, 2, True), (2, 5, 0, True)):
            table = parts()
            table[index][field] = value
            self.check(header(table) + hashes(parts()), valid=valid)
        # Nothing to load
        table = parts()
        for s in table[1:5]:
            s[0] = NULL
        self.check(mdt(table), valid=False)
        # The hashes may come first.
        table = parts()
        table[1], table[5] = table[5], table[1]
        data = header(table) + hashes(parts())
        self.assertEqual(self.check(data, valid=True)[4], len(data))
        # The first hash segment counts.
        table = parts()
        table[4] = segment(LOAD, 0x9000, MEMORY, 0x30, 0x1000, HASH | MOVABLE)
        data = header(table) + bytes(range(0x30))
        self.assertEqual(self.check(data, valid=True)[4], len(data))

    def test_hash_position(self):
        """A file that holds more than both parts has the hashes at their offset."""
        table = parts()
        table[-1][1] = len(header(table)) + 7
        data = header(table) + b"padding" + hashes(table)
        result = self.check(data, valid=True)
        self.assertEqual(bytes(result[5:5 + result[4]]), mdt(table))
        self.check(data[:-1], valid=False)
        self.check(data + b"x", valid=True)
        table[-1][1] = 0xffffffff
        self.check(header(table) + b"padding" + hashes(table), valid=False)

    def test_damaged_images(self):
        """Any table gives the result of the model and never a read past the file."""
        draw = random.Random(8975)
        edges = (0, 1, 0x50, 0x80, 0xfff, 0x1000, 0x1001, MEMORY, 0x7fffffff, 0xfffff000, 0xffffffff)
        accepted = 0
        for _ in range(3000):
            table = parts(draw.random() < .7, draw.choice((MEMORY, 0x1000)), draw.randrange(4))
            for _ in range(draw.randrange(4)):
                s = draw.choice(table)
                field = draw.randrange(8)
                s[field] = draw.choice((draw.choice(edges), s[field] ^ 1 << draw.randrange(32), s[field] + 1 & 0xffffffff))
            whole = header(table) + bytes(draw.choice((0, 0x50, 0x50, 0x200)))
            for _ in range(draw.randrange(2)):
                at = draw.randrange(52)
                whole = whole[:at] + bytes([draw.randrange(256)]) + whole[at + 1:]
            memory = draw.choice((MEMORY, MEMORY, 0x1000, 0))
            accepted += self.check(whole, memory, draw.choice((ROOM, 0x9000, 2**32, 2**64 - 1)))[0]
        self.assertGreater(accepted, 500)
        self.assertLess(accepted, 2500)


if __name__ == "__main__":
    unittest.main()
