# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Compare the bandwidth votes with an independent model of the interconnect."""
import random
import re
import struct
import unittest

from bridge import KIT, Bridge
from test_rpmh import BCM, database
from test_rsc import Device

COMMIT, VALID, MOST = 1 << 30, 1 << 29, 0x3fff
# What the nodes on each path of the vendor driver vote for
PATHS = {name: votes.split() for name, votes in (line.split(maxsplit=1) for line in """
CPU SH1 SH0 MC0
UFS SN2 SN0 SH1 SH0 MC0
UFS_CONFIG SH1 CN0
USB SN2 SN0 SH1 SH0 MC0
USB_IPA SN2 SN0 SH1 CN0
USB_CONFIG SH1 CN0
PCIE_LINK SN3
PCIE SH1 SH0 MC0
GPU SH1 SH0 MC0
GPU_SMMU SH1 SH0 MC0
DISPLAY MM0 SH1 SH0 MC0
DISPLAY_CONFIG SH1 CN0 CN1
VIDEO_CACHE MM1 SH1 SH0
VIDEO MC0
VIDEO_CONFIG SH1 CN0
CAMERA MM0 MM1 SH1 SH0 MC0
CAMERA_CONFIG SH1 CN0
MODEM MC0
ADSP LP0 SH1 SH0 MC0
CDSP CO0 SH1 SH0 MC0
SOCCP SN2 SN0 SH1 SH0 MC0
SOCCP_CONFIG SH1 CN0
CRYPTO CE0 SN2 SN0 SH1 SH0 MC0
QUP1 QUP1
QUP2 QUP2
QUP3 QUP3
QUP4 QUP4
QUP_CONFIG SH1 CN0
QUP SN2 SN0 SH1 SH0 MC0
""".strip().splitlines())}
# Bytes and channels of each port and the factor of its vote
PORTS = {"SN2": (32, 1, 1000), "SN0": (32, 1, 1000), "SH0": (32, 4, 1000), "MC0": (4, 4, 1000), "SN3": (8, 1, 1000),
         "MM0": (32, 2, 1000), "CN1": (4, 1, 1000), "LP0": (32, 1, 1000), "CE0": (32, 1, 1000),
         "QUP1": (4, 1, 1), "QUP2": (4, 1, 1), "QUP3": (4, 1, 1), "QUP4": (4, 1, 1)}
SWITCHES = ("SH1", "CN0", "MM1", "CO0")
KEPT = ("SN0", "SH0", "MC0", "CN0")
SHARED = (*KEPT, "SH1", "SN2", "MM0", "MM1", "CN1")
NAMES = [*PORTS, *SWITCHES]
ADDRESSES = {name: 0x50000 + 4 * i for i, name in enumerate(NAMES, 1)}
# Synthetic units. The real ones are in the command database of the phone.
UNITS = {name: (100000 * (i % 5 + 1), 4 << i % 4) for i, name in enumerate(NAMES)}


def listing(units=UNITS, without=None, kind=BCM):
    return database([(kind, [(name, ADDRESSES[name] + 0x10000 * (kind - BCM), struct.pack("<IH2B", *units[name], 0, 0))
                             for name in NAMES if name != without])])


def expected(name, requests, released):
    users = [requests[path] for path, votes in PATHS.items() if name in votes and path in requests]
    average, peak = sum(a for a, _ in users), max((p for _, p in users), default=0)
    used = average or peak
    if name in SHARED and not released:
        return None if not used else COMMIT | VALID | (1 if name in SWITCHES else MOST << 14 | MOST)
    if name in SWITCHES:
        return COMMIT | VALID | 1 if used or name in KEPT else COMMIT
    size, channels, factor = PORTS[name]
    unit, width = UNITS[name]

    def part(value, by):
        return max(1, value // by) if value else 0
    x = min(MOST, part(part(average * width, size * channels) * factor, unit))
    y = min(MOST, part(part(peak * width, size) * factor, unit))
    if name in KEPT and not used:
        x = y = 1
    return COMMIT | (VALID if x or y else 0) | x << 14 | y


class Bandwidth(Bridge):
    source, harness = "ArtPower/Bandwidth.c ArtPower/Rpmh.c ArtPower/Rsc.c", "bandwidth.c"

    def attach(self, db=None, want=1):
        device = self.start(Device())
        db = listing() if db is None else db
        self.assertEqual(self.call("o", 40, len(db), *db), [want])
        self.assertEqual(device.writes, 0)
        return device

    def ask(self, path, average, peak):
        return self.call("s", list(PATHS).index(path), average, peak)[0]

    def votes(self, device):
        """The last value of each vote."""
        names = {address: name for name, address in ADDRESSES.items()}
        return {names[address]: value for address, value in device.applied}

    def test_names(self):
        body = re.search(r"enum ArtPath {(.*?)};", (KIT / "ArtPower/Bandwidth.h").read_text(), re.S).group(1)
        self.assertEqual(re.findall(r"ART_(\w+)_PATH\b", re.sub("//.*", "", body)), list(PATHS))

    def test_rejected_databases(self):
        for name in NAMES:
            self.attach(listing(without=name), 0)
            self.assertEqual((self.ask("CPU", 1, 1), self.call("e")), (0, [0]))
            for bad in ((0, 8), (1000, 0)):
                self.attach(listing({**UNITS, name: bad}), int(name in SWITCHES))
        self.attach(listing(kind=4), 0)
        self.attach(b"\0", 0)

    def test_bounds(self):
        device = self.attach()
        self.assertEqual(self.call("s", len(PATHS), 1, 1), [0])
        self.assertEqual(device.writes, 0)

    def test_each_path(self):
        for released in (False, True):
            for path, used in PATHS.items():
                device = self.attach()
                if released:
                    self.assertEqual(self.call("e"), [1])
                    self.assertEqual(self.votes(device), {name: expected(name, {}, True) for name in SHARED})
                    device.log.clear()
                self.assertEqual(self.ask(path, 123456, 654321), 1)
                requests = {path: (123456, 654321)}
                self.assertEqual(self.votes(device), {
                    name: expected(name, requests, released) for name in used
                    if not released or name not in KEPT or name != "CN0"})
                count = device.writes
                self.assertEqual((self.ask(path, 123456, 654321), device.writes), (1, count))
                device.log.clear()
                self.assertEqual(self.ask(path, 0, 0), 1)
                self.assertEqual(self.votes(device), {
                    name: expected(name, {}, released) for name in used
                    if (released or name not in SHARED) and name != "CN0"})

    def test_half_requests(self):
        for request in ((1, 0), (0, 1)):
            device = self.attach()
            self.assertEqual(self.ask("GPU", *request), 1)
            self.assertEqual(self.votes(device), {name: expected(name, {"GPU": request}, False) for name in PATHS["GPU"]})

    def test_rounding(self):
        device = self.attach()
        self.assertEqual(self.call("e"), [1])
        for path in PATHS:
            for average, peak in ((1, 0), (0, 1), (0xffffffff, 0xffffffff), (7376000, 1000)):
                self.assertEqual(self.ask(path, average, peak), 1)
                for name in PATHS[path]:
                    self.assertEqual(self.votes(device)[name], expected(name, {path: (average, peak)}, True))
            self.assertEqual(self.ask(path, 0, 0), 1)

    def test_shared_use(self):
        rng = random.Random(3)
        device = self.attach()
        requests, released, state = {}, False, {}
        for step in range(1500):
            if step == 500:
                released = True
                self.assertEqual(self.call("e"), [1])
            path = rng.choice(list(PATHS))
            request = (0, 0) if rng.random() < .4 else tuple(rng.randrange(1 << rng.randrange(33)) for _ in range(2))
            requests[path] = request
            self.assertEqual(self.ask(path, *request), 1)
            state = self.votes(device)
            for name in NAMES:
                want = expected(name, requests, released)
                if want is None:     # nothing was asked, or only earlier
                    self.assertIn(state.get(name), (None, expected(name, {p: (1, 1) for p in PATHS}, False)))
                else:
                    self.assertEqual(state.get(name, COMMIT), want, (step, name))

    def test_failures(self):
        """Lose the acknowledgement of each vote in turn."""
        for released in (False, True):
            for target in range(len(PATHS["CRYPTO"])):
                device = self.attach()
                if released:
                    self.assertEqual(self.call("e"), [1])
                lost = ADDRESSES[sorted(PATHS["CRYPTO"])[target]]
                device.stuck = lambda offset, value: value == lost
                self.assertEqual(self.ask("CRYPTO", 5000000, 9000000), 0)
                device.stuck = lambda offset, value: False
                count = len(device.applied)
                self.assertEqual(self.ask("CRYPTO", 5000000, 9000000), 1)
                self.assertEqual(len(device.applied), count + 1)
                for name in PATHS["CRYPTO"]:
                    self.assertEqual(self.votes(device)[name], expected(name, {"CRYPTO": (5000000, 9000000)}, released))

    def test_late_acknowledgement(self):
        device = self.attach()
        device.delay = None
        self.assertEqual(self.ask("QUP4", 1, 1), 0)
        device.delay = 1
        device.drain()
        self.assertEqual((self.ask("QUP4", 0, 0), self.votes(device)["QUP4"]), (1, COMMIT))
        # The lost request may have replaced a confirmed one, so that is sent again.
        device.delay = None
        self.assertEqual(self.ask("QUP4", 1, 1), 0)
        device.delay = 1
        device.drain()
        self.assertEqual((self.ask("QUP4", 0, 0), self.votes(device)["QUP4"]), (1, COMMIT))

    def test_failed_release(self):
        device = self.attach()
        device.dead = True
        self.assertEqual(self.call("e"), [0])
        device.dead = False
        self.assertEqual(self.call("e"), [1])
        self.assertEqual(self.votes(device), {name: expected(name, {}, True) for name in SHARED})


if __name__ == "__main__":
    unittest.main()
