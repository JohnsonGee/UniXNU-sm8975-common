# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the USB kit against a simulated controller, its PHYs and the embedded debugger."""
import hashlib
import unittest

from bridge import ONES, Bridge, Violation

CORE, PHY2, DEBUGGER, NOTICE, PHY3 = 0xa600000, 0xfe3000, 0xfe2000, 0xc278000, 0xfe8000
SLEEP = 0      # the harness reports a sleep as a write to address zero
POLLS = 20
EYE = (0x1f, 0x17)

# eUSB2 PHY: every register that the sequence touches
USB2 = {PHY2 + o for o in (0x3c, 0x50, 0x54, 0x64, 0x94, 0xb8, 0x15c, 0x168, 0x16c, 0x17c, 0x1a8)}
# Digests of what the PHYs must have received, computed from the register lists that
# were extracted from the vendor modules and not from the kit. The text has a line
# offset=value in hexadecimal for each item.
# phy-qcom-m31-eusb2.ko, SHA-256 24a9f9524e3de5e2c684ec47463bb7aa0cf254468776be10c1fbf8bec1f54c00:
# all 18 writes in order, for a PHY whose registers hold zero or all ones but bit 31
USB2_WRITES = {0: "aeea4ee74b7299b2bea6c4442c40a510b69011e92ea51966bf395055d20f5ad6",
               0x7fffffff: "67559d97589334eb17f80343499e3ccee8ccf447590cc604e1b625c7f353d9cb"}
# phy-qcom-qmp-combo.ko, SHA-256 804e0a9ff4b2b952f4c1e3fed5483c6e192026c77b2f6863d5f1cf327c76edb0:
# the 170 settings of the PLL, both lanes and the link by offset, without the two of the board
USB3_SETTINGS = "b2531b387e5796ff5b17b08f46f43f1cc537fe2e02df7b4ed2d13476ae0b727e"
# The PLL, each lane with its receiver, and the link with its USB part
USB3_TABLES = (range(0x1000, 0x1200), range(0x1400, 0x1c00), range(0x1e00, 0x2200))
EYES = (0x1f38, 0x1f6c)

# Control registers of the USB 3 PHY after its resets, and the bits that the kit may change
POWER, FORCE, TOGGLE, SOFTWARE, RESET, PLUG, MODE = 0x8, 0x1c, 0x400, 0xc, 0x4, 0x10, 0x0
LINK_RESET, LINK_STATUS, LINK_POWER, LINK_START = 0x1e00, 0x1e14, 0x1e40, 0x1e44
USB3 = {POWER: (0x10, 1), FORCE: (0x50, 15), TOGGLE: (0x21, 1), SOFTWARE: (0x13, 3), RESET: (0x41, 1), PLUG: (0, 3),
        MODE: (1, 3), LINK_RESET: (0x9, 1), LINK_POWER: (0x80, 1), LINK_START: (0x10, 3)}
BUSY = 1 << 6

# The same for the controller and its glue
ROLE, USER, IDENTITY, RELEASE, CONFIG2, CONFIG3 = 0xc110, 0xc11c, 0xc120, 0xc1a0, 0xc200, 0xc2c0
DEVICE, STATUS, TIMER, CLOCK, VBUS2, VBUS3 = 0xc704, 0xc70c, 0xd010, 0xf8808, 0xf8810, 0xf8830
EVENTS, MASKS = 0xf8858, 0xf885c
RUN, SOFT_RESET, REQUEST = 1 << 31, 1 << 30, 0xf << 5
ASLEEP2, ASLEEP3, WAKE = 1 << 6 | 1 << 8, 1 << 17 | 1 << 27, 0x300c
CLOCK_OFF, UTMI = 1 << 8, 9
CONTROLLER = {ROLE: (0x30c11004, 3 << 12), USER: (0x1004018a, 1 << 8), CONFIG2: (0x00102540, ASLEEP2),
              CONFIG3: (0x0a0e0002, ASLEEP3), DEVICE: (0x00f001a0, RUN | SOFT_RESET | REQUEST),
              TIMER: (0x12345678, 0xff00ff), CLOCK: (0x40, CLOCK_OFF | UTMI), VBUS2: (0x0c008002, 1 << 20),
              VBUS3: (0x00010001, 1 << 24), EVENTS: (0x2004, 0x2004), MASKS: (0x301d, WAKE)}
USB30, USB31, USB32 = 0x5533, 0x3331, 0x3332
V170, V180, V190, V200 = 0x3137302a, 0x3138302a, 0x3139302a, 0x3230302a


def digest(pairs):
    return hashlib.sha256("\n".join(f"{a:x}={v:x}" for a, v in pairs).encode()).hexdigest()


class Hardware:
    """Registers by absolute address, and what the board does between the calls."""

    def __init__(self, fill=0, core=(USB32, V200), clock=0):
        self.time = 0
        self.fill, self.core = fill, core
        self.accesses = self.writes = 0
        self.fault = None        # access that fails
        self.stays_dead = self.dead = False
        self.lost = set()        # registers that missed a write
        self.stuck = None        # address and bits that keep their value
        self.refused = False
        self.rails = self.clocks3 = self.pipe = self.core_on = False
        self.reference = None    # start of the reference clock
        self.owned = 0           # what the debugger reports
        self.fresh2 = self.runs2 = False
        self.runs3 = False
        self.lock = 5            # microseconds until the USB 3 PHY is ready, or None for never
        self.plug, self.eye = 0, EYE
        self.reset_time = 3      # microseconds of a soft reset, or None for never
        self.resetting = None    # end of the soft reset
        self.quiet = 0           # no access to the controller before this time
        self.halted = True
        self.trace = []
        self.r = {NOTICE: 0x100, CORE + CLOCK: 0x40 | clock}

    # The board

    def turn_reference_on(self):
        self.reference = self.time
        self.time += 1500

    def reset2(self):
        self.r.update(dict.fromkeys(USB2, self.fill))
        self.trace, self.fresh2, self.runs2 = [], True, False

    def reset3(self):
        for address in [a for a in self.r if PHY3 <= a < PHY3 + 0x3000]:
            del self.r[address]
        self.r.update({PHY3 + offset: value for offset, (value, _) in USB3.items()})
        self.runs3, self.clocks3 = False, True

    def reset_core(self):
        clock = self.r[CORE + CLOCK]
        self.r.update({CORE + offset: value for offset, (value, _) in CONTROLLER.items()})
        self.r[CORE + CLOCK] = clock
        self.core_on, self.halted, self.resetting, self.quiet = True, True, None, 0

    def drive(self, running=1):
        """What the driver of the operating system leaves behind. It may have asked for a stop without a wait."""
        self.r[CORE + DEVICE] = self.r[CORE + DEVICE] & ~RUN | running << 31
        self.r[CORE + CONFIG2] |= ASLEEP2
        self.r[CORE + CONFIG3] |= ASLEEP3
        self.halted = False

    # Registers

    def tick(self):
        self.time += 1

    def fails(self):
        self.accesses += 1
        if self.accesses == self.fault:
            self.dead = self.stays_dead
            return True
        return self.dead

    def block(self, address):
        for block, size in ((CORE, 0x100000), (PHY2, 0x1000), (DEBUGGER, 4), (NOTICE, 4), (PHY3, 0x3000)):
            if block <= address < block + size and not address & 3:
                return block
        raise Violation(f"access to {address:#x}")

    def check(self, address):
        """The block must have power, a clock and no reset."""
        block = self.block(address)
        if block == CORE:
            if not self.core_on:
                raise Violation("controller without a clock")
            if self.time < self.quiet:
                raise Violation("access while the PHYs leave their reset")
            if self.resetting is not None and address != CORE + DEVICE:
                raise Violation("access during the soft reset")
        elif block == PHY3:
            if not self.clocks3:
                raise Violation("USB 3 PHY without a clock")
        elif not self.rails:
            raise Violation("eUSB2 PHY without power")
        elif block == PHY2:
            if self.owned & 1:
                raise Violation("the debugger owns the PHY")
            if self.reference is None or self.time < self.reference + 1500 or not self.r[NOTICE] & 1:
                raise Violation("eUSB2 PHY without its clock")
        return block

    def read(self, address):
        if self.fails():
            return ONES
        block = self.check(address)
        if block == DEBUGGER:
            return self.owned
        if block == PHY3:
            return self.read3(address - PHY3)
        if block == CORE:
            return self.read_core(address - CORE)
        return self.r[address]

    def write(self, address, value):
        if address == SLEEP:
            self.time += value
            return
        self.writes += 1
        if self.fails():
            if address in USB2 and self.r[address] == value:   # no difference to notice
                self.trace.append((address - PHY2, value))
            self.lost.add(address)
            return
        block = self.check(address)
        if block == DEBUGGER or value == ONES:
            raise Violation(f"write of {value:#x} to {address:#x}")
        {NOTICE: self.write_notice, PHY2: self.write2, PHY3: self.write3, CORE: self.write_core}[block](
            address - block, value)

    def change(self, address, value, bits):
        """Everything but the given bits belongs to somebody else."""
        if (self.r[address] ^ value) & ~bits:
            raise Violation(f"{address:#x} changes from {self.r[address]:#x} to {value:#x}")
        if self.stuck and address == self.stuck[0]:
            kept = value & ~self.stuck[1] | self.r[address] & self.stuck[1]
            self.refused |= kept != value
            value = kept
        self.r[address] = value

    def write_notice(self, _, value):
        if value & 1 and value & ~0x100 != 1:
            raise Violation("the vendor writes only bit 0")
        if not value & 1 and self.core_on:
            raise Violation("the PHY loses its rails under the controller")
        self.change(NOTICE, value | 0x100, 1)

    def write2(self, offset, value):
        if not self.fresh2 or self.runs2 or self.core_on:
            raise Violation("the eUSB2 PHY is not in the state after its reset")
        if PHY2 + offset not in USB2:
            raise Violation(f"register {offset:#x} of the eUSB2 PHY")
        self.change(PHY2 + offset, value, 0xff)
        self.trace.append((offset, value))
        if offset == 0x94 and not (value | self.r[PHY2 + offset]) & 2:   # the controller takes over
            if digest(self.trace) != USB2_WRITES[self.fill]:
                raise Violation("the eUSB2 PHY has other settings")
            self.runs2, self.fresh2 = True, False

    def get3(self, offset, bits=ONES):
        return self.r[PHY3 + offset] & bits

    def read3(self, offset):
        if offset == LINK_STATUS:
            ready = self.runs3 is not False and self.lock is not None and self.time >= self.runs3 + self.lock
            return 0x21 | (0 if ready else BUSY)
        if offset not in USB3:
            raise Violation(f"read of register {offset:#x}, which may not read back")
        return self.get3(offset)

    def write3(self, offset, value):
        stopping = (offset, value & 3) in ((LINK_RESET, 1), (LINK_START, 0), (LINK_POWER, 0))
        if self.runs3 is not False and not stopping:
            raise Violation(f"write of register {offset:#x} while the PHY runs")
        if offset in USB3:
            self.control3(offset, value, stopping)
        elif any(offset in table for table in USB3_TABLES):
            if not self.get3(POWER, 1) or self.get3(FORCE, 15) or self.get3(RESET, 1) or not self.get3(LINK_POWER, 1):
                raise Violation("settings of a PHY in reset")
            if self.pipe != (offset not in USB3_TABLES[0]):
                raise Violation("the pipe clock starts after the PLL is set up and before the lanes are")
            self.r[PHY3 + offset] = value
        else:
            raise Violation(f"register {offset:#x} of the USB 3 PHY")

    def control3(self, offset, value, stopping):
        if offset != POWER and not stopping and not self.get3(POWER, 1):
            raise Violation("the common part has no power")
        if offset in (PLUG, MODE) and self.get3(FORCE, 15) != 15:
            raise Violation("the mode changes outside of a reset")
        if offset == LINK_RESET and value & 1 and self.core_on and not self.halted:
            raise Violation("the PHY stops under the controller")
        if offset == LINK_START and not value & 3 and not (self.get3(LINK_RESET, 1) and not self.pipe):
            raise Violation("the PHY stops without its reset or with the pipe clock on")
        self.change(PHY3 + offset, value, USB3[offset][1])
        if offset == LINK_START:
            self.runs3 = False
            if value & 3 == 3:
                self.start3()

    def start3(self):
        if self.get3(LINK_RESET, 1) or self.get3(SOFTWARE, 3) or self.get3(TOGGLE, 1) or not self.pipe:
            raise Violation("start of a PHY in reset")
        held = {a - PHY3: v for a, v in self.r.items() if 0 <= a - PHY3 < 0x3000 and a - PHY3 not in USB3}
        # Settings cannot be checked, so a lost one shows only in the signal.
        if not self.lost:
            if tuple(held.pop(offset) for offset in EYES) != self.eye:
                raise Violation("the board chose other settings")
            if digest(sorted(held.items())) != USB3_SETTINGS:
                raise Violation("the USB 3 PHY has other settings")
        if self.get3(PLUG) != 2 | self.plug or self.get3(MODE) != 3:
            raise Violation("wrong side of the plug or wrong mode")
        self.runs3 = self.time

    def link_clock(self):
        """The clock behind the mux, if it runs."""
        value = self.r[CORE + CLOCK]
        if value & CLOCK_OFF:
            return None
        if value & UTMI == UTMI:
            return "utmi"
        ready = self.pipe and self.runs3 is not False and self.lock is not None and self.time >= self.runs3 + self.lock
        return "pipe" if ready and not value & UTMI else None

    def read_core(self, offset):
        if offset == IDENTITY:
            return self.core[1] if self.core[0] == USB30 else self.core[0] << 16 | 0x1234
        if offset == RELEASE and self.core[0] != USB30:
            return self.core[1]
        if offset == STATUS:
            return 0x00120004 | self.halted << 22
        if offset not in CONTROLLER:
            raise Violation(f"read of register {offset:#x} of the controller")
        if offset == DEVICE and self.resetting is not None and self.time >= self.resetting:
            self.end_reset()
        return self.r[CORE + offset]

    def end_reset(self):
        self.r[CORE + DEVICE] &= ~SOFT_RESET
        # A reset may take these settings with it.
        for offset in (TIMER, USER):
            self.r[CORE + offset] = CONTROLLER[offset][0]
        self.resetting, self.halted = None, True
        if self.core[0] == USB31 and self.core[1] <= V180:
            self.quiet = self.time + 50000

    def write_core(self, offset, value):
        if self.resetting is not None:
            raise Violation("write during the soft reset")
        if offset not in CONTROLLER:
            raise Violation(f"write of register {offset:#x} of the controller")
        old = self.r[CORE + offset]
        if offset == EVENTS:
            if self.r[CORE + MASKS] & WAKE:
                raise Violation("events can come back")
            self.r[CORE + EVENTS] = old & ~value
            return
        if offset == CLOCK:
            self.write_clock(old, value)
        if offset == DEVICE and (value & (RUN | REQUEST) or not value & SOFT_RESET):
            raise Violation(f"command {value:#x}")
        if offset == TIMER and self.core != (USB31, V170):
            raise Violation("timer of another release")
        if offset in (VBUS2, VBUS3) and value & ~old and not self.halted:
            raise Violation("VBUS before the reset")
        self.change(CORE + offset, value, CONTROLLER[offset][1])
        if offset == DEVICE and self.r[CORE + DEVICE] & SOFT_RESET:
            self.start_reset()

    def write_clock(self, old, value):
        if (old ^ value) & UTMI and not (old & value & CLOCK_OFF and self.time >= self.since + 5):
            raise Violation("the mux changes while its output runs")
        if old & ~value & CLOCK_OFF and self.time < self.since + 5:
            raise Violation("the output starts before the mux has settled")
        self.since = self.time

    def start_reset(self):
        r = {offset: self.r[CORE + offset] for offset in CONTROLLER}
        if r[ROLE] >> 12 & 3 != 2 or r[CONFIG2] & ASLEEP2 or r[CONFIG3] & ASLEEP3 or not self.runs2:
            raise Violation("reset in another role or with a PHY asleep")
        if not self.link_clock():
            raise Violation("reset without a clock for the link")
        self.resetting = float("inf") if self.reset_time is None else self.time + self.reset_time


class UsbTest(Bridge):
    source, harness = "ArtLinks/Usb.c", "usb.c"

    def attach(self, device=None, polls=POLLS, **settings):
        """One process serves many devices."""
        device = device or Hardware()
        for name, value in settings.items():
            getattr(device, name)
            setattr(device, name, value)
        if self.kit:
            self.device = device
        else:
            self.start(device)
        self.assertEqual(self.ask("o", polls), 1)
        self.assertEqual(device.accesses, 0)
        return device

    def ask(self, op, *values):
        accesses = self.device.accesses
        ok = self.call(op, *values)[0]
        if ok and self.device.accesses > accesses:
            self.assertFalse(self.device.dead)
        return ok

    def allowed(self, op, *values):
        """A call that the kit has just announced as possible. It fails only if the hardware does."""
        accesses = self.device.accesses
        ok = self.ask(op, *values)
        self.assertGreater(self.device.accesses, accesses)
        return ok

    def phy2(self):
        """The repeater starts after the first call."""
        device = self.device
        device.rails = True
        if not self.ask("r", 1):
            return False
        device.turn_reference_on()
        if not self.ask("f"):
            return False
        device.reset2()
        return self.allowed("u")

    def phy3(self):
        device = self.device
        device.reset3()
        if not self.ask("l", device.plug):
            return False
        device.pipe = True
        return self.allowed("s", *device.eye)

    def controller(self, fast):
        self.device.reset_core()
        return self.allowed("c", fast)

    def up(self, fast):
        return bool(self.phy2() and (not fast or self.phy3()) and self.controller(fast) and self.allowed("v", 1))

    def down(self, fast):
        """Whatever has been started. The order matters."""
        device = self.device
        if not self.ask("C"):
            return False
        device.core_on = False
        device.pipe = False
        if not self.ask("S"):
            return False
        device.clocks3 = False
        if not self.ask("r", 0):
            return False
        device.rails, device.reference = False, None
        return True

    def ready(self, fast, vbus=1):
        device = self.device
        r = {offset: device.r[CORE + offset] for offset in CONTROLLER}
        for offset, (first, bits) in CONTROLLER.items():
            self.assertEqual((r[offset] ^ first) & ~bits, 0, hex(offset))
        self.assertEqual(r[ROLE] >> 12 & 3, 2)
        self.assertEqual((r[USER] & 1 << 8, r[CONFIG2] & ASLEEP2, r[CONFIG3] & ASLEEP3), (0, 0, 0))
        self.assertEqual((r[DEVICE] & (RUN | SOFT_RESET), r[MASKS] & WAKE, r[EVENTS]), (0, 0, 0))
        self.assertEqual(r[TIMER], 0x12065605 if device.core == (USB31, V170) else 0x12345678)
        self.assertEqual((bool(r[VBUS2] & 1 << 20), bool(r[VBUS3] & 1 << 24)), (bool(vbus), bool(vbus and fast)))
        self.assertEqual(device.link_clock(), "pipe" if fast else "utmi")
        self.assertTrue(device.runs2 and device.halted and device.resetting is None)

    def halted(self):
        r = self.device.r
        self.assertTrue(self.device.halted and self.device.resetting is None)
        self.assertEqual((r[CORE + DEVICE] & (RUN | SOFT_RESET), r[CORE + VBUS2] >> 20 & 1, r[CORE + VBUS3] >> 24 & 1),
                         (0, 0, 0))

    def off(self):
        device = self.device
        self.assertEqual(device.r[NOTICE], 0x100)
        self.assertEqual(device.runs3, False)
        if PHY3 + LINK_POWER in device.r:
            self.assertEqual([device.get3(o, USB3[o][1]) for o in (LINK_RESET, LINK_START, LINK_POWER)], [1, 0, 0])

    def test_start_and_stop(self):
        for fast in (0, 1):
            for clock in (0, UTMI, 1, 8):
                device = self.attach(Hardware(clock=clock))
                for plug in (0, 1, 1):
                    device.plug, device.eye = plug, (0x1f, 0x16 + plug)
                    self.assertTrue(self.up(fast))
                    self.ready(fast)
                    self.assertEqual(self.ask("v", 0), 1)
                    self.ready(fast, 0)
                    self.assertEqual(self.ask("v", 1), 1)
                    device.drive()
                    self.assertTrue(self.down(fast))
                    self.halted()
                    self.off()
                # Nothing is left to stop.
                accesses = device.accesses
                self.assertEqual((self.ask("C"), self.ask("S"), device.accesses), (1, 1, accesses))

    def test_restart_without_a_reset(self):
        """The driver can be replaced while the PHYs run, also by one for the other speed."""
        device = self.attach()
        self.assertTrue(self.phy2() and self.phy3())
        device.reset_core()
        for fast in (1, 1, 0, 0, 1, 0):
            self.assertEqual(self.ask("c", fast), 1)
            self.ready(fast, 0)
            self.assertEqual(self.ask("v", 1), 1)
            device.drive()
            self.assertEqual(self.ask("C"), 1)
            self.halted()

    def test_clock_is_left_alone(self):
        """The mux does not change if the right clock already runs."""
        for fast, clock in ((0, UTMI), (1, 0)):
            device = self.attach(Hardware(clock=clock))
            device.write_clock = lambda *_: self.fail("the mux was touched")
            self.assertTrue(self.up(fast))
            self.ready(fast)

    def test_eusb2_settings(self):
        for fill in USB2_WRITES:
            device = self.attach(Hardware(fill))
            for _ in range(2):
                self.assertTrue(self.phy2())
                self.assertEqual(len(device.trace), 18)

    def test_debugger(self):
        """It may take the PHY at any time. Nobody else touches the PHY until it returns it."""
        for owned in (1, 0x11, ONES):
            device = self.attach(owned=owned)
            self.assertFalse(self.phy2())
            writes = device.writes
            device.reset2()
            self.assertEqual((self.ask("f"), self.ask("u"), self.ask("r", 0), device.writes), (0, 0, 0, writes))
            self.assertEqual(device.r[NOTICE], 0x101)
            device.owned = 0x10
            self.assertEqual((self.ask("f"), self.ask("u")), (1, 1))
            device.owned = owned
            self.assertEqual(self.ask("r", 0), 0)
            self.assertEqual(device.r[NOTICE], 0x101)
            device.owned = 0
            self.assertEqual(self.ask("r", 0), 1)
            self.off()

    def test_releases(self):
        """Every release has its own wait after a reset and its own settings."""
        for core, version, time, fits in (
                (USB30, 0x5533330a, 15, True), (USB30, 0x5533330a, None, False),
                (USB31, 0x3130302a, 15, True), (USB31, V170, 15, True), (USB31, 0x3137312a, 15, True),
                (USB31, V180, 15, True), (USB31, V180, None, False), (USB31, V180 + 1, 15, True),
                (USB31, V190, 15, True), (USB31, V190, 199000, True), (USB31, V190, None, False),
                (USB31, V190 - 1, 30000, False),
                (USB32, 0x3130302a, 199000, True), (USB32, 0x3130302a, 15, True), (USB32, V200, None, False)):
            for fast in (0, 1):
                device = self.attach(Hardware(core=(core, version)), reset_time=time)
                self.assertEqual(self.up(fast), fits)
                if time == 15:
                    self.assertLess(device.time, 55000 if core == USB31 and version <= V180 else 25000)
                self.assertEqual(self.call("f")[1:], [core, version])
                if not fits:
                    self.assertLess(device.time, 210000)
                    self.assertEqual((self.ask("c", fast), self.ask("v", 1), self.ask("C")), (0, 0, 0))
                    device.resetting = device.time
                    device.reset_time = 1
                    self.assertEqual((self.ask("c", fast), self.ask("C"), self.ask("c", fast)), (0, 1, 1))
                    self.ready(fast, 0)
                device.drive()
                self.assertTrue(self.down(fast))
                self.off()

    def test_unknown_controllers(self):
        for core, version in ((0, 1), (0xffff, V190), (0x5532, 1), (0x3330, V190), (0x3333, V190), (USB31, 0),
                              (USB31, ONES), (USB32, 0), (USB32, ONES), (0x3134, V190)):
            device = self.attach()
            self.assertTrue(self.phy2())
            device.core, writes = (core, version), device.writes
            self.assertFalse(self.controller(0))
            self.assertEqual((self.ask("v", 1), self.ask("C"), device.writes), (0, 1, writes))
            device.core = USB31, V190
            self.assertEqual(self.ask("c", 0), 1)
            self.ready(0, 0)

    def test_usb3_lock(self):
        for lock, fits in ((0, True), (POLLS, True), (POLLS + 1, False), (None, False)):
            device = self.attach(lock=lock)
            self.assertTrue(self.phy2())
            self.assertEqual(self.phy3(), fits)
            self.assertLessEqual(device.time, 1500 + POLLS)
            if fits:
                continue
            device.reset_core()
            self.assertEqual((self.ask("l", 0), self.ask("s", *EYE), self.ask("c", 1)), (0, 0, 0))
            device.pipe, device.lock = False, 3
            self.assertEqual(self.ask("S"), 1)
            self.assertTrue(self.phy3() and self.controller(1))
            self.ready(1, 0)

    def test_order(self):
        """A call that does not fit is refused before the first access."""
        calls = {"u": (), "l": (0,), "s": EYE, "n": (), "S": (), "c": (0,), "F": (1,), "v": (1,), "C": (), "r": (1,)}

        def refused(names):
            accesses = self.device.accesses
            for name in names:
                op = "c" if name == "F" else name
                self.assertEqual((name, self.ask(op, *calls[name]), self.device.accesses), (name, 0, accesses))

        device = self.attach()
        refused("usncFv")
        device.rails = True
        self.assertEqual(self.ask("r", 1), 1)
        refused("sncFv")
        self.assertTrue(self.phy2())
        refused("snFv")
        self.assertEqual(self.ask("r", 1), 1)     # the rails were off, so the PHY has to start again
        refused("cFv")
        self.assertTrue(self.phy2())
        device.reset3()
        self.assertEqual(self.ask("l", 0), 1)
        refused("lnFv")
        device.pipe = True
        self.assertEqual(self.ask("s", *EYE), 1)
        refused("lsnv")
        self.assertTrue(self.controller(1))
        refused("rulsnScF")
        device.reset_time = None
        self.assertEqual(self.ask("C"), 0)
        refused("rulsnScFv")
        accesses = device.accesses
        self.assertEqual((self.ask("r", 0), device.accesses), (0, accesses))
        device.resetting = device.time
        device.reset_time = 0
        self.assertTrue(self.down(1))
        refused("usncFv")

    def test_vbus_needs_a_reset(self):
        device = self.attach()
        self.assertTrue(self.phy2())
        device.reset_time = None
        self.assertFalse(self.controller(0))
        accesses = device.accesses
        self.assertEqual((self.ask("v", 1), self.ask("v", 0), device.accesses), (0, 0, accesses))

    def test_stuck_bits(self):
        """A setting that reads back wrong is never taken for done."""
        bits = [(NOTICE, 1)]
        bits += [(address, 1 << bit) for address in sorted(USB2) for bit in range(8)]
        bits += [(PHY3 + offset, 1 << bit) for offset, (_, mask) in USB3.items() for bit in range(4) if mask >> bit & 1]
        bits += [(CORE + offset, 1 << bit) for offset, (_, mask) in CONTROLLER.items() for bit in range(32)
                 if mask >> bit & 1 and offset not in (DEVICE, EVENTS)]
        found = set()
        for stuck in bits:
            for fill in USB2_WRITES if stuck[0] in USB2 else (0,):
                device = self.attach(Hardware(fill, core=(USB31, V170)), stuck=stuck)
                if self.up(1):
                    self.assertFalse(device.refused)
                    self.ready(1)
                    if self.down(1):
                        self.assertFalse(device.refused)
                        self.off()
                        continue
                self.assertTrue(device.refused)
                found.add(stuck)
                device.stuck = None
                self.recover(1)
        self.assertGreater(len(found), 50)

    def test_controller_that_keeps_running(self):
        """It may still use memory, also if it was told to stop and the reset has no effect."""
        for running, stuck in ((1, RUN), (1, RUN | SOFT_RESET), (0, SOFT_RESET)):
            device = self.attach()
            self.assertTrue(self.up(0))
            device.drive(running)
            device.stuck = CORE + DEVICE, stuck
            self.assertEqual((self.ask("C"), self.ask("C"), self.ask("c", 0), self.ask("r", 0)), (0, 0, 0, 0))
            device.stuck = None
            self.assertEqual(self.ask("C"), 1)
            self.halted()

    def test_earlier_success_does_not_count(self):
        """A PHY whose second start or whose stop fails is not ready any more."""
        device = self.attach()
        self.assertTrue(self.phy2())
        device.reset2()
        device.fault = device.accesses + 11    # the first read of the fourth setting
        self.assertEqual(self.ask("u"), 0)
        device.fault, accesses = None, device.accesses
        self.assertEqual((self.ask("c", 0), device.accesses), (0, accesses))
        self.assertTrue(self.phy2() and self.phy3())
        device.pipe, device.fault = False, device.accesses + 4    # after the reset of the link
        self.assertEqual(self.ask("S"), 0)
        device.fault, accesses = None, device.accesses
        self.assertEqual((self.ask("c", 1), device.accesses), (0, accesses))
        self.assertEqual(self.ask("S"), 1)
        self.assertTrue(self.phy3() and self.controller(1))
        self.ready(1, 0)

    def recover(self, fast):
        """Everything works again. Stop what the kit knows about and start over."""
        device = self.device
        device.dead, device.fault, device.lost = False, None, set()
        if device.rails:
            self.assertTrue(self.down(fast))
            self.off()
        self.assertTrue(self.up(fast))
        self.ready(fast)

    def test_open_again(self):
        """The way out if the controller never confirms that it stopped."""
        for same in (False, True):
            device = self.attach()
            self.assertTrue(self.up(1))
            device.drive()
            device.dead = True
            self.assertEqual((self.ask("C"), self.ask("C"), self.ask("S"), self.ask("r", 0)), (0, 0, 0, 0))
            device.dead, device.pipe, device.core_on, device.accesses = False, False, False, 0
            device.reset3()
            if same:
                self.assertEqual((self.ask("O"), device.accesses), (1, 0))
            else:
                self.attach(device)
            # Nothing is left to stop.
            self.assertEqual((self.ask("C"), self.ask("S"), device.accesses), (1, 1, 0))
            self.assertTrue(self.up(0))
            self.ready(0)

    def test_every_access_can_fail(self):
        for fast in (0, 1):
            device = self.attach(Hardware(core=(USB31, V170)))
            self.assertTrue(self.phy2())
            shared = device.accesses
            self.assertTrue(self.up(fast))
            self.assertTrue(self.down(fast))
            total = device.accesses - shared
            for stays in (False, True):
                for number in range(shared + 1 if fast else 1, total + 1):
                    device = self.attach(Hardware(core=(USB31, V170)), fault=number, stays_dead=stays)
                    if self.up(fast):
                        self.assertFalse(device.dead)
                        if not device.lost:
                            self.ready(fast)
                        device.drive(number & 1)
                        if self.down(fast):
                            self.assertFalse(stays)
                            self.halted()
                            self.off()
                            continue
                    self.recover(fast)


if __name__ == "__main__":
    unittest.main()
