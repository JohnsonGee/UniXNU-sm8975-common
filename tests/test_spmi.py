# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the PMIC GPIO, ADC and USB repeater kit against a simulated SPMI arbiter."""
import itertools
import math
import unittest

from bridge import ONES, Bridge, Violation

POLLS = 4
US, SECURE = 0, 2
DONE = 1
MODE, SUPPLY, PULL, INPUT, LEVEL, BUFFER, ENABLE = 0x40, 0x41, 0x42, 0x43, 0x44, 0x45, 0x46
SETTINGS = (MODE, SUPPLY, PULL, LEVEL, BUFFER, ENABLE)
# Supplies per GPIO subtype.
SUBTYPES = {0x10: 1, 0x11: 2, 0x12: 2, 0x13: 3, 0x14: 2, 0x15: 3}
PIN, OTHER, FAR = (3, 9), (5, 10), (41, 8)   # the last one is on bus 1
STATE, TUNES, CLOCK_FORCED, CLOCK_VALUE = 0x08, range(0x50, 0x5c), 0xe8, 0xed
REPEATER = 7   # its slave address
# What the vendor module writes to the repeater before the values of the board:
# its own table, then four properties of the device tree
VENDOR = [(0x51, 0xa), (0x54, 3), (0x57, 3), (0x57, 6), (0x53, 4), (0x51, 0xe), (0x54, 4)]
# The sequences of the device tree, and the one that a host adds to either of them
DEFAULT = (0, 0xe, 1, 7, 3, 3, 0, 6, 2, 3, 1, 2)
GLOBAL = (0, 0xe, 4, 7, 3, 1, 3, 5, 2, 1, 3, 2)
HOST = (0, 0xf, 4, 7, 2, 3, 0, 7, 2, 3, 1, 2)


class Gpio:
    """An input with a pull-down unless a test changes it."""
    settings = SETTINGS

    def __init__(self, subtype=0x15):
        self.registers = {4: 0x10, 5: subtype, MODE: 0, SUPPLY: 0, PULL: 4, INPUT: 0, LEVEL: 0, BUFFER: 0, ENABLE: 0x80}
        self.pads = [self.pad()]

    def pad(self):
        """The driven level and its supply, or None for an input."""
        r = self.registers
        if not r[ENABLE] & 0x80 or r[MODE] not in (1, 2):
            return None
        # Special functions follow another signal, which is low here.
        return r[LEVEL] >> 7, r[SUPPLY]

    def load(self, register):
        return self.registers[register]

    def store(self, register, value):
        self.registers[register] = value
        self.pads.append(self.pad())

    def set(self, **changes):
        self.registers.update({globals()[k.upper()]: v for k, v in changes.items()})
        self.pads = [self.pad()]


class Repeater:
    """It runs a while after its last tuning value and keeps every setting."""
    settings = (ENABLE, *TUNES, CLOCK_FORCED, CLOCK_VALUE)

    def __init__(self, arbiter):
        self.arbiter = arbiter
        self.registers = dict.fromkeys(self.settings, 0x2a)
        self.log = []
        self.warm = 0          # microseconds until it runs, or None for never
        self.since = self.seen = None
        self.looks = 0         # reads of its state

    def runs(self):
        return self.warm is not None and self.since is not None and self.arbiter.time - self.since >= self.warm

    def load(self, register):
        if register == STATE:
            if self.seen is not None and self.arbiter.time - self.seen < 2:
                raise Violation("the state is read without a rest")
            self.seen = self.arbiter.time
            self.looks += 1
            return 0x23 | self.runs() << 7
        return self.registers[register]

    def store(self, register, value):
        if register != ENABLE and not self.registers[ENABLE] & 0x80:
            raise Violation("setting of a repeater that is off")
        if register in (CLOCK_FORCED, CLOCK_VALUE) and not self.runs():
            raise Violation("role of a repeater that does not run")
        if register in TUNES:
            self.since, self.seen = self.arbiter.time, None
        self.registers[register] = value
        self.log.append((register, value))


class Adc:
    """Memory that the firmware of the ADC looks at after a request."""
    settings = (0x4b, 0x4e, *range(0x4f, 0x56), 0xe5)

    def __init__(self):
        self.memory = {at: 0x2a for at in range(0x40, 0x100)}
        self.memory.update({0x45: 1, 0x46: 0, 0x4a: 0, 0x6e: 0, 0xe5: 0, 0x50: 0})
        self.codes = {(1, 0x44): 0x8000, (39, 0x47): 0x1234}
        self.requests = 0
        self.slow = 0       # reads during which the firmware ignores a request
        self.late = 0       # reads of the state before a conversion ends, or None for never
        self.waiting = None
        self.conversions = []

    def load(self, register):
        m = self.memory
        if m[0xe5]:
            if self.slow:
                self.slow -= 1
            else:
                self.work()
        if register == 0x4a and self.waiting and self.late is not None:
            if self.late:
                self.late -= 1
            else:
                code = self.codes.get(self.waiting)
                self.waiting = None
                if code is None:
                    m[0x46], m[0x6e] = 0x80, 1
                else:
                    m[0x4a], m[0x46] = 1, 1
                    m[0x5c], m[0x5d] = code & 255, code >> 8
        return m[register]

    def store(self, register, value):
        m = self.memory
        if m[0xe5]:
            raise Violation("change of a request that the firmware has not taken")
        m[register] = value
        if register == 0xe5:
            self.requests += 1

    def work(self):
        m = self.memory
        m[0xe5] = 0
        if m[0x4b] == 1:
            m[0x4a] = m[0x46] = 0
        if m[0x4e] == 1:
            m[0x46] = m[0x6e] = 0
        m[0x4b] = m[0x4e] = 0
        if not m[0x50] & 0x80:
            return
        if (m[0x50], m[0x51], m[0x52] & 0x3c, m[0x53] & 0x87, m[0x55] & 15) != (0x80, 1, 0x14, 0x80, 2):
            raise Violation("settings of the ADC")
        self.waiting = m[0x4f], m[0x54]
        self.conversions.append(self.waiting)


class Arbiter:
    def __init__(self, version=0x80050000):
        self.version = version
        self.time = 0            # pauses
        self.pins = {PIN: Gpio(), OTHER: Gpio(), FAR: Gpio()}
        self.repeater = Repeater(self)
        self.adc = Adc()
        # Channel: slave, peripheral and owner. The first and last entries of a
        # peripheral belong to other processors.
        self.channels = [(0, 1, SECURE), (3, 0x90, SECURE), (3, 0x90, US), (5, 0x91, US), (3, 0x90, SECURE)]
        # The same PMIC address with another peripheral exists on both buses.
        self.others = [(3, 0x90, SECURE), (9, 0x8f, US), (9, 0x8f, SECURE)]
        self.status, self.data, self.result = {}, {}, {}
        self.busy = None         # a command that has not finished, and its effect
        self.delay = 0           # polls before a command finishes, or None for never
        self.errors = {}         # number of a command: its status
        self.extra = 0           # further status bits
        self.commands = self.writes = self.accesses = 0
        self.stuck = None
        self.fault = None        # number of an access that reads all ones or is lost
        self.dead = False
        self.stays_dead = False
        self.unsent = False      # a command was lost on a channel without a status

    @property
    def every(self):
        return self.channels + self.others

    def damaged(self):
        self.accesses += 1
        if self.accesses == self.fault:
            self.dead = self.stays_dead
            return True
        return self.dead

    def tick(self):
        self.time += 1
        if self.busy and self.delay is not None:
            self.delay -= 1
            if self.delay <= 0:
                self.finish()

    def finish(self):
        (window, channel), effect = self.busy
        self.busy = None
        status = self.errors.get(self.commands, DONE)
        if status == DONE:
            effect()
        self.status[window, channel] = status | self.extra

    def locate(self, offset):
        for window, base, stride in (("read", 0xc0000, 0x20), ("write", 0x500000, 0x200)):
            channel, field = divmod(offset - base, stride)
            if 0 <= channel < len(self.every):
                return window, channel, field
        raise Violation(f"access to {offset:#x}")

    def read(self, offset):
        if self.damaged():
            return ONES
        if offset == 0:
            return self.version
        if offset == 4:
            return 0xabd << 13 | len(self.channels)
        if offset == 8:
            return 0x123 << 13 | len(self.others)
        for base, table, value in ((0x3000, self.every, lambda c: c[0] << 8 | c[1] | 1 << 31 | 1 << 13),
                                   (0x2a000, self.channels, lambda c: c[2] | 0x50),
                                   (0x3b000, self.others, lambda c: c[2] | 0x50)):
            index = (offset - base) // 4
            if 0 <= index < len(table):
                return value(table[index])
        window, channel, field = self.locate(offset)
        if field == 8:
            return self.status.get((window, channel), 0)
        if (window, field) == ("read", 0x18):
            return self.result[channel]
        raise Violation(f"read of {window} channel {channel} field {field:#x}")

    def write(self, offset, value):
        window, channel, field = self.locate(offset)
        if self.damaged():
            self.unsent |= not field and not self.status.get((window, channel))
            return
        slave, peripheral, owner = self.every[channel]
        slave += 32 * (channel >= len(self.channels))
        if self.busy:
            raise Violation("access while a command is running")
        if window == "write" and owner != US:
            raise Violation("write through the channel of another processor")
        if (window, field) == ("write", 0x10):
            self.data[channel] = value
            return
        if field:
            raise Violation(f"write of {window} channel {channel} field {field:#x}")
        operation, register, extra = value >> 27, value >> 4 & 0xff, value & 0x7fff00f
        if operation != (window == "read") or extra:
            raise Violation(f"command {value:#x}")
        part = self.repeater if (slave & 31, peripheral) == (REPEATER, 0xfd) else \
            self.adc if (slave, peripheral) == (0, 0x90) else self.pins[slave, peripheral - 0x87]

        def fetch():
            self.result[channel] = part.load(register)

        def change():
            self.writes += 1
            if register not in part.settings:
                raise Violation(f"write of register {register:#x}")
            if register != self.stuck:
                part.store(register, self.data.get(channel, 0))
        self.commands += 1
        self.status[window, channel] = 0
        self.busy = (window, channel), fetch if window == "read" else change
        if self.delay == 0:
            self.finish()


class SpmiTest(Bridge):
    source, harness = "ArtPower/Spmi.c", "spmi.c"

    def attach(self, *arguments):
        device = self.start(Arbiter(*arguments))
        self.assertEqual(self.call("o", POLLS), [1])
        self.assertEqual(device.commands, 0)
        return device

    def drive(self, high, supply=2, strength=1, pin=PIN):
        return self.call("d", *pin, supply, strength, high)[0]

    def settled(self, device, high, supply=2, strength=1, pin=PIN):
        r = device.pins[pin].registers
        self.assertEqual([r[k] for k in SETTINGS], [1, supply, 5, high << 7, strength, 0x80])

    def test_drive(self):
        for version in (0x80000000, 0x80050000, 0x8fffffff):
            device = self.attach(version)
            for high in (1, 1, 0, 1):
                self.assertEqual(self.drive(high), 1)
                self.settled(device, high)
            self.assertEqual(self.drive(1, 1, 2, OTHER), 1)
            self.settled(device, 1, 1, 2, OTHER)
            self.settled(device, 1)
            self.assertEqual(self.drive(1, 1, 1, FAR), 1)
            self.settled(device, 1, 1, 1, FAR)

    def test_no_glitch(self):
        """The pad goes from its old level straight to the new one."""
        device = self.attach()
        gpio = device.pins[PIN]
        for mode, supply, level, function, enable, high in itertools.product(range(4), range(3), (0, 0x80), (0, 1, 6),
                                                                             (0, 0x80), (0, 1)):
            gpio.set(mode=mode, supply=supply, level=level | function, enable=enable)
            before = gpio.pads[0]
            self.assertEqual(self.drive(high), 1)
            self.assertEqual(gpio.pads[-1], (high, 2))
            for pad in gpio.pads[1:]:
                if pad != (high, 2):
                    self.assertTrue(pad is before is None or pad[0] == before[0], (before, gpio.pads))

    def test_input_never_floats(self):
        device = self.attach()
        gpio = device.pins[PIN]
        original = device.write

        def write(offset, value):
            original(offset, value)
            if gpio.pad() is None:
                self.assertEqual(gpio.registers[PULL], 4)
        device.write = write
        self.assertEqual(self.drive(0), 1)

    def test_supplies_of_each_type(self):
        for subtype in range(256):
            device = self.attach() if not subtype % 64 else device
            device.pins[PIN] = Gpio(subtype)
            for supply in (0, 1, 2, 3, 255):
                writes = device.writes
                valid = supply < SUBTYPES.get(subtype, 0)
                self.assertEqual(self.drive(1, supply), int(valid))
                self.assertEqual(device.writes > writes, valid)

    def test_other_peripherals(self):
        device = self.attach()
        for kind in (0, 0x0f, 0x11, 0xff):
            device.pins[PIN].registers[4] = kind
            self.assertEqual(self.drive(1), 0)
        self.assertEqual(self.drive(1, pin=(3, 8)), 0)
        self.assertEqual(self.drive(1, pin=(19, 9)), 0)
        self.assertEqual(device.writes, 0)

    def test_owners(self):
        ours, theirs = (3, 0x90, US), (3, 0x90, SECURE)
        for channels in ([theirs], [theirs, theirs], [(3, 0x91, US), (4, 0x90, US), (19, 0x90, US)], []):
            device = self.attach()
            device.channels = [(0, 1, US)] + channels + [(0, 2, US)] * (4 - len(channels))
            self.assertEqual(self.drive(1), 0)
            self.assertEqual(device.commands, 0)
        # The last own channel counts.
        device = self.attach()
        device.channels = [ours, theirs, ours, theirs, theirs]
        self.assertEqual(self.drive(1), 1)
        self.assertEqual(set(device.data), {2})
        # Each bus has its own addresses and owners.
        device = self.start(Arbiter())
        device.others = []
        self.assertEqual((self.call("o", POLLS), self.drive(1, pin=FAR), self.drive(1)), ([1], 0, 1))
        device = self.attach()
        self.assertEqual((self.drive(1, pin=(9, 8)), self.drive(1, pin=(35, 9))), (0, 0))
        device.others = [(9, 0x8f, SECURE), (9, 0x8f, SECURE), (9, 0x8f, SECURE)]
        self.assertEqual(self.drive(1, pin=FAR), 0)
        self.assertEqual(device.commands, 0)
        # The last address, pin and strength, in the first channel
        device = self.attach()
        device.channels, device.others = [(3, 0x90, US)] * 5, [(31, 0x99, US)] * 3
        device.pins[63, 18] = Gpio()
        self.assertEqual(self.drive(1, 2, 3, (63, 18)), 1)
        self.settled(device, 1, 2, 3, (63, 18))
        device.channels[0] = (4, 0x90, US)
        device.pins[4, 9] = Gpio()
        self.assertEqual(self.drive(1, pin=(4, 9)), 1)
        # The largest table, with the pin at its end.
        device = self.start(Arbiter())
        device.channels, device.others = [theirs] * 8190 + [ours], [theirs]
        self.assertEqual(self.call("o", POLLS), [1])
        self.assertEqual(self.drive(1), 1)
        self.settled(device, 1)

    def test_unknown_arbiters(self):
        ours = (3, 0x90, US)
        for version in (0, 0x70000000, 0x7fffffff, 0x90000000, ONES):
            device = self.start(Arbiter(version))
            self.assertEqual(self.call("o", POLLS), [0])
            self.assertEqual(self.drive(1), 0)
            self.assertEqual(device.commands, 0)
        for channels, fault in (([], None), ([ours], 2), ([ours], 3), ([ours] * 8190, None)):
            device = self.start(Arbiter())
            device.channels, device.fault = channels, fault
            self.assertEqual(self.call("o", POLLS), [0])

    def test_error_status(self):
        """Every command of a call can fail, and the bits depend on the version."""
        device = self.attach()
        self.assertEqual(self.drive(1), 1)
        total = device.commands
        self.assertEqual(total, 2 + 2*len(SETTINGS))
        for version, errors in ((0x8004ffff, (2, 4, 8)), (0x80050000, (2, 0x20, 0x40))):
            for number in range(1, total + 1):
                for error in errors:
                    device = self.attach(version)
                    device.errors = {number: DONE | error}
                    self.assertEqual(self.drive(1), 0)
                    self.assertEqual(device.commands, number)
                    # Nothing stays blocked by a command that finished.
                    self.assertEqual(self.drive(1), 1)
                    self.settled(device, 1)
        # Bits of the other layout are not errors.
        for version, others in ((0x80000000, 0x60), (0x80050000, 0x0c)):
            device = self.attach(version)
            device.extra = others
            self.assertEqual(self.drive(1), 1)
            self.settled(device, 1)

    def test_refused_settings(self):
        for register in SETTINGS:
            device = self.attach()
            device.pins[PIN].set(pull=4, buffer=2, supply=1, level=0, enable=0)
            device.stuck = register
            self.assertEqual(self.drive(1), 0)
            self.assertNotEqual(device.pins[PIN].pad(), (1, 1))

    def test_slow_and_lost_commands(self):
        device = self.attach()
        device.delay = POLLS
        original = device.write

        def slow(offset, value):
            device.delay = POLLS
            original(offset, value)
        device.write = slow
        self.assertEqual(self.drive(1), 1)
        self.settled(device, 1)
        total = device.commands
        for number in range(1, total + 1):
            device = self.attach()
            original = device.write

            def lost(offset, value, device=device, original=original, number=number):
                device.delay = None if device.commands + 1 >= number else 0
                original(offset, value)
            device.write = lost
            self.assertEqual(self.drive(1), 0)
            self.assertEqual(device.commands, number)
            # The command may still take effect, so nothing else is sent. The
            # simulation rejects any access to a channel meanwhile.
            self.assertEqual(self.drive(0), 0)
            self.assertEqual(device.commands, number)
            device.finish()
            device.write = original
            device.delay = 0
            self.assertEqual(self.drive(0), 1)
            self.settled(device, 0)

    def test_every_access_can_fail(self):
        device = self.attach()
        first = device.accesses
        self.assertEqual(self.drive(1), 1)
        total = device.accesses
        for stays in (False, True):
            for number in range(first + 1, total + 1):
                device = self.attach()
                device.fault, device.stays_dead = number, stays
                if self.drive(1):
                    # Only a bad poll is repeated.
                    self.assertFalse(stays)
                    self.settled(device, 1)
                device.dead, device.fault = False, None
                # A command that got lost looks like one that is still running.
                self.assertEqual(self.drive(0), int(not device.unsent))
                if device.unsent:
                    self.assertEqual(self.call("o", POLLS), [1])
                    self.assertEqual(self.drive(0), 1)
                self.settled(device, 0)


class SensorTest(Bridge):
    source, harness = "ArtPower/Spmi.c", "spmi.c"
    FAILED, BUSY, DONE = range(3)

    def attach(self, **settings):
        device = Arbiter()
        device.channels = [(0, 0x90, SECURE), (0, 0x90, US), (3, 0x90, US), (0, 0x91, US), (0, 0x90, SECURE)]
        device.others = [(0, 0x90, US), (9, 0x8f, US)]
        for name, value in settings.items():
            setattr(device.adc, name, value)
        if self.kit:
            self.device = device
        else:
            self.start(device)
        self.assertEqual(self.call("o", POLLS), [1])
        return device

    def measure(self, slave=1, channel=0x44, tries=8):
        for _ in range(tries):
            if (state := self.call("s", slave, channel)[0]) != self.BUSY:
                break
        if state != self.DONE:
            return state
        for _ in range(tries):
            if (state := self.call("a", 0)[0]) != self.BUSY:
                break
        return state

    def test_inputs(self):
        device = self.attach()
        for (slave, channel), code in device.adc.codes.items():
            self.assertEqual(self.measure(slave, channel), code << 4 | self.DONE)
        self.assertEqual(device.adc.conversions, list(device.adc.codes))
        # The other bits stay.
        self.assertEqual([device.adc.memory[at] for at in (0x52, 0x53, 0x55)], [0x16, 0xa8, 0x22])
        self.assertEqual(self.measure(2, 0x44), self.FAILED)
        # The error is gone with the next request.
        self.assertEqual(self.measure(), 0x8000 << 4 | self.DONE)

    def test_turns(self):
        """A request waits for the firmware, for the last result and for its own."""
        self.attach(slow=3, late=4)
        self.assertEqual(self.measure(), 0x8000 << 4 | self.DONE)
        device = self.attach()
        device.adc.memory[0x45] = 0
        self.assertEqual((self.measure(), device.writes), (self.BUSY, 0))
        device.adc.memory[0x45] = 1
        device.adc.memory[0x4a] = 1
        self.assertEqual(self.call("s", 1, 0x44), [self.BUSY])
        self.assertEqual(self.measure(), 0x8000 << 4 | self.DONE)
        device = self.attach(late=None)
        self.assertEqual(self.measure(39, 0x47), self.BUSY)
        # The late result of a request that was given up
        device.adc.late = 0
        self.assertEqual(self.measure(), 0x8000 << 4 | self.DONE)

    def test_other_owner(self):
        device = self.attach()
        device.channels = [(0, 0x90, SECURE), (1, 0x90, US), (0, 0x91, US)]
        self.assertEqual(self.call("o", POLLS), [1])
        self.assertEqual((self.measure(), device.commands), (self.FAILED, 0))

    def test_every_access_can_fail(self):
        device = self.attach()
        first = device.accesses
        self.assertEqual(self.measure(), 0x8000 << 4 | self.DONE)
        for stays in (False, True):
            for number in range(first + 1, device.accesses + 1):
                faulty = self.attach()
                faulty.fault, faulty.stays_dead = number, stays
                result = self.measure()
                self.assertIn(result & 15, (self.FAILED, self.BUSY, self.DONE))
                if result & 15 == self.DONE:
                    # A read command that got lost repeats the byte before it.
                    self.assertIn(result >> 4, (0x8000, 0x8001, 0))
                    self.assertFalse(stays)

    def test_pins(self):
        device = self.attach()
        device.channels[2] = (3, 0x90, US)
        gpio = device.pins[PIN]
        gpio.registers[0x10] = 0
        for level in (0, 1):
            gpio.registers[0x10] = 0x80 | level
            self.assertEqual(self.call("i", *PIN), [1 + level])
        for changes in ({"mode": 1}, {"enable": 0}):
            gpio.set(**changes)
            self.assertEqual(self.call("i", *PIN), [0])
            gpio.set(mode=0, enable=0x80)
        self.assertEqual(self.call("i", 3, 8), [0])
        gpio.registers[4] = 0x11
        self.assertEqual((self.call("i", *PIN), device.writes), ([0], 0))

    def test_curve(self):
        """This Steinhart-Hart equation agrees with the table of the vendor within 0.08 degrees."""
        self.attach()

        def celsius(ohms):
            x = math.log(ohms / 1e5)
            return 1 / (0.003354281 + 2.381775e-4 * x + 2.644434e-6 * x ** 2 + 9.765878e-8 * x ** 3) - 273.15
        last = -40 * 1024
        for code in [*range(0xffff, 0, -97), 0]:
            value = self.call("t", code)[0]
            value -= (value >> 31) << 32
            self.assertGreaterEqual(value, last)
            last = value
            exact = -40 if code == 0xffff else 128 if not code else celsius(code * 1e5 / (0xffff - code))
            self.assertAlmostEqual(value / 1024, min(max(exact, -40), 128), delta=0.16)


class RepeaterTest(Bridge):
    source, harness = "ArtPower/Spmi.c", "spmi.c"

    def attach(self, **settings):
        """One process serves many arbiters. The repeater is on bus 1."""
        device = Arbiter()
        device.others = [(REPEATER, 0xfd, SECURE), (REPEATER, 0xfe, US), (REPEATER, 0xfd, US), (REPEATER, 0xfd, SECURE)]
        for name, value in settings.items():
            getattr(device, name)
            setattr(device, name, value)
        if self.kit:
            self.device = device
        else:
            self.start(device)
        self.assertEqual(self.call("o", POLLS), [1])
        return device

    def on(self, tune=DEFAULT, host=0, slave=32 + REPEATER):
        return self.call("u", slave, host, *tune)[0]

    def settled(self, device, tune=DEFAULT, host=0):
        self.assertEqual(device.repeater.registers, {ENABLE: 0x80, **dict(zip(TUNES, tune)),
                                                     CLOCK_FORCED: host << 6, CLOCK_VALUE: host << 6})

    def test_same_result_as_the_vendor(self):
        """The vendor tunes in up to four passes before it waits. Only the last one leaves a trace."""
        for first, added, host in ((DEFAULT, None, 0), (GLOBAL, None, 0), (DEFAULT, HOST, 1), (GLOBAL, HOST, 1)):
            device = self.attach()
            vendor = {register: 0x2a for register in Repeater.settings}
            vendor.update([(ENABLE, 0x80), *VENDOR, *zip(TUNES, first), *zip(TUNES, added or first)])
            vendor.update({CLOCK_FORCED: host << 6, CLOCK_VALUE: host << 6})
            self.assertEqual(self.on(added or first, host), 1)
            self.assertEqual(device.repeater.registers, vendor)
            self.assertEqual([register for register, _ in device.repeater.log], list(Repeater.settings))

    def test_roles(self):
        device = self.attach()
        for tune, host in ((DEFAULT, 0), (HOST, 1), (HOST, 1), (GLOBAL, 0)):
            self.assertEqual(self.on(tune, host), 1)
            self.settled(device, tune, host)

    def test_other_owners_and_addresses(self):
        ours, theirs = (REPEATER, 0xfd, US), (REPEATER, 0xfd, SECURE)
        for others in ([theirs], [(REPEATER, 0xfc, US), (6, 0xfd, US), (23, 0xfd, US)], []):
            device = self.attach(others=others, channels=[ours])
            self.assertEqual((self.on(), device.commands), (0, 0))
            self.assertEqual(self.on(slave=REPEATER), 1)
            self.settled(device)
        # The last address of the last bus
        device = self.attach(others=[(31, 0xfd, SECURE)])
        self.assertEqual((self.on(slave=63), device.commands), (0, 0))
        # There is no third bus.
        device = self.attach()
        for slave in (64, 64 + REPEATER, 255):
            accesses = device.accesses
            self.assertEqual((self.on(slave=slave), device.accesses), (0, accesses))

    def test_wait(self):
        for warm in range(26):
            device = self.attach()
            device.repeater.warm = warm
            self.assertEqual(self.on(), 1)
            self.settled(device)
            self.assertLessEqual(device.time, warm + 5)
        device = self.attach()
        device.repeater.warm = None
        self.assertEqual(self.on(), 0)
        self.assertEqual((device.time, device.repeater.looks), (25, 6))
        self.assertEqual(device.repeater.log[-1][0], TUNES[-1])
        device.repeater.warm = 3
        self.assertEqual(self.on(), 1)
        self.settled(device)

    def test_bad_read_is_not_ready(self):
        """All ones have the bit of a running repeater."""
        device = self.attach()
        device.repeater.warm = None
        first = device.accesses
        self.assertEqual(self.on(), 0)
        for number in range(first + 1, device.accesses + 1):
            device = self.attach(fault=number)
            device.repeater.warm = None
            self.assertEqual(self.on(), 0)

    def test_refused_settings(self):
        for register in Repeater.settings:
            device = self.attach(stuck=register)
            self.assertEqual(self.on(), 0)
            device.stuck = None
            self.assertEqual(self.on(), 1)
            self.settled(device)

    def test_error_status(self):
        device = self.attach()
        self.assertEqual(self.on(), 1)
        total = device.commands
        self.assertEqual(total, 2*len(Repeater.settings) + 1)
        for number in range(1, total + 1):
            device = self.attach(errors={number: DONE | 2})
            self.assertEqual((self.on(), device.commands), (0, number))
            self.assertEqual(self.on(), 1)
            self.settled(device)

    def test_lost_commands(self):
        for number in range(1, 2*len(Repeater.settings) + 2):
            device = self.attach()
            original = device.write

            def lost(offset, value, device=device, original=original, number=number):
                device.delay = None if device.commands + 1 >= number else 0
                original(offset, value)
            device.write = lost
            # Nothing else is sent until the command finishes.
            self.assertEqual((self.on(), self.on(), device.commands), (0, 0, number))
            device.write, device.delay = original, 0
            device.finish()
            self.assertEqual(self.on(), 1)
            self.settled(device)

    def test_every_access_can_fail(self):
        device = self.attach()
        first = device.accesses
        self.assertEqual(self.on(), 1)
        total = device.accesses
        for stays in (False, True):
            for number in range(first + 1, total + 1):
                device = self.attach()
                device.fault, device.stays_dead = number, stays
                if self.on():
                    self.assertFalse(stays)
                    self.settled(device)
                device.dead, device.fault = False, None
                if device.unsent:
                    self.assertEqual((self.on(), self.call("o", POLLS)), (0, [1]))
                self.assertEqual(self.on(), 1)
                self.settled(device)


if __name__ == "__main__":
    unittest.main()
