# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Check the recogniser of the Wi-Fi firmware with synthetic files, good and damaged."""
import random
import struct
import unittest

from bridge import Bridge
from radio import FAMILY, HASHES, LOAD, NAME, NULL, PIECE, VARIANT, firmware, image, table, texts

FITS, NO_IMAGE, CUT, OTHER_CHIP, OTHER_VERSION = range(5)


def text(data, at):
    return data[at:data.index(b"\0", at)]


def inside(data):
    """Whether each segment of one image lies inside it, from the bytes alone."""
    count = struct.unpack_from("<H", data, 44)[0]
    for i in range(count):
        kind, offset, _, address, size, total = struct.unpack_from("<6I", data, 52 + 32*i)
        if (size and offset + size > len(data)) or (kind == LOAD and (size > total or address + total > 1 << 32)):
            return False
    return True


class RadioImage(Bridge):
    source, harness = "ArtLinks/RadioImage.c", "radio_image.c"

    def setUp(self):
        self.start(None)

    def check(self, data, version=2):
        self.kit.stdin.write(b"%x %x\n" % (version, len(data)) + data)
        self.kit.stdin.flush()
        line = self.kit.stdout.readline()
        if not line:
            self.fail(self.kit.stderr.read().decode())
        return [int(word, 16) for word in line.split()[1:]]

    def refuses(self, data, why, version=2):
        self.assertEqual(self.check(data, version)[0], why)

    def test_both_layouts(self):
        for two, first in ((True, PIECE), (False, 0)):
            data = firmware(two)
            result, size, loader, main, name, variant, version = self.check(data)
            self.assertEqual((result, size, loader, main, version), (FITS, len(data), PIECE, first, 2))
            self.assertEqual(text(data, name), FAMILY)
            self.assertEqual(text(data, variant), b"8850.wlanfw.eval_v2_TEST")

    def test_small(self):
        data = firmware(False, (0x900,))
        self.assertEqual(self.check(data)[:4], [FITS, len(data), len(data), 0])

    def test_other_chip(self):
        for two in (True, False):
            for family in (b"WLAN.HMT.1.1.c7-00365", b"WLAN.COL.1.0", b"WLAN.CNG", b"WLAN.CNGX.1.0", b"WLAN.", b"CNG.1.0", b"",
                           None):
                with self.subTest(family, two=two):
                    self.refuses(firmware(two, family=family), OTHER_CHIP)
        # One file with the names of two chips
        other = NAME + b"WLAN.HMT.1.0\0"
        rows = table((0x900, 0x300))
        for names in (texts() + other, other + texts()):
            self.refuses(image(rows, names), OTHER_CHIP)
        self.assertEqual(self.check(image(rows, texts() + texts()))[0], FITS)

    def test_other_version(self):
        for variant, version in ((b"8850.wlanfw.eval_v1_TO", 1), (b"8850.wlanfw.eval_v2_TOQ", 2), (b"8850.wlanfw.x_v3", 3)):
            data = firmware(variant=variant)
            for chip in range(5):
                result = self.check(data, chip)
                self.assertEqual(result[0], FITS if chip == version else OTHER_VERSION)
                if chip == version:
                    self.assertEqual(result[6], version)
        # Without a version in the file its owner has to know it.
        for variant in (b"8850.wlanfw.eval", b"8850.wlanfw.eval_v", b"8850.wlanfw.eval_v12_TO", b"8850.wlanfw.eval_v0_TO",
                        b"8850_v1_.wlanfw.eval", b"boot_v1_", None):
            result = self.check(firmware(variant=variant))
            self.assertEqual((result[0], result[6]), (FITS, 0), variant)
            self.assertEqual(result[5] != 0, variant is not None and b".wlanfw." in variant)

    def test_cut(self):
        """No file that lost its end is accepted, wherever it ends."""
        for two in (True, False):
            data = firmware(two)
            lengths = {0, 1, 51, 52, 83, 84, 0x1000, 0x107f, 0x2000, PIECE - 1, PIECE, PIECE + 1, PIECE + 51, PIECE + 52,
                       PIECE + 0x200, len(data) - 1}
            lengths |= {random.Random(1).randrange(len(data)) for _ in range(20)}
            for length in sorted(lengths):
                with self.subTest(length, two=two):
                    # A loader that lost the firmware behind it is complete in itself, but it has no name.
                    self.assertIn(self.check(data[:length])[0], (NO_IMAGE, CUT, OTHER_CHIP) if two else (NO_IMAGE, CUT))
        self.refuses(firmware()[:-1], CUT)
        self.assertEqual(self.check(firmware() + b"tail")[0], FITS)

    def test_ranges(self):
        """A segment outside of its own image is refused, even if it lies in the file."""
        whole = firmware()
        loader, main = whole[:PIECE], whole[PIECE:]
        for offset, size, total, address in ((0x2000, PIECE - 0x2000 + 1, PIECE, 0), (PIECE - 1, 2, 2, 0), (PIECE, 1, 1, 0),
                                             (0xffffffff, 1, 1, 0), (0xfffff000, 0x2000, 0x2000, 0), (0x2000, 2, 1, 0),
                                             (0x2000, 1, 2, 0xffffffff), (0x2000, 1, 0xffffffff, 2)):
            rows = table((0x700, 0x3000))
            rows[2][1], rows[2][3], rows[2][4], rows[2][5] = offset, address, size, total
            changed = bytearray(loader)
            changed[52 + 64:52 + 96] = struct.pack("<8I", *rows[2])
            with self.subTest(offset=offset, size=size):
                self.refuses(bytes(changed) + main, CUT)
        # The last byte of the image and of the address space are still fine.
        for offset, size, address in ((PIECE - 1, 1, 0), (0x2000, 1, 0xffffffff)):
            changed = bytearray(loader)
            changed[52 + 64:52 + 96] = struct.pack("<8I", LOAD, offset, 0, address, size, size, 5, 0)
            self.assertEqual(self.check(bytes(changed) + main)[0], FITS)

    def test_headers(self):
        rows = table((0x900, 0x300))
        for changes in ({"magic": b"\x7fELF\2\1\1"}, {"magic": b"\x7fELF\1\2\1"}, {"magic": b"\x7fELG\1\1\1"}, {"phoff": 64},
                        {"phentsize": 56}, {"phnum": 0}, {"phnum": 1}, {"phnum": 2}):
            with self.subTest(**changes):
                self.refuses(image(rows, texts(), **changes), NO_IMAGE)
        self.refuses(image(rows, texts(), phnum=0xffff), CUT)
        for row, field, value in ((0, 6, 5), (0, 1, 4), (0, 4, 52 + 32*4 - 1), (1, 6, 5), (1, 4, 0), (1, 6, HASHES << 1)):
            changed = [list(r) for r in rows]
            changed[row][field] = value
            with self.subTest(row=row, field=field):
                self.refuses(image(changed, texts()), NO_IMAGE)
        changed = [list(r) for r in rows]
        changed[2][0] = changed[3][0] = NULL
        self.refuses(image(changed, texts()), NO_IMAGE)
        for junk in (b"", b"\x7fELF", bytes(0x3000), b"\xff" * 0x3000):
            self.refuses(junk, NO_IMAGE)

    def test_unfinished_text(self):
        """A text at the end of the file has no end."""
        for key, value in ((NAME, FAMILY), (VARIANT, b"8850.wlanfw.eval_v1")):
            data = firmware(family=FAMILY if key == VARIANT else None, variant=None)
            result = self.check(data + key + value)
            if key == NAME:
                self.assertEqual(result[0], OTHER_CHIP)
            else:
                self.assertEqual((result[0], result[5]), (FITS, 0))
            for end in range(len(key)):
                self.check(data + key[:end])

    def test_random_damage(self):
        """Whatever is accepted has all segments in place."""
        good, chance, fits = firmware(False, (0x900, 0x300)), random.Random(7), 0
        for _ in range(3000):
            data = bytearray(good)
            for _ in range(chance.randrange(1, 4)):
                at = chance.randrange(52 + 32*4)
                data[at] = chance.choice((0, 1, 0x7f, 0x80, 0xff, chance.randrange(256)))
            if self.check(bytes(data))[0] == FITS:
                fits += 1
                self.assertTrue(inside(bytes(data)))
        self.assertGreater(fits, 100)


if __name__ == "__main__":
    unittest.main()
