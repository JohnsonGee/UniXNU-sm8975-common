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
from rpc import fopen, fopen_in, fread, load, simple, text, words
import test_glink as glink
from test_qrtr import Large

ATTACH, BEGIN, FIND, REPORT, READY = range(5)
NONE, NO_FILE, BAD_NUMBER, NO_MEMORY, BAD_REQUEST, UNKNOWN, BAD_VALUE, TOO_MANY, READ_ONLY = \
    0, 2, 9, 12, 14, 20, 22, 24, 30
STREAM = 5 << 56                 # number of the stream at the IOMMU
BASES = STREAM | 0x4000_0000, STREAM | 0x4100_0000
SIZES = 0x1000, 0x6000
CONFIG, FOLDER = "/vendor/etc/sensors/sns_reg_config", "/odm/etc/sensors/config/"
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
    source = RemoteBridge.source + " ArtRemote/Rpc.c ArtRemote/Files.c"
    harness = "rpc.c"
    sizes = SIZES

    def attach(self, files=(), program=None, sizes=SIZES, lent=(64, 64, 64), ring=0x1000):
        device = self.start(Large())
        self.assertEqual(self.call("o", device.size), [1])
        self.sizes, self.files = sizes, dict(files)
        for i, (base, size) in enumerate(zip(BASES, sizes)):
            self.call("B", i, base & 0xffffffff, base >> 32, size)
        for name, data in self.files.items():
            self.call("A", len(name), *name.encode(), len(data), *data)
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
        for size in 1, 7, 255, 256, 1279, 1280, 1281, SIZES[1] - 0x1000 - 32:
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
            for size in SIZES[1] - 0x1000, 0x10000, 0x7fffffff:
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
            yield dict(data=good.data + bytes(1024 - len(good.data) + 1))  # longer than there is room for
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
