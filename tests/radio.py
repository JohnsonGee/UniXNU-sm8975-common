# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Synthetic Wi-Fi firmware with the layout of the public files of the sister chips."""
import struct

PIECE = 0x80000
NULL, LOAD = 0, 1
HEADERS, HASHES = 7 << 24, 2 << 24
NAME = b"QC_IMAGE_VERSION_STRING="
VARIANT = b"IMAGE_VARIANT_STRING="
FAMILY = b"WLAN.CNG.1.0-00001-TEST"


def header(table, **changes):
    values = dict(magic=b"\x7fELF\1\1\1", type=2, machine=40, version=1, entry=0x1400000, phoff=52, shoff=0, flags=0,
                  ehsize=52, phentsize=32, phnum=len(table), shentsize=0, shnum=0, shstrndx=0)
    values.update(changes)
    return struct.pack("<16sHHIIIIIHHHHHH", *values.values()) + b"".join(struct.pack("<8I", *s) for s in table)


def table(sizes, base=0x1400000):
    """Headers, hashes and code, each as [type, offset, address, address, size, total, flags, alignment]."""
    rows = [[NULL, 0, 0, 0, 52 + 32*(len(sizes) + 2), 0, HEADERS, 0],
            [NULL, 0x1000, base, base, 0x80, 0x1000, HASHES, 0x1000]]
    at = 0x2000
    for size in sizes:
        rows.append([LOAD, at, base + at, base + at, size, size + 0x40, 5, 0x1000])
        at += (size + 0xfff) // 0x1000 * 0x1000
    return rows


def image(rows, text=b"", fill=0x11, **changes):
    """One ELF file, with a text at the start of its first code."""
    data = bytearray(header(rows, **changes))
    for index, row in enumerate(rows[1:], 1):
        end = row[1] + row[4]
        data.extend(bytes(max(0, end - len(data))))
        data[row[1]:end] = bytes([fill + index & 255]) * row[4]
    data[rows[2][1]:rows[2][1] + len(text)] = text
    return bytes(data)


def texts(family=FAMILY, variant=b"8850.wlanfw.eval_v2_TEST"):
    return b"\0" + (NAME + family + b"\0" if family is not None else b"") + \
        (VARIANT + variant + b"\0" if variant is not None else b"")


def firmware(two=True, sizes=(0x900, 0x90123), **names):
    """A loader and the firmware in two images, or one image with both."""
    if not two:
        return image(table(sizes), texts(**names))
    return image(table((0x700, 0x3000)), b"\0" + NAME + b"BOOT.TEST\0").ljust(PIECE, b"\0") + \
        image(table(sizes), texts(**names), fill=0x51)
