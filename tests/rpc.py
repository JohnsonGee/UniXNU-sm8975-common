# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""A simulated ADSP that takes calls on the channel "fastrpcglink-apps-dsp" and asks for files.

It follows the public Linux driver and Qualcomm's public library for the other side: what the
driver writes is checked here, and what the library reads is made here. A program is a generator
that yields its requests and gets (result, parts) for each."""
import struct

from bridge import Violation
import test_glink as glink
from test_qrtr import Router

PAGE, UNIT = 0x1000, 0x80
ROOT, USER, SENSORS = range(3)
REGISTRY, KERNEL, LISTENER = 0, 1, 3
REPORT_TO = 0x40a1                 # number of the part that is found by its name
NAME = b"adsp_default_listener\0"
# Methods for files
(FOPEN, FREOPEN, FFLUSH, FCLOSE, FREAD, FWRITE, FGETPOS, FSETPOS, FTELL, FSEEK, FLEN, REWIND, FEOF, FERROR, CLEARERR,
 PRINT, GETENV, SETENV, UNSETENV, FOPEN_IN, FGETS, PATHS, EXISTS, FSYNC, FREMOVE, DECRYPT, OPENDIR, CLOSEDIR, READDIR,
 MKDIR, RMDIR, STAT, FTRUNC, FRENAME) = range(34)


def need(right, what):
    if not right:
        raise Violation(what)


def scalars(method, ins, outs, handles=0):
    return method << 24 | ins << 16 | outs << 8 | handles


def words(*values):
    return struct.pack(f"<{len(values)}I", *(v & 0xffffffff for v in values))


def text(value):
    return value.encode() + b"\0"


def pack(parts):
    """Each length, then the data at a multiple of eight"""
    out = b""
    for part in parts:
        out += words(len(part))
        if part:
            out += bytes(-len(out) % 8) + part
    return out


def unpack(data, sizes):
    at, parts = 0, []
    for size in sizes:
        need(data[at:at + 4] == words(size), f"length at {at} of an answer")
        at += 4
        if size:
            need(not any(data[at:at + -at % 8]), "leftovers between two parts")
            at += -at % 8
        need(len(data) >= at + size, "an answer that is too short")
        parts.append(data[at:at + size])
        at += size
    need(at == len(data), f"{len(data) - at} bytes behind an answer")
    return parts


class Request:
    """What a program yields. part is the number of one of our parts."""

    def __init__(self, part, method, ins=(), outs=(), **raw):
        self.part, self.ins, self.outs = part, list(ins), list(outs)
        if method >= 31 and "scalars" not in raw:
            self.ins[0], method = words(method) + self.ins[0], 31
        self.scalars = raw.get("scalars", scalars(method, len(self.ins), len(self.outs)))
        self.data = raw.get("data", pack(self.ins) + words(*self.outs))


class Call:
    """One request of the driver, read from its memory as the firmware does it"""

    def __init__(self, dsp, message):
        self.dsp = dsp
        (self.process, self.thread, self.context, self.target, self.scalars, self.address,
         self.bytes) = struct.unpack("<iiQIIQQ", message)
        need(self.bytes and not (self.bytes | self.address) % PAGE, f"memory {self.address:#x}, {self.bytes:#x}")
        self.method, self.ins, outs = self.scalars >> 24, self.scalars >> 16 & 0xff, self.scalars >> 8 & 0xff
        need(not self.scalars & 0xff, "handles")
        count = self.ins + outs
        head = dsp.ram.read(self.address, 40*count + 16*8 + 64*4 + 4)
        places = list(struct.iter_unpack("<QQ", head[:16*count]))
        lists = list(struct.iter_unpack("<II", head[16*count:24*count]))
        pages = list(struct.iter_unpack("<QQ", head[24*count:40*count]))
        need(not any(head[40*count:]), "room for the ADSP is not clear")
        self.parts, before = [], self.address + len(head)
        for (place, size), (regions, entry) in zip(places, lists):
            page, extent = pages[entry]
            need(regions == bool(size), "regions")
            if not size:
                need(not (place | page | extent), "place of an empty part")
                self.parts.append((0, 0))
                continue
            at = page + place % PAGE
            need(not page % PAGE and not extent % PAGE and at % UNIT == 0, f"pages {page:#x}, {extent:#x}")
            need(at + size <= page + extent < at + size + PAGE, "pages do not fit the part")
            need(before <= at and at + size <= self.address + self.bytes, "a part is outside or over another one")
            before = at + size
            self.parts.append((at, size))

    def take(self, index):
        return self.dsp.ram.read(*self.parts[index]) if self.parts[index][1] else b""

    def give(self, index, data):
        at, size = self.parts[self.ins + index]
        need(len(data) <= size, "the ADSP writes too much")
        self.dsp.ram.write(at, data)

    def sizes(self):
        return [size for _, size in self.parts]


class RpcService(Router):
    """ram has read(address, bytes) and write(address, data) for the addresses of the ADSP. program makes
    what runs after each start."""

    def __init__(self, device, size, ram, program=None, kind=SENSORS):
        super().__init__(device, size)
        self.ram, self.program, self.kind = ram, program, kind
        self.restart()

    def restart(self):
        self.clear()
        self.attached = self.began = self.reported = False
        self.running = self.request = self.listening = None
        self.contexts = set()
        self.calls = []              # (target, method) of everything that arrived
        self.refuse = {}             # (target, method): answers that come first
        self.mute = set()
        self.count = self.first = 0x700
        self.long = 0                # the long form of an answer
        self.waiting, self.arrived = [], []
        self.fills = None            # what the ADSP leaves in the memory behind a request
        self.done = False
        self.returned_to = None

    def arrive(self, number, size, left, data):
        buffer = self.lent.get(number)
        need(buffer and not buffer[1] and size <= buffer[0] and not left, f"{size} bytes for buffer {number}")
        need(size == 40, f"request of {size} bytes")
        self.say(glink.DONE_KEEP, self.number, number)
        self.arrived.append(data)

    def work(self):
        """Do what has arrived. The kit must not be busy, because this uses the memory. False without work."""
        arrived, self.arrived = self.arrived, []
        for data in arrived:
            call = Call(self, data)
            need(call.context not in self.contexts, "a context for the second time")
            need(call.context & 0xff == self.kind, "another program")
            self.contexts.add(call.context)
            self.calls.append((call.target, call.method))
            self.obey(call)
        return bool(arrived)

    def answer(self, call, result=0):
        message = struct.pack("<Qi", call.context, result)
        if self.long:
            message += words(0, 0, 2)
        self.waiting.append(message)
        self.flush()

    def flush(self):
        while self.waiting and self.credits:
            self.send(self.waiting.pop(0))

    def read(self):
        super().read()
        self.flush()

    def obey(self, call):
        key = call.target, call.method
        if key in self.mute:
            return
        if self.refuse.get(key):
            self.answer(call, self.refuse[key].pop(0))
            return
        sizes = call.sizes()
        if key == (KERNEL, 0):
            need(call.process == 0 and sizes == [4] and call.take(0) == words(1), "who attaches")
            need(not self.attached, "attached twice")
            self.attached = True
            self.answer(call)
            return
        need(self.attached and call.process == 1 and call.thread, f"call {key} of process {call.process}")
        if key == (LISTENER, 3):
            need(sizes == [] and not self.began, "begin")
            self.began = True
            self.answer(call)
        elif key == (LISTENER, 4):
            self.listen(call)
        elif key == (REGISTRY, 0):
            length, room = struct.unpack("<II", call.take(0))
            need((sizes, call.take(1)) == ([8, length, 8, room], NAME), "name of a part")
            call.give(0, words(REPORT_TO, 0))
            self.answer(call)
        elif key == (REPORT_TO, 0):
            need(sizes == [] and (LISTENER, 4) in self.calls and not self.reported, "nobody listens yet")
            self.reported = True
            self.answer(call)
            if self.program:
                self.run(self.program())
        else:
            raise Violation(f"call {key}")

    # Requests

    def run(self, program):
        self.running, self.done, self.returned_to = program, False, None
        self.step(None)

    def step(self, value):
        try:
            self.request = self.running.send(value)
        except StopIteration as end:
            self.running, self.done, self.returned_to = None, True, end.value
            return
        self.count += 1
        if self.listening:
            self.ask()

    def ask(self):
        call, self.listening = self.listening, None
        request, room = self.request, call.sizes()[3]
        call.give(0, words(self.count, request.part, request.scalars, len(request.data)))
        call.give(1, request.data[:room])
        self.answer(call)
        if self.fills is not None:
            call.give(1, bytes([self.fills])*room)

    def listen(self, call):
        need(self.began and not self.listening, "two calls wait for requests")
        sizes = call.sizes()
        need(len(sizes) == 4 and sizes[0] == sizes[2] == 16, f"parts {sizes}")
        context, result, length, room = struct.unpack("<IiII", call.take(0))
        need((length, room) == (sizes[1], sizes[3]), "lengths of the parts")
        need(not any(call.take(2)) and not any(call.take(3)), "what comes out is not clear")
        self.listening = call
        if context == 0:
            need((result, length) == (-1, 0), "an answer to nothing")
            if self.request:
                self.ask()           # nobody has answered it
            return
        need(self.request and context == self.count, f"answer to request {context:#x}")
        request, self.request = self.request, None
        parts = None
        if result:
            need(length == 0, "an error with data")
        else:
            parts = unpack(call.take(1), request.outs)
        self.step((result, parts))


# What programs do

def find(name="apps_std"):
    result, parts = yield Request(0, 0, [words(len(name) + 1, 64), text(name)], [8, 64])
    number, error = struct.unpack("<Ii", parts[0]) if not result else (0, result)
    return number, error


def fopen(part, name, mode="r"):
    result, parts = yield Request(part, FOPEN, [words(len(name) + 1, len(mode) + 1), text(name), text(mode)], [4])
    return result, struct.unpack("<I", parts[0])[0] if parts else None


def fopen_in(part, name, mode="r", folder="ADSP_LIBRARY_PATH", cut=";"):
    values = folder, cut, name, mode
    result, parts = yield Request(part, FOPEN_IN, [words(*(len(v) + 1 for v in values)), *map(text, values)], [4])
    return result, struct.unpack("<I", parts[0])[0] if parts else None


def fread(part, number, size):
    result, parts = yield Request(part, FREAD, [words(number, size)], [8, size])
    if result:
        return result, None, None
    count, end = struct.unpack("<II", parts[0])
    need(count <= size and not any(parts[1][count:]), "leftovers behind what was read")
    return 0, parts[1][:count], end


def fwrite(part, number, data, size=None):
    """Returns the error and how much was written."""
    result, parts = yield Request(part, FWRITE, [words(number, len(data) if size is None else size), data], [8])
    return result, struct.unpack("<II", parts[0])[0] if parts else None


def frename(part, old, new):
    sizes = len(old) + 1, len(new) + 1
    return (yield Request(part, FRENAME, [words(*sizes), text(old), text(new)]))[0]


def fremove(part, name):
    return (yield Request(part, FREMOVE, [words(len(name) + 1), text(name)]))[0]


def save(part, folder, name, data, size=0x1000):
    """Replace a file as the program for sensors does: write another one first and then give it the name."""
    result, number = yield from fopen_in(part, folder + "fstempfile", "w")
    for at in range(0, len(data), size):
        if result:
            break
        result, count = yield from fwrite(part, number, data[at:at + size])
        need(result or count == len(data[at:at + size]), f"writing {name}")
    if number:
        need((yield from simple(part, FCLOSE, number)) == 0, f"closing {name}")
    return result or (yield from frename(part, folder + "fstempfile", folder + name))


def simple(part, method, *values, out=""):
    """Numbers go in, and one may come out."""
    size = struct.calcsize("<" + out)
    result, parts = yield Request(part, method, [words(*values)], [size] if out else [])
    return (result, struct.unpack("<" + out, parts[0])[0] if parts else None) if out else result


def load(part, name, size=0x1000):
    """A whole file, or None. The steps are those of the program for sensors: size, open, read, close."""
    result, parts = yield Request(part, STAT, [words(len(name) + 1), text(name)], [96])
    if result:
        return None
    result, number = yield from fopen_in(part, name, "rb" if name.endswith(".bin") else "r")
    need(not result, f"{name} is there, but it does not open")
    data, expected = b"", struct.unpack_from("<Q", parts[0], 40)[0]
    while True:
        result, more, end = yield from fread(part, number, size)
        need(not result, f"reading {name}")
        data += more
        if end:
            break
    need((yield from simple(part, FCLOSE, number)) == 0 and len(data) == expected, f"closing {name}")
    return data


def sensors(config="/vendor/etc/sensors/sns_reg_config", folder="/odm/etc/sensors/config/", size=0x1000):
    """What the firmware for sensors reads at its start: settings, a list, and the files in it. Returns
    the contents of those that it found."""
    part, error = yield from find()
    if error:
        return {}
    settings = yield from load(part, config, size)
    if settings is None:
        return {}
    names = [line.split("=", 1)[1] for line in settings.decode().splitlines() if line.startswith("list=")]
    found = {}
    for listed in names:
        for name in ((yield from load(part, listed, size)) or b"").decode().split():
            data = yield from load(part, folder + name, size)
            if data is not None:
                found[name] = data
    return found
