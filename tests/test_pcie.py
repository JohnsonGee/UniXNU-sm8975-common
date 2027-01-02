# SPDX-License-Identifier: MPL-2.0
# Copyright (c) 2027, JohnsonGee

"""Run the PCIe kit against a simulated root port with its PHY and the devices behind it."""
import copy
import hashlib
import itertools
import random
import unittest

from bridge import ONES, Violation
from line import IDLE_LIMIT, SILENT_LIMIT, LineBridge

POLLS = 3
PARF, PHY, PORT, SLEEP = 0x1c00000, 0x1c06000, 0x40000000, 0x1000
TRANSLATION = PORT + 0x10000000
OK, ARGUMENT, CLOSED, LINK, ABSENT = range(5)
ROUND = 5000      # microseconds between two looks at the link
SETTLED = 0x11    # training state of a working link
# SHA-256 over the lines "offset value" in hexadecimal, sorted by offset, of the
# 126 writes of qcom,phy-sequence in the pcie0 node of the Madrid device tree
# OS4.0.37.0.XEOCNXM, without the last two, which start the PHY.
PHY_SETTINGS = "aa37c294962dadd9b2382dd8ebfd28e3e24ff66871d305307b601278d6869777"
# Registers as (bits that the kit owns, value). All other bits must survive.
WRAPPER = {0x2c70: (1, 0), 0x1000: (ONES, 4), 0x20: (1 << 5, 1 << 5), 0x40: (1, 0), 0x0: (ONES, 0x365e),
           0x174: (1 << 4, 1 << 4), 0x22c: (ONES, 0), 0x350: (ONES, 0), 0x354: (ONES, 4), 0x634: (ONES, 0x10000000),
           0x638: (ONES, 4), 0x358: (ONES, 0), 0x35c: (ONES, 1 << 31), 0x1a8: (1 << 31, 1 << 31), 0x50c: (3 << 25, 0)}
# Written with all ones if the feature bit is set
FEATURES = {31: (0x64c, 0x650), 30: (0x2da8, 0x2dac, 0x2db0, 0x2db4)}
BEFORE_TRAINING = {0x8: (0xffffff00, 0x6040000), 0x18: (0xffffff, 0xff0100), 0x714: (1 << 5, 1 << 5),
                   0x80c: (0x1f00, 0x100), 0x8bc: (1, 0), 0x78: (0x7000, 0x5000)}
GEN3 = {0x890: (3 << 24 | 1, 0), 0x8a8: (0xffff00, 0)}
AFTER_TRAINING = {0x70c: (1 << 15, 1 << 15), 0xb40: (ONES, 20), 0x3c: (3 << 16, 3 << 16), 0x78: (0x700f, 0x500f)}
OWNED = {**{k: m for k, (m, _) in {**BEFORE_TRAINING, **GEN3, **AFTER_TRAINING}.items()}, 0x4: 6, 0x20: 0xfff0fff0,
         0xa0: 0xf, 0x820: ONES, 0x824: ONES, 0x828: ONES, 0x82c: ONES, 0x830: ONES}
STATUS_ABOVE = (0x4, 0x78, 0xa0)   # ones written to the high half clear it
MEMORY, MASTER = 2, 4
RADIO, BEHIND = 0x100, 0x208       # a device on the link and one behind another bridge
TWIN = 0x209                       # has the same place in the stream table as the radio
STREAMS = ((0, 0), (RADIO, 1), (TWIN, 2))
BELL = 0x9ffff000                  # where the devices send MSIs
UNTOUCHED = 0x5ca1ab1e             # a result that the kit did not write
LOST, GATES = 1 << 1, 0xff << 23   # events of the wrapper: the link went down, and its way for the MSIs
MSI, EVENT = 0, 1                  # the two interrupts


def crc8(data):
    """Polynomial 0x07, most significant bit first. The check value of "123456789" is 0xf4."""
    rest = 0
    for byte in data:
        rest ^= byte
        for _ in range(8):
            rest = (rest << 1 ^ (0x07 if rest & 0x80 else 0)) & 0xff
    return rest


def slot_of(device):
    return crc8(device.to_bytes(2, "big"))


def blind(address):
    """Registers that the kit writes without reading them back: PHY settings, masks, MSI status and devices."""
    return (PHY <= address < PHY + 0x2000 and address - PHY not in (0x400, 0x440, 0x444) or
            address - PARF in FEATURES[31] + FEATURES[30] or address == PORT + 0x830 or
            PORT + 0x100000 <= address < TRANSLATION)


class Hardware:
    def __init__(self, seed=0, **settings):
        self.random = random.Random(seed)
        self.time = 0
        self.revision, self.features = 0x1480, 0
        self.identity, self.express = 0x010817cb, 0x0142b010
        self.capabilities = {0x100: 0x148_2_0001, 0x148: 0x168_1_0019, 0x168: 0x000_1_0026}
        self.fastest, self.speed, self.lanes = 3, 3, 2    # limit of the port and abilities of the device
        self.phy_us = 2500                                # from the start until the PHY is ready
        self.physical_us, self.data_us, self.settled_us = 7000, 12000, 17000
        self.drain_us = 8000                              # from PERST until the link is down
        self.rest_us = 6000                               # from the turn off message until the link rests
        self.powered = True                               # the device behind the link
        self.devices = {RADIO: {0: 0x111117cb, 0x10: 0xc, 0xffc: ONES}, BEHIND: {0: 0x17cb1234}}
        self.accesses = 0
        self.writes = []
        self.dies_at = self.drops_at = None
        self.bad_at = ()
        self.lost = None         # address of a write that got lost alone
        self.misleading = False  # the status says that the link rests
        self.restless = False    # the working link trains again at every other look
        self.whole = True        # death takes all blocks, not only the one in use
        self.dead = set()
        self.ghosts = set()      # registers whose last value in this call came from a dead block
        self.stuck = None        # address, bit and whether it may change once
        for name, value in settings.items():
            getattr(self, name)
            setattr(self, name, value)
        self.reset()

    def reset(self):
        """What the owner does before preparing: hold PERST and pulse the resets of the port and the PHY."""
        noise = self.random.getrandbits
        self.pipe = self.released = self.checked = self.dropped = self.again = False
        self.started = self.training = self.told = None
        self.held = -1 << 40                              # when PERST was asserted
        self.lost_requests = 0                            # since the last look at the link
        # Every owned bit starts wrong, and a whole register may even start with all ones.
        self.store = {PARF + at: noise(32) & ~mask | ~value & mask for at, (mask, value) in WRAPPER.items()}
        for at in (*FEATURES[31], *FEATURES[30], *range(0x2000, 0x2400, 4)):
            self.store[PARF + at] = noise(31) | 1
        self.store |= {PARF + 0x1b0: noise(32) & ~0x93f, PARF + 0x2c00: noise(32) | 1,
                       PARF + 0x224: 0, PARF + 0x2c4: noise(32) & ~0x100 | 1, PHY + 0x400: noise(8) | 1, PHY + 0x440: 0,
                       PHY + 0x444: noise(8) & ~3}
        wanted = {**GEN3, **AFTER_TRAINING, **BEFORE_TRAINING}
        self.store |= {PORT + at: noise(32) & ~mask | ~wanted.get(at, (0, 0))[1] & mask for at, mask in OWNED.items()}
        self.store |= {PORT + 0x4: 0xffff7ff9, PORT + 0x78: 0xffffaff0, PORT + 0xa0: 0xffff7ff0,
                       PORT + 0x20: 0x00010001, PORT + 0x8bc: noise(31) << 1, PORT + 0x828: 0,
                       PORT + 0x82c: noise(31), PORT + 0x830: 0, self.presets: noise(32)}
        for region in range(3):
            for field in (0, 4, 8, 0xc, 0x10, 0x14, 0x18):
                self.store[TRANSLATION + 0x200*region + field] = noise(31) | 1 << 31

    @property
    def presets(self):
        return PORT + 0xc + next((at for at, header in self.capabilities.items() if header & 0xffff == 0x19), 0xa00)

    def release(self):
        """The owner raises PERST after the device had its power for long enough."""
        self.released = True
        self.time += 101000

    def hold(self):
        if self.released:
            self.held = self.time
        self.released = False

    def holds(self, base, registers):
        return all(self.store[base + at] & mask == value & mask for at, (mask, value) in registers.items())

    # State

    def phy_ready(self):
        return self.started is not None and self.pipe and self.time - self.started >= self.phy_us

    def link(self, after):
        """Whether the link got as far as it does within that time."""
        return (self.training is not None and self.time - self.training >= after and self.powered and
                self.phy_ready() and not self.dropped and not self.rests() and
                (self.released or self.time - self.held < self.drain_us))

    def up(self):
        return self.link(self.data_us)

    def rests(self):
        return self.told is not None and self.time - self.told >= self.rest_us

    def demand_port(self):
        if not self.phy_ready() or self.rests():
            raise Violation("the port has no clock from its PHY or its link rests")

    def read(self, address):
        if self.damaged(address):
            self.ghosts.add(address)
            return ONES
        self.ghosts.discard(address)
        if address >= PORT + 0x100000 and address < TRANSLATION:
            registers = self.target(address)
            return ONES if registers is None else registers.get(address & 0xffc, 0)
        if address >= PORT:
            self.demand_port()
        if address == PORT + 0x80:
            settled = self.link(self.settled_us)
            again = self.checked and self.restless and not self.again
            self.checked, self.again, self.lost_requests = self.up() and settled, again, 0
            speed = min(self.speed, self.store[PORT + 0xa0] & 0xf, self.fastest) if settled else 1
            return 0x1040 | (speed | self.lanes << 4 | (again or not settled) << 11 | self.up() << 13) << 16
        known = {PARF + 0x28: 0xfffff87f | (self.rests() or self.misleading) * 3 << 7,
                 PARF + 0x170: self.revision, PARF + 0x640: self.features << 30 | 0x155,
                 PORT: self.identity, PORT + 0x70: self.express, PORT + 0x7c: 0x0047b820 | self.fastest,
                 PHY + 0x414: 0x8f | (self.started is None or self.time - self.started >= 1000 and
                                      not self.phy_ready()) << 6,
                 PORT + 0xf28: 0x80000021 | self.link(self.physical_us) << 10 |
                 (SETTLED if self.up() else 0xd if self.link(self.physical_us) else 3) << 12}
        if address in known:
            return known[address]
        if address in self.store:
            return self.store[address] | (self.random.getrandbits(6) if address == PARF + 0x1b0 else 0)
        if address - PORT in self.capabilities:
            return self.capabilities[address - PORT]
        raise Violation(f"read of {address:#x}")

    def write(self, address, value):
        if address == SLEEP:
            self.time += value
            return
        if address in self.ghosts:
            raise Violation(f"{address:#x} was written after it read as all ones")
        if self.damaged(address):
            self.lost = address
            return
        before = self.store.get(address, 0)
        if address >= TRANSLATION:
            self.translate(address, value)
        elif address >= PORT + 0x100000:
            registers = self.target(address)
            if registers is not None:
                registers[address & 0xffc] = value
            return
        elif address >= PORT:
            value = self.port(address, before, value)
        elif address >= PHY:
            return self.phy(address, value)
        else:
            self.wrapper(address - PARF, before, value)
            value &= ~0x3f if address == PARF + 0x1b0 else ONES   # the training state
        if address == PARF + 0x228:
            self.store[PARF + 0x224] &= ~value
            return
        self.keep(address, value)
        if address == PARF + 0x1b0 and value & ~before & 0x100:
            self.train()

    def keep(self, address, value):
        before = self.store.get(address, 0)
        self.writes.append((address, before, value))
        if self.stuck and self.stuck[0] == address:
            _, bit, once = self.stuck
            if not once:
                value = value & ~(1 << bit) | before & 1 << bit
            elif (before ^ value) >> bit & 1:
                self.stuck = address, bit, False
        self.store[address] = value

    def damaged(self, address):
        block = next(base for base in (PORT, PHY, PARF) if address >= base)
        self.accesses += 1
        if self.accesses == self.dies_at:
            self.dead = {PARF, PHY, PORT} if self.whole else {block}
        self.dropped |= self.accesses == self.drops_at
        return block in self.dead or self.accesses in self.bad_at

    def tick(self):
        self.time += 1

    def wrapper(self, at, before, value):
        masks = {**{k: m for k, (m, _) in WRAPPER.items()}, 0x1b0: 0x13f, 0x2c00: 1, 0x228: ONES,
                 0x2c4: 1 if self.revision >= 0x1470 else 0x101}
        if 0x2000 <= at < 0x2400:
            if self.store[PARF + 0x2c00] & 1 or self.store[PORT + 0x4] & MASTER:
                raise Violation("the stream table is in use or off")
            return
        for bit, group in FEATURES.items():
            if at in group:
                if value != ONES or not self.features >> bit - 30 & 1:
                    raise Violation(f"unexpected mask {at:#x}")
                masks[at] = ONES
        if at not in masks:
            raise Violation(f"write to {at:#x} of the wrapper")
        if (before ^ value) & ~masks[at]:
            raise Violation(f"foreign bits of {at:#x} of the wrapper")
        if at == 0x2c4 or at == 0x40 and value & 1:
            if value & 1 and self.store[PHY + 0x440]:
                raise Violation("parked before the PHY is off")
        elif at not in (0x1b0, 0x2c00, 0x228, 0x22c) and self.store[PHY + 0x440]:
            raise Violation("the wrapper was set up after the PHY")

    def phy(self, address, value):
        at, store = address - PHY, self.store
        controls = PHY + 0x400, PHY + 0x440, PHY + 0x444
        if address in controls:
            before = store[address]
            if (before ^ value) & ~3:
                raise Violation("foreign bits of the PHY")
            if at == 0x440 and not before and value and not (self.holds(PARF, WRAPPER) and all(
                    store[PARF + k] == ONES for bit, group in FEATURES.items() if self.features >> bit - 30 & 1
                    for k in group)):
                raise Violation("the PHY came before the wrapper")
            if self.up():
                raise Violation("the PHY stopped under a working link")
            self.keep(address, value)
            if store[PHY + 0x444] & 3 == 3 and not store[PHY + 0x400] & 1 and store[PHY + 0x440] == 3:
                if self.started is None:
                    self.start_phy()
            else:
                self.started = self.training = self.told = None
            return
        if store[PHY + 0x440] != 3 or not store[PHY + 0x400] & 1 or store[PHY + 0x444] & 3:
            raise Violation("a PHY setting while it is off or running")
        store[address] = value

    def start_phy(self):
        settings = sorted((a - PHY, v) for a, v in self.store.items() if PHY <= a < PHY + 0x2000)
        lines = "".join(f"{at:x} {value:x}\n" for at, value in settings if at not in (0x400, 0x444))
        if hashlib.sha256(lines.encode()).hexdigest() != PHY_SETTINGS:
            raise Violation("the PHY started with other settings")
        self.started = self.time

    def port(self, address, before, value):
        at = address - PORT
        self.demand_port()
        if at == 0xf24:
            if value != 0x10 or not self.up():
                raise Violation("only a turn off message over a working link is known")
            self.told = self.time
            return 0
        if address != self.presets and at not in OWNED:
            raise Violation(f"write to {at:#x} of the port")
        if (at == 0x8 or address == self.presets) and not self.store[PORT + 0x8bc] & 1:
            raise Violation(f"{at:#x} is locked")
        if at in (0x70c, 0xb40, 0x3c) and not self.up():
            raise Violation(f"{at:#x} comes after the training")
        if at in STATUS_ABOVE:
            if value >> 16:
                raise Violation("lost status bits")
            value |= before & 0xffff0000
        if address != self.presets and (before ^ value) & ~OWNED[at]:
            raise Violation(f"foreign bits of {at:#x} of the port")
        if at == 0x830:
            return before & ~value
        if at in (0x820, 0x824) and self.store[PORT + 0x828]:
            raise Violation("the receiver moved while it runs")
        return value

    def translate(self, address, value):
        region, field = divmod(address - TRANSLATION, 0x200)
        if address not in self.store:
            raise Violation(f"unknown translation register {address - TRANSLATION:#x}")
        kind, mode, low, _, limit = (self.store[TRANSLATION + 0x200*region + at] for at in (0, 4, 8, 0xc, 0x10))
        if field != 4 and mode >> 31:
            raise Violation("a region changed while it is on")
        if field == 4 and value not in (0, 1 << 31, 9 << 28):
            raise Violation("unknown mode of a region")
        if field == 4 and value and (low & 0xfff or ~limit & 0xfff or kind not in (0, 4, 5)):
            raise Violation("a region must consist of whole pages")

    def train(self):
        options = {0x2c4: (1, 0) if self.revision >= 0x1470 else (0x101, 0x100)}
        complete = self.holds(PORT, BEFORE_TRAINING) and self.holds(PARF, options)
        if self.fastest >= 3:
            complete &= self.holds(PORT, GEN3) and self.store[self.presets] == 0x55555555 or self.odd_list()
        if not complete or not self.released or not self.phy_ready():
            raise Violation("trained too early")
        self.training = self.time

    def odd_list(self):
        return self.holds(PORT, GEN3) and all(header & 0xffff != 0x19 for header in self.capabilities.values())

    def target(self, address):
        """Registers of the device that an access to the configuration space reaches."""
        if not self.checked or not self.phy_ready():
            raise Violation("configuration access without a working link")
        device = address - PORT >> 12 & 0xffff
        full = 0x400000000 + address - PORT
        for region in range(3):
            kind, mode, low, high, limit, target, target_high = (
                self.store[TRANSLATION + 0x200*region + field] for field in (0, 4, 8, 0xc, 0x10, 0x14, 0x18))
            if mode >> 31 and high << 32 | low <= full <= (high << 32 | limit):
                break
        else:
            raise Violation("configuration access without translation")
        if (kind, mode, target, target_high) != (4 if device >> 8 == 1 else 5, 9 << 28, 0, 0):
            raise Violation("wrong configuration translation")
        if device >> 8 == 1 and device & 0xf8:
            raise Violation("alias of the device on the link")
        if self.up():
            return self.devices.get(device)
        self.lost_requests += 1
        if self.lost_requests > 2:
            raise Violation("too many requests to a link that is down")
        return None

    def stream(self, device):
        """The stream of a request, or None if the table does not know the device."""
        slot = slot_of(device)
        for _ in range(256):
            entry = self.store[PARF + 0x2000 + 4*slot]
            if entry >> 16 == device:
                return entry >> 8 & 0xff
            slot = entry & 0xff
            if not slot:
                return None
        raise Violation("the stream table is a loop")

    def forwards(self, address):
        """Whether an access of the processor to a BAR reaches the link."""
        kind, mode, low, high, limit, target, target_high = (
            self.store[TRANSLATION + 0x400 + field] for field in (0, 4, 8, 0xc, 0x10, 0x14, 0x18))
        window = self.store[PORT + 0x20]
        return ((kind, mode, high, target, target_high) == (0, 1 << 31, 0, low, 0) and low <= address <= limit and
                window >> 4 & 0xfff <= address >> 20 <= window >> 20 and self.store[PORT + 4] & MEMORY != 0)

    def message(self, vector, address):
        """A device sends an MSI."""
        store = self.store
        if (store[PORT + 4] & MASTER and store[PORT + 0x824] << 32 | store[PORT + 0x820] == address and
                store[PORT + 0x828] >> vector & 1):
            store[PORT + 0x830] |= 1 << vector
            # The events may name the way that an MSI took as well.
            store[PARF + 0x224] |= 1 << 23

    def lose(self):
        """The link goes down."""
        self.dropped = True
        self.store[PARF + 0x224] |= LOST

    def high(self, which=MSI):
        store = self.store
        if which == EVENT:
            return bool(store[PARF + 0x224] & store[PARF + 0x22c])
        return (store[PARF + 0x22c] & GATES == GATES and
                bool(store[PORT + 0x830] & ~store[PORT + 0x82c] & store[PORT + 0x828]))


class Pcie(LineBridge):
    source, harness = "ArtLinks/Pcie.c ArtCore/Line.c", "pcie.c"

    def connect(self, **settings):
        """One process serves many devices, each with a new instance of the kit."""
        device = Hardware(**settings)
        if self.kit:
            self.device = device
        else:
            self.start(device)
        self.assertEqual(self.call("o", POLLS), [1])
        return device

    def call(self, op, *values):
        self.device.ghosts = set()
        return super().call(op, *values)

    def route(self, streams):
        return self.call("r", len(streams), len(streams), *(v for pair in streams for v in pair))[0]

    def step(self, name):
        """One call after what the owner does before it. Returns whether it succeeded."""
        device = self.device
        if name == "s":
            device.pipe = True
        elif name == "t":
            device.release()
        elif name == "k":
            device.message(9, BELL)
        elif name == "q":
            device.hold()
        elif name == "r":
            return self.route(STREAMS) == 1
        result = self.call(name, *{"t": (3, 1), "w": (0x40400000, 0x200000), "d": (1,), "m": (0, BELL, 32), "k": (1,),
                                   "R": (RADIO, 0, 1), "W": (RADIO, 0x10, 0x40400000)}.get(name, ()))
        if name == "R":
            self.assertEqual(result[1], 0x111117cb if result[0] == OK else UNTOUCHED)
        return result[0] == (OK if name in "RW" else 1)

    def bring(self, steps="plsbtr", **settings):
        device = self.connect(**settings)
        for name in steps:
            self.assertTrue(self.step(name), name)
        return device

    def halt(self, device):
        self.assertTrue(self.step("q"))
        self.assertEqual((device.store[PHY + 0x400] & 1, device.store[PHY + 0x444] & 3, device.store[PHY + 0x440],
                          device.store[PARF + 0x1b0] & 0x100, device.up()), (1, 0, 0, 0, False))
        self.assertTrue(device.holds(PARF, {0x40: (1, 1), 0x2c4: (1, 1)}))

    def works(self, device):
        """The whole way from the resets until the end."""
        device.reset()
        for name in "plsbtr":
            self.assertTrue(self.step(name), name)
        self.assertEqual(self.call("i"), [1, 3, 2, SETTLED])
        self.assertTrue(device.holds(PORT, AFTER_TRAINING))
        self.assertEqual(self.call("R", RADIO, 0, 1), [OK, 0x111117cb])
        self.assertEqual(self.call("R", BEHIND, 0, 1), [OK, 0x17cb1234])
        self.assertEqual([device.stream(d) for d in (0, RADIO, TWIN, BEHIND)], [0, 1, 2, None])
        self.assertEqual(self.call("k", 1), [0, UNTOUCHED])
        for name in "wdm":
            self.assertTrue(self.step(name), name)
        # The window took nothing away.
        self.assertEqual(self.call("R", RADIO, 0, 1), [OK, 0x111117cb])
        self.assertEqual(self.call("R", BEHIND, 0, 1), [OK, 0x17cb1234])
        device.message(5, BELL)
        self.assertEqual(self.call("k", 1), [1, 1 << 5])
        self.halt(device)
        self.assertEqual(device.store[PORT + 4] & (MEMORY | MASTER), 0)

    def phases(self, names="plsbtrRWwdmkqxq", features=3):
        """Every call, with a copy of the device from before it and one from after it."""
        device = self.connect(revision=0x1460, features=features)
        # Stopping comes twice, with the link up and at rest.
        for i, name in enumerate(names):
            self.call("K")
            before = copy.deepcopy(device)
            before.accesses, before.writes = 0, []
            clean = self.again(before)
            self.assertTrue(self.step(name), name)
            yield name, before, clean
            self.device = device
            self.call("B")
            if names[i:] != "qxq":
                self.assertTrue(self.step(name), name)

    def moments(self, name, clean):
        """Every access of a call, but only some of the 512 that clear the stream table one slot after the other."""
        every = range(1, clean.accesses + 1)
        return [n for n in every if name != "r" or not 8 < n < 512 or n % 83 < 2]

    def again(self, before, **settings):
        """Take the device and the kit back to the point before a call."""
        device = self.device = copy.deepcopy(before)
        for name, value in settings.items():
            getattr(device, name)
            setattr(device, name, value)
        self.call("B")
        return device

    def recovers(self, device, name):
        """After a failed step only stopping is accepted, and it works."""
        if name in "plsbtrxq":
            self.refused(device)
        self.halt(device)

    def refused(self, device, but=""):
        """No other call is accepted and none of them touches the device."""
        accesses, pins = device.accesses, (device.pipe, device.released, device.held, device.time)
        for name in "plsbtrRWwdmkxi":
            if name not in but:
                self.assertFalse(self.step(name), name)
        device.pipe, device.released, device.held, device.time = pins
        self.assertEqual(device.accesses, accesses)

    def test_whole_way(self):
        self.assertEqual(crc8(b"123456789"), 0xf4)
        device = self.connect()
        for _ in range(3):
            self.works(device)
        for seed in range(1, 6):
            for features in range(4):
                self.works(self.connect(seed=seed, features=features, revision=0x1470 - seed % 2 * 0x10))
        for revision in (0x146f, 0x1470):
            self.works(self.connect(revision=revision))
        # A link that trains again is not down.
        self.works(self.connect(restless=True))
        for steps in ("plsbtr", "plsbtri"):
            self.bring(steps, restless=True)
            self.assertTrue(self.step("x"))

    def test_order(self):
        device = self.connect()
        for i, name in enumerate("plsbtr"):
            self.refused(device, name + "i" * (i == 5))
            self.assertTrue(self.step(name), name)
        self.refused(device, "RWwdmxi")
        self.assertTrue(self.step("m"))
        self.halt(device)
        self.refused(device, "p")
        self.assertTrue(self.step("q"))
        # It can stop after any step and start again.
        for count in range(7):
            device = self.bring("plsbtr"[:count])
            self.halt(device) if count else self.assertTrue(self.step("q"))
            self.works(device)
        # A zeroed instance refuses everything, also stopping.
        device = self.start(Hardware())
        self.refused(device)
        self.assertEqual((self.call("q"), device.accesses), ([0], 0))

    def test_speeds(self):
        for able in (1, 2, 3):
            for lanes in (1, 2):
                for wanted in (1, 2, 3):
                    for fastest in (1, 2, 3, 4):
                        device = self.bring("plsb", speed=able, lanes=lanes, fastest=fastest)
                        equalization = [device.store[PORT + at] for at in GEN3]
                        device.release()
                        self.assertEqual(self.call("t", wanted, 1), [1, min(able, wanted, fastest), lanes, SETTLED])
                        # These registers belong to a speed that a slow port does not have.
                        self.assertEqual(equalization == [device.store[PORT + at] for at in GEN3], fastest < 3)
                        self.halt(device)
        device = self.bring()
        for bit in range(6):
            device.lanes = 1 << bit
            self.assertEqual(self.call("i"), [1, 3, 1 << bit, SETTLED])
        device.lanes, device.speed, device.fastest = 2, 15, 15
        for speed in (4, 8):
            device.store[PORT + 0xa0] = speed
            self.assertEqual(self.call("i"), [1, speed, 2, SETTLED])
        for speed, lanes in ((0, 2), (3, 0)):
            device.speed, device.lanes = speed, lanes
            self.assertFalse(self.step("i"))
        device = self.bring("plsb")
        device.release()
        accesses = device.accesses
        for speed, wanted in ((0, 1), (4, 1), (3, 0)):
            self.assertEqual(self.call("t", speed, wanted), [0, 0xee, 0xee, 0xee])
        self.assertEqual(device.accesses, accesses)
        self.assertTrue(self.step("t"))

    def test_deadlines(self):
        for late, expected in ((11000, True), (11001, False)):
            device = self.bring("pl", phy_us=late)
            self.assertEqual(self.step("s"), expected)
            if not expected:
                self.recovers(device, "s")
                device.phy_us = 1000
                self.works(device)
        # The PHY reports nothing useful before its first millisecond is over.
        self.works(self.connect(phy_us=1000))
        in_time, late = 21*ROUND, 21*ROUND + 1
        # The fourth one is up and still trains.
        for times, expected in (((in_time, in_time, in_time), [1, 3, 2, SETTLED]), ((late, late, late), [0, 0, 0, 3]),
                                ((7000, late, late), [0, 0, 0, 0xd]), ((7000, 12000, late), [0, 1, 2, SETTLED]),
                                ((late, 7000, 9000), [0, 0, 0, SETTLED])):
            device = self.bring("plsb", physical_us=times[0], data_us=times[1], settled_us=times[2])
            device.release()
            self.assertEqual(self.call("t", 3, 1), expected)
            if not expected[0]:
                self.recovers(device, "t")
                device.physical_us, device.data_us, device.settled_us = 1, 2, 3
                self.works(device)
        # A chip without power
        device = self.bring("plsb", powered=False)
        device.release()
        self.assertEqual(self.call("t", 3, 1), [0, 0, 0, 3])
        self.recovers(device, "t")

    def test_link_that_stays(self):
        """Without PERST the other side keeps the link, and its PHY must not be cut off."""
        device = self.bring()
        self.assertTrue(self.step("d"))
        self.assertEqual(self.call("q"), [0])
        self.assertEqual((device.up(), device.store[PORT + 4] & MASTER), (True, 0))
        self.refused(device)
        self.assertEqual(self.call("q"), [0])
        self.recovers(device, "q")
        self.works(device)
        device = self.bring(drain_us=22*ROUND)
        self.assertFalse(self.step("q"))
        self.halt(device)

    def test_turn_off(self):
        for late, expected in ((0, True), (100000, True), (100001, False)):
            device = self.bring("plsbtrwdm", rest_us=late)
            self.assertEqual(self.step("x"), expected)
            self.assertEqual(device.store[PORT + 4] & (MEMORY | MASTER), 0)
            # A link that rests later than that is still noticed.
            device.time += 1
            self.assertTrue(device.rests())
            self.recovers(device, "x")
            self.works(device)
        # A chip that never answers, and one that answers while PERST already takes the link down
        for late in (1 << 30, 100001 + 3000):
            device = self.bring("plsbtrd", rest_us=late)
            self.assertFalse(self.step("x"))
            self.recovers(device, "x")
            self.works(device)
        # A lost look at the status does not count as rest, and the link is still up without PERST.
        device = self.bring("plsbtrd", rest_us=1 << 30)
        self.assertFalse(self.step("x"))
        self.call("K")
        before = copy.deepcopy(device)
        for number in range(1, 12):
            device = self.again(before, accesses=0, bad_at=(number,))
            self.assertEqual(self.call("q"), [0])
            self.recovers(device, "q")
        device = self.bring("plsbtrd")
        device.dropped = True
        self.assertFalse(self.step("x"))
        self.recovers(device, "x")
        # Without a message of this start the status says nothing about the link.
        for again in ("q", "o", "O"):
            device = self.bring("plsbtrx")
            self.halt(device) if again == "q" else self.assertEqual(
                self.call(again, *[POLLS] * (again == "o")), [1])
            device.reset()
            for name in "plsbtr":
                self.assertTrue(self.step(name), name)
            device.misleading = True
            self.assertEqual(self.call("q"), [0])
            self.recovers(device, "q")

    def test_dead_blocks(self):
        """The clock or power of one or all blocks is lost at every possible access."""
        for name, before, clean in self.phases():
            for number in self.moments(name, clean):
                for whole in (False, True) if name != "r" else (number % 2 == 0,):
                    device = self.again(before, dies_at=number, whole=whole)
                    done = self.step(name)
                    if name == "k" and number == clean.accesses:
                        # Only clearing the MSIs got lost, so they come again.
                        self.assertTrue(done)
                    else:
                        self.assertFalse(done, (name, number))
                    if name in "plsbtrxq":
                        self.refused(device)
                    device.dead = set()
                    self.halt(device)

    def test_single_bad_accesses(self):
        """One read returns all ones or one write gets lost."""
        # Without the optional masks a lost look at their feature bits must not write them.
        for name, before, clean in itertools.chain(self.phases(), self.phases("p", 0)):
            for number in self.moments(name, clean):
                device = self.again(before, bad_at=(number,))
                if not self.step(name):
                    if name in "RWwdmk":
                        self.assertTrue(self.step(name), (name, number))
                    self.recovers(device, name)
                elif device.store != clean.store or device.devices != clean.devices:
                    self.assertTrue(blind(device.lost), (name, hex(device.lost)))

    def test_stuck_bits(self):
        """A bit never changes, or only once."""
        rng = random.Random(8975)
        for name, before, clean in self.phases():
            changes = {}
            for address, old, new in clean.writes:
                changes.setdefault(address, []).append(old ^ new)
            table = [a for a in changes if PARF + 0x2000 <= a < PARF + 0x2400]
            skipped = set(table) - set(rng.sample(table, min(len(table), 9))) - {PARF + 0x2000 + 4*slot_of(RADIO)}
            for address, steps in changes.items():
                if address in skipped or blind(address):
                    continue
                for once in (False, True):
                    bits = [b for b in range(32) if sum(step >> b & 1 for step in steps) > once]
                    for bit in rng.sample(bits, min(len(bits), 3)):
                        device = self.again(before, stuck=(address, bit, once))
                        self.assertFalse(self.step(name), (name, hex(address), bit, once))
                        device.stuck = None
                        self.recovers(device, name)

    def test_wrong_hardware(self):
        def fails(steps, last, **settings):
            device = self.bring(steps, **settings)
            del device.writes[:]
            self.assertFalse(self.step(last))
            return device

        for identity in (0, ONES):
            self.assertEqual(fails("pls", "b", identity=identity).writes, [])
        for bit in (*range(8), *range(20, 24)):
            self.assertEqual(fails("pls", "b", express=0x0142b010 ^ 1 << bit).writes, [])
        self.works(self.connect(express=ONES ^ 0xf000ff | 0x400010))
        self.assertEqual(fails("plsb", "t", fastest=0).writes, [])
        # Somebody else uses the port or the PHY.
        for steps, register in (("", PARF + 0x1b0), ("p", PHY + 0x444)):
            for bit in (8,) if not steps else (0, 1):
                device = self.bring(steps)
                device.store[register] |= 1 << bit
                del device.writes[:]
                self.assertFalse(self.step("l" if steps else "p"))
                if not steps:
                    # Its link may be up, and nothing here could take it down.
                    self.assertFalse(self.step("q"))
                self.assertEqual(device.writes, [])
                self.assertTrue(self.call("o", POLLS)[0])
                self.works(device)

    def test_capability_list(self):
        end = {at: at + 4 << 20 | 0x10002 for at in range(0x100, 0x6fc, 4)} | {0x6fc: 0x1000b}
        for capabilities, works in (
                ({0x100: 0x19}, True), ({0x100: 0}, True), ({0x100: 0x1_0002}, True), (end, True),
                ({0x100: 0x14b0_0001, 0x148: 0x19}, True),
                *(({0x100: 0x1480_0019 ^ 1 << bit, 0x148: 0x19}, True) for bit in range(16)),
                # Loops
                ({0x100: 0x1003_0001}, False), ({0x100: 0x1480_0001, 0x148: 0x1000_0002}, False),
                ({0x100: 0x1480_0001, 0x148: 0x1480_0002}, False), (end | {0x6fc: 0x1000_0002}, False),
                # The last place whose presets still lie before the controller, and places outside
                ({0x100: 0xf100_0001, 0xf10: 0x19}, True), ({0x100: 0xf140_0001, 0xf14: 0x19}, False),
                ({0x100: 0x0fc0_0001}, False), ({0x100: 0x0040_0001}, False),
                ({0x100: 0x1480_0001, 0x148: ONES}, False)):
            device = self.bring("plsb", capabilities=capabilities)
            self.assertEqual(self.step("t"), works)
            if works:
                self.halt(device)
            else:
                self.recovers(device, "t")

    def test_streams(self):
        rng = random.Random(1)
        groups = [[] for _ in range(256)]
        for device in range(0x10000):
            groups[slot_of(device)].append(device)
        sets = [[(d, rng.randrange(256)) for d in rng.sample(range(0x10000), 60)] for _ in range(8)]
        sets += [[(d, i) for i, d in enumerate(devices)] for devices in (
            groups[7][:6], groups[7][:3] + groups[8][:3] + groups[9][:2],
            groups[9][:2] + groups[8][:3] + groups[7][:3],
            groups[250][:6], [groups[slot][-1] for slot in range(256)], [groups[255][3]])]
        sets += [[(0, 0), (d, 3), (e, 0)] for d, e in (groups[0][1:3], (groups[0][1], groups[1][0]))]
        sets += [[(0, 5), (RADIO, 0)], [(RADIO, 255)]]
        for streams in sets:
            device = self.bring("plsbt")
            self.assertEqual(self.route(streams), self.fits([d for d, _ in streams]))
            if not self.fits([d for d, _ in streams]):
                continue
            self.assertEqual([device.stream(d) for d, _ in streams], [s for _, s in streams])
            listed = {d for d, _ in streams}
            for stranger in rng.sample(range(1, 0x10000), 200):
                if stranger not in listed:
                    self.assertIsNone(device.stream(stranger))
            used = sum(device.store[PARF + 0x2000 + 4*slot] != 0 for slot in range(256))
            self.assertEqual(used, len(streams) - ((0, 0) in streams))
        for streams in (groups[255][:2], groups[254][:3], groups[250][:7], [RADIO, 0x208, RADIO], [0, 0x208, 0]):
            device = self.bring("plsbt")
            self.assertEqual(self.route([(d, 0) for d in streams]), 0)
            self.recovers(device, "r")
        device = self.bring("plsbt")
        accesses = device.accesses
        for count, given in ((0, 1), (1, 0), (257, 0)):
            self.assertEqual(self.call("r", count, given, *(0x100, 1) * given), [0])
        self.assertEqual(self.call("r", 257, 257, *(v for d in range(257) for v in (d, 0))), [0])
        self.assertEqual(device.accesses, accesses)
        self.assertTrue(self.step("r"))

    @staticmethod
    def fits(devices):
        """Whether linear probing from the slot of each device stays inside the table."""
        used = set()
        for device in devices:
            used.add(next(slot for slot in range(slot_of(device), 999) if slot not in used))
        return max(used) < 256

    def test_configuration_space(self):
        device = self.bring()
        for other in (0xffff, RADIO + 4):
            device.devices[other] = {0: 0x12345678, 0xffc: 5}
            self.assertEqual(self.call("R", other, 0xffc, 1), [OK, 5])
        self.assertEqual(self.call("R", RADIO, 0xffc, 1), [OK, ONES])
        self.assertEqual(self.call("W", RADIO, 0x10, 0x40400000), [OK])
        self.assertEqual(self.call("W", BEHIND, 0x14, 0x1234), [OK])
        self.assertEqual(self.call("R", RADIO, 0x10, 1), [OK, 0x40400000])
        self.assertEqual(device.devices[RADIO], {0: 0x111117cb, 0x10: 0x40400000, 0xffc: ONES})
        self.assertEqual(device.devices[BEHIND], {0: 0x17cb1234, 0x14: 0x1234})
        for absent in (RADIO + 1, RADIO + 7, 0x200, 0xff00):
            for at in (0, 4, 0xffc):
                self.assertEqual(self.call("R", absent, at, 1), [ABSENT, UNTOUCHED])
        accesses = device.accesses
        for number in (1, 2, 8, 0x1f):
            self.assertEqual(self.call("R", RADIO + 8*number, 0, 1), [ABSENT, UNTOUCHED])
            self.assertEqual(self.call("W", RADIO + 8*number, 0, 1), [ABSENT])
        for where, at, wanted in ((RADIO, 1, 1), (RADIO, 2, 1), (RADIO, 0x1000, 1), (0, 0, 1), (0xff, 0, 1),
                                  (RADIO, 0, 0), (RADIO, 0xffd, 1)):
            self.assertEqual(self.call("R", where, at, wanted), [ARGUMENT, UNTOUCHED])
            if wanted:
                self.assertEqual(self.call("W", where, at, 0), [ARGUMENT])
        self.assertEqual(device.accesses, accesses)
        # Lost reads never give a wrong value.
        for at, value in ((0, 0x111117cb), (0xffc, ONES), (0x10, 0x40400000)):
            for losses in range(1 << 9):
                # A register that reads as all ones twice while its device answers holds that value.
                if losses.bit_count() <= (3 if at != 0x10 else 1):
                    device.accesses, device.bad_at = 0, {bit + 1 for bit in range(9) if losses >> bit & 1}
                    result = self.call("R", RADIO, at, 1)
                    self.assertIn(result, ([OK, value], [LINK, UNTOUCHED], [ABSENT, UNTOUCHED]))
        device.bad_at = ()
        self.assertEqual(self.call("i"), [1, 3, 2, SETTLED])
        self.call("K")
        before = copy.deepcopy(device)
        before.accesses = 0
        for number in range(8):
            for at, value in ((0, 0x111117cb), (0xffc, ONES)):
                device = self.again(before, drops_at=number)
                device.dropped = not number
                result = self.call("R", RADIO, at, 1)
                self.assertEqual(result, [OK, value] if not device.dropped or result[0] == OK else [LINK, UNTOUCHED])
                self.assertTrue(number > 3 or result[0] == LINK, number)
            device = self.again(before, drops_at=number)
            device.dropped = not number
            result = self.call("W", RADIO, 0x10, 7)
            if result == [OK]:
                self.assertEqual(device.devices[RADIO][0x10], 7)
                self.assertGreater(number, 3)
            else:
                self.assertEqual(result, [LINK])
            if device.dropped:
                self.assertEqual(self.call("i"), [0, 0, 0, 3])
                self.assertEqual(self.call("R", RADIO, 0, 1), [LINK, UNTOUCHED])
            self.halt(device)

    def test_window(self):
        device = self.bring()
        first, end, mib = 0x40300000, 0x44000000, 1 << 20
        self.assertFalse(device.forwards(first))
        for address, size in ((first, end - first), (first, mib), (end - mib, mib), (0x41200000, 5*mib)):
            self.assertEqual(self.call("w", address, size), [1])
            self.assertTrue(device.forwards(address) and device.forwards(address + size - 1))
            bridge = device.store[PORT + 0x20]
            self.assertEqual(((bridge & 0xfff0) << 16, bridge | 0xfffff), (address, address + size - 1))
            self.assertFalse(device.forwards(address - 1) or device.forwards(address + size))
        accesses = device.accesses
        for address, size in ((first, 0), (first - mib, mib), (first - mib, 2*mib), (end, mib), (end - mib, 2*mib),
                              (first, end - first + mib), (first + 0x80000, mib), (first, mib + 0x80000),
                              (first, mib // 2), (first + 1, mib), (first, mib + 1), (first, 0xfff00000),
                              (0x80300000, mib)):
            self.assertEqual(self.call("w", address, size), [0])
        self.assertEqual(device.accesses, accesses)
        self.assertTrue(device.forwards(0x41200000))
        self.assertEqual(device.store[PORT + 4] & MASTER, 0)
        for on in (1, 1, 0, 0, 1):
            self.assertEqual(self.call("d", on), [1])
            self.assertEqual(device.store[PORT + 4] & 6, MEMORY | on*MASTER)

    def test_messages(self):
        device = self.bring()
        self.assertEqual(self.call("k", 1), [0, UNTOUCHED])
        high = 0x8_9ffff004
        for count in (1, 2, 5, 31, 32, 3):
            device.store[PORT + 0x830] = ONES
            self.assertEqual(self.call("d", 1), [1])
            self.assertEqual(self.call("m", high >> 32, high & ONES, count), [1])
            self.assertEqual(self.call("k", 1), [1, 0])
            for vector in range(32):
                device.message(vector, high)
                device.message(vector, BELL)
                self.assertEqual(self.call("k", 1), [1, 1 << vector if vector < count else 0])
            for vector in range(32):
                device.message(vector, high)
            accesses = device.accesses
            self.assertEqual(self.call("k", 0), [0, UNTOUCHED])
            self.assertEqual(device.accesses, accesses)
            self.assertEqual(self.call("k", 1), [1, (1 << count) - 1])
            self.assertEqual(self.call("k", 1), [1, 0])
            # Vectors that are not enabled stay hidden.
            device.store[PORT + 0x830] = 0x80000001
            self.assertEqual(self.call("k", 1), [1, 0x80000001 & (1 << count) - 1])
            self.assertEqual(self.call("d", 0), [1])
            device.message(0, high)
            self.assertEqual(self.call("k", 1), [1, 0])
        accesses = device.accesses
        for top, low, count in ((0, BELL, 0), (0, BELL, 33), (0, 0, 1), (0, BELL + 1, 1), (0, BELL + 2, 1)):
            self.assertEqual(self.call("m", top, low, count), [0])
        self.assertEqual(device.accesses, accesses)
        # A receiver that did not open again is closed, also in a port that was opened anew.
        self.assertEqual(self.call("o", POLLS), [1])
        device.reset()
        for name in "plsbtr":
            self.assertTrue(self.step(name), name)
        accesses = device.accesses
        self.assertEqual(self.call("k", 1), [0, UNTOUCHED])
        self.assertEqual(device.accesses, accesses)
        self.assertTrue(self.step("m"))
        self.assertEqual(self.call("k", 1), [1, 0])
        device.stuck = PORT + 0x820, 12, False
        self.assertEqual(self.call("m", 0, BELL ^ 0x1000, 4), [0])
        self.assertEqual(self.call("k", 1), [0, UNTOUCHED])

    def watch(self, *vectors):
        """Users of some MSIs and one that waits for the loss of the link."""
        device = self.bring("plsbtrdm")
        self.begin(*vectors)
        self.begin(0, which=EVENT)
        self.listen(*range(len(vectors)))
        self.listen(0, which=EVENT)
        return device

    def test_shared_line(self):
        device = self.watch(0, 9, 31)
        self.assertEqual(self.deliver(), (0, []))
        device.message(9, BELL)
        self.assertEqual(self.deliver(), (1, [9]))
        for vector in (31, 9, 0):
            device.message(vector, BELL)
        # The user of 9 does not listen yet, and its MSI is kept.
        self.assertEqual(self.deliver(), (1, [0, 31]))
        self.listen(1)
        self.assertEqual(self.deliver(), (1, [9]))
        # A device that repeats itself, and one that sends an MSI nobody asked for
        for _ in range(200):
            device.message(9, BELL)
            device.message(4, BELL)
            self.deliver()
        self.assertEqual(self.counters, [3, 0, 0])
        self.listen(1)
        self.assertEqual(self.deliver(), (1, [9]))
        # The other line only notices that there were MSIs.
        self.assertEqual(self.deliver(EVENT), (1, []))
        self.assertEqual(self.counters, [1, 0, 0])

    def test_lost_link(self):
        device = self.watch(0)
        device.lose()
        self.assertEqual((self.deliver(EVENT), self.step("i")), ((1, [0]), False))
        # Once is enough, and the MSIs keep their way.
        self.assertEqual((self.deliver(EVENT), device.store[PARF + 0x22c]), ((0, []), GATES))

    def test_link_that_comes_back(self):
        """A link that trains again may look lost for a moment."""
        device = self.watch()
        device.store[PARF + 0x224] |= LOST
        self.assertEqual((self.deliver(EVENT), self.step("i")), ((1, [0]), True))
        self.listen(0, which=EVENT)
        self.assertEqual(self.deliver(EVENT), (0, []))
        device.lose()
        self.assertEqual(self.deliver(EVENT), (1, [0]))

    def test_line_revoked_and_stopped(self):
        device = self.watch(3, 5)
        device.message(3, BELL)
        device.message(5, BELL)
        self.line("leave", 0)
        self.assertEqual(self.deliver(), (1, [5]))
        self.listen(1)
        self.woken = []
        for which in (MSI, EVENT):
            self.line("stop", which=which)
        self.assertEqual((self.woken, device.store[PORT + 0x82c]), ([5, 0], ONES))
        # The MSIs and the loss of the link come while the port stops, and after its clocks are off.
        device.message(5, BELL)
        self.halt(device)
        device.dead = {PARF, PHY, PORT}
        accesses = device.accesses
        for which in (MSI, EVENT):
            self.masked[which] = False
            self.line("interrupt", which=which)
            self.assertEqual((self.line("listen", 0, which=which), self.masked[which]), (0, True))
        self.assertEqual(device.accesses, accesses)
        # The port comes back with the same users.
        device.dead = set()
        device.reset()
        for name in "plsbtrdm":
            self.assertTrue(self.step(name), name)
        self.assertEqual([self.line("start", which=which) for which in (MSI, EVENT)], [1, 1])
        self.listen(1)
        device.message(5, BELL)
        self.assertEqual(self.deliver(), (1, [5]))

    def test_line_timeout(self):
        device = self.watch(3)
        self.assertEqual((self.line("check", 0), self.line("check", 0, which=EVENT)), (0, 0))
        for _ in range(SILENT_LIMIT):
            self.listen(0)
            device.message(3, BELL)
            self.assertEqual((self.line("check", 0), device.store[PORT + 0x830]), (1, 0))
        self.assertEqual((self.line("broken"), self.line("listen", 0)), (1, 0))
        # The receiver still works for a user that polls.
        device.message(3, BELL)
        self.assertEqual(self.call("k", 1), [1, 1 << 3])

    def test_line_refused(self):
        device = self.bring("plsbtrd")
        self.begin(3, 32)
        self.begin(0, 1, which=EVENT)
        accesses = device.accesses
        self.assertEqual((self.line("listen", 0), self.line("listen", 1)), (0, 0))
        self.assertEqual(self.line("listen", 1, which=EVENT), 0)
        self.assertEqual(device.accesses, accesses)
        self.assertEqual(self.call("m", 0, BELL, 3), [1])
        self.assertEqual(self.line("listen", 0), 0)
        self.assertEqual(self.call("m", 0, BELL, 4), [1])
        for stuck in ((PORT + 0x82c, 3, False), (PARF + 0x22c, 1, False)):
            device.stuck = stuck
            self.assertEqual(self.line("listen", 0, which=stuck[0] < PORT), 0)
        device.stuck = None

    def test_line_of_a_dead_port(self):
        """The port dies at every possible access of a line, and is never written blindly."""
        device = self.watch(3)
        self.call("K")
        device.message(3, BELL)
        device.lose()
        for which, name in ((MSI, "interrupt"), (EVENT, "interrupt"), (MSI, "listen"), (EVENT, "listen")):
            for number in itertools.count(1):
                victim = copy.deepcopy(device)
                victim.accesses, victim.dies_at = 0, number
                self.device = victim
                self.line("stop", which=which)
                victim.accesses = 0
                victim.store[PORT + 0x82c], victim.store[PARF + 0x22c] = ONES ^ 1 << 3, GATES | LOST
                self.line("start", which=which)
                result = self.line(name, *[0] * (name == "listen"), which=which)
                if not victim.dead:
                    break
                if name == "listen":
                    self.assertEqual(result, 0)
            self.assertGreater(number, 3)
        # The line of a dead port is given up.
        self.device = device
        device.dead = {PARF, PHY, PORT}
        for which in (MSI, EVENT):
            self.line("stop", which=which)
            self.line("start", which=which)
            self.assertEqual(self.deliver(which)[0], IDLE_LIMIT)


if __name__ == "__main__":
    unittest.main()
