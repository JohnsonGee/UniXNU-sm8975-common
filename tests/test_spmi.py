# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the PMIC GPIO kit against a simulated SPMI arbiter."""
import itertools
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


class Gpio:
    """An input with a pull-down unless a test changes it."""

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

    def set(self, **changes):
        self.registers.update({globals()[k.upper()]: v for k, v in changes.items()})
        self.pads = [self.pad()]


class Arbiter:
    def __init__(self, version=0x80050000):
        self.version = version
        self.pins = {PIN: Gpio(), OTHER: Gpio(), FAR: Gpio()}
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
        gpio = self.pins[slave, peripheral - 0x87]

        def fetch():
            self.result[channel] = gpio.registers[register]

        def change():
            self.writes += 1
            if register not in SETTINGS:
                raise Violation(f"write of register {register:#x}")
            if register != self.stuck:
                gpio.registers[register] = self.data.get(channel, 0)
                gpio.pads.append(gpio.pad())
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


if __name__ == "__main__":
    unittest.main()
