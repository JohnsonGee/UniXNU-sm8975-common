# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the UFS kit against a simulated PHY, host controller and link."""
import hashlib
import os
import random
import unittest

from bridge import ONES, Bridge, Violation

POLLS = 4
HOST, SLEEP = 0x4000, 0x10000   # where the harness puts the host and its sleeps
LIST, OLD_LIST = 0x1_8765_4000, 0xfedc_b400
# SHA-256 over "offset=value" of all settings in hexadecimal and ascending order, separated by commas. Computed from the
# calibration table and the entry for two lanes that the phy-qcom-ufs-qmp-v5-art module of Madrid OS4.0.37.0.XEOCNXM
# writes. Lane 1 takes the values of lane 0 that are written while 0x5c0 is 0xa.
SETTINGS = "fabd72c7ab063b7cc1503079bfa11eea1bfb7e0243d9c2044ec0c615e5d6278a"
PHY_BLOCKS = ((0x0, 0x304), (0x400, 0x2f8), (0x800, 0xb8), (0x2000, 0x704), (0x3000, 0x704))
START, POWER, PHY_RESET, READY, COPY = 0x400, 0x404, 0x408, 0x56c, 0x5c0
RECOVERY, INTERFACE = (0x22e8, 0x32e8), (0x22ec, 0x32ec)
CAP, AHIT, IS, IE, HCS, HCE, UTRIACR = (HOST + offset for offset in (0x0, 0x18, 0x20, 0x24, 0x30, 0x34, 0x4c))
UTRLBA, UTRLBAU, UTRLDBR, UTRLCLR, UTRLRSR = (HOST + offset for offset in (0x50, 0x54, 0x58, 0x5c, 0x60))
UTMRLDBR, UTMRLCLR, UTMRLRSR = (HOST + offset for offset in (0x78, 0x7c, 0x80))
UICCMD, ARG1, ARG2, ARG3 = (HOST + offset for offset in (0x90, 0x94, 0x98, 0x9c))
SYS1CLK, PARAM, CFG0, CFG1, VERSION, MCQ, STARTUP = (HOST + o for o in (0xc0, 0xd0, 0xd8, 0xdc, 0xe4, 0x300, 0x284c))
STANDARD = (AHIT, IE, UTRIACR, UTRLBA, UTRLBAU, UTRLDBR, UTRLRSR, UTMRLDBR, UTMRLRSR, ARG1, ARG2, ARG3, SYS1CLK)
READABLE = {CAP, AHIT, IS, IE, HCS, HCE, UTRIACR, UTRLBA, UTRLBAU, UTRLDBR, UTRLRSR, UTMRLDBR, UTMRLRSR, ARG2, ARG3,
            SYS1CLK, PARAM, CFG0, CFG1, VERSION, MCQ, STARTUP}
CHANGED = {CFG0, CFG1, START, POWER, *INTERFACE}   # read, modified and written
UTRCS, UPMS, UHXS, UHES, ULSS, UCCS, FATAL = 1, 1 << 4, 1 << 5, 1 << 6, 1 << 8, 1 << 10, 0x71880
OURS = UTRCS | UPMS | UHXS | UCCS | FATAL
OTHERS = 1 << 1 | 1 << 2 | 1 << 3 | UHES | ULSS | 1 << 9
SELECT, HELD, REFERENCE, NO_CHECK = 1, 2, 1 << 26, 1 << 31
GET, SET, PEER_GET, STARTS, WAKES = 1, 2, 3, 0x16, 0x18
SLEEPS, ACTIVE = 1, 5
REFUSED, DONE, RETIRED, UNKNOWN = range(4)
TIMERS = {0x15b0: 0x1fff, 0x15b1: 0xffff, 0x15b2: 0x7fff, 0x15b3: 0x1fff, 0x15b4: 0xffff, 0x15b5: 0x7fff,
          0xd041: 0x1fff, 0xd042: 0xffff, 0xd043: 0x7fff}
CLOCKS = {0xd002: 0xbe6c_8201, 0x9007: 0xabcd_00ae}   # every bit of the cycles is wrong, the others must stay


class Ufs:
    """The storage of a board whose firmware left the link asleep."""

    def __init__(self, seed=0):
        self.random = random.Random(seed)
        self.now = self.accesses = self.pauses = 0
        self.lag = 1            # pauses before the hardware reacts
        self.pending = []
        self.never = set()      # reactions that do not come
        self.stuck = {}         # register: bits that never rise and bits that never fall
        self.fail_at = None     # number of an access that reads all ones or is lost
        self.stays_dead = self.dead = False
        self.poisoned = set()   # registers that read all ones last
        self.last = None, 0     # register and how often it was read in a row
        self.patience = POLLS + 2   # one condition can follow another on the same register
        self.clocked = self.symbols = True
        self.errors = {}        # result codes by command and attribute
        self.startups = []      # what goes wrong with the next attempts
        self.losses = 0         # commands that do not reach the device
        self.outcome = "done"   # of a request
        self.ring_events = 0
        self.stopping = False   # the board gives up the link
        self.clings = False     # requests survive the end of their list
        self.writes, self.reads = [], []   # offsets, and numbers of the accesses
        self.startup = 0x80000020 | self.random.getrandbits(24)
        # PHY
        self.phy = {}
        self.ready = True
        self.held_at = self.released_at = self.enabled_at = self.reference_at = -1000
        self.phy_survives = False   # a reset of the host
        # Host. Random bits stand for those of others.
        self.kept0, self.kept1 = self.random.getrandbits(32) & ~0x21, self.random.getrandbits(32) & ~0x84000003
        self.events = self.random.getrandbits(32) & OTHERS | UHES | OURS   # nobody cleared them
        self.h = {CAP: 0x0383_10ff, VERSION: 0x70010000, MCQ: self.random.getrandbits(32) & ~1, PARAM: 0x85 | 5 << 4,
                  CFG0: self.kept0, CFG1: self.kept1 | SELECT | REFERENCE, STARTUP: self.startup, HCE: 1, IE: 0x71a85,
                  AHIT: 0x1003, UTRIACR: 0x81000a28, UTRLBA: OLD_LIST, UTRLBAU: 2, UTRLDBR: 0, UTRLRSR: 1, UTMRLDBR: 0,
                  UTMRLRSR: 1, ARG1: 0, ARG2: 0, ARG3: 0, SYS1CLK: 403}
        self.phy.update({START: 1, POWER: 1, PHY_RESET: 0, **dict.fromkeys(RECOVERY + INTERFACE, 0)})
        self.linked, self.busy, self.change, self.rung = True, False, 0, 0
        self.fsm, self.fsm_seen, self.fsm_after = SLEEPS, False, 0   # time from the start of the host
        self.local = {0x1560: 2, 0x1561: 2, 0x1568: 5, 0x1569: 1, 0x1580: 2, 0x1581: 2, 0x1583: 5, 0x1584: 1, 0x1587: 6,
                      0x156a: 2, 0x1571: 0x11, 0x15d4: 1, **CLOCKS, 0x155e: 0}
        self.peer = {0x1587: 5}
        self.speed = 5, 2, 2    # gear, rate and lanes

    # What the board does

    def reset(self):
        """Both the host and the storage device."""
        self.pending = []
        self.h.update(dict.fromkeys(STANDARD, 0))
        self.h.update({HCE: 0, CFG0: self.kept0 | 0x21, CFG1: self.kept1, STARTUP: 0})
        self.events = self.random.getrandbits(32) & OTHERS
        self.linked = self.busy = self.symbols = self.ready = False
        self.change, self.fsm, self.fsm_seen, self.speed = 0, 0, False, None
        if not self.phy_survives:
            self.phy = {START: 0, POWER: 0, PHY_RESET: 0, **dict.fromkeys(RECOVERY, 8),
                        **dict.fromkeys(INTERFACE, 0x7f)}

    def revive(self):
        self.dead, self.fail_at, self.never, self.stuck, self.errors, self.startups = False, None, set(), {}, {}, []
        self.outcome, self.ring_events, self.lag, self.last = "done", 0, 1, (None, 0)
        self.losses = self.fsm_after = 0
        self.poisoned.clear()

    @property
    def fed(self):
        """The device has its reference clock for long enough."""
        return self.h[CFG1] & REFERENCE and self.now - self.reference_at >= 50

    @property
    def dma(self):
        return self.h[HCE] and (self.h[UTRLDBR] or self.h[UTMRLDBR])

    # Time

    def later(self, name, action):
        if name in self.never:
            return
        if self.lag:
            self.pending.append([self.lag, action])
        else:
            action()

    def tick(self):
        self.pauses += 1
        self.now += 1
        for item in self.pending:
            item[0] -= 1
        ready = [action for left, action in self.pending if left <= 0]
        self.pending = [item for item in self.pending if item[0] > 0]
        for action in ready:
            action()

    def damaged(self):
        self.accesses += 1
        if not self.clocked:
            raise Violation("the block has no clock")
        if self.accesses == self.fail_at:
            self.dead = self.stays_dead
            return True
        return self.dead

    # Registers

    def read(self, offset):
        self.last = offset, self.last[1] + 1 if offset == self.last[0] else 1
        if self.last[1] > self.patience:
            raise Violation(f"{offset:#x} polled too often")
        damaged = self.damaged()
        self.reads.append(self.accesses)
        if damaged:
            self.poisoned.add(offset)
            return ONES
        self.poisoned.discard(offset)
        if offset < HOST:
            if offset == READY:
                return 0xa0 | (self.ready and self.phy[START] & 1 and not self.phy[PHY_RESET])
            if offset not in self.phy or offset not in (START, POWER, *INTERFACE):
                raise Violation(f"read of PHY register {offset:#x}")
            return self.phy[offset]
        if offset not in READABLE:
            raise Violation(f"read of host register {offset - HOST:#x}")
        if offset == HCE and self.h[HCE] == 0 and self.now - self.enabled_at < 1000:
            raise Violation("the host was not given time to start")
        if offset == HCS:
            on = bool(self.h[HCE])
            waits = self.busy or "commands" in self.never
            return (1 << 28 | self.change << 8 | (on and self.linked) | (on and "lists" not in self.never) << 1 |
                    (on and "tasks" not in self.never) << 2 | (on and not waits) << 3)
        if offset == IS:
            return self.events
        return self.h[offset]

    def write(self, offset, value):
        if offset == SLEEP:
            self.now += value
            return
        self.last = None, 0
        self.writes.append(offset)
        if self.damaged():
            if offset in self.poisoned & CHANGED:
                raise Violation("a value from a dead block was written back")
            return
        if offset < HOST:
            self.write_phy(offset, value)
            return
        self.write_host(offset, value)

    def settle(self, offset, before, value):
        low, high = self.stuck.get(offset, (0, 0))
        return value & ~(low & ~before) | before & high

    def write_phy(self, offset, value):
        if not any(base <= offset < base + size for base, size in PHY_BLOCKS) or offset % 4 or value > 0xff:
            raise Violation(f"write of {value:#x} to PHY register {offset:#x}")
        if self.h[HCE]:
            raise Violation("the PHY changed while the host uses it")
        before, wanted = self.phy.get(offset, 0), value
        value = self.settle(offset, before, value)
        if offset in INTERFACE:
            if value & ~0x40 != before & ~0x40:
                raise Violation("other bits of the lane changed")
            if value & 0x40 and self.phy[POWER]:
                raise Violation("the lane collapsed first")
        elif offset == POWER:
            if value and any(self.phy[r] & 0x40 for r in INTERFACE):
                raise Violation("powered up with a collapsed lane")
            if not value and any(self.phy[r] != 8 for r in RECOVERY):
                raise Violation("powered down with running receivers")
        elif offset in RECOVERY:
            if value not in (0, 8) or not value and not self.phy[POWER]:
                raise Violation("receiver released too early")
        elif offset == PHY_RESET:
            if value > 1 or not self.h[CFG1] & HELD:
                raise Violation("the host does not hold the PHY")
        elif offset == START:
            self.start_phy(wanted)
        elif not (self.phy[POWER] and self.phy[PHY_RESET] and self.h[CFG1] & HELD and self.now - self.held_at >= 1000):
            raise Violation("setting written while the PHY runs")
        elif offset == COPY and value != {0xa: 0, 0: 2}.get(self.phy.get(COPY), 0xa):
            raise Violation("the lanes were joined or separated out of turn")
        elif 0x2000 <= offset < 0x3000 and self.phy.get(COPY) == 0xa:
            self.phy[offset + 0x1000] = value
        self.phy[offset] = value

    def start_phy(self, value):
        special = {START, POWER, PHY_RESET, *RECOVERY, *INTERFACE}
        text = ",".join(f"{o:x}={v:x}" for o, v in sorted(self.phy.items()) if o not in special)
        if hashlib.sha256(text.encode()).hexdigest() != SETTINGS:
            raise Violation("started with other settings")
        closed = any(self.phy[r] for r in RECOVERY) or any(self.phy[r] & 0x40 for r in INTERFACE)
        if (not value & 1 or self.h[CFG1] & HELD or self.now - self.released_at < 1000 or self.phy[PHY_RESET] or
                not self.phy[POWER] or closed):
            raise Violation("started too early")
        self.later("ready", lambda: setattr(self, "ready", True))

    def write_host(self, offset, value):
        h = self.h
        before = h.get(offset)
        if offset == IS:
            if value & ~OURS:
                raise Violation("an event of somebody else was cleared")
            self.events = self.settle(IS, self.events, self.events & ~value)
        elif offset == HCE:
            self.enable(value)
        elif offset == CFG0:
            if value & ~0x21 != self.kept0:
                raise Violation("reserved bits changed")
            h[CFG0] = self.settle(offset, before, value)
        elif offset == CFG1:
            self.configure(before, value)
        elif offset == STARTUP:
            if h[HCE]:
                raise Violation("restored too late")
            h[STARTUP] = self.settle(offset, before, value)
        elif offset in (UTRLRSR, UTMRLRSR):
            self.run(offset, value)
        elif not h[HCE]:
            raise Violation("the host is off")
        elif offset in (IE, AHIT, UTRIACR):
            if value:
                raise Violation("turned on")
            h[offset] = self.settle(offset, before, before & 0x1fff if offset == UTRIACR else 0)
        elif offset in (UTRLBA, UTRLBAU):
            if h[UTRLRSR] or h[UTRLDBR]:
                raise Violation("the list moved while it ran")
            h[offset] = self.settle(offset, before, value)
        elif offset == SYS1CLK:
            h[offset] = self.settle(offset, before, value)
        elif offset == UTRLDBR:
            self.ring(value)
        elif offset in (UTRLCLR, UTMRLCLR):
            self.drop(offset, ~value & ONES)
        elif offset in (ARG1, ARG2, ARG3):
            if self.busy:
                raise Violation("a command is running")
            h[offset] = value
        elif offset == UICCMD:
            self.command(value)
        else:
            raise Violation(f"write of host register {offset - HOST:#x}")

    def configure(self, before, value):
        if value & ~0x84000003 != self.kept1:
            raise Violation("reserved bits changed")
        value = self.settle(CFG1, before, value)
        if (value ^ before) & HELD:
            if self.h[HCE]:
                raise Violation("the PHY was held while the host uses it")
            if value & HELD:
                self.held_at, self.ready = self.now, False
            elif self.now - self.held_at < 1000 or self.phy[PHY_RESET]:
                raise Violation("released too early")
            else:
                self.released_at = self.now
        if value & ~before & REFERENCE:
            self.reference_at = self.now
        if before & ~value & REFERENCE and (self.h[HCE] or self.phy[POWER]):
            raise Violation("the device lost its reference clock")
        self.h[CFG1] = value

    def enable(self, value):
        h = self.h
        if value not in (0, 1):
            raise Violation("other modes of the host")
        if value:
            if h[HCE] or not self.ready or not self.symbols or h[CFG1] & HELD:
                raise Violation("the host was enabled too early")
            if h[STARTUP] != self.startup or h[CFG0] & 0x21 or h[CFG1] & (SELECT | REFERENCE) != SELECT | REFERENCE:
                raise Violation("the host was enabled without its preparation")
            self.enabled_at = self.now
            self.later("host on", self.came_on)
        else:
            self.enabled_at = -1000
            self.later("host off", self.went_off)

    def came_on(self):
        self.h.update(dict.fromkeys(STANDARD, 0))
        self.h[HCE], self.h[IE], self.fsm_seen, self.fsm = 1, 1, False, 0
        self.local.update({**CLOCKS, 0x155e: 1})
        self.later("fsm", lambda: setattr(self, "fsm", SLEEPS))

    def went_off(self):
        bells = {r: self.h[r] if self.clings else 0 for r in (UTRLDBR, UTMRLDBR)}
        self.h.update({**dict.fromkeys(STANDARD, 0), **bells})
        self.h[HCE] = self.change = 0
        self.linked = self.busy = False
        self.fsm, self.speed, self.pending = 0, None, []

    def run(self, offset, value):
        h = self.h
        if value and (offset == UTMRLRSR or not h[HCE] or not self.linked or h[UTRIACR] >> 31 or h[IE] or
                      (h[UTRLBAU] << 32 | h[UTRLBA]) != LIST or self.events & (FATAL | UTRCS)):
            raise Violation("the list started too early")
        if value:
            h[offset] = self.settle(offset, h[offset], value)
        elif h[offset]:
            bell = offset + UTRLDBR - UTRLRSR
            left = h[bell] if self.clings else 0
            name = "requests stop" if offset == UTRLRSR else "tasks stop"
            self.later(name, lambda: h.update({offset: 0, bell: left}))
        # The register for dropping them works only while the list runs.
        if not value and h[UTRLBA] == OLD_LIST and not self.stopping and h[offset + UTRLDBR - UTRLRSR]:
            raise Violation("the list stopped with requests of the firmware")

    def drop(self, offset, slots):
        run, bell = (UTRLRSR, UTRLDBR) if offset == UTRLCLR else (UTMRLRSR, UTMRLDBR)
        if not self.h[run]:
            raise Violation("a stopped list drops nothing")
        if slots & ~self.h[bell] & ~self.rung:
            raise Violation("dropped a free slot")
        self.later("drop", lambda: self.h.update({bell: self.h[bell] & ~slots}))

    def ring(self, value):
        h = self.h
        if (not h[UTRLRSR] or h[UTRLDBR] or value.bit_count() != 1 or value.bit_length() > (h[CAP] & 31) + 1 or h[IE] or
                h[AHIT] or self.fsm == SLEEPS or not self.linked or self.events & (UTRCS | FATAL)):
            raise Violation("the doorbell rang too early")
        self.rung = value
        if self.outcome == "lost":
            return
        h[UTRLDBR] = value

        def complete():
            self.events |= self.ring_events
            if self.outcome in ("done", "silent"):
                h[UTRLDBR] = 0
            if self.outcome in ("done", "busy"):
                self.events |= UTRCS
        self.later("request", complete)

    def command(self, opcode):
        h = self.h
        if self.busy or self.events & UCCS or h[ARG2] or h[ARG1] & 0xffff or opcode in (GET, PEER_GET) and h[ARG3]:
            raise Violation("command before its turn")
        attribute = h[ARG1] >> 16
        self.busy = True
        code, value, event, name = self.errors.get((opcode, attribute), 0), h[ARG3], 0, None
        if code:
            value = 0xdead
        elif opcode == GET:
            value = self.fsm if attribute == 0x41 else self.local[attribute]
            if attribute == 0x41:
                value = value if self.now - self.enabled_at >= self.fsm_after else 0
                self.fsm_seen = value == SLEEPS
        elif opcode == PEER_GET:
            if not self.linked or self.fsm == SLEEPS:
                raise Violation("the device cannot answer")
            value, code = self.peer[attribute], self.losses > 0
            self.losses -= code
        elif opcode == SET:
            event, name = self.set(attribute, value)
        elif opcode == STARTS:
            code = self.start_link()
        elif opcode == WAKES:
            if attribute or value or self.fsm != SLEEPS or not self.linked or h[AHIT]:
                raise Violation("woke a link that does not sleep")
            if not self.symbols or not self.fed:
                raise Violation("woke a link without its clocks")
            self.fsm, event, name = ACTIVE, UHXS, "awake"
        else:
            raise Violation(f"command {opcode:#x}")

        def done():
            self.busy = False
            h[ARG2] |= code
            h[ARG3] = value
            self.events |= UCCS
        self.later(f"{opcode:x} {attribute:x}", done)
        if event:
            self.later(name, lambda: self.changed(event))

    def changed(self, event):
        self.events |= event
        self.change = 5 if "change" in self.never else 1

    def start_link(self):
        h = self.h
        if (self.linked or self.fsm != SLEEPS or not self.fsm_seen or h[SYS1CLK] != 450 or not h[CFG1] & NO_CHECK or
                self.local[0xd002] != 0xb193_8201 or self.local[0x9007] != 0xabcd_0091 or self.local[0x155e] or
                h[ARG1] or h[ARG3]):
            raise Violation("the link started too early")
        trouble = self.startups.pop(0) if self.startups else None
        if trouble == "refused":
            return 1
        self.fsm = ACTIVE
        self.linked = trouble != "absent"
        self.local.update({0x1561: 2, 0x1581: 1 if trouble == "lane" else 2})
        self.events |= ULSS
        return 0

    def set(self, attribute, value):
        awake = self.linked and self.fsm != SLEEPS
        if attribute in (0xd002, 0x9007, 0x155e):
            if self.linked:
                raise Violation("the link runs already")
        elif not awake or not self.fed:
            raise Violation("the gear changed too early")
        if attribute not in self.local and attribute not in TIMERS:
            raise Violation(f"attribute {attribute:#x}")
        self.local[attribute] = value
        if attribute != 0x1571:
            return 0, None
        get = self.local.get
        gear, rate, lanes = get(0x1568), get(0x156a), get(0x1560)
        if (value != 0x11 or get(0x1583) != gear or get(0x1580) != lanes or lanes != get(0x1561) or rate != 2 or
                get(0x1569) != 1 or get(0x1584) != 1 or get(0x15d4) != (1 if gear >= 4 else 3) or
                gear > min(self.h[PARAM] >> 4 & 7, get(0x1587), self.peer[0x1587]) or
                any(get(a) != v for a, v in TIMERS.items())):
            raise Violation("incomplete gear change")
        self.speed = gear, rate, lanes
        return UPMS, "gear"


class UfsTest(Bridge):
    source, harness = "ArtLinks/Ufs.c", "ufs.c"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Kit and device take turns, which is several times faster on one processor.
        if hasattr(os, "sched_setaffinity"):
            allowed = os.sched_getaffinity(0)
            os.sched_setaffinity(0, {random.choice(sorted(allowed))})
            cls.addClassCleanup(os.sched_setaffinity, 0, allowed)

    def fresh(self, seed=0, **options):
        """A new device for the same process."""
        device = Ufs(seed)
        for name, value in options.items():
            setattr(device, name, value)
        if not self.kit:
            self.start(device)
        self.device = device
        device.clocked = False   # opening needs no clock
        self.assertEqual(self.call("o", POLLS, POLLS)[0], 1)
        device.clocked = True
        return device

    def adopt(self):
        return self.call("a", LIST >> 32, LIST & ONES)

    def link(self):
        return self.call("l", LIST >> 32, LIST & ONES)

    def step(self, op, *values):
        return self.call(op, *values)[0]

    def submit(self, slot=0, polls=POLLS):
        return self.step("d", slot, polls)

    def calibrated(self, device):
        """Up to the symbol clocks."""
        self.assertEqual(self.step("s"), 1)
        device.reset()
        self.assertEqual(self.step("p"), 1)
        device.symbols = True

    def cold(self, device, lanes=2):
        self.calibrated(device)
        self.assertEqual(self.link(), [1, 0x70010000, lanes, 0, 0])
        self.runs(device)

    def runs(self, device):
        """Everything that success claims."""
        h = device.h
        self.assertEqual((h[HCE], h[UTRLRSR], h[UTMRLRSR], h[IE], h[AHIT], h[UTRIACR] >> 31), (1, 1, 0, 0, 0, 0))
        self.assertEqual((h[UTRLBAU] << 32 | h[UTRLBA], h[UTRLDBR], h[UTMRLDBR]), (LIST, 0, 0))
        self.assertEqual(h[SYS1CLK], 450)
        self.assertTrue(device.linked and device.fed and device.fsm != SLEEPS)
        for slot in (0, 1, device.h[CAP] & 31):
            self.assertEqual(self.submit(slot), DONE)

    def idle(self, *except_):
        """No other call than the given ones is accepted, and none reaches the hardware."""
        before = self.device.accesses
        calls = {"a": (0, 0x4000), "l": (0, 0x4000), "p": (), "g": (4,), "d": (0, POLLS)}
        for op, values in calls.items():
            if op not in except_:
                self.assertEqual(self.step(op, *values), 0, op)
        self.assertEqual(self.device.accesses, before)

    def stopped(self, device):
        device.stopping = True
        self.assertEqual(self.step("x"), 1)
        h, phy = device.h, device.phy
        self.assertEqual((h[HCE], h[UTRLRSR], h[UTMRLRSR], h[UTRLDBR], h[UTMRLDBR]), (0, 0, 0, 0, 0))
        self.assertEqual([phy[r] for r in (POWER, *RECOVERY)], [0, 8, 8])
        self.assertTrue(all(phy[r] & 0x40 for r in INTERFACE))
        self.assertFalse(h[CFG1] & REFERENCE)

    def recover(self, device, number=0):
        """After any failure. Either path is enough, and now and then both are tried."""
        self.idle()
        device.revive()
        if number % 8 < 7:
            self.stopped(device)
            self.idle()
        if number % 8 == 7 or not number:
            self.cold(device)

    def test_adopt(self):
        for seed, state in enumerate((SLEEPS, ACTIVE, 3, SLEEPS, 2)):
            for lag in (0, 1, POLLS):
                device = self.fresh(seed, lag=lag, fsm=state)
                others = device.events & OTHERS
                gear, lanes, rate = 1 + seed, 1 + seed % 2, 1 + seed // 2 % 2
                device.local.update({0x1568: gear, 0x1583: gear, 0x1560: lanes, 0x1580: lanes, 0x156a: rate})
                # Requests that the firmware has forgotten
                device.h[UTRLDBR], device.h[UTMRLDBR] = (0, 0x80000001, 0x7fffffff)[seed % 3], (0, 2)[seed % 2]
                phy, config = dict(device.phy), (device.h[CFG0], device.h[CFG1], device.h[STARTUP])
                self.assertEqual(self.adopt(), [1, 0x70010000, lanes, gear, rate])
                self.assertEqual(device.events & OTHERS, others)
                self.assertEqual((device.phy, device.h[CFG0], device.h[CFG1], device.h[STARTUP]), (phy, *config))
                self.runs(device)
                self.idle("d", "g")
                self.stopped(device)

    def test_adopt_refuses(self):
        """Nothing is written to a controller that the kit does not know."""
        for register, value in ((VERSION, 0x60010000), (VERSION, 0x80000000), (MCQ, 1), (HCE, 0), (CAP, ONES)):
            device = self.fresh()
            good = device.h[register]
            device.h[register] = value
            self.assertEqual(self.adopt()[0], 0)
            self.assertEqual(device.writes, [])
            device.h[register] = good
            device.linked = False
            self.assertEqual(self.adopt()[0], 0)
            self.assertEqual(device.writes, [])
            self.idle("a")
            device.linked = True
            self.assertEqual(self.adopt()[0], 1)

    def test_adopt_power_mode(self):
        for changes in ({0x1571: 0x55}, {0x1571: 0x12}, {0x1571: 0x10}, {0x1568: 4}, {0x1583: 4}, {0x1560: 1},
                        {0x1568: 0, 0x1583: 0}, {0x1568: 7, 0x1583: 7}, {0x1560: 0, 0x1580: 0},
                        {0x1560: 3, 0x1580: 3}, {0x156a: 0}, {0x156a: 3}):
            device = self.fresh()
            device.local.update(changes)
            self.assertEqual(self.adopt()[0], 0, changes)
            self.assertEqual(device.h[UTRLBA], OLD_LIST)
            self.recover(device)
        # A full list cannot be told from a dead block.
        device = self.fresh()
        device.h[UTRLDBR] = ONES
        self.assertEqual(self.adopt()[0], 0)
        self.recover(device)

    def test_cold_start(self):
        for seed in range(4):
            for lag in (0, 1, POLLS):
                device = self.fresh(seed, phy_survives=seed > 1)
                if seed % 2:
                    self.assertEqual(self.adopt()[0], 1)
                device.lag = lag
                for _ in range(2):
                    self.cold(device)
                    self.assertEqual(self.step("g", 5), 1)
                    self.assertEqual(device.speed, (5, 2, 2))
                    self.runs(device)
                    self.idle("d", "g")
                self.stopped(device)
                self.cold(device)

    def test_host_reset_is_checked(self):
        device = self.fresh()
        self.assertEqual(self.step("s"), 1)
        self.idle("p")
        self.assertEqual(self.step("p"), 0)
        self.assertEqual(device.writes, [])
        self.recover(device)
        for register, value in ((VERSION, 0x60010000), (MCQ, 1), (CAP, ONES)):
            device = self.fresh()
            self.calibrated(device)
            good, device.h[register] = device.h[register], value
            self.assertEqual(self.link()[0], 0)
            self.assertEqual(device.h[HCE], 0)
            device.h[register] = good
            self.recover(device)

    def test_list_address(self):
        device = self.fresh()
        for high, low in ((0, 0), (0, 0x200), (1, 0x3ff)):
            self.assertEqual(self.step("a", high, low), 0)
        self.calibrated(device)
        before = device.accesses
        for high, low in ((0, 0), (0, 0x200), (1, 0x3ff)):
            self.assertEqual(self.step("l", high, low), 0)
        self.assertEqual(device.accesses, before)
        self.assertEqual(self.link()[0], 1)

    def test_attempts(self):
        """Three more attempts inside the kit, then the board has to reset the device."""
        for trouble in ("refused", "absent", "lane"):
            for count in range(5):
                device = self.fresh(count)
                self.calibrated(device)
                device.startups = [trouble]*count + ["spare"]
                starts = device.writes.count(START)
                self.assertEqual(self.link()[0], count < 4)
                self.assertEqual(device.startups, ["spare"]*(count == 4))
                self.assertEqual(device.writes.count(START) - starts, min(count, 3))
                if count < 4:
                    self.runs(device)
                else:
                    self.assertEqual(device.h[HCE], 0)
                    self.recover(device)

    def test_sleep_before_start(self):
        """The transmitter must sleep before the link starts. It gets 100 ms after the first look."""
        for after, ok in ((0, 1), (100_500, 1), (101_500, 0)):
            device = self.fresh(lag=0, fsm_after=after)
            self.calibrated(device)
            starts, began = device.writes.count(START), device.now
            self.assertEqual(self.link()[0], ok)
            self.assertEqual(device.writes.count(START) - starts, 0 if ok else 3)
            self.assertLess(device.now - began, 430_000)
            if not ok:
                self.recover(device)

    def test_gear(self):
        device = self.fresh()
        self.calibrated(device)
        device.startups = []
        self.assertEqual(self.link()[0], 1)
        for gear in (1, 3, 4, 5, 2, 5):
            self.assertEqual(self.step("g", gear), 1)
            self.assertEqual(device.speed, (gear, 2, 2))
            self.assertEqual(self.submit(), DONE)
        before = device.accesses
        for gear in (0, 6, 7, ONES):
            self.assertEqual(self.step("g", gear), 0)
        self.assertEqual(device.accesses, before)
        for losses in (2, 3):
            device.losses = losses
            self.assertEqual(self.step("g", 4), losses < 3)
        self.recover(device)

    def test_gear_limits(self):
        device = self.fresh(3)
        self.assertEqual(self.adopt()[0], 1)
        for host, local, peer in ((3, 6, 5), (5, 3, 5), (6, 6, 3)):
            device.h[PARAM] = 0x8f | host << 4
            device.local[0x1587], device.peer[0x1587] = local, peer
            writes = len(device.writes)
            self.assertEqual(self.step("g", 4), 0)
            self.assertEqual(device.speed, (5, 2, 2))
            self.assertFalse({CFG0, CFG1} & set(device.writes[writes:]))
            self.runs(device)
        for host, local, peer in ((3, 6, 5), (5, 3, 5), (6, 6, 3)):
            device.h[PARAM] = 0x8f | host << 4
            device.local[0x1587], device.peer[0x1587] = local, peer
            self.assertEqual(self.step("g", 3), 1)
            self.assertEqual(device.speed, (3, 2, 2))
            self.assertEqual(device.h[SYS1CLK], 450)
        for lanes in (0, 3):
            device = self.fresh()
            self.assertEqual(self.adopt()[0], 1)
            device.local.update({0x1561: lanes, 0x1581: lanes})
            self.assertEqual(self.step("g", 4), 0)
            self.recover(device)

    def test_one_lane(self):
        device = self.fresh()
        self.assertEqual(self.adopt()[0], 1)
        device.local.update({0x1561: 1, 0x1581: 1})
        self.assertEqual(self.step("g", 4), 1)
        self.assertEqual(device.speed, (4, 2, 1))

    def test_submit(self):
        device = self.fresh()
        device.h[CAP] = 0x0383_100f
        self.assertEqual(self.adopt()[0], 1)
        before = device.accesses
        for slot in (16, 31, 32, ONES):
            self.assertEqual(self.submit(slot), REFUSED)
        self.assertEqual(device.accesses, before)
        # Other events neither end a request nor spoil it.
        device.ring_events = OTHERS
        self.assertEqual(self.submit(15), DONE)
        self.assertEqual(device.events & OTHERS, OTHERS)
        device.patience = 8
        for lag in range(8):
            device.lag = lag
            pauses = device.pauses
            self.assertEqual(self.submit(3, lag), DONE)
            self.assertEqual(device.pauses - pauses, lag)

    def test_failed_requests(self):
        fatal = [1 << i for i in range(32) if FATAL >> i & 1]
        self.assertEqual(len(fatal), 6)
        cases = [(outcome, 0) for outcome in ("busy", "silent", "hang", "lost")]
        cases += [(outcome, event) for outcome in ("hang", "done") for event in fatal]
        for number, (outcome, event) in enumerate(cases):
            for kept in (False, True):
                device = self.fresh(number)
                self.assertEqual(self.adopt()[0], 1)
                device.outcome, device.ring_events = outcome, event
                device.never = {"drop"} if kept else set()
                pauses = device.pauses
                unknown = kept and outcome in ("busy", "hang")
                self.assertEqual(self.submit(5), UNKNOWN if unknown else RETIRED, (outcome, event))
                self.assertEqual(bool(device.dma), unknown)
                # A fatal event ends the wait at once.
                self.assertEqual(device.pauses - pauses, (1 if event else POLLS) + (POLLS if unknown else
                                                                                  outcome in ("busy", "hang")))
                self.recover(device, number*2 + kept)
        # Too late by one read
        device = self.fresh(lag=POLLS)
        self.assertEqual(self.adopt()[0], 1)
        self.assertEqual(self.submit(0, POLLS - 1), RETIRED)
        self.recover(device)

    def test_refused_requests(self):
        """Nothing starts while the controller is in another state than expected."""
        def other(device):
            device.h[UTRLDBR] = 1 << 7

        def halted(device):
            device.h[UTRLRSR] = 0

        def fatal(device):
            device.events |= 1 << 16

        def sticky(device):
            device.events |= UTRCS
            device.stuck = {IS: (0, UTRCS)}
        for change in (other, halted, fatal, sticky):
            device = self.fresh()
            self.assertEqual(self.adopt()[0], 1)
            change(device)
            writes = len(device.writes)
            self.assertEqual(self.submit(), REFUSED)
            self.assertNotIn(UTRLDBR, device.writes[writes:])
            self.recover(device)

    def bring(self, phase):
        """A device right before a phase, and the phase."""
        device = self.fresh()
        if phase == "adopt":
            device.h[UTRLDBR] = device.h[UTMRLDBR] = 2
            device.h[CFG1] &= ~REFERENCE
            return device, self.adopt
        if phase in ("gear", "submit"):
            self.assertEqual(self.adopt()[0], 1)
            return device, (lambda: self.call("g", 4)) if phase == "gear" else (lambda: [self.submit() == DONE])
        if phase == "stop":
            self.assertEqual(self.adopt()[0], 1)
            device.stopping = True
            return device, lambda: self.call("x")
        if phase == "save":
            return device, lambda: self.call("s")
        if phase == "start":
            self.assertEqual(self.step("s"), 1)
            device.reset()
            return device, lambda: self.call("p")
        self.calibrated(device)
        return device, self.link

    def test_timeouts(self):
        """Every wait that never ends."""
        attributes = {"adopt": ("1 41", "18 0", "1 1568", "1 1583", "1 1560", "1 1580", "1 156a", "1 1571"),
                      "link": ("1 41", "1 d002", "2 d002", "1 9007", "2 9007", "2 155e", "16 0", "1 1561", "1 1581"),
                      "gear": ("1 1587", "3 1587", "1 1561", "1 1581", "2 15d4", "2 1583", "2 1580", "2 1584", "2 1568",
                               "2 1560", "2 1569", "2 156a", "2 1571", *(f"2 {a:x}" for a in TIMERS))}
        waits = {"adopt": ("drop", "requests stop", "tasks stop", "awake", "change", "commands", "lists", "tasks"),
                 "start": ("ready",), "link": ("host on", "fsm", "commands", "lists", "tasks"),
                 "gear": ("commands", "gear", "change"), "stop": ("host off",)}
        for phase, names in waits.items():
            for number, name in enumerate(names + attributes.get(phase, ())):
                device, run = self.bring(phase)
                device.never = {name}
                self.assertEqual(run()[0], 0, (phase, name))
                self.recover(device, number)
        # The result codes of the same commands
        for phase, names in attributes.items():
            for number, name in enumerate(names):
                device, run = self.bring(phase)
                device.errors = {tuple(int(part, 16) for part in name.split()): 1 + number*19 % 255}
                self.assertEqual(run()[0], 0, (phase, name))
                self.recover(device, number)

    def test_slow_hardware(self):
        """One read too late for every wait of a phase."""
        for phase in ("adopt", "start", "link", "gear", "stop"):
            device, run = self.bring(phase)
            device.lag = POLLS
            self.assertEqual(run()[0], 1, phase)
            device, run = self.bring(phase)
            device.lag = POLLS + 1
            self.assertEqual(run()[0], 0, phase)
            self.recover(device)

    def test_host_stays_on(self):
        """No further attempt, and no PHY power-down, while the host does not confirm that it is off."""
        device, run = self.bring("link")
        device.startups, device.never = ["refused"], {"host off"}
        calibrations = device.writes.count(PHY_RESET)
        self.assertEqual(run()[0], 0)
        self.assertEqual(device.writes.count(PHY_RESET), calibrations)
        self.recover(device)
        device, run = self.bring("stop")
        device.never = {"host off"}
        self.assertEqual(run()[0], 0)
        self.assertEqual(device.phy[POWER], 1)
        self.recover(device)

    def test_stop(self):
        for waits in ((), ("requests stop",), ("tasks stop",), ("requests stop", "drop")):
            device = self.fresh()
            self.assertEqual(self.adopt()[0], 1)
            device.never = set(waits)
            device.h[UTMRLRSR] = 1   # somebody else
            if waits:
                device.outcome = "hang"
                self.assertEqual(self.submit(), UNKNOWN if "drop" in waits else RETIRED)
            # Lists that hang end with the host.
            self.stopped(device)
            for _ in range(2):
                self.stopped(device)
            self.idle()
            device.revive()
            self.cold(device)
        # Every other state
        device = self.fresh()
        self.stopped(device)
        self.calibrated(device)
        self.stopped(device)
        self.assertEqual(self.step("s"), 1)
        self.stopped(device)
        # Lists that run although the host reports that it is off
        device = self.fresh()
        self.assertEqual(self.adopt()[0], 1)
        device.never = {"requests stop"}
        device.stopping = True
        original = device.went_off

        def went_off():
            original()
            device.h[UTRLRSR] = 1
        device.went_off = went_off
        self.assertEqual(self.step("x"), 0)
        self.assertEqual(device.phy[POWER], 1)
        device.went_off = original
        self.recover(device)
        # Requests that stay although their list has stopped
        for bell in (UTRLDBR, UTMRLDBR):
            device = self.fresh()
            self.assertEqual(self.adopt()[0], 1)
            device.h[bell], device.h[UTMRLRSR], device.clings, device.stopping = 4, 1, True, True
            self.assertEqual(self.step("x"), 0)
            self.assertEqual(device.phy[POWER], 1)
            device.clings, device.h[bell] = False, 0
            self.recover(device)

    def test_save(self):
        """The first value is kept because a reset loses it."""
        device = self.fresh()
        device.dead = True
        self.assertEqual(self.step("s"), 0)
        device.dead = False
        self.idle("a")
        self.assertEqual(self.step("s"), 1)
        before = device.accesses
        device.reset()
        self.assertEqual(self.step("s"), 1)
        self.assertEqual(device.accesses, before)
        self.cold(device)
        # A board may cut the power after the stop.
        device = self.fresh()
        device.fail_at = device.accesses + 1
        self.assertEqual(self.step("x"), 0)
        self.stopped(device)
        device.reset()
        before = device.accesses
        self.assertEqual(self.step("s"), 1)
        self.assertEqual(device.accesses, before)
        self.cold(device)

    def test_order(self):
        device = self.fresh()
        self.idle("a")
        self.assertEqual(self.step("s"), 1)
        self.idle("p")
        device.reset()
        self.assertEqual(self.step("p"), 1)
        self.idle("l")
        device.symbols = True
        self.assertEqual(self.link()[0], 1)
        self.idle("d", "g")
        self.stopped(device)
        self.assertEqual(self.step("s"), 1)
        self.idle("p")

    def test_stuck_bits(self):
        fatal = [(IS, 0, 1 << i) for i in range(32) if FATAL >> i & 1]
        every = {"adopt": [(IE, 0, 1), (IE, 0, 1 << 16), (AHIT, 0, 1 << 12), (UTRIACR, 0, 1 << 31),
                           (UTRLBA, 0, 1 << 10), (UTRLBA, 1 << 14, 0), (UTRLBAU, 1, 0), (UTRLBAU, 0, 2),
                           (UTRLRSR, 1, 0), (IS, 0, UTRCS), (IS, 0, UHXS), (IS, 0, UCCS), *fatal,
                           (CFG1, REFERENCE, 0), (SYS1CLK, 1 << 6, 0)],
                 "start": [(STARTUP, 1 << 31, 0), (STARTUP, 1 << 5, 0), (CFG1, HELD, 0), (CFG1, 0, HELD), (START, 1, 0),
                           (POWER, 1, 0), (INTERFACE[0], 0, 0x40), (INTERFACE[1], 0, 0x40)],
                 "link": [(IE, 0, 1), (CFG1, SELECT, 0), (CFG1, REFERENCE, 0), (CFG1, NO_CHECK, 0), (CFG0, 0, 1),
                          (CFG0, 0, 0x20), (SYS1CLK, 2, 0), (UTRLBA, 1 << 14, 0), (UTRLBAU, 1, 0), (UTRLRSR, 1, 0)],
                 "gear": [(IS, 0, UPMS)],
                 "stop": [(POWER, 0, 1), (INTERFACE[0], 0x40, 0), (INTERFACE[1], 0x40, 0), (CFG1, 0, REFERENCE)]}
        for phase, bits in every.items():
            for number, (register, low, high) in enumerate(bits):
                device, run = self.bring(phase)
                device.stuck = {register: (low, high)}
                self.assertEqual(run()[0], 0, (phase, hex(register), low, high))
                self.recover(device, number)

    def test_single_failures(self):
        """Every access that fails. Afterwards the block is dead, or a read was all ones only once."""
        for phase in ("adopt", "save", "start", "link", "gear", "submit", "stop"):
            device, run = self.bring(phase)
            first = device.accesses
            device.reads = []
            self.assertEqual(run()[0], 1, phase)
            count = device.accesses - first
            # Both contain long tables. A few places in them are enough.
            tables = {"start": range(20, count - 20), "gear": range(60, count - 30)}.get(phase, ())
            cases = [(i, True) for i in range(count)] + [(number - first - 1, False) for number in device.reads]
            for i, stays_dead in cases:
                if i in tables and i % 11:
                    continue
                device, run = self.bring(phase)
                device.stays_dead, device.fail_at, writes = stays_dead, device.accesses + 1 + i, len(device.writes)
                ok = run()[0]
                if stays_dead:
                    self.assertEqual(ok, 0, (phase, i))
                if ok:
                    if phase in ("adopt", "link", "gear", "submit"):
                        self.runs(device)
                elif i < {"adopt": 5, "save": 1, "gear": 1}.get(phase, 0):
                    self.assertEqual(len(device.writes), writes)   # not even started
                    device.revive()
                    self.assertEqual(run()[0], 1, (phase, i, stays_dead))
                else:
                    self.recover(device, i)


if __name__ == "__main__":
    unittest.main()
