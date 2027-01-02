# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Serve files with the kit to programs of a simulated ADSP."""
import random
import struct
import unittest

import rpc
from bridge import Bridge, Violation
from remote import RemoteBridge
from rpc import KERNEL, LISTENER, REGISTRY, REPORT_TO, Request, RpcService
from rpc import fopen, fopen_in, fread, fremove, frename, fwrite, load, save, simple, text, words
import test_glink as glink
from test_qrtr import Large

ATTACH, BEGIN, FIND, REPORT, READY = range(5)
NONE, NO_FILE, BAD_NUMBER, NO_MEMORY, BAD_REQUEST, BUSY, UNKNOWN, BAD_VALUE, TOO_MANY, NO_ROOM, READ_ONLY = \
    0, 2, 9, 12, 14, 16, 20, 22, 24, 28, 30
STREAM = 5 << 56                 # number of the stream at the IOMMU
BASES = STREAM | 0x4000_0000, STREAM | 0x4100_0000
SIZES = 0x1000, 0x7000
CONFIG, FOLDER = "/vendor/etc/sensors/sns_reg_config", "/odm/etc/sensors/config/"
SAVED = "/mnt/vendor/persist/sensors/registry/"     # what the program for sensors changes
START = [(KERNEL, 0), (LISTENER, 3), (REGISTRY, 0), (LISTENER, 4), (REPORT_TO, 0)]


class Ram:
    """Memory of the calls. Nothing else can be reached."""

    def __init__(self, test):
        self.test = test

    def place(self, address, size):
        for i, (base, room) in enumerate(zip(BASES, self.test.sizes)):
            if base <= address and address + size <= base + room:
                return i, address - base
        raise Violation(f"{size} bytes at {address:#x}")

    def read(self, address, size):
        (value,) = self.test.call("M", *self.place(address, size), size)
        return value.to_bytes(size + 1, "big")[1:] if size else b""

    def write(self, address, data):
        if data:
            self.test.call("N", *self.place(address, len(data)), len(data), int.from_bytes(b"\1" + data, "big"))


class FilesTest(Bridge):
    source = RemoteBridge.source + " ArtRemote/Rpc.c ArtRemote/Files.c ArtRemote/Folder.c"
    harness = "rpc.c"
    sizes = SIZES

    def attach(self, files=(), program=None, sizes=SIZES, lent=(64, 64, 64), ring=0x1000, saved=None, room=(16, 64)):
        device = self.start(Large())
        self.assertEqual(self.call("o", device.size), [1])
        self.sizes, self.files = sizes, dict(files)
        for i, (base, size) in enumerate(zip(BASES, sizes)):
            self.call("B", i, base & 0xffffffff, base >> 32, size)
        for name, data in self.files.items():
            self.call("A", len(name), *name.encode(), len(data), *data)
        if saved is not None:
            self.assertEqual(self.call("F", len(SAVED), *SAVED.encode(), *room), [1])
            for name, data in saved.items():
                self.assertEqual(self.call("D", len(name), *name.encode(), len(data), *data), [1])
        self.dsp = RpcService(device, ring, Ram(self), program)
        self.assertEqual(self.call("H", rpc.SENSORS), [1, 1])
        self.dsp.start()
        self.dsp.name(self.dsp.number, "fastrpcglink-apps-dsp")
        self.dsp.say(glink.OPEN_SEEN, 2)
        if lent:
            self.dsp.lend(*lent)
        return self.dsp

    def run_all(self, limit=5000):
        """Until both sides have nothing left to do"""
        for _ in range(limit):
            self.call("r")
            if self.dsp.work():
                continue
            found, fed = self.call("g")
            if found in (glink.NOTHING, glink.FAILED):
                self.call("r")
                if not self.dsp.work():
                    return found
            else:
                self.assertEqual(fed, 1)
        self.fail("this does not come to an end")

    def state(self):
        step, error, requests, opened, missing, refused, strays, *last = self.call("j")
        self.assertEqual(requests, self.dsp.count - self.dsp.first - bool(self.dsp.request))
        return dict(step=step, error=error - (error >> 31 << 32), opened=opened, missing=missing, refused=refused,
                    strays=strays, last=bytes(last).decode())

    def finish(self, program):
        """Run one program to its end and return what it returns."""
        self.dsp.run(program)
        self.run_all()
        self.assertTrue(self.dsp.done)
        return self.dsp.returned_to

    def connect(self, files=(), **options):
        dsp = self.attach(files, **options)
        self.run_all()
        self.assertEqual(self.state()["step"], READY)
        return dsp

    def do(self, work):
        """Run a program that gets the number of the part for files."""
        def whole():
            part, error = yield from rpc.find()
            self.assertEqual(error, 0)
            return (yield from work(part))
        return self.finish(whole())

    def saved(self):
        """What is in the folder"""
        places, count, self.free, self.changes, self.full, *_ = self.call("K", 0xffffffff)
        found = {}
        for i in range(places):
            _, _, _, _, _, *file = self.call("K", i)
            if file:
                found[bytes(file[1:1 + file[0]]).decode()] = bytes(file[1 + file[0]:])
        self.assertEqual(len(found), count)
        return found

    def refusal(self, **counts):
        """What was counted since the last time"""
        before, self.seen = getattr(self, "seen", self.fresh), self.state()
        return {key: self.seen[key] - before[key] for key in ("opened", "missing", "refused", "strays")
                if self.seen[key] != before[key]}

    fresh = dict(opened=0, missing=0, refused=0, strays=0)

    # Start

    def test_start(self):
        dsp = self.connect()
        self.assertEqual(sorted(dsp.calls), sorted(START))
        self.assertEqual(dsp.calls[:2], START[:2])
        # The request is open before the program hears of us, so that it never waits in vain.
        self.assertLess(dsp.calls.index((LISTENER, 4)), dsp.calls.index((REPORT_TO, 0)))
        self.assertEqual(self.state(), dict(step=READY, error=0, opened=0, missing=0, refused=0, strays=0, last=""))

    def test_refused_start(self):
        """Each step is tried again a second later, and nothing that was done is done twice."""
        for key, step in (((KERNEL, 0), ATTACH), ((LISTENER, 3), BEGIN), ((REGISTRY, 0), FIND),
                          ((REPORT_TO, 0), REPORT)):
            with self.subTest(step):
                dsp = self.attach()
                dsp.refuse[key] = [0x2c, -5]
                for error in 0x2c, -5:
                    self.run_all()
                    state = self.state()
                    self.assertEqual((state["step"], state["error"]), (step, error))
                    calls = len(dsp.calls)
                    self.call("T", 999)
                    self.run_all()
                    self.assertEqual(len(dsp.calls), calls)
                    self.call("T", 1)
                self.run_all()
                self.assertEqual(self.state()["step"], READY)
                self.assertEqual(sorted(dsp.calls), sorted(START + [key]*2))

    def test_missing_part(self):
        """The part that we report to is not there yet. The answer says so only inside."""
        dsp = self.attach()
        normal, left = dsp.obey, [2]

        def obey(call):
            if (call.target, call.method) != (REGISTRY, 0) or not left[0]:
                return normal(call)
            left[0] -= 1
            call.give(0, words(0, 0x8000000d))
            dsp.answer(call)
        dsp.obey = obey
        for _ in range(2):
            self.run_all()
            self.assertEqual((self.state()["step"], self.state()["error"]), (FIND, 0x8000000d - (1 << 32)))
            self.call("T", 1000)
        self.run_all()
        self.assertEqual(self.state()["step"], READY)

    def test_silence(self):
        """Without an answer nothing is sent again, because the ADSP may still use the memory."""
        dsp = self.attach()
        dsp.mute.add((KERNEL, 0))
        for _ in range(20):
            self.run_all()
            self.call("T", 5000)
        self.assertEqual((dsp.calls, self.state()["step"]), ([(KERNEL, 0)], ATTACH))

    def test_no_buffers(self):
        """Nothing is sent before the ADSP has lent a buffer."""
        dsp = self.attach(lent=())
        self.run_all()
        self.assertEqual(dsp.calls, [])
        dsp.lend(40)
        self.run_all()
        self.assertEqual((self.state()["step"], len(dsp.calls)), (READY, 5))

    def test_lost_listener(self):
        """After an error we ask for requests again, as if there had been none."""
        dsp = self.attach({"/a": b"hello"})
        dsp.refuse[LISTENER, 4] = [0x17, 0x2e]
        for error in 0x17, 0x2e:
            self.run_all()
            self.assertEqual(self.state()["error"], error)
            self.call("T", 1000)
        self.run_all()
        self.assertEqual(self.do(lambda part: load(part, "/a")), b"hello")

    def test_answers(self):
        """Long answers, an early one that does not count, and ones that fit nothing"""
        dsp = self.connect({"/a": b"hello"})
        for message in (b"", bytes(8), struct.pack("<Qi", 0x10102, 0), struct.pack("<Qi", 1 << 40, 0)):
            dsp.send(message or bytes(4))
            self.run_all()
        self.assertEqual(self.state()["strays"], 4)
        context = max(dsp.contexts)
        for kind in 1, 2:
            dsp.send(struct.pack("<QiIII", context, 7, kind, 100, 2))
            self.run_all()
        self.assertEqual((self.state()["strays"], self.state()["error"]), (4, 0))
        dsp.long = True
        self.assertEqual(self.do(lambda part: load(part, "/a")), b"hello")
        dsp.send(struct.pack("<QiIII", context, 7, 3, 0, 2))
        self.run_all()
        self.assertEqual(self.state()["strays"], 5)

    def test_restart(self):
        """After a start of the ADSP everything begins again, and no file is open."""
        dsp = self.connect({"/a": b"hello"})
        self.assertEqual(self.do(lambda part: fopen(part, "/a")), (0, 1))
        before = set(dsp.contexts)
        self.assertEqual(self.call("H", rpc.SENSORS), [1, 1])
        dsp.restart()
        dsp.records.clear()
        dsp.cursor(3, 0)
        dsp.name(dsp.number, "fastrpcglink-apps-dsp")
        dsp.say(glink.OPEN_SEEN, 2)
        dsp.lend(64, 64)
        self.run_all()
        self.assertEqual((self.state()["step"], self.state()["opened"]), (READY, 0))
        self.assertFalse(before & dsp.contexts)
        self.assertEqual(self.do(lambda part: fread(part, 1, 5)), (BAD_NUMBER, None, None))

    # Files

    def test_sensors(self):
        """What the firmware does at its start: it reads its settings, a list, and the files that are in it."""
        rng = random.Random(1)
        names = [f"chip_{i}.json" for i in range(46)]
        files = {FOLDER + name: bytes(rng.choices(range(32, 127), k=rng.randrange(14000))) for name in names}
        files[FOLDER + names[7]] = b""
        listed = "\n".join(names + ["not_there.json"]).encode()
        settings = b"version=2\nlist=/odm/etc/sensors/config/json.lst\n"
        dsp = self.attach({CONFIG: settings, FOLDER + "json.lst": listed, **files}, rpc.sensors)
        self.run_all()
        self.assertEqual(dsp.returned_to, {name: files[FOLDER + name] for name in names})
        state = self.state()
        self.assertEqual((state["opened"], state["missing"], state["last"]), (48, 1, FOLDER + "not_there.json"))

    def test_read(self):
        """Pieces of any size, with the end when a piece is not full"""
        data = bytes(range(256))*5
        self.connect({"/a": data})
        for size in 1, 7, 255, 256, 1279, 1280, 1281, SIZES[1] - 0x2000 - 32:
            def pieces(part):
                _, number = yield from fopen(part, "/a")
                got = []
                while True:
                    result, piece, end = yield from fread(part, number, size)
                    got.append(piece)
                    if result or end:
                        break
                self.assertEqual((yield from fread(part, number, size)), (0, b"", 1))
                yield from simple(part, rpc.FCLOSE, number)
                return got
            got = self.do(pieces)
            self.assertEqual(b"".join(got), data)
            self.assertTrue(all(len(piece) == size for piece in got[:-1]) and len(got[-1]) < size)

    def test_too_large(self):
        """An answer that does not fit is refused, and the same file can be read in smaller pieces."""
        self.connect({"/a": b"x"*100})

        def work(part):
            _, number = yield from fopen(part, "/a")
            results = []
            for size in SIZES[1] - 0x2000, 0x10000, 0x7fffffff:
                result, _ = yield Request(part, rpc.FREAD, [words(number, size)], [8, size])
                results.append(result)
            return results, (yield from fread(part, number, 200))
        self.assertEqual(self.do(work), ([NO_MEMORY]*3, (0, b"x"*100, 1)))
        self.assertEqual(self.refusal(), dict(opened=1, refused=3))

    def test_places(self):
        """Moving in a file as with the usual functions of C"""
        self.connect({"/a": b"0123456789"})

        def work(part):
            _, n = yield from fopen_in(part, "/a")
            story = [(yield from simple(part, rpc.FLEN, n, out="Q"))]
            for offset, whence in ((3, 0), (2, 1), (-4 & 0xffffffff, 2), (-1 & 0xffffffff, 1), (20, 0)):
                self.assertEqual((yield from simple(part, rpc.FSEEK, n, offset, whence)), 0)
                place = (yield from simple(part, rpc.FTELL, n, out="I"))[1]
                story.append((place, (yield from fread(part, n, 1))[1]))
            for offset, whence in ((-1 & 0xffffffff, 0), (-11 & 0xffffffff, 2), (0, 3), (0x7fffffff, 2)):
                self.assertEqual((yield from simple(part, rpc.FSEEK, n, offset, whence)), BAD_VALUE)
            self.assertEqual((yield from simple(part, rpc.FTELL, n, out="I")), (0, 20))
            self.assertEqual((yield from simple(part, rpc.REWIND, n)), 0)
            story.append((yield from fread(part, n, 2)))
            for method in rpc.FFLUSH, rpc.CLEARERR:
                self.assertEqual((yield from simple(part, method, n)), 0)
            self.assertEqual((yield from simple(part, rpc.FERROR, n, out="I")), (0, 0))
            return story
        self.assertEqual(self.do(work), [(0, 10), (3, b"3"), (6, b"6"), (6, b"6"), (6, b"6"), (20, b""), (0, b"01", 0)])

    def test_lines(self):
        """Lines keep their end. The end of the file shows once nothing is left."""
        self.connect({"/a": b"one\n\nthree and more\nend"})

        def work(part):
            _, n = yield from fopen(part, "/a")
            lines = []
            while True:
                result, (end, line) = yield Request(part, rpc.FGETS, [words(n, 12)], [4, 12])
                at_end = (yield from simple(part, rpc.FEOF, n, out="I"))[1]
                self.assertEqual((result, struct.unpack("<I", end)[0]), (0, at_end))
                if at_end:
                    break
                lines.append(line.split(b"\0")[0])
            result, (end, line) = yield Request(part, rpc.FGETS, [words(n, 1)], [4, 1])
            self.assertEqual((result, end, line), (0, words(0), b"\0"))
            return lines
        self.assertEqual(self.do(work), [b"one\n", b"\n", b"three and m", b"ore\n", b"end"])

    def test_describe(self):
        self.connect({"/a": b"12345", "/b": b""})

        def about(part, name):
            return Request(part, rpc.STAT, [words(len(name) + 1), text(name)], [96])

        def work(part):
            found = []
            for name in "/a", "/b", "/c":
                result, parts = yield about(part, name)
                if result:
                    found.append(result)
                    continue
                _, _, inode, mode, links, _, size, *times = struct.unpack("<3Q2I2Q6q", parts[0])
                found.append((inode, mode, links, size, any(times)))
            for name in "/b", "/c":
                result, parts = yield Request(part, rpc.EXISTS, [words(3), text(name)], [1])
                found.append((result, parts[0]))
            return found
        self.assertEqual(self.do(work), [(1, 0o100444, 1, 5, False), (2, 0o100444, 1, 0, False), NO_FILE, (0, b"\1"),
                                         (0, b"\0")])
        self.assertEqual(self.refusal(), dict(missing=2))

    def test_numbers(self):
        """Eight files at a time. A number is free again after the file was closed."""
        self.connect({"/a": b"0123456789", "/b": b"b"})

        def work(part):
            opened = []
            for _ in range(8):
                opened.append((yield from fopen(part, "/a")))
            self.assertEqual(opened, [(0, i) for i in range(1, 9)])
            self.assertEqual((yield from fopen(part, "/b")), (TOO_MANY, None))
            for number in range(1, 9):       # each has its own place
                yield from fread(part, number, number)
            for number in range(1, 9):
                self.assertEqual((yield from simple(part, rpc.FTELL, number, out="I")), (0, number))
            self.assertEqual((yield from simple(part, rpc.FCLOSE, 3)), 0)
            for method in rpc.FCLOSE, rpc.REWIND:
                self.assertEqual((yield from simple(part, method, 3)), BAD_NUMBER)
            for number in 0, 9, 0xffffffff:
                self.assertEqual((yield from simple(part, rpc.FCLOSE, number)), BAD_NUMBER)
            self.assertEqual((yield from fopen(part, "/b")), (0, 3))
            return (yield from fread(part, 3, 4))
        self.assertEqual(self.do(work), (0, b"b", 1))
        self.assertEqual(self.refusal(), dict(opened=9, refused=6))

    def test_names(self):
        """Only names of the list, and only as they are there"""
        self.connect({"/a/b": b"1", "c": b"2"})

        def work(part):
            found = []
            for name in "/a/b", "c", "/c", "/a", "/a/b/", "a/b", "/a/../a/b", "//a/b", "", "/a/" + "x"*200:
                found.append((yield from fopen_in(part, name))[0])
                self.assertEqual((yield from fopen(part, name))[0], found[-1])
            return found
        self.assertEqual(self.do(work), [0, 0] + [NO_FILE]*8)
        self.assertEqual(self.state()["last"], "/a/" + "x"*124)
        self.assertEqual(self.refusal(), dict(opened=4, missing=16))

    def test_read_only(self):
        """Nothing can be changed, and the ADSP hears why."""
        self.connect({"/a": b"1"})

        def work(part):
            for mode in "w", "a", "r+", "rb+", "wb", "":
                self.assertEqual((yield from fopen(part, "/a", mode)), (READ_ONLY, None))
                self.assertEqual((yield from fopen_in(part, "/new", mode)), (READ_ONLY, None))
            _, number = yield from fopen(part, "/a", "rb")
            result, _ = yield Request(part, rpc.FWRITE, [words(number, 3), b"abc"], [8])
            self.assertEqual(result, BAD_NUMBER)
            for method in rpc.FREMOVE, rpc.MKDIR, rpc.RMDIR, rpc.FTRUNC:
                self.assertEqual((yield Request(part, method, [words(3, 3, 3), text("/a")]))[0], READ_ONLY)
            self.assertEqual((yield Request(part, rpc.FRENAME, [words(0, 3, 3), text("/a"), text("/b")]))[0], READ_ONLY)
            return (yield from load(part, "/a"))
        self.assertEqual(self.do(work), b"1")
        self.assertEqual(self.refusal(), dict(opened=2, refused=18))

    def test_unknown(self):
        """Other parts, folders, the environment and methods that nobody knows"""
        self.connect({"/a": b"1"})

        def work(part):
            missing = []
            for name in "apps_mem", "sns_registry", "apps_std2", "":
                missing.append((yield from rpc.find(name)))
            self.assertEqual(missing, [(0, -5)]*4)
            self.assertEqual((yield Request(0, 1, [words(part, 64)], [4, 64])), (0, [bytes(4), bytes(64)]))
            self.assertEqual((yield Request(0, 2, [words(0, 0)], []))[0], UNKNOWN)
            self.assertEqual((yield Request(part, rpc.OPENDIR, [words(3), text("/a")], [8]))[0], NO_FILE)
            self.assertEqual((yield Request(part, rpc.GETENV, [words(2, 9), text("A")], [4, 9]))[0], -1)
            for method in rpc.FREOPEN, rpc.PATHS, rpc.DECRYPT, 36, 0xffffffff:
                self.assertEqual((yield Request(part, method, [words(0, 0)]))[0], UNKNOWN)
        self.do(work)
        self.assertEqual(self.refusal(), dict(missing=5, refused=6))

    def test_damaged(self):
        """Requests that make no sense are refused one by one, and the next good one works."""
        self.connect({"/a": b"1"})
        good = Request(1, rpc.FOPEN, [words(3, 2), text("/a"), text("r")], [4])
        code = rpc.scalars

        def bad():
            yield dict(part=2)
            yield dict(part=0xffffffff)
            yield dict(scalars=good.scalars | 1)                       # handles
            yield dict(scalars=good.scalars | 0x10)
            yield dict(scalars=code(rpc.FOPEN, 2, 1))                  # a part is missing
            yield dict(scalars=code(rpc.FOPEN, 3, 0))
            yield dict(scalars=code(rpc.FOPEN, 255, 1))
            yield dict(scalars=code(rpc.FOPEN, 3, 255))
            yield dict(scalars=code(31, 0, 0), data=b"")               # no number of a method
            yield dict(scalars=code(31, 1, 0), data=rpc.pack([b"\3\0\0"]))
            yield dict(scalars=code(31, 1, 0), data=rpc.pack([words(rpc.FREAD)]))
            yield dict(data=good.data + bytes(0x1100 - len(good.data) + 1))  # longer than there is room for
            for ins in ([words(3), text("/a"), text("r")], [words(3, 2), b"/a", text("r")],
                        [words(3, 2), b"", text("r")], [words(3, 2), text("/a"), b"r"], [b"", text("/a"), text("r")]):
                yield dict(data=rpc.pack(ins) + words(4))
            yield dict(data=rpc.pack(good.ins) + words(3))             # no room for the number
            for cut in range(len(good.data)):
                yield dict(data=good.data[:cut])
            for size in 0x7fffffff, 0x80000000, 0xfffffff8, 0xffffffff:
                yield dict(data=words(size) + good.data[4:])
                yield dict(data=good.data[:-4] + words(size))

        def work(part):
            self.assertEqual(part, 1)
            count = 0
            for values in bad():
                part = values.pop("part", 1)
                request = Request(part, 0, good.ins, good.outs,
                                  **{"scalars": good.scalars, "data": good.data, **values})
                result, _ = yield request
                self.assertIn(result, (BAD_REQUEST, NO_MEMORY), values)
                count += 1
            self.assertEqual((yield from load(part, "/a")), b"1")
            return count
        count = self.do(work)
        self.assertEqual(self.refusal(), dict(opened=1, refused=count))

    def test_noise(self):
        """Random requests never stop the service."""
        rng = random.Random(7)
        self.connect({"/a": b"0123456789"*30})

        def work(part):
            # The lengths of an answer follow the request, so this program does not look at them.
            rpc.unpack = lambda data, sizes: None
            good = [Request(1, rpc.FOPEN, [words(3, 2), text("/a"), text("r")], [4]),
                    Request(1, rpc.FREAD, [words(1, 40)], [8, 40]), Request(1, rpc.STAT, [words(3), text("/a")], [96]),
                    Request(0, 0, [words(9, 8), text("apps_std")], [8, 8])]
            for _ in range(600):
                request = rng.choice(good)
                data = bytearray(request.data)
                for _ in range(rng.randrange(4)):
                    at = rng.randrange(len(data))
                    data[at] = rng.choice((0, 1, 4, 255, rng.randrange(256)))
                code = request.scalars ^ (rng.choice((1, 0x100, 0x10000, 0x1000000)) if rng.random() < .2 else 0)
                changed = Request(request.part, 0, request.ins, [], scalars=code, data=bytes(data))
                yield changed
            return (yield from simple(part, rpc.FCLOSE, 1))
        original = rpc.unpack
        try:
            self.assertIn(self.do(work), (0, BAD_NUMBER))
        finally:
            rpc.unpack = original
        self.assertEqual(self.do(lambda part: load(part, "/a")) or b"", b"0123456789"*30)

    # The folder that can be changed

    def test_save(self):
        """As the program for sensors saves a group, also over a restart of the ADSP"""
        groups = {"registry/old": b"factory", "registry/same": b"kept", "sns_reg_version": b"2"}
        dsp = self.connect({"/a": b"1"}, saved=groups)
        data = bytes(range(256))*40

        def work(part):
            self.assertEqual((yield from load(part, SAVED + "registry/old")), b"factory")
            self.assertEqual((yield from save(part, SAVED, "registry/old", b"new")), 0)
            self.assertEqual((yield from save(part, SAVED, "registry/long", data)), 0)
            self.assertEqual((yield from save(part, SAVED, "registry/empty", b"")), 0)
            result, number = yield from fopen_in(part, SAVED + "DIR", "w")   # its test, which it may leave behind
            self.assertEqual((result, (yield from simple(part, rpc.FCLOSE, number))), (0, 0))
            self.assertEqual((yield from fremove(part, SAVED + "DIR")), 0)
            self.assertEqual((yield from fopen_in(part, SAVED + "half", "w"))[0], 0)
            return (yield from load(part, SAVED + "registry/long"))
        self.assertEqual(self.do(work), data)
        want = {"registry/old": b"new", "registry/same": b"kept", "sns_reg_version": b"2", "registry/long": data,
                "registry/empty": b"", "half": b""}
        self.assertEqual(self.saved(), want)
        self.assertEqual(self.call("H", rpc.SENSORS), [1, 1])
        dsp.restart()
        dsp.records.clear()
        dsp.cursor(3, 0)
        dsp.name(dsp.number, "fastrpcglink-apps-dsp")
        dsp.say(glink.OPEN_SEEN, 2)
        dsp.lend(64, 64)
        self.run_all()
        self.assertEqual(self.do(lambda part: load(part, SAVED + "registry/old")), b"new")
        self.assertEqual(self.do(lambda part: fremove(part, SAVED + "half")), 0)   # nobody has it open any more
        del want["half"]
        self.assertEqual(self.saved(), want)

    def test_only_the_folder(self):
        """No name leads out of the folder, and the files of the list stay as they are."""
        self.connect({"/a": b"1", SAVED + "fixed": b"2"}, saved={"b": b"3"})
        outside = ("/a", "/new", SAVED[:-1], SAVED[1:] + "b", "/mnt/vendor/persist/sensors/other", SAVED + "fixed", "")
        bad = ("", ".", "..", "../a", "x/../../a", "./b", "x//b", "/b", "b/", "x/.", "x/..", "n"*128)

        def work(part):
            for name in outside:
                for mode in "w", "a", "r+", "wb":
                    self.assertEqual((yield from fopen(part, name, mode)), (READ_ONLY, None), name)
                self.assertEqual((yield from fremove(part, name)), READ_ONLY)
                self.assertEqual((yield from frename(part, name, SAVED + "c")), READ_ONLY)
                self.assertEqual((yield from frename(part, SAVED + "b", name)), READ_ONLY)
            for name in bad:
                self.assertEqual((yield from fopen(part, SAVED + name, "r")), (NO_FILE, None))
                self.assertEqual((yield from fopen(part, SAVED + name, "w")), (BAD_VALUE, None), name)
                self.assertEqual((yield from fremove(part, SAVED + name)), NO_FILE)
                self.assertEqual((yield from frename(part, SAVED + "b", SAVED + name)), BAD_VALUE)
            self.assertEqual((yield from fopen(part, SAVED + "b", "")), (BAD_VALUE, None))
            self.assertEqual((yield from fopen(part, SAVED + "none", "r+")), (NO_FILE, None))
            self.assertEqual((yield from fopen(part, SAVED + "n"*127, "w"))[0], 0)
            for name, result in (SAVED + "registry", 0), ("/other", READ_ONLY):
                answer = yield Request(part, rpc.MKDIR, [words(len(name) + 1, 0o770), text(name)])
                self.assertEqual(answer[0], result)
            left = yield from load(part, "/a")
            left += yield from load(part, SAVED + "fixed")
            return left + (yield from load(part, SAVED + "b"))
        self.assertEqual(self.do(work), b"123")
        self.assertEqual(self.saved(), {"b": b"3", "n"*127: b""})

    def test_ways_to_open(self):
        """Reading and writing as the mode says, each open file with its own place"""
        self.connect(saved={"a": b"0123456789"})

        def work(part):
            name, story = SAVED + "a", []
            _, reader = yield from fopen(part, name, "r")
            _, both = yield from fopen(part, name, "rb+")
            _, more = yield from fopen(part, name, "a")
            self.assertEqual((yield from fwrite(part, reader, b"x")), (BAD_NUMBER, None))
            self.assertEqual((yield from fread(part, more, 1))[0], BAD_NUMBER)
            self.assertEqual((yield from fwrite(part, both, b"ab")), (0, 2))
            self.assertEqual((yield from fwrite(part, more, b"end")), (0, 3))
            story.append((yield from fread(part, both, 3))[1])
            story.append((yield from fread(part, reader, 100))[1])
            self.assertEqual((yield from fwrite(part, both, b"abc", 4)), (BAD_VALUE, None))
            self.assertEqual((yield from fwrite(part, both, b"abc", 0)), (0, 0))
            self.assertEqual((yield from simple(part, rpc.FSYNC, both)), 0)
            for size, result in (4, 0), (0x80000000, BAD_VALUE):
                answer = yield Request(part, rpc.FTRUNC, [words(both, size)])
                self.assertEqual(answer[0], result)
            self.assertEqual((yield Request(part, rpc.FTRUNC, [words(reader, 0)]))[0], BAD_NUMBER)
            self.assertEqual((yield from simple(part, rpc.FLEN, reader, out="Q")), (0, 4))
            yield from simple(part, rpc.FSEEK, both, 7, 0)
            self.assertEqual((yield from fwrite(part, both, b"z")), (0, 1))    # zeros before it
            story.append((yield from load(part, name)))
            # Its name can not change while it is open.
            self.assertEqual((yield from fremove(part, name)), BUSY)
            self.assertEqual((yield from frename(part, name, SAVED + "b")), BUSY)
            _, other = yield from fopen(part, SAVED + "b", "w+")
            self.assertEqual((yield from fwrite(part, other, b"b\nc")), (0, 3))
            yield from simple(part, rpc.REWIND, other)
            story.append((yield Request(part, rpc.FGETS, [words(other, 9)], [4, 9]))[1])
            yield from simple(part, rpc.FCLOSE, other)
            self.assertEqual((yield from frename(part, SAVED + "b", name)), BUSY)
            for number in reader, both, more:
                yield from simple(part, rpc.FCLOSE, number)
            self.assertEqual((yield from frename(part, SAVED + "b", name)), 0)
            result, parts = yield Request(part, rpc.STAT, [words(len(name) + 1), text(name)], [96])
            story.append((result, struct.unpack_from("<2I", parts[0], 24), struct.unpack_from("<Q", parts[0], 40)))
            return story
        self.assertEqual(self.do(work), [b"234", b"ab23456789end", b"ab23\0\0\0z", [bytes(4), b"b\n" + bytes(7)],
                                         (0, (0o100644, 1), (3,))])
        self.assertEqual(self.saved(), {"a": b"b\nc"})

    def test_full(self):
        """Without room an old file stays as it was."""
        self.connect(saved={"a": b"a"*508, "b": b"b"*509}, room=(3, 5))

        def work(part):
            self.assertEqual((yield from save(part, SAVED, "a", b"n"*1016)), 0)   # now there are 4 blocks
            self.assertEqual((yield from save(part, SAVED, "b", b"n"*509)), NO_ROOM)
            self.assertEqual((yield from save(part, SAVED, "b", b"n"*508)), 0)
            self.assertEqual((yield from fopen(part, SAVED + "c", "w"))[0], 0)
            self.assertEqual((yield from fopen(part, SAVED + "d", "w")), (NO_ROOM, None))
        self.do(work)
        self.assertEqual(self.saved(), {"a": b"n"*1016, "b": b"n"*508, "c": b""})
        self.assertEqual((self.free, self.full), (2, 2))

    def test_any_order(self):
        """Random changes, compared with files that Python keeps"""
        rng = random.Random(11)
        room = 40
        self.connect(saved={}, room=(6, room))
        want, names = {}, [f"f{i}" for i in range(8)]

        def blocks():
            return sum(-(-len(data) // 508) for data in want.values())

        def work(part):
            for _ in range(70):
                name = rng.choice(names)
                path = SAVED + name
                kind = rng.randrange(10)
                if kind == 0:
                    self.assertEqual((yield from fremove(part, path)), 0 if name in want else NO_FILE)
                    want.pop(name, None)
                elif kind == 1:
                    new = rng.choice(names)
                    self.assertEqual((yield from frename(part, path, SAVED + new)), 0 if name in want else NO_FILE)
                    if name in want:
                        want[new] = want.pop(name)
                elif kind < 4:
                    data = yield from load(part, path, 700)
                    self.assertEqual(data, bytes(want[name]) if name in want else None)
                else:
                    mode = rng.choice(("w", "a", "r+"))
                    result, number = yield from fopen(part, path, mode)
                    if name not in want and mode == "r+" or name not in want and len(want) == 6:
                        self.assertEqual(result, NO_FILE if mode == "r+" else NO_ROOM)
                        continue
                    self.assertEqual(result, 0)
                    data = want.setdefault(name, bytearray())
                    if mode == "w":
                        data.clear()
                    for _ in range(rng.randrange(4)):
                        at = rng.randrange(len(data) + 600) if mode != "a" else len(data)
                        if mode != "a":
                            self.assertEqual((yield from simple(part, rpc.FSEEK, number, at, 0)), 0)
                        if rng.random() < .3:
                            size = rng.randrange(3000)
                            result = (yield Request(part, rpc.FTRUNC, [words(number, size)]))[0]
                            before, after = bytes(data), data[:size] + bytes(max(size - len(data), 0))
                        else:
                            more = rng.randbytes(rng.randrange(1, 3000))
                            result = (yield from fwrite(part, number, more))[0]
                            before = bytes(data)
                            after = data[:at] + bytes(max(at - len(data), 0)) + more + data[at + len(more):]
                        data[:] = after
                        if blocks() > room:
                            self.assertEqual(result, NO_ROOM)
                            data[:] = before
                        else:
                            self.assertEqual(result, 0)
                    yield from simple(part, rpc.FCLOSE, number)
        for _ in range(10):
            self.do(work)
        self.assertEqual(self.saved(), {name: bytes(data) for name, data in want.items()})
        self.assertEqual(self.free, room - blocks())
        self.assertGreater(self.full, 5)

    def test_dates(self):
        """The program compares the dates of its settings with those of its last start."""
        dsp = self.attach({"/a": b"1"})
        self.call("Y", 0x6a000001)
        self.run_all()
        result, parts = self.do(lambda part: (yield Request(part, rpc.STAT, [words(3), text("/a")], [96])))
        self.assertEqual((result, struct.unpack_from("<6q", parts[0], 48)), (0, (0x6a000001, 0)*3))

    def test_changed_memory(self):
        """The ADSP writes over a request as soon as it has sent it."""
        dsp = self.connect({"/a": b"hello"})
        dsp.fills = 0
        self.assertEqual(self.finish(rpc.find())[0], 0)

    def test_broken_link(self):
        """A record that breaks the rules ends the link."""
        dsp = self.connect()
        dsp.put(bytes([200, 0, 0, 0, 0, 0, 0, 0]))
        self.assertEqual(self.run_all(), glink.FAILED)
        self.run_all()


if __name__ == "__main__":
    unittest.main()
