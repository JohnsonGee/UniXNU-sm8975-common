# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the USB kit against a simulated controller, its PHYs and the embedded debugger."""
import unittest

from bridge import ONES
from usb import (ASLEEP2, ASLEEP3, CONFIG2, CONFIG3, CONTROLLER, CORE, DEVICE, EVENTS, EYE, LINK_POWER, LINK_RESET,
                 LINK_START, MASKS, NOTICE, PHY3, POLLS, ROLE, RUN, SOFT_RESET, TIMER, USB2, USB2_WRITES, USB3, USB30,
                 USB31, USB32, USER, UTMI, V170, V180, V190, V200, VBUS2, VBUS3, WAKE, Hardware, UsbBoard)


class UsbTest(UsbBoard):
    source, harness = "ArtLinks/Usb.c", "usb.c"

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
