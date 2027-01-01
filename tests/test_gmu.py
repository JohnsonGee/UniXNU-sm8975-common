# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the GMU kit against a simulated processor with its memories, power controller and bus."""
from pathlib import Path
import random
import struct
import subprocess
import tempfile
import unittest

from bridge import KIT, ONES, ROOT, Bridge, Violation
from test_rpmh import ARC, BCM, database, levels

GPU = ROOT / "kits/ArtGpu"
POLLS = 30
PAGE, TCM = 0x1000, 0x4000
MAIL, MAIL_WORD, MAIL_ANSWER = 0x100000, 0x100004, 0x100008
STOPPED, GX_ON, ACTIVE = range(3)
WATCHDOG, FENCE, BUS, CRASH = 1 << 0, 1 << 3, 1 << 5, 1 << 15
DATA = 0xefbeadde


def reg(word):
    """Registers by the numbers in the vendor driver, which count words."""
    return word * 4


def rscc(word):
    return 0x50000 + word * 4


ITCM, DTCM = reg(0x1b400), reg(0x1c400)
STATE, CX_NEXT, RESET, RESULT, COUNTERS = map(reg, (0x1f7e9, 0x1f7ed, 0x1f800, 0x1f81c, 0x1fc10))
QUEUES_STATUS, QUEUES, QUEUES_START = map(reg, (0x1f980, 0x1f985, 0x1f986))
HOST_CLEAR, HOST, HOST_MASK, TO_GMU = map(reg, (0x1f991, 0x1f992, 0x1f993, 0x1f994))
LOG, KEPT = map(reg, (0x1f9c8, 0x1f9c9))
POWER_CLEAR, POWER, POWER_MASK, SLEEP, AWAKE, PROCESSOR, KEEP_ON, FENCES = map(
    reg, (0x23b04, 0x23b05, 0x23b06, 0x23b07, 0x23b08, 0x23b0c, 0x23b10, 0x23b14))
HALT, HALTED, RESTART, RESTARTED, DOMAINS = map(reg, (0x3c45, 0x3c46, 0x3c49, 0x3c4a, 0x27883))
ASLEEP, RSCC_BUSY = rscc(0x4), rscc(0x101)
VOTES = [rscc(0x34a + 0xa8 * i) for i in range(10)]

# What gen8_gmu_register_config and gen8_gmu_irq_enable of msm_kgsl.ko write before the
# processor starts, without the two optional registers and the three that depend on the board.
# SHA-256 31ba80f011f33c9af9ccababfbac8ce49bb45d36d7b3dec3fae1475c87349dd0
SETUP = {reg(word): value for word, value in {
    0x1f7e9: 0xf, 0x1f7ed: 1, 0x1f7ec: 1, 0x1f81c: 0, 0x1f801: 2, 0x1f984: 1, 0x23b11: 0x80c808c0, 0x1f82d: 0x4052,
    0x3c03: 0x71e20, 0x3c04: 0x71e20, 0x3c05: 0x71e20, 0x3c06: 0x71e20, 0x3c00: 0x20023020, 0x1f50b: 0x33, 0x3c45: 8,
    0x1f9ca: 0x080b0100, 0x1f40f: 1, 0x1f400: 1, 0x1f401: 1, 0x1f993: 0xffff7ff9, 0x23b06: 0xffffffd6}.items()}
BOARD = {QUEUES: 0x60010000, LOG: 0x60020000 | 3}
READABLE = {STATE, RESET, RESULT, QUEUES_STATUS, HOST, KEPT, POWER, AWAKE, PROCESSOR, HALTED, RESTARTED, DOMAINS,
            ASLEEP, RSCC_BUSY, *VOTES}


# Firmware files

def record(address, kind, value, data=b"", length=None):
    return struct.pack("<4I", address, len(data) if length is None else length, kind, value) + data


def noise(seed, size):
    return random.Random(seed).randbytes(size)


VERSIONS = [record(0, 2 + i, v) for i, v in enumerate((0x50060019, ONES, 0x50000039, 0, 0x20070001))]
CAPABILITIES = [record(0, 2, 0, b"\x01"), record(0, 3, 0, b"\x02\x03")]
# The shape of the real file: memory inside and outside of the processor, then four blocks.
SPANS = {0x4000: 0x1010, 0x100000: 0x900, 0x60000000: 0x1000, 0x60001000: 0x2000}
MEMORY = [record(0, 1, 0x210), record(0x210, 1, 0x3c98), *(record(a, 1 if a < 1 << 24 else 7, n) for a, n in SPANS.items()),
          record(0x10004000, 1, 0x2cc8), record(0x10007fdc, 1, 0x18)]
BLOCKS = {0: noise(1, 0x210), 0x3c00: noise(6, 8), 0x4000: noise(2, 0x1010), 0x10004000: noise(7, 8),
          0x10007f98: noise(3, 0x28), 0x10007fdc: noise(4, 0x18)}
CONTENTS = [record(a, DATA, DATA, d) for a, d in BLOCKS.items()]
FILE = b"".join(VERSIONS + CAPABILITIES + MEMORY + CONTENTS)
# First word of the pool, address and size. The pages of the last one hold two spans.
REGIONS = [(0, 0x4000, 2 * PAGE), (2 * PAGE // 4, 0x100000, PAGE), (3 * PAGE // 4, 0x60000000, 3 * PAGE)]
LOGS = (8 * PAGE // 4, 0x60020000, 4 * PAGE)
SPARE = 6 * PAGE // 4            # two pages
NO_AVERAGE = 0xffff0000


def parse(data):
    """Independent reading of the file. Returns None or the numbers that the harness prints."""
    at, versions, spans, blocks = 0, {}, [], []

    def tcm(address, size):
        return any(base <= address and address + size <= base + TCM for base in (0, 0x10004000))

    def clash(address, size, others):
        return any(address < a + n and a < address + size for a, n, _ in others)
    while at < len(data):
        if len(data) - at < 16:
            return None
        address, size, kind, value = struct.unpack_from("<4I", data, at)
        at += 16
        if size > len(data) - at:
            return None
        if kind in (1, 7) and not size:
            if not value or address % 4 or value % 4 or address + value > 1 << 32:
                return None
            if not tcm(address, value):
                if clash(address, value, spans + [(0, TCM, 0), (0x10004000, TCM, 0)]) or len(spans) == 12:
                    return None
                spans.append((address, value, 0))
        elif kind in range(2, 7) and not size:
            if address:
                return None
            versions[kind] = value
        elif kind == DATA and size:
            if value != DATA or address % 4 or size % 4 or address + size > 1 << 32 or len(blocks) == 8 or \
                    clash(address, size, blocks):
                return None
            blocks.append((address, size, at))
        elif not (kind in (2, 3) and size in (1, 2) and not address and not value):
            return None
        at += size
    if not all(tcm(a, n) or any(s <= a and a + n <= s + m for s, m, _ in spans) for a, n, _ in blocks):
        return None
    if 0 not in [a for a, _, _ in blocks] or not versions.get(2) or not versions.get(6):
        return None
    return [versions[2], versions.get(4, 0), versions[6], len(spans), *sum(map(list, spans), []),
            len(blocks), *sum(map(list, blocks), [])]


# Power tables

RAILS = {"gfx.lvl": [0, 16, 48, 52, 56, 64, 80, 128, 192, 224, 256, 320, 384, 416],
         "gmxc.lvl": [0, 48, 64, 80, 128, 192, 256, 384], "gbx.lvl": [0, 48, 64, 128, 192, 256, 384],
         "cx.lvl": [0, 16, 48, 64, 128, 192, 256, 384, 416], "mx.lvl": [0, 48, 64, 128, 192, 256, 384]}
PORTS = {"SH0": (600000, 32, 1), "MC0": (200000, 4, 2), "ACV": (1, 0, 2), "CN0": (150000, 8, 3)}
ADDRESSES = {name: 0x30000 + 0x10 * i for i, name in enumerate(RAILS)} | \
    {name: 0x50000 + 0x8 * i for i, name in enumerate(PORTS)}
POINTS = [(222000, 48), (342000, 56), (422000, 64), (500000, 80), (578000, 128), (693000, 192), (759000, 224),
          (801000, 225), (951000, 320), (1025000, 384)]
CLOCKS = [(556000, 50), (788000, 64), (825000, 192), (880000, 384), (917000, 416)]
RATES = [0, 2136718, 5285156, 6074218, 6671875, 8171875, 10687500, 12449218, 14398437, 16500000, 18671875, 20832031]


def listing(rails=RAILS, ports=PORTS, pad=8):
    return database([(ARC, [(n, ADDRESSES[n], levels(*rails[n], pad=pad)) for n in rails]),
                     (BCM, [(n, ADDRESSES[n], struct.pack("<IH2B", *ports[n], 0)) for n in ports])])


def tables(rails=RAILS, ports=PORTS, points=POINTS, clocks=CLOCKS, rates=RATES):
    """Both payloads as the vendor driver computes them, or None for a request that no level satisfies."""
    def first(name, level):
        return next((i for i, v in enumerate(rails[name]) if v >= level), None)

    def last(name, level):
        found = first(name, level)
        return len(rails[name]) - 1 if found is None else found

    def rail(name, second, level):
        index = first(name, level)
        return None if index is None else rails[name][index] << 16 | last(second, rails[name][index]) << 8 | index

    def rate(name, kbps, port):
        unit, width, _ = ports[name]
        value = min(0x3fff, max(1, kbps * width // port * 1000 // unit)) if kbps else 0
        return (1 << 29 | value << 14 | value) if value else 0
    clock = [0, 1, len(points) + 1, 3, 0, ONES, 0]
    for khz, level in points:
        vote = rail("gfx.lvl", "gmxc.lvl", level)
        if vote is None:
            return None
        clock += [vote, 0xfc0fc0ff | last("gbx.lvl", vote >> 16) << 20 | last("mx.lvl", level) << 8, khz]
    clock += [len(clocks) + 1, 2]
    for khz, level in [(0, 0)] + clocks:
        vote = rail("cx.lvl", "mx.lvl", level)
        if vote is None:
            return None
        clock += [vote, khz]
    domains = [ports[n][2] for n in ("SH0", "MC0", "ACV")]
    commit = [domains[0] != domains[1], domains[1] != domains[2], True]
    fast = next((i for i, v in enumerate(rates) if v >= 16500000), len(rates) - 1)
    band = [len(rates), 1, 3, 1, sum(c << i for i, c in enumerate(commit))]
    band += [ADDRESSES["CN0"], 0, 0, 0, 0, 0, 1 << 30, 0, 0, 0, 0, 0, 1 << 30 | rate("CN0", 100, 4), 0, 0, 0, 0, 0]
    band += [ADDRESSES["SH0"], ADDRESSES["MC0"], ADDRESSES["ACV"], 0, 0, 0, 0, 0]
    for i, kbps in enumerate(rates):
        row = [rate("SH0", kbps, 32), rate("MC0", kbps, 4), (1 << 29 | (4 if i >= fast else 0)) if kbps else 0]
        band += [v | c << 30 for v, c in zip(row, commit)] + [0] * 5
    return clock, band + [0] * (159 - len(band))


CLOCK_TABLE, RATE_TABLE = tables()


class Gmu:
    """The GMU by register offset, with the firmware reduced to what the host can see."""

    def __init__(self, delay=2):
        self.time, self.delay, self.events = 0, delay, []
        self.r = {RESET: 1, AWAKE: 0, DOMAINS: 3 << 3, HALTED: 0, HOST: 0, POWER: 0}
        self.tcm = {}
        self.config = {}
        self.polled = set()      # votes that were looked at
        self.writes, self.mail, self.letter = [], [], None
        self.stuck = set()       # events that never come
        self.accesses = 0
        self.dies = None         # the access at which the block stops to answer
        self.dead = False
        self.loses = None        # the write that gets lost
        self.injected = False    # a wrong setup is then a broken start instead of a mistake of the kit
        self.refuses = None      # the message that gets a bad answer
        self.result = 0xffff0100
        self.booted = self.told = self.held = self.slumbers = self.gx = self.sleeping = False
        self.worked = False      # GX has been on, before that the RSCC ignores a request
        self.drowsy = False      # the RSCC has got a request to sleep and none to wake
        self.quiet = True        # nobody can use the memory
        self.awake_value = 0x1234

    def running(self):
        return not self.r[RESET]

    def check(self, condition, rule):
        if not condition and not self.injected:
            raise Violation(rule)

    def after(self, name, action):
        if name not in self.stuck:
            self.events.append((self.time + self.delay, action))

    def tick(self):
        self.time += 1
        due = [action for time, action in self.events if time <= self.time]
        self.events = [(time, action) for time, action in self.events if time > self.time]
        for action in due:
            action()

    def set(self, offset, bits, mask=0):
        self.r[offset] = self.r.get(offset, 0) & ~mask | bits

    def gone(self):
        self.accesses += 1
        if self.accesses == self.dies:
            self.dead = self.injected = True
        return self.dead

    # Firmware

    def boots(self):
        expected = {**SETUP, **BOARD, KEPT: self.r.get(KEPT, 0)}
        good = self.config == expected and self.tcm == TCM_CONTENTS
        self.check(good, f"wrong setup {({hex(k): hex(v) for k, v in (self.config.items() ^ expected.items())})}")
        if good and self.running():
            self.booted = True
            self.r[RESULT] = self.result
            self.r[KEPT] = self.awake_value

    def takes_queues(self):
        if self.booted:
            self.r[QUEUES_STATUS] = 1

    def holds(self):
        if self.booted and self.told:
            self.held = self.gx = True
            self.set(DOMAINS, 0, 3 << 3)
            self.set(HOST, 1 << 31)

    def lets_go(self):
        self.held = False
        self.r[STATE] = 0
        if "gx" not in self.stuck:
            self.toggle()

    def message(self):
        kind, words = self.letter
        self.letter = None
        if self.dead or not self.booted or self.refuses == kind:
            return 0
        order = [m[0] for m in self.mail]
        if kind == 15:
            self.check(order == [] and words == CLOCK_TABLE, "clock table")
        elif kind == 3:
            self.check(order == [15] and words == RATE_TABLE, "rate table")
        elif kind == 14:
            self.check(order == [15, 3] and words == [0], "start of the firmware")
        elif kind == 30:
            self.check(order[:3] == [15, 3, 14] and not self.slumbers and words[0] == 1 and
                       1 <= words[1] <= len(POINTS) and 1 <= words[2] - NO_AVERAGE < len(RATES), "vote")
            self.told = True
        elif kind == 10:
            self.check(self.held and words == [] and 10 not in order, "announcement of the GPU")
            self.worked = True
        elif kind == 33:
            self.check(not self.held and self.told and self.r.get(COUNTERS) == 0 and
                       words == [self.last[2], self.last[1]], "slumber")
            self.slumbers = True
        else:
            raise Violation(f"message {kind}")
        if kind == 30:
            self.last = words
        self.mail.append((kind, words))
        return 1

    def naps(self):
        if self.slumbers and self.r.get(KEEP_ON) == 0 and self.r.get(CX_NEXT) == 1:
            self.set(PROCESSOR, 0, 1 << 30)

    # Registers

    def read(self, offset):
        if self.gone():
            if offset == MAIL_ANSWER:
                self.letter = None
                return 0
            return ONES
        if offset == MAIL_ANSWER:
            return self.message()
        if ITCM <= offset < ITCM + TCM or DTCM <= offset < DTCM + TCM:
            self.check(self.r[RESET] == 1, "TCM of a running processor")
            return self.tcm.get(offset, 0)
        if offset not in READABLE:
            raise Violation(f"read of {offset:x}")
        if offset in VOTES:
            self.polled.add(offset)
        return self.r.get(offset, 0)

    def write(self, offset, value):
        if offset == MAIL:
            self.letter = (value, [])
            return
        if offset == MAIL_WORD:
            self.letter[1].append(value)
            return
        if self.gone():
            return
        self.writes.append((offset, value))
        if len(self.writes) == self.loses:
            self.injected = True
            return
        if ITCM <= offset < ITCM + TCM or DTCM <= offset < DTCM + TCM:
            self.check(self.r[RESET] == 1 and not self.sleeping, "write to a TCM")
            self.tcm[offset] = value
        elif offset == RESET:
            self.resets(value)
        elif offset in (HOST_CLEAR, POWER_CLEAR):
            self.set(HOST if offset == HOST_CLEAR else POWER, 0, value)
        elif offset == TO_GMU:
            self.check(self.booted and value in (1, 1 << 30, 1 << 31), "signal to the GMU")
            if value == 1 << 30:
                self.check(self.told and not self.held, "hold")
                self.r[STATE] = 2
                self.after("hold", self.holds)
            elif value == 1 << 31:
                self.after("idle", self.lets_go)
        elif offset == QUEUES_START:
            self.check(self.booted and value == 1, "start of the queues")
            self.after("queues", self.takes_queues)
        elif offset == SLEEP:
            self.check(self.r[RESET] == 1 and value in (0, 1, 2), "sleep of a running processor")
            self.r[SLEEP] = value
            if value == 1:
                self.check(self.worked and not self.sleeping, "needless sleep")
                self.drowsy = True
                # GX keeps it awake.
                self.after("sleep", lambda: self.gx or self.sleeps(True))
            elif value == 2:
                self.check(self.drowsy, "wake without sleep")
                self.after("wake", lambda: self.sleeps(False))
        elif offset == HALT and value != 8:
            self.check(self.r[RESET] == 1 and value in (0, 1, 2), "halt of a running processor")
            if self.r.get(FENCES) == 7:
                self.check(value == 2 and self.r.get(RESTART) == 1 and
                           (self.r.get(RESTARTED) == 1 or "restart" in self.stuck), "halt without a restart of the bus")
            if value:
                self.after("clients" if value == 1 else "arbiter", lambda: self.halts(value))
            self.r[HALTED] = 0
        elif offset == RESTARTED:
            self.check(value == 0, "answer of the bus")
            self.r[RESTARTED] = 0
            self.after("restart", lambda: self.set(RESTARTED, 1))
        elif offset == RESTART:
            self.check(value == 1 and self.r[RESET] == 1, "restart of the bus")
            self.r[RESTART] = 1
        elif offset in (COUNTERS, KEEP_ON, FENCES):
            self.check(offset != FENCES or value == 7 and self.polled == set(VOTES), "fence before the votes")
            self.r[offset] = value
            self.after("nap", self.naps)
        else:
            self.check(offset in SETUP or offset in BOARD or offset == KEPT, f"write to {offset:x}")
            masks = offset in (HOST_MASK, POWER_MASK) and value == ONES
            self.check(self.r[RESET] == 1 or offset == CX_NEXT or masks, f"setup {offset:x} of a running processor")
            self.config[offset] = self.r[offset] = value
            self.polled = set()
            if offset == CX_NEXT:
                self.after("nap", self.naps)

    def resets(self, value):
        self.check(value in (0, 1), "reset")
        if value:
            forced = self.r.get(CX_NEXT) == 1 and self.r.get(FENCES) == 7 and self.r.get(KEEP_ON) == 0
            calm = self.slumbers and not self.r.get(PROCESSOR, 0) >> 30 & 1
            self.check(not self.running() or forced or calm, "reset of a busy processor")
            self.r[RESET] = 1
            self.booted = self.told = self.held = False
        else:
            self.check(not self.sleeping and not self.r.get(SLEEP), "start without the RSCC")
            self.r[RESET] = 0
            self.r.update({FENCES: 0, RESULT: 0, QUEUES_STATUS: 0, PROCESSOR: 1 << 30, STATE: 0, COUNTERS: 1,
                           KEEP_ON: 1, CX_NEXT: 0, **dict.fromkeys(VOTES, 1 if "votes" not in self.stuck else 0)})
            self.mail, self.slumbers, self.quiet = [], False, False
            self.after("boot", self.boots)

    def sleeps(self, asleep):
        self.sleeping = self.drowsy = asleep
        self.r[ASLEEP] = asleep << 30
        self.r[AWAKE] = (not asleep) << 1
        if asleep and self.slumbers:
            self.lets_go()

    def halts(self, part):
        self.r[HALTED] |= part
        if part == 2 and not self.running():
            self.quiet = True

    def toggle(self):
        """The board turns GX on and off."""
        self.gx = False
        self.set(DOMAINS, 3 << 3)

    def cycle(self):
        """The board turns both domains off and on again. The RSCC keeps its state."""
        self.check(not self.gx and not (self.sleeping and self.r.get(SLEEP)), "domains off too early")
        keep = {ASLEEP: self.r.get(ASLEEP, 0), DOMAINS: 3 << 3}
        self.r = {RESET: 1, AWAKE: 0, HALTED: 0, HOST: 0, POWER: 0, **keep}
        self.tcm, self.config, self.events, self.writes = {}, {}, [], []


def tcm_contents():
    found = {}
    for address, data in BLOCKS.items():
        base = {0: ITCM, 1: DTCM - 0x10004000}.get(0 if address < TCM else 1 if address >= 0x10004000 else 2)
        if base is not None:
            for i, (word,) in enumerate(struct.iter_unpack("<I", data)):
                found[base + address + 4 * i] = word
    return found


TCM_CONTENTS = tcm_contents()


class Kit(Bridge):
    source = "ArtGpu/Gmu.c ArtGpu/GmuImage.c ArtGpu/GmuPower.c ArtPower/Rpmh.c"
    harness = "gmu.c"

    # Calls

    def begin(self, **options):
        device = self.start(Gmu(**options))
        self.assertEqual(self.build()[:2], [0, 1])
        self.assertTrue(self.ok("o", POLLS))
        return device

    def ok(self, op, *values):
        return self.call(op, *values)[0]

    def build(self, db=None, points=POINTS, clocks=CLOCKS, rates=RATES):
        db = listing() if db is None else db
        return self.call("p", len(db), *db, len(points), *sum(points, ()), len(clocks), *sum(clocks, ()), len(rates),
                         *rates)

    def load(self, file=FILE, regions=REGIONS, log=LOGS, queues=BOARD[QUEUES]):
        return self.ok("l", queues, *log, len(regions), *sum(regions, ()), len(file), *file)

    def steps(self):
        """Everything up to a GPU that may be used, as (name, call)."""
        return [("load", self.load), ("start", lambda: self.ok("s")), ("begin", lambda: self.ok("b", 3, 4)),
                ("hold", lambda: self.ok("h"))]

    def run_to(self, last):
        for name, step in self.steps():
            self.assertEqual(step(), 1, name)
            if name == last:
                return

    def fail_at(self, last):
        for name, step in self.steps():
            if name == last:
                self.assertEqual(step(), 0, name)
                return
            self.assertEqual(step(), 1, name)

    def check_over(self, device, result=STOPPED):
        """Only a stop is accepted, and afterwards the memory is free."""
        for op, *values in (("s",), ("b", 1, 1), ("v", 1, 1), ("h",), ("o", POLLS)):
            self.assertEqual(self.ok(op, *values), 0, op)
        self.assertEqual(self.load(), 0)
        self.assertEqual(self.ok("x"), result)
        self.assertTrue(device.quiet)
        self.assertEqual(device.r[RESET], 1)

    # Firmware file

    def image(self, data):
        numbers = self.call("i", len(data), *data)
        return numbers[1:] if numbers[0] else None

    def test_image(self):
        self.start(Gmu())
        found = self.image(FILE)
        self.assertEqual(found, parse(FILE))
        self.assertEqual(found[:4], [0x50060019, 0x50000039, 0x20070001, 4])
        self.assertEqual(found[4:16:3], list(SPANS))
        self.assertEqual(found[17::3], list(BLOCKS))
        for start, size in zip(found[19::3], map(len, BLOCKS.values())):
            self.assertIn(FILE[start:start + size], BLOCKS.values())

    def test_rejected_images(self):
        self.start(Gmu())

        def refused(*parts):
            data = b"".join(parts)
            self.assertIsNone(parse(data), "model")
            self.assertIsNone(self.image(data))
        for size in list(range(0, len(FILE), 97)) + [len(FILE) - 1]:
            refused(FILE[:size])
        refused(FILE, b"\0")
        rest = VERSIONS + CAPABILITIES + MEMORY
        refused(*rest, *CONTENTS[1:])                                  # no vectors
        refused(*VERSIONS[1:], *MEMORY, *CONTENTS)                     # no version
        refused(*VERSIONS[:4], *MEMORY, *CONTENTS)
        refused(FILE, CONTENTS[0])                                     # twice
        refused(FILE, record(0x5000, DATA, DATA, bytes(0x14)))         # only partly in a span
        refused(FILE, record(0x200000, DATA, DATA, bytes(4)))          # outside of any span
        refused(FILE, record(0x3ffc, DATA, DATA, bytes(8)))            # from a TCM into a span
        refused(FILE, record(0x100002, DATA, DATA, bytes(4)))          # alignment
        refused(FILE, record(0x100000, DATA, DATA, bytes(6)))
        refused(FILE, record(0x100000, DATA, 0, bytes(4)))
        refused(FILE, record(0, DATA, DATA))
        refused(FILE, record(4, 2, 1), record(0, 8, 1))
        refused(FILE, record(4, 2, 1))                                 # version with an address
        refused(FILE, record(0, 2, 0, bytes(3)), record(0, 4, 0, b"\1"))
        refused(FILE, record(0, 2, 0, bytes(3)))
        refused(FILE, record(0, 4, 0, b"\1"))
        refused(FILE, record(0, 2, 1, b"\1"))
        refused(FILE, record(4, 2, 0, b"\1"))
        for address, size in ((0x3000, 0x2000), (0x10003000, 0x2000), (0x10003000, 0x6000), (0x4ffc, 4), (0x200000, 0),
                              (0x200002, 4), (0x200000, 6), (0xfffffffc, 8)):
            refused(FILE, record(address, 1, size))
        refused(FILE, *(record(0x200000 + 0x1000 * i, 1, 4) for i in range(9)))
        refused(FILE, *(record(0x100000 + 4 * i, DATA, DATA, bytes(4)) for i in range(5)))
        refused(FILE[:-0x18 - 16], struct.pack("<4I", 0x10007fdc, ONES, DATA, DATA), bytes(0x18))
        # The last word of the address space is a valid place, and spans may touch on both sides.
        for address, size in ((0xfffffffc, 4), (0xff000, 0x1000), (0x100900, 4), (TCM + 0x1010, 4)):
            edge = FILE + record(address, 1, size)
            self.assertEqual(self.image(edge), parse(edge))
            self.assertIsNotNone(parse(edge))

    def test_damaged_images(self):
        self.start(Gmu())
        rng = random.Random(850)
        small = b"".join([*VERSIONS, *CAPABILITIES, *MEMORY, *(record(a, DATA, DATA, d[:8]) for a, d in BLOCKS.items())])
        seen = {True: 0, False: 0}
        for _ in range(1500):
            data = bytearray(small)
            for _ in range(rng.randrange(1, 3)):
                data[rng.randrange(len(data))] = rng.choice((0, 1, 4, 7, 0xff, rng.randrange(256)))
            expected = parse(bytes(data))
            self.assertEqual(self.image(bytes(data)), expected)
            seen[expected is not None] += 1
        self.assertGreater(min(seen.values()), 200)

    # Tables

    def test_tables(self):
        self.start(Gmu())
        found = self.build()
        clock, band = tables()
        self.assertEqual(found, [0, 1, len(POINTS) + 1, len(RATES), len(clock), *clock, *band])
        self.assertEqual(len(clock), 6 + 3 * (len(POINTS) + 1) + 2 * (len(CLOCKS) + 1))
        # 342 MHz at level 56 by hand: gfx 56 is entry 4, gmxc 64 entry 2, gbx 64 and mx 64 entry 2.
        self.assertEqual(clock[10:13], [56 << 16 | 2 << 8 | 4, 0xfc0fc0ff | 2 << 20 | 2 << 8, 342000])

    def test_table_limits(self):
        self.start(Gmu())
        most = [(100 + i, 48 + i) for i in range(31)], [(100 + i, 16 + i) for i in range(15)], list(range(16))
        found = self.build(points=most[0], clocks=most[1], rates=most[2])
        self.assertEqual(found[1:5], [1, 32, 16, 134])
        self.assertEqual(found[5:], sum(tables(points=most[0], clocks=most[1], rates=most[2]), []))
        # The performance mode of ACV starts exactly here, and a list may use all 32 entries.
        edge = [0, 16499999, 16500000]
        self.assertEqual(self.build(rates=edge)[5:], sum(tables(rates=edge), []))
        full = {**RAILS, "gfx.lvl": list(range(0, 320, 10))}
        found = self.build(listing(rails=full, pad=0), points=[(5, 1), (6, 310)])
        self.assertEqual(found[5:], sum(tables(rails=full, points=[(5, 1), (6, 310)]), []))
        good = {"points": POINTS, "clocks": CLOCKS, "rates": RATES}
        for change in ({"points": []}, {"points": most[0] + [(200, 100)]}, {"clocks": []},
                       {"clocks": most[1] + [(200, 100)]}, {"rates": [0]}, {"rates": []}, {"rates": list(range(17))},
                       {"rates": [1, 2]}, {"rates": [0, 0]}, {"rates": [0, 0, 5]}, {"rates": [0, 5, 5]}, {"rates": [0, 5, 4]},
                       {"points": [(5, 48), (5, 64)]}, {"points": [(5, 64), (6, 48)]}, {"points": [(0, 48)]}, {"points": [(5, 0)]},
                       {"points": [(5, 417)]}, {"clocks": [(5, 417)]}, {"clocks": [(5, 64), (4, 64)]}):
            self.assertEqual(self.build(**{**good, **change}), [0, 0], change)

    def test_supply(self):
        self.start(Gmu())
        for name in RAILS:
            rest = {n: v for n, v in RAILS.items() if n != name}
            self.assertEqual(self.build(listing(rails=rest)), [4, 0], name)
        for name in PORTS:
            rest = {n: v for n, v in PORTS.items() if n != name}
            self.assertEqual(self.build(listing(ports=rest)), [4, 0], name)
            if name != "ACV":
                for empty in ((0, 4, 0), (1000, 0, 0)):
                    self.assertEqual(self.build(listing(ports={**PORTS, name: empty})), [0, 0], name)
        # A name under the wrong kind of resource
        rest = {n: v for n, v in PORTS.items() if n != "MC0"}
        db = database([(ARC, [(n, ADDRESSES[n], levels(*v)) for n, v in RAILS.items()] + [("MC0", 0x300f0, levels(0, 1))]),
                       (BCM, [(n, ADDRESSES[n], struct.pack("<IH2B", *v, 0)) for n, v in rest.items()])])
        self.assertEqual(self.build(db), [3, 0])
        self.assertEqual(self.build(b"\0" * 8), [2, 0])

    def test_random_tables(self):
        self.start(Gmu())
        rng = random.Random(8975)
        seen = set()
        for _ in range(300):
            rails = {n: [0] * (rng.random() < .8) + sorted(rng.sample(range(1, 450), rng.randrange(1, 31))) for n in RAILS}
            ports = {n: (rng.choice((1, 1000, 600000, rng.randrange(1, 1 << 32))), rng.choice((4, 8, 32, 0xffff)),
                         rng.randrange(3)) for n in PORTS}

            def points(limit):
                n = rng.randrange(1, limit)
                return list(zip(sorted(rng.sample(range(1, 1 << 21), n)), sorted(rng.choices(range(1, 430), k=n))))
            choice = {"points": points(9), "clocks": points(5),
                      "rates": [0] + sorted(rng.sample(range(1, 1 << 25), rng.randrange(1, 16)))}
            expected = tables(rails, ports, **choice)
            found = self.build(listing(rails, ports, pad=0), **choice)
            seen.add(expected is None)
            self.assertEqual(found[:2], [0, expected is not None])
            if expected:
                self.assertEqual(found[5:], sum(expected, []))
        self.assertEqual(seen, {True, False})

    # Start

    def test_start(self):
        device = self.begin()
        self.assertEqual(device.accesses, 0)
        self.assertEqual(self.load(), 1)
        self.assertEqual({offset for offset, _ in device.writes}, set(TCM_CONTENTS))
        # Code, its rest and every other page are clean.
        words = list(struct.unpack(f"<{0x1010 // 4}I", BLOCKS[0x4000]))
        self.assertEqual(self.call("d", 0, 2 * PAGE // 4), words + [0] * (2 * PAGE // 4 - len(words)))
        self.assertEqual(set(self.call("d", 2 * PAGE // 4, 4 * PAGE // 4)), {0})
        self.assertEqual(set(self.call("d", *(LOGS[0], LOGS[2] // 4))), {0})
        self.assertEqual(set(self.call("d", LOGS[0] + LOGS[2] // 4, 4)), {0xa5a5a5a5})
        device.writes.clear()
        self.assertEqual(self.ok("s"), 1)
        order = [offset for offset, _ in device.writes]
        self.assertEqual(dict(device.writes), {**SETUP, **BOARD, KEPT: 0, RESET: 0, QUEUES_START: 1, HOST_CLEAR: ONES,
                                               POWER_CLEAR: ONES})
        self.assertEqual(order[-2:], [RESET, QUEUES_START])
        self.assertEqual(len(order), len(set(order)))
        device.writes.clear()
        self.ok("n")
        self.assertEqual(device.writes, [(TO_GMU, 1)])
        self.assertEqual(self.ok("b", 3, 4), 1)
        self.assertEqual(device.mail[-1], (30, [1, 3, NO_AVERAGE | 4]))
        self.assertEqual(self.ok("h"), 1)
        self.assertEqual([kind for kind, _ in device.mail], [15, 3, 14, 30, 10])
        self.assertFalse(device.r[HOST] >> 31)
        self.assertTrue(device.gx)
        self.ok("u")
        # Only the first one announces the GPU.
        for _ in range(3):
            device.tick()
        self.assertFalse(device.gx)
        self.assertEqual(self.ok("h"), 1)
        self.assertEqual([kind for kind, _ in device.mail], [15, 3, 14, 30, 10])
        device.writes.clear()
        self.ok("n")
        self.assertEqual(device.writes, [(TO_GMU, 1)])

    def test_order_of_calls(self):
        device = self.begin()
        calls = {"start": ("s",), "begin": ("b", 1, 1), "vote": ("v", 1, 1), "hold": ("h",)}
        allowed = {"": (), "load": ("start",), "start": ("begin",), "begin": ("vote", "hold"), "hold": ("vote",)}
        for step, (name, run) in zip([""] + [n for n, _ in self.steps()], self.steps() + [("", None)]):
            count = device.accesses
            for other, call in calls.items():
                if other not in allowed[step]:
                    self.assertEqual(self.ok(*call), 0, (step, other))
            if step not in ("", "load"):
                self.assertEqual(self.load(), 0)
                self.assertEqual(self.ok("o", POLLS), 0)
            self.assertEqual(device.accesses, count, step)
            if run:
                self.assertEqual(run(), 1, name)
        # A refused argument changes nothing.
        for level, rate in ((0, 1), (1, 0), (len(POINTS) + 1, 1), (1, len(RATES))):
            self.assertEqual(self.ok("v", level, rate), 0)
        self.assertEqual(self.ok("v", len(POINTS), len(RATES) - 1), 1)

    def test_refused_tables(self):
        self.begin()
        self.run_to("start")
        for level, rate in ((0, 1), (1, 0), (len(POINTS) + 1, 1), (1, len(RATES))):
            self.assertEqual(self.ok("b", level, rate), 0)
        # The largest ones pass.
        device = self.begin()
        device.injected = True    # not the tables that the simulated firmware knows
        self.assertEqual(self.build(points=[(100 + i, 48 + i) for i in range(31)], rates=list(range(16)),
                                    clocks=[(100 + i, 16 + i) for i in range(15)])[2:5], [32, 16, 134])
        self.run_to("start")
        self.assertEqual(self.ok("b", 31, 15), 1)
        self.begin()
        self.run_to("start")
        for field, value in ((0, 33), (1, 17), (2, 135), (0, 1), (1, 1)):
            self.assertEqual(self.ok("B", field, value), 0, (field, value))
        self.assertEqual(self.ok("b", 1, 1), 1)

    def test_memory(self):
        device = self.begin()
        good = {"regions": REGIONS, "log": LOGS, "queues": BOARD[QUEUES]}
        word, address, size = REGIONS[0]
        end = BOARD[QUEUES] + 4 * PAGE
        tiny = b"".join(VERSIONS + CONTENTS[:1])
        for change in ({"regions": REGIONS + [(SPARE, 0xfffff000, PAGE)]}, {"queues": 0x77ffc000},
                       {"log": (LOGS[0], 0x77fff000, PAGE)}, {"log": (SPARE, LOGS[1], 2 * PAGE)},
                       {"regions": REGIONS[:1], "log": (LOGS[0], 0x60000000, PAGE), "file": tiny},
                       {"log": (LOGS[0], LOGS[1], 16 * PAGE)}, {"log": (LOGS[0], end, PAGE)},
                       {"log": (LOGS[0], BOARD[QUEUES] - PAGE, PAGE)}):
            self.assertEqual(self.load(**{**good, **change}), 1, change)
        # Eight blocks are the most.
        blocks = [record(0x100000 + 4 * i, DATA, DATA, noise(8, 4)) for i in range(8 - len(BLOCKS))]
        self.assertEqual(self.load(FILE + b"".join(blocks)), 1)
        self.begin()
        device = self.device
        for change in (
                {"regions": []}, {"regions": REGIONS[1:]}, {"regions": REGIONS[:2]},
                {"regions": REGIONS[:2] + [(REGIONS[2][0], REGIONS[2][1], 2 * PAGE)]},
                {"regions": [(ONES, address, size)] + REGIONS[1:]}, {"regions": [(word + 1, address, size)] + REGIONS[1:]},
                {"regions": [(word, address + 4, size)] + REGIONS[1:]}, {"regions": [(word, address, PAGE)] + REGIONS[1:]},
                {"regions": [(word, address, size + 4)] + REGIONS[1:]}, {"regions": [(word, address, 0)] + REGIONS[1:]},
                {"regions": [(LOGS[0], 0x3000, 3 * PAGE)] + REGIONS[1:], "log": (SPARE, LOGS[1], PAGE)},
                {"regions": REGIONS + [(SPARE, 0, PAGE)]},
                {"regions": REGIONS + [(SPARE, 0x10004000, PAGE)]}, {"regions": REGIONS + [(SPARE, 0x5000, PAGE)]},
                {"regions": REGIONS + [(SPARE, 0xfffff000, 2 * PAGE)]},
                {"regions": REGIONS + [(SPARE, LOGS[1], PAGE)]}, {"regions": REGIONS + [(SPARE, BOARD[QUEUES], PAGE)]},
                {"regions": REGIONS + [(SPARE, BOARD[QUEUES] + 3 * PAGE, PAGE)]},
                # The same pages twice
                {"regions": REGIONS + [(word + PAGE // 4, 0x200000, PAGE)]}, {"log": (word + PAGE // 4, *LOGS[1:])},
                {"log": (LOGS[0], LOGS[1], 0)}, {"log": (LOGS[0], LOGS[1], 17 * PAGE)}, {"log": (ONES, *LOGS[1:])},
                {"log": (LOGS[0], LOGS[1] + 4, PAGE)}, {"log": (LOGS[0], BOARD[QUEUES] - PAGE, 2 * PAGE)},
                {"log": (LOGS[0], 0x1000, PAGE)}, {"log": (LOGS[0], 0x10004000, PAGE)}, {"log": (LOGS[0], 0x5ffff000, PAGE)},
                {"log": (LOGS[0], 0x77fff000, 2 * PAGE)}, {"log": (LOGS[0], 0x78000000, PAGE)},
                {"queues": 0}, {"queues": 0x10004000}, {"queues": 0x5ffff000}, {"queues": 0x60010004},
                {"queues": 0x77ffd000}, {"queues": 0x78000000}):
            self.assertEqual(self.load(**{**good, **change}), 0, change)
            self.assertEqual(self.load(FILE[:-1]), 0)
        self.assertEqual(device.accesses, 0)
        self.assertEqual(self.load(), 1)
        self.assertEqual(self.load(), 1)
        self.assertEqual(self.ok("o", POLLS), 1)
        self.assertEqual(self.ok("s"), 0)
        self.assertEqual(self.load(), 1)
        self.assertEqual(self.ok("O"), 0)
        self.assertEqual(self.load(), 0)
        self.assertEqual(self.ok("o", POLLS), 1)
        self.assertEqual(self.load(), 1)
        count = device.accesses
        self.assertEqual(self.ok("x"), STOPPED)
        self.assertEqual(device.accesses, count)
        self.assertEqual(self.ok("s"), 0)

    def test_lost_firmware(self):
        """A word that does not reach a TCM is noticed, and a processor that is not in reset stays alone."""
        device = self.begin()
        for lost in (1, 2, 0x210 // 4, len(TCM_CONTENTS)):
            device.cycle()
            device.loses = lost
            self.assertEqual(self.load(), 0, lost)
            self.assertEqual(self.ok("s"), 0)
        for state in (0, ONES):
            device.cycle()
            device.loses = None
            self.assertEqual(self.load(), 1)
            device.writes.clear()
            device.r[RESET] = state
            self.assertEqual(self.load(), 0)
            self.assertEqual(self.ok("s"), 0)
            self.assertEqual(device.writes, [])

    def test_time_limits(self):
        """Each wait fails on its own and succeeds at the last chance."""
        for event, step in (("boot", "start"), ("queues", "start"), ("hold", "hold")):
            device = self.begin()
            device.stuck.add(event)
            self.fail_at(step)
            self.check_over(device)
        for delay, works in ((POLLS, True), (POLLS + 1, False)):
            device = self.begin(delay=delay)
            self.assertEqual(self.load(), 1)
            self.assertEqual(self.ok("s"), works)

        # Any other result is a failure of the firmware.
        for result in (0, 0xff, 0x101, 0x180, 0x200):
            device = self.begin()
            device.result = result
            self.fail_at("start")
            self.check_over(device)

    def test_domain(self):
        """Either bit tells that GX is off. Nothing else does."""
        for bits, works in ((1 << 3, False), (1 << 4, False), (~(3 << 3) & ONES, True)):
            device = self.begin()
            self.run_to("begin")
            original = device.holds

            def holds():
                original()
                device.set(DOMAINS, bits)
            device.holds = holds
            self.assertEqual(self.ok("h"), works, hex(bits))
            self.assertEqual(device.mail[-1][0], 10 if works else 30)

    def test_refused_messages(self):
        for kind, step in ((15, "begin"), (3, "begin"), (14, "begin"), (30, "begin"), (10, "hold")):
            device = self.begin()
            device.refuses = kind
            self.fail_at(step)
            self.check_over(device)
        device = self.begin()
        self.run_to("begin")
        device.refuses = 30
        self.assertEqual(self.ok("v", 2, 2), 0)
        self.check_over(device)

    def test_faults(self):
        for register, bit, fatal in ((POWER, WATCHDOG, True), (HOST, CRASH, True), (POWER, FENCE, False),
                                     (POWER, BUS, False)):
            device = self.begin()
            device.stuck.add("boot")
            self.assertEqual(self.load(), 1)
            original = device.resets

            def resets(value):
                original(value)
                device.set(register, 0 if value else bit)
            device.resets = resets
            self.assertEqual(self.call("s"), [0, bit])
            self.assertEqual(device.time < POLLS, fatal)
            device.resets = original
            self.check_over(device)
            # While it runs
            device = self.begin()
            self.run_to("begin")
            self.assertEqual(self.call("c"), [1, 0])
            device.set(register, bit)
            self.assertEqual(self.call("c"), [not fatal, bit])
            self.assertEqual(self.ok("h"), not fatal)
            if fatal:
                self.check_over(device)
            else:
                self.assertEqual(self.ok("x"), STOPPED)
            self.assertEqual((device.r[POWER], device.r[HOST]), (0, 0))
            # A new start forgets it.
            device.cycle()
            self.run_to("start")
            self.assertEqual(self.call("c"), [1, 0])

        for register in (POWER, HOST):
            device = self.begin()
            self.run_to("begin")
            device.r[register] = ONES
            self.assertEqual(self.call("c"), [0, 0])

    # Stop

    def test_missing_vote(self):
        """The orderly stop waits for each of the ten votes."""
        for vote in VOTES:
            device = self.begin()
            self.run_to("begin")
            device.r[vote] = ONES - 1
            self.assertEqual(self.ok("x"), STOPPED)
            self.assertNotIn(33, [kind for kind, _ in device.mail])
            self.assertIn((FENCES, 7), device.writes)

    def test_stop(self):
        for last in ("begin", "hold"):
            device = self.begin()
            self.run_to(last)
            self.assertEqual(self.ok("v", 6, 7), 1)
            device.writes.clear()
            self.assertEqual(self.ok("x"), STOPPED)
            self.assertEqual(device.mail[-1], (33, [NO_AVERAGE | 7, 6]))
            self.assertTrue(device.quiet)
            self.assertEqual(device.sleeping, last == "hold")
            self.assertNotIn(FENCES, [offset for offset, _ in device.writes])
            self.assertEqual([v for o, v in device.writes if o == HALT], [1, 2, 0])
            self.assertEqual((device.r[HOST_MASK], device.r[POWER_MASK]), (ONES, ONES))
            count = device.accesses
            self.assertEqual(self.ok("x"), STOPPED)
            self.assertEqual(device.accesses, count)

    def test_restart(self):
        """The RSCC wakes before the next load, and the firmware gets back its register and memory."""
        device = self.begin()
        places = [REGIONS[2][0] + 5, REGIONS[1][0] + 7, LOGS[0] + 9]
        for round_ in range(5):
            device.awake_value = 0x1000 + round_
            self.assertEqual(self.load(), 1)
            old = round_ not in (0, 3)
            self.assertEqual([self.call("d", p, 1)[0] for p in places], [0x2000 + round_ - 1 if old else 0] * 3, round_)
            self.assertEqual(self.call("d", 3, 1)[0], struct.unpack_from("<I", BLOCKS[0x4000], 12)[0])
            self.run_to("hold")
            self.assertEqual(device.mail[-1], (10, []))
            self.assertEqual(device.config[KEPT], 0x1000 + round_ - 1 if old else 0)
            for place in [*places, 3]:
                self.ok("w", place, 0x2000 + round_)
            if round_ == 1:
                device.refuses = 33
            self.assertEqual(self.ok("x"), STOPPED)
            self.assertTrue(device.sleeping)
            device.refuses = None
            device.cycle()
            if round_ == 2:
                # Opening again means other memory, but the RSCC still sleeps.
                self.assertEqual(self.ok("o", POLLS), 1)
        device.stuck.add("wake")
        self.assertEqual(self.load(), 0)
        device.stuck.clear()
        self.assertEqual(self.load(), 1)

    def test_forced_stop(self):
        """From every state, and with every part of the orderly stop missing."""
        for last in ("start", "begin", "hold"):
            for event in ("", "idle", "gx", "votes", "nap", "sleep", "clients", "arbiter", "restart"):
                device = self.begin()
                device.stuck.add(event)
                self.run_to(last)
                time = device.time
                result = self.ok("x")
                if not event:
                    self.assertLess(device.time - time, POLLS, last)
                expected = ACTIVE if event == "arbiter" else GX_ON if last == "hold" and event in ("idle", "gx") else STOPPED
                self.assertEqual(result, expected, (last, event))
                if result != STOPPED:
                    self.assertEqual(self.ok("x"), result)
                    self.assertEqual(self.ok("o", POLLS), 0)
                    self.assertEqual(self.load(), 0)
                    device.stuck.clear()
                    device.toggle()
                    self.assertEqual(self.ok("x"), STOPPED)
                self.assertTrue(device.quiet and not device.gx)
                # Whatever is missing ends the orderly stop.
                harmless = {"start": (), "begin": ("", "restart", "idle", "gx", "sleep"), "hold": ("", "restart")}[last]
                self.assertEqual((FENCES, 7) in device.writes, event not in harmless, (last, event))
                # A first start that fails leaves the RSCC alone.
                self.assertEqual(device.sleeping, last == "hold" and event != "sleep", (last, event))
                self.assertEqual(SLEEP in [offset for offset, _ in device.writes], last == "hold", (last, event))
                count = device.accesses
                self.assertEqual(self.ok("x"), STOPPED)
                self.assertEqual(device.accesses, count)
                device.stuck.clear()
                device.cycle()
                self.run_to("hold")

    def everything(self):
        results = [step() for _, step in self.steps()]
        results += [self.ok("v", 2, 3), self.ok("x")]
        return results

    def finish(self, device, result):
        """What the board does until the stop is confirmed."""
        for _ in range(2):
            if result != STOPPED:
                device.dead = False
                if result == GX_ON:
                    device.toggle()
                result = self.ok("x")
        self.assertEqual(result, STOPPED)
        self.assertTrue(device.quiet and not device.gx)
        self.assertEqual(device.r[RESET], 1)

    def test_every_access(self):
        """The block stops to answer at any time. Memory comes back only after it has answered again."""
        loading = 2 * len(TCM_CONTENTS) + 1
        for refuses in (None, 33):
            device = self.begin()
            device.refuses = refuses
            self.assertEqual(self.everything(), [1, 1, 1, 1, 1, STOPPED])
            total = device.accesses
            self.assertGreater(total, loading + 50)
            points = [1, 2, loading // 2, loading - 1, loading, *range(loading + 1, total + 1)]
            endings = set()
            for point in points:
                device = self.begin()
                device.refuses, device.dies = refuses, point
                results = self.everything()
                # Only the last writes of an orderly stop can go missing. A forced one ends without the RSCC.
                self.assertTrue(0 in results[:5] or results[5] != STOPPED or refuses or point > total - 5, point)
                if results[5] != ACTIVE:
                    self.assertTrue(device.quiet, (point, results))
                endings.add(results[5])
                self.finish(device, results[5])
            self.assertEqual(endings, {STOPPED, GX_ON, ACTIVE} if refuses else {STOPPED, ACTIVE})

    def test_every_lost_write(self):
        device = self.begin()
        self.everything()
        total = len(device.writes)
        for point in [1, len(TCM_CONTENTS), *range(len(TCM_CONTENTS) + 1, total + 1)]:
            device = self.begin()
            device.loses = point
            self.finish(device, self.everything()[5])

    def test_kernel_objects(self):
        """The kit builds for the kernel and depends on nothing, not even on memset."""
        with tempfile.TemporaryDirectory() as folder:
            defined, undefined = set(), set()
            for source in [*sorted(GPU.glob("*.c")), KIT / "ArtPower/Rpmh.c"]:
                target = Path(folder) / f"{source.stem}.o"
                subprocess.run(["clang", "-target", "arm64e-apple-ios27.0", "-std=c11", "-Oz", "-mkernel",
                                "-ffreestanding", "-mgeneral-regs-only", "-fno-common", "-Wall", "-Wextra", "-Werror",
                                f"-I{KIT}", "-c", source, "-o", target], check=True)
                listed = subprocess.run(["llvm-nm", "-g", target], capture_output=True, text=True, check=True).stdout
                for line in listed.splitlines():
                    kind, name = line.split()[-2:]
                    (undefined if kind == "U" else defined).add(name)
            self.assertGreater(len(defined), 12)
            self.assertEqual(undefined - defined, set())
            # The headers also serve C++ code, each on its own.
            for header in sorted(GPU.glob("*.h")):
                subprocess.run(["clang++", "-std=c++17", "-Wall", "-Wextra", "-Werror", "-fsyntax-only", f"-I{KIT}",
                                "-x", "c++", "-"], input=f'#include "{header.as_posix()}"\n', text=True, check=True)


if __name__ == "__main__":
    unittest.main()
